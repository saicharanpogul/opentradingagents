"""Old against new: a changed version of a running strategy on paper, next to the version that runs.

Why. Someone edits a running strategy because its backtest looks better. Switching at once loses
the comparison: the results after the switch mix the change with a different market. A trial runs
both from the same candle, on the same market, timeframe, costs and starting size, so the only
thing that differs between the two records is the change.

What is compared. The **current** version is the locked copy the paper row runs now
(``versions.py``). The **candidate** is the strategy's files as they are when the trial starts,
saved as a locked copy of its own (``versions.save``, the same mechanism and the same fingerprint,
not a second one). Both are scored by the same engine paper uses (``backtest.run`` over the candles
since the trial started), so a restart loses nothing: a trial is a record of two ids, a start time
and the costs, and its numbers are derived again from the candles.

A candidate never trades. That is a property of where it lives and how it runs, not one check:

* it is stored here, in ``version_trials.json``, never as a row in ``deployments.json``. The
  trading loop reads only deployment rows (``versions.plan``), so nothing in it can ever reach a
  connection. A record read from the file is rebuilt from known fields only, so a hand edit that
  adds a venue or an account to it adds nothing;
* it runs only inside ``compare``, through ``backtest.run``, which has no adapter and places no
  order. This module imports neither the trading engine nor an adapter;
* the doors that put a version on a row refuse an open trial's candidate (``guard_switch``, called
  by ``versions.switch``), and the lock cannot be switched off while a trial is open
  (``guard_lock_off``), because then rows would follow the files, which are the candidate;
* the trading engine refuses an entry signal of an open trial's candidate version
  (``blocks``, called by ``trader.Trader``), a last guard if anything above were bypassed.

The verdict (``verdict``). Trades both versions made alike (same side, entry candle, exit candle
and result in R) say nothing about the change, so only the trades that differ are judged:

* fewer than ``MIN_DIFFERING`` (20) closed trades that differ: **too early to tell**;
* then the gap between the two is measured in R (the result of a trade in units of the risk it
  took, so a trade made by both counts the same whatever each account had grown to), against the
  noise of those same trades: ``gap = (sum of R of the candidate's own trades - sum of R of the
  current version's own trades) / sqrt(sum of R squared over all of them)``. That is how far the
  gap would usually move if each differing trade had landed on either side by chance (a sign-flip
  test, with no assumption about how R is spread);
* a gap of at least ``BAR`` (3) times its noise is **better** or **worse**; less is **no clear
  difference**. 3 and not the usual 2, because the page and the agent read the verdict at every
  update for as long as the trial runs: a 2 checked that often calls noise a win about one time in
  four over a long trial, a 3 about three times in a hundred.
* no trade differs after ``MIN_DIFFERING`` closed trades: **no difference** in what they trade.

Starting a trial is a try for the luck check (``variants.py``, ``cli._trial_inputs``): ``tries``
lists each trial's candidate as one version on one market, the same identity a backtest has, so a
candidate already backtested on that market is not counted twice.

Ending it keeps the record either way. **Drop** changes nothing that runs. **Keep** goes through the
existing door for a new version on paper (``versions.switch``, with its confirm) and does not touch
live trading: live moves only by ``version-switch --venue``, with the checks of going live. Both
offer one line for the lessons list (``lessons.py``); nothing is added unless someone adds it.
"""
import json
import math
import os
import re
import shlex
import time
import unicodedata
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from . import backtest, costs as costs_mod, exits, fingerprint, signals, state, versions

FILE = "version_trials.json"
#: Closed trades that differ between the two before any verdict but "too early".
MIN_DIFFERING = 20
#: Candles both versions need before they are scored at all (``paper.MIN_BARS``, said here so the
#: verdict sentence can be made without importing paper).
MIN_BARS_SCORED = 50
#: How many times its noise the gap must be before it is called better or worse.
BAR = 3.0
#: Differing trades kept in an ended trial's record (the counts are always whole).
KEEP_TRADES = 60
EVENT = "version_trial"
_STATUS = ("running", "kept", "dropped")


# ------------------------------------------------------------------ plain text and commands

#: What a summary may show of a setting. A value only when it is a finite number or a true or
#: false: every string, list or other value reads "text changed", with no part of it. A name only
#: when it is one of the settings the fingerprint reads, or a key the current locked version
#: already has, and only one short word (``_NAME``): anything else reads "a setting". Later agents read the summary in a lesson, so a
#: strategy file must not be able to put words in it, not even one word.
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,32}")      # also for the strategy, market and timeframe ids
NAME_MAX = 32
MAX_SETTINGS = 4
TEXT_CHANGED = "text changed"


def safe_value(v: Any) -> Any:
    """The value itself when it may be shown (a finite number, true or false), else None."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if abs(v) < 10 ** 15 else None
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    return None


def known_names(s: Any) -> frozenset:
    """The setting names a summary may show: the fingerprint's own settings, and each key the
    given (current, locked) version has under them. None (a version that cannot be read) gives none."""
    if s is None:
        return frozenset()
    out = set(fingerprint.SETTINGS)
    for k in fingerprint.SETTINGS:
        v = getattr(s, k, None)
        if isinstance(v, dict):
            out.update(f"{k}.{kk}" for kk in v if isinstance(kk, str))
    return frozenset(n for n in out if _NAME.fullmatch(n))


def change_items(ch: Any, known: frozenset) -> Dict:
    """What the candidate changed, reduced to what may be shown: each setting as a known name or
    "a setting", its old and new value (None for "text changed"), at most ``MAX_SETTINGS``, and
    whether code was edited. Run on what ``versions.changes`` found, and again on a stored record."""
    ch = ch if isinstance(ch, dict) else {}
    raw = ch.get("settings") if isinstance(ch.get("settings"), list) else []
    items = []
    for x in raw[:MAX_SETTINGS]:
        x = x if isinstance(x, dict) else {}
        n = x.get("setting")
        items.append({"setting": n if isinstance(n, str) and n in known and _NAME.fullmatch(n) else "a setting",
                      "old": safe_value(x.get("old")), "new": safe_value(x.get("new"))})
    m = ch.get("more")
    more = max(0, len(raw) - MAX_SETTINGS) + (m if isinstance(m, int) and not isinstance(m, bool) and 0 <= m < 10 ** 6 else 0)
    return {"settings": items, "more": more, "code": bool(ch.get("code"))}


def _shown(v: Any) -> str:
    return ("true" if v else "false") if isinstance(v, bool) else f"{v:g}" if isinstance(v, float) else str(v)


def describe(items: Dict) -> str:
    """The one line for a change, made only from what ``change_items`` returned."""
    parts = []
    for x in items.get("settings") or []:
        if x["old"] is None or x["new"] is None:
            parts.append(f"{x['setting']} {TEXT_CHANGED}")
        else:
            parts.append(f"{x['setting']} {_shown(x['old'])} to {_shown(x['new'])}")
    if items.get("more"):
        parts.append(f"and {items['more']} more setting{'s' if items['more'] != 1 else ''}")
    if items.get("code"):
        parts.append("code edited")
    return "; ".join(parts) if parts else "nothing that changes what it does"


def command(*words: Any) -> str:
    """A command line to show or to run, every word quoted for a POSIX shell (shlex.quote), so no
    value can run anything. A plain word is left as it is, so the line still reads normally."""
    return " ".join(shlex.quote(str(w)) for w in words)


class TrialRefused(ValueError):
    """A step that cannot happen now. ``says`` is the plain reason with the next step in it."""

    def __init__(self, says: str, step: str = "refused"):
        super().__init__(says)
        self.says, self.step = says, step


# ------------------------------------------------------------------ the record

def _clean(rec: Any) -> Optional[Dict]:
    """A stored trial rebuilt from known fields only. A candidate carries no venue, account or
    approval, whatever the file says, so nothing read from here can name a place to trade."""
    if not isinstance(rec, dict):
        return None
    cur, cand = rec.get("current") or {}, rec.get("candidate") or {}
    if not all(isinstance(x, str) and x for x in (rec.get("id"), rec.get("strategy"), rec.get("symbol"),
                                                    cur.get("fingerprint"), cand.get("fingerprint"))):
        return None
    if not isinstance(rec.get("since"), (int, float)):
        return None
    c = rec.get("costs") or {}
    out = {"id": rec["id"], "strategy": rec["strategy"], "symbol": rec["symbol"].upper(),
           "timeframe": rec.get("timeframe"), "since": int(rec["since"]),
           "status": rec.get("status") if rec.get("status") in _STATUS else "running",
           "current": {"fingerprint": cur["fingerprint"]},
           "candidate": {"fingerprint": cand["fingerprint"], "paper_only": True},
           "costs": {"fee_bps": float(c.get("fee_bps") or 0.0), "slippage_bps": float(c.get("slippage_bps") or 0.0),
                     "label": c.get("label")},
           # the change is kept as items and its line is made again here, so a hand edit of the
           # file cannot put words in it (a stored line on its own is not trusted at all)
           # names are checked against the current locked version as it is on disk now
           "change_items": change_items(rec.get("change_items"),
                                        known_names(versions._load_copy(rec["strategy"], cur["fingerprint"])[0])),
           "started_by": rec.get("started_by") if isinstance(rec.get("started_by"), dict) else {}}
    out["changes"] = describe(out["change_items"]) if isinstance(rec.get("change_items"), dict) else "an edit"
    for k in ("ended_at", "outcome", "ended_by", "final", "switch"):
        if k in rec:
            out[k] = rec[k]
    if "final" in out:
        out["final"] = _clean_final(out["final"], out)
        if out["final"] is None:
            out.pop("final")
    if out["status"] != "running" and out.get("final"):
        out["lesson"] = _lesson(out, out["final"], "kept and switched paper to it" if out["status"] == "kept" else "dropped")
    return out


_cache: Dict[str, Tuple[Any, List[Dict]]] = {}


def load() -> List[Dict]:
    """Every trial on record, oldest first. Read again only when the file changed: the trading
    engine asks on every new signal."""
    p = state.home() / FILE
    try:
        st = os.stat(p)
        sig = (st.st_size, st.st_mtime_ns, st.st_ino)
    except FileNotFoundError:
        return []
    hit = _cache.get(str(p))
    if hit and hit[0] == sig:
        return [dict(t) for t in hit[1]]
    raw = state.read_json(FILE, {})
    items = raw.get("trials") if isinstance(raw, dict) else raw
    good = [t for t in (_clean(x) for x in (items or [])) if t]
    _cache[str(p)] = (sig, good)
    return [dict(t) for t in good]


def _save(items: List[Dict]) -> None:
    state.write_json(FILE, {"version": 1, "trials": items})


def open_for(strategy: str, symbol: str, items: Optional[List[Dict]] = None) -> Optional[Dict]:
    symbol = (symbol or "").upper()
    return next((t for t in (items if items is not None else load())
                 if t["status"] == "running" and t["strategy"] == strategy and t["symbol"] == symbol), None)


def kept_fingerprints() -> List[Tuple[str, str]]:
    """(strategy, fingerprint) of every copy a trial still reads: both sides of an open trial, and
    of one ended in the last day (``versions.KEEP_AFTER_USE``). ``versions.cleanup`` keeps them."""
    now = time.time()
    out = []
    for t in load():
        if t["status"] == "running" or now - (t.get("ended_at") or 0) < versions.KEEP_AFTER_USE:
            out += [(t["strategy"], t["current"]["fingerprint"]), (t["strategy"], t["candidate"]["fingerprint"])]
    return out


def tries() -> List[Dict]:
    """Each trial's candidate as one try for the luck check, in the shape of a recorded run: one
    version (its fingerprint) on one market. No verdict and no metrics, so it never reads as a
    backtest that passed, and it adds nothing to the spread of Sharpes."""
    return [{"strategy": t["strategy"], "fingerprint": t["candidate"]["fingerprint"], "symbols": [t["symbol"]],
             "timeframe": t.get("timeframe"), "trial": t["id"], "pooled": False} for t in load()]


# ------------------------------------------------------------------ the guards

def blocks(sig: Dict) -> Optional[str]:
    """Why the trading engine must not act on this signal, or None. An entry of a version that is
    an open trial's candidate on that market never reaches a venue. Only an exit passes, since it
    can only close what is already held; any other action, known or not, counts as an entry."""
    if sig.get("action") == signals.ACTIONS["flat"]:
        return None
    fp, name, sym = sig.get("fingerprint"), sig.get("strategy"), (sig.get("symbol") or "").upper()
    if not fp:
        return None
    t = open_for(name or "", sym)
    if t and t["candidate"]["fingerprint"] == fp and t["current"]["fingerprint"] != fp:
        return (f"version {versions.short(fp)} of {name} is a paper-only candidate in a trial on {sym}; "
                f"a candidate never places a real order")
    return None


def guard_switch(strategy: str, symbol: str, mode: str, fp_new: Optional[str],
                 ending_trial: Optional[str] = None) -> None:
    """Called by ``versions.switch``. While a trial runs on this market, paper keeps its current
    version (the trial compares against it), and no row is switched to the candidate. Only ending
    the trial with keep (``ending_trial``) moves paper to it."""
    t = open_for(strategy, symbol)
    if not t or t["id"] == ending_trial:
        return
    sym = symbol.upper()
    if mode == "paper":
        raise TrialRefused(
            f"A trial of version {versions.short(t['candidate']['fingerprint'])} against "
            f"{versions.short(t['current']['fingerprint'])} runs on {sym}, so paper keeps the version it compares "
            f"against. End it first: {command('opentradingagents', 'version-trial', 'end', strategy, '--symbol', sym)} "
            f"--keep --confirm-switch (switches paper to the candidate) or --drop.", "trial_running")
    if fp_new and fp_new == t["candidate"]["fingerprint"]:
        raise TrialRefused(
            f"Version {versions.short(fp_new)} is a paper-only candidate in a trial on {sym}: it cannot go live. "
            f"End the trial with --keep (paper moves to it, live does not), let paper run, then switch live "
            f"with version-switch --venue.", "trial_running")


def guard_lock_off() -> None:
    """With the lock off, rows follow the files, and the files are an open trial's candidate."""
    running = [t for t in load() if t["status"] == "running"]
    if running:
        names = ", ".join(f"{t['strategy']} {t['symbol']}" for t in running)
        raise TrialRefused(
            f"A trial is running ({names}). With the lock off, rows would run the files, which are the trial's "
            f"candidate. End the trial first with opentradingagents version-trial end <name> --symbol <SYMBOL> "
            f"--drop or --keep.", "trial_running")


# ------------------------------------------------------------------ start

def start(strategy: str, symbol: str, cfg: Optional[Dict] = None, tags: Optional[Dict] = None) -> Dict:
    """Start a trial: the strategy's files as they are now (the candidate) against the version its
    paper row runs (the current one), from the next candle, on paper only."""
    from . import deployments, spec
    cfg = cfg if cfg is not None else state.load_config()
    symbol = (symbol or "").upper()
    spec.get(strategy)   # a name that is not a strategy is refused with the usual words
    hint = command("opentradingagents", "version-trial", "status", strategy, "--symbol", symbol)
    if open_for(strategy, symbol):
        raise TrialRefused(f"A trial already runs for {strategy} on {symbol}. See it with {hint}, or end it with "
                           f"{command('opentradingagents', 'version-trial', 'end', strategy, '--symbol', symbol)} "
                           f"--drop.", "already_running")
    if not versions.enabled(cfg):
        raise TrialRefused("The version lock is off, so paper follows the files and there is no locked version "
                           "to compare with. Switch it on first: opentradingagents version-lock --on.", "lock_off")
    prow = versions.row_for(strategy, symbol, "paper")
    if prow is None:
        raise TrialRefused(f"{strategy} is not on paper on {symbol}, so there is no current version to compare "
                           f"with. Start it on paper first: {command('opentradingagents', 'promote', strategy, '--symbol', symbol)}.",
                           "not_on_paper")
    r = versions.for_row(prow, cfg)
    cur = r["strategy"]
    if cur is None or not r["fingerprint"]:
        raise TrialRefused(f"{strategy} on {symbol}: {r['problem']}, so it cannot be compared. See "
                           f"{command('opentradingagents', 'version-diff', strategy, '--symbol', symbol)}.", "current_unusable")
    cur_fp = r["fingerprint"]
    for lr in deployments.for_strategy(strategy, symbol):
        if lr["mode"] == "live" and versions.follows(lr, cfg):
            raise TrialRefused(f"Live trading of {strategy} at {lr.get('venue')} follows the files, so an edit "
                               f"already trades there. Switch the lock on first: version-lock --on.", "lock_off")
    cand_fp, cand, err = versions.current(strategy)
    if cand is None or not cand_fp:
        raise TrialRefused(f"The files of {strategy} cannot be read ({err}), so there is no candidate. Fix them, "
                           f"backtest them, then start the trial.", "candidate_unreadable")
    if cand_fp == cur_fp:
        raise TrialRefused(f"The files of {strategy} are the version paper runs now ({versions.short(cur_fp)}). "
                           f"Edit them first; the trial runs the edit as the candidate next to this one.",
                           "nothing_changed")
    if cand.is_universe:
        raise TrialRefused(deployments.universe_refusal(strategy), "universe")
    if cand.timeframe != cur.timeframe:
        raise TrialRefused(f"The edit moves the timeframe from {cur.timeframe} to {cand.timeframe}. A trial compares "
                           f"two versions on the same candles, so both need one timeframe. Backtest the "
                           f"{cand.timeframe} version as its own strategy instead.", "timeframe")
    if fingerprint._plain(cand.data) != fingerprint._plain(cur.data):
        raise TrialRefused("The edit changes where the prices come from (data:). A trial compares two versions on "
                           "the same candles, so both need one source.", "data_source")
    charged = costs_mod.charge(cfg, strategy, symbol)
    costs = {"fee_bps": float(charged["fee_bps"]), "slippage_bps": float(charged["slippage_bps"]),
             "label": charged.get("label")}
    ch_items = change_items(versions.changes(cur, cand), known_names(cur))
    what = describe(ch_items)
    now = int(time.time())
    with versions.edit_lock():
        fp = versions.save(cand)
        if fp != cand_fp:
            raise TrialRefused(f"{strategy} changed on disk while the trial was being started. Nothing was started; "
                               f"try again.", "changed_while_starting")
        items = load()
        if open_for(strategy, symbol, items):
            raise TrialRefused(f"A trial already runs for {strategy} on {symbol}. See it with {hint}.", "already_running")
        rec = _clean({"id": f"{strategy}@{symbol}@{now}", "strategy": strategy, "symbol": symbol,
                      "timeframe": cur.timeframe, "since": now, "status": "running",
                      "current": {"fingerprint": cur_fp}, "candidate": {"fingerprint": fp},
                      "costs": costs, "change_items": ch_items, "started_by": tags or {}})
        items.append(rec)
        _save(items)
    state.journal(EVENT, event_kind="started", strategy=strategy, symbol=symbol, current=cur_fp,
                  candidate=fp, changes=what, **(tags or {}))
    return {"started": True, "trial": rec,
            "says": (f"Trial started on {symbol}: version {versions.short(fp)} ({what}) runs on paper next to "
                     f"{versions.short(cur_fp)}, from the next {cur.timeframe} candle, with the same costs "
                     f"({costs['fee_bps']:g} bps fee, {costs['slippage_bps']:g} bps slippage a side) and size. It never "
                     f"places a real order. It counts as a try in the luck check. Check it with {hint}.")}


# ------------------------------------------------------------------ the comparison

def _key(t: Dict) -> Tuple:
    return (t["side"], t["entry_ts"], t["exit_ts"], round(float(t.get("r") or 0.0), 4))


def _trade(t: Dict) -> Dict:
    cost = abs(t["entry"] * t["qty"]) or 1.0
    return {"side": t["side"], "entry_ts": t["entry_ts"], "exit_ts": t["exit_ts"], "exit_reason": t["exit_reason"],
            "r": round(float(t.get("r") or 0.0), 3), "pnl_pct": round(t["pnl"] / cost * 100, 2)}


def match(a: List[Dict], b: List[Dict]) -> Tuple[int, List[Dict], List[Dict]]:
    """(trades the two made alike, trades only ``a`` made, trades only ``b`` made). Alike is the same
    side, entry candle, exit candle and result in R; each trade is matched at most once."""
    common = Counter(_key(t) for t in a) & Counter(_key(t) for t in b)

    def own(ts: List[Dict]) -> List[Dict]:
        seen: Counter = Counter()
        out = []
        for t in ts:
            k = _key(t)
            seen[k] += 1
            if seen[k] > common[k]:
                out.append(t)
        return out

    return sum(common.values()), own(a), own(b)


def verdict(cur_only: List[float], cand_only: List[float], same: int, size_differs: bool = False,
            bars: Optional[int] = None, timeframe: Optional[str] = None) -> Dict:
    """The honest verdict from the R of the trades that differ. See the module doc for the rule."""
    n = len(cur_only) + len(cand_only)
    v = {"differing": n, "same": same, "need": MIN_DIFFERING, "bar": BAR, "gap": None,
         "candidate_r": round(sum(cand_only), 2), "current_r": round(sum(cur_only), 2),
         "candidate_n": len(cand_only), "current_n": len(cur_only), "size_differs": bool(size_differs),
         "bars": bars, "timeframe": timeframe if isinstance(timeframe, str) and _NAME.fullmatch(timeframe) else None}
    if n == 0:
        v["state"] = "same" if same >= MIN_DIFFERING else "too_early"
    elif n < MIN_DIFFERING:
        v["state"] = "too_early"
    else:
        noise = math.sqrt(sum(x * x for x in cur_only + cand_only))
        gap = (sum(cand_only) - sum(cur_only)) / noise if noise > 0 else 0.0
        v["gap"] = round(gap, 2)
        v["state"] = "better" if gap >= BAR else "worse" if gap <= -BAR else "no_clear_difference"
    v["says"] = verdict_says(v)
    return v


def verdict_says(v: Dict) -> str:
    """The sentence of a verdict, made from its numbers alone (also for a record read from disk)."""
    n, same, st = v["differing"], v["same"], v["state"]
    if st == "same":
        tail = (" They differ only in size, which this trial cannot tell apart from luck; compare their "
                "worst drops." if v.get("size_differs") else "")
        return f"No difference in what they trade: all {same} closed trades were the same.{tail}"
    if st == "too_early":
        if v.get("bars") is not None and v["bars"] < MIN_BARS_SCORED:
            return (f"Too early to tell: {v['bars']} {v.get('timeframe') or ''} candles since it started, "
                    f"{n} of {MIN_DIFFERING} differing closed trades so far.").replace("  ", " ")
        if n == 0:
            return f"Too early to tell: no closed trade differs yet ({same} alike so far)."
        return f"Too early to tell: {n} of {MIN_DIFFERING} differing closed trades so far."
    if st not in ("better", "worse", "no_clear_difference"):
        return "Not scored."
    nums = (f"the {v['candidate_n']} trades only the candidate made total {v['candidate_r']:+.1f}R, the "
            f"{v['current_n']} only the current version made {v['current_r']:+.1f}R: a gap of "
            f"{abs(v['gap'] or 0):.1f} times its noise, where the bar is {BAR:g}")
    return {"better": f"Better: {nums}.", "worse": f"Worse: {nums}."}.get(
        st, f"No clear difference: {nums}, so this could be luck.")


def _num(x: Any) -> Optional[float]:
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _int(x: Any) -> int:
    return int(x) if _num(x) is not None and 0 <= x < 10 ** 9 else 0


_STATES = ("too_early", "better", "worse", "no_clear_difference", "same", "unreadable")


def _clean_final(f: Any, t: Dict) -> Optional[Dict]:
    """An ended trial's numbers, as read from disk: numbers and fixed words only, every sentence made
    again from them, so a hand edit of the file cannot put text in front of a reader."""
    if not isinstance(f, dict):
        return None
    sides = {}
    for label in ("current", "candidate"):
        d = f.get(label) if isinstance(f.get(label), dict) else {}
        fp = t[label]["fingerprint"]
        sides[label] = {"fingerprint": fp, "short": versions.short(fp), "trades": _int(d.get("trades")),
                        "return_pct": _num(d.get("return_pct")), "max_drawdown_pct": _num(d.get("max_drawdown_pct")),
                        "win_rate": _num(d.get("win_rate")), "open": None}
    vv = f.get("verdict") if isinstance(f.get("verdict"), dict) else {}
    v = {"state": vv.get("state") if vv.get("state") in _STATES else "unreadable",
         "differing": _int(vv.get("differing")), "same": _int(vv.get("same")), "need": MIN_DIFFERING, "bar": BAR,
         "gap": _num(vv.get("gap")), "candidate_r": _num(vv.get("candidate_r")) or 0.0,
         "current_r": _num(vv.get("current_r")) or 0.0, "candidate_n": _int(vv.get("candidate_n")),
         "current_n": _int(vv.get("current_n")), "size_differs": vv.get("size_differs") is True,
         "bars": _int(vv.get("bars")) if vv.get("bars") is not None else None,
         "timeframe": t.get("timeframe") if isinstance(t.get("timeframe"), str) and _NAME.fullmatch(t["timeframe"]) else None}
    v["says"] = verdict_says(v)

    def trade(x: Any) -> Optional[Dict]:
        if not isinstance(x, dict) or x.get("side") not in ("long", "short"):
            return None
        return {"side": x["side"], "entry_ts": _num(x.get("entry_ts")),
                "exit_ts": _num(x.get("exit_ts")),
                "exit_reason": x.get("exit_reason") if isinstance(x.get("exit_reason"), str)
                and _NAME.fullmatch(x["exit_reason"]) else "exit",
                "r": _num(x.get("r")) or 0.0, "pnl_pct": _num(x.get("pnl_pct")) or 0.0}
    dd = f.get("differing") if isinstance(f.get("differing"), dict) else {}
    out = {"id": t["id"], "strategy": t["strategy"], "symbol": t["symbol"], "timeframe": v["timeframe"],
           "since": t["since"], "status": t["status"], "costs": t["costs"], "changes": t.get("changes") or "",
           "min_differing": MIN_DIFFERING, "bar": BAR, "bars": _int(f.get("bars")), "complete": f.get("complete") is not False,
           "from_ts": _num(f.get("from_ts")), "current": sides["current"], "candidate": sides["candidate"],
           "same_trades": _int(f.get("same_trades")), "verdict": v, "problem": None,
           "differing": {k: [y for y in (trade(x) for x in (dd.get(k) or [])[:KEEP_TRADES]) if y]
                         for k in ("current_only", "candidate_only")}}
    out["says"] = _compose(out)
    return out


def _compose(c: Dict) -> str:
    """The one-line summary of a comparison, from its numbers."""
    cur, cand, v = c["current"], c["candidate"], c["verdict"]
    says = (f"{c['strategy']} on {c['symbol']}, since {_day(c['since'])}: current {cur['short']} {_brief(cur)}; "
            f"candidate {cand['short']} {_brief(cand)}. {c['same_trades']} trades alike, {v['differing']} differ. "
            f"{v['says']}")
    if c.get("complete") is False:
        says += " The prices on hand do not reach back to the start, so both are scored from the oldest candle."
    return says


_cmp_cache: Dict[Tuple, Dict] = {}


def _copy(name: str, fp: str):
    s, problem = versions._load_copy(name, fp)
    if s is None:
        s, problem = versions._heal(name, fp, problem)
    return s, (None if s is not None else versions._problem_words(problem))


def compare(trial: Dict, cfg: Optional[Dict] = None, candles: Optional[List[dict]] = None) -> Dict:
    """Both versions over the candles since the trial started, side by side. An ended trial shows
    the numbers it ended with."""
    if trial["status"] != "running" and isinstance(trial.get("final"), dict):
        return trial["final"]
    from . import paper
    cfg = cfg if cfg is not None else state.load_config()
    name, symbol = trial["strategy"], trial["symbol"]
    cur, p_cur = _copy(name, trial["current"]["fingerprint"])
    cand, p_cand = _copy(name, trial["candidate"]["fingerprint"])
    base = {"id": trial["id"], "strategy": name, "symbol": symbol, "timeframe": trial.get("timeframe"),
            "since": trial["since"], "status": trial["status"], "costs": trial["costs"],
            "changes": trial.get("changes") or "", "min_differing": MIN_DIFFERING, "bar": BAR}
    if cur is None or cand is None:
        which = "current" if cur is None else "candidate"
        return {**base, "problem": f"the {which} version cannot be read: {p_cur or p_cand}",
                "current": None, "candidate": None,
                "verdict": {"state": "unreadable", "says": f"The {which} version's saved copy cannot be used, so the "
                                                         f"trial cannot be scored. Drop it and start a new one."},
                "says": f"The {which} version's saved copy cannot be used."}
    if candles is None:
        candles = paper._candles_for(cur, name, symbol, cfg)
    key = (trial["id"], trial["since"], trial["current"]["fingerprint"], trial["candidate"]["fingerprint"], len(candles),
           candles[-1]["ts"] if candles else 0, trial["costs"]["fee_bps"], trial["costs"]["slippage_bps"])
    hit = _cmp_cache.get(key)
    if hit is not None:
        return hit
    since_ms = trial["since"] * 1000
    complete = bool(candles) and candles[0]["ts"] <= since_ms
    start = next((i for i, c in enumerate(candles) if c["ts"] >= since_ms), len(candles))
    lb = max(cur.lookback, cand.lookback)
    if not complete:
        start = min(lb, len(candles))
    window = candles[start:]
    fee, slip = trial["costs"]["fee_bps"], trial["costs"]["slippage_bps"]
    sides: Dict[str, Optional[Dict]] = {}
    closed: Dict[str, List[Dict]] = {}
    for label, s in (("current", cur), ("candidate", cand)):
        warm = candles[max(0, start - s.lookback):start]
        side = {"fingerprint": s.fingerprint, "short": versions.short(s.fingerprint), "trades": 0,
                "return_pct": None, "max_drawdown_pct": None, "win_rate": None, "open": None}
        closed[label] = []
        if window and len(warm) + len(window) >= paper.MIN_BARS:
            res = backtest.run(s, warm + window, fee_bps=fee, slippage_bps=slip, oos_fraction=0.0,
                               trade_from_ts=window[0]["ts"], exits=exits.effective(s, cfg))
            done = [t for t in res["trades"] if t["exit_reason"] != "end"]
            closed[label] = done
            m = res["all"]
            wins = sum(1 for t in done if t["pnl"] > 0)
            side.update(trades=len(done), return_pct=m.get("return_pct"), max_drawdown_pct=m.get("max_drawdown_pct"),
                        win_rate=round(wins / len(done), 4) if done else None,
                        open=({k: res["trades"][-1][k] for k in ("side", "entry", "entry_ts")}
                              if res["trades"] and res["trades"][-1]["exit_reason"] == "end" else None))
        sides[label] = side
    same, cur_only, cand_only = match(closed["current"], closed["candidate"])
    size_differs = fingerprint._plain(cur.risk) != fingerprint._plain(cand.risk)
    bars = len(window)
    v = verdict([float(t.get("r") or 0.0) for t in cur_only], [float(t.get("r") or 0.0) for t in cand_only],
                same, size_differs, bars=bars, timeframe=trial.get("timeframe"))
    out = {**base, "bars": bars, "complete": complete, "from_ts": window[0]["ts"] if window else None,
           "current": sides["current"], "candidate": sides["candidate"], "same_trades": same,
           "differing": {"current_only": [_trade(t) for t in cur_only], "candidate_only": [_trade(t) for t in cand_only]},
           "verdict": v, "problem": None}
    out["says"] = _compose(out)
    if len(_cmp_cache) > 128:
        _cmp_cache.clear()
    _cmp_cache[key] = out
    return out


def _brief(side: Dict) -> str:
    if side.get("return_pct") is None:
        return "has not been scored yet"
    wr = side.get("win_rate")
    return (f"{side['trades']} trades, {side['return_pct']:+g}% after costs, worst drop {side['max_drawdown_pct']:g}%"
            + (f", {round(wr * 100)}% won" if wr is not None else ""))


def _day(ts: Optional[int]) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(ts))) if ts else "an unknown date"


def _where_now(trial: Dict, cfg: Dict) -> List[str]:
    """What changed around a running trial: the strategy stopped, removed, or its files edited again."""
    notes = []
    name, sym = trial["strategy"], trial["symbol"]
    if trial["status"] != "running":
        return notes
    prow = versions.row_for(name, sym, "paper")
    if prow is None:
        notes.append(f"{name} no longer runs on paper on {sym}. The trial still compares the two saved versions; "
                     f"keep needs it on paper again, drop works now.")
    elif prow.get("fingerprint") != trial["current"]["fingerprint"]:
        notes.append(f"Paper now runs {versions.short(prow.get('fingerprint'))}, not the trial's current version.")
    fpc, sc, _ = versions.current(name)
    if sc is None:
        notes.append(f"The folder of {name} is gone or unreadable. The trial runs on from its saved copies; keep needs "
                     f"the files back as the candidate.")
    elif fpc != trial["candidate"]["fingerprint"]:
        notes.append(f"The files were edited again after the trial started (now {versions.short(fpc)}). The trial "
                     f"keeps running the candidate it started with ({versions.short(trial['candidate']['fingerprint'])}).")
    return notes


def status(strategy: Optional[str] = None, symbol: Optional[str] = None, cfg: Optional[Dict] = None,
           candles: Optional[List[dict]] = None, ended: bool = True) -> Dict:
    """Every trial (or one strategy's, or one market's), the open ones with live numbers."""
    cfg = cfg if cfg is not None else state.load_config()
    sym = (symbol or "").upper() or None
    out = []
    for t in load():
        if strategy and t["strategy"] != strategy or sym and t["symbol"] != sym:
            continue
        if t["status"] != "running" and not ended:
            continue
        try:
            c = compare(t, cfg, candles)
        except Exception as e:  # noqa: BLE001 - one unreadable price source must not hide the others
            c = {"id": t["id"], "strategy": t["strategy"], "symbol": t["symbol"], "status": t["status"],
                 "problem": str(e), "verdict": {"state": "unreadable", "says": f"Could not be scored: {e}"},
                 "says": f"Could not be scored: {e}"}
        c = dict(c)
        c.update(status=t["status"], outcome=t.get("outcome"), ended_at=t.get("ended_at"),
                 notes=_where_now(t, cfg), lesson=t.get("lesson"))
        if c["notes"]:
            c["says"] = c.get("says", "") + " " + " ".join(c["notes"])
        out.append(c)
    running = [x for x in out if x["status"] == "running"]
    if not out:
        says = ("No trial on record" + (f" for {strategy}" if strategy else "") + (f" on {sym}" if sym else "")
                + ". Start one after an edit with opentradingagents version-trial start <name> --symbol <SYMBOL>.")
    elif running:
        says = " ".join(x["says"] for x in running)
    else:
        says = f"{len(out)} ended trial{'s' if len(out) != 1 else ''} on record, none running."
    return {"trials": out, "running": len(running), "says": says}


def brief(strategy: str, symbol: str) -> Optional[Dict]:
    """What a card needs, read from the file only (no candles): the open trial and its two ids, or
    when none runs, how the last one ended (so the page knows there is a record to show)."""
    items = load()
    t = open_for(strategy, symbol, items)
    if t:
        return {"running": True, "id": t["id"], "since": t["since"],
                "current": versions.short(t["current"]["fingerprint"]),
                "candidate": versions.short(t["candidate"]["fingerprint"]), "changes": t.get("changes") or ""}
    sym = (symbol or "").upper()
    ended = [x for x in items if x["strategy"] == strategy and x["symbol"] == sym]
    if not ended:
        return None
    return {"running": False, "id": ended[-1]["id"], "status": ended[-1]["status"],
            "ended_at": ended[-1].get("ended_at")}


# ------------------------------------------------------------------ end

CONFIRM_KEEP = ("Keeping switches the paper row to the candidate, and its paper record starts again from now. "
                "Live trading does not change. Ask the user first; with their yes, run it again with --confirm-switch.")


def _lesson(t: Dict, cmp: Dict, outcome: str) -> Dict:
    """One line offered for the lessons list. Data, not prose: plain names, the short change summary
    and the numbers, nothing taken whole from a file. The command quotes every value."""
    v = cmp.get("verdict") or {}
    word = {"better": "helped", "worse": "hurt", "no_clear_difference": "made no clear difference",
            "same": "changed no trade", "too_early": "was too early to judge"}.get(v.get("state"), "was not scored")
    num = lambda x: x if isinstance(x, (int, float)) and math.isfinite(x) else 0   # noqa: E731
    tok = lambda x, w: x if isinstance(x, str) and _NAME.fullmatch(x) else w      # noqa: E731
    text = (f"{tok(t['strategy'], 'a strategy')} on {tok(t['symbol'], 'a market')} {tok(t.get('timeframe'), '')}: "
            f"{describe(t.get('change_items') or {})} {word} on paper ({int(num(v.get('differing')))} differing "
            f"trades, {num(v.get('candidate_r')):+g}R vs {num(v.get('current_r')):+g}R), {outcome}.")
    text = " ".join(text.split())[:240]
    about = "version trial"
    return {"text": text, "about": about,
            "command": command("opentradingagents", "lessons", "--add", text, "--about", about,
                               "--strategy", t["strategy"])}


def end(strategy: str, symbol: str, outcome: str, confirmed: bool = False, cfg: Optional[Dict] = None,
        tags: Optional[Dict] = None, candles: Optional[List[dict]] = None) -> Dict:
    """End the trial on this market. ``drop`` changes nothing that runs. ``keep`` switches paper to
    the candidate through ``versions.switch`` (with the confirm it asks for); live is not touched.
    The record of the trial stays, with the numbers it ended with."""
    cfg = cfg if cfg is not None else state.load_config()
    symbol = (symbol or "").upper()
    if outcome not in ("keep", "drop"):
        raise ValueError("outcome must be keep or drop")
    t = open_for(strategy, symbol)
    if t is None:
        raise TrialRefused(f"No trial runs for {strategy} on {symbol}. See the ones on record with "
                           f"{command('opentradingagents', 'version-trial', 'status', strategy)}.", "no_trial")
    cmp = compare(t, cfg, candles)
    switched = None
    if outcome == "keep":
        v = (cmp.get("verdict") or {}).get("says", "")
        if not confirmed:
            raise TrialRefused(f"{CONFIRM_KEEP} The trial says: {v}", "confirm")
        if versions.row_for(strategy, symbol, "paper") is None:
            raise TrialRefused(f"{strategy} no longer runs on paper on {symbol}, so there is nothing to switch. Start "
                               f"it on paper again (it locks the files as they are), or end the trial with --drop.",
                               "not_on_paper")
        fpc, sc, err = versions.current(strategy)
        cfp = t["candidate"]["fingerprint"]
        if sc is None or fpc != cfp:
            now_words = f"they are {versions.short(fpc)} now" if sc is not None else f"they cannot be read ({err})"
            raise TrialRefused(f"Keep switches paper to the files, and the files are no longer the candidate the trial "
                               f"ran ({versions.short(cfp)}; {now_words}). Put the files back to the candidate, or end "
                               f"with --drop and start a new trial for the new edit.", "files_changed")
        switched = versions.switch(strategy, symbol, "paper", cfg=cfg, confirmed=True, tags=tags,
                                   ending_trial=t["id"])
    now = int(time.time())
    word = "kept" if outcome == "keep" else "dropped"
    lesson = _lesson(t, cmp, word + (" and switched paper to it" if outcome == "keep" else ""))
    final = {k: v for k, v in cmp.items() if k != "differing"}
    final["differing"] = {k: (cmp.get("differing") or {}).get(k, [])[-KEEP_TRADES:]
                          for k in ("current_only", "candidate_only")}
    final["status"] = word
    with versions.edit_lock():
        items = load()
        rec = next((x for x in items if x["id"] == t["id"]), None)
        if rec is None or rec["status"] != "running":
            raise TrialRefused(f"The trial of {strategy} on {symbol} was ended meanwhile.", "no_trial")
        rec.update(status=word, outcome=outcome, ended_at=now, ended_by=tags or {}, final=final, lesson=lesson,
                   **({"switch": {k: switched.get(k) for k in ("switched", "from", "to")}} if switched else {}))
        _save(items)
    state.journal(EVENT, event_kind=word, strategy=strategy, symbol=symbol, current=t["current"]["fingerprint"],
                  candidate=t["candidate"]["fingerprint"], verdict=(cmp.get("verdict") or {}).get("state"),
                  differing=(cmp.get("verdict") or {}).get("differing"), **(tags or {}))
    lives = [d for d in versions_live(strategy, symbol)]
    says = (f"Kept version {versions.short(t['candidate']['fingerprint'])}: paper runs it now and its paper record "
            f"starts again from now."
            + (f" Live at {', '.join(lives)} still runs {versions.short(t['current']['fingerprint'])}; move it with "
               f"{command('opentradingagents', 'version-switch', strategy, '--symbol', symbol)} --venue <VENUE> --confirm-switch once "
               f"paper is ready." if lives else "")
            if outcome == "keep" else
            f"Dropped version {versions.short(t['candidate']['fingerprint'])}. Nothing that runs changed.")
    says += f" The trial stays on record. {(cmp.get('verdict') or {}).get('says', '')} Lesson offered: {lesson['command']}"
    return {"ended": True, "outcome": outcome, "trial": t["id"], "comparison": final, "switch": switched,
            "lesson": lesson, "says": says}


def versions_live(strategy: str, symbol: str) -> List[str]:
    from . import deployments
    return [d.get("venue") for d in deployments.for_strategy(strategy, symbol) if d["mode"] == "live"]
