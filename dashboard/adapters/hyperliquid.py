"""Hyperliquid (https://hyperliquid.xyz) perps, and the HIP-3 markets listed on it, through CCXT.

Keys: Hyperliquid signs orders with a wallet key, so a connection holds the account's
wallet ADDRESS and the private key of an API wallet (Hyperliquid's "agent"). An API wallet
can place and cancel orders for the account but cannot withdraw or transfer. The private
key of the account's own wallet can do both, so it is refused, and ``check`` asks
Hyperliquid that the key really is an API wallet of that account.

Markets: one connection trades one dex. ``dex: ""`` is Hyperliquid's own perps;
``dex: "xyz"`` is trade.xyz (US stocks, indices, commodities, FX). Two reasons it is not
per order: every dex keeps its own margin, so the balance, the free margin and the loss
floor all belong to one dex; and the same name can be listed on two dexes (``STX`` is on
both), so a symbol alone cannot choose. Symbols follow the candle source of the same dex
(``providers/hyperliquid.coin``): ``BTCUSDT`` -> ``BTC``, ``AAPL`` on xyz -> ``xyz:AAPL``.

Orders: Hyperliquid has no true market order. The entry is the usual immediate-or-cancel
limit within max_slippage_pct. Stops, targets and closes are "market" orders, which CCXT
sends as immediate-or-cancel limits at the given price plus its 5% default slippage.
"""
import threading
import time
from typing import Dict, Optional

from ..providers.hyperliquid import DEXES, coin
from . import AdapterError
from .ccxt_connector import CCXTAdapter

NAMES = {"": "Hyperliquid", "xyz": "trade.xyz"}
API_PAGE = {False: "https://app.hyperliquid.xyz/API", True: "https://app.hyperliquid-testnet.xyz/API"}
#: Hyperliquid's answer when an immediate-or-cancel order finds nothing to fill against.
NO_MATCH = "could not immediately match"

_nonce_lock = threading.Lock()
_last_nonce = [0]


def _nonce() -> int:
    """Milliseconds, strictly increasing across every connection in this process.

    Hyperliquid refuses an action whose nonce its signer has already used. CCXT counts per
    connection, so a Hyperliquid and a trade.xyz connection on one API wallet could sign in
    the same millisecond, and the refused order could be a stop-loss.
    """
    with _nonce_lock:
        _last_nonce[0] = max(int(time.time() * 1000), _last_nonce[0] + 1)
        return _last_nonce[0]


class HyperliquidAdapter(CCXTAdapter):
    MARKET_ORDERS_NEED_PRICE = True
    CLEANUP_PASSES = ({},)  # Hyperliquid lists stop and target orders with the others

    def __init__(self, connection: Dict, secret: Dict[str, str]):
        self.dex = connection.get("dex") or ""
        if self.dex not in DEXES.values():
            raise AdapterError(f"Hyperliquid has no dex {self.dex!r} here (known: "
                               f"{', '.join(d for d in DEXES.values() if d)})")
        self.wallet = (secret.get("wallet_address") or "").strip()
        key = (secret.get("private_key") or "").strip()
        if not (self.wallet.startswith("0x") and len(self.wallet) == 42):
            raise AdapterError("Hyperliquid needs your wallet address (0x followed by 40 characters)")
        if not key:
            raise AdapterError("Hyperliquid needs the private key of an API wallet")
        super().__init__(connection, {"wallet_address": self.wallet, "private_key": key})
        try:
            self.agent = self.ex.eth_get_address_from_private_key(key)
        except Exception:  # noqa: BLE001 - never echo the key or a message built from it
            raise AdapterError("that private key is not valid: it should be 64 hexadecimal characters") from None
        if self.agent.lower() == self.wallet.lower():
            raise AdapterError("that is the private key of your wallet itself, which can also withdraw. "
                               "Create an API wallet on Hyperliquid (it can trade but not withdraw) and use its key")
        # Load only this dex's perps: Hyperliquid's own, or one HIP-3 dex
        self.ex.options["fetchMarkets"] = ({"types": ["hip3"], "hip3": {"dexes": [self.dex]}} if self.dex
                                           else {"types": ["swap"]})
        # On the first order CCXT would also sign two account actions nobody asked for here:
        # setting CCXT's referral code and approving a builder fee. Orders need neither.
        self.ex.initialize_client = lambda: True
        self.ex.nonce = _nonce
        self.label = NAMES.get(self.dex, f"Hyperliquid {self.dex}")
        self._by_coin: Optional[Dict[str, Dict]] = None

    # ---- helpers
    def _market(self, symbol: str) -> Dict:
        want = coin(symbol, self.dex).upper()
        if self._by_coin is None:
            self._by_coin = {str(m.get("baseName") or "").upper(): m
                             for m in self._markets().values() if m.get("swap")}
        m = self._by_coin.get(want)
        if not m:
            raise AdapterError(f"{self.label} has no {want} perpetual")
        if m.get("active") is False:
            raise AdapterError(f"{self.label}: {want} is delisted")
        return m

    def _fetch_balance(self) -> Dict:
        return self._call("reading the balance", self.ex.fetch_balance, {"dex": self.dex} if self.dex else {})

    def _set_margin(self, u: str, leverage: float, margin_mode: str) -> list:
        """Margin mode and leverage are one setting on Hyperliquid, in whole numbers, capped
        per market. CCXT's separate set_margin_mode would refuse, and set_leverage alone
        would quietly switch the market to cross."""
        top = ((self.ex.market(u).get("limits") or {}).get("leverage") or {}).get("max")
        lev = max(1, int(leverage))
        warnings = []
        if top and lev > int(top):
            lev = int(top)
            warnings.append(f"leverage capped at {lev}x, the most {u} allows")
        try:
            self.ex.set_leverage(lev, u, {"marginMode": margin_mode})
        except Exception as e:  # noqa: BLE001 - e.g. cross on an isolated-only market; tell, keep going
            warnings.append(f"could not set {margin_mode} margin at {lev}x: {e}")
        return warnings

    def _entry(self, u: str, side: str, amount: float, limit: float) -> Dict:
        try:
            return self.ex.create_order(u, "limit", side, amount, limit, {"timeInForce": "IOC"})
        except Exception as e:  # noqa: BLE001
            if NO_MATCH in str(e).lower():  # nothing within the slippage limit: an empty fill, not a failure
                return {"id": None, "filled": 0.0, "status": "canceled"}
            raise AdapterError(f"{self.label}: placing the entry order failed: {e}") from e

    # ---- account
    def _verify_agent(self) -> None:
        """Ask Hyperliquid what the key is. Only an API wallet of this account may trade here."""
        role = self._call("checking the API wallet", self.ex.publicPostInfo,
                          {"type": "userRole", "user": self.agent}) or {}
        kind, owner = role.get("role"), str((role.get("data") or {}).get("user") or "")
        net = "testnet" if self.connection.get("testnet") else "mainnet"
        if kind == "agent" and owner.lower() == self.wallet.lower():
            return
        if kind == "agent":
            raise AdapterError(f"this API wallet trades for {owner}, not for {self.wallet}")
        if kind == "missing":
            raise AdapterError(f"this key is not an API wallet approved on Hyperliquid {net}. API wallets are "
                               f"approved per network: create one at {API_PAGE[net == 'testnet']}")
        raise AdapterError(f"this key belongs to a Hyperliquid {kind or 'unknown'} account, not an API wallet. "
                           f"Use an API wallet: it can trade but cannot withdraw")

    def check(self) -> Dict:
        self._verify_agent()
        return {"ok": True, "balance": self.balance(""), "currency": "USDC",
                "testnet": bool(self.connection.get("testnet")), "exchange": self.label}

    def price(self, symbol: str) -> float:
        """The mid price; the mark price when one side of the book is empty, which happens
        on thin HIP-3 and testnet markets. An entry there then simply finds no fill."""
        t = self._call("reading the price", self.ex.fetch_ticker, self._market(symbol)["symbol"])
        px = t.get("close") or t.get("last") or (t.get("info") or {}).get("markPx")
        if not px:
            raise AdapterError(f"{self.label} has no price for {symbol}")
        return float(px)

    def balance(self, symbol: str) -> float:
        """Equity of this dex's margin account, in USDC. The symbol does not change it."""
        return float((self._fetch_balance().get("total") or {}).get("USDC") or 0.0)

    def free_margin(self, symbol: str) -> float:
        return float((self._fetch_balance().get("free") or {}).get("USDC") or 0.0)
