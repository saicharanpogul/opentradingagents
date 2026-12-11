"""Phoenix and Hyperliquid (with its HIP-3 markets such as trade.xyz) as candle sources.
No network: each test answers the HTTP request itself and checks what was asked."""
import io
import json
import time

import pytest

from dashboard import data
from dashboard.providers import hyperliquid, phoenix

H = 3_600_000


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def http(monkeypatch):
    """Records each request; ``answer`` decides the reply from it."""
    calls = []

    def urlopen(req, timeout=None):
        body = json.loads(req.data) if req.data else None
        calls.append({"url": req.full_url, "body": body})
        return _Resp(json.dumps(http.answer(req.full_url, body)).encode())

    http.calls = calls
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return http


def _ph(ts):
    return {"time": ts, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 3,
            "markOpen": 1, "markHigh": 2, "markLow": 0.5, "markClose": 1.5}


def test_the_new_sources_are_listed():
    assert {"phoenix", "hyperliquid", "tradexyz"} <= set(data.sources())


def test_phoenix_symbols_drop_the_stablecoin_quote_only():
    assert phoenix.market("BTCUSDT") == "BTC"
    assert phoenix.market("SOLUSDC") == "SOL"
    assert phoenix.market("EURUSD") == "EURUSD"          # an FX market, not EUR quoted in USD
    assert phoenix.market("AAPL") == "AAPL"
    assert phoenix.market("kPEPE") == "kPEPE"            # case is part of the name


def test_phoenix_pages_backwards_until_it_has_enough(http):
    newest = 472_222 * H                                  # on the hour, like the real ones

    def answer(url, body):
        q = dict(p.split("=") for p in url.split("?")[1].split("&"))
        end = int(q.get("endTime", newest))
        end -= end % H                                    # the newest candle that opened by then
        n = int(q["limit"])
        return [_ph(end - (n - 1 - i) * H) for i in range(n)]
    http.answer = answer
    got = data.load("phoenix", "BTCUSDT", "1h", 3000, closed_only=False)
    assert len(got) == 3000 and got[-1]["ts"] == newest
    assert all(b["ts"] - a["ts"] == H for a, b in zip(got, got[1:]))     # no gaps, no repeats
    assert "/v1/candles/BTC?" in http.calls[0]["url"] and "timeframe=1h" in http.calls[0]["url"]
    assert "endTime" in http.calls[1]["url"]


def test_phoenix_stops_at_the_listing(http):
    http.answer = lambda url, body: [_ph(1_700_000_000_000 + i * H) for i in range(10)]
    assert len(data.load("phoenix", "AAPL", "1h", 500, closed_only=False)) == 10
    assert len(http.calls) == 1


def test_phoenix_errors_say_what_went_wrong(http):
    http.answer = lambda url, body: {"error": "Market ID for symbol 'NOPE' was not found"}
    with pytest.raises(ValueError, match="not found"):
        data.load("phoenix", "NOPE", "1h", 10)
    with pytest.raises(ValueError, match="no 2h candles"):
        data.load("phoenix", "BTC", "2h", 10)


def test_hyperliquid_and_tradexyz_ask_for_the_right_coin(http):
    now = int(time.time() * 1000)
    http.answer = lambda url, body: [{"t": now - (3 - i) * H, "o": "1", "h": "2", "l": "0.5", "c": "1.5",
                                      "v": "3", "i": "1h", "s": body["req"]["coin"]} for i in range(3)]
    got = data.load("hyperliquid", "BTCUSDT", "1h", 2)
    assert http.calls[-1]["body"]["type"] == "candleSnapshot"
    assert http.calls[-1]["body"]["req"]["coin"] == "BTC"
    assert [c["close"] for c in got] == [1.5, 1.5]
    data.load("tradexyz", "AAPL", "1h", 2)
    assert http.calls[-1]["body"]["req"]["coin"] == "xyz:AAPL"
    assert hyperliquid.coin("xyz:NVDA") == "xyz:NVDA"     # already prefixed: kept


def test_hyperliquid_never_asks_for_more_than_it_keeps(http):
    now = int(time.time() * 1000)
    http.answer = lambda url, body: [{"t": now - H, "o": 1, "h": 1, "l": 1, "c": 1, "v": 0}]
    data.load("hyperliquid", "ETH", "4h", 20_000, closed_only=False)
    req = http.calls[-1]["body"]["req"]
    assert req["endTime"] - req["startTime"] <= (hyperliquid.KEEPS + 1) * 4 * H


def test_the_forming_candle_is_the_one_still_open(http):
    now = int(time.time() * 1000)
    start = now - now % H
    # Phoenix serves only closed candles: the forming one is this hour's 1m candles + the mark
    def phoenix(url, body):
        if "mark-price" in url:
            return {"symbol": "BTC", "markPrice": {"price": 2.5}}
        assert "timeframe=1m" in url and f"startTime={start}" in url
        return [_ph(start - 60_000), _ph(start), _ph(start + 60_000)]
    http.answer = phoenix
    f = data.forming("phoenix", "BTC", "1h")
    assert f["ts"] == start and f["open"] == 1 and f["close"] == 2.5
    assert f["high"] == 2.5 and f["low"] == 0.5 and f["volume"] == 6       # the earlier minute is not in it
    http.answer = lambda url, body: [{"t": start, "o": 1, "h": 1, "l": 1, "c": 1, "v": 0}]
    assert data.forming("tradexyz", "AAPL", "1h")["ts"] == start
    http.answer = lambda url, body: [{"t": start - H, "o": 1, "h": 1, "l": 1, "c": 1, "v": 0}]
    assert data.forming("hyperliquid", "BTC", "1h") is None          # newest one has closed
