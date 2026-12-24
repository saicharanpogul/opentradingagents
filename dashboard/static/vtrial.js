/* Old against new (dashboard/version_trial.py): an edited version of a running strategy on paper
   next to the version that runs, from the same candle. One quiet line on the paper card, and a
   compact side by side on the strategy's paper detail, with Keep and Drop behind the page's own
   confirm. Names, settings and lesson text come from files on disk: every one of them is escaped.
   Every top-level name starts with "vt": the render tests inline all modules in one scope. */
import {esc, isNum, fmtPct, DASH} from "./util.js";
import {getJSON, post} from "./app.js";
import {D, deskLoad, deskSay} from "./desk.js";
import {loadState} from "./live.js";
import {askConfirm} from "./trading.js";

export const VT = {by: {}};          // "strategy|SYMBOL" -> {data, err, loading, at, busy}
const VT_REFRESH_MS = 20000;
const VT_ICON = '<svg viewBox="0 0 14 14" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="1.8" y="3" width="4.4" height="8" rx="1"/><rect x="7.8" y="3" width="4.4" height="8" rx="1"/></svg>';
const VT_WORD = {too_early: ["too early", ""], better: ["better", "good"], worse: ["worse", "bad"],
  no_clear_difference: ["no clear difference", ""], same: ["no difference", ""], unreadable: ["cannot score", "bad"]};

const vtKey = (s, y) => `${s}|${String(y || "").toUpperCase()}`;
const vtDay = ts => isNum(ts) ? new Date(ts * 1000).toISOString().slice(0, 10) : DASH;
function vtPaperRow(strategy, symbol){
  const r = (D.deps || []).find(x => x.strategy === strategy && x.symbol === String(symbol || "").toUpperCase());
  return (r && r.paper) || null;
}

/* ── the card line: read from /api/deployments (the trial file only, no candles) ── */
export function vtTrialLine(strategy, symbol){
  const p = vtPaperRow(strategy, symbol), t = p && p.trial;
  if (!t || !t.running) return "";
  const tip = `<span class="htip" role="tooltip"><span class="tip-h">Side by side on paper</span><span class="tip-kv">`
    + `<span class="tip-k">Current</span><span class="tip-v">${esc(t.current)}</span>`
    + `<span class="tip-k">New</span><span class="tip-v">${esc(t.candidate)}</span>`
    + `<span class="tip-k">Since</span><span class="tip-v">${esc(vtDay(t.since))}</span></span>`
    + `<span class="tip-note">${esc(t.changes || "")}</span><span class="tip-next">The new one never places a real order.</span></span>`;
  return `<div class="nc-line nc-accent vt-line has-tip" tabindex="0">${VT_ICON}<span>Old vs new on paper</span>`
    + `<span class="nc-n">${esc(t.current)} vs ${esc(t.candidate)}</span>${tip}</div>`;
}

/* ── the detail panel: fetched from /api/trial, repainted in place ── */
export function vtEnsure(strategy, symbol){
  const k = vtKey(strategy, symbol), st = VT.by[k] || (VT.by[k] = {});
  if (st.loading || st.busy || Date.now() - (st.at || 0) < VT_REFRESH_MS) return;
  st.loading = true; st.at = Date.now();
  getJSON(`/api/trial?strategy=${encodeURIComponent(strategy)}&symbol=${encodeURIComponent(String(symbol || "").toUpperCase())}`)
    .then(j => { st.data = j; st.err = ""; })
    .catch(e => { st.err = e.message || "the server did not answer"; })
    .finally(() => { st.loading = false; vtRepaint(strategy, symbol); });
}
function vtRepaint(strategy, symbol){
  const el = typeof document !== "undefined" && document.getElementById && document.getElementById("vt-panel");
  if (el && el.dataset.vt === vtKey(strategy, symbol)) el.outerHTML = vtTrialPanel(strategy, symbol);
}

function vtNum(v, f){ return isNum(v) ? f(v) : DASH; }
function vtRows(c){
  const a = c.current || {}, b = c.candidate || {}, costs = c.costs || {};
  const wr = v => isNum(v) ? `${Math.round(v * 100)}%` : DASH;
  const better = (x, y, up) => isNum(x) && isNum(y) && x !== y ? ((up ? y > x : y < x) ? "up" : "down") : "";
  const rows = [
    ["Trades", "Closed trades since the trial started.", vtNum(a.trades, String), vtNum(b.trades, String), ""],
    ["Return", `After costs: ${isNum(costs.fee_bps) ? costs.fee_bps : DASH} bps fee + ${isNum(costs.slippage_bps) ? costs.slippage_bps : DASH} bps slippage a side, the same for both.`,
      fmtPct(a.return_pct), fmtPct(b.return_pct), better(a.return_pct, b.return_pct, true)],
    ["Worst drop", "Deepest fall from a high, on the same starting size.", vtNum(a.max_drawdown_pct, v => `${v.toFixed(1)}%`),
      vtNum(b.max_drawdown_pct, v => `${v.toFixed(1)}%`), better(a.max_drawdown_pct, b.max_drawdown_pct, false)],
    ["Win rate", "Closed trades that made money.", wr(a.win_rate), wr(b.win_rate), better(a.win_rate, b.win_rate, true)],
  ];
  return rows.map(([k, tip, x, y, tone]) => `<tr><th scope="row"><span class="has-tip vt-k" tabindex="0">${esc(k)}<span class="htip" role="tooltip"><span class="tip-note">${esc(tip)}</span></span></span></th>`
    + `<td class="num">${esc(x)}</td><td class="num ${tone}">${esc(y)}</td></tr>`).join("");
}
function vtVerdictTag(v){
  const [w, tone] = VT_WORD[(v || {}).state] || ["not scored", ""];
  const kv = [["Differ", `${isNum(v && v.differing) ? v.differing : 0} (${isNum(v && v.need) ? v.need : 20} needed)`],
              ["Gap", isNum(v && v.gap) ? `${Math.abs(v.gap).toFixed(1)}x noise` : DASH],
              ["Bar", `${isNum(v && v.bar) ? v.bar : 3}x noise`]];
  return `<span class="dtag ${tone} has-tip tip-r" tabindex="0">${esc(w)}<span class="htip" role="tooltip"><span class="tip-h">The rule</span>`
    + `<span class="tip-kv">${kv.map(([k, x]) => `<span class="tip-k">${esc(k)}</span><span class="tip-v">${esc(x)}</span>`).join("")}</span>`
    + `<span class="tip-note">Only trades that differ count. Too early under 20; then better or worse once the gap in R is 3 times its noise.</span></span></span>`;
}
/* the verdict in a few plain words; the rule and its numbers are in the tag's hover, and the CLI says it in full */
function vtShort(v){
  v = v || {};
  const r = x => isNum(x) ? `${x > 0 ? "+" : ""}${x.toFixed(1)}R` : DASH;
  const word = {better: "The new version is doing better, by more than luck explains.", worse: "The new version is doing worse, by more than luck explains.",
    no_clear_difference: "This could still be luck."}[v.state];
  return word ? `${word} Trades only one of them made: new ${r(v.candidate_r)}, current ${r(v.current_r)}.` : (v.says || "");
}
function vtTable(c){
  const a = c.current || {}, b = c.candidate || {};
  return `<table class="vt-tab"><thead><tr><th></th><th class="num">Current <span class="vt-id">${esc(a.short || "")}</span></th>`
    + `<th class="num">New <span class="vt-id">${esc(b.short || "")}</span></th></tr></thead><tbody>${vtRows(c)}</tbody></table>`;
}
function vtFoot(c){
  const v = c.verdict || {}, d = isNum(v.differing) ? v.differing : 0;
  return `<div class="vt-foot"><span><b>${esc(String(isNum(c.same_trades) ? c.same_trades : 0))}</b> alike</span>`
    + `<span><b>${esc(String(d))}</b> differ</span><span>since ${esc(vtDay(c.since))}</span>`
    + (c.timeframe ? `<span>${esc(c.timeframe)}</span>` : "") + `</div>`;
}

export function vtTrialPanel(strategy, symbol){
  const k = vtKey(strategy, symbol), st = VT.by[k] || {};
  const p = vtPaperRow(strategy, symbol), edited = !!(p && p.version && p.version.edited && !p.version.follows_files);
  if (!(p && p.trial) && !edited && !st.data) return "";   // no trial on record, no edit: nothing to say
  vtEnsure(strategy, symbol);
  const wrap = (body, tag) => `<section class="dcard vt" id="vt-panel" data-vt="${esc(k)}"><div class="dhead"><h2>Old vs new</h2>`
    + `<span class="dnote">on paper, same candles</span>${tag || ""}</div><div class="dbody">${body}</div></section>`;
  if (st.err && !st.data) return wrap(`<div class="dempty vt-empty">Could not read the trial: ${esc(st.err)}<br><span class="dnote">Nothing has changed.</span></div>`);
  if (!st.data) return wrap(`<div class="dempty vt-empty">Loading…</div>`);
  const all = st.data.trials || [], run = all.find(x => x.status === "running");
  const last = all.filter(x => x.status !== "running").slice(-1)[0];
  if (!run && !last && !edited) return "";      // nothing to say: no trial, no edit
  if (!run && !last){
    return wrap(`<div class="vt-empty"><p class="vl-p">Edited since it started. Run the edit next to it on paper, from the next candle, to see if the change helps by itself. The edit never places a real order.</p>`
      + `<button class="dbtn" data-vtstart="${esc(k)}"${st.busy ? " disabled" : ""}>Start side by side</button></div>`);
  }
  if (!run){
    const v = last.verdict || {}, lz = last.lesson || {};
    return wrap(`<p class="vl-p">Last trial <b>${esc(last.status || "")}</b> on ${esc(vtDay(last.ended_at))}. ${esc(vtShort(v))}</p>`
      + vtTable(last) + vtFoot(last)
      + (lz.text ? `<div class="vt-lesson"><span class="vt-lt">${esc(lz.text)}</span><button class="dbtn vt-small" data-vtlesson="${esc(k)}"${st.lessonDone ? " disabled" : ""}>${st.lessonDone ? "Added" : "Add as lesson"}</button></div>` : "")
      + (edited ? `<button class="dbtn vt-small vt-again" data-vtstart="${esc(k)}"${st.busy ? " disabled" : ""}>Start a new one</button>` : ""), vtVerdictTag(v));
  }
  const v = run.verdict || {};
  const notes = (run.notes || []).map(n => `<p class="vl-p vt-note">${esc(n)}</p>`).join("");
  const body = (run.problem ? `<p class="vl-p down">${esc(run.problem)}</p>` : vtTable(run) + vtFoot(run))
    + `<p class="vl-p vt-says">${esc(vtShort(v))}</p>${notes}`
    + `<div class="vt-acts"><button class="dbtn" data-vtend="keep|${esc(k)}"${st.busy ? " disabled" : ""}>Keep new version</button>`
    + `<button class="dbtn" data-vtend="drop|${esc(k)}"${st.busy ? " disabled" : ""}>Drop</button></div>`;
  return wrap(body, vtVerdictTag(v));
}

/* ── actions ── */
function vtAfter(strategy, symbol, says){
  const st = VT.by[vtKey(strategy, symbol)] || {};
  st.at = 0; st.busy = false;
  deskSay(says || "Done.");
  return deskLoad().then(loadState).then(() => vtEnsure(strategy, symbol));
}
async function vtStart(strategy, symbol){
  const st = VT.by[vtKey(strategy, symbol)] || (VT.by[vtKey(strategy, symbol)] = {});
  st.busy = true; vtRepaint(strategy, symbol);
  try { vtAfter(strategy, symbol, (await post("/api/trial/start", {strategy, symbol})).says); }
  catch (e){ st.busy = false; vtRepaint(strategy, symbol); deskSay(e.message, true); }
}
function vtEnd(outcome, strategy, symbol){
  const st = VT.by[vtKey(strategy, symbol)] || {}, run = ((st.data || {}).trials || []).find(x => x.status === "running") || {};
  const v = vtShort(run.verdict);
  const keep = outcome === "keep";
  askConfirm({title: keep ? `Keep the new version of ${strategy}?` : `Drop the new version of ${strategy}?`,
    ok: keep ? "Keep and switch paper" : "Drop it", cancel: "Not now",
    body: `<div class="vl-view"><p class="vl-p"><b>The trial says:</b> ${esc(v)}</p><p class="vl-p">${keep
      ? "Paper switches to the new version and its paper record starts again from now. Live trading does not change; it moves only with its own checks."
      : "Nothing that runs changes."} The record of the trial stays.</p></div>`,
    onOk: async () => {
      st.busy = true; vtRepaint(strategy, symbol);
      try { vtAfter(strategy, symbol, (await post("/api/trial/end", {strategy, symbol, outcome})).says); }
      catch (e){ st.busy = false; vtRepaint(strategy, symbol); deskSay(e.message, true); }
    }});
}
async function vtLesson(strategy, symbol){
  const st = VT.by[vtKey(strategy, symbol)] || {}, last = ((st.data || {}).trials || []).filter(x => x.status !== "running").slice(-1)[0];
  const lz = (last && last.lesson) || {};
  if (!lz.text) return;
  try { await post("/api/lessons", {action: "add", text: lz.text, about: lz.about, strategy}); st.lessonDone = true; deskSay("Added to your lessons."); vtRepaint(strategy, symbol); }
  catch (e){ deskSay(e.message, true); }
}
function vtSplit(v){ const i = v.indexOf("|"); return [v.slice(0, i), v.slice(i + 1)]; }
if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("click", e => {
  const el = e.target.closest && e.target.closest("[data-vtstart],[data-vtend],[data-vtlesson]");
  if (!el || el.disabled) return;
  e.preventDefault(); e.stopPropagation();
  if (el.dataset.vtend){ const [outcome, k] = vtSplit(el.dataset.vtend); const [s, y] = vtSplit(k); vtEnd(outcome, s, y); return; }
  const [s, y] = vtSplit(el.dataset.vtstart || el.dataset.vtlesson);
  if (el.dataset.vtstart) vtStart(s, y); else vtLesson(s, y);
}, true);
