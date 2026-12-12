"""Candles from fortell.finance: Phoenix perps across crypto, US stocks and commodities.

Uses the key of the Fortell connection the user added in the dashboard, so no second
place to put a key. There is no price WebSocket, so the live engine polls this source.

History starts at each market's listing on Phoenix (``listedAt``), about a year for BTC,
and a page holds at most 1000 candles. Candles come from trades; positions mark against
Fortell's own mark price, so a backtest here and a live fill will not agree exactly.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

from .. import ratelimit, state

VENUE = "fortell"       # shared across this provider and the Fortell adapter for back-off
URL = "https://api.fortell.finance/v1/agent/price-history"
MARKETS_URL = "https://api.fortell.finance/v1/agent/perps/markets"
PAGE = 1000
INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")
RETRIES = 2          # extra tries for a page that failed or came back cut short
BACKOFF = 0.5        # seconds; doubles each retry
#: Fortell's 429 body carries ``retryAfterSeconds``; see ``_request``.
RETRY_AFTER_FIELDS = ("retryAfterSeconds",)
MARKETS_TTL = 20.0   # seconds a single /perps/markets read serves every pair's live price
CACHE_KEEP = 5000    # most closed candles kept on disk per market+timeframe


def market_id(symbol: str) -> str:
    """BTCUSDT -> PHOENIX-PERP-BTC, AAPL -> PHOENIX-PERP-AAPL."""
    from ..adapters.fortell import market_id as mid  # one mapping, not two
    return mid(symbol)


def _key() -> str:
    """The key of any Fortell connection; the user adds it once, in the dashboard."""
    from .. import secrets
    conns = state.read_json("connections.json", {})
    for name, conn in conns.items():
        if conn.get("kind") == "fortell":
            secret = secrets.load(name) or {}
            if secret.get("api_key"):
                return secret["api_key"]
    raise ValueError("no Fortell connection yet: add one in the dashboard to use its market data")


def _blocked_msg(until: float) -> str:
    return (f"Fortell has rate-limited this key until {ratelimit.until_text(until)}; "
            f"not calling it until then")


def _request(url: str, params: Dict, label: str) -> Dict:
    """One GET against Fortell, shared by price-history and markets.

    Before touching the network it honours any back-off already recorded for the venue and
    fails fast. On a 429 that carries a retry-after it records the block (shared with the
    adapter, persisted across restarts) and raises the same clear message, so the whole
    dashboard stops calling Fortell until the quota resets instead of hammering it."""
    until = ratelimit.blocked_until(VENUE)
    if until:
        raise ValueError(_blocked_msg(until))
    req = urllib.request.Request(
        f"{url}?{urllib.parse.urlencode(params)}",
        headers={"Authorization": f"Bearer {_key()}", "User-Agent": "opentradingagents/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read() or b""
        if e.code == 429:
            secs = ratelimit.retry_after_seconds(body, getattr(e, "headers", None), RETRY_AFTER_FIELDS)
            if secs:
                raise ValueError(_blocked_msg(ratelimit.record(VENUE, secs))) from e
        raise ValueError(f"Fortell {label} failed ({e.code}): {body.decode()[:200]}") from e
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Fortell {label} failed: {e}") from e


def _get(params: Dict) -> Dict:
    return _request(URL, params, "price-history")


def _rows(res: Dict) -> List[dict]:
    """columns: ts, open, high, low, close, trades, volume, volumeQuote. ts is in seconds."""
    cols = res.get("columns") or []
    idx = {name: i for i, name in enumerate(cols)}
    out = []
    for row in res.get("candles") or []:
        out.append({"ts": int(row[idx["ts"]]) * 1000,
                    "open": float(row[idx["open"]]), "high": float(row[idx["high"]]),
                    "low": float(row[idx["low"]]), "close": float(row[idx["close"]]),
                    "volume": float(row[idx["volume"]]) if "volume" in idx else 0.0})
    return out


def _page(params: Dict):
    """One page, as (rows, prevTo, ended). ``ended`` is True only when the history really
    ends here: no ``prevTo``, which is Fortell's pointer to older candles. A page that
    fails, or comes back short or empty with no ``prevTo``, may only have been cut short
    under load, so it is asked for again a couple of times before it is believed."""
    last: Optional[Exception] = None
    got = ([], None)
    for attempt in range(RETRIES + 1):
        if attempt:
            time.sleep(BACKOFF * 2 ** (attempt - 1))
        try:
            res = _get(params)
        except ValueError as e:
            if "(429)" in str(e) or ratelimit.blocked_until(VENUE):
                raise  # rate-limited: asking again only extends the wait, so say so at once
            last = e
            continue
        last = None
        rows, prev = _rows(res), res.get("prevTo")
        got = (rows, int(prev) if prev else None)
        if prev or len(rows) >= params["limit"]:
            return got[0], got[1], not prev
        # short with no prevTo: believe it only if it repeats
    if last is not None:
        raise last
    return got[0], None, True


def _page_back(symbol: str, timeframe: str, bars: int, stop_ts: Optional[int] = None) -> List[dict]:
    """Page backwards for the most recent ``bars`` candles (newest last).

    Paging stops only when Fortell says the history ends (no ``prevTo``), when ``bars`` are
    collected, or -- for an incremental refresh -- when ``stop_ts`` is reached, so the walk
    back can halt the moment it meets what the on-disk cache already holds. A short page that
    still has a ``prevTo`` does not end it; a page that keeps failing raises, because a
    backtest on a third of the history looks like a real result (39 trades instead of 121)."""
    out: List[dict] = []
    to: Optional[int] = None
    while len(out) < bars:
        params = {"marketId": market_id(symbol), "candles": timeframe, "limit": min(PAGE, bars - len(out) + 1)}
        if to is not None:
            params["to"] = to
        try:
            page, prev, ended = _page(params)
        except ValueError as e:
            raise ValueError(f"Fortell gave only {len(out)} of the {bars} {timeframe} candles asked "
                             f"for {symbol}, so the history is incomplete. Try again. ({e})") from e
        out = page + out
        if stop_ts is not None and out and out[0]["ts"] <= stop_ts:
            break  # walked back far enough to meet the cache
        if ended:
            break
        if to is not None and prev >= to:
            raise ValueError(f"Fortell gave only {len(out)} of the {bars} {timeframe} candles asked "
                             f"for {symbol}: paging did not move back. Try again.")
        to = prev
    return out


def candles(symbol: str, timeframe: str, bars: int) -> List[dict]:
    """The most recent ``bars`` candles. The forming one is dropped by ``data.load``'s
    closed-only filter.

    Closed candles are cached on disk per market+timeframe under ``state.home()/cache`` so a
    dashboard restart fetches only the handful of candles that closed while it was down, not
    the full 1,500-bar history again. Anything uncertain -- no cache, a gap, too short, or a
    corrupt file -- falls back to the proven full backward page, which is authoritative."""
    until = ratelimit.blocked_until(VENUE)
    if until:
        raise ValueError(_blocked_msg(until))
    if timeframe not in INTERVALS:
        raise ValueError(f"Fortell has no {timeframe} candles (it has {', '.join(INTERVALS)})")
    from .. import data  # lazy: data imports this module at its top
    tf_ms = data.timeframe_ms(timeframe)
    cache = _cache_path(symbol, timeframe)
    have = _read_cache(cache)
    if have:
        newest = have[-1]["ts"]
        gap_bars = int((int(time.time() * 1000) - newest) / tf_ms) + 5
        recent = _page_back(symbol, timeframe, max(10, min(bars, gap_bars)), stop_ts=newest)
        merged = _merge(have, recent)
        tail = merged[-bars:]
        contiguous = recent and recent[0]["ts"] <= newest + tf_ms and _contiguous(tail, tf_ms)
        if contiguous and len(merged) >= bars:
            _write_cache(cache, merged, tf_ms)
            return tail
    full = _page_back(symbol, timeframe, bars)
    merged = _merge(have, full)
    _write_cache(cache, merged, tf_ms)
    return merged[-bars:]


# ------------------------------------------------------------------ disk cache (closed candles)

def _cache_path(symbol: str, timeframe: str):
    return state.home() / "cache" / f"fortell-{market_id(symbol)}-{timeframe}.csv"


def _read_cache(path) -> List[dict]:
    if not path.exists():
        return []
    try:
        from .. import data
        rows = data.read_csv(path)
    except (OSError, ValueError, KeyError, TypeError):
        return []  # corrupt cache: a full load will rebuild it
    rows.sort(key=lambda c: c["ts"])
    return rows


def _write_cache(path, candles: List[dict], tf_ms: int) -> None:
    """Keep only genuinely closed candles -- never the forming one, which would later read
    back as a real bar -- bounded to the most recent ``CACHE_KEEP``."""
    now_ms = int(time.time() * 1000)
    closed = [c for c in candles if c["ts"] + tf_ms <= now_ms]
    if not closed:
        return
    from .. import data
    data.write_csv(path, closed[-CACHE_KEEP:])


def _merge(a: List[dict], b: List[dict]) -> List[dict]:
    by_ts = {c["ts"]: c for c in a}
    by_ts.update({c["ts"]: c for c in b})
    return [by_ts[k] for k in sorted(by_ts)]


def _contiguous(seq: List[dict], tf_ms: int) -> bool:
    return all(seq[i]["ts"] - seq[i - 1]["ts"] == tf_ms for i in range(1, len(seq)))


# ------------------------------------------------------------------ live price (shared markets read)

_markets_lock = threading.Lock()
_markets_cache: Dict[str, object] = {"at": 0.0, "by_id": {}}
_forming_lock = threading.Lock()
_forming: Dict[Tuple[str, str], dict] = {}


def markets(ledger: str = "challenge") -> Dict[str, dict]:
    """Every Fortell market in ONE ``/perps/markets`` read, cached for ``MARKETS_TTL`` and
    shared by all pairs' live prices. This is what keeps the poll loop from hitting
    price-history once per pair every few seconds (hundreds of calls an hour)."""
    now = time.time()
    with _markets_lock:
        by_id = _markets_cache["by_id"]
        if by_id and now - _markets_cache["at"] <= MARKETS_TTL:
            return by_id  # type: ignore[return-value]
    res = _request(MARKETS_URL, {"ledger": ledger, "detail": "full"}, "markets")
    rows = res.get("markets")
    by_id = {m["marketId"]: m for m in rows if m.get("marketId")} if isinstance(rows, list) else {}
    with _markets_lock:
        _markets_cache["at"], _markets_cache["by_id"] = time.time(), by_id
    return by_id


def forming(symbol: str, timeframe: str, ledger: str = "challenge") -> Optional[dict]:
    """The candle still being built, from the shared mark price rather than a per-pair
    price-history call.

    Fortell has no price stream and ``/perps/markets`` gives only the current mark, not the
    bar's true high/low. Those are not used by strategy signals (they run on closed candles
    only); the forming candle feeds the live mark and the simulated next-bar fill, both of
    which need the latest price (its ``close``). So the high/low here are the range of marks
    this process has seen since the bar opened -- all a polled source can honestly know --
    and ``close`` is always the latest mark."""
    if timeframe not in INTERVALS:
        return None
    mid = market_id(symbol)
    m = markets(ledger).get(mid)
    if not m:
        return None
    try:
        mark = float(m.get("markUsd"))
    except (TypeError, ValueError):
        return None
    from .. import data
    tf_ms = data.timeframe_ms(timeframe)
    now_ms = int(time.time() * 1000)
    open_ts = now_ms - (now_ms % tf_ms)
    with _forming_lock:
        st = _forming.get((mid, timeframe))
        if not st or st["ts"] != open_ts:
            st = {"ts": open_ts, "open": mark, "high": mark, "low": mark, "close": mark, "volume": 0.0}
        else:
            st["high"] = max(st["high"], mark)
            st["low"] = min(st["low"], mark)
            st["close"] = mark
        _forming[(mid, timeframe)] = st
        return dict(st)
