"""Counting every try for the deflated Sharpe: the two honest ends, the fingerprint identity,
held-back looks, and the --trials override.

These drive the real CLI (``cli.main``) on a throwaway strategy over a bundled CSV, so what is
checked is what a run actually records and prints. The strategy is made up (sample-trend on a
demo-exchange feed), the numbers are hand-reasoned in each test.
"""
import json

import pytest

from dashboard import cli, data, deflated, state
from dashboard.spec import load_strategy
from conftest import make_candles


@pytest.fixture
def trend(tmp_path, monkeypatch):
    """A momentum strategy with one numeric parameter, so an override makes a new version."""
    def make(name="sample-trend", markets=("DEMO",)):
        folder = tmp_path / "strategies" / name
        folder.mkdir(parents=True)
        (folder / "strategy.md").write_text(
            f"---\nname: {name}\nmarkets: [{', '.join(markets)}]\ntimeframe: 1h\n"
            f"lookback: 40\nparams: {{lk: 10}}\n"
            f"risk:\n  risk_per_trade_pct: 1.0\n  max_leverage: 1.0\n  allow_short: true\n"
            f"---\n\nA made-up trend strategy for the tests.\n")
        (folder / "signal.py").write_text(
            "def generate(candles, params, position):\n"
            "    lk = int(params['lk'])\n"
            "    if len(candles) <= lk:\n"
            "        return {'action': 'hold'}\n"
            "    c = candles[-1]['close']; p = candles[-1 - lk]['close']\n"
            "    if c > p and position != 'long':\n"
            "        return {'action': 'long', 'stop': c * 0.97, 'target': c * 1.05}\n"
            "    if c < p and position == 'long':\n"
            "        return {'action': 'flat'}\n"
            "    return {'action': 'hold'}\n")
        monkeypatch.setenv("OPENTRADINGAGENTS_PATH", str(tmp_path / "strategies"))
        return load_strategy(folder)
    return make


@pytest.fixture
def src(tmp_path):
    def make(sym="d", n=400):
        p = tmp_path / f"{sym}.csv"
        data.write_csv(p, make_candles(n))
        return f"csv:{p}"
    return make


def _bt(capsys, *argv):
    cli.main(["backtest", *argv])
    return json.loads(capsys.readouterr().out)


def _counts(res):
    d = res["deflated"]
    return d["trials_strict"], d["trials_lenient"]


# ----------------------------------------------------------------- the two counts

def test_first_run_is_one_try_and_stores_a_fingerprint(trend, src, capsys):
    s = trend()
    res = _bt(capsys, s.name, "--symbol", "DEMO", "--data", src("d"))
    assert _counts(res) == (1, 1)
    assert res["fingerprint"] and len(res["fingerprint"]) == 16
    # the saved run keeps the fingerprint and the two-count block
    run = state.read_runs(s.name)[-1]
    assert run["fingerprint"] == res["fingerprint"]
    assert run["deflated"]["trials_strict"] == 1


def test_tuning_one_strategy_grows_the_strict_count_not_the_lenient(trend, src, capsys):
    """Four distinct settings of one strategy: the strict count rises to 4, the lenient count
    stays at 1 (it is still one strategy)."""
    s = trend()
    source = src("d")
    for lk in (11, 12, 13):                       # three recorded, distinct versions
        _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--param", f"lk={lk}")
    res = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--param", "lk=14")
    assert _counts(res) == (4, 1)


def test_override_equal_to_the_default_is_not_a_new_version(trend, src, capsys):
    """--param lk=10 is the strategy's own default, so it is the same fingerprint as no
    override: the second run is the same try, not a new one."""
    s = trend()
    source = src("d")
    _bt(capsys, s.name, "--symbol", "DEMO", "--data", source)              # default lk=10
    res = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--param", "lk=10")
    assert _counts(res) == (1, 1)


def test_a_rerun_with_other_costs_is_not_a_new_try(trend, src, capsys):
    s = trend()
    source = src("d")
    _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--fee-bps", "1")
    res = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--fee-bps", "9")
    assert _counts(res) == (1, 1)                 # costs are not in the fingerprint


def test_another_market_is_a_new_try(trend, src, capsys):
    s = trend()
    _bt(capsys, s.name, "--symbol", "DEMO", "--data", src("d"))
    res = _bt(capsys, s.name, "--symbol", "DEMO2", "--data", src("d2"))
    assert _counts(res) == (2, 1)                 # same version, two markets: two tries


def test_nearby_neighbours_do_not_inflate_the_count(trend, src, capsys):
    """--nearby runs many neighbour backtests for its report but records none of them, so the
    next run's trial count sees only the one recorded run."""
    s = trend()
    source = src("d")
    _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--nearby")
    assert len(state.read_runs(s.name)) == 1      # the neighbours were not recorded
    res = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source)
    assert _counts(res) == (1, 1)


def test_trials_overrides_both_ends(trend, src, capsys):
    s = trend()
    source = src("d")
    for lk in (11, 12):
        _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--param", f"lk={lk}")
    res = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--trials", "7")
    assert _counts(res) == (7, 7)
    assert "set by hand" in res["deflated"]["says"]


# ----------------------------------------------------------------- pooled runs

def test_pooled_counts_a_list_of_markets_consistently(trend, tmp_path, capsys):
    """A pooled run's market is its whole list of symbols, so a second pooled run on a
    different list is a new try, the same way two single markets are."""
    s = trend()
    for sym in ("AAA", "BBB", "CCC"):
        data.write_csv(tmp_path / f"{sym}.csv", make_candles(400))
    pooled_src = f"csv:{tmp_path}/{{symbol}}.csv"
    a = _bt(capsys, s.name, "--symbols", "AAA,BBB", "--data", pooled_src)
    assert a["deflated"]["trials_strict"] == 1
    b = _bt(capsys, s.name, "--symbols", "AAA,BBB,CCC", "--data", pooled_src)
    assert b["deflated"]["trials_strict"] == 2     # a different list is a different try


# ----------------------------------------------------------------- held-back looks

def test_holdout_is_recorded_and_counts_versions_that_looked(trend, src, capsys):
    s = trend()
    source = src("d")
    a = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--holdout", "20")
    assert a["holdout"]["seen_by_versions"] == 1
    assert a["holdout"]["seen_says"] == "First look at this held-back window."
    # a second look by the SAME version is not a new look
    b = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--holdout", "20")
    assert b["holdout"]["seen_by_versions"] == 1
    # an edited version looking at the overlapping window is a second version to have looked
    c = _bt(capsys, s.name, "--symbol", "DEMO", "--data", source, "--param", "lk=11",
            "--holdout", "20")
    assert c["holdout"]["seen_by_versions"] == 2
    assert c["holdout"]["seen_says"] == ("2 versions have looked at this held-back window, so "
                                         "it is no longer unseen.")
    # the recorded run carries the held-back window and its dates
    run = state.read_runs(s.name)[-1]
    assert run["holdout"]["pct"] == 20 and run["holdout"]["from_ts"] is not None


# ----------------------------------------------------------------- the plain sentence

def test_two_ended_sentence_names_both_and_flags_a_wide_gap():
    wide = deflated.two_ended_sentence(0.30, 0.70, 40, 1)
    assert "40 tries (each version on each market)" in wide and "1 strategy" in wide
    assert "30%" in wide and "70%" in wide
    assert "far apart" in wide
    close = deflated.two_ended_sentence(0.62, 0.63, 18, 3)
    assert "3 strategies" in close and "far apart" not in close
    one = deflated.two_ended_sentence(0.5, 0.5, 1, 1)
    assert "1 idea tried" in one
    # a large strict count far above the lenient one still reads plainly, not as a scare
    big = deflated.two_ended_sentence(0.51, 0.69, 300, 70)
    assert "300 tries (each version on each market) across 70 strategies" in big
    assert "about 51%" in big and "about 69%" in big and "far apart" in big
