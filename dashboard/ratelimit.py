"""A small, venue-neutral record of "this venue has rate-limited us until T".

When a venue answers an HTTP call with 429 and a retry-after, the adapter or data provider
for that venue records the block here, keyed by a venue name. Every later call for that
venue checks first and fails fast -- without touching the network -- until the block
expires, so one blocked key cannot be hammered on every endpoint until the quota resets.

The record lives on disk under ``state.home()`` so a dashboard restart honours a block it
already knows about instead of walking straight back into it. Parsing a particular venue's
429 body stays in that venue's own files; only the shared "blocked until T" lives here.
"""
import email.utils
import json
import time
from typing import Optional

from . import state


def _file(venue: str) -> str:
    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in venue.lower())
    return f"ratelimit-{safe}.json"


def _read(venue: str) -> Optional[dict]:
    """The stored record, or None. A missing or corrupt file reads as "not blocked" rather
    than raising: a back-off hint must never itself become a failure."""
    p = state.home() / _file(venue)
    try:
        rec = json.loads(p.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return None
    return rec if isinstance(rec, dict) else None


def blocked_until(venue: str, now: Optional[float] = None) -> Optional[float]:
    """Epoch seconds this venue is blocked until, or None if it is not blocked right now."""
    now = time.time() if now is None else now
    rec = _read(venue)
    if not rec:
        return None
    until = rec.get("until")
    if isinstance(until, (int, float)) and until > now:
        return float(until)
    return None


def record(venue: str, retry_after_seconds, now: Optional[float] = None) -> Optional[float]:
    """Remember that the venue is blocked for ``retry_after_seconds`` from now. Returns the
    epoch it is blocked until, or None when the duration is missing or not positive (nothing
    is recorded then, so a stray 429 without a retry-after does not wedge the venue)."""
    now = time.time() if now is None else now
    try:
        secs = float(retry_after_seconds)
    except (TypeError, ValueError):
        return None
    if secs <= 0:
        return None
    until = now + secs
    state.write_json(_file(venue), {"until": until, "recorded_at": now})
    return until


def clear(venue: str) -> None:
    """Forget any block for this venue (used by tests; harmless if none is stored)."""
    import os
    try:
        os.remove(state.home() / _file(venue))
    except FileNotFoundError:
        pass


def until_text(until: float) -> str:
    """Local ``HH:MM`` for a human message such as "rate-limited ... until 14:05"."""
    return time.strftime("%H:%M", time.localtime(until))


def retry_after_seconds(body: Optional[bytes], headers=None, json_fields=()) -> Optional[float]:
    """Best-effort seconds-to-wait from an HTTP 429, or None when nothing says.

    Looks first at the standard ``Retry-After`` header (a number of seconds, or an
    HTTP-date), then at the named JSON fields in the body. The field names are the venue's
    own (Fortell sends ``retryAfterSeconds``), so the caller passes them in -- this module
    stays venue-neutral."""
    if headers is not None:
        raw = None
        try:
            raw = headers.get("Retry-After")
        except AttributeError:
            raw = None
        if raw:
            raw = str(raw).strip()
            if raw.isdigit():
                return float(raw)
            try:
                when = email.utils.parsedate_to_datetime(raw)
            except (TypeError, ValueError):
                when = None
            if when is not None:
                return max(0.0, when.timestamp() - time.time())
    if body and json_fields:
        try:
            data = json.loads(body)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            for field in json_fields:
                v = data.get(field)
                if isinstance(v, (int, float)):
                    return float(v)
                if isinstance(v, str):
                    try:
                        return float(v)
                    except ValueError:
                        pass
    return None
