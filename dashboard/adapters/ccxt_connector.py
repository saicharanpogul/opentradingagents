"""Thin CCXT wrapper: USDT-margined perpetual futures on any exchange CCXT supports.

No exchange-specific code lives here; CCXT does that work. CCXT itself is not part of
opentradingagents: it is installed on first use into ``~/.opentradingagents/lib`` (see ``ensure_ccxt``).
"""
import subprocess
import sys
from typing import Dict, Optional

from .. import state
from . import AdapterError, BaseAdapter, NoFillError, ProtectionError

QUOTES = ("USDT", "USDC", "USD")

# Practice (fake-money) environments. Some exchanges retired their futures testnet in favour
# of "demo trading", which CCXT reaches with enable_demo_trading() and which uses its own keys.
DEMO_TRADING = {"binance", "binanceusdm", "binancecoinm", "bitget"}
PRACTICE_KEYS_URL = {
    "binance": "https://demo.binance.com/en/my/settings/api-management",
    "binanceusdm": "https://demo.binance.com/en/my/settings/api-management",
    "binancecoinm": "https://demo.binance.com/en/my/settings/api-management",
}


def practice(ex_id: str, ex) -> Dict:
    """How this exchange offers fake-money trading through CCXT."""
    if ex_id in DEMO_TRADING and hasattr(ex, "enable_demo_trading"):
        return {"kind": "demo", "name": "Demo Trading", "keys_url": PRACTICE_KEYS_URL.get(ex_id)}
    if (ex.urls or {}).get("test"):
        return {"kind": "testnet", "name": "Testnet", "keys_url": PRACTICE_KEYS_URL.get(ex_id)}
    return {"kind": None, "name": None, "keys_url": None}


def lib_dir():
    return state.home() / "lib"


def _import_ccxt():
    import importlib

    p = str(lib_dir())
    if p not in sys.path:
        sys.path.insert(0, p)
    # Python caches "this folder is missing/empty" per sys.path entry for the life of the
    # process. The folder appears only after the first install, so forget that cache.
    sys.path_importer_cache.pop(p, None)
    importlib.invalidate_caches()
    import warnings

    warnings.filterwarnings("ignore", message=".*OpenSSL.*")
    import ccxt  # noqa: WPS433

    return ccxt


def ccxt_available() -> bool:
    try:
        _import_ccxt()
        return True
    except ImportError:
        return False


def ensure_ccxt() -> str:
    """Install CCXT privately for opentradingagents (not system-wide). Returns the installed version."""
    if not ccxt_available():
        lib_dir().mkdir(parents=True, exist_ok=True)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "--target", str(lib_dir()), "ccxt"], capture_output=True, text=True)
        if r.returncode != 0:
            raise AdapterError("could not install CCXT: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1])
    return _import_ccxt().__version__


def futures_exchanges():
    """Exchanges with perpetual futures, and whether they offer a testnet."""
    ccxt = _import_ccxt()
    out = []
    for ex_id in ccxt.exchanges:
        try:
            ex = getattr(ccxt, ex_id)()
        except Exception:  # noqa: BLE001
            continue
        if not ex.has.get("swap"):
            continue
        pr = practice(ex_id, ex)
        out.append({"id": ex_id, "name": getattr(ex, "name", ex_id), "testnet": bool(pr["kind"]),
                    "practice": pr["kind"], "practice_name": pr["name"], "practice_keys_url": pr["keys_url"],
                    "stop_orders": bool(ex.has.get("createStopLossOrder") or ex.has.get("createStopOrder")),
                    "needs_password": bool((ex.requiredCredentials or {}).get("password"))})
    return out


class CCXTAdapter(BaseAdapter):
    #: Some venues have no true market order. On Hyperliquid CCXT sends an immediate-or-cancel
    #: limit at the given price plus its default slippage, so a "market" order needs a price.
    MARKET_ORDERS_NEED_PRICE = False
    #: Ways of listing open orders, normal and then conditional. A venue that lists both in
    #: one answer needs only the first.
    CLEANUP_PASSES = ({}, {"trigger": True})

    def __init__(self, connection: Dict, secret: Dict[str, str]):
        super().__init__(connection, secret)
        ccxt = _import_ccxt()
        cls = getattr(ccxt, connection["exchange"], None)
        if cls is None:
            raise AdapterError(f"CCXT has no exchange {connection['exchange']!r}")
        cfg = {"apiKey": secret.get("api_key"), "secret": secret.get("secret"), "enableRateLimit": True,
               "options": {"defaultType": "swap"}}
        if secret.get("password"):
            cfg["password"] = secret["password"]
        # On-chain venues sign with a wallet key instead of an API key and secret
        for ours, theirs in (("wallet_address", "walletAddress"), ("private_key", "privateKey")):
            if secret.get(ours):
                cfg[theirs] = secret[ours]
        self.ex = cls(cfg)
        self.label = getattr(self.ex, "name", connection["exchange"])
        if connection.get("testnet"):  # "testnet" = any fake-money practice environment
            pr = practice(connection["exchange"], self.ex)
            if pr["kind"] == "demo":
                self.ex.enable_demo_trading(True)
            elif pr["kind"] == "testnet":
                self.ex.set_sandbox_mode(True)
            else:
                raise AdapterError(f"{self.label} has no practice (testnet or demo) environment in CCXT")
        self._loaded = False
        self._protection: Dict[str, list] = {}

    # ---- helpers
    def _markets(self):
        if not self._loaded:
            self.ex.load_markets()
            self._loaded = True
        return self.ex.markets

    def _market(self, symbol: str) -> Dict:
        s = symbol.upper().replace("/", "").replace("-", "")
        quote = next((q for q in QUOTES if s.endswith(q) and len(s) > len(q)), None)
        if not quote:
            raise AdapterError(f"cannot read the quote currency of {symbol}")
        base = s[: -len(quote)]
        m = self._markets().get(f"{base}/{quote}:{quote}")
        if not m or not m.get("swap"):
            raise AdapterError(f"{self.label} has no {base}/{quote} perpetual futures market")
        return m

    def _call(self, what: str, fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:  # noqa: BLE001 - surface every exchange error with context
            raise AdapterError(f"{self.label}: {what} failed: {e}") from e

    # ---- account
    def check(self) -> Dict:
        b = self._call("reading the balance", self.ex.fetch_balance)
        total = b.get("total") or {}
        cur = next((q for q in QUOTES if total.get(q)), "USDT")
        return {"ok": True, "balance": float(total.get(cur) or 0.0), "currency": cur,
                "testnet": bool(self.connection.get("testnet")), "exchange": self.label}

    def balance(self, symbol: str) -> float:
        quote = self._market(symbol)["quote"]
        b = self._call("reading the balance", self.ex.fetch_balance)
        return float((b.get("total") or {}).get(quote) or 0.0)

    def free_margin(self, symbol: str) -> float:
        quote = self._market(symbol)["quote"]
        b = self._call("reading the balance", self.ex.fetch_balance)
        return float((b.get("free") or {}).get(quote) or 0.0)

    def exit_fills(self, symbol: str, side: str, since_ms: int) -> Optional[Dict]:
        m = self._market(symbol)
        try:
            trades = self.ex.fetch_my_trades(m["symbol"], since=since_ms)
        except Exception:  # noqa: BLE001 - not supported everywhere: the caller falls back to an estimate
            return None
        closing = "sell" if side == "long" else "buy"
        fills = [t for t in trades if t.get("side") == closing and (t.get("timestamp") or 0) >= since_ms]
        if not fills:
            return None
        cs = float(m.get("contractSize") or 1)
        qty = sum(float(t["amount"]) * cs for t in fills)
        avg = sum(float(t["price"]) * float(t["amount"]) * cs for t in fills) / qty
        fee = sum(float((t.get("fee") or {}).get("cost") or 0) for t in fills)
        return {"price": avg, "qty": qty, "fee": fee}

    def price(self, symbol: str) -> float:
        t = self._call("reading the price", self.ex.fetch_ticker, self._market(symbol)["symbol"])
        return float(t.get("last") or t.get("close"))

    # ---- positions
    def position(self, symbol: str) -> Optional[Dict]:
        m = self._market(symbol)
        for p in self._call("reading positions", self.ex.fetch_positions, [m["symbol"]]) or []:
            contracts = float(p.get("contracts") or 0)
            if p.get("symbol") == m["symbol"] and contracts > 0:
                size = contracts * float(m.get("contractSize") or 1)
                return {"side": p.get("side"), "qty": size, "entry": float(p.get("entryPrice") or 0),
                        "liquidation": p.get("liquidationPrice"), "unrealized_pnl": p.get("unrealizedPnl")}
        return None

    def _contracts(self, m: Dict, qty: float) -> float:
        return qty / float(m.get("contractSize") or 1)

    CCXT_KINDS = {"swap": "perp", "future": "future", "spot": "spot", "option": "option"}

    def market(self, symbol: str) -> Optional[Dict]:
        try:
            m = self._market(symbol)
        except Exception:  # noqa: BLE001 - an unknown symbol is not an error here
            return None
        limits, precision = m.get("limits") or {}, m.get("precision") or {}
        return {"base": m.get("base"), "quote": m.get("quote"),
                "kind": self.CCXT_KINDS.get(m.get("type"), "unknown"),
                "tick": precision.get("price"), "lot": (limits.get("amount") or {}).get("min"),
                "min_notional": (limits.get("cost") or {}).get("min"),
                "max_leverage": ((limits.get("leverage") or {}).get("max")),
                "expires_at": int(m["expiry"] / 1000) if m.get("expiry") else None}

    def round_qty(self, symbol: str, qty: float) -> float:
        m = self._market(symbol)
        contracts = float(self.ex.amount_to_precision(m["symbol"], self._contracts(m, qty)))
        minimum = ((m.get("limits") or {}).get("amount") or {}).get("min") or 0
        if contracts <= 0 or contracts < minimum:
            return 0.0
        return contracts * float(m.get("contractSize") or 1)

    def _px(self, price: Optional[float]) -> Optional[float]:
        """The price to send with a market order: none, unless this venue needs one."""
        return price if self.MARKET_ORDERS_NEED_PRICE else None

    def _set_margin(self, u: str, leverage: float, margin_mode: str) -> list:
        """Set margin mode and leverage for market ``u``. Returns warnings, never raises:
        "already set" and "not supported" are common, and neither should stop a trade."""
        warnings = []
        for what, fn, args in (("margin mode", self.ex.set_margin_mode, (margin_mode, u)),
                               ("leverage", self.ex.set_leverage, (leverage, u))):
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 - often "already set" or unsupported; keep going, but tell
                warnings.append(f"could not set {what}: {e}")
        return warnings

    def _entry(self, u: str, side: str, amount: float, limit: float) -> Dict:
        """Limit "immediate or cancel" entry order."""
        return self._call("placing the entry order", self.ex.create_order, u, "limit", side,
                          amount, limit, {"timeInForce": "IOC"})

    def cleanup(self, symbol: str) -> int:
        u = self._market(symbol)["symbol"]
        for params in self.CLEANUP_PASSES:  # normal orders, then conditional (stop/target) orders
            try:
                self.ex.cancel_all_orders(u, params=params)
            except Exception:  # noqa: BLE001 - not every exchange supports bulk cancel; fall back below
                pass
        cancelled = 0
        for params in self.CLEANUP_PASSES:
            try:
                left = self.ex.fetch_open_orders(u, params=params)
            except Exception:  # noqa: BLE001 - exchange cannot list this kind of order
                continue
            for o in left:
                self._call("cancelling a leftover order", self.ex.cancel_order, o["id"], u, params)
                cancelled += 1
            try:
                if self.ex.fetch_open_orders(u, params=params):
                    raise AdapterError(f"{self.label}: orders are still open on {symbol} after cancelling; check the exchange")
            except AdapterError:
                raise
            except Exception:  # noqa: BLE001
                pass
        return cancelled

    def open(self, symbol, side, qty, stop, target, leverage, margin_mode, max_slippage_pct=0.2) -> Dict:
        m = self._market(symbol)
        u = m["symbol"]
        warnings = []
        if self.position(symbol) is None:
            self.cleanup(symbol)  # never leave stale stops from an earlier trade around a new position
        warnings += self._set_margin(u, leverage, margin_mode)
        amount = float(self.ex.amount_to_precision(u, self._contracts(m, qty)))
        buy = side == "long"
        # Limit "immediate or cancel": fills only at prices within max_slippage_pct of now, the rest is
        # cancelled at once. A market order on a thin book can fill far away from the price you saw.
        ref = self.price(symbol)
        limit = float(self.ex.price_to_precision(u, ref * (1 + (1 if buy else -1) * max_slippage_pct / 100)))
        order = self._entry(u, "buy" if buy else "sell", amount, limit)
        if order.get("filled") is None or order.get("status") not in ("closed", "canceled", "expired"):
            try:
                order = self.ex.fetch_order(order["id"], u)
            except Exception:  # noqa: BLE001 - fall back to the position below
                pass
        cs = float(m.get("contractSize") or 1)
        pos_now = self.position(symbol)
        filled_contracts = float(order.get("filled") or 0) or ((pos_now or {}).get("qty", 0) / cs)
        if filled_contracts <= 0:
            raise NoFillError(f"{self.label}: nothing filled within {max_slippage_pct}% of {ref}; no position opened")
        amount = float(self.ex.amount_to_precision(u, filled_contracts))
        filled_qty = amount * cs
        fill = order.get("average") or (pos_now or {}).get("entry") or ref
        fill = float(fill)
        exit_side = "sell" if buy else "buy"
        try:
            sl = self.ex.create_order(u, "market", exit_side, amount, self._px(stop),
                                      {"stopLossPrice": self.ex.price_to_precision(u, stop), "reduceOnly": True})
        except Exception as e:  # noqa: BLE001 - no stop on the exchange = not allowed: get out
            try:
                self.close(symbol)
            finally:
                raise ProtectionError(f"{self.label} rejected the stop-loss ({e}); the position was closed") from e
        tp_id = None
        if target is not None:
            try:
                tp = self.ex.create_order(u, "market", exit_side, amount, self._px(target),
                                          {"takeProfitPrice": self.ex.price_to_precision(u, target), "reduceOnly": True})
                tp_id = tp.get("id")
            except Exception as e:  # noqa: BLE001 - a missing target is not dangerous; report it
                warnings.append(f"take-profit not placed: {e}")
        return {"order_id": order.get("id"), "price": fill, "qty": filled_qty, "stop_order_id": sl.get("id"),
                "target_order_id": tp_id, "warnings": warnings}

    def close(self, symbol: str) -> Dict:
        m = self._market(symbol)
        self.cleanup(symbol)  # stop + target first, so neither can fire during or after the close
        pos = self.position(symbol)
        if not pos:
            return {}
        amount = float(self.ex.amount_to_precision(m["symbol"], self._contracts(m, pos["qty"])))
        o = self._call("closing the position", self.ex.create_order, m["symbol"], "market",
                       "sell" if pos["side"] == "long" else "buy", amount,
                       self.price(symbol) if self.MARKET_ORDERS_NEED_PRICE else None, {"reduceOnly": True})
        return {"order_id": o.get("id"), "price": float(o.get("average") or o.get("price") or self.price(symbol)),
                "qty": pos["qty"]}
