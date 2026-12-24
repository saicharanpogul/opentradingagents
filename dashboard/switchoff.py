"""A switch-off rule for one live deployment, decided by the user in advance.

The user (never this tool) can say, for one strategy trading real money on one venue:

* ``max_drawdown_usd``: stop opening trades once its closed live trades have given back this
  many dollars from their best point (peak to trough of the running result, starting at 0);
* ``max_losing_streak``: stop after this many losing trades in a row;
* ``min_win_rate_pct`` with ``min_win_rate_after``: once it has closed at least that many
  trades, stop if fewer than this % of them were winners.

When a threshold is crossed the deployment is switched to **off**, exactly the off a user
picks by hand: no new entries, approvals still waiting for it are cancelled, and a position
it holds is still managed and exited by the strategy, with its stop left on the exchange.
Nothing is ever closed by this rule, and nothing is ever switched on by it.

There are no default numbers. Unset means no rule. A rule can be set on one deployment
(``switch_off`` on its row in deployments.json) or as a default for every live deployment
under ``limits`` in config.yaml (``switch_off_max_drawdown_usd`` and so on). A deployment
with its own rule uses only that rule; one without uses the default.

Only that deployment's own closed live trades count (same strategy, market and connection,
from the trade journal), and only those closed since the rule was set. The start of that
window, and the record of a rule that fired, live on the deployment row, so a restart picks
up where it left off. Checking twice is the same as checking once: a deployment that is
already off is never switched off again.

When the user switches a deployment that the rule turned off back on, counting starts again
from that moment, so the old trades cannot turn it straight back off.
"""
import math
import time
from typing import Dict, List, Optional, Tuple

from . import state

KEYS = ("max_drawdown_usd", "max_losing_streak", "min_win_rate_pct", "min_win_rate_after")
#: The same four as a default for every live deployment, under ``limits`` in config.yaml.
CONFIG_PREFIX = "switch_off_"
CONFIG_KEYS = tuple(CONFIG_PREFIX + k for k in KEYS)


# ------------------------------------------------------------------ validation

def _number(key: str, v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise ValueError(f"{key} must be a number, got {v!r}")
    return float(v)


def _count(key: str, v) -> int:
    f = _number(key, v)
    if f != int(f) or f < 1:
        raise ValueError(f"{key} must be a whole number of trades, 1 or more, got {v!r}")
    return int(f)


def _clean(rule: Dict) -> Tuple[Dict, List[str]]:
    """Check each threshold on its own. Returns the valid part and what was wrong with the
    rest, so a hand-edited config can be reported without being half-applied in silence."""
    if rule is None:
        return {}, []
    if not isinstance(rule, dict):
        return {}, ["a switch-off rule must be a mapping of thresholds"]
    out: Dict = {}
    problems: List[str] = []
    unknown = sorted(set(rule) - set(KEYS))
    if unknown:
        problems.append(f"unknown threshold(s): {', '.join(unknown)}. Known: {', '.join(KEYS)}")
    for key in KEYS:
        v = rule.get(key)
        if v is None:
            continue
        try:
            if key == "max_drawdown_usd":
                f = _number(key, v)
                if f <= 0:
                    raise ValueError(f"{key} must be more than zero, got {v!r}")
                out[key] = f
            elif key == "min_win_rate_pct":
                f = _number(key, v)
                if not 0 < f <= 100:
                    raise ValueError(f"{key} must be a percentage above 0 and at most 100, got {v!r}")
                out[key] = f
            else:
                out[key] = _count(key, v)
        except ValueError as e:
            problems.append(str(e))
    if ("min_win_rate_pct" in out) != ("min_win_rate_after" in out):
        problems.append("min_win_rate_pct and min_win_rate_after go together: the win rate is "
                        "only judged after a number of trades you choose")
        out.pop("min_win_rate_pct", None)
        out.pop("min_win_rate_after", None)
    return {k: out[k] for k in KEYS if k in out}, problems


def validate(rule: Dict) -> Dict:
    """The rule with every threshold checked, or ValueError naming what is wrong. An empty
    result means no rule. ``None`` for a threshold means unset."""
    clean, problems = _clean(rule)
    if problems:
        raise ValueError("; ".join(problems))
    return clean


def defaults(limits: Dict) -> Dict:
    """The default rule as written under ``limits`` in config.yaml (unvalidated)."""
    return {k: limits.get(CONFIG_PREFIX + k) for k in KEYS if limits.get(CONFIG_PREFIX + k) is not None}


def validate_limits(limits: Dict) -> None:
    """Refuse a set of limits whose default switch-off rule is not valid."""
    clean, problems = _clean(defaults(limits))
    if problems:
        raise ValueError("switch-off default: " + "; ".join(problems))


def effective(row: Dict, limits: Dict) -> Tuple[Dict, Optional[str], List[str]]:
    """(rule, where it came from, problems) for one live deployment row. A deployment's own
    rule replaces the default entirely; with neither, the rule is empty and does nothing."""
    own = row.get("switch_off")
    if own:
        rule, problems = _clean(own)
        return rule, "deployment", problems
    rule, problems = _clean(defaults(limits or {}))
    return rule, ("config" if rule else None), problems


def describe(rule: Dict) -> str:
    """A short line for a person: 'drawdown $50 · 4 losses in a row · win rate under 35% after 20 trades'."""
    parts = []
    if "max_drawdown_usd" in rule:
        parts.append(f"drawdown ${rule['max_drawdown_usd']:,.2f}")
    if "max_losing_streak" in rule:
        parts.append(f"{rule['max_losing_streak']} losses in a row")
    if "min_win_rate_pct" in rule:
        parts.append(f"win rate under {rule['min_win_rate_pct']:g}% after {rule['min_win_rate_after']} trades")
    return " · ".join(parts)


#: Who may loosen a rule. Only the user, at the dashboard: an agent driving the CLI (source
#: "claude") may set a rule where there was none, or make one stricter, never the reverse.
USER_SOURCE = "dashboard"
USER_ONLY = "that is the user's decision, not the CLI's"


def _rule_of(seen: Optional[Dict]) -> Dict:
    """The thresholds of a ``switch_off_seen`` record, without its ``source``."""
    return {k: seen[k] for k in KEYS if k in (seen or {})}


def loosening_reason(old: Dict, new: Dict) -> Optional[str]:
    """None when ``new`` switches a strategy off at least as soon as ``old`` does, threshold by
    threshold; else one plain sentence naming the first loosening. Both are clean rules (as
    ``validate`` returns them). A threshold only ``new`` has is stricter. Removing one, a
    larger drawdown, streak or trade count, or a lower minimum win rate is looser."""
    for key in KEYS:
        if key not in old:
            continue
        if key not in new:
            return f"removing {key} (it is {old[key]:g} now) loosens the switch-off rule"
        if key == "min_win_rate_pct":
            if new[key] < old[key]:
                return f"lowering {key} from {old[key]:g} to {new[key]:g} loosens the switch-off rule"
        elif new[key] > old[key]:
            return f"raising {key} from {old[key]:g} to {new[key]:g} loosens the switch-off rule"
    return None


def keeps_window(old: Dict, new: Dict) -> bool:
    """Whether a rule change keeps the count it has so far. A rule at least as strict as one
    already in force keeps it: resetting would wipe the losses already counted, which
    loosens the rule in effect. A rule where there was none starts counting now."""
    return bool(old) and loosening_reason(old, new) is None


# ------------------------------------------------------------------ counting

def _closed_trades() -> List[Dict]:
    """Every ``closed`` entry in the trade journal, oldest first. A line cut off by a crash is
    skipped, as everywhere else: it must not refuse every entry from then on."""
    from . import trader
    return [e for e in trader._journal_rows()[0] if e["event"] == "closed"]


def window_start(row: Dict) -> int:
    """Trades closed at or after this second count: the later of going live and the rule
    being set (or re-armed)."""
    return max(int(row.get("since") or 0), int(row.get("switch_off_from") or 0))


def own_trades(row: Dict, closed: List[Dict]) -> List[Dict]:
    """This deployment's own closed live trades in its window: same strategy, same market,
    same connection. A trade with no known result cannot be counted either way."""
    start = window_start(row)
    sym = (row.get("symbol") or "").upper()
    return [e for e in closed
            if e.get("strategy") == row.get("strategy") and (e.get("symbol") or "").upper() == sym
            and e.get("connection") == row.get("venue") and int(e.get("at") or 0) >= start
            and isinstance(e.get("pnl"), (int, float)) and not isinstance(e.get("pnl"), bool)
            and math.isfinite(e["pnl"])]


def stats(pnls: List[float]) -> Dict:
    """Drawdown, losing streaks and win rate of a run of trade results, in order."""
    total = peak = 0.0
    dd = 0.0
    streak = longest = wins = losses = 0
    for p in pnls:
        total += p
        peak = max(peak, total)
        dd = max(dd, peak - total)
        if p < 0:
            losses += 1
            streak += 1
            longest = max(longest, streak)
        else:
            if p > 0:
                wins += 1
            streak = 0
    n = len(pnls)
    return {"trades": n, "wins": wins, "losses": losses, "pnl_usd": round(total, 2),
            "drawdown_usd": round(dd, 2), "losing_streak": streak, "longest_losing_streak": longest,
            "win_rate_pct": round(wins / n * 100, 2) if n else None}


def breach(rule: Dict, st: Dict) -> Optional[str]:
    """Why this rule says stop, in plain words, or None. Every threshold crossed is named."""
    why = []
    lim = rule.get("max_drawdown_usd")
    if lim is not None and st["drawdown_usd"] >= lim:
        why.append(f"live drawdown ${st['drawdown_usd']:,.2f} reached your limit of ${lim:,.2f}")
    lim = rule.get("max_losing_streak")
    if lim is not None and st["longest_losing_streak"] >= lim:
        why.append(f"{st['longest_losing_streak']} losing trades in a row reached your limit of {lim}")
    pct, after = rule.get("min_win_rate_pct"), rule.get("min_win_rate_after")
    if pct is not None and after is not None and st["trades"] >= after and st["win_rate_pct"] < pct:
        why.append(f"win rate {st['win_rate_pct']:g}% over {st['trades']} trades is under your "
                   f"minimum of {pct:g}% (judged from {after} trades)")
    return "; ".join(why) or None


# ------------------------------------------------------------------ the check

def _matches(row: Dict, strategy: Optional[str], symbol: Optional[str], connection: Optional[str]) -> bool:
    return (row.get("mode") == "live"
            and (strategy is None or row.get("strategy") == strategy)
            and (symbol is None or (row.get("symbol") or "").upper() == symbol.upper())
            and (connection is None or row.get("venue") == connection))


def _seen(rule: Dict, source: Optional[str]) -> Optional[Dict]:
    return {"source": source, **rule} if rule else None


def check(strategy: Optional[str] = None, symbol: Optional[str] = None,
          connection: Optional[str] = None, now: Optional[float] = None,
          reset_on_change: bool = False) -> List[Dict]:
    """Apply every switch-off rule (or only those matching the filter). Returns the trade
    journal entries of the deployments it switched off just now; empty when nothing fired.

    A rule seen for the first time (a new config default, say) starts its count now. A changed
    rule keeps the count it has when it is at least as strict as the one before (see
    ``keeps_window``), unless ``reset_on_change`` (the user changed it at the dashboard). A
    deployment already off is left alone, which is what makes this safe to call as often as
    you like."""
    from . import deployments, trader
    now = int(now or time.time())
    fired: List[Dict] = []
    with deployments._edit_lock:
        items = deployments.load()
        rows = [d for d in items if _matches(d, strategy, symbol, connection)]
        if not rows:
            return []
        limits = state.load_config()["limits"]
        closed: Optional[List[Dict]] = None
        changed = False
        for d in rows:
            rule, source, _ = effective(d, limits)
            seen = _seen(rule, source)
            if d.get("switch_off_seen") != seen:
                # The rule this deployment answers to changed (set, edited, cleared, or a new
                # default). Count only what closes from now on.
                if seen:
                    keep = not reset_on_change and keeps_window(_rule_of(d.get("switch_off_seen")), rule)
                    d["switch_off_seen"] = seen
                    if not keep:
                        d["switch_off_from"] = now
                else:
                    d.pop("switch_off_seen", None)
                changed = True
                continue
            if not rule or d.get("approval", "off") == "off":
                continue
            if closed is None:
                closed = _closed_trades()
            st = stats([e["pnl"] for e in own_trades(d, closed)])
            why = breach(rule, st)
            if not why:
                continue
            d["approval"] = "off"
            d["switched_off"] = {"at": now, "reason": why, "rule": rule, "source": source, "stats": st,
                                 "counted_from": window_start(d)}
            changed = True
            fired.append(d)
        if changed:
            deployments._save(items)
    events = []
    for d in fired:
        # Off means no new entries: a request still waiting to be approved is one, so it goes.
        cancelled = trader.expire_pending_for(d["strategy"], d["symbol"], d["venue"],
                                              reason="the strategy was switched off by your rule")
        state.journal("deployment", event_kind="stopped", strategy=d["strategy"], symbol=d["symbol"],
                      venue=d["venue"], account=d.get("account"), source="switch_off_rule",
                      reason=d["switched_off"]["reason"])
        events.append(trader._journal(
            "switched_off", strategy=d["strategy"], symbol=d["symbol"], connection=d["venue"],
            account=d.get("account"), reason=d["switched_off"]["reason"], rule=d["switched_off"]["rule"],
            rule_source=d["switched_off"]["source"], stats=d["switched_off"]["stats"],
            cancelled_approvals=cancelled, source="rule"))
    return events


def switched_off_by_rule(strategy: str, symbol: str, connection: str) -> Optional[str]:
    """The reason, when this deployment is off because its rule fired; else None."""
    from . import deployments
    for d in deployments.load():
        if _matches(d, strategy, symbol, connection) and d.get("approval") == "off" and d.get("switched_off"):
            return d["switched_off"].get("reason") or "its switch-off rule fired"
    return None


# ------------------------------------------------------------------ setting it

def _find_live(items: List[Dict], strategy: str, symbol: str, connection: Optional[str]) -> Dict:
    rows = [d for d in items if _matches(d, strategy, symbol, connection)]
    if not rows:
        raise ValueError(f"{strategy} is not set up to trade real money on {symbol.upper()}"
                         + (f" on {connection}" if connection else "")
                         + ". A switch-off rule belongs to a live deployment; for every one at "
                           "once, set the default with `limits --set switch_off_...`")
    if len(rows) > 1:
        raise ValueError(f"{strategy} on {symbol.upper()} trades on {', '.join(d['venue'] for d in rows)}: "
                         f"say which with --connection")
    return rows[0]


def set_rule(strategy: str, symbol: str, connection: Optional[str], changes: Dict,
             source: str = "claude", clear: bool = False) -> Dict:
    """Set (merge ``changes`` into) or clear one live deployment's own rule. A threshold set to
    None is removed. Never switches anything on.

    Only the user, at the dashboard (``source`` "dashboard"), may loosen: clear the rule,
    remove a threshold or move one the looser way. Any other source (the CLI) may set a rule
    or make the one in force stricter, compared with the rule in force now (its own, or the
    config default it follows). From the dashboard the count starts again now; a stricter
    change from anywhere else keeps the count so far (see ``keeps_window``)."""
    from . import deployments, trader
    now = int(time.time())
    user = source == USER_SOURCE
    if clear and not user:
        raise ValueError(f"clearing a switch-off rule loosens it; {USER_ONLY}")
    with deployments._edit_lock:
        items = deployments.load()
        d = _find_live(items, strategy, symbol, connection)
        limits = state.load_config()["limits"]
        old, _, old_problems = effective(d, limits)
        if clear:
            rule = {}
        else:
            merged = {**(d.get("switch_off") or {}), **(changes or {})}
            rule = validate(merged)
            if not rule:
                raise ValueError("give at least one threshold, e.g. --set max_losing_streak=4 "
                                 "(removing the whole rule is the user's decision)")
        after = {**d, "switch_off": rule} if rule else {k: v for k, v in d.items() if k != "switch_off"}
        eff, src, _ = effective(after, limits)
        if not user:
            if old_problems:
                # what is in force cannot be read whole, so a tighter value cannot be told
                # from a looser one
                raise ValueError(f"the switch-off rule in force has a problem "
                                 f"({'; '.join(old_problems)}); {USER_ONLY}")
            why = loosening_reason(old, eff)
            if why:
                raise ValueError(f"{why}; {USER_ONLY}")
        if rule:
            d["switch_off"] = rule
        else:
            d.pop("switch_off", None)
        seen = _seen(eff, src)
        if seen:
            d["switch_off_seen"] = seen
        else:
            d.pop("switch_off_seen", None)
        if user or not keeps_window(old, eff):
            d["switch_off_from"] = now
        deployments._save(items)
    trader._journal("switch_off_rule", strategy=strategy, symbol=symbol.upper(), connection=d["venue"],
                    rule=rule or None, cleared=bool(clear), source=source)
    return status_for(d)


def sync_defaults(source: str = "claude") -> None:
    """Record the rule a config change just set or moved on every deployment it covers.
    Called right after the defaults are written, so no trade slips in before it is noticed.
    A new rule counts from now. A changed one counts from now when the user changed it at
    the dashboard; from anywhere else it is at least as strict (the CLI only tightens) and
    keeps the count so far."""
    check(now=time.time(), reset_on_change=source == USER_SOURCE)


def rearm(row: Dict, now: Optional[float] = None) -> bool:
    """Called when the user switches a deployment back on. If its rule had switched it off,
    the count starts again now. Returns whether it did. The caller saves the row."""
    if not row.get("switched_off"):
        return False
    row["switch_off_last"] = row.pop("switched_off")
    row["switch_off_from"] = int(now or time.time())
    return True


# ------------------------------------------------------------------ showing it

def status_for(row: Dict, limits: Optional[Dict] = None, closed: Optional[List[Dict]] = None) -> Optional[Dict]:
    """What one live deployment's rule is, where it came from, how it stands, and why it fired."""
    limits = state.load_config()["limits"] if limits is None else limits
    rule, source, problems = effective(row, limits)
    if not rule and not problems and not row.get("switched_off"):
        return None
    closed = _closed_trades() if closed is None else closed
    st = stats([e["pnl"] for e in own_trades(row, closed)])
    return {"rule": rule, "source": source, "says": describe(rule), "counting_from": window_start(row),
            "now": st, "switched_off": row.get("switched_off"), "problems": problems}


def overview() -> List[Dict]:
    """Every live deployment that has a rule (or was switched off by one)."""
    from . import deployments
    items = [d for d in deployments.load() if d.get("mode") == "live"]
    limits = state.load_config()["limits"]
    if not items or not (defaults(limits) or any(d.get("switch_off") or d.get("switched_off") for d in items)):
        return []
    closed = _closed_trades()
    out = []
    for d in items:
        st = status_for(d, limits, closed)
        if st:
            out.append({"strategy": d["strategy"], "symbol": d["symbol"], "connection": d.get("venue"),
                        "mode": d.get("approval", "off"), **st})
    return out


def annotate(summary_rows: List[Dict]) -> List[Dict]:
    """Add ``switch_off_status`` to each live entry of ``deployments.summary()`` rows."""
    limits = state.load_config()["limits"]
    lives = [l for r in summary_rows for l in r.get("live", [])]
    if not lives or not (defaults(limits) or any(l.get("switch_off") or l.get("switched_off") for l in lives)):
        return summary_rows
    closed = _closed_trades()
    for l in lives:
        l["switch_off_status"] = status_for(l, limits, closed)
    return summary_rows
