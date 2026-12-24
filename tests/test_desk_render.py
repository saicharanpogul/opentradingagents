"""The Desk's four steps, rendered in node against the real payloads.

The page is one HTML file with no build step, so a renamed backend field breaks it silently:
the JavaScript still parses, the step just throws while rendering and the user gets a blank
panel. `node --check` cannot see that and neither can a screenshot of a page that happens to
have no data in it.

So this feeds the step renderers the shapes the API actually serves -- computed here by
calling the same functions the endpoints call -- and fails if one of them throws or stops
saying what it is for.
"""
import copy
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "dashboard" / "dashboard.html"
STATIC = Path(__file__).resolve().parents[1] / "dashboard" / "static"


def module(name: str) -> str:
    """One view's module, ready to inline in a harness: imports dropped because the harness
    stubs what they provide, and `export` dropped because the harness is not a module."""
    src = (STATIC / f"{name}.js").read_text()
    # no re.S: with it, ".*?;" spans lines and swallows the code after the imports
    src = re.sub(r"^import .*;$", "", src, flags=re.M)
    return re.sub(r"^export ", "", src, flags=re.M)
pytestmark = pytest.mark.skipif(not shutil.which("node"),
                                reason="node is needed to run the page's render functions")

HARNESS = """
// the real util module, so these tests cannot drift from what the page actually formats with
const document = {querySelector: () => null};   // util's $ is real; there is just no page
__UTILSRC__
const scrollTo = () => {};
const S = {data: null, offset: 0};      // the page's own state, stubbed to what the Desk reads
__FMTSRC__                              // the real price/clock/ago formatters, from state.js
// the shared feed, rendered elsewhere in the page. `keep` is the Desk's own filter, so the
// stub runs it against the seeded strategy rather than ignoring it.
const feedHTML = (n, keep) => keep && !keep({strategy: "a-real-one", symbol: "BTCUSDT"}) ? "" : __FEED__;
const famWord = f => String(f || "").replace(/-/g, " · ");   // lives with the Library code
// the real connection helpers from trading.js (logos, stakes tag, account label, price feed),
// lifted so step 4's blocks cannot drift from what the Connections page uses for the same data
__TRADING__
const conns = () => (S.data && S.data.trading && S.data.trading.connections) || [];
const trading = () => (S.data && S.data.trading) || {};
const positions = () => (S.data && S.data.trading && S.data.trading.positions) || [];
const askConfirm = () => {};
// the shared themed <select> lives in desk-v3.js; the backtest detail uses it for the run
// picker. A faithful stub so the harness can assert the picker renders as a .tsel listbox.
const themedSelect = (name, value, opts, aria) => `<div class="tsel" data-tsel="${name}" aria-label="${aria || ""}">`
  + opts.map(([v, l]) => `<div class="tsel-opt${v === value ? " on" : ""}" data-tselval="${v}">${l}</div>`).join("") + `</div>`;
// the backtest detail asks desk-v3 for the strategy's running banner; none in these fixtures
const runningBannerFor = () => "";
__NEARBY__
// the real version line (version.js), in its own scope so its helpers cannot clash
const {versionLine} = (() => { __VERSION__
 return {versionLine}; })();
// the real side-by-side trial (vtrial.js), in its own scope; its fetches answer "no trial"
const {vtTrialLine, vtTrialPanel} = (() => {
 const getJSON = () => Promise.resolve({trials: []}), post = () => Promise.resolve({});
 const deskLoad = () => Promise.resolve(), deskSay = () => {}, loadState = () => {};
 __VTRIAL__
 return {vtTrialLine, vtTrialPanel}; })();
__DESK__
__DETAIL__
Object.assign(D, __STATE__);
S.data = __PAGE__;
const out = {};
// the classic step renderers (deskStrip/stepDescribe/stepBacktest/stepPaper/stepLive/deskFeed) were
// removed with the classic view; only the shared desk helpers are rendered here now.
try { out.error = deskErrorHTML(); } catch (e){ out.error = "THREW: " + e.message; }
out.paper_symbol = Object.fromEntries((D.stages || []).map(s => [s.strategy, paperSymbol(s)]));
// the two detail pages, each handed what its endpoint serves rather than fetching it
for (const [name, set] of [["bt_detail", __BT_DETAIL__], ["paper_detail", __PAPER_DETAIL__]]) {
  if (!set) { out[name] = ""; continue; }
  Object.assign(DET, {kind: null, strategy: "", symbol: "", n: null, filter: "all"}, set);
  try { out[name] = detailHTML(); } catch (e){ out[name] = "THREW: " + e.message; }
}
Object.assign(DET, {kind: null, data: null});
out.open = {};
for (const id of [...(D.paper || []).map(t => t.strategy + ":" + t.symbol), "never-tested:BTCUSDT"]) {
  openStrategy(id);
  out.open[id] = [D.step, S.view, D.focus && D.focus.symbol];
}
console.log(JSON.stringify(out));
"""


def detail_source() -> str:
    """The detail pages. No document listeners of their own: the Desk owns the clicks."""
    return module("detail")


def desk_source() -> str:
    """The Desk, without the listeners that need a document."""
    src = module("desk")
    return src[:src.index("document.addEventListener")]


def trading_source() -> str:
    """The connection helpers step 4 calls, lifted from trading.js by name so the test runs the
    real ones (not a copy that can drift). `export` is stripped; esc/isNum/fmtUsd come from the
    util and state formatters the harness already defines."""
    src = (STATIC / "trading.js").read_text()

    def balanced(start: int, opener: str, closer: str) -> str:
        i = src.index(opener, start)
        depth = 0
        for j in range(i, len(src)):
            if src[j] == opener:
                depth += 1
            elif src[j] == closer:
                depth -= 1
                if depth == 0:
                    return src[start:j + 1]
        raise AssertionError("unbalanced")

    out = []
    for name, pair in (("VENUES", ("[", "]")), ("VENUE_LOGOS", ("{", "}"))):
        m = re.search(r"export const %s = " % name, src)
        assert m, f"trading.js no longer exports {name}"
        decl = balanced(m.start(), *pair)          # "export const NAME = [ ... ]" / "{ ... }"
        out.append(decl.replace("export ", "", 1) + ";")
    # single-line consts (arrow or template literal), taken whole up to their terminating ;
    for name in ("isEvaluation", "EVAL_TAG", "isLive", "venueOf", "priceFeed"):
        m = re.search(r"^((?:export )?const %s = .*?;)\s*$" % re.escape(name), src, re.M)
        assert m, f"trading.js no longer exports {name}"
        out.append(m.group(1).replace("export ", "", 1))
    # brace-balanced functions
    for name in ("exName", "markHTML", "stakesTag", "accountLabel"):
        m = re.search(r"export function %s\(" % re.escape(name), src)
        assert m, f"trading.js no longer exports {name}"
        out.append(balanced(m.start(), "{", "}").replace("export ", "", 1))
    return "\n".join(out)


def fmt_source() -> str:
    """The price, clock and "x ago" formatters the Desk imports from state.js. Pulled out by
    name rather than stubbed, so a test that asserts "46,816.91" is asserting what the page
    really prints. state.js itself cannot be inlined: it installs document listeners."""
    src = module("state")              # module() has already stripped the export keyword
    out = []
    for name in ("p2", "MON", "fmtP", "fmtUsd", "fmtUsdS", "fmtDay", "fmtDT", "fmtClock",
                 "now", "ago"):
        m = re.search(r"^(const %s = |function %s\()" % (name, name), src, re.M)
        assert m, f"state.js no longer exports {name}"
        start = m.start()
        if src[start:].startswith("function"):
            # count braces: fmtClock closes on its own line, and "the next line that is
            # only a brace" would swallow everything down to the next multi-line function
            depth, i = 0, start
            while True:
                if src[i] == "{":
                    depth += 1
                elif src[i] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            end = i + 1
        else:
            end = src.index("\n", start) + 1
        out.append(src[start:end])
    return "\n".join(out)


def render(stages, runs, paper, deps, state, tmp_path, feed="", teaser=None, error=None,
           bt_detail=None, paper_detail=None) -> dict:
    # plain replacement, not %-formatting: the harness is JavaScript and full of % and `
    src = (HARNESS
           .replace("__DESK__", desk_source())
           .replace("__NEARBY__", module("nearby"))
           .replace("__VERSION__", module("version")).replace("__VTRIAL__", module("vtrial"))
           .replace("__DETAIL__", detail_source())
           .replace("__BT_DETAIL__", json.dumps(bt_detail) if bt_detail else "null")
           .replace("__PAPER_DETAIL__", json.dumps(paper_detail) if paper_detail else "null")
           .replace("__STATE__", json.dumps({"stages": stages, "runs": runs, "paper": paper,
                                             "deps": deps, "error": error,
                                             "teaser": None if teaser == "unloaded" else teaser if teaser is not None else [
                                                 {"slug": "vwap", "name": "VWAP",
                                                  "family": "volume-orderflow", "image": "/x.png"}]}))
           .replace("__PAGE__", json.dumps(state))
           .replace("__FEED__", json.dumps(feed))
           .replace("__UTILSRC__", module("util"))
           .replace("__TRADING__", trading_source())
           .replace("__FMTSRC__", fmt_source()))
    f = tmp_path / "desk.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, f"the Desk's render functions crashed:\n{r.stderr}"
    return json.loads(r.stdout)


@pytest.fixture
def seeded(strategy_factory, strat_home):
    """A strategy with two tries on record and a paper deployment, as a real desk would be."""
    from dashboard import deployments, paper as paper_mod, state, trader
    s = strategy_factory(name="a-real-one", lookback=50,
                         body="return {'action': 'long', 'stop': candles[-1]['close'] * 0.97}"
                              " if position == 'flat' else {'action': 'flat'}")
    state.answer("rules", {"trades_min": 1})
    state.record_run(s.name, symbols=["BTCUSDT"],
                     metrics={"return_pct": 12.1, "sharpe": 0.62, "max_drawdown_pct": 18.3,
                              "trades": 268, "profit_factor": 1.12},
                     verdict="fail", missed=["max_drawdown_pct"],
                     says=["Worst drop 18.3% is deeper than your 15.0% limit."],
                     changed_from_previous=["First version, straight from your description"])
    state.record_run(s.name, symbols=["BTCUSDT"],
                     metrics={"return_pct": 31.2, "sharpe": 1.62, "max_drawdown_pct": 6.8,
                              "trades": 214, "profit_factor": 1.71},
                     verdict="pass", missed=[], says=[],
                     changed_from_previous=["Volume filter added: breakout needs 1.5x average volume",
                                            "Take profit moved from 1.5R to 2R"])
    deployments.send_to_paper(s.name, "BTCUSDT")
    items = deployments.load()
    items[0]["since"] = int(time.time()) - 60 * 86_400
    state.write_json(deployments.FILE, items)
    state.write_json(trader.CONNECTIONS,
                     {"demo": {"kind": "fake", "exchange": "binanceusdm", "testnet": True}})
    return s


@pytest.fixture
def payloads(seeded, monkeypatch):
    """Exactly what the four endpoints serve, from the functions they call."""
    from dashboard import dashboard as dash, deployments, paper as paper_mod, state
    monkeypatch.setattr(paper_mod, "track", lambda st, sy, cfg: {
        "strategy": st, "symbol": sy, "since": 0, "days": 60.0, "timeframe": "1h",
        "bars": 1400, "complete": True, "trades": 41,
        "metrics": {"return_pct": 6.4, "trades": 41, "sharpe": 1.31, "max_drawdown_pct": 4.1},
        "says": "Running 60 days, 41 trades, up 6.4% on paper."})
    cfg = state.load_config()
    return {
        "stages": deployments.stages(),
        "runs": {"runs": state.read_runs(), "rules": cfg["rules"],
                 "rules_chosen_by_you": not state.rules_are_default()},
        "paper": paper_mod.tracks(cfg),
        "deps": deployments.summary(),
        "state": {"trading": dash.Live(cfg).trading_snapshot()},
    }


@pytest.fixture
def details(payloads):
    """What the two detail endpoints serve: one run with its trades, one paper track with
    its closed trades. Both are the shapes the server builds, not hand-written ones."""
    from dashboard import backtest, paper as paper_mod, spec, state
    s = spec.get("a-real-one")
    candles = [{"ts": 1_700_000_000_000 + i * 3_600_000, "open": 100 + i % 7, "high": 103 + i % 7,
                "low": 97 + i % 7, "close": 100 + (i * 3) % 11, "volume": 10.0} for i in range(400)]
    res = backtest.run(s, candles, fee_bps=4, slippage_bps=2)
    run = state.read_runs("a-real-one")[-1]
    run = {**run, "trades": res["trades"], "equity_curve": res["equity_curve"],
           "from_ts": res["from_ts"], "to_ts": res["to_ts"], "out_of_sample": res["out_of_sample"],
           "skipped_entries": res["skipped_entries"], "version": s.version}
    t = payloads["paper"][0]
    track = {**t, "closed": res["trades"], "equity_curve": res["equity_curve"],
             "readiness": {"ready": False, "says": "Not yet - needs 2 more trades.",
                           "days": 60, "days_need": 30, "trades": 41, "trades_need": 43},
             "also_live_on": []}
    return {"bt_detail": {"kind": "bt", "strategy": run["strategy"], "n": run["n"], "data": run},
            "paper_detail": {"kind": "paper", "strategy": t["strategy"], "symbol": t["symbol"],
                             "data": track}}


def test_try_it_on_paper_sends_the_market_that_passed(payloads, tmp_path):
    """Not the first market the idea happens to list: that one may never have been tested."""
    row = payloads["stages"][0]
    row["markets"] = ["ETHUSDT", "BTCUSDT"]          # tested on BTCUSDT only
    assert render(**payloads, tmp_path=tmp_path)["paper_symbol"][row["strategy"]] == "BTCUSDT"
    row["latest_run"]["symbols"] = ["ETHUSDT", "BTCUSDT"]   # a run over several: no single answer
    assert render(**payloads, tmp_path=tmp_path)["paper_symbol"][row["strategy"]] == "ETHUSDT"


def taken_live(payloads, venue="demo", approval="ask"):
    """Step 4 lists only what the user took live, so a test about it has to put it there."""
    payloads["deps"][0]["live"] = [{"venue": venue, "approval": approval}]
    payloads["deps"][0]["trading_on"] = [venue] if approval != "off" else []
    return payloads


# ----------------------------------------------------------------- the Library

LIB_HARNESS = """
const document = {querySelector: () => null};   // util's $ is real; there is just no page
__UTILSRC__
const scrollTo = () => {};
const getJSON = async () => ({});
const D = {stages: []};          // the Desk's strategy list; the library header reads its totals
__LIB__
Object.assign(L, __STATE__);
const out = {grid: null, detail: null};
try { out.grid = paintLibraryHTML(); } catch (e){ out.grid = "THREW: " + e.message; }
L.item = __ITEM__;
try { out.detail = libDetail(); } catch (e){ out.detail = "THREW: " + e.message; }
// the pure extractors and the schematic chooser, exercised directly
try {
  out.fn = {schem: {
      profile: schematicKey({family: "volume-orderflow", cluster: "Volume profile", name: "Value Area"}),
      oscillator: schematicKey({family: "momentum", name: "RSI"}),
      bands: schematicKey({family: "volatility", name: "Bollinger Bands"}),
      trend: schematicKey({family: "trend", name: "EMA Crossover"}),
      structure: schematicKey({family: "market-structure", name: "1-2-3 Reversal"}),
      glyph: schematicKey({family: "zzz-nope", name: "mystery"})}};
  const sec = {text: "The **Swing Length** (default 5) pins the pivot. The band holds 70% of volume with a close-based break.", bullets: []};
  out.fn.chips = sectionChips(sec);
  out.fn.take = sectionTakeaway(sec);
  out.fn.schemHasTitle = schematic("profile").indexOf("<title>") >= 0 && schematic("profile").indexOf("<desc>") >= 0;
} catch (e){ out.fn = "THREW: " + e.message; }
console.log(JSON.stringify(out));
"""


def library_source() -> str:
    src = module("library")
    src = src[:src.index("document.addEventListener")]
    # paintLibrary writes to the document; the HTML it builds is what is under test
    src = src.replace('function paintLibrary(force){\n  const el = $("#library");\n  if (!el) return;',
                      "function paintLibraryHTML(){")
    src = src.replace("  if (!L.data && !L.loading && !L.err) libLoad();\n", "")
    src = src.replace("""  if (force) el._h = null;
  if (setHTML(el, html)){
    const q = $("#libq");
    if (q && L.focusQ){ q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
  }
}""", "  return html;\n}")
    return src


def render_library(state, item, tmp_path) -> dict:
    src = (LIB_HARNESS.replace("__LIB__", library_source())
                      .replace("__STATE__", json.dumps(state))
                      .replace("__ITEM__", json.dumps(item))
                      .replace("__UTILSRC__", module("util")))
    f = tmp_path / "lib.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, f"the Library's render crashed:\n{r.stderr}"
    return json.loads(r.stdout)


@pytest.fixture
def lib_payloads():
    from dashboard import library
    if not library.available():
        pytest.skip("library/ is not installed in this checkout")
    return {
        "state": {"kind": "indicators", "q": "", "family": None, "sort": "popular",
                  "limit": 36, "about": library.summary(), "data": library.search(limit=6)},
        "item": {"kind": "concepts", **library.get("concepts", "value-area")},
    }


def test_the_library_renders_real_items(lib_payloads, tmp_path):
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    for k, html in out.items():
        assert not str(html).startswith("THREW:"), f"{k}: {html}"
    assert "Relevant" in out["grid"]
    assert "Indicators" in out["grid"] and "Concepts" in out["grid"]


def test_a_family_slug_is_never_shown_raw(lib_payloads, tmp_path):
    """Nobody reads "volume-orderflow"."""
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    assert ">volume-orderflow<" not in out["grid"]        # never as the label
    assert 'data-libfam="volume-orderflow"' in out["grid"]  # still the value sent back
    assert "Volume &amp; Flow" in out["grid"]               # as people read it


def test_the_library_never_calls_these_strategies(lib_payloads, tmp_path):
    """You cannot trade VWAP. Calling the Library strategies would fill step 2 with rows
    that cannot be backtested."""
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    assert "None is tradeable on its own" in out["grid"]      # in the tab's hover term
    assert "ready-made tools your agent can wire into a strategy" in out["grid"]
    assert 'class="tipterm"' in out["grid"] and "libintro" not in out["grid"]


def test_every_row_credits_luxalgo_and_the_page_links_back(lib_payloads, tmp_path):
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    assert "LuxAlgo" in out["grid"]
    assert "luxalgo.com/library" in out["grid"]
    assert "library/LICENSE" in out["grid"]


def test_an_item_says_what_to_ask_claude_for(lib_payloads, tmp_path):
    """The Library cannot build anything itself; the one useful action is the sentence to
    say in the chat."""
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    assert "Ask your agent for it in the chat" in out["detail"]
    assert "Build me a strategy that uses Value Area" in out["detail"]
    assert "data-libask=" in out["detail"]


def test_an_items_article_is_rendered_not_dumped(lib_payloads, tmp_path):
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    assert "<h1>Value Area</h1>" in out["detail"]
    assert "<pre>" in out["detail"]            # the calculation block
    assert "## What is a" not in out["detail"]  # not raw markdown


def test_an_items_licence_travels_with_it(lib_payloads, tmp_path):
    from dashboard import library
    item = {"kind": "indicators", **library.get("indicators", "1-2-3-reversal")}
    out = render_library({**lib_payloads["state"], "kind": "indicators"}, item, tmp_path)
    assert "CC BY-NC-SA 4.0" in out["detail"]
    assert "not from the code" in out["detail"]


def test_the_glance_extractors_only_use_the_articles_own_words(lib_payloads, tmp_path):
    """"How it reads" is a takeaway plus chips, both lifted from the article - the chips from
    its bold terms, defaults and numbers, never invented, and each short."""
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    fn = out["fn"]
    assert not isinstance(fn, str), fn       # the extractors did not throw
    chips = fn["chips"]
    assert 1 <= len(chips) <= 3
    assert all(len(c.split(" ")) <= 8 for c in chips)
    assert any("Swing Length" in c and "5" in c for c in chips)   # bold term + its default
    assert any("70%" in c for c in chips)                         # a number with context
    joined = " ".join(chips).lower()
    for token in joined.replace("%", " ").split():
        assert token in "the swing length default 5 pins the pivot the band holds 70 of volume with a close-based break"
    assert fn["take"] and fn["take"].endswith(".") and len(fn["take"]) <= 121


def test_the_schematic_is_chosen_by_family_and_is_marked_as_an_illustration(lib_payloads, tmp_path):
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    schem = out["fn"]["schem"]
    assert schem["profile"] == "profile"        # value area -> a volume-profile diagram
    assert schem["oscillator"] == "oscillator"
    assert schem["bands"] == "bands"
    assert schem["trend"] == "trend"
    assert schem["structure"] == "structure"
    assert schem["glyph"] == "glyph"            # a family with no schematic gets the default
    assert out["fn"]["schemHasTitle"]           # title + desc, so it is not read as real data
    # review step 4: the generic schematic is no longer drawn in the detail (real image when present,
    # else nothing), so a concept hero carries no illustration figure
    assert 'class="lheromedia schem"' not in out["detail"]
    assert "not real data" not in out["detail"]


def test_the_radial_relationship_map_is_cut(lib_payloads, tmp_path):
    """Review step 4 (Library): the radial relationship map is a decorative graph, not a tool, so it is
    cut from the detail. A concept keeps the real implementations it links to as thumbnails."""
    from dashboard import library
    item = {"kind": "indicators", **library.get("indicators", "1-2-3-reversal")}
    out = render_library({**lib_payloads["state"], "kind": "indicators"}, item, tmp_path)
    d = out["detail"]
    assert 'class="relmap"' not in d and "How it connects" not in d   # the radial map is gone
    # a concept detail still shows where it is used (real implementation thumbnails)
    cstate = {**lib_payloads["state"], "kind": "concepts"}
    citem = {"kind": "concepts", **library.get("concepts", "value-area")}
    cd = render_library(cstate, citem, tmp_path)["detail"]
    assert "Where it is used" in cd or "No article ships" in cd


def test_an_empty_search_teaches_instead_of_going_blank(lib_payloads, tmp_path):
    state = {**lib_payloads["state"], "q": "zzzznothing",
             "data": {"kind": "indicators", "total": 0, "offset": 0, "items": []}}
    out = render_library(state, lib_payloads["item"], tmp_path)
    assert "Nothing matches" in out["grid"]
    assert "or just ask your agent" in out["grid"]


def test_the_tail_is_reachable_without_showing_all_of_it(lib_payloads, tmp_path):
    """1,657 rows at once is noise. The count says how many are left."""
    out = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)
    assert "Show more" in out["grid"]
    assert "left)" in out["grid"]


# ----------------------------------------------------------------- your profile

PROF_HARNESS = """
const document = {querySelector: () => null};
__UTILSRC__
const RULE_ROWS = __RULES__;
const conns = () => __CONNS__;
__PROF__
Object.assign(P, {data: __DATA__});
try { console.log(JSON.stringify({html: paintProfileHTML()})); }
catch (e){ console.log(JSON.stringify({html: "THREW: " + e.message})); }
"""


def profile_source() -> str:
    src = module("profile")
    src = src[:src.index("document.addEventListener")]
    src = src.replace('function paintProfile(force){\n  const el = $("#profile");\n  if (!el) return;',
                      "function paintProfileHTML(){")
    src = src.replace("  if (!P.data && !P.loading && !P.err) profLoad();\n", "")
    src = src.replace("  if (force) el._h = null;\n  setHTML(el, html);\n}", "  return html;\n}")
    return src


def rule_rows() -> str:
    src = module("desk")
    i = src.index("const RULE_ROWS = [")
    return src[src.index("[", i):src.index("];", i) + 1]


def render_profile(data, tmp_path, connections=({"name": "demo"},)) -> str:
    src = (PROF_HARNESS.replace("__PROF__", profile_source())
                       .replace("__RULES__", rule_rows())
                       .replace("__CONNS__", json.dumps(list(connections)))
                       .replace("__DATA__", json.dumps(data))
                       .replace("__UTILSRC__", module("util")))
    f = tmp_path / "prof.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, f"the profile render crashed:\n{r.stderr}"
    return json.loads(r.stdout)["html"]


def test_the_profile_shows_the_same_six_questions_the_chat_asks(strat_home, tmp_path):
    from dashboard import state
    html = render_profile(state.onboarding(), tmp_path)
    assert not html.startswith("THREW:"), html
    for q in state.ONBOARDING:
        assert q["ask"] in html, q["key"]
        assert q["why"] in html, q["key"]


def test_limits_stay_editable_on_the_profile_until_an_account_is_connected(strat_home, tmp_path):
    """The limits editor on Connections belongs to a connected account. With none, a link there
    is a dead end, so the Profile keeps the inputs (saveMoney still confirms a loosening)."""
    from dashboard import state
    none = render_profile(state.onboarding(), tmp_path, connections=())
    for key in ("risk_per_trade_usd", "max_total_loss_usd"):
        assert f'data-profmoney="{key}"' in none, key
    assert "Set your limits on Connections" not in none
    one = render_profile(state.onboarding(), tmp_path)
    assert "data-profmoney" not in one
    assert "Set your limits on Connections" in one


def test_an_unanswered_question_is_marked_and_counted(strat_home, tmp_path):
    from dashboard import state
    html = render_profile(state.onboarding(), tmp_path)
    assert "6 still unanswered" in html
    assert "not answered" in html
    assert "never re-asks something you have already told it" in html


def test_an_answer_given_in_the_chat_shows_up_here(strat_home, tmp_path):
    """The requirement in one test: answered in the chat, visible on the dashboard."""
    from dashboard import state
    state.answer("experience", "none")
    state.answer("trader_type", "swing")
    html = render_profile(state.onboarding(), tmp_path)
    assert 'data-prof="experience" data-val="none" aria-pressed="true"' in html
    assert 'data-val="swing" aria-pressed="true"' in html
    # the "from your chat" pill was removed: it was a static per-question flag, not real
    # provenance (nothing records where an answer was actually given), so it is gone
    assert "from your chat" not in html
    assert "2 still unanswered" not in html  # four left, not two


def test_the_money_questions_link_to_the_connections_limits(strat_home, tmp_path):
    """Review step 4 (Profile): the risk-per-trade and loss-floor inputs are not edited here (that
    would be a second editor that can disagree with the one on Connections). The Profile shows the
    current value and links to the Connections limits, where the loosen confirm lives."""
    from dashboard import state
    state.answer("max_total_loss_usd", 250)
    html = render_profile(state.onboarding(), tmp_path)
    assert 'data-profmoney="max_total_loss_usd"' not in html        # not edited here any more
    assert "$250" in html                                           # the current value is shown
    assert 'data-view="connections"' in html and "Set your limits on Connections" in html


def test_the_pass_rules_link_to_the_desk(strat_home, tmp_path):
    """Review step 4 (Profile): the pass-rules editor was a duplicate of the Desk step 2 editor, so the
    Profile links to the Desk instead of editing them here."""
    from dashboard import state
    html = render_profile(state.onboarding(), tmp_path)
    assert 'data-rule="sharpe_min"' not in html                     # no duplicate editor here
    assert 'data-view="desk"' in html and "Set the pass rules on the Desk" in html


def test_the_venues_link_to_connections(strat_home, tmp_path):
    """Review step 4 (Profile): the venues wish-list is merged into Connections, where a venue is
    actually connected; the Profile shows the chosen venues and links there."""
    from dashboard import state
    state.answer("venues", ["binance", "fortell"])
    html = render_profile(state.onboarding(), tmp_path)
    assert "Binance" in html and "Fortell" in html                  # the chosen venues are shown
    assert "Add a venue on Connections" in html and 'data-view="connections"' in html


def test_a_venues_answer_is_escaped_not_run(strat_home, tmp_path):
    """Profile answers can be written from the CLI (profile --set), so a planted value must render as
    text, never as HTML, on the one page where only the user may loosen limits or switch trading on."""
    from dashboard import state
    # plant the value straight into the file the way a CLI write (or a tampered file) could, bypassing
    # the answer() validator, so the test proves the RENDER escapes it rather than the writer
    state.write_json("profile.json", {"venues": ["<img src=x onerror=alert(1)>"], "answered": ["venues"]})
    html = render_profile(state.onboarding(), tmp_path)
    assert "<img src=x onerror=alert(1)>" not in html               # never raw markup
    assert "&lt;img src=x onerror=alert(1)&gt;" in html             # shown as escaped text


def test_the_page_says_the_answers_never_leave_the_machine(strat_home, tmp_path):
    from dashboard import state
    html = render_profile(state.onboarding(), tmp_path)
    assert "Nothing here is sent anywhere" in html


# ----------------------------------------------------------------- the address bar

HASH_HARNESS = """
const S = {view: "desk", sel: null, idea: null};
const D = {step: 0};
const L = {kind: "indicators", item: null};
const LIB_KINDS = [["indicators"], ["concepts"], ["repos"]];
const T = {sub: "overview"};
const setPane = () => {};
const libOpen = () => {};
const location = {hash: ""};
const DET = {kind: null, strategy: "", symbol: "", n: null};
const openDetail = (kind, strategy, key) => {
  DET.kind = kind; DET.strategy = strategy;
  if (kind === "paper") DET.symbol = String(key || "").toUpperCase(); else DET.n = key == null ? null : +key;
};
const closeDetail = () => { DET.kind = null; };
const history = {replaceState: (a, b, h) => { location.hash = h.replace(/^#?/, "#"); }};
const decodeURIComponent_ = decodeURIComponent;
__HASH__
const out = [];
for (const view of ["desk", "library", "profile", "trading"]) {
  S.view = view;
  if (view === "desk") D.step = 2;
  writeHash();
  const written = location.hash;
  // forget everything, then read the address back
  S.view = null; D.step = 0;
  readHash();
  out.push([view, written, S.view, D.step]);
}
// a detail page is a place: the address has to bring it back, not the step behind it
S.view = "desk"; D.step = 1; openDetail("bt", "a-real-one", 3);
writeHash();
const btHash = location.hash;
closeDetail(); D.step = 0;
readHash();
out.push(["detail/bt", btHash, DET.kind + "/" + DET.strategy + "/" + DET.n, D.step]);
D.step = 2; openDetail("paper", "a-real-one", "BTCUSDT");
writeHash();
const pHash = location.hash;
closeDetail();
readHash();
out.push(["detail/paper", pHash, DET.kind + "/" + DET.strategy + "/" + DET.symbol, D.step]);
closeDetail();
S.view = "library";
for (const kind of LIB_KINDS.map(k => k[0])) {
  L.kind = kind;
  writeHash();
  const written = location.hash;
  L.kind = null;
  readHash();
  out.push(["library/" + kind, written, S.view, L.kind]);
}
console.log(JSON.stringify(out));
"""


def hash_source() -> str:
    src = module("app")
    w = src.index("function writeHash(){")
    r = src.index("function readHash(){")
    return src[w:src.index("\n}", w) + 2] + "\n" + src[r:src.index("\n}", r) + 2]


def test_every_view_survives_a_reload(tmp_path):
    """writeHash used to fall through for anything it did not know about, so opening the
    Desk rewrote the address to another view and the next reload landed there instead. The
    Desk could be reached and never returned to."""
    f = tmp_path / "hash.js"
    f.write_text(HASH_HARNESS.replace("__HASH__", hash_source()))
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rows = json.loads(r.stdout)
    for view, written, got, step in rows:
        if view == "detail/bt":
            # the classic step number is gone from the address; the detail still round-trips
            assert written == "#desk/bt/a-real-one/3", written
            assert got == "bt/a-real-one/3"
            continue
        if view == "detail/paper":
            assert written == "#desk/paper/a-real-one/BTCUSDT", written
            assert got == "paper/a-real-one/BTCUSDT"
            continue
        if view.startswith("library/"):
            # the router knew two library kinds while the address bar wrote three, so the
            # Repos tab came back as Indicators on every reload
            assert "library/" + str(step) == view, f"{view} wrote {written}, came back {step}"
            continue
        assert got == view, f"{view} wrote {written} and came back as {got}"
    # the Desk has no step view any more, so it writes a plain #desk and returns there
    desk = next(x for x in rows if x[0] == "desk")
    assert desk[1] == "#desk" and desk[2] == "desk"


def test_the_nav_is_the_four_the_design_has():
    """Signals and Ideas are gone. The old three-column screen and the ideas tab were the
    architecture this replaces, so leaving them in the rail left two products in one page.

    Connections joined them: it is where you hand the thing your money, which is not a tab
    under Trading. Trading itself is out of the rail for now -- #trading still answers, and
    the kill switch and approvals ride the bar on every screen."""
    html = PAGE.read_text() + "".join(f.read_text() for f in sorted(STATIC.glob("*.js")))
    views = sorted(set(re.findall(r'data-view="([a-z]+)"', html)))
    # item 3: Overview and Desk are two rail pages (Overview first), replacing the single Desk item
    assert views == ["connections", "desk", "library", "overview", "positions", "profile"]
    assert 'id="v-active"' not in html and 'id="v-ideas"' not in html
    assert "paintWatch" not in html and "paintIdeas" not in html


def test_nothing_in_a_scrolling_pane_is_allowed_to_shrink():
    """The panes are flex columns inside a viewport-bounded main. Without this the four-step
    strip collapses to a line on any step tall enough to overflow -- it is the most
    compressible thing on the page, so it goes first, and only on the tall steps."""
    assert "#desk > *,#library > *,#profile > *{flex:0 0 auto}" in PAGE.read_text()


def test_an_indicator_card_credits_it_and_has_one_labelled_action(lib_payloads, tmp_path):
    """Review step 4 (Library): the card credits who made it, but the date is cut (not what you pick a
    tool by), the whole card is the link (no separate "View indicator" button), and the one action is
    labelled "Ask my agent", not a bare "+"."""
    grid = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)["grid"]
    assert 'class="indcard"' in grid and 'role="button"' in grid     # the whole card is clickable
    assert '<span class="lux">LuxAlgo</span>' in grid
    assert not re.search(r"<span>[A-Z][a-z]{2} \d{1,2}, \d{4}</span>", grid), "the date should be cut"
    assert "View indicator" not in grid                              # no separate button; the card opens it
    assert 'class="addbtn"' in grid and "Ask my agent" in grid       # the one action, labelled


def test_a_concept_card_says_how_many_tools_use_it(lib_payloads, tmp_path):
    state = {**lib_payloads["state"], "kind": "concepts"}
    from dashboard import library
    state["data"] = library.search(kind="concepts", limit=6)
    grid = render_library(state, lib_payloads["item"], tmp_path)["grid"]
    assert 'class="concard"' in grid
    assert "implementation" in grid or "Reference entry" in grid
    assert "thumb" not in grid                # a picture of an idea is decoration


def test_every_family_is_offered_and_empty_ones_are_dimmed(lib_payloads, tmp_path):
    """Somebody looking for Wyckoff should see that it exists and is empty, rather than
    wonder whether they searched it wrong."""
    grid = render_library(lib_payloads["state"], lib_payloads["item"], tmp_path)["grid"]
    assert 'data-libfam=""' in grid and ">All<" in grid
    assert "Wyckoff" in grid and "SMC / ICT" in grid
    assert 'class="n"' in grid                # each chip carries its count


def test_every_icon_in_a_card_is_sized_and_stroked():
    """An svg with no size and no fill is a black triangle the height of the card: the
    browser defaults to filling it and scaling it to whatever room there is."""
    css = PAGE.read_text()
    rule = re.search(r"\.indcard svg,\.concard svg\{([^}]*)\}", css)
    assert rule, "no sizing rule for icons inside cards"
    for need in ("width:14px", "height:14px", "fill:none", "stroke:currentColor"):
        assert need in rule.group(1), need


def test_concepts_get_their_own_family_counts(lib_payloads, tmp_path):
    """A family can be full of indicators and empty of concepts, so the chips cannot share
    one set of counts."""
    from dashboard import library
    state = {**lib_payloads["state"], "kind": "concepts",
             "data": library.search(kind="concepts", limit=6)}
    grid = render_library(state, lib_payloads["item"], tmp_path)["grid"]
    # the Implementations filter is cut (review step 4); the per-card foot still says how many tools use
    # a concept, and the concept family counts are their own
    assert "data-libimpl" not in grid and ">Implementations<" not in grid
    assert "Relevant" not in grid                     # sorting by chart-adds means nothing here
    assert "implementation" in grid or "Reference entry" in grid   # the per-card usage count stays


def test_the_desk_and_the_library_use_the_width_they_are_given():
    """Both are made of rows and a grid, and both read worse broken in half. Only the
    profile is capped, because a form is read rather than scanned."""
    css = PAGE.read_text()
    for pane in ("#desk", "#library"):
        rule = re.search(re.escape(pane) + r"\{([^}]*)\}", css).group(1)
        assert "max-width" not in rule, f"{pane} is capped: {rule}"
    assert "max-width:720px" in re.search(r"#profile\{([^}]*)\}", css).group(1)


def test_a_repo_card_says_what_it_is_and_why_it_is_here(lib_payloads, tmp_path):
    """Two sentences, because a link and a name is a bookmark: what the project is, and
    what it is worth to somebody building a strategy in this tool."""
    from dashboard import library
    state = {**lib_payloads["state"], "kind": "repos",
             "data": library.search(kind="repos", limit=6)}
    grid = render_library(state, lib_payloads["item"], tmp_path)["grid"]
    assert 'class="repocard"' in grid
    assert 'class="reposays"' in grid and 'class="repowhy"' in grid
    assert 'href="https://github.com/' in grid
    assert 'rel="noopener noreferrer"' in grid         # a link out, opened safely
    assert 'class="addbtn"' in grid                    # and the sentence to hand Claude
    assert "Repos" in grid                             # the fourth segment


def test_a_desk_that_could_not_be_read_says_so(payloads, tmp_path):
    """Otherwise a server that stopped answering looks exactly like a desk with nothing on
    it, and the user is told to describe their first strategy."""
    out = render(**{**payloads, "stages": None}, tmp_path=tmp_path, error="server answered 500")
    assert "Could not read the Desk" in out["error"]
    assert "server answered 500" in out["error"]
    assert "Nothing has been changed" in out["error"]


# ── the detail pages: a row, opened ──────────────────────────────────────────────────


def test_the_backtest_detail_shows_what_the_row_cannot(payloads, details, tmp_path):
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert not bt.startswith("THREW:"), bt
    assert ">Desk<" in bt                                 # the way back to the Desk
    assert "Worth running" in bt or "Not worth running yet" in bt   # the verdict line
    assert "Steadiness (Sharpe)" in bt and "Max drawdown" in bt and "Win rate" in bt  # the tiles
    assert "Equity curve" in bt and '<svg class="chart"' in bt      # the curve with the untuned band
    assert "Tuned vs untuned" in bt                       # the out-of-sample split
    assert "How trades closed" in bt and "Trade list" in bt         # closed-by breakdown + every trade
    assert "Costs on" in bt or "costs off" in bt          # the honesty chip
    assert "Pass / fail rules" in bt
    assert "Markets compared" in bt and "btv-mksh" in bt   # the Sharpe column is its own, not merged


def test_the_backtest_detail_judges_a_run_by_the_rules_it_was_judged_on(payloads, details, tmp_path):
    """A rule moved last week did not judge a run made last month. The thresholds come from
    the run record, so an old run never reports against today's numbers."""
    details["bt_detail"]["data"]["rules"] = {"sharpe_min": 2.5, "max_drawdown_pct": 4.0,
                                             "trades_min": 500, "profit_factor_min": 3.0}
    payloads["runs"]["rules"] = {"sharpe_min": 0.1, "max_drawdown_pct": 99.0,
                                 "trades_min": 1, "profit_factor_min": 0.1}
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert "want ≥ 2.5" in bt and "limit 4%" in bt   # the run record's own thresholds


def test_a_run_made_before_trades_were_kept_says_so(payloads, details, tmp_path):
    """Old runs in runs.jsonl have no trades and no curve. That is a different thing from a
    strategy that took none, and the page must not read as the second."""
    details["bt_detail"]["data"].pop("trades")
    details["bt_detail"]["data"]["equity_curve"] = []
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert "before curves were kept" in bt
    assert "trade list was not kept" in bt


def paper_set(details, payloads, **over):
    """A deep copy of the detail fixtures with the paper track overridden, so one state's
    test cannot leak into another's."""
    d = copy.deepcopy(details)
    d["paper_detail"]["data"].update(over)
    return d, copy.deepcopy(payloads)


def test_the_paper_detail_reads_like_the_backtest_page(payloads, details, tmp_path):
    """The paper page is the backtest page's twin now: the same header banner, chip row, six
    tiles, and the two-column comparison, so the two read as one system."""
    d, pl = paper_set(details, payloads, fee_bps=4, slippage_bps=2,
                      costs={"venue": "binanceusdm", "fee_bps": 4, "slippage_bps": 2,
                             "from": {"fee_bps": "binanceusdm, taker", "slippage_bps": "binanceusdm, typical"},
                             "assumed": False, "says": "binanceusdm taker fee and typical slippage."},
                      data_source="binance")
    d["paper_detail"]["data"]["metrics"] = {**d["paper_detail"]["data"]["metrics"],
                                            "final_equity": 10640.0, "win_rate": 0.57,
                                            "profit_factor": 1.3, "avg_r": 0.4}
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert not p.startswith("THREW:"), p
    assert ">Desk<" in p                                     # the way back to the Desk
    # 1 · the shared header banner with the one answer, and the strategy link + market
    assert 'class="btv-head"' in p and 'class="btv-verdict' in p
    assert 'class="stratlink"' in p and 'class="btv-sym">BTC · 1h' in p
    # 2 · the chip row, honesty first
    assert 'class="btv-chips"' in p and "Costs on" in p
    assert "fee 4 bps · slippage 2 bps" in p and "on paper since" in p
    # 3 · the same six tiles, each against the backtest's own number
    assert 'class="btv-tiles"' in p
    for label in ("Return", "Max drawdown", "Steadiness (Sharpe)", "Profit factor", "Trades", "Win rate"):
        assert f">{label}</div>" in p, label
    assert "on $10,000, now" in p                            # Return shows equity, not a $ vs backtest
    # 4 · what it holds now, and the readiness checklist (no button of its own here)
    assert "Holding right now" in p and "Last closed trade" in p
    assert "Ready to trade?" in p and "Run long enough" in p and "Making money on paper" in p
    # 5 · equity curve, backtest-page style
    assert "Equity curve" in p and 'class="chartwrap"' in p
    # 6 · the two-column comparison, in the Tuned-vs-untuned style
    assert "Paper vs backtest" in p
    assert "dcard btv-split" in p
    assert "Trades a week" in p
    # 7 · the fills table, in the backtest trade-table style, costs said once
    assert "Every paper trade" in p and 'class="btv-trades"' in p
    assert "each fill is charged 4 bps fee + 2 bps slippage a side" in p
    assert p.count("slippage a side") == 1                   # the costs are said once, not per row
    # 8 · the slim row naming the backtest it is the forward test of
    assert "Forward test of" in p and "try #2" in p and "See the backtest" in p
    # exactly one Go live button on the whole page
    assert p.count("data-golive=") == 1


def test_the_paper_detail_waits_rather_than_inventing_numbers(payloads, details, tmp_path):
    """Before 50 candles the track has no metrics at all. Five dashes and a drawn curve
    would both be claims; the page says what it is waiting for instead."""
    d = details["paper_detail"]["data"]
    d["metrics"], d["trades"], d["equity_curve"], d["closed"] = None, None, [], []
    d["bars"], d["bars_need"], d["timeframe"] = 11, 50, "4h"
    d["says"] = "Started yesterday. Too early to say anything yet."
    p = render(**payloads, **details, tmp_path=tmp_path)["paper_detail"]
    assert not p.startswith("THREW:"), p
    assert "Too early to say" in p                        # the one answer in the banner
    assert "11 of 50 candles so far." in p               # the reason, not the title said again
    assert "Too early to say anything yet." not in p
    assert "11 / 50 candles" in p
    assert "about 7 more days" in p                      # 39 candles x 4 hours
    assert "Nothing to compare yet" in p
    assert p.count("data-golive=") == 1                  # still exactly one Go live button


def test_a_paper_track_longer_than_the_price_history_says_where_it_starts(payloads, details, tmp_path):
    d = details["paper_detail"]["data"]
    d["complete"] = False
    d["from_ts"] = (d["since"] + 86_400 * 5) * 1000
    p = render(**payloads, **details, tmp_path=tmp_path)["paper_detail"]
    assert "part of the run" in p
    assert "no price history on hand" in p


def test_paper_ready_shows_one_enabled_go_live_in_the_banner(payloads, details, tmp_path):
    """Ready means a single, enabled Go live button -- in the banner, nowhere else."""
    d, pl = paper_set(details, payloads,
                      readiness={"ready": True, "says": "Ready for real money.", "days": 60,
                                 "days_need": 30, "trades": 60, "trades_need": 43, "profit_need": 0})
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "Ready for real money" in p
    assert p.count("data-golive=") == 1
    assert 'data-golive="a-real-one|BTCUSDT"' in p
    assert "disabled>Go live" not in p                       # the one button is enabled


def test_paper_already_live_keeps_the_control_and_drops_the_button(payloads, details, tmp_path):
    """When it is already live the page says so and offers no Go live button at all."""
    d, pl = paper_set(details, payloads, also_live_on=["demo"])
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "Live on demo" in p and 'data-step="3"' in p and "See live" in p
    assert "Paper keeps running here as the control." in p
    assert p.count("data-golive=") == 0                      # no Go live button when already live


def test_paper_losing_reads_behind_the_backtest(payloads, details, tmp_path):
    """A paper run in the red leads with the honest headline, not the readiness gate."""
    d, pl = paper_set(details, payloads)
    d["paper_detail"]["data"]["metrics"] = {**d["paper_detail"]["data"]["metrics"], "return_pct": -8.2}
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "Behind the backtest" in p
    assert 'class="btv-verdict bad"' in p


def test_paper_drifting_reads_from_the_win_rate_gap(payloads, details, tmp_path):
    """A wide win-rate gap with a positive return is drift, not failure."""
    d, pl = paper_set(details, payloads)
    d["paper_detail"]["data"]["metrics"] = {**d["paper_detail"]["data"]["metrics"],
                                            "return_pct": 2.0, "win_rate": 0.30}
    pl["runs"]["runs"][-1]["metrics"]["win_rate"] = 0.60
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "Drifting from the backtest" in p
    assert 'class="btv-verdict warn"' in p


def test_paper_with_no_costs_charged_warns_everywhere_it_matters(payloads, details, tmp_path):
    """A costless forward test is the best case, not the likely one: the chip warns and the
    fills row says so."""
    d, pl = paper_set(details, payloads, fee_bps=0, slippage_bps=0, costs={})
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "no costs charged" in p
    assert "no costs charged on this run" in p


def test_paper_with_no_backtest_says_so_without_inventing_one(payloads, details, tmp_path):
    """No saved run means the comparison, the tiles and the slim row all say there is nothing
    to compare, rather than borrowing another run's numbers."""
    d, pl = paper_set(details, payloads)
    pl["runs"]["runs"] = []                                  # the Desk has no runs for this strategy
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "No backtest on record for this strategy" in p    # the slim row
    assert "No backtest on record to compare with." in p     # the comparison card
    assert "no backtest" in p                                # a tile sub-line


def test_paper_against_a_backtest_on_another_market_names_it(payloads, details, tmp_path):
    """When the only saved run is on a different market, the comparison says which, and does
    not pretend it is like for like."""
    d, pl = paper_set(details, payloads)
    for r in pl["runs"]["runs"]:
        r["symbols"] = ["ETHUSDT"]
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "No backtest on" in p and "ETHUSDT" in p
    assert "like-for-like" in p


def test_paper_with_no_closed_trades_shows_an_empty_fills_table(payloads, details, tmp_path):
    d, pl = paper_set(details, payloads, closed=[])
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "No trade has opened and closed yet." in p
    assert "Every paper trade" in p


def test_paper_warming_up_with_trades_does_not_say_there_were_none(payloads, details, tmp_path):
    """Trades can close before there are enough candles to score. The list is kept back until
    then, and the page must say so instead of claiming nothing has closed."""
    d, pl = paper_set(details, payloads, metrics=None, trades=2, closed=[], equity_curve=[],
                      bars=10, bars_need=50)
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "2 trades so far." in p and "listed once 50 candles have passed" in p
    assert "No trade has opened and closed yet." not in p


def test_paper_equity_starts_at_the_practice_amount(payloads, details, tmp_path):
    """The curve's first point is already one candle in, so it is not the starting amount."""
    ts = 1_700_000_000_000
    d, pl = paper_set(details, payloads, equity_curve=[[ts, 10_035], [ts + 3_600_000, 10_200]])
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "$10,000 start" in p and "$10,035 start" not in p


def test_paper_trades_name_every_exit_in_plain_words(payloads, details, tmp_path):
    d, pl = paper_set(details, payloads)
    d["paper_detail"]["data"]["closed"][-1]["exit_reason"] = "trailing_stop"
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "trailing stop" in p and "trailing_stop" not in p
    assert '<td class="mut" title="' in p                  # the opening time stays, as the date's hover


def test_paper_does_not_claim_no_costs_when_the_run_never_recorded_them(payloads, details, tmp_path):
    d, pl = paper_set(details, payloads)
    for r in pl["runs"]["runs"]:
        r.pop("costs", None)
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert "costs not recorded" in p


def test_paper_errored_track_says_it_plainly(payloads, details, tmp_path):
    """A track the server could not build is a one-line message, not a crash or a blank."""
    d = copy.deepcopy(details)
    d["paper_detail"]["data"] = {"strategy": "a-real-one", "symbol": "BTCUSDT",
                                 "error": "price source is unreachable"}
    p = render(**payloads, **d, tmp_path=tmp_path)["paper_detail"]
    assert not p.startswith("THREW:"), p
    assert "Could not read this paper track" in p and "price source is unreachable" in p


def test_paper_detail_never_prints_a_number_three_times(payloads, details, tmp_path):
    """The old page showed profit and win rate three times each. The redesign shows each paper
    headline once in the tiles; the comparison column is the one allowed echo."""
    d, pl = paper_set(details, payloads, fee_bps=4, slippage_bps=2)
    d["paper_detail"]["data"]["metrics"] = {**d["paper_detail"]["data"]["metrics"],
                                            "win_rate": 0.57, "profit_factor": 1.3,
                                            "avg_r": 0.4, "final_equity": 10640.0}
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    # win rate 57.0% appears in its tile and once more in the comparison column: at most twice
    assert p.count("57.0%") <= 2
    # the paper return headline (6.4%) shows once; the backtest return is not echoed as a $ line
    assert p.count(">6.4%<") <= 2


# ------------------------------------------------- a strategy that is not ready asks first

NOT_READY_HARNESS = """
const document = {querySelector: () => null};
__UTILSRC__
const log = [];
let dialog = null, calls = [];
const conns = () => [{name: "fortell-eval", testnet: false}];
const askConfirm = d => { dialog = d; };
const getJSON = async u => { log.push(["load", u]); return {stages: [], paper: [], deployments: []}; };
const loadState = async () => {};
const S = {data: null, offset: 0}; const scrollTo = () => {};
let replies = [];
const post = async (path, body) => {
  calls.push(body);
  const r = replies.shift();
  if (r) { const e = new Error(r.error); e.data = r; throw e; }
  return {promoted: {}};
};
__DESK__
(async () => {
  const notReady = {error: "x is not ready", not_ready: true, missing: {days: 30, trades: 18}};
  replies = [notReady];
  const asked = await tradeLive("x", "ETHUSDT", "fortell-eval", false);
  const first = {asked, dialog, calls: calls.slice()};
  dialog.onOk(); await new Promise(r => setTimeout(r, 10));
  // a plain refusal is still an error, and never opens the dialog
  dialog = null; replies = [{error: "no such venue"}];
  let thrown = null;
  try { await tradeLive("x", "ETHUSDT", "fortell-eval", false); } catch (e) { thrown = e.message; }
  console.log(JSON.stringify({first, calls, thrown, dialogAfterPlain: dialog, log}));
})();
"""


def test_not_ready_asks_in_plain_words_then_goes_anyway_on_yes(tmp_path):
    src = (NOT_READY_HARNESS.replace("__UTILSRC__", module("util"))
           .replace("__DESK__", desk_source()))
    f = tmp_path / "notready.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["first"]["asked"] is True and "anyway" not in out["first"]["calls"][0]
    d = out["first"]["dialog"]
    assert d["danger"] is True and d["ok"] == "Trade it anyway" and d["cancel"] == "Not yet"
    assert "30 more days and 18 more trades" in d["body"]
    assert "--anyway" not in d["body"] and ".py" not in d["body"]
    assert out["calls"][1]["anyway"] is True        # only the yes sends it again
    assert len(out["calls"]) == 3 and "anyway" not in out["calls"][2]   # asking alone sent nothing more
    assert out["thrown"] == "no such venue" and out["dialogAfterPlain"] is None


# ── the strategy page ─────────────────────────────────────────────────────────
# The page is rendered in node against the real /api/strategy payload, the way the Desk's
# own steps are, so a renamed field breaks the test rather than blanking the panel. It reuses
# the Library's schematic and glance helpers, so those are inlined too (its private `sico` is
# renamed to dodge the one name it shares with the strategy module -- separate modules in the
# browser, one scope in this harness).

STRAT_HARNESS = """
const document = {querySelector: () => null, addEventListener: () => {}};
__UTILSRC__
const scrollTo = () => {};
const history = {length: 1, back: () => {}};
const location = {hash: ""};
const S = {data: __PAGE__, offset: 0};
__FMTSRC__
const feedHTML = () => "";
const askConfirm = () => {};
const trading = () => (S.data && S.data.trading) || {};
const conns = () => (S.data && S.data.trading && S.data.trading.connections) || [];
const positions = () => (S.data && S.data.trading && S.data.trading.positions) || [];
const getJSON = async () => ({});
const post = async () => ({});
const writeHash = () => {};
const paint = () => {};
const loadState = async () => {};
const qs = {get: () => null};
const setPane = () => {}, alertOnce = () => {};
const idOf = (a, b) => a + ":" + b;
__TRADING__
__LIBRARY__
__NEWS__
__DESK__
__STRATEGY__
Object.assign(D, __DESK_STATE__);
Object.assign(STRAT, __STRAT_STATE__);
const out = {};
try { out.html = strategyHTML(__STRAT_DATA__); }
catch (e){ out.html = "THREW: " + e.message; }
console.log(JSON.stringify(out));
"""


def strat_library_source() -> str:
    """The Library's pure helpers, without its document listeners. Its private ``sico`` is
    renamed: it is the one identifier it shares with the strategy module, and in this one
    script scope two ``const``s of a name collide (the browser keeps the modules apart)."""
    src = module("library")
    src = src[:src.index("document.addEventListener")]
    return src.replace("const sico =", "const _unused_lib_sico =", 1)


def strategy_source() -> str:
    """The strategy page, without the listener that needs a document."""
    src = module("strategy")
    return src[:src.index("document.addEventListener")]


def news_source() -> str:
    """The news-check module, without its own click listener (no real document here)."""
    src = module("newscheck")
    return src[:src.index("document.addEventListener")]


def render_strategy(strat, deps, paper, state, tmp_path, name="a-real-one", symbol="") -> str:
    src = (STRAT_HARNESS
           .replace("__UTILSRC__", module("util"))
           .replace("__FMTSRC__", fmt_source())
           .replace("__TRADING__", trading_source())
           .replace("__LIBRARY__", strat_library_source())
           .replace("__NEWS__", news_source())
           .replace("__DESK__", desk_source())
           .replace("__STRATEGY__", strategy_source())
           .replace("__PAGE__", json.dumps(state))
           .replace("__DESK_STATE__", json.dumps({"paper": paper, "deps": deps, "stages": []}))
           .replace("__STRAT_STATE__", json.dumps({"name": name, "symbol": symbol}))
           .replace("__STRAT_DATA__", json.dumps(strat)))
    f = tmp_path / "strat.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, f"the strategy page's render crashed:\n{r.stderr}"
    html = json.loads(r.stdout)["html"]
    assert not html.startswith("THREW:"), html
    return html


@pytest.fixture
def strat_info(seeded):
    """The real /api/strategy payload for the seeded strategy, built the way the endpoint
    builds it -- a strategy with two recorded runs and a paper deployment."""
    from dashboard import strategy_page
    return strategy_page.info("a-real-one")


def test_the_strategy_page_renders_with_a_backtest(payloads, strat_info, tmp_path):
    html = render_strategy(strat_info, payloads["deps"], payloads["paper"],
                           payloads["state"], tmp_path)
    assert "a-real-one" in html                              # the hero names it
    assert "Where it runs" in html
    assert 'href="#desk/2/paper/a-real-one/BTCUSDT"' in html  # the paper line opens the paper screen
    assert "Backtest" in html
    assert 'href="#desk/1/bt/a-real-one/2"' in html          # the latest recorded run, linked
    assert "passed" in html
    assert "How it trades" in html
    assert "Recent activity" in html
    assert "For agents" in html
    assert "No backtest saved" not in html                   # it has one


def test_the_strategy_page_renders_without_a_backtest(payloads, strategy_factory, tmp_path):
    """A strategy backtested in bulk outside the dashboard has no recorded run. The page says
    so plainly and never shows an error."""
    from dashboard import strategy_page
    strategy_factory(name="bulk-tested", lookback=50,
                     body="return {'action': 'hold'}", extra_front="tags: [breakout]\n")
    info = strategy_page.info("bulk-tested")
    html = render_strategy(info, [], [], payloads["state"], tmp_path)
    assert "Could not read it" not in html and "THREW" not in html
    assert "No backtest saved in the dashboard yet" in html
    assert "Ask your agent to backtest it" in html
    assert "Breakout" in html                                # the kind, from its tags


def test_the_strategy_page_shows_live_status_per_connection(strat_info, tmp_path):
    """Where it runs lists each exchange the strategy trades on, with its mode, account label
    and whether it is in a trade -- the same facts step 4 shows, read-only here. The live
    venues come from the endpoint's deployments; the live position from the page's state."""
    strat_info = {**strat_info, "deployments": [
        {"strategy": "a-real-one", "symbol": "BTCUSDT", "paper": {"since": 0},
         "live": [{"venue": "Eval 100", "approval": "auto"}], "trading_on": ["Eval 100"],
         "stage": "live"}]}
    paper = [{"strategy": "a-real-one", "symbol": "BTCUSDT", "days": 60, "trades": 41,
              "metrics": {"net_pnl": 640.0, "return_pct": 6.4}}]
    state = {"trading": {"connections": [
        {"name": "Eval 100", "kind": "fortell", "exchange": None, "testnet": False,
         "capital_usd": 100, "account_id": "9XYV", "baseline_equity": 100}],
        "positions": [{"connection": "Eval 100", "symbol": "BTCUSDT",
                       "strategy": "a-real-one", "side": "long"}]}}
    html = render_strategy(strat_info, [], paper, state, tmp_path)
    assert "Auto" in html and "Evaluation" in html
    assert "Eval $100 · #9XYV" in html
    assert "In a trade · long" in html
    assert "60 days · 41 trades" in html                     # the paper line, after costs


def test_a_highlighted_market_is_marked(strat_info, payloads, tmp_path):
    """#strategy/<name>/<symbol> highlights that one market in Where it runs, and nothing else."""
    html = render_strategy(strat_info, payloads["deps"], payloads["paper"],
                           payloads["state"], tmp_path, symbol="BTCUSDT")
    assert '<div class="wrunrow hl">' in html                 # the named market is marked
    assert html.count('class="wrunrow hl"') == 1              # only that one


def test_the_run_picker_is_the_themed_select_not_a_native_one(payloads, details, tmp_path):
    """The backtest detail run picker uses the shared themed .tsel listbox (routed via det.try),
    not a bare native <select>, so it matches the rest of Desk v3."""
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert '<select' not in bt                       # no native picker
    assert 'data-tsel="det.try"' in bt               # the themed one, wired to the det.try route


def test_costs_name_whose_they_are_never_the_price_source(payloads, details, tmp_path):
    """The backtest page names the venue whose costs were charged, warns when they were assumed,
    and guesses nothing for a run from before that was written down."""
    def page(**costs):
        details["bt_detail"]["data"]["data_source"] = "Binance"
        details["bt_detail"]["data"]["costs"] = {"fee_bps": 4, "slippage_bps": 2, **costs}
        return render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    venue = page(venue="fortell", assumed=False, says="SAYS-VENUE",
                 **{"from": {"fee_bps": "fortell, your connected venue", "slippage_bps": "fortell, your connected venue"}})
    assert "fortell costs" in venue and "SAYS-VENUE" in venue and "Costs on" in venue
    guess = page(venue=None, assumed=True, says="SAYS-GUESS",
                 **{"from": {"fee_bps": "assumed", "slippage_bps": "assumed"}})
    assert "Costs assumed" in guess and "SAYS-GUESS" in guess
    free = page(fee_bps=0, slippage_bps=0)
    assert "costs off" in free and "no costs charged" in free and "Costs on" not in free
    typed = page(venue=None, assumed=False, says="SAYS-TYPED",
                 **{"from": {"fee_bps": "--fee-bps", "slippage_bps": "--slippage-bps"}})
    assert "set by you" in typed
    old = page()
    assert "before the venue behind its costs was written down" in old
    assert not any("Binance price source" in x or "Binance costs" in x for x in (venue, guess, typed, old))


def test_the_equity_chart_has_a_hover_crosshair(payloads, details, tmp_path):
    """The equity chart carries its points and a crosshair group so a hover (or arrow keys) can
    read out the date, equity and change from the start."""
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert 'class="chartwrap"' in bt and "data-pts=" in bt
    assert 'class="cx"' in bt and 'class="cx-tip"' in bt
    assert 'tabindex="0"' in bt                              # focusable for keyboard stepping


def test_run_picker_counts_every_fetched_run(payloads, details, tmp_path):
    """The picker and the page content come from one list: the runs fetched with the detail. With
    three runs on record the picker shows "of 3", never a stale count from the Desk's startup load."""
    d = details["bt_detail"]["data"]
    d["_runs"] = [{**d, "n": 1, "verdict": "pass"}, {**d, "n": 2, "verdict": "pass"}, {**d, "n": 3, "verdict": "fail"}]
    details["bt_detail"]["n"] = 3
    d["n"] = 3
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert "of 3" in bt                                   # all three runs in the picker
    assert "data-tsel=\"det.try\"" in bt                  # the themed picker


def test_negative_returns_show_their_minus_sign(payloads, details, tmp_path):
    """A negative return carries its minus sign and never relies on colour alone. Drawdown, a
    magnitude, stays positive."""
    details["bt_detail"]["data"]["metrics"]["return_pct"] = -80.4
    details["bt_detail"]["data"]["metrics"]["max_drawdown_pct"] = 62.0
    bt = render(**payloads, **details, tmp_path=tmp_path)["bt_detail"]
    assert "80.4%" in bt
    i = bt.index("80.4%")
    assert bt[i - 1] in ("−", "-"), "the return is missing its minus sign"
    assert "62.0%" in bt                 # drawdown shown as a positive magnitude


SAVE_MONEY_HARNESS = """
const P = {data: {answers: __ANSWERS__}}, calls = [];
const fmtUsd = v => "$" + v, esc = String;
const profAnswer = (k, v) => calls.push(["saved", k, v]);
const askConfirm = o => calls.push(["asked", o.body]);
const paintProfile = () => {};
__SRC__
saveMoney("__KEY__", "__RAW__");
console.log(JSON.stringify(calls));
"""


def save_money(tmp_path, answers, key, raw):
    src = module("profile")
    src = src[src.index("const LOOSEN = {"):]
    src = src[:src.index("document.addEventListener")]
    f = tmp_path / "save.js"
    f.write_text(SAVE_MONEY_HARNESS.replace("__SRC__", src).replace("__ANSWERS__", json.dumps(answers))
                 .replace("__KEY__", key).replace("__RAW__", raw))
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_loosening_either_money_answer_asks_first_and_tightening_does_not(tmp_path):
    from dashboard import state
    keys = [q["key"] for q in state.ONBOARDING if q["kind"] == "money"]
    assert len(keys) >= 2
    for key in keys:
        assert [c[0] for c in save_money(tmp_path, {key: 5}, key, "10")] == ["asked"], key
        assert save_money(tmp_path, {key: 5}, key, "4") == [["saved", key, "4"]], key
        # a first choice has nothing to loosen
        assert save_money(tmp_path, {key: None}, key, "10") == [["saved", key, "10"]], key


def test_paper_detail_compares_against_the_run_that_charged_costs(tmp_path):
    """The paper page's "where it came from" used to be the last passing run, so a newer no-cost
    run won. Now a run that charged costs is preferred, so paper is judged against a realistic
    backtest. Fails on the old picker, which would name Try #2."""
    costed_run = {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
                  "started_at": 1_700_000_000, "costs": {"fee_bps": 4.5, "slippage_bps": 3},
                  "metrics": {"return_pct": 2.0, "sharpe": 1.10, "win_rate": 0.45, "avg_r": 0.1, "trades": 100}}
    nocost_run = {"strategy": "s1", "n": 2, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
                  "started_at": 1_700_100_000, "costs": {"fee_bps": 0, "slippage_bps": 0},
                  "metrics": {"return_pct": 40.0, "sharpe": 1.80, "win_rate": 0.70, "avg_r": 0.4, "trades": 50}}
    track = {"strategy": "s1", "symbol": "BTCUSDT", "timeframe": "1h", "since": 1_700_200_000,
             "days": 40, "trades": 14, "bars": 1400, "complete": True, "fee_bps": 4.5, "slippage_bps": 3,
             "metrics": {"return_pct": 1.5, "win_rate": 0.44, "avg_r": 0.08}, "closed": [],
             "equity_curve": [[1_700_200_000_000, 10000.0], [1_700_300_000_000, 10150.0]],
             "readiness": {"ready": False, "says": "Needs more trades.", "days": 40, "days_need": 30,
                           "trades": 14, "trades_need": 20}}
    out = render(stages=[], runs={"runs": [costed_run, nocost_run]}, paper=[], deps=[],
                 state={"trading": {"connections": [], "limits": {}, "positions": [], "journal": []}},
                 tmp_path=tmp_path,
                 paper_detail={"kind": "paper", "strategy": "s1", "symbol": "BTCUSDT", "data": track})
    pd = out["paper_detail"]
    assert not pd.startswith("THREW:"), pd
    assert 'data-detbt="s1|1"' in pd and 'data-detbt="s1|2"' not in pd   # the costed run, not the newer free one


def _closed_trades(n):
    """n closed paper trades, newest last, each with a distinct entry price so a test can see
    which rows the collapsed table keeps and which it hides."""
    base = 1_700_000_000
    out = []
    for i in range(n):
        out.append({"entry_ts": (base + i * 3600) * 1000, "side": "long" if i % 2 else "short",
                    "entry": 100.0 + i, "exit": 101.0 + i, "exit_reason": "take_profit" if i % 3 else "stop",
                    "r": 0.5 if i % 2 else -0.4, "pnl": 12.0 if i % 2 else -9.0})
    return out


def test_paper_trades_table_keeps_every_trade_behind_a_show_all(payloads, details, tmp_path):
    """The old table stopped at a fixed cut and lost the rest. The new one shows the first 14
    most-recent rows and a single Show all button that reveals all 60; no trade is dropped."""
    d, pl = paper_set(details, payloads, closed=_closed_trades(60))
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert not p.startswith("THREW:"), p
    assert "Show all 60" in p                               # one button reveals the rest
    assert "data-detallt" in p                              # wired to the Desk's toggle
    # collapsed: 14 rows, newest first. The side tag marks one row each, in the fills table only.
    assert p.count('<span class="tag ') == 14
    assert ">60</td>" in p and ">47</td>" in p              # newest 14 kept (60 down to 47)
    assert ">46</td>" not in p                              # the 15th is behind the button


def test_paper_price_source_chip_never_leaks_a_file_path(payloads, details, tmp_path):
    """A csv: source carries a user's disk layout. The chip shows a safe label, never the path."""
    d, pl = paper_set(details, payloads, data_source="csv:/private/tmp/home/secret/BTCUSDT-1h.csv")
    p = render(**pl, **d, tmp_path=tmp_path)["paper_detail"]
    assert not p.startswith("THREW:"), p
    assert "/private/tmp/home/secret" not in p             # the path is nowhere on the page
    assert "csv file" in p                                  # the safe label is shown instead


def test_source_label_cleans_paths_and_urls_server_side():
    """The server labels the source before it leaves paper.py, so nothing downstream sees a raw
    path or a full feed URL."""
    from dashboard.paper import _source_label
    assert _source_label("csv:/Users/someone/data/BTCUSDT.csv") == "csv file"
    assert _source_label("/Users/someone/feeds/eth.csv") == "csv file"
    assert _source_label("https://api.example.com/v3/klines?x=1") == "api.example.com"
    assert _source_label("binanceusdm") == "binanceusdm"
    assert _source_label("") == ""
