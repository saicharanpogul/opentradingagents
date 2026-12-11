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
import re
import queue
import socket
import secrets as pysecrets
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import (backtest, data, deployments, library, paper, signals, spec,
               state, trader)
from .providers import hyperliquid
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
    return deployments.send_to_paper(strategy, symbol)


def deactivate(strategy: str, symbol: str) -> Dict:
    """The old name for discarding. Stopping watching was always the same as giving up on a
    strategy; a position it holds is left to its stop-loss at the exchange."""
    return {"discarded": deployments.discard(strategy, symbol)}


def set_trade_settings(strategy: str, symbol: str, connection: Optional[str], mode: str, source: str) -> Dict:
    """Choose where and how a running strategy trades: the old spelling of promoting to
    live or switching it off.

    Kept because the page still posts to it and the trade command still offers it. It is one
    door onto the same deployments, not a second way of storing the answer, so there is
    nothing here that can drift from what step 4 shows.
    """
    if mode not in trader.MODES:
        raise ValueError(f"mode must be one of: {', '.join(trader.MODES)}")
    symbol = symbol.upper()
    if not deployments.for_strategy(strategy, symbol):
        raise ValueError(f"{strategy} on {symbol} is not running. Send it to paper first.")
    if mode == "off":
        live = [d for d in deployments.for_strategy(strategy, symbol)
                if d["mode"] == "live" and d.get("approval") != "off"]
        if live:
            deployments.stop_live(strategy, symbol)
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
        deployments.go_live(strategy, symbol, connection, approval=mode)
    w = next((x for x in watched() if x["strategy"] == strategy and x["symbol"] == symbol), None)
    t = (w or {}).get("trade") or {}
    conn = trader.Trader.__new__(trader.Trader).connections().get(t.get("connection")) or {}
    trader._journal("trade_settings", strategy=strategy, symbol=symbol, connection=t.get("connection"),
                    mode=t.get("mode"), source=source, testnet=conn.get("testnet"))
    return {"ok": True, "strategy": strategy, "symbol": symbol, "connection": t.get("connection"),
            "mode": t.get("mode"), "exchange": conn.get("exchange"), "real_money": (not conn.get("testnet")) if conn else None}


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
                "hyperliquid": "hyperliquid"}


def venue_source(entry: Optional[Dict]) -> Optional[str]:
    """The data source of the exchange this strategy is set to trade on, if it has one."""
    settings = (entry or {}).get("trade") or {}
    if settings.get("mode", "off") == "off" or not settings.get("connection"):
        return None
    conn = state.read_json(trader.CONNECTIONS, {}).get(settings["connection"])
    if not conn:
        return None
    if conn.get("dex"):   # a Hyperliquid connection that trades one HIP-3 dex, e.g. xyz = tradexyz
        return next((src for src, dex in hyperliquid.DEXES.items() if dex == conn["dex"]), None)
    return VENUE_SOURCE.get(conn.get("kind")) or VENUE_SOURCE.get(conn.get("exchange") or "")


def reevaluate(rules: Dict) -> List[Dict]:
    """Re-decide the latest run of every strategy that has one. Shared by the page and the
    CLI so a rule change reads the same in the dashboard and in the chat."""
    out = []
    for name in sorted({r["strategy"] for r in state.read_runs()}):
        latest = max(state.read_runs(name), key=lambda r: r["n"])
        out.append({"strategy": name, "run": latest["n"], "was": latest.get("verdict"),
                    **backtest.verdict(latest.get("metrics") or {}, rules)})
    return out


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


def _entry_for(strategy: str, symbol: str) -> Optional[Dict]:
    return next((a for a in watched() if a["strategy"] == strategy and a["symbol"] == symbol), None)


def evaluate(s: spec.Strategy, symbol: str, candles: List[dict], cfg: Dict, log: bool = True,
             source: Optional[str] = None) -> Tuple[Dict, Optional[Dict]]:
    """Backtest + current signal for one strategy x market. Returns (item, new_signal_or_None)."""
    ex = cfg["execution"]
    bt = backtest.run(s, candles, fee_bps=ex["fee_bps"], slippage_bps=ex["slippage_bps"])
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


def scan_active(cfg: Dict) -> Dict:
    """One-off evaluation of every active pair (used by `opentradingagents scan`)."""
    rows, errors = [], []
    for a in watched():
        try:
            s = spec.get(a["strategy"])
            src = strategy_source(s, cfg, a)
            item, _ = evaluate(s, a["symbol"], _load_candles(src, a["symbol"], s.timeframe), cfg, source=src)
            rows.append(item)
        except Exception as e:  # noqa: BLE001
            errors.append({"strategy": a["strategy"], "symbol": a["symbol"], "error": str(e)})
    return {"rows": rows, "errors": errors, "signal_log": signal_log(50)}


# ----------------------------------------------------------------- live engine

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
        self._last_tick: Dict[str, float] = {}
        self.trader = trader.Trader(cfg, publish=self.publish)
        self.live_positions: List[Dict] = []
        self.ccxt_status = {"installing": False, "error": None}
        self._exchanges: Optional[List[Dict]] = None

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
                active.append({**live, "activated_at": a.get("activated_at"), "trade": trade})
            ws = dict(self.ws)
        return {"server_time": int(time.time()), "ws": ws, "active": active,
                "deployments": deployments.summary(),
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
        for a in watched():
            if a["symbol"] != symbol:
                continue
            try:
                s = spec.get(a["strategy"])
            except spec.SpecError:
                continue
            if s.timeframe != timeframe or strategy_source(s, self.cfg, a) != source:
                continue
            try:
                item, new_sig = evaluate(s, symbol, candles, self.cfg, source=source)
            except Exception as e:  # noqa: BLE001
                item, new_sig = {"id": f"{s.name}:{symbol}", "strategy": s.name, "symbol": symbol,
                                 "timeframe": timeframe, "state": "Error", "error": str(e)}, None
            if forming:
                item["candle"] = forming
                _mark(item, forming["close"])
                item["price_ts"] = forming.get("price_ts")
                _apply_pending(item, forming)
            with self.lock:
                self.items[item["id"]] = item
            if new_sig:
                self.publish("signal", new_sig)
                self._dispatch(s, a, new_sig)

    # ---- trading
    def _dispatch(self, s: spec.Strategy, active_entry: Dict, sig: Dict) -> None:
        settings = active_entry.get("trade") or {}
        if settings.get("mode", "off") == "off":
            return
        v1 = signals.make(s.name, s.version, sig["symbol"], data.timeframe_ms(s.timeframe), s.timeframe,
                          sig["bar_ts"], sig["action"], sig["price"], sig["stop"], sig["target"], sig["reason"])

        def run():
            try:
                self.trader.handle_signal(v1, settings, s.risk)
            except Exception as e:  # noqa: BLE001 - never let a trading error kill the live loop
                self.publish("trade", trader._journal("failed", signal=v1["id"], error=str(e)))
            self.publish("state", self.snapshot())

        threading.Thread(target=run, daemon=True).start()

    def trading_snapshot(self) -> Dict:
        summ = self.trader.summary()
        live = {f"{p['connection']}:{p['symbol']}": p.get("live") for p in self.live_positions}
        for pos in summ["positions"]:
            pos["live"] = live.get(f"{pos['connection']}:{pos['symbol']}")
        from .adapters import ccxt_connector, local_adapters
        summ["ccxt"] = {"installed": ccxt_connector.ccxt_available(), **self.ccxt_status}
        summ["local_adapters"] = local_adapters()
        return summ

    def reconcile_loop(self) -> None:
        while True:
            try:
                if self.trader.positions():
                    before = len(self.trader.positions())
                    self.live_positions = self.trader.reconcile()
                    self.publish("positions", {"positions": self.live_positions})
                    if len(self.trader.positions()) != before:
                        self.publish("state", self.snapshot())
                else:
                    self.live_positions = []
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
        act = watched()
        pairs = set()
        for a in act:
            try:
                s = spec.get(a["strategy"])
            except spec.SpecError:
                continue
            pairs.add((strategy_source(s, self.cfg, a), a["symbol"], s.timeframe))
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
        with self.lock:
            self._poll = {p: self._poll.get(p, {}) for p in pairs - streamed}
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
            try:
                if strategy_source(spec.get(it["strategy"]), self.cfg, _entry_for(it["strategy"], symbol)) == source:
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
                source, symbol, tf = pair
                tf_s = data.timeframe_ms(tf) / 1000
                try:
                    if now >= st.get("next_close", 0):
                        self._refresh_pair(source, symbol, tf)
                        with self.lock:
                            buf = self.candles.get(pair) or []
                        last = buf[-1]["ts"] / 1000 if buf else now
                        st["next_close"] = last + 2 * tf_s + 2   # the bar after the last closed one
                        self.publish("state", self.snapshot())
                    if now >= st.get("next_price", 0):
                        st["next_price"] = now + max(15.0, min(tf_s / 20, 60.0))
                        c = data.forming(source, symbol, tf)
                        with self.lock:
                            self.ws["polled_ok"] = True
                        if c:
                            self._price_tick(source, symbol, tf,
                                             {"open_ts": c["ts"], "close_ts": c["ts"] + data.timeframe_ms(tf),
                                              "open": c["open"], "high": c["high"], "low": c["low"],
                                              "close": c["close"], "price_ts": int(now * 1000)})
                    with self.lock:
                        if pair in self._poll:
                            self._poll[pair] = st
                except Exception:  # noqa: BLE001 - one bad source must not stop the others
                    st["next_price"] = now + 60
                    st["next_close"] = now + 60
                    with self.lock:
                        self.ws["polled_ok"] = False
                    traceback.print_exc()
            time.sleep(2)

    def watch_active_file(self) -> None:
        path = state.home() / deployments.FILE
        while True:
            try:
                m = path.stat().st_mtime if path.exists() else 0.0
                if m != self._active_mtime:
                    self._active_mtime = m
                    self.sync_active()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(2)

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
                "name": "opentradingagents", "short_name": "trading",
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
            if not name or "/" in name or ".." in name or not f.is_file():
                return self._json(404, {"error": "not found"})
            types = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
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
            self._json(200, {"deployments": deployments.summary()})
        elif u.path == "/api/library":
            self._json(200, library.search(
                kind=q.get("kind", "indicators"), q=q.get("q", ""), family=q.get("family") or None,
                sort=q.get("sort", "popular"), limit=min(int(q.get("limit", 50)), 200),
                offset=int(q.get("offset", 0)),
                min_implementations=int(q.get("min_implementations", 0))))
        elif u.path == "/api/library/item":
            self._json(200, library.get(q.get("kind", "indicators"), q["slug"]))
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
        elif u.path == "/api/paper":
            self._json(200, {"paper": paper.tracks(self.live.cfg)})
        elif u.path == "/api/paper/detail":
            self._json(200, paper.detail(q["strategy"], q["symbol"], self.live.cfg))
        elif u.path == "/api/stages":
            self._json(200, {"stages": deployments.stages(), "steps": list(deployments.STAGES)})
        elif u.path == "/api/runs":
            runs = state.read_runs(q.get("strategy") or None)
            # Every run keeps its trades, and the Desk polls this list: a hundred runs of
            # three hundred trades is megabytes a minute. One run asked for by number gets
            # them; the list gets everything else.
            if q.get("n"):
                runs = [r for r in runs if str(r.get("n")) == q["n"]]
            else:
                runs = [{k: v for k, v in r.items() if k != "trades"} for r in runs]
            self._json(200, {"runs": runs, "rules": state.load_config()["rules"],
                             "rules_chosen_by_you": not state.rules_are_default()})
        elif u.path == "/api/exchanges":
            self._json(200, self.live.exchanges())
        elif u.path == "/api/events":
            self._events()
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if not (self._host_ok() and self._token_ok()):
            return self._json(403, {"error": "this page is out of date. Reload the dashboard page and try again"})
        u = urllib.parse.urlparse(self.path)
        T = self.live.trader
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if u.path == "/api/activate":
                deployments.send_to_paper(body["strategy"], body["symbol"])
            elif u.path == "/api/deactivate":
                deployments.discard(body["strategy"], body["symbol"])
            elif u.path == "/api/connections/add":
                secret = {k: body[k] for k in ("api_key", "secret", "password", "wallet_address", "private_key")
                          if body.get(k)}
                res = T.add_connection(body.get("name", ""), body, secret)
                floor = body.get("max_total_loss_usd")
                if floor is not None:   # chosen while connecting: the only moment the size is known
                    state.set_limit("max_total_loss_usd", float(floor))
                    res["max_total_loss_usd"] = float(floor)
                return self._json(200, res)
            elif u.path == "/api/connections/test":
                return self._json(200, T.test_connection(body["name"]))
            elif u.path == "/api/connections/remove":
                T.remove_connection(body["name"])
                return self._json(200, {"ok": True})
            elif u.path == "/api/ccxt/install":
                threading.Thread(target=self.live.install_ccxt, daemon=True).start()
                return self._json(202, {"ok": True})
            elif u.path == "/api/promote":
                # Step 3's Go live and step 2's Try it on paper are the same door. Going
                # live adds a deployment; the paper one is left running underneath it.
                if body.get("to") == "live":
                    paper.check_ready(body["strategy"], body["symbol"], self.live.cfg,
                                      bool(body.get("anyway")))
                    res = deployments.go_live(body["strategy"], body["symbol"], body["venue"],
                                              body.get("account"), body.get("approval", "ask"))
                else:
                    res = deployments.send_to_paper(body["strategy"], body["symbol"])
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"promoted": res, "deployments": deployments.summary()})
            elif u.path == "/api/stop":
                res = deployments.stop_live(body["strategy"], body["symbol"], body.get("venue"))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"stopped": res, "deployments": deployments.summary()})
            elif u.path == "/api/discard":
                res = deployments.discard(body["strategy"], body.get("symbol"))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, {"discarded": res, "deployments": deployments.summary()})
            elif u.path == "/api/profile":
                # The same six questions the chat asks. One definition, two places to
                # answer it, so neither can tell the user something the other contradicts.
                for k, v in (body.get("answers") or {}).items():
                    if k == "notes":
                        state.set_profile(notes=v)
                    else:
                        state.answer(k, v)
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
                res = T.kill(bool(body.get("on")))
                self.live.publish("state", self.live.snapshot())
                return self._json(200, res)
            else:
                return self._json(404, {"error": "not found"})
            threading.Thread(target=self.live.sync_active, daemon=True).start()
            self._json(200, {"ok": True, "watching": watched()})
        except Exception as e:  # noqa: BLE001
            self._json(400, {"error": str(e)})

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
    print(json.dumps({"dashboard": url, "watching": watched()}), flush=True)
    if open_browser:
        webbrowser.open(url)
    server.serve_forever()
