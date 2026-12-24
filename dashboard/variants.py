"""How many distinct variants of a strategy were tried before one passed.

Trying many parameter sets, code versions or markets and keeping the one that clears the
pass rules is multiple testing: the more you try, the more likely one passes by luck alone,
so a pass that was the best of many tries is weaker evidence than a pass on the first try.

This module reads the recorded run history (``state.read_runs``) and counts DISTINCT
variants. A variant is a combination of:

* the exact version of the strategy -- its ``fingerprint`` (see ``fingerprint.py``), which is
  the code of every ``.py`` file plus the settings that decide what the strategy does;
* the market: its ``symbols`` and ``timeframe``.

The version id is the single source of truth for "is this a new idea": an edited ``signal.py``
is a new version even under the same hand-typed ``version:``, and a re-run with other costs or
more bars (neither is in the fingerprint) is the same version. This is the SAME identity the
deflated Sharpe trial count uses (``cli._trial_inputs``), so the two never disagree about what
counts as a try. Runs recorded before fingerprints existed have no ``fingerprint``: they fall
back to ``strategy`` + ``version`` + ``params`` from the record, which is the best we can do
for old history.

Two runs with the same combination are the same variant and counted once, so re-running an
unchanged strategy does not inflate the count. Markets are kept apart: trying ten parameter
sets on BTC says nothing about a pass on ETH, so the per-market count is what the warning on a
passing run is built from. ``versions_tried`` counts the distinct versions of a strategy
ignoring the market, so a run can say "version N of this strategy".

This is report-only. Nothing here changes a verdict; it adds context next to one.
"""
import json
from typing import Callable, Dict, List, Optional

from . import fingerprint

#: Warn on a passing run once at least this many distinct variants were tried on its market.
#: Below it, a pass is an ordinary result; at or above it, the pass was the best of enough
#: tries that luck is a real competing explanation and the page says so.
WARN_AT = 5

#: Illustrative per-try false-pass rate, used only to word the Bonferroni-style note. It is
#: not a measured number and does not enter any verdict: it turns "best of N tries" into a
#: figure a non-statistician can read ("after N tries, luck alone clears it about X% of the
#: time if each try were a 1-in-20 coin flip").
PER_TRY_LUCK = 0.05


def _symbols(run: dict) -> List[str]:
    syms = run.get("symbols")
    if not syms:
        one = run.get("symbol")
        syms = [one] if one else []
    return sorted(str(s) for s in syms if s)


def _legacy_key(run: dict) -> str:
    """The fallback identity for a run with no fingerprint: strategy + hand-typed version +
    params, the params normalised exactly as ``fingerprint`` normalises them (so 5 and 5.0, and
    a different key order, read the same). It is the best an old row allows."""
    return "legacy:" + json.dumps(
        {
            "strategy": run.get("strategy"),
            "version": run.get("version"),
            "params": fingerprint._plain(run.get("params") or {}),
        },
        sort_keys=True,
        default=str,
    )


def version_resolver(runs: List[dict]) -> Callable[[dict], str]:
    """Return ``ident(run)`` giving each run its canonical version id over ``runs``.

    A fingerprinted run is its fingerprint. A run with no fingerprint (recorded before they
    existed) first tries to join a fingerprinted run of the SAME strategy that has the same
    hand-typed version and the same params; if one is found, the old row takes that
    fingerprint, so an unchanged re-run after the upgrade is not counted twice. If several
    fingerprints match one old row, it joins the first of them and adds nothing. Otherwise the
    old row keeps its own fallback id.

    This can miss a real edit made between the old run and the fingerprinted one: with no
    fingerprint on the old row, a code change that left the version and params untouched cannot
    be seen, so the two are treated as one version. A false merge costs a little honesty about
    the count; a false split would double count every pre-upgrade strategy, which is worse.
    """
    fp_for_legacy: Dict[str, str] = {}
    for r in runs:
        fp = r.get("fingerprint")
        if fp:
            fp_for_legacy.setdefault(_legacy_key(r), "fp:" + str(fp))

    def ident(run: dict) -> str:
        fp = run.get("fingerprint")
        if fp:
            return "fp:" + str(fp)
        lk = _legacy_key(run)
        return fp_for_legacy.get(lk, lk)

    return ident


def run_version(run: dict) -> str:
    """The exact-version id of a single run, with no cross-run folding: its fingerprint, or the
    fallback key. ``version_resolver`` is what folds an old row onto a matching fingerprint."""
    fp = run.get("fingerprint")
    return "fp:" + str(fp) if fp else _legacy_key(run)


def variant_key(run: dict, ident: Optional[Callable[[dict], str]] = None) -> str:
    """A stable identity for a variant: the exact version and the market it ran on. The same
    version on another market is a different variant, because picking the market that worked
    best is a choice made on the results, the same multiple testing as any other try.

    Pass ``ident`` (a ``version_resolver`` over the whole run set) so an old row folds onto a
    matching fingerprint; without it the run's own id is used, which does not fold."""
    vid = ident(run) if ident else run_version(run)
    return vid + "@" + market_key(run)


def market_key(run: dict) -> str:
    """The market a run was on: its symbols and timeframe, apart from params and version."""
    return json.dumps(
        {"symbols": _symbols(run), "timeframe": run.get("timeframe")},
        sort_keys=True,
        default=str,
    )


def market_label(run: dict) -> str:
    syms = ", ".join(_symbols(run)) or "?"
    tf = run.get("timeframe")
    return f"{syms} {tf}" if tf else syms


def _passed(run: dict) -> bool:
    return run.get("verdict") == "pass"


def with_trials(runs: List[dict]) -> List[dict]:
    """``runs`` and every side-by-side trial of the same strategies (``version_trial.tries``):
    starting a trial runs a version on a market, so it is a try like a backtest. It has the same
    identity (its fingerprint on its market), so a candidate already backtested there is not
    counted twice, and it carries no verdict, so it never counts as a pass."""
    names = {r.get("strategy") for r in runs}
    if not names:
        return list(runs)
    from . import version_trial
    try:
        extra = [t for t in version_trial.tries() if t["strategy"] in names]
    except Exception:  # noqa: BLE001 - an unreadable trial file must not hide the run history
        extra = []
    return list(runs) + extra


def summary(runs: List[dict]) -> Dict:
    """Per-strategy counts: distinct variants tried and how many passed, overall and per
    market. ``runs`` are the recorded runs for ONE strategy; its trials are added here."""
    n_runs = len(runs)
    runs = with_trials(runs)
    ident = version_resolver(runs)
    tried = set()
    passed = set()
    versions = set()
    markets: Dict[str, Dict] = {}
    for r in runs:
        vk = variant_key(r, ident)
        tried.add(vk)
        versions.add(ident(r))
        mk = market_key(r)
        m = markets.setdefault(mk, {"label": market_label(r), "tried": set(), "passed": set()})
        m["tried"].add(vk)
        if _passed(r):
            passed.add(vk)
            m["passed"].add(vk)
    by_market = [
        {"market": m["label"], "tried": len(m["tried"]), "passed": len(m["passed"])}
        for m in markets.values()
    ]
    return {
        "runs": n_runs,
        "variants_tried": len(tried),
        "variants_passed": len(passed),
        "versions_tried": len(versions),
        "by_market": by_market,
    }


def version_ordinal(runs: List[dict], run: dict) -> int:
    """Which version of this strategy ``run`` is: 1 for the first version ever seen, 2 for the
    next new one, and so on, in the order versions first appear in ``runs``. A re-run of a
    version keeps that version's number, so this answers "version N of this strategy"."""
    ident = version_resolver(runs)
    seen: Dict[str, int] = {}
    for r in runs:
        v = ident(r)
        if v not in seen:
            seen[v] = len(seen) + 1
    return seen.get(ident(run), len(seen) + 1)


def bonferroni_pct(n: int) -> Optional[float]:
    """The chance at least one of ``n`` tries passes by luck, if each try were an independent
    1-in-20 coin flip. ``None`` for a single try, where there is nothing to adjust for."""
    if n <= 1:
        return None
    return round((1 - (1 - PER_TRY_LUCK) ** n) * 100, 1)


def for_run(runs: List[dict], run: dict) -> Dict:
    """Variant context for one run among its strategy's ``runs``.

    Always returns the counts (so every run can show "N variants tried on this market").
    ``warn`` and ``warning`` are set only on a PASSING run that was the best of at least
    ``WARN_AT`` distinct variants on its market, because that is the case where a pass is
    weaker evidence; a failing run needs no such caution. The strategy's side-by-side trials
    count as tries (``with_trials``).
    """
    runs = with_trials(runs)
    ident = version_resolver(runs)
    mk = market_key(run)
    same = [r for r in runs if market_key(r) == mk]
    tried = {variant_key(r, ident) for r in same}
    passed = {variant_key(r, ident) for r in same if _passed(r)}
    whole = summary(runs)
    n = len(tried)
    out = {
        "market": market_label(run),
        "on_market_tried": n,
        "on_market_passed": len(passed),
        "variants_tried": whole["variants_tried"],
        "variants_passed": whole["variants_passed"],
        "versions_tried": whole["versions_tried"],
        "this_version": version_ordinal(runs, run),
        "warn": False,
        "warning": None,
        "note": None,
    }
    if _passed(run) and n >= WARN_AT:
        out["warn"] = True
        out["warning"] = (
            f"best of {n} variants tried on this market; a pass after many tries is "
            f"weaker evidence"
        )
        pct = bonferroni_pct(n)
        if pct is not None:
            out["note"] = (
                f"If each try were an independent 1-in-{int(round(1 / PER_TRY_LUCK))} chance "
                f"of passing by luck, then after {n} tries the chance at least one passes by "
                f"luck alone is about {pct}%. This is a rough illustration, not a measured "
                f"number, and it does not change the verdict."
            )
    return out
