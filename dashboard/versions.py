"""What was tested is what trades: each running strategy is evaluated from a locked copy of its rules.

Without this, every update read ``signal.py`` and ``strategy.md`` from disk again, so an edit (an
agent tidying a file, say) reached paper and real-money trading at the next candle, with no new
backtest, no warning, and a paper record that then described two sets of rules at once.

So when a strategy starts on paper, and when it goes live, its rules are copied::

    $OPENTRADINGAGENTS_HOME/versions/<fingerprint>/<name>/strategy.md
                                                     /signal.py (and every other .py file)

addressed by the id of that exact version (``fingerprint.py``), and the deployment row stores the
id. From then on that row is evaluated from its copy: signals, exits, stops, targets, risk,
timeframe, lookback and data source. An edit to the files shows on the row as "edited since it
started", and reaches the row only when the user switches it (``switch``). A position keeps the
version it was opened under until it closes (``for_position``), also when its row is switched.

The copy is checked against its id whenever its files change on disk (a stat of each file is the
cheap check on every update; the hash runs only when that stat changes). A copy that is missing
or whose id no longer matches opens no new trades; the exits of what is open keep running from
the best copy left, never from nothing.

``execution.lock_version: false`` in config.yaml brings back the old behaviour for someone who
develops on paper: paper rows follow the files. A live row follows them only when the user said
so (``set_lock``, with the confirm flag from the command line), never because the config says so.
"""
import difflib
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import fingerprint, spec, state

DIR = "versions"
LOCK = "deployments"           # the one lock every writer of deployments.json takes
#: A copy a row stopped using is kept this long anyway, so a position opened from it in the
#: moment of a switch, or a request still on its way, never finds it gone.
KEEP_AFTER_USE = 24 * 3600
HISTORY_KEEP = 12              # versions remembered per row, to resolve older open positions
DIFF_LINES_MAX = 400           # lines of code difference shown at most


class SwitchRefused(ValueError):
    """A switch that may not happen yet. ``missing`` names each step that is missing."""

    def __init__(self, message: str, missing: List[Dict]):
        super().__init__(message)
        self.missing = missing


def enabled(cfg: Optional[Dict] = None) -> bool:
    """Whether rows are locked (the default). Read from the config handed in, else from disk."""
    cfg = cfg if cfg is not None else state.load_config()
    return (cfg.get("execution") or {}).get("lock_version", True) is not False


def short(fp: Optional[str]) -> str:
    return (fp or "")[:8]


def _root() -> Path:
    return state.home() / DIR


def copy_dir(fp: str, name: str) -> Path:
    return _root() / fp / name


# ------------------------------------------------------------------ cheap checks

def _sig(folder: Path) -> Optional[Tuple]:
    """What changes when any file the fingerprint reads changes: name, size, mtime, inode. A
    listdir and a stat per file, so it is cheap enough to run on every update."""
    try:
        names = sorted(os.listdir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return None
    out = []
    for n in names:
        if n == "strategy.md" or n.endswith(".py"):
            try:
                st = os.stat(folder / n)
            except FileNotFoundError:
                continue
            out.append((n, st.st_size, st.st_mtime_ns, st.st_ino))
    return tuple(out)


_mutex = threading.Lock()
_locked_cache: Dict[Tuple[str, str], Tuple[Any, Optional[spec.Strategy], Optional[str]]] = {}
_current_cache: Dict[str, Tuple[Any, Optional[str], Optional[spec.Strategy], Optional[str]]] = {}
_folders: Dict[Tuple, Path] = {}


def _load_copy(name: str, fp: str) -> Tuple[Optional[spec.Strategy], Optional[str]]:
    """The locked copy as a strategy, or (None, what is wrong with it)."""
    folder = copy_dir(fp, name)
    sig = _sig(folder)
    key = (str(_root()), name + "@" + fp)
    with _mutex:
        hit = _locked_cache.get(key)
    if hit and hit[0] == sig:
        return hit[1], hit[2]
    s, problem = None, None
    if not sig or not any(n == "strategy.md" for n, *_ in sig):
        problem = "missing"
    else:
        try:
            got = spec.load_strategy(folder)
            if fingerprint.of(got) != fp:
                problem = "changed"
            else:
                got.fingerprint = fp
                s = got
        except Exception as e:  # noqa: BLE001 - an unreadable copy is a problem to show, not a crash
            problem = f"unreadable ({e})"
    with _mutex:
        _locked_cache[key] = (sig, s, problem)
    return s, problem


def current(name: str) -> Tuple[Optional[str], Optional[spec.Strategy], Optional[str]]:
    """The strategy as its files are now: (fingerprint, strategy, error). Re-read only when a
    file changed, so the "edited since it started" check costs a few stats per update."""
    where = (os.environ.get("OPENTRADINGAGENTS_PATH"), str(state.home()), os.getcwd(), name)
    with _mutex:
        folder = _folders.get(where)
    if folder is None or not (folder / "strategy.md").exists():
        folder = spec.discover().get(name)
        if folder is None:
            return None, None, f"there is no strategy folder called {name} any more"
        with _mutex:
            _folders[where] = folder
    sig = _sig(folder)
    key = str(folder)
    with _mutex:
        hit = _current_cache.get(key)
    if hit and hit[0] == sig:
        return hit[1], hit[2], hit[3]
    fp, s, err = None, None, None
    try:
        s = spec.load_strategy(folder)
        fp = fingerprint.of(s)
        s.fingerprint = fp
        if fp is None:
            err = "it has no signal.py, so there is nothing to run"
    except Exception as e:  # noqa: BLE001
        s, err = None, str(e)
    with _mutex:
        _current_cache[key] = (sig, fp, s, err)
    return fp, s, err


# ------------------------------------------------------------------ saving a copy

def _write(path: Path, data: bytes) -> None:
    """Written and flushed to the disk, so a full disk fails here and not later, half written."""
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def save(s: spec.Strategy) -> str:
    """Copy the rules of ``s`` (strategy.md and every .py file, nothing else) under the app home,
    addressed by their fingerprint, and return it. Safe to call again and from two processes: a
    copy already there and intact is kept. Any failure (a full disk, say) removes what it wrote
    and raises, so the caller can refuse to start rather than half start."""
    with edit_lock():
        return _save(s)


def _save(s: spec.Strategy) -> str:
    fp = fingerprint.of(s)
    if fp is None:
        raise ValueError(f"{s.name} has no signal.py, so there is nothing to lock")
    dest = copy_dir(fp, s.name)
    if _load_copy(s.name, fp)[0] is not None:
        return fp
    src = Path(s.path)
    names = ["strategy.md"] + sorted(fingerprint.code_files(src))
    tmp = _root() / f".tmp-{os.getpid()}-{threading.get_ident()}-{int(time.time() * 1000)}" / s.name
    try:
        tmp.mkdir(parents=True)
        for n in names:
            _write(tmp / n, (src / n).read_bytes())
        if fingerprint.of(spec.load_strategy(tmp)) != fp:
            raise ValueError(f"{s.name} changed on disk while it was being copied; try again")
        for n in names:
            os.chmod(tmp / n, 0o444)   # a reminder, not a guard: the check against the id is the guard
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():              # missing a file or changed: replace it with the right one
            _remove(dest)
        os.rename(tmp, dest)
    except BaseException:
        _remove(tmp.parent)
        if dest.exists() and _load_copy(s.name, fp)[0] is not None:
            return fp                  # another process saved the same copy first
        raise
    finally:
        _remove(tmp.parent)
    with _mutex:
        _locked_cache.pop((str(_root()), s.name + "@" + fp), None)
    if _load_copy(s.name, fp)[0] is None:
        raise ValueError(f"the copy of {s.name} could not be checked after saving it")
    return fp


def _remove(path: Path) -> None:
    def writable(func, p, _exc):
        try:
            os.chmod(p, 0o700)
            func(p)
        except OSError:
            pass
    if path.exists():
        for p in [path, *path.rglob("*")]:
            try:
                os.chmod(p, 0o700 if p.is_dir() else 0o600)
            except OSError:
                pass
        shutil.rmtree(path, onerror=writable)


# ------------------------------------------------------------------ rows

def lock_fields(fp: str, origin: str, now: Optional[int] = None, history: Optional[List[Dict]] = None) -> Dict:
    """What a row stores about its version: the id in force, when and how it was locked, and the
    ones before it (an older open position may still be using one of them)."""
    now = int(now or time.time())
    hist = [dict(h) for h in (history or [])]
    if hist and hist[-1].get("until") is None:
        hist[-1]["until"] = now
    hist.append({"fingerprint": fp, "from": now, "until": None, "origin": origin})
    return {"fingerprint": fp, "locked_at": now, "lock_origin": origin, "versions": hist[-HISTORY_KEEP:]}




def edit_lock():
    """The lock every writer of deployments.json and of the copies holds, across processes."""
    return state.exclusive(LOCK)


def _key(d: Dict) -> Tuple:
    return tuple(d.get(k) for k in ("strategy", "symbol", "mode", "venue", "account"))


def _journal_lock(d: Dict, fp: str, origin: str, tags: Optional[Dict]) -> None:
    state.journal("deployment", event_kind="locked", strategy=d["strategy"], symbol=d["symbol"],
                  mode=d["mode"], venue=d.get("venue"), fingerprint=fp, origin=origin,
                  **{k: d[k] for k in ("paper_record_from", "paper_record_to") if k in d}, **(tags or {}))


def ensure_locked(tags: Optional[Dict] = None) -> List[Dict]:
    """Lock every row that has no version yet (rows from before this existed) to the files as they
    are now. Behaviour does not change: the copy is the files the row was already reading, and
    nothing else on the row (its start date, its paper record) is touched. Safe to run twice and
    from two processes at once. A row whose folder is missing or broken is left as it was, running
    as before, and is locked the first time its files can be read."""
    from . import deployments
    done: List[Dict] = []
    with edit_lock():
        items = deployments.load()
        if any("follows_files" in d for d in items) and enabled():
            # The yes to follow the files was for the time the lock was off. It ends when the lock
            # is on again, also when config.yaml was changed by hand, so it can never come back.
            for d in items:
                d.pop("follows_files", None)
            deployments._save(items)
        todo = [d for d in items if not d.get("fingerprint")]
        if not todo:
            return []
        now = int(time.time())
        for d in todo:
            fp, s, err = current(d["strategy"])
            if s is None or fp is None:
                done.append({"strategy": d["strategy"], "symbol": d["symbol"], "mode": d["mode"],
                             "problem": err or "it could not be read"})
                continue
            try:
                save(s)
            except Exception as e:  # noqa: BLE001 - this row runs as before and is tried again later
                done.append({"strategy": d["strategy"], "symbol": d["symbol"], "mode": d["mode"],
                             "problem": f"its copy could not be saved ({e})"})
                continue
            d.update(lock_fields(fp, "upgrade", now))
            done.append({"strategy": d["strategy"], "symbol": d["symbol"], "mode": d["mode"],
                         "venue": d.get("venue"), "fingerprint": fp})
        if any(x.get("fingerprint") for x in done):
            deployments._save(items)
    for x in done:
        if x.get("fingerprint"):
            _journal_lock(x, x["fingerprint"], "upgrade", tags)
    return done


_tried: Dict[str, float] = {}
RETRY_SECONDS = 60.0


def _lazy_lock(row: Dict) -> None:
    """A row read before the dashboard locked it (the command line, a test): lock it now, at most
    once a minute while its folder cannot be read, and fill the result into ``row``."""
    k = str(_root()) + repr(_key(row))
    if time.time() - _tried.get(k, 0.0) < RETRY_SECONDS:
        return
    _tried[k] = time.time()
    ensure_locked()
    from . import deployments
    got = next((d for d in deployments.load() if _key(d) == _key(row)), None)
    if got and got.get("fingerprint"):
        for f in ("fingerprint", "locked_at", "lock_origin", "versions"):
            row[f] = got.get(f)


def _heal(name: str, fp: str, problem: Optional[str]) -> Tuple[Optional[spec.Strategy], Optional[str]]:
    """A copy missing or changed while the strategy's own files are still exactly that version:
    save it again from them. Anything else stays a problem."""
    k = str(_root()) + "heal" + name + fp
    if time.time() - _tried.get(k, 0.0) < RETRY_SECONDS:
        return None, problem
    _tried[k] = time.time()
    fpc, sc, _ = current(name)
    if fpc != fp or sc is None:
        return None, problem
    try:
        save(sc)
    except Exception:  # noqa: BLE001 - still a problem; tried again in a minute
        return None, problem
    state.journal("version_copy_restored", strategy=name, fingerprint=fp, was=problem)
    return _load_copy(name, fp)


def follows(row: Dict, cfg: Dict) -> bool:
    """Whether this row reads the files rather than its copy: only with the lock off, and for a
    live row only when the user agreed to it for that row."""
    if enabled(cfg):
        return False
    return row.get("mode") == "paper" or bool(row.get("follows_files"))


def for_row(row: Dict, cfg: Dict) -> Dict:
    """The strategy one deployment row is evaluated from::

        {"strategy": Strategy or None, "fingerprint": the version used, "locked": the row's id,
         "follows": reads the files, "problem": why it cannot open trades, or None}

    ``strategy`` None means nothing can be evaluated for the row (no new trades)."""
    name = row["strategy"]
    if not row.get("fingerprint"):
        _lazy_lock(row)
    lf = row.get("fingerprint")
    if follows(row, cfg) or not lf:
        fp, s, err = current(name)
        ok = s is not None and fp is not None
        return {"strategy": s if ok else None, "fingerprint": fp, "locked": lf, "follows": True,
                "unlocked": not lf, "problem": None if ok else (err or "it could not be read")}
    s, problem = _load_copy(name, lf)
    if s is None:
        s, problem = _heal(name, lf, problem)
    return {"strategy": s, "fingerprint": lf, "locked": lf, "follows": False, "unlocked": False,
            "problem": None if s is not None else _problem_words(problem)}


def _problem_words(problem: Optional[str]) -> str:
    if problem == "missing":
        return "its saved copy is missing"
    if problem == "changed":
        return "its saved copy was changed after it was saved"
    return f"its saved copy is {problem}" if problem else "its saved copy cannot be used"


def position_fp(pos: Dict, row: Optional[Dict]) -> Optional[str]:
    """The version a position was opened under: stored on it, else (opened before versions were
    stored) the version its row ran at the time it opened."""
    if pos.get("fingerprint"):
        return pos["fingerprint"]
    if not row:
        return None
    hist = row.get("versions") or []
    opened = pos.get("opened_at") or 0
    before = [h for h in hist if (h.get("from") or 0) <= opened]
    pick = before[-1] if before else (hist[0] if hist else None)
    return (pick or {}).get("fingerprint") or row.get("fingerprint")


def exit_strategy(pos: Dict, row: Optional[Dict], cfg: Dict) -> Tuple[Optional[spec.Strategy], Optional[str], Optional[str]]:
    """The strategy that manages the exits of ``pos``: (strategy, version, note). Its own version
    first. If that copy cannot be used, the version its row runs now, then the strategy's files:
    a position is never left without its exits evaluated while anything can evaluate them. Only
    exits are taken from a fallback, never an entry."""
    name = pos.get("strategy")
    if row and follows(row, cfg):
        r = for_row(row, cfg)
        return r["strategy"], r["fingerprint"], r["problem"]
    fp = position_fp(pos, row)
    problem = None
    if fp:
        s, problem = _load_copy(name, fp)
        if s is None:
            s, problem = _heal(name, fp, problem)
        if s is not None:
            return s, fp, None
    why = (_problem_words(problem) if fp else "the version it opened under is not known").replace("its saved", "the saved")
    if row and row.get("fingerprint") and row["fingerprint"] != fp:
        s2, _ = _load_copy(name, row["fingerprint"])
        if s2 is not None:
            return s2, row["fingerprint"], f"{why}, so its exits run from the version the row runs now"
    fpc, sc, _ = current(name)
    if sc is not None and fpc:
        return sc, fpc, f"{why}, so its exits run from the strategy's files"
    return None, fp, (f"{why} and the strategy's files cannot be read: only its stop and target "
                      f"at the exchange protect it")


def plan(entry: Dict, cfg: Dict, held: Dict[str, Dict]) -> Dict:
    """Which strategy decides what, for one watched strategy and market.

    ``card``: the paper row (the card on the page, the paper record, the signal log).
    ``conns``: one per live connection, with the strategy whose signals reach it and whether only
    exits do (a position opened under another version than the row now runs, or a row whose copy
    cannot be used). No connection ever gets signals of two versions."""
    rows = entry.get("rows") or {}
    paper_row, live_rows = rows.get("paper"), rows.get("live") or []
    card = for_row(paper_row, cfg) if paper_row else None
    name, symbol = entry["strategy"], entry["symbol"]
    conns = []
    for t in entry.get("trades") or []:
        conn = t.get("connection")
        if not conn:
            continue
        lr = next((d for d in live_rows if d.get("venue") == conn), None)
        rv = for_row(lr, cfg) if lr else card
        if rv is None:
            continue
        pos = held.get(f"{conn}:{symbol}")
        if pos and pos.get("strategy") != name:
            pos = None
        note, exits_only, gov = None, False, rv["strategy"]
        if pos:
            same = rv["follows"] or position_fp(pos, lr) == rv["fingerprint"]
            if gov is None or not same:
                gov, _, note = exit_strategy(pos, lr, cfg)
                exits_only = True
        conns.append({"connection": conn, "trade": t, "row": rv, "position": pos,
                      "strategy": gov, "exits_only": exits_only, "note": note})
    return {"card": card, "conns": conns}


def strategies_in(p: Dict) -> List[spec.Strategy]:
    """Every distinct strategy a plan evaluates, once each."""
    out: Dict[int, spec.Strategy] = {}
    if p["card"] and p["card"]["strategy"] is not None:
        out[id(p["card"]["strategy"])] = p["card"]["strategy"]
    for c in p["conns"]:
        if c["strategy"] is not None:
            out[id(c["strategy"])] = c["strategy"]
    return list(out.values())


def row_for(strategy: str, symbol: str, mode: str = "paper", venue: Optional[str] = None,
            items: Optional[List[Dict]] = None) -> Optional[Dict]:
    from . import deployments
    symbol = symbol.upper()
    rows = [d for d in (items if items is not None else deployments.load())
            if d["strategy"] == strategy and d["symbol"] == symbol and d["mode"] == mode
            and (venue is None or d.get("venue") == venue)]
    return rows[0] if rows else None


def paper_strategy(strategy: str, symbol: str, cfg: Dict) -> spec.Strategy:
    """The strategy the paper record of this market is computed with: the paper row's version,
    or the files when the strategy is not on paper there (a "what would it have done")."""
    row = row_for(strategy, symbol, "paper")
    if row is None:
        return spec.get(strategy)
    r = for_row(row, cfg)
    if r["strategy"] is None:
        raise ValueError(f"{strategy} on {symbol.upper()}: {r['problem']}, so its paper record cannot "
                         f"be computed and it opens nothing. See `opentradingagents version-diff "
                         f"{strategy} --symbol {symbol.upper()}`.")
    return r["strategy"]


def for_position(pos: Dict, cfg: Dict, items: Optional[List[Dict]] = None) -> Optional[spec.Strategy]:
    """The strategy a held position is managed with, found from its live row."""
    row = row_for(pos.get("strategy") or "", pos.get("symbol") or "", "live", pos.get("connection"), items)
    return exit_strategy(pos, row, cfg)[0]


# ------------------------------------------------------------------ what a version was tested as

_runs_cache: Dict[str, Tuple[Any, List[Dict]]] = {}


def _runs() -> List[Dict]:
    """The run history, read again only when the file changed: the page asks on every update."""
    path = state.home() / state.RUNS
    try:
        st = os.stat(path)
        sig = (st.st_size, st.st_mtime_ns, st.st_ino)
    except FileNotFoundError:
        return []
    hit = _runs_cache.get(str(path))
    if hit and hit[0] == sig:
        return hit[1]
    runs = [{k: v for k, v in r.items() if k not in ("trades", "equity_curve")} for r in state.read_runs()]
    _runs_cache[str(path)] = (sig, runs)
    return runs


def verdict(strategy: str, fp: Optional[str], symbol: Optional[str] = None) -> Dict:
    """Whether this exact version has a backtest on record on this market: passed, failed, only on
    another market, not backtested, or
    unknown (runs recorded before runs carried a version id say nothing about which it was)."""
    runs = [r for r in _runs() if r.get("strategy") == strategy]
    mine = [r for r in runs if fp and r.get("fingerprint") == fp]
    if mine:
        want = (symbol or "").upper()
        on = [r for r in mine if not want or want in [str(x).upper() for x in r.get("symbols") or []]]
        r = max(on or mine, key=lambda x: x.get("n", 0))
        st = "passed" if r.get("verdict") == "pass" else "failed"
        if not on:   # a result on one market says nothing about another
            where = ", ".join(str(x) for x in (r.get("symbols") or [])[:3]) or "another market"
            return {"state": "other_market", "run": r.get("n"), "symbols": r.get("symbols"),
                    "says": f"This exact version {st} its backtest on {where}, not on {want}: it has not "
                            f"been backtested there."}
        return {"state": st, "run": r.get("n"), "symbols": r.get("symbols"),
                "says": f"This exact version {st} its backtest (run {r.get('n')})."}
    if any("fingerprint" not in r for r in runs):
        return {"state": "unknown", "run": None,
                "says": "Not known whether this exact version was backtested: the runs on record "
                        "were saved before runs carried a version id."}
    return {"state": "not_backtested", "run": None, "says": "This exact version has not been backtested."}


# ------------------------------------------------------------------ what changed

def _missing(d: Dict, k: str) -> Any:
    return d[k] if k in d else "(not set)"


def changes(old: spec.Strategy, new: spec.Strategy, full: bool = False) -> Dict:
    """What differs between two versions, in plain words: each setting with its old and new value,
    and each code file that changed with how many lines were added and removed (and, with
    ``full``, the lines themselves)."""
    settings = []
    plain = fingerprint._plain   # compared as the id compares them (5 and 5.0 are one value), shown as written
    for k in fingerprint.SETTINGS:
        ra, rb = getattr(old, k), getattr(new, k)
        a, b = plain(ra), plain(rb)
        if a == b:
            continue
        if isinstance(ra, dict) and isinstance(rb, dict):
            for kk in sorted(set(map(str, a)) | set(map(str, b))):
                if a.get(kk, object) != b.get(kk, object):
                    xa, xb = {str(x): v for x, v in ra.items()}, {str(x): v for x, v in rb.items()}
                    settings.append({"setting": f"{k}.{kk}", "old": _missing(xa, kk), "new": _missing(xb, kk)})
        else:
            settings.append({"setting": k, "old": ra, "new": rb})
    code = []
    fa, fb = fingerprint.code_files(old.path), fingerprint.code_files(new.path)
    for n in sorted(set(fa) | set(fb)):
        if fa.get(n) == fb.get(n):
            continue
        la = fa.get(n, b"").decode("utf-8", "replace").splitlines()
        lb = fb.get(n, b"").decode("utf-8", "replace").splitlines()
        d = list(difflib.unified_diff(la, lb, f"locked/{n}", f"now/{n}", lineterm="", n=2))
        item = {"file": n, "status": "added" if n not in fa else "removed" if n not in fb else "changed",
                "added": sum(1 for x in d if x.startswith("+") and not x.startswith("+++")),
                "removed": sum(1 for x in d if x.startswith("-") and not x.startswith("---"))}
        if full:
            item["diff"] = d[:DIFF_LINES_MAX]
            item["cut"] = len(d) > DIFF_LINES_MAX
        code.append(item)
    return {"settings": settings, "code": code, "says": changes_says(settings, code)}


def _val(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, sort_keys=True)


def changes_says(settings: List[Dict], code: List[Dict]) -> str:
    parts = [f"{x['setting']} {_val(x['old'])} to {_val(x['new'])}" for x in settings]
    for c in code:
        n = c["added"] + c["removed"]
        parts.append(f"{c['file']} {c['status']} ({c['added']} line{'s' if c['added'] != 1 else ''} added, "
                     f"{c['removed']} removed)" if n else f"{c['file']} {c['status']}")
    return "; ".join(parts) if parts else "nothing that changes what it does"


_changes_cache: Dict[Tuple, Dict] = {}


def _cached_changes(name: str, old_fp: str, old: spec.Strategy, new_fp: str, new: spec.Strategy) -> Dict:
    """Both sides are named by their content, so the difference between two ids never changes."""
    k = (name, old_fp, new_fp)
    hit = _changes_cache.get(k)
    if hit is None:
        hit = changes(old, new)
        if len(_changes_cache) > 256:
            _changes_cache.clear()
        _changes_cache[k] = hit
    return hit


def _day(ts: Optional[int]) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(int(ts))) if ts else "an unknown date"


def status(row: Dict, cfg: Optional[Dict] = None, held: Optional[Dict[str, Dict]] = None) -> Dict:
    """What a row shows about its version, with one plain ``says`` line. Cheap: stats, and a diff
    only when the files changed (then cached by the two ids)."""
    cfg = cfg if cfg is not None else state.load_config()
    name, symbol = row["strategy"], row["symbol"]
    r = for_row(row, cfg)
    lf = row.get("fingerprint")
    fpc, sc, err = current(name)
    out = {"mode": row["mode"], "venue": row.get("venue"), "fingerprint": lf, "short": short(lf),
           "locked_at": row.get("locked_at"), "origin": row.get("lock_origin"),
           "follows_files": r["follows"] and bool(lf), "current": fpc, "current_short": short(fpc),
           "edited": bool(lf and fpc and fpc != lf), "folder": "ok" if sc is not None else "unreadable",
           "folder_error": err if sc is None else None, "problem": r["problem"] if lf else None,
           "opens_trades": r["strategy"] is not None,
           "tested": verdict(name, lf, symbol) if lf else None, "changes": None, "edited_tested": None,
           "older_positions": []}
    if not lf:
        out["says"] = (f"Not locked yet: its files could not be read ({err}), so it runs as before, from "
                       f"the files, and is locked as soon as they can be read." if err else
                       "Not locked yet; it is locked to its files at the next update.")
        return out
    words = []
    if out["origin"] == "upgrade":
        words.append(f"Locked on {_day(out['locked_at'])}, not known if this is what was tested.")
    else:
        words.append(f"Runs version {short(lf)}, locked on {_day(out['locked_at'])}.")
    if r["problem"]:
        words.append(f"It opens no new trades: {r['problem']}. Exits of what is open keep running.")
    if sc is None:
        words.append("Its strategy folder cannot be read; it runs on from the saved copy. "
                     "Discard it to stop it.")
    if out["edited"]:
        old, _ = _load_copy(name, lf)
        if old is not None and sc is not None:
            out["changes"] = _cached_changes(name, lf, old, fpc, sc)
            what = out["changes"]["says"]
        else:
            what = "the saved copy cannot be read to compare"
        out["edited_tested"] = verdict(name, fpc, symbol)
        tail = ("It runs your edits, because the lock is off." if out["follows_files"]
                else "It still runs the locked version until you switch it.")
        words.append(f"Edited since it started: {what}. {tail}")
        words.append("Edited version: " + out["edited_tested"]["says"][len("This exact version "):]
                     if out["edited_tested"]["says"].startswith("This exact version ")
                     else out["edited_tested"]["says"])
    elif out["follows_files"]:
        words.append("Follows the files, because the lock is off.")
    if row["mode"] == "live" and held:
        for p in held.values():
            if p.get("strategy") == name and p.get("symbol") == symbol and p.get("connection") == row.get("venue"):
                pfp = position_fp(p, row)
                if pfp and pfp != lf:
                    out["older_positions"].append({"side": p.get("side"), "fingerprint": pfp, "short": short(pfp)})
                    words.append(f"Its open {p.get('side')} keeps version {short(pfp)} until it closes.")
    out["says"] = " ".join(words)
    return out


def annotate(summary_rows: List[Dict], cfg: Optional[Dict] = None) -> List[Dict]:
    """deployments.summary() rows with each deployment's version status added under ``version``,
    and a paper row's open side-by-side trial under ``trial``."""
    from . import trader, version_trial
    cfg = cfg if cfg is not None else state.load_config()
    held = state.read_json(trader.POSITIONS, {})
    for row in summary_rows:
        for d in ([row["paper"]] if row.get("paper") else []) + list(row.get("live") or []):
            try:
                d["version"] = status(d, cfg, held)
            except Exception as e:  # noqa: BLE001 - one unreadable row must not hide the others
                d["version"] = {"problem": str(e), "says": f"Its version could not be read: {e}"}
        if row.get("paper"):
            try:   # a side-by-side trial on this market: the file only, no candles (version_trial.py)
                row["paper"]["trial"] = version_trial.brief(row["strategy"], row["symbol"])
            except Exception:  # noqa: BLE001 - an unreadable trial file must not hide the rows
                row["paper"]["trial"] = None
    return summary_rows


def diff(strategy: str, symbol: str, mode: str = "paper", venue: Optional[str] = None,
         cfg: Optional[Dict] = None) -> Dict:
    """The full difference between the version a row runs and the files now."""
    cfg = cfg if cfg is not None else state.load_config()
    row = row_for(strategy, symbol, mode, venue)
    if row is None:
        raise ValueError(f"{strategy} is not running on {mode} on {symbol.upper()}"
                         + (f" at {venue}" if venue else ""))
    st = status(row, cfg)
    out = {"strategy": strategy, "symbol": symbol.upper(), "mode": mode, "venue": row.get("venue"),
           "version": st, "changes": None}
    lf, fpc = row.get("fingerprint"), st["current"]
    old, _ = _load_copy(strategy, lf) if lf else (None, None)
    _, new, _ = current(strategy)
    if lf and fpc and fpc != lf and old is not None and new is not None:
        out["changes"] = changes(old, new, full=True)
        out["says"] = (f"Edited since it started: {out['changes']['says']}. "
                       f"{st['edited_tested']['says']} Switch with `opentradingagents version-switch {strategy} "
                       f"--symbol {symbol.upper()}" + (f" --venue {row.get('venue')}" if mode == "live" else "")
                       + " --confirm-switch` once the user said yes.")
    elif lf and fpc == lf:
        out["says"] = "Not edited since it started: the files are the version it runs."
    else:
        out["says"] = st["says"]
    return out


# ------------------------------------------------------------------ switching

CONFIRM_SAYS = ("Switching makes a running strategy trade by its edited rules. Ask the user first; "
                "with their yes, run it again with --confirm-switch.")


def switch(strategy: str, symbol: str, mode: str = "paper", venue: Optional[str] = None,
           cfg: Optional[Dict] = None, anyway: bool = False, confirmed: bool = False,
           tags: Optional[Dict] = None, ending_trial: Optional[str] = None) -> Dict:
    """Make one row run the strategy's files as they are now.

    While a side-by-side trial runs on this market (``version_trial.py``), paper keeps the version
    the trial compares against and no row is switched to the trial's candidate; only ending the
    trial with keep (``ending_trial``, its id) moves paper to it.

    Paper: the paper record starts again from now, because the old one describes other rules (its
    dates stay in the journal). Live: the same checks as going live, for this exact version: a
    passing backtest, a paper record of this version that is ready, the news check if it has one,
    and a venue that can trail its stop if it trails. ``anyway`` passes over what it passes over
    when going live (how far the record has got), and nothing else. Open positions keep the
    version they opened under; their stops at the exchange are not touched."""
    from . import deployments, newsgate, paper, trader
    cfg = cfg if cfg is not None else state.load_config()
    symbol = symbol.upper()
    if mode not in ("paper", "live"):
        raise ValueError("mode must be paper or live")
    if not confirmed:
        raise SwitchRefused(CONFIRM_SAYS, [{"step": "confirm", "escapable": False, "says": CONFIRM_SAYS}])
    lives = [d for d in deployments.for_strategy(strategy, symbol) if d["mode"] == "live"]
    if mode == "live" and venue is None:
        if len(lives) != 1:
            raise ValueError(f"say which venue: {strategy} on {symbol} runs live on "
                             f"{', '.join(d['venue'] for d in lives) or 'none'}")
        venue = lives[0]["venue"]
    row = row_for(strategy, symbol, mode, venue if mode == "live" else None)
    if row is None:
        raise ValueError(f"{strategy} is not running on {mode} on {symbol}" + (f" at {venue}" if mode == "live" else ""))
    s_new = spec.get(strategy)          # the files now; one that cannot be read cannot be switched to
    if not s_new.built:
        raise ValueError(f"{strategy} has no signal.py now, so there is nothing to switch to")
    if s_new.is_universe:
        raise ValueError(deployments.universe_refusal(strategy))
    fp_new = fingerprint.of(s_new)
    from . import version_trial
    try:
        version_trial.guard_switch(strategy, symbol, mode, fp_new, ending_trial)
    except version_trial.TrialRefused as e:
        raise SwitchRefused(e.says, [{"step": "trial", "escapable": False, "says": e.says}]) from e
    if row.get("fingerprint") == fp_new and not follows(row, cfg):
        return {"switched": False, "strategy": strategy, "symbol": symbol, "mode": mode, "venue": row.get("venue"),
                "fingerprint": fp_new, "says": f"It already runs this version ({short(fp_new)}). Nothing changed."}
    missing: List[Dict] = []
    if mode == "live":
        v = verdict(strategy, fp_new, symbol)
        if v["state"] != "passed":
            missing.append({"step": "backtest", "escapable": True, "state": v["state"],
                            "says": f"{v['says']} Backtest it: opentradingagents backtest {strategy} --symbol {symbol}."})
        prow = row_for(strategy, symbol, "paper")
        if prow is None or prow.get("fingerprint") != fp_new or follows(prow, cfg):
            missing.append({"step": "paper", "escapable": True,
                            "says": f"Paper runs another version ({short((prow or {}).get('fingerprint'))}), so its "
                                    f"record says nothing about this one. Switch paper first: opentradingagents "
                                    f"version-switch {strategy} --symbol {symbol} --confirm-switch, and let it run."})
        else:
            try:
                paper.check_ready(strategy, symbol, cfg)
            except paper.NotReady as e:
                missing.append({"step": "paper_ready", "escapable": True, "says": f"Paper is not ready: {e.says}"})
        conns = trader.Trader.__new__(trader.Trader).connections()
        if venue in conns:
            refused = deployments._cannot_trail(strategy, venue, conns[venue], cfg, s=s_new)
            if refused:
                missing.append({"step": "trailing_stop", "escapable": False, "says": refused})
        try:
            newsgate.hold(s_new.news_check, strategy, symbol, "live")
        except newsgate.Hold as e:
            missing.append({"step": "news_check", "escapable": False, "says": str(e)})
        blocking = [m for m in missing if not (anyway and m["escapable"])]
        if blocking:
            escap = all(m["escapable"] for m in blocking)
            raise SwitchRefused(
                f"{strategy} on {symbol} at {venue} was not switched. Missing: "
                + " ".join(f"[{m['step']}] {m['says']}" for m in blocking)
                + (" Pass --anyway if the user has read that and still wants to." if escap else ""), blocking)
    now = int(time.time())
    with edit_lock():
        fp = save(s_new)
        if fp != fp_new:   # edited after the checks above were made, so they were for other rules
            raise ValueError(f"{strategy} changed while it was being switched. Nothing was switched; "
                             f"look at the difference again.")
        items = deployments.load()
        r = next((d for d in items if _key(d) == _key(row)), None)
        if r is None:
            raise ValueError(f"{strategy} on {symbol} stopped running while it was being switched")
        old_fp, old_since = r.get("fingerprint"), r.get("since")
        r.update(lock_fields(fp, "switch", now, r.get("versions")))
        if enabled(cfg):
            r.pop("follows_files", None)
        if mode == "paper":
            r["since"] = now
        deployments._save(items)
    cancelled = 0
    if mode == "live":
        cancelled = trader.expire_pending_for(strategy, symbol, venue,
                                              reason="the strategy was switched to another version before you answered")
    state.journal("deployment", event_kind="switched", strategy=strategy, symbol=symbol, mode=mode,
                  venue=row.get("venue"), fingerprint_from=old_fp, fingerprint_to=fp,
                  **({"paper_record_from": old_since, "paper_record_to": now} if mode == "paper" else {}),
                  anyway=bool(anyway and missing), skipped=[m["step"] for m in missing],
                  cancelled_approvals=cancelled, **(tags or {}))
    try:
        cleanup()
    except Exception:  # noqa: BLE001 - tidying never undoes a switch
        pass
    says = (f"Switched {mode} to version {short(fp)} (was {short(old_fp)})."
            + (f" The paper record starts again from now; the old one ran from {_day(old_since)}."
               if mode == "paper" else " Open positions keep the version they opened under until they close.")
            + (f" Passed over with --anyway: {', '.join(m['step'] for m in missing)}." if missing else ""))
    return {"switched": True, "strategy": strategy, "symbol": symbol, "mode": mode, "venue": row.get("venue"),
            "from": old_fp, "to": fp, "cancelled_approvals": cancelled, "says": says}


def set_lock(on: bool, confirmed: bool = False, tags: Optional[Dict] = None) -> Dict:
    """Switch the lock on or off (``execution.lock_version``).

    Off: paper rows follow the files again. Live rows follow them only with ``confirmed`` (the
    user's yes), and then each live row there is now is marked to follow; without it, the lock
    cannot be switched off while anything runs live. On: every row that was following the files
    is locked to them as they are now, so what it runs does not change at that moment. A paper
    row whose files changed meanwhile starts its record again, as a switch does. With the lock
    already on this changes no version: an edit reaches a locked row only through ``switch``."""
    from . import deployments, version_trial
    items = deployments.load()
    lives = [d for d in items if d["mode"] == "live"]
    if not on:
        try:
            version_trial.guard_lock_off()
        except version_trial.TrialRefused as e:
            raise SwitchRefused(e.says, [{"step": "trial", "escapable": False, "says": e.says}]) from e
        if lives and not confirmed:
            msg = (f"With the lock off, {len(lives)} live row{'s' if len(lives) != 1 else ''} would trade every "
                   f"edit at the next candle, with no check. Ask the user first; with their yes, run it again "
                   f"with --confirm-switch.")
            raise SwitchRefused(msg, [{"step": "confirm", "escapable": False, "says": msg}])
        with edit_lock():
            items = deployments.load()
            for d in items:
                if d["mode"] == "live":
                    d["follows_files"] = True
            deployments._save(items)
        state.set_config_path("execution.lock_version", False)
        state.journal("version_lock", on=False, live_rows_follow=len(lives), **(tags or {}))
        return {"lock_version": False, "live_rows_follow_files": len(lives),
                "says": "The lock is off: paper follows the files" + (", and so do the live rows now running."
                                                                    if lives else ".")}
    relocked = []
    cfg = state.load_config()
    if enabled(cfg):
        ensure_locked(tags)
        return {"lock_version": True, "relocked": [],
                "says": "The lock was already on. Nothing changed; an edited strategy moves with version-switch."}
    with edit_lock():
        items = deployments.load()
        now = int(time.time())
        for d in items:
            if follows(d, cfg):
                fp, s, _ = current(d["strategy"])
                if s is not None and fp and fp != d.get("fingerprint"):
                    save(s)
                    d.update(lock_fields(fp, "relock", now, d.get("versions")))
                    r = {"strategy": d["strategy"], "symbol": d["symbol"], "mode": d["mode"],
                         "venue": d.get("venue"), "fingerprint": fp}
                    if d["mode"] == "paper":   # the old record was not all made by these rules
                        r.update(paper_record_from=d.get("since"), paper_record_to=now)
                        d["since"] = now
                    relocked.append(r)
            d.pop("follows_files", None)
        deployments._save(items)
    state.set_config_path("execution.lock_version", True)
    for x in relocked:
        _journal_lock(x, x["fingerprint"], "relock", tags)
    state.journal("version_lock", on=True, relocked=len(relocked), **(tags or {}))
    return {"lock_version": True, "relocked": relocked,
            "says": f"The lock is on. {len(relocked)} row{'s' if len(relocked) != 1 else ''} moved to the edited files"
                    + (", and the paper record of those starts again from now." if any(
                        "paper_record_from" in x for x in relocked) else ".")}


# ------------------------------------------------------------------ tidying

def cleanup() -> List[str]:
    """Remove the copies nothing uses: no row runs them, no open position or waiting request was
    made under them, no side-by-side trial reads them, and no row or trial stopped using them in
    the last day."""
    from . import deployments, trader, version_trial
    root = _root()
    if not root.exists():
        return []
    removed = []
    with edit_lock():
        items = deployments.load()
        now = time.time()
        keep = set()
        for d in items:
            if d.get("fingerprint"):
                keep.add((d["strategy"], d["fingerprint"]))
            for h in d.get("versions") or []:
                if h.get("until") is None or now - h["until"] < KEEP_AFTER_USE:
                    keep.add((d["strategy"], h.get("fingerprint")))
        for p in state.read_json(trader.POSITIONS, {}).values():
            row = row_for(p.get("strategy") or "", p.get("symbol") or "", "live", p.get("connection"), items)
            keep.add((p.get("strategy"), position_fp(p, row)))
        for a in state.read_json(trader.APPROVALS, {}).values():
            sig = a.get("signal") or {}
            keep.add((sig.get("strategy"), sig.get("fingerprint")))
        keep.update(version_trial.kept_fingerprints())   # both sides of a side-by-side trial
        for fpdir in sorted(root.iterdir()):
            if fpdir.name.startswith("."):
                try:
                    if now - fpdir.stat().st_mtime > 3600:
                        _remove(fpdir)
                except OSError:
                    pass
                continue
            if not fpdir.is_dir():
                continue
            for ndir in sorted(fpdir.iterdir()):
                if (ndir.name, fpdir.name) not in keep:
                    _remove(ndir)
                    removed.append(f"{fpdir.name}/{ndir.name}")
            try:
                fpdir.rmdir()
            except OSError:
                pass
    return removed
