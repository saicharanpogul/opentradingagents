/** One row, opened: a backtest result or a paper track with the room a row does not have.
 *
 *  The rule the Desk is built on holds here too - the plain word is the label and the
 *  jargon is a quiet sub-label with a hover. A detail page adds nothing a row implies; it
 *  shows the things a row cannot fit: the equity curve, the months the rules never saw,
 *  every trade, and for paper the comparison against the backtest it came from, which is
 *  the entire reason paper runs at all.
 */
import {DASH, esc, fmtPct, isNum, pct1} from "./util.js";
import {getJSON} from "./app.js";
import {D, PRACTICE_USD, RULE_ROWS, costed, stratHref} from "./desk.js";
import {S, ago, fmtDay, fmtDT, fmtP, fmtUsd, fmtUsdS} from "./state.js";
import {liveDetail, runningBannerFor, themedSelect} from "./desk-v3.js";
import {nearbyCard} from "./nearby.js";
import {versionLine} from "./version.js";
import {vtTrialPanel} from "./vtrial.js";

/* What is open, and what the server said about it. Kept beside D rather than in it so a
   Desk reload does not drop the page the user is reading. */
export const DET = {kind: null, strategy: "", symbol: "", n: null,
                    data: null, err: null, busy: false, filter: "all", allTrades: false};

export function openDetail(kind, strategy, key){
  const same = DET.kind === kind && DET.strategy === strategy
            && String((kind === "paper" || kind === "live") ? DET.symbol : DET.n) === String(key);
  DET.kind = kind; DET.strategy = strategy; DET.filter = "all"; DET.allTrades = false;
  if (kind === "paper" || kind === "live"){ DET.symbol = String(key || "").toUpperCase(); DET.n = null; }
  else { DET.n = key == null ? null : +key; DET.symbol = ""; }
  if (!same){ DET.data = null; DET.err = null; }
}
export function closeDetail(){ DET.kind = null; DET.data = null; DET.err = null; }

/** Fetched per page rather than kept in the Desk's payloads: a run carries every trade it
 *  took, and the Desk polls its lists every minute. */
export async function detailLoad(repaint){
  if (DET.busy) return;
  // the live detail reads the live state the Desk already holds; nothing to fetch
  if (DET.kind === "live"){ DET.data = {live: true}; DET.err = null; if (repaint) repaint(); return; }
  DET.busy = true; DET.err = null;
  try {
    if (DET.kind === "paper"){
      // fetch the saved backtests for this strategy here too, so the "is it behaving like the
      // backtest?" comparison always has the runs to compare against, not only when the Desk
      // happened to have loaded D.runs already.
      const [detail, runsResp] = await Promise.all([
        getJSON(`/api/paper/detail?strategy=${encodeURIComponent(DET.strategy)}&symbol=${encodeURIComponent(DET.symbol)}`),
        getJSON(`/api/runs?strategy=${encodeURIComponent(DET.strategy)}`).catch(() => ({runs: []})),
      ]);
      detail._runs = (runsResp.runs || []).filter(r => r.strategy === DET.strategy);
      DET.data = detail;
    } else {
      // fetch the WHOLE run list, not just the selected run: the picker and the page content must
      // come from the same list, or the picker can say "11 of 11" while the page shows a 12th run
      const got = await getJSON(`/api/runs?strategy=${encodeURIComponent(DET.strategy)}`);
      const runs = (got.runs || []).filter(r => r.strategy === DET.strategy).slice().sort((a, b) => (a.n || 0) - (b.n || 0));
      const sel = DET.n ? runs.find(r => r.n === DET.n) : runs[runs.length - 1];
      DET.data = sel;
      if (!DET.data) throw new Error(`no run #${DET.n || ""} on record for ${DET.strategy}`);
      DET.data._runs = runs;             // same list drives the run picker and the content
      if (!DET.n) DET.n = DET.data.n;
    }
  } catch (e){ DET.err = e.message; }
  DET.busy = false;
  if (repaint) repaint();
}

/* ── shared parts ─────────────────────────────────────────────────────────── */

/** The charts are drawn at a width rather than stretched to one: axis text squashed to fit
 *  a narrow card is the first thing that stops being readable. Taken from the window
 *  instead of the element because the page is a string when this runs. */
export function chartW(wide){
  const page = Math.min(typeof innerWidth === "number" ? innerWidth : 1280, 1280) - 60;
  return Math.max(300, Math.round(wide ? page - 32 : page * 0.6 - 32));
}
const chartH = w => w < 600 ? 160 : 190;

const BACK = `<svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>`;
const TICK = `<svg viewBox="0 0 24 24"><path d="M5 12l5 5L19 7"/></svg>`;
const CROSS = `<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>`;

function crumb(step, label){
  return `<button class="crumb" data-detback="${step}">${BACK}${esc(label)}</button>`;
}

/** The equity curve, with the money axis in dollars and the time axis in dates, because a
 *  curve without a date is a shape rather than a result. `band` shades a stretch of it: the
 *  months a backtest never saw, or the days paper ran before the price history on hand. */
export function eqChart(pts, opt = {}){
  pts = (pts || []).filter(p => Array.isArray(p) && isNum(p[0]) && isNum(p[1]));
  if (pts.length < 2) return "";
  const W = opt.w || chartW(true), h = opt.h || chartH(W), pad = {l: 54, r: 14, t: 10, b: 20};
  const v = pts.map(p => p[1]);
  let mn = Math.min(...v, PRACTICE_USD), mx = Math.max(...v, PRACTICE_USD);
  const room = (mx - mn) * 0.08 || 1; mn -= room; mx += room;
  const t0 = isNum(opt.from) ? Math.min(opt.from, pts[0][0]) : pts[0][0];
  const t1 = pts[pts.length - 1][0];
  const X = ts => pad.l + (t1 === t0 ? 1 : (ts - t0) / (t1 - t0)) * (W - pad.l - pad.r);
  const Y = y => pad.t + (1 - (y - mn) / (mx - mn)) * (h - pad.t - pad.b);
  const ticks = [mn + room, (mn + mx) / 2, mx - room];
  const span = t1 - t0, DAY = 864e5;
  const every = span > 180 * DAY ? 60 * DAY : span > 60 * DAY ? 30 * DAY
              : span > 10 * DAY ? 4 * DAY : Math.max(DAY, span / 5);
  const marks = []; for (let t = t0; t <= t1; t += every) marks.push(t);
  const last = pts[pts.length - 1];
  const band = opt.band ? `<rect x="${X(opt.band[0]).toFixed(1)}" y="${pad.t}"
      width="${Math.max(0, X(opt.band[1]) - X(opt.band[0])).toFixed(1)}" height="${h - pad.t - pad.b}"
      fill="${opt.bandFill || "var(--accent-bg)"}"/>
    <line x1="${X(opt.band[0]).toFixed(1)}" x2="${X(opt.band[0]).toFixed(1)}" y1="${pad.t}"
      y2="${h - pad.b}" stroke="var(--line-2)"/>
    ${opt.bandSay ? `<text x="${(X(opt.band[0]) + 8).toFixed(1)}" y="${pad.t + 13}"
      style="fill:var(--ink-2);font-size:10.5px">${esc(opt.bandSay)}</text>` : ""}` : "";
  // pixel coords + (ts,value) per point, so a hover crosshair can snap to the nearest point and
  // read out its date, equity and change from the start (handled by the chart listeners in desk.js)
  const cxPts = pts.map(p => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)},${p[0]},${p[1]}`).join(";");
  return `<div class="chartwrap">
    <svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px;width:100%;display:block" tabindex="0"
      role="img" aria-label="Equity over time" data-w="${W}" data-h="${h}" data-start="${pts[0][1]}" data-top="${pad.t}" data-bot="${(h - pad.b).toFixed(1)}" data-pts="${cxPts}">
    ${band}
    ${ticks.map(t => `<line x1="${pad.l}" x2="${W - pad.r}" y1="${Y(t).toFixed(1)}" y2="${Y(t).toFixed(1)}" stroke="var(--line)"/>
      <text x="${pad.l - 6}" y="${(Y(t) + 3).toFixed(1)}" text-anchor="end">$${(t / 1000).toFixed(t < 100000 ? 2 : 1)}k</text>`).join("")}
    <line x1="${pad.l}" x2="${W - pad.r}" y1="${Y(PRACTICE_USD).toFixed(1)}" y2="${Y(PRACTICE_USD).toFixed(1)}"
      stroke="var(--ink-3)" stroke-dasharray="4 3"/>
    ${marks.map(m => `<text x="${X(m).toFixed(1)}" y="${h - 4}" text-anchor="middle">${esc(fmtDay(m))}</text>`).join("")}
    <path d="${pts.map((p, i) => (i ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1)).join(" ")}"
      fill="none" stroke="var(--claude)" stroke-width="1.8" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
    <circle cx="${X(last[0]).toFixed(1)}" cy="${Y(last[1]).toFixed(1)}" r="3" fill="var(--claude)"
      stroke="var(--surface)" stroke-width="1.5"/>
    <text x="${(X(last[0]) - 6).toFixed(1)}" y="${(Y(last[1]) - 7).toFixed(1)}" text-anchor="end"
      style="fill:var(--ink);font-weight:600;font-size:11px">${esc(fmtUsd(last[1], 0))}</text>
    <g class="cx" style="display:none"><line class="cx-v" y1="${pad.t}" y2="${(h - pad.b).toFixed(1)}"/><circle class="cx-d" r="3.5"/></g>
    </svg>
    <div class="cx-tip" hidden></div>
  </div>`;
}

/** Wins and losses in dollar buckets. The shape is the point: many small losses and a
 *  longer tail of wins is a different strategy from one big win carrying 60 small losses,
 *  and the five numbers above cannot tell them apart. */
export function histChart(trades, opt = {}){
  const pnl = (trades || []).map(t => t.pnl).filter(isNum);
  if (pnl.length < 2) return "";
  const W = opt.w || chartW(false), h = 120, pad = {l: 8, r: 8, t: 14, b: 20};
  const lo0 = Math.min(...pnl), hi0 = Math.max(...pnl);
  const step = niceStep((hi0 - lo0) / 14);
  const lo = Math.floor(lo0 / step) * step, hi = Math.ceil(hi0 / step) * step + (hi0 === lo0 ? step : 0);
  const bins = [];
  for (let b = lo; b < hi - 1e-9; b += step)
    bins.push({b, n: pnl.filter(v => v >= b - 1e-9 && v < b + step - 1e-9).length});
  const mxn = Math.max(...bins.map(x => x.n)) || 1, bw = (W - pad.l - pad.r) / bins.length;
  const Y = n => pad.t + (1 - n / mxn) * (h - pad.t - pad.b);
  const at = v => pad.l + (v - lo) / (hi - lo || 1) * (W - pad.l - pad.r);
  return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px;width:100%;display:block">
    ${bins.map((x, i) => x.n ? `<rect x="${(pad.l + i * bw + 1.5).toFixed(1)}" y="${Y(x.n).toFixed(1)}"
        width="${Math.max(1, bw - 3).toFixed(1)}" height="${(h - pad.b - Y(x.n)).toFixed(1)}" rx="2"
        fill="${x.b < 0 ? "var(--down)" : "var(--up)"}" opacity=".85"/>
      <text x="${(pad.l + i * bw + bw / 2).toFixed(1)}" y="${(Y(x.n) - 4).toFixed(1)}" text-anchor="middle">${x.n}</text>` : "").join("")}
    <line x1="${at(0).toFixed(1)}" x2="${at(0).toFixed(1)}" y1="${pad.t - 6}" y2="${h - pad.b}"
      stroke="var(--ink-3)" stroke-dasharray="3 3"/>
    <line x1="${pad.l}" x2="${W - pad.r}" y1="${h - pad.b}" y2="${h - pad.b}" stroke="var(--line)"/>
    ${[lo, 0, hi].map(v => `<text x="${at(v).toFixed(1)}" y="${h - 5}" text-anchor="middle">${esc(fmtUsdS(v, 0))}</text>`).join("")}
  </svg>`;
}
function niceStep(x){
  const p = Math.pow(10, Math.floor(Math.log10(Math.max(1, x))));
  return [1, 2, 5, 10].map(m => m * p).find(v => v >= x) || p * 10;
}

const REASON = {stop: "stop hit", target: "target hit", signal: "rules said exit",
                time_limit: "time limit", trailing_stop: "trailing stop", end: "still open at the last candle"};
const REASON_SAY = `"Stop hit" means the trade lost what it was allowed to lose and was closed.
 "Target hit" means it reached the price it was aiming for. "Rules said exit" means the strategy
 itself decided to get out. "Time limit" means it was held as long as its exits allow without
 reaching either, and was closed at that candle's close. "Trailing stop" means the stop had been
 moved up behind a winning trade and price came back to it. The last line can say a trade was still open on the final candle,
 closed at that price so nothing is left hanging.`;

function held(t){
  const h = Math.round((t.exit_ts - t.entry_ts) / 36e5);
  return h >= 48 ? `${Math.round(h / 24)} days` : `${h} h`;
}
/** Every trade, newest first. The filter is the row's own facts, so nothing is computed
 *  that the row does not already show. */
export function tradeTable(trades, tabs){
  const all = (trades || []).slice().reverse();
  const f = DET.filter;
  const rows = all.filter(t => f === "all" ? true : f === "win" ? t.pnl > 0 : f === "loss" ? t.pnl <= 0
    : isNum(tabs && tabs.oosFrom) && t.entry_ts >= tabs.oosFrom);
  const pill = (k, label, n) => `<button data-detfilter="${k}" aria-pressed="${f === k}">${label}<span class="n">${n}</span></button>`;
  const head = `<div class="lseg sm">${pill("all", "All", all.length)}
    ${pill("win", "Won", all.filter(t => t.pnl > 0).length)}
    ${pill("loss", "Lost", all.filter(t => t.pnl <= 0).length)}
    ${isNum(tabs && tabs.oosFrom) ? pill("oos", "Unseen part", all.filter(t => t.entry_ts >= tabs.oosFrom).length) : ""}</div>`;
  return `<div class="dhead"><h2>${esc(tabs && tabs.title || "Every trade")}</h2>${head}</div>
    ${tabs && tabs.note ? `<div class="dbody" style="padding-top:0"><p class="dnote">${esc(tabs.note)}</p></div>` : ""}
    <div class="tw"><table><thead><tr><th>Opened</th><th>Side</th><th class="num">In → out</th>
      <th class="hidesm">Held</th><th>Ended on</th><th class="num">Made</th>
      <th class="num hidesm"><span class="jar" data-tip="R: profit measured in units of what the trade risked. +2R means it made twice what it could have lost at the stop.">R</span></th></tr></thead>
    <tbody>${rows.map(t => `<tr>
      <td>${esc(fmtDT(t.entry_ts))}</td>
      <td><span class="side-${t.side === "short" ? "short" : "long"}">${esc(String(t.side).toUpperCase())}</span></td>
      <td class="num">${isNum(t.entry) ? esc(fmtP(t.entry)) : DASH} → ${isNum(t.exit) ? esc(fmtP(t.exit)) : DASH}</td>
      <td class="hidesm mut">${esc(held(t))}</td>
      <td class="reason">${esc(REASON[t.exit_reason] || t.exit_reason || "")}</td>
      <td class="num ${t.pnl > 0 ? "up" : "down"}" style="font-weight:600">${esc(fmtUsdS(t.pnl, 0))}</td>
      <td class="num opt mut">${isNum(t.r) ? esc((t.r > 0 ? "+" : "−") + Math.abs(t.r).toFixed(1) + "R") : DASH}</td>
    </tr>`).join("")}</tbody></table></div>
    ${rows.length ? "" : `<div class="dempty">No trade matches that filter.</div>`}
    <div class="dbody" style="border-top:1px solid var(--line)"><p class="dnote">${REASON_SAY}</p></div>`;
}

/* ── the backtest page ────────────────────────────────────────────────────── */

const RULE_OF = {sharpe_min: "sharpe", max_drawdown_pct: "max_drawdown_pct",
                 trades_min: "trades", profit_factor_min: "profit_factor"};
const RULE_VAL = {sharpe_min: v => isNum(v) ? v.toFixed(2) : DASH,
                  max_drawdown_pct: v => pct1(v),
                  trades_min: v => isNum(v) ? String(v) : DASH,
                  profit_factor_min: v => isNum(v) ? v.toFixed(2) + "x" : "no losses"};

/** The four rules as rows: what you asked for, what it got, and - when it missed - the same
 *  sentence Claude says in the chat, because a user told two different reasons for one
 *  number learns nothing. The thresholds come from the run, not from today's rules: a rule
 *  moved last week did not judge a run made last month. */
export function rulesVerdict(r){
  const m = r.metrics || {}, rules = r.rules || (D.runs && D.runs.rules) || {};
  const missed = r.missed || [], says = r.says || [];
  const rows = RULE_ROWS.map(([k, label, pre, tip, , unit]) => {
    const i = missed.indexOf(k), bad = i >= 0;
    return `<div class="vrow ${bad ? "miss" : "ok"}">
      <div class="mark">${bad ? CROSS : TICK}</div>
      <div class="l">${esc(label)} - ${esc(pre)} ${esc(String(rules[k]))}${esc(unit)}
        <small><span class="jar" data-tip="${esc(tip)}">${esc(tip.split(" - ")[0])}</span></small></div>
      <div class="have">${RULE_VAL[k]((m)[RULE_OF[k]])}<small>${esc(pre === "no more than" ? "limit" : "needed")} ${esc(String(rules[k]))}${esc(unit)}</small></div>
      ${bad ? `<div class="why">${esc(says[i] || "")}</div>` : ""}</div>`;
  }).join("");
  const n = missed.length;
  return `<div class="dcard"><div class="dhead"><h2>Did it pass your rules?</h2>
      ${n ? `<span class="dtag bad">missed ${n} of ${RULE_ROWS.length}</span>`
          : `<span class="dtag good">passed all ${RULE_ROWS.length}</span>`}</div>
    ${rows}
    <div class="dbody" style="border-top:1px solid var(--line)"><p class="dnote">These are your
      rules, not ours - change them on step 2 and this run is judged again. The sentences are
      the same ones your agent says in the chat.</p></div></div>`;
}

const OOS_ROWS = [["return_pct", "Would have made", "return"], ["trades", "Trades", ""],
                  ["win_rate", "Trades that won", "win rate"],
                  ["profit_factor", "Wins outweigh losses by", "profit factor"],
                  ["avg_r", "Made per dollar risked", "average R"]];

/** The months the rules were never shown. Rules written and tuned on the whole history will
 *  always look good on it; the only honest question is what they did afterwards. */
export function oosCard(r){
  const o = r.out_of_sample || {}, m = r.metrics || {};
  const from = o.from_ts;
  if (!isNum(from) || !o.trades) return `<div class="dcard">
    <div class="dhead"><h2>On the months it never saw</h2><span class="dnote">out of sample</span></div>
    <div class="dempty">${isNum(from) ? `The unseen part starts ${esc(fmtDay(from, true))}, and no trade opened in it.<br>
      <span class="dnote">Nothing to compare: the rules never fired in those months, which is
      itself worth knowing.</span>` : `This run did not keep an unseen part.<br>
      <span class="dnote">Re-run the strategy and the last quarter of the history is held back.</span>`}</div></div>`;
  const cell = (src, k) => {
    const v = src[k];
    if (!isNum(v)) return DASH;
    return k === "return_pct" ? fmtUsdS(PRACTICE_USD * v / 100, 0) : k === "trades" ? String(v)
         : k === "win_rate" ? Math.round(v * 100) + "%" : k === "avg_r" ? fmtUsd(v, 2)
         : v.toFixed(2) + "x";
  };
  return `<div class="dcard"><div class="dhead"><h2>On the months it never saw</h2>
      <span class="dnote">out of sample</span></div>
    <div class="dbody"><div class="cmpkv">
      <span></span><span class="n dnote">whole test</span><span class="n dnote">unseen part</span>
      ${OOS_ROWS.map(([k, label, sub]) => {
        // Win rate carries its Wilson range as a hover on each column, so neither the whole
        // test nor the thinner unseen tail is read as more certain than its trade count allows.
        const mTip = k === "win_rate" ? m.win_rate_says : "", oTip = k === "win_rate" ? o.win_rate_says : "";
        return `<span class="lab">${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ""}</span>
        <span class="n ${k === "return_pct" && isNum(m[k]) ? (m[k] >= 0 ? "up" : "down") : ""}${mTip ? " jar" : ""}"${mTip ? ` data-tip="${esc(mTip)}"` : ""}>${cell(m, k)}</span>
        <span class="n ${k === "return_pct" && isNum(o[k]) ? (o[k] >= 0 ? "up" : "down") : ""}${oTip ? " jar" : ""}"${oTip ? ` data-tip="${esc(oTip)}"` : ""}>${cell(o, k)}</span>`;
      }).join("")}
      <span class="lab">Steadiness<small>Sharpe ratio</small></span>
      <span class="n">${isNum(m.sharpe) ? m.sharpe.toFixed(2) : DASH}</span>
      <span class="n faint jar" data-tip="Not measured on the unseen part alone. Steadiness and worst drop are read off the whole equity curve, which is drawn above.">${DASH}</span>
    </div>
    <p class="dnote" style="margin-top:12px">From ${esc(fmtDay(from, true))}. If the unseen part
      is much weaker than the whole, the rules learned the past rather than a pattern.</p></div></div>`;
}

/* ── is the edge real? three report-only checks, built from the run's own numbers ──
   None of these changes the verdict above; they put the result in context. The plain
   word leads, the jargon is a quiet sub-label, same as every other card. */

/** Break-even: the win rate the strategy needs just to cover its costs, against the win
 *  rate it got. A wide margin is headroom; a negative one means the wins are too small to
 *  pay for the losses and the costs. */
function breakEvenCard(be){
  if (!be || !isNum(be.win_rate_needed)) return "";
  const need = be.win_rate_needed, got = be.win_rate_actual, margin = be.margin;
  const ahead = isNum(margin) && margin >= 0;
  const pctw = v => isNum(v) ? Math.round(v * 100) + "%" : DASH;
  return `<div class="dcard"><div class="dhead"><h2>Win rate it needs to break even</h2>
      <span class="dnote">after fees and slippage</span></div>
    <div class="dbody"><div class="cmpkv">
      <span></span><span class="n dnote">needed</span><span class="n dnote">it got</span>
      <span class="lab">Win rate<small>share of trades that won</small></span>
      <span class="n">${pctw(need)}</span>
      <span class="n ${ahead ? "best" : "down"}">${pctw(got)}</span>
    </div>
    <p class="dnote" style="margin-top:12px">${ahead
      ? `It won <b class="up">${isNum(margin) ? (margin * 100).toFixed(1) : DASH} points</b> more
         often than it had to - that gap is its margin over just covering costs.`
      : `It won <b class="down">${isNum(margin) ? Math.abs(margin * 100).toFixed(1) : DASH} points</b>
         less often than it needed to, so the wins did not pay for the losses and the costs.`}
      The break-even win rate is <code>(L + c) / (W + L)</code> on per-trade returns: average
      loss ${pct1(be.avg_loss * 100)}, average win ${pct1(be.avg_win * 100)}, round-trip cost
      ${pct1(be.round_trip_cost * 100)}.</p></div></div>`;
}

/** Buy-and-hold: what one buy over the same window, paying the same costs once, would have
 *  done. Two comparisons: the raw return gap, and the gap once both sides take the same
 *  drawdown, because buy-and-hold is fully invested while the strategy risks a fraction. */
function baselineCard(bh, m){
  if (!bh || !isNum(bh.return_pct)) return "";
  const usd = v => isNum(v) ? fmtUsdS(PRACTICE_USD * v / 100, 0) : DASH;
  const edge = (e) => isNum(e)
    ? `<span class="n ${e >= 0 ? "best" : "down"}">${usd(e)}</span>`   // fmtUsdS already signs
    : `<span class="n">${DASH}</span>`;
  const ratio = v => isNum(v) ? v.toFixed(2) : DASH;
  const oos = bh.out_of_sample || {};
  const hasOos = isNum(oos.return_pct);
  // which side earned more per unit of worst drop, in plain words
  const sr = bh.return_per_drawdown, br = bh.baseline_return_per_drawdown;
  let verdict;
  if (isNum(sr) && isNum(br))
    verdict = sr > br ? `Per unit of worst drop the <b class="up">strategy</b> earned more (${ratio(sr)} against ${ratio(br)}), so it is the better deal for the risk it took.`
      : sr < br ? `Per unit of worst drop <b class="down">buying and holding</b> earned more (${ratio(br)} against ${ratio(sr)}), so the strategy did not pay for the risk it took.`
      : `Per unit of worst drop the two were even (${ratio(sr)} each).`;
  else verdict = "One side had no drawdown to divide by, so there is no per-risk comparison.";
  const scaled = isNum(bh.baseline_scaled_return_pct)
    ? ` Matched to the strategy's ${isNum(m.max_drawdown_pct) ? pct1(m.max_drawdown_pct) : DASH} worst drop,
        buy and hold returns about ${usd(bh.baseline_scaled_return_pct)}, an edge of
        ${isNum(bh.risk_adjusted_edge_pct) ? usd(bh.risk_adjusted_edge_pct) : DASH}.` : "";
  return `<div class="dcard"><div class="dhead"><h2>Against just buying and holding</h2>
      <span class="dnote">same market, same window, same costs</span></div>
    <div class="dbody"><div class="cmpkv">
      <span></span><span class="n dnote">strategy</span><span class="n dnote">buy and hold</span>
      <span class="lab">Would have made<small>return</small></span>
      <span class="n ${isNum(m.return_pct) && m.return_pct >= 0 ? "up" : "down"}">${usd(m.return_pct)}</span>
      <span class="n ${bh.return_pct >= 0 ? "up" : "down"}">${usd(bh.return_pct)}</span>
      <span class="lab">Worst drop<small>max drawdown</small></span>
      <span class="n">${isNum(m.max_drawdown_pct) ? pct1(m.max_drawdown_pct) : DASH}</span>
      <span class="n">${pct1(bh.max_drawdown_pct)}</span>
      <span class="lab">Made per unit of drop<small>return / worst drop</small></span>
      <span class="n ${isNum(sr) && isNum(br) && sr >= br ? "best" : ""}">${ratio(sr)}</span>
      <span class="n ${isNum(sr) && isNum(br) && br > sr ? "best" : ""}">${ratio(br)}</span>
    </div>
    <div class="cmpkv" style="margin-top:10px;grid-template-columns:1fr auto">
      <span class="lab">Raw edge over the baseline<small>return gap, whole test</small></span>${edge(bh.edge_pct)}
      ${hasOos ? `<span class="lab">Raw edge on the unseen part<small>return gap, out of sample</small></span>${edge(oos.edge_pct)}` : ""}
    </div>
    <p class="dnote" style="margin-top:12px">One buy at the window's first price and one sell at its
      last, charged the same fee and slippage. The raw gap is not like for like: buy and hold is
      fully invested while the strategy risks a fraction of equity per trade, so a bigger raw
      return usually comes with a far bigger drop. ${verdict}${scaled}</p></div></div>`;
}

/** Bad luck: the strategy's own trades re-drawn in a different order 2000 times, from a
 *  fixed seed. The one-in-twenty worst outcome is what a bad run of the same edge looks
 *  like - the headline result is one draw among many. */
function badLuckCard(bl){
  if (!bl || !isNum(bl.median_return_pct)) return "";
  const usd = v => isNum(v) ? fmtUsdS(PRACTICE_USD * v / 100, 0) : DASH;
  return `<div class="dcard"><div class="dhead"><h2>If the trades came in a different order</h2>
      <span class="dnote">${bl.runs} reshuffles, fixed seed</span></div>
    <div class="dbody"><div class="cmpkv">
      <span></span><span class="n dnote">typical</span><span class="n dnote">1 in 20 worst</span>
      <span class="lab">Return<small>end of the run</small></span>
      <span class="n ${bl.median_return_pct >= 0 ? "up" : "down"}">${usd(bl.median_return_pct)}</span>
      <span class="n ${bl.worst_return_pct >= 0 ? "up" : "down"}">${usd(bl.worst_return_pct)}</span>
      <span class="lab">Worst drop<small>max drawdown</small></span>
      <span class="n">${pct1(bl.median_max_drawdown_pct)}</span>
      <span class="n">${pct1(bl.worst_max_drawdown_pct)}</span>
    </div>
    <p class="dnote" style="margin-top:12px"><b class="${bl.share_losing > 0.5 ? "down" : ""}">${Math.round(bl.share_losing * 100)}%</b>
      of the reshuffles ended below the ${esc(fmtUsd(PRACTICE_USD, 0))} it started with. The same
      trades in a different order spread this wide, so read the headline result as one draw, not
      the only one.</p></div></div>`;
}

function edgeReal(r){
  const be = breakEvenCard(r.break_even), bh = baselineCard(r.buy_and_hold, r.metrics || {}),
        bl = badLuckCard(r.bad_luck), nb = nearbyCard(r.nearby);
  if (!be && !bh && !bl && !nb) return "";
  return `<div class="dcard" style="background:none;border:none;padding:0;box-shadow:none">
      <div class="dhead" style="padding-left:2px"><h2>Is the edge real?</h2>
        <span class="dnote">report only - none of this changes the verdict</span></div></div>
    ${bh}${be}${bl}${nb}`;
}

/** Multiple testing made visible, as a row of number tiles like the headline metrics: how many
 *  versions were tried (and which one this is), how many tries on this market, and the chance the
 *  edge is real at the strict count the deflated Sharpe uses (with the lenient count in the sub).
 *  Every definition is in a short hover. On a pass after many tries one amber line is added.
 *  Report-only: it never changes the verdict. */
function variantsCard(r){
  const v = r.variants || {}, d = r.deflated || {};
  const tried = v.on_market_tried || 0;
  const twoCounts = isNum(d.deflated_sharpe) && isNum(d.deflated_sharpe_lenient)
    && isNum(d.trials_strict) && isNum(d.trials_lenient);
  const hasVersion = isNum(v.this_version) && isNum(v.versions_tried);
  // nothing worth a card on a first lone try with no luck figures to show
  if (tried <= 1 && !v.warn && !twoCounts && !(hasVersion && v.versions_tried > 1)) return "";
  const head = `<div class="dhead"><h2>How many tries</h2>
      ${v.warn ? `<span class="dtag warn">best of ${tried}</span>`
               : hasVersion ? "" : `<span class="dnote">${tried} variants on this market</span>`}</div>`;
  const tile = (label, big, sub, tip) =>
    `<div class="btv-tile"><div class="btv-tl${tip ? " jar" : ""}"${tip ? ` data-tip="${esc(tip)}"` : ""}>${esc(label)}</div>`
    + `<div class="btv-tb">${esc(big)}</div><div class="btv-ts">${esc(sub)}</div></div>`;
  const pct = x => Math.round(x * 100) + "%";
  const cells = [];
  if (hasVersion)
    cells.push(tile("Versions tried", String(v.versions_tried), `this is number ${v.this_version}`,
      "A version is the strategy code plus the settings that decide what it does. An edited signal.py is a new version even under the same version number; a re-run with other costs or more bars is not."));
  if (tried >= 1)
    cells.push(tile("Tries on this market", String(tried), `${v.on_market_passed || 0} passed`,
      "A try is one version on one market. Re-running an unchanged one is not a new try; the same version on another market is a new try."));
  if (twoCounts)
    cells.push(tile("Chance it is real", pct(d.deflated_sharpe), `${pct(d.deflated_sharpe_lenient)} if only strategies count`,
      `Strict: every version on every market is a try (${d.trials_strict} here), the count the deflated Sharpe uses. Lenient: only the ${d.trials_lenient} distinct strategies are tries.`));
  const tiles = cells.length ? `<div class="htiles">${cells.join("")}</div>` : "";
  const warnLine = v.warn ? `<p class="cxsay warn" style="margin:12px 0 0">${esc(v.warning || "")}.</p>` : "";
  return `<div class="dcard">${head}<div class="dbody">${tiles}${warnLine}</div></div>`;
}

/** Walk-forward: the same fixed rule run on several later blocks, each after an embargo gap.
 *  Report only, never a verdict. A rule tuned on the whole past can look good once; the
 *  question this answers is whether it kept working block after block, not just on average. */
export function walkForwardCard(r){
  const wf = r.walk_forward;
  if (!wf) return "";
  const res = wf.results || [];
  const head = `<div class="dhead"><h2>Does it hold up block by block</h2>
      <span class="dnote">walk-forward · report only</span></div>`;
  if (!res.length) return `<div class="dcard">${head}
    <div class="dempty">${esc(wf.note || "Not enough history to split into walk-forward blocks.")}<br>
      <span class="dnote">The settings are fixed, so this runs the one rule on later blocks
        without re-tuning. It needs more candles to carve out that many blocks around the gap.</span></div></div>`;
  const rows = res.map(b => `<tr>
    <td>#${b.index}</td>
    <td>${esc(fmtDay(b.from_ts, true))} to ${esc(fmtDay(b.to_ts, true))}</td>
    <td class="num ${isNum(b.return_pct) ? (b.return_pct >= 0 ? "up" : "down") : ""}" style="font-weight:600">${isNum(b.return_pct) ? esc(fmtUsdS(PRACTICE_USD * b.return_pct / 100, 0)) : DASH}</td>
    <td class="num">${isNum(b.max_drawdown_pct) ? esc(pct1(b.max_drawdown_pct)) : DASH}</td>
    <td class="num">${isNum(b.trades) ? b.trades : DASH}</td>
    <td class="num">${isNum(b.profit_factor) ? b.profit_factor.toFixed(2) + "x" : DASH}</td></tr>`).join("");
  return `<div class="dcard">${head}
    <div class="dbody">
      <p class="dnote" style="margin-top:0">${esc(String(wf.positive_blocks))} of ${res.length}
        blocks made money, best-to-worst spread ${esc(pct1(wf.return_spread_pct))}. Each block
        sits behind a ${esc(String(wf.gap_bars))}-candle embargo, about the length of a typical
        trade, so no position is counted across the seam.</p></div>
    <div class="tw"><table><thead><tr><th>Block</th><th>Period</th><th class="num">Return</th>
      <th class="num">Worst drop</th><th class="num">Trades</th>
      <th class="num"><span class="jar" data-tip="Profit factor: dollars won for every dollar lost in the block. Blank when the block had no losing trade.">Profit factor</span></th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    <div class="dbody" style="border-top:1px solid var(--line)"><p class="dnote">The settings are
      fixed, so this is not a re-tune per block. It asks whether the one rule kept working on
      later months it was not shaped on, not whether a re-tuned rule would have.</p></div></div>`;
}

function changedCard(r, runs){
  const ch = r.changed_from_previous || [];
  const prev = runs.filter(x => x.n < r.n).slice(-1)[0];
  return `<div class="dcard"><div class="dhead"><h2>What your agent changed</h2>
      <span class="dnote">${prev ? `since try #${prev.n}` : "first try"}</span></div>
    ${ch.length ? `<div class="dbody"><div class="chg">${ch.map(c => `<div><b>→</b><span>${esc(c)}</span></div>`).join("")}</div>
      ${prev && prev.metrics ? `<p class="dnote" style="margin-top:10px">Try #${prev.n} made
        ${esc(fmtUsdS(isNum(prev.metrics.net_pnl) ? prev.metrics.net_pnl
                      : PRACTICE_USD * prev.metrics.return_pct / 100, 0))}
        with a ${esc(pct1(prev.metrics.max_drawdown_pct))} worst drop, over
        ${esc(String(prev.metrics.trades))} trades.</p>` : ""}</div>`
      : `<div class="dempty">${prev ? "Nothing was written down for this try." : "This is the first try, so there is nothing to compare it with."}<br>
        <span class="dnote">When your agent re-runs it, what it changed is written down here.</span></div>`}</div>`;
}

/* Whose costs a run was charged, from what the backend recorded with it (dashboard/costs.py).
   A run from before that was written down gets no label rather than a guess. */
function costsFrom(c){
  const from = Object.values((c && c.from) || {});
  if (!from.length) return {label: "", tip: "This run was made before the venue behind its costs was written down."};
  const own = from.every(f => /^(--|execution\.)/.test(f));
  return {label: c.assumed ? "typical costs, assumed" : own ? "set by you" : `${c.venue} costs`,
          tip: c.says || "", assumed: !!c.assumed};
}
function testedCard(r){
  const c = r.costs || {}, fee = +c.fee_bps || 0, slip = +c.slippage_bps || 0;
  const o = r.out_of_sample || {};
  const kv = [
    ["Market", esc((r.symbols || []).filter(Boolean).join(", ") || DASH)],
    ["Candles", `${esc(r.timeframe || "")}${isNum(r.bars) ? `${r.timeframe ? " · " : ""}${r.bars.toLocaleString("en-US")} of them` : ""}` || DASH],
    ["Dates", isNum(r.from_ts) && isNum(r.to_ts)
      ? `${esc(fmtDay(r.from_ts, true))} to ${esc(fmtDay(r.to_ts, true))}`
      : `<span class="jar" data-tip="This run was made before the window was written down. The candle count beside it still stands.">not recorded</span>`],
    ["Unseen from", isNum(o.from_ts) ? esc(fmtDay(o.from_ts, true)) : DASH],
    ["Costs charged", fee || slip
      ? `<span class="jar" data-tip="${esc(costsFrom(c).tip)}">${(fee / 100).toFixed(2)}% fee + ${(slip / 100).toFixed(2)}% slippage per side <span class="dnote">(${fee} + ${slip} bps${costsFrom(c).label ? ` · ${esc(costsFrom(c).label)}` : ""})</span></span>`
      : `<span class="jar" data-tip="A result with no costs is the best case, not the likely one. Ask your agent to re-run it with fees.">no fees or slippage</span>`],
    ["Starting money", `${esc(fmtUsd(PRACTICE_USD, 0))}, the practice account`],
    ["Entries skipped", isNum(r.skipped_entries)
      ? `${r.skipped_entries}${r.skipped_entries ? ` <span class="dnote">- the stop would have sat on the wrong side of the price</span>` : ""}` : DASH],
    ["Price source", esc(r.data_source || DASH)],
    ["Strategy version", esc(r.version || DASH)],
    ["Settings", Object.keys(r.params || {}).length
      ? `<code>${esc(Object.entries(r.params).map(([k, v]) => `${k} ${v}`).join(" · "))}</code>` : DASH],
  ];
  return `<div class="dcard"><div class="dhead"><h2>Tested on</h2></div>
    <div class="dbody"><dl class="kv">${kv.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl></div></div>`;
}

function spread(trades){
  const wins = trades.filter(t => t.pnl > 0).map(t => t.pnl).sort((a, b) => a - b);
  const losses = trades.filter(t => t.pnl <= 0).map(t => t.pnl).sort((a, b) => a - b);
  const mid = a => a.length ? a[Math.floor(a.length / 2)] : null;
  return [["biggest win", wins[wins.length - 1], "up"], ["biggest loss", losses[0], "down"],
          ["typical win", mid(wins), "up"], ["typical loss", mid(losses), "down"]];
}

const toneOf = v => !isNum(v) ? "flat" : v > 0 ? "up" : v < 0 ? "down" : "flat";
const _TF_MS = {m: 60e3, h: 36e5, d: 864e5, w: 7 * 864e5};
const tfMs = tf => { const mt = String(tf || "").match(/^(\d+)\s*([mhdw])/i); return mt ? +mt[1] * (_TF_MS[mt[2].toLowerCase()] || 36e5) : null; };
const barsHeld = (t, tf) => { const ms = tfMs(tf); return (ms && isNum(t.entry_ts) && isNum(t.exit_ts)) ? Math.max(1, Math.round((t.exit_ts - t.entry_ts) / ms)) : null; };
/* Returns per quarter, derived from the saved equity curve (real, not a new source). Each
   quarter's return runs from the previous quarter's close so the series is continuous. */
function quartersFromCurve(curve){
  if (!curve || curve.length < 2) return [];
  const by = new Map();
  for (const [ts, v] of curve){ if (!isNum(ts) || !isNum(v)) continue;
    const d = new Date(ts), key = `${d.getFullYear()} Q${Math.floor(d.getMonth() / 3) + 1}`;
    const e = by.get(key) || {key, first: v, last: v}; e.last = v; by.set(key, e); }
  const arr = [...by.values()]; let prev = null;
  return arr.map(q => { const start = prev != null ? prev : q.first, ret = start ? (q.last - start) / start * 100 : 0; prev = q.last; return {key: q.key, ret}; });
}
const CLOSE_LABEL = {stop: "Hit stop", target: "Hit target", opposite: "Opposite channel", end: "Still open at end", signal: "Exit signal", time: "Time exit"};
export function btDetail(r, runs){
  const m = r.metrics || {}, oos = r.out_of_sample || {}, rules = r.rules || {}, params = r.params || {}, costs = r.costs || {};
  const pass = r.verdict === "pass", curve = r.equity_curve || [], trades = r.trades || [];
  const tries = runs.length, stage = (D.stages || []).find(s => s.strategy === r.strategy) || {};
  const onPaper = stage.stage === "paper" || stage.stage === "live";
  const sym = (r.symbols || [])[0] || "", tf = r.timeframe || "", W = chartW(true);
  const oosFrom = oos.from_ts, says = (r.says || [])[0] || (pass ? "Cleared every rule you set." : "Did not clear your rules.");
  const startEq = curve.length ? curve[0][1] : PRACTICE_USD, endEq = curve.length ? curve[curve.length - 1][1] : null;
  const win = isNum(m.win_rate) ? m.win_rate * 100 : null;
  const avgR = ts => { const sel = trades.filter(t => ts == null || t.entry_ts >= ts); return sel.length ? sel.reduce((a, t) => a + (t.r || 0), 0) / sel.length : null; };
  // the six headline tiles, each with the rule it is measured against
  const want = ok => ok == null ? "" : ok ? " · ✓" : " · ✗";
  const tile = (label, big, bigTone, sub) => `<div class="btv-tile"><div class="btv-tl">${esc(label)}</div><div class="btv-tb ${bigTone || ""}">${big}</div><div class="btv-ts">${sub}</div></div>`;
  const ddOk = isNum(m.max_drawdown_pct) && isNum(rules.max_drawdown_pct) ? m.max_drawdown_pct <= rules.max_drawdown_pct : null;
  const shOk = isNum(m.sharpe) && isNum(rules.sharpe_min) ? m.sharpe >= rules.sharpe_min : null;
  const pfOk = m.profit_factor == null ? true : (isNum(m.profit_factor) && isNum(rules.profit_factor_min) ? m.profit_factor >= rules.profit_factor_min : null);
  const trOk = isNum(m.trades) && isNum(rules.trades_min) ? m.trades >= rules.trades_min : null;
  const tiles = `<div class="btv-tiles">
    ${tile("Return (full)", isNum(m.return_pct) ? fmtPct(m.return_pct, 1) : "n/a", toneOf(m.return_pct), costs.fee_bps || costs.slippage_bps ? "net of costs" : "no costs charged")}
    ${tile("Max drawdown", isNum(m.max_drawdown_pct) ? `${m.max_drawdown_pct.toFixed(1)}%` : "n/a", "", isNum(rules.max_drawdown_pct) ? `limit ${rules.max_drawdown_pct}%${want(ddOk)}` : "")}
    ${tile("Steadiness (Sharpe)", isNum(m.sharpe) ? m.sharpe.toFixed(2) : "n/a", shOk === false ? "down" : "", isNum(rules.sharpe_min) ? `want ≥ ${rules.sharpe_min}${want(shOk)}` : "")}
    ${tile("Profit factor", m.profit_factor == null ? "no losses" : isNum(m.profit_factor) ? m.profit_factor.toFixed(2) : "n/a", pfOk === false ? "down" : "", isNum(rules.profit_factor_min) ? `want ≥ ${rules.profit_factor_min}${want(pfOk)}` : "")}
    ${tile("Trades", isNum(m.trades) ? String(m.trades) : "n/a", trOk === false ? "down" : "", isNum(rules.trades_min) ? `want ≥ ${rules.trades_min}${want(trOk)}` : "")}
    ${tile("Win rate", win != null ? `${win.toFixed(1)}%` : "n/a", "", "share of trades that won")}
  </div>`;
  // chips: honesty first
  const windowSay = curve.length ? `${fmtDay(curve[0][0], true)} → ${fmtDay(curve[curve.length - 1][0], true)}` : (isNum(r.from_ts) && isNum(r.to_ts) ? `${fmtDay(r.from_ts * (r.from_ts < 1e12 ? 1000 : 1), true)} → ${fmtDay(r.to_ts * (r.to_ts < 1e12 ? 1000 : 1), true)}` : "");
  const chips = [
    !(costs.fee_bps || costs.slippage_bps) ? `<span class="btv-chip">costs off</span>`
      : costsFrom(costs).assumed ? `<span class="btv-chip warn">Costs assumed</span>` : `<span class="btv-chip ok">✓ Costs on</span>`,
    (isNum(costs.fee_bps) || isNum(costs.slippage_bps)) ? `<span class="btv-chip jar" data-tip="${esc(costsFrom(costs).tip)}">fee ${costs.fee_bps} bps · slippage ${costs.slippage_bps} bps${costsFrom(costs).label && !costsFrom(costs).assumed ? ` · ${esc(costsFrom(costs).label)}` : ""}</span>` : "",
    `<span class="btv-chip">${esc([srcLabel(r.data_source), tf].filter(Boolean).join(" "))} candles</span>`,
    windowSay ? `<span class="btv-chip">${esc(windowSay)}</span>` : "",
    isNum(r.bars) ? `<span class="btv-chip">${r.bars.toLocaleString("en-US")} bars</span>` : "",
    isNum(r.skipped_entries) ? `<span class="btv-chip">${r.skipped_entries} entries skipped</span>` : "",
  ].filter(Boolean).join("");
  // tuned vs untuned split
  const splitRow = (label, a, b, goodWhenHigher) => `<div class="btv-srow"><span>${esc(label)}</span><b class="${goodWhenHigher && isNum(a) && isNum(b) && b >= a ? "up" : ""}">${a}</b><b class="${goodWhenHigher && isNum(b) ? (isNum(a) && b >= a ? "up" : "") : ""}">${b}</b></div>`;
  const uRet = oos.return_pct, uWin = isNum(oos.win_rate) ? oos.win_rate * 100 : null, uPf = oos.profit_factor, uAvgR = avgR(oosFrom), tAvgR = avgR(null);
  const split = `<div class="dcard btv-split"><div class="dhead"><h2>Tuned vs untuned: did it hold up out of sample?</h2>
      <span class="dnote">the last part of history was never used to pick parameters</span></div>
    <div class="dbody"><div class="btv-splitgrid">
      <div class="btv-scol"><div class="btv-sh"><i class="dot" style="background:var(--accent)"></i>Full history (tuned, ${isNum(m.trades) ? m.trades : "?"} trades)</div>
        <div class="btv-srow"><span>Return</span><b class="${toneOf(m.return_pct)}">${isNum(m.return_pct) ? fmtPct(m.return_pct, 1) : "n/a"}</b></div>
        <div class="btv-srow"><span>Win rate</span><b>${win != null ? win.toFixed(1) + "%" : "n/a"}</b></div>
        <div class="btv-srow"><span>Profit factor</span><b>${m.profit_factor == null ? "no losses" : isNum(m.profit_factor) ? m.profit_factor.toFixed(2) : "n/a"}</b></div>
        <div class="btv-srow"><span>Avg R per trade</span><b>${isNum(tAvgR) ? tAvgR.toFixed(2) : "n/a"}</b></div></div>
      <div class="btv-scol"><div class="btv-sh"><i class="dot" style="background:var(--warn)"></i>Untuned${isNum(oos.trades) ? ` (${oos.trades} trades)` : ""}</div>
        <div class="btv-srow"><span>Return</span><b class="${toneOf(uRet)}">${isNum(uRet) ? fmtPct(uRet, 1) : "n/a"}</b></div>
        <div class="btv-srow"><span>Win rate</span><b>${uWin != null ? uWin.toFixed(1) + "%" : "n/a"}</b></div>
        <div class="btv-srow"><span>Profit factor</span><b>${uPf == null ? "no losses" : isNum(uPf) ? uPf.toFixed(2) : "n/a"}</b></div>
        <div class="btv-srow"><span>Avg R per trade</span><b>${isNum(uAvgR) ? uAvgR.toFixed(2) : "n/a"}</b></div></div>
    </div>
    <p class="dnote" style="margin-top:4px">${isNum(uAvgR) && isNum(tAvgR) ? (uAvgR >= tAvgR
      ? "The edge held out of sample, the main thing that matters. A low Sharpe here is lumpy returns, not overfitting."
      : "The edge weakened on the unseen part, a sign the rules may have learned the tuned window rather than a pattern.")
      : "Not enough untuned trades to compare yet."}</p></div></div>`;
  // how trades closed
  const closeCounts = {};
  trades.forEach(t => { const k = t.exit_reason || "other"; closeCounts[k] = (closeCounts[k] || 0) + 1; });
  const closeMax = Math.max(1, ...Object.values(closeCounts));
  const closedBy = Object.entries(closeCounts).sort((a, b) => b[1] - a[1]).map(([k, n]) =>
    `<div class="btv-crow"><span class="btv-clab">${esc(CLOSE_LABEL[k] || k)}</span><div class="barbg"><i class="${k === "stop" ? "down" : k === "end" ? "mut" : "up"}" style="width:${(n / closeMax * 100).toFixed(0)}%"></i></div><span class="btv-cn">${n}</span></div>`).join("");
  // markets compared: the latest saved run per market (dedupe, keep the highest try number)
  const byMk = new Map();
  runs.forEach(x => { const s = (x.symbols || [])[0]; if (!s || !isNum((x.metrics || {}).return_pct)) return;
    const prev = byMk.get(s); if (!prev || (x.n || 0) > (prev.n || 0)) byMk.set(s, {sym: s, ret: x.metrics.return_pct, sh: x.metrics.sharpe, n: x.n}); });
  const mk = [...byMk.values()].sort((a, b) => (b.sh ?? -99) - (a.sh ?? -99));
  const shMax = Math.max(1, ...mk.map(x => Math.abs(x.sh || 0)));
  const markets = mk.length ? `<table class="btv-mk"><thead><tr><th>Market</th><th class="num">Return</th><th class="btv-mksh">Sharpe</th></tr></thead><tbody>${mk.slice(0, 8).map(x =>
    `<tr${x.n === r.n ? ` class="on"` : ""}><td class="btv-mkm">${esc(shortSymSafe(x.sym))}</td><td class="num ${toneOf(x.ret)}">${fmtPct(x.ret, 1)}</td>
      <td class="btv-mksh"><div class="barbg sm"><i class="${(x.sh || 0) >= (rules.sharpe_min || 1) ? "up" : (x.sh || 0) < 0 ? "down" : "warn"}" style="width:${(Math.abs(x.sh || 0) / shMax * 100).toFixed(0)}%"></i></div><span class="btv-mkshv">${isNum(x.sh) ? x.sh.toFixed(2) : "n/a"}</span></td></tr>`).join("")}</tbody></table>`
    : `<div class="dempty" style="padding:4px 0">Only this market has a saved run.</div>`;
  // parameters + pass/fail rules
  const pkeys = Object.keys(params);
  const paramGrid = pkeys.length ? `<div class="btv-pg">${pkeys.map(k => `<div class="btv-pcell"><span class="k">${esc(k)}</span><span class="v num">${esc(String(params[k]))}</span></div>`).join("")}</div>` : `<div class="dempty" style="padding:4px 0">No tunable parameters.</div>`;
  const ruleRow = (label, val, ok) => `<div class="btv-pcell"><span class="k">${esc(label)}</span><span class="v num ${ok === false ? "down" : ok ? "up" : ""}">${val}${want(ok)}</span></div>`;
  const ruleGrid = `<div class="btv-pg">
    ${ruleRow("sharpe_min", isNum(rules.sharpe_min) ? rules.sharpe_min : "n/a", shOk)}
    ${ruleRow("max_drawdown", isNum(rules.max_drawdown_pct) ? rules.max_drawdown_pct + "%" : "n/a", ddOk)}
    ${ruleRow("trades_min", isNum(rules.trades_min) ? rules.trades_min : "n/a", trOk)}
    ${ruleRow("pf_min", isNum(rules.profit_factor_min) ? rules.profit_factor_min : "n/a", pfOk)}</div>`;
  // return by month (derived from the curve)
  const qs = quartersFromCurve(curve);
  const months = qs.length ? `<div class="btv-months">${qs.map(q => `<div class="btv-mo"><div class="k">${esc(q.key)}</div><div class="v ${q.ret >= 0 ? "up" : "down"} num">${fmtPct(q.ret, 1)}</div></div>`).join("")}
    <div class="btv-mo"><div class="k">avg / quarter</div><div class="v num">${fmtPct(qs.reduce((a, q) => a + q.ret, 0) / qs.length, 1)}</div></div></div>` : "";
  // trade list
  const tl = `${btTradeTable(trades, tf, 14)}${trades.length
    ? `<p class="dnote" style="margin:8px 4px 0">Showing ${Math.min(14, trades.length)} of ${trades.length}, most recent first. R is profit in units of the amount the trade risked.</p>` : ""}`;

  return `${crumb(0, "Desk")}
  ${runningBannerFor(r.strategy)}
  <div class="btv-head">
    <div class="btv-who"><h1><a class="stratlink" href="${stratHref(r.strategy)}" title="Open the ${esc(r.strategy)} strategy page">${esc(r.strategy)}<span class="mxgo" aria-hidden="true">→</span></a>${sym ? ` <span class="btv-sym">${esc(shortSymSafe(sym))}${tf ? " · " + esc(tf) : ""}</span>` : ""}
      ${tries > 1 ? `<span class="btv-trypick">${themedSelect("det.try", String(r.n),
        runs.slice().sort((a, b) => b.n - a.n).map(x => [String(x.n), `try #${x.n} of ${tries} · ${x.verdict === "pass" ? "passed" : "failed"}`]),
        "Which backtest run")}</span>` : ""}</h1>
      ${stage.description ? `<p class="btv-desc">${esc(stage.description)}</p>` : ""}</div>
    <div class="btv-verdict ${pass ? "ok" : "bad"}"><span class="btv-vic">${pass ? "✓" : "✕"}</span><div><div class="btv-vt">${pass ? "Worth running" : "Not worth running yet"}</div><div class="btv-vs">${esc(says)}</div></div></div>
  </div>
  <div class="btv-chips">${chips}</div>
  ${tiles}
  ${variantsCard(r)}
  <div class="dcard"><div class="dhead"><h2>Equity curve &amp; drawdown</h2>
      <span class="dnote">${isNum(endEq) ? `${esc(fmtUsd(startEq, 0))} start → ${esc(fmtUsd(endEq, 0))}` : ""}${isNum(oosFrom) ? " · shaded = untuned" : ""}, costs included</span></div>
    ${curve.length > 1 ? `<div class="dbody"><div class="legend"><span><i class="ln"></i>equity</span><span><i class="ds"></i>${esc(fmtUsd(startEq, 0))} start</span>${isNum(oosFrom) ? `<span><i class="bd"></i>untuned (last part), never used to pick parameters</span>` : ""}</div>
      ${eqChart(curve, {w: W, band: isNum(oosFrom) ? [oosFrom, curve[curve.length - 1][0]] : null, bandSay: W < 600 ? "untuned" : `untuned from ${fmtDay(oosFrom, true)}`})}</div>`
      : `<div class="dempty">This try was run before curves were kept. The numbers above still stand.</div>`}</div>
  ${split}
  ${edgeReal(r)}
  ${walkForwardCard(r)}
  <div class="btv-g3">
    <div class="dcard"><div class="dhead"><h2>How trades closed</h2></div><div class="dbody">${trades.length ? closedBy : '<div class="dempty" style="padding:4px 0">No trades on record.</div>'}</div></div>
    <div class="dcard"><div class="dhead"><h2>Markets compared</h2><span class="dnote">same params</span></div><div class="dbody">${markets}</div></div>
    <div class="dcard"><div class="dhead"><h2>Parameters</h2></div><div class="dbody">${paramGrid}<div class="btv-ph">Pass / fail rules</div>${ruleGrid}</div></div>
  </div>
  ${months ? `<div class="dcard"><div class="dhead"><h2>Return by quarter</h2><span class="dnote">net of costs · green = up</span></div><div class="dbody">${months}</div></div>` : ""}
  <div class="dcard"><div class="dhead"><h2>Trade list</h2></div><div class="dbody" style="overflow-x:auto">${tl}</div></div>`;
}
const shortSymSafe = s => String(s || "").replace(/(USDT|USDC|USD|PERP)$/i, "") || String(s || "");
/* A short, safe name for a price source, so a file path or a feed URL (which carry a disk
   layout or a private endpoint) never reach the page. The server labels the paper track; this
   is the backtest page's guard for runs saved with a raw source string. */
const srcLabel = s => {
  s = String(s || ""); if (!s) return "";
  const l = s.toLowerCase();
  if (l.startsWith("http")){ const m = s.match(/^https?:\/\/(?:[^/@]*@)?([^/:?#]+)/i); return m ? m[1] : "a data feed"; }
  if (l.startsWith("csv:") || l.startsWith("file:") || /[\\/]/.test(s)) return (l.includes("csv") || l.endsWith(".csv")) ? "csv file" : "a local file";
  return s;
};

/* ── the paper page ───────────────────────────────────────────────────────── */

function liveRow(t){
  const rows = (S.data && S.data.active) || [];
  return rows.find(x => x.strategy === t.strategy && x.symbol === t.symbol) || null;
}

/** The candles paper is still waiting for. The banner already carries the "too early" line, so
 *  this keeps only the progress bar and one short note around it. */
const TF_MS = {m: 60e3, h: 36e5, d: 864e5, w: 6048e5};
export function warmUp(t){
  const need = t.bars_need || 50, have = t.bars || 0;
  const m = /^(\d+)([mhdw])$/.exec(t.timeframe || "");
  const ms = m ? +m[1] * TF_MS[m[2]] * Math.max(0, need - have) : 0;
  const when = !ms ? "" : ms < 36e5 ? `about ${Math.round(ms / 6e4)} more minutes`
    : ms < 864e5 ? `about ${Math.round(ms / 36e5)} more hours` : `about ${Math.round(ms / 864e5)} more days`;
  return `<div style="padding:22px 20px 20px;text-align:center">
    <div class="gates big" style="max-width:360px;margin:0 auto"><div class="gate">
      <span>${have} / ${need} candles${when ? `<small>${esc(when)}</small>` : ""}</span>
      <i><b style="width:${Math.min(100, have / need * 100).toFixed(1)}%"></b></i></div></div>
    <p class="dnote" style="margin:14px auto 0;max-width:52ch">Paper keeps every number back until
      ${need} candles have passed; a return from ${have} would be a claim, not a result.</p></div>`;
}

/** One honest line about the win rate gap: is paper inside the range the backtest implies for
 *  this many trades, or worse than it beyond luck, and how many more trades would settle it.
 *  All of the maths is server side (dashboard/stats.py); this only renders the verdict. */
export function vsBacktestVerdict(v){
  if (!v) return "";
  const obs = Math.round(v.observed * 100), lo = Math.floor(v.lo * 100), hi = Math.ceil(v.hi * 100);
  const band = `${lo} to ${hi}%`, more = v.more_trades_needed;
  const moreSay = isNum(more) && more > 0
    ? ` About ${more} more trade${more === 1 ? "" : "s"} would tell a ${Math.round(v.gap * 100)} point gap apart.` : "";
  if (v.verdict === "worse") return `<p class="dnote vsbt bad" style="margin-top:12px">Win rate ${obs}% is
    below the ${band} the backtest implies for ${v.n} trades, so worse than the backtest beyond what
    ${v.n} trades could do by luck.${moreSay}</p>`;
  if (v.verdict === "better") return `<p class="dnote vsbt" style="margin-top:12px">Win rate ${obs}% is
    above the ${band} the backtest implies for ${v.n} trades.${moreSay}</p>`;
  return `<p class="dnote vsbt" style="margin-top:12px">Win rate ${obs}% is inside the ${band} the backtest
    implies for ${v.n} trades, so too close to call it worse yet.${moreSay}</p>`;
}

/** The health verdict: is paper tracking the backtest, drifting from it, or behind it. The
 *  rules here are the page's one judgement and must not drift from what the chat says. */
function driftVerdict(t, run){
  const p = t.metrics, b = run && run.metrics;
  const ret = p && isNum(p.return_pct) ? p.return_pct : null;
  const pw = p && isNum(p.win_rate) ? p.win_rate * 100 : null, ew = b && isNum(b.win_rate) ? b.win_rate * 100 : null;
  if (ret != null && ret < 0) return {cls: "bad", text: `Behind the backtest, down ${pct1(ret)} on paper after costs.`};
  if (pw != null && ew != null && (ew - pw) >= 15)
    return {cls: "warn", text: `Drifting, ${Math.round(pw)}% of paper trades won against ${Math.round(ew)}% in the backtest. The live market is thinner than the tuned data.`};
  if (b) return {cls: "good", text: "Tracking the backtest so far, same kind of win rate and return."};
  return {cls: "", text: ""};
}

/** The one plain reason a track is not ready, from the gates it still misses. Falls back to
 *  the server's own sentence; this is only for when that is not present. */
function notReadyReason(t, r){
  const parts = [];
  if (isNum(r.days_need) && (r.days || 0) < r.days_need){
    const d = r.days_need - (r.days || 0); parts.push(`${d} more day${d === 1 ? "" : "s"}`);
  }
  if (isNum(r.trades_need) && (t.trades || 0) < r.trades_need){
    const n = r.trades_need - (t.trades || 0); parts.push(`${n} more trade${n === 1 ? "" : "s"}`);
  }
  return parts.length ? `Needs ${parts.join(" and ")}.` : "Not ready for real money yet.";
}

/** The single answer to "how is it doing?", folding the health verdict and the readiness
 *  gates into one banner: a title, a one-line reason that never repeats the title, and a glyph
 *  of its own for each state. Display only: driftVerdict and readiness.says are unchanged. */
function paperAnswer(t, run){
  const r = t.readiness || {}, live = t.also_live_on || [], p = t.metrics;
  if (!p) return {cls: "", vic: "…", title: "Too early to say",
    says: isNum(t.bars) ? `${t.bars} of ${t.bars_need || 50} candles so far.` : "Not enough candles have passed yet."};
  const dv = driftVerdict(t, run);
  const ret = isNum(p.return_pct) ? p.return_pct : null;
  const pw = isNum(p.win_rate) ? Math.round(p.win_rate * 100) : null;
  const ew = run && run.metrics && isNum(run.metrics.win_rate) ? Math.round(run.metrics.win_rate * 100) : null;
  const behindSay = ret != null ? `Down ${pct1(Math.abs(ret))} on paper after costs.` : "Behind the backtest after costs.";
  const driftSay = (pw != null && ew != null) ? `${pw}% of paper trades won against ${ew}% in the backtest.`
    : "The live market looks thinner than the tuned data.";
  if (live.length){
    const off = dv.cls === "bad" ? behindSay : dv.cls === "warn" ? driftSay : "";
    return {cls: dv.cls === "bad" || dv.cls === "warn" ? dv.cls : "ok",
      vic: dv.cls === "bad" ? "✕" : dv.cls === "warn" ? "!" : "✓",
      title: `Live on ${esc(live.join(", "))}`,
      says: `Paper keeps running here as the control.${off ? " " + off : ""}`};
  }
  if (dv.cls === "bad") return {cls: "bad", vic: "✕", title: "Behind the backtest", says: behindSay};
  if (dv.cls === "warn") return {cls: "warn", vic: "!", title: "Drifting from the backtest", says: driftSay};
  if (r.ready) return {cls: "ok", vic: "✓", title: "Ready for real money",
    says: run ? "Tracking the backtest so far." : "The checks are all met."};
  return {cls: "", vic: "•", title: "Not ready yet", says: esc(notReadyReason(t, r))};
}

/** What it holds right now; the open position lives in the live state the Desk holds. */
function holdingCell(t){
  const r = liveRow(t), o = (r && r.open_trade) || t.position || null;
  const side = o ? String(o.side).toUpperCase() : "";
  return `<div class="nowline"><i class="${o ? (o.side === "short" ? "short" : "on") : ""}"></i>Holding right now</div>
    <div class="nowbig ${o ? (o.side === "short" ? "down" : "up") : ""}">${o
      ? `${esc(side)}<small>from ${isNum(o.entry) ? esc(fmtP(o.entry)) : DASH}</small>`
      : `<span class="flat faint">${r ? "Nothing" : "Not reporting"}</span>`}</div>
    <div class="nowsub">${o
      ? `Opened ${esc(ago(o.entry_ts))}${isNum(o.unrealized_pct)
          ? ` · <b class="${o.unrealized_pct >= 0 ? "up" : "down"}">${esc(fmtPct(o.unrealized_pct, 2))}</b> so far, not counted yet.` : ", not counted yet."}`
      : r ? `${esc(r.state || "Watching")}, last price ${isNum(r.price) ? esc(fmtP(r.price)) : DASH}.`
          : `Nothing is reporting on this one right now.`}</div>`;
}

/** The last round trip that actually closed. */
function lastClosedCell(t){
  const lt = t.last_trade;
  return `<div class="nowline"><i></i>Last closed trade</div>
    <div class="nowbig ${lt ? (lt.pnl >= 0 ? "up" : "down") : ""}">${lt
      ? `${esc(fmtUsdS(lt.pnl, 0))}<small>${esc(fmtPct(lt.pnl_pct, 1))} · ${isNum(lt.r) ? esc((lt.r > 0 ? "+" : "−") + Math.abs(lt.r).toFixed(1) + "R") : DASH}</small>`
      : `<span class="flat faint">None yet</span>`}</div>
    <div class="nowsub">${lt
      ? `A ${esc(lt.side)}, closed ${esc(ago(lt.exit_ts))} on <b>${esc(REASON[lt.exit_reason] || lt.exit_reason)}</b>.`
      : `Nothing has closed since this went on paper.`}</div>`;
}

/** Ready-to-trade, as a pass / soft / fail checklist. No Go live button and no repeated reason:
 *  the one button and the one reason live in the header banner. */
function checkRows(t){
  const r = t.readiness || {};
  if (!isNum(r.days_need)) return `<p class="dnote" style="margin:0">${esc(r.says || "Readiness is not scored for this track yet.")}</p>`;
  const ret = isNum((t.metrics || {}).return_pct) ? t.metrics.return_pct : null, need = r.profit_need || 0;
  const row = (state, label, detail) => `<div class="ck-row ${state}"><span class="ck-ic">${state === "pass" ? "✓" : state === "soft" ? "∼" : "✕"}</span>
    <span class="ck-l">${esc(label)}<small>${esc(detail)}</small></span></div>`;
  const grade = (have, need2) => (have || 0) >= need2 ? "pass" : (have || 0) >= need2 * 0.7 ? "soft" : "fail";
  const pGrade = ret == null ? "fail" : ret >= need ? "pass" : ret >= need - 1 ? "soft" : "fail";
  return `<div class="ck">
      ${row(grade(r.days, r.days_need), "Run long enough", `${r.days || 0} of ${r.days_need} day${r.days_need === 1 ? "" : "s"}`)}
      ${row(isNum(t.trades) ? grade(t.trades, r.trades_need) : "fail", "Enough trades", `${isNum(t.trades) ? t.trades : "n/a"} of ${r.trades_need} trades`)}
      ${row(pGrade, "Making money on paper", ret == null ? "not scored yet" : `${fmtPct(ret, 1)} on paper, need ${need}% or better`)}
    </div>`;
}

/** The backtest trade table, in the one style both detail pages share. With `expand`, the
 *  caller shows the first `limit` rows and a "Show all" button flips DET.allTrades, which
 *  survives the Desk's live re-renders the way the other toggles do. */
function btTradeTable(trades, tf, limit, expand){
  trades = trades || [];
  if (!trades.length) return `<div class="dempty">The trade list was not kept. Run it again and every trade is kept.</div>`;
  limit = limit || 14;
  const rev = trades.slice().reverse();
  const rows = expand && DET.allTrades ? rev : rev.slice(0, limit);
  return `<table class="btv-trades"><thead><tr><th>#</th><th>Opened</th><th>Side</th><th class="num">Entry</th><th class="num">Exit</th><th>Closed by</th><th class="num">R</th><th class="num">P/L</th><th class="num">Bars held</th></tr></thead>
    <tbody>${rows.map((t, i) => { const bh = barsHeld(t, tf);
      return `<tr><td class="mut">${trades.length - i}</td><td class="mut"${isNum(t.entry_ts) ? ` title="${esc(fmtDT(t.entry_ts))}"` : ""}>${isNum(t.entry_ts) ? fmtDay(t.entry_ts, true) : ""}</td>
        <td><span class="tag ${t.side === "short" ? "short" : "long"}">${esc(t.side || "")}</span></td>
        <td class="num">${isNum(t.entry) ? fmtP(t.entry) : "n/a"}</td><td class="num">${isNum(t.exit) ? fmtP(t.exit) : "n/a"}</td>
        <td class="mut">${esc(CLOSE_LABEL[t.exit_reason] || REASON[t.exit_reason] || t.exit_reason || "")}</td>
        <td class="num ${toneOf(t.r)}">${isNum(t.r) ? (t.r >= 0 ? "+" : "") + t.r.toFixed(1) : "n/a"}</td>
        <td class="num ${toneOf(t.pnl)}">${isNum(t.pnl) ? fmtUsdS(t.pnl, 0) : "n/a"}</td><td class="num mut">${bh != null ? bh : "n/a"}</td></tr>`;
    }).join("")}</tbody></table>`;
}

/** Paper against the backtest, the only reason paper runs at all, in the backtest page's
 *  two-column style. Only the measures that do not depend on how long it ran: the dollar
 *  return has not had the same time to compound, so it is kept to the tiles. */
function paperSplit(t, run, cmp){
  const p = t.metrics, b = run && run.metrics;
  const head = `<div class="dhead"><h2>Paper vs backtest</h2>
      <span class="dnote jar" data-tip="These measures do not depend on how long each ran, so they are a fair comparison. Paper behind the backtest on them is the first sign the edge was fitted to the past.">same rules, same engine, today's prices</span></div>`;
  if (!p || !b) return `<div class="dcard btv-split">${head}
    <div class="dempty">${!b ? "No backtest on record to compare with." : "Nothing to compare yet."}<br>
      <span class="dnote">${!b ? "Ask your agent to backtest this strategy and the two sit side by side here."
        : `Once ${t.bars_need || 50} candles have passed, paper's numbers appear next to the backtest's, line for line.`}</span></div></div>`;
  const pw = isNum(p.win_rate) ? p.win_rate * 100 : null, bw = isNum(b.win_rate) ? b.win_rate * 100 : null;
  const tpw = isNum(t.days) && t.days > 0 && isNum(t.trades) ? t.trades / (t.days / 7) : null;
  const bWeeks = isNum(run.from_ts) && isNum(run.to_ts) && run.to_ts > run.from_ts
    ? (run.to_ts - run.from_ts) / (7 * 864e5) : null;
  const btpw = isNum(bWeeks) && bWeeks > 0 && isNum(b.trades) ? b.trades / bWeeks : null;
  const rMul = v => isNum(v) ? `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}R` : "n/a";
  const col = (title, dot, m, winv, weeks, winTip) => `<div class="btv-scol">
      <div class="btv-sh"><i class="dot" style="background:${dot}"></i>${title}</div>
      <div class="btv-srow"><span>Win rate</span><b class="${winTip ? "jar" : ""}"${winTip ? ` data-tip="${esc(winTip)}"` : ""}>${winv != null ? winv.toFixed(1) + "%" : "n/a"}</b></div>
      <div class="btv-srow"><span>Profit factor</span><b>${m.profit_factor == null ? "no losses" : isNum(m.profit_factor) ? m.profit_factor.toFixed(2) : "n/a"}</b></div>
      <div class="btv-srow"><span>Average R</span><b>${rMul(m.avg_r)}</b></div>
      <div class="btv-srow"><span>Trades a week</span><b>${weeks != null ? weeks.toFixed(1) : "n/a"}</b></div></div>`;
  const note = !cmp.onSymbol && cmp.otherMarket
    ? `<p class="dnote" style="margin-top:12px">No backtest on <b style="color:var(--text)">${esc(cmp.symbol)}</b> yet; this compares with the saved run on <b style="color:var(--text)">${esc(cmp.otherMarket)}</b>, same rules. Back-test ${esc(cmp.symbol)} itself for a like-for-like check.</p>`
    : "";
  return `<div class="dcard btv-split">${head}
    <div class="dbody"><div class="btv-splitgrid">
      ${col(`Paper · ${esc(String(t.days))} days`, "var(--accent)", p, pw, tpw, p.win_rate_says)}
      ${col("Backtest", "var(--warn)", b, bw, btpw, b.win_rate_says)}
    </div>
    ${vsBacktestVerdict(t.vs_backtest)}
    ${note}</div></div>`;
}

/** One slim row: which backtest this is the forward test of, and the button that opens it. */
function fromRow(run){
  if (!run) return `<div class="dcard"><div class="dbody"><p class="dnote" style="margin:0">No backtest on record for this strategy yet. Ask your agent to backtest it.</p></div></div>`;
  const pass = run.verdict === "pass";
  const bits = [
    `Forward test of <b style="color:var(--text)">try #${run.n}</b>`,
    isNum(run.started_at) ? `tested ${esc(fmtDay(run.started_at * 1000, true))}` : "",
    pass ? `<b class="up">passed</b>` : `<b class="down">failed</b>`,
    esc((run.symbols || []).filter(Boolean).join(", ")),
    esc(run.timeframe || ""),
    costed(run) ? `costs ${+run.costs.fee_bps || 0} + ${+run.costs.slippage_bps || 0} bps`
      : run.costs ? `<b style="color:var(--warn)">no costs charged</b>` : "costs not recorded",
  ].filter(Boolean);
  return `<div class="dcard"><div class="dbody pd-from">
    <span class="dnote">${bits.join(" · ")}</span>
    <button class="dbtn" data-detbt="${esc(run.strategy)}|${run.n}">See the backtest</button></div></div>`;
}

export function paperDetail(t, run, cmp){
  cmp = cmp || {symbol: t.symbol, onSymbol: true, otherMarket: ""};
  const live = t.also_live_on || [], r = t.readiness || {}, curve = t.equity_curve || [], closed = t.closed || [];
  const W = chartW(true);
  const partial = t.complete === false && isNum(t.from_ts);
  if (t.error) return `${crumb(0, "Desk")}
    <div class="dcard"><div class="dempty">Could not read this paper track: ${esc(String(t.error))}<br>
      <span class="dnote">The dashboard is still running; this is the server not answering. Nothing
      has been changed.</span></div></div>`;

  // 1 · header + the one answer, with the single Go live button inside the banner
  const ans = paperAnswer(t, run);
  const stageRow = (D.stages || []).find(s => s.strategy === t.strategy) || {};
  const goLive = live.length
    ? `<button class="dbtn" data-step="3" title="Open the Live step">See live</button>`
    : `<button class="dbtn ${r.ready ? "primary" : ""}" data-golive="${esc(t.strategy)}|${esc(t.symbol)}" ${r.ready ? "" : "disabled"} title="Only you can switch an exchange on">Go live</button>`;
  const head = `<div class="btv-head">
    <div class="btv-who"><h1><a class="stratlink" href="${stratHref(t.strategy, t.symbol)}" title="Open the ${esc(t.strategy)} strategy page">${esc(t.strategy)}<span class="mxgo" aria-hidden="true">→</span></a>
      <span class="btv-sym">${esc(shortSymSafe(t.symbol))}${t.timeframe ? " · " + esc(t.timeframe) : ""}</span></h1>
      ${stageRow.description ? `<p class="btv-desc">${esc(stageRow.description)}</p>` : ""}</div>
    <div class="btv-verdict ${ans.cls}">
      <span class="btv-vic">${ans.vic}</span>
      <div class="btv-vtext"><div class="btv-vt">${ans.title}</div><div class="btv-vs">${ans.says}</div></div>
      <div class="pd-go">${goLive}</div></div>
  </div>`;

  // 2 · the chip row: honesty first
  const fee = +t.fee_bps || 0, slip = +t.slippage_bps || 0, cf = costsFrom(t.costs || {}), on = costed(t);
  const chips = [
    !on ? `<span class="btv-chip warn">no costs charged</span>`
      : cf.assumed ? `<span class="btv-chip warn">Costs assumed</span>` : `<span class="btv-chip ok">✓ Costs on</span>`,
    on ? `<span class="btv-chip jar" data-tip="${esc(cf.tip)}">fee ${fee} bps · slippage ${slip} bps${cf.label && !cf.assumed ? ` · ${esc(cf.label)}` : ""}</span>` : "",
    t.data_source ? `<span class="btv-chip">${esc([srcLabel(t.data_source), t.timeframe].filter(Boolean).join(" "))} candles</span>` : "",
    `<span class="btv-chip">on paper since ${esc(fmtDay(t.since * 1000, true))} · ${esc(String(t.days))} day${t.days === 1 ? "" : "s"}</span>`,
    isNum(t.bars) ? `<span class="btv-chip">${t.bars.toLocaleString("en-US")} bars</span>` : "",
    partial ? `<span class="btv-chip jar" data-tip="Paper has been running longer than the price history on hand, so these figures start later than the day it began.">measured from ${esc(fmtDay(t.from_ts))} · part of the run</span>` : "",
  ].filter(Boolean).join("");

  // 3 · the six tiles, each against the backtest's own number
  const p = t.metrics || {}, b = (run && run.metrics) || {}, hasRun = !!(run && run.metrics);
  const win = isNum(p.win_rate) ? p.win_rate * 100 : null, bWin = isNum(b.win_rate) ? b.win_rate * 100 : null;
  const earlySharpe = isNum(t.trades) && t.trades < 20;
  const btSub = v => v == null ? (hasRun ? "backtest n/a" : "no backtest") : `backtest ${v}`;
  const tile = (label, big, bigTone, sub) => `<div class="btv-tile"><div class="btv-tl">${esc(label)}</div><div class="btv-tb ${bigTone || ""}">${big}</div><div class="btv-ts">${sub}</div></div>`;
  const nowEq = t.metrics && isNum(p.final_equity) ? fmtUsd(p.final_equity, 0) : null;
  const pf = !t.metrics ? "n/a" : p.profit_factor == null ? "no losses" : isNum(p.profit_factor) ? p.profit_factor.toFixed(2) : "n/a";
  const winBig = win != null
    ? `<span class="${p.win_rate_says ? "jar" : ""}"${p.win_rate_says ? ` data-tip="${esc(p.win_rate_says)}"` : ""}>${win.toFixed(1)}%</span>` : "n/a";
  const shSub = btSub(isNum(b.sharpe) ? b.sharpe.toFixed(2) : null);
  const tiles = `<div class="btv-tiles">
    ${tile("Return", isNum(p.return_pct) ? fmtPct(p.return_pct, 1) : "n/a", toneOf(p.return_pct), nowEq ? `on ${esc(fmtUsd(PRACTICE_USD, 0))}, now ${esc(nowEq)}` : "too early to say")}
    ${tile("Max drawdown", isNum(p.max_drawdown_pct) ? `${p.max_drawdown_pct.toFixed(1)}%` : "n/a", "", btSub(isNum(b.max_drawdown_pct) ? `${b.max_drawdown_pct.toFixed(1)}%` : null))}
    ${tile("Steadiness (Sharpe)", isNum(p.sharpe) ? p.sharpe.toFixed(2) : "n/a", "", isNum(p.sharpe) && earlySharpe ? `early · ${shSub}` : shSub)}
    ${tile("Profit factor", pf, "", btSub(isNum(b.profit_factor) ? b.profit_factor.toFixed(2) : null))}
    ${tile("Trades", isNum(t.trades) ? String(t.trades) : "n/a", "", isNum(r.trades_need) ? `need ${r.trades_need}` : btSub(isNum(b.trades) ? String(b.trades) : null))}
    ${tile("Win rate", winBig, "", btSub(bWin != null ? `${bWin.toFixed(1)}%` : null))}
  </div>`;

  // 4 · three columns: what it holds now / last closed / the readiness checklist
  const now3 = `<div class="dcard"><div class="pd-now3">
    <div class="pd-col">${holdingCell(t)}</div>
    <div class="pd-col">${lastClosedCell(t)}</div>
    <div class="pd-col"><div class="pd-ckhead"><h2>Ready to trade?</h2>
        ${r.ready ? `<span class="dtag good">ready</span>` : `<span class="dtag">not yet</span>`}</div>
      ${checkRows(t)}</div>
  </div></div>`;

  // 5 · the equity curve, in the backtest page's style
  // the account starts at the practice amount; the curve's first point is already one candle later
  const endEq = t.metrics && isNum(p.final_equity) ? p.final_equity : (curve.length ? curve[curve.length - 1][1] : null);
  const eqCard = `<div class="dcard"><div class="dhead"><h2>Equity curve</h2>
      <span class="dnote">${esc(fmtUsd(PRACTICE_USD, 0))} start${isNum(endEq) ? ` → ${esc(fmtUsd(endEq, 0))}` : ""}${partial ? " · shaded = before the price history" : ""}</span></div>
    ${curve.length > 1 ? `<div class="dbody">
      <div class="legend"><span><i class="ln"></i>equity</span>
        <span><i class="ds"></i>${esc(fmtUsd(PRACTICE_USD, 0))} start</span>
        ${partial ? `<span><i class="bd"></i>before ${esc(fmtDay(t.from_ts))}, no price history on hand</span>` : ""}</div>
      ${eqChart(curve, {w: W, from: partial ? t.since * 1000 : null,
                        band: partial ? [t.since * 1000, curve[0][0]] : null, bandFill: "var(--band)"})}
      <p class="dnote" style="margin-top:8px">Marked to market every candle, so the line moves while
        a trade is open.${partial ? ` The first stretch is missing: the price source keeps a fixed
        number of candles and paper has outrun them.` : ""}</p></div>`
      : t.metrics ? `<div class="dempty">No curve for this run yet.</div>` : `<div class="dbody">${warmUp(t)}</div>`}</div>`;

  // 7 · every paper trade, the costs said once (here), with a Show all toggle
  const costNote = on ? `each fill is charged ${fee} bps fee + ${slip} bps slippage a side${cf.label ? ` (${esc(cf.label)})` : ""}`
    : `<span style="color:var(--warn)">no costs charged on this run</span>`;
  const more = !DET.allTrades && closed.length > 14;
  const foot = !closed.length ? "" : more
    ? `<button class="dbtn" data-detallt style="margin:12px 4px 0">Show all ${closed.length}</button>`
    : `<p class="dnote" style="margin:8px 4px 0">Showing ${DET.allTrades ? `all ${closed.length}` : `${Math.min(14, closed.length)} of ${closed.length}`}, most recent first.</p>`;
  const fills = `<div class="dcard"><div class="dhead"><h2>Every paper trade</h2>
      <span class="dnote">${closed.length ? costNote : t.trades ? "" : "none yet"}</span></div>
    <div class="dbody" style="overflow-x:auto">${closed.length
      ? `${btTradeTable(closed, t.timeframe, 14, true)}${foot}`
      : !t.metrics && t.trades ? `<div class="dempty">${t.trades} trade${t.trades === 1 ? "" : "s"} so far.<br>
          <span class="dnote">They are listed once ${t.bars_need || 50} candles have passed.</span></div>`
      : `<div class="dempty">No trade has opened and closed yet.<br><span class="dnote">The strategy is
         watching every ${esc(t.timeframe || "")} candle. The first fill appears when its rules fire.</span></div>`}</div></div>`;

  return `${crumb(0, "Desk")}
  ${head}
  <div class="btv-chips">${chips}</div>${versionLine(t.strategy, t.symbol, "paper")}
  ${tiles}
  ${vtTrialPanel(t.strategy, t.symbol)}
  ${now3}
  ${eqCard}
  ${paperSplit(t, run, cmp)}
  ${fills}
  ${fromRow(run)}`;
}

/* ── the page ─────────────────────────────────────────────────────────────── */

/** The backtest a paper track is the forward test of. Nothing records which run a
 *  deployment came from, so it is a run that charged costs over one that did not, then the last
 *  one that passed, or simply the last one. */
function pickRun(runs){
  const pool = runs.filter(costed);
  const base = pool.length ? pool : runs;
  const passed = base.filter(x => x.verdict === "pass");
  return (passed.length ? passed : base).slice(-1)[0] || null;
}

export function detailHTML(){
  if (!DET.kind) return "";
  if (DET.kind === "live") return liveDetail(DET.strategy);
  const step = DET.kind === "paper" ? 2 : 1;
  const back = crumb(0, "Desk");
  if (DET.err) return `<div class="det">${back}<div class="dcard"><div class="dempty">Could not read it:
    ${esc(DET.err)}<br><span class="dnote">The dashboard is still running; this is the server
    not answering. Nothing has been changed.</span></div></div></div>`;
  if (!DET.data) return `<div class="det">${back}<div class="dcard"><div class="dempty">Loading…</div></div></div>`;
  // paper prefers the runs fetched with the detail; either way, fall back to the Desk's runs
  // for this strategy so the comparison is never blank just because one source was empty.
  const deskRuns = ((D.runs && D.runs.runs) || []).filter(x => x.strategy === DET.strategy);
  // the runs fetched with the detail are the source of truth (fresh and complete); fall back to
  // the Desk's runs only when that list is empty, so the picker and the content never disagree
  const runs = (DET.data._runs && DET.data._runs.length ? DET.data._runs : deskRuns)
    .slice().sort((a, b) => a.n - b.n);
  let body;
  if (DET.kind === "paper"){
    const symU = (DET.symbol || "").toUpperCase();
    const onSym = runs.filter(r => (r.symbols || []).some(x => String(x).toUpperCase() === symU));
    const run = pickRun(onSym.length ? onSym : runs);
    const cmp = {symbol: DET.symbol, onSymbol: onSym.length > 0,
                 otherMarket: run && !onSym.length ? (run.symbols || []).filter(Boolean).join(", ") : ""};
    body = paperDetail(DET.data, run, cmp);
  } else {
    body = btDetail(DET.data, runs.length ? runs : [DET.data]);
  }
  return `<div class="det">${body}</div>`;
}
