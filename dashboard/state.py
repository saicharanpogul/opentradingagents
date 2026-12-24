"""Local state: config, ledger, intents and the append-only journal.

Everything lives in ``$OPENTRADINGAGENTS_HOME`` (default ``~/.opentradingagents``) so each trader's state stays
on their machine and the dashboard shows the same data whatever folder the agent runs in.
"""
import copy
import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

try:
    import yaml
except ImportError:  # zero-dependency fallback
    from . import miniyaml as yaml  # type: ignore

DEFAULT_CONFIG = {
    "data": {"source": "binance"},
    "account": {"starting_equity_usd": 10000.0},
    # Hard limits. They apply to every strategy, on top of each strategy's own risk block.
    "limits": {
        "max_risk_per_trade_usd": 100.0,
        "max_notional_usd": 5000.0,
        "max_open_positions": 3,
        "max_daily_loss_usd": 300.0,
        # The floor: stop everything once this much is lost on a connection since it was
        # added. null until the user sets it, and trading cannot be switched on without it.
        "max_total_loss_usd": None,
        "max_orders_per_hour": 20,
        "allowed_symbols": [],  # empty = any symbol
        # Optional caps on what is open as a whole, off (null) until the user picks a number.
        # Positions in markets that move together act like one big bet; these cap that bet.
        # The most lost if every open stop is hit, this entry included, across all connections:
        "max_open_risk_usd": None,
        # The most positions open on one side (long or short) at once, across all connections:
        "max_same_side_positions": None,
        # Always on: an entry is refused when the stops open on its connection plus its own
        # could lose more than the room left before your floor or the exchange's. Stops fill
        # past their price in fast moves, so each counts this many percent worse. 0 = no allowance.
        "stop_overshoot_pct": 20.0,
        # Two OPTIONAL entry pauses, both off (null) until you switch them on. They refuse only
        # NEW entries; exits, stops, targets and anything already open are never touched. See
        # dashboard/pauses.py. Worked out from the trade journal each time, so they survive a restart.
        # Pause after stops, per connection: this many stop-outs (1 or more) pause new entries. null = off.
        "pause_after_stops": None,
        # N stops within this many hours pause new entries for this many hours. Both finite and
        # above 0. Ignored while pause_after_stops is null.
        "pause_stops_window_hours": 24.0,
        "pause_stops_hours": 24.0,
        # Pause after a loss, per strategy, market, side and connection: a losing close pauses
        # new entries on that side for this many candle closes (1 or more) of the strategy's
        # timeframe. null = off.
        "pause_after_loss_candles": None,
    },
    # Pass rules: what a backtest must clear before an idea is worth forward-testing. The
    # user moves these and watches strategies qualify or stop qualifying, which is how
    # someone who has never traded learns what "steadiness" costs.
    "rules": {
        "sharpe_min": 1.0,
        "max_drawdown_pct": 15.0,
        # Absolute, not per year: telling skill from luck needs a sample whatever the
        # timeframe. It does mean a slow strategy needs a long window to qualify at all --
        # a daily strategy over one year of bars cannot reach 80 trades however good it is.
        "trades_min": 80,
        "profit_factor_min": 1.2,
        # Opt-in. The lowest Deflated Sharpe Ratio (the trials-corrected chance the edge is
        # real, 0..1) a backtest may have and still pass. null leaves it off, so a run is
        # never failed on it until the user sets a floor; it is always reported either way.
        "deflated_sharpe_min": None,
    },
    # When a forward test has run long enough to risk real money on. Separate from the pass
    # rules on purpose: those judge a backtest, these judge a paper run.
    "promotion": {
        "paper_days_min": 30,
        "paper_trades_min": 20,
        # A forward test that lost money is not ready however long it ran: net result after
        # costs must clear this %. 0.0 means "must not have lost money" -- break-even passes.
        "paper_profit_min_pct": 0.0,
    },
    "execution": {
        # Entries are limit orders that only fill within this % of the current price (the rest is
        # cancelled), so a thin or jumpy order book can never give a terrible fill.
        "max_slippage_pct": 0.2,
        # Polled venues (Fortell etc.) deliver 1m signals late, so by the time an entry is placed
        # (e.g. after your approval) price has moved. We do NOT drop the trade: we re-size at the
        # current price so the risk stays within your per-trade limit, then place it. The size is
        # never raised above what was sized / approved (an adverse move may only shrink it).
        # Two bounds, measured in fractions of the original stop distance, decide when to refuse:
        # how far price may move TOWARD the stop (adverse) before the setup is too far gone to enter,
        "max_adverse_drift": 0.5,
        # and how far it may run OUR WAY (favourable) before entering now would be chasing.
        "max_favourable_drift": 1.0,
        # If nothing fills within max_slippage_pct, try again this many more times with a fresh
        # price (re-checking the setup is still valid each time) before giving up.
        "nofill_retries": 2,
        # The venue whose costs backtests and paper charge when a strategy is not set to trade
        # anywhere yet: a venue name or one of your connections. Unset = your only connected
        # venue, else a typical cost with a warning (see dashboard/costs.py).
        "venue": None,
        # Fee and slippage, per side, in basis points. 0 or unset means the usual cost of the
        # venue above, so a result is never the costless best case. Set a positive number here
        # to pin your own for every run.
        "fee_bps": 0.0,
        "slippage_bps": 0.0,
        "intent_ttl_minutes": 15,
        # Seconds between checks that each open position is still open at the exchange (its
        # stop or target may have fired there). Unset = the venue's own pace: 15 s, or 60 s on
        # venues that run stops on their own server and meter every call (Fortell).
        "reconcile_seconds": None,
        # Extra exits every strategy gets unless its own strategy.md ``exits:`` says otherwise
        # (see dashboard/exits.py). Empty = off. Example: {time_limit: "2d"} closes any trade
        # still open after two days if neither its stop nor its target was hit.
        "exits": {},
        # What was tested is what trades (see dashboard/versions.py). On: each running strategy is
        # evaluated from a copy of its rules saved when it started, and an edit to its files
        # reaches it only when you switch it. Off: paper follows the files, as it used to, for
        # developing on paper. A live strategy follows them only when you said so
        # (`opentradingagents version-lock --off --confirm-switch`), never because of this alone.
        "lock_version": True,
    },
    # The scheduled, honest review of your own journal (see dashboard/review.py). Read-only: it
    # reports on what already happened and never places, closes or changes anything. ``every``
    # is the cadence (off | daily | weekly | days); ``days`` is the window it looks back over,
    # not the cadence. ``at``/``timezone`` are the local time of day it runs. Off by default.
    "review": {
        "every": "off",          # off | daily | weekly | days
        "interval_days": 1,      # for every: days -- run every N days (1 = daily)
        "weekday": 6,            # for every: weekly -- 0 = Monday .. 6 = Sunday
        "at": "18:00",           # local time of day, HH:MM
        "timezone": "UTC",       # IANA zone name, e.g. Asia/Kolkata (read with zoneinfo)
        "days": 7,               # how many days back each review looks
        "keep": 30,              # how many stored reports to keep
    },
}


#: Which way each hard limit may move when an agent uses the CLI (``opentradingagents limits
#: --set``). The CLI may only make a limit the same or stricter; loosening a limit, or setting
#: the floor for the first time, has to happen in the dashboard, where the user is. The
#: dashboard endpoint is unaffected by this table and can still loosen.
#:
#: Directions:
#:   "lower"  -- a money or count cap: a smaller number can only lose or do less, so the new
#:               value must be <= the current one.
#:   "subset" -- an allow-list of symbols: fewer symbols is stricter, so the new list must be
#:               a subset of the current one. An empty list means "any symbol" (the loosest
#:               state), so going from a named list back to empty is a loosening.
#:   "floor"  -- the total-loss floor (``max_total_loss_usd``): lowering it is stricter and is
#:               allowed; setting it when it is unset, or raising it, is refused and pointed at
#:               the dashboard, which asks for it when a connection is made.
#:   "optional_cap" -- a cap that is off while null (``max_open_risk_usd``,
#:               ``max_same_side_positions``, ``pause_after_stops``: fewer stops before the
#:               pause switches more entries off). Null to a number switches the cap on, which
#:               is stricter; a number to a smaller one is stricter. A number back to null, or
#:               to a larger number, is a loosening.
#:   "higher" -- a safety allowance where a bigger number is stricter (``stop_overshoot_pct``:
#:               every open stop counts this many percent worse in the room check;
#:               ``pause_stops_window_hours`` and ``pause_stops_hours``: a longer window or
#:               pause switches more entries off). Raising it is allowed; lowering it, or 0 to
#:               switch the allowance off, is a loosening.
#:   "optional_min" -- a minimum that is off while null (``pause_after_loss_candles``: more
#:               candles paused after a loss switches more entries off). Null to a number, or a
#:               number to a larger one, is stricter. A number back to null, or to a smaller
#:               one, is a loosening.
#:
#: Fail closed: a limit with no entry here, or with a direction this code does not know, is
#: refused by the CLI and has to be changed in the dashboard. Every new hard limit must
#: declare its direction here, so the safe way to move it is a deliberate choice and never
#: an accident of a key being forgotten.
LIMIT_DIRECTION = {
    "max_risk_per_trade_usd": "lower",
    "max_notional_usd": "lower",
    "max_open_positions": "lower",
    "max_daily_loss_usd": "lower",
    "max_total_loss_usd": "floor",
    "max_orders_per_hour": "lower",
    "allowed_symbols": "subset",
    "max_open_risk_usd": "optional_cap",
    "max_same_side_positions": "optional_cap",
    "stop_overshoot_pct": "higher",
    "pause_after_stops": "optional_cap",
    "pause_stops_window_hours": "higher",
    "pause_stops_hours": "higher",
    "pause_after_loss_candles": "optional_min",
}

#: The optional entry-pause limits (see dashboard/pauses.py). They refuse new entries after a
#: run of stops or a loss; they are NOT money limits, so choosing a pause alone must not make
#: the app read the user as having chosen their money limits (``limits_are_default`` skips them).
PAUSE_LIMIT_KEYS = ("pause_after_stops", "pause_stops_window_hours", "pause_stops_hours",
                    "pause_after_loss_candles")

#: Limit keys whose consumer (``risk.check``) reads ``abs(value)``, so a stored negative
#: reads as its magnitude. We compare a proposed change against ``abs(current)`` for these,
#: so a negative cannot sneak a larger magnitude past the direction check.
_ABS_LIMITS = {"max_daily_loss_usd", "max_total_loss_usd"}

#: Zero is the strictest value, not "unlimited": ``risk.check`` blocks when the live count or
#: loss reaches the cap, so a cap of 0 blocks everything (0 open positions, $0 of loss). So a
#: value check only has to reject non-finite and negative numbers, never 0.


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fmt_amount(v: Any) -> str:
    """Show 6.0 as 6 but 6.5 as 6.5, so a refusal reads the way a person wrote the number."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def limits_loosening_reason(proposed: Dict[str, Any], current: Dict[str, Any]) -> Optional[str]:
    """Return ``None`` when every proposed hard-limit change is equal or stricter, else one
    plain sentence naming the first change that loosens a limit and where to go instead.

    ``current`` is the ``limits`` block as it stands now; ``proposed`` is the subset of keys
    being set. The CLI uses this to refuse a whole command before writing anything, so an
    agent driving the CLI can only tighten the hard limits."""
    dash = "change it in the dashboard (Connections, Limits)"
    for key, new in proposed.items():
        direction = LIMIT_DIRECTION.get(key)
        if direction is None:
            # No declared direction: the CLI cannot tell tighter from looser, so it refuses.
            return f"{key} has no known safe direction, so the CLI cannot change it; {dash}"
        now = current.get(key)
        # While the stops pause is currently off, its two hour settings do nothing, so changing
        # them either way loosens no live limit: allow it, so an agent can set the stops pause and
        # the user's own hours in one command. Judge by the CURRENT value only, never the proposed
        # one in the same command. Once the pause is on, the "higher" rule below binds as usual.
        if key in ("pause_stops_window_hours", "pause_stops_hours") and current.get("pause_after_stops") is None:
            continue
        if direction == "lower":
            if not _is_number(new):
                return f"{key} must be an amount; {dash}"
            if not math.isfinite(new):
                return f"{key} must be a finite amount, not {new}; {dash}"
            if new < 0:
                return f"{key} must be zero or more, not {_fmt_amount(new)}; {dash}"
            # The consumer abs()es some caps, so a stored negative reads as its magnitude:
            # compare against that magnitude so a bigger one cannot pass as "not greater".
            ref = abs(now) if (key in _ABS_LIMITS and _is_number(now)) else now
            if _is_number(ref) and new > ref:
                return (f"raising {key} from {_fmt_amount(ref)} to {_fmt_amount(new)} "
                        f"loosens a limit; {dash}")
        elif direction == "floor":
            if now is None:
                return (f"setting the {key} floor for the first time has to be done in the "
                        f"dashboard, which asks for it when you connect (Connections, Limits)")
            if not _is_number(new):
                return (f"the {key} floor can only be lowered from the CLI, not cleared; {dash}")
            if not math.isfinite(new):
                return f"the {key} floor must be a finite amount, not {new}; {dash}"
            if new <= 0:
                return (f"the {key} floor must be more than zero, not {_fmt_amount(new)}; {dash}")
            ref = abs(now) if _is_number(now) else now
            if _is_number(ref) and new > ref:
                return (f"raising the {key} floor from {_fmt_amount(ref)} to "
                        f"{_fmt_amount(new)} loosens a limit; {dash}")
        elif direction == "subset":
            new_list = new if isinstance(new, list) else []
            now_list = now if isinstance(now, list) else []
            if not now_list:
                continue  # current empty = any symbol allowed; any named list is stricter
            if not new_list:
                return (f"clearing {key} back to any symbol loosens a limit; {dash}")
            added = [s for s in new_list if s not in now_list]
            if added:
                return (f"adding {', '.join(map(str, added))} to {key} loosens a limit; {dash}")
        elif direction == "optional_cap":
            if now is not None and not _is_number(now):
                # The check refuses every entry while the stored value is not a number; any
                # change from here could loosen that, so the user fixes it in the dashboard.
                return f"{key} is set to {now!r}, which is not a number; {dash}"
            if new is None:
                if now is not None:
                    return (f"switching {key} off (it is {_fmt_amount(now)} now) loosens a "
                            f"limit; {dash}")
                continue  # already off: no change
            if not _is_number(new):
                return f"{key} must be an amount, or null; {dash}"
            if not math.isfinite(new):
                return f"{key} must be a finite amount, not {new}; {dash}"
            if new <= 0:
                return f"{key} must be more than zero, not {_fmt_amount(new)}; {dash}"
            if now is not None and new > now:
                return (f"raising {key} from {_fmt_amount(now)} to {_fmt_amount(new)} "
                        f"loosens a limit; {dash}")
        elif direction == "higher":
            # Missing means the consumer's default applies, so compare against that.
            ref = DEFAULT_CONFIG["limits"].get(key) if now is None else now
            if not _is_number(ref):
                return f"{key} is set to {now!r}, which is not a number; {dash}"
            if not _is_number(new):
                return f"{key} must be an amount; {dash}"
            if not math.isfinite(new):
                return f"{key} must be a finite amount, not {new}; {dash}"
            if new < 0:
                return f"{key} must be zero or more, not {_fmt_amount(new)}; {dash}"
            if new < ref:
                return (f"lowering {key} from {_fmt_amount(ref)} to {_fmt_amount(new)} "
                        f"loosens a limit; {dash}")
        elif direction == "optional_min":
            if now is not None and not _is_number(now):
                return f"{key} is set to {now!r}, which is not a number; {dash}"
            if new is None:
                if now is not None:
                    return (f"switching {key} off (it is {_fmt_amount(now)} now) loosens a "
                            f"limit; {dash}")
                continue  # already off: no change
            if not _is_number(new):
                return f"{key} must be an amount, or null; {dash}"
            if not math.isfinite(new):
                return f"{key} must be a finite amount, not {new}; {dash}"
            if new <= 0:
                return f"{key} must be more than zero, not {_fmt_amount(new)}; {dash}"
            if now is not None and new < now:
                return (f"lowering {key} from {_fmt_amount(now)} to {_fmt_amount(new)} "
                        f"loosens a limit; {dash}")
        else:
            # A direction this code does not handle: fail closed.
            return f"{key} has no known safe direction, so the CLI cannot change it; {dash}"
    return None


def home() -> Path:
    p = Path(os.environ.get("OPENTRADINGAGENTS_HOME", Path.home() / ".opentradingagents"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def config_path() -> Path:
    return home() / "config.yaml"


def load_config() -> Dict[str, Any]:
    p = config_path()
    user = yaml.safe_load(p.read_text()) if p.exists() else {}
    return _deep_merge(DEFAULT_CONFIG, user or {})


#: The config sections ``init --force`` keeps from the file it replaces: each one guards trading.
KEPT_ON_RESET = ("limits", "promotion", "rules", "execution")


def init_config(force: bool = False) -> Path:
    """Write config.yaml with the shipped defaults. With ``force`` over an existing file, the
    hard limits, the paper gate (``promotion``), the pass rules and the execution guards found
    in it are kept: a reset must never loosen one the user chose (it is an ordinary CLI command,
    and the CLI may only tighten). A file that cannot be read is left as it is rather than
    replaced, since what it holds could not be kept."""
    p = config_path()
    if p.exists() and not force:
        return p
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if p.exists():
        try:
            user = yaml.safe_load(p.read_text())
        except Exception as e:  # noqa: BLE001 - any parse error: keep the file
            raise ValueError(f"{p} cannot be read, so --force would lose the limits in it; fix the "
                             f"file, or change the limits in the dashboard") from e
        if user is not None and not isinstance(user, dict):
            raise ValueError(f"{p} is not a mapping, so --force would lose the limits in it; fix the "
                             f"file, or change the limits in the dashboard")
        for section in KEPT_ON_RESET:
            kept = (user or {}).get(section)
            if kept is not None and not isinstance(kept, dict):
                raise ValueError(f"the {section} in {p} are not a mapping, so --force would lose them; "
                                 f"fix them in the file or the dashboard")
            cfg[section] = _deep_merge(DEFAULT_CONFIG[section], kept or {})
    tmp = p.with_suffix(".tmp")
    tmp.write_text("# opentradingagents config. Hard limits here override every strategy.\n"
                   + yaml.safe_dump(cfg, sort_keys=False))
    tmp.replace(p)
    return p


def _answered_any(prefix: str) -> bool:
    """Whether an onboarding question that writes under ``prefix`` was answered. Someone
    who picks exactly the shipped number has still decided; see ``_mark_answered``."""
    done = set(read_json("profile.json", {}).get("answered", []))
    return any(q["key"] in done and q["writes"].startswith(prefix) for q in ONBOARDING)


def limits_are_default() -> bool:
    """True while every hard limit is still the number this shipped with and nobody was
    asked. A default is not a decision: an agent that sees this should ask before anything
    trades."""
    if _answered_any("config:limits."):
        return False
    lim = load_config()["limits"]
    # The optional entry pauses are not money limits: switching one on is not the user choosing
    # their risk numbers, so it must not flip this to "chosen" on its own.
    return all(lim.get(k) == v for k, v in DEFAULT_CONFIG["limits"].items()
               if k not in PAUSE_LIMIT_KEYS)


def rules_are_default() -> bool:
    """True while nobody has chosen what "good enough to forward-test" means. Same reasoning
    as the limits: a shipped number is not the user's judgement -- but a user who was asked
    and chose the shipped numbers has made one."""
    if _answered_any("config:rules"):
        return False
    r = load_config()["rules"]
    return all(r.get(k) == v for k, v in DEFAULT_CONFIG["rules"].items())


#: The onboarding interview, defined once and read by both the chat and the dashboard.
#:
#: The user answers these in whichever place they happen to be, and sees the same six
#: questions in the other. That is the whole point of defining them here rather than in the
#: page: two copies would drift, and a user asked the same thing twice in different words
#: learns that nothing is listening.
#:
#: ``writes`` says where an answer lands -- the profile, which only shapes how Claude talks,
#: or the config, which decides what the software will actually do with money. Three of them
#: are money, and they are asked plainly because a number nobody chose is not a decision.
ONBOARDING = (
    {"key": "experience", "step": 1, "from_chat": True, "kind": "one",
     "writes": "profile:experience",
     "ask": "How much trading have you done?",
     "why": "This sets how much your agent explains along the way. You can change it any time.",
     "options": (("none", "Never traded", "I want to learn by doing, with guard rails."),
                 ("some", "Some experience", "I have placed trades and know the basics."),
                 ("pro", "Experienced", "I know what a stop and a drawdown are. Skip the primers."))},
    {"key": "trader_type", "step": 2, "from_chat": True, "kind": "one",
     "writes": "profile:trader_type",
     "ask": "What kind of trader are you, or want to be?",
     "why": "Your agent uses this to pick timeframes and suggest sensible ideas.",
     "options": (("scalp", "Scalper", "Many quick trades, minutes at a time."),
                 ("day", "Day trader", "In and out within the session."),
                 ("swing", "Swing trader", "Holding for days to weeks."),
                 ("position", "Position trader", "Weeks to months, fewer decisions."),
                 ("algo", "Algo-curious", "I have ideas and want them tested properly."))},
    {"key": "venues", "step": 3, "from_chat": False, "kind": "many",
     "writes": "profile:venues",
     "ask": "Where would you like to trade?",
     "why": "Nothing is connected yet - you do that yourself on the Connections page, with "
            "your own login. Your agent never handles credentials.",
     "options": (("binance", "Binance", "Crypto spot and futures"),
                 ("fortell", "Fortell Finance", "Futures, prop evaluations, US stocks"),
                 ("later", "Decide later", "Paper trading works without a broker"))},
    {"key": "rules", "step": 4, "from_chat": False, "kind": "rules",
     "writes": "config:rules",
     "ask": "How strict should your agent be before an idea moves to pretend money?",
     "why": "An idea must clear all four of these in its test. You can change them later on "
            "the Desk, and moving one re-decides every strategy."},
    {"key": "risk_per_trade_usd", "step": 5, "from_chat": False, "kind": "money",
     "writes": "config:limits.max_risk_per_trade_usd",
     "ask": "How much are you willing to lose on a single trade?",
     "why": "Your agent will refuse to write strategies that risk more than this without asking."},
    {"key": "max_total_loss_usd", "step": 6, "from_chat": False, "kind": "money",
     "writes": "config:limits.max_total_loss_usd",
     "ask": "And if you lose this much in total, stop everything?",
     "why": "The floor. Trading cannot be switched on until you have chosen it: everything "
            "stops and open positions close once it is reached."},
)

#: What the profile remembers about the person. Everything else an answer touches is config,
#: because it decides what happens to money rather than how Claude talks.
PROFILE_FIELDS = tuple(q["key"] for q in ONBOARDING if q["writes"].startswith("profile:")) + ("notes",)

_BY_KEY = {q["key"]: q for q in ONBOARDING}


def profile() -> Dict[str, Any]:
    p = read_json("profile.json", {})
    return {"onboarded": bool(p.get("onboarded_at")), **p}


def set_profile(**fields) -> Dict[str, Any]:
    unknown = set(fields) - set(PROFILE_FIELDS)
    if unknown:
        raise ValueError(f"unknown profile field(s): {', '.join(sorted(unknown))}. "
                         f"Known: {', '.join(PROFILE_FIELDS)}")
    p = read_json("profile.json", {})
    p.update({k: v for k, v in fields.items() if v is not None})
    p.setdefault("onboarded_at", int(time.time()))
    write_json("profile.json", p)
    return profile()


def answer(key: str, value: Any, from_dashboard: bool = False) -> Dict[str, Any]:
    """Record one onboarding answer, wherever it belongs.

    The caller does not need to know whether a question shapes the conversation or the
    money: it hands over the answer and this routes it. That is what keeps the chat and the
    dashboard in step without either of them knowing the layout of the other's store.

    An answer that is a hard limit (risk per trade, the loss floor) from anywhere but the
    dashboard passes the same gate as ``opentradingagents limits --set``
    (``limits_loosening_reason``), with no exception: a valid value that only tightens,
    journalled as ``limits_set``. A first floor is refused there as ``limits --set`` refuses
    it: it is set in the dashboard while connecting. The dashboard, where the user is and
    which confirms the change, passes ``from_dashboard=True`` and may set or loosen it. A
    refused answer writes nothing and is not marked answered."""
    q = _BY_KEY.get(key)
    if q is None:
        raise ValueError(f"unknown onboarding question {key!r}. "
                         f"Known: {', '.join(_BY_KEY)}")
    value = _check(q, value)
    target, _, path = q["writes"].partition(":")
    if target == "profile":
        set_profile(**{key: value})
    elif key == "rules":
        for k, v in value.items():
            set_rule(k, v)
    elif path.startswith("limits.") and not from_dashboard:
        _answer_limit(path.split(".", 1)[1], value)
    else:
        set_config_path(path, value)
    _mark_answered(key)
    return onboarding()


def _answer_limit(key: str, value: Any) -> None:
    """A hard limit answered outside the dashboard: checked like ``limits --set``, then
    written and journalled the same way. Raises ValueError and writes nothing if refused."""
    from . import risk, trader   # here, not at the top: both import this module
    value = risk.validate_limit(key, value)
    refusal = limits_loosening_reason({key: value}, load_config()["limits"])
    if refusal:
        raise ValueError(refusal)
    set_limit(key, value)
    trader._journal("limits_set", changed={key: value}, **agent_tags())   # who asked, as limits --set


def _mark_answered(key: str) -> None:
    """Remember that this question was answered, rather than guessing from the value.

    Inferring it from "differs from the shipped default" looks tidy and is wrong: someone
    who wants exactly the number this ships with would be asked again every session, and
    told their decision was never made."""
    p = read_json("profile.json", {})
    done = [k for k in p.get("answered", []) if k != key]
    p["answered"] = done + [key]
    p.setdefault("onboarded_at", int(time.time()))
    write_json("profile.json", p)


def _check(q: Dict, value: Any) -> Any:
    kind = q["kind"]
    if kind == "one":
        allowed = [o[0] for o in q["options"]]
        if value not in allowed:
            raise ValueError(f"{q['key']} must be one of: {', '.join(allowed)}")
        return value
    if kind == "many":
        allowed = [o[0] for o in q["options"]]
        if isinstance(value, str):
            value = [v.strip() for v in value.split(",") if v.strip()]
        if not isinstance(value, list) or not value:
            raise ValueError(f"{q['key']} must be a list, e.g. binance,fortell")
        bad = [v for v in value if v not in allowed]
        if bad:
            raise ValueError(f"{q['key']}: unknown {', '.join(bad)}. Choose from: {', '.join(allowed)}")
        return value
    if kind == "money":
        try:
            value = float(value)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{q['key']} must be an amount in dollars") from e
        if not math.isfinite(value):
            raise ValueError(f"{q['key']} must be a finite amount in dollars, not {value}")
        if value <= 0:
            raise ValueError(f"{q['key']} must be more than zero")
        return value
    if kind == "rules":
        if not isinstance(value, dict) or not value:
            raise ValueError("rules must be given as a mapping, e.g. sharpe_min=1.2")
        bad = set(value) - set(DEFAULT_CONFIG["rules"])
        if bad:
            raise ValueError(f"unknown rule(s): {', '.join(sorted(bad))}")
        # None means "leave this rule off" (deflated_sharpe_min ships unset); keep it as None
        # rather than coercing, so an opt-in rule can be turned back off.
        return {k: (None if v is None else float(v)) for k, v in value.items()}
    raise ValueError(f"unknown question kind {kind!r}")


def onboarding() -> Dict[str, Any]:
    """The six questions, what has been answered, and what is still missing.

    A returning user must never be interviewed twice, so this says plainly which questions
    still have no answer -- those are the only ones worth asking again."""
    cfg = load_config()
    prof = read_json("profile.json", {})
    answered = set(prof.get("answered", []))
    questions, answers, missing = [], {}, []
    for q in ONBOARDING:
        target, _, path = q["writes"].partition(":")
        if target == "profile":
            got = prof.get(q["key"])
        elif q["key"] == "rules":
            got = cfg["rules"]
        else:
            got = _config_path(cfg, path)
        answers[q["key"]] = got
        if q["key"] not in answered:
            missing.append(q["key"])
        questions.append({k: v for k, v in q.items()})
    return {"onboarded": not missing, "questions": questions, "answers": answers,
            "missing": missing, "steps": max(q["step"] for q in ONBOARDING)}


def _config_path(cfg: Dict, path: str) -> Any:
    node: Any = cfg
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def set_config_path(path: str, value) -> Dict[str, Any]:
    """Change one value in config.yaml by dotted path, keeping everything else."""
    p = config_path()
    user = (yaml.safe_load(p.read_text()) if p.exists() else {}) or {}
    node = user
    parts = path.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    # Written whole, then swapped in: a running engine re-reads this before every order, and
    # a half-written file would read as "no limits" -- the shipped defaults.
    tmp = p.with_suffix(".tmp")
    tmp.write_text("# opentradingagents config. Hard limits here override every strategy.\n"
                   + yaml.safe_dump(_deep_merge(DEFAULT_CONFIG, user), sort_keys=False))
    tmp.replace(p)
    return load_config()


def set_limit(key: str, value) -> Dict[str, Any]:
    """Change one hard limit in config.yaml, keeping the user's other edits and comments out
    of harm's way by rewriting the file from the merged config.

    Rejects a non-finite or negative number whichever path writes it (CLI or dashboard), so a
    value the risk check would read as "no limit" (NaN, Infinity) or as its magnitude (a
    negative) can never be stored. This is a value check, not a direction check: the dashboard
    may still loosen a limit, it just may not store nonsense. ``None`` is allowed (the floor
    before it is set), and 0 is allowed (the strictest value, never "unlimited")."""
    if _is_number(value):
        if not math.isfinite(value):
            raise ValueError(f"{key} must be a finite amount, not {value}")
        if value < 0:
            raise ValueError(f"{key} must be zero or more, not {_fmt_amount(value)}")
    return _set_section("limits", key, value)


def set_rule(key: str, value) -> Dict[str, Any]:
    """Change one pass rule. Moving one re-decides every strategy's verdict, which is the
    point: the rules are settings, not a readout."""
    return _set_section("rules", key, value)


def _set_section(section: str, key: str, value) -> Dict[str, Any]:
    return set_config_path(f"{section}.{key}", value)


# ---------------------------------------------------------------- JSON helpers

def read_json(name: str, default: Any) -> Any:
    p = home() / name
    if not p.exists():
        return default
    return json.loads(p.read_text())


def write_json(name: str, data: Any) -> None:
    p = home() / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    tmp.replace(p)


try:
    import fcntl   # one writer at a time across processes: the command line and the dashboard
except ImportError:  # Windows: one writer at a time inside this process only
    fcntl = None  # type: ignore

_exclusive_guard = threading.Lock()
_exclusive_locks: Dict[str, threading.RLock] = {}
_exclusive_depth = threading.local()


@contextmanager
def exclusive(name: str) -> Iterator[None]:
    """Hold ``<home>/<name>.lock`` for a read-modify-write of a file both the dashboard and the
    command line write (deployments.json and the locked copies of strategies). Re-entrant in one
    thread, so a door that calls another door does not wait on itself."""
    key = str(home() / name)
    with _exclusive_guard:
        rl = _exclusive_locks.setdefault(key, threading.RLock())
    with rl:
        held = getattr(_exclusive_depth, "keys", None)
        if held is None:
            held = _exclusive_depth.keys = {}
        if held.get(key):
            held[key] += 1
            try:
                yield
            finally:
                held[key] -= 1
            return
        with open(home() / (name + ".lock"), "a") as f:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX)
            held[key] = 1
            try:
                yield
            finally:
                held[key] = 0   # closing the file lets the lock go


@contextmanager
def lock(name: str = "lock") -> Iterator[None]:
    """A lock file so two processes never write the same thing at once.

    The default ``lock`` is the trading lock, so two agent runs never trade at the same time.
    Pass a ``name`` for an independent lock (for example ``lessons.lock``) that must not
    contend with trading but wants the same cross-platform, stale-safe mechanism."""
    p = home() / name
    deadline = time.time() + 30
    while True:
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - p.stat().st_mtime > 120:  # stale lock
                    p.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() > deadline:
                raise RuntimeError(f"another opentradingagents run holds {p}")
            time.sleep(0.2)
    try:
        yield
    finally:
        try:
            p.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------- journal

def journal(event: str, **fields: Any) -> dict:
    entry = {"at": int(time.time()), "event": event, **fields}
    with open(home() / "journal.jsonl", "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


# ----------------------------------------------------------- agent attribution

#: The file in OPENTRADINGAGENTS_HOME that holds the saved agent label (``agent --set``).
AGENT_NAME_FILE = "agent"
#: Labels an agent may never claim, because each already means something the display trusts:
#: "dashboard" is a change the user made with their own hand, "cli" is an unmarked shell, and
#: "unknown" is a missing source, and "you" is how a lesson you wrote yourself is signed. Matched
#: case-insensitively. A label is only a tag and grants
#: no right, so letting one of these through would let a tag read as one of those.
RESERVED_AGENT_NAMES = frozenset({"dashboard", "cli", "unknown", "you"})
#: A short, plain label: a letter or digit first, then letters, digits, dash, dot, underscore,
#: up to 32 characters. No spaces, no slashes, nothing that could read as a path or a key.
_AGENT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def valid_agent_name(name: Optional[str]) -> Optional[str]:
    """The cleaned agent label, or ``None`` when it is not a usable one. A usable label is short
    and plain (letters, digits, dash, dot, underscore) and is never a reserved word. It is only a
    tag for the journal: it must never grant a right, and must never be able to read as a
    privileged source such as "dashboard"."""
    name = (name or "").strip()
    if not _AGENT_NAME_RE.match(name):
        return None
    if name.lower() in RESERVED_AGENT_NAMES:
        return None
    return name


def saved_agent_name() -> str:
    """The agent label saved with ``opentradingagents agent --set``, or "" if none is saved. A
    saved value that is not a valid label (hand-edited, or a now-reserved word) is ignored, never
    trusted, so a stale file can never credit an action to something it should not."""
    try:
        raw = (home() / AGENT_NAME_FILE).read_text().strip()
    except (FileNotFoundError, OSError):
        return ""
    return valid_agent_name(raw) or ""


def set_saved_agent_name(name: str) -> str:
    """Save the agent label, after validating it. Raises ``ValueError`` on a bad or reserved name."""
    clean = valid_agent_name(name)
    if not clean:
        raise ValueError(
            f"{name!r} is not a usable agent name. Use letters, digits, dash, dot or underscore "
            f"(up to 32), and not a reserved word ({', '.join(sorted(RESERVED_AGENT_NAMES))}).")
    (home() / AGENT_NAME_FILE).write_text(clean + "\n")
    return clean


def clear_saved_agent_name() -> bool:
    """Remove the saved agent label. True if one was removed, False if none was saved."""
    try:
        (home() / AGENT_NAME_FILE).unlink()
        return True
    except FileNotFoundError:
        return False


def agent_source() -> str:
    """Which agent is driving the CLI, for the journal's ``source``. Any agent that can run commands
    on this computer can drive the desk, so an explicit OPENTRADINGAGENTS_AGENT always wins. Then a
    host marker we can confirm (CLAUDECODE=1 means Claude Code). Then the saved name, because an
    agent often runs each command in a fresh shell and loses an exported variable. When nothing
    says who is driving, the source is ``cli`` (shown as "Command line"), never a named agent.

    A label from the environment or the saved file is validated the same way a ``--set`` name is, so
    a reserved word such as "dashboard" can never read as the user's own hand, whichever way it
    arrives. (The legacy journal value "claude" is mapped to "claude-code" only when displaying.)"""
    return agent_source_detail()["source"]


def agent_source_detail() -> Dict[str, str]:
    """``agent_source()`` plus where it came from, for ``opentradingagents agent`` to show."""
    env = valid_agent_name(os.environ.get("OPENTRADINGAGENTS_AGENT"))
    if env:
        return {"source": env, "from": "OPENTRADINGAGENTS_AGENT"}
    if (os.environ.get("CLAUDECODE") or "").strip() == "1":
        return {"source": "claude-code", "from": "CLAUDECODE host marker"}
    saved = saved_agent_name()
    if saved:
        return {"source": saved, "from": f"saved name ({AGENT_NAME_FILE})"}
    return {"source": "cli", "from": "no agent marker"}


def agent_model() -> str:
    """The model the agent is running on, for the journal's optional ``model``. OPENTRADINGAGENTS_MODEL
    wins. As a fallback, Claude Code's host may export the model name in ANTHROPIC_MODEL; we read only
    that, never anything key-shaped. Empty when nothing reports a model, so the dashboard shows it only
    when the agent reports it. Only ever a model name, never a key."""
    explicit = (os.environ.get("OPENTRADINGAGENTS_MODEL") or "").strip()
    if explicit:
        return explicit
    if agent_source() == "claude-code":
        return (os.environ.get("ANTHROPIC_MODEL") or "").strip()
    return ""


def agent_tags() -> dict:
    """The agent attribution to stamp on a journalled action: always ``source``, plus ``model`` when
    the agent reports one. A convenience so call sites stay a single ``**state.agent_tags()``."""
    tags = {"source": agent_source()}
    model = agent_model()
    if model:
        tags["model"] = model
    return tags


# ---------------------------------------------------------------- runs

RUNS = "runs.jsonl"


def record_run(strategy: str, **fields: Any) -> dict:
    """Append one backtest to the history and return it, numbered per strategy.

    Append-only on purpose: the whole value of a run history is that try 2 can be compared
    with try 1 after try 3 disappointed. A result that can be overwritten is not a history,
    and ``backtest.json`` -- one file per strategy, rewritten every run -- is why comparing
    two tries was impossible before."""
    n = sum(1 for r in read_runs(strategy)) + 1
    entry = {"n": n, "strategy": strategy, "started_at": int(time.time()), **fields}
    with open(home() / RUNS, "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def read_runs(strategy: Optional[str] = None) -> List[dict]:
    p = home() / RUNS
    if not p.exists():
        return []
    runs = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    return [r for r in runs if strategy is None or r.get("strategy") == strategy]


# ---------------------------------------------------------------- share offer memory

SHARE = "share.json"


def share_prefs() -> Dict[str, Any]:
    """Whether to offer sharing a result, and which results have already been declined.

    ``never_ask`` turns the offer off entirely; ``declined`` lists the per-result keys a
    user has already said no to, so the same result is never offered twice."""
    p = read_json(SHARE, {})
    return {"never_ask": bool(p.get("never_ask", False)), "declined": list(p.get("declined", []))}


def set_never_ask(value: bool = True) -> Dict[str, Any]:
    p = share_prefs()
    p["never_ask"] = bool(value)
    write_json(SHARE, p)
    return p


def remember_share_decline(key: str) -> Dict[str, Any]:
    """Record a "no" for one result, so the agent does not offer to share it again."""
    p = share_prefs()
    if key not in p["declined"]:
        p["declined"].append(key)
    write_json(SHARE, p)
    return p


def should_offer_share(key: str) -> bool:
    """True when the agent may offer to share this result: the offer is on and this exact
    result has not already been declined."""
    p = share_prefs()
    return not p["never_ask"] and key not in p["declined"]


# ---------------------------------------------------------------- journal

def read_journal() -> List[dict]:
    p = home() / "journal.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
