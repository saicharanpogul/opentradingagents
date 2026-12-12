"""Fortell (https://fortell.finance) as an exchange: Phoenix perps on an evaluation or funded account.


Symbols: opentradingagents symbols map to Fortell market ids by stripping the quote currency,
so BTCUSDT -> PHOENIX-PERP-BTC and AAPL -> PHOENIX-PERP-AAPL.

Sizes: Fortell trades whole LOTS worth `lotUsd` each, so quantities are rounded in USD
notional, not in base units. `minOrderUsd` is one lot.

ponytail: stdlib urllib, no SDK. Ledger comes from the connection ("challenge" = paper).
"""
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional

from dashboard import ratelimit
from dashboard.adapters import AdapterError, BaseAdapter, NoFillError

BASE = "https://api.fortell.finance/v1/agent"
#: One back-off record is shared with the data provider (``providers/fortell.py``) under
#: this name, so a 429 on either path stops Fortell calls everywhere until the quota resets.
VENUE = "fortell"
RETRY_AFTER_FIELDS = ("retryAfterSeconds",)
#: Fortell refuses an order outright with one of these, and nothing fills.
REFUSALS = {"slippage": "the price moved past your slippage limit",
            "margin_short": "not enough free margin",
            "leverage_above_max": "leverage above this market's maximum",
            "post_above_max": "size above the most this order may post"}
QUOTES = ("USDT", "USDC", "USD", "PERP")


def market_id(symbol: str) -> str:
    s = symbol.upper().replace("PHOENIX-PERP-", "")
    for q in QUOTES:
        if len(s) > len(q) and s.endswith(q):
            s = s[: -len(q)]
            break
    return f"PHOENIX-PERP-{s}"


def _num(row: Dict, *keys, default=None):
    """First present numeric field: Fortell suffixes prices/amounts with Usd."""
    for k in keys:
        v = row.get(k)
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                pass
    return default


class Adapter(BaseAdapter):
    label = "Fortell"

    def __init__(self, connection: Dict, secret: Dict[str, str]):
        super().__init__(connection, secret)
        self.key = (secret.get("api_key") or secret.get("secret") or "").strip()
        if not self.key:
            raise AdapterError("Fortell needs your fk_live_... key in the API key field")
        self.ledger = connection.get("ledger") or "challenge"
        if self.ledger == "funded":
            # funded orders are UNSIGNED builds the owner signs in their wallet (scope
            # funded-build), so no unattended strategy can place them. Evaluation only.
            raise AdapterError("Fortell funded accounts need you to sign each order in your "
                               "wallet, so they cannot be traded automatically. Use the evaluation.")
        self._markets: Dict[str, Dict] = {}
        self._markets_at = 0.0

    # ------------------------------------------------------------------ transport

    def _call(self, method: str, path: str, params: Optional[Dict] = None, body: Optional[Dict] = None) -> Dict:
        # Honour a rate-limit the data provider or an earlier call already hit: fail fast
        # without a network call so a blocked key is never hammered on every endpoint. A
        # trader path then degrades normally -- an order becomes a failed/rejected event and
        # reconcile keeps the position to retry once the block lifts.
        until = ratelimit.blocked_until(VENUE)
        if until:
            raise AdapterError(f"Fortell has rate-limited this key until {ratelimit.until_text(until)}; "
                               f"not calling it until then")
        url = f"{BASE}{path}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "User-Agent": "opentradingagents/0.1",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raw = e.read() or b""
            if e.code == 429:
                secs = ratelimit.retry_after_seconds(raw, getattr(e, "headers", None), RETRY_AFTER_FIELDS)
                if secs:
                    until = ratelimit.record(VENUE, secs)
                    raise AdapterError(f"Fortell has rate-limited this key until "
                                       f"{ratelimit.until_text(until)}; not calling it until then") from e
            raise AdapterError(f"Fortell {method} {path} failed ({e.code}): {raw.decode()[:400]}") from e
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
            raise AdapterError(f"Fortell {method} {path} failed: {e}") from e
        err = out.get("error")
        if err:
            if isinstance(err, dict) and err.get("code") == "api_key_scope":
                raise AdapterError(f"your Fortell key is missing the {err.get('needs')} scope "
                                   f"(make a new key on fortell.finance with it enabled)")
            raise AdapterError(f"Fortell {path}: {err}")
        return out

    def _market(self, symbol: str) -> Dict:
        """One market's row.

        ``detail: "full"`` is required, not preferred: the compact answer is a
        columns/rows table carrying no marketId, lotUsd, fresh or reason, every one of
        which this adapter reads.
        """
        mid = market_id(symbol)
        if time.time() - self._markets_at > 20 or mid not in self._markets:
            res = self._call("GET", "/perps/markets", {"ledger": self.ledger, "detail": "full"})
            rows = res.get("markets")
            if not isinstance(rows, list):
                # Never let an unfamiliar shape become "this market does not exist": that
                # reads like a typo in the symbol and hides an API change for hours.
                raise AdapterError(f"Fortell /perps/markets did not return a market list "
                                   f"(it sent: {', '.join(sorted(res))}). The API shape may "
                                   f"have changed; this adapter needs detail=full.")
            self._markets = {m["marketId"]: m for m in rows if m.get("marketId")}
            self._markets_at = time.time()
        m = self._markets.get(mid)
        if not m:
            known = ", ".join(sorted(self._markets)[:6])
            raise AdapterError(f"{symbol} is not a Fortell market ({mid}). Known markets "
                               f"start: {known}, ... ({len(self._markets)} in total)")
        return m

    def _account(self) -> Dict:
        """The ledger's account block from /perps/positions (equity, margin room, open positions)."""
        res = self._call("GET", "/perps/positions", {"ledger": self.ledger})
        acct = res.get(self.ledger) or res.get("challenge") or res.get("funded") or {}
        if not acct:
            raise AdapterError(f"no Fortell {self.ledger} account on this key")
        return acct

    # ------------------------------------------------------------------ account

    def check(self) -> Dict:
        who = self._call("GET", "/whoami")
        scopes = who.get("scopes") or []
        if "trade-evaluation" not in scopes:
            raise AdapterError("this Fortell key can only read. Make one with the trade-evaluation "
                               f"scope to place orders (this key has: {', '.join(scopes) or 'read'}).")
        acct = self._account()
        equity = _num(acct, "equityUsd", "capitalUsd", default=0.0)
        return {"ok": True, "balance": equity, "currency": "USD",
                "account": f"{self.ledger} · {who.get('name') or who.get('keyId') or 'key'}",
                "scopes": who.get("scopes")}

    def balance(self, symbol: str) -> float:
        return _num(self._account(), "equityUsd", "capitalUsd", default=0.0)

    def free_margin(self, symbol: str) -> float:
        acct = self._account()
        lim = acct.get("limits") or {}
        room = _num(lim, "openMarginRoomUsd")
        per_pos = _num(lim, "maxMarginPerPositionUsd")
        # openMarginRoomUsd is a LIMIT on margin (the evaluation's size), not the cash behind it:
        # after a loss it still says 100 while the account holds 99.84, and a position sized to
        # the limit is refused ("margin_short"). Whatever is smallest bites first.
        equity = _num(acct, "equityUsd")
        cash = equity - _num(acct, "marginInUseUsd", default=0.0) if equity is not None else None
        caps = [c for c in (room, cash, per_pos) if c is not None]
        return max(min(caps), 0.0) if caps else 0.0

    def max_notional(self, symbol: str, free: float, leverage: float, max_slippage_pct: float) -> float:
        """Fortell's own rule, so the account is not left 5% under-used: at the fill price, the
        margin posted must cover the position (value / leverage) plus the taker fee, and nothing
        else is held back. Sized at the worst fill the slippage limit allows, so a fill at the
        edge of it still fits. Without a published fee, the generic reserve applies."""
        m = self._market(symbol)
        fee_bps = _num(m, "takerFeeBps")
        if fee_bps is None:
            return super().max_notional(symbol, free, leverage, max_slippage_pct)
        lev = min(float(leverage), float(m.get("maxLeverage") or 1))  # what open() will send
        worst = 1 + max(float(max_slippage_pct), 0.0) / 100
        return max(free, 0.0) / (1 / lev + fee_bps / 1e4) / worst

    #: Fortell's "family" in our vocabulary.
    KINDS = {"crypto": "perp", "equity": "stock", "commodity": "commodity", "fx": "fx"}

    def market(self, symbol: str) -> Optional[Dict]:
        m = self._market(symbol)
        price, lot_usd = float(m["markUsd"]), float(m["lotUsd"])
        return {"base": m["symbol"], "quote": "USDC",
                "kind": self.KINDS.get(m.get("family"), "perp"),
                "lot": lot_usd / price if price else None,   # a lot is priced in USD, not base units
                "min_notional": _num(m, "minOrderUsd"),
                "max_leverage": _num(m, "maxLeverage")}

    def loss_room(self) -> Optional[float]:
        """Fortell closes the account at its drawdown rail: this is what is left of it."""
        return _num(self._account(), "lossRoomUsd")

    def account_summary(self, symbol: Optional[str] = None) -> Optional[Dict]:
        """The full account-aware card for a Fortell evaluation, read from the same account
        block the rest of this adapter uses -- no extra endpoint. Fortell exposes the
        account's size (``capitalUsd``), what it is worth now (``equityUsd``), the drawdown
        room left before it is closed (``lossRoomUsd``) and its per-position margin ceiling
        (``maxMarginPerPositionUsd``), which is the largest position the venue itself
        allows. The evaluation's goal lives elsewhere, in ``/progress``: the profit target
        (``criteria.profit.targetUsd``), how far is left (``levels.toTargetUsd``), when it
        ends (``challenge.endsAt``) and the pass rules (``rules.pass``). That read is
        best-effort: without it the card still shows the account, just not the goal."""
        acct = self._account()
        prog = self._progress()
        crit, levels = prog.get("criteria") or {}, prog.get("levels") or {}
        ends_at = _num(prog.get("challenge") or {}, "endsAt")
        lim = acct.get("limits") or {}
        equity = _num(acct, "equityUsd", "capitalUsd", default=0.0)
        capital = _num(acct, "capitalUsd", "startingCapitalUsd")
        per_pos = _num(lim, "maxMarginPerPositionUsd") or _num(acct, "maxMarginPerPositionUsd")
        days_left = round(max(0.0, (ends_at - time.time()) / 86400), 1) if ends_at else None
        rules = (prog.get("rules") or {}).get("pass")
        name = acct.get("name") or acct.get("accountId")
        label = f"{self.ledger} evaluation" if self.ledger == "challenge" else f"{self.ledger} account"
        if name:
            label = f"{label} ({name})"
        return {"label": label,
                "equity_usd": equity,
                "capital_usd": capital,
                "loss_room_usd": _num(acct, "lossRoomUsd"),
                "max_notional_usd": per_pos,
                "max_open_margin_usd": _num(lim, "maxOpenMarginUsd") or _num(acct, "maxOpenMarginUsd"),
                "auto_close_at_margin_pct": _num(acct, "autoCloseAtMarginPct"),
                "days_left": days_left,
                "profit_target_usd": _num(crit.get("profit") or {}, "targetUsd"),
                "to_target_usd": _num(levels, "toTargetUsd"),
                "pass_rules": [str(r) for r in rules] if isinstance(rules, list) else None,
                "drawdown_mode": (prog.get("maxLoss") or {}).get("mode"),
                "active": True,
                "currency": "USD"}

    def _progress(self) -> Dict:
        """The evaluation's goal and rules. Never fatal: an older key or a venue hiccup
        just leaves the goal off the card."""
        try:
            res = self._call("GET", "/progress", {"ledger": self.ledger})
        except Exception:  # noqa: BLE001
            return {}
        return res if isinstance(res, dict) else {}

    def price(self, symbol: str) -> float:
        m = self._market(symbol)
        if not m.get("tradable") or not m.get("fresh", True):
            raise AdapterError(f"{symbol} is not tradable right now: {m.get('reason') or 'stale price'}")
        return float(m["markUsd"])

    # ------------------------------------------------------------------ sizing

    def round_qty(self, symbol: str, qty: float) -> float:
        m = self._market(symbol)
        price, lot_usd = float(m["markUsd"]), float(m["lotUsd"])
        min_usd = float(m.get("minOrderUsd") or lot_usd)
        lots = int(qty * price / lot_usd)  # whole lots, rounded down
        notional = lots * lot_usd
        return 0.0 if notional < min_usd else notional / price

    # ------------------------------------------------------------------ positions

    def position(self, symbol: str) -> Optional[Dict]:
        mid = market_id(symbol)
        acct = self._account()
        row = next((p for p in acct.get("positions") or [] if p.get("marketId") == mid), None)
        if not row:
            return None
        entry = _num(row, "entryUsd", "entryPriceUsd", "entry", default=0.0)
        qty = _num(row, "baseQty", "qty", "sizeBase")
        if qty is None:  # size is in lots / USD notional on Fortell
            notional = _num(row, "sizeUsd", "notionalUsd")
            if notional is None:
                lots = _num(row, "lots", default=0.0)
                notional = lots * float(self._market(symbol)["lotUsd"])
            qty = notional / entry if entry else 0.0
        return {"side": str(row.get("side", "")).lower(), "qty": abs(qty), "entry": entry,
                "liquidation": _num(row, "autoClosePriceUsd"),
                "unrealized_pnl": _num(row, "unrealizedPnlUsd", "pnlUsd", default=0.0)}

    def exit_fills(self, symbol: str, side: str, since_ms: int) -> Optional[Dict]:
        """Fortell's own record of the deals that closed ``side`` since ``since_ms``.

        The reply is ``{"trades": [...]}``, one row per deal (a partial close is its own
        row). ``exitUsd`` already includes spread and slippage, so the only cost on top of
        the price move is ``feeUsd`` plus ``fundingUsd``; ``netPnlUsd`` is after both and is
        what the evaluation counts, so it is passed through as ``pnl``."""
        mid = market_id(symbol)
        since = int(since_ms / 1000)
        res = self._call("GET", "/perps/positions", {
            "ledger": self.ledger, "closed": json.dumps({"market": mid, "from": since, "limit": 20})})
        rows = res.get("trades")
        if rows is None:  # older shape: keyed by ledger
            acct = res.get(self.ledger) or res.get("challenge") or {}
            rows = acct.get("closed") or []
        rows = [r for r in rows
                if r.get("marketId") == mid and str(r.get("side", "")).lower() == side
                and r.get("state", "closed") == "closed"
                and (_num(r, "closedAt", default=since) or since) >= since]
        qty = notional = fee = net = 0.0
        has_net = bool(rows)
        for r in rows:
            px = _num(r, "exitUsd", "exitPriceUsd", "exit")
            if not px:
                return None  # a deal without a price: do not invent one
            q = _num(r, "size", "baseQty", "qty")
            if q is None:
                q = _num(r, "lots", default=0.0) * float(self._market(symbol)["lotUsd"]) / px
            q = abs(q)
            qty += q
            notional += q * px
            fee -= _num(r, "feeUsd", default=0.0) + _num(r, "fundingUsd", default=0.0)
            n = _num(r, "netPnlUsd")
            if n is None:
                has_net = False
            else:
                net += n
        if qty <= 0:
            return None
        out = {"price": notional / qty, "qty": qty, "fee": round(fee, 6)}
        if has_net:
            out["pnl"] = round(net, 6)
        return out

    # ------------------------------------------------------------------ orders

    def open(self, symbol: str, side: str, qty: float, stop: float, target: Optional[float],
             leverage: float, margin_mode: str, max_slippage_pct: float = 0.2) -> Dict:
        m = self._market(symbol)
        lev = min(float(leverage), float(m.get("maxLeverage") or 1))  # 2x on stocks, 5x on crypto
        body = {
            "marketId": m["marketId"],
            "side": side,
            "baseQty": qty,
            "leverage": lev,
            "stopLoss": stop,                      # placed WITH the entry, server-side
            "slippageBps": max(5, min(500, int(round(max_slippage_pct * 100)))),
            "clientOrderId": _client_id(symbol, side, qty, stop),
            "tag": "opentradingagents",
        }
        if target is not None:
            body["takeProfit"] = target
        body["ledger"] = self.ledger   # Fortell requires it on every order and never picks one
        res = self._call("POST", "/perps/open", body=body)

        # Never decide "nothing filled" from a field name we guessed. Fortell refuses with
        # a named reason and fills nothing ("a refusal is never a retry"); anything else is
        # confirmed by reading the position back, which is the only account of what is
        # really open. Guessing here once left a live position the engine did not know it
        # had: no stop of ours, no reconcile, and the kill switch could not close it.
        refusal = str(res.get("reason") or res.get("refused") or "").lower()
        if refusal in REFUSALS:
            raise NoFillError(f"{REFUSALS[refusal]} ({refusal})")
        pos = self.position(symbol)
        if pos is None or pos["qty"] <= 0:
            raise NoFillError(res.get("message") or refusal or "nothing filled within the slippage limit")
        price, filled = pos["entry"], pos["qty"]
        warnings = list(res.get("warnings") or [])
        wanted_lots, got_lots = _num(res, "requestedLots"), _num(res, "filledLots")
        if wanted_lots and got_lots and got_lots < wanted_lots:
            warnings.append(f"part fill: {got_lots:g} of {wanted_lots:g} lots")
        if lev < float(leverage):
            warnings.append(f"leverage capped at {lev}x by Fortell for {symbol}")
        if not self._protection(symbol, "stop_loss"):
            # the open is atomic, so a missing stop means Fortell did not take it: say so
            # rather than trust the reply's shape
            warnings.append("Fortell has no stop-loss on this position; its auto-close level still applies")
        return {"order_id": res.get("orderId") or res.get("tradeId") or body["clientOrderId"],
                "price": price, "qty": abs(filled),
                "stop_order_id": res.get("stopLossOrderId") or "fortell-attached",
                "target_order_id": res.get("takeProfitOrderId"), "warnings": warnings}

    def _protection(self, symbol: str, kind: str) -> Optional[Dict]:
        """An active stop or take on this market, read back from the account."""
        mid = market_id(symbol)
        for o in self._account().get("stopAndTakeOrders") or []:
            if o.get("marketId") == mid and o.get("kind") == kind and o.get("status") == "active":
                return o
        return None

    def cleanup(self, symbol: str) -> int:
        mid = market_id(symbol)
        acct = self._account()
        n = 0
        for o in acct.get("stopAndTakeOrders") or []:
            if o.get("marketId") != mid:
                continue
            self._call("POST", "/perps/protection", body={
                "action": "cancel", "kind": o.get("kind"), "marketId": mid, "orderId": o.get("orderId"),
                "ledger": self.ledger})
            n += 1
        return n

    def close(self, symbol: str) -> Dict:
        if self.position(symbol) is None:
            self.cleanup(symbol)
            return {}
        res = self._call("POST", "/perps/close", body={
            "marketId": market_id(symbol), "fraction": 1, "ledger": self.ledger,
            "slippageBps": 500, "clientOrderId": _client_id(symbol, "close", time.time() // 60, 0)})
        self.cleanup(symbol)
        return {"order_id": res.get("orderId") or res.get("tradeId"),
                "price": _num(res, "exitUsd", "exitPriceUsd", "price"),
                "qty": _num(res, "baseQty", "qty", default=0.0)}


def _client_id(symbol: str, side: str, qty: float, stop: float) -> str:
    """Deterministic, so a retry after a lost response cannot open twice.
    ponytail: same inputs reuse the id; add a signal id here if the engine ever retries."""
    raw = f"{symbol}|{side}|{qty:.8f}|{stop:.8f}"
    return "ota-" + hashlib.sha1(raw.encode()).hexdigest()[:20]
