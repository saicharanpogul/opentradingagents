"""The old against new card line and panel (dashboard/static/vtrial.js), run in node with the real
util module: each state (nothing to say, loading, error, no trial yet, running, ended) and the
escaping of everything that comes from files."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from test_desk_render import module

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node runs the page's render functions")
PAGE = Path(__file__).resolve().parents[1] / "dashboard" / "dashboard.html"

HARNESS = """
const document = undefined;
__UTILSRC__
const D = {deps: __DEPS__};
const getJSON = () => new Promise(() => {}), post = () => null, deskLoad = () => null, deskSay = () => null,
      loadState = () => null, askConfirm = () => null;
__VTRIAL__
const out = {};
for (const [k, [s, y, st]] of Object.entries(__CASES__)) {
  if (st) VT.by[s + "|" + y] = Object.assign({at: Date.now()}, st);
  try { out[k] = vtTrialPanel(s, y); out[k + "_line"] = vtTrialLine(s, y); } catch (e){ out[k] = "THREW: " + e.message; }
}
console.log(JSON.stringify(out));
"""

BAD = '<img src=x onerror=alert(1)>'


def _side(short, trades, ret, dd, wr):
    return {"short": short, "trades": trades, "return_pct": ret, "max_drawdown_pct": dd, "win_rate": wr}


def _run(status="running", state="too_early", strategy="sample-trend"):
    return {"strategy": strategy, "symbol": "ZEPHUSDT", "status": status, "since": 1798000000, "ended_at": 1798300000,
            "timeframe": "1h", "costs": {"fee_bps": 4, "slippage_bps": 2},
            "current": _side("aaaa1111", 12, 3.2, 4.1, 0.5), "candidate": _side("bbbb2222", 11, 4.0, 3.5, 0.55),
            "same_trades": 7, "verdict": {"state": state, "differing": 9, "need": 20, "bar": 3, "gap": None,
                                          "says": "Too early to tell: 9 of 20 differing closed trades so far."},
            "notes": [], "lesson": {"text": "sample-trend on ZEPHUSDT 1h: params.d 5 to 2 was too early to judge", "about": "version trial"}}


def _render(tmp_path, deps, cases):
    src = (HARNESS.replace("__UTILSRC__", module("util")).replace("__VTRIAL__", module("vtrial"))
           .replace("__DEPS__", json.dumps(deps)).replace("__CASES__", json.dumps(cases)))
    f = tmp_path / "vtrial.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_each_state_of_the_panel_and_the_card_line(tmp_path):
    edited = {"edited": True, "short": "aaaa1111"}
    trial = {"running": True, "since": 1798000000, "current": "aaaa1111", "candidate": "bbbb2222",
             "changes": "params.d 5 to 2"}
    deps = [{"strategy": "sample-trend", "symbol": "ZEPHUSDT", "paper": {"version": edited, "trial": trial}},
            {"strategy": "quiet-one", "symbol": "ZEPHUSDT", "paper": {"version": {"short": "c"}, "trial": None}},
            {"strategy": "edited-one", "symbol": "ZEPHUSDT", "paper": {"version": edited, "trial": None}},
            {"strategy": "ended-one", "symbol": "ZEPHUSDT", "paper": {"version": {"short": "c"},
                                                                       "trial": {"running": False, "status": "dropped"}}},
            {"strategy": BAD, "symbol": "ZEPHUSDT", "paper": {"version": edited, "trial": dict(trial, changes=BAD, candidate=BAD)}}]
    cases = {
        "quiet": ["quiet-one", "ZEPHUSDT", None],
        "loading": ["edited-one", "ZEPHUSDT", None],
        "error": ["sample-trend", "ZEPHUSDT", {"err": "the server did not answer"}],
        "empty": ["edited-one", "ZEPHUSDT", {"data": {"trials": []}}],
        "running": ["sample-trend", "ZEPHUSDT", {"data": {"trials": [_run()]}}],
        "better": ["sample-trend", "ZEPHUSDT", {"data": {"trials": [_run(state="better")]}}],
        "ended": ["ended-one", "ZEPHUSDT", {"data": {"trials": [_run(status="dropped", strategy="ended-one")]}}],
        "bad": [BAD, "ZEPHUSDT", {"data": {"trials": [dict(_run(strategy=BAD), notes=[BAD],
                                                           verdict={"state": BAD, "says": BAD})]}}],
    }
    out = _render(tmp_path, deps, cases)
    for k, html in out.items():
        assert not html.startswith("THREW"), (k, html)
        assert "<img" not in html, (k, html)
        assert "\u2014" not in html, k                                # no em dash
    assert out["quiet"] == "" and out["quiet_line"] == ""
    assert "Loading" in out["loading"] and 'id="vt-panel"' in out["loading"]
    assert "Could not read the trial" in out["error"] and "Nothing has changed" in out["error"]
    assert "Start side by side" in out["empty"] and "never places a real order" in out["empty"]
    r = out["running"]
    assert "Current" in r and ">New <" in r and "Candidate" not in r and "aaaa1111" in r and "bbbb2222" in r
    assert "+3.20%" in r and "+4.00%" in r and "4.1%" in r and "55%" in r
    assert "too early<span" in r
    assert 'data-vtend="keep|sample-trend|ZEPHUSDT"' in r and 'data-vtend="drop|sample-trend|ZEPHUSDT"' in r
    assert "<b>7</b> alike" in r and "<b>9</b> differ" in r
    assert "4 bps fee + 2 bps slippage" in r                         # the hover on Return says the costs
    assert 'class="dtag good' in out["better"]
    assert "Old vs new on paper" in out["running_line"] and "aaaa1111 vs bbbb2222" in out["running_line"]
    assert "Last trial <b>dropped</b>" in out["ended"] and "Add as lesson" in out["ended"]
    assert out["ended_line"] == ""                                     # the card shows only a running trial
    assert "&lt;img" in out["bad"] and "&lt;img" in out["bad_line"]


def test_the_panel_fits_a_phone():
    css = PAGE.read_text()
    assert ".vt-tab{width:100%;max-width:560px" in css and "table-layout:fixed" in css
    assert "@media (max-width:560px){.vt .dbody" in css
