"""Hyperliquid and trade.xyz through CCXT, against a fake CCXT exchange (no network, no keys).

The fake answers like CCXT's hyperliquid class does: HIP-3 markets are named
``XYZ-AAPL/USDC:USDC`` with ``baseName`` ``xyz:AAPL``, "market" orders need a price, and an
immediate-or-cancel order that finds nothing raises "could not immediately match".
"""
import types

import pytest

from dashboard import dashboard, secrets, state, trader
from dashboard.adapters import AdapterError, NoFillError, ProtectionError, build
from dashboard.adapters import ccxt_connector

WALLET = "0x" + "aa" * 20          # the account
AGENT = "0x" + "bb" * 20           # its API wallet
AGENT_KEY = "0x" + "11" * 32       # made-up keys: the fake derives an address from a table
WALLET_KEY = "0x" + "22" * 32
ADDRESS_OF = {AGENT_KEY: AGENT, WALLET_KEY: WALLET}


def _mkt(symbol, base_name, price, max_lev):
    return {"symbol": symbol, "baseName": base_name, "base": symbol.split("/")[0], "quote": "USDC",
            "settle": "USDC", "type": "swap", "swap": True, "active": True, "contractSize": 1.0,
            "precision": {"amount": 0.001, "price": 0.01},
            "limits": {"leverage": {"max": max_lev}, "amount": {"min": None}, "cost": {"min": 10.0}},
            "info": {"price": price}}


MAIN = [_mkt("BTC/USDC:USDC", "BTC", 60_000.0, 40), _mkt("STX/USDC:USDC", "STX", 1.0, 10)]
XYZ = [_mkt("XYZ-AAPL/USDC:USDC", "xyz:AAPL", 200.0, 20), _mkt("XYZ-STX/USDC:USDC", "xyz:STX", 90.0, 10)]


class FakeHyperliquid:
    """What the adapter uses of ccxt.hyperliquid, recording every call."""
    role = {"role": "agent", "data": {"user": WALLET}}
    no_match = False
    reject_stop = False

    def __init__(self, cfg):
        self.cfg, self.name, self.calls = cfg, "Hyperliquid", []
        self.urls = {"test": {"public": "https://api.hyperliquid-testnet.xyz"}}
        self.options = {"defaultSlippage": 0.05}
        self.markets, self.sandbox, self.position = None, False, None

    def initialize_client(self):   # the real one signs a referral code and a builder fee approval
        self.calls.append(("initialize_client",))

    @staticmethod
    def eth_get_address_from_private_key(key):
        return ADDRESS_OF[key]

    def set_sandbox_mode(self, on):
        self.sandbox = on

    def load_markets(self):
        fm = self.options.get("fetchMarkets") or {}
        rows = (MAIN if "swap" in fm.get("types", []) else []) + \
               (XYZ if "xyz" in (fm.get("hip3") or {}).get("dexes", []) else [])
        self.markets = {m["symbol"]: m for m in rows}
        return self.markets

    def market(self, symbol):
        return self.markets[symbol]

    def amount_to_precision(self, symbol, amount):
        return f"{amount:.3f}"

    def price_to_precision(self, symbol, price):
        return f"{price:.2f}"

    def publicPostInfo(self, req):
        self.calls.append(("info", req))
        return self.role

    def fetch_balance(self, params=None):
        self.calls.append(("fetch_balance", params))
        equity = 500.0 if (params or {}).get("dex") == "xyz" else 2_000.0
        return {"total": {"USDC": equity}, "free": {"USDC": equity * 0.9}}

    def fetch_ticker(self, symbol):
        return {"close": self.markets[symbol]["info"]["price"], "last": None}

    def fetch_positions(self, symbols):
        return [self.position] if self.position and self.position["symbol"] in symbols else []

    def set_margin_mode(self, *a):   # CCXT's hyperliquid refuses this without a leverage
        raise AssertionError("margin mode is set together with leverage on Hyperliquid")

    def set_leverage(self, lev, symbol, params=None):
        self.calls.append(("set_leverage", lev, symbol, params))

    def create_order(self, symbol, type_, side, amount, price=None, params=None):
        params = params or {}
        self.calls.append(("create_order", symbol, type_, side, amount, price, params))
        if type_ == "market" and price is None:   # what CCXT's hyperliquid does
            raise Exception("hyperliquid market orders require price to calculate the max slippage price")
        if params.get("timeInForce") == "IOC":
            if self.no_match:
                raise Exception("hyperliquid Order could not immediately match against any resting orders. asset=0")
            self.position = {"symbol": symbol, "contracts": float(amount), "side": "long" if side == "buy" else "short",
                             "entryPrice": price}
            return {"id": "1", "filled": float(amount), "status": "closed", "average": price}
        if params.get("stopLossPrice") and self.reject_stop:
            raise Exception("hyperliquid Invalid TP/SL price.")
        if params.get("reduceOnly") and not (params.get("stopLossPrice") or params.get("takeProfitPrice")):
            self.position = None
        return {"id": str(len(self.calls)), "average": price}

    def fetch_order(self, oid, symbol):
        raise AssertionError("not needed: the entry answered with its fill")

    def cancel_all_orders(self, symbol, params=None):
        raise Exception("hyperliquid cancelAllOrders() is not supported yet")

    def fetch_open_orders(self, symbol, params=None):
        self.calls.append(("fetch_open_orders", symbol, params))
        return []


@pytest.fixture(autouse=True)
def fake_ccxt(monkeypatch):
    FakeHyperliquid.role = {"role": "agent", "data": {"user": WALLET}}
    FakeHyperliquid.no_match = FakeHyperliquid.reject_stop = False
    module = types.SimpleNamespace(hyperliquid=FakeHyperliquid)
    monkeypatch.setattr(ccxt_connector, "_import_ccxt", lambda: module)


@pytest.fixture(autouse=True)
def no_keychain(monkeypatch):
    store = {}
    monkeypatch.setattr(secrets, "save", lambda n, s: store.__setitem__(n, s))
    monkeypatch.setattr(secrets, "load", lambda n: store.get(n))
    return store


KEYS = {"wallet_address": WALLET, "private_key": AGENT_KEY}


def hl(dex="", testnet=True, keys=KEYS):
    conn = {"kind": "ccxt", "exchange": "hyperliquid", "testnet": testnet}
    if dex:
        conn["dex"] = dex
    return build(conn, dict(keys))


# ---- keys

def test_it_signs_with_the_wallet_address_and_the_api_wallet_key_not_an_api_key():
    ad = hl()
    assert ad.ex.cfg["walletAddress"] == WALLET and ad.ex.cfg["privateKey"] == AGENT_KEY
    assert not ad.ex.cfg.get("apiKey") and not ad.ex.cfg.get("secret")


def test_the_wallets_own_key_is_refused_because_it_can_withdraw():
    with pytest.raises(AdapterError, match="can also withdraw") as e:
        hl(keys={"wallet_address": WALLET, "private_key": WALLET_KEY})
    assert WALLET_KEY not in str(e.value) and WALLET_KEY[2:] not in str(e.value)


def test_a_malformed_key_is_refused_without_repeating_it():
    with pytest.raises(AdapterError, match="not valid") as e:
        hl(keys={"wallet_address": WALLET, "private_key": "0xnot-a-key-SECRET"})
    assert "SECRET" not in str(e.value)


def test_a_missing_address_or_key_is_named():
    with pytest.raises(AdapterError, match="wallet address"):
        hl(keys={"private_key": AGENT_KEY})
    with pytest.raises(AdapterError, match="private key of an API wallet"):
        hl(keys={"wallet_address": WALLET})


def test_connecting_asks_hyperliquid_that_the_key_is_an_api_wallet_of_this_account():
    ad = hl()
    res = ad.check()
    assert ("info", {"type": "userRole", "user": AGENT}) in ad.ex.calls
    assert res["ok"] and res["currency"] == "USDC" and res["balance"] == 2_000.0 and res["testnet"]


@pytest.mark.parametrize("role,why", [
    ({"role": "user"}, "not an API wallet"),
    ({"role": "missing"}, "approved per network"),
    ({"role": "agent", "data": {"user": "0x" + "cc" * 20}}, "trades for 0x" + "cc" * 20),
])
def test_a_key_that_is_not_this_accounts_api_wallet_cannot_connect(role, why):
    FakeHyperliquid.role = role
    with pytest.raises(AdapterError, match=why):
        hl().check()


def test_ccxt_signs_nothing_on_the_account_beyond_orders():
    """The real initialize_client sets CCXT's referral code and approves a builder fee."""
    ad = hl()
    ad.ex.initialize_client()
    assert ("initialize_client",) not in ad.ex.calls


def test_two_connections_on_one_api_wallet_never_share_a_nonce():
    """Hyperliquid refuses a reused nonce, and the refused action could be a stop-loss."""
    a, b = hl(), hl(dex="xyz")
    seen = [f() for _ in range(200) for f in (a.ex.nonce, b.ex.nonce)]
    assert len(set(seen)) == len(seen) and seen == sorted(seen)


def test_testnet_uses_hyperliquids_testnet_and_live_does_not():
    assert hl(testnet=True).ex.sandbox is True
    assert hl(testnet=False).ex.sandbox is False


# ---- markets

def test_hyperliquid_perps_map_like_the_hyperliquid_candle_source():
    ad = hl()
    assert ad._market("BTCUSDT")["symbol"] == "BTC/USDC:USDC"
    assert ad.ex.options["fetchMarkets"] == {"types": ["swap"]}      # its own perps only
    with pytest.raises(AdapterError, match="no XYZ:AAPL|no AAPL"):
        ad._market("AAPL")


def test_trade_xyz_maps_like_the_tradexyz_candle_source():
    ad = hl(dex="xyz")
    assert ad.label == "trade.xyz"
    assert ad._market("AAPL")["symbol"] == "XYZ-AAPL/USDC:USDC"
    assert ad.ex.options["fetchMarkets"] == {"types": ["hip3"], "hip3": {"dexes": ["xyz"]}}
    with pytest.raises(AdapterError):
        ad._market("BTCUSDT")                                       # not a trade.xyz market


def test_a_name_listed_on_both_dexes_is_the_connections_own():
    """STX is on Hyperliquid and on trade.xyz: the symbol alone cannot choose."""
    assert hl()._market("STX")["symbol"] == "STX/USDC:USDC"
    assert hl(dex="xyz")._market("STX")["symbol"] == "XYZ-STX/USDC:USDC"


def test_an_unknown_dex_is_refused():
    with pytest.raises(AdapterError, match="no dex"):
        hl(dex="nope")


def test_an_empty_side_of_the_book_prices_at_the_mark(monkeypatch):
    """Thin HIP-3 and testnet books often have no mid; the mark price is still there."""
    ad = hl(dex="xyz")
    ad._market("AAPL")
    monkeypatch.setattr(ad.ex, "fetch_ticker", lambda s: {"close": None, "last": None, "info": {"markPx": "330.98"}})
    assert ad.price("AAPL") == 330.98
    monkeypatch.setattr(ad.ex, "fetch_ticker", lambda s: {"close": None, "last": None, "info": {}})
    with pytest.raises(AdapterError, match="no price"):
        ad.price("AAPL")


def test_balance_is_the_margin_of_the_connections_dex():
    ad = hl(dex="xyz")
    assert ad.balance("") == 500.0 and ad.free_margin("AAPL") == 450.0
    assert ("fetch_balance", {"dex": "xyz"}) in ad.ex.calls


# ---- orders

def test_an_entry_fills_within_the_slippage_and_puts_a_reduce_only_stop_at_the_venue():
    ad = hl(dex="xyz")
    res = ad.open("AAPL", "long", 1.0, stop=190.0, target=220.0, leverage=3, margin_mode="isolated",
                  max_slippage_pct=0.5)
    orders = [c for c in ad.ex.calls if c[0] == "create_order"]
    entry, stop, target = orders
    assert entry[2:6] == ("limit", "buy", 1.0, 201.0) and entry[6] == {"timeInForce": "IOC"}
    assert stop[2:5] == ("market", "sell", 1.0) and stop[5] == 190.0          # a price: no true market order
    assert stop[6] == {"stopLossPrice": "190.00", "reduceOnly": True}
    assert target[6] == {"takeProfitPrice": "220.00", "reduceOnly": True}
    assert res["qty"] == 1.0 and res["stop_order_id"] and res["target_order_id"]


def test_margin_mode_and_leverage_are_set_together_in_whole_numbers_capped_by_the_market():
    ad = hl(dex="xyz")
    res = ad.open("AAPL", "long", 1.0, 190.0, None, leverage=50, margin_mode="isolated")
    assert ("set_leverage", 20, "XYZ-AAPL/USDC:USDC", {"marginMode": "isolated"}) in ad.ex.calls
    assert any("capped at 20x" in w for w in res["warnings"])


def test_nothing_within_the_slippage_is_no_fill_and_no_stop():
    FakeHyperliquid.no_match = True
    ad = hl()
    with pytest.raises(NoFillError):
        ad.open("BTCUSDT", "short", 0.01, 61_000.0, None, 1, "isolated")
    assert [c[2] for c in ad.ex.calls if c[0] == "create_order"] == ["limit"]


def test_a_rejected_stop_closes_the_position_and_says_so():
    FakeHyperliquid.reject_stop = True
    ad = hl()
    with pytest.raises(ProtectionError, match="position was closed"):
        ad.open("BTCUSDT", "long", 0.01, 59_000.0, None, 1, "isolated")
    close = [c for c in ad.ex.calls if c[0] == "create_order"][-1]
    assert close[2:4] == ("market", "sell") and close[5] == 60_000.0 and close[6] == {"reduceOnly": True}
    assert ad.ex.position is None


def test_cleanup_lists_open_orders_once_since_stops_come_with_them():
    ad = hl()
    ad.cleanup("BTCUSDT")
    assert [c[2] for c in ad.ex.calls if c[0] == "fetch_open_orders"] == [{}, {}]   # list, then verify


# ---- the dashboard

def test_a_trade_xyz_connection_keeps_its_dex_and_its_keys_go_to_the_keychain(no_keychain):
    tr = trader.Trader(state.load_config())
    tr.add_connection("tradexyz-testnet", {"kind": "ccxt", "exchange": "hyperliquid", "dex": "xyz",
                                           "testnet": True}, dict(KEYS))
    conn = tr.connections()["tradexyz-testnet"]
    assert conn["dex"] == "xyz" and conn["baseline_equity"] == 500.0
    assert no_keychain["tradexyz-testnet"] == KEYS
    assert AGENT_KEY not in (state.home() / "connections.json").read_text()


def test_a_trade_xyz_connection_reads_tradexyz_prices(strategy_factory):
    s = strategy_factory(name="xyz-venue")
    state.write_json("connections.json", {
        "xyz": {"kind": "ccxt", "exchange": "hyperliquid", "dex": "xyz", "leverage": 1},
        "hl": {"kind": "ccxt", "exchange": "hyperliquid", "leverage": 1}})
    on = lambda c: {"strategy": "xyz-venue", "symbol": "AAPL", "trade": {"connection": c, "mode": "ask"}}  # noqa: E731
    assert dashboard.strategy_source(s, state.load_config(), on("xyz")) == "tradexyz"
    assert dashboard.strategy_source(s, state.load_config(), on("hl")) == "hyperliquid"


def test_a_strategy_pinned_to_tradexyz_agrees_with_trade_xyz_but_not_with_hyperliquid(strategy_factory):
    s = strategy_factory(name="xyz-pinned", extra_front="data: tradexyz\n")
    state.write_json("connections.json", {
        "xyz": {"kind": "ccxt", "exchange": "hyperliquid", "dex": "xyz", "leverage": 1},
        "hl": {"kind": "ccxt", "exchange": "hyperliquid", "leverage": 1}})
    on = lambda c: {"strategy": "xyz-pinned", "symbol": "AAPL", "trade": {"connection": c, "mode": "ask"}}  # noqa: E731
    assert dashboard.source_mismatch(s, on("xyz")) is None
    assert "orders go to hyperliquid" in dashboard.source_mismatch(s, on("hl"))
