"""The Sharpe is annualised with the bars the market really prints in a year, read from its
own bar times: about 252 a year for daily stocks, 365 days of bars for a 24/7 market."""
import math
import textwrap

import pytest

from conftest import make_candles
from dashboard import backtest, cli, fingerprint, pooled, state

DAY = 86_400_000
HOUR = 3_600_000
MONDAY = 1_609_718_400_000            # Monday 2021-01-04 00:00 UTC
OPEN_1330 = 13 * HOUR + 30 * 60_000


def weekday_stamps(weeks, at=OPEN_1330, holidays=(), gap_weeks=()):
    """Monday to Friday stamps, minus the given (week, weekday) holidays and whole weeks."""
    out = []
    for w in range(weeks):
        if w in gap_weeks:
            continue
        for d in range(5):
            if (w, d) not in holidays:
                out.append(MONDAY + (w * 7 + d) * DAY + at)
    return out


def session_stamps(days, bars_a_day=7, weekdays_only=True):
    """Hourly bars from 13:30 UTC, ``bars_a_day`` of them, on weekdays."""
    out = []
    for d in range(days):
        if weekdays_only and d % 7 >= 5:
            continue
        out += [MONDAY + d * DAY + OPEN_1330 + h * HOUR for h in range(bars_a_day)]
    return out


def with_stamps(stamps):
    """The test wave, re-stamped onto a market's own calendar."""
    c = make_candles(len(stamps), tf_ms=DAY)
    return [{**x, "ts": t} for x, t in zip(c, stamps)]


# ------------------------------------------------------------------ the rate itself

def test_a_24_7_market_is_unchanged_even_with_a_few_missing_bars():
    hourly = [MONDAY + i * HOUR for i in range(24 * 60)]
    assert backtest.bars_per_year(hourly, "1h") == 365 * 24
    holes = [t for i, t in enumerate(hourly) if i % 97]          # 15 bars missing
    assert backtest.bars_per_year(holes, "1h") == 365 * 24
    daily = [MONDAY + i * DAY for i in range(400)]
    assert backtest.bars_per_year(daily, "1d") == 365
    one_min = [MONDAY + i * 60_000 for i in range(300)]          # a short 24/7 window
    assert backtest.bars_per_year(one_min, "1m") == 365 * 1440


def test_daily_stocks_are_about_252_a_year():
    # ten weekday holidays a year, as on a US exchange
    hol = {(w, 2) for w in range(0, 104, 5)}
    bpy = backtest.bars_per_year(weekday_stamps(104, holidays=hol), "1d")
    assert 250 <= bpy <= 256
    # no holidays at all: five days a week, every week
    assert backtest.bars_per_year(weekday_stamps(104), "1d") == pytest.approx(5 * 365 / 7)


def test_a_gap_in_the_data_does_not_lower_it():
    full = backtest.bars_per_year(weekday_stamps(60), "1d")
    gappy = backtest.bars_per_year(weekday_stamps(60, gap_weeks={20, 21, 22}), "1d")
    assert gappy == pytest.approx(full, rel=0.02)


def test_a_short_daily_window_still_reads_as_weekdays():
    # 12 weeks, the least a 50-bar daily backtest needs
    assert backtest.bars_per_year(weekday_stamps(12), "1d") == pytest.approx(5 * 365 / 7)


def test_intraday_session_bars():
    # three weeks of 1h US-session bars: 7 a day, 5 days a week
    assert backtest.bars_per_year(session_stamps(21), "1h") == pytest.approx(35 * 365 / 7)
    # under a week of data: 7 a day on 252 days
    assert backtest.bars_per_year(session_stamps(3), "1h") == 7 * 252
    # under a week of a market open all day: unchanged
    allday = [MONDAY + i * HOUR for i in range(72)]
    assert backtest.bars_per_year(allday, "1h") == 365 * 24


def test_weekly_bars_and_tiny_inputs_keep_the_old_rate():
    weekly = [MONDAY + i * 7 * DAY for i in range(100)]
    assert backtest.bars_per_year(weekly, "1w") == 365 / 7
    assert backtest.bars_per_year([MONDAY], "1d") == 365


# ------------------------------------------------------------------ every Sharpe uses it

MOMENTUM = """
c = candles[-1]['close']
p = candles[-10]['close']
if c > p and position != 'long':
    return {'action': 'long', 'stop': c * 0.97, 'target': c * 1.05}
if c < p and position == 'long':
    return {'action': 'flat'}
return {'action': 'hold'}
"""


@pytest.fixture
def daily_strategy(tmp_path, monkeypatch):
    def make(name="daily-one", universe_fn=None, extra_front=""):
        folder = tmp_path / "strategies" / name
        folder.mkdir(parents=True)
        (folder / "strategy.md").write_text(
            f"---\nname: {name}\nmarkets: [AAA, BBB]\ntimeframe: 1d\nlookback: 30\n"
            f"params: {{}}\n{extra_front}---\n\nA throwaway strategy.\n")
        code = universe_fn or ("def generate(candles, params, position):"
                               + textwrap.indent(MOMENTUM, "    "))
        (folder / "signal.py").write_text(code + "\n")
        monkeypatch.setenv("OPENTRADINGAGENTS_PATH", str(tmp_path / "strategies"))
        from dashboard.spec import load_strategy
        return load_strategy(folder)
    return make


def _per_bar_sharpe(curve):
    rets = [(b - a) / a for a, b in zip(curve, curve[1:]) if a]
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
    return m / sd


def test_single_market_daily_stock_sharpe(daily_strategy):
    s = daily_strategy()
    stamps = weekday_stamps(104)
    res = backtest.run(s, with_stamps(stamps), keep_curve=True)
    bpy = backtest.bars_per_year(stamps, "1d")
    assert res["bars_per_year"] == round(bpy, 2)
    per_bar = _per_bar_sharpe([v for _, v in res["curve"]])
    assert res["all"]["sharpe"] == round(per_bar * math.sqrt(bpy), 3)
    assert res["all"]["sharpe"] != round(per_bar * math.sqrt(365), 3)


def test_holdout_uses_the_same_rate(daily_strategy):
    s = daily_strategy()
    stamps = weekday_stamps(104)
    candles = with_stamps(stamps)
    res = backtest.run(s, candles, holdout_fraction=0.3)
    cut = len(candles) - int(len(candles) * 0.3)
    tail = backtest.run(s, candles, oos_fraction=0.0, trade_from_ts=candles[cut]["ts"],
                        keep_curve=True)
    per_bar = _per_bar_sharpe([v for _, v in tail["curve"]])
    bpy = backtest.bars_per_year(stamps, "1d")
    assert res["holdout"]["sharpe"] == round(per_bar * math.sqrt(bpy), 3)


def test_pooled_daily_stocks_use_the_weekday_calendar(daily_strategy):
    s = daily_strategy()
    a = with_stamps(weekday_stamps(104))
    b = [{**x, "close": x["close"] * 0.7, "open": x["open"] * 0.7, "high": x["high"] * 0.7,
          "low": x["low"] * 0.7} for x in a]
    res = pooled.run_pooled(s, {"AAA": a, "BBB": b})
    assert res["bars_per_year"] == pytest.approx(5 * 365 / 7, abs=0.01)
    # a list that mixes in a market open every day is on a 7-day calendar
    c = [{**x, "ts": MONDAY + i * DAY} for i, x in enumerate(make_candles(len(a) * 7 // 5, tf_ms=DAY))]
    assert pooled.run_pooled(s, {"AAA": a, "CCC": c})["bars_per_year"] == 365


ROTATE = """
def generate_universe(candles, params, positions):
    best = max(candles, key=lambda s: candles[s][-1]['close'] / candles[s][0]['close'])
    return {best: 1.0}
"""


def test_universe_run_uses_the_weekday_calendar(daily_strategy):
    s = daily_strategy(name="rot", universe_fn=ROTATE,
                       extra_front="universe:\n  kind: basket\n  symbols: [AAA, BBB]\n")
    a = with_stamps(weekday_stamps(60))
    b = [{**x, "close": x["close"] * 1.01} for x in a]
    res = backtest.run_universe(s, {"AAA": a, "BBB": b})
    assert res["bars_per_year"] == pytest.approx(5 * 365 / 7, abs=0.01)


# ------------------------------------------------------------------ the deflated Sharpe

def test_trial_variance_reads_each_run_back_at_its_own_rate(daily_strategy):
    """A new run records the rate its Sharpe used; a run recorded before that was annualised
    with 365 days, so it is read back with 365 days. Both give the same per-bar Sharpe."""
    s = daily_strategy()

    class A:
        trials = None
        param = None
    fp = fingerprint.of(s)
    state.record_run(s.name, symbols=["AAA"], timeframe="1d", metrics={"sharpe": 1.0})
    state.record_run(s.name, symbols=["AAA"], timeframe="1d", metrics={"sharpe": 2.0})
    old = cli._trial_inputs(A, s, fp, ["AAA"])["trial_variance"]
    state.home().joinpath("runs.jsonl").unlink()
    state.record_run(s.name, symbols=["AAA"], timeframe="1d", bars_per_year=252.0,
                     metrics={"sharpe": 1.0 * math.sqrt(252 / 365)})
    state.record_run(s.name, symbols=["AAA"], timeframe="1d", bars_per_year=252.0,
                     metrics={"sharpe": 2.0 * math.sqrt(252 / 365)})
    assert cli._trial_inputs(A, s, fp, ["AAA"])["trial_variance"] == pytest.approx(old)


def test_the_cli_records_the_rate(daily_strategy, monkeypatch, capsys):
    from dashboard import data
    s = daily_strategy()
    monkeypatch.setattr(data, "load", lambda *a, **k: with_stamps(weekday_stamps(60)))
    cli.main(["backtest", s.name, "--symbol", "AAA"])
    assert state.read_runs(s.name)[-1]["bars_per_year"] == pytest.approx(5 * 365 / 7, abs=0.01)
