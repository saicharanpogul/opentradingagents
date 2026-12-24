"""Pooled backtest: one single-market rule over a list of markets, judged on the pooled result.

Nothing here touches the network: candles are made in the test, CSVs are written to the
test's own folder, and a provider's HTTP call is replaced where pacing is checked."""
import io
import json
import textwrap

import pytest

from conftest import make_candles
from dashboard import backtest, cli, data, deployments, fingerprint, pooled, ratelimit, reqbudget, state
from dashboard import universes, variants

DAY = 86_400_000
BASE = 1_599_955_200_000          # a UTC midnight in 2020: real-looking stamps, never "seconds"
OPEN_1330 = 13 * 3_600_000 + 30 * 60_000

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
def make_strategy(tmp_path, monkeypatch):
    """A throwaway single-market (or universe) strategy with a chosen timeframe."""
    def make(name="pool-me", timeframe="1d", markets=("AAA", "BBB"), body=MOMENTUM,
             extra_front="", universe_fn=None):
        folder = tmp_path / "strategies" / name
        folder.mkdir(parents=True)
        (folder / "strategy.md").write_text(
            f"---\nname: {name}\nmarkets: [{', '.join(markets)}]\ntimeframe: {timeframe}\n"
            f"lookback: 30\nparams: {{}}\n{extra_front}---\n\nA throwaway strategy.\n")
        code = "def generate(candles, params, position):" + textwrap.indent(textwrap.dedent(body), "    ")
        if universe_fn:
            code = universe_fn
        (folder / "signal.py").write_text(code + "\n")
        monkeypatch.setenv("OPENTRADINGAGENTS_PATH", str(tmp_path / "strategies"))
        from dashboard.spec import load_strategy
        return load_strategy(folder)
    return make


def daily(n=200, start=100.0, offset_days=0, stamp_ms=0, wave=True):
    """Daily candles starting ``offset_days`` after day 0, stamped at ``stamp_ms`` past
    midnight UTC."""
    out = make_candles(n, start=start, tf_ms=DAY, wave=wave)
    for c in out:
        c["ts"] += BASE + offset_days * DAY + stamp_ms
    return out


def shifted(candles, phase):
    """A different-looking market on the same days: the same wave, started later in its cycle."""
    src = make_candles(len(candles) + phase, tf_ms=DAY)[phase:]
    return [{**c, "ts": candles[i]["ts"]} for i, c in enumerate(src)]


# ------------------------------------------------------------------ run() stays as it was

def test_run_default_is_unchanged_and_keep_curve_only_adds_the_curve(make_strategy):
    s = make_strategy(timeframe="1h")
    c = make_candles(300)
    plain = backtest.run(s, c, fee_bps=3.5)
    kept = backtest.run(s, c, fee_bps=3.5, keep_curve=True)
    assert "curve" not in plain
    curve = kept.pop("curve")
    assert kept == plain
    assert len(curve) == plain["bars"]
    assert curve[0][0] == c[0]["ts"] and curve[-1][0] == c[-1]["ts"]
    assert round(curve[-1][1], 2) == plain["all"]["final_equity"]


# ------------------------------------------------------------------ the engine

def test_pooled_on_one_market_matches_run(make_strategy):
    s = make_strategy(timeframe="1h")
    c = make_candles(300)
    one = backtest.run(s, c, fee_bps=3.5, wf_blocks=0)
    p = pooled.run_pooled(s, {"AAA": c}, fee_bps=3.5, wf_blocks=0)
    assert p["all"] == one["all"]
    assert p["out_of_sample"]["trades"] == one["out_of_sample"]["trades"]
    assert p["out_of_sample"]["return_pct"] == one["out_of_sample"]["return_pct"]
    assert p["equity_curve"] == one["equity_curve"]
    assert [t["symbol"] for t in p["trades"]] == ["AAA"] * len(one["trades"])


def test_two_identical_markets_give_the_same_return_and_twice_the_trades(make_strategy):
    s = make_strategy()
    c = daily(200)
    one = pooled.run_pooled(s, {"AAA": c})
    two = pooled.run_pooled(s, {"AAA": c, "BBB": [dict(x) for x in c]})
    assert two["all"]["trades"] == 2 * one["all"]["trades"] > 0
    assert two["all"]["return_pct"] == pytest.approx(one["all"]["return_pct"], abs=0.02)
    assert two["pooled"]["capital_per_market"] == 5000.0
    assert two["breadth"]["markets"] == 2


def test_a_market_listed_later_or_ending_earlier_is_held_as_cash(make_strategy):
    s = make_strategy()
    a = daily(200)
    b = daily(80, start=50.0, offset_days=60)        # lists on day 60, last bar on day 139
    res = pooled.run_pooled(s, {"AAA": a, "BBB": b})
    share = 5000.0
    a_curve = dict(backtest.run(s, a, starting_equity=share, wf_blocks=0, keep_curve=True)["curve"])
    b_run = backtest.run(s, b, starting_equity=share, wf_blocks=0, keep_curve=True)
    b_last = b_run["curve"][-1][1]
    pts = dict(res["equity_curve"])
    assert res["bars"] == 200                         # the union calendar
    for day in (0, 30, 59):                           # before BBB lists: its share waits as cash
        t = BASE + day * DAY
        assert pts[t] == pytest.approx(a_curve[t] + share, abs=0.02)
    for day in (140, 170, 199):                       # after its last bar: held at its final value
        t = BASE + day * DAY
        assert pts[t] == pytest.approx(a_curve[t] + b_last, abs=0.02)
    assert res["per_symbol"][1]["from_ts"] == BASE + 60 * DAY


def test_daily_bars_stamped_at_the_session_open_and_at_midnight_line_up(make_strategy):
    s = make_strategy()
    c = daily(200)
    late = daily(200, stamp_ms=OPEN_1330)            # the same days, stamped at 13:30 UTC
    same = pooled.run_pooled(s, {"AAA": c, "BBB": [dict(x) for x in c]})
    mixed = pooled.run_pooled(s, {"AAA": c, "BBB": late})
    assert mixed["bars"] == 200                       # not 400: one bar per date
    assert mixed["all"]["return_pct"] == same["all"]["return_pct"]
    assert mixed["all"]["sharpe"] == same["all"]["sharpe"]
    assert mixed["equity_curve"] == same["equity_curve"]


def test_hourly_bars_are_not_bucketed(make_strategy):
    s = make_strategy(timeframe="1h")
    a = make_candles(120)
    b = [{**x, "ts": x["ts"] + 1_800_000} for x in make_candles(120)]   # half past
    res = pooled.run_pooled(s, {"AAA": a, "BBB": b}, wf_blocks=0)
    assert res["bars"] == 240


def test_one_out_of_sample_split_on_the_union_calendar_with_a_gap(make_strategy):
    s = make_strategy()
    a = daily(200)
    b = daily(150, offset_days=50, start=80.0)
    res = pooled.run_pooled(s, {"AAA": a, "BBB": b}, oos_fraction=0.3, oos_gap_bars=5)
    stamps = [BASE + i * DAY for i in range(200)]
    split = int(200 * 0.7)
    oos = res["out_of_sample"]
    assert oos["split_ts"] == stamps[split]
    assert oos["gap_bars"] == 5
    assert oos["from_ts"] == stamps[split + 5]
    want = [t for t in res["trades"] if t["entry_ts"] >= oos["from_ts"]]
    assert oos["trades"] == len(want)
    assert oos["net_pnl"] == round(sum(t["pnl"] for t in want), 2)
    assert "max_drawdown_pct" in oos
    # each market's own out-of-sample figure is measured from the same common date
    for row in res["per_symbol"]:
        mine = sum(t["pnl"] for t in want if t["symbol"] == row["symbol"])
        assert row["oos_return_pct"] == round(mine / 5000.0 * 100, 2)
    assert res["walk_forward"]["blocks"] >= 1


def test_the_verdict_counts_pooled_trades(make_strategy):
    s = make_strategy()
    mk = {f"M{i}": shifted(daily(200), i * 7) for i in range(4)}
    res = pooled.run_pooled(s, mk)
    per = [r["trades"] for r in res["per_symbol"]]
    need = max(per) + 1
    assert sum(per) == res["all"]["trades"] >= need
    rules = {**state.DEFAULT_CONFIG["rules"], "trades_min": need}
    assert "trades_min" not in backtest.verdict(res["all"], rules)["missed"]
    one = backtest.run(s, mk["M0"])
    assert "trades_min" in backtest.verdict(one["all"], rules)["missed"]


def test_breadth_and_concentration_say_it_plainly(make_strategy):
    rows = [{"symbol": "AAA", "net_pnl": 900.0}, {"symbol": "BBB", "net_pnl": 100.0},
            {"symbol": "CCC", "net_pnl": -50.0}]
    c = pooled._concentration(rows, 10_000.0)
    assert c["top_symbol"] == "AAA" and c["top_share_of_profit"] == 0.9
    assert c["without_top_return_pct"] == 0.5
    assert c["says"] == ("AAA made 90% of the profit across the markets that made money; "
                         "without it the pooled return is 0.5%.")
    even = pooled._concentration([{"symbol": "A", "net_pnl": 50.0}, {"symbol": "B", "net_pnl": 50.0}],
                                 10_000.0)
    assert even["says"] is None

    s = make_strategy()
    res = pooled.run_pooled(s, {"AAA": daily(200), "BBB": daily(200, wave=False)})
    pos = sum(1 for r in res["per_symbol"] if r["net_pnl"] > 0)
    assert res["breadth"] == {"positive": pos, "markets": 2, "says": f"{pos} of 2 markets made money."}
    assert res["breadth"]["says"] in res["says"]
    assert res["n_eff"]["says"] in res["says"]
    assert 1.0 <= res["n_eff"]["n_eff"] <= 2.0
    assert all("\u2014" not in x for x in res["says"])


def test_concurrency_counts_open_positions_against_the_limit():
    stamps = [i * DAY for i in range(10)]
    trades = [{"entry_ts": 1 * DAY, "exit_ts": 5 * DAY}, {"entry_ts": 2 * DAY, "exit_ts": 4 * DAY},
              {"entry_ts": 3 * DAY, "exit_ts": 3 * DAY}]
    c = pooled._concurrency(trades, stamps, lambda t: t, limit=2)
    assert c["max_open"] == 3 and c["bars_above_limit"] == 1
    assert "more than your limit of 2" in c["says"]


def test_the_baseline_is_an_equal_weight_buy_and_hold(make_strategy):
    s = make_strategy()
    up = daily(200, wave=False)                       # rises steadily
    res = pooled.run_pooled(s, {"AAA": up, "BBB": [dict(x) for x in up]})
    alone = backtest.run(s, up)["buy_and_hold"]
    assert res["buy_and_hold"]["sizing"] == "equal_weight"
    assert res["buy_and_hold"]["return_pct"] == pytest.approx(alone["return_pct"], abs=0.02)


def test_a_universe_strategy_is_refused(make_strategy):
    s = make_strategy(extra_front="universe:\n  kind: basket\n  symbols: [AAA, BBB]\n",
                      universe_fn="def generate_universe(candles, params, positions):\n    return {}")
    with pytest.raises(ValueError, match="run_universe"):
        pooled.run_pooled(s, {"AAA": daily(100), "BBB": daily(100)})


# ------------------------------------------------------------------ fetching

def _write_csvs(folder, markets):
    folder.mkdir(parents=True, exist_ok=True)
    for sym, candles in markets.items():
        data.write_csv(folder / f"{sym}.csv", candles)
    return f"csv:{folder}/{{symbol}}.csv"


def test_load_many_skips_and_lists_bad_markets(tmp_path):
    src = _write_csvs(tmp_path / "csv", {"AAA": daily(100), "BBB": daily(100), "SHORT": daily(20)})
    got, skipped = data.load_many(src, ["AAA", "NOPE", "BBB", "SHORT"], "1d", 500)
    assert list(got) == ["AAA", "BBB"]                # in the order asked
    assert [x["symbol"] for x in skipped] == ["NOPE", "SHORT"]
    assert "need at least 50" in skipped[1]["error"]


def test_load_many_needs_two_usable_markets(tmp_path):
    src = _write_csvs(tmp_path / "csv", {"AAA": daily(100)})
    with pytest.raises(ValueError, match="at least two"):
        data.load_many(src, ["AAA", "NOPE"], "1d", 500)


def test_a_rate_limit_stops_the_run_at_once(monkeypatch):
    calls = []

    def fake_load(source, symbol, tf, bars):
        calls.append(symbol)
        if symbol == "BBB":
            ratelimit.record("yahoo", 600)
            raise ValueError("Yahoo has rate-limited us")
        return daily(100)

    monkeypatch.setattr(data, "load", fake_load)
    with pytest.raises(ValueError, match="rate-limited us until .* stopped after 2 of 4"):
        data.load_many("yahoo", ["AAA", "BBB", "CCC", "DDD"], "1d", 100)
    assert calls == ["AAA", "BBB"]
    calls.clear()
    with pytest.raises(ValueError, match="stopped after 0 of 2"):
        data.load_many("yahoo", ["AAA", "CCC"], "1d", 100)
    assert calls == []


def test_yahoo_fetches_are_paced_by_its_bucket(monkeypatch):
    """A burst of two, then one call every two seconds. A fake clock proves it without
    waiting, and no request leaves the machine."""
    from dashboard.providers import yahoo
    now = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    monkeypatch.setattr(yahoo, "_bucket", reqbudget.TokenBucket(
        yahoo.RATE_PER_SEC, yahoo.RATE_BURST, clock=lambda: now[0], sleep=sleep))
    import time as _t
    base = int(_t.time()) // 86_400 * 86_400 - 100 * 86_400
    stamps = [base + i * 86_400 for i in range(80)]
    body = json.dumps({"chart": {"result": [{"timestamp": stamps, "indicators": {"quote": [{
        "open": [100.0] * 80, "high": [101.0] * 80, "low": [99.0] * 80, "close": [100.5] * 80,
        "volume": [1] * 80}]}}]}}).encode()
    monkeypatch.setattr(yahoo.urllib.request, "urlopen",
                        lambda req, timeout=None: io.BytesIO(body))
    got, skipped = data.load_many("yahoo", ["SPY", "QQQ", "IWM", "TLT"], "1d", 60)
    assert list(got) == ["SPY", "QQQ", "IWM", "TLT"] and skipped == []
    assert sum(slept) == pytest.approx(4.0)           # two free, then 2 s for each of two


def test_binance_fetches_take_a_token(monkeypatch):
    taken = []

    class Counter:
        def acquire(self, n=1.0):
            taken.append(n)

    monkeypatch.setattr(data, "_binance_bucket", Counter())
    monkeypatch.setattr(data.urllib.request, "urlopen", lambda req, timeout=None: io.BytesIO(b"[]"))
    data.fetch_binance("BTCUSDT", "1d", 10)
    assert taken == [1.0]


def test_csv_without_a_placeholder_is_unchanged(tmp_path):
    p = tmp_path / "one.csv"
    data.write_csv(p, daily(60))
    assert len(data.load(f"csv:{p}", "ANY", "1d", 500)) == 60


# ------------------------------------------------------------------ named lists

def test_the_built_in_lists_are_valid_and_honest():
    assert {"us-sector-etfs", "us-asset-class-etfs", "commodities", "crypto-majors"} <= set(universes.names())
    for n in universes.names():
        u = universes.get(n)
        assert u["origin"] == "built-in"
        assert 2 <= len(u["symbols"]) <= universes.MAX_SYMBOLS
        assert "survivorship" in u["note"]
        assert u["source_hint"] in data.BUILTIN
    assert len(universes.get("us-sector-etfs")["symbols"]) == 11
    from dashboard.providers import yahoo
    for sym in universes.get("commodities")["symbols"]:
        assert "=F" in yahoo.yahoo_symbol(sym)          # every alias the provider knows


def test_a_user_list_overrides_a_built_in_one():
    d = state.home() / "universes"
    d.mkdir()
    (d / "us-sector-etfs.json").write_text(json.dumps({"name": "us-sector-etfs", "symbols": ["xlk", "XLE"]}))
    u = universes.get("us-sector-etfs")
    assert u["symbols"] == ["XLK", "XLE"] and u["origin"] == "user"


def test_unknown_and_broken_lists_say_why():
    with pytest.raises(ValueError, match="no list named 'nope'"):
        universes.get("nope")
    d = state.home() / "universes"
    d.mkdir()
    (d / "mine.json").write_text("{not json")
    with pytest.raises(ValueError, match="not valid JSON"):
        universes.get("mine")
    assert any(r["name"] == "mine" and "error" in r for r in universes.summary())
    assert universes.validate({"name": "x", "symbols": [f"S{i}" for i in range(61)]})
    assert universes.validate({"name": "x", "symbols": ["A"]})
    assert universes.validate({"name": "x", "symbols": ["A", "B"], "prices": [1]})
    assert universes.validate({"name": "x", "symbols": ["A", "B"]}) == []


def test_list_universes(capsys):
    cli.main(["list", "--universes"])
    out = json.loads(capsys.readouterr().out)
    assert {r["name"] for r in out["universes"]} >= {"us-sector-etfs", "crypto-majors"}


# ------------------------------------------------------------------ the command line

def _cli(capsys, *argv):
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out)


def test_cli_pooled_run_is_recorded_once_and_keys_variants_on_the_list(make_strategy, tmp_path, capsys):
    s = make_strategy()
    src = _write_csvs(tmp_path / "csv", {"AAA": daily(200), "BBB": shifted(daily(200), 9),
                                         "CCC": daily(150, offset_days=50)})
    res = _cli(capsys, "backtest", s.name, "--symbols", "AAA,BBB", "--data", src, "--fee-bps", "3.5")
    runs = state.read_runs(s.name)
    assert len(runs) == 1                             # one run, no per-market sub-runs
    r = runs[0]
    assert r["symbols"] == ["AAA", "BBB"]
    assert [x["symbol"] for x in r["pooled"]["per_symbol"]] == ["AAA", "BBB"]
    assert r["pooled"]["sizing"] == "equal_capital" and r["pooled"]["skipped"] == []
    assert res["pooled"]["symbols"] == ["AAA", "BBB"] and res["trials"] == 1
    assert res["variants"]["market"] == "AAA, BBB 1d"
    assert "trades" not in res and "equity_curve" not in res

    res2 = _cli(capsys, "backtest", s.name, "--symbols", "AAA,CCC", "--data", src)
    assert res2["trials"] == 2                        # a second list is a second try
    assert res2["variants"]["on_market_tried"] == 1
    assert len(variants.summary(state.read_runs(s.name))["by_market"]) == 2
    res3 = _cli(capsys, "backtest", s.name, "--symbols", "BBB,AAA", "--data", src)
    assert res3["trials"] == 2                        # the same list in another order is not
    assert _cli(capsys, "backtest", s.name, "--symbols", "AAA,BBB", "--data", src,
                "--trials", "7")["trials"] == 7


def test_cli_all_markets_and_a_named_list(make_strategy, tmp_path, capsys):
    s = make_strategy(markets=("AAA", "BBB"))
    src = _write_csvs(tmp_path / "csv", {"AAA": daily(120), "BBB": daily(120, start=70.0)})
    res = _cli(capsys, "backtest", s.name, "--all-markets", "--data", src, "--no-record")
    assert res["symbols"] == ["AAA", "BBB"] and state.read_runs(s.name) == []
    d = state.home() / "universes"
    d.mkdir()
    (d / "two.json").write_text(json.dumps({"name": "two", "symbols": ["AAA", "BBB", "ZZZ"],
                                            "source_hint": "yahoo", "note": "today's members"}))
    res = _cli(capsys, "backtest", s.name, "--universe", "two", "--data", src)
    assert res["pooled"]["universe"] == "two"
    assert [x["symbol"] for x in res["pooled"]["skipped"]] == ["ZZZ"]
    assert f"The two list is meant for yahoo data; this run used {src}." in res["warnings"]
    assert res["costs"]["assumed"] is True and res["costs"]["says"] in res["warnings"]
    assert any("survivorship" in x for x in res["says"])
    assert state.read_runs(s.name)[-1]["pooled"]["universe"] == "two"


@pytest.mark.parametrize("extra,msg", [
    (["--holdout", "20"], "--holdout is not yet for pooled runs"),
    (["--random-entry"], "--random-entry is not yet for pooled runs"),
    (["--symbol", "AAA"], "Pick one"),
    (["--all-markets"], "Pick one of"),
])
def test_cli_refuses_what_a_pooled_run_cannot_do_yet(make_strategy, capsys, extra, msg):
    s = make_strategy()
    with pytest.raises(SystemExit, match=msg):
        cli.main(["backtest", s.name, "--symbols", "AAA,BBB", "--data", "csv:x/{symbol}.csv", *extra])


def test_cli_pooled_csv_needs_a_placeholder(make_strategy):
    s = make_strategy()
    with pytest.raises(SystemExit, match="put \\{symbol\\} in the path"):
        cli.main(["backtest", s.name, "--symbols", "AAA,BBB", "--data", "csv:one.csv"])


def test_cli_without_a_list_runs_the_single_market_path(make_strategy, monkeypatch, capsys):
    """Without a list the single-market run is the one it always was."""
    s = make_strategy()
    monkeypatch.setattr(data, "load", lambda *a, **k: daily(200))
    res = _cli(capsys, "backtest", s.name, "--symbol", "AAA")
    assert res["symbol"] == "AAA" and "pooled" not in res
    assert "pooled" not in state.read_runs(s.name)[-1]


ROTATE = """
def generate_universe(candles, params, positions):
    best = max(candles, key=lambda s: candles[s][-1]['close'] / candles[s][0]['close'])
    return {best: 1.0}
"""


def test_cli_universe_strategy_keeps_its_symbols_path(make_strategy, monkeypatch, capsys):
    s = make_strategy(extra_front="universe:\n  kind: basket\n  symbols: [AAA, BBB]\n",
                      universe_fn=ROTATE)
    monkeypatch.setattr(data, "load", lambda src, sym, tf, bars: daily(120, start=100.0 + len(sym)))
    res = _cli(capsys, "backtest", s.name, "--symbols", "AAA,BBB,CCC")
    assert res["symbols"] == ["AAA", "BBB", "CCC"] and "universe" in res
    assert "pooled" not in res and "pooled" not in state.read_runs(s.name)[-1]
    with pytest.raises(SystemExit, match="ranks markets against each other"):
        cli.main(["backtest", s.name, "--universe", "us-sector-etfs"])


def test_pooled_and_single_sharpes_do_not_mix_in_the_trial_variance(make_strategy):
    s = make_strategy()
    fp = fingerprint.of(s)
    for sh in (1.0, 2.0, 3.0):
        state.record_run(s.name, fingerprint=fp, symbols=["AAA"], timeframe="1d",
                         metrics={"sharpe": sh})
    for sh in (5.0, 9.0):
        state.record_run(s.name, fingerprint=fp, symbols=["AAA", "BBB"], timeframe="1d",
                         metrics={"sharpe": sh}, pooled={"sizing": "equal_capital"})

    class A:
        trials = None
        param = None
    single = cli._trial_inputs(A, s, fp, ["AAA"])
    pool = cli._trial_inputs(A, s, fp, ["AAA", "BBB"], pooled_symbols=["AAA", "BBB"])
    assert single["variance_source"] == "3 recorded backtest Sharpes"
    assert pool["variance_source"] == "2 recorded pooled backtest Sharpes"
    assert single["trial_variance"] != pool["trial_variance"]
    # the same list again is not a new try; a different list of markets is one more
    assert pool["trials"] == single["trials"]
    assert cli._trial_inputs(A, s, fp, ["AAA", "CCC"],
                             pooled_symbols=["AAA", "CCC"])["trials"] == single["trials"] + 1


# ------------------------------------------------------------------ paper and signals refuse a universe strategy

def test_paper_and_signal_refuse_a_universe_strategy(make_strategy):
    s = make_strategy(extra_front="universe:\n  kind: basket\n  symbols: [AAA, BBB]\n",
                      universe_fn=ROTATE)
    with pytest.raises(ValueError, match="ranks markets against each other"):
        deployments.send_to_paper(s.name, "AAA")
    with pytest.raises(SystemExit, match="cannot run that kind of strategy yet"):
        cli.main(["signal", s.name, "--symbol", "AAA"])
