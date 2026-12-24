"""Counting distinct strategy variants, so a pass after many tries reads as weaker evidence.

A variant is a distinct combination of params, code version, and market/timeframe. These
tests are offline: they build run histories with ``state.record_run`` and never touch a
venue or load candles.
"""
from dashboard import state, variants


def _run(strategy="s", *, params=None, version="1", symbols=("BTCUSDT",), timeframe="1h",
         verdict="fail"):
    return state.record_run(strategy, params=params or {}, version=version,
                            symbols=list(symbols), timeframe=timeframe, verdict=verdict)


# ----------------------------------------------------------------- counting

def test_distinct_variants_are_counted():
    _run(params={"len": 10})
    _run(params={"len": 20})
    _run(params={"len": 30}, verdict="pass")
    s = variants.summary(state.read_runs("s"))
    assert s["variants_tried"] == 3
    assert s["variants_passed"] == 1
    assert s["runs"] == 3


def test_a_different_version_is_a_different_variant():
    _run(params={"len": 10}, version="1")
    _run(params={"len": 10}, version="2")      # same params, new code
    assert variants.summary(state.read_runs("s"))["variants_tried"] == 2


def test_repeated_identical_runs_are_not_double_counted():
    """Re-running an unchanged strategy is not a new try. Six identical runs are one variant,
    so a pass among them is not flagged as the best of six."""
    for _ in range(6):
        _run(params={"len": 10}, verdict="pass")
    s = variants.summary(state.read_runs("s"))
    assert s["variants_tried"] == 1
    assert s["variants_passed"] == 1
    best = max(state.read_runs("s"), key=lambda r: r["n"])
    assert variants.for_run(state.read_runs("s"), best)["warn"] is False


# ----------------------------------------------------------------- the warning

def test_the_warning_appears_once_enough_variants_were_tried():
    """WARN_AT distinct variants on one market, the last passing: the pass is flagged as the
    best of many tries. This is the test that fails if the feature is removed."""
    runs = []
    for i in range(variants.WARN_AT - 1):
        runs.append(_run(params={"len": i}))            # failing variants
    winner = _run(params={"len": 99}, verdict="pass")   # the pass, a fresh variant
    ctx = variants.for_run(state.read_runs("s"), winner)
    assert ctx["on_market_tried"] == variants.WARN_AT
    assert ctx["warn"] is True
    assert ctx["warning"] == (f"best of {variants.WARN_AT} variants tried on this market; "
                              f"a pass after many tries is weaker evidence")
    assert ctx["note"] and "does not change the verdict" in ctx["note"]


def test_below_the_threshold_there_is_no_warning():
    for i in range(variants.WARN_AT - 2):
        _run(params={"len": i})
    winner = _run(params={"len": 99}, verdict="pass")
    ctx = variants.for_run(state.read_runs("s"), winner)
    assert ctx["on_market_tried"] == variants.WARN_AT - 1
    assert ctx["warn"] is False
    assert ctx["warning"] is None


def test_a_failing_run_is_never_warned_however_many_tries():
    """The caution is about a pass being weak evidence. A failure needs no such note."""
    for i in range(variants.WARN_AT + 3):
        _run(params={"len": i})                         # all fail
    last = max(state.read_runs("s"), key=lambda r: r["n"])
    assert variants.for_run(state.read_runs("s"), last)["warn"] is False


# ----------------------------------------------------------------- per market

def test_markets_are_kept_apart():
    """Trying many variants on BTC says nothing about a pass on ETH. The pass on ETH, its
    first variant there, is not flagged by the crowd of BTC tries."""
    for i in range(variants.WARN_AT + 2):
        _run(params={"len": i}, symbols=("BTCUSDT",))
    eth = _run(params={"len": 1}, symbols=("ETHUSDT",), verdict="pass")
    ctx = variants.for_run(state.read_runs("s"), eth)
    assert ctx["on_market_tried"] == 1
    assert ctx["warn"] is False
    # the overall count still sees every variant across both markets
    assert ctx["variants_tried"] == variants.WARN_AT + 3


def test_timeframe_is_part_of_the_market():
    _run(params={"len": 10}, timeframe="1h")
    _run(params={"len": 10}, timeframe="4h")      # same params, different timeframe
    assert variants.summary(state.read_runs("s"))["variants_tried"] == 2
    by = {m["market"]: m for m in variants.summary(state.read_runs("s"))["by_market"]}
    assert set(by) == {"BTCUSDT 1h", "BTCUSDT 4h"}


# ----------------------------------------------------------------- the fingerprint identity

def _fp_run(strategy="s", *, fp, symbols=("BTCUSDT",), timeframe="1h", verdict="fail"):
    return state.record_run(strategy, fingerprint=fp, symbols=list(symbols),
                            timeframe=timeframe, verdict=verdict)


def test_forty_settings_of_one_strategy_count_as_forty():
    """Forty distinct versions on one market are forty tries, not one. This is the whole point:
    heavy tuning of a single strategy used to count as a single try."""
    for i in range(40):
        _fp_run(fp=f"ver{i:02d}")
    s = variants.summary(state.read_runs("s"))
    assert s["variants_tried"] == 40
    assert s["versions_tried"] == 40


def test_an_edited_signal_under_the_same_version_counts():
    """A changed signal.py gives a new fingerprint even under an unchanged version: string, so
    it is a new version. The recorded version: label is not consulted."""
    _fp_run(fp="code-a")
    _fp_run(fp="code-b")       # same version: label, edited code -> different fingerprint
    assert variants.summary(state.read_runs("s"))["versions_tried"] == 2


def test_a_rerun_with_other_costs_is_not_a_new_version():
    """Costs and bar count are not in the fingerprint, so a re-run that changes only those keeps
    the same fingerprint and is the same try."""
    _fp_run(fp="same")
    _fp_run(fp="same", verdict="pass")      # a re-run with other costs: identical fingerprint
    s = variants.summary(state.read_runs("s"))
    assert s["variants_tried"] == 1 and s["versions_tried"] == 1


def test_another_market_is_a_new_variant_but_not_a_new_version():
    """Picking the market that worked best is a choice made on results, so the same version on
    a second market is a new variant (a new try). It is not a new version of the idea."""
    _fp_run(fp="one", symbols=("BTCUSDT",))
    _fp_run(fp="one", symbols=("ETHUSDT",))
    s = variants.summary(state.read_runs("s"))
    assert s["variants_tried"] == 2     # two tries: the two markets
    assert s["versions_tried"] == 1     # but one idea


def test_old_rows_without_a_fingerprint_fall_back_to_version_and_params():
    """A run recorded before fingerprints existed has none; it falls back to strategy + version
    + params, so old history is still counted, approximately but honestly."""
    state.record_run("s", params={"len": 10}, version="1", symbols=["BTCUSDT"], timeframe="1h")
    state.record_run("s", params={"len": 20}, version="1", symbols=["BTCUSDT"], timeframe="1h")
    state.record_run("s", params={"len": 10}, version="1", symbols=["BTCUSDT"], timeframe="1h")
    s = variants.summary(state.read_runs("s"))
    assert s["versions_tried"] == 2     # two distinct params; the repeat is not a third


def test_an_unchanged_rerun_after_the_fingerprint_upgrade_is_not_counted_twice():
    """An old run has no fingerprint; the same thing run again unchanged now has one. They must
    fold into one version, not count as two, and the new run must not read as "version 2"."""
    old = state.record_run("s", version="1", params={"lk": 10}, symbols=["BTCUSDT"],
                           timeframe="1h")                      # legacy, pre-upgrade
    state.record_run("s", fingerprint="deadbeef", version="1", params={"lk": 10},
                     symbols=["BTCUSDT"], timeframe="1h")       # same version + params, now with a fingerprint
    runs = state.read_runs("s")
    sm = variants.summary(runs)
    assert sm["versions_tried"] == 1 and sm["variants_tried"] == 1
    assert variants.version_ordinal(runs, runs[-1]) == 1
    assert variants.version_ordinal(runs, old) == 1


def test_an_old_run_with_other_params_still_counts():
    """The fold only joins an old row to a fingerprint with the SAME version and params. An old
    row with different params is a different version and is still counted."""
    state.record_run("s", version="1", params={"lk": 10}, symbols=["BTCUSDT"], timeframe="1h")
    state.record_run("s", version="1", params={"lk": 99}, symbols=["BTCUSDT"], timeframe="1h")
    state.record_run("s", fingerprint="cafef00d", version="1", params={"lk": 10},
                     symbols=["BTCUSDT"], timeframe="1h")       # folds onto the lk=10 old row
    assert variants.summary(state.read_runs("s"))["versions_tried"] == 2


def test_several_fingerprints_matching_one_old_row_join_the_first():
    """If two edited versions share an old row's version and params, the old row joins the first
    and adds nothing; the two fingerprints stay two versions."""
    state.record_run("s", version="1", params={"lk": 10}, symbols=["BTCUSDT"], timeframe="1h")
    state.record_run("s", fingerprint="1111", version="1", params={"lk": 10},
                     symbols=["BTCUSDT"], timeframe="1h")
    state.record_run("s", fingerprint="2222", version="1", params={"lk": 10},
                     symbols=["BTCUSDT"], timeframe="1h")
    assert variants.summary(state.read_runs("s"))["versions_tried"] == 2


def test_version_ordinal_is_first_seen_order():
    a = _fp_run(fp="first")
    b = _fp_run(fp="second")
    _fp_run(fp="first", verdict="pass")     # a re-run of the first version
    runs = state.read_runs("s")
    assert variants.version_ordinal(runs, a) == 1
    assert variants.version_ordinal(runs, b) == 2
    # the re-run of the first version is still version 1
    assert variants.version_ordinal(runs, runs[-1]) == 1


# ----------------------------------------------------------------- surfaced in the API

def test_the_runs_api_carries_the_variant_count(api):
    for i in range(variants.WARN_AT - 1):
        _run(params={"len": i})
    _run(params={"len": 99}, verdict="pass")
    status, out = api("/api/runs?strategy=s")
    assert status == 200
    passing = [r for r in out["runs"] if r["verdict"] == "pass"][0]
    assert passing["variants"]["warn"] is True
    assert passing["variants"]["on_market_tried"] == variants.WARN_AT
