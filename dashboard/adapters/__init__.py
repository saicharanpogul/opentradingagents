"""The adapter standard: how opentradingagents talks to any exchange or broker.

opentradingagents ships ONE adapter, a thin wrapper over CCXT (``ccxt_connector``), which covers
the futures markets of ~60 crypto exchanges. For anything else, write a local adapter:
drop ``~/.opentradingagents/adapters/<name>.py`` defining ``class Adapter(BaseAdapter)``. See
``adapters/TEMPLATE.py`` in the repo.

Symbols are opentradingagents symbols such as ``BTCUSDT``. Quantities are in the base asset
(BTC), never in exchange contracts; the adapter converts.
"""
import importlib.util
from typing import Dict, List, Optional

from .. import state


#: Venues we talk to directly, shown in the dashboard next to the CCXT exchanges.
NATIVE_EXCHANGES = [{
    "id": "fortell", "kind": "fortell", "name": "Fortell",
    "testnet": True, "fixed_testnet": True, "no_secret": True,
    "practice": "evaluation", "practice_name": "Evaluation",
    "practice_keys_url": "https://fortell.finance/developers/authentication",
    "stop_orders": True, "needs_password": False,
    "note": "Paper evaluation account with real Phoenix fills. Funded accounts need you to "
            "sign every order in your wallet, so they cannot be traded automatically.",
}, {
    "id": "phoenix", "kind": "phoenix", "name": "Phoenix",
    "testnet": False, "fixed_testnet": True, "no_secret": False,
    "practice": None, "practice_name": None,
    "stop_orders": True, "needs_password": False,
    "note": "Real money, your own Phoenix account on Solana. Trades with a separate trading "
            "wallet set as the account's position authority, which cannot withdraw.",
}]


class AdapterError(RuntimeError):
    pass


class NoFillError(AdapterError):
    """Nothing filled within the allowed slippage: no position was opened."""


class ProtectionError(AdapterError):
    """The stop-loss could not be placed; the adapter has already closed the position."""


class BaseAdapter:
    #: shown in the dashboard
    label = "adapter"

    def __init__(self, connection: Dict, secret: Dict[str, str]):
        self.connection = connection
        self.secret = secret

    # ---- account
    def check(self) -> Dict:
        """Verify the keys work. Return {"ok": True, "balance": float, "currency": "USDT", ...}."""
        raise NotImplementedError

    def balance(self, symbol: str) -> float:
        """Account equity (total) for ``symbol``'s quote currency. Used for risk per trade."""
        raise NotImplementedError

    def free_margin(self, symbol: str) -> float:
        """Margin still free for new positions. Caps position size. Defaults to balance()."""
        return self.balance(symbol)

    def market(self, symbol: str) -> Optional[Dict]:
        """What this symbol IS on this venue, as a plain dict; None when unknown.
        {"base","quote","kind","tick","lot","min_notional","max_leverage","expires_at"}
        ``kind`` is one of markets.KINDS - it decides whether leverage and a margin mode
        even apply. See ``markets.from_dict``."""
        return None

    def loss_room(self) -> Optional[float]:
        """How much more this account may lose before the EXCHANGE closes it and stops it
        trading (a prop-firm drawdown rail, a margin floor). None when there is no such
        line, which is the normal case on a plain exchange account."""
        return None

    def exit_fills(self, symbol: str, side: str, since_ms: int) -> Optional[Dict]:
        """Actual fills that closed a ``side`` position since ``since_ms``:
        {"price": average, "qty": total, "fee": total fees in quote} or None if unknown."""
        return None

    def price(self, symbol: str) -> float:
        raise NotImplementedError

    # ---- positions
    def position(self, symbol: str) -> Optional[Dict]:
        """Open position or None: {"side", "qty", "entry", "liquidation", "unrealized_pnl"}."""
        raise NotImplementedError

    def round_qty(self, symbol: str, qty: float) -> float:
        """Round down to what the market accepts; 0.0 if below the minimum order size."""
        raise NotImplementedError

    def open(self, symbol: str, side: str, qty: float, stop: float, target: Optional[float],
             leverage: float, margin_mode: str, max_slippage_pct: float = 0.2) -> Dict:
        """Entry that fills only within ``max_slippage_pct`` of the current price (raise NoFillError
        if nothing fills), plus reduce-only stop (and target) ON THE EXCHANGE for the filled qty.

        Returns {"order_id", "price", "qty", "stop_order_id", "target_order_id", "warnings": [...]}.
        If the stop cannot be placed the adapter must close the position and raise ProtectionError.
        """
        raise NotImplementedError

    def cleanup(self, symbol: str) -> int:
        """Cancel EVERY open order for ``symbol`` (normal and conditional/stop orders) and
        return how many were cancelled. Called after a position closes for any reason, so no
        stop or target is ever left behind to hit a future position."""
        raise NotImplementedError

    def close(self, symbol: str) -> Dict:
        """Cancel this symbol's open orders and close the position at market.
        Returns {"order_id", "price", "qty"} or {} if there was nothing to close."""
        raise NotImplementedError


def local_adapters() -> List[str]:
    d = state.home() / "adapters"
    return sorted(p.stem for p in d.glob("*.py")) if d.exists() else []


def build(connection: Dict, secret: Dict[str, str]) -> BaseAdapter:
    kind = connection.get("kind", "ccxt")
    if kind == "ccxt":
        from .ccxt_connector import CCXTAdapter
        return CCXTAdapter(connection, secret)
    if kind == "local":
        path = state.home() / "adapters" / f"{connection['adapter']}.py"
        if not path.exists():
            raise AdapterError(f"local adapter {path} not found")
        spec = importlib.util.spec_from_file_location(f"opentradingagents_local_{connection['adapter']}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls = getattr(mod, "Adapter", None)
        if not (isinstance(cls, type) and issubclass(cls, BaseAdapter)):
            raise AdapterError(f"{path} must define class Adapter(BaseAdapter)")
        return cls(connection, secret)
    if kind == "fortell":
        from .fortell import Adapter as FortellAdapter
        return FortellAdapter(connection, secret)
    if kind == "phoenix":
        from .phoenix import Adapter as PhoenixAdapter
        return PhoenixAdapter(connection, secret)
    if kind == "fake":  # used by the tests only
        from .fake import FakeAdapter
        return FakeAdapter(connection, secret)
    raise AdapterError(f"unknown adapter kind {kind!r}")
