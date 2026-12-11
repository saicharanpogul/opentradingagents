"""Turns opentradingagents signals into exchange orders through an adapter (CCXT or local).

Per active strategy the user picks a connection and a mode:
  off  - signals only, never touches the exchange (default)
  ask  - every ENTRY waits for Approve/Skip in the dashboard; it expires with the signal
  auto - entries are placed immediately
Exits of positions opentradingagents opened are always placed immediately (ask and auto); the
stop-loss sits on the exchange from the moment the position opens.

Files in ~/.opentradingagents: connections.json (no keys), positions.json (what opentradingagents opened),
approvals.json, trades.jsonl (append-only journal), kill.json.
"""
import json
import threading
import time
from typing import Callable, Dict, List, Optional

from . import adapters, markets, risk, secrets, signals, state

CONNECTIONS, POSITIONS, APPROVALS, JOURNAL = "connections.json", "positions.json", "approvals.json", "trades.jsonl"
MODES = ("off", "ask", "auto")


class TradeError(RuntimeError):
    pass


def _journal(event: str, **fields) -> Dict:
    entry = {"at": int(time.time()), "event": event, **fields}
    with open(state.home() / JOURNAL, "a") as f:
        f.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
    return entry


def journal(limit: int = 100) -> List[Dict]:
    p = state.home() / JOURNAL
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()][-limit:][::-1]


class Trader:
    def __init__(self, cfg: Dict, publish: Callable[[str, Dict], None] = lambda e, p: None):
        self.cfg = cfg
        self.publish = publish
        self.lock = threading.RLock()
        self._adapters: Dict[str, adapters.BaseAdapter] = {}

    # ------------------------------------------------------------ connections
    def connections(self) -> Dict[str, Dict]:
        return state.read_json(CONNECTIONS, {})

    def add_connection(self, name: str, conn: Dict, secret: Dict[str, str]) -> Dict:
        name = name.strip()
        if not name or not all(c.isalnum() or c in "-_ " for c in name):
            raise TradeError("give the connection a simple name (letters, numbers, spaces, - or _)")
        dex = conn.get("dex")   # which of a venue's markets this connection trades (Hyperliquid's HIP-3 dexes)
        conn = {"kind": conn.get("kind", "ccxt"), "exchange": conn.get("exchange"), "adapter": conn.get("adapter"),
                "testnet": bool(conn.get("testnet", True)), "leverage": float(conn.get("leverage") or 1),
                "margin_mode": conn.get("margin_mode") or "isolated", "added_at": int(time.time())}
        if dex:
            conn["dex"] = str(dex)
        if conn["leverage"] < 1 or conn["leverage"] > 125:
            raise TradeError("leverage must be between 1 and 125")
        try:
            result = adapters.build(conn, secret).check()  # test BEFORE saving anything
        except adapters.AdapterError as e:
            hint = ""
            if not conn["testnet"] and any(w in str(e).lower() for w in ("api-key", "apikey", "api key", "invalid key",
                                                                          "-2008", "-2014", "-2015", "10003")):
                hint = (" If these are Demo Trading or testnet keys, switch 'practice with fake money' on: "
                        "practice keys only work on the practice servers.")
            raise TradeError(f"{e}.{hint}") from e
        if isinstance(result.get("balance"), (int, float)):
            conn["baseline_equity"] = float(result["balance"])   # the floor is measured from here
            conn["baseline_at"] = int(time.time())
        secrets.save(name, secret)
        all_ = self.connections()
        all_[name] = conn
        state.write_json(CONNECTIONS, all_)
        self._adapters.pop(name, None)
        _journal("connection_added", connection=name, exchange=conn["exchange"] or conn["adapter"],
                 testnet=conn["testnet"])
        return {"ok": True, "connection": name, **result}

    def remove_connection(self, name: str) -> None:
        if any(p["connection"] == name for p in self.positions().values()):
            raise TradeError("close the positions on this connection first (or use the kill switch)")
        all_ = self.connections()
        all_.pop(name, None)
        state.write_json(CONNECTIONS, all_)
        secrets.delete(name)
        self._adapters.pop(name, None)
        _journal("connection_removed", connection=name)

    def adapter(self, name: str) -> adapters.BaseAdapter:
        if name not in self._adapters:
            conn = self.connections().get(name)
            if not conn:
                raise TradeError(f"no connection called {name!r}")
            secret = secrets.load(name)
            if secret is None:
                raise TradeError(f"the keys for {name!r} are missing from the keychain; reconnect it")
            self._adapters[name] = adapters.build(conn, secret)
        return self._adapters[name]

    def test_connection(self, name: str) -> Dict:
        return self.adapter(name).check()

    # ------------------------------------------------------------ state
    def positions(self) -> Dict[str, Dict]:
        return state.read_json(POSITIONS, {})

    def _save_positions(self, p: Dict) -> None:
        state.write_json(POSITIONS, p)

    def approvals(self, pending_only: bool = True) -> List[Dict]:
        now = time.time()
        all_ = state.read_json(APPROVALS, {})
        changed = False
        for a in all_.values():
            if a["status"] == "pending" and now > a["expires_at"]:
                a["status"] = "expired"
                changed = True
        if changed:
            state.write_json(APPROVALS, all_)
        rows = sorted(all_.values(), key=lambda a: -a["created_at"])
        return [a for a in rows if a["status"] == "pending"] if pending_only else rows[:50]

    def kill_on(self) -> bool:
        return bool(state.read_json("kill.json", {}).get("on"))

    def account_state(self, connection: str) -> Dict:
        """What this connection has lost since it was added, and how close the exchange's
        own floor is. Both None when they cannot be read: the gate then says so."""
        conn = self.connections().get(connection) or {}
        out = {"account_loss": None, "venue_loss_room": None, "baseline_equity": conn.get("baseline_equity")}
        try:
            ad = self.adapter(connection)
            out["venue_loss_room"] = ad.loss_room()
            base = conn.get("baseline_equity")
            if base is not None:
                out["account_loss"] = round(float(base) - ad.balance(""), 6)
        except (adapters.AdapterError, TradeError, KeyError):
            pass
        return out

    def _ctx(self, connection: Optional[str] = None) -> Dict:
        day = risk.utc_day_start()
        rows = journal(2000)
        acct = self.account_state(connection) if connection else {}
        return {"kill": self.kill_on(), "open_positions": len(self.positions()),
                "account_loss": acct.get("account_loss"), "venue_loss_room": acct.get("venue_loss_room"),
                "pnl_today": sum(r.get("pnl") or 0 for r in rows if r["event"] == "closed" and r["at"] >= day),
                "orders_last_hour": sum(1 for r in rows if r["event"] == "opened" and r["at"] >= time.time() - 3600)}

    # ------------------------------------------------------------ signals
    def handle_signal(self, sig: Dict, settings: Optional[Dict], strategy_risk: Dict) -> Optional[Dict]:
        """Called once per NEW signal. settings = {"connection", "mode": off|ask|auto}."""
        if not settings or not settings.get("connection"):
            return None
        if settings.get("mode", "off") == "off":
            # Off means stop TRADING, not abandon a trade. An exit for a position this engine
            # opened still goes through, because the alternative is a live position whose
            # strategy has decided to leave and cannot - left to its stop-loss alone.
            held = self.positions().get(f"{settings['connection']}:{sig['symbol']}")
            if not (sig["action"] == "exit" and held and held["strategy"] == sig["strategy"]):
                return None
        if time.time() > sig["expires_at"]:
            return _journal("skipped", signal=sig["id"], reason="signal expired before it could be traded")
        with self.lock:
            key = f"{settings['connection']}:{sig['symbol']}"
            pos = self.positions().get(key)
            if sig["action"] == "exit":
                if pos and pos["strategy"] == sig["strategy"]:
                    return self._close(key, "exit signal")
                return None
            want = signals.side(sig)
            if pos and pos["strategy"] != sig["strategy"]:
                return self._reject(sig, settings, [f"{sig['symbol']} already has a position from {pos['strategy']}"])
            if pos and pos["side"] == want:
                return None  # already in it
            if pos:  # opposite signal from the same strategy: flip = close now, then enter
                self._close(key, "reversed by a new signal")
            order = self._size(sig, settings, strategy_risk)
            problems = risk.check(order, self._ctx(settings["connection"]), self.cfg)
            if problems:
                return self._reject(sig, settings, problems)
            # entries are placed one at a time, each sized on fresh price and free margin
            return self._place(sig, settings, strategy_risk, settings["mode"])

    def _place(self, sig: Dict, settings: Dict, strategy_risk: Dict, mode: str) -> Dict:
        """Size on the CURRENT price and free margin, refuse stale signals, check limits, then ask or open."""
        if time.time() > sig["expires_at"]:
            ev = _journal("skipped", signal=sig["id"], strategy=sig["strategy"], symbol=sig["symbol"],
                          reason="the signal expired before it could be placed")
            self.publish("trade", ev)
            return ev
        order = self._size(sig, settings, strategy_risk)
        stale = self._stale(sig, order["price"])
        if stale:
            ev = _journal("skipped", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                          symbol=sig["symbol"], reason=stale)
            self.publish("trade", ev)
            return ev
        # Positions are keyed connection:symbol, so a second strategy opening the same market
        # would overwrite the first one's record and leave it open at the exchange with
        # nothing tracking it. handle_signal checks this when the signal arrives; an approval
        # is decided later, by which time another strategy may have taken the market.
        held = self.positions().get(f"{settings['connection']}:{sig['symbol']}")
        if held and held["strategy"] != sig["strategy"]:
            return self._reject(sig, settings,
                                [f"{sig['symbol']} already has a position from {held['strategy']}"])
        problems = risk.check(order, self._ctx(settings["connection"]), self.cfg)
        if problems:
            return self._reject(sig, settings, problems)
        if mode == "ask":
            return self._ask(sig, settings, order, strategy_risk)
        return self._open(sig, settings, order)

    def _stale(self, sig: Dict, price: float) -> Optional[str]:
        """Why this signal should no longer be entered at ``price`` (None = still fine)."""
        d = 1 if signals.side(sig) == "long" else -1
        ref, stop, target = sig["ref_price"], sig.get("stop"), sig.get("target")
        if stop is not None and (price - stop) * d <= 0:
            return f"price {price:,.2f} is already past the stop {stop:,.2f}"
        if target is not None and (target - price) * d <= 0:
            return f"price {price:,.2f} already reached the target {target:,.2f}"
        dist = abs(ref - stop) if stop is not None else 0
        drift = abs(price - ref)
        limit = float(self.cfg["execution"].get("max_signal_drift", 0.5))
        if dist > 0 and drift > limit * dist:
            return (f"price moved {drift / ref * 100:.2f}% since the signal ({drift / dist:.0%} of the stop distance, "
                    f"limit {limit:.0%}); the setup is stale")
        return None

    def _size(self, sig: Dict, settings: Dict, strategy_risk: Dict) -> Dict:
        ad = self.adapter(settings["connection"])
        conn = self.connections()[settings["connection"]]
        price = ad.price(sig["symbol"])
        bal = ad.balance(sig["symbol"])
        free = ad.free_margin(sig["symbol"])
        lim = self.cfg["limits"]
        stop = sig["stop"]
        risk_usd = min(bal * float(strategy_risk.get("risk_per_trade_pct", 1.0)) / 100, lim["max_risk_per_trade_usd"])
        dist = abs(price - stop) if stop is not None else 0.0
        qty = risk_usd / dist if dist > 0 else 0.0
        # never ask for more margin than is free (other positions use some); keep 5% for fees
        qty = min(qty, min(max(free, 0.0) * conn["leverage"] * 0.95, lim["max_notional_usd"]) / price)
        wanted = qty
        qty = ad.round_qty(sig["symbol"], qty)
        mkt = markets.resolve(sig["symbol"], ad, conn.get("exchange") or conn.get("kind"))
        return {"symbol": sig["symbol"], "side": signals.side(sig), "qty": qty, "price": price, "stop": stop,
                "market": mkt.as_dict(), "wanted_qty": wanted,
                "target": sig["target"], "risk_usd": round(dist * qty, 2), "balance": bal, "free_margin": free,
                "leverage": conn["leverage"], "margin_mode": conn["margin_mode"]}

    def _reject(self, sig, settings, problems) -> Dict:
        e = _journal("rejected", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                     symbol=sig["symbol"], reasons=problems)
        self.publish("trade", e)
        return e

    def _ask(self, sig, settings, order, strategy_risk=None) -> Dict:
        all_ = state.read_json(APPROVALS, {})
        a = {"id": sig["id"], "signal": sig, "connection": settings["connection"], "order": order,
             "strategy_risk": strategy_risk or {},
             "status": "pending", "created_at": int(time.time()), "expires_at": sig["expires_at"]}
        all_[a["id"]] = a
        state.write_json(APPROVALS, all_)
        _journal("approval_requested", signal=sig["id"], connection=settings["connection"], order=order)
        self.publish("approval", a)
        return a

    def decide(self, approval_id: str, approve: bool) -> Dict:
        with self.lock:
            all_ = state.read_json(APPROVALS, {})
            a = all_.get(approval_id)
            if not a or a["status"] != "pending":
                raise TradeError("this request is no longer waiting for an answer")
            if time.time() > a["expires_at"]:
                a["status"] = "expired"
                state.write_json(APPROVALS, all_)
                raise TradeError("this request expired: the signal is too old to trade")
            a["status"] = "approved" if approve else "skipped"
            a["decided_at"] = int(time.time())
            state.write_json(APPROVALS, all_)
            if not approve:
                e = _journal("skipped", signal=a["id"], reason="you skipped it")
                self.publish("trade", e)
                return a
            settings = {"connection": a["connection"], "mode": "ask"}
            # the world moved while you decided: re-size on fresh price/margin and refuse a stale setup
            return self._place(a["signal"], settings, a.get("strategy_risk") or {}, "auto")

    def _open(self, sig, settings, order) -> Dict:
        ad = self.adapter(settings["connection"])
        try:
            res = ad.open(sig["symbol"], order["side"], order["qty"], order["stop"], order["target"],
                          order["leverage"], order["margin_mode"],
                          float(self.cfg["execution"].get("max_slippage_pct", 0.2)))
        except adapters.NoFillError as e:
            ev = _journal("skipped", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                          symbol=sig["symbol"], reason=f"no fill within the allowed slippage ({e})")
            self.publish("trade", ev)
            return ev
        except adapters.AdapterError as e:
            ev = _journal("failed", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                          symbol=sig["symbol"], error=str(e), protection=isinstance(e, adapters.ProtectionError))
            self.publish("trade", ev)
            return ev
        key = f"{settings['connection']}:{sig['symbol']}"
        pos = {"connection": settings["connection"], "strategy": sig["strategy"], "symbol": sig["symbol"],
               "side": order["side"], "qty": res["qty"], "entry": res["price"], "stop": order["stop"],
               "target": order["target"], "order_id": res["order_id"], "stop_order_id": res["stop_order_id"],
               "target_order_id": res.get("target_order_id"), "signal": sig["id"], "opened_at": int(time.time()),
               "expected_price": order["price"]}
        p = self.positions()
        p[key] = pos
        self._save_positions(p)
        ev = _journal("opened", **pos, warnings=res.get("warnings", []))
        self.publish("trade", ev)
        return ev

    def _close(self, key: str, why: str) -> Dict:
        p = self.positions()
        pos = p.get(key)
        if not pos:
            return {}
        try:
            res = self.adapter(pos["connection"]).close(pos["symbol"])
        except adapters.AdapterError as e:
            ev = _journal("failed", connection=pos["connection"], symbol=pos["symbol"], error=str(e), action="close")
            self.publish("trade", ev)
            return ev
        p.pop(key, None)
        self._save_positions(p)
        price = res.get("price")
        d = 1 if pos["side"] == "long" else -1
        pnl = round((price - pos["entry"]) * pos["qty"] * d, 4) if price else None
        ev = _journal("closed", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
                      side=pos["side"], qty=pos["qty"], entry=pos["entry"], exit=price, pnl=pnl, reason=why,
                      order_id=res.get("order_id"))
        self.publish("trade", ev)
        return ev

    # ------------------------------------------------------------ reconcile / kill
    def reconcile(self) -> List[Dict]:
        """Detect positions the exchange closed (stop or target hit). Returns live position details."""
        out, p, changed = [], self.positions(), False
        for key, pos in list(p.items()):
            try:
                live = self.adapter(pos["connection"]).position(pos["symbol"])
            except Exception as e:  # noqa: BLE001 - network: try again next round
                out.append({**pos, "live": None, "error": str(e)})
                continue
            if live is None:
                p.pop(key)
                changed = True
                try:  # the other protective order (target after a stop, or stop after a target) is still live
                    self.adapter(pos["connection"]).cleanup(pos["symbol"])
                except Exception as e:  # noqa: BLE001 - report loudly: a leftover order is dangerous
                    self.publish("trade", _journal("failed", connection=pos["connection"], symbol=pos["symbol"],
                                                   error=f"could not cancel leftover orders: {e}", action="cleanup"))
                d = 1 if pos["side"] == "long" else -1
                fills = None
                try:
                    fills = self.adapter(pos["connection"]).exit_fills(pos["symbol"], pos["side"],
                                                                       int(pos["opened_at"]) * 1000)
                except Exception:  # noqa: BLE001
                    fills = None
                if fills:
                    exit_px, fee, estimated = fills["price"], fills.get("fee") or 0.0, False
                else:  # exchange cannot tell us: estimate from the current price
                    try:
                        exit_px = self.adapter(pos["connection"]).price(pos["symbol"])
                    except Exception:  # noqa: BLE001
                        exit_px = None
                    fee, estimated = 0.0, True
                why = "closed at the exchange"
                if exit_px is not None:
                    to_stop = abs(exit_px - pos["stop"])
                    to_target = abs(exit_px - pos["target"]) if pos.get("target") else float("inf")
                    why = "stop-loss hit at the exchange" if to_stop <= to_target else "target hit at the exchange"
                pnl = round((exit_px - pos["entry"]) * pos["qty"] * d - fee, 4) if exit_px else None
                ev = _journal("closed", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
                              side=pos["side"], qty=pos["qty"], entry=pos["entry"], exit=exit_px, pnl=pnl, fee=fee,
                              reason=why, estimated=estimated)
                self.publish("trade", ev)
            else:
                out.append({**pos, "live": live})
        if changed:
            self._save_positions(p)
        return out

    def kill(self, on: bool) -> Dict:
        state.write_json("kill.json", {"on": on, "at": int(time.time())})
        _journal("kill_switch", on=on)
        closed = []
        if on:
            with self.lock:
                for a in self.approvals():
                    self.decide(a["id"], False)
                for key in list(self.positions()):
                    closed.append(self._close(key, "kill switch"))
        self.publish("trade", {"event": "kill_switch", "on": on, "closed": len(closed)})
        return {"kill_switch": on, "closed": closed}

    def rebaseline(self, connection: str) -> Dict:
        """Measure the total-loss floor from the account's equity NOW. Needed after a deposit
        or a withdrawal, which would otherwise read as profit or loss."""
        conns = self.connections()
        if connection not in conns:
            raise TradeError(f"no connection called {connection!r}")
        conns[connection]["baseline_equity"] = float(self.adapter(connection).balance(""))
        conns[connection]["baseline_at"] = int(time.time())
        state.write_json(CONNECTIONS, conns)
        _journal("floor_rebaselined", connection=connection, equity=conns[connection]["baseline_equity"])
        return {"ok": True, "connection": connection, "baseline_equity": conns[connection]["baseline_equity"]}

    def floors(self) -> Dict:
        """Per connection: what it has lost since it was added, your floor, and the venue's."""
        out = {}
        for name in self.connections():
            st = self.account_state(name)
            out[name] = {**st, "max_total_loss_usd": self.cfg["limits"].get("max_total_loss_usd")}
        return out

    def summary(self) -> Dict:
        return {"kill_switch": self.kill_on(), "keys_stored_in": secrets.backend(),
                "connections": [{"name": n, **{k: v for k, v in c.items()}} for n, c in self.connections().items()],
                "positions": list(self.positions().values()), "approvals": self.approvals(),
                "journal": journal(200),
                "limits": dict(self.cfg["limits"]), "limits_are_default": state.limits_are_default(),
                "execution": {k: self.cfg["execution"].get(k) for k in ("max_slippage_pct", "max_signal_drift")}}
