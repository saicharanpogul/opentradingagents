/** The Desk: four steps, and the strip is the only way between them. */
import {$, DASH, copyWithFeedback, esc, fmtPct, isNum, pct1, setHTML, trim} from "./util.js";
import {goToNewsHold, newsAlerts, newsWaitingCount} from "./newscheck.js";
import {getJSON, post, writeHash} from "./app.js";
import {feedHTML} from "./feed.js";
import {L, famWord} from "./library.js";
import {loadState} from "./live.js";
import {S, ago, fmtClock, fmtDT, fmtP, fmtUsd, fmtUsdS, render} from "./state.js";
import {EXP_TAG, accountLabel, askConfirm, conns, exName, markHTML, pendingApprovals, positions, priceFeed, stakesTag, trading, venueOf} from "./trading.js";
import {DET, closeDetail, detailHTML, detailLoad, openDetail} from "./detail.js";
import {DV, applySearch, paintActivity, paintClaude, renderDeskV3, repaintPositions} from "./desk-v3.js";
import {recentAlerts, unreadCount} from "./alerts.js";

/* ── the Desk ───────────────────────────────────────────────────────────────
   Four steps: Describe, Backtest, Paper, Live. Inside the Desk the strip is the
   only navigation, so a step is never reachable except by choosing it there.

   Every plain word is the label and the jargon is a quiet sub-label with a hover,
   never the other way round: a row says "Worst drop", not "max drawdown". At most
   four things per row; a fifth goes behind an expand. One primary action per step,
   the same button on every row of it.                                        */
export const D = {step: 0, stages: null, runs: null, paper: null, deps: null, scores: null, flash: "",
           profile: null, paperBusy: false, paperSlow: false,
           cmp: {strategy: null, a: null, b: null}, busy: false, msg: null, focus: null};
// Paper (the forward-test tracks) can be slow to compute; the rest of the Desk must not wait on
// it. null = not loaded yet (show a calm "loading" state), an array = loaded.
export const paperReady = () => D.paper !== null;
// One place for anything the Desk needs to say back, shown above the strip. The rest of the
// page reports per-item errors in the item; a step-wide action has no item to report in.
/* "Open <strategy>" from the feed, a position or an alert. There is no page per strategy any
   more, so it lands on the step that strategy is on, with its row scrolled to and marked:
   live if it trades real money anywhere, paper if it runs there, otherwise its backtest. */
/* A strategy's name always opens the strategy's own page - its rules, illustration, where it
   runs, backtest and the full text - in every step; a row opens that step's own screen (e.g.
   the paper track). The optional symbol highlights one market on that page. */
export function stratHref(strategy, symbol){
  return `#strategy/${encodeURIComponent(strategy)}`
    + (symbol ? `/${encodeURIComponent(symbol)}` : "");
}
export function openStrategy(id){
  const at = String(id || "").lastIndexOf(":");
  const strategy = at > 0 ? id.slice(0, at) : String(id || ""), symbol = at > 0 ? id.slice(at + 1) : "";
  D.focus = {strategy, symbol, pick: true};
  D.msg = null;
  S.view = "desk";
  pickStep();
}
// Which step a strategy is on is only known once paper and deployments have loaded, which
// on a cold start takes a while; until then the step is left alone and chosen when they land.
function pickStep(){
  const f = D.focus;
  if (!f || !f.pick || (D.paper === null && D.deps === null)) return false;
  const dep = (D.deps || []).find(d => d.strategy === f.strategy && d.symbol === f.symbol);
  const paper = (D.paper || []).some(t => t.strategy === f.strategy && t.symbol === f.symbol);
  D.step = dep && (dep.trading_on || []).length ? 3 : paper || dep ? 2 : 1;
  f.pick = false;
  return true;
}
function focusRow(el){
  if (!D.focus) return;
  if (D.focus.pick){
    if (pickStep()){ writeHash(); paintDesk(true); }
    return;
  }
  const {strategy, symbol} = D.focus;
  const rows = [...el.querySelectorAll("[data-row]")];
  const row = rows.find(r => r.dataset.row === `${strategy}|${symbol}`)
           || rows.find(r => r.dataset.row.split("|")[0] === strategy);
  if (!row && (D.stages === null || D.paper === null)) return;   // still loading: next paint
  D.focus = null;
  if (!row) return;
  row.classList.add("hl");
  row.scrollIntoView({block: "center", behavior: "smooth"});
  setTimeout(() => row.classList.remove("hl"), 2400);
}

/* The server says "not yet" with a 409 instead of an error. That is a question, not a failure:
   say what is missing and let the person decide. Nothing here weakens the check: the same
   choice is what the command line's --anyway is. */
export function missingWords(m){
  m = m || {};
  const part = (n, w) => n > 0 ? `${n} more ${w}${n === 1 ? "" : "s"}` : "";
  return [part(m.days, "day"), part(m.trades, "trade")].filter(Boolean).join(" and ");
}
export function askNotReady(err, what, trade){
  const d = err && err.data;
  if (!d || !d.not_ready) return false;
  const c = conns().find(x => x.name === what.venue), need = missingWords(d.missing);
  // no days or trades are missing: say the server's own reason, without its "Not yet - "
  const why = need ? "" : String(d.says || "").replace(/^Not yet - ./, x => x.slice(-1).toUpperCase());
  askConfirm({title: "Not ready for real money yet", danger: !c || c.testnet !== true,
    ok: "Trade it anyway", cancel: "Not yet",
    body: `<p><b>${esc(what.strategy)}</b> on ${esc(what.symbol)} has not finished its practice run${need ? `: it needs ${esc(need)}` : ""}.
      ${why ? `${esc(why)} ` : ""}Until then there is little to say it works on anything but luck.</p>
      <p>If you trade it now, it can lose real money. Your agent will still ask you before each order.</p>`,
    onOk: trade});
  return true;
}
// Switch an exchange on for a strategy. A strategy that is not ready asks first, and only a
// yes sends it again with anyway; a no leaves the switch off. True means "asked, nothing yet".
async function tradeLive(strategy, symbol, venue, anyway){
  try {
    await post("/api/promote", {strategy, symbol, to: "live", venue, approval: "ask", ...(anyway ? {anyway: true} : {})});
  } catch (err){
    const again = async () => {
      try { await tradeLive(strategy, symbol, venue, true); await deskLoad(); await loadState(); }
      catch (e){ deskSay(e.message, true); }
    };
    if (!anyway && askNotReady(err, {strategy, symbol, venue}, again)) return true;
    throw err;
  }
  return false;
}
export function deskSay(text, bad){ D.msg = text ? {text, bad: !!bad} : null; paintDesk(true); }
export const RULE_ROWS = [
  ["sharpe_min", "Steadiness", "at least", "Sharpe ratio - how smooth the gains were, not just how big", 0.1, ""],
  ["max_drawdown_pct", "Worst drop", "no more than", "max drawdown - the biggest fall from a high point before recovering", 1, "%"],
  ["trades_min", "Trades tested", "at least", "trade count - too few and a pass could be luck", 10, ""],
  ["profit_factor_min", "Wins outweigh losses", "by at least", "profit factor - total won divided by total lost", 0.1, "x"],
];
export const CMP_ROWS = [["return_pct", "Would have made", "return"], ["sharpe", "Steadiness", "Sharpe ratio"],
                  ["max_drawdown_pct", "Worst drop", "max drawdown"], ["trades", "Trades tested", ""],
                  ["profit_factor", "Wins outweigh losses by", "profit factor"]];

export async function deskLoad(){
  try {
    // Render as soon as the fast core (stages, runs, deployments) is here. /api/paper can take
    // many seconds (it re-runs the forward tests), so it is NOT in this wait: the Desk must never
    // block entirely on one slow endpoint.
    const [stages, runs, deps] = await Promise.all(
      ["/api/stages", "/api/runs", "/api/deployments"].map(getJSON));
    D.stages = stages.stages; D.runs = runs; D.deps = deps.deployments;
    // read-only per-strategy scorecards + account equity, for the v3 Desk. A failure here
    // must not blank the Desk: the step view and the lanes both render without it.
    D.scores = await getJSON("/api/desk/scorecards").catch(() => ({strategies: {}, equity: [], today_closed: [], totals: {}}));
    if (!D.teaser) D.teaser = (await getJSON("/api/library?limit=3").catch(() => ({items: []}))).items || [];
    // the profile answers power the onboarding's first step; a failure leaves it null (treated as not
    // done), never blanks the Desk
    if (D.profile == null) D.profile = await getJSON("/api/profile").catch(() => null);
  } catch (e){ D.error = e.message; }
  if (!D.error && D.stages === null) D.stages = [];   // answered, and genuinely nothing there
  paintDesk(true);
  paintNav();   // the strategy/live counts come from the data just loaded
  try { newsAlerts(); } catch (e) { /* alerts not ready yet */ }   // one desktop alert per new news hold
  scheduleRunPoll();
  loadPaper();                                        // fill paper in when it lands
  return;
}
/* Paper tracks, loaded on their own so a slow /api/paper never holds up the rest of the Desk.
   After a short wait the UI shows a calm "paper still loading" state; when it lands it fills in. */
async function loadPaper(force){
  if (D.paperBusy) return;
  if (D.paper !== null && !force) return;
  D.paperBusy = true; D.paperSlow = false;
  const slow = setTimeout(() => { D.paperSlow = true; paintDesk(true); }, 7000);
  try {
    const paper = await getJSON("/api/paper");
    D.paper = paper.paper || [];
  } catch (e){ if (D.paper === null) D.paper = []; }   // a failure resolves the loading state calmly
  clearTimeout(slow); D.paperBusy = false; D.paperSlow = false;
  paintDesk(true); paintNav();
}
/* While any backtest is running, re-fetch the stages and runs every few seconds so the progress
   advances and, when a marker clears, the finished run appears without a manual reload. A
   backtest detail open on that strategy reloads itself to show the new run. */
let runPollTimer = 0;
function scheduleRunPoll(){
  clearTimeout(runPollTimer);
  const running = (D.stages || []).filter(s => s.running);
  if (!running.length) return;
  const wasRunning = new Set(running.map(s => s.strategy));
  runPollTimer = setTimeout(async () => {
    await deskLoad();   // refreshes stages + runs and re-schedules itself while anything runs
    if (DET.kind === "bt" && wasRunning.has(DET.strategy)){
      const st = (D.stages || []).find(s => s.strategy === DET.strategy);
      if (!st || !st.running){ DET.n = null; DET.data = null; detailLoad(() => paintDesk(true)); }
    }
  }, 4000);
}

/** True only once the Desk knows. Until the first load lands, D.stages is null -- which is
 *  "not known yet", not "nothing here". Treating the two the same showed the empty-desk hero
 *  and locked the later steps for as long as the endpoints took, which on a cold start is
 *  long enough to read as "none of my strategies are here any more". */
const deskKnown = () => D.stages !== null;

/** Shown instead of the steps when the Desk could not be read. Without it a server that
 *  stopped answering looks exactly like a desk with nothing on it, and the user is invited
 *  to describe their first strategy. */
export function deskErrorHTML(){
  if (!D.error) return "";
  return `<div class="dcard"><div class="dempty">Could not read the Desk: ${esc(D.error)}<br>
    <span class="dnote">The dashboard is still running; this is the server not answering.
    Nothing has been changed.</span></div></div>`;
}


// a journal limits_set action, in plain words, for the Agents feed
const LIMIT_WORDS = {max_total_loss_usd: "loss floor", max_position_usd: "position cap",
                     max_leverage: "max leverage", max_open_positions: "open-position cap",
                     max_daily_loss_usd: "daily loss floor", max_open_risk_usd: "open risk cap",
                     max_same_side_positions: "one-side position cap"};
function limitPhrase(k, v){
  const w = LIMIT_WORDS[k] || String(k).replace(/_usd$/, "").replace(/_/g, " ");
  if (v === null) return `Switched off the ${w}`;
  const val = /_usd$/.test(k) && isNum(v) ? fmtUsd(v, Number.isInteger(v) ? 0 : 2) : esc(String(v));
  return `Set the ${w} to ${val}`;
}
/** One plain-words line for a journal entry Claude made. The strategy, where there is one,
    rides along as a quiet tag; the symbol is in the sentence itself. */
/** The journal entries that are actions in the agents list, as opposed to the exchange's own
    trade events (opened/closed/rejected/failed). An agent action carries a source that is not
    "dashboard"; a change you make in the dashboard carries source "dashboard" and is NOT listed
    here (the page says so). A legacy deployment entry with no source at all is kept visible, but
    is credited to no one. Strategy builds and backtests are not journaled at all (they go to
    runs.jsonl / stages with no wall-clock time), so they cannot appear here. */
export const isClaudeAction = e => !!e && e.source !== "dashboard" && (!!e.source || e.event === "deployment");
/* The repo is generic: any agent can drive the CLI, and the journal's "source" says which. Map it to a
   name, a tone and a short mark. We use lettermarks (C / O / X / A), not sourced brand logos, since we
   cannot ship those cleanly. A missing source is never credited to an agent: it reads "Not recorded",
   never Claude. The legacy literal "claude" still reads as Claude Code. */
export function agentOf(src){
  const s = String(src || "").toLowerCase();
  if (!s) return {name: "Not recorded", mark: "?", tone: "mut"};   // no source: credited to no one, never Claude
  if (s === "claude" || s === "claude-code") return {name: "Claude Code", mark: "C", tone: "accent"};
  if (/codex|chatgpt|openai|gpt/.test(s)) return {name: "Codex", mark: "O", tone: "up"};
  if (/grok|xai/.test(s)) return {name: "GrokBot", mark: "X", tone: "down"};
  if (s === "cli") return {name: "Command line", mark: ">", tone: "mut"};   // no marker: cannot tell who ran it
  return {name: src, mark: "A", tone: "mut"};   // unknown source: generic mark + the raw name
}
export function agentIcon(src){
  const a = agentOf(src);
  return `<span class="ag-ic tone-${a.tone}" title="${esc(a.name)}">${esc(a.mark)}</span>`;
}
const caIcon = t => `<span class="ca-ic ${t}" aria-hidden="true"></span>`;
const caKw = (w, t) => `<b class="ca-kw ${t}">${w}</b>`;
export function claudeLine(e){
  const sym = e.symbol ? ` ${esc(e.symbol)}` : "";
  const strat = e.strategy ? ` <span class="ca-s">${esc(e.strategy)}</span>` : "";
  if (e.event === "trade_settings"){
    // mode "off" switches TRADING off, it does not stop watching: the strategy keeps running on
    // paper, so it must never read "Stopped watching" (that is deactivation, a different action)
    if (e.mode !== "auto" && e.mode !== "ask"){
      const inParen = e.strategy ? ` (${esc(e.strategy)})` : "";
      return caIcon("mut") + (e.symbol ? `${caKw("Trading off", "mut")} for${sym}${inParen}, still on paper` : `${caKw("Trading off", "mut")}, still on paper`);
    }
    return e.mode === "auto"
      ? caIcon("up") + `Switched${sym} to ${caKw("auto", "up")}` + strat
      : caIcon("warn") + `Set${sym} to ${caKw("ask-first", "warn")}` + strat;
  }
  if (e.event === "kill_switch")
    return e.on ? caIcon("down") + `Turned the ${caKw("kill switch", "down")} on - stopped everything`
                : caIcon("up") + `Turned the ${caKw("kill switch", "up")} off`;
  if (e.event === "limits_set"){
    const parts = Object.entries(e.changed || {}).map(([k, v]) => limitPhrase(k, v));
    return caIcon("accent") + (parts.length ? `${caKw("Limits", "accent")}: ` + parts.join("; ") : `Set the ${caKw("hard limits", "accent")}`);
  }
  if (e.event === "lesson_added" || e.event === "lesson_edited" || e.event === "lesson_removed"){
    const verb = e.event === "lesson_added" ? "Added a lesson" : e.event === "lesson_edited" ? "Sharpened a lesson" : "Removed a lesson";
    const tone = e.event === "lesson_removed" ? "mut" : "accent";
    const q = e.text ? `: “${esc(trim(String(e.text), 80))}”` : "";
    return caIcon(tone) + caKw(verb, tone) + q;
  }
  if (e.event === "version_trial"){
    // old against new on paper (vtrial.js): started, kept (paper switched) or dropped
    const k = e.event_kind, tone = k === "dropped" ? "mut" : "accent";
    const verb = k === "kept" ? "Kept the new version" : k === "dropped" ? "Dropped the new version" : "Started old vs new";
    return caIcon(tone) + caKw(verb, tone) + sym + strat;
  }
  if (e.event === "deployment"){
    const k = e.event_kind || e.kind;
    if (k === "paper") return caIcon("accent") + `Put${sym} ${caKw("on paper", "accent")}` + strat;
    if (k === "live") return caIcon("down") + `Took${sym} ${caKw("live", "down")}` + strat;
    if (k === "stopped") return caIcon("mut") + `${caKw("Stopped watching", "mut")}${sym}` + strat;
    if (k === "removed" || k === "discarded") return caIcon("mut") + `${caKw(k === "removed" ? "Removed" : "Discarded", "mut")}${sym}` + strat;
    return caIcon("mut") + `Deployment change${sym}` + strat;
  }
  return caIcon("mut") + esc(String(e.event || "Made a change").replace(/_/g, " ")) + sym + strat;
}

/* ── step 2 ── the verdict, the rules that decided it, and what changed ── */
/* The four numbers your rules judge, plus the return that is the point of the thing. A
   number under its own label is read at a glance; the same figures inside a sentence have
   to be parsed. The rule each one answers to is how a cell knows to mark itself failed,
   and the sentence verdict() wrote for it becomes that cell's tooltip - so the plain-words
   reason is still one hover away and still identical to what Claude says in the chat. */
/** Every backtest and every paper track runs the same practice account, so a dollar on one
    row means a dollar on another, and the step's lead line says so once. */
export const PRACTICE_USD = 10000;
/* A run "charged costs" when it recorded a fee or slippage above zero. A run that recorded
   its costs as zero (none charged) or that has no costs field (an older run) did not. */
export const costed = r => { const c = r && r.costs; return !!c && ((+c.fee_bps || 0) > 0 || (+c.slippage_bps || 0) > 0); };

export const BT_STATS = [
  // dollars, not percent: "made $1,262" is read; "+12.6%" has to be converted first
  ["return_pct", "return", null,
   m => isNum(m.net_pnl) ? fmtUsdS(m.net_pnl, 0) : isNum(m.return_pct) ? fmtUsdS(PRACTICE_USD * m.return_pct / 100, 0) : DASH,
   m => `What the practice account made or lost, on ${fmtUsd(PRACTICE_USD, 0)} to start, after the fees and slippage named on the left.${isNum(m.return_pct) ? ` That is ${fmtPct(m.return_pct, 1)}.` : ""}`,
   m => isNum(m.final_equity) ? `on ${fmtUsd(PRACTICE_USD, 0)}, ended at ${fmtUsd(m.final_equity, 0)}` : ""],
  ["sharpe", "steadiness", "sharpe_min", m => isNum(m.sharpe) ? m.sharpe.toFixed(2) : DASH,
   "Sharpe ratio: the return measured against how much it lurched about on the way there. Two strategies can end at the same number, and the steadier one is the one you could actually have held. 1 is a reasonable ride; below 0 it lost money and was bumpy about it.",
   m => m.rules ? `you asked for ${m.rules.sharpe_min}` : ""],
  ["max_drawdown_pct", "worst drop", "max_drawdown_pct", m => pct1(m.max_drawdown_pct),
   "Max drawdown: the deepest fall from a peak to the low that followed before it recovered. The worst stretch you would have had to sit through without giving up. Kept as a percentage because a drop only means anything next to what it dropped from.",
   m => m.rules ? `your limit is ${m.rules.max_drawdown_pct}%` : ""],
  ["trades", "trades", "trades_min", m => isNum(m.trades) ? String(m.trades) : DASH,
   "How many round trips the test took. A handful of trades can look brilliant by luck; the more there are, the more the other numbers mean.",
   m => wonLost(m.all_trades) || (m.rules ? `you asked for at least ${m.rules.trades_min}` : "")],
  ["profit_factor", "win / loss", "profit_factor_min",
   m => isNum(m.profit_factor) ? m.profit_factor.toFixed(2) + "x" : "no losses",
   "Profit factor: every dollar the wins made, divided by every dollar the losses cost. Above 1 means the wins were bigger; 2x means twice as much won as lost.",
   m => wonAgainst(m.all_trades)],
];

/** "33 won, 28 lost" and "$4,197 won against $2,935 lost" - the two sentences the win/loss
 *  numbers hide. Both are read off the trades, so they are empty for a run made before the
 *  trades were kept rather than guessed at from the totals. */
export function wonLost(trades){
  if (!Array.isArray(trades) || !trades.length) return "";
  const w = trades.filter(t => t.pnl > 0).length;
  return `${w} won, ${trades.length - w} lost`;
}
export function wonAgainst(trades){
  if (!Array.isArray(trades) || !trades.length) return "";
  const w = trades.filter(t => t.pnl > 0).reduce((a, t) => a + t.pnl, 0);
  const l = -trades.filter(t => t.pnl <= 0).reduce((a, t) => a + t.pnl, 0);
  return `${fmtUsd(w, 0)} won against ${fmtUsd(l, 0)} lost`;
}

/* One strip, two steps. Step 3 keeps step 2's first four labels so paper can be read against
   the backtest column by column - that comparison is the only reason paper exists as a
   control, and a sentence makes it impossible. */
export function statStrip(cells, m, missed, says, big){
  return `<div class="btstats${big ? " big" : ""}">${cells.map(([key, label, rule, fmt, means, small]) => {
    const i = rule ? (missed || []).indexOf(rule) : -1;
    const why = i >= 0 ? (says || [])[i] : "";
    const v = fmt(m);
    const tone = v === DASH ? "" : key === "return_pct" ? (m.net_pnl >= 0 || m.return_pct >= 0 ? "up" : "down")
      : i >= 0 ? "down" : "";
    const tip = typeof means === "function" ? means(m) : means;
    // the label always says what the number is; the value, when it missed a rule, says why
    // the sub-line is the detail page's: a row has no room for it, and the same five cells
    // serve both, so it is asked for rather than always drawn
    const sub = big && small ? (typeof small === "function" ? small(m) : small) : "";
    return `<div class="btstat${i >= 0 ? " miss" : ""}">
      <b class="${tone}${why ? " jar" : ""}"${why ? ` data-tip="${esc(why)}"` : ""}>${v}</b>
      <span class="jar" data-tip="${esc(tip)}">${label}</span>
      ${sub ? `<small>${esc(sub)}</small>` : ""}</div>`;
  }).join("")}</div>`;
}


/* What the last run was tested on, so "passed" is never read as passing on every market
   the idea lists, and a result tested with no costs says so beside the number. */
export function testedOn(s){
  const r = s.latest_run;
  if (!r || !(r.symbols || []).filter(Boolean).length)
    return `trades ${esc((s.markets || []).join(", "))} · ${esc(s.timeframe || "")}`;
  const c = r.costs || {}, fee = +c.fee_bps || 0, slip = +c.slippage_bps || 0;
  const costs = fee || slip ? `fees ${fee} bps + slippage ${slip} bps` : "no fees or slippage";
  return `tested on ${esc(r.symbols.filter(Boolean).join(", "))} · ${esc(r.timeframe || s.timeframe || "")} · ${costs}`;
}

/* The market "Try it on paper" sends: the one the backtest passed on, when it tested one. */
export function paperSymbol(s){
  const tested = ((s.latest_run || {}).symbols || []).filter(Boolean);
  const single = !s.universe || s.universe === "single";
  return single && tested.length === 1 ? tested[0] : (s.markets || [])[0];
}



/* ── compare two tries: the diff is the product, the curves are decoration ── */


/* ── step 3 ── paper never stops, so a live strategy keeps its row here ── */
/* Step 3's strip. The first four cells are step 2's, label for label, so paper reads against
   the backtest column by column - that comparison is the only reason paper exists as a
   control group. The fifth is paper's alone: what it is holding at this second, which lives
   in the live state rather than the track, so a row that has closed nothing yet can still
   show it is in a position. */
export const PAPER_STATS = [
  ["return_pct", "return", null,
   t => t.metrics && isNum(t.metrics.net_pnl) ? fmtUsdS(t.metrics.net_pnl, 0) : DASH,
   t => `What the practice account has made or lost since this went on paper, on ${fmtUsd(PRACTICE_USD, 0)} to start.${
     t.metrics && isNum(t.metrics.return_pct) ? ` That is ${fmtPct(t.metrics.return_pct, 1)}.` : " Too early to say."}`,
   t => t.metrics && isNum(t.metrics.final_equity)
     ? `on ${fmtUsd(PRACTICE_USD, 0)}, now ${fmtUsd(t.metrics.final_equity, 0)}` : "too early to say"],
  ["sharpe", "steadiness", null,
   t => t.metrics && isNum(t.metrics.sharpe) ? t.metrics.sharpe.toFixed(2) : DASH,
   "Sharpe ratio: the return measured against how much it lurched about getting there. The same number step 2 shows, measured the same way, so the two can be compared.",
   t => t.metrics ? "the same measure as step 2" : "too early to say"],
  ["max_drawdown_pct", "worst drop", null,
   t => t.metrics && isNum(t.metrics.max_drawdown_pct) ? pct1(t.metrics.max_drawdown_pct) : DASH,
   "The deepest fall from a peak since this went on paper. Worse than the backtest's means the live-money version would have been harder to hold than the test suggested.",
   t => t.metrics && isNum(t.metrics.max_drawdown_pct)
     ? `about ${fmtUsd(PRACTICE_USD * t.metrics.max_drawdown_pct / 100, 0)} down from a high` : "too early to say"],
  ["trades", "trades", null, t => isNum(t.trades) ? String(t.trades) : DASH,
   t => t.last_trade
     ? `Round trips closed since this went on paper. The last one closed ${ago(t.last_trade.exit_ts)}: ${t.last_trade.side}, ${fmtUsdS(t.last_trade.pnl, 2)}, ended on ${t.last_trade.exit_reason}.`
     : isNum(t.trades)
       ? "Round trips closed since this went on paper. Nothing has closed yet - a position still open is in the cell beside this one."
       : "Not counted yet: the engine needs a longer window before it can be run over this run at all, so there is no number to show rather than a zero.",
   t => wonLost(t.closed) || (isNum(t.trades) ? "" : "not counted yet")],
  ["position", "holding", null, t => posValue(t), t => posTip(t), t => posSmall(t)],
];
/** The sub-line under HOLDING: what the open trade is doing, or why there is no trade. */
export function posSmall(t){
  const r = liveRow(t), o = r && r.open_trade;
  if (!r) return "";
  if (!o) return "watching";
  return isNum(o.unrealized_pct) ? `${fmtPct(o.unrealized_pct, 2)} so far, not yet counted` : "open now";
}

function liveRow(t){
  const rows = (S.data && S.data.active) || [];
  return rows.find(x => x.strategy === t.strategy && x.symbol === t.symbol) || null;
}

export function posValue(t){
  const r = liveRow(t);
  if (!r) return DASH;
  const o = r.open_trade;
  if (!o) return `<span class="flat">flat</span>`;
  return `<span class="${o.side === "short" ? "down" : "up"}">${esc(String(o.side).toUpperCase())}</span>`;
}

export function posTip(t){
  const r = liveRow(t);
  if (!r) return "Nothing is reporting on this one right now.";
  const o = r.open_trade;
  if (!o) return `Not in a trade. ${r.state}, last price ${fmtP(r.price)}.`;
  return `In a ${o.side} opened at ${fmtClock(o.entry_ts)} from ${fmtP(o.entry)}.${
    isNum(o.unrealized_pct) ? ` ${fmtPct(o.unrealized_pct, 2)} so far, which is not counted in the numbers beside this until it closes.` : ""}`;
}


/* A paper return is always net of trading costs, so the row says so: the numbers beside it
   are after a fee and slippage, not the costless best case. */
export function afterCosts(t){
  const fee = +t.fee_bps || 0, slip = +t.slippage_bps || 0;
  if (!fee && !slip) return "";
  return ` · <span class="jar" data-tip="The return, steadiness and worst drop beside this are after ${fee} bps fee and ${slip} bps slippage a side. ${esc((t.costs || {}).says || "")}">after costs</span>`;
}


/* ── step 4 ── only the person at the keyboard can switch this on ── */
/* One exchange under a strategy: its logo, the account label, the price feed it reads, what
   it has at stake, the live state, and an Off / Ask / Auto switch. Each exchange is its own

/* What the running strategies have decided, newest first. On every step, because it is the
   thing a user came to look at whichever step they happen to be reading.

   Step 4 is the exception: there the feed is the real-money record, so it shows only what a
   strategy trading real money decided. Paper lines under "Real money, your say-so" read as
   money moving, which is the one mistake this page must never make - and with nothing live

/* The sidebar nav badges: live-and-open on Desk, the unread count on Activity, the strategy
   count on Library, and connected-or-"connect" on Connections. Real counts, from loaded data. */
export function paintNav(){
  const deps = D.deps || [];
  const live = new Set(deps.filter(d => (d.trading_on || []).length).map(d => d.strategy)).size;
  const open = positions().length, connected = conns().length;
  let unread = 0;
  try { unread = unreadCount(recentAlerts()); } catch (e) { /* alerts not ready yet */ }
  let waiting = 0;
  try { waiting = pendingApprovals().length; } catch (e) { /* trading not ready yet */ }
  // a news check waiting on the user's answer is also something waiting for you, so it joins the
  // same count rather than hiding on a card
  try { waiting += newsWaitingCount(); } catch (e) { /* stages not ready yet */ }
  // the unread counter is merged into one place -- the alerts bell in the top bar -- so the Activity
  // nav item no longer repeats it. The Activity badge now carries only the actionable count: orders
  // waiting on your approval, as a distinct "N waiting" badge, never the generic unread. Library's
  // badge is gone (it is the indicator/concept library, not a strategy count); the Desk badge counted
  // open positions, not desk items, so it is gone too (Positions shows that count).
  setNavCount("n-desk", "", open || live ? `${live} live · ${open} open` : "");
  setNavCount("n-activity", waiting ? `<span class="nv-wait">${waiting} waiting</span>` : "",
    waiting ? `${waiting} order${waiting === 1 ? "" : "s"} waiting for your approval` : (unread ? `${unread} unread on the alerts bell` : ""));
  setNavCount("n-library", "", "");
  setNavCount("n-connections", connected ? "" : '<span class="nv-connect">connect</span>', connected ? `${connected} connected` : "none connected yet");
}
function setNavCount(id, html, title){
  const el = $("#" + id);
  if (!el) return;
  el.innerHTML = html;
  const btn = el.closest("button");
  if (btn) btn.title = title || "";
}
export function paintDesk(force){
  const el = $("#desk");
  if (!el) return;
  if (D.stages === null && !D.busy){ D.busy = true; deskLoad().finally(() => { D.busy = false; }); }
  const banner = D.msg ? `<div class="guard" ${D.msg.bad ? 'style="border-color:var(--down)"' : ""}>
      <div>${D.msg.bad ? "<b>That did not work.</b> " : ""}${esc(D.msg.text)}</div>
      <button class="dbtn" data-deskmsg="x">Dismiss</button></div>` : "";
  const failed = deskErrorHTML();
  if (failed) return setHTML(el, banner + failed);
  // The only Desk is the v3 Desk (the classic step view was removed). A backtest/paper/live detail
  // page renders in the same clean v3 frame (it carries its own Desk back link).
  if (!DET.kind && deskKnown()){
    if (force) el._h = null;
    setHTML(el, banner + renderDeskV3());
    applySearch();            // re-apply the stage search filter after a re-render
    focusRow(el);
    return;
  }
  // the desk is not known yet (first load): a quiet placeholder
  if (!DET.kind){
    if (force) el._h = null;
    setHTML(el, banner + `<div class="d3-loading" role="status">Loading your desk…</div>`);
    return;
  }
  if (DET.kind && !DET.data && !DET.err) detailLoad(() => paintDesk(true));
  if (force) el._h = null;
  setHTML(el, `${banner}<div class="d3-detwrap">${detailHTML()}</div>`);
  focusRow(el);
}

/** Open a detail page, or go back to the step it belongs to. Both write the hash, so a
 *  detail page can be reloaded onto and the back button leaves it. */
export function goDetail(kind, strategy, key){
  D.msg = null;
  D.step = kind === "paper" ? 2 : kind === "live" ? 3 : 1;
  openDetail(kind, strategy, key);
  paintDesk(true); writeHash(); scrollTo(0, 0);
}
export function goStep(step){
  D.msg = null; D.step = step; closeDetail();
  paintDesk(true); writeHash(); scrollTo(0, 0);
}

/* The themed select (tsel): a button + a listbox menu, keyboard accessible, replacing the raw
   native <select> for the per-stage sort and the Activity page filters. */
function closeTsel(except){
  document.querySelectorAll(".tsel.open").forEach(t => {
    if (t === except) return;
    t.classList.remove("open");
    const m = t.querySelector(".tsel-menu"), b = t.querySelector(".tsel-btn");
    if (m) m.hidden = true; if (b) b.setAttribute("aria-expanded", "false");
  });
}
function openTsel(t, focusOpt){
  closeTsel(t);
  const m = t.querySelector(".tsel-menu"), b = t.querySelector(".tsel-btn"), willOpen = m.hidden;
  m.hidden = !willOpen; t.classList.toggle("open", willOpen); b.setAttribute("aria-expanded", String(willOpen));
  if (willOpen && focusOpt){ const o = m.querySelector(".tsel-opt.on") || m.querySelector(".tsel-opt"); if (o) o.focus(); }
}
function setTsel(name, val){
  const [group, key] = name.split(".");
  if (group === "sort"){
    DV.sort[key] = val;
    try { localStorage.setItem("desk.sort", JSON.stringify(DV.sort)); } catch (err) { /* no store */ }
    paintDesk(true);
  } else if (group === "ap"){ DV.ap[key] = val; paintActivity(); }
  else if (group === "det" && key === "try"){ goDetail("bt", DET.strategy, val); }
}
document.addEventListener("click", e => {
  const opt = e.target.closest(".tsel-opt");
  if (opt){ const t = opt.closest(".tsel"); setTsel(t.dataset.tsel, opt.dataset.tselval); return; }
  const btn = e.target.closest(".tsel-btn");
  if (btn){ openTsel(btn.closest(".tsel")); return; }
  if (!e.target.closest(".tsel")) closeTsel();
});
document.addEventListener("click", e => {
  // the agent Connect modal closes on a backdrop click (its X is handled by data-agentclose)
  if (DV.agentModal && e.target.classList && e.target.classList.contains("acm-modal")){ DV.agentModal = null; paintClaude(); return; }
  // close the global venue selector when the click lands outside it
  if (DV.gvMenu && !(e.target.closest && e.target.closest(".gv"))){ DV.gvMenu = false; render(); }
});
/* Any horizontally-scrolling table card gets a full-screen button when its content overflows. One
   shared handler and modal (focus-trapped, Esc to close); the page underneath never repaints, because
   the modal holds a clone appended to the body. */
const HX_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3H5a2 2 0 00-2 2v3M16 3h3a2 2 0 012 2v3M8 21H5a2 2 0 01-2-2v-3M16 21h3a2 2 0 002-2v-3"/></svg>';
export function markScrollCards(root){
  (root || document).querySelectorAll(".tw, .ld-scroll, .btv-trades").forEach(el => {
    if (el.closest(".hx-modal")) return;                  // never wrap the full-screen clone itself
    const over = el.scrollWidth > el.clientWidth + 2;
    const wrapped = el.parentElement && el.parentElement.classList.contains("hcard");
    if (over && !wrapped){
      const wrap = document.createElement("div"); wrap.className = "hcard";
      el.replaceWith(wrap); wrap.appendChild(el);
      const b = document.createElement("button"); b.type = "button"; b.className = "hexpand";
      b.setAttribute("data-hexpand", ""); b.setAttribute("aria-label", "Full screen"); b.innerHTML = HX_SVG;
      wrap.appendChild(b);
    } else if (!over && wrapped){
      const wrap = el.parentElement; const b = wrap.querySelector(".hexpand"); if (b) b.remove(); wrap.replaceWith(el);
    }
  });
}
let _hxReturn = null;
function openHExpand(scrollEl){
  const clone = scrollEl.cloneNode(true); clone.classList.remove("hcard");
  const modal = document.createElement("div");
  modal.className = "d3-modal hx-modal"; modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true"); modal.setAttribute("aria-label", "Full view");
  modal.innerHTML = `<div class="d3-modalbox" tabindex="-1"><div class="d3-modalhd"><h2>Full view</h2><button class="d3-modalx" data-hxclose aria-label="Close">✕</button></div><div class="d3-modalbody hx-modalbody"></div></div>`;
  modal.querySelector(".hx-modalbody").appendChild(clone);
  document.body.appendChild(modal);
  _hxReturn = document.activeElement;
  const box = modal.querySelector(".d3-modalbox"); if (box) box.focus();
}
function closeHExpand(){
  const m = document.querySelector(".hx-modal"); if (!m) return;
  m.remove(); if (_hxReturn && _hxReturn.focus) _hxReturn.focus(); _hxReturn = null;
}
document.addEventListener("click", e => {
  const b = e.target.closest && e.target.closest("[data-hexpand]");
  if (b){ const el = b.parentElement.querySelector(".tw, .ld-scroll, .btv-trades"); if (el) openHExpand(el); return; }
  const m = document.querySelector(".hx-modal");
  if (m && (e.target.classList.contains("hx-modal") || (e.target.closest && e.target.closest("[data-hxclose]")))) closeHExpand();
});
document.addEventListener("keydown", e => {
  const m = document.querySelector(".hx-modal"); if (!m) return;
  if (e.key === "Escape"){ e.preventDefault(); closeHExpand(); return; }
  if (e.key === "Tab"){
    const box = m.querySelector(".d3-modalbox");
    const f = [...box.querySelectorAll('a[href],button,[tabindex]:not([tabindex="-1"])')].filter(x => !x.disabled && x.offsetParent !== null);
    if (!f.length) return; const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first){ e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last){ e.preventDefault(); first.focus(); }
  }
});
addEventListener("resize", () => markScrollCards());
// catch every render path (including async detail loads): one debounced pass per DOM-change batch
if (typeof document !== "undefined" && typeof MutationObserver !== "undefined"){
  let _hxPending = false;
  new MutationObserver(() => {
    if (_hxPending) return; _hxPending = true;
    requestAnimationFrame(() => { _hxPending = false; markScrollCards(); });
  }).observe(document.documentElement, {childList: true, subtree: true});
}
// the agent Connect modal lives inside the painted page (not a body-level clone), so focus and the
// tab-list keys are handled here against .acm-modal. focusAgentTab re-homes focus on the selected
// chooser chip after each repaint, so Left/Right stay on the row and the choice is always visible.
function focusAgentTab(){ const el = document.querySelector('.acm-tab[aria-selected="true"]'); if (el) el.focus(); }
document.addEventListener("keydown", e => {
  if (!DV.agentModal) return;
  if (e.key === "Escape"){ e.preventDefault(); DV.agentModal = null; paintClaude(); return; }
  // Left/Right/Home/End move the selected agent along the chooser row (a standard tab list)
  const tab = e.target.closest && e.target.closest(".acm-tab");
  if (tab){
    const tabs = [...document.querySelectorAll(".acm-tab")]; const i = tabs.indexOf(tab); let j = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") j = (i + 1) % tabs.length;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") j = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") j = 0;
    else if (e.key === "End") j = tabs.length - 1;
    if (j >= 0){ e.preventDefault(); DV.agentModal = tabs[j].dataset.agenttab; paintClaude(); focusAgentTab(); return; }
  }
  // keep Tab inside the modal, so focus never falls back to the page underneath
  if (e.key === "Tab"){
    const box = document.querySelector(".acm-modal .d3-modalbox"); if (!box) return;
    const f = [...box.querySelectorAll('a[href],button:not([tabindex="-1"]),[tabindex="0"]')].filter(x => !x.disabled && x.offsetParent !== null);
    if (!f.length) return; const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first){ e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last){ e.preventDefault(); first.focus(); }
  }
});
document.addEventListener("keydown", e => {
  const t = e.target.closest(".tsel"); if (!t) return;
  const m = t.querySelector(".tsel-menu"), opts = [...m.querySelectorAll(".tsel-opt")];
  if (e.target.closest(".tsel-btn")){
    if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " "){ e.preventDefault(); openTsel(t, true); }
    return;
  }
  const opt = e.target.closest(".tsel-opt"); if (!opt) return;
  const i = opts.indexOf(opt);
  if (e.key === "ArrowDown"){ e.preventDefault(); (opts[Math.min(i + 1, opts.length - 1)] || opt).focus(); }
  else if (e.key === "ArrowUp"){ e.preventDefault(); (opts[Math.max(i - 1, 0)] || opt).focus(); }
  else if (e.key === "Home"){ e.preventDefault(); opts[0].focus(); }
  else if (e.key === "End"){ e.preventDefault(); opts[opts.length - 1].focus(); }
  else if (e.key === "Enter" || e.key === " "){ e.preventDefault(); setTsel(t.dataset.tsel, opt.dataset.tselval); }
  else if (e.key === "Escape"){ e.preventDefault(); openTsel(t); const b = t.querySelector(".tsel-btn"); if (b) b.focus(); }
});
/* Search boxes: the per-stage card filter (in place) and the Activity page search. */
document.addEventListener("input", e => {
  if (e.target.closest("[data-search]")){ DV.search = e.target.value; return applySearch(); }
  if (e.target.closest("[data-apsearch]")){
    DV.ap.q = e.target.value; paintActivity();
    const box = document.querySelector("[data-apsearch]");
    if (box){ box.focus(); const n = box.value.length; try { box.setSelectionRange(n, n); } catch (err) { /* type=search */ } }
  }
  if (e.target.closest("[data-cpsearch]")){
    DV.cp.q = e.target.value; paintClaude();
    const box = document.querySelector("[data-cpsearch]");
    if (box){ box.focus(); const n = box.value.length; try { box.setSelectionRange(n, n); } catch (err) { /* type=search */ } }
  }
});
/* The Activity date-range picker: a themed calendar popover, not native date inputs. */
function calYM(){ const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; }
function calTodayISO(){ const d = new Date(); return `${calYM()}-${String(d.getDate()).padStart(2, "0")}`; }
function calClick(t){
  const a = t.dataset;
  if (a.calopen !== undefined){
    DV.ap.cal.open = !DV.ap.cal.open;
    if (DV.ap.cal.open) DV.ap.cal.view = (DV.ap.from || calTodayISO()).slice(0, 7);
    paintActivity(); return true;
  }
  if (a.calnav !== undefined){
    let [y, m] = (DV.ap.cal.view || calYM()).split("-").map(Number);
    m += (+a.calnav); if (m < 1){ m = 12; y--; } if (m > 12){ m = 1; y++; }
    DV.ap.cal.view = `${y}-${String(m).padStart(2, "0")}`; paintActivity(); return true;
  }
  if (a.calpick !== undefined){
    const iso = a.calpick, f = DV.ap.from, tt = DV.ap.to;
    if (!f || (f && tt)){ DV.ap.from = iso; DV.ap.to = ""; }       // start a new range
    else if (iso >= f){ DV.ap.to = iso; }                          // complete it forward
    else { DV.ap.to = f; DV.ap.from = iso; }                       // or backward (swap)
    DV.ap.when = "all"; DV.ap.cal.view = iso.slice(0, 7); paintActivity(); return true;
  }
  if (a.caltoday !== undefined){
    const iso = calTodayISO(); DV.ap.from = iso; DV.ap.to = iso; DV.ap.when = "all"; DV.ap.cal.view = iso.slice(0, 7);
    paintActivity(); return true;
  }
  if (a.calclear !== undefined){ DV.ap.from = ""; DV.ap.to = ""; DV.ap.when = "all"; paintActivity(); return true; }
  return false;
}
document.addEventListener("click", e => {
  const c = e.target.closest && e.target.closest("[data-calopen],[data-calnav],[data-calpick],[data-caltoday],[data-calclear]");
  if (c){ calClick(c); return; }
  // a click outside the calendar closes it
  if (DV.ap.cal.open && !(e.target.closest && e.target.closest(".ap-cal"))){ DV.ap.cal.open = false; paintActivity(); }
});
document.addEventListener("keydown", e => {
  if (!DV.ap.cal.open) return;
  if (e.key === "Escape"){ e.preventDefault(); DV.ap.cal.open = false; paintActivity();
    const b = document.querySelector("[data-calopen]"); if (b) b.focus(); return; }
  const cell = e.target.closest && e.target.closest(".cal-d");
  if (!cell) return;
  if (e.key === "Enter" || e.key === " "){ e.preventDefault(); calClick(cell); return; }
  const step = {ArrowRight: 1, ArrowLeft: -1, ArrowDown: 7, ArrowUp: -7}[e.key];
  if (step){ e.preventDefault(); const days = [...document.querySelectorAll(".cal-d")];
    const next = days[days.indexOf(cell) + step]; if (next) next.focus(); }
});

/* ── actions ── one door each, and they all go through the same endpoints the CLI uses ── */
document.addEventListener("click", async e => {
  // a strategy name is an anchor to #strategy/<name>: let the browser navigate (which pushes
  // a history entry, so Back returns here) rather than opening the row's own screen under it
  if (e.target.closest("a[href^='#strategy']")) return;
  const t = e.target.closest("[data-step],[data-topaper],[data-golive],[data-venue],[data-mx],[data-mxadd],[data-deskmsg]"
    + ",[data-detopen],[data-detback],[data-detbt],[data-detfilter],[data-detallt]"
    + ",[data-gv],[data-gvmenu],[data-heromode],[data-eqrange],[data-actfilter],[data-possort],[data-rowtoggle],[data-actshowall],[data-stage],[data-apfilter],[data-apwhen],[data-cpfilter],[data-cpwhen],[data-cpback],[data-agentmodal],[data-agenttab],[data-agentclose],[data-copy]");
  if (!t) return;
  // ── the v3 Desk's own controls: filter chips, sort, venue scope, toggles. Each just sets state and
  // repaints; none touches a trade.
  // the Overview / Desk sub-view and the global venue scope. Pure view state; no trade.
  // the venue selector and Real | Paper toggle are shared with the Positions page, so repaint the
  // current view (render), not only the Desk
  if (t.dataset.gvmenu !== undefined){ DV.gvMenu = !DV.gvMenu; render(); return; }
  if (t.dataset.gv !== undefined){ DV.gv = t.dataset.gv; DV.gvMenu = false; try { localStorage.setItem("desk.gv", DV.gv); } catch (e) {} render(); return; }
  // item 8: the account card's Real | Paper toggle. Pure view state; no trade.
  if (t.dataset.heromode !== undefined){ DV.heroMode = t.dataset.heromode; render(); return; }
  // item C: the account chart's 1D/1W/1M/All ranges. Pure view state; no trade.
  if (t.dataset.eqrange !== undefined){ DV.eqRange = t.dataset.eqrange; paintDesk(true); return; }
  if (t.dataset.actfilter !== undefined){ DV.actFilter = t.dataset.actfilter; paintDesk(true); return; }
  if (t.dataset.possort !== undefined){ DV.posSort = t.dataset.possort; paintDesk(true); return; }
  if (t.dataset.rowtoggle !== undefined){ const k = t.dataset.rowtoggle; if (DV.open[k]) delete DV.open[k]; else DV.open[k] = true; paintDesk(true); return; }
  if (t.dataset.actshowall !== undefined){ DV.actShowAll = t.dataset.actshowall === "1"; paintDesk(true); return; }
  if (t.dataset.stage !== undefined){ DV.stageFilter = t.dataset.stage; DV.search = ""; paintDesk(true); return; }
  // the positions selector lives both in the card panel and in the expand modal; a click is scoped
  // to the surface it came from, so the modal's dropdown never opens the card's underneath (or vice versa)
  if (t.dataset.apfilter !== undefined){ DV.ap.type = t.dataset.apfilter; paintActivity(); return; }
  if (t.dataset.apwhen !== undefined){ DV.ap.when = t.dataset.apwhen; DV.ap.from = DV.ap.to = ""; paintActivity(); return; }
  if (t.dataset.cpfilter !== undefined){ DV.cp.type = t.dataset.cpfilter; paintClaude(); return; }
  if (t.dataset.cpwhen !== undefined){ DV.cp.when = t.dataset.cpwhen; paintClaude(); return; }
  if (t.dataset.cpback !== undefined){ DV.cpSel = null; paintClaude(); return; }
  if (t.dataset.agentmodal !== undefined){ DV.agentModal = t.dataset.agentmodal; paintClaude(); focusAgentTab(); return; }
  // the chooser row swaps the agent in place: repaint, then move focus to the now-selected tab
  if (t.dataset.agenttab !== undefined){ DV.agentModal = t.dataset.agenttab; paintClaude(); focusAgentTab(); return; }
  if (t.dataset.agentclose !== undefined){ DV.agentModal = null; paintClaude(); return; }
  if (t.dataset.copy !== undefined){ copyWithFeedback(t, t.dataset.copy); return; }
  if (t.dataset.deskmsg !== undefined){ deskSay(null); return; }
  if (t.dataset.detfilter !== undefined){ DET.filter = t.dataset.detfilter; paintDesk(true); return; }
  if (t.dataset.detallt !== undefined){ DET.allTrades = !DET.allTrades; paintDesk(true); return; }
  if (t.dataset.detback !== undefined){ goStep(+t.dataset.detback); return; }
  if (t.dataset.detbt !== undefined){
    const [strategy, n] = t.dataset.detbt.split("|");
    return goDetail("bt", strategy, n);
  }
  if (t.dataset.detopen !== undefined && !e.target.closest("button:not(.rowopen),select,input,a,.tsel")){
    const [kind, strategy, symbol] = t.dataset.detopen.split("|");
    const k = kind === "paper" ? "paper" : kind === "live" ? "live" : "bt";
    return goDetail(k, strategy, (k === "paper" || k === "live") ? symbol : null);
  }
  if (t.dataset.step !== undefined){ D.msg = null; D.step = +t.dataset.step; closeDetail(); paintDesk(true); writeHash(); scrollTo(0, 0); return; }
  try {
    if (t.dataset.topaper){
      const s = (D.stages || []).find(x => x.strategy === t.dataset.topaper) || {};
      const symbol = paperSymbol(s);
      if (!symbol) throw new Error(`${t.dataset.topaper} does not say which market it trades`);
      await post("/api/promote", {strategy: t.dataset.topaper, symbol, to: "paper"});
      D.step = 2;
    } else if (t.dataset.golive){
      const [strategy, symbol] = t.dataset.golive.split("|");
      const conns = (S.data && S.data.trading && S.data.trading.connections) || [];
      if (!conns.length) throw new Error("connect an exchange first, on the Connections page");
      D.step = 3;
      deskSay(`${strategy} is ready for real money. Switch on an exchange below to start -
               nothing trades until you do.`);
    } else if (t.dataset.venue){
      const [strategy, symbol, venue] = t.dataset.venue.split("|");
      const on = t.getAttribute("aria-checked") === "true";
      if (on) await post("/api/stop", {strategy, symbol, venue});
      else if (confirm(`Trade ${strategy} on ${symbol} with real money at ${venue}?\n\n`
                       + `your agent will ask you before each order.`))
        { if (await tradeLive(strategy, symbol, venue, false)) return; }
      else return;
    } else if (t.dataset.mx){
      // one segment of an exchange's Off / Ask / Auto switch. Auto takes the same explicit
      // confirm the page asks for today, through the in-page dialog, never window.confirm.
      const [strategy, symbol, connection] = t.dataset.mx.split("|");
      const mode = t.dataset.mxmode;
      if (t.getAttribute("aria-checked") === "true") return;   // already on this mode
      if (mode === "auto"){
        const c = conns().find(x => x.name === connection), stake = c ? stakesTag(c) : {word: "Real money"};
        const line = stake.word === "Real money" ? `<p><b>This connection uses real money. You can lose it.</b></p>`
          : stake.word === "Evaluation" ? `<p><b>This is an evaluation: a paper balance, but real stakes.</b> Losing its loss room ends the run you paid for.</p>`
          : `<p>This is practice money, so nothing real is at stake.</p>`;
        askConfirm({title: "Place orders automatically?", ok: "Turn on Auto", danger: stake.word !== "Paper",
          body: `<p>Orders will be placed on <b>${esc(connection)}</b> without asking, every time
            ${esc(strategy)} signals on ${esc(symbol)}.</p>${line}
            <p>It still stops at your limits, and you can switch back to Ask or Off at any time,
            or press Stop everything.</p>`,
          onOk: async () => {
            try { await post("/api/trade-settings", {strategy, symbol, connection, mode: "auto"});
              await deskLoad(); await loadState(); }
            catch (err){ if (err.data && err.data.news_hold){ goToNewsHold(err); return; } deskSay(err.message, true); }
          }});
        return;
      }
      await post("/api/trade-settings", {strategy, symbol, connection, mode});
    } else if (t.dataset.mxadd){
      // adding a connection puts it on in Ask (approve each order) -- the safe default; the
      // user can switch it to Auto or Off from its row.
      const [strategy, symbol, connection] = t.dataset.mxadd.split("|");
      await post("/api/trade-settings", {strategy, symbol, connection, mode: "ask"});
    }
    await deskLoad();
    await loadState();
  } catch (err){
    // held by the news check: show that strategy's News check card, not a raw error
    if (err.data && err.data.news_hold){ goToNewsHold(err); return; }
    deskSay(err.message, true);
  }
});
document.addEventListener("change", async e => {
  const rule = e.target.closest("input[data-rule]");
  if (rule){
    const before = (D.stages || []).map(s => [s.strategy, s.latest_run && s.latest_run.verdict]);
    try {
      const out = await post("/api/rules", {rules: {[rule.dataset.rule]: rule.value}});
      const flipped = (out.strategies || []).filter(x => x.was !== x.verdict);
      D.flash = flipped.length
        ? flipped.map(x => `<b>${esc(x.strategy)}</b> ${x.verdict === "pass" ? "now passes" : "no longer passes"}`).join(" · ")
        : "Rules changed - every verdict still stands.";
      await deskLoad();
    } catch (err){ deskSay(err.message, true); }
    return;
  }
  const cmp = e.target.closest("select[data-cmp]");
  if (cmp){
    const k = cmp.dataset.cmp;
    D.cmp[k] = k === "strategy" ? cmp.value : +cmp.value;
    if (k === "strategy"){ D.cmp.a = D.cmp.b = null; }
    paintDesk(true);
  }
});

/* A chart is drawn at a width rather than stretched to one, so a window that changes size
   has to redraw it. Only while a detail page is open: nothing else here is measured. */
let resizeWait = 0;
addEventListener("resize", () => {
  if (!DET.kind) return;
  clearTimeout(resizeWait);
  resizeWait = setTimeout(() => paintDesk(true), 200);
});

/* ── the equity chart's hover crosshair ──────────────────────────────────────
   A vertical line, a dot and a tooltip (date, equity, change from the start) that snap to the
   nearest point as the mouse moves over any .chart, and step with the arrow keys when it has
   focus. Pure read-out over data the SVG already carries; nothing is fetched. */
function cxPoints(svg){
  if (!svg._cx) svg._cx = (svg.dataset.pts || "").split(";").map(s => {
    const a = s.split(","); return {px: +a[0], py: +a[1], ts: +a[2], v: +a[3]};
  }).filter(p => isFinite(p.px));
  return svg._cx;
}
function cxShow(svg, clientX, forceIdx){
  const pts = cxPoints(svg); if (!pts.length) return;
  const W = +svg.dataset.w, rect = svg.getBoundingClientRect();
  let idx;
  if (forceIdx != null) idx = Math.max(0, Math.min(pts.length - 1, forceIdx));
  else { const vbX = (clientX - rect.left) / rect.width * W; idx = 0; let best = Infinity;
    pts.forEach((p, i) => { const d = Math.abs(p.px - vbX); if (d < best){ best = d; idx = i; } }); }
  svg._idx = idx;
  const p = pts[idx], g = svg.querySelector(".cx");
  if (!g) return;
  g.querySelector(".cx-v").setAttribute("x1", p.px); g.querySelector(".cx-v").setAttribute("x2", p.px);
  const dot = g.querySelector(".cx-d"); dot.setAttribute("cx", p.px); dot.setAttribute("cy", p.py);
  g.style.display = "";
  const tip = svg.parentNode && svg.parentNode.querySelector(".cx-tip");
  if (tip){
    const start = +svg.dataset.start, chg = p.v - start, pct = start ? chg / start * 100 : 0, up = chg >= 0;
    tip.innerHTML = `<span class="cx-when">${esc(fmtDT(p.ts))}</span>`
      + `<span class="cx-val">${esc(fmtUsd(p.v, 0))}</span>`
      + `<span class="cx-chg ${up ? "up" : "down"}">${up ? "+" : "−"}${esc(fmtUsd(Math.abs(chg), 0))} · ${up ? "+" : "−"}${Math.abs(pct).toFixed(1)}%</span>`;
    tip.hidden = false;
    const sx = p.px / W * rect.width;
    tip.style.left = sx + "px"; tip.style.top = Math.max(0, p.py - 8) + "px";
    tip.classList.toggle("flip", sx > rect.width * 0.62);
  }
}
function cxHide(svg){
  const g = svg.querySelector(".cx"); if (g) g.style.display = "none";
  const tip = svg.parentNode && svg.parentNode.querySelector(".cx-tip"); if (tip) tip.hidden = true;
}
let cxActive = null;
document.addEventListener("mousemove", e => {
  const svg = e.target.closest ? e.target.closest("svg.chart") : null;
  if (svg){ cxActive = svg; cxShow(svg, e.clientX); }
  else if (cxActive){ cxHide(cxActive); cxActive = null; }
});
document.addEventListener("keydown", e => {
  const svg = e.target.closest ? e.target.closest("svg.chart") : null;
  if (!svg) return;
  if (e.key === "ArrowRight" || e.key === "ArrowLeft"){
    e.preventDefault();
    const pts = cxPoints(svg), cur = svg._idx == null ? pts.length - 1 : svg._idx;
    cxShow(svg, 0, cur + (e.key === "ArrowRight" ? 1 : -1)); cxActive = svg;
  } else if (e.key === "Escape"){ cxHide(svg); cxActive = null; }
});
document.addEventListener("focusout", e => {
  const svg = e.target.closest ? e.target.closest("svg.chart") : null;
  if (svg) cxHide(svg);
});

/* On touch devices, a tap toggles a structured hover card (there is no hover). Desktop keeps the
   hover; this is a no-op there. Tapping elsewhere, or another card, closes the open one. */
document.addEventListener("click", e => {
  if (!window.matchMedia || !window.matchMedia("(hover: none)").matches) return;
  const tip = e.target.closest && e.target.closest(".has-tip");
  document.querySelectorAll(".has-tip.tip-open").forEach(el => { if (el !== tip) el.classList.remove("tip-open"); });
  if (tip){ flipTip(tip); tip.classList.toggle("tip-open"); }
});

/* Hover cards open above the trigger by default. Near the top of the viewport (the Open P&L stat
   in the hero, for one) that clips the card, so flip it below when there is not enough room above. */
function flipTip(tip){
  const card = tip.querySelector(":scope > .htip"); if (!card) return;
  const r = tip.getBoundingClientRect();
  // flip the tooltip below when opening above would push it off the top of the viewport; the pipeline
  // step tiles always sit just under the page title with room below, so theirs always open below so
  // they never cover the header
  tip.classList.toggle("tip-down", r.top < card.offsetHeight + 14 || tip.classList.contains("d3-pstep"));
}
document.addEventListener("pointerover", e => {
  const tip = e.target.closest && e.target.closest(".has-tip"); if (tip) flipTip(tip);
});
document.addEventListener("focusin", e => {
  const tip = e.target.closest && e.target.closest(".has-tip"); if (tip) flipTip(tip);
});
