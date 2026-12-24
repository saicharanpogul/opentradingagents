"""Live dashboard: the strategies the user is running, watched in real time.

What is watched comes from ``deployments`` -- a strategy on paper IS a strategy being
watched, since running it on pretend money and watching it decide are the same act. Only
those pairs are streamed, over one Binance WebSocket connection.

On every candle update the page gets the live price; when a candle CLOSES the strategy's
signal is computed immediately and new signals are logged and pushed to the page.

    opentradingagents dashboard [--open]          # http://127.0.0.1:8765
    opentradingagents promote donchian-breakout --symbol BTCUSDT --to paper
"""
import ipaddress
import json
import random
import re
import queue
import socket
import secrets as pysecrets
import hashlib
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import (backtest, costs, data, deployments, desk_stats, effective_bets as effbets, exits,
               floor_odds, lessons, library, live_accounts, newsgate, paper, review, risk, signals, spec, state,
               strategy_page, trader, variants, version_trial, versions)
from .providers import hyperliquid
from . import secrets
from .wsclient import WebSocket

HTML = Path(__file__).with_name("dashboard.html")
STATIC = Path(__file__).with_name("static")


def _static_stamp() -> str:
    """The newest module's mtime. One number for the whole folder: a module that imports a
    changed one must be re-fetched too, and it is cheaper to re-fetch ten small files than
    to work out which."""
    return str(max((int(p.stat().st_mtime) for p in STATIC.glob("*.js")), default=0))


def _stamp_imports(src: str) -> bytes:
    stamp = _static_stamp()
    return re.sub(r'(from\s+"\./[\w.-]+)"', r'\1?v=%s"' % stamp, src).encode()
#: App icon: a candle with its wick, which is what the whole thing watches.
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect width="64" height="64" rx="14" fill="#0b0b0c"/>'
        '<rect x="29.5" y="10" width="5" height="44" rx="2.5" fill="#3fb950"/>'
        '<rect x="21" y="22" width="22" height="22" rx="4" fill="#3fb950"/>'
        '</svg>')
SIGNALS = "signals.jsonl"
BACKTEST_FIELDS = ("metrics", "out_of_sample", "equity_curve", "trades", "bars", "from_ts", "to_ts")
BARS = 1500
POLL_BACKOFF_BASE = 60.0        # first retry wait for a failing polled pair, seconds
POLL_BACKOFF_MAX = 1800.0       # capped at 30 min, so a down source keeps a slow heartbeat
POLL_START_JITTER = 30.0        # spread new pairs' first poll so a restart is not a burst
POLL_IDLE_PRICE = 150.0         # price cadence (2.5 min) for a pair with nothing open; a pair
#                                 with an open position keeps the tight cadence below
WS_BASE = "wss://data-stream.binance.vision/stream?streams="
_fetch_lock = threading.Lock()


# ----------------------------------------------------------------- the watched set

def watched() -> List[Dict]:
    """Every pair being watched, projected from the deployments. Derived, never stored, so
    the loop and the deployments cannot disagree about what is running."""
    return deployments.watched()


def activate(strategy: str, symbol: str) -> Dict:
    """The old name for sending a strategy to paper. Kept so that an agent working from
    older instructions, or the page before it is replaced, still does the right thing."""
    return deployments.send_to_paper(strategy, symbol, tags=deployments.DASHBOARD)


def deactivate(strategy: str, symbol: str) -> Dict:
    """The old name for discarding. Stopping watching was always the same as giving up on a
    strategy; a position it holds is left to its stop-loss at the exchange."""
    return {"discarded": deployments.discard(strategy, symbol, tags=deployments.DASHBOARD)}


def set_trade_settings(strategy: str, symbol: str, connection: Optional[str], mode: str, source: str, model: str = "") -> Dict:
    """Choose where and how a running strategy trades: the old spelling of promoting to
    live or switching it off.

    Kept because the page still posts to it and the trade command still offers it. It is one
    door onto the same deployments, not a second way of storing the answer, so there is
    nothing here that can drift from what step 4 shows.
    """
    if mode not in trader.MODES:
        raise ValueError(f"mode must be one of: {', '.join(trader.MODES)}")
    # The caller already resolved who is acting (the CLI its agent tags, the dashboard route
    # "dashboard"); carry it onto the deployment entry too, not just the trade_settings entry.
    tags = {"source": source, **({"model": model} if model else {})}
    symbol = symbol.upper()
    if not deployments.for_strategy(strategy, symbol):
        raise ValueError(f"{strategy} on {symbol} is not running. Send it to paper first.")
    if mode == "off":
        # Off for one named connection stops only that one (the rest keep trading); off with
        # no connection stops every live venue, as before. Either way the venue stays on
        # record, which is what lets a held position's exit still reach the exchange.
        live = [d for d in deployments.for_strategy(strategy, symbol)
                if d["mode"] == "live" and d.get("approval") != "off"
                and (connection is None or d["venue"] == connection)]
        if live:
            deployments.stop_live(strategy, symbol, venue=connection, tags=tags)
    else:
        conns = trader.Trader.__new__(trader.Trader).connections()
        if connection is None:   # keep the venue it already had, or the only one there is
            existing = next((d for d in deployments.for_strategy(strategy, symbol)
                             if d["mode"] == "live"), None)
            connection = (existing or {}).get("venue") or (next(iter(conns)) if len(conns) == 1 else None)
        if not conns:
            raise ValueError("no exchange is connected. Connect one in the dashboard (Trading tab) first.")
        if connection not in conns:
            raise ValueError(f"choose a connection: {', '.join(conns)}")
        deployments.go_live(strategy, symbol, connection, approval=mode, tags=tags)
    w = next((x for x in watched() if x["strategy"] == strategy and x["symbol"] == symbol), None)
    t = (w or {}).get("trade") or {}
    conn = trader.Trader.__new__(trader.Trader).connections().get(t.get("connection")) or {}
    trader._journal("trade_settings", strategy=strategy, symbol=symbol, connection=t.get("connection"),
                    mode=t.get("mode"), source=source, testnet=conn.get("testnet"),
                    **({"model": model} if model else {}))
    return {"ok": True, "strategy": strategy, "symbol": symbol, "connection": t.get("connection"),
            "mode": t.get("mode"), "trades": (w or {}).get("trades", []),
            "exchange": conn.get("exchange"), "real_money": (not conn.get("testnet")) if conn else None}


# ----------------------------------------------------------------- signal log

def _log_signal(entry: Dict) -> bool:
    """Append a signal once per (strategy, symbol, bar, action). True if it was new."""
    path = state.home() / SIGNALS
    key = (entry["strategy"], entry["symbol"], entry["bar_ts"], entry["action"])
    if path.exists():
        for line in path.read_text().splitlines()[-1000:]:
            e = json.loads(line)
            if (e["strategy"], e["symbol"], e["bar_ts"], e["action"]) == key:
                return False
    with open(path, "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return True


def signal_log(limit: int = 200) -> List[Dict]:
    path = state.home() / SIGNALS
    if not path.exists():
        return []
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    return rows[-limit:][::-1]


# ----------------------------------------------------------------- evaluation

_candle_cache: Dict[Tuple[str, str], Tuple[float, List[dict]]] = {}


#: Venues that also publish candles. Trading on one of these should read its prices, not
#: another venue's: a stop is an absolute price, and the venue you trade on is the one that
#: has to fill it.
VENUE_SOURCE = {"fortell": "fortell", "binance": "binance", "binanceusdm": "binance",
                "hyperliquid": "hyperliquid", "phoenix": "phoenix", "pacifica": "pacifica",
                # Imperial has no public candles of its own, and its markets ARE Phoenix markets
                # (same symbols -- BTC, AAPL, XAU, EURUSD, ... -- and "phoenix" is one of its own
                # hedge venues), so a strategy trading on Imperial reads Phoenix candles. For a
                # market not listed on Phoenix the author can still pin ``data: hyperliquid``.
                "imperial": "phoenix"}


def _conn_price_source(conn: Optional[Dict]) -> Optional[str]:
    """The candle source of a connection (dex-aware), or None if the venue has none."""
    if not conn:
        return None
    if conn.get("dex"):   # a Hyperliquid connection that trades one HIP-3 dex, e.g. xyz = tradexyz
        return next((src for src, dex in hyperliquid.DEXES.items() if dex == conn["dex"]), None)
    return VENUE_SOURCE.get(conn.get("kind")) or VENUE_SOURCE.get(conn.get("exchange") or "")


def venue_source(entry: Optional[Dict]) -> Optional[str]:
    """The data source of the primary exchange this strategy is set to trade on, if any. Used
    for the single-source view (the strategy card, the mismatch warning); routing uses the
    per-connection ``source_for_conn`` below so each venue trades on its own candles."""
    settings = (entry or {}).get("trade") or {}
    if settings.get("mode", "off") == "off" or not settings.get("connection"):
        return None
    return _conn_price_source(state.read_json(trader.CONNECTIONS, {}).get(settings["connection"]))


def entry_trades(entry: Optional[Dict]) -> List[Dict]:
    """The connections this entry trades on, as a list, whatever shape it was stored in.

    New entries carry ``trades: [{connection, mode, ...}, ...]``; an older entry carries a
    single ``trade``, read here as a one-element list so both keep working unchanged."""
    entry = entry or {}
    if entry.get("trades") is not None:
        return [t for t in entry["trades"] if t and t.get("connection")]
    t = entry.get("trade") or {}
    return [t] if t.get("connection") else []


def source_for_conn(s: "spec.Strategy", name: Optional[str], cfg: Dict) -> str:
    """Where a connection's candles come from. A strategy that pins ``data:`` keeps that for
    every connection (the author chose it); otherwise the connection's own venue supplies the
    prices, falling back to the config default when the venue publishes none."""
    if s.data:
        return s.data
    conn = state.read_json(trader.CONNECTIONS, {}).get(name) if name else None
    return _conn_price_source(conn) or cfg["data"]["source"]


def entry_sources(s: "spec.Strategy", cfg: Dict, entry: Optional[Dict]) -> set:
    """Every distinct candle source this entry needs watched: one per venue among its
    connections, or the single default source when nothing is traded yet (pure paper)."""
    srcs = {source_for_conn(s, t["connection"], cfg) for t in entry_trades(entry)}
    if not srcs:
        srcs.add(strategy_source(s, cfg, entry))
    return srcs


def reevaluate(rules: Dict) -> List[Dict]:
    """Re-decide the latest run of every strategy that has one. Shared by the page and the
    CLI so a rule change reads the same in the dashboard and in the chat."""
    out = []
    for name in sorted({r["strategy"] for r in state.read_runs()}):
        latest = max(state.read_runs(name), key=lambda r: r["n"])
        out.append({"strategy": name, "run": latest["n"], "was": latest.get("verdict"),
                    **backtest.verdict(latest.get("metrics") or {}, rules)})
    return out


def conn_source(conn: Optional[Dict]) -> Optional[str]:
    """The price source of a connection itself (not of a strategy trading on it): the venue
    whose candles a strategy would be judged on if it traded here."""
    if not conn:
        return None
    return VENUE_SOURCE.get(conn.get("kind")) or VENUE_SOURCE.get(conn.get("exchange") or "")


def strategies_on_source(source: Optional[str], rules: Dict) -> List[Dict]:
    """Strategies whose latest backtest ON THIS VENUE'S PRICES clears the current pass
    rules. Judged with ``backtest.verdict`` against ``rules`` right now, not the verdict
    stored at the time, so moving a rule changes this list the same as it changes the Desk.
    Empty when nothing has passed here yet -- the caller then offers the active strategies
    instead."""
    if not source:
        return []
    out = []
    for name in sorted({r["strategy"] for r in state.read_runs()}):
        # the latest run per market: a strategy that passed on ETH is still a candidate
        # after a later run on SOL failed
        latest: Dict[Tuple, Dict] = {}
        for r in state.read_runs(name):
            if r.get("data_source") != source:
                continue
            k = tuple(r.get("symbols") or [])
            if k not in latest or r["n"] > latest[k]["n"]:
                latest[k] = r
        for syms, run in sorted(latest.items()):
            metrics = run.get("metrics") or {}
            if backtest.verdict(metrics, rules)["verdict"] != "pass":
                continue
            out.append({"strategy": name, "run": run["n"], "symbol": (syms[0] if syms else None),
                        "symbols": list(syms),
                        "metrics": {k: metrics.get(k) for k in ("sharpe", "profit_factor", "trades",
                                                                "max_drawdown_pct")}})
    return out


def finish_setup(T: "trader.Trader", name: str, cfg: Dict) -> Dict:
    """Everything the "Finish setup" step needs for one connection, in one read: the
    account(s) behind it with a recommended set of limits for each, what the user could set
    it to trade (strategies that passed here, else the ones already running), and the limits
    as they stand now. The adapter call that reads the account is mocked in the tests; it is
    a balance read, never an order."""
    conns = T.connections()
    conn = conns.get(name)
    if not conn:
        raise trader.TradeError(f"no connection called {name!r}")
    source = conn_source(conn)
    accounts: List[Dict] = []
    account_error = None
    try:
        rows = T.adapter(name).accounts()
        for a in rows:
            if not a:
                continue
            accounts.append({**a, "recommended": risk.recommend_limits(a)})
    except Exception as e:  # noqa: BLE001 - a venue that cannot answer leaves the card empty
        account_error = str(e)
    rules = cfg["rules"]
    passed = strategies_on_source(source, rules)
    active = [{"strategy": a["strategy"], "symbol": a["symbol"],
               "mode": (a.get("trade") or {}).get("mode", "off"),
               "connection": (a.get("trade") or {}).get("connection")} for a in watched()]
    testnet = bool(conn.get("testnet"))
    # What the user actually has at stake, which is NOT the same as testnet-or-not. A prop
    # evaluation holds paper money but was paid for with real money and ends when its loss
    # room is gone, so it has real stakes and must never read as "practice". Three kinds:
    #   real       -- a direct account with the user's own capital
    #   evaluation -- a paid evaluation: paper balance, real stakes
    #   practice   -- a testnet / demo: fake money, nothing at risk
    from .adapters import NATIVE_EXCHANGES
    venue_meta = next((e for e in NATIVE_EXCHANGES if e.get("id") == conn.get("exchange")), None)
    is_eval = (venue_meta or {}).get("practice") == "evaluation" or any(
        isinstance((a or {}).get("loss_room_usd"), (int, float)) for a in accounts)
    # An evaluation is decided by what the account IS, before the testnet flag: Fortell
    # connections are saved with testnet off, and a paid evaluation is not "real money".
    stakes = "evaluation" if is_eval else ("real" if not testnet else "practice")
    return {"connection": name, "exchange": conn.get("exchange") or conn.get("adapter"),
            "testnet": testnet, "real_money": not testnet, "stakes": stakes,
            "leverage": conn.get("leverage"), "kind": conn.get("kind"),
            "source": source,
            "accounts": accounts, "account": accounts[0] if accounts else None,
            "account_error": account_error,
            "limits": state.load_config()["limits"], "limits_chosen_by_you": not state.limits_are_default(),
            "strategies": {"passed": passed, "active": active}}


def apply_limits(chosen: Dict, engine: Optional["Live"] = None, source: str = "dashboard") -> Dict:
    """Write the limits the user kept, through the very path ``opentradingagents limits
    --set`` uses, so the floor rules keep working and ``chosen_by_you`` becomes true. Only
    the known hard limits may be set; anything else is a mistake worth naming."""
    unknown = [k for k in chosen if k not in state.DEFAULT_CONFIG["limits"]]
    if unknown:
        raise ValueError(f"unknown limit {unknown[0]!r}. Known: {', '.join(state.DEFAULT_CONFIG['limits'])}")
    chosen = {k: risk.validate_limit(k, v) for k, v in chosen.items()}
    cfg = state.load_config()
    for k, v in chosen.items():
        cfg = state.set_limit(k, v)
    if chosen:
        trader._journal("limits_set", source=source, changed=dict(chosen))
    if engine is not None:
        # The running engine sizes and checks every order from the config it loaded at
        # start. Hand it the new limits now: a number saved on screen but enforced only
        # after a restart is a limit the user believes in and does not have.
        for c in {id(engine.cfg): engine.cfg, id(engine.trader.cfg): engine.trader.cfg}.values():
            c["limits"] = dict(cfg["limits"])
    return {"limits": cfg["limits"], "chosen_by_you": not state.limits_are_default()}


def strategy_source(s: spec.Strategy, cfg: Dict, entry: Optional[Dict] = None) -> str:
    """Where this strategy's candles come from.

    An explicit `data:` in strategy.md wins, because the author chose it deliberately.
    Otherwise, once the strategy is trading somewhere, the venue it trades on supplies the
    prices; only when nothing else applies does the config default decide.
    """
    return s.data or venue_source(entry) or cfg["data"]["source"]


def source_mismatch(s: spec.Strategy, entry: Optional[Dict]) -> Optional[str]:
    """A warning when a strategy pins one venue's data but places orders on another."""
    venue = venue_source(entry)
    if s.data and venue and s.data != venue:
        return (f"prices come from {s.data} but orders go to {venue}: a stop is an absolute "
                f"price, so the two venues must agree for it to mean what the backtest meant")
    return None


def _load_candles(source: str, symbol: str, timeframe: str, max_age: float = 30.0) -> List[dict]:
    """Closed candles, re-fetched at most every ``max_age`` seconds (or when a new candle is due)."""
    key = (source, symbol.upper(), timeframe)
    with _fetch_lock:
        hit = _candle_cache.get(key)
        now = time.time()
        if hit and now - hit[0] < max_age:
            next_close_ms = hit[1][-1]["ts"] + 2 * data.timeframe_ms(timeframe)
            if now * 1000 < next_close_ms:
                return list(hit[1])
        candles = data.load(source, symbol, timeframe, BARS)
        _candle_cache[key] = (now, candles)
        return list(candles)


# Effective-number-of-independent-bets, report only. Computed from the same candle providers
# and caches the dashboard already uses, at most once every few minutes, keyed by the exact
# set of open positions so a changed book recomputes at once.
_bets_cache: Dict = {"key": None, "at": 0.0, "value": None}
_bets_candle_cache: Dict[Tuple[str, str], Tuple[float, List[dict]]] = {}


def _bets_daily_returns(source: str, symbol: str) -> Dict[int, float]:
    """Daily log returns for one market, over a short window, reusing data.py's providers and
    on-disk caches. A light, separately memoised read so it never rides on the 1500-bar
    strategy fetch and never blocks on a repeat within the few-minute window."""
    key = (source, symbol.upper())
    now = time.time()
    hit = _bets_candle_cache.get(key)
    if hit and now - hit[0] < effbets.CACHE_TTL:
        candles = hit[1]
    else:
        candles = data.load(source, symbol, effbets.DEFAULT_TIMEFRAME, effbets.DEFAULT_BARS)
        _bets_candle_cache[key] = (now, candles)
    return effbets.returns_by_ts(candles)


def _position_source(pos: Dict, cfg: Dict, strategies: Dict[str, "spec.Strategy"],
                     conns: Dict) -> str:
    """Where this position's candles come from: the strategy's pinned ``data:`` if any, else
    the venue it trades on, else the config default. Mirrors ``source_for_conn``."""
    s = strategies.get((pos.get("connection"), pos.get("symbol")))
    if s is not None and s.data:
        return s.data
    return _conn_price_source(conns.get(pos.get("connection"))) or cfg["data"]["source"]


def effective_bets_for(cfg: Dict, positions: List[Dict], *, force: bool = False) -> Dict:
    """Report-only summary of how many independent bets ``positions`` are. Cached for a few
    minutes per position set. Degrades to ``missing`` entries when a market has no data; never
    raises."""
    key = tuple(sorted((p.get("connection"), p.get("symbol"), p.get("side")) for p in positions))
    now = time.time()
    cached = _bets_cache["value"]
    if (not force and _bets_cache["key"] == key and cached is not None
            and now - _bets_cache["at"] < effbets.CACHE_TTL):
        return cached
    strategies = {}
    for p in positions:   # each position's own version: the data source is one of its rules
        try:
            strategies[(p.get("connection"), p.get("symbol"))] = versions.for_position(p, cfg)
        except Exception:  # noqa: BLE001 - a nicety here, not required
            pass
    conns = state.read_json(trader.CONNECTIONS, {})

    def load_returns(p: Dict) -> Tuple[Optional[Dict[int, float]], Optional[str]]:
        source = _position_source(p, cfg, strategies, conns)
        try:
            return _bets_daily_returns(source, p["symbol"]), source
        except Exception:  # noqa: BLE001 - a missing / unreachable market degrades gracefully
            return None, source

    value = effbets.summarize(positions, load_returns)
    _bets_cache.update(key=key, at=now, value=value)
    return value


def _entry_for(strategy: str, symbol: str) -> Optional[Dict]:
    return next((a for a in watched() if a["strategy"] == strategy and a["symbol"] == symbol), None)


def evaluate(s: spec.Strategy, symbol: str, candles: List[dict], cfg: Dict, log: bool = True,
             source: Optional[str] = None) -> Tuple[Dict, Optional[Dict]]:
    """Backtest + current signal for one strategy x market. Returns (item, new_signal_or_None)."""
    charged = costs.charge(cfg, s.name, symbol)   # the same costs a backtest and paper charge
    bt = backtest.run(s, candles, fee_bps=charged["fee_bps"], slippage_bps=charged["slippage_bps"],
                      exits=exits.effective(s, cfg))
    trades = bt["trades"]
    open_trade = trades[-1] if trades and trades[-1]["exit_reason"] == "end" else None
    position = open_trade["side"] if open_trade else "flat"
    last = candles[-1]
    sig = s.generate(candles[-s.lookback:], position)
    sig["bar_ts"] = last["ts"]
    if sig["action"] in ("long", "short") and sig["action"] != position:
        label = f"{sig['action'].upper()} signal"
    elif sig["action"] == "flat" and position != "flat":
        label = "EXIT signal"
    elif position != "flat":
        label = f"In {position.upper()}"
    else:
        label = "Waiting"
    fresh = label.endswith("signal")
    new_signal = None
    if fresh and log:
        entry = {"strategy": s.name, "symbol": symbol, "timeframe": s.timeframe, "bar_ts": last["ts"],
                 "price": last["close"], "action": sig["action"], "stop": sig["stop"], "target": sig["target"],
                 "reason": sig["reason"], "logged_at": int(time.time())}
        if _log_signal(entry):
            new_signal = entry
    item = {
        "id": f"{s.name}:{symbol}", "strategy": s.name, "symbol": symbol, "timeframe": s.timeframe, "mode": s.mode,
        "data": source, "data_warning": source_mismatch(s, _entry_for(s.name, symbol)),
        "description": s.description, "params": s.params,
        "price": last["close"], "price_ts": last["ts"] + data.timeframe_ms(s.timeframe) - 1, "candle": None,
        "state": label, "fresh_signal": fresh, "signal": sig,
        "open_trade": None,
        "costs": charged,
        "metrics": bt["all"], "out_of_sample": bt["out_of_sample"], "equity_curve": bt["equity_curve"],
        "trades": [t for t in trades if t["exit_reason"] != "end"][-100:][::-1],
        "bars": bt["bars"], "from_ts": bt["from_ts"], "to_ts": bt["to_ts"],
    }
    if open_trade:
        item["open_trade"] = {"side": open_trade["side"], "entry": open_trade["entry"],
                              "entry_ts": open_trade["entry_ts"], "unrealized_pct": None}
        _mark(item, last["close"])
    # A signal on the last closed candle fills at the NEXT candle's open. Until that candle's
    # first tick arrives the fill price is unknown, so the item carries a pending action.
    next_open = last["ts"] + data.timeframe_ms(s.timeframe)
    item["pending"] = None
    item["last_exit"] = None
    if label in ("LONG signal", "SHORT signal"):
        item["pending"] = {"kind": "entry", "side": sig["action"], "at_ts": next_open,
                           "stop": sig["stop"], "target": sig["target"]}
    elif label == "EXIT signal":
        item["pending"] = {"kind": "exit", "side": position, "at_ts": next_open}
    return item, new_signal


def _apply_pending(item: Dict, candle: Optional[Dict]) -> None:
    """Fill a pending simulated entry/exit at the open of the candle that follows the signal."""
    pend = item.get("pending")
    if not pend or not candle or candle.get("open_ts") != pend["at_ts"]:
        return
    price = candle["open"]
    if pend["kind"] == "entry":
        item["open_trade"] = {"side": pend["side"], "entry": price, "entry_ts": candle["open_ts"],
                              "unrealized_pct": None, "just_entered": True}
    else:
        ot = item.get("open_trade")
        if ot:
            d = 1 if ot["side"] == "long" else -1
            item["last_exit"] = {"side": ot["side"], "entry": ot["entry"], "exit": price, "exit_ts": candle["open_ts"],
                                 "pnl_pct": round((price - ot["entry"]) / ot["entry"] * 100 * d, 2)}
        item["open_trade"] = None
    item["pending"] = None
    _mark(item, candle["close"])


def _mark(item: Dict, price: float) -> None:
    item["price"] = price
    ot = item.get("open_trade")
    if ot:
        d = 1 if ot["side"] == "long" else -1
        ot["unrealized_pct"] = round((price - ot["entry"]) / ot["entry"] * 100 * d, 2)


def _staggered(now: float) -> Dict:
    """Fresh poll state whose first price/candle fetch is spread over a short window, so a
    restart that re-adds many pairs does not fetch them all in the same instant."""
    jitter = random.uniform(0.0, POLL_START_JITTER)
    return {"next_price": now + jitter, "next_close": now + jitter, "fail": 0}


def scan_active(cfg: Dict) -> Dict:
    """One-off evaluation of every active pair (used by `opentradingagents scan`)."""
    rows, errors = [], []
    for a in watched():
        try:
            card = versions.plan(a, cfg, {})["card"]   # the paper row's own version, as the card
            if card is None or card["strategy"] is None:
                raise ValueError((card or {}).get("problem") or "it is not on paper")
            s = card["strategy"]
            src = strategy_source(s, cfg, a)
            item, _ = evaluate(s, a["symbol"], _load_candles(src, a["symbol"], s.timeframe), cfg, source=src)
            rows.append(item)
        except Exception as e:  # noqa: BLE001
            errors.append({"strategy": a["strategy"], "symbol": a["symbol"], "error": str(e)})
    return {"rows": rows, "errors": errors, "signal_log": signal_log(50)}


# ----------------------------------------------------------------- live engine


def _check_view(checks: Dict) -> Dict:
    """What the page shows of each connection's check, minus the time ticking on."""
    return {n: (c.get("ok"), c.get("error"), c.get("stale"), len(c.get("foreign") or []), bool(c.get("checked_at")))
            for n, c in (checks or {}).items()}

def strategy_side(item: Dict) -> Optional[str]:
    """The side the strategy is on now in its simulated history: a reversal or entry that fills
    at the next open counts already, an exit that fills there means none."""
    pend = item.get("pending") or {}
    if pend.get("kind") == "entry":
        return pend.get("side")
    if pend.get("kind") == "exit":
        return None
    return (item.get("open_trade") or {}).get("side")


_UI_FP: Dict[str, object] = {"at": 0.0, "fp": ""}


def _compute_ui_fingerprint(base: Path) -> str:
    """Hash the names, mtimes and sizes of the UI files under ``base``: the static assets, the page and
    the Python modules. No file is read, so it is cheap."""
    files = sorted(base.glob("static/*")) + [base / "dashboard.html"] + sorted(base.glob("*.py"))
    parts = []
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        if f.is_file():
            parts.append(f"{f.name}:{st.st_mtime_ns}:{st.st_size}")
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def ui_fingerprint() -> str:
    """The current UI build fingerprint, cached for a few seconds so polling is not a stat storm. When
    a deploy changes any UI file the fingerprint changes, which is how the page knows to offer a
    refresh."""
    now = time.time()
    if _UI_FP["fp"] and now - float(_UI_FP["at"]) < 3.0:
        return str(_UI_FP["fp"])
    fp = _compute_ui_fingerprint(Path(__file__).resolve().parent)
    _UI_FP["at"], _UI_FP["fp"] = now, fp
    return fp


class Live:
    def __init__(self, cfg: Dict):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.items: Dict[str, Dict] = {}
        self.candles: Dict[Tuple[str, str], List[dict]] = {}
        self.forming: Dict[Tuple[str, str], Dict] = {}
        self.subscribers: List[queue.Queue] = []
        self.ws = {"connected": False, "streams": [], "last_message_at": None, "polled_ok": None}
        self._sock: Optional[WebSocket] = None
        self._streams_key = ""
        self._poll: Dict[Tuple[str, str, str], Dict] = {}   # pairs whose source has no stream
        self._active_mtime = 0.0
        self._news_mtime = (0.0, 0)   # (mtime, size) of the news-checks file, watched for CLI changes
        self._last_tick: Dict[str, float] = {}
        # Which (connection, strategy, symbol, action) was last dispatched, and on which bar,
        # so a signal reaches each connection once per bar without depending on the display
        # signal log (which dedups per market, not per venue).
        self._dispatched: Dict[Tuple[str, str, str, str], int] = {}
        # position key -> the thread closing it for a missed exit, one at a time per position
        self._catchups: Dict[str, threading.Thread] = {}
        self.trader = trader.Trader(cfg, publish=self.publish)
        self.accounts = live_accounts.LiveAccountReader(self.trader)
        self.live_positions: List[Dict] = []
        self._bets: Optional[Dict] = None   # effective-independent-bets, warmed in the background
        self.ccxt_status = {"installing": False, "error": None}
        self._exchanges: Optional[List[Dict]] = None
        # Floor-hit odds are computed off the page, in a background thread, and read from here.
        # ``None`` means "not computed yet"; the page shows nothing rather than waiting.
        self._floor_odds: Optional[Dict] = None

    # ---- pub/sub
    def publish(self, event: str, payload) -> None:
        msg = f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"
        with self.lock:
            subs = list(self.subscribers)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    def snapshot(self) -> Dict:
        with self.lock:
            active = []
            for a in watched():
                key = f"{a['strategy']}:{a['symbol']}"
                item = self.items.get(key)
                if item is None:
                    item = {"id": key, "strategy": a["strategy"], "symbol": a["symbol"], "state": "Loading",
                            "timeframe": None, "mode": None, "price": None, "candle": None, "fresh_signal": False,
                            "signal": None, "open_trade": None, "pending": None, "last_exit": None}
                live = {k: v for k, v in item.items() if k not in BACKTEST_FIELDS}  # backtest lives in the Library
                trade = {"connection": None, "mode": "off", **(a.get("trade") or {})}
                # The per-connection list is named ``connections`` here, not ``trades``: the
                # snapshot item strips the backtest ``trades`` field, and the two must not clash.
                active.append({**live, "activated_at": a.get("activated_at"), "trade": trade,
                               "connections": a.get("trades") or entry_trades(a)})
            ws = dict(self.ws)
        ws["phoenix_rpm"] = round(data.phoenix.requests_per_minute(), 1)
        from . import __version__
        return {"server_time": int(time.time()), "ws": ws, "active": active, "version": __version__,
                "ui_build": ui_fingerprint(),
                "deployments": versions.annotate(deployments.summary(), self.cfg),
                "signal_log": signal_log(), "trading": self.trading_snapshot()}

    # ---- evaluation
    def _refresh_pair(self, source: str, symbol: str, timeframe: str) -> None:
        candles = _load_candles(source, symbol, timeframe)
        with self.lock:
            self.candles[(source, symbol, timeframe)] = candles
        self._recompute(source, symbol, timeframe)

    def _recompute(self, source: str, symbol: str, timeframe: str) -> None:
        with self.lock:
            candles = list(self.candles.get((source, symbol, timeframe), []))
            forming = self.forming.get((source, symbol, timeframe))
        if not candles:
            return
        held: Optional[Dict] = None
        for a in watched():
            if a["symbol"] != symbol:
                continue
            if held is None:
                held = self.trader.positions()
            # Each row from its own locked version (versions.py): the card and the paper record
            # from the paper row's, each connection from its live row's, and a position opened
            # under an older version from that one, for its exits only. One evaluation per version.
            p = versions.plan(a, self.cfg, held)
            done: Dict = {}

            def run(s: spec.Strategy, log: bool) -> Dict:
                k = s.fingerprint or id(s)
                if k not in done:
                    try:
                        item, new_sig = evaluate(s, symbol, candles, self.cfg, log=log, source=source)
                    except Exception as e:  # noqa: BLE001
                        item, new_sig = {"id": f"{s.name}:{symbol}", "strategy": s.name, "symbol": symbol,
                                         "timeframe": timeframe, "state": "Error", "error": str(e)}, None
                    if forming:
                        item["candle"] = forming
                        _mark(item, forming["close"])
                        item["price_ts"] = forming.get("price_ts")
                        _apply_pending(item, forming)
                    done[k] = (item, new_sig)
                return done[k][0]

            card = p["card"]
            cs = card["strategy"] if card else None
            if card and cs is None:
                with self.lock:
                    self.items[f"{a['strategy']}:{symbol}"] = {
                        "id": f"{a['strategy']}:{symbol}", "strategy": a["strategy"], "symbol": symbol,
                        "timeframe": None, "state": "Error", "error": f"Opens nothing: {card['problem']}.",
                        "version_problem": card["problem"], "signal": None, "open_trade": None,
                        "pending": None, "last_exit": None, "fresh_signal": False}
            elif cs is not None and cs.timeframe == timeframe and source in entry_sources(cs, self.cfg, a):
                item = run(cs, True)
                item["sources"] = sorted(entry_sources(cs, self.cfg, a))
                with self.lock:
                    self.items[item["id"]] = item
                new_sig = done[cs.fingerprint or id(cs)][1]
                if new_sig:
                    self.publish("signal", new_sig)
            groups: Dict = {}
            for c in p["conns"]:
                s = c["strategy"]
                if s is None or s.timeframe != timeframe or source_for_conn(s, c["connection"], self.cfg) != source:
                    continue
                g = groups.setdefault(s.fingerprint or id(s), (s, {}, {}))
                (g[2] if c["exits_only"] else g[1])[c["connection"]] = c
            for s, full, exit_only in groups.values():
                item = run(s, False)
                if full:
                    self._maybe_dispatch(s, a, item, candles, source, conns=full)
                if exit_only:
                    self._maybe_dispatch(s, a, item, candles, source, conns=exit_only, exits_only=True)
                both = {**full, **exit_only}
                self._catch_up_exits(s, a, item, candles, source, conns=both)
                self._manage_exits(s, a, candles, source, conns=both)

    # ---- trading
    def _maybe_dispatch(self, s: spec.Strategy, entry: Dict, item: Dict,
                        candles: List[dict], source: str, conns: Optional[Dict] = None,
                        exits_only: bool = False) -> None:
        """A fresh signal computed on ``source``'s candles, routed to the connections that
        trade on ``source`` -- and only those, so a stop computed on one venue's prices is
        never placed on another's. Built from the item's own signal (not the shared log) so
        two venues sharing a candle time each still get it."""
        if not item.get("fresh_signal") or not candles:
            return
        sd = item.get("signal") or {}
        if sd.get("action") not in ("long", "short", "flat"):
            return
        last = candles[-1]
        sig = {"strategy": s.name, "symbol": item["symbol"], "bar_ts": last["ts"],
               "action": sd["action"], "price": last["close"], "stop": sd.get("stop"),
               "target": sd.get("target"), "reason": sd.get("reason")}
        self._dispatch(s, entry, sig, source, conns=conns, exits_only=exits_only)

    def _dispatch(self, s: spec.Strategy, entry: Dict, sig: Dict, source: str,
                  conns: Optional[Dict] = None, exits_only: bool = False) -> None:
        """Send one signal to every connection on ``source``, each in its own mode. Each is
        sized, checked (same hard limits, counted across all connections) and approved by the
        trader on its own; an exit reaches a connection whatever its mode, including off.

        ``conns`` limits it to the connections this version decides for (``versions.plan``).
        ``exits_only`` is for a position opened under another version than its row runs now, or
        a row whose copy cannot be used: only a way out reaches it (a flat, or a turn to the other
        side read as a flat), never an entry."""
        held = self.trader.positions() if exits_only else None
        for t in entry_trades(entry):
            conn = t["connection"]
            if conns is not None and conn not in conns:
                continue
            if source_for_conn(s, conn, self.cfg) != source:
                continue
            mode = t.get("mode", "off")
            info = (conns or {}).get(conn) or {}
            send = dict(sig)
            if exits_only:
                pos = (held or {}).get(f"{conn}:{sig['symbol']}")
                if not pos or pos.get("strategy") != s.name:
                    continue
                if not (sig["action"] == "flat" or (sig["action"] in ("long", "short")
                                                    and sig["action"] != pos.get("side"))):
                    continue
                send.update(action="flat", stop=None, target=None,
                            fingerprint=pos.get("fingerprint"), any_version=False)
            else:
                send.update(fingerprint=s.fingerprint,
                            any_version=bool((info.get("row") or {}).get("follows")))
            dk = (conn, s.name, sig["symbol"], send["action"])
            with self.lock:
                if self._dispatched.get(dk) == sig["bar_ts"]:
                    continue
                self._dispatched[dk] = sig["bar_ts"]
            self._run_signal(s, conn, mode, send)

    def _catch_up_exits(self, s: spec.Strategy, entry: Dict, item: Dict, candles: List[dict],
                        source: str, conns: Optional[Dict] = None) -> None:
        """Close a live position whose own trade the strategy has since left by an exit signal
        the engine never sent (asleep or stopped on the exit bar: by the next bar the simulated
        position is flat, so no exit signal comes again). Reaches the same connections a normal
        exit reaches, whatever their mode, on the same price source. ``trader.missed_exit``
        decides, strictly; when it is not certain nothing happens."""
        trades = item.get("trades")
        if not isinstance(trades, list) or not candles or item.get("state") == "Error":
            return
        candle_ts = [c["ts"] for c in candles]
        now_side = strategy_side(item)
        held = self.trader.positions()
        for t in entry_trades(entry):
            conn = t["connection"]
            if conns is not None and conn not in conns:
                continue
            if source_for_conn(s, conn, self.cfg) != source:
                continue
            key = f"{conn}:{item['symbol']}"
            pos = held.get(key)
            if not pos or pos.get("pending_close"):
                continue   # nothing held, or a refused close already retried on its own schedule
            sim, why = trader.missed_exit(pos, s.name, item["symbol"], s.timeframe, candle_ts, trades, now_side)
            if sim is None:
                continue
            with self.lock:
                running = self._catchups.get(key)
                if running is not None and running.is_alive():
                    continue
                th = threading.Thread(target=self._run_catch_up, args=(key, pos, sim, why), daemon=True)
                self._catchups[key] = th
            th.start()

    def _run_catch_up(self, key: str, pos: Dict, sim: Dict, why: str) -> None:
        try:
            self.trader.catch_up_exit(key, pos, sim, why)
        except Exception as e:  # noqa: BLE001 - never let a trading error kill the live loop
            self.publish("trade", trader._journal("failed", connection=pos.get("connection"),
                                                  symbol=pos.get("symbol"), action="close", error=str(e)))
        self.publish("state", self.snapshot())

    def _run_signal(self, s: spec.Strategy, connection: str, mode: str, sig: Dict) -> None:
        try:
            v1 = signals.make(s.name, s.version, sig["symbol"], data.timeframe_ms(s.timeframe),
                              s.timeframe, sig["bar_ts"], sig["action"], sig["price"],
                              sig["stop"], sig["target"], sig["reason"])
        except ValueError:
            return  # not a tradable action
        # The version it comes from, stored on the position it opens; ``any_version`` only for a
        # row that follows the files (the lock is off), as before versions were kept.
        fp = sig.get("fingerprint", s.fingerprint)
        if fp:
            v1["fingerprint"] = fp
        if sig.get("any_version"):
            v1["any_version"] = True
        settings = {"connection": connection, "mode": mode}

        def run():
            try:
                self.trader.handle_signal(v1, settings, s.risk)
            except Exception as e:  # noqa: BLE001 - never let a trading error kill the live loop
                self.publish("trade", trader._journal("failed", signal=v1["id"], error=str(e)))
            self.publish("state", self.snapshot())

        threading.Thread(target=run, daemon=True).start()

    def _manage_exits(self, s: spec.Strategy, entry: Dict, candles: List[dict], source: str,
                      conns: Optional[Dict] = None) -> None:
        """At a candle close, apply the strategy's extra exits (time limit) to each position it
        holds on a connection that trades on ``source``'s prices -- the same candles the
        backtest of it runs on. Only a connection that holds a position of this strategy gets a
        thread; the trader itself checks each closed bar once."""
        rules = exits.effective(s, self.cfg)
        if not rules or not candles:
            return
        held = self.trader.positions()
        for t in entry_trades(entry):
            conn = t["connection"]
            if conns is not None and conn not in conns:
                continue
            pos = held.get(f"{conn}:{entry['symbol']}")
            if not pos or pos.get("strategy") != s.name or source_for_conn(s, conn, self.cfg) != source:
                continue

            def run(conn=conn):
                try:
                    if self.trader.manage_exits(s.name, entry["symbol"], conn, candles, s.timeframe, rules):
                        self.publish("state", self.snapshot())
                except Exception as e:  # noqa: BLE001 - never let a trading error kill the live loop
                    self.publish("trade", trader._journal("failed", connection=conn, strategy=s.name,
                                                          symbol=entry["symbol"], error=str(e), action="exits"))

            threading.Thread(target=run, daemon=True).start()

    def trading_snapshot(self) -> Dict:
        summ = self.trader.summary()
        live = {f"{p['connection']}:{p['symbol']}": p.get("live") for p in self.live_positions}
        for pos in summ["positions"]:
            pos["live"] = live.get(f"{pos['connection']}:{pos['symbol']}")
        for a in summ.get("approvals", []):   # a fresh re-price so each card shows the real trade
            try:
                a["quote"] = self.trader.approval_quote(a)
            except Exception:  # noqa: BLE001 - a quote is a nicety; never break the snapshot
                a["quote"] = None
        from .adapters import ccxt_connector, local_adapters
        summ["ccxt"] = {"installed": ccxt_connector.ccxt_available(), **self.ccxt_status}
        summ["local_adapters"] = local_adapters()
        # The live account read for each connection: real balance, the venue's own loss room,
        # the read time and any error. Cached and rate-limited; see live_accounts.py.
        summ["live_accounts"] = self.accounts.public_snapshot()
        summ["effective_bets"] = self._bets   # warmed by reconcile_loop; never fetched here
        # Read-only, non-blocking: whatever the background thread last computed, or None.
        summ["floor_odds"] = self._floor_odds
        # The agent's own actions (builds, backtests, deployments) are written to the STATE journal, not
        # the trade journal -- the trade journal must stay trades only, because the risk gate counts
        # today's closes and this hour's opens from its last rows. Merge those agent actions in here,
        # newest first, so the Agents feed shows every one with its own fields.
        extra = [e for e in state.read_journal() if e.get("event") == "deployment" or e.get("source")]
        if extra:
            summ["journal"] = sorted((summ.get("journal") or []) + extra,
                                     key=lambda e: e.get("at") or 0, reverse=True)[:500]
        return summ

    def _refresh_bets(self) -> None:
        """Warm the effective-bets summary off the request path. ``effective_bets_for`` caches
        for a few minutes per position set, so this is cheap on most ticks and never blocks the
        page: ``trading_snapshot`` only reads ``self._bets``."""
        try:
            self._bets = effective_bets_for(self.cfg, list(self.trader.positions().values()))
        except Exception:  # noqa: BLE001 - a report-only extra must never break reconciliation
            traceback.print_exc()
    def floor_odds_loop(self) -> None:
        """Recompute the floor-hit odds off the page. It reads account balances, so it is kept
        slow and off the hot path: the page always reads the last cached result and never waits
        on this. A failure here must never take a thread or the page down."""
        while True:
            try:
                if self.trader.connections():
                    self._floor_odds = {"at": int(time.time()),
                                        **floor_odds.reports(self.cfg, self.trader)}
                    self.publish("state", self.snapshot())
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(120)

    def review_loop(self) -> None:
        """Run the scheduled journal review when it is due. Read-only: ``review.run_scheduled``
        only reads the recorded files and writes a report; it never touches an order, mode,
        limit or connection. A failure here must never take a thread or the page down, and the
        cadence defaults to off, so this loop does nothing until the user turns it on."""
        while True:
            try:
                # read the schedule fresh each tick, so `review --schedule` from the CLI
                # takes effect without restarting the dashboard
                res = review.run_scheduled(state.load_config(), publish=self.publish)
                if res:
                    self.publish("state", self.snapshot())
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(60)

    def reconcile_loop(self) -> None:
        """Check positions at the venues. The first round runs as the dashboard starts and reads
        every connection at once; after that each connection is read at its venue's own pace
        (``Trader.reconcile``). Every connection's last check, or why it failed, goes out in
        ``trading.checks``."""
        while True:
            try:
                before = len(self.trader.positions())
                checks = self.trader.checks()
                self.live_positions = self.trader.reconcile()
                if self.live_positions or before:
                    self.publish("positions", {"positions": self.live_positions})
                    self._refresh_bets()
                    if len(self.trader.positions()) != before or _check_view(self.trader.checks()) != _check_view(checks):
                        self.publish("state", self.snapshot())
                else:
                    self.live_positions = []
                    self._bets = None
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(15)

    def accounts_loop(self) -> None:
        """Read each connection's live account on a slow cadence. The reader itself enforces
        the per-connection interval (never more often than 60s), so this loop just wakes often
        enough to pick up a newly added connection and to refresh what is due. A changed state
        is published so the page updates without waiting for the next event."""
        while True:
            try:
                before = self.accounts.public_snapshot()
                self.accounts.refresh_due()
                if self.accounts.public_snapshot() != before:
                    self.publish("state", self.snapshot())
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(15)

    def install_ccxt(self) -> None:
        from .adapters import ccxt_connector
        self.ccxt_status = {"installing": True, "error": None}
        self.publish("state", self.snapshot())
        try:
            ccxt_connector.ensure_ccxt()
            self.ccxt_status = {"installing": False, "error": None}
        except Exception as e:  # noqa: BLE001
            self.ccxt_status = {"installing": False, "error": str(e)}
        self._exchanges = None
        self.publish("state", self.snapshot())

    def exchanges(self) -> Dict:
        from .adapters import NATIVE_EXCHANGES, ccxt_connector, local_adapters
        installed = ccxt_connector.ccxt_available()
        if installed and self._exchanges is None:
            self._exchanges = ccxt_connector.futures_exchanges()
        return {"ccxt_installed": installed, **self.ccxt_status,
                "exchanges": NATIVE_EXCHANGES + (self._exchanges or []),
                "local_adapters": local_adapters()}

    def set_trade_settings(self, strategy: str, symbol: str, connection: Optional[str], mode: str) -> Dict:
        return set_trade_settings(strategy, symbol, connection, mode, source="dashboard")

    def sync_active(self) -> None:
        """(Re)load the active set: fetch history for new pairs, drop removed ones, restart the stream."""
        try:   # rows from before versions were kept are locked to their files as they are now
            versions.ensure_locked(tags=deployments.DASHBOARD)
            versions.cleanup()
        except Exception:  # noqa: BLE001 - they run as before, and are tried again at the next sync
            traceback.print_exc()
        act = watched()
        pairs = set()
        held = self.trader.positions()
        for a in act:
            # every version in play subscribes its own timeframe and source: the paper row's, each
            # live row's, and that of a position still open under an older one
            for s in versions.strategies_in(versions.plan(a, self.cfg, held)):
                for src in entry_sources(s, self.cfg, a):
                    pairs.add((src, a["symbol"], s.timeframe))
        ids = {f"{a['strategy']}:{a['symbol']}" for a in act}
        with self.lock:
            for k in list(self.items):
                if k not in ids:
                    del self.items[k]
            known = set(self.candles)
        self.publish("state", self.snapshot())
        for pair in sorted(pairs):
            try:
                self._refresh_pair(*pair) if pair not in known else self._recompute(*pair)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

        streamed = {p for p in pairs if p[0] == "binance"}
        now = time.time()
        with self.lock:
            # New pairs get a small random first-poll time so a restart does not fire every
            # pair's price and candle fetch in one burst against the same source.
            self._poll = {p: self._poll.get(p) or _staggered(now) for p in pairs - streamed}
            self.ws["sources"] = sorted({p[0] for p in pairs})
            self.ws["polled"] = sorted(f"{sym} {tf} ({src})" for src, sym, tf in pairs - streamed)
        streams = sorted(f"{sym.lower()}@kline_{tf}" for _, sym, tf in streamed)
        key = "/".join(streams)
        if key != self._streams_key:
            self._streams_key = key
            with self.lock:
                self.ws["streams"] = streams
            if self._sock:
                self._sock.close()  # the stream loop reconnects with the new streams
        self.publish("state", self.snapshot())

    def _ids_for(self, source: str, symbol: str, timeframe: str) -> List[str]:
        """Active items watching this pair. Caller holds the lock."""
        out = []
        for i, it in self.items.items():
            if it.get("symbol") != symbol or it.get("timeframe") != timeframe:
                continue
            if it.get("sources") is not None:   # set by _recompute from the card's own version
                if source in it["sources"]:
                    out.append(i)
                continue
            try:
                if source in entry_sources(spec.get(it["strategy"]), self.cfg,
                                           _entry_for(it["strategy"], symbol)):
                    out.append(i)
            except spec.SpecError:
                pass
        return out

    def _price_tick(self, source: str, symbol: str, tf: str, candle: Dict) -> None:
        """A new price for a pair: update the forming candle, fill simulated orders, push a tick."""
        now = time.time()
        filled: List[str] = []
        with self.lock:
            self.forming[(source, symbol, tf)] = candle
            ids = self._ids_for(source, symbol, tf)
            for i in ids:
                self.items[i]["candle"] = candle
                self.items[i]["price_ts"] = candle.get("price_ts")
                was_pending = self.items[i].get("pending")
                _mark(self.items[i], candle["close"])
                _apply_pending(self.items[i], candle)
                if was_pending and not self.items[i].get("pending"):
                    filled.append(i)
        if filled:
            self.publish("state", self.snapshot())
            return
        for i in ids:
            if now - self._last_tick.get(i, 0) >= 0.5:
                self._last_tick[i] = now
                with self.lock:
                    it = self.items[i]
                    payload = {"id": i, "symbol": symbol, "price": it["price"],
                               "price_ts": candle.get("price_ts"), "candle": candle,
                               "open_trade": it.get("open_trade")}
                self.publish("tick", payload)

    def poll_loop(self) -> None:
        """Live prices for sources with no WebSocket (Fortell, most user-written ones).

        Two different clocks: the forming candle is re-read every few seconds for the price,
        and the closed candles are re-fetched once, just after each candle closes.
        """
        while True:
            with self.lock:
                pairs = list(self._poll.items())
            now = time.time()
            for pair, st in pairs:
                st = self._poll_pair(pair, st, now)
                with self.lock:
                    if pair in self._poll:
                        self._poll[pair] = st
            time.sleep(2)

    def _pair_has_open(self, source: str, symbol: str, tf: str) -> bool:
        """True if any strategy on this (source, symbol, timeframe) holds an open position,
        on paper or live. Paper shows up as an item's ``open_trade``; a live position shows up
        in the trader's book under a connection that trades on this source."""
        with self.lock:
            for i in self._ids_for(source, symbol, tf):
                it = self.items.get(i) or {}
                if it.get("open_trade") and it.get("timeframe") == tf:
                    return True
        try:
            held = self.trader.positions()
        except Exception:  # noqa: BLE001 - a read error must not pin the cadence either way
            return False
        for key, pos in held.items():
            conn, _, psym = key.partition(":")
            if psym != symbol:
                continue
            try:
                s = versions.for_position(pos, self.cfg)   # the version it opened under
            except Exception:  # noqa: BLE001
                s = None
            if s is None:
                continue
            if s.timeframe == tf and source_for_conn(s, conn, self.cfg) == source:
                return True
        return False

    def _poll_pair(self, pair, st: Dict, now: float) -> Dict:
        """Poll one pair once, returning its next schedule. A clean poll resets the failure
        count to the normal cadence; a failure backs it off exponentially (capped) rather
        than retrying every 60s, so one rate-limited source cannot hold its own limit down."""
        source, symbol, tf = pair
        tf_s = data.timeframe_ms(tf) / 1000
        try:
            did_work = False
            if now >= st.get("next_close", 0):
                did_work = True
                self._refresh_pair(source, symbol, tf)
                with self.lock:
                    buf = self.candles.get(pair) or []
                last = buf[-1]["ts"] / 1000 if buf else now
                st["next_close"] = last + 2 * tf_s + 2   # the bar after the last closed one
                self.publish("state", self.snapshot())
            if now >= st.get("next_price", 0):
                did_work = True
                tight = max(15.0, min(tf_s / 20, 60.0))
                # A pair with an open position (paper or live) keeps the tight cadence so
                # fills and stops see prices often; a pair with nothing open relaxes to a few
                # minutes, which is where most of the saved requests come from.
                st["next_price"] = now + (tight if self._pair_has_open(source, symbol, tf)
                                          else POLL_IDLE_PRICE)
                c = data.forming(source, symbol, tf)
                with self.lock:
                    self.ws["polled_ok"] = True
                if c:
                    self._price_tick(source, symbol, tf,
                                     {"open_ts": c["ts"], "close_ts": c["ts"] + data.timeframe_ms(tf),
                                      "open": c["open"], "high": c["high"], "low": c["low"],
                                      "close": c["close"], "price_ts": int(now * 1000)})
            if did_work:                        # an actual poll succeeded: back to the normal cadence
                st["fail"] = 0
        except Exception:  # noqa: BLE001 - one bad source must not stop the others
            fails = st.get("fail", 0) + 1
            st["fail"] = fails
            delay = min(POLL_BACKOFF_BASE * 2 ** (fails - 1), POLL_BACKOFF_MAX)
            st["next_price"] = now + delay
            st["next_close"] = now + delay
            with self.lock:
                self.ws["polled_ok"] = False
            traceback.print_exc()
        return st

    def watch_active_file(self) -> None:
        while True:
            try:
                self._poll_watched_files()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(2)

    def _poll_watched_files(self) -> None:
        """One pass over the files an open page must hear about: the deployments file (what is
        watched) and the news-checks file (a check recorded from the command line). A change to the
        news file publishes a fresh snapshot, so the Activity feed, the waiting count and the alert
        all appear without a reload; the page re-reads the stages from that snapshot's news events."""
        dep = state.home() / deployments.FILE
        m = dep.stat().st_mtime if dep.exists() else 0.0
        if m != self._active_mtime:
            self._active_mtime = m
            self.sync_active()
        news = state.home() / newsgate.FILE
        try:
            st = news.stat()
            nm = (st.st_mtime, st.st_size)   # size too: two appends in one second still differ
        except OSError:
            nm = (0.0, 0)
        if nm != self._news_mtime:
            self._news_mtime = nm
            self.publish("state", self.snapshot())

    def stream_loop(self) -> None:
        backoff = 1
        while True:
            key = self._streams_key
            if not key:
                time.sleep(1)
                continue
            try:
                self._sock = WebSocket(WS_BASE + key)
                with self.lock:
                    self.ws["connected"] = True
                self.publish("ws", {"connected": True})
                backoff = 1
                # catch up on candles that closed while disconnected
                for sym, tf in {tuple(s.split("@kline_")) for s in key.split("/")}:
                    self._refresh_pair("binance", sym.upper(), tf)
                self.publish("state", self.snapshot())
                for msg in self._sock.messages():
                    if key != self._streams_key:
                        break
                    self._on_message(msg)
            except Exception:  # noqa: BLE001 - network errors: reconnect
                pass
            finally:
                if self._sock:
                    self._sock.close()
                self._sock = None
                with self.lock:
                    self.ws["connected"] = False
                self.publish("ws", {"connected": False})
            if key == self._streams_key:  # dropped, not a deliberate restart
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)

    def _on_message(self, msg: str) -> None:
        d = json.loads(msg).get("data", {})
        k = d.get("k")
        if not k:
            return
        symbol, tf, source = k["s"].upper(), k["i"], "binance"
        now = time.time()
        candle = {"open_ts": k["t"], "close_ts": k["T"] + 1, "open": float(k["o"]), "high": float(k["h"]),
                  "low": float(k["l"]), "close": float(k["c"]), "price_ts": d.get("E", int(now * 1000))}
        with self.lock:
            self.ws["last_message_at"] = int(now)
        if k.get("x"):  # candle closed: append it and evaluate immediately
            closed = {"ts": k["t"], "open": float(k["o"]), "high": float(k["h"]), "low": float(k["l"]),
                      "close": float(k["c"]), "volume": float(k["v"])}
            with self.lock:
                buf = self.candles.setdefault((source, symbol, tf), [])
                if not buf or buf[-1]["ts"] < closed["ts"]:
                    buf.append(closed)
                    del buf[:-BARS]
                self.forming.pop((source, symbol, tf), None)
            self._recompute(source, symbol, tf)
            self.publish("state", self.snapshot())
            return
        self._price_tick(source, symbol, tf, candle)

    def start(self) -> None:
        threading.Thread(target=self.watch_active_file, daemon=True).start()
        threading.Thread(target=self.stream_loop, daemon=True).start()
        threading.Thread(target=self.poll_loop, daemon=True).start()
        threading.Thread(target=self.reconcile_loop, daemon=True).start()
        threading.Thread(target=self.accounts_loop, daemon=True).start()
        threading.Thread(target=self.floor_odds_loop, daemon=True).start()
        threading.Thread(target=self.review_loop, daemon=True).start()


# ----------------------------------------------------------------- HTTP

class _Handler(BaseHTTPRequestHandler):
    live: Live
    token: str = ""
    port: int = 0
    protocol_version = "HTTP/1.1"

    def _host_ok(self) -> bool:
        """Only answer requests addressed to this machine (blocks DNS-rebinding attacks).

        Bound to loopback (the default), that means exactly 127.0.0.1 or localhost. Bound
        wider on purpose (``--host 0.0.0.0``), any IP ADDRESS is accepted but no hostname
        is: a rebinding attack needs a name it controls, and a bare IP cannot be rebound.
        """
        host = (self.headers.get("Host") or "").lower()
        name, _, port = host.rpartition(":")
        name = name.strip("[]")
        if port != str(self.port):
            return False
        if name in ("127.0.0.1", "localhost", "::1"):
            return True
        if self.bind_host in ("127.0.0.1", "localhost", "::1"):
            return False
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def _token_ok(self) -> bool:
        """POSTs must carry the per-run token embedded in the page. Other websites cannot read it,
        and the custom header cannot be sent cross-site without a CORS preflight we never answer."""
        return pysecrets.compare_digest(self.headers.get("X-Opentradingagents-Token") or "", self.token)

    def log_message(self, *args):
        pass

    def _bytes(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path in ("/", "/index.html"):
            page = HTML.read_text().replace(
                "</head>", f'<meta name="opentradingagents-token" content="{self.token}">\n</head>', 1)
            page = page.replace('src="/static/app.js"', f'src="/static/app.js?v={_static_stamp()}"')
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/manifest.webmanifest":
            # lets a browser install this as a desktop app: its own window, its own icon in
            # the Dock, and the desktop alerts it already sends stop depending on a tab
            self._bytes(200, json.dumps({
                "name": "Open Trading Agents", "short_name": "Open Trading Agents",
                "start_url": "/", "scope": "/", "display": "standalone",
                "background_color": "#0b0b0c", "theme_color": "#0b0b0c",
                "description": "Live trading signals from strategies watched on your own machine.",
                "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml",
                           "purpose": "any maskable"}],
            }).encode(), "application/manifest+json")
        elif u.path.startswith("/static/"):
            # The page is ES modules now, served from dashboard/static. No build step: the
            # browser does the importing, so a missing symbol is a named error in the
            # console instead of a dead frame.
            name = u.path[len("/static/"):]
            f = STATIC / name
            # top-level files, plus the venues/ logo subfolder (venue brand marks).
            ok_name = bool(re.fullmatch(r"[\w.-]+", name) or re.fullmatch(r"venues/[\w.-]+", name))
            if not name or ".." in name or not ok_name or not f.is_file():
                return self._json(404, {"error": "not found"})
            types = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                     ".svg": "image/svg+xml", ".png": "image/png"}
            body = f.read_bytes()
            if f.suffix == ".js":
                # Every relative import carries the newest file's stamp, so one edited module
                # changes the URL of every module that reaches it. no-store should be enough
                # on its own; this makes "did it reload?" a question nobody has to ask.
                body = _stamp_imports(body.decode())
            self._bytes(200, body, types.get(f.suffix, "application/octet-stream"))
        elif u.path == "/icon.svg":
            self._bytes(200, ICON.encode(), "image/svg+xml")
        elif u.path == "/api/state":
            self._json(200, self.live.snapshot())
        elif u.path == "/api/deployments":
            self._json(200, {"deployments": versions.annotate(deployments.summary(), self.live.cfg)})
        elif u.path == "/api/version":
            # One running row's version against its files now, with the difference line by line.
            # Local files only. Names and code come from files: the page escapes all of it.
            try:
                self._json(200, versions.diff(q.get("strategy", ""), q.get("symbol", ""),
                                              q.get("mode") or "paper", q.get("venue") or None, self.live.cfg))
            except Exception as e:  # noqa: BLE001
                self._json(404, {"error": str(e)})
        elif u.path == "/api/trial":
            # The side-by-side trials of one strategy and market (version_trial.py), open ones scored
            # on the candles the card reads. Names come from files: the page escapes all of it.
            try:
                self._json(200, version_trial.status(q.get("strategy") or None, q.get("symbol") or None,
                                                     self.live.cfg))
            except Exception as e:  # noqa: BLE001
                self._json(404, {"error": str(e)})
        elif u.path == "/api/library":
            self._json(200, library.search(
                kind=q.get("kind", "indicators"), q=q.get("q", ""), family=q.get("family") or None,
                sort=q.get("sort", "popular"), limit=min(int(q.get("limit", 50)), 200),
                offset=int(q.get("offset", 0)),
                min_implementations=int(q.get("min_implementations", 0)),
                source=q.get("source") or None))
        elif u.path == "/api/library/item":
            # an unknown slug (or kind) is a 404 the page can word as "not found", kept apart
            # from a real server fault so the page never blames the server for a missing item
            try:
                self._json(200, library.get(q.get("kind", "indicators"), q["slug"]))
            except ValueError as e:
                self._json(404, {"error": str(e)})
        elif u.path == "/api/library/families":
            self._json(200, library.summary())
        elif u.path == "/api/library/image":
            # Fetched from luxalgo.com on first view and cached outside the repository, so
            # 50MB of screenshots are not in everyone's install.
            try:
                self._bytes(200, library.image_path(q.get("kind", "indicators"), q["slug"]).read_bytes(),
                            "image/png")
            except Exception as e:  # noqa: BLE001 - a missing picture must not break a page
                self._json(404, {"error": str(e)})
        elif u.path == "/api/profile":
            self._json(200, state.onboarding())
        elif u.path == "/api/desk/scorecards":
            # Read-only: per-strategy realised P&L / win% and the account equity series,
            # aggregated from the closed trades the journal already records. Nothing here
            # opens, closes or changes a trade.
            self._json(200, desk_stats.scorecards(trader.journal(1_000_000)))
        elif u.path == "/api/paper":
            self._json(200, {"paper": paper.tracks(self.live.cfg)})
        elif u.path == "/api/paper/detail":
            self._json(200, paper.detail(q["strategy"], q["symbol"], self.live.cfg))
        elif u.path == "/api/review/latest":
            # The most recent stored journal review, or an empty marker. Read-only.
            self._json(200, review.latest() or {"review": None})
        elif u.path == "/api/strategy":
            # The strategy's own page: local files only, never a venue. An unknown name (or a
            # path-traversal attempt, which is never a discovered strategy) is a 404.
            try:
                self._json(200, strategy_page.info(q.get("name", "")))
            except spec.SpecError as e:
                self._json(404, {"error": str(e)})
            except Exception as e:  # noqa: BLE001
                self._json(400, {"error": str(e)})
        elif u.path == "/api/news-checks":
            # what was held back, and what it would have done since. Reads prices, so on request only
            try:
                self._json(200, {"held_back": newsgate.held_back(self.live.cfg)})
            except Exception as e:  # noqa: BLE001
                self._json(400, {"error": str(e)})
        elif u.path == "/api/stages":
            self._json(200, {"stages": deployments.stages(), "steps": list(deployments.STAGES)})
        elif u.path == "/api/runs":
            full = state.read_runs(q.get("strategy") or None)
            # Variant counts ("best of N tried on this market") are read off the whole history
            # per strategy, before any filter below narrows what is returned.
            by_strat = {}
            for r in full:
                by_strat.setdefault(r.get("strategy"), []).append(r)
            # Every run keeps its trades, and the Desk polls this list: a hundred runs of
            # three hundred trades is megabytes a minute. One run asked for by number gets
            # them; the list gets everything else.
            if q.get("n"):
                runs = [r for r in full if str(r.get("n")) == q["n"]]
            else:
                runs = [{k: v for k, v in r.items() if k != "trades"} for r in full]
            for r in runs:
                r["variants"] = variants.for_run(by_strat.get(r.get("strategy")) or [r], r)
            self._json(200, {"runs": runs, "rules": state.load_config()["rules"],
                             "rules_chosen_by_you": not state.rules_are_default()})
        elif u.path == "/api/lessons":
            # Cheap and read-only: no run log is touched on a poll. The page escapes everything,
            # and the notice travels with the list so a reader is reminded these are notes, not rules.
            self._json(200, lessons.load())
        elif u.path == "/api/exchanges":
            self._json(200, self.live.exchanges())
        elif u.path == "/api/connections/setup":
            try:
                self._json(200, finish_setup(self.live.trader, q["name"], self.live.cfg))
            except Exception as e:  # noqa: BLE001
                self._json(400, {"error": str(e)})
        elif u.path == "/api/events":
            self._events()
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if not (self._host_ok() and self._token_ok()):
            return self._json(403, {"error": "this page is out of date. Reload the dashboard page and try again"})
        u = urllib.parse.urlparse(self.path)
        T = self.live.trader
        hide: List[str] = []
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if u.path == "/api/activate":
                deployments.send_to_paper(body["strategy"], body["symbol"], tags=deployments.DASHBOARD)
            elif u.path == "/api/deactivate":
                deployments.discard(body["strategy"], body["symbol"], tags=deployments.DASHBOARD)
            elif u.path == "/api/connections/add":
                secret = {k: body[k] for k in ("api_key", "secret", "password", "wallet_address", "private_key")
                          if body.get(k)}
                hide = list(secret.values())   # a venue's error text must never show them back
                res = T.add_connection(body.get("name", ""), body, secret)
                floor = body.get("max_total_loss_usd")
                if floor is not None:   # chosen while connecting: the only moment the size is known
                    state.set_limit("max_total_loss_usd", float(floor))
                    res["max_total_loss_usd"] = float(floor)
                return self._json(200, res)
            elif u.path == "/api/connections/test":
                try:
                    return self._json(200, T.test_connection(body["name"]))
                except Exception:
                    try:
                        hide = list((secrets.load(body["name"]) or {}).values())
                    except Exception:  # noqa: BLE001 - the original error is the one to show
                        pass
                    raise
            elif u.path == "/api/connections/remove":
                T.remove_connection(body["name"])
                return self._json(200, {"ok": True})
            elif u.path == "/api/connections/limits":
                # The limits the user kept in "Finish setup", written the same way the CLI
                # writes them so the floor rules and chosen_by_you stay correct.
                return self._json(200, apply_limits(body.get("limits") or {}, self.live))
            elif u.path == "/api/ccxt/install":
                threading.Thread(target=self.live.install_ccxt, daemon=True).start()
                return self._json(202, {"ok": True})
            elif u.path == "/api/promote":
                # Step 3's Go live and step 2's Try it on paper are the same door. Going
                # live adds a deployment; the paper one is left running underneath it.
                if body.get("to") == "live":
                    try:
                        ready = paper.check_ready(body["strategy"], body["symbol"], self.live.cfg,
                                                  bool(body.get("anyway")), venue=body["venue"])
                    except paper.NotReady as e:
                        # Not a failure: the page asks the person, and posts again with
                        # anyway if they have read it. The CLI's --anyway is the same choice.
                        return self._json(409, {"error": f"{body['strategy']} on {str(body['symbol']).upper()} "
                                                         f"has not finished its practice run. {e.says}",
                                                "not_ready": True, "says": e.says, "missing": e.missing,
                                                "strategy": body["strategy"], "symbol": str(body["symbol"]).upper()})
                    res = deployments.go_live(body["strategy"], body["symbol"], body["venue"],
                                              body.get("account"), body.get("approval", "ask"),
                                              tags=deployments.DASHBOARD,
                                              checked=ready["track"].get("fingerprint"))
                else:
                    res = deployments.send_to_paper(body["strategy"], body["symbol"],
                                                    tags=deployments.DASHBOARD)
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"promoted": res, "deployments": deployments.summary()})
            elif u.path == "/api/news-check/answer":
                # The user's own answer to a news check. The page is the only place to give it:
                # the CLI can record what an agent found, never answer for the user.
                # A browser always sends one of these headers with a POST, a script does not. It stops an
                # agent answering by habit; a program that forges a browser is beyond any local check.
                if not (self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")):
                    return self._json(403, {"error": "the news answer is the user's own: give it on the dashboard page"})
                s, symbol, step = spec.get(body["strategy"]), str(body["symbol"]).upper(), body.get("step")
                res = newsgate.answer(s.news_check, s.name, symbol, step, body.get("answer"),
                                      body.get("reason") or "", about=body["check"])
                started = None
                if body.get("answer") == "go" and step == "paper" and body.get("start"):
                    started = deployments.send_to_paper(s.name, symbol)
                    threading.Thread(target=self.live.sync_active, daemon=True).start()
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"answer": res, "started": started,
                                        "status": newsgate.status(s.news_check, s.name, symbol, step)})
            elif u.path == "/api/version/switch":
                # The user's own choice, on the page. A browser always sends one of these headers with
                # a POST, a script does not; an agent switches from the CLI, with --confirm-switch
                # after the user said yes. The live checks are the same either way (versions.switch).
                if not (self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")):
                    return self._json(403, {"error": "switching is the user's own choice: make it on the dashboard "
                                                     "page, or from the CLI with --confirm-switch after their yes"})
                try:
                    res = versions.switch(body["strategy"], body["symbol"], body.get("mode") or "paper",
                                          body.get("venue") or None, self.live.cfg, anyway=bool(body.get("anyway")),
                                          confirmed=True, tags=deployments.DASHBOARD)
                except versions.SwitchRefused as e:
                    return self._json(409, {"error": str(e), "refused": True, "missing": e.missing,
                                            "can_anyway": all(m.get("escapable") for m in e.missing)})
                threading.Thread(target=self.live.sync_active, daemon=True).start()
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path in ("/api/trial/start", "/api/trial/end"):
                # Paper only, but keep switches the paper row, so like a switch it is the user's own
                # choice on the page (a browser sends one of these headers with a POST, a script does
                # not); an agent uses version-trial from the CLI, keep with --confirm-switch.
                if not (self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")):
                    return self._json(403, {"error": "this is the user's own choice: make it on the dashboard page, "
                                                     "or from the CLI with version-trial"})
                try:
                    if u.path == "/api/trial/start":
                        res = version_trial.start(body["strategy"], body["symbol"], self.live.cfg,
                                                  tags=deployments.DASHBOARD)
                    else:
                        res = version_trial.end(body["strategy"], body["symbol"], body.get("outcome") or "",
                                                confirmed=True, cfg=self.live.cfg, tags=deployments.DASHBOARD)
                except versions.SwitchRefused as e:
                    return self._json(409, {"error": str(e), "refused": True, "missing": e.missing})
                except version_trial.TrialRefused as e:
                    return self._json(409, {"error": e.says, "refused": True, "step": e.step})
                if res.get("switch"):
                    threading.Thread(target=self.live.sync_active, daemon=True).start()
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path == "/api/stop":
                res = deployments.stop_live(body["strategy"], body["symbol"], body.get("venue"),
                                            tags=deployments.DASHBOARD)
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"stopped": res, "deployments": deployments.summary()})
            elif u.path == "/api/discard":
                res = deployments.discard(body["strategy"], body.get("symbol"), tags=deployments.DASHBOARD)
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"discarded": res, "deployments": deployments.summary()})
            elif u.path == "/api/profile":
                # The same six questions the chat asks. One definition, two places to
                # answer it, so neither can tell the user something the other contradicts.
                for k, v in (body.get("answers") or {}).items():
                    if k == "notes":
                        state.set_profile(notes=v)
                    else:
                        state.answer(k, v, from_dashboard=True)
                return self._json(200, state.onboarding())
            elif u.path == "/api/rules":
                # Editing a rule re-decides every strategy that has a run on record, which
                # is the whole point of showing them as settings rather than as a readout.
                for k, v in (body.get("rules") or {}).items():
                    if k not in state.DEFAULT_CONFIG["rules"]:
                        raise ValueError(f"unknown rule {k!r}")
                    state.set_rule(k, float(v))
                rules = state.load_config()["rules"]
                return self._json(200, {"rules": rules, "chosen_by_you": not state.rules_are_default(),
                                        "strategies": reevaluate(rules)})
            elif u.path == "/api/trade-settings":
                res = self.live.set_trade_settings(body["strategy"], body["symbol"], body.get("connection"),
                                                   body.get("mode", "off"))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path == "/api/approvals/decide":
                res = T.decide(body["id"], bool(body.get("approve")))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path == "/api/kill":
                res = T.kill(bool(body.get("on")), source="dashboard")
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            elif u.path == "/api/lessons":
                # The user is on the page: added_by is "you", and the journal records it as a
                # dashboard change. A refusal (limit, near-duplicate, secret, bad text) is a 400
                # with the plain sentence the page shows inline.
                act = body.get("action")
                me = {"source": "you"}
                if act == "add":
                    return self._json(200, lessons.add(body.get("text"), about=body.get("about"),
                                                       strategy=body.get("strategy"), added_by=me))
                if act == "edit":
                    kw = {"added_by": me}
                    if "about" in body:
                        kw["about"] = body.get("about")
                    if "strategy" in body:
                        kw["strategy"] = body.get("strategy")
                    return self._json(200, lessons.edit(body.get("id"), body.get("text"), **kw))
                if act == "remove":
                    return self._json(200, lessons.remove(body.get("id"), added_by=me))
                raise ValueError("unknown lessons action")
            else:
                return self._json(404, {"error": "not found"})
            threading.Thread(target=self.live.sync_active, daemon=True).start()
            self._json(200, {"ok": True, "watching": deployments.listed(watched())})
        except newsgate.Hold as e:
            # Not a failure either: the page shows what was found and asks the person.
            self._json(409, {"error": str(e), "news_hold": True, "status": e.status})
        except Exception as e:  # noqa: BLE001
            self._json(400, {"error": secrets.redact(str(e), hide)})

    def _events(self):
        q: queue.Queue = queue.Queue(maxsize=500)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        with self.live.lock:
            self.live.subscribers.append(q)
        try:
            first = f"event: state\ndata: {json.dumps(self.live.snapshot(), default=str)}\n\n"
            self.wfile.write(first.encode())
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                except queue.Empty:
                    msg = ": keep-alive\n\n"
                self.wfile.write(msg.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with self.live.lock:
                if q in self.live.subscribers:
                    self.live.subscribers.remove(q)


def _own_addresses() -> List[str]:
    """This machine's own usable IPs, so the warning can say where the dashboard is
    reachable. Loopback and link-local are left out: they are not how another device
    reaches this one. IPv6 is bracketed so the result is a URL you can paste."""
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            try:
                ip = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if ip.is_loopback or ip.is_link_local:
                continue
            addr = f"[{ip}]" if ip.version == 6 else str(ip)
            if addr not in out:
                out.append(addr)
    except OSError:
        pass
    return out


def _page_token() -> str:
    """Token the dashboard page must send with every action. Kept across restarts (owner-only
    file) so an open tab keeps working after the dashboard is restarted."""
    import os
    path = state.home() / "page-token"
    if path.exists() and len(path.read_text().strip()) >= 32:
        return path.read_text().strip()
    token = pysecrets.token_urlsafe(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    return token


def serve(cfg: Dict, host: str, port: int, open_browser: bool) -> None:
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{port}"
    live = Live(cfg)
    handler = type("Handler", (_Handler,), {"live": live, "token": _page_token(), "port": port,
                                            "bind_host": host})
    try:
        server = ThreadingHTTPServer((host, port), handler)
    except OSError:  # already running: just show it
        print(json.dumps({"dashboard": url, "already_running": True}), flush=True)
        if open_browser:
            webbrowser.open(url)
        return
    server.daemon_threads = True
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(json.dumps({"warning": "this dashboard is reachable from your network, not just "
                                     "this computer. Anyone who can open the page can stop "
                                     "trading, change settings and place orders. Use "
                                     "--host 127.0.0.1 unless you need it.",
                          "bound_to": f"{host}:{port}",
                          "from_another_device": [f"http://{a}:{port}" for a in _own_addresses()]}),
              flush=True)

    def quiet_errors(request, client_address):  # a browser tab closing mid-request is normal
        import sys as _sys
        if not isinstance(_sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)):
            ThreadingHTTPServer.handle_error(server, request, client_address)

    server.handle_error = quiet_errors
    live.start()
    print(json.dumps({"dashboard": url, "watching": deployments.listed(watched())}), flush=True)
    if open_browser:
        webbrowser.open(url)
    server.serve_forever()
