"""The v3 Desk (Option C) rendered in node against the shapes the page holds.

Runs the real render function from the page's own module against the payloads the endpoints
serve, so a renamed field breaks the test, not just the live page. Reuses test_desk_render's
helpers (module/fmt_source) so the formatters are the real ones.
"""
import copy
import json
import re
import shutil
import subprocess
import time

import pytest

from test_desk_render import PAGE, STATIC, fmt_source, module  # the real helpers

from dashboard import state  # the CLI's own agent-name check, so the window's keys stay accepted

pytestmark = pytest.mark.skipif(not shutil.which("node"),
                                reason="node is needed to run the page's render functions")

HARNESS = """
const document = {querySelector: () => null};
__UTILSRC__
const S = {data: __PAGE__, offset: 0};
__FMTSRC__
const active = () => (S.data && S.data.active) || [];
const sigLog = () => (S.data && S.data.signal_log) || [];
const stratHref = (s, sym) => "#strategy/" + s + (sym ? "/" + sym : "");
const stepLive = () => '<div class="mxblock" role="radiogroup">live controls, Stop everything</div>';
const itip = text => text ? ('<button type="button" class="itip" aria-label="More information" data-tip="' + text + '"></button>') : "";
// the real Claude line is in desk.js; the stub echoes the fields so the test can read them
const claudeLine = e => (e && e.event === "trade_settings") ? ("Switched " + (e.symbol||"") + " to " + (e.mode||"")) : ("Claude " + (e&&e.event||""));
const isClaudeAction = e => !!e && e.source !== "dashboard" && (!!e.source || e.event === "deployment");
const agentOf = src => { const s = String(src||"").toLowerCase();
  if (!s) return {name:"Not recorded",mark:"?",tone:"mut"};
  if (s==="claude"||s==="claude-code") return {name:"Claude Code",mark:"C",tone:"accent"};
  if (/codex|chatgpt|openai|gpt/.test(s)) return {name:"Codex",mark:"O",tone:"up"};
  if (/grok|xai/.test(s)) return {name:"GrokBot",mark:"X",tone:"down"};
  return {name:src,mark:"A",tone:"mut"}; };
const agentIcon = src => { const a = agentOf(src); return `<span class="ag-ic tone-${a.tone}" title="${a.name}">${a.mark}</span>`; };
// connection helpers live in trading.js; faithful stubs so the live cards can render venues
const conns = () => (S.data && S.data.trading && S.data.trading.connections) || [];
const _vcache = {};   // venueOf must return a stable reference, as the real one does, so that
const venueOf = c => { if(!c) return null; const k = c.kind;   // brand.venues.includes(venueOf(c)) can match
  return _vcache[k] || (_vcache[k] = {k, mark: (k||"ex").slice(0,2).toUpperCase(), brandName: k}); };
// brands derived from the connections present, matching the cached venue objects, so the
// positions panel's connected venues resolve and no connected venue is marked disconnected
const brandsOf = () => { const by = {}, order = [];
  for (const c of conns()){ const v = venueOf(c), k = (v && v.k) || "x";
    if (!by[k]){ by[k] = {key: k, name: (v && v.brandName) || k, logo: k, mark: (v && v.mark) || "?", venues: [v]}; order.push(k); } }
  return order.map(k => by[k]); };
const stakesTag = c => (c && c.kind === "fortell") ? {word:"Evaluation", cls:"t-eval"}
  : (c && c.testnet === false) ? {word:"Real money", cls:"t-real"} : {word:"Paper", cls:"t-paper"};
const accountLabel = c => { if(!c) return ""; const isEval = c.kind==="fortell";
  const size = isNum(c.capital_usd)?c.capital_usd:(isNum(c.baseline_equity)?c.baseline_equity:null);
  const id = c.account_id?" · #"+c.account_id:"";
  return isNum(size)?((isEval?"Eval ":"Acct ")+fmtUsd(size,0)+id):((c.name||"")+id); };
const exName = c => (c && c.name) || "";
const markHTML = (k, t) => '<span class="cmark" aria-hidden="true"><span class="cmark-txt">'+t+'</span></span>';
// faithful stub of trading.js accountStanding: prefers the venue's own live balance / loss room, else
// an estimate; mirrors the real function so the live-vs-estimate preference can be tested
const accountStanding = (c, tr) => { const la = ((tr && tr.live_accounts) || {})[c.name] || null;
  const floor = ((tr && tr.limits) || {}).max_total_loss_usd, base = Number(c.baseline_equity);
  const stopAt = (isNum(base) && isNum(floor)) ? base - floor : null;
  const venueRoom = la && isNum(la.loss_room) ? la.loss_room : null;
  if (la && isNum(la.balance)) return {live:true, value:la.balance, asOf:la.as_of, error:null, venueRoom, roomToFloor: stopAt!=null ? la.balance-stopAt : null};
  const booked = ((tr && tr.journal) || []).filter(e => e.event==="closed" && e.connection===c.name && isNum(e.pnl)).reduce((s,e)=>s+e.pnl,0);
  const open = ((tr && tr.positions) || []).filter(p => p.connection===c.name).reduce((s,p)=>s+(p.live&&isNum(p.live.unrealized_pnl)?p.live.unrealized_pnl:0),0);
  const est = isNum(base) ? base+booked+open : null;
  return {live:false, value:est, asOf: la?la.as_of:null, error: la?la.error:null, venueRoom, roomToFloor: (est!=null&&stopAt!=null)?est-stopAt:null}; };
const D = __D__;
const paperReady = () => D.paper !== null && D.paper !== undefined;   // paper loaded in these fixtures
// the real news-check render helpers (card line, activity line, detail card), so the Desk's news
// hooks run the shipped code, not a stub. Click handlers and actions are not exercised here.
const post = async () => ({}), getJSON = async () => ({}), deskLoad = async () => {};
const setPane = () => {}, writeHash = () => {}, stratOpen = () => {}, alertOnce = () => {};
const STRAT = {name: ""};
__NEWS__
// the shared cost helper lives in desk.js (imported by desk-v3.js); mirror it here, as the harness
// stubs desk.js rather than inlining it
const costed = r => { const c = r && r.costs; return !!c && ((+c.fee_bps || 0) > 0 || (+c.slippage_bps || 0) > 0); };
__DESKV3__
const out = {};
// Items 2/4: with paper tracks present, the default "all" scope shows a card per account (venue +
// Paper), not the single detailed hero. Scope to the one venue so the detailed hero (account value +
// risk bar) renders for the hero tests; out.heroall below holds the multi-account "all" view.
const _cs = (S.data.trading && S.data.trading.connections) || [];
const _single = _cs.length === 1 ? _cs[0].name : "all";
DV.gv = _single;
DV.stageFilter = "live";
try { out.live = renderDeskV3(); } catch (e){ out.live = "THREW: " + e.message + "\\n" + (e.stack||""); }
try { DV.gv = "all"; out.heroall = renderDeskV3(); DV.gv = _single; } catch (e){ out.heroall = "THREW: " + e.message; }
// item 8: the account card's Paper side of the Real|Paper toggle
try { DV.gv = "all"; DV.heroMode = "paper"; out.heropaper = renderDeskV3(); DV.heroMode = "real"; DV.gv = _single; } catch (e){ out.heropaper = "THREW: " + e.message; }
DV.stageFilter = "paper";
try { out.paper = renderDeskV3(); } catch (e){ out.paper = "THREW: " + e.message + "\\n" + (e.stack||""); }
DV.stageFilter = "backtest";
try { out.backtest = renderDeskV3(); } catch (e){ out.backtest = "THREW: " + e.message + "\\n" + (e.stack||""); }
DV.stageFilter = "idea";
// Item E: the idea stage now shows onboarding until every step is done, then hands back the idea
// list. The existing idea-card tests want that list, so render it directly; a separate output holds
// Item 6: the idea stage is now the Describe state (no library cards); ideaCards is kept for the
// older idea-card tests, describeStage is the live stage content.
try { out.idea = ideaCards(openPositions()); } catch (e){ out.idea = "THREW: " + e.message + "\\n" + (e.stack||""); }
try { out.describe = describeStage(); } catch (e){ out.describe = "THREW: " + e.message + "\\n" + (e.stack||""); }
try { out.ideastage = renderDeskV3(); } catch (e){ out.ideastage = "THREW: " + e.message; }
DV.stageFilter = "live";
try { out.activity = activityPage(); } catch (e){ out.activity = "THREW: " + e.message; }
try { out.livedetail = liveDetail("ma-envelope-reversion"); } catch (e){ out.livedetail = "THREW: " + e.message + "\\n" + (e.stack||""); }
DV.hilite = "VVVUSDT";   // a notification asking to flag one market's row
try { out.livedetail_hl = liveDetail("ma-envelope-reversion"); } catch (e){ out.livedetail_hl = "THREW: " + e.message; }
DV.hilite = "";
// item D: the old body-level expand modal is gone. The Positions page (#v-positions) now holds two
// tabs only (review step 4): Open positions and Past positions. Open orders (100% derived from the
// positions) and Order history (the Activity page re-tabulated) are cut.
DV.heroMode = "real"; DV.gv = "all";
try { DV.posTab = "open"; out.posopen = positionsPage(); } catch (e){ out.posopen = "THREW: " + e.message; }
try { DV.posTab = "past"; out.pospast = positionsPage(); } catch (e){ out.pospast = "THREW: " + e.message; }
DV.posTab = "open"; DV.gv = _single;
try { out.agents = agentRoster(); } catch (e){ out.agents = "THREW: " + e.message; }
try { out.claudepage = claudePage(); } catch (e){ out.claudepage = "THREW: " + e.message; }
try { out.dottip = dotTipHTML({n: 5, net: 12.5, t: Date.now(), est: true, mem: [{s: "AAA", d: "long", p: 5, g: "Target", e: false}, {s: "BBB", d: "short", p: 4, g: "Stop", e: true}, {s: "CCC", d: "long", p: 3.5, g: "Signal", e: false}]}); } catch (e){ out.dottip = "THREW: " + e.message; }
out.brandClaude = agentBrand("claude").name;
out.brandClaudeCode = agentBrand("claude-code").name;
// Item 6 redux: the Connect window with its agent chooser. Render it for every choice plus an
// unknown key, so the tests can read the chosen tab, its steps and the tab roles.
const _modal = k => { DV.agentModal = k; try { return agentConnectModal(); } catch (e){ return "THREW: " + e.message + "\\n" + (e.stack||""); } };
out.modal = {};
["claudecode", "codex", "cursor", "gemini-cli", "copilot", "windsurf", "grokbot", "other", "totally-unknown-xyz"].forEach(k => { out.modal[k] = _modal(k); });
DV.agentModal = null;
out.fe = {
  tier: friendlyError('Fortell POST /perps/open failed (422): {"error":"This size needs more margin than the evaluation can post.","code":"tier_limit"}'),
  poslimit: friendlyError("6 of 6 positions already open"),
  s503: friendlyError("Exchange returned 503 Service Unavailable"),
  // the real journal shape: a `reasons` list, read straight from the event
  reasonsList: friendlyError({event: "rejected", reasons: ["6 positions are already open (your max is 6)"]}),
  wrongSide: friendlyError({reasons: ["the stop 40.918 is on the wrong side of the price 40.9", "6 positions are already open (your max is 6)"]}),
  keyExpired: friendlyError('{"retCode":33004,"retMsg":"Your api key has expired."}'),
  signalExpired: friendlyError("signal expired before it could be traded"),
  closeOnly: friendlyError("Symbol is unavailable for new positions (close only)"),
  entriesPaused: friendlyError({event: "rejected", reasons: ["Perps entries are paused"], code: "entries_stopped"}),
  cents: friendlyError("this trade could lose $49.80 at its stop; with a 20% allowance for stops filling late that is $59.76, but only $50.00 is left before your floor"),
};
console.log(JSON.stringify(out));
"""


def news_source() -> str:
    """The news-check module, without its own click listener (the harness has no real document)."""
    src = module("newscheck")
    return src[:src.index("document.addEventListener")]


def render(page, d, tmp_path) -> dict:
    src = (HARNESS
           .replace("__NEWS__", news_source())
           .replace("__DESKV3__", module("desk-v3"))
           .replace("__PAGE__", json.dumps(page))
           .replace("__D__", json.dumps(d))
           .replace("__UTILSRC__", module("util"))
           .replace("__FMTSRC__", fmt_source()))
    f = tmp_path / "deskv3.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, f"the v3 Desk render crashed:\n{r.stderr}"
    out = json.loads(r.stdout)
    for k in ("live", "paper", "backtest", "idea"):
        assert not str(out[k]).startswith("THREW:"), out[k]
    return out


NOW = int(time.time())


@pytest.fixture
def d():
    return {
        "stages": [
            {"strategy": "coppock-curve-turn", "stage": "live", "runs": 1, "built": True,
             "description": "long-horizon momentum turn", "markets": ["ONDOUSDT"], "timeframe": "1h",
             "latest_run": {"metrics": {"return_pct": 18.0, "sharpe": 1.62, "max_drawdown_pct": 6.8, "trades": 214}, "symbols": ["ONDOUSDT"], "timeframe": "1h", "verdict": "pass", "says": []}},
            {"strategy": "ma-envelope-reversion", "stage": "live", "runs": 2, "built": True,
             "description": "fade the band edge", "markets": ["VVVUSDT"], "timeframe": "1h",
             "latest_run": {"metrics": {"return_pct": 11.0, "sharpe": 0.62, "max_drawdown_pct": 18.3, "trades": 268}, "symbols": ["VVVUSDT"], "timeframe": "1h", "verdict": "fail", "missed": ["sharpe_min"], "says": ["Steadiness 0.6 is below the 1.0 you asked for."]}},
            {"strategy": "donchian-breakout", "stage": "live", "runs": 0, "built": True,
             "description": "channel breakout", "markets": ["SOLUSDT"], "timeframe": "1h"},
            {"strategy": "range-rotation-fade", "stage": "live", "runs": 0, "built": True,
             "description": "fade the range edges", "markets": ["VVVUSDT"], "timeframe": "1h"},
        ],
        "runs": {"runs": [
            {"strategy": "coppock-curve-turn", "n": 1, "verdict": "pass", "symbols": ["ONDOUSDT"], "timeframe": "1h", "costs": {"fee_bps": 3.5, "slippage_bps": 2}, "equity_curve": [[1, 10000], [2, 10120], [3, 10080], [4, 10340], [5, 11800]], "metrics": {"win_rate": 0.60, "return_pct": 18.0, "sharpe": 1.62, "max_drawdown_pct": 6.8, "trades": 214}},
            {"strategy": "ma-envelope-reversion", "n": 2, "verdict": "fail", "symbols": ["VVVUSDT"], "metrics": {"win_rate": 0.52, "return_pct": 11.0, "sharpe": 0.62, "max_drawdown_pct": 18.3, "trades": 268}},
        ]},
        "paper": [
            {"strategy": "coppock-curve-turn", "symbol": "ONDOUSDT", "days": 40, "trades": 14, "fee_bps": 3.5, "slippage_bps": 2,
             "metrics": {"net_pnl": 320.0, "return_pct": 3.2, "win_rate": 0.57},
             "equity_curve": [[NOW - 4 * 86400, 10000.0], [NOW - 3 * 86400, 10120.0], [NOW - 2 * 86400, 9980.0], [NOW - 86400, 10320.0]],
             "recent": [{"w": True, "pct": 2.1, "at": (NOW - 3 * 86400) * 1000}, {"w": False, "pct": -1.0, "at": (NOW - 2 * 86400) * 1000}, {"w": True, "pct": 3.4, "at": (NOW - 86400) * 1000}],
             "position": {"side": "long", "entry": 0.70, "entry_ts": (NOW - 16 * 3600) * 1000},
             "readiness": {"ready": True, "days": 40, "days_need": 30, "trades": 14, "trades_need": 10, "return_pct": 3.2, "profit_need": 0}},
            {"strategy": "ma-envelope-reversion", "symbol": "VVVUSDT", "days": 18, "trades": 9, "fee_bps": 3.5, "slippage_bps": 2,
             "metrics": {"net_pnl": -120.0, "return_pct": -1.2, "win_rate": 0.20},
             "equity_curve": [[NOW - 4 * 86400, 10000.0], [NOW - 3 * 86400, 9800.0], [NOW - 2 * 86400, 9600.0], [NOW - 86400, 9880.0]],
             "recent": [{"w": False, "pct": -2.0, "at": (NOW - 3 * 86400) * 1000}, {"w": False, "pct": -0.8, "at": (NOW - 2 * 86400) * 1000}, {"w": True, "pct": 1.1, "at": (NOW - 86400) * 1000}],
             "position": None,
             "readiness": {"ready": False, "days": 18, "days_need": 30, "trades": 9, "trades_need": 10, "return_pct": -1.2, "profit_need": 0, "says": "Not yet"}},
        ],
        "deps": [
            {"strategy": "coppock-curve-turn", "symbol": "ONDOUSDT", "live": [{"venue": "fortell-eval", "approval": "auto"}], "trading_on": ["fortell-eval"]},
            {"strategy": "ma-envelope-reversion", "symbol": "VVVUSDT", "live": [{"venue": "fortell-eval", "approval": "auto"}], "trading_on": ["fortell-eval"]},
            {"strategy": "donchian-breakout", "symbol": "SOLUSDT", "live": [{"venue": "fortell-eval", "approval": "auto"}], "trading_on": ["fortell-eval"]},
            {"strategy": "range-rotation-fade", "symbol": "VVVUSDT", "live": [{"venue": "fortell-eval", "approval": "ask"}], "trading_on": ["fortell-eval"]},
        ],
        "scores": {"strategies": {}, "equity": [], "today_closed": [],
                   "totals": {"realised_pnl": -3.0, "trades": 20, "wins": 11, "losses": 9, "win_pct": 55.0}},
        "teaser": [
            {"slug": "rsi", "name": "Relative Strength Index", "family": "momentum", "image": "/lib/rsi.png"},
            {"slug": "donchian", "name": "Donchian Channel", "family": "breakout", "image": "/lib/donchian.png"},
            {"slug": "vwap", "name": "VWAP", "family": "mean-reversion", "image": ""},
        ],
    }


@pytest.fixture
def page():
    return {
        "active": [
            {"id": "ma-envelope-reversion:VVVUSDT", "strategy": "ma-envelope-reversion", "symbol": "VVVUSDT",
             "timeframe": "1h", "price": 25.92, "candle": {"close_ts": (NOW + 600) * 1000, "open_ts": NOW * 1000},
             "open_trade": {"side": "short", "entry": 25.90, "entry_ts": (NOW - 29 * 3600) * 1000, "unrealized_pct": -0.08}},
            {"id": "coppock-curve-turn:ONDOUSDT", "strategy": "coppock-curve-turn", "symbol": "ONDOUSDT",
             "timeframe": "1h", "price": 0.73, "candle": {"close_ts": (NOW + 1200) * 1000, "open_ts": NOW * 1000},
             "open_trade": {"side": "long", "entry": 0.70, "entry_ts": (NOW - 12 * 3600) * 1000, "unrealized_pct": 4.2}},
        ],
        "signal_log": [
            {"strategy": "coppock-curve-turn", "symbol": "ONDOUSDT", "action": "long", "price": 0.70,
             "stop": 0.66, "target": 0.80, "reason": "Coppock turned up", "logged_at": NOW - 300, "bar_ts": (NOW - 300) * 1000},
        ],
        "trading": {
            "connections": [{"name": "fortell-eval", "kind": "fortell", "baseline_equity": 100,
                             "capital_usd": 100, "account_id": "AB12", "testnet": False}],
            "limits": {"max_total_loss_usd": 5.5, "max_open_positions": 6, "max_daily_loss_usd": 3.0,
                       "max_notional_usd": 50, "max_risk_per_trade_usd": 0.7},
            "positions": [
                {"connection": "fortell-eval", "strategy": "ma-envelope-reversion", "symbol": "VVVUSDT",
                 "side": "short", "qty": 20, "entry": 25.90, "stop": 26.13, "target": 24.5, "opened_at": NOW - 29 * 3600,
                 "live": {"unrealized_pnl": -0.40}},
                {"connection": "fortell-eval", "strategy": "coppock-curve-turn", "symbol": "ONDOUSDT",
                 "side": "long", "qty": 50, "entry": 0.70, "stop": 0.66, "target": 0.80, "opened_at": NOW - 12 * 3600,
                 "live": {"unrealized_pnl": 1.50}},
            ],
            "journal": [
                {"at": NOW - 30, "event": "trade_settings", "source": "claude", "mode": "auto",
                 "symbol": "ONDOUSDT", "strategy": "coppock-curve-turn"},
                {"at": NOW - 60, "event": "failed", "strategy": "liquidity-sweep-reversal", "symbol": "NBISUSDT",
                 "reason": 'Fortell POST /perps/open failed (422): {"error":"This size needs more margin '
                           'than the evaluation can post.","code":"tier_limit"}'},
                {"at": NOW - 180, "event": "closed", "strategy": "ma-envelope-reversion", "symbol": "VVVUSDT",
                 "side": "short", "pnl": -0.61, "exit": 25.95, "exit_reason": "stop"},
                {"at": NOW - 120, "event": "rejected", "strategy": "donchian-breakout", "symbol": "SOLUSDT",
                 "reasons": ["6 positions are already open (your max is 6)"]},
                {"at": NOW - 7 * 3600, "event": "rejected", "strategy": "range-rotation-fade", "symbol": "VVVUSDT",
                 "reasons": ["VVVUSDT already has a position from ma-envelope-reversion"]},
            ],
            "kill_switch": False, "approvals": [],
        },
    }


# ── structure ──────────────────────────────────────────────────────────────

def test_a_venue_over_its_room_to_the_floor_is_an_alert(page, d, tmp_path):
    """Item B: a venue whose open stop risk exceeds its room to the loss floor gets a toned
    alert on the Overview, judged per venue (never on a sum across venues). The fixture risks
    $6.60 at the stops against $3.60 of room, so the breach must be stated in those numbers."""
    html = render(page, d, tmp_path)["live"]
    assert 'class="d3-breaches"' in html and 'role="alert"' in html
    assert "open stop risk" in html and "$6.60" in html and "$3.60" in html
    assert "Fortell" in html


def test_open_positions_over_the_cap_is_an_alert(page, d, tmp_path):
    """Item B: more open positions than the cap is an alert worded as the review asked, not a
    neutral stat. Lower the cap below the two open positions."""
    p = copy.deepcopy(page)
    p["trading"]["limits"]["max_open_positions"] = 1
    html = render(p, d, tmp_path)["live"]
    assert "2 of 1 positions" in html and "1 over your cap" in html
    assert "No new entries until it is 1 or fewer" in html


def test_no_breach_means_no_alert(page, d, tmp_path):
    """Within every limit, the Overview shows no breach alert at all."""
    p = copy.deepcopy(page)
    p["trading"]["limits"]["max_open_positions"] = 6
    p["trading"]["limits"]["max_total_loss_usd"] = 90    # floor far below value: plenty of room
    p["trading"]["limits"]["max_daily_loss_usd"] = 1000
    html = render(p, d, tmp_path)["live"]
    assert 'class="d3-breaches"' not in html


def test_a_testnet_venue_with_a_floor_still_fires_the_breach_alert(page, d, tmp_path):
    """Safety regression: the breach alert must fire for ANY connected venue whose open stop risk
    exceeds its room, including a demo/testnet one that has a floor set (it used to be filtered out as
    'paper', so a floor set on it was silently unenforced in the alert). Same floor/positions as the
    base fixture, just testnet: still $6.60 of risk against $3.60 of room."""
    p = copy.deepcopy(page)
    c = p["trading"]["connections"][0]
    c["kind"], c["exchange"], c["testnet"] = "ccxt", "binanceusdm", True   # a paper/testnet venue now
    html = render(p, d, tmp_path)["live"]
    assert 'class="d3-breaches"' in html and 'role="alert"' in html
    assert "open stop risk" in html and "$6.60" in html and "$3.60" in html
    assert "room to your loss floor" in html                     # the user's own floor is the source


def test_the_breach_names_the_venue_loss_room_when_it_is_the_tighter_floor(page, d, tmp_path):
    """Both floor sources: when the venue's own loss room ($1.50) is tighter than the room to the
    user's floor ($3.60), the alert fires against the venue's limit and says so."""
    p = copy.deepcopy(page)
    p["trading"]["live_accounts"] = {"fortell-eval": {"balance": 98.10, "loss_room": 1.50, "as_of": NOW, "error": None}}
    html = render(p, d, tmp_path)["live"]
    assert 'class="d3-breaches"' in html
    assert "venue's $1.50 loss room" in html and "end the account" in html
    assert "room to your loss floor" not in html                 # the tighter (venue) source wins


def test_two_venues_only_the_one_over_its_room_alerts(page, d, tmp_path):
    """Per venue, never summed: a second, well-funded venue with no open risk adds no alert; only the
    venue actually over its room produces a row."""
    p = copy.deepcopy(page)
    p["trading"]["connections"].append({"name": "safe-venue", "kind": "ccxt", "exchange": "binanceusdm",
        "baseline_equity": 10000, "capital_usd": 10000, "testnet": False})
    html = render(p, d, tmp_path)["live"]
    assert html.count('class="d3-breach"') == 1                  # only the over-its-room venue
    assert "safe-venue" not in html[html.index('class="d3-breaches"'):html.index("</div>", html.index('class="d3-breaches"'))] if 'class="d3-breaches"' in html else True


def test_daily_loss_over_the_cap_still_alerts(page, d, tmp_path):
    """Step 1 global alerts still fire on head: today's realised loss over the daily cap is an alert."""
    dd = copy.deepcopy(d)
    dd["scores"] = {**dd.get("scores", {}), "today_closed": [{"pnl": -5.0}]}   # > max_daily_loss_usd 3.0
    html = render(page, dd, tmp_path)["live"]
    assert 'class="d3-breaches"' in html
    assert "Daily loss" in html and "$5" in html and "over" in html


def test_the_loss_floor_stat_matches_the_room_not_none(page, d, tmp_path):
    """The LOSS FLOOR figure on the account card must not read 'none' when a floor is exactly what
    produces the room. baseline 100, loss limit 5.5 -> loss floor $94.50 (shown with the $3.60 room):
    a floor with cents keeps its cents and is not rounded to a whole dollar."""
    html = render(page, d, tmp_path)["live"]
    i = html.index('class="d3-eq"')
    eq = html[i:html.index("</section>", i)]
    assert ">loss floor</span>" in eq
    import re as _re
    m = _re.search(r'loss floor</span><span class="rk2-v[^"]*">([^<]+)</span>', eq)
    assert m and m.group(1).strip() not in ("none", "n/a"), f"loss floor reads {m and m.group(1)!r}"
    assert "$94.50" in m.group(1)                                # baseline 100 - loss 5.5, cents kept


def test_option_c_renders_its_core_sections(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    for marker in ('id="deskv3"', "d3-hero", "d3-eq", "d3-pipe", "d3-stagecard", "d3-act", "d3-claude", "d3-lim"):
        assert marker in html, marker


def test_three_numbers_and_the_account_chart(page, d, tmp_path):
    """Round 8: the account card shows four numbers and a hand-rolled account chart (one real account
    on two scales with trade dots, no Equity/P&L toggle), keeping the worst case / room left / past
    floor stats and drawing the loss floor as a dashed labelled line."""
    html = render(page, d, tmp_path)["live"]
    assert "Account value" in html and "$98.10" in html          # 100 + (-3.0 realised) + 1.1 open
    assert "Room left" in html and "$3.60" in html
    # the account chart replaces the segmented bar
    assert 'class="d3-eq"' in html and 'class="hchart eqc"' in html   # the hover-tracked account chart
    assert "data-eqtab" not in html                              # the Equity | P&L toggle is gone
    assert 'data-eqrange="all"' in html                          # the ranges stay
    assert 'class="rseg' not in html                             # the old segmented bar is gone
    assert '"mode":"s"' in html or '%22mode%22%3A%22s%22' in html  # a single-account chart payload
    # the structured stats stay
    assert "worst case" in html and "$6.60" in html               # worst case 4.60 + 2.00 at risk
    assert "past floor" in html and "$3.00" in html               # 6.60 worst case - 3.60 room left
    assert "past your floor" not in html                          # no prose sentence
    # the loss floor is a dashed, labelled line on the curve (fortell floored at 94.5)
    assert "loss floor" in html and "stroke-dasharray" in html


def test_open_positions_panel_sits_beside_the_overview(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    # two-panel top row: account overview on the left, open positions on the right
    assert 'class="d3-toprow"' in html and 'class="d3-pospanel"' in html
    assert "Open positions" in html
    assert 'class="d3-segkey"' not in html                        # the per-position text line moved out
    # a row per position with a side pill, P&L and the distance to stop
    assert "pp-side s" in html and "pp-side l" in html            # a short and a long
    assert "to stop" in html                                      # the distance, named on hover
    # sorted nearest its stop first: VVV (~0.8%) before ONDO (~9.6%)
    rows = html[html.index('class="pp-rows"'):]
    assert rows.index("VVV") < rows.index("ONDO")
    # entry / stop / target / age are on hover
    assert "entry " in html and "stop " in html and "target " in html and "opened " in html
    # the positions card has NO venue selector of its own; it follows the global selector
    assert 'class="pp-vsel"' not in html and 'data-posvenue=' not in html
    # item D: the card is a compact preview; "Show all" opens the Positions page (no modal)
    assert 'href="#positions/open"' in html and "Show all" in html
    assert "data-posexpand" not in html


def test_the_positions_page_open_tab_lists_every_position(page, d, tmp_path):
    html = render(page, d, tmp_path)["posopen"]
    # two tabs only, with Open positions first (review step 4): Open orders and Order history are cut
    for lab in ("Open positions", "Past positions"):
        assert lab in html, lab
    assert "Open orders" not in html and "Order history" not in html
    # the table columns
    for col in ("Market", "Side", "Strategy", "Venue", "Entry", "Now", "Stop", "To stop", "Risk", "Age"):
        assert f">{col}<" in html, col
    assert 'class="pm-table"' in html
    assert "VVV" in html and "ONDO" in html                        # both open positions listed
    # a total row sums the stop risk: what is lost if every open stop hits at once
    assert 'class="pm-total"' in html and "If every stop hits" in html
    # it is a page, not a body-level modal
    assert 'class="d3-modal"' not in html


def test_positions_venue_names_are_titlecased_through_venuelabel(page, d, tmp_path):
    """A venue whose display name comes from the raw exchange (for example "binance") must render
    title-cased ("Binance") on the Positions tabs, Activity and Overview, so it never sits as a
    lowercase word next to "Fortell". Every venue cell goes through venueTabName(), which now defers
    to venueLabel() (the same helper the chart legend, hero header and venue selector use)."""
    page = {**page, "trading": {**page["trading"]}}
    page["trading"]["connections"] = page["trading"]["connections"] + [
        {"name": "binance", "baseline_equity": 10000, "capital_usd": 10000, "testnet": False}]
    page["trading"]["positions"] = page["trading"]["positions"] + [
        {"connection": "binance", "strategy": "donchian-breakout", "symbol": "SOLUSDT", "side": "long",
         "qty": 1, "entry": 150.0, "stop": 145.0, "target": 165.0, "opened_at": NOW - 3600,
         "live": {"unrealized_pnl": 2.0}}]
    html = render(page, d, tmp_path)["posopen"]
    assert 'data-label="Venue">Binance<' in html                    # title-cased via venueLabel
    assert 'data-label="Venue">binance<' not in html                # never the raw lowercase exchange
    assert 'data-label="Venue">Fortell<' in html                    # the other venue is title-cased too


def test_positions_past_tab_downgrades_an_unverifiable_stop(page, d, tmp_path):
    """Past positions read the journal faithfully. The one closed trade records reason 'stop' but has
    no paired opened event (so no stop price to check the exit against), so the label downgrades to
    'closed at the exchange'. A stop or target is never shown unless it can be verified."""
    html = render(page, d, tmp_path)["pospast"]
    assert "How it closed" in html and "VVV" in html
    assert "closed at the exchange" in html
    assert ">stop<" not in html


def test_positions_past_tab_unknown_reason_reads_closed_at_the_exchange(page, d, tmp_path):
    """A closed event with no recorded reason must read 'closed at the exchange', never an inferred
    stop or target fill."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = [{"at": NOW - 90, "event": "closed", "strategy": "x",
                                 "symbol": "DOGEUSDT", "side": "long", "pnl": 1.2, "exit": 0.1}]
    html = render(pg, d, tmp_path)["pospast"]
    assert "closed at the exchange" in html
    assert ">stop<" not in html and ">target<" not in html         # nothing inferred


def test_agents_roster_lists_only_agents_that_acted(page, d, tmp_path):
    """User decision: the Agents roster shows only agents that have actually driven this desk, plus one
    "Connect another agent" link. No empty "not connected" cards and no "not available yet" placeholder.
    The fixture journal has one claude-sourced action, so only Claude Code is listed; the others are
    reachable through the connect link, not as empty cards. A bare command line ("cli") is not an agent,
    so it is never a roster card (its actions still show in the log)."""
    out = render(page, d, tmp_path)
    html = out["agents"]
    assert "Claude Code" in html                                  # the agent that acted (claude -> Claude Code)
    assert 'data-agentmodal="claudecode"' in html                 # its "How it connects"
    for gone in ("Codex", "Gemini CLI", "GrokBot", "Other agent"):
        assert gone not in html, gone                             # no empty placeholder cards
    assert "Not available yet" not in html and "Not connected" not in html
    assert "ChatGPT" not in html
    assert 'data-agentmodal="claude"' not in html                 # the chat Claude card is removed
    # one link opens the connect window on the first choice (Claude Code), with the full agent row
    assert 'data-agentmodal="claudecode">+ Connect another agent' in html
    assert "Any agent that can run this desk's commands" in html   # agent-agnostic wording kept
    assert "coding agent" not in html.lower() and "local agent" not in html.lower()
    # "cli" never appears as a roster agent
    assert ">Command line<" not in html
    assert ">Last seen<" in html and ">Actions<" in html          # the kept compact fields
    # legacy source "claude" (and a missing source) still reads as Claude Code
    assert out["brandClaude"] == "Claude Code" and out["brandClaudeCode"] == "Claude Code"


def test_grokbot_is_a_real_card_once_it_acts(page, d, tmp_path):
    """GrokBot is a supported agent now, not a 'not available yet' placeholder. Once it has driven
    the desk it is a connected card with its own 'How it connects', beside its real actions. Two
    legacy deployment rows with no source sit in the same journal: they are credited to no one, so
    they are never a second card and never read as Claude."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = [
        {"at": NOW - 10, "event": "deployment", "event_kind": "paper", "source": "grokbot",
         "strategy": "coppock-curve-turn", "symbol": "ONDOUSDT"},
        {"at": NOW - 900, "event": "deployment", "event_kind": "paper",
         "strategy": "donchian-breakout", "symbol": "SOLUSDT"},        # legacy, no source
        {"at": NOW - 1000, "event": "deployment", "event_kind": "live",
         "strategy": "ma-envelope-reversion", "symbol": "VVVUSDT"},    # legacy, no source
    ]
    out = render(pg, d, tmp_path)
    roster = out["agents"]
    assert "GrokBot" in roster and 'data-agentmodal="grokbot"' in roster
    assert ">Connected<" in roster
    assert roster.count('class="agent-card') == 1          # only GrokBot; the no-source rows are no one's
    assert "Claude Code" not in roster
    assert "Not available yet" not in roster               # no placeholder path left
    cp = out["claudepage"]
    assert "GrokBot" in cp and "Not recorded" in cp        # both the grok row and the uncredited rows show
    assert "Claude Code" not in cp


def test_grokbot_connect_modal_has_real_steps(page, d, tmp_path):
    """The 'How it connects' modal for GrokBot is numbered Connect steps (not an 'About' placeholder),
    including the `opentradingagents agent --set grokbot` command."""
    src = (STATIC / "desk-v3.js").read_text()
    assert "opentradingagents agent --set grokbot" in src
    assert "unavailable" not in src                         # the flag and its code path are gone
    assert "acm-plain" not in src and "const soon" not in src and "verb = soon" not in src


# ── the Connect window's agent chooser ───────────────────────────────────────

# the agents offered in the chooser row, in order, with the --set name each one's steps use (Claude
# Code is named for itself, so it has no --set step; "other" fills a name in, so its command keeps the
# <name> placeholder). The key is also what a card's "How it connects" passes to open the window.
WINDOW_AGENTS = [
    ("claudecode", "Claude Code", None),
    ("codex", "Codex", "codex"),
    ("cursor", "Cursor", "cursor"),
    ("gemini-cli", "Gemini CLI", "gemini-cli"),
    ("copilot", "GitHub Copilot", "copilot"),
    ("windsurf", "Windsurf", "windsurf"),
    ("grokbot", "GrokBot", "grokbot"),
    ("other", "Other agent", None),
]


def _copy_cmds(modal_html):
    """Every copyable command in a modal (the data-copy values), HTML-unescaped."""
    import html as _html
    import re
    return [_html.unescape(m) for m in re.findall(r'data-copy="([^"]*)"', modal_html)]


def _selected_tab_key(modal_html):
    """The chooser key whose tab is aria-selected in this modal. A tab button renders
    aria-selected="true|false" ahead of its own data-agenttab, with no '>' between, so the pair
    identifies the selected chip."""
    import re
    m = re.search(r'aria-selected="true"[^>]*?data-agenttab="([^"]+)"', modal_html)
    return m.group(1) if m else None


def test_connect_window_lists_every_agent_in_a_tablist(page, d, tmp_path):
    """The window opens with a chooser row of all eight agents, built as a real tab list (role
    tablist/tab/tabpanel), so a user can pick one and read its steps. The bare command line is not an
    agent and is never offered."""
    html = render(page, d, tmp_path)["modal"]["claudecode"]
    assert 'role="tablist"' in html and 'role="tabpanel"' in html
    assert html.count('role="tab"') == len(WINDOW_AGENTS)         # one tab per agent, no more
    for key, name, _ in WINDOW_AGENTS:
        assert f'data-agenttab="{key}"' in html, key
        assert f">{name}</span>" in html, name
    assert 'data-agenttab="cli"' not in html and ">Command line</span>" not in html


def test_the_default_open_and_card_open_select_the_right_agent(page, d, tmp_path):
    """"+ Connect an agent" opens on Claude Code; a card's "How it connects" opens on that agent. The
    selected key is what the roster card passes as data-agentmodal, so opening from a card selects it."""
    out = render(page, d, tmp_path)
    assert _selected_tab_key(out["modal"]["other"]) == "other"    # the connect link opens "Other agent"
    for key, _, _ in WINDOW_AGENTS:
        assert _selected_tab_key(out["modal"][key]) == key, key
    # the Claude Code tab carries its own aria-selected; the others are not selected in that modal
    cc = out["modal"]["claudecode"]
    assert 'aria-selected="true"' in cc and cc.count('aria-selected="true"') == 1


def test_an_unknown_agent_opens_on_other(page, d, tmp_path):
    """An agent we have no def for (an unknown key) opens the window on 'Other agent', never blank."""
    html = render(page, d, tmp_path)["modal"]["totally-unknown-xyz"]
    assert _selected_tab_key(html) == "other"
    assert "Connect an agent" in html                             # the Other header, not a raw key


def test_each_agent_shows_its_own_true_steps(page, d, tmp_path):
    """Each agent's steps match INSTALL.md: Claude Code uses the two plugin commands then a new
    conversation; the others clone and read their own instruction file (nothing copies skills)."""
    out = render(page, d, tmp_path)["modal"]
    cc = out["claudecode"]
    assert "/plugin marketplace add FortellFi/opentradingagents" in cc
    assert "/plugin install opentradingagents@opentradingagents" in cc
    assert "new conversation" in cc
    assert "--set" not in cc                                       # Claude Code is named for itself
    clone = "git clone https://github.com/FortellFi/opentradingagents.git"
    for key in ("codex", "cursor", "gemini-cli", "copilot", "windsurf", "grokbot", "other"):
        assert clone in out[key], key                             # every other agent clones the repo
    assert "GEMINI.md" in out["gemini-cli"]
    assert ".github/copilot-instructions.md" in out["copilot"]
    assert "AGENTS.md" in out["cursor"] and "AGENTS.md" in out["codex"]
    assert "See the dashboard from another device" in out["grokbot"]   # its cloud-computer pointer stays
    # no step anywhere tells a user to copy skills into a vague folder
    for key, _, _ in WINDOW_AGENTS:
        assert "cp -r skills" not in out[key], key
    assert "cp -r skills" not in (STATIC / "desk-v3.js").read_text()


def test_named_agents_use_the_clone_friendly_name_command(page, d, tmp_path):
    """The others are named with `python3 bin/opentradingagents agent --set <key>`, the form that works
    right after a clone (the bare `opentradingagents` is not installed yet). The one-per-computer note
    sits with the naming step."""
    out = render(page, d, tmp_path)["modal"]
    for key, _, setname in WINDOW_AGENTS:
        if setname is None:
            continue
        assert f"python3 bin/opentradingagents agent --set {setname}" in out[key], key
        # the one-per-computer caveat sits with the naming step for every agent that shares a computer
        # with others. GrokBot runs on its own cloud computer, so it is the one place it does not apply.
        if key != "grokbot":
            assert "One name is saved per computer" in out[key], key  # the OPENTRADINGAGENTS_AGENT caveat
    assert "One name is saved per computer" not in out["grokbot"]


def test_no_placeholder_in_a_copyable_command_except_other(page, d, tmp_path):
    """No command a user can copy carries a <...> placeholder, except the "Other agent" steps, where a
    name must be filled in. The model line is a quiet note, never a copyable command, so its
    OPENTRADINGAGENTS_MODEL placeholder is not in any copy button."""
    out = render(page, d, tmp_path)["modal"]
    for key, _, _ in WINDOW_AGENTS:
        for cmd in _copy_cmds(out[key]):
            if key == "other":
                continue
            assert "<" not in cmd and ">" not in cmd, (key, cmd)
    # the "Other agent" placeholder is exactly the name to fill in, and nothing else
    assert any("--set <name>" in c for c in _copy_cmds(out["other"]))
    # the model line shows the var name but is never a copyable command (no <model> placeholder anywhere)
    for key, _, _ in WINDOW_AGENTS:
        assert 'class="acm-model"' in out[key] and "OPENTRADINGAGENTS_MODEL" in out[key], key
        assert "OPENTRADINGAGENTS_MODEL" not in " ".join(_copy_cmds(out[key])), key
        assert "<model>" not in out[key], key


def test_the_chooser_tabs_carry_proper_roles_and_keyboard_affordances(page, d, tmp_path):
    """A proper tab list: role tablist on the row, role tab with aria-selected and a roving tabindex on
    each chip, and a role tabpanel for the steps. The selected chip is the only one in the tab order."""
    import re
    html = render(page, d, tmp_path)["modal"]["codex"]
    assert 'role="tablist"' in html
    tabs = re.findall(r'<button class="acm-tab[^"]*"[^>]*>', html)
    assert len(tabs) == len(WINDOW_AGENTS)
    for b in tabs:
        assert 'role="tab"' in b and "aria-selected=" in b and "tabindex=" in b
    assert sum('tabindex="0"' in b for b in tabs) == 1            # one chip in the tab order (roving)
    assert sum('aria-selected="true"' in b for b in tabs) == 1
    panel = re.search(r'role="tabpanel"[^>]*', html).group(0)
    assert "aria-labelledby=" in panel


def test_every_window_agent_key_is_accepted_by_the_cli_name_check(strat_home):
    """Every key the window offers, and every name its steps save with `agent --set`, is a name the
    CLI accepts (state.valid_agent_name), so the credit actually lands on that agent. Read straight
    from the module source, so a new agent cannot drift away from the check."""
    import re
    src = (STATIC / "desk-v3.js").read_text()
    # the chooser keys, from the AGENT_TAB_DEFS the window renders
    keys = [k for k, _, _ in WINDOW_AGENTS if k != "other"]
    for key in keys:
        assert state.valid_agent_name(key) == key, key
    # every --set name used in a step (the "other" placeholder <name> is not a real name)
    names = re.findall(r'opentradingagents agent --set ([^\s"<]+)', src)
    for setname in names:
        assert state.valid_agent_name(setname) == setname, setname
    assert {"codex", "cursor", "gemini-cli", "copilot", "windsurf", "grokbot"} <= set(names)


def test_a_missing_source_is_never_credited_and_never_claude(page, d, tmp_path):
    """A journal of only no-source deployment rows: no agent drove the desk, so the roster is its
    empty state with no cards and never a Claude card. The rows still show in the Actions list, as
    'Not recorded', credited to no one."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = [
        {"at": NOW - 900, "event": "deployment", "event_kind": "paper",
         "strategy": "donchian-breakout", "symbol": "SOLUSDT"},
        {"at": NOW - 1000, "event": "deployment", "event_kind": "live",
         "strategy": "ma-envelope-reversion", "symbol": "VVVUSDT"},
    ]
    out = render(pg, d, tmp_path)
    roster = out["agents"]
    assert "No agent has driven this desk yet" in roster
    assert 'class="agent-card' not in roster and "Claude Code" not in roster
    cp = out["claudepage"]
    assert "Not recorded" in cp and "Claude Code" not in cp
    assert "No agent actions yet" not in cp                # there ARE actions, just uncredited


def test_a_dashboard_change_is_not_an_agent_action(page, d, tmp_path):
    """A deployment made in the dashboard carries source 'dashboard'. The page says 'Changes you make
    in this dashboard are not listed here', so it is neither a roster card nor an Actions row."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = [
        {"at": NOW - 10, "event": "deployment", "event_kind": "paper", "source": "dashboard",
         "strategy": "coppock-curve-turn", "symbol": "ONDOUSDT"},
    ]
    out = render(pg, d, tmp_path)
    assert "No agent has driven this desk yet" in out["agents"]
    assert "No agent actions yet" in out["claudepage"]


def test_agents_log_distinguishes_no_actions_from_a_filter_miss(page, d, tmp_path):
    """With nothing logged and no filter, the Actions list says there are no actions yet, not that
    nothing matches a filter; a real filter miss keeps the 'No matching actions' wording."""
    pg = json.loads(json.dumps(page)); pg["trading"]["journal"] = []
    empty = render(pg, d, tmp_path)["claudepage"]
    assert "No agent actions yet" in empty and "No matching actions" not in empty
    # the filter-miss wording is still there for when the log has entries that a filter hides
    src = (STATIC / "desk-v3.js").read_text()
    assert "No matching actions" in src and "all.length === 0" in src


def test_agents_roster_empty_state_carries_a_connect_link(page, d, tmp_path):
    """With no agent action logged, the roster shows one clear empty state with the connect link, not a
    grid of empty cards."""
    pg = json.loads(json.dumps(page)); pg["trading"]["journal"] = []
    html = render(pg, d, tmp_path)["agents"]
    assert "No agent has driven this desk yet" in html
    # the empty-state link opens the window on the first choice (Claude Code), not on "Other agent"
    assert 'data-agentmodal="claudecode">+ Connect an agent' in html
    assert 'data-agentmodal="other"' not in html                  # the generic link is no longer "other"
    assert 'class="agent-card' not in html                        # no cards at all when nobody has acted


def test_agents_page_has_two_chips_a_true_title_and_pins_risk_changes(page, d, tmp_path):
    """Review step 4 (Agents page): two filter chips only (Everything / Risk changes), a title that is
    true (CLI changes, not dashboard changes), the lifetime action count no longer repeated at the top,
    and the per-row MODEL field cut."""
    html = render(page, d, tmp_path)["claudepage"]
    assert 'data-cpfilter="all"' in html and 'data-cpfilter="risk"' in html   # two chips
    assert ">Everything<" in html and ">Risk changes<" in html
    for gone in ('data-cpfilter="build"', 'data-cpfilter="trade settings"', 'data-cpfilter="paper"'):
        assert gone not in html                                   # the eight per-type chips are gone
    assert "at the command line" in html and "not listed here" in html   # the title is true
    assert 'class="ap-top ap-metaonly"' not in html              # the repeated "N actions" line is gone
    assert 'class="ap-controls quiet"' in html                   # search + When demoted


def test_merged_dot_tooltip_is_structured(page, d, tmp_path):
    """Round 9 B: the trade-dot tooltip has a header (N trades + net P&L), the close time, one aligned
    row per trade (market, exit tag, P&L with a small est. mark), at most three rows, then '+N more'."""
    tip = render(page, d, tmp_path)["dottip"]
    assert "5 trades" in tip and "net " in tip
    assert "+2 more" in tip                                        # count 5, three shown
    assert "Target" in tip and "Stop" in tip and "Signal" in tip  # short exit tags
    assert 'class="ctd-est"' in tip and "est. = estimated, not a venue fill" in tip
    assert "closed at the exchange" not in tip                    # no long label lines


def test_merged_dot_net_covers_every_member(page, d, tmp_path):
    """The merged dot counts and nets EVERY close, even though only three rows are shown."""
    T = NOW
    pnls = [5.0, -3.0, 4.0, 2.0, -1.0]
    pg = json.loads(json.dumps(page))
    pg["trading"]["connections"] = [{"name": "c", "kind": "ccxt", "exchange": "x", "baseline_equity": 1000.0, "testnet": False}]
    pg["trading"]["positions"] = []
    pg["trading"]["journal"] = [
        {"at": T - 2 * 86400 + i * 60, "event": "closed", "connection": "c", "strategy": "s",
         "symbol": "S%dUSDT" % i, "side": "long", "entry": 10.0, "exit": 11.0, "pnl": p, "reason": "exit signal"}
        for i, p in enumerate(pnls)]
    chart = _eq_chart(render(pg, d, tmp_path)["live"])
    merged = [dd for dd in chart["dots"] if dd["n"] > 1]
    assert merged, "expected a merged dot"
    big = max(merged, key=lambda dd: dd["n"])
    assert big["n"] == 5 and len(big["mem"]) == 3                  # all five counted, three shown
    assert abs(big["net"] - sum(pnls)) < 1e-6                      # net covers every member


def _eq_chart(html):
    """Decode the account chart's data-chart payload (the first chart inside the account card)."""
    import json, re, urllib.parse
    i = html.index('class="d3-eq"')
    m = re.search(r'data-chart="([^"]+)"', html[i:])
    assert m, "no account chart payload"
    return json.loads(urllib.parse.unquote(m.group(1)))


def test_account_chart_dots_match_past_positions(page, d, tmp_path):
    """Round 8 B: the trade dots are the same closed-trade list as Past positions (the dedupe, the
    exclusion of a trade whose position is still open, and the merge of near-in-time closes into one
    dot with a count and net P&L)."""
    T = NOW
    pg = json.loads(json.dumps(page))
    pg["trading"]["connections"] = [{"name": "c", "kind": "ccxt", "exchange": "x", "baseline_equity": 1000.0, "testnet": False}]
    pg["trading"]["positions"] = [{"connection": "c", "symbol": "ZZZUSDT", "side": "long", "entry": 5.0, "strategy": "s", "qty": 1}]
    pg["trading"]["journal"] = [
        {"at": T - 6 * 86400, "event": "closed", "connection": "c", "strategy": "s", "symbol": "ZZZUSDT", "side": "long", "entry": 5.0, "exit": 5.2, "pnl": 2.0, "reason": "exit signal"},
        {"at": T - 5 * 86400, "event": "closed", "connection": "c", "strategy": "s", "symbol": "AAAUSDT", "side": "long", "entry": 10.0, "exit": 11.0, "pnl": 10.0, "reason": "exit signal"},
        {"at": T - 2 * 86400, "event": "closed", "connection": "c", "strategy": "s", "symbol": "BBBUSDT", "side": "long", "entry": 20.0, "exit": 21.0, "pnl": 5.0, "reason": "exit signal"},
        {"at": T - 2 * 86400 + 3600, "event": "closed", "connection": "c", "strategy": "s", "symbol": "CCCUSDT", "side": "long", "entry": 30.0, "exit": 29.0, "pnl": -3.0, "reason": "exit signal"},
    ]
    chart = _eq_chart(render(pg, d, tmp_path)["live"])
    assert chart["mode"] == "s"
    dots = chart["dots"]
    assert sum(dd["n"] for dd in dots) == 3                      # 4 closes minus the one still open (ZZZ)
    merged = [dd for dd in dots if dd["n"] > 1]
    assert len(merged) == 1 and merged[0]["n"] == 2              # BBB and CCC are close in time -> one dot
    assert abs(merged[0]["net"] - 2.0) < 1e-6                    # 5 + (-3)
    syms = [m["s"] for dd in dots for m in dd["mem"]]
    assert "ZZZ" not in syms and "AAA" in syms and "BBB" in syms


def test_account_chart_dots_sit_on_the_line(page, d, tmp_path):
    """Round 8b: every trade dot sits on the plotted line (its y equals the line's own value at the
    dot's x), even where closes are merged, so no dot floats off the curve."""
    T = NOW
    pg = json.loads(json.dumps(page))
    pg["trading"]["connections"] = [{"name": "c", "kind": "ccxt", "exchange": "x", "baseline_equity": 1000.0, "testnet": False}]
    pg["trading"]["positions"] = []
    pg["trading"]["journal"] = [
        {"at": T - 5 * 86400, "event": "closed", "connection": "c", "strategy": "s", "symbol": "AAAUSDT", "side": "long", "entry": 10.0, "exit": 11.0, "pnl": 10.0, "reason": "exit signal"},
        {"at": T - 2 * 86400, "event": "closed", "connection": "c", "strategy": "s", "symbol": "BBBUSDT", "side": "long", "entry": 20.0, "exit": 21.0, "pnl": 5.0, "reason": "exit signal"},
        {"at": T - 2 * 86400 + 3600, "event": "closed", "connection": "c", "strategy": "s", "symbol": "CCCUSDT", "side": "long", "entry": 30.0, "exit": 29.0, "pnl": -3.0, "reason": "exit signal"},
        {"at": T - 86400, "event": "closed", "connection": "c", "strategy": "s", "symbol": "DDDUSDT", "side": "short", "entry": 5.0, "exit": 4.5, "pnl": 8.0, "reason": "exit signal"},
    ]
    chart = _eq_chart(render(pg, d, tmp_path)["live"])
    xs, v, mn, mx = chart["xs"], chart["v"], chart["min"], chart["max"]
    span = (mx - mn) or 1

    def line_y_at(x):
        if x <= xs[0]:
            eq = v[0]
        elif x >= xs[-1]:
            eq = v[-1]
        else:
            eq = v[-1]
            for k in range(1, len(xs)):
                if x <= xs[k]:
                    a, b = xs[k - 1], xs[k]
                    f = (x - a) / ((b - a) or 1)
                    eq = v[k - 1] + (v[k] - v[k - 1]) * f
                    break
        return (mx - eq) / span * 100

    assert chart["dots"]
    assert any(dd["n"] > 1 for dd in chart["dots"])              # BBB and CCC merge, so a merged dot exists
    for dd in chart["dots"]:
        assert abs(dd["y"] - line_y_at(dd["x"])) < 0.6, (dd, line_y_at(dd["x"]))   # within ~1px of the line


def test_all_view_shows_per_account_percent(page, d, tmp_path):
    """Round 8 C: All with two or more live accounts shows one % line per account from its own
    baseline, so a $100 and a $10,000 account compare fairly. Each line is (value - baseline)/baseline,
    starting at 0%."""
    T = NOW
    pg = json.loads(json.dumps(page))
    pg["trading"]["connections"] = [
        {"name": "small", "kind": "ccxt", "exchange": "x", "baseline_equity": 100.0, "testnet": False},
        {"name": "big", "kind": "ccxt", "exchange": "y", "baseline_equity": 10000.0, "testnet": False},
    ]
    pg["trading"]["positions"] = []
    pg["trading"]["journal"] = [
        {"at": T - 3 * 86400, "event": "closed", "connection": "small", "strategy": "s", "symbol": "AAAUSDT", "side": "long", "entry": 1.0, "exit": 1.1, "pnl": -4.0, "reason": "exit signal"},
        {"at": T - 2 * 86400, "event": "closed", "connection": "big", "strategy": "s", "symbol": "BBBUSDT", "side": "long", "entry": 1.0, "exit": 1.1, "pnl": 200.0, "reason": "exit signal"},
    ]
    chart = _eq_chart(render(pg, d, tmp_path)["heroall"])
    assert chart["mode"] == "m"
    assert len(chart["series"]) == 2
    for s in chart["series"]:
        b = s["u"][0]                                           # each series starts at its baseline
        assert abs(s["p"][0]) < 0.05                            # ... which is 0%
        assert abs(s["p"][-1] - (s["u"][-1] - b) / b * 100) < 0.05   # % is of its own baseline
    # small (-$4 on $100 = -4%) and big (+$200 on $10,000 = +2%)
    assert sorted(round(s["p"][-1], 1) for s in chart["series"]) == [-4.0, 2.0]


def test_all_view_with_one_live_account_falls_back_to_single(page, d, tmp_path):
    """Round 8: the per-account % view is only for two or more live accounts. With one live account,
    All falls back to the single-account chart (two scales + dots), not a one-line % chart."""
    chart = _eq_chart(render(page, d, tmp_path)["heroall"])
    assert chart["mode"] == "s"                                 # the default fixture has one live account


def _past_html(page, d, tmp_path, journal, positions=None):
    """Render the Past positions tab over a synthetic journal (no real account ids or values)."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = journal
    pg["trading"]["positions"] = positions or []
    return render(pg, d, tmp_path)["pospast"]


def test_past_positions_pairs_the_opened_event_for_held_and_label(page, d, tmp_path):
    """(2a/2d) A closed event is paired with the latest earlier opened of the same venue, strategy,
    market and entry, giving Held and the stop/target to check the label against. Here the exit sits
    inside 25% of the entry-to-target distance, so the label is 'target' and Held is a duration."""
    j = [
        {"at": NOW - 5000, "event": "opened", "connection": "demo", "strategy": "s1", "symbol": "AAAUSDT",
         "side": "long", "entry": 100.0, "opened_at": NOW - 5000, "stop": 95.0, "target": 110.0},
        {"at": NOW - 1000, "event": "closed", "connection": "demo", "strategy": "s1", "symbol": "AAAUSDT",
         "side": "long", "entry": 100.0, "exit": 109.8, "pnl": 9.5, "qty": 1, "estimated": False,
         "reason": "target hit at the exchange"},
    ]
    html = _past_html(page, d, tmp_path, j)
    assert 'How it closed">target<' in html
    assert 'data-label="Held">1h<' in html                          # paired, so Held is a duration
    assert 'data-label="Opened">n/a<' not in html                   # paired, so Opened is not n/a


def test_past_positions_downgrades_a_profitable_short_mislabelled_as_stop(page, d, tmp_path):
    """(2d) A profitable short exit that the old journal calls 'stop-loss hit' cannot be a stop: the
    exit is nowhere near the paired stop, so the label downgrades to 'closed at the exchange'. Labels
    are only ever downgraded, never upgraded."""
    j = [
        {"at": NOW - 6000, "event": "opened", "connection": "demo", "strategy": "s2", "symbol": "BBBUSDT",
         "side": "short", "entry": 700.0, "opened_at": NOW - 6000, "stop": 721.0, "target": 650.0},
        {"at": NOW - 1200, "event": "closed", "connection": "demo", "strategy": "s2", "symbol": "BBBUSDT",
         "side": "short", "entry": 700.0, "exit": 616.0, "pnl": 82.0, "qty": 1, "estimated": False,
         "reason": "stop-loss hit at the exchange"},
    ]
    html = _past_html(page, d, tmp_path, j)
    assert 'How it closed">closed at the exchange<' in html
    assert ">stop<" not in html


def test_past_positions_marks_estimated_closes(page, d, tmp_path):
    """(2c) estimated=true gets a small muted 'est.' after P&L with a short hover."""
    j = [
        {"at": NOW - 7000, "event": "opened", "connection": "demo", "strategy": "s3", "symbol": "CCCUSDT",
         "side": "long", "entry": 50.0, "opened_at": NOW - 7000, "stop": 48.0, "target": 55.0},
        {"at": NOW - 1300, "event": "closed", "connection": "demo", "strategy": "s3", "symbol": "CCCUSDT",
         "side": "long", "entry": 50.0, "exit": 54.9, "pnl": 4.8, "qty": 1, "estimated": True,
         "reason": "target hit at the exchange"},
    ]
    html = _past_html(page, d, tmp_path, j)
    assert 'class="pp-est"' in html and "Estimated, not a venue fill" in html
    assert 'How it closed">target<' in html


def test_past_positions_handles_unfilled_closes(page, d, tmp_path):
    """(2b) A close with exit null is dropped as a duplicate when a real fill for the same position
    follows within 120s; otherwise it shows with 'no fill recorded' and P&L n/a."""
    j = [
        {"at": NOW - 2000, "event": "closed", "connection": "demo", "strategy": "s4", "symbol": "DDDUSDT",
         "side": "long", "entry": 10.0, "exit": None, "pnl": None, "estimated": True, "reason": "exit signal"},
        {"at": NOW - 1940, "event": "closed", "connection": "demo", "strategy": "s4", "symbol": "DDDUSDT",
         "side": "long", "entry": 10.0, "exit": 10.4, "pnl": 0.4, "qty": 1, "estimated": False, "reason": "exit signal"},
        {"at": NOW - 1500, "event": "closed", "connection": "demo", "strategy": "s5", "symbol": "EEEUSDT",
         "side": "long", "entry": 20.0, "exit": None, "pnl": None, "estimated": False, "reason": "exit signal"},
    ]
    html = _past_html(page, d, tmp_path, j)
    # the DDD unfilled close is dropped; its fill (exit 10.4) is the DDD row shown
    assert "10.4" in html
    # only the EEE unfilled close survives, so 'no fill recorded' shows once (table + card = 2)
    assert html.count("no fill recorded") == 2


def test_past_positions_excludes_positions_still_open_now(page, d, tmp_path):
    """(2e) A close whose venue, market, side and entry match a position that is open right now is not
    a past position and is left out."""
    j = [
        {"at": NOW - 1100, "event": "closed", "connection": "demo", "strategy": "s6", "symbol": "FFFUSDT",
         "side": "short", "entry": 56.86, "exit": 55.0, "pnl": 1.5, "qty": 1, "estimated": True,
         "reason": "target hit at the exchange"},
    ]
    pos = [{"connection": "demo", "symbol": "FFFUSDT", "side": "short", "entry": 56.86, "strategy": "s6",
            "qty": 1, "stop": 58.0, "target": 52.0, "opened_at": NOW - 3000}]
    html = _past_html(page, d, tmp_path, j, pos)
    assert "FFF" not in html
    assert "pos-empty" in html


def test_positions_tabs_have_calm_empty_states(page, d, tmp_path):
    """With nothing open and an empty journal, both tabs show one calm empty line, not a blank
    table."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["positions"] = []
    pg["trading"]["journal"] = []
    out = render(pg, d, tmp_path)
    for tab in ("posopen", "pospast"):
        assert "pos-empty" in out[tab], tab


def test_the_activity_page_is_themed_grouped_and_detailed(page, d, tmp_path):
    html = render(page, d, tmp_path)["activity"]
    # themed, not raw: a themed search box and themed selects (no native select)
    assert 'class="tb-search ap-search"' in html and 'data-tsel="ap.strat"' in html
    assert "<select" not in html
    # a day-grouped timeline with type icons
    assert 'class="ap-dayh"' in html and 'class="ap-ic' in html and 'class="ap-timeline"' in html
    # structured per-event detail, with a redacted-safe short order id
    assert 'class="ap-det"' in html and 'class="ap-dkv"' in html
    assert ">Exit<" in html and ">Reason<" in html                # the ma-envelope close carries these


def test_the_activity_card_is_calm_and_links_out_not_expands(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    assert 'data-actshowall' not in html                          # the in-place expand is gone
    # a full-slots or held skip is a neutral "skipped" event, not the red "refused"
    assert 'class="eglyph skipped"' in html
    assert "slots in use" in html or "held by" in html            # the calm skip reason, not generic


def _activity_journal(page, d, journal, tmp_path):
    """Render the Activity page and the Overview feed over a synthetic journal (demo data only)."""
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = journal
    out = render(pg, d, tmp_path)
    return out["activity"], out["live"]


def test_activity_shows_the_miss_and_exit_warnings(page, d, tmp_path):
    """The v3 Activity dropped the engine's position-tracking warnings, so a position kept open with
    its stop still live, one booked closed after going missing, or a missed exit being caught up were
    invisible. Each now renders as a warning (risk glyph), with short calm text and the side."""
    journal = [
        {"at": NOW - 10, "event": "missing_but_protected", "symbol": "AAAUSDT", "side": "long",
         "connection": "fortell-eval", "message": "The venue's read did not show it, but its stop is live."},
        {"at": NOW - 20, "event": "closed_after_missing", "symbol": "BBBUSDT", "side": "short",
         "connection": "fortell-eval", "message": "Booked closed; leftover orders cancelled."},
        {"at": NOW - 30, "event": "exit_caught_up", "symbol": "CCCUSDT", "side": "long",
         "connection": "fortell-eval", "message": "The exit was not sent then. Your agent is closing it now."},
    ]
    ap, _ = _activity_journal(page, d, journal, tmp_path)
    assert "not shown, stop live" in ap and "kept open" in ap            # missing_but_protected
    assert "closed after missing" in ap and "leftover orders cancelled" in ap
    assert "exit caught up" in ap and "closing it now" in ap
    # each is a warning (risk glyph), not a close and not a refused order
    assert ap.count('class="ap-ic risk"') >= 3
    assert "AAA" in ap and "BBB" in ap and "CCC" in ap


def test_activity_shows_an_unknown_event_that_carries_a_message(page, d, tmp_path):
    """The generic fallback: an event the page does not name but that carries a `message` is shown with
    that message instead of being dropped, on both the Activity page and the Overview feed, so a future
    engine event is never invisible. The message is escaped like every other row."""
    msg = "Venue said <b>halt</b> & retry"
    journal = [{"at": NOW - 3, "event": "some_future_engine_event", "symbol": "ZZZUSDT", "side": "long",
                "connection": "fortell-eval", "message": msg}]
    ap, live = _activity_journal(page, d, journal, tmp_path)
    for html in (ap, live):
        assert "Venue said" in html and "retry" in html                  # the message is shown, not dropped
        assert "&lt;b&gt;halt&lt;/b&gt;" in html and "&amp;" in html      # and escaped, not live markup
        assert "<b>halt</b>" not in html


def test_an_agent_action_with_a_message_is_never_a_warning_on_the_overview(page, d, tmp_path):
    """The Overview feed leaves agent actions out. One that carries a message must not come back
    through the fallback as an engine warning."""
    journal = [{"at": NOW - 3, "event": "some_agent_action", "source": "claude-code",
                "message": "agent note zzz"}]
    _, live = _activity_journal(page, d, journal, tmp_path)
    assert "agent note zzz" not in live


def test_a_failed_close_reads_close_failed_not_order_refused(page, d, tmp_path):
    """A failed CLOSE means the position is STILL OPEN and the close is retried; it must not read as a
    refused order (which sounds as if nothing opened). It keeps the refused style/colour but says
    'close failed · trying again', with the side when known."""
    journal = [{"at": NOW - 5, "event": "failed", "action": "close", "symbol": "SOLUSDT", "side": "long",
                "connection": "fortell-eval", "attempt": 2, "reason": "venue timeout", "error": "503"}]
    ap, _ = _activity_journal(page, d, journal, tmp_path)
    assert "close failed" in ap and "trying again" in ap
    assert "SOL" in ap
    # the row is not worded as a refused order
    i = ap.index("close failed")
    assert "order refused" not in ap[max(0, i - 80):i + 80]


def test_an_agent_action_from_the_cli_shows_on_activity(page, d, tmp_path):
    """The CLI stamps `source: "claude-code"` (and a bare command line "cli"), not "claude". The
    Activity feed matched only source === "claude", so an agent's own actions were dropped. They now
    show through the shared isClaudeAction helper, and the legacy "claude" rows still work."""
    journal = [
        {"at": NOW - 4, "event": "limits_set", "source": "claude-code", "changed": {"max_total_loss_usd": 5.5}},
        {"at": NOW - 6, "event": "kill_switch", "source": "cli", "on": True},
        {"at": NOW - 8, "event": "trade_settings", "source": "claude", "mode": "auto",
         "symbol": "ONDOUSDT", "strategy": "coppock-curve-turn"},
    ]
    ap, _ = _activity_journal(page, d, journal, tmp_path)
    assert "Claude limits_set" in ap                                     # claude-code agent action shown
    assert "Claude kill_switch" in ap                                    # cli agent action shown
    assert "Switched" in ap or "to auto" in ap                           # legacy "claude" row still works


def test_no_user_facing_journal_event_is_dropped_by_activity(page, d, tmp_path):
    """Collect every event the engine journals with a human `message` from trader.py (those are written
    for the user to read) and assert none is dropped by the Activity feed: each renders a row that
    carries its market, through a named branch or the generic message fallback."""
    import re
    trader = (STATIC.parent / "trader.py").read_text()
    events, cur = set(), None
    for line in trader.splitlines():
        m = re.search(r'_journal\(\s*"(\w+)"', line)
        if m:
            cur = m.group(1)
        elif line.rstrip().endswith("_journal("):
            cur = "__NEXT__"
        elif cur == "__NEXT__":
            m2 = re.match(r'\s*"(\w+)"', line)
            if m2:
                cur = m2.group(1)
        if "message=" in line and cur and cur != "__NEXT__":
            events.add(cur)
    assert events, "expected message-bearing journal events in trader.py"
    for ev in sorted(events):
        journal = [{"at": NOW - 5, "event": ev, "symbol": "QQQUSDT", "side": "long",
                    "connection": "fortell-eval", "message": f"demo message for {ev}"}]
        ap, _ = _activity_journal(page, d, journal, tmp_path)
        assert "QQQ" in ap, f"{ev}: a user-facing journal event is dropped by Activity"


def test_each_stage_has_a_demoted_sort_and_no_search(page, d, tmp_path):
    """Review step 4 (Desk): the per-stage search box is cut (few cards, and the stage tiles already
    filter). Sort stays but is demoted to a quiet control on the right -- no search input, no N-of-M
    count bar."""
    out = render(page, d, tmp_path)
    stages = {
        "backtest": ["Steadiness", "Return", "Worst drop", "Trades", "Newest"],
        "paper": ["Closest to verdict", "Win rate", "Return", "Days"],
        "live": ["Nearest stop", "P&amp;L", "At risk", "Name"],
    }
    for stage, opts in stages.items():
        html = out[stage]
        assert 'class="d3-toolbar quiet"' in html and f'data-tsel="sort.{stage}"' in html   # demoted themed sort
        assert 'type="search"' not in html and 'data-tbcount' not in html   # the search box and count are gone
        assert "<select" not in html                                    # no raw native select
        for o in opts:
            assert f">{o}</div>" in html, (stage, o)                    # the sort option label in a themed menu


def test_the_pipeline_header_counts_real_stages_and_filters(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    for lab in ("Describe", "Backtest", "Paper", "Live"):
        assert lab in html                                           # the pipeline tile labels
    assert 'data-stage="paper"' in html and 'data-stage="live"' in html
    assert "2 positions open" in html                             # Live sub-line counts positions
    assert 'data-stage="live" aria-pressed="true"' in html        # Live is the current stage
    # the tile subtitle says what it counts, not a bare "passed a test"
    assert "2 tested · 1 passed" in html                          # Backtest: 2 run, 1 passed
    # the status icon carries meaning: amber for a mixed backtest, red for a live attention
    assert "ring s-amber" in html and "ring s-red" in html
    # a structured hover with the counts by status; the Backtest hover is only what was tested
    # (passed + failed), so the rows sum to the tile and "not run" is not counted as tested (item 11)
    assert ">Passed<" in html and ">Failed<" in html                           # Backtest tile hover rows
    assert ">Needs attention<" in html and ">Skipped<" in html                 # Live tile hover rows


def test_pipeline_tile_words_are_stage_specific(page, d, tmp_path):
    """Round 9: each tile's status word says what its colour means for that stage, never the generic
    'healthy' / 'check' / 'empty'. The fixture has a live strategy near its stop (Live needs attention)
    and one failed backtest of two (Backtest some failed)."""
    html = render(page, d, tmp_path)["live"]
    for generic in (">healthy<", ">check<", ">empty<", ">attention<"):
        assert generic not in html
    assert ">needs attention<" in html                            # Live
    assert ">some failed<" in html                                # Backtest


def test_the_live_count_agrees_between_the_pipeline_tile_and_the_meta(page, d, tmp_path):
    """Round 5 item 4: one definition of 'live' everywhere. The Desk Live tile and the Overview/Desk
    meta line both count DISTINCT live strategies, so the numbers never disagree (the meta used to count
    strategy x market deployments and read 9 while the tile read 7)."""
    import re
    html = render(page, d, tmp_path)["live"]
    meta = re.search(r'data-livecount="(\d+)"', html)
    assert meta, "no meta live count"
    tiles = re.findall(r'<button class="d3-pstep[^>]*data-stage="live".*?<span class="pc">(\d+)</span>', html, re.S)
    assert tiles, "no Live tile count"
    assert int(tiles[0]) == int(meta.group(1)), f"Live tile {tiles[0]} != meta {meta.group(1)}"


def test_every_pipeline_tile_number_equals_the_sum_of_its_hover_rows(page, d, tmp_path):
    """Item 11: a stage tile's big number must equal exactly the sum of its hover's status rows, so the
    header never disagrees with itself (e.g. Live 9 but hover 4+0+3=7)."""
    import re
    html = render(page, d, tmp_path)["live"]
    # each tile is a <button class="d3-pstep ..."> with <span class="pc">N</span> and a hover whose
    # rows are <span class="tip-k">label</span><span class="tip-v">value</span>
    tiles = re.findall(r'<button class="d3-pstep[^>]*>(.*?)</button>', html, re.S)
    assert len(tiles) == 4, f"expected 4 pipeline tiles, found {len(tiles)}"
    seen = {}
    for t in tiles:
        label = re.search(r'<span class="ring[^"]*"></span>([A-Za-z]+)</span>', t)
        pc = re.search(r'<span class="pc">(\d+)</span>', t)
        assert pc, f"tile has no numeric count: {t[:120]}"
        rows = re.findall(r'<span class="tip-v">(-?\d+)</span>', t)
        total = sum(int(v) for v in rows)
        assert total == int(pc.group(1)), (
            f"{label.group(1) if label else '?'} tile shows {pc.group(1)} but its hover rows sum to {total}: {rows}")
        if label:
            seen[label.group(1)] = True
    assert {"Describe", "Backtest", "Paper", "Live"} <= set(seen)


def test_describe_stage_replaces_the_idea_list(page, d, tmp_path):
    """The first pipeline step is Describe: how to tell an agent an idea (example prompts with copy
    buttons), what happens next, and three starter ideas from the library (round 4 items 2 + 14). The
    "Ideas you described" chip list is gone; strategy cards live in Backtest/Paper/Live."""
    out = render(page, d, tmp_path)
    assert ">Describe<" in out["live"]                                    # the first pipeline tile is Describe
    stage = out["ideastage"]
    assert 'class="ds-wrap"' in stage and "Describe an idea" in stage     # the idea stage IS Describe
    ds = out["describe"]
    assert "Example prompts" in ds and "What happens next" in ds
    assert 'class="ds-copy"' in ds and "data-copy=" in ds                 # copyable example prompts
    assert 'class="snm ds-idea"' not in ds                               # the "ideas you described" chips are gone (item 2)
    assert "Ideas to start from" in ds and 'class="ds-seed lc"' in ds     # three library starters (item 14)
    assert "data-libteaser=" in ds                                        # a starter opens its library page


def test_overview_prefers_the_live_venue_balance_with_estimate_fallback(page, d, tmp_path):
    """Live accounts (PR #79) wired into Desk v3: the Overview account value prefers the venue's own
    live balance (trading.live_accounts) when present, computes room to the user's floor from it, shows
    the venue's own loss room labelled as the venue's and an 'as of' time; it falls back to the
    estimate, labelled, when the live read is missing."""
    # default fixture has no live_accounts -> the estimate, labelled
    live = render(page, d, tmp_path)["live"]
    assert "$98.10" in live                                       # the estimate (100 - 3 realised + 1.1 open)
    assert "Estimate" in live and "not read yet" in live          # labelled as an estimate
    # a live read: the venue's own balance wins, with "as of" and the venue's own loss room
    pg2 = {**page, "trading": {**page["trading"], "live_accounts": {
        "fortell-eval": {"balance": 112.40, "loss_room": 7.9, "as_of": NOW - 30, "error": None}}}}
    lv = render(pg2, d, tmp_path)["live"]
    assert "$112.40" in lv and "$98.10" not in lv                 # the live balance, not the estimate
    assert "Live balance" in lv and "as of" in lv                 # the live read, dated
    assert "loss room" in lv and "$7.90" in lv                    # the venue's own loss room, labelled


def test_limits_card_follows_the_venue_scope(page, d, tmp_path):
    """Item A: the Limits card follows the global venue selector. A single venue in scope lists that
    venue's own floor/room (tagged "per venue") plus the global caps (tagged "global"). 'All' is a
    table with one column per connected venue and a Global column, so numbers line up. No paper column."""
    out = render(page, d, tmp_path)
    live = out["live"]                                              # single venue in scope
    assert 'class="d3-lim"' in live and ">Room left<" in live and ">Loss floor<" in live
    assert ">per venue<" in live and ">global<" in live            # each row labelled
    assert "Total loss floor" not in live                          # the floor is a per-venue row now
    # two connected venues, scope All: a table with a column per venue plus a Global column
    pg2 = {**page, "trading": {**page["trading"], "connections": page["trading"]["connections"] + [
        {"name": "binance-main", "kind": "ccxt", "exchange": "binanceusdm", "baseline_equity": 500,
         "capital_usd": 500, "testnet": False}]}}
    allview = render(pg2, d, tmp_path)["heroall"]
    assert 'class="d3-limtbl"' in allview                              # a per-venue table (one column per venue)
    assert "Global caps" in allview and 'class="d3-limg"' in allview   # global caps stacked below, not a column
    # the per-venue table has no paper column (and no clipped Global column)
    tbl = allview[allview.index("d3-limtbl"):allview.index("</table>", allview.index("d3-limtbl"))]
    assert "Paper" not in tbl and "Global" not in tbl


def test_zero_venue_overview_is_paper_only_not_a_dead_end(page, d, tmp_path):
    """Step 5: with no venue connected and no paper track yet, the Overview shows the paper account you
    already have (the practice notional) and one clear next step, not a dead 'No account yet'. The
    global caps stay visible even though no venue is connected."""
    pg0 = json.loads(json.dumps(page)); pg0["trading"]["connections"] = []
    d0 = json.loads(json.dumps(d)); d0["paper"] = []
    html = render(pg0, d0, tmp_path)["live"]
    assert "No account yet" not in html
    assert "Paper only" in html and "Describe a strategy" in html       # the paper account + next step
    assert f"$10,000" in html                                           # the practice notional
    assert 'class="d3-lim"' in html and ">Open positions<" in html      # limits still visible
    assert 'class="gv"' not in html                                     # no venue selector with nothing to scope


def test_room_is_never_summed_across_venues_on_the_hero(page, d, tmp_path):
    """Step 3: one venue's room cannot pay for another's loss, so with two or more floored venues the
    aggregated hero does NOT show a single summed 'Room left' headline or summed worst case / past
    floor stats. Each venue's room is carried per venue (the Limits-card table) and the per-venue
    breach alert instead. A single floored venue keeps its own honest figures."""
    pg2 = {**page, "trading": {**page["trading"], "connections": page["trading"]["connections"] + [
        {"name": "binance-main", "kind": "ccxt", "exchange": "binanceusdm", "baseline_equity": 500,
         "capital_usd": 500, "testnet": False}]}}
    allview = render(pg2, d, tmp_path)["heroall"]
    nums = allview[allview.index('class="d3-nums"'):allview.index('class="d3-eq"')]
    assert ">Room left<" not in nums                                # not summed into one headline
    # the summed worst case / past floor stats are dropped (they live only in the single-venue card)
    assert "worst case" not in allview and "past floor" not in allview
    # but the per-venue story is still told: the Limits table keeps a Room left row per venue
    assert 'class="d3-limtbl"' in allview and ">Room left<" in allview
    # a single floored venue keeps its own honest Room left headline and stats
    one = render(page, d, tmp_path)["heroall"]
    assert ">Room left<" in one[one.index('class="d3-nums"'):one.index('class="d3-eq"')]


def test_trading_mode_controls_are_in_the_new_ui(page, d, tmp_path):
    """Round 9: the Off/Ask/Auto trading-mode controls live on the strategy's detail page only, not on
    the Desk card. The card shows the current mode as a chip; the switch moved to the detail page, with
    the same data-mx / data-mxmode / data-mxadd attributes and the same /api/trade-settings handler
    (Auto still asks for its confirmation)."""
    out = render(page, d, tmp_path)
    live = out["live"]
    assert "data-modechip=" not in live                              # no inline mode control on the card
    assert "data-mxmode=" not in live                                # the Off/Ask/Auto switch is not on the card
    assert 'class="gc-mode ' in live                                 # the card still shows the current mode chip
    det = out["livedetail"]
    assert 'class="mxctl"' in det                                     # the full control on the live detail page
    assert "Set how this strategy places orders" in det              # the detail page says where to change it
    assert 'data-mxmode="off"' in det and 'data-mxmode="ask"' in det and 'data-mxmode="auto"' in det
    # the control keys the request by strategy|symbol|venue, exactly as the classic step did
    assert 'data-mx="ma-envelope-reversion|VVVUSDT|fortell-eval"' in det
    for word in (">Off</button>", ">Ask</button>", ">Auto</button>"):
        assert word in det, word
    # the shared handler posts the same request Classic posted, and Auto still asks for confirmation
    desk = (STATIC / "desk.js").read_text()
    assert 'post("/api/trade-settings"' in desk and "askConfirm" in desk
    assert "dataset.mxadd" in desk               # "trade it on another exchange" handler is wired
    # the new control renders the add button when another connection is free (second venue, one on)
    pg2 = {**page, "trading": {**page["trading"], "connections": page["trading"]["connections"] + [
        {"name": "binance-main", "kind": "ccxt", "exchange": "binanceusdm", "capital_usd": 500, "testnet": False}]}}
    det2 = render(pg2, d, tmp_path)["livedetail"]
    assert "data-mxadd=" in det2                  # add-an-exchange button shows when a venue is free


def test_live_stage_shows_a_card_per_strategy_with_a_sparkline(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    assert html.count('class="d3-gcard') == 4
    assert "coppock-curve-turn" in html and "ma-envelope-reversion" in html and "donchian-breakout" in html
    assert "+$1.50" in html and "−$0.40" in html            # live P&L per strategy
    # the four-segment journey bars are gone; the per-card sparkline is gated to 5+ points, so these
    # sparse live cards (a couple of closed trades each) show numbers only, no noisy two-point line
    assert "gtrack2" not in html


def test_paper_stage_compares_live_to_the_backtest_expectation(page, d, tmp_path):
    html = render(page, d, tmp_path)["paper"]
    assert "Forward test" in html
    # shared costs are stated once in the header, not on every card
    assert "after 3.5+2 bps" in html and "after 3.5+2 bps · after" not in html
    # the paper stage is cards now, like the other stages, each opening the paper page
    assert html.count('class="d3-gcard pc') == 2
    assert 'data-detopen="paper|coppock-curve-turn|ONDOUSDT"' in html
    # Ready sorts before the ones that need a look (within the card grid)
    grid = html[html.index('class="d3-ggrid"'):]
    assert grid.index("coppock-curve-turn") < grid.index("ma-envelope-reversion")
    # one progress meter per card: the slower of days and trades, with a plain verdict ETA
    assert "40 of 30 days · 14 of 10 trades · ready now" in html      # coppock has met both gates
    assert "18 of 30 days · 9 of 10 trades · verdict in ~" in html    # ma-envelope still proving
    assert "1 of 1 trade ·" not in html                              # plural is handled
    # the status pills: Ready (green) and Behind (red); Proving stays calm
    assert ">Ready<" in html and ">Early<" in html and ">Behind<" not in html
    # W/L dots for the trades so far, the current holding, and the backtest reference
    assert 'class="wl w"' in html and 'class="wl l"' in html
    assert "long since" in html                                      # coppock's open paper position
    assert "backtest: 60% win" in html                              # coppock's backtest expectation
    # win rate and return show only where there is a real result
    assert "57% win" in html
    # every element carries a short structured hover: the progress meter and the pill
    assert 'class="htip"' in html and "Slower gate" in html           # the progress hover grid
    assert "still early in its proving run" in html                   # the Early pill explains itself
    assert "Win +3.4%" in html                                        # a W/L dot names its result


def test_backtest_stage_shows_the_saved_return_and_verdict(page, d, tmp_path):
    html = render(page, d, tmp_path)["backtest"]
    assert "+18%" in html and "passed your rules" in html
    for label in ("return", "steadiness", "worst drop", "trades"):
        assert label in html                                          # the four backtest numbers
    assert "1.62" in html and "6.8%" in html and "214" in html        # steadiness, worst drop, trades
    assert "Passed" in html and "Failed" in html                      # the verdict pills
    assert "saved tr" in html                                         # how many tries saved


def test_idea_cards_show_a_sparkline_numbers_and_chips_not_the_description(page, d, tmp_path):
    html = render(page, d, tmp_path)["idea"]
    # the description paragraph is gone from the card body (it stays on hover / the strategy page)
    assert 'class="idesc"' not in html
    # timeframe and market as small chips
    assert 'class="ichip"' in html and ">1h<" in html and ">ONDO<" in html
    # a best-backtest sparkline plus the key numbers
    assert 'class="spark up"' in html                                # coppock's curve ends up
    assert ">return<" in html and "steadiness" in html and "trades" in html   # label is "return", not "best return"
    assert "+18%" in html and "1.62" in html and ">214<" in html
    # an idea with no saved run reads a calm "not tested yet"
    assert "not tested yet" in html                                  # donchian-breakout has no run
    assert 'class="gnext"' in html                                   # a next-step / live caption


def test_strategy_cards_show_a_sparkline_and_the_journey_moves_to_detail(page, d, tmp_path):
    """Item B: the four-segment journey bars are replaced by a per-card sparkline on the Backtest,
    Paper and Live cards. Stage status stays as one short chip or an amber note, never silently. The
    journey track itself is kept for the live detail drawer, still labelled and coloured by outcome."""
    import re
    html = render(page, d, tmp_path)["live"]
    assert 'class="gstep' not in html and "gtrack2" not in html       # the journey bars are gone from the cards
    assert "backtest passed" in html or "without a passing backtest" in html   # stage status is not silent
    # the per-card sparkline replaces the journey bars, but is gated to 5+ points so a sparse card is
    # not a noisy two-point line
    src = (STATIC / "desk-v3.js").read_text()
    assert "pts.length < 5" in src and "function cardSpark" in src
    # the journey track is retained for the detail drawer, labelled and coloured by outcome
    jt = re.search(r"function journeyTrack.*?\n\}", src, re.S).group(0)
    assert 'class="gstep ${st.outcome}' in jt and "aria-label=" in jt
    assert '<div class="ld-journey">${journeyTrack(' in src           # used by the live detail drawer


def test_live_without_a_passing_backtest_is_marked_honestly(page, d, tmp_path):
    out = render(page, d, tmp_path)
    # ma-envelope-reversion trades live but its backtest on that market failed
    assert "without a passing backtest" in out["live"]                # the amber card note stays
    # the backtest card reads ONE run: the failed verdict and its reason come from the same run
    bt = out["backtest"]
    assert "Failed" in bt and "Steadiness 0.6 is below" in bt         # verdict + reason agree
    assert "0.62" in bt                                               # the steadiness of that same run


def test_account_chart_last_point_matches_the_value_headline(page, d, tmp_path):
    """Review E#1: the account chart's last point equals the Account value headline in every mode (All,
    single venue, Paper), so the line and the big numbers can never contradict each other."""
    import json, re, urllib.parse
    out = render(page, d, tmp_path)
    def check(html, mode):
        mv = re.search(r'Account value</span><span class="v[^"]*">([^<]+)</span>', html)
        assert mv, f"no Account value headline in {mode}"
        shown = float(mv.group(1).replace("$", "").replace(",", "").replace("−", "-"))
        i = html.index('class="d3-eq"')
        mc = re.search(r'data-chart="([^"]+)"', html[i:])
        assert mc, f"no account chart in {mode}"
        last = json.loads(urllib.parse.unquote(mc.group(1)))["v"][-1]
        assert abs(last - shown) < 0.6, f"{mode}: chart ends at {last}, headline {shown}"
    check(out["heroall"], "All")
    check(out["live"], "single venue")
    check(out["heropaper"], "Paper")


def test_paper_account_curve_is_the_summed_track_equity(page, d, tmp_path):
    """Round 7 #1: the Paper balance card plots the sum over tracks of (notional + cumulative P&L). Its
    first point is about N x the notional, its last point equals the Account value headline, and the
    'worst drop' stat is the drawdown of that same series, so the line and the numbers cannot disagree.
    Two synthetic tracks on a 10,000 notional: +320 (10000 -> 10320) and -120 (10000 -> 9880), summing
    to 20000 -> 19920 -> 19580 -> 20200, a 2.1% drawdown."""
    import json, re, urllib.parse
    out = render(page, d, tmp_path)["heropaper"]
    mv = re.search(r'Account value</span><span class="v[^"]*">([^<]+)</span>', out)
    assert mv
    value = float(mv.group(1).replace("$", "").replace(",", "").replace("−", "-"))
    assert abs(value - 20200) < 0.6
    i = out.index('class="d3-eq"')
    mc = re.search(r'data-chart="([^"]+)"', out[i:])
    assert mc
    v = json.loads(urllib.parse.unquote(mc.group(1)))["v"]
    assert abs(v[0] - 20000) < 1.0, f"first point {v[0]} not about N x 10,000"
    assert abs(v[-1] - value) < 0.6, f"last point {v[-1]} != headline {value}"
    peak, mdd = -1e9, 0.0
    for e in v:
        peak = max(peak, e)
        if peak > 0:
            mdd = max(mdd, (peak - e) / peak * 100)
    assert round(mdd, 1) == 2.1, f"series drawdown {mdd}"
    ms = re.search(r'worst drop</span><span class="rk2-v[^"]*">([^<]+)</span>', out)
    assert ms and ms.group(1).strip() == "−2.1%", ms and ms.group(1)


def test_paper_curve_handles_tracks_without_an_equity_curve(page, d, tmp_path):
    """Round 7 fix: on the live /api/paper only some tracks carry an equity_curve; an early track has
    metrics:null but still has its own closed trades. A curveless track must contribute its P&L to the
    line (stepping from its trades or to INIT + net at now), not sit flat at the notional. The last
    point must still equal the Account value headline, and the first about N x the notional. Mixed
    tracks: one with a curve (+500), one curveless from trades (-300), one curveless from trades (+250)
    -> 10,500 + 9,700 + 10,250 = 30,450 on a 3 x 10,000 baseline."""
    import json, re, urllib.parse
    T = NOW
    dd = json.loads(json.dumps(d))
    dd["paper"] = [
        {"strategy": "a", "symbol": "AAAUSDT", "days": 40, "metrics": {"net_pnl": 500.0, "return_pct": 5.0, "win_rate": 0.6},
         "equity_curve": [[T - 4 * 86400, 10000.0], [T - 3 * 86400, 10300.0], [T - 2 * 86400, 10150.0], [T - 86400, 10500.0]],
         "recent": [{"w": True, "pct": 1.0, "at": (T - 86400) * 1000}], "position": None,
         "readiness": {"ready": True, "days": 40, "days_need": 30, "trades": 12, "trades_need": 10, "return_pct": 5.0, "profit_need": 0}},
        {"strategy": "b", "symbol": "BBBUSDT", "days": 6, "metrics": None, "since": T - 8000, "from_ts": T - 8000,
         "trades": [{"pnl": -200.0, "exit_ts": T - 5000, "exit_reason": "stop", "entry": 10.0, "qty": 1},
                    {"pnl": -100.0, "exit_ts": T - 3000, "exit_reason": "signal", "entry": 10.0, "qty": 1}],
         "last_trade": {"side": "long", "exit_ts": T - 3000, "exit_reason": "signal", "pnl": -100.0},
         "recent": [{"w": False, "pct": -1.0, "at": (T - 3000) * 1000}], "position": None, "bars_need": 200,
         "readiness": {"ready": False, "days": 6, "days_need": 30, "trades": 2, "trades_need": 10, "return_pct": 0, "profit_need": 0, "says": "early"}},
        {"strategy": "c", "symbol": "CCCUSDT", "days": 5, "metrics": None, "since": T - 7000, "from_ts": T - 7000,
         "trades": [{"pnl": 250.0, "exit_ts": T - 4000, "exit_reason": "target", "entry": 5.0, "qty": 1}],
         "last_trade": {"side": "long", "exit_ts": T - 4000, "exit_reason": "target", "pnl": 250.0},
         "recent": [{"w": True, "pct": 2.0, "at": (T - 4000) * 1000}], "position": None, "bars_need": 200,
         "readiness": {"ready": False, "days": 5, "days_need": 30, "trades": 1, "trades_need": 10, "return_pct": 0, "profit_need": 0, "says": "early"}},
    ]
    out = render(page, dd, tmp_path)["heropaper"]
    assert "THREW" not in out
    mv = re.search(r'Account value</span><span class="v[^"]*">([^<]+)</span>', out)
    assert mv
    value = float(mv.group(1).replace("$", "").replace(",", "").replace("−", "-"))
    assert abs(value - 30450) < 0.6, value
    i = out.index('class="d3-eq"')
    v = json.loads(urllib.parse.unquote(re.search(r'data-chart="([^"]+)"', out[i:]).group(1)))["v"]
    assert abs(v[0] - 30000) < 1.0, f"first point {v[0]} not about 3 x 10,000"
    assert abs(v[-1] - value) < 0.6, f"last point {v[-1]} != headline {value}"


def test_card_sparkline_end_matches_the_card_headline(page, d, tmp_path):
    """Review #1: each sparkline agrees with its card's headline number. The backtest line is the
    equity curve as return-since-start, so its end equals the card's return; the paper line and the
    paper return come from the same recent series, so they match too."""
    import json, re, urllib.parse
    out = render(page, d, tmp_path)
    def end_val(html, anchor):
        i = html.index(anchor)
        m = re.search(r'data-chart="([^"]+)"', html[i:])
        assert m, "no sparkline after " + anchor
        return json.loads(urllib.parse.unquote(m.group(1)))["v"][-1]
    # backtest coppock: a 40-point equity curve (10000 -> 11800, +18%) clears the 5-point gate, so its
    # sparkline shows and its end equals the card's return
    bt = out["backtest"]
    assert round(end_val(bt, "coppock-curve-turn")) == 18 and "+18%" in bt
    # paper coppock has only three recent points, below the 5-point gate, so its sparkline is hidden;
    # the return headline still agrees with that series (+4.5%)
    pa = out["paper"]
    i = pa.index("coppock-curve-turn")
    assert "data-chart" not in pa[i:i + 600]       # the sparse paper sparkline is hidden by the gate
    assert "4.5%" in pa


def test_the_overview_agents_card_is_limit_changes_only(page, d, tmp_path):
    """Review step 4 (Overview): the Overview Agents card is a safety summary -- limit changes and the
    kill switch only. Mode flips (the old "Mode AUTO" rows), the lifetime action count and the info (i)
    are dropped; the full log lives on the Agents page behind "All actions"."""
    html = render(page, d, tmp_path)["live"]
    i = html.index('class="d3-claude"')
    card = html[i:html.index("</div>", html.index('class="d3-ca"', i))]
    assert ">limit changes<" in card                              # the card says what it shows
    assert ">Mode</b>" not in card                                # mode flips are not on this card
    assert "A close at the exchange is not an agent action" not in card   # the (i) note is gone
    assert 'class="cc-ct"' not in card                            # no lifetime action count
    assert 'data-goto="agents"' in html                           # the card still links to the full Agents page
    assert "Switched ONDOUSDT to auto" not in html


def test_activity_never_shows_raw_venue_json(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    assert "Not enough margin for this size" in html              # the friendly line
    assert "tier_limit" in html                                   # raw only in the title tooltip


def test_the_classic_view_is_gone_and_the_venue_selector_is_the_only_top_control(page, d, tmp_path):
    """The classic step view has been removed: the Desk has no "Classic view" link or New/Classic
    toggle, only the global venue selector. Item 3: Overview and Desk are sidebar nav pages, so there
    is no top-bar sub-view tab toggle."""
    out = render(page, d, tmp_path)
    live = out["live"]
    assert 'class="gv' in live                                       # the global venue selector
    assert "data-desktab=" not in live                               # no top-bar sub-view tabs (now nav pages)
    assert "data-deskview=" not in live                              # the Classic link / toggle is gone
    assert "Classic view" not in live and "d3-classiclink" not in live
    # the sidebar has an Overview page and a Desk page (Overview first)
    nav = PAGE.read_text()
    assert 'data-view="overview"' in nav and 'data-view="desk"' in nav
    assert nav.index('data-view="overview"') < nav.index('data-view="desk"')


def test_the_venue_selector_hides_below_two_venues_and_merges_real_paper(page, d, tmp_path):
    """Review step 4 (Overview): the venue selector scopes by venue, so it earns its place only with two
    or more real venues; with one venue (or none) it is hidden. The Real | Paper toggle moves off the
    account card into the control bar (merged next to the selector), and the account card no longer
    carries it."""
    out = render(page, d, tmp_path)
    live = out["live"]                                                 # the fixture has one real venue
    assert 'class="gv"' not in live                                    # one venue: nothing to scope, selector hidden
    assert 'data-heromode="real"' in live and 'data-heromode="paper"' in live  # the Real | Paper toggle in the bar
    heroall = out["heroall"]
    assert "Account value" in heroall and 'class="hb-row"' not in heroall       # aggregated numbers, no breakdown list
    heropaper = out["heropaper"]
    assert "Account value" in heropaper and "no floor" in heropaper and "Paper · 2 tracks" in heropaper
    # two connected venues: the selector appears, with All + each venue selectable (Paper not a scope)
    pg2 = {**page, "trading": {**page["trading"], "connections": page["trading"]["connections"] + [
        {"name": "binance-main", "kind": "ccxt", "exchange": "binanceusdm", "baseline_equity": 500,
         "capital_usd": 500, "testnet": False}]}}
    live2 = render(pg2, d, tmp_path)["heroall"]
    assert 'class="gv"' in live2 and 'class="gv-cur"' in live2
    assert 'data-gv="all"' in live2 and 'data-gv="fortell-eval"' in live2 and 'data-gv="binance-main"' in live2
    assert 'data-gv="paper"' not in live2


def test_friendly_error_maps_known_cases(page, d, tmp_path):
    fe = render(page, d, tmp_path)["fe"]
    assert fe["tier"] == "Not enough margin for this size"
    assert fe["poslimit"] == "Position limit reached (6 of 6)"
    assert fe["s503"] == "Exchange server fault, will retry"
    # the real journal shape: a `reasons` list, read from the first reason
    assert fe["reasonsList"] == "Position limit reached (6 of 6)"
    assert fe["wrongSide"] == "Stop on the wrong side of the price"
    # an expired API KEY is not an expired signal: it needs the key reconnected, not a shrug
    assert fe["keyExpired"] == "The venue key has expired; reconnect it in the dashboard"
    assert fe["signalExpired"] == "Signal expired before it could trade"
    # "close only" and a paused venue are NOT a server fault, and entries are never retried: say the
    # venue takes no new trades now, open ones can still be closed, and nothing was placed
    for k in ("closeOnly", "entriesPaused"):
        assert fe[k] == ("Venue is not taking new trades now; open positions can still be "
                         "closed. The order was not placed"), fe[k]
    # a dollar amount keeps its cents: "$49.80" is never cut to "$49"
    assert "$49.80" in fe["cents"] and "$49 " not in fe["cents"], fe["cents"]


def test_a_full_slots_skip_is_calm_not_an_attention_fault(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    # donchian-breakout could not open only because every slot is in use: a calm skip, not a fault
    assert "skipped · all 6 slots in use" in html
    # the donchian card itself is calm, not the red "needs attention" state
    d_at = html.index("donchian-breakout")
    start = html.rindex('<div class="d3-gcard', 0, d_at)
    nxt = html.find('<div class="d3-gcard', d_at)
    card = html[start:nxt] if nxt > 0 else html[start:start + 1600]
    assert "needs attention" not in card
    assert 'class="d3-gcard attn"' not in card                    # the card open tag has no attn class
    assert "skipped · all 6 slots in use" in card
    # the Activity feed says "skipped", not "order refused", for the same row
    assert "skipped" in html and "SOL order refused" not in html


def test_card_click_routing_and_name_links(page, d, tmp_path):
    out = render(page, d, tmp_path)
    # Idea card: the whole card opens the strategy page
    assert '<a class="d3-gcard" href="#strategy/coppock-curve-turn"' in out["idea"]
    # Backtest card: the whole card opens the backtest detail; only the name links to the strategy
    assert 'data-detopen="bt|coppock-curve-turn' in out["backtest"]
    assert '<a class="snm" href="#strategy/coppock-curve-turn"' in out["backtest"]
    # Live card: the whole card opens the live detail; only the name links to the strategy
    assert 'data-detopen="live|ma-envelope-reversion' in out["live"]
    assert '<a class="snm" href="#strategy/ma-envelope-reversion"' in out["live"]
    # Paper card: opens the paper detail (paper-v2), name links to the strategy
    assert 'data-detopen="paper|coppock-curve-turn|ONDOUSDT"' in out["paper"]


def test_the_live_detail_page_shows_positions_venue_fills_and_risk(page, d, tmp_path):
    html = render(page, d, tmp_path)["livedetail"]
    assert 'data-detback="0"' in html and "Desk" in html           # a back link to the Desk
    assert 'href="#strategy/ma-envelope-reversion"' in html        # the name links to the strategy page
    # the open position table, the venue line, the risk summary and the journey
    assert 'class="pm-table"' in html and "VVV" in html
    assert "Eval $100" in html                                     # where it trades
    assert "Risk vs room" in html and "At risk" in html and "Account room" in html
    assert "Recent fills and closes" in html and "Refusals and skips" in html
    assert "gtrack2" in html                                       # the journey


def test_a_running_backtest_shows_an_in_progress_state_when_the_backend_marks_it(tmp_path):
    # the dashboard has no running signal today; this renders only when a stage carries `running`
    dd = {"stages": [{"strategy": "donchian-breakout", "stage": "backtest", "runs": 0, "built": True,
                      "markets": ["SOLUSDT"], "timeframe": "1h", "running": {"since": NOW - 300}}],
          "runs": {"runs": []}, "paper": [], "deps": [],
          "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}}}
    pg = {"active": [], "signal_log": [],
          "trading": {"connections": [], "limits": {}, "positions": [], "journal": []}, "deployments": []}
    html = render(pg, dd, tmp_path)["backtest"]
    assert 'class="d3-gcard rn"' in html                           # the card is marked in-progress
    assert "bt-running" in html and "bt-spin" in html and "Running" in html and "since" in html
    assert "donchian-breakout" in html
    # with a real progress fraction the card shows the percent and a progress bar
    htmlp = render(pg, {**dd, "stages": [{**dd["stages"][0], "running": {"since": NOW - 300, "progress": 0.45}}]}, tmp_path)["backtest"]
    assert "45%" in htmlp and "bt-prog" in htmlp
    # a stage with no running marker never shows it (no faked progress)
    html2 = render(pg, {**dd, "stages": [{**dd["stages"][0], "running": None}]}, tmp_path)["backtest"]
    assert "bt-running" not in html2 and "bt-prog" not in html2
    # the loading phase (prices being fetched, progress 0) reads "loading prices", not "0%"
    htmll = render(pg, {**dd, "stages": [{**dd["stages"][0], "running": {"since": NOW - 60, "progress": 0.0, "phase": "loading"}}]}, tmp_path)["backtest"]
    assert "loading prices" in htmll and "bt-prog" not in htmll


def test_a_strategy_on_two_connections_shows_a_chip_each(tmp_path):
    dd = {
        "stages": [{"strategy": "dual-venue-demo", "stage": "live", "runs": 0, "built": True,
                    "markets": ["ETHUSDT"], "timeframe": "1h"}],
        "runs": {"runs": []}, "paper": [],
        "deps": [{"strategy": "dual-venue-demo", "symbol": "ETHUSDT",
                  "live": [{"venue": "fortell-eval", "approval": "auto"}, {"venue": "binance-main", "approval": "ask"}],
                  "trading_on": ["fortell-eval", "binance-main"]}],
        "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}},
    }
    pg = {"active": [], "signal_log": [],
          "trading": {"connections": [
              {"name": "fortell-eval", "kind": "fortell", "capital_usd": 100, "account_id": "AB12", "testnet": False},
              {"name": "binance-main", "kind": "ccxt", "exchange": "binance", "capital_usd": 500, "testnet": False}],
              "limits": {"max_total_loss_usd": 5.5, "max_open_positions": 6},
              "positions": [
                  {"connection": "fortell-eval", "strategy": "dual-venue-demo", "symbol": "ETHUSDT", "side": "long",
                   "qty": 1, "entry": 2000, "stop": 1950, "target": 2100, "opened_at": NOW - 3600, "live": {"unrealized_pnl": 0.80}},
                  {"connection": "binance-main", "strategy": "dual-venue-demo", "symbol": "ETHUSDT", "side": "long",
                   "qty": 1, "entry": 2000, "stop": 1950, "target": 2100, "opened_at": NOW - 3600, "live": {"unrealized_pnl": -0.30}}],
              "journal": []},
          "deployments": []}
    html = render(pg, dd, tmp_path)["live"]
    assert "gconn multi" in html                                  # the wrapping multi-connection layout
    assert html.count('class="gc-i"') == 2                        # a chip per connection
    assert "Eval $100" in html and "Acct $500" in html           # both account labels
    assert "+$0.80" in html and "−$0.30" in html                 # each chip's own open P&L
    assert "+$0.50" in html                                       # the headline is the sum (0.80 − 0.30)
    assert "Eval $100 · #AB12: +$0.80 · Acct $500: −$0.30" in html  # the per-venue hover breakdown


def test_a_market_held_by_another_strategy_is_a_calm_skip(page, d, tmp_path):
    html = render(page, d, tmp_path)["live"]
    # range-rotation-fade could not open only because ma-envelope-reversion holds VVV: a calm skip
    assert "skipped · VVV held by ma-envelope-reversion" in html
    d_at = html.index("range-rotation-fade")
    start = html.rindex('<div class="d3-gcard', 0, d_at)
    nxt = html.find('<div class="d3-gcard', d_at)
    card = html[start:nxt] if nxt > 0 else html[start:start + 1600]
    assert "needs attention" not in card and 'class="d3-gcard attn"' not in card


def test_activity_timeline_uses_glyphs_and_colours_only_the_key_word(page, d, tmp_path):
    """Each event is a type glyph in a tinted circle; only the verb/outcome word is coloured, and
    a close shows its P&L on the right rather than inline."""
    act = render(page, d, tmp_path)["activity"]
    assert 'class="ap-ic ' in act and "<svg" in act            # a glyph, not a bare dot
    assert 'class="ev-k ' in act                                # the one coloured word
    assert 'class="ev-pnl ' in act and 'class="ap-right"' in act   # P&L on the right, not inline
    # the same treatment on the Desk activity card
    card = render(page, d, tmp_path)["live"]
    assert 'class="eglyph ' in card and "<svg" in card


def test_activity_has_day_and_time_filters(page, d, tmp_path):
    """The Activity page offers quick day/time chips (Today, 24h, 7d, All) and a themed custom
    from/to date range."""
    act = render(page, d, tmp_path)["activity"]
    for k in ("all", "today", "24h", "7d"):
        assert f'data-apwhen="{k}"' in act
    assert "data-calopen" in act and 'type="date"' not in act   # a themed calendar popover, not native date inputs


def test_a_trade_notification_can_flag_its_row_in_the_live_detail(page, d, tmp_path):
    """A fill/close notification opens the live detail with that market's row flagged; without one
    asked, no row is flagged."""
    out = render(page, d, tmp_path)
    assert '<tr class="hl">' in out["livedetail_hl"]
    assert '<tr class="hl">' not in out["livedetail"]


def test_positions_card_and_modal_have_no_venue_selector_of_their_own(page, d, tmp_path):
    """Item 2 (corrected): there is ONE venue selector, the global one. The Open positions card and
    its expand modal have no venue selector; their rows follow the global scope."""
    out = render(page, d, tmp_path)
    assert 'class="pp-vsel"' not in out["live"] and 'data-posvenue=' not in out["live"]
    assert 'class="pm-hdsel"' not in out["posopen"] and 'class="pp-vsel"' not in out["posopen"]


def test_positions_page_open_tab_keeps_the_age_column(page, d, tmp_path):
    """The Open positions tab keeps the Age column (which used to clip in the old modal). It is a
    page now, so there is no modal close button."""
    html = render(page, d, tmp_path)["posopen"]
    assert "pm-age" in html and ">Age<" in html
    assert 'class="d3-modalx"' not in html


def test_overview_shows_open_pnl_as_its_own_stat(page, d, tmp_path):
    """Unrealised (open) P&L is its own overview stat beside Account value, Profit/loss and Room
    left, signed and toned, with a per-position breakdown on hover."""
    html = render(page, d, tmp_path)["live"]
    nums = html[html.index("d3-nums"):html.index("d3-quiet") if "d3-quiet" in html else len(html)]
    assert "Open P&L" in nums
    assert "has-tip" in nums and "Unrealised, by position" in nums   # the breakdown hover


def test_card_says_passed_earlier_when_the_latest_run_failed(tmp_path):
    """When the newest run of a strategy failed but an older one passed, the Desk card must not show
    a clean "Passed": it reads "Passed earlier" and names the failed latest run."""
    older = {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
             "metrics": {"return_pct": 28.0, "sharpe": 1.5, "max_drawdown_pct": 8.0, "trades": 60}}
    newest = {"strategy": "s1", "n": 2, "verdict": "fail", "symbols": ["BTCUSDT"], "timeframe": "1h", "bars": 20000,
              "metrics": {"return_pct": -80.0, "sharpe": -0.4, "max_drawdown_pct": 60.0, "trades": 800}}
    dd = {"stages": [{"strategy": "s1", "stage": "backtest", "runs": 2, "built": True, "markets": ["BTCUSDT"],
                      "timeframe": "1h", "latest_run": newest}],
          "runs": {"runs": [older, newest]}, "paper": [], "deps": [],
          "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}}}
    pg = {"active": [], "signal_log": [], "deployments": [],
          "trading": {"connections": [], "limits": {}, "positions": [], "journal": []}}
    html = render(pg, dd, tmp_path)["backtest"]
    assert "Passed earlier" in html                       # the card pill, not a clean Passed
    assert 'rpill yes">Passed<' not in html               # no clean "Passed" pill on the card
    assert "Latest run failed" in html and "20k bars" in html

# ── the per-strategy switch-off rule (its setting, its card state, its activity) ──

ARMED = {"rule": {"max_drawdown_usd": 50.0, "max_losing_streak": 4}, "source": "deployment",
         "now": {"trades": 3, "drawdown_usd": 12.4, "losing_streak": 1, "win_rate_pct": 33.33},
         "switched_off": None, "problems": []}
FIRED = {"rule": {"max_losing_streak": 4}, "source": "config", "now": {"trades": 4, "losing_streak": 4},
         "switched_off": {"at": NOW - 600, "reason": "4 losing trades in a row reached your limit of 4"},
         "problems": []}


def _rule(d, status, approval="auto"):
    dd = copy.deepcopy(d)
    dep = next(x for x in dd["deps"] if x["strategy"] == "ma-envelope-reversion")
    dep["live"][0]["switch_off_status"] = status
    dep["live"][0]["approval"] = approval
    dep["trading_on"] = [] if approval == "off" else ["fortell-eval"]
    return dd


def test_the_switch_off_rule_shows_under_its_venue_with_where_it_stands(page, d, tmp_path):
    """The setting: under the venue's Off / Ask / Auto switch on the live detail, the rule's
    thresholds and the count now, with a short hover. Read-only: no input sets it here."""
    det = render(page, _rule(d, ARMED), tmp_path)["livedetail"]
    assert 'class="mxrule2"' in det and "Switch-off rule" in det
    assert "drawdown $50.00 · 4 losses in a row" in det
    assert "now 3 trades · drawdown $12.40 · streak 1 · win 33.33%" in det
    assert "If crossed: Off here, no new entries. Held positions keep their stop." in det
    assert "mxrule2 fired" not in det


def test_the_live_card_counts_toward_the_rule_in_numbers(page, d, tmp_path):
    """The card state while armed: how far the rule is from firing, as numbers."""
    live = render(page, _rule(d, ARMED), tmp_path)["live"]
    assert 'class="grule"' in live
    assert "Switch-off rule: streak 1 of 4 · drawdown $12.40 of $50.00" in live


def test_a_strategy_its_rule_switched_off_keeps_a_card_that_says_why(page, d, tmp_path):
    """The card state once fired: the strategy is off there, but it stays on the Live stage with
    the reason, and its detail keeps the venue's row (Off selected) so the user can decide to
    switch it back on. The Live tile still counts only what is switched on."""
    out = render(page, _rule(d, FIRED, approval="off"), tmp_path)
    live, det = out["live"], out["livedetail"]
    # it still holds a position, so the card leads with its P&L and says why it opens nothing new
    assert 'class="grule fired">Switched off on Eval $100 · #AB12: 4 losing trades in a row reached your limit of 4' in live
    assert 'data-detopen="live|ma-envelope-reversion|VVVUSDT"' in live
    assert "mxrule2 fired" in det and "4 losing trades in a row reached your limit of 4" in det
    assert "Switched off by your rule</span>" in det                # the detail's tag, not "Live"
    assert "next: you decide if it goes back on" in det
    assert 'data-mx="ma-envelope-reversion|VVVUSDT|fortell-eval" data-mxmode="off"' in det
    assert 'mxseg2b sel" type="button" role="radio" aria-checked="true"' in det   # Off is the one selected


def test_a_switched_off_strategy_with_nothing_open_says_so_as_its_headline(page, d, tmp_path):
    p = copy.deepcopy(page)
    p["trading"]["positions"] = [x for x in p["trading"]["positions"] if x["strategy"] != "ma-envelope-reversion"]
    p["active"] = [x for x in p["active"] if x["strategy"] != "ma-envelope-reversion"]
    live = render(p, _rule(d, FIRED, approval="off"), tmp_path)["live"]
    assert '<div class="gp down">switched off</div>' in live
    assert "by your rule · no new entries" in live
    assert "next: you decide if it goes back on" in live    # not the build steps of a strategy it is past
    det = render(p, _rule(d, FIRED, approval="off"), tmp_path)["livedetail"]
    assert '<div class="ld-empty">No open position. Switched off, so no new entries.</div>' in det
    assert "Watching for a signal" not in det


def test_the_live_tile_keeps_its_count_and_names_what_its_rule_switched_off(page, d, tmp_path):
    """The Live tile counts what is switched on; a strategy its rule switched off is named in the
    tile's small line, so 3 cards under a 2 read plainly. No fired rule, no such words."""
    live = render(page, _rule(d, FIRED, approval="off"), tmp_path)["live"]
    tile = live[live.index('data-stage="live"'):]
    tile = tile[:tile.index("</button>")]
    assert re.search(r'<span class="ps">\d+ positions? open · 1 switched off by your rule</span>', tile)
    plain = render(page, d, tmp_path)["live"]
    plain = plain[plain.index('data-stage="live"'):]
    assert "switched off by your rule" not in plain[:plain.index("</button>")]


def test_no_rule_means_no_rule_line(page, d, tmp_path):
    out = render(page, d, tmp_path)
    assert "Switch-off rule" not in out["live"] and "Switch-off rule" not in out["livedetail"]
    assert "switched off" not in out["live"]


def test_the_rule_switching_a_strategy_off_reads_plainly_in_activity(page, d, tmp_path):
    p = copy.deepcopy(page)
    p["trading"]["journal"].append(
        {"at": NOW - 15, "event": "switched_off", "strategy": "ma-envelope-reversion", "symbol": "VVVUSDT",
         "connection": "fortell-eval", "reason": "4 losing trades in a row reached your limit of 4", "source": "rule"})
    act = render(p, d, tmp_path)["activity"]
    assert 'VVV <span class="ev-k k-risk">switched off by your rule</span> · 4 losing trades in a row reached your limit of 4' in act


# ── the optional news check ──────────────────────────────────────────────────

NEWS_HARNESS = """
const document = {querySelector: () => null};
__UTILSRC__
__FMTSRC__
const S = {offset: 0};
const D = {stages: __STAGES__};
// a faithful-enough agent name helper (the real one lives in desk.js); the card/detail/activity
// renderers under test only read .name
const agentOf = src => ({name: /codex|openai|gpt/i.test(src||"") ? "Codex" : /grok|xai/i.test(src||"") ? "Grok" : "Claude Code"});
const post = async () => ({}), getJSON = async () => ({}), deskLoad = async () => {};
const setPane = () => {}, writeHash = () => {}, stratOpen = () => {}, alertOnce = () => {}, paint = () => {};
const STRAT = {name: ""};
__NEWS__
const s = D.stages[0];
const out = {};
try { out.card = newsCardLine(s); } catch (e){ out.card = "THREW: " + e.message; }
try { out.detail = newsDetailCard(s); } catch (e){ out.detail = "THREW: " + e.message; }
try { out.waiting = newsWaitingCount(); } catch (e){ out.waiting = "THREW: " + e.message; }
for (const r of (s && s.news) || []) {
  try { out["row_" + r.state] = newsRowCard(r); } catch (e){ out["row_" + r.state] = "THREW: " + e.message; }
}
out.actClear = newsActivityLine({event: "news_check", source: "codex", strategy: "sample-trend", symbol: "BTCUSDT", step: "paper", result: "clear"});
out.actReject = newsActivityLine({event: "news_check", source: "claude-code", strategy: "x", symbol: "ETHUSDT", step: "live", result: "concern", decision: "reject"});
out.actAnswer = newsActivityLine({event: "news_answer", strategy: "x", symbol: "ETHUSDT", step: "live", decision: "go"});
console.log(JSON.stringify(out));
"""

NEWS_CONF = {"before": ["paper", "live"], "decide": "agent", "max_age_hours": 24}


def render_news(news, tmp_path, news_check=NEWS_CONF) -> dict:
    stage = {"strategy": "sample-trend", "news_check": news_check, "news": news}
    src = (NEWS_HARNESS
           .replace("__NEWS__", news_source())
           .replace("__UTILSRC__", module("util"))
           .replace("__FMTSRC__", fmt_source())
           .replace("__STAGES__", json.dumps([stage])))
    f = tmp_path / "news.js"
    f.write_text(src)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, f"the news render crashed:\n{r.stderr}"
    out = json.loads(r.stdout)
    for k, v in out.items():
        assert not str(v).startswith("THREW:"), f"{k}: {v}"
    return out


def _check(cid="c1", **kw):
    base = {"id": cid, "at": NOW, "result": None, "decision": None, "by": None, "reason": "",
            "found": "", "sources": [], "source": "claude-code"}
    return {**base, **kw}


def _row(state, symbol="BTCUSDT", step="paper", says="", check=None):
    return {"strategy": "sample-trend", "symbol": symbol, "step": step, "state": state,
            "says": says or state, "decide": "agent", "check": check}


def test_news_card_line_names_each_state(tmp_path):
    """The one desk-card line: the exact words for each state that matters, and nothing for a clear
    or cleared market."""
    def line(state, **kw):
        return render_news([_row(state, **kw)], tmp_path)["card"]
    assert "News found: your answer needed" in line("waiting_user", check=_check(decision=None)) 
    assert "nc-strong" in line("waiting_user", check=_check())        # the one that stands out
    assert "Needs a news check" in line("needed")
    assert "Held back over the news" in line("rejected", check=_check(decision="reject", reason="Delist"))
    wait = line("wait", check=_check(decision="wait", recheck_at=NOW + 5 * 3600))
    assert "Waiting on news, looks again" in wait and "in 5 hrs" in wait
    # a clear or cleared market puts no line on the card at all
    assert render_news([_row("clear", says="News checked, nothing in the way.")], tmp_path)["card"] == ""
    assert render_news([_row("go")], tmp_path)["card"] == ""


def test_news_card_shows_the_most_urgent_and_a_count(tmp_path):
    """Several markets: the most urgent line, with a +N for the rest that also need something."""
    rows = [_row("needed", "AAAUSDT"), _row("waiting_user", "BBBUSDT", check=_check()),
            _row("rejected", "CCCUSDT", check=_check(decision="reject"))]
    card = render_news(rows, tmp_path)["card"]
    assert "News found: your answer needed" in card          # waiting_user is the most urgent
    assert "+2" in card                                      # the other two markets


def test_news_waiting_count_is_only_the_ones_waiting_on_the_user(tmp_path):
    out = render_news([_row("waiting_user", "AAAUSDT", check=_check()),
                       _row("needed", "BBBUSDT"), _row("waiting_user", "CCCUSDT", check=_check("c2"))], tmp_path)
    assert out["waiting"] == 2


def test_a_strategy_without_a_news_check_is_unchanged(tmp_path, page, d):
    """No news_check: the detail card is empty, the desk-card line is empty, and the Desk's own cards
    carry no news markup at all (the default fixture has no news check)."""
    out = render_news([_row("needed")], tmp_path, news_check=None)
    assert out["detail"] == "" and out["card"] == ""
    for stage in ("live", "paper", "backtest"):
        assert "nc-card" not in render(page, d, tmp_path)[stage]


def test_news_detail_waiting_user_has_the_three_buttons_and_the_check_id(tmp_path):
    """The user's own answer: Continue to paper, Reject, Check again, each carrying the id of the
    check on screen so the server can refuse a stale answer. On paper, Continue also starts paper."""
    ck = _check("abc123", result="concern", reason="Vote on Friday", decision=None,
                sources=[{"url": "https://ex.example/n", "title": "Notice", "published": "2026-12-20"}])
    html = render_news([_row("waiting_user", says="News found. Waiting for your answer before paper.", check=ck)], tmp_path)["detail"]
    assert "News check" in html and "Your answer needed" in html
    assert 'data-newsans="sample-trend|BTCUSDT|paper|go" data-newsid="abc123" data-newsstart="1">Continue to paper<' in html
    assert 'data-newsans="sample-trend|BTCUSDT|paper|reject" data-newsid="abc123"' in html
    assert 'data-newsans="sample-trend|BTCUSDT|paper|recheck" data-newsid="abc123"' in html
    assert "Vote on Friday" in html                                 # the agent's reason
    assert 'href="https://ex.example/n"' in html and "ex.example" in html


def test_news_detail_needed_gives_a_copyable_command_and_a_quiet_continue(tmp_path):
    html = render_news([_row("needed", says="Needs a news check before paper.")], tmp_path)["detail"]
    assert "Ask your agent" in html
    assert 'data-copy="Check the news for sample-trend on BTCUSDT before paper."' in html   # a plain sentence, no raw command
    assert "opentradingagents news-check" not in html              # the raw command is gone from the page
    assert "Start paper without a check" in html
    assert 'data-newsstart="1"' in html                            # on paper, continuing starts paper


def test_news_detail_live_continue_says_it_does_not_switch_trading_on(tmp_path):
    """On the live step, Continue must never read as starting real trading, and must carry no start."""
    ck = _check("live1", result="concern", reason="Earnings tonight", decision=None)
    html = render_news([_row("waiting_user", step="live", check=ck)], tmp_path)["detail"]
    assert "does not switch trading on" in html
    assert "data-newsstart" not in html                            # live never starts trading from here


def test_news_detail_rejected_and_wait_offer_continue_anyway_and_recheck(tmp_path):
    rej = render_news([_row("rejected", check=_check(decision="reject", reason="Delisted"))], tmp_path)["detail"]
    assert "Start paper anyway" in rej and "Check again" in rej
    assert "What it would have done since" in rej                  # the held-back comparison, on click
    wait = render_news([_row("wait", check=_check(decision="wait", recheck_at=NOW + 3600))], tmp_path)["detail"]
    assert "Start paper anyway" in wait and "What it would have done since" in wait


def test_news_detail_escapes_hostile_text_and_drops_a_javascript_link(tmp_path):
    """Headlines, titles and reasons come from strangers. Everything is escaped, and a source whose
    address is not http/https is shown as plain text, never as a link."""
    ck = _check("x", result="concern", decision=None, reason="<script>alert(1)</script> delist",
                sources=[{"url": "javascript:alert(1)", "title": "<img src=x onerror=alert(1)>"},
                         {"url": "https://real.example/notice", "title": "Real notice", "published": "2026-12-20"}])
    html = render_news([_row("waiting_user", check=ck)], tmp_path)["detail"]
    assert "<script>" not in html and "&lt;script&gt;" in html     # the reason is escaped
    assert "&lt;img" in html                                       # the hostile title is escaped
    assert "javascript:" not in html                               # the javascript: link is dropped
    assert 'href="https://real.example/notice" target="_blank" rel="noopener noreferrer"' in html


def test_news_409_hold_content_is_the_card_not_a_raw_error(tmp_path):
    """When a click to run on paper is held, the server's 409 carries one status object. The page
    renders that object as the News check content (the says and the answer buttons), so the user sees
    what to do rather than a raw error."""
    status = _row("waiting_user", says="News found. Waiting for your answer before paper.",
                  check=_check("h1", result="concern", reason="Halt possible", decision=None))
    row = render_news([status], tmp_path)["row_waiting_user"]
    assert "News found. Waiting for your answer before paper." in row
    assert "Halt possible" in row and 'data-newsans="sample-trend|BTCUSDT|paper|go"' in row


def test_news_activity_lines_read_in_plain_words(tmp_path):
    out = render_news([], tmp_path)
    assert "checked the news before paper: nothing in the way" in out["actClear"]
    assert "checked the news before live: found news and held it back" in out["actReject"]
    assert "Claude Code" in out["actReject"]                       # the acting agent, named
    assert "You answered the news check: go on" in out["actAnswer"]


def _news_journal(page, extra):
    pg = json.loads(json.dumps(page))
    pg["trading"]["journal"] = extra + pg["trading"]["journal"]
    return pg


def test_news_events_show_on_the_activity_page_under_their_own_filter(page, d, tmp_path):
    """news_check and news_answer land on the Activity timeline, with a News check filter chip."""
    pg = _news_journal(page, [
        {"at": NOW - 40, "event": "news_check", "source": "codex", "strategy": "coppock-curve-turn",
         "symbol": "ONDOUSDT", "step": "paper", "result": "clear", "sources": 2},
        {"at": NOW - 20, "event": "news_answer", "source": "dashboard", "strategy": "coppock-curve-turn",
         "symbol": "ONDOUSDT", "step": "live", "decision": "go"}])
    html = render(pg, d, tmp_path)["activity"]
    assert 'data-apfilter="news"' in html and "News check" in html  # the filter chip
    assert "checked the news before paper: nothing in the way" in html   # the agent's check, in plain words
    assert "ONDO" in html                                           # the market, in the line's own sub-line
    assert "You answered the news check: go on" in html             # the user's answer


def test_a_news_check_shows_in_the_agents_feed_with_its_agent(page, d, tmp_path):
    """An agent's news_check is an agent action: it shows on the Agents page as "News check", with the
    acting agent's own mark, the way other agent actions show it."""
    pg = _news_journal(page, [
        {"at": NOW - 30, "event": "news_check", "source": "codex", "strategy": "coppock-curve-turn",
         "symbol": "ONDOUSDT", "step": "paper", "result": "concern", "decision": "wait", "sources": 1}])
    html = render(pg, d, tmp_path)["claudepage"]
    assert "News check" in html
    assert "coppock-curve-turn" in html


def test_only_the_waiting_user_line_keeps_a_filled_box(tmp_path):
    """On the desk card, only the user-answer line keeps a filled box. The other three are one quiet
    line: no box, a small coloured icon."""
    waiting = render_news([_row("waiting_user", check=_check())], tmp_path)["card"]
    assert "nc-card" in waiting and "nc-strong" in waiting           # the filled box
    for state, kw in [("needed", {}), ("wait", {"check": _check(decision="wait", recheck_at=NOW + 3600)}),
                      ("rejected", {"check": _check(decision="reject")})]:
        line = render_news([_row(state, **kw)], tmp_path)["card"]
        assert "nc-line" in line and "nc-card" not in line           # a quiet line, no box


def test_the_detail_subtitle_follows_the_setting(tmp_path):
    """The subtitle names the steps the check guards, and says when the user answers a concern."""
    both = render_news([_row("needed")], tmp_path)["detail"]          # default conf: paper and live, agent decides
    assert "looked at before paper and before live" in both
    assert "Before live, you answer a concern." in both              # always the user's at that step
    one = render_news([_row("needed")], tmp_path,
                      news_check={"before": ["paper"], "decide": "user", "max_age_hours": 24})["detail"]
    assert "looked at before paper." in one and "before live" not in one
    assert "You answer a concern" in one                             # decide: user


def test_a_user_answer_shows_the_agent_finding_from_found(tmp_path):
    """When the user answered, check.reason is empty and the agent's finding is in check.found. The
    card shows found, so the headlines keep their explanation, and the reason is not shown twice."""
    ck = _check("u1", result="concern", decision="reject", by="user", reason="",
                found="A token unlock lands on Friday.")
    html = render_news([_row("rejected", check=ck)], tmp_path)["detail"]
    assert "A token unlock lands on Friday." in html                 # found is shown
    assert html.count("A token unlock lands on Friday.") == 1        # once, not twice


# ── a card says which run its numbers came from, and whether costs were charged ──

_PG_EMPTY = {"active": [], "signal_log": [], "deployments": [],
             "trading": {"connections": [], "limits": {}, "positions": [], "journal": []}}


def _costed_run():
    # a run that paid real costs: lower sharpe/return, a full 6-point curve so its sparkline draws
    return {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
            "costs": {"fee_bps": 4.5, "slippage_bps": 3},
            "equity_curve": [[1, 10000], [2, 10050], [3, 9990], [4, 10120], [5, 10080], [6, 10200]],
            "metrics": {"return_pct": 2.0, "sharpe": 1.10, "max_drawdown_pct": 9.0, "trades": 100, "win_rate": 0.45}}


def _nocost_run():
    # the newer, rosier run that charged no costs, and used to win the card on Sharpe. A one-point
    # curve, so if the card ever reads it the sparkline silently vanishes -- a visible tell.
    return {"strategy": "s1", "n": 2, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
            "costs": {"fee_bps": 0, "slippage_bps": 0},
            "equity_curve": [[1, 10000]],
            "metrics": {"return_pct": 40.0, "sharpe": 1.80, "max_drawdown_pct": 4.0, "trades": 50, "win_rate": 0.70}}


def _rank_dd(runs):
    return {"stages": [{"strategy": "s1", "stage": "backtest", "runs": len(runs), "built": True,
                        "markets": ["BTCUSDT"], "timeframe": "1h", "latest_run": runs[-1]}],
            "runs": {"runs": runs}, "paper": [], "deps": [],
            "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}}}


def test_card_prefers_the_run_that_charged_costs_over_a_rosier_no_cost_run(tmp_path):
    """A no-cost run with a higher Sharpe used to become the headline. Now a run that charged real
    costs ranks first, so the number, the sparkline, the verdict and the which-run line all name it."""
    out = render(_PG_EMPTY, _rank_dd([_costed_run(), _nocost_run()]), tmp_path)
    bt = out["backtest"]
    assert "+2%" in bt and "1.10" in bt and ">100<" in bt          # the costed run's figures
    assert "+40%" not in bt and "1.80" not in bt                   # never the no-cost run's
    assert "costs 4.5 + 3 bps" in bt                               # the line names the costs charged
    assert "Try 1 of 2" in bt and "best with costs" in bt          # it is the older run, picked for costs
    idea = out["idea"]
    assert "+2%" in idea and "1.10" in idea                        # the idea card reads the same run
    assert "+40%" not in idea and "1.80" not in idea
    assert 'class="spark' in idea                                  # from the costed run's 6-point curve
    assert "costs 4.5 + 3 bps" in idea and "Try 1 of 2" in idea


def test_card_says_why_an_older_run_leads_when_the_newest_also_charged_costs(tmp_path):
    newer = {**_nocost_run(), "costs": {"fee_bps": 4.5, "slippage_bps": 3}}
    newer["metrics"] = {**newer["metrics"], "return_pct": 1.0, "sharpe": 1.01}
    bt = render(_PG_EMPTY, _rank_dd([_costed_run(), newer]), tmp_path)["backtest"]
    assert "Try 1 of 2 · best with costs" in bt


def test_card_line_flags_a_run_that_charged_no_costs_in_amber(tmp_path):
    out = render(_PG_EMPTY, _rank_dd([_nocost_run()]), tmp_path)
    bt = out["backtest"]
    assert 'class="btrun"' in bt
    assert "no costs charged" in bt and 'class="amber"' in bt      # the warning, not a plain number
    assert "Latest try" in bt


def test_card_line_says_costs_not_recorded_for_an_older_run_without_costs(tmp_path):
    older = {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
             "equity_curve": [[1, 10000], [2, 10100]],
             "metrics": {"return_pct": 5.0, "sharpe": 1.2, "max_drawdown_pct": 7.0, "trades": 40}}
    bt = render(_PG_EMPTY, _rank_dd([older]), tmp_path)["backtest"]
    assert 'class="btrun"' in bt and "costs not recorded" in bt
    assert 'class="amber"' not in bt                               # "not recorded" is neutral, not amber


# ── round 2: resolve the shown run, never borrow a curve, shared paper picker, honest counts ──

def test_card_does_not_borrow_another_runs_curve(tmp_path):
    """The shown run (newest, given through latest_run and carrying no curve) must not borrow an
    older run's curve for its sparkline. The old code fell back to the best run that had a curve."""
    older = {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
             "costs": {"fee_bps": 4.5, "slippage_bps": 3}, "metrics": {"return_pct": 5.0, "sharpe": 1.1, "trades": 70},
             "equity_curve": [[1, 10000], [2, 10200], [3, 10400], [4, 10600], [5, 10800], [6, 11000]]}
    newer = {"strategy": "s1", "n": 2, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
             "costs": {"fee_bps": 4.5, "slippage_bps": 3}, "metrics": {"return_pct": 9.0, "sharpe": 1.6, "trades": 77}}
    lr = {k: newer[k] for k in ("verdict", "symbols", "timeframe", "costs", "metrics")}   # latest_run: no n, no curve
    dd = {"stages": [{"strategy": "s1", "stage": "backtest", "runs": 2, "built": True, "markets": ["BTCUSDT"],
                      "timeframe": "1h", "latest_run": lr}],
          "runs": {"runs": [older, newer]}, "paper": [], "deps": [],
          "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}}}
    out = render(_PG_EMPTY, dd, tmp_path)
    idea = out["idea"]
    assert "+9%" in idea and "1.60" in idea              # the shown run is the newest (n=2)
    assert 'class="spark' not in idea                    # its own curve is missing, so no borrowed line
    assert "Latest try" in idea                          # resolved to the newest saved run


def test_backtest_passed_count_matches_the_picked_runs(tmp_path):
    """The Backtest tile counted latest_run; cards show the picked run. When the latest failed but an
    older costed run passed, the card reads "Passed earlier" and the tile must count it as passed."""
    passed = {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
              "costs": {"fee_bps": 4.5, "slippage_bps": 3}, "metrics": {"return_pct": 8.0, "sharpe": 1.2, "trades": 100},
              "equity_curve": [[1, 10000], [2, 10100], [3, 10250], [4, 10200], [5, 10400], [6, 10800]]}
    failed = {"strategy": "s1", "n": 2, "verdict": "fail", "symbols": ["BTCUSDT"], "timeframe": "1h", "bars": 20000,
              "costs": {"fee_bps": 4.5, "slippage_bps": 3}, "metrics": {"return_pct": -10.0, "sharpe": 0.4, "trades": 50}}
    dd = {"stages": [{"strategy": "s1", "stage": "backtest", "runs": 2, "built": True, "markets": ["BTCUSDT"],
                      "timeframe": "1h", "latest_run": failed}],
          "runs": {"runs": [passed, failed]}, "paper": [], "deps": [],
          "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}}}
    bt = render(_PG_EMPTY, dd, tmp_path)["backtest"]
    assert "1 tested · 1 passed" in bt                   # the tile counts the picked (passed) run
    assert "Passed earlier" in bt                        # and the card agrees


def _paper_dd():
    costed_run = {"strategy": "s1", "n": 1, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
                  "costs": {"fee_bps": 3.5, "slippage_bps": 2}, "metrics": {"win_rate": 0.55, "return_pct": 6.0, "sharpe": 1.1, "trades": 90}}
    nocost_run = {"strategy": "s1", "n": 2, "verdict": "pass", "symbols": ["BTCUSDT"], "timeframe": "1h",
                  "costs": {"fee_bps": 0, "slippage_bps": 0}, "metrics": {"win_rate": 0.70, "return_pct": 20.0, "sharpe": 1.5, "trades": 40}}
    track = {"strategy": "s1", "symbol": "BTCUSDT", "timeframe": "1h", "days": 20, "trades": 12,
             "fee_bps": 3.5, "slippage_bps": 2, "metrics": {"return_pct": 1.5, "win_rate": 0.5},
             "recent": [{"w": True, "pct": 1.0}, {"w": False, "pct": -0.5}, {"w": True, "pct": 0.8}],
             "position": None,
             "readiness": {"ready": False, "days": 20, "days_need": 30, "trades": 12, "trades_need": 20, "return_pct": 1.5, "profit_need": 0}}
    return {"stages": [{"strategy": "s1", "stage": "paper", "runs": 2, "built": True, "markets": ["BTCUSDT"],
                        "timeframe": "1h", "latest_run": nocost_run}],
            "runs": {"runs": [costed_run, nocost_run]}, "paper": [track], "deps": [],
            "scores": {"strategies": {}, "equity": [], "today_closed": [], "totals": {}}}


def test_paper_card_hover_names_the_compared_run_and_costs(tmp_path):
    """The paper card's hover names the run paper is measured against and its costs, using the same
    picker as the paper detail page (costed first). The old card carried no such line."""
    paper = render(_PG_EMPTY, _paper_dd(), tmp_path)["paper"]
    assert "Compared with" in paper
    assert "try 1 · 3.5 + 2 bps" in paper                # the costed run, not the newer no-cost run


def test_each_action_shows_its_own_agents_mark_and_the_right_word(page, d, tmp_path):
    """The small badge is the acting agent's mark; a row nobody was recorded for gets the question
    mark, not an agent's. Stopping and removing are named as such, never "Live" and "Paper"."""
    src = (STATIC / "desk-v3.js").read_text()
    pg = json.loads(json.dumps(page))
    rows = [("claude-code", "live", "Claude Code", "Live"), ("codex", "paper", "Codex", "Paper"),
            ("grokbot", "stopped", "GrokBot", "Stopped"), ("gemini-cli", "discarded", "Gemini CLI", "Removed"),
            ("my-own-bot", "paper", "Other agent", "Paper"), ("cli", "paper", "Command line", "Paper"),
            (None, "paper", "Not recorded", "Paper")]
    pg["trading"]["journal"] = [
        {"at": NOW - i, "event": "deployment", "event_kind": kind, "strategy": f"s{i}", "symbol": "BTCUSDT",
         **({"source": who} if who else {})} for i, (who, kind, _, _) in enumerate(rows)]
    html = render(pg, d, tmp_path)["claudepage"].split('<div class="ap-timeline">')[1]
    items = html.split('data-claudeact="')[1:]
    assert len(items) == len(rows)
    logos = set()
    for item, (_, _, name, word) in zip(items, rows):
        badge = item.split('class="cp-agent"')[1].split("</span>")[0]
        assert f'title="{name}"' in badge, name
        assert f'<b class="cp-verb">{word}</b>' in item, name
        logos.add(badge.split("<svg")[1])
    assert len(logos) == len(rows)                       # no two of them look the same
    assert "const LOGO_NONE" in src


def test_builds_and_backtests_do_not_bury_the_trades_on_activity(page, d, tmp_path):
    """They are listed on the Agents page. An agent action that changes trading stays here."""
    journal = [{"at": NOW - 3, "event": "backtest", "source": "claude-code", "strategy": "s1", "symbol": "AAAUSDT"},
               {"at": NOW - 4, "event": "built", "source": "claude-code", "strategy": "s1"},
               {"at": NOW - 5, "event": "limits_set", "source": "claude-code", "changed": {}}]
    ap, _ = _activity_journal(page, d, journal, tmp_path)
    assert "backtest" not in ap and "built" not in ap and "AAA" not in ap
    assert "limits_set" in ap


# ── an entry whose fill is unknown (tracked, then confirmed or dropped) ────

def test_a_provisional_position_is_tagged_fill_unknown_wherever_it_is_listed(page, d, tmp_path):
    """A position booked while its entry order's outcome was unknown carries a short "fill unknown"
    tag on the Overview's open positions, the Positions page and the live detail, so its entry and
    size never read as confirmed. A confirmed position has no such tag."""
    p = copy.deepcopy(page)
    held = [x for x in p["trading"]["positions"] if x["strategy"] == "ma-envelope-reversion"][0]
    held["provisional"] = {"since": NOW - 60, "reason": "the venue's answer did not say"}
    out = render(p, d, tmp_path)
    tag = '<span class="pp-side u" title="Not yet seen at the venue. Entry and size are as asked.">fill unknown</span>'
    # the Positions page has a desktop table and phone cards: the tag is in both. The live detail's
    # table stacks into cards on a phone itself, so its one tag serves both widths.
    assert out["posopen"].count(tag) == 2
    cards = out["posopen"][out["posopen"].index('class="pos-mcards"'):]
    assert cards.count(tag) == 1
    for view in ("live", "livedetail"):
        assert out[view].count(tag) == 1, view
    plain = render(page, d, tmp_path)
    assert all("fill unknown</span>" not in plain[v] for v in ("live", "posopen", "livedetail"))


def test_unknown_fill_events_read_plainly_in_activity(page, d, tmp_path):
    """open_unknown is a Risk event that says it is tracked and not sent again, with the size
    asked and the price it was sized at (never called its entry); open_confirmed is a fill with
    the real entry, and says when no stop was found; open_not_filled says nothing was booked."""
    p = copy.deepcopy(page)
    p["trading"]["journal"] += [
        {"at": NOW - 25, "event": "open_unknown", "connection": "fortell-eval", "strategy": "donchian-breakout",
         "symbol": "SOLUSDT", "side": "long", "qty": 0.5, "entry": 140.0, "stop": 136.0, "target": 150.0,
         "order_id": "unknown:sig-1"},
        {"at": NOW - 15, "event": "open_confirmed", "connection": "fortell-eval", "strategy": "donchian-breakout",
         "symbol": "SOLUSDT", "side": "long", "qty": 0.49, "entry": 140.2, "stop_seen": False},
        {"at": NOW - 5, "event": "open_not_filled", "connection": "fortell-eval", "strategy": "range-rotation-fade",
         "symbol": "VVVUSDT", "side": "short", "reason": "not at the venue on two reads"},
    ]
    out = render(p, d, tmp_path)
    act = out["activity"]
    assert 'SOL long <span class="ev-k k-risk">fill unknown</span> · tracked as open, not sent again' in act
    assert ">Asked size<" in act and ">Sized at<" in act and "140" in act
    assert 'SOL long <span class="ev-k k-fill">fill confirmed</span> · 0.49 @ 140.2' in act
    assert "no stop found at the venue" in act
    assert '<span class="ev-k k-skip">did not fill</span> · nothing booked' in act
    assert "fill unknown" in out["live"]                          # the Overview's activity card too
