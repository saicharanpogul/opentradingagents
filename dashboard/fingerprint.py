"""Which exact version of a strategy is this?

One short id for the rules a strategy trades by: its code, and the settings that decide what it
does. Two strategies with the same id make the same decisions on the same candles. ``version:``
in ``strategy.md`` cannot answer that, because it is typed by hand and easy to forget.

What counts: every ``.py`` file in the strategy's folder, and ``timeframe``, ``lookback``,
``data``, ``params``, ``risk``, ``universe`` and ``exits``.
What does not: the prose, the description, tags, author, ``version:``, the list of markets (a
market more does not change the rules) and ``news_check`` (a gate before trading, not a rule).

A comment in the code does count. Telling a comment from a change would need the parsed form of
the code, which differs between Python versions, so the same file would get a new id after a
Python update. A false "this changed" costs a look; a missed change could cost money.
"""
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

SETTINGS = ("timeframe", "lookback", "data", "params", "risk", "universe", "exits")
LENGTH = 16   # hex digits: 64 bits, far more than one user's strategies can make collide


def _plain(v: Any) -> Any:
    """One spelling per value: 5 and 5.0 are the same setting, and key order means nothing."""
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return int(v) if v == v and abs(v) < 1e15 and v == int(v) else repr(v)
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return str(v)


def code_files(folder: Path) -> Dict[str, bytes]:
    """The strategy's own code: ``{name: bytes}``, line endings as on any other system."""
    return {p.name: p.read_bytes().replace(b"\r\n", b"\n") for p in sorted(Path(folder).glob("*.py"))
            if p.is_file()}


def of(strategy, params: Optional[Dict] = None) -> Optional[str]:
    """The id of ``strategy`` as it is on disk now, or None for an idea without code. ``params``
    are the overrides a run was made with (``--set``), on top of the strategy's own."""
    files = code_files(strategy.path)
    if "signal.py" not in files:
        return None
    settings = {k: getattr(strategy, k) for k in SETTINGS}
    settings["params"] = {**(strategy.params or {}), **(params or {})}
    h = hashlib.sha256(b"strategy-1\0")
    h.update(json.dumps(_plain(settings), sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for name, data in files.items():
        h.update(b"\0" + name.encode("utf-8") + b"\0" + str(len(data)).encode() + b"\0" + data)
    return h.hexdigest()[:LENGTH]
