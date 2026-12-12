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


# --- Fortell paging: a short page is not the end of the history ---------------------------

def _fort_page(first, n, prev_to):
    """n hourly candles starting at hour ``first``, newest last, like the real response."""
    cols = ["ts", "open", "high", "low", "close", "trades", "volume", "volumeQuote"]
    rows = [[(first + i) * 3600, 1, 2, 0.5, 1.5, 1, 3, 4] for i in range(n)]
    res = {"columns": cols, "candles": rows}
    if prev_to is not None:
        res["prevTo"] = prev_to
    return res


@pytest.fixture
def fort(monkeypatch):
    from dashboard.providers import fortell
    monkeypatch.setattr(fortell, "_key", lambda: "k")
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls, script = [], []

    def urlopen(req, timeout=None):
        calls.append(req.full_url)
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        return _Resp(json.dumps(step).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return fortell, calls, script


def test_fortell_short_page_with_prevto_does_not_end_paging(fort):
    fortell, calls, script = fort
    # newest 1000 (hours 2000-2999), a short 900 page that still points earlier, then 1100 asked
    script += [_fort_page(2000, 1000, 7_200_000), _fort_page(1100, 900, 3_960_000),
               _fort_page(0, 1100, None)]
    got = fortell.candles("BTCUSDT", "1h", 3000)
    assert len(got) == 3000 and len(calls) == 3
    assert [c["ts"] for c in got] == sorted(c["ts"] for c in got)


def test_fortell_retries_a_page_that_fails_twice(fort):
    import urllib.error
    fortell, calls, script = fort
    script += [urllib.error.URLError("busy"), urllib.error.URLError("busy"), _fort_page(0, 500, None)]
    assert len(fortell.candles("BTCUSDT", "1h", 500)) == 500
    assert len(calls) == 3


def test_fortell_short_page_without_prevto_is_asked_again(fort):
    fortell, calls, script = fort
    script += [_fort_page(2000, 300, None), _fort_page(1000, 1001, None)]
    assert len(fortell.candles("BTCUSDT", "1h", 1000)) == 1000
    assert len(calls) == 2


def test_fortell_real_end_of_history_is_not_an_error(fort):
    fortell, calls, script = fort
    script += [_fort_page(0, 300, None)] * 3          # a new listing: same short answer every time
    assert len(fortell.candles("AAPL", "1h", 1000)) == 300


def test_fortell_persistent_failure_raises_instead_of_a_short_list(fort):
    import urllib.error
    fortell, calls, script = fort
    script += [_fort_page(2000, 1000, 7_200_000)] + [urllib.error.URLError("busy")] * 3
    with pytest.raises(ValueError, match="only 1000 of the 3000"):
        fortell.candles("BTCUSDT", "1h", 3000)


def test_fortell_rate_limit_is_not_retried(fort):
    """Asking again while rate-limited only extends the wait (it once grew to two hours), so a
    429 surfaces at once, records the shared back-off and never calls the venue again."""
    import io
    import urllib.error

    from dashboard import ratelimit
    fortell, calls, script = fort
    ratelimit.clear("fortell")
    body = b'{"error":"too many requests - try again in 7152s","code":"rate_limited","retryAfterSeconds":7152}'
    script += [urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(body)),
               _fort_page(0, 500, None)]
    with pytest.raises(ValueError, match="rate-limited this key until"):
        fortell.candles("BTCUSDT", "1h", 500)
    assert len(calls) == 1
    # the block is recorded and shared, so a second call fails fast with no network at all
    assert ratelimit.blocked_until("fortell") is not None
    with pytest.raises(ValueError, match="rate-limited this key until"):
        fortell.candles("BTCUSDT", "1h", 500)
    assert len(calls) == 1
