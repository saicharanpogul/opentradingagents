"""Where a strategy is running: on pretend money, on real money, or both at once.

A deployment is one strategy on one market at one venue, in one of two modes::

    {"strategy": "donchian-breakout", "symbol": "BTCUSDT", "mode": "paper",
     "venue": null, "account": null, "since": 0}
    {"strategy": "donchian-breakout", "symbol": "BTCUSDT", "mode": "live",
     "venue": "fortell", "account": "Eval-01", "approval": "ask", "since": 0}

Paper needs no venue: it is simulated here, on the same live prices, so it costs nothing
and needs no exchange account.

**Going live adds a deployment, it never replaces the paper one.** That is the load-bearing
rule of the whole product. Paper keeps running underneath live forever, as a control group,
and the three tracks together say something no single one can:

* live behind paper      -> this venue is expensive: fees, slippage, latency, partial fills
* both behind the backtest -> the edge itself is decaying

Those need different fixes, and nothing can tell them apart without a paper run continuing
alongside. So there is no "stop paper": the way out of a strategy is to discard it.

**This file is the only record of what is being watched.** A paper deployment IS the watch:
there is no separate active set, because switching a strategy on to watch it and running it
on pretend money were always the same act described twice. ``watched()`` projects these rows
into what the live loop reads.

Three different things a user means by "stop", kept distinct because they are:

* **off** -- stop opening trades. The strategy keeps watching and deciding, and a position
  it already holds is still closed when it decides to exit. The live deployment stays, with
  its venue, which is what lets that exit reach the exchange.
* **discard** -- stop running this strategy at all. A real position it holds is left to its
  stop-loss at the exchange, because nothing is deciding for it any more.
* **the kill switch** -- close every position now. An emergency stop, not a pause.
"""
import threading
import time
from typing import Dict, List, Optional

from . import newsgate, state

FILE = "deployments.json"
MODES = ("paper", "live")
#: How a live deployment places orders. ``off`` keeps the venue but opens nothing new.
APPROVALS = ("off", "ask", "auto")

#: Who did it, stamped on every deployment journal entry. Each door is reached from the CLI and
#: from the dashboard, so the caller says which: the CLI passes ``state.agent_tags()`` (the agent,
#: or "cli"), the dashboard passes ``DASHBOARD``. We never guess it from the environment inside the
#: dashboard process, which may itself have been started by an agent. A missing ``tags`` stamps no
#: source, which reads as unknown and is never credited to anyone.
DASHBOARD: Dict[str, str] = {"source": "dashboard"}


def load() -> List[Dict]:
    return state.read_json(FILE, [])


def _save(items: List[Dict]) -> None:
    state.write_json(FILE, items)


def _same(a: Dict, b: Dict) -> bool:
    return all(a.get(k) == b.get(k) for k in ("strategy", "symbol", "mode", "venue", "account"))


def _by_user(tags: Optional[Dict]) -> bool:
    """Whether the user acted, at the dashboard. An action nobody put a name to is never theirs."""
    from . import switchoff
    return (tags or {}).get("source") == switchoff.USER_SOURCE


def _refuse_dropping_a_rule(rows: List[Dict], tags: Optional[Dict]) -> None:
    """Only the user may delete a live row that a switch-off rule covers (its own, or the
    config default it is counting against) or that its rule switched off: deleting it and
    making it again would come back without the switch-off, without its own rule, and with
    the count so far wiped. Raises for anyone else (the CLI)."""
    if _by_user(tags):
        return
    for d in rows:
        if d.get("mode") == "live" and (d.get("switched_off") or d.get("switch_off")
                                        or d.get("switch_off_seen")):
            what = "was switched off by its rule" if d.get("switched_off") else "has a switch-off rule"
            raise ValueError(f"{d['strategy']} on {d['symbol']} on {d.get('venue')} {what}; removing "
                             f"it is the user's decision, in the dashboard, not the CLI's")


def for_strategy(strategy: str, symbol: Optional[str] = None) -> List[Dict]:
    return [d for d in load()
            if d["strategy"] == strategy and (symbol is None or d["symbol"] == symbol.upper())]


def universe_refusal(strategy: str) -> str:
    """The plain reason a strategy that ranks markets against each other cannot be sent to
    paper or live, or asked for a signal: only its backtest exists so far."""
    return (f"{strategy} ranks markets against each other, and paper, live trading and signals "
            f"cannot run that kind of strategy yet. You can backtest it with --symbols.")


def send_to_paper(strategy: str, symbol: str, tags: Optional[Dict] = None) -> Dict:
    """Start forward-testing on live prices with pretend money. Nothing to connect, nothing
    at risk, so this asks the user for nothing.

    This is also what starts the strategy being watched: watching a strategy and running it
    on pretend money are the same act, so there is nothing else to switch on."""
    from . import spec
    s = spec.get(strategy)                      # validates the name
    if s.is_universe:
        raise ValueError(universe_refusal(strategy))
    if not s.built:
        raise ValueError(f"{strategy} is an idea with no code yet, so there is nothing to run. "
                         f"Ask Claude to write it first.")
    symbol = symbol.upper()
    want = {"strategy": strategy, "symbol": symbol, "mode": "paper", "venue": None, "account": None}
    items = load()
    found = next((d for d in items if _same(d, want)), None)
    if found:
        return found
    newsgate.hold(s.news_check, strategy, symbol, "paper")
    entry = {**want, "since": int(time.time())}
    items.append(entry)
    _save(items)
    state.journal("deployment", event_kind="paper", strategy=strategy, symbol=symbol, **(tags or {}))
    return entry


def go_live(strategy: str, symbol: str, venue: str, account: Optional[str] = None,
            approval: str = "ask", switch_off: Optional[Dict] = None, tags: Optional[Dict] = None) -> Dict:
    """Trade this strategy with real money on one venue, leaving paper running underneath.

    Every gate here already guards the trading engine; they are repeated at this door so a
    strategy cannot reach a venue through it that it could not reach through the engine.

    ``switch_off`` is an optional rule the user decided in advance (see ``switchoff``),
    stored on this deployment with its count starting now. Switching back on a deployment
    that its rule turned off starts that count again from now.

    Only the user, at the dashboard (``tags`` with source "dashboard"), may switch back on a deployment
    its rule turned off, or replace a rule in force with a looser one. From anywhere else (the
    CLI) a rule here may only be set where there was none or make the one in force stricter,
    and a stricter one keeps the count so far (``switchoff.set_rule`` holds the same line)."""
    from . import switchoff, trader
    symbol = symbol.upper()
    if approval not in ("ask", "auto"):
        raise ValueError("approval must be one of: ask, auto")
    rule = switchoff.validate(switch_off) if switch_off else {}
    if not for_strategy(strategy, symbol):
        raise ValueError(f"{strategy} has not been forward-tested on {symbol} yet. Send it to paper "
                         f"first and let it run; real money is not the place to find out.")
    conns = trader.Trader.__new__(trader.Trader).connections()
    if venue not in conns:
        raise ValueError(f"{venue!r} is not connected. Connect it in the dashboard first"
                         + (f" (connected: {', '.join(conns)})" if conns else ""))
    cfg = state.load_config()
    if cfg["limits"].get("max_total_loss_usd") is None:
        raise ValueError("decide how much you are willing to lose on this account in total before "
                         "trading. Everything stops and positions close once it is reached.")
    refused = _cannot_trail(strategy, venue, conns[venue], cfg)
    if refused:
        raise ValueError(refused)
    want = {"strategy": strategy, "symbol": symbol, "mode": "live", "venue": venue,
            "account": account}
    now = int(time.time())
    with _edit_lock:
        items = load()
        found = next((d for d in items if _same(d, want)), None)
        user = _by_user(tags)
        old: Dict = {}
        # Any live row of this strategy and market its rule switched off (this one, or one on
        # another connection or account) keeps the CLI from trading it anywhere.
        off = next((d for d in items if d["strategy"] == strategy and d["symbol"] == symbol
                    and d.get("mode") == "live" and d.get("switched_off")), None)
        if off and not user:
            raise ValueError(f"{strategy} on {symbol} was switched off by its rule on {off.get('venue')} "
                             f"({off['switched_off'].get('reason') or 'its switch-off rule fired'}). "
                             f"Switching it back on is the user's decision, in the dashboard, "
                             f"not the CLI's")
        if found:
            old, _, old_problems = switchoff.effective(found, state.load_config()["limits"])
            if rule and not user:
                if old_problems:
                    raise ValueError(f"the switch-off rule in force has a problem "
                                     f"({'; '.join(old_problems)}); {switchoff.USER_ONLY}")
                why = switchoff.loosening_reason(old, rule)
                if why:
                    raise ValueError(f"{why}; {switchoff.USER_ONLY}")
        if not found or found.get("approval") == "off":
            # Only when it starts trading. One already trading is not stopped by old news, and
            # switching it between ask and auto is not a new step.
            newsgate.hold(_news_check(strategy), strategy, symbol, "live")
        if found:
            found["approval"] = approval
            rearmed = switchoff.rearm(found, now)
        else:
            found = {**want, "approval": approval, "since": now}
            items.append(found)
            rearmed = False
        if rule:
            found["switch_off"] = rule
            found["switch_off_seen"] = {"source": "deployment", **rule}
            if user or rearmed or not switchoff.keeps_window(old, rule):
                found["switch_off_from"] = now
        _save(items)
    state.journal("deployment", event_kind="live", strategy=strategy, symbol=symbol,
                  venue=venue, account=account, approval=approval,
                  testnet=conns[venue].get("testnet"),
                  **({"switch_off": rule} if rule else {}),
                  **({"switch_off_rearmed": True} if rearmed else {}), **(tags or {}))
    return found


def _news_check(strategy: str) -> Dict:
    from . import spec
    return spec.get(strategy).news_check   # one that cannot be read is refused, never waved through


def _cannot_trail(strategy: str, venue: str, conn: Dict, cfg: Dict) -> Optional[str]:
    """Why this strategy cannot trade on this venue because of its trailing stop, or None.

    A trailing stop has to move AT THE VENUE: a stop only the engine knew about would not be
    there when the engine is not. So a strategy that trails is refused, with the reason, on a
    venue whose adapter cannot move a stop, rather than run there with a fixed stop and quietly
    behave unlike its backtest and paper track."""
    from . import adapters, exits, spec
    try:
        s = spec.get(strategy)
    except spec.SpecError:
        return None   # the other doors say what is wrong with the strategy itself
    if not exits.trailing(exits.effective(s, cfg)):
        return None
    try:
        if adapters.can_move_stop(conn):
            return None
    except adapters.AdapterError as e:
        return f"could not tell whether {venue} can move a stop ({e}), and {strategy} trails its stop"
    return (f"{strategy} trails its stop, and {venue} cannot move a stop on the exchange. Trade it on a "
            f"venue that can (Fortell, or a CCXT exchange), or switch its trailing stop off "
            f"(exits: {{trailing_stop: null}} in its strategy.md).")


def stop_live(strategy: str, symbol: str, venue: Optional[str] = None,
              tags: Optional[Dict] = None) -> List[Dict]:
    """Stop opening real trades. Paper carries on, because that is what makes the next live
    run comparable to this one.

    The deployment stays, switched off, rather than being deleted. Two reasons, and the
    first is not cosmetic: a position this engine already opened must still be closed when
    the strategy decides to exit, and the exit can only reach the exchange while the venue
    is still on record. The second is that the user will probably switch it back on."""
    symbol = symbol.upper()
    items = load()
    off = [d for d in items if d["strategy"] == strategy and d["symbol"] == symbol
           and d["mode"] == "live" and d.get("approval") != "off"
           and (venue is None or d["venue"] == venue)]
    if not off:
        raise ValueError(f"{strategy} is not trading real money on {symbol}")
    for d in off:
        d["approval"] = "off"
    _save(items)
    for d in off:
        state.journal("deployment", event_kind="stopped", strategy=strategy, symbol=symbol,
                      venue=d["venue"], account=d.get("account"), **(tags or {}))
    return off


def discard(strategy: str, symbol: Optional[str] = None, tags: Optional[Dict] = None) -> List[Dict]:
    """The only way out. Paper has no stop of its own -- an idea that is not worth running is
    discarded, which says something, where a quietly paused one says nothing. A live row with
    a switch-off rule, or switched off by one, is only discarded by the user (``tags``
    with source "dashboard")."""
    items = load()
    gone = for_strategy(strategy, symbol)
    if not gone:
        raise ValueError(f"{strategy} is not running"
                         + (f" on {symbol.upper()}" if symbol else ""))
    _refuse_dropping_a_rule(gone, tags)
    _save([d for d in items if d not in gone])
    state.journal("deployment", event_kind="discarded", strategy=strategy,
                  symbol=symbol.upper() if symbol else None, count=len(gone), **(tags or {}))
    return gone


#: The four steps, in order. ``discarded`` is off to one side: an idea deliberately dropped,
#: which is worth saying out loud -- finding out cheaply that something does not work is
#: most of what this is for.
STAGES = ("describe", "backtest", "paper", "live")


def stages() -> List[Dict]:
    """Every strategy that exists, and which step it is on. Derived, not stored: a strategy
    is in the paper step because it has a paper deployment, not because a field says so, so
    the strip can never disagree with what is actually running."""
    from . import spec
    runs: Dict[str, List[dict]] = {}
    for r in state.read_runs():
        runs.setdefault(r["strategy"], []).append(r)
    # One definition of what step a strategy is on, taken from summary(), so a venue
    # switched off cannot read as live here and as paper there.
    running = {r["strategy"]: r["stage"] for r in summary()}
    deps, checks = load(), newsgate.read()
    out = []
    for name, path in sorted(spec.discover().items()):
        s = spec.load_strategy(path)
        stage = running.get(name) or ("backtest" if name in runs else "describe")
        mine = runs.get(name, [])
        latest = max(mine, key=lambda r: r["n"]) if mine else None
        out.append({
            "strategy": name, "stage": stage, "built": s.built,
            "description": s.description, "timeframe": s.timeframe, "markets": s.markets,
            "universe": s.universe.get("kind"),
            "runs": len(mine),
            # the optional news check: who decides, and where each market stands on its next step
            "news_check": s.news_check or None, "news": newsgate.rows(s, mine, deps, checks),
            # what the run was actually tested on: an idea lists several markets, a run
            # tests one, and "passed" only means something for the one it tested
            "latest_run": {"n": latest["n"], "verdict": latest.get("verdict"),
                           "missed": latest.get("missed"), "says": latest.get("says"),
                           "metrics": latest.get("metrics"), "symbols": latest.get("symbols"),
                           "timeframe": latest.get("timeframe"),
                           "costs": latest.get("costs")} if latest else None,
        })
    return out


def summary() -> List[Dict]:
    """One row per strategy and market, with its paper track and every live venue -- the
    shape step 3 and step 4 both read, so they cannot disagree about what is running."""
    out: Dict[tuple, Dict] = {}
    for d in load():
        row = out.setdefault((d["strategy"], d["symbol"]),
                             {"strategy": d["strategy"], "symbol": d["symbol"],
                              "paper": None, "live": []})
        if d["mode"] == "paper":
            row["paper"] = d
        else:
            row["live"].append(d)
    for row in out.values():
        trading = [d for d in row["live"] if d.get("approval") != "off"]
        row["trading_on"] = [d["venue"] for d in trading]
        # A venue switched off is still on record -- the strategy is not live there.
        row["stage"] = "live" if trading else ("paper" if row["paper"] else "describe")
    return [out[k] for k in sorted(out)]


def watched() -> List[Dict]:
    """What the live loop watches, projected from the deployments.

    Every paper deployment is one watched pair. Each live deployment on that pair is one
    connection the strategy trades on, in its own mode: an entry may trade on several at once,
    at most one per connection. ``trades`` is the full list (connections switched off are kept
    on record so a held position's exit still reaches them); ``trade`` is the primary one, kept
    for older readers -- the first connection still trading, else the first on record.

    The engine keys positions by ``connection:symbol`` and sizes, checks and approves each
    connection independently, so one strategy runs on two venues without their trades touching.
    """
    out = []
    for row in summary():
        if not row["paper"]:
            continue
        trades = [{"connection": d["venue"], "mode": d.get("approval", "off"),
                   **({"account": d["account"]} if d.get("account") else {}),
                   **({"ai_filter": d["ai_filter"]} if d.get("ai_filter") else {})}
                  for d in row["live"] if d.get("venue")]
        trading = [t for t in trades if t["mode"] != "off"]
        primary = (trading or trades or [{"connection": None, "mode": "off"}])[0]
        out.append({
            "strategy": row["strategy"], "symbol": row["symbol"],
            "activated_at": row["paper"]["since"],
            "trade": {"connection": primary.get("connection"), "mode": primary.get("mode", "off")},
            "trades": trades,
        })
    return out


#: Removing a connection is a read-modify-write across two files (positions, approvals,
#: deployments). Hold this for the whole of it so a concurrent approve in the same process
#: cannot slip a freshly placed position in between the held-position check and the save.
_edit_lock = threading.RLock()


def remove_from_entry(strategy: str, symbol: str, venue: str,
                      tags: Optional[Dict] = None) -> List[Dict]:
    """Take one connection off a strategy's entry. Refused while that connection holds a
    position on this market -- a listed-but-off connection is what keeps a held position's
    exit reaching the exchange, so it may only be dropped once nothing is open there.

    The held-position check, cancelling any approval still waiting for this connection, and the
    save are one critical section. Without that, a request approved in the gap would open a
    position on a connection the entry no longer lists, and its exits would never reach it."""
    from . import trader
    symbol = symbol.upper()
    with _edit_lock:
        held = [p for p in trader.Trader.__new__(trader.Trader).positions().values()
                if p.get("connection") == venue and p.get("symbol") == symbol]
        if held:
            raise ValueError(f"{venue} still holds a position on {symbol}; close it first "
                             f"(or use the kill switch) before removing the connection")
        items = load()
        gone = [d for d in items if d["strategy"] == strategy and d["symbol"] == symbol
                and d["mode"] == "live" and d["venue"] == venue]
        if not gone:
            raise ValueError(f"{strategy} on {symbol} is not set up to trade on {venue}")
        _refuse_dropping_a_rule(gone, tags)
        # A request still waiting on this exact connection is cancelled as the connection goes,
        # so approving it afterwards can never open an orphan position.
        cancelled = trader.expire_pending_for(strategy, symbol, venue,
                                              reason="the connection was removed before you answered")
        _save([d for d in items if d not in gone])
    state.journal("deployment", event_kind="removed", strategy=strategy, symbol=symbol,
                  venue=venue, cancelled_approvals=cancelled, **(tags or {}))
    return gone
