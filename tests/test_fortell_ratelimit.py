"""Fortell rate-limit back-off (shared, persisted), the shared markets read behind live
prices, and the on-disk candle cache. No network: every HTTP call is mocked, and a test
that expects fail-fast makes the socket itself an error if it is ever reached."""
import importlib
import io
import urllib.error

import pytest

from dashboard import ratelimit, state
from dashboard.adapters import fortell as adapter
from dashboard.providers import fortell as provider


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_429(retry_after_seconds=7152, header=None):
    body = ('{"error":"too many requests","code":"rate_limited","retryAfterSeconds":%d}'
            % retry_after_seconds).encode()
    headers = {"Retry-After": str(header)} if header is not None else {}
    return urllib.error.HTTPError("u", 429, "Too Many Requests", headers, io.BytesIO(body))


@pytest.fixture(autouse=True)
def fresh():
    """Clear the shared block and the provider's module-level caches between tests."""
    ratelimit.clear("fortell")
    provider._markets_cache["at"], provider._markets_cache["by_id"] = 0.0, {}
    provider._forming.clear()
    yield
    ratelimit.clear("fortell")


@pytest.fixture
def no_network(monkeypatch):
    """Any socket use is a test failure: proves a call fails fast while blocked."""
    def boom(*a, **k):
        raise AssertionError("a network call was made while the key was rate-limited")
    monkeypatch.setattr("urllib.request.urlopen", boom)


# --------------------------------------------------------------- A: shared, persisted back-off

def test_backoff_recorded_from_a_429_on_the_adapter_path(monkeypatch):
    a = adapter.Adapter({"ledger": "challenge"}, {"api_key": "fk_live_test"})
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: (_ for _ in ()).throw(_http_429()))
    with pytest.raises(adapter.AdapterError, match="rate-limited this key until"):
        a._call("GET", "/whoami")
    assert ratelimit.blocked_until("fortell") is not None


def test_backoff_reads_the_retry_after_header_when_there_is_no_body_field(monkeypatch):
    a = adapter.Adapter({"ledger": "challenge"}, {"api_key": "fk_live_test"})
    err = urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "120"}, io.BytesIO(b"{}"))
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: (_ for _ in ()).throw(err))
    with pytest.raises(adapter.AdapterError, match="rate-limited this key until"):
        a._call("GET", "/whoami")
    until = ratelimit.blocked_until("fortell")
    assert until is not None


def test_blocked_fails_fast_without_network_on_both_paths(no_network):
    ratelimit.record("fortell", 3600)
    a = adapter.Adapter({"ledger": "challenge"}, {"api_key": "fk_live_test"})
    with pytest.raises(adapter.AdapterError, match="rate-limited this key until"):
        a._call("GET", "/whoami")
    with pytest.raises(ValueError, match="rate-limited this key until"):
        provider.candles("BTCUSDT", "1h", 500)
    with pytest.raises(ValueError, match="rate-limited this key until"):
        provider.forming("BTCUSDT", "1h")


def test_backoff_persists_across_a_fresh_import(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: (_ for _ in ()).throw(_http_429()))
    with pytest.raises(adapter.AdapterError):
        adapter.Adapter({"ledger": "challenge"}, {"api_key": "fk_live_test"})._call("GET", "/whoami")
    # a restart re-imports the modules; the block lives on disk under state.home()
    rl = importlib.reload(ratelimit)
    assert (state.home() / "ratelimit-fortell.json").exists()
    assert rl.blocked_until("fortell") is not None


def test_backoff_clears_after_it_expires():
    until = ratelimit.record("fortell", 60, now=1_000.0)
    assert until == 1_060.0
    assert ratelimit.blocked_until("fortell", now=1_030.0) == 1_060.0   # still blocked
    assert ratelimit.blocked_until("fortell", now=1_060.1) is None      # window passed


def test_a_429_without_a_retry_after_is_not_recorded(monkeypatch):
    a = adapter.Adapter({"ledger": "challenge"}, {"api_key": "fk_live_test"})
    err = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: (_ for _ in ()).throw(err))
    with pytest.raises(adapter.AdapterError, match="failed .429."):
        a._call("GET", "/whoami")
    assert ratelimit.blocked_until("fortell") is None


# --------------------------------------------------------------- B: one shared markets read

def test_live_prices_use_one_shared_markets_read_for_all_pairs(monkeypatch):
    calls = []

    def fake_request(url, params, label):
        calls.append((url, dict(params)))
        return {"markets": [{"marketId": "PHOENIX-PERP-BTC", "markUsd": 50_000.0},
                            {"marketId": "PHOENIX-PERP-ETH", "markUsd": 2_500.0}]}

    monkeypatch.setattr(provider, "_request", fake_request)
    btc = provider.forming("BTCUSDT", "1h")
    eth = provider.forming("ETHUSDT", "1h")
    sol = provider.forming("BTCUSDT", "5m")
    assert btc["close"] == 50_000.0 and eth["close"] == 2_500.0 and sol["close"] == 50_000.0
    # three pairs, one markets read (served from the short-TTL cache), and it is markets
    assert len(calls) == 1 and calls[0][0] == provider.MARKETS_URL
    assert calls[0][1]["detail"] == "full"
    assert provider.forming("XRPUSDT", "1h") is None       # unknown market, still no new call
    assert len(calls) == 1


def test_forming_tracks_the_range_of_marks_seen_in_the_bar(monkeypatch):
    prices = iter([100.0, 103.0, 101.0])

    def fake_request(url, params, label):
        return {"markets": [{"marketId": "PHOENIX-PERP-BTC", "markUsd": next(prices)}]}

    monkeypatch.setattr(provider, "_request", fake_request)
    monkeypatch.setattr(provider, "MARKETS_TTL", -1)       # force a fresh read each call
    monkeypatch.setattr(provider.time, "time", lambda: 1_000.0)   # stay inside one bar
    a = provider.forming("BTCUSDT", "1h")
    assert a["open"] == a["high"] == a["low"] == a["close"] == 100.0
    b = provider.forming("BTCUSDT", "1h")
    assert b["high"] == 103.0 and b["close"] == 103.0 and b["open"] == 100.0
    c = provider.forming("BTCUSDT", "1h")
    assert c["high"] == 103.0 and c["low"] == 100.0 and c["close"] == 101.0


# --------------------------------------------------------------- C: cache, then incremental

def _cols_rows(first_hour, n, prev_to=None):
    cols = ["ts", "open", "high", "low", "close", "trades", "volume", "volumeQuote"]
    rows = [[(first_hour + i) * 3600, 1, 2, 0.5, 1.5, 1, 3, 4] for i in range(n)]
    res = {"columns": cols, "candles": rows}
    if prev_to is not None:
        res["prevTo"] = prev_to
    return res


def test_restart_fetches_only_what_is_newer(monkeypatch):
    import json as _json
    from urllib.parse import parse_qs, urlparse

    from dashboard import data

    monkeypatch.setattr(provider, "_key", lambda: "k")
    monkeypatch.setattr("time.sleep", lambda s: None)
    # a stable "now" at a realistic epoch hour so the current bar is hour CUR; the hours are
    # large enough that they read back from the CSV cache as milliseconds, like real candles.
    cur = 489_000
    monkeypatch.setattr(provider.time, "time", lambda: cur * 3600.0)

    calls = []

    def urlopen(req, timeout=None):
        q = parse_qs(urlparse(req.full_url).query)
        calls.append(q)
        to = int(q["to"][0]) if "to" in q else None
        limit = int(q["limit"][0])
        end = (to // 3600) if to else cur     # newest hour served, pages back on `to`
        first = end - limit + 1
        prev = (first - 1) * 3600 if first > 0 else None
        return _Resp(_json.dumps(_cols_rows(first, limit, prev)).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)

    first = data.load("fortell", "BTCUSDT", "1h", 50, closed_only=True)
    assert len(first) >= 40
    assert (provider._cache_path("BTCUSDT", "1h")).exists()
    pages_full = len(calls)
    assert pages_full >= 1

    calls.clear()
    second = data.load("fortell", "BTCUSDT", "1h", 50, closed_only=True)
    # the cache is warm, so the restart asks for a single small page, not the whole history
    assert len(second) == len(first)
    assert len(calls) == 1
    assert int(calls[0]["limit"][0]) <= 15
