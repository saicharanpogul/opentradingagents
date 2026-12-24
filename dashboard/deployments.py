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

from . import newsgate, state, versions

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
    on pretend money are the same act, so there is nothing else to switch on.

    Its rules are copied first (``versions.save``) and the row stores their id, so an edit to
    the files later does not reach this row until it is switched. A copy that cannot be saved (a
    full disk) refuses the start before anything is written."""
    from . import spec
    s = spec.get(strategy)                      # validates the name
    if s.is_universe:
        raise ValueError(universe_refusal(strategy))
    if not s.built:
        raise ValueError(f"{strategy} is an idea with no code yet, so there is nothing to run. "
                         f"Ask Claude to write it first.")
    symbol = symbol.upper()
    want = {"strategy": strategy, "symbol": symbol, "mode": "paper", "venue": None, "account": None}
    with versions.edit_lock():
        items = load()
        found = next((d for d in items if _same(d, want)), None)
        if found:
            return found
        newsgate.hold(s.news_check, strategy, symbol, "paper")
        try:
            fp = versions.save(s)
        except OSError as e:
            raise ValueError(f"{strategy} was not started: its rules could not be saved ({e}). "
                             f"Nothing was started; free some disk space and try again.") from e
        now = int(time.time())
        entry = {**want, "since": now, **versions.lock_fields(fp, "start", now)}
        items.append(entry)
        _save(items)
    state.journal("deployment", event_kind="paper", strategy=strategy, symbol=symbol,
                  fingerprint=entry["fingerprint"], **(tags or {}))
    return entry


def go_live(strategy: str, symbol: str, venue: str, account: Optional[str] = None,
            approval: str = "ask", tags: Optional[Dict] = None, checked: Optional[str] = None) -> Dict:
    """Trade this strategy with real money on one venue, leaving paper running underneath.

    ``checked`` is the version whose paper record was just checked (``paper.check_ready``): a new
    live row that would start on another one, because paper was switched meanwhile, is refused.

    Every gate here already guards the trading engine; they are repeated at this door so a
    strategy cannot reach a venue through it that it could not reach through the engine."""
    from . import trader
    symbol = symbol.upper()
    if approval not in ("ask", "auto"):
        raise ValueError("approval must be one of: ask, auto")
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
    want = {"strategy": strategy, "symbol": symbol, "mode": "live", "venue": venue,
            "account": account}
    with versions.edit_lock():
        items = load()
        found = next((d for d in items if _same(d, want)), None)
        # What was tested is what trades: a new live row runs the version its paper row runs,
        # the one the paper record is the forward test of, whatever the files say now. A row
        # already on record keeps its own version (switching it on again is not a new version).
        tested = None
        if not found:
            tested = _paper_version(strategy, symbol, cfg)
            if checked and tested.fingerprint != checked:
                raise ValueError(f"{strategy} on {symbol} was switched to another version while it was being "
                                 f"checked. Nothing was started; try again.")
        runs = tested if tested is not None else versions.for_row(found, cfg)["strategy"]
        refused = _cannot_trail(strategy, venue, conns[venue], cfg, s=runs)
        if refused:
            raise ValueError(refused)
        if not found or found.get("approval") == "off":
            # Only when it starts trading. One already trading is not stopped by old news, and
            # switching it between ask and auto is not a new step.
            newsgate.hold(_news_check(strategy), strategy, symbol, "live")
        if found:
            found["approval"] = approval
        else:
            now = int(time.time())
            found = {**want, "approval": approval, "since": now,
                     **versions.lock_fields(tested.fingerprint, "start", now)}
            items.append(found)
        _save(items)
    state.journal("deployment", event_kind="live", strategy=strategy, symbol=symbol,
                  venue=venue, account=account, approval=approval, fingerprint=found.get("fingerprint"),
                  testnet=conns[venue].get("testnet"), **(tags or {}))
    return found


def _paper_version(strategy: str, symbol: str, cfg: Dict):
    """The strategy its paper row runs, for a new live row to lock to. Refused, with the reason,
    when that copy cannot be used: real money is not started from rules nobody can check."""
    paper_row = versions.row_for(strategy, symbol, "paper")
    if paper_row is None:
        raise ValueError(f"{strategy} has not been forward-tested on {symbol} yet. Send it to paper first.")
    r = versions.for_row(paper_row, cfg)
    if r["strategy"] is None or not r["fingerprint"]:
        raise ValueError(f"{strategy} on {symbol} cannot go live: {r['problem']}. See "
                         f"`opentradingagents version-diff {strategy} --symbol {symbol}`.")
    if r["follows"]:
        # The lock is off: paper runs the files, so the files are what the record is of.
        versions.save(r["strategy"])
    return r["strategy"]


def _news_check(strategy: str) -> Dict:
    from . import spec
    return spec.get(strategy).news_check   # one that cannot be read is refused, never waved through


def _cannot_trail(strategy: str, venue: str, conn: Dict, cfg: Dict, s=None) -> Optional[str]:
    """Why this strategy cannot trade on this venue because of its trailing stop, or None.

    A trailing stop has to move AT THE VENUE: a stop only the engine knew about would not be
    there when the engine is not. So a strategy that trails is refused, with the reason, on a
    venue whose adapter cannot move a stop, rather than run there with a fixed stop and quietly
    behave unlike its backtest and paper track."""
    from . import adapters, exits, spec
    if s is None:   # the version that would trade there; the files when none is given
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
    with versions.edit_lock():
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
    discarded, which says something, where a quietly paused one says nothing."""
    with versions.edit_lock():
        items = load()
        gone = for_strategy(strategy, symbol)
        if not gone:
            raise ValueError(f"{strategy} is not running"
                             + (f" on {symbol.upper()}" if symbol else ""))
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


def listed(entries: List[Dict]) -> List[Dict]:
    """``watched()`` as shown to a person or an agent: without the raw rows the live loop needs."""
    return [{k: v for k, v in e.items() if k != "rows"} for e in entries]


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
            # The rows themselves, so the live loop evaluates each from its own version
            # (versions.plan) without reading the file again.
            "rows": {"paper": row["paper"], "live": row["live"]},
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
        with versions.edit_lock():
            items = load()
            gone = [d for d in items if d["strategy"] == strategy and d["symbol"] == symbol
                    and d["mode"] == "live" and d["venue"] == venue]
            if not gone:
                raise ValueError(f"{strategy} on {symbol} is not set up to trade on {venue}")
            # A request still waiting on this exact connection is cancelled as the connection goes,
            # so approving it afterwards can never open an orphan position.
            cancelled = trader.expire_pending_for(strategy, symbol, venue,
                                                  reason="the connection was removed before you answered")
            _save([d for d in items if d not in gone])
    state.journal("deployment", event_kind="removed", strategy=strategy, symbol=symbol,
                  venue=venue, cancelled_approvals=cancelled, **(tags or {}))
    return gone
