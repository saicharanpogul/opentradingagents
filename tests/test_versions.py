"""What was tested is what trades (dashboard/versions.py): a running strategy is evaluated from a
locked copy of its rules, an edit reaches it only when it is switched, and a position keeps the
version it opened under. All offline: the fake adapter and made-up candles."""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from dashboard import cli, dashboard, deployments, fingerprint, newsgate, paper, spec, state, trader, versions
from dashboard.adapters import fake

H = 3_600_000
N = 397                     # (N - 1) % 6 == 0: the last closed bar says "long", fresh
NAME = "sample-trend"
SYM = "TESTUSDT"
REPO = Path(__file__).resolve().parents[1]


def _candles(n=N):
    """Candles whose last bar closed within the hour, so a signal on it has not expired."""
    last = (int(time.time()) // 3600 - 1) * H
    first = last - (n - 1) * H
    out, price = [], 100.0
    for i in range(n):
        o = price
        c = o + (0.4 if (i // 9) % 2 == 0 else -0.35)
        out.append({"ts": first + i * H, "open": o, "high": max(o, c) + 0.5, "low": min(o, c) - 0.5,
                    "close": c, "volume": 1.0})
        price = c
    return out


CANDLES = _candles()
T0 = CANDLES[0]["ts"]


@pytest.fixture(autouse=True)
def _candles_of_this_hour():
    """Build the candles when each test starts, not once at collection. A full suite runs for
    minutes: a test run after the hour turned saw a last bar two hours old, its signal had
    expired, no position opened, and four tests failed with a KeyError."""
    global CANDLES, T0
    CANDLES = _candles()
    T0 = CANDLES[0]["ts"]


def _write(folder: Path, d=5, rpt=1.0, exits="", body=None, timeframe="1h"):
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("*"):
        os.chmod(f, 0o644)
    (folder / "strategy.md").write_text(
        f"---\nname: {folder.name}\nmarkets: [{SYM}]\ntimeframe: {timeframe}\nlookback: 50\n"
        f"params:\n  d: {d}\nrisk:\n  risk_per_trade_pct: {rpt}\n  max_leverage: 1.0\n  allow_short: true\n"
        f"{exits}---\n\nA made-up strategy for the tests.\n")
    (folder / "signal.py").write_text(body or textwrap.dedent(f"""\
        T0 = {T0}
        def generate(candles, params, position):
            k = ((candles[-1]['ts'] - T0) // {H}) % 6
            c = candles[-1]['close']
            if k == 0:
                return {{'action': 'long', 'stop': c - params['d'], 'target': c + 3 * params['d'], 'reason': 'k0'}}
            if k == 3:
                return {{'action': 'flat', 'reason': 'k3'}}
            return {{'action': 'hold'}}
        """))
    # a new mtime even on a file system that keeps whole seconds
    later = time.time() + (getattr(_write, "n", 0) + 1)
    _write.n = getattr(_write, "n", 0) + 1
    for f in folder.glob("*"):
        os.utime(f, (later, later))
    return folder


@pytest.fixture
def strat(tmp_path, monkeypatch):
    root = tmp_path / "strategies"
    monkeypatch.setenv("OPENTRADINGAGENTS_PATH", str(root))
    monkeypatch.setattr(dashboard, "_load_candles", lambda src, sym, tf, max_age=30.0: list(CANDLES))
    return _write(root / NAME)


@pytest.fixture
def conn(strat):
    fake.reset(balance=10_000, prices={SYM: CANDLES[-1]["close"]})
    t = trader.Trader(state.load_config())
    t.add_connection("demo-exchange", {"kind": "fake", "testnet": True}, {"api_key": "k"})
    return "demo-exchange"


class _Now:
    """threading.Thread that runs at once, so a dispatched order is placed before the test reads."""

    def __init__(self, target, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)

    def is_alive(self):
        return False

    def join(self, *_):
        pass


def _live(monkeypatch, sync=True):
    live = dashboard.Live(state.load_config())
    live.candles[("binance", SYM, "1h")] = list(CANDLES)
    if sync:
        monkeypatch.setattr(dashboard.threading, "Thread", _Now)
    return live


def _card(live):
    return live.items[f"{NAME}:{SYM}"]


def _row(mode="paper"):
    return versions.row_for(NAME, SYM, mode)


# ------------------------------------------------------------------ 1. an edit does not reach a running row

def test_an_edit_after_paper_start_does_not_change_the_next_signal_stop_target_or_record(strat, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    live = _live(monkeypatch)
    live._recompute("binance", SYM, "1h")
    before = dict(_card(live)["signal"])
    rec_before = paper.track(NAME, SYM, state.load_config(), candles=list(CANDLES))
    assert before["action"] == "long" and before["stop"] == pytest.approx(CANDLES[-1]["close"] - 5)

    _write(strat, d=1, rpt=4.0)          # an agent "tidies" the rules
    live._recompute("binance", SYM, "1h")
    after = _card(live)["signal"]
    assert (after["stop"], after["target"], after["action"]) == (before["stop"], before["target"], before["action"])
    rec_after = paper.track(NAME, SYM, state.load_config(), candles=list(CANDLES))
    assert rec_after["fingerprint"] == rec_before["fingerprint"] == _row()["fingerprint"]
    assert rec_after.get("metrics") == rec_before.get("metrics")
    st = versions.status(_row())
    assert st["edited"] and "params.d 5 to 1" in st["says"] and "risk.risk_per_trade_pct" in st["says"]
    assert "It still runs the locked version" in st["says"]


def test_an_edit_does_not_change_a_live_signal_or_its_size(strat, conn, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="auto")
    _write(strat, d=1, rpt=4.0)
    live = _live(monkeypatch)
    live._recompute("binance", SYM, "1h")
    pos = live.trader.positions()[f"{conn}:{SYM}"]
    close = CANDLES[-1]["close"]
    assert pos["stop"] == pytest.approx(close - 5)            # the locked d, not the edited 1
    assert pos["target"] == pytest.approx(close + 15)
    assert pos["fingerprint"] == _row("live")["fingerprint"]
    # sized on the locked 1% risk: 100 USD at a 5-point stop, not 4% at a 1-point stop
    assert pos["qty"] * abs(pos["entry"] - pos["stop"]) == pytest.approx(100.0, rel=0.05)


def test_a_new_live_row_runs_what_paper_tested_not_the_files(strat, conn):
    deployments.send_to_paper(NAME, SYM)
    tested = _row()["fingerprint"]
    _write(strat, d=2)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    assert _row("live")["fingerprint"] == tested != versions.current(NAME)[0]


# ------------------------------------------------------------------ 2. switching

def test_switching_paper_needs_the_confirm_flag_and_restarts_the_record(strat, capsys):
    deployments.send_to_paper(NAME, SYM)
    old = _row()
    _write(strat, d=2)
    with pytest.raises(SystemExit) as e:
        cli.main(["version-switch", NAME, "--symbol", SYM])
    assert e.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["missing"][0]["step"] == "confirm" and _row()["fingerprint"] == old["fingerprint"]
    deployments._save([{**d, "since": 1000} for d in deployments.load()])
    cli.main(["version-switch", NAME, "--symbol", SYM, "--confirm-switch"])
    out = json.loads(capsys.readouterr().out)
    new = _row()
    assert out["switched"] and new["fingerprint"] == versions.current(NAME)[0] != old["fingerprint"]
    assert new["since"] > 1000 and "starts again from now" in out["says"]
    ev = [j for j in state.read_journal() if j.get("event_kind") == "switched"][-1]
    assert ev["paper_record_from"] == 1000 and ev["fingerprint_from"] == old["fingerprint"]


def test_switching_live_goes_through_the_live_checks(strat, conn, monkeypatch, capsys):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    _write(strat, d=2)
    new_fp = versions.current(NAME)[0]
    with pytest.raises(versions.SwitchRefused) as e:
        versions.switch(NAME, SYM, "live", conn, confirmed=True)
    assert {m["step"] for m in e.value.missing} == {"backtest", "paper"}
    assert "has not been backtested" in str(e.value) or "Not known" in str(e.value)

    # backtested and passed, paper switched to it and ready: it switches
    state.record_run(NAME, fingerprint=new_fp, verdict="pass", symbols=[SYM], metrics={})
    versions.switch(NAME, SYM, "paper", confirmed=True)
    monkeypatch.setattr(paper, "check_ready", lambda *a, **k: {"ready": True})
    res = versions.switch(NAME, SYM, "live", conn, confirmed=True)
    assert res["switched"] and _row("live")["fingerprint"] == new_fp


def test_a_paper_record_that_is_not_ready_is_passed_over_only_with_anyway(strat, conn, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    _write(strat, d=2)
    versions.switch(NAME, SYM, "paper", confirmed=True)
    state.record_run(NAME, fingerprint=versions.current(NAME)[0], verdict="pass", symbols=[SYM], metrics={})
    with pytest.raises(versions.SwitchRefused) as e:
        versions.switch(NAME, SYM, "live", conn, confirmed=True)
    assert [m["step"] for m in e.value.missing] == ["paper_ready"] and "--anyway" in str(e.value)
    assert versions.switch(NAME, SYM, "live", conn, confirmed=True, anyway=True)["switched"]


def test_a_news_check_is_not_passed_over_by_anyway(strat, conn):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    text = (strat / "strategy.md").read_text().replace("risk:", "news_check: true\nrisk:", 1)
    os.chmod(strat / "strategy.md", 0o644)
    (strat / "strategy.md").write_text(text)
    (strat / "signal.py").write_text((strat / "signal.py").read_text() + "\n# tidied\n")
    with pytest.raises(versions.SwitchRefused) as e:
        versions.switch(NAME, SYM, "live", conn, confirmed=True, anyway=True)
    assert [m["step"] for m in e.value.missing] == ["news_check"]


def test_the_page_route_refuses_a_script(strat, api):
    deployments.send_to_paper(NAME, SYM)
    _write(strat, d=2)
    code, body = api("/api/version/switch", {"strategy": NAME, "symbol": SYM})
    assert code == 403 and _row()["fingerprint"] != versions.current(NAME)[0]
    code, body = api(f"/api/version?strategy={NAME}&symbol={SYM}")
    assert code == 200 and body["changes"]["settings"][0]["setting"] == "params.d"


# ------------------------------------------------------------------ 3. open positions keep their version

def test_a_position_opened_under_a_keeps_a_exits_after_switching_to_b(strat, conn, monkeypatch):
    _write(strat, exits="exits:\n  time_limit: 30\n")
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="auto")
    live = _live(monkeypatch)
    live._recompute("binance", SYM, "1h")
    key = f"{conn}:{SYM}"
    pos = live.trader.positions()[key]
    fp_a = pos["fingerprint"]
    stop_at_exchange = pos["stop"]

    # B: shorts on the same bar, and another time limit
    _write(strat, exits="exits:\n  time_limit: 2\n", body=(strat / "signal.py").read_text().replace(
        "'action': 'long'", "'action': 'short'").replace("c - params['d']", "c + params['d']")
        .replace("c + 3 * params['d']", "c - 3 * params['d']"))
    versions.switch(NAME, SYM, "paper", confirmed=True)
    versions.switch(NAME, SYM, "live", conn, confirmed=True, anyway=True)
    assert _row("live")["fingerprint"] != fp_a

    seen, rules = [], []
    monkeypatch.setattr(live, "_run_signal", lambda s, c, mode, sg: seen.append((s.fingerprint, sg)))
    monkeypatch.setattr(live.trader, "manage_exits",
                        lambda strat_, sym, c, cs, tf, r: rules.append(r) or [])
    live._dispatched.clear()
    live._recompute("binance", SYM, "1h")
    assert rules == [{"time_limit": 30}]               # A's exits, not B's
    assert all(sg["action"] != "short" for _, sg in seen)  # B's entry never reaches the held A
    p = live.trader.positions()[key]
    assert p["fingerprint"] == fp_a and p["stop"] == stop_at_exchange


def test_a_signal_of_another_version_neither_closes_nor_flips_a_position(strat, conn):
    fake.BOOK["prices"][SYM] = 100.0
    t = trader.Trader(state.load_config())
    from dashboard import signals
    bar = (int(time.time()) - 30) * 1000
    v = signals.make(NAME, "0.1.0", SYM, H, "1h", bar, "long", 100.0, 95.0, 110.0, "x")
    v["fingerprint"] = "a" * 16
    assert t.handle_signal(v, {"connection": conn, "mode": "auto"}, {"risk_per_trade_pct": 1.0})["event"] == "opened"
    for action in ("flat", "short"):
        w = signals.make(NAME, "0.1.0", SYM, H, "1h", bar + H, action, 100.0, 105.0, 90.0, "x")
        w["fingerprint"] = "b" * 16
        assert t.handle_signal(w, {"connection": conn, "mode": "auto"}, {"allow_short": True}) is None
    assert t.positions()[f"{conn}:{SYM}"]["side"] == "long"


# ------------------------------------------------------------------ 4. existing installs

def test_old_rows_are_locked_on_first_start_with_the_same_signals_and_no_order(strat, conn, monkeypatch):
    deployments._save([   # as an older install left them: no version on either row
        {"strategy": NAME, "symbol": SYM, "mode": "paper", "venue": None, "account": None, "since": 1234},
        {"strategy": NAME, "symbol": SYM, "mode": "live", "venue": conn, "account": None,
         "approval": "auto", "since": 1234}])
    close = CANDLES[-1]["close"]
    fake.BOOK["positions"][SYM] = {"side": "long", "qty": 1.0, "entry": close, "liquidation": None,
                                   "unrealized_pnl": 0.0}
    state.write_json(trader.POSITIONS, {f"{conn}:{SYM}": {
        "connection": conn, "strategy": NAME, "symbol": SYM, "side": "long", "qty": 1.0, "entry": close,
        "stop": close - 5, "target": None, "order_id": "o1", "stop_order_id": "s1", "target_order_id": None,
        "signal": f"{NAME}:{SYM}:{CANDLES[-7]['ts']}:enter_long", "opened_at": int(time.time()) - 7200}})
    expected, _ = dashboard.evaluate(spec.get(NAME), SYM, list(CANDLES), state.load_config(), log=False)
    orders = len(fake.BOOK.get("orders") or [])
    live = _live(monkeypatch)
    live.sync_active()
    assert _card(live)["signal"] == expected["signal"]
    assert len(fake.BOOK.get("orders") or []) == orders           # nothing sent, nothing sent again
    assert list(live.trader.positions()) == [f"{conn}:{SYM}"]
    rows = deployments.load()
    assert all(r["fingerprint"] == fingerprint.of(spec.get(NAME)) and r["since"] == 1234 for r in rows)
    assert all(r["lock_origin"] == "upgrade" for r in rows)
    assert "not known if this is what was tested" in versions.status(rows[0])["says"]
    # and a second start changes nothing
    before = json.dumps(deployments.load(), sort_keys=True)
    versions.ensure_locked()
    assert json.dumps(deployments.load(), sort_keys=True) == before


def test_an_old_row_whose_folder_is_broken_runs_as_before_and_says_so(strat, monkeypatch):
    deployments._save([{"strategy": NAME, "symbol": SYM, "mode": "paper", "venue": None, "account": None,
                        "since": 1}])
    (strat / "strategy.md").write_text("not a strategy")
    assert versions.ensure_locked()[0]["problem"]
    row = deployments.load()[0]
    assert "fingerprint" not in row
    assert "runs as before" in versions.status(row)["says"]
    live = _live(monkeypatch)
    live._recompute("binance", SYM, "1h")            # as today: nothing to evaluate, no crash
    assert f"{NAME}:{SYM}" not in live.items or live.items[f"{NAME}:{SYM}"]["state"] == "Error"


def test_two_processes_migrating_at_once(strat):
    deployments._save([{"strategy": NAME, "symbol": s, "mode": "paper", "venue": None, "account": None,
                        "since": 1} for s in ("AUSDT", "BUSDT", "CUSDT", "DUSDT")])
    go = time.time() + 1.5
    code = (f"import time; time.sleep(max(0, {go} - time.time()))\n"
            "from dashboard import versions; versions.ensure_locked()\n")
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    procs = [subprocess.Popen([sys.executable, "-c", code], env=env) for _ in range(2)]
    assert [p.wait(60) for p in procs] == [0, 0]
    rows = deployments.load()
    fp = fingerprint.of(spec.get(NAME))
    assert len(rows) == 4 and all(r["fingerprint"] == fp for r in rows)
    assert len([j for j in state.read_journal() if j.get("event_kind") == "locked"]) == 4
    assert versions._load_copy(NAME, fp)[0] is not None


# ------------------------------------------------------------------ 5. failure cases

@pytest.mark.parametrize("damage", ["missing", "tampered"])
def test_a_bad_copy_opens_nothing_and_exits_still_run(strat, conn, monkeypatch, damage):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="auto")
    fp = _row("live")["fingerprint"]
    _write(strat, d=2)                         # the files are another version: no self-repair
    copy = versions.copy_dir(fp, NAME)
    if damage == "missing":
        versions._remove(copy)
    else:
        os.chmod(copy / "signal.py", 0o644)
        (copy / "signal.py").write_text((copy / "signal.py").read_text() + "\nX = 1\n")
    live = _live(monkeypatch)
    seen = []
    monkeypatch.setattr(live, "_run_signal", lambda s, c, mode, sg: seen.append(sg["action"]))
    live._recompute("binance", SYM, "1h")
    assert seen == []                            # the fresh long opened nothing
    assert _card(live)["state"] == "Error" and "Opens nothing" in _card(live)["error"]
    st = versions.status(_row("live"))
    assert not st["opens_trades"] and "opens no new trades" in st["says"]

    # a position it holds still gets its exits, from the best copy left (here: the files)
    state.write_json(trader.POSITIONS, {f"{conn}:{SYM}": {
        "connection": conn, "strategy": NAME, "symbol": SYM, "side": "short", "qty": 1.0, "entry": 100.0,
        "stop": 200.0, "target": None, "order_id": "o", "stop_order_id": "s", "target_order_id": None,
        "signal": "x", "opened_at": int(time.time()), "fingerprint": fp}})
    live._dispatched.clear()
    live._recompute("binance", SYM, "1h")
    assert seen == ["flat"]                      # its exit: the long read as a way out, never an entry


def test_a_copy_lost_while_the_files_are_still_that_version_is_saved_again(strat):
    deployments.send_to_paper(NAME, SYM)
    fp = _row()["fingerprint"]
    versions._remove(versions.copy_dir(fp, NAME))
    assert versions.for_row(_row(), state.load_config())["strategy"] is not None
    assert any(j["event"] == "version_copy_restored" for j in state.read_journal())


def test_a_deleted_folder_runs_on_from_the_copy(strat, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    import shutil
    shutil.rmtree(strat)
    live = _live(monkeypatch)
    live._recompute("binance", SYM, "1h")
    assert _card(live)["signal"]["action"] == "long"
    assert "folder cannot be read; it runs on from the saved copy" in versions.status(_row())["says"]


def test_a_full_disk_refuses_the_start_cleanly(strat, monkeypatch):
    def full(path, data):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(versions, "_write", full)
    with pytest.raises(ValueError, match="could not be saved"):
        deployments.send_to_paper(NAME, SYM)
    assert deployments.load() == []
    root = state.home() / versions.DIR
    assert not root.exists() or not [p for p in root.rglob("*") if p.is_file()]


def test_two_versions_side_by_side_in_one_process(strat, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    _write(strat, d=2)
    deployments.send_to_paper(NAME, "OTHERUSDT")
    a = versions.for_row(_row(), state.load_config())["strategy"]
    b = versions.for_row(versions.row_for(NAME, "OTHERUSDT"), state.load_config())["strategy"]
    assert a.fingerprint != b.fingerprint
    close = CANDLES[-1]["close"]
    assert a.generate(CANDLES[-50:])["stop"] == pytest.approx(close - 5)
    assert b.generate(CANDLES[-50:])["stop"] == pytest.approx(close - 2)
    assert a.generate(CANDLES[-50:])["stop"] == pytest.approx(close - 5)   # loading b did not replace a


def test_clean_up_never_removes_a_copy_in_use(strat, conn, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="auto")
    live = _live(monkeypatch)
    live._recompute("binance", SYM, "1h")
    fp_a = live.trader.positions()[f"{conn}:{SYM}"]["fingerprint"]
    _write(strat, d=2)
    versions.switch(NAME, SYM, "paper", confirmed=True)
    versions.switch(NAME, SYM, "live", conn, confirmed=True, anyway=True)
    _write(strat, d=3)
    orphan = versions.save(versions.current(NAME)[1])
    # every row stopped using A more than a day ago: only the open position keeps it
    items = deployments.load()
    for d in items:
        for h in d["versions"]:
            if h.get("until"):
                h["until"] -= 2 * versions.KEEP_AFTER_USE
    deployments._save(items)
    removed = versions.cleanup()
    assert removed == [f"{orphan}/{NAME}"]
    assert versions._load_copy(NAME, fp_a)[0] is not None
    assert versions._load_copy(NAME, _row("live")["fingerprint"])[0] is not None


# ------------------------------------------------------------------ 6. the setting

def test_with_the_lock_off_paper_follows_the_files_and_live_needs_the_users_yes(strat, conn, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    with pytest.raises(versions.SwitchRefused) as e:
        versions.set_lock(False)
    assert e.value.missing[0]["step"] == "confirm" and versions.enabled()

    # an agent that edits config.yaml by hand moves paper only
    state.set_config_path("execution.lock_version", False)
    _write(strat, d=2)
    cfg = state.load_config()
    assert versions.for_row(_row(), cfg)["strategy"].params["d"] == 2
    assert versions.for_row(_row("live"), cfg)["strategy"].params["d"] == 5
    assert versions.status(_row(), cfg)["edited"]       # the note still shows

    versions.set_lock(False, confirmed=True)
    cfg = state.load_config()
    assert versions.for_row(_row("live"), cfg)["strategy"].params["d"] == 2

    res = versions.set_lock(True)
    cfg = state.load_config()
    assert len(res["relocked"]) == 2 and versions.enabled(cfg)
    assert _row()["fingerprint"] == _row("live")["fingerprint"] == versions.current(NAME)[0]
    _write(strat, d=3)
    assert versions.for_row(_row(), cfg)["strategy"].params["d"] == 2


# ------------------------------------------------------------------ 7, 8. what it was tested as; the CLI

def test_the_exact_version_reads_passed_failed_not_backtested_or_unknown(strat):
    deployments.send_to_paper(NAME, SYM)
    fp = _row()["fingerprint"]
    assert versions.verdict(NAME, fp, SYM)["state"] == "not_backtested"
    state.record_run(NAME, verdict="pass", symbols=[SYM])          # an older run, no version id
    assert versions.verdict(NAME, fp, SYM)["state"] == "unknown"
    state.record_run(NAME, verdict="fail", symbols=[SYM], fingerprint=fp)
    assert versions.verdict(NAME, fp, SYM)["state"] == "failed"
    state.record_run(NAME, verdict="pass", symbols=[SYM], fingerprint=fp)
    assert versions.verdict(NAME, fp, SYM)["state"] == "passed"


def test_the_cli_lists_the_version_and_shows_the_difference(strat, capsys):
    deployments.send_to_paper(NAME, SYM)
    _write(strat, d=2, body=(strat / "signal.py").read_text() + "\n# one more line\n")
    cli.main(["deployments"])
    out = json.loads(capsys.readouterr().out)
    v = out["deployments"][0]["paper"]["version"]
    assert v["edited"] and v["short"] == _row()["fingerprint"][:8]
    assert "Edited since they started" in out["says"]
    cli.main(["version-diff", NAME, "--symbol", SYM])
    out = json.loads(capsys.readouterr().out)
    assert out["changes"]["settings"] == [{"setting": "params.d", "old": 5, "new": 2}]
    assert out["changes"]["code"][0]["added"] == 2 and "+# one more line" in out["changes"]["code"][0]["diff"]
    assert "--confirm-switch" in out["says"]


def test_a_pass_on_another_market_is_not_a_pass_on_this_one(strat, conn, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    _write(strat, d=2)
    new_fp = versions.current(NAME)[0]
    versions.switch(NAME, SYM, "paper", confirmed=True)
    monkeypatch.setattr(paper, "check_ready", lambda *a, **k: {"ready": True})
    state.record_run(NAME, fingerprint=new_fp, verdict="pass", symbols=["OTHERUSDT"], metrics={})
    v = versions.verdict(NAME, new_fp, SYM)
    assert v["state"] == "other_market" and "OTHERUSDT" in v["says"] and f"not on {SYM}" in v["says"]
    with pytest.raises(versions.SwitchRefused) as e:
        versions.switch(NAME, SYM, "live", conn, confirmed=True)
    assert [m["step"] for m in e.value.missing] == ["backtest"]
    assert _row("live")["fingerprint"] != new_fp


def test_files_edited_between_the_checks_and_the_save_are_not_switched_to(strat, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    before = _row()["fingerprint"]
    _write(strat, d=2)
    real = versions.save

    def edited_meanwhile(s):
        (strat / "signal.py").write_text((strat / "signal.py").read_text() + "\n# slipped in\n")
        return real(s)
    monkeypatch.setattr(versions, "save", edited_meanwhile)
    with pytest.raises(ValueError, match="changed while"):
        versions.switch(NAME, SYM, "paper", confirmed=True)
    assert _row()["fingerprint"] == before


def test_the_list_of_what_is_watched_does_not_print_the_rows_twice(strat, capsys):
    deployments.send_to_paper(NAME, SYM)
    cli.main(["active"])
    out = json.loads(capsys.readouterr().out)
    assert out[0]["strategy"] == NAME and "rows" not in out[0]


# ------------------------------------------------------------------ 9. the lock cannot be worked around by accident

def test_turning_on_a_lock_that_is_on_moves_nothing(strat, conn):
    deployments.send_to_paper(NAME, SYM)
    before = _row()
    _write(strat, d=2)                                   # edited, and the user did not switch it
    res = versions.set_lock(True)
    assert res["relocked"] == [] and _row() == before


def test_locking_a_paper_row_that_followed_an_edit_starts_its_record_again(strat, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    items = deployments.load()
    items[0]["since"] = old = items[0]["since"] - 40 * 86400
    deployments._save(items)
    versions.set_lock(False, confirmed=True)
    _write(strat, d=2)
    versions.set_lock(True)
    assert _row()["since"] > old                         # the 40 days were not all these rules
    log = [json.loads(x) for x in (state.home() / "journal.jsonl").read_text().splitlines()]
    assert any(e.get("paper_record_from") == old for e in log)

    since = _row()["since"]                              # off and on with no edit: the record goes on
    versions.set_lock(False, confirmed=True)
    versions.set_lock(True)
    assert _row()["since"] == since


def test_an_old_yes_to_follow_the_files_does_not_come_back(strat, conn):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    versions.set_lock(False, confirmed=True)
    state.set_config_path("execution.lock_version", True)     # switched back on by hand, not by the command
    versions.ensure_locked()                                  # what the dashboard does at every sync
    assert not any(d.get("follows_files") for d in deployments.load())
    state.set_config_path("execution.lock_version", False)
    _write(strat, d=2)
    assert versions.for_row(_row("live"), state.load_config())["strategy"].params["d"] == 5


def test_switching_a_live_row_on_again_is_checked_for_its_own_version(strat, conn, monkeypatch):
    deployments.send_to_paper(NAME, SYM)
    deployments.go_live(NAME, SYM, conn, approval="ask")
    deployments.stop_live(NAME, SYM, conn)
    _write(strat, d=2)
    versions.switch(NAME, SYM, "paper", confirmed=True)
    monkeypatch.setattr(paper, "track", lambda *a, **k: {"fingerprint": _row()["fingerprint"]})
    monkeypatch.setattr(paper, "readiness", lambda *a, **k: {"ready": True, "says": "", "days": 40, "days_need": 30,
                                                             "trades": 30, "trades_need": 20})
    cfg = state.load_config()
    with pytest.raises(paper.NotReady, match="another version"):
        paper.check_ready(NAME, SYM, cfg, venue=conn)          # paper's record is of the edit, live holds the old one
    assert paper.check_ready(NAME, SYM, cfg, anyway=True, venue=conn)
    assert paper.check_ready(NAME, SYM, cfg, venue="another-exchange")["ready"]   # a new row takes paper's version


def test_going_live_refuses_when_paper_was_switched_after_the_check(strat, conn):
    deployments.send_to_paper(NAME, SYM)
    checked = _row()["fingerprint"]
    _write(strat, d=2)
    versions.switch(NAME, SYM, "paper", confirmed=True)
    with pytest.raises(ValueError, match="while it was being checked"):
        deployments.go_live(NAME, SYM, conn, approval="ask", checked=checked)
    assert _row("live") is None


@pytest.mark.parametrize("where", ["top", "inside"])
def test_a_helper_file_is_never_shared_between_two_versions(strat, where):
    def body(imp_top, imp_in):
        return (f"import os, sys\nsys.path.insert(0, os.path.dirname(__file__))\n{imp_top}\n"
                f"def generate(candles, params, position):\n{imp_in}"
                f"    return {{'action': 'long', 'stop': candles[-1]['close'] - sizes.D, 'reason': 'x'}}\n")
    code = body("import sizes", "") if where == "top" else body("", "    import sizes\n")
    (strat / "sizes.py").write_text("D = 5\n")
    _write(strat, body=code)
    path = list(sys.path)
    deployments.send_to_paper(NAME, SYM)
    locked = versions.for_row(_row(), state.load_config())["strategy"]
    (strat / "sizes.py").write_text("D = 25\n")
    edited = spec.get(NAME)
    c = CANDLES[-1]["close"]
    stop = lambda s: round(c - s.generate(CANDLES[-60:], "flat")["stop"], 6)  # noqa: E731
    assert [stop(edited), stop(locked), stop(edited), stop(locked)] == [25, 5, 25, 5]
    assert "sizes" not in sys.modules and sys.path == path


def test_a_helper_named_like_a_python_module_never_replaces_it(strat):
    (strat / "json.py").write_text("dumps = None\n")
    _write(strat, body="import json\ndef generate(candles, params, position):\n"
                       "    return {'action': 'hold', 'reason': json.dumps(1)}\n")
    assert spec.get(NAME).generate(CANDLES[-60:], "flat")["action"] == "hold"
    assert sys.modules["json"] is json
