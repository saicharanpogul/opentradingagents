"""The Phoenix adapter, against a fake Phoenix API and a fake Solana RPC (no network, no key).

The fake keeps one trader account. Each transaction the adapter sends changes it the way
Phoenix would, so every test reads the account back just as the adapter does.
"""
import base64
import json
import urllib.error

import pytest

from dashboard import dashboard
from dashboard.adapters import NATIVE_EXCHANGES, AdapterError, NoFillError, ProtectionError, build
from dashboard.adapters import phoenix as px

SEED, PUB = bytes(range(32)), bytes(range(32, 64))
TRADER = px.b58encode(PUB)
WALLET = px.b58encode(b"\x01" * 32)
KEY_TEXT = px.b58encode(SEED + PUB)                     # what a wallet export looks like
PROGRAM = px.PHOENIX_PROGRAM
MARKET_ACCT = px.b58encode(b"\x03" * 32)
SOL = {"symbol": "SOL", "marketStatus": "active", "tickSize": 100, "baseLotsDecimals": 2,
       "takerFee": 0.00035, "leverageTiers": [{"maxLeverage": 25.0}], "metadata": {"assetClass": "crypto"}}


class FakeSigner:
    signed = []

    def __init__(self, seed, public=None):
        self.public = public if public is not None else bytes(32)

    def sign(self, message):
        FakeSigner.signed.append(message)
        return b"\x07" * 64


#: What each builder returns: the Phoenix instructions of a real mainnet isolated order.
BUILT = {"place-isolated-market-order": ["realloc_trader", "sync_parent_to_child", "transfer_collateral",
                                         "place_market_order", "transfer_collateral_child_to_parent",
                                         "transfer_native_sol_from_child_to_parent"],
         "place-stop-loss-order": ["place_stop_loss"],
         "cancel-stop-loss-order": ["cancel_stop_loss"],
         "cancel-conditional-order": ["cancel_conditional_order"]}
CU_PRICE = {"programId": px.COMPUTE_BUDGET, "keys": [], "data": [3] + list((5000).to_bytes(8, "little"))}


def _money(v):
    return {"value": int(round(v * 1e6)), "decimals": 6, "ui": f"{v:.6f}"}


def _cross(collateral=1000.0):
    return {"subaccountIndex": 0, "positions": [], "triggers": [],
            "margin": {"portfolioValue": _money(collateral), "withdrawableQuoteCollateral": _money(collateral),
                       "positions": {}}}


class Venue:
    """Phoenix and Solana as the adapter sees them."""

    def __init__(self):
        self.mark = 100.0
        self.subs = [_cross()]
        self.fills = []
        self.built = []          # (path, body) of every transaction Phoenix was asked to build
        self.sent = []           # raw transactions the RPC received
        self.pending = None
        self.entry_stop = True   # does the entry's attached stop make it onto the account
        self.stop_ok = True      # does a stop-loss placed on its own succeed
        self.close_ok = True
        self.refuse_entry = False
        self.lag = 0             # account reads that still show the old state after a fill
        self.extra_signer = None
        self.sol = 1_000_000_000
        self.tamper = None       # (instructions, path) -> what a compromised API would send instead

    # -------------------------------------------------- Phoenix API
    def api(self, method, path, params=None, body=None):
        if path.startswith("/v1/view/exchange/market/"):
            assert path.endswith("/SOL"), path
            return dict(SOL)
        if path.endswith("/mark-price"):
            return {"markPrice": {"price": self.mark}}
        if path.startswith("/v1/trader/state/"):
            assert path.endswith(WALLET)
            if self.lag and self.sent:
                self.lag -= 1
                return {"snapshot": {"capabilities": {"state": "active"}, "subaccounts": self._before}}
            return {"snapshot": {"capabilities": {"state": "active"}, "subaccounts": json.loads(json.dumps(self.subs))}}
        if path.endswith("/trades-history"):
            return {"data": list(self.fills)}
        assert method == "POST" and path.startswith("/v1/ix/"), path
        self.built.append((path, body))
        self.pending = (path, body)
        keys = [{"pubkey": TRADER, "isSigner": True, "isWritable": False},
                {"pubkey": MARKET_ACCT, "isSigner": False, "isWritable": True}]
        if self.extra_signer:
            keys.append({"pubkey": self.extra_signer, "isSigner": True, "isWritable": False})
        ixs = [CU_PRICE] + [{"programId": PROGRAM, "keys": keys, "data": list(px.discriminator(n)) + [9]}
                            for n in BUILT[path.rsplit("/", 1)[1]]]
        return self.tamper(ixs, path) if self.tamper else ixs

    # -------------------------------------------------- Solana RPC
    def rpc(self, method, params):
        if method == "getLatestBlockhash":
            return {"value": {"blockhash": px.b58encode(b"\x05" * 32), "lastValidBlockHeight": 100}}
        if method == "sendTransaction":
            self.sent.append(base64.b64decode(params[0]))
            self._before = json.loads(json.dumps(self.subs))
            self._apply(*self.pending)
            return "sig"
        if method == "getSignatureStatuses":
            return {"value": [{"confirmationStatus": "confirmed", "err": None}]}
        if method == "getBlockHeight":
            return 50
        if method == "getBalance":
            return {"value": self.sol}
        raise AssertionError(method)

    def _iso(self):
        return next((s for s in self.subs if s["subaccountIndex"] == 1), None)

    def _apply(self, path, body):
        if path == "/v1/ix/place-isolated-market-order" and not body.get("isReduceOnly"):
            if self.refuse_entry:
                raise px.Refused("Transaction simulation failed: custom program error: 0x1771")
            lots = body["numBaseLots"] * (1 if body["side"] == "bid" else -1)
            close_side = "ask" if lots > 0 else "bid"
            row = {"symbol": "SOL", "basePositionLots": str(lots), "entryPriceUsd": str(self.mark),
                   "stopLossTriggers": [], "takeProfitTriggers": []}
            if self.entry_stop:
                row["stopLossTriggers"] = [{"status": "active", "stopLossId": "7",
                                            "trigger": {"side": close_side, "kind": "ioc"}}]
                if (body.get("tpSl") or {}).get("takeProfitTriggerPrice"):
                    row["takeProfitTriggers"] = [{"status": "active", "takeProfitId": "8",
                                                  "trigger": {"side": close_side, "kind": "ioc"}}]
            self.subs.append({"subaccountIndex": 1, "positions": [row], "triggers": [],
                              "margin": {"portfolioValue": _money(20.0),
                                         "positions": {"SOL": {"liquidationPrice": {"value": 905000, "decimals": 4,
                                                                                     "ui": "90.5000"}}}}})
        elif path == "/v1/ix/place-isolated-market-order":
            if not self.close_ok:
                raise px.Refused("Transaction simulation failed: custom program error: 0x1772")
            iso = self._iso()
            row = iso["positions"].pop()          # its stop and target legs outlive it until cancelled
            iso["triggers"].append({"symbol": "SOL", "stopLossTriggers": row["stopLossTriggers"],
                                    "takeProfitTriggers": row["takeProfitTriggers"]})
            self.fills.append({"signature": px.b58encode(b"\x07" * 64), "marketSymbol": "SOL",
                               "timestamp": "2026-12-11T15:00:00Z", "baseLotsBefore": "0.5",
                               "baseLotsDelta": "-0.5", "price": "99.5", "fees": "0.02"})
        elif path == "/v1/ix/place-stop-loss-order":
            if not self.stop_ok:
                raise px.Refused("Transaction simulation failed: custom program error: 0x1773")
            row = self._iso()["positions"][0]
            row["stopLossTriggers"] = [{"status": "active", "stopLossId": "9", "trigger": {"side": "ask"}}]
        elif path == "/v1/ix/cancel-stop-loss-order":
            for sub in self.subs:
                if sub["subaccountIndex"] != body["traderSubaccountIndex"]:
                    continue
                for row in sub["positions"] + sub["triggers"]:
                    for f in ("stopLossTriggers", "takeProfitTriggers"):
                        row[f] = [t for t in row.get(f) or []
                                  if px._direction("sl" if f == "stopLossTriggers" else "tp",
                                                   t["trigger"]["side"]) != body["executionDirection"]]
        else:
            raise AssertionError(path)


@pytest.fixture
def venue(monkeypatch):
    monkeypatch.setattr(px, "Signer", FakeSigner)
    FakeSigner.signed = []
    v = Venue()
    return v


@pytest.fixture
def ad(venue):
    a = px.Adapter({"kind": "phoenix"}, {"api_key": WALLET, "secret": KEY_TEXT})
    a._api, a._rpc, a._sleep = venue.api, venue.rpc, lambda s: None
    return a


def paths(venue):
    return [p for p, _ in venue.built]


# ---------------------------------------------------------------- symbols and units

def test_strategy_symbols_map_to_phoenix_markets(ad, venue):
    seen = []
    ad._api = lambda m, p, params=None, body=None: seen.append(p) or dict(SOL, symbol=p.rsplit("/", 1)[1])
    for s in ("SOLUSDT", "SOLUSDC", "kPEPE", "EURUSD", "AAPL"):
        ad._market(s)
    assert seen == ["/v1/view/exchange/market/" + m for m in ("SOL", "kPEPE", "EURUSD", "AAPL")]  # SOLUSDC is cached


def test_prices_and_sizes_convert_like_the_rise_sdk():
    assert px.to_ticks(56.74, SOL) == 5674                       # SOL ticks are 1 cent
    assert px.from_ticks(5674, SOL) == pytest.approx(56.74)
    assert px.to_ticks(100.205, SOL) == 10020 and px.to_ticks(100.205, SOL, up=True) == 10021
    pepe = {"tickSize": 100, "baseLotsDecimals": -2}             # a lot is 100 tokens here
    assert px.to_ticks(0.0123, pepe) == 12300
    assert px.to_lots(250, pepe) == 2 and px.from_lots(2, pepe) == 200
    assert px.to_lots(0.4999, SOL) == 49                         # always down: never more than asked


def test_round_qty_is_whole_lots_and_zero_under_one(ad):
    assert ad.round_qty("SOLUSDT", 0.567) == pytest.approx(0.56)
    assert ad.round_qty("SOLUSDT", 0.009) == 0.0


def test_market_describes_lots_ticks_and_leverage(ad):
    assert ad.market("SOL") == {"base": "SOL", "quote": "USDC", "kind": "perp", "tick": 0.01,
                                "lot": 0.01, "max_leverage": 25.0}


# ---------------------------------------------------------------- keys

def test_the_main_wallet_key_is_refused_because_it_can_withdraw(venue):
    with pytest.raises(AdapterError, match="main wallet"):
        px.Adapter({}, {"api_key": TRADER, "secret": KEY_TEXT})


def test_a_bad_key_is_rejected_without_quoting_it(venue):
    for junk in ("sk-NOT-A-KEY-0OIl", "[1, 2, 3]", px.b58encode(b"\x09" * 50)):
        with pytest.raises(AdapterError) as e:
            px.Adapter({}, {"api_key": WALLET, "secret": junk})
        assert junk not in str(e.value) and "trading key" in str(e.value)
        assert e.value.__cause__ is None and junk not in repr(e.value.__context__)


def test_the_wallet_address_must_be_a_solana_address(venue):
    with pytest.raises(AdapterError, match="not a Solana address"):
        px.Adapter({}, {"api_key": "0xabc", "secret": KEY_TEXT})


def test_the_key_is_kept_only_inside_the_signer(ad):
    assert KEY_TEXT not in repr(vars(ad)) and KEY_TEXT not in repr(ad.secret)
    assert ad.trader == TRADER


def test_an_rpc_address_holding_an_api_key_never_shows_in_an_error(venue, monkeypatch):
    a = px.Adapter({}, {"api_key": WALLET, "secret": KEY_TEXT,
                        "password": "https://rpc.example/?api-key=SECRET42"})

    def down(req, timeout=None):
        raise urllib.error.URLError(f"cannot reach {req.full_url}")
    monkeypatch.setattr("urllib.request.urlopen", down)
    with pytest.raises(AdapterError) as e:
        a._rpc("getBalance", [TRADER])
    assert "SECRET42" not in str(e.value) and "Solana RPC getBalance failed" in str(e.value)


def test_the_rpc_must_be_https(venue):
    with pytest.raises(AdapterError, match="https"):
        px.Adapter({}, {"api_key": WALLET, "secret": KEY_TEXT, "password": "http://rpc.example"})


# ---------------------------------------------------------------- account

def test_check_reads_equity_and_wants_sol_for_fees(ad, venue):
    venue.subs.append({"subaccountIndex": 1, "positions": [], "margin": {"portfolioValue": _money(25.5)}})
    r = ad.check()
    assert r["ok"] and r["balance"] == pytest.approx(1025.5) and r["currency"] == "USDC"
    assert WALLET not in r["account"] and px.short(WALLET) in r["account"]
    venue.sol = 1_000_000                                         # 0.001 SOL
    with pytest.raises(AdapterError, match="network fees"):
        ad.check()


def test_a_wallet_with_no_phoenix_account_says_so(ad):
    ad._api = lambda *a, **k: {"snapshot": {"capabilities": {"state": "uninitialized"}, "subaccounts": []}}
    with pytest.raises(AdapterError, match="no Phoenix trader account"):
        ad.balance("SOL")


def test_free_margin_is_what_the_cross_account_can_move(ad, venue):
    venue.subs[0]["margin"]["withdrawableQuoteCollateral"] = _money(640.0)
    assert ad.free_margin("SOL") == pytest.approx(640.0)


# ---------------------------------------------------------------- open

def test_open_long_sends_an_isolated_market_order_capped_at_the_slippage_with_its_stop(ad, venue):
    r = ad.open("SOLUSDT", "long", 0.5, stop=95.0, target=110.0, leverage=5, margin_mode="isolated",
                max_slippage_pct=0.2)
    assert paths(venue) == ["/v1/ix/place-isolated-market-order"]        # stop rode along: one transaction
    body = venue.built[0][1]
    assert body["side"] == "bid" and body["numBaseLots"] == 50 and body["symbol"] == "SOL"
    assert body["maxPriceInTicks"] == px.to_ticks(100.2, SOL)             # worst price a buy may pay
    assert body["tpSl"] == {"stopLossTriggerPrice": 95.0, "takeProfitTriggerPrice": 110.0}
    assert body["authority"] == WALLET and body["positionAuthority"] == TRADER and body["feePayer"] == TRADER
    assert 10.02 * 1e6 < body["transferAmount"] < 11.1 * 1e6      # notional / leverage, plus 10% and fees
    assert "targetLeverage" not in body                            # it would add a withdraw-type instruction
    assert r["price"] == 100.0 and r["qty"] == pytest.approx(0.5)
    assert r["stop_order_id"] == "7" and r["target_order_id"] == "8" and r["warnings"] == []
    assert r["order_id"] == px.b58encode(b"\x07" * 64)


def test_a_short_entry_may_sell_no_lower_than_the_slippage_allows(ad, venue):
    ad.open("SOL", "short", 0.5, stop=105.0, target=None, leverage=1, margin_mode="isolated",
            max_slippage_pct=0.5)
    body = venue.built[0][1]
    assert body["side"] == "ask" and body["maxPriceInTicks"] == px.to_ticks(99.5, SOL, up=True)
    assert "takeProfitTriggerPrice" not in body["tpSl"]


def test_the_transaction_is_signed_by_the_trading_key_alone(ad, venue):
    ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    tx = venue.sent[0]
    assert tx[0] == 1 and tx[1:65] == b"\x07" * 64                       # one signature
    msg = tx[65:]
    assert msg[:3] == bytes([1, 0, 2])         # one signer, the fee payer; the two programs are read-only
    assert msg[3] == 4 and msg[4:36] == PUB                               # fee payer first


def test_a_send_whose_reply_is_lost_is_still_followed_to_the_chain(ad, venue):
    rpc = venue.rpc

    def flaky(method, params):
        out = rpc(method, params)
        if method == "sendTransaction":
            raise AdapterError("Solana RPC sendTransaction failed: timed out")   # after it was sent
        return out
    ad._rpc = flaky
    r = ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    assert r["qty"] == pytest.approx(0.5)


def test_an_entry_whose_blockhash_expired_unsent_is_no_fill(ad, venue):
    rpc = venue.rpc

    def dropped(method, params):
        if method == "sendTransaction":
            return "sig"                      # accepted, then dropped: it never lands
        if method == "getSignatureStatuses":
            return {"value": [None]}
        if method == "getBlockHeight":
            return 101                        # past lastValidBlockHeight 100: it never can
        return rpc(method, params)
    ad._rpc = dropped
    with pytest.raises(NoFillError):
        ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")


def test_nothing_filled_is_no_fill(ad, venue):
    venue.refuse_entry = True
    with pytest.raises(NoFillError, match="0x1771"):
        ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")


def test_a_slow_account_view_is_waited_for_not_called_no_fill(ad, venue):
    venue.lag = 3                                    # the fill lands, the API shows it 3 reads later
    r = ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    assert r["qty"] == pytest.approx(0.5)


def test_an_existing_position_is_never_added_to(ad, venue):
    ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    with pytest.raises(AdapterError, match="already a Phoenix position"):
        ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")


def test_a_missing_stop_is_placed_on_its_own(ad, venue):
    venue.entry_stop = False
    r = ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    assert paths(venue) == ["/v1/ix/place-isolated-market-order", "/v1/ix/place-stop-loss-order"]
    sl = venue.built[1][1]
    assert sl["stopLossTriggerPrice"] == 95.0 and sl["traderSubaccountIndex"] == 1 and sl["isIsolated"]
    assert r["stop_order_id"] == "9"


def test_if_the_stop_cannot_be_placed_the_position_is_closed_and_it_says_so(ad, venue):
    venue.entry_stop, venue.stop_ok = False, False
    with pytest.raises(ProtectionError, match="the position was closed"):
        ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    close = venue.built[2][1]
    assert close["isReduceOnly"] and close["side"] == "ask" and close["numBaseLots"] == 50
    assert ad.position("SOL") is None


def test_if_closing_fails_too_it_shouts_that_the_position_is_unprotected(ad, venue):
    venue.entry_stop, venue.stop_ok, venue.close_ok = False, False, False
    with pytest.raises(ProtectionError, match="OPEN WITHOUT A STOP"):
        ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")


def test_an_order_needing_the_main_wallet_is_never_sent(ad, venue):
    venue.extra_signer = WALLET
    with pytest.raises(AdapterError, match="position authority"):
        ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    assert venue.sent == []


def test_leverage_above_the_market_cap_is_capped_and_cross_is_flagged(ad, venue):
    r = ad.open("SOL", "long", 0.5, 95.0, None, 50, "cross")
    assert venue.built[0][1]["transferAmount"] < 2.3 * 1e6        # funded for 25x, not 50x... nor 1x
    assert any("capped at 25x" in w for w in r["warnings"]) and any("isolated" in w for w in r["warnings"])


# ---------------------------------------------------------------- positions, close, cleanup

def test_position_reads_side_size_entry_and_liquidation(ad, venue):
    ad.open("SOL", "short", 0.5, 105.0, None, 1, "isolated")
    venue.mark = 98.0
    p = ad.position("SOLUSDT")
    assert p["side"] == "short" and p["qty"] == pytest.approx(0.5) and p["entry"] == 100.0
    assert p["liquidation"] == pytest.approx(90.5) and p["unrealized_pnl"] == pytest.approx(1.0)


def test_close_sells_the_whole_position_reduce_only_then_clears_its_stops(ad, venue):
    ad.open("SOL", "long", 0.5, 95.0, 110.0, 1, "isolated")
    r = ad.close("SOL")
    close, *cancels = [b for p, b in venue.built[1:]]
    assert close["isReduceOnly"] and close["side"] == "ask" and close["numBaseLots"] == 50
    assert close["maxPriceInTicks"] == px.to_ticks(95.0, SOL, up=True)     # 5% under the mark at worst
    assert sorted(c["executionDirection"] for c in cancels) == ["greater_than", "less_than"]
    assert r == {"order_id": px.b58encode(b"\x07" * 64), "price": 99.5, "qty": pytest.approx(0.5)}


def test_close_with_nothing_open_returns_nothing(ad, venue):
    assert ad.close("SOL") == {}
    assert venue.sent == []


def test_a_close_that_does_not_fill_keeps_the_stop(ad, venue):
    ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
    venue.close_ok = False
    with pytest.raises(AdapterError):
        ad.close("SOL")
    assert "/v1/ix/cancel-stop-loss-order" not in paths(venue)


def test_cleanup_cancels_every_stop_and_target_leg_and_counts_them(ad, venue):
    ad.open("SOL", "long", 0.5, 95.0, 110.0, 1, "isolated")
    assert ad.cleanup("SOL") == 2
    for _, body in venue.built[1:]:
        assert body["traderSubaccountIndex"] == 1 and body["isIsolated"] and body["positionAuthority"] == TRADER
    assert ad.cleanup("SOL") == 0


def test_exit_fills_add_up_the_fills_that_closed_the_side(ad, venue):
    def fill(at, before, delta, price, fees):
        return {"timestamp": at, "baseLotsBefore": before, "baseLotsDelta": delta, "price": price, "fees": fees}
    venue.fills = [fill("2026-12-11T14:00:00Z", "0", "1", "100", "0.03"),          # the entry, before `since`
                   fill("2026-12-11T15:00:00Z", "1", "-0.4", "110", "0.01"),
                   fill("2026-12-11T15:01:00Z", "0.6", "-0.6", "105", "0.02")]
    since = px._ms("2026-12-11T14:30:00Z")
    assert ad.exit_fills("SOL", "long", since) == {"price": pytest.approx(107.0), "qty": pytest.approx(1.0),
                                                   "fee": pytest.approx(0.03)}
    assert ad.exit_fills("SOL", "short", since) is None


# ---------------------------------------------------------------- wiring

def test_phoenix_is_a_native_exchange_and_trades_on_its_own_prices(venue):
    assert any(e["id"] == "phoenix" and e["kind"] == "phoenix" and e["testnet"] is False for e in NATIVE_EXCHANGES)
    assert isinstance(build({"kind": "phoenix"}, {"api_key": WALLET, "secret": KEY_TEXT}), px.Adapter)
    assert dashboard.VENUE_SOURCE["phoenix"] == "phoenix"


# ---------------------------------------------------------------- the pieces underneath

def test_base58_keeps_leading_zeros():
    assert px.b58encode(b"\0\0\x01") == "112"
    assert px.b58decode("112") == b"\0\0\x01"
    assert px.b58decode(TRADER) == PUB


def test_a_message_orders_accounts_by_signer_then_writable():
    ro_signer, w, ro = (px.b58encode(bytes([i]) * 32) for i in (4, 5, 6))
    ix = {"programId": ro, "data": [1, 2],
          "keys": [{"pubkey": w, "isSigner": False, "isWritable": True},
                   {"pubkey": ro_signer, "isSigner": True, "isWritable": False}]}
    msg = px.compile_message(TRADER, [ix], px.b58encode(b"\x05" * 32))
    assert msg[:3] == bytes([2, 1, 1])                 # 2 signers, 1 of them read-only, 1 read-only other
    assert msg[3] == 4
    keys = [msg[4 + 32 * i: 36 + 32 * i] for i in range(4)]
    assert keys == [PUB, bytes([4]) * 32, bytes([5]) * 32, bytes([6]) * 32]
    rest = msg[4 + 128 + 32:]
    assert rest == bytes([1, 3, 2, 2, 1, 2, 1, 2])     # 1 ix: program 3, accounts [2, 1], data [1, 2]


def test_compact_lengths_follow_solanas_encoding():
    assert px.compact_u16(0x7F) == b"\x7f" and px.compact_u16(0x80) == b"\x80\x01"
    assert px.compact_u16(0x3FFF) == b"\xff\x7f"


def test_real_ed25519_matches_rfc8032_when_the_library_is_present():
    pytest.importorskip("cryptography")
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    s = px.Signer(seed, pub)
    assert s.sign(b"").hex().startswith("e5564300c360ac729086e2cc806e828a")
    with pytest.raises(AdapterError, match="damaged"):
        px.Signer(seed, b"\0" * 32)


# ---------------------------------------------------------------- only what the action needs is signed

SYSTEM = "11111111111111111111111111111111"


def _refused(ad, venue, tamper, match, action="entry"):
    venue.tamper = tamper
    with pytest.raises(AdapterError, match=match):
        if action == "entry":
            ad.open("SOL", "long", 0.5, 95.0, None, 1, "isolated")
        else:
            ad.cleanup("SOL")
    assert FakeSigner.signed == [] and venue.sent == []          # nothing signed, nothing sent


def test_a_transfer_out_of_the_trading_wallet_is_never_signed(ad, venue):
    steal = {"programId": SYSTEM, "data": [2, 0, 0, 0] + [0] * 8,
             "keys": [{"pubkey": TRADER, "isSigner": True, "isWritable": True},
                      {"pubkey": MARKET_ACCT, "isSigner": False, "isWritable": True}]}
    _refused(ad, venue, lambda ixs, p: ixs + [steal], "program 1111…1111, which is not Phoenix")


def test_a_phoenix_withdrawal_slipped_into_an_entry_is_refused(ad, venue):
    def add(ixs, p):
        return ixs + [dict(ixs[-1], data=list(px.discriminator("withdraw_funds")))]
    _refused(ad, venue, add, "withdraw_funds")


def test_a_cancel_must_only_cancel(ad, venue):
    ad.open("SOL", "long", 0.5, 95.0, 110.0, 1, "isolated")
    FakeSigner.signed, venue.sent = [], []

    def swap(ixs, p):
        return [dict(ix, data=list(px.discriminator("place_market_order"))) if ix["programId"] == PROGRAM else ix
                for ix in ixs]
    _refused(ad, venue, swap, "place_market_order", action="cancel")


def test_an_entry_without_its_order_is_refused(ad, venue):
    _refused(ad, venue, lambda ixs, p: ixs[:3], "does not contain place_market_order")


def test_more_instructions_than_an_order_ever_needs_are_refused(ad, venue):
    _refused(ad, venue, lambda ixs, p: ixs + [ixs[2]] * 10, "more than the 14")


def test_a_priority_fee_above_the_cap_is_refused(ad, venue):
    greedy = {"programId": px.COMPUTE_BUDGET, "keys": [], "data": [3] + list((10 ** 9).to_bytes(8, "little"))}
    _refused(ad, venue, lambda ixs, p: [greedy] + ixs[1:], "priority fee")


def test_discriminators_match_a_real_mainnet_transaction():
    # first 8 data bytes of the Phoenix instructions in a mainnet isolated market order
    assert px.discriminator("place_market_order").hex() == "5a76c0fcc0632791"
    assert px.discriminator("transfer_collateral").hex() == "9da33f1bf248fb61"
