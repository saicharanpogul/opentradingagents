"""Candles from Phoenix (https://phoenix.trade): perps on Solana across crypto, US stocks,
ETFs, commodities and FX.

Public market data, no key. History starts at each market's listing (October 2025 for BTC),
a page holds at most 2500 candles, and there is no stream here, so the live engine polls.
Phoenix serves only candles that have closed, so the one still forming is put together
here from this period's closed 1m candles and the live mark price.
Candles are built from trades; positions mark against Phoenix's mark price, so a backtest
and a live fill will not agree exactly.

Symbols are Phoenix's own (``BTC``, ``AAPL``, ``EURUSD``, ``kPEPE``); ``BTCUSDT`` and
``BTCUSDC`` are accepted and mean ``BTC``.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

API = "https://perp-api.phoenix.trade"
URL = API + "/v1/candles/"
PAGE = 2500
INTERVALS = ("1m", "5m", "15m", "1h", "4h", "1d")
_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000,
       "1d": 86_400_000}


def market(symbol: str) -> str:
    """BTCUSDT -> BTC. Only USDT/USDC are stripped: EURUSD is a Phoenix market of its own."""
    s = symbol.strip()
    for quote in ("USDT", "USDC"):
        if s.upper().endswith(quote) and len(s) > len(quote):
            return s[: -len(quote)]
    return s


def _fetch(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "opentradingagents/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise ValueError(f"Phoenix failed ({e.code}): {(e.read() or b'').decode()[:200]}") from e
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise ValueError(f"Phoenix failed: {e}") from e


def _get(symbol: str, params: Dict) -> List[dict]:
    res = _fetch(URL + urllib.parse.quote(market(symbol)) + "?" + urllib.parse.urlencode(params))
    if not isinstance(res, list):
        raise ValueError(f"Phoenix candles failed: {(res or {}).get('error') or res}")
    return [{"ts": int(c["time"]), "open": float(c["open"]), "high": float(c["high"]),
             "low": float(c["low"]), "close": float(c["close"]),
             "volume": float(c.get("volume") or 0.0)} for c in res]


def candles(symbol: str, timeframe: str, bars: int) -> List[dict]:
    """The most recent ``bars`` candles, paging backwards. The forming one is dropped by
    ``data.load``'s closed-only filter."""
    if timeframe not in INTERVALS:
        raise ValueError(f"Phoenix has no {timeframe} candles (it has {', '.join(INTERVALS)})")
    out: List[dict] = []
    end: Optional[int] = None
    while len(out) < bars:
        params = {"timeframe": timeframe, "limit": min(PAGE, bars - len(out) + 1)}
        if end is not None:
            params["endTime"] = end
        page = [c for c in _get(symbol, params) if end is None or c["ts"] <= end]
        if not page:
            break
        out = page + out
        if len(page) < params["limit"]:
            break                                   # reached the listing
        end = page[0]["ts"] - 1
    return out[-bars:]


def mark(symbol: str) -> float:
    res = _fetch(f"{API}/v1/market/{urllib.parse.quote(market(symbol))}/mark-price") or {}
    price = (res.get("markPrice") or {}).get("price")
    if price is None:
        raise ValueError(f"Phoenix mark price failed: {res.get('error') or res}")
    return float(price)


def forming(symbol: str, timeframe: str) -> Optional[dict]:
    """The candle still being built. Phoenix serves only closed candles, so this one is
    this period's closed 1m candles with the live mark price as its latest price."""
    if timeframe not in _MS:
        return None
    now = int(time.time() * 1000)
    start = now - now % _MS[timeframe]
    price = mark(symbol)
    mins = [] if timeframe == "1m" else [
        c for c in _get(symbol, {"timeframe": "1m", "startTime": start}) if c["ts"] >= start]
    return {"ts": start, "open": mins[0]["open"] if mins else price,
            "high": max([c["high"] for c in mins] + [price]),
            "low": min([c["low"] for c in mins] + [price]),
            "close": price, "volume": sum(c["volume"] for c in mins)}
