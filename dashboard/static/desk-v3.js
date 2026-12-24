/** The Desk, v3, Option C. Three account numbers and a segmented "if every stop is hit"
 *  risk bar on top; a pipeline header (Idea · Backtest · Paper · Live) whose counts filter
 *  the cards below; a card per strategy at the chosen stage with a four-step journey track;
 *  the Paper stage shows the forward-test view (live vs backtest expectation). The right
 *  column carries a calm Activity card and a separate Claude card. Everything else sits
 *  behind "More". The classic four-step Desk stays one toggle away.
 *
 *  Accuracy: real data only. Anything the backend does not provide is hidden or shows a quiet
 *  "n/a"; nothing is invented. The Claude card shows only journal entries whose source is
 *  Claude, a stop-loss close at the exchange is not a Claude action. It renders; it never
 *  trades. Read from /api/state, /api/stages, /api/runs, /api/paper, /api/deployments and the
 *  read-only /api/desk/scorecards aggregate. */
import {esc, friendlyError, fmtPct, isNum, setHTML} from "./util.js";
import {S, active, ago, fmtClock, fmtDT, fmtP, fmtUsd, fmtUsdS, itip, sigLog} from "./state.js";
import {D, agentIcon, agentOf, claudeLine, costed, isClaudeAction, paperReady, stratHref} from "./desk.js";
import {newsActivityLine, newsCardLine} from "./newscheck.js";
import {accountLabel, accountStanding, brandsOf, conns, exName, markHTML, stakesTag, venueOf} from "./trading.js";

/* The classic step view has been removed: the v3 Desk is the only Desk. */

const DV = {stageFilter: "live", actShowAll: false, actFilter: "all", posSort: "stop",
            search: "", sort: {idea: "name", backtest: "steadiness", paper: "verdict", live: "stop"},
            ap: {type: "all", strat: "", mkt: "", ven: "", q: "", when: "all", from: "", to: "", cal: {open: false, view: ""}},
            cp: {type: "all", q: "", when: "all"}, cpSel: null, hilite: "", modal: null,
            gv: "all", gvMenu: false, deskTab: "overview", agentModal: null, heroMode: "real", modeOpen: {},
            eqTab: "equity", eqRange: "all", posTab: "open"};
try { Object.assign(DV.sort, JSON.parse(localStorage.getItem("desk.sort") || "{}")); } catch (e) { /* no store */ }
// the global venue scope and which Desk sub-view (overview / pipeline) persist across reloads
try { const g = localStorage.getItem("desk.gv"); if (g) DV.gv = g; } catch (e) { /* no store */ }
/* the sort choices offered per stage; the first is the default */
const SORTS = {
  idea: [["name", "Name"], ["timeframe", "Timeframe"], ["code", "Has code"]],
  backtest: [["steadiness", "Steadiness"], ["return", "Return"], ["drawdown", "Worst drop"], ["trades", "Trades"], ["newest", "Newest"]],
  paper: [["verdict", "Closest to verdict"], ["win", "Win rate"], ["return", "Return"], ["days", "Days"]],
  live: [["stop", "Nearest stop"], ["pnl", "P&L"], ["risk", "At risk"], ["name", "Name"]],
};
const SEARCH_ICON = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4-4"/></svg>';
const CHEV_ICON = '<svg class="tsel-chev" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
/* A themed select to replace the native one: a button and a listbox menu, keyboard accessible.
   `name` routes the choice (e.g. "sort.idea", "ap.strat") through setTsel in desk.js. */
export function themedSelect(name, value, opts, aria){
  const cur = opts.find(o => o[0] === value) || opts[0];
  return `<div class="tsel" data-tsel="${esc(name)}">
    <button class="tsel-btn" type="button" aria-haspopup="listbox" aria-expanded="false"${aria ? ` aria-label="${esc(aria)}"` : ""}><span class="tsel-cur">${esc(cur ? cur[1] : "")}</span>${CHEV_ICON}</button>
    <div class="tsel-menu" role="listbox" tabindex="-1" hidden>${opts.map(([v, l]) =>
      `<div class="tsel-opt${v === value ? " on" : ""}" role="option" aria-selected="${v === value}" data-tselval="${esc(v)}" tabindex="-1">${esc(l)}</div>`).join("")}</div>
  </div>`;
}
/* The per-stage toolbar: a search box (name, market, description) and a sort menu. The sort is
   remembered per stage; the count shows "N of M" only while a search narrows the list. */
function toolbar(stage){
  // the per-stage search box is cut (the cards are few and the stage tiles already filter); sort stays
  // but is demoted to a quiet control on the right rather than a full search+count+sort bar.
  const opts = SORTS[stage] || [], cur = DV.sort[stage] || (opts[0] && opts[0][0]);
  if (opts.length < 2) return "";
  return `<div class="d3-toolbar quiet">
    <div class="tb-sort"><span class="tb-sortl">Sort by</span>${themedSelect("sort." + stage, cur, opts, "Sort " + stage)}</div>
  </div>`;
}
const searchData = (...parts) => esc(parts.filter(Boolean).join(" ").toLowerCase());
/* Filter the rendered cards in place by the search box, and update the N-of-M count, without a
   re-render so the box keeps focus. Group headers are left alone. */
export function applySearch(){
  const q = (DV.search || "").trim().toLowerCase();
  let shown = 0, total = 0;
  document.querySelectorAll("#deskv3 [data-search]:not(input)").forEach(el => {
    total++;
    const hit = !q || (el.getAttribute("data-search") || "").includes(q);
    el.hidden = !hit; if (hit) shown++;
  });
  const cnt = document.querySelector("#deskv3 [data-tbcount]");
  if (cnt) cnt.textContent = q ? `${shown} of ${total}` : "";
}
export {DV};

const num = v => (isNum(v) ? v : null);
const money0 = v => fmtUsd(v, 0);
// a loss floor shows cents only when it has them ($94.50) and keeps whole dollars whole ($950);
// no other number changes its rounding
const floorUsd = v => fmtUsd(v, isNum(v) && !Number.isInteger(v) ? 2 : 0);
// the floor on the chart label: cents when it has them, else the same short axis form ($5k, $950)
function floorShort(v){ return isNum(v) && !Number.isInteger(v) ? fmtUsd(v, 2) : moneyShort(v); }
const pctInt = v => (v >= 0 ? "+" : "−") + Math.abs(Math.round(v)) + "%";
const shortSym = s => String(s || "").replace(/(USDT|USDC|USD|PERP)$/i, "") || String(s || "");
const fmtQty = q => isNum(q) ? String(Number(q.toPrecision(4))) : "?";
const toneOf = v => (!isNum(v) ? "flat" : v > 0 ? "up" : v < 0 ? "down" : "flat");
const clamp = p => Math.max(0, Math.min(100, p));
const esc2 = v => esc(String(v == null ? "" : v));

/* ── reading the snapshot ─────────────────────────────────────────────────── */
function tr(){ return (S.data && S.data.trading) || {}; }
function priceOf(strategy, symbol){
  const r = active().find(a => a.strategy === strategy && a.symbol === symbol);
  return r ? r.price : null;
}
function openPositions(){
  const act = active();
  return (tr().positions || []).map(p => {
    const dir = p.side === "short" ? -1 : 1;
    const price = priceOf(p.strategy, p.symbol);
    const r = act.find(a => a.strategy === p.strategy && a.symbol === p.symbol);
    const live = p.live || {};
    const openPnl = isNum(live.unrealized_pnl) ? live.unrealized_pnl
      : (isNum(price) && isNum(p.entry) && isNum(p.qty) ? (price - p.entry) * p.qty * dir : null);
    const riskUsd = isNum(p.stop) && isNum(p.entry) && isNum(p.qty) ? Math.abs(p.entry - p.stop) * p.qty : null;
    const distPct = isNum(price) && price && isNum(p.stop) ? Math.abs(price - p.stop) / price * 100 : null;
    let openedAt = p.opened_at || p.at || p.entry_ts || (r && r.open_trade && r.open_trade.entry_ts) || null;
    if (isNum(openedAt) && openedAt < 1e12) openedAt *= 1000;
    return {...p, price, openPnl, riskUsd, distPct, openedAt};
  });
}
function accountHealth(pos){
  const conns = tr().connections || [], limits = tr().limits || {};
  const scores = D.scores || {totals: {}};
  const baseline = conns.reduce((a, c) => a + (num(c.baseline_equity) ?? num(c.capital_usd) ?? 0), 0);
  const haveBase = conns.length > 0 && baseline > 0;
  const openPnl = pos.reduce((a, p) => a + (p.openPnl || 0), 0);
  const realised = num((scores.totals || {}).realised_pnl) || 0;
  const totalPnl = realised + openPnl;
  const maxLoss = num(limits.max_total_loss_usd);
  const floor = haveBase && maxLoss != null ? baseline - maxLoss : null;
  const value = haveBase ? baseline + totalPnl : null;
  const roomToFloor = value != null && floor != null ? value - floor : null;
  const atRisk = pos.reduce((a, p) => a + (p.riskUsd || 0), 0);
  const c0 = conns[0] || {};
  const venueRoom = num(c0.venue_loss_room) ?? num(c0.fail_line_room_usd);   // only when the adapter reports it
  const venueName = venueLabel(c0) || "venue";
  return {baseline, haveBase, openPnl, realised, totalPnl, value, floor, roomToFloor, atRisk, venueRoom, venueName, startEquity: baseline};
}
/* ── item C: the global venue scope. One selector in the top bar scopes the whole Desk - All, each
   connected venue, and Paper (paper-stakes connections, grouped). Money is shown PER venue and is
   NEVER silently summed across real accounts and paper. ── */
function gvScopes(){
  const cs = conns();
  const real = cs.filter(c => stakesTag(c).cls !== "t-paper");
  const out = [{key: "all", label: "All", kind: "all"}];
  real.forEach(c => out.push({key: c.name, label: venueLabel(c), c, kind: "venue"}));
  // item 9: the selector doubles as a Connections list. Every other supported venue is a "Connect"
  // entry that opens the Connections page at that venue. "Paper" is gone (the account card's Real/Paper
  // toggle covers it).
  const bk = c => { const v = venueOf(c) || {}; return v.brand || v.k || c.kind; };
  const connected = new Set(real.map(bk));
  brandsOf().forEach(b => { if (!connected.has(b.key)) out.push({key: "connect:" + b.key, label: b.name, brand: b, kind: "connect"}); });
  return out;
}
// normalize a stale scope (a venue that no longer exists) back to All
function gvNorm(){ const s = gvScopes(); if (DV.gv !== "all" && !s.some(x => x.key === DV.gv)) DV.gv = "all"; return s; }
function gvConns(){
  const cs = conns();
  if (DV.gv === "all") return cs;
  return cs.filter(c => c.name === DV.gv);
}
function gvHas(name){ if (DV.gv === "all") return true; return gvConns().some(c => c.name === name); }
// positions within the current venue scope; the whole Desk (hero, positions, modal) reads from this
function scopedPositions(){ const p = openPositions(); return DV.gv === "all" ? p : p.filter(x => gvHas(x.connection)); }
// per-venue figures, never summed with another venue. Mirrors the sidebar venue cards: realised is
// attributed to a connection by the journal's connection tag (or the sole connection when untagged).
function venueStats(c, allPos){
  const t = tr(), journal = t.journal || [], limits = t.limits || {}, cs = conns();
  const single = cs.length === 1;
  const mine = allPos.filter(p => p.connection === c.name);
  const openPnl = mine.reduce((a, p) => a + (p.openPnl || 0), 0);
  // the only account: use the backend's authoritative realised total. More than one: split per
  // connection from the journal's closed rows (as the sidebar venue cards do), so venues are never
  // added together.
  const realised = single
    ? (num(((D.scores || {}).totals || {}).realised_pnl) || 0)
    : journal.reduce((a, e) => a + (e.event === "closed" && isNum(e.pnl) && e.connection === c.name ? e.pnl : 0), 0);
  const baseline = num(c.baseline_equity) ?? num(c.capital_usd) ?? 0, haveBase = baseline > 0;
  const totalPnl = realised + openPnl;
  // Venue-neutral floor: an account has a hard loss floor to draw when the venue itself reports a
  // loss room (an evaluation-style account), or when a max_total_loss_usd is set against a known
  // baseline. No venue is special-cased.
  const maxLoss = num(limits.max_total_loss_usd);
  const hasVenueRoom = isNum(num(c.venue_loss_room) ?? num(c.fail_line_room_usd));
  const floored = hasVenueRoom || (isNum(maxLoss) && haveBase);
  const floor = (haveBase && isNum(maxLoss) && floored) ? baseline - maxLoss : null;
  // item (live accounts, PR #79): prefer the venue's OWN balance and loss room (trading.live_accounts)
  // for the account value and the room to the user's floor; fall back to the estimate when the live
  // read is missing or failed. The estimate stays exactly as before (authoritative realised for the
  // single account). We also carry the venue's own loss room, the read time, and the read error.
  const st = accountStanding(c, t) || {};
  const live = !!st.live && isNum(st.value);
  const estValue = haveBase ? baseline + totalPnl : null;
  const estRoom = (floor != null && estValue != null) ? estValue - floor : null;
  const value = live ? st.value : estValue;
  const room = live && isNum(st.roomToFloor) ? st.roomToFloor : estRoom;
  const atRisk = mine.reduce((a, p) => a + (p.riskUsd || 0), 0);
  return {c, tag: stakesTag(c), brand: venueLabel(c),
          baseline, haveBase, openPnl, realised, totalPnl, value, floor, room, atRisk, inTrade: mine.length, positions: mine, maxLoss,
          live, asOf: st.asOf != null ? st.asOf : null, venueRoom: isNum(st.venueRoom) ? st.venueRoom : null, stError: st.error || null};
}
// one display name per venue, used by the selector, the hero header and the chart legend so they
// always agree. An all-lowercase fallback (a raw exchange id like "binance") is title-cased; a real
// brand name ("Fortell", "Binance") is kept as it is.
function venueLabel(c){ const v = venueOf(c) || {}, raw = v.brandName || exName(c) || c.name || ""; return /[A-Z]/.test(raw) ? raw : raw.replace(/\b\w/g, m => m.toUpperCase()); }
function gvMark(c){ const v = venueOf(c) || {}; return markHTML(v.k, v.mark || (venueLabel(c) || "·").slice(0, 2).toUpperCase()); }
const PAPER_MARK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><rect x="5" y="3" width="14" height="18" rx="2.2"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>`;
// item 8: the Paper side of the account toggle. Each paper track starts on the same notional, so its
// equity is that notional plus its net P&L; the account card sums equity, net P&L and (where present)
// unrealised across the tracks. Paper has no loss floor, so no room.
const PAPER_NOTIONAL = 10000;
/* A paper track's realised P&L. Only some tracks carry a full metrics block; a track that is still
   early returns metrics:null but still has its own closed trades, so fall back to summing those (the
   last_trade's pnl is one trade, not the total, so it is never used as the net). This one function is
   the single source of a track's P&L, so the account headline and the equity line always agree. */
function paperTrackNet(t){
  const m = t.metrics || {};
  if (isNum(m.net_pnl)) return m.net_pnl;
  if (isNum(m.return_pct)) return PAPER_NOTIONAL * m.return_pct / 100;
  if (Array.isArray(t.trades)){
    const done = t.trades.filter(x => x && isNum(x.pnl) && x.exit_reason !== "end");
    if (done.length) return done.reduce((a, x) => a + x.pnl, 0);
  }
  return 0;
}
// a track's equity path as [ts_ms, dollars], starting at the notional. Its own equity_curve when it
// has one; otherwise a step curve built from its closed trades (or a single step to the final equity).
function paperTrackCurve(t){
  const INIT = PAPER_NOTIONAL;
  const ec = Array.isArray(t.equity_curve)
    ? t.equity_curve.filter(p => Array.isArray(p) && isNum(p[0]) && isNum(p[1])).map(p => [tsMs(p[0]), p[1]]).sort((a, b) => a[0] - b[0])
    : [];
  if (ec.length) return ec;
  const pts = [];
  const start = t.since != null ? tsMs(t.since) : (t.from_ts != null ? tsMs(t.from_ts) : null);
  if (isNum(start)) pts.push([start, INIT]);
  const trades = Array.isArray(t.trades)
    ? t.trades.filter(x => x && isNum(x.pnl) && isNum(x.exit_ts) && x.exit_reason !== "end").map(x => [tsMs(x.exit_ts), x.pnl]).sort((a, b) => a[0] - b[0])
    : [];
  if (trades.length){ let cum = 0; trades.forEach(([ts, pnl]) => { cum += pnl; pts.push([ts, INIT + cum]); }); }
  if (!pts.length) pts.push([t.last_trade && isNum(t.last_trade.exit_ts) ? tsMs(t.last_trade.exit_ts) : Date.now(), INIT + paperTrackNet(t)]);
  return pts;
}
function paperTrackFinalEq(t){ const c = paperTrackCurve(t); return c.length ? c[c.length - 1][1] : PAPER_NOTIONAL + paperTrackNet(t); }
function paperTotals(){
  const tracks = (D.paper || []);
  if (!tracks.length) return null;
  let value = 0, pnl = 0, openPnl = 0, haveOpen = false;
  tracks.forEach(t => {
    const fe = paperTrackFinalEq(t);
    value += fe; pnl += fe - PAPER_NOTIONAL;
    const u = t.position && isNum(t.position.unrealized_pnl) ? t.position.unrealized_pnl : null;
    if (u != null){ openPnl += u; haveOpen = true; }
  });
  return {tracks: tracks.length, value, pnl, openPnl: haveOpen ? openPnl : null};
}
// item 8: the Real | Paper toggle at the account card's top right. Shown only when paper tracks exist
// and the scope is All; a single real venue locks to Real (no toggle).
function heroToggle(hasPaper){
  if (!hasPaper) return "";
  const opt = (m, lab) => `<button class="hm-opt${DV.heroMode === m ? " on" : ""}" data-heromode="${m}" aria-pressed="${DV.heroMode === m}">${lab}</button>`;
  return `<div class="hm-tog" role="tablist" aria-label="Real or paper accounts">${opt("real", "Real")}${opt("paper", "Paper")}</div>`;
}
// a scope's little mark: a venue logo, the paper sheet, or nothing for All
function gvScopeMark(s){ return s.kind === "venue" ? gvMark(s.c) : s.kind === "paper" ? `<span class="gv-pmk">${PAPER_MARK}</span>` : ""; }
/* The single global venue selector (a dropdown) that scopes the whole Desk. It is the ONLY venue
   selector: the Open positions card and its modal have none and just follow this choice. Hidden when
   there is nothing to scope. */
function gvBrandMark(b){ return markHTML(b.logo, b.mark || (b.name || "·").slice(0, 2).toUpperCase()); }
function gvBar(){
  // the venue selector scopes the desk by venue, so it earns its place only with two or more real
  // venues to choose between. Below that there is nothing to scope (one venue, or none and paper only),
  // so it is hidden; connecting a venue happens on the Connections page.
  if (conns().filter(c => stakesTag(c).cls !== "t-paper").length < 2) return "";
  const scopes = gvNorm();
  if (scopes.length <= 1) return "";
  const cur = scopes.find(s => s.key === DV.gv) || scopes[0];
  const item = s => {
    // a not-connected venue is a Connect entry that opens the Connections page at that venue (item 9)
    if (s.kind === "connect") return `<button class="gv-item gv-connect" data-connectven="${esc(s.brand.key)}" title="Connect ${esc(s.label)} on the Connections page">${gvBrandMark(s.brand)}<span class="gv-nm">${esc(s.label)}</span><span class="gv-connectbtn">Connect</span></button>`;
    const sel = s.key === DV.gv;
    const badge = s.kind === "venue" ? `<span class="gv-tag gv-connected">Connected</span>` : "";
    return `<button class="gv-item${sel ? " on" : ""}" role="option" aria-selected="${sel}" data-gv="${esc(s.key)}">${gvScopeMark(s)}<span class="gv-nm">${esc(s.label)}</span>${badge}</button>`;
  };
  return `<div class="gv${DV.gvMenu ? " open" : ""}">
    <button class="gv-cur" data-gvmenu aria-haspopup="listbox" aria-expanded="${DV.gvMenu}" title="Filter the desk by venue"><span class="gv-k">Venue</span>${gvScopeMark(cur)}<span class="gv-nm">${esc(cur.label)}</span>${CHEV_ICON}</button>
    <div class="gv-menu" role="listbox"${DV.gvMenu ? "" : " hidden"}>${scopes.map(item).join("")}</div></div>`;
}
// item (live accounts, PR #79): a small line under the numbers saying whether the account value is a
// live venue read ("as of X") or an estimate, plus the venue's OWN loss room labelled as the venue's.
function standingNote(stats){
  const real = stats.filter(v => v.haveBase);
  if (!real.length) return "";
  const allLive = real.every(v => v.live), anyLive = real.some(v => v.live), failed = real.some(v => v.stError);
  const asOfs = real.filter(v => v.live && isNum(v.asOf)).map(v => tsMs(v.asOf));
  const lastAsOf = asOfs.length ? Math.max(...asOfs) : 0;
  let word;
  if (allLive && lastAsOf) word = `Live balance · as of ${ago(lastAsOf)}`;
  else if (anyLive) word = `Live balance for some · others estimated${lastAsOf ? ` · as of ${ago(lastAsOf)}` : ""}`;
  else word = failed ? "Estimate · live account could not be read" : "Estimate · live account not read yet";
  const rooms = real.filter(v => isNum(v.venueRoom));
  const vr = rooms.length === 1 ? ` · <b>${esc(rooms[0].brand)}</b> loss room ${esc(fmtUsd(rooms[0].venueRoom))}`
    : rooms.length > 1 ? ` · each venue's loss room is on its row` : "";
  return `<div class="d3-standing${allLive ? " live" : ""}" title="Account value prefers the venue's own balance; the estimate misses fees and funding.">${esc(word)}${vr}</div>`;
}
/* ── the hero, scope-aware (items 8/1). A single venue -> that venue's numbers + the risk bar, no
   toggle. All -> the real accounts aggregated into one set of four numbers, with a Real | Paper toggle
   at the top right. The Paper side sums the paper tracks' equity, P&L and unrealised and shows "no
   floor" for room. No per-account breakdown list, no "totals are real accounts" caption. ── */
// step 5: the paper-only account before anything is connected or run. Shows the practice notional you
// start with, a calm $0 P&L, no floor, and the single next step (describe a strategy, or connect a venue).
function paperEmptyHero(){
  return `<div class="d3-hero"><div class="d3-herohd"><span class="d3-herottl">Paper</span></div>
    <div class="d3-nums">
      <div class="d3-n"><span class="k">Account value</span><span class="v">${fmtUsd(PAPER_NOTIONAL, 0)}</span></div>
      <div class="d3-n"><span class="k">Profit / loss</span><span class="v flat">${fmtUsdS(0, 0)}</span></div>
      <div class="d3-n"><span class="k">Open P&L</span><span class="v na">n/a</span></div>
      <div class="d3-n"><span class="k">Room left</span><span class="v na">no floor</span></div></div>
    <div class="hv-sub2">Paper only · ${fmtUsd(PAPER_NOTIONAL, 0)} to practice with · no real money yet.
      <a data-view="desk" role="button" tabindex="0">Describe a strategy</a> to start, or connect a venue on
      <a data-view="connections" role="button" tabindex="0">Connections</a>.</div></div>`;
}
function heroHTML(pos){
  pos = pos || scopedPositions();
  const pt = paperTotals();
  const cs = gvConns();
  if (DV.gv !== "all" && cs.length) return heroSingle(venueStats(cs[0], pos), pos);
  // step 5: with no venue connected and no paper track yet, show the paper account you already have
  // (the practice notional), not a dead "No account yet"; it gives one clear next step.
  if (!cs.length && !pt) return paperEmptyHero();
  return heroAll(cs.map(c => venueStats(c, pos)), pos, pt);
}
// the "All" account card: one aggregated set of four numbers, with the Real | Paper toggle. Real sums
// the real accounts and shows the risk bar; Paper sums the paper tracks and shows "no floor".
function heroAll(stats, pos, pt){
  // the Real | Paper toggle moved to the desk control bar (merged next to the venue selector), so the
  // account card header no longer carries it
  const toggle = "";
  if (DV.heroMode === "paper" && pt){
    const nums = `
      <div class="d3-n"><span class="k">Account value</span><span class="v">${fmtUsd(pt.value, 0)}</span></div>
      <div class="d3-n"><span class="k">Profit / loss</span><span class="v ${toneOf(pt.pnl)}">${fmtUsdS(pt.pnl, 0)}</span></div>
      <div class="d3-n"><span class="k">Open P&L</span><span class="v ${pt.openPnl != null ? toneOf(pt.openPnl) : "na"}">${pt.openPnl != null ? fmtUsdS(pt.openPnl, 0) : "n/a"}</span></div>
      <div class="d3-n"><span class="k">Room left</span><span class="v na">no floor</span></div>`;
    return `<div class="d3-hero"><div class="d3-herohd"><span class="d3-herottl">Paper · ${pt.tracks} track${pt.tracks === 1 ? "" : "s"}</span>${toggle}</div>
      <div class="d3-nums">${nums}</div>${equityPanel({value: pt.value}, pos, true)}
      <div class="hv-sub2">Paper · ${fmtUsd(PAPER_NOTIONAL, 0)} notional each · never mixed with a real account</div></div>`;
  }
  const haveBase = stats.some(v => v.haveBase);
  const value = stats.reduce((a, v) => a + (v.value || 0), 0);
  const totalPnl = stats.reduce((a, v) => a + v.totalPnl, 0);
  const openPnl = stats.reduce((a, v) => a + v.openPnl, 0);
  const rooms = stats.filter(v => v.room != null);
  // Room left is NEVER summed across venues: one venue's room cannot pay for another's loss. With two
  // or more floored venues the single headline would hide a venue near its floor, so it is dropped and
  // each venue's own room is carried on its Limits-card row and in the per-venue breach alert. With a
  // single floored venue the figure is that venue's own room, so it is honest and kept.
  const room = rooms.length === 1 ? rooms[0].room : null;
  const summedRooms = rooms.length >= 2;
  const atRisk = stats.reduce((a, v) => a + v.atRisk, 0);
  const brkKv = pos.filter(p => isNum(p.openPnl)).sort((a, b) => Math.abs(b.openPnl) - Math.abs(a.openPnl))
    .map(p => [`${shortSym(p.symbol)} ${p.side || ""}`.trim(), fmtUsdS(p.openPnl)]);
  const openStat = `<div class="d3-n has-tip"><span class="k">Open P&L</span><span class="v ${toneOf(openPnl)}">${fmtUsdS(openPnl)}</span>${tipHTML("", {title: "Unrealised, by position", kv: brkKv, note: brkKv.length ? "" : "No open positions right now."})}</div>`;
  const nums = haveBase ? `
    <div class="d3-n"><span class="k">Account value</span><span class="v">${fmtUsd(value)}</span></div>
    <div class="d3-n"><span class="k">Profit / loss</span><span class="v ${toneOf(totalPnl)}">${fmtUsdS(totalPnl)}</span></div>
    ${openStat}
    ${summedRooms ? "" : `<div class="d3-n"><span class="k">Room left</span><span class="v ${room != null && room <= 0 ? "down" : ""}">${room != null ? fmtUsd(room) : "n/a"}</span></div>`}`
    : `<div class="d3-n"><span class="k">Account</span><span class="v">No account yet</span></div>`;
  // the loss floor shown with the (single floored venue's) room, so the two never disagree
  const h = {atRisk, roomToFloor: room, floor: rooms.length === 1 ? rooms[0].floor : null, venueRoom: null, venueName: "", value};
  // the header label is always present (fixed skeleton), with the Real | Paper toggle on the right
  const hd = `<div class="d3-herohd"><span class="d3-herottl">All accounts</span>${toggle}</div>`;
  // the estimate/live-balance note qualifies the Account value, so it sits directly under the
  // numbers row (item g), not below the chart where it read as a caption for the curve
  return `<div class="d3-hero">${hd}<div class="d3-nums">${nums}</div>${standingNote(stats)}${equityPanel(h, pos)}</div>`;
}
function heroSingle(v, pos){
  const c = v.c;
  // fixed skeleton: a header label that is always present ("<venue> · <account>"), the stakes tag on
  // the right where the All card carries the Real | Paper toggle
  const hd = `<div class="d3-herohd"><span class="d3-herottl">${esc(v.brand)}${c.account_id ? " · #" + esc(String(c.account_id)) : ""}</span><span class="gv-tag ${v.tag.cls}">${esc(v.tag.word)}</span></div>`;
  const brkKv = pos.filter(p => isNum(p.openPnl)).sort((a, b) => Math.abs(b.openPnl) - Math.abs(a.openPnl))
    .map(p => [`${shortSym(p.symbol)} ${p.side || ""}`.trim(), fmtUsdS(p.openPnl)]);
  const openStat = `<div class="d3-n has-tip"><span class="k">Open P&L</span><span class="v ${toneOf(v.openPnl)}">${fmtUsdS(v.openPnl)}</span>${tipHTML("", {title: "Unrealised, by position", kv: brkKv, note: brkKv.length ? "" : "No open positions right now."})}</div>`;
  const nums = v.haveBase ? `
    <div class="d3-n"><span class="k">Account value</span><span class="v">${fmtUsd(v.value)}</span></div>
    <div class="d3-n"><span class="k">Profit / loss</span><span class="v ${toneOf(v.totalPnl)}">${fmtUsdS(v.totalPnl)}</span></div>
    ${openStat}
    <div class="d3-n"><span class="k">Room left</span><span class="v ${v.room != null && v.room <= 0 ? "down" : ""}">${v.room != null ? fmtUsd(v.room) : "n/a"}</span></div>`
    : `<div class="d3-n"><span class="k">Account</span><span class="v">No account yet</span></div>`;
  const h = {atRisk: v.atRisk, roomToFloor: v.room, floor: v.floor, venueRoom: num(c.venue_loss_room) ?? num(c.fail_line_room_usd),
             venueName: venueLabel(c) || "venue", value: v.value};
  return `<div class="d3-hero">${hd}<div class="d3-nums">${nums}</div>${standingNote([v])}${equityPanel(h, pos)}</div>`;
}
/* item C: the account card's chart. In place of the old segmented risk bar, an equity or P&L curve
   with Equity | P&L tabs and 1D / 1W / 1M / All ranges, built from the journal's closed trades plus
   the current open P&L, following the venue scope and the Real | Paper toggle. The worst case / room
   left / past floor numbers stay, and the loss floor is drawn as a dashed, labelled line on the curve.
   Hand-rolled SVG, no new dependencies. */
// the realised series for the scope: baseline, floor and open P&L from the scoped venues, and each
// closed trade in the journal that belongs to them (or to the only connection, when untagged)
function realEquity(pos){
  const stats = gvConns().filter(c => stakesTag(c).cls !== "t-paper").map(c => venueStats(c, pos));
  const baseline = stats.reduce((a, v) => a + (v.baseline || 0), 0);
  const floor = stats.some(v => v.floor != null) ? stats.reduce((a, v) => a + (v.floor || 0), 0) : null;
  const openPnl = stats.reduce((a, v) => a + v.openPnl, 0);
  const names = new Set(stats.map(v => v.c.name)), single = conns().length === 1;
  const closed = (tr().journal || []).filter(e => e.event === "closed" && isNum(e.pnl) && (names.has(e.connection) || (single && e.connection == null)))
    .map(e => ({at: tsMs(e.at), pnl: e.pnl})).sort((a, b) => a.at - b.at);
  return {baseline, floor, openPnl, closed};
}
/* The paper account series is the sum over tracks of each track's own equity curve (dollars, starting
   at the notional), aligned on one timeline by carrying each track's last known equity forward. So
   the series IS the paper account value over time: its first point is about N x the notional and its
   last point equals the Account value headline (the sum of every track's final equity). The worst
   drop on the card is the drawdown of THIS series, so the line, the headline and the drop all come
   from the same tracks. recent[] (a capped W/L window) is only for the little per-strategy card
   sparklines, never this account curve. */
function paperEquity(){
  const tracks = (D.paper || []);
  if (!tracks.length) return {baseline: 0, floor: null, openPnl: null, points: [], end: 0};
  const INIT = PAPER_NOTIONAL, now = Date.now();
  // each track's own path and its final equity, from the same helpers the headline uses. A track with
  // no curve (an early one) steps from its trades (or a single step to INIT + net), so its P&L reaches
  // the line and the account value; it never just sits at INIT.
  const curves = tracks.map(t => ({c: paperTrackCurve(t), finalEq: paperTrackFinalEq(t)}));
  const baseline = INIT * tracks.length;
  const end = curves.reduce((a, cv) => a + cv.finalEq, 0);
  const pt = paperTotals(), openPnl = pt ? pt.openPnl : null;
  const tset = new Set();
  curves.forEach(cv => cv.c.forEach(p => tset.add(p[0])));
  const times = [...tset].sort((a, b) => a - b);
  const idx = curves.map(() => -1);
  const points = times.map(at => {
    let sum = 0;
    curves.forEach((cv, k) => {
      while (idx[k] + 1 < cv.c.length && cv.c[idx[k] + 1][0] <= at) idx[k]++;
      sum += idx[k] >= 0 ? cv.c[idx[k]][1] : (cv.c.length ? cv.c[0][1] : INIT);
    });
    return {at, eq: sum};
  });
  // start the line cleanly at the N x notional baseline so it reads from the money put in
  if (!points.length || Math.abs(points[0].eq - baseline) > 0.5) points.unshift({at: (times[0] || now) - 1, eq: baseline});
  // ALWAYS end at now with every track at its final equity, so the last point == the Account value by
  // construction, whichever mix of tracks have a curve
  const last = points[points.length - 1];
  if (last.at < now || Math.abs(last.eq - end) > 0.005) points.push({at: Math.max(now, last.at + 1), eq: end});
  return {baseline, floor: null, openPnl, end, points};
}
const RANGE_MS = {"1d": 864e5, "1w": 7 * 864e5, "1m": 30 * 864e5, all: Infinity};
/* ── round 8: the account card chart. One real account (a venue selected, or All with one live
   account) is one line on two scales (left = account value $, right = P&L from start, start = $0),
   green above the start, red below, with a dot per closed trade. All with two or more live accounts
   is one % line per account from its own baseline. Paper keeps its single total line. No Equity / P&L
   toggle. The crosshair hover is shared with the sparklines; the tooltip is richer here. ── */
const EQH = 100, EQPADL = 4, EQPADR = 2.5;   // viewBox is 100 tall; CSS sets the real pixel height
// nice round tick values inside [lo, hi]
function eqTicks(lo, hi, n){
  const span = hi - lo; if (!(span > 0)) return [lo];
  const raw = span / Math.max(1, n), mag = Math.pow(10, Math.floor(Math.log10(raw))), norm = raw / mag;
  const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(Math.round(v / step) * step);
  return out;
}
function rangeCut(range){ return Date.now() - (RANGE_MS[range] || Infinity); }
// a short money label: $10.05k from 10,000 up, cents-free $ below that
function moneyShort(v){
  const a = Math.abs(v), sgn = v < 0 ? "−" : "";
  if (a >= 10000){ const k = a / 1000, s = Number.isInteger(k) ? String(k) : (Number.isInteger(k * 10) ? k.toFixed(1) : k.toFixed(2)); return sgn + "$" + s + "k"; }
  return sgn + "$" + Math.round(a).toLocaleString("en-US");
}
function pnlLbl(d){ return (d > 0 ? "+" : "") + moneyShort(d); }
// absolutely-positioned tick labels have no intrinsic width, so reserve the column from the longest
function axisW(labels){ return Math.round(Math.max(0, ...labels.map(s => String(s).length)) * 6.6 + 11); }
// one short word for the exit, from the faithful "how it closed" label
function exitTag(how){
  const h = String(how || "").toLowerCase();
  if (h === "stop") return "Stop";
  if (h === "target") return "Target";
  if (/revers/.test(h)) return "Reversed";
  if (/signal/.test(h)) return "Signal";
  return "Exchange";
}
// the faithful closed trades of the current real scope (Past positions), with realised P&L and label
function scopeCloses(){
  return pastPositions().filter(r => isNum(r.e.pnl) && r.e.exit != null && isNum(tsMs(r.e.at))).map(r => ({
    at: tsMs(r.e.at), pnl: r.e.pnl, win: r.e.pnl >= 0, est: r.e.estimated === true,
    sym: shortSym(r.e.symbol || ""), side: r.e.side || "", conn: r.e.connection || null,
    how: closedLabel(r.e, r.op)})).sort((a, b) => a.at - b.at);
}
// one account's value series: closed-cumulative from baseline, anchored to the live value; plus a dot
// per closed trade sitting on the line
function eqSingleSeries(baseline, floor, value, openPnl, closes){
  let eq = baseline;
  const t0 = closes.length ? closes[0].at - 1 : Date.now() - 864e5;
  const full = [{at: t0, eq: baseline}], ds = [];
  closes.forEach(c => { eq += c.pnl; const p = {at: c.at, eq}; full.push(p); ds.push({p, c}); });
  const openNow = isNum(openPnl) ? openPnl : 0;
  full.push({at: Date.now(), eq: eq + openNow});
  if (isNum(value) && isFinite(value)){ const shift = value - full[full.length - 1].eq; if (isFinite(shift)) full.forEach(p => (p.eq += shift)); }
  return {pts: full, start: baseline, floor, value, dots: ds.map(d => ({at: d.p.at, eq: d.p.eq, ...d.c}))};
}
function eqSingleChart(S, range, paper){
  const H = EQH, cut = rangeCut(range), none = {plot: `<div class="eq-empty">No data yet. The curve fills in as trades settle.</div>`, legend: ""};
  let pts = S.pts.filter(p => p.at >= cut); if (pts.length < 2) pts = S.pts.slice(-2);
  if (pts.length < 2 || !pts.every(p => isNum(p.eq))) return none;
  const vals = pts.map(p => p.eq);
  let lo = Math.min(...vals, S.start), hi = Math.max(...vals, S.start);
  if (S.floor != null && S.floor >= lo - (hi - lo)) lo = Math.min(lo, S.floor);
  const pad = (hi - lo) * 0.14 || Math.abs(hi) * 0.02 || 1; lo -= pad; hi += pad;
  const t0 = pts[0].at, t1 = pts[pts.length - 1].at, tspan = (t1 - t0) || 1, vspan = (hi - lo) || 1;
  const X = t => EQPADL + (t - t0) / tspan * (100 - EQPADL - EQPADR), Y = v => (hi - v) / vspan * H;
  const startY = Y(S.start), id = "eq" + Math.random().toString(36).slice(2, 7);
  const line = pts.map((p, i) => (i ? "L" : "M") + X(p.at).toFixed(2) + " " + Y(p.eq).toFixed(2)).join(" ");
  const area = line + ` L${X(t1).toFixed(2)} ${startY.toFixed(2)} L${X(t0).toFixed(2)} ${startY.toFixed(2)} Z`;
  // force the start value to be a tick (so the start line is labelled by the axis, no floating pill)
  // and never put another tick on the start y
  const eps = (hi - lo) * 0.03;
  let ticks = eqTicks(lo + pad * 0.4, hi - pad * 0.4, 3).filter(v => Math.abs(v - S.start) > eps);
  ticks.push(S.start); ticks.sort((a, b) => a - b);
  const grid = ticks.map(v => `<line x1="0" x2="100" y1="${Y(v).toFixed(2)}" y2="${Y(v).toFixed(2)}" stroke="var(--line)" stroke-width="1" vector-effect="non-scaling-stroke" opacity="0.5"/>`).join("");
  const startLn = `<line x1="0" x2="100" y1="${startY.toFixed(2)}" y2="${startY.toFixed(2)}" stroke="var(--text-3)" stroke-width="1" stroke-dasharray="4 3" vector-effect="non-scaling-stroke" opacity="0.8"/>`;
  const floorLn = S.floor != null ? `<line x1="0" x2="100" y1="${Y(S.floor).toFixed(2)}" y2="${Y(S.floor).toFixed(2)}" stroke="var(--down)" stroke-width="1" stroke-dasharray="4 3" vector-effect="non-scaling-stroke" opacity="0.7"/>` : "";
  const defs = `<defs><clipPath id="${id}a"><rect x="0" y="0" width="100" height="${Math.max(0, startY).toFixed(2)}"/></clipPath>`
    + `<clipPath id="${id}b"><rect x="0" y="${startY.toFixed(2)}" width="100" height="${Math.max(0, H - startY).toFixed(2)}"/></clipPath></defs>`;
  const svg = `<svg class="hchart-svg eqc-svg" viewBox="0 0 100 ${H}" preserveAspectRatio="none" aria-hidden="true">${defs}${grid}`
    + `<path d="${area}" fill="var(--up)" fill-opacity="0.13" clip-path="url(#${id}a)"/><path d="${area}" fill="var(--down)" fill-opacity="0.13" clip-path="url(#${id}b)"/>`
    + `${floorLn}${startLn}`
    + `<path d="${line}" fill="none" stroke="var(--up)" stroke-width="1.8" vector-effect="non-scaling-stroke" clip-path="url(#${id}a)"/><path d="${line}" fill="none" stroke="var(--down)" stroke-width="1.8" vector-effect="non-scaling-stroke" clip-path="url(#${id}b)"/></svg>`;
  // the plotted line's own value at any time, so a dot always sits exactly on the line (not on its
  // own close level, which can differ once closes are merged or the curve is anchored)
  const lineAt = t => {
    if (t <= pts[0].at) return pts[0].eq;
    for (let k = 1; k < pts.length; k++){ if (t <= pts[k].at){ const a = pts[k - 1], b = pts[k], f = (t - a.at) / ((b.at - a.at) || 1); return a.eq + (b.eq - a.eq) * f; } }
    return pts[pts.length - 1].eq;
  };
  // trade dots, merged when several share almost the same x; the group sits at its latest member
  const dots = (S.dots || []).filter(d => d.at >= t0 - 1 && isNum(d.eq));
  const amts = dots.map(d => Math.abs(d.pnl)), maxA = amts.length ? Math.max(...amts, 1e-9) : 1;
  const rOf = a => 3 + Math.min(5, Math.sqrt(a / maxA) * 5);
  const merged = [];
  dots.forEach(d => { const xf = X(d.at); const g = merged.find(m => Math.abs(m.xf - xf) < 2.2); if (g) g.members.push(d); else merged.push({xf, members: [d]}); });
  const place = m => { const last = m.members[m.members.length - 1]; return {rx: X(last.at), ry: Y(lineAt(last.at)), at: last.at, net: m.members.reduce((a, x) => a + x.pnl, 0), allEst: m.members.every(x => x.est), anyEst: m.members.some(x => x.est), members: m.members}; };
  const dotHtml = merged.map(m => {
    const g = place(m), r = rOf(Math.abs(g.net));
    return `<span class="eqc-dot ${g.net >= 0 ? "up" : "down"}${g.allEst ? " est" : ""}" style="left:${g.rx.toFixed(2)}%;top:${g.ry.toFixed(1)}%;width:${(r * 2).toFixed(0)}px;height:${(r * 2).toFixed(0)}px"></span>`;
  }).join("");
  const dotPay = merged.map(m => { const g = place(m);
    return {x: g.rx, y: g.ry, win: g.net >= 0, est: g.anyEst, net: g.net, n: g.members.length, t: g.at,
            mem: g.members.slice(0, 3).map(x => ({s: x.sym, d: x.side, p: x.pnl, g: exitTag(x.how), e: x.est}))}; }).reverse();
  const pay = encodeURIComponent(JSON.stringify({mode: "s", t: pts.map(p => p.at), v: pts.map(p => p.eq), xs: pts.map(p => +X(p.at).toFixed(2)), min: lo, max: hi, start: S.start, floor: S.floor != null ? S.floor : null, dots: dotPay, paper: !!paper}));
  // the two axes and the overlaid labels and dots (HTML, so they never stretch with the line)
  const lLabels = ticks.map(v => moneyShort(v)), rLabels = ticks.map(v => pnlLbl(v - S.start));
  const leftTk = ticks.map((v, k) => `<span class="eqc-tk" style="top:${Y(v).toFixed(1)}%">${esc(lLabels[k])}</span>`).join("");
  const rightTk = ticks.map((v, k) => { const d = v - S.start, c = d > 0 ? "up" : d < 0 ? "down" : "mut"; return `<span class="eqc-tk ${c}" style="top:${Y(v).toFixed(1)}%">${esc(rLabels[k])}</span>`; }).join("");
  const floorLbl = S.floor != null ? `<span class="eqc-lbl down" style="top:${Y(S.floor).toFixed(1)}%">loss floor ${esc(floorShort(S.floor))}</span>` : "";
  const plot = `<div class="eqc-wrap"><div class="eqc-yl" style="min-width:${axisW(lLabels)}px">${leftTk}</div>`
    + `<div class="hchart eqc" data-chart="${pay}"><div class="eqc-plot">${svg}<div class="eqc-ov">${floorLbl}${dotHtml}</div>`
    + `<div class="hchart-cursor" hidden><span class="hchart-xline"></span><span class="hchart-dot"></span></div></div></div>`
    + `<div class="eqc-yr" style="min-width:${axisW(rLabels)}px">${rightTk}</div></div>`;
  return {plot, legend: ""};
}
const EQ_COLORS = ["var(--down)", "#5b9bd5", "#c9a0f0", "#e0a458", "#4bb98a", "#d16ba5"];
// the per-account % series for the All view: each live account's equity over time, carried forward on
// one timeline, as a % of its own baseline
function eqMultiChart(stats, pos, range){
  const H = EQH, now = Date.now(), none = {plot: `<div class="eq-empty">No data yet. The curve fills in as trades settle.</div>`, legend: ""};
  const past = pastPositions();
  const accts = stats.map((v, i) => {
    const closes = past.filter(r => isNum(r.e.pnl) && r.e.exit != null && (r.e.connection || null) === v.c.name)
      .map(r => ({at: tsMs(r.e.at), pnl: r.e.pnl})).filter(c => isNum(c.at)).sort((a, b) => a.at - b.at);
    let eq = v.baseline; const pts = [{at: closes.length ? closes[0].at - 1 : now - 864e5, eq: v.baseline}];
    closes.forEach(c => { eq += c.pnl; pts.push({at: c.at, eq}); });
    pts.push({at: now, eq: isNum(v.value) ? v.value : eq + v.openPnl});
    if (isNum(v.value)){ const shift = v.value - pts[pts.length - 1].eq; if (isFinite(shift)) pts.forEach(p => (p.eq += shift)); }
    return {name: v.brand, color: EQ_COLORS[i % EQ_COLORS.length], baseline: v.baseline, pts};
  });
  const cut = rangeCut(range);
  const tset = new Set();
  accts.forEach(a => a.pts.forEach(p => { if (p.at >= cut) tset.add(p.at); }));
  const times = [...tset].sort((a, b) => a - b);
  if (times.length < 2) return none;
  const series = accts.map(a => {
    let idx = -1; const sorted = a.pts, pct = [], usd = [];
    times.forEach(at => { while (idx + 1 < sorted.length && sorted[idx + 1].at <= at) idx++; const eq = idx >= 0 ? sorted[idx].eq : sorted[0].eq; usd.push(eq); pct.push(a.baseline ? (eq - a.baseline) / a.baseline * 100 : 0); });
    return {name: a.name, color: a.color, pct, usd};
  });
  let lo = 0, hi = 0; series.forEach(s => s.pct.forEach(p => { lo = Math.min(lo, p); hi = Math.max(hi, p); }));
  const pad = (hi - lo) * 0.16 || 1; lo -= pad; hi += pad;
  const t0 = times[0], t1 = times[times.length - 1], tspan = (t1 - t0) || 1, vspan = (hi - lo) || 1;
  const X = t => EQPADL + (t - t0) / tspan * (100 - EQPADL - EQPADR), Y = v => (hi - v) / vspan * H;
  const ticks = eqTicks(lo + pad * 0.4, hi - pad * 0.4, 3);
  const grid = ticks.map(v => `<line x1="0" x2="100" y1="${Y(v).toFixed(2)}" y2="${Y(v).toFixed(2)}" stroke="var(--line)" stroke-width="1" vector-effect="non-scaling-stroke" opacity="0.5"/>`).join("");
  const zero = `<line x1="0" x2="100" y1="${Y(0).toFixed(2)}" y2="${Y(0).toFixed(2)}" stroke="var(--text-3)" stroke-width="1" stroke-dasharray="4 3" vector-effect="non-scaling-stroke" opacity="0.8"/>`;
  const lines = series.map(s => `<polyline points="${s.pct.map((p, i) => X(times[i]).toFixed(2) + "," + Y(p).toFixed(2)).join(" ")}" fill="none" stroke="${s.color}" stroke-width="1.8" vector-effect="non-scaling-stroke"/>`).join("");
  const svg = `<svg class="hchart-svg eqc-svg" viewBox="0 0 100 ${H}" preserveAspectRatio="none" aria-hidden="true">${grid}${zero}${lines}</svg>`;
  const lLabels = ticks.map(v => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(Math.round(v * 10) / 10) + "%");
  const leftTk = ticks.map((v, k) => `<span class="eqc-tk ${v > 0 ? "up" : v < 0 ? "down" : "mut"}" style="top:${Y(v).toFixed(1)}%">${esc(lLabels[k])}</span>`).join("");
  const legend = series.map(s => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("");
  const pay = encodeURIComponent(JSON.stringify({mode: "m", t: times, xs: times.map(t => +X(t).toFixed(2)), min: lo, max: hi, series: series.map(s => ({n: s.name, c: s.color, p: s.pct, u: s.usd}))}));
  const plot = `<div class="eqc-wrap"><div class="eqc-yl" style="min-width:${axisW(lLabels)}px">${leftTk}</div>`
    + `<div class="hchart eqc" data-chart="${pay}"><div class="eqc-plot">${svg}`
    + `<div class="hchart-cursor" hidden><span class="hchart-xline"></span></div></div></div>`
    + `<div class="eqc-yr"></div></div>`;
  return {plot, legend};
}
/* ── one shared line/area chart with pointer + touch hover tracking (crosshair, dot, tooltip). Used
   by the loss-room chart and the strategy-card sparklines. Fewer than two points draws a flat grey
   dashed line with a short "no trades yet". The series rides on the element as a data attribute so
   it survives re-render and needs no registry. ── */
function hoverChart(tpts, opts = {}){
  const h = opts.h || 40;
  const pts = (tpts || []).filter(p => Array.isArray(p) && isNum(p[1]));
  if (pts.length < 2){
    return `<div class="hchart empty" style="height:${h}px"><svg class="hchart-svg" viewBox="0 0 100 ${h}" preserveAspectRatio="none" aria-hidden="true"><line x1="0" y1="${(h / 2).toFixed(1)}" x2="100" y2="${(h / 2).toFixed(1)}" stroke="var(--line-strong)" stroke-width="1" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/></svg><span class="hchart-none">${esc(opts.emptyText || "no trades yet")}</span></div>`;
  }
  const vals = pts.map(p => p[1]);
  let min = Math.min(...vals), max = Math.max(...vals);
  const base = isNum(opts.baseline) ? opts.baseline : 0, rng0 = (max - min) || Math.abs(max) || 1;
  // keep the curve scaled to its own data; let the baseline / floor into the range only when near
  if (base >= min - rng0 && base <= max + rng0){ min = Math.min(min, base); max = Math.max(max, base); }
  if (opts.floor != null && opts.floor >= min - rng0) min = Math.min(min, opts.floor);
  const pad = (max - min) * 0.16 || Math.abs(max) * 0.04 || 1; min -= pad; max += pad;
  const W = 100, span = (max - min) || 1, n = vals.length;
  const X = i => (i / (n - 1)) * W, Y = v => Math.max(0.8, Math.min(h - 0.8, h - (v - min) / span * h));
  const line = vals.map((v, i) => `${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(" ");
  // colour by the sign of the end value relative to the baseline, so the line always agrees with the
  // card's headline number (return, P&L or balance vs its start); opts.color forces it where the
  // headline is a separate number (the live card's open P&L)
  const up = opts.color === "up" ? true : opts.color === "down" ? false : vals[n - 1] >= base;
  const col = up ? "var(--up)" : "var(--down)";
  const baseEl = `<line x1="0" y1="${Y(base).toFixed(1)}" x2="${W}" y2="${Y(base).toFixed(1)}" stroke="var(--text-3)" stroke-width="1" stroke-dasharray="3 3" vector-effect="non-scaling-stroke" opacity="0.45"/>`;
  const floorEl = opts.floor != null ? `<line x1="0" y1="${Y(opts.floor).toFixed(1)}" x2="${W}" y2="${Y(opts.floor).toFixed(1)}" stroke="var(--down)" stroke-width="1" stroke-dasharray="4 3" vector-effect="non-scaling-stroke" opacity="0.7"/>` : "";
  const data = encodeURIComponent(JSON.stringify({t: pts.map(p => p[0]), v: vals, min, max, base, up, label: opts.label || "Value", floor: opts.floor != null ? opts.floor : null, unit: opts.unit || "usd"}));
  return `<div class="hchart" style="height:${h}px" data-chart="${data}">`
    + `<svg class="hchart-svg ${up ? "up" : "down"}" viewBox="0 0 ${W} ${h}" preserveAspectRatio="none" aria-hidden="true">`
    + `<polygon points="0,${h} ${line} ${W},${h}" fill="${col}" opacity="0.08"/>${baseEl}${floorEl}`
    + `<polyline points="${line}" fill="none" stroke="${col}" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`
    + `<div class="hchart-cursor" hidden><span class="hchart-xline"></span><span class="hchart-dot"></span></div></div>`;
}
function hideChartCursor(){
  const t = document.getElementById("charttip"); if (t) t.hidden = true;
  document.querySelectorAll(".hchart-cursor:not([hidden])").forEach(c => (c.hidden = true));
  document.querySelectorAll(".eqc-read.hovering").forEach(rd => { rd.classList.remove("hovering"); const h = rd.querySelector(".eqc-hov"); if (h){ h.hidden = true; h.innerHTML = ""; } });
}
// flip the tooltip to the side with room and clamp it inside the viewport (never over the chart top)
function placeChartTip(tip, r, xpx, ypx){
  const tr = tip.getBoundingClientRect(), gap = 12, crossX = r.left + xpx;
  let tx = crossX + gap;
  if (crossX > r.left + r.width * 0.55 || tx + tr.width > innerWidth - 8) tx = crossX - gap - tr.width;
  tx = Math.max(8, Math.min(tx, innerWidth - tr.width - 8));
  let ty = Math.max(r.top, r.top + ypx - tr.height / 2);
  ty = Math.max(8, Math.min(ty, innerHeight - tr.height - 8));
  tip.style.left = tx + "px"; tip.style.top = ty + "px";
}
/* The structured tooltip for a trade dot (one close or a merged group): a header of the trade count
   and net P&L with the close time under it, then one aligned row per trade (market + side chip, a
   short exit tag, P&L with a small "est." mark), at most three rows then "+N more". The count and
   net always cover every member. Used by both the desktop tooltip and the phone readout. */
function dotTipHTML(d){
  const rows = d.mem.map(m => `<div class="ctd-row"><span class="ctd-sym">${esc(m.s)} ${sideBadge(m.d)}</span><span class="ctd-tag">${esc(m.g)}</span><b class="ctd-p ${m.p < 0 ? "down" : m.p > 0 ? "up" : ""}">${fmtUsdS(m.p)}${m.e ? `<span class="ctd-est" title="est. = estimated, not a venue fill">est.</span>` : ""}</b></div>`).join("");
  const more = d.n - d.mem.length;
  const moreRow = more > 0 ? `<div class="ctd-more">+${more} more</div>` : "";
  const dt = isNum(d.t) ? fmtDT(d.t) : "";
  const estNote = d.est ? `<div class="ctd-note">est. = estimated, not a venue fill</div>` : "";
  return `<div class="ctd"><div class="ctd-h"><span class="ctd-n">${d.n} trade${d.n === 1 ? "" : "s"}</span>`
    + `<b class="ctd-net ${d.net < 0 ? "down" : d.net > 0 ? "up" : ""}">net ${fmtUsdS(d.net)}</b></div>`
    + (dt ? `<div class="ctd-when">${esc(dt)}</div>` : "") + `<div class="ctd-rows">${rows}${moreRow}</div>` + estNote + `</div>`;
}
function showChartCursor(wrap, clientX){
  let d; try { d = JSON.parse(decodeURIComponent(wrap.dataset.chart)); } catch (e){ return; }
  const n = d.t.length; if (n < 2) return;
  const r = wrap.getBoundingClientRect(), cur = wrap.querySelector(".hchart-cursor"); if (!r.width || !cur) return;
  const span = (d.max - d.min) || 1, xline = cur.querySelector(".hchart-xline"), dotEl = cur.querySelector(".hchart-dot");
  const pctStr = v => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(1) + "%";
  // on a phone the floating tooltip can cover the plot, so show the readout inline in the legend row
  const phone = typeof innerWidth === "number" && innerWidth <= 760;
  const eqRoot = wrap.closest && wrap.closest(".d3-eq");
  const readout = (phone && eqRoot) ? eqRoot.querySelector(".eqc-read") : null;
  const tip = document.getElementById("charttip");
  // nearest point by the real (inset) x positions, so the crosshair sits on the line, not an estimate
  const targetX = Math.max(0, Math.min(100, (clientX - r.left) / r.width * 100));
  const xs = Array.isArray(d.xs) && d.xs.length === n ? d.xs : d.t.map((_, k) => n > 1 ? k / (n - 1) * 100 : 0);
  let i = 0, bd = 1e9; for (let k = 0; k < n; k++){ const dx = Math.abs(xs[k] - targetX); if (dx < bd){ bd = dx; i = k; } }
  cur.hidden = false;
  const present = (html, xpx, ypx) => {
    xline.style.left = xpx + "px";
    if (readout){ if (tip) tip.hidden = true; readout.classList.add("hovering"); const hov = readout.querySelector(".eqc-hov"); if (hov){ hov.innerHTML = html; hov.hidden = false; } }
    else if (tip){ tip.innerHTML = html; tip.hidden = false; placeChartTip(tip, r, xpx, ypx); }
  };
  if (d.mode === "m"){                                           // All view: one % line per account
    if (dotEl) dotEl.style.display = "none";
    const dt = isNum(d.t[i]) ? fmtDT(d.t[i]) : "";
    let html = dt ? `<div class="ct-t">${esc(dt)}</div>` : "";
    d.series.forEach(s => { const p = s.p[i]; html += `<div class="ct-kv"><span><i class="ct-sw" style="background:${s.c}"></i>${esc(s.n)}</span><b class="${p < 0 ? "down" : p > 0 ? "up" : ""}">${pctStr(p)} · ${fmtUsd(s.u[i])}</b></div>`; });
    present(html, xs[i] / 100 * r.width, r.height / 2);
    return;
  }
  if (d.mode === "s"){                                           // one real account, two scales + dots
    if (dotEl) dotEl.style.display = "";
    let best = null, bestdx = 1e9; const curx = clientX - r.left;
    (d.dots || []).forEach(dd => { const dx = Math.abs(dd.x / 100 * r.width - curx); if (dx < bestdx){ bestdx = dx; best = dd; } });
    if (best && bestdx <= 16){                                   // snap to the nearest trade dot
      const xpx = best.x / 100 * r.width, ypx = best.y / 100 * r.height;
      dotEl.className = "hchart-dot " + (best.win ? "up" : "down"); dotEl.style.left = xpx + "px"; dotEl.style.top = ypx + "px";
      present(dotTipHTML(best), xpx, ypx);
      return;
    }
    const xpx = xs[i] / 100 * r.width, ypx = Math.max(1, Math.min(r.height - 1, (1 - (d.v[i] - d.min) / span) * r.height));
    dotEl.className = "hchart-dot " + (d.v[i] >= d.start ? "up" : "down"); dotEl.style.left = xpx + "px"; dotEl.style.top = ypx + "px";
    const dt = isNum(d.t[i]) ? fmtDT(d.t[i]) : "", pl = d.v[i] - d.start;
    let html = (dt ? `<div class="ct-t">${esc(dt)}</div>` : "")
      + `<div class="ct-kv"><span>Value</span><b>${fmtUsd(d.v[i])}</b></div>`
      + `<div class="ct-kv"><span>P&L</span><b class="${pl < 0 ? "down" : pl > 0 ? "up" : ""}">${pnlLbl(pl)}</b></div>`;
    if (d.floor != null){ const df = d.v[i] - d.floor; html += `<div class="ct-kv"><span>${df >= 0 ? "Above floor" : "Below floor"}</span><b class="${df >= 0 ? "" : "down"}">${fmtUsd(Math.abs(df))}</b></div>`; }
    present(html, xpx, ypx);
    return;
  }
  // ---- sparklines (the generic line chart; no readout row, so always the floating tip) ----
  const xpx = xs[i] / 100 * r.width, ypx = Math.max(1, Math.min(r.height - 1, (1 - (d.v[i] - d.min) / span) * r.height));
  if (dotEl) dotEl.style.display = "";
  xline.style.left = xpx + "px";
  dotEl.className = "hchart-dot " + (d.up ? "up" : "down"); dotEl.style.left = xpx + "px"; dotEl.style.top = ypx + "px";
  if (!tip) return;
  const fmt = v => d.unit === "pct" ? pctStr(v) : d.unit === "usdplain" ? fmtUsd(v) : fmtUsdS(v);
  const dt = isNum(d.t[i]) ? fmtDT(d.t[i]) : "";
  let html = (dt ? `<div class="ct-t">${esc(dt)}</div>` : "") + `<div class="ct-kv"><span>${esc(d.label)}</span><b>${fmt(d.v[i])}</b></div>`;
  if (d.floor != null){ const df = d.v[i] - d.floor; html += `<div class="ct-kv"><span>${df >= 0 ? "Above floor" : "Below floor"}</span><b class="${df >= 0 ? "" : "down"}">${fmtUsd(Math.abs(df))}</b></div>`; }
  tip.innerHTML = html; tip.hidden = false; placeChartTip(tip, r, xpx, ypx);
}
if (typeof document !== "undefined" && document.addEventListener && typeof addEventListener === "function"){
  document.addEventListener("pointermove", e => {
    const wrap = e.target.closest && e.target.closest(".hchart[data-chart]");
    if (wrap) showChartCursor(wrap, e.clientX); else hideChartCursor();
  });
  document.addEventListener("pointerdown", e => {
    const wrap = e.target.closest && e.target.closest(".hchart[data-chart]"); if (wrap) showChartCursor(wrap, e.clientX);
  });
  document.addEventListener("pointerup", e => { if (e.pointerType !== "mouse") hideChartCursor(); });
  document.addEventListener("pointercancel", hideChartCursor);
  addEventListener("scroll", hideChartCursor, true);
  addEventListener("resize", hideChartCursor);
}
function equityPanel(h, pos, paper){
  const range = DV.eqRange || "all";
  const ser = paper ? paperEquity() : realEquity(pos);
  // the risk stats (worst case / room left / past floor) are a real-account idea; paper has no floor
  const stat = (k, v, cls) => `<div class="rk2-st"><span class="rk2-k">${k}</span><span class="rk2-v ${cls || ""}">${v}</span></div>`;
  // the worst case / loss floor / past floor stats are a single-account idea: they are honest only when
  // the scope is one floored venue. In the "All" view with two or more floored venues they would be a
  // sum across venues (one venue's room cannot cover another's loss), so they are dropped there and the
  // per-venue breach alert and the Limits-card rows carry the story instead.
  const realFloored = paper ? [] : gvConns().filter(x => stakesTag(x).cls !== "t-paper").map(x => venueStats(x, pos)).filter(v => v.room != null);
  const summedScope = !paper && DV.gv === "all" && realFloored.length >= 2;
  let statsRow = "";
  if (!paper && !summedScope){
    // worst case / loss floor / past floor (room left already shows as a headline stat, so it is not
    // repeated here)
    const atRisk = h.atRisk, room = h.roomToFloor, over = room != null && atRisk > room;
    // the loss-floor figure must match the room: use the floor that produced it (h.floor), not the
    // chart series' own floor, which is null on an estimate even when a floor exists. When the room is
    // the venue's own limit rather than a user floor, say so instead of a dollar figure.
    const floor = h.floor != null ? h.floor : ser.floor;
    const floorStat = floor != null ? stat("loss floor", floorUsd(floor), "")
      : (isNum(h.venueRoom) ? stat("loss floor", "venue limit", "") : stat("loss floor", "none", "na"));
    const stats = room == null
      // a worst case is always a loss (every open stop hits), so it reads as a toned negative even when
      // there is no floor to measure it against; only "past floor" is n/a without a floor
      ? stat("worst case", fmtUsdS(-atRisk), atRisk > 0 ? "down" : "") + floorStat + stat("past floor", "n/a", "na")
      : over
        ? stat("worst case", fmtUsdS(-atRisk), "down") + floorStat + stat("past floor", fmtUsd(atRisk - room), "down")
        : stat("worst case", fmtUsdS(-atRisk), "") + floorStat + stat("past floor", "none", "na");
    statsRow = `<div class="rk2-stats ${over ? "over" : ""}">${stats}</div>`;
  } else if (paper){
    // paper has no loss floor; the same three slots carry the spread of the tracks and the portfolio's
    // worst drawdown (from the same equity series), so the card is the same height as a real account
    const ms = (D.paper || []).map(t => t.metrics || {});
    const rets = ms.map(m => m.return_pct).filter(isNum);
    const best = rets.length ? Math.max(...rets) : null, worst = rets.length ? Math.min(...rets) : null;
    // worst drop is the drawdown of the plotted account series, so it cannot disagree with the line
    let peak = -Infinity, mdd = 0;
    (ser.points || []).forEach(p => { if (p.eq > peak) peak = p.eq; if (peak > 0) mdd = Math.max(mdd, (peak - p.eq) / peak * 100); });
    const drop = (ser.points && ser.points.length) ? mdd : null;
    statsRow = `<div class="rk2-stats">${
      stat("best track", best != null ? fmtPct(best, 1) : "n/a", best != null ? (best >= 0 ? "good" : "down") : "na") +
      stat("worst track", worst != null ? fmtPct(worst, 1) : "n/a", worst != null ? (worst < 0 ? "down" : "") : "na") +
      stat("worst drop", drop != null ? "−" + drop.toFixed(1) + "%" : "n/a", drop != null ? "down" : "na")}</div>`;
  }
  const ranges = `<div class="eq-ranges">${[["1d", "1D"], ["1w", "1W"], ["1m", "1M"], ["all", "All"]].map(([k, l]) => `<button class="eq-range${range === k ? " on" : ""}" type="button" data-eqrange="${k}" aria-pressed="${range === k}">${l}</button>`).join("")}</div>`;
  // pick the chart: paper keeps one total line; All with >= 2 live accounts shows one % line per
  // account; otherwise one real account on two scales with trade dots
  let c;
  if (paper){
    const S = {pts: ser.points || [], start: ser.baseline, floor: null, value: ser.end, dots: []};
    c = eqSingleChart(S, range, true);
  } else {
    const live = gvConns().filter(x => stakesTag(x).cls !== "t-paper").map(x => venueStats(x, pos)).filter(v => v.haveBase);
    if (DV.gv === "all" && live.length >= 2) c = eqMultiChart(live, pos, range);
    else c = eqSingleChart(eqSingleSeries(ser.baseline, ser.floor, h ? h.value : null, ser.openPnl, scopeCloses()), range, false);
  }
  // no chart heading (the headline already labels it). The range switch rides the sub-stat row; the
  // legend row is always present (empty for one account) so the card is the same height in every mode
  // and carries the inline hover readout on phones.
  return `<div class="d3-eq">
    <div class="eqc-top">${statsRow}${ranges}</div>
    <div class="eqc-body">
      <div class="eqc-read"><div class="eqc-leg">${c.legend}</div><div class="eqc-hov" hidden></div></div>
      <div class="eq-chart">${c.plot}</div></div></div>`;
}
/* The open-positions panel beside the account overview: a tab per connection that has a
   position (with its count), and a row per position sorted nearest its stop first. Each row
   shows the market and side, the strategy, live P&L, how close it is to its stop and the
   dollars at risk; entry, stop, target and age are on hover. Real data only. */
/* A connection name to the venue (brand) label it belongs to, for tables and labels. Routes through
   venueLabel() so the name is title-cased the same way everywhere (the chart legend, the hero header,
   the venue selector and these tables), never a raw lowercase exchange like "binance" next to
   "Fortell". When no connection is found, the bare name is title-cased the same way. */
function venueTabName(v){
  const c = conns().find(x => x.name === v);
  if (c) return venueLabel(c);
  const raw = String(v || "");
  return /[A-Z]/.test(raw) ? raw : raw.replace(/\b\w/g, m => m.toUpperCase());
}
function positionsPanel(pos){
  // the positions follow the global venue selector; this card has no venue selector of its own
  if (!pos.length) return `<div class="d3-pospanel"><div class="pp-h">Open positions</div>${emptyState(EMPTY_ICONS.pos, "No open positions", "Nothing is at risk in this scope right now.", {goto: "activity", label: "Recent activity →"})}</div>`;
  const shown = pos.slice().sort((a, b) => (a.distPct ?? 1e9) - (b.distPct ?? 1e9));
  // a bottom fade hints there is more, and the footer link opens the full table, so the list never
  // ends on a half-cut row (item 2)
  // the card is a compact preview; "Show all" opens the Positions page on the Open positions tab (item D)
  return `<div class="d3-pospanel"><div class="pp-h">Open positions<span class="pp-ct">${pos.length}</span></div>
    <div class="pp-rows">${shown.map(posPanelRow).join("")}</div>
    <a class="pp-all" href="#positions/open">Show all ${pos.length} ${CHEV_ICON}</a></div>`;
}
// the Open positions tab on the Positions page reuses these rows (market, side, strategy, venue,
// entry, now, stop, to-stop, risk, P&L, age), with data-label so they stack into cards on mobile
function modalRows(pos){
  const shown = pos.slice().sort((a, b) => (a.distPct ?? 1e9) - (b.distPct ?? 1e9));
  return shown.map(p => {
    const near = isNum(p.distPct) && p.distPct <= 1.5, mid = isNum(p.distPct) && p.distPct <= 7;
    const prox = isNum(p.distPct) ? clamp(100 - Math.min(p.distPct, 10) / 10 * 100) : 0;
    return `<tr${DV.hilite && p.symbol === DV.hilite ? ' class="hl"' : ""}>
      <td class="pm-mkt" data-label="Market">${esc(shortSym(p.symbol))}</td>
      <td data-label="Side"><span class="pp-side ${p.side === "short" ? "s" : "l"}">${esc(p.side || "")}</span>${fillUnknownTag(p)}</td>
      <td data-label="Strategy"><a class="pm-strat" href="${stratHref(p.strategy, p.symbol)}">${esc(p.strategy)}</a></td>
      <td class="mut" data-label="Venue">${esc(venueTabName(p.connection || "") || "n/a")}</td>
      <td class="num" data-label="Entry">${isNum(p.entry) ? fmtP(p.entry) : "n/a"}</td>
      <td class="num" data-label="Now">${isNum(p.price) ? fmtP(p.price) : "n/a"}</td>
      <td class="num" data-label="Stop">${isNum(p.stop) ? fmtP(p.stop) : "n/a"}</td>
      <td class="pm-stopc" data-label="To stop"><div class="pp-bar ${near ? "down" : mid ? "warn" : "ok"}"><i style="width:${prox.toFixed(0)}%"></i></div><span class="pm-dist">${isNum(p.distPct) ? p.distPct.toFixed(1) + "%" : "n/a"}</span></td>
      <td class="num" data-label="Risk">${isNum(p.riskUsd) ? fmtUsd(p.riskUsd) : "n/a"}</td>
      <td class="num ${toneOf(p.openPnl)}" data-label="P&L">${isNum(p.openPnl) ? fmtUsdS(p.openPnl) : "n/a"}</td>
      <td class="num mut pm-age" data-label="Age">${p.openedAt ? ago(p.openedAt) : "n/a"}</td></tr>`;
  }).join("");
}
/* A data tick re-renders #deskv3 through paintDesk, which replaces the overview positions panel
   in place. The full Positions page lives in #v-positions; when it is the open view we refresh it
   from the same tick so its tables show live P&L. (item D: the old body-level expand modal is gone;
   "Show all" now routes to the Positions page.) */
export function repaintPositions(){
  if (typeof document === "undefined") return;
  const pos = scopedPositions();
  const el1 = document.querySelector(".d3-pospanel");
  if (el1){ const t = document.createElement("div"); t.innerHTML = positionsPanel(pos);
    if (t.firstElementChild) el1.replaceWith(t.firstElementChild); }
  const pv = document.getElementById("v-positions");
  if (pv && !pv.hidden) paintPositions();
}
/* A position whose entry order's outcome was unknown: tracked as open, but the venue has not shown it
   yet, so its entry and size are only what was asked for. A short tag in the side badge's style. */
const fillUnknownTag = p => p && p.provisional ? `<span class="pp-side u" title="Not yet seen at the venue. Entry and size are as asked.">fill unknown</span>` : "";
function posPanelRow(p){
  const near = isNum(p.distPct) && p.distPct <= 1.5, mid = isNum(p.distPct) && p.distPct <= 7;
  const barCls = near ? "down" : mid ? "warn" : "ok";
  const prox = isNum(p.distPct) ? clamp(100 - Math.min(p.distPct, 10) / 10 * 100) : 0;
  // the venue rides on the strategy line so two otherwise-identical positions on different
  // venues (same market, side, strategy) are never mistaken for one duplicated row (item h)
  const ven = p.connection ? venueTabName(p.connection) : "";
  const title = [isNum(p.entry) ? `entry ${fmtP(p.entry)}` : "", isNum(p.stop) ? `stop ${fmtP(p.stop)}` : "",
                 isNum(p.target) ? `target ${fmtP(p.target)}` : "", ven ? `on ${ven}` : "",
                 p.openedAt ? `opened ${ago(p.openedAt)}` : ""].filter(Boolean).join(" · ");
  const dist = isNum(p.distPct) ? `${p.distPct.toFixed(1)}%` : "";
  return `<div class="pp-row" title="${esc(title)}">
    <div class="pp-mkt"><span class="pp-sym">${esc(shortSym(p.symbol))}</span><span class="pp-side ${p.side === "short" ? "s" : "l"}">${esc(p.side || "")}</span>${fillUnknownTag(p)}<span class="pp-strat">${esc(p.strategy)}${ven ? ` · ${esc(ven)}` : ""}</span></div>
    <div class="pp-stop" title="${dist ? dist + " to stop" : "no stop distance"}"><div class="pp-bar ${barCls}"><i style="width:${prox.toFixed(0)}%"></i></div><span class="pp-dist">${dist || "n/a"}</span></div>
    <div class="pp-rt"><span class="pp-pnl ${toneOf(p.openPnl)}">${isNum(p.openPnl) ? fmtUsdS(p.openPnl) : "n/a"}</span>${isNum(p.riskUsd) ? `<span class="pp-risk">${fmtUsd(p.riskUsd)}</span>` : ""}</div></div>`;
}

/* ── the pipeline header (real counts; filters the cards) ──────────────────── */
function liveStrategies(){ return [...new Set((D.deps || []).filter(d => (d.trading_on || []).length).map(d => d.strategy))]; }
function pipeline(pos){
  const stages = (D.stages || []).filter(s => s.runs > 0 || s.stage !== "describe");
  const nIdea = stages.length, nCode = stages.filter(s => s.built).length;
  // the Describe step counts EVERY strategy the agent wrote (not the backtest-filtered set), so the
  // tile, its hover and the Describe section all agree
  const nDesc = (D.stages || []).length, nDescCode = (D.stages || []).filter(s => s.built).length;
  // the tile counts the SAME run each card shows (stageState picks it), not latest_run, so the
  // "N passed" tile, the Backtest tab's hint and the per-card verdict badges always agree
  const bt = stages.filter(s => s.latest_run);
  const nBt = bt.length, nPass = bt.map(s => stageState(s, pos)).filter(st => st.btPass).length, nFail = nBt - nPass;
  const nRunning = stages.filter(s => s.running).length;   // backtests in progress right now
  // Paper counts the same unit as the other tiles: DISTINCT strategies on paper, not strategy x market
  // tracks (which read a different, larger number than Describe/Backtest/Live). Each strategy is placed
  // in one group, its most-concerning track (drift beats proving beats ready), so the tile still equals
  // the sum of its hover rows.
  const paper = (D.paper || []).map(paperModel);
  const RANK = {drift: 3, proving: 2, ready: 1};
  const perStrat = {};
  paper.forEach(r => { const cur = perStrat[r.strategy]; if (!cur || (RANK[r.group] || 0) > (RANK[cur] || 0)) perStrat[r.strategy] = r.group; });
  const pGroups = Object.values(perStrat), nPaper = pGroups.length;
  const pReady = pGroups.filter(g => g === "ready").length, pDrift = pGroups.filter(g => g === "drift").length, pProv = pGroups.filter(g => g === "proving").length;
  // live: how many need attention, how many are a calm skip, the rest healthy. The tile counts
  // DISTINCT live strategies, which is exactly Healthy + Needs attention + Skipped (item 11).
  const liveStrats = liveStrategies();
  let lAttn = 0, lSkip = 0;
  liveStrats.forEach(strat => {
    const mine = pos.filter(p => p.strategy === strat);
    const nearest = mine.reduce((m, p) => (isNum(p.distPct) && (m == null || p.distPct < m) ? p.distPct : m), null);
    const refusal = recentRefusal(strat), skip = refusal ? calmSkip(refusal) : null;
    if ((isNum(nearest) && nearest <= 1.5) || (!!refusal && !skip)) lAttn++;
    else if (skip) lSkip++;
  });
  const inTrade = pos.length, lHealthy = Math.max(0, liveStrats.length - lAttn - lSkip);
  const SCLS = {green: "good", amber: "warn", red: "bad"};
  // Each tile's status word says what its colour means for THAT stage (never a generic "healthy" /
  // "check" / "empty"). Describe shows no word when every idea has code (a neutral ring); otherwise
  // "needs code". The tile's number is still exactly the sum of its hover rows.
  const nLive = liveStrats.length, nNoCode = nDesc - nDescCode;
  const nRuleOff = firedStrategies().filter(x => !liveStrats.includes(x)).length;
  const tiles = [
    {k: "idea", lab: "Describe", c: nDesc, sub: nDesc ? `${nDescCode} with code` : "tell your agent",
     status: nDesc === 0 ? "grey" : nNoCode ? "amber" : "neutral", word: nNoCode ? "needs code" : "",
     kv: [["With code", nDescCode], ["No code yet", nNoCode]]},
    {k: "backtest", lab: "Backtest", c: nBt, sub: nRunning ? `${nRunning} running now` : nBt ? `${nBt} tested · ${nPass} passed` : "none tested",
     status: nBt === 0 && !nRunning ? "grey" : nFail ? "amber" : "green", word: nBt === 0 && !nRunning ? "" : nFail ? "some failed" : "all passed",
     kv: [["Passed", nPass], ["Failed", nFail]]},
    {k: "paper", lab: "Paper", c: paperReady() ? nPaper : "–", sub: !paperReady() ? "loading…" : nPaper ? `${pReady} ready` : "none on paper",
     status: !paperReady() || nPaper === 0 ? "grey" : pDrift ? "amber" : "green", word: !paperReady() || nPaper === 0 ? "" : pDrift ? "needs a look" : "ready",
     kv: paperReady() ? [["Ready", pReady], ["Needs a look", pDrift], ["Proving", pProv]] : [["Status", "still loading"]]},
    // the count stays what is switched on; a strategy its own rule switched off is named in the small line
    {k: "live", lab: "Live", c: nLive, sub: `${inTrade} position${inTrade === 1 ? "" : "s"} open${nRuleOff ? ` · ${nRuleOff} switched off by your rule` : ""}`,
     status: nLive === 0 ? "grey" : lAttn ? "red" : lSkip ? "amber" : "green", word: nLive === 0 ? "" : lAttn ? "needs attention" : lSkip ? "skipped" : "running",
     kv: [["Healthy", lHealthy], ["Needs attention", lAttn], ["Skipped", lSkip]]},
  ];
  return `<div class="d3-pipe">${tiles.map((t, i) => `
    <button class="d3-pstep has-tip${i >= 2 ? " tip-r" : ""} ${DV.stageFilter === t.k ? "on" : ""}" data-stage="${t.k}" aria-pressed="${DV.stageFilter === t.k}">
      <span class="pk"><span class="ring s-${t.status}"></span>${t.lab}</span>
      <span class="pc">${t.c}</span><span class="ps">${esc(t.sub)}</span>
      ${tipHTML("", {title: t.lab, status: t.word, statusCls: SCLS[t.status] || "", kv: t.kv.map(([k, v]) => [k, String(v)])})}
    </button>`).join("")}</div>`;
}

/* ── the journey track on a card: real stage state per strategy×market set ─── */
/* ── the journey track: four labelled steps, coloured by outcome ──────────── */
function paperClass(t){
  const m = t.metrics || {}, ready = t.readiness && t.readiness.ready;
  const ret = isNum(m.return_pct) ? m.return_pct : null;
  const exp = expectedFor(t.strategy, t.symbol);
  const pw = isNum(m.win_rate) ? m.win_rate * 100 : null, ew = exp && isNum(exp.win_rate) ? exp.win_rate * 100 : null;
  if (ready) return "ready";
  if (ret != null && ret < 0) return "under";
  if (pw != null && ew != null && (ew - pw) >= 15) return "drift";
  return "track";
}
/** Real stage state for one strategy: which of Idea/Backtest/Paper/Live it has reached, each
 *  step's outcome (good/warn/bad, or "" when not reached), a one-line fact for the tooltip,
 *  the furthest step reached, the best saved run, and the plain next step. Real data only. */
const bps = n => String(+n || 0);
const bestRunOf = list => list.length ? list.slice().sort((a, b) =>
  (costed(b) - costed(a)) || ((b.verdict === "pass") - (a.verdict === "pass")) || (((b.metrics || {}).sharpe ?? -99) - ((a.metrics || {}).sharpe ?? -99)))[0] : null;
/** The one quiet line a card shows under its numbers: which saved run the figures come from, and
 *  whether that run charged costs. Full detail lives in the card's hover. `runsAll` is the saved
 *  runs for the strategy (the newest has the highest n); `btRun` is the run the card actually shows,
 *  so the number, the sparkline, the verdict and this line always name the same run. */
function runInfo(btRun, runsAll){
  if (!btRun) return null;
  const saved = (runsAll || []).filter(r => isNum(r.n));
  const tries = saved.length;
  const newestN = tries ? Math.max(...saved.map(r => r.n)) : null;
  const isLatest = !isNum(btRun.n) || btRun.n === newestN || tries <= 1;
  let which;
  if (isLatest){
    which = "Latest try";
  } else {
    const rank = saved.filter(r => r.n <= btRun.n).length;
    which = `Try ${rank} of ${tries}` + (costed(btRun) ? " · best with costs" : "");
  }
  const c = btRun.costs;
  let cost, amber = false;
  if (costed(btRun)) cost = `costs ${bps(c.fee_bps)} + ${bps(c.slippage_bps)} bps`;
  else if (c){ cost = "no costs charged"; amber = true; }
  else cost = "costs not recorded";
  return {which, cost, amber};
}
/** The saved run a picked run refers to, matched by run number, or by start time when the number
 *  is missing. A normalised latest_run carries neither, and mirrors the newest saved run, so it
 *  resolves to that. This gives the shown run a real number and its own equity curve, so the line
 *  and the sparkline never borrow another run's. */
function resolveRun(run, runsAll){
  if (!run) return null;
  const saved = runsAll || [];
  if (isNum(run.n)) return saved.find(r => r.n === run.n) || run;
  if (isNum(run.started_at)) return saved.find(r => r.started_at === run.started_at) || run;
  return saved.length ? saved.reduce((a, b) => ((b.n || 0) > (a.n || 0) ? b : a)) : run;
}
const upper = x => String(x || "").toUpperCase();
/** The connections a strategy is live on: one entry per distinct venue it is switched on at,
 *  with the connection object, its approval mode and the markets it covers. Real data only. */
function liveConns(strat){
  const out = new Map();
  (D.deps || []).filter(d => d.strategy === strat && (d.trading_on || []).length).forEach(d =>
    (d.live || []).filter(l => (d.trading_on || []).includes(l.venue)).forEach(l => {
      const e = out.get(l.venue) || {venue: l.venue, approval: l.approval, c: conns().find(x => x.name === l.venue), markets: []};
      e.markets.push(d.symbol); out.set(l.venue, e);
    }));
  return [...out.values()];
}
const modeWord = a => a === "auto" ? "Auto" : a === "ask" ? "Ask" : "Off";
/* A short plain summary of where a strategy trades, for the Live step's hover fact. */
function liveConnSummary(strat){
  const cs = liveConns(strat);
  if (!cs.length) return "";
  if (cs.length > 1) return `${cs.length} connections`;
  const e = cs[0], tag = e.c ? stakesTag(e.c) : null;
  return `${e.c ? accountLabel(e.c) : e.venue} · ${modeWord(e.approval)}${tag ? " · " + tag.word : ""}`;
}
/** Real stage state for one strategy, market-aware. Which of Idea/Backtest/Paper/Live it has
 *  reached, each step's outcome (good/warn/bad, "" when not reached), its status word and a
 *  one-line fact, the furthest step reached, the run the backtest reads from (preferring a run
 *  on a market it actually trades), whether a later step was reached out of order, and the plain
 *  next step. Real data only. */
function stageState(s, pos){
  const strat = s.strategy, lr = s.latest_run;
  const runsAll = ((D.runs || {}).runs || []).filter(r => r.strategy === strat && r.metrics);
  const cs = liveConns(strat), liveOn = cs.length > 0;
  const liveMkts = new Set((D.deps || []).filter(d => d.strategy === strat && (d.trading_on || []).length).map(d => upper(d.symbol)));
  // one run per card. The pool is the stage's latest_run (it carries the verdict reason) plus the
  // saved runs; latest_run leads so a tie favours the entry that has the reason text. Prefer a run
  // on a market the strategy actually trades, else the best run overall. Numbers, verdict and reason
  // all read from this one run, so a card can never mix two.
  const lrNorm = lr ? {metrics: lr.metrics, symbols: lr.symbols, timeframe: lr.timeframe, verdict: lr.verdict, says: lr.says, costs: lr.costs} : null;
  const pool = lrNorm ? [lrNorm, ...runsAll] : runsAll;
  const onMkt = pool.filter(r => (r.symbols || []).some(x => liveMkts.has(upper(x))));
  const btRun = bestRunOf(onMkt) || bestRunOf(pool);
  const shown = resolveRun(btRun, runsAll);   // the saved run behind btRun: real number and own curve
  const hasBt = !!btRun;
  const ri = runInfo(shown, runsAll);     // which run the card shows, and whether it charged costs
  const btPass = !!btRun && btRun.verdict === "pass";
  const btSyms = ((btRun && btRun.symbols) || []).filter(Boolean);
  const btOnMkt = liveMkts.size === 0 || btSyms.some(x => liveMkts.has(upper(x)));
  const best = btRun;
  // honesty: the card shows the best run, which may be an older, rosier one. If the NEWEST run
  // failed while the shown run passed, say so, so a clean "Passed" never hides a failed latest.
  const newest = runsAll.length ? runsAll.reduce((a, b) => ((b.n || 0) > (a.n || 0) ? b : a)) : lr;
  const latestFail = (newest && newest.verdict === "fail" && btPass)
    ? {ret: (newest.metrics || {}).return_pct, bars: newest.bars, n: newest.n} : null;
  const tracks = (D.paper || []).filter(t => t.strategy === strat);
  const mine = (pos || []).filter(p => p.strategy === strat);
  const refusal = recentRefusal(strat);
  const nearest = mine.reduce((m, p) => (isNum(p.distPct) && (m == null || p.distPct < m) ? p.distPct : m), null);
  const nm = (s.markets || []).length;
  // idea
  const ideaStatus = s.built ? "code written" : "described";
  const ideaKv = [["Timeframe", s.timeframe || "not set"], ["Markets", nm ? String(nm) : "none"]];
  const ideaNote = s.built ? "" : "No code written yet";
  // backtest, one run, market-aware
  let btOutcome = "", btStatus = "not yet", btKv = [], btNote = "Not back-tested yet";
  if (hasBt){
    btOutcome = btPass ? "good" : "bad"; btStatus = btPass ? "passed" : "failed";
    const m = btRun.metrics || {}, tf = btRun.timeframe || s.timeframe, reason = (btRun.says || [])[0] || "";
    btKv = [["Return", isNum(m.return_pct) ? pctInt(m.return_pct) : null],
            ["Steadiness", isNum(m.sharpe) ? m.sharpe.toFixed(2) : null],
            ["Trades", isNum(m.trades) ? String(m.trades) : null],
            ["Market", btSyms.length ? `${btSyms.slice(0, 2).map(shortSym).join(", ")}${tf ? " " + tf : ""}` : null],
            ["From", ri ? ri.which : null],
            ["Costs", shown.costs ? (costed(shown) ? `${bps(shown.costs.fee_bps)} + ${bps(shown.costs.slippage_bps)} bps${shown.costs.venue ? ` · ${shown.costs.venue}` : shown.costs.assumed ? " · assumed" : ""}` : "none charged") : "not recorded"]];
    btNote = !btPass && reason ? reason : (!btOnMkt && liveMkts.size ? "Tested on another market" : "");
  }
  // paper
  let pOutcome = "", pStatus = "not yet", pKv = [], pNote = "Not on paper yet";
  if (tracks.length){
    const cls = tracks.map(paperClass), under = cls.some(c => c === "under"), drift = cls.some(c => c === "drift");
    pOutcome = under || drift ? "warn" : "good";
    pStatus = cls.every(c => c === "ready") ? "ready" : under ? "underperforming" : drift ? "drifting" : "on track";
    const t0 = tracks[0], m = t0.metrics || {}, expRun = expectedRunFor(t0.strategy, t0.symbol), exp = expRun ? expRun.metrics : null;
    const pw = isNum(m.win_rate) ? Math.round(m.win_rate * 100) : null, ew = exp && isNum(exp.win_rate) ? Math.round(exp.win_rate * 100) : null;
    pKv = [["Days", isNum(t0.days) ? String(t0.days) : null], ["Trades", isNum(t0.trades) ? String(t0.trades) : null],
           ["Return", isNum(m.return_pct) ? fmtPct(m.return_pct, 1) : null],
           ["Win rate", pw != null ? `${pw}%${ew != null ? ` vs ${ew}% exp` : ""}` : null],
           ["Compared with", comparedWith(expRun)]];
    pNote = drift ? "Win rate below the backtest" : under ? "Losing on paper so far" : "";
  }
  // live
  let lOutcome = "", lStatus = "not yet", lKv = [], lNote = "Not trading live";
  const skip = refusal ? calmSkip(refusal) : null;       // a full book or a held market is calm, not a fault
  // "in a trade" only: the nearest-stop distance already shows on the card's "$X at risk · Y% to
  // nearest stop" sub-line, so it is not repeated here (review step 4, Desk)
  const liveState = !liveOn ? "" : mine.length ? "in a trade"
    : skip ? `skipped · ${skipReason(refusal, skip)}`
    : refusal ? `refused ${ago((refusal.at || 0) * 1000)}: ${friendlyError(refusal)}`
    : "watching for a signal";
  if (liveOn){
    const attn = (isNum(nearest) && nearest <= 1.5) || (!!refusal && !skip);
    lOutcome = attn ? "bad" : "good";
    lStatus = attn ? "needs attention" : mine.length ? "in a trade" : skip ? "skipped" : "waiting";
    lKv = [["State", mine.length ? "in a trade" : skip ? "skipped" : refusal ? "order refused" : "watching"],
           ["Nearest stop", isNum(nearest) ? `${nearest.toFixed(1)}% away` : null],
           ["Venue", liveConnSummary(strat) || null]];
    lNote = skip ? skipReason(refusal, skip) : (refusal && !skip ? friendlyError(refusal) : "");
  }
  // out of order: live or on paper, yet the backtest it has on record did not pass
  const outOfOrder = (liveOn || tracks.length) && hasBt && !btPass ? (liveOn ? "live" : "paper") : "";
  const cur = liveOn ? "live" : tracks.length ? "paper" : hasBt ? "backtest" : "idea";
  const steps = [
    {label: "Idea", outcome: "good", cur: cur === "idea", status: ideaStatus, kv: ideaKv, note: ideaNote},
    {label: "Backtest", outcome: hasBt ? btOutcome : "", cur: cur === "backtest", status: btStatus, kv: btKv, note: btNote},
    {label: "Paper", outcome: tracks.length ? pOutcome : "", cur: cur === "paper", status: pStatus, kv: pKv, note: pNote},
    {label: "Live", outcome: liveOn ? lOutcome : "", cur: cur === "live", status: lStatus, kv: lKv, note: lNote},
  ];
  if (outOfOrder === "live") steps[3].note = "No passing backtest on record";
  else if (outOfOrder === "paper") steps[2].note = "No passing backtest on record";
  let next;
  if (liveOn) next = liveState;
  else if (!s.built) next = "next: ask your agent to write the code";
  else if (!hasBt) next = "next: back-test it";
  else if (!btPass) next = "next: get it passing your rules";
  else if (!tracks.length) next = "next: try it on paper";
  else next = tracks.some(t => t.readiness && t.readiness.ready) ? "next: take it live" : "next: let paper prove it";
  // the equity curve for the card's sparkline: the SHOWN run's own curve, or no line at all. It is
  // never borrowed from another run, so the line and the headline always describe one run.
  const btCurve = (shown && shown.equity_curve) || null;
  return {steps, next, best, btRun, btCurve, btPass, btOnMkt, hasBt, runInfo: ri, outOfOrder, latestFail, cs, lr, tracks, liveOn, mine, refusal, nearest};
}
let gpopN = 0;
/** One shared, structured hover card used everywhere. A title line with a status pill, a compact
 *  key/value grid, at most one short note, and an optional "next" line. No run-on prose. Give an
 *  id to tie it to an element's aria-describedby. */
function tipHTML(id, {title, status, statusCls, kv, note, next} = {}){
  const rows = (kv || []).filter(r => r && r[1] != null && r[1] !== "")
    .map(([k, v]) => `<span class="tip-k">${esc(k)}</span><span class="tip-v">${esc(String(v))}</span>`).join("");
  return `<span class="htip"${id ? ` id="${id}"` : ""} role="tooltip">`
    + (title ? `<span class="tip-h">${esc(title)}${status ? ` <b class="s-${statusCls || "none"}">${esc(status)}</b>` : ""}</span>` : "")
    + (rows ? `<span class="tip-kv">${rows}</span>` : "")
    + (note ? `<span class="tip-note">${esc(note)}</span>` : "")
    + (next ? `<span class="tip-next">${esc(next)}</span>` : "")
    + `</span>`;
}
/** The four-step track. Each step is keyboard-focusable and carries the shared hover card. */
function journeyTrack(steps, next){
  return `<div class="gtrack2">${steps.map((st, i) => {
    const id = "gpop" + (++gpopN);
    return `<div class="gstep ${st.outcome}${st.cur ? " cur" : ""} has-tip${i >= 2 ? " tip-r" : ""}" tabindex="0" aria-describedby="${id}"
        aria-label="${esc(st.label)}, ${esc(st.status || "")}">
      <span class="bar"></span>
      ${tipHTML(id, {title: st.label, status: st.status, statusCls: st.outcome, kv: st.kv, note: st.note, next})}</div>`;
  }).join("")}</div>`;
}
const gnext = n => n ? `<div class="gnext">${esc(n)}</div>` : "";

/* ── the stages: a card per strategy, real numbers, a meaningful journey ───── */
/* item 7: one structured empty state everywhere: a centred small icon, a short title, one muted line,
   and an action link where one makes sense. */
const EMPTY_ICONS = {
  pos: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="5" rx="1.5"/><rect x="3" y="13" width="12" height="5" rx="1.5"/></svg>',
  feed: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12h4l2-6 3 12 2.5-8 1.5 4H21"/></svg>',
  spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.8 6.2L20 11l-6.2 1.8L12 19l-1.8-6.2L4 11l6.2-1.8z"/></svg>',
  cards: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M3.5 9.5h17M9 9.5v10"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4-4"/></svg>',
};
function emptyState(ic, title, line, action){
  const a = action ? `<a class="d3-empty-a" ${action.goto ? `data-goto="${esc(action.goto)}"` : action.view ? `data-view="${esc(action.view)}"` : `href="${esc(action.href || "#")}"`} role="button">${esc(action.label)}</a>` : "";
  return `<div class="d3-empty2"><span class="d3-empty-ic">${ic || EMPTY_ICONS.cards}</span><div class="d3-empty-t">${esc(title)}</div>${line ? `<div class="d3-empty-l">${esc(line)}</div>` : ""}${a}</div>`;
}
function stageEmpty(title, line, action){ return `<div class="d3-stageempty">${emptyState(EMPTY_ICONS.cards, title, line, action)}</div>`; }
function stageHint(txt){ return `<div class="d3-stagehint">${esc(txt)}</div>`; }
function stageContent(pos){
  if (DV.stageFilter === "paper") return paperView();
  if (DV.stageFilter === "backtest") return backtestCards(pos);
  if (DV.stageFilter === "idea") return describeStage();
  return liveCards(pos);
}
/* ── item 6: the first pipeline step is Describe, not an Idea list of library cards. It shows how to
   tell your agent an idea (example prompts you can copy), what happens next, and the ideas you have
   already described (which link to their own pages). Strategy cards live in Backtest/Paper/Live. ── */
const DS_PROMPTS = [
  "Buy ETH when it dips in an uptrend and sell when it recovers.",
  "Short when the 1h RSI is overbought, cover at the 20-period EMA.",
  "Trade a Donchian channel breakout on BTC with a 2 ATR stop.",
  "Mean-revert SOL to its VWAP when it stretches two standard deviations away.",
];
const DS_NEXT = [
  ["Your agent writes the rules", "It turns your words into a strategy with an entry, an exit and a stop."],
  ["It backtests them", "Checked against years of past data. You see a plain pass or fail in Backtest."],
  ["Watch it on paper", "If it passes, it runs on today's prices on paper. No real money yet."],
  ["You take it live", "Ask your agent to take it live and it confirms with you in the chat first. Connecting an exchange and entering its keys stays here in the dashboard."],
];
// the three starter ideas (item 14) reuse the library teaser; a small family-word helper, inlined so
// desk-v3 needs no new import
const DS_FAMWORD = f => String(f || "").replace(/-/g, " ").replace(/\b\w/g, c => c.toUpperCase());
function describeStage(){
  const promptRow = p => `<div class="ds-prompt"><span class="ds-pt">${esc(p)}</span><button class="ds-copy" data-copy="${esc(p)}" title="Copy" aria-label="Copy prompt">${COPY_ICON}</button></div>`;
  // item 14: three starter ideas from the library, each opening its own page (what it does + the exact
  // sentence to give the agent). Same data as the Classic view's "Ideas to start from".
  const seeds = (D.teaser || []).slice(0, 3);
  const seedCard = t => `<button class="ds-seed lc" data-libteaser="${esc(t.slug)}" title="See what ${esc(t.name)} does and the exact words to give your agent">
      ${t.image ? `<span class="ds-seedth"><img src="${esc(t.image)}" alt="" loading="lazy" onerror="this.closest('.ds-seedth')?.classList.add('imgfail');this.remove()"></span>` : `<span class="ds-seedth imgfail"></span>`}
      <span class="ds-seedtx"><span class="ds-seedm">${esc(DS_FAMWORD(t.family))}</span><span class="ds-seednm">${esc(t.name)}</span></span></button>`;
  const seedInner = seeds.length
    ? `<div class="ds-seeds">${seeds.map(seedCard).join("")}</div><p class="ds-seednote">Click one to see what it does and the exact sentence to give your agent.</p>`
    : D.teaser ? `<p class="ds-seednote">The library could not be read. It ships with this repository.</p>`
      : `<p class="ds-seednote">Loading the library…</p>`;
  return `<div class="ds-wrap">
    <div class="ds-intro"><h2>Describe an idea</h2><p>Tell your agent what to trade, in your own words, in the chat (not here). No money is involved until you switch it on.</p></div>
    <div class="ds-cols">
      <div class="ds-card"><div class="ds-ch">Example prompts<span class="ds-chn">copy one and tweak it</span></div>${DS_PROMPTS.map(promptRow).join("")}</div>
      <div class="ds-card"><div class="ds-ch">What happens next</div><ol class="ds-steps">${DS_NEXT.map(([t, d], i) => `<li><span class="ds-sn">${i + 1}</span><div class="ds-sb"><b>${esc(t)}</b><span>${esc(d)}</span></div></li>`).join("")}</ol></div>
    </div>
    <div class="ds-recent"><div class="ds-ch">Ideas to start from<a class="ds-lib" data-view="library" role="button" tabindex="0">See the whole library</a></div>${seedInner}</div>
  </div>`;
}
function liveCards(pos){
  const on = liveStrategies();
  const strats = on.concat(firedStrategies().filter(x => !on.includes(x)));   // switched off by its own rule: still shown, with why
  if (!strats.length) return stageEmpty("No live strategies", "Take a strategy live from its paper track once it has proved itself.");
  const byStrat = {}; (D.stages || []).forEach(s => { byStrat[s.strategy] = s; });
  const sums = strats.map(strat => {
    const s = byStrat[strat] || {strategy: strat};
    const syms = [...new Set((D.deps || []).filter(d => d.strategy === strat && shownLive(d).length).map(d => d.symbol))];
    const mine = pos.filter(p => p.strategy === strat);
    const offBy = !on.includes(strat);   // every venue it traded on, its own rule switched off
    const openPnl = mine.length ? mine.reduce((a, p) => a + (p.openPnl || 0), 0) : null;
    const atRisk = mine.reduce((a, p) => a + (p.riskUsd || 0), 0);
    const nearest = mine.reduce((m, p) => (isNum(p.distPct) && (m == null || p.distPct < m) ? p.distPct : m), null);
    const refusal = recentRefusal(strat);
    const skip = refusal ? calmSkip(refusal) : null;    // a full book or a held market is a calm skip, not a fault
    const attn = (isNum(nearest) && nearest <= 1.5) || (!!refusal && !skip) || (isNum(openPnl) && openPnl < 0 && isNum(nearest) && nearest <= 7);
    return {s, strat, syms, mine, openPnl, atRisk, nearest, refusal, skip, attn, offBy, st: stageState(s, pos)};
  });
  const liveSort = {stop: (a, b) => (a.nearest ?? 1e9) - (b.nearest ?? 1e9), pnl: (a, b) => (b.openPnl || 0) - (a.openPnl || 0),
    risk: (a, b) => (b.atRisk || 0) - (a.atRisk || 0), name: (a, b) => a.strat.localeCompare(b.strat)};
  sums.sort((a, b) => (b.attn - a.attn) || (liveSort[DV.sort.live] || liveSort.stop)(a, b));
  // the "N strategies live · N positions open" line is already in the Desk meta row, so the Live stage
  // does not repeat it (round 5 follow-up); the search/sort toolbar leads straight into the cards.
  return toolbar("live") + `<div class="d3-ggrid">${sums.map(liveCard).join("")}</div>`;
}
/* The venue(s) a live strategy trades on: one chip per connection with the logo, account label,
   Auto/Ask/Off mode, what is at stake, and that connection's own state (its open P&L, or waiting).
   Chips wrap when a strategy runs on more than two connections. */
function liveConnLine(strat, mine){
  const cs = liveConns(strat);
  if (!cs.length) return "";
  return `<div class="gconn${cs.length > 1 ? " multi" : ""}">${cs.map(e => {
    const v = e.c && venueOf(e.c), tag = e.c ? stakesTag(e.c) : null;
    const money = tag ? (tag.cls === "t-real" ? "real" : tag.cls === "t-eval" ? "eval" : "paper") : "";
    const mark = markHTML(v && v.k, (v && v.mark) || (e.c ? exName(e.c) : e.venue).slice(0, 2).toUpperCase());
    const mp = (mine || []).filter(p => p.connection === e.venue), vp = mp.reduce((a, p) => a + (p.openPnl || 0), 0);
    const st = mp.length ? `<span class="gc-st ${toneOf(vp)}">${fmtUsdS(vp)}</span>` : `<span class="gc-st mut">waiting</span>`;
    return `<span class="gc-i">${mark}<span class="gc-nm">${esc(e.c ? accountLabel(e.c) : e.venue)}</span>`
      + `<span class="gc-mode m-${esc(e.approval || "off")}">${modeWord(e.approval)}</span>`
      + (tag ? `<span class="gc-money ${money}">${esc(tag.word)}</span>` : "") + st + `</span>`;
  }).join("")}</div>`;
}
/* ── ported from the classic Live step: the per-strategy, per-exchange Off / Ask / Auto trading-mode
   controls, now reachable in the new UI (a chip on each live card and a card on the live detail page).
   The buttons reuse the existing data-mx / data-mxadd handlers in desk.js, so the behaviour is
   identical: Auto still asks for its explicit confirmation, Off is always allowed, and "Trade it on
   another exchange" adds the connection in Ask. No new defaults are introduced here. ── */
function floorIsSet(){ const l = tr().limits || {}; return l.max_total_loss_usd != null; }
/* ── the switch-off rule the user decided in advance, per live venue (switch_off_status on each live
   row of /api/deployments). Shown, never set here: your agent sets it when the user asks, and only
   the user loosens it. A venue its rule switched off stays in view with the reason, so the user can
   decide to switch it back on. ── */
const firedOf = l => (l && l.approval === "off" && l.switch_off_status && l.switch_off_status.switched_off) || null;
const usd2 = v => `$${Number(v).toFixed(2)}`;
function ruleWords(R){
  return [isNum(R.max_drawdown_usd) && `drawdown ${usd2(R.max_drawdown_usd)}`,
    isNum(R.max_losing_streak) && `${R.max_losing_streak} losses in a row`,
    isNum(R.min_win_rate_pct) && `win rate under ${R.min_win_rate_pct}% after ${R.min_win_rate_after}`].filter(Boolean).join(" · ");
}
function ruleNow(n){
  return [`${n.trades || 0} trade${n.trades === 1 ? "" : "s"}`, isNum(n.drawdown_usd) && `drawdown ${usd2(n.drawdown_usd)}`,
    isNum(n.losing_streak) && `streak ${n.losing_streak}`, isNum(n.win_rate_pct) && `win ${n.win_rate_pct}%`].filter(Boolean).join(" · ");
}
// one venue's rule under its mode switch: the thresholds, then where the count stands or why it fired
function ruleLine2(l){
  const st = l && l.switch_off_status; if (!st) return "";
  const off = firedOf(l);
  const tip = `If crossed: Off here, no new entries. Held positions keep their stop. Set for ${st.source === "config" ? "every live strategy" : "this strategy"}.`;
  return `<div class="mxrule2${off ? " fired" : ""}"><span class="k">Switch-off rule${itip(tip)}</span><span class="v">${esc(ruleWords(st.rule || {}) || "none")}</span>`
    + (off ? `<span class="why">Switched off ${esc(fmtDT((off.at || 0) * 1000))}: ${esc(off.reason || "")}</span>`
      : `<span class="now">now ${esc(ruleNow(st.now || {}))}</span>`) + `</div>`;
}
// the live rows the Live stage shows: every venue switched on, and every one its own rule switched off
const shownLive = d => (d.live || []).filter(l => (d.trading_on || []).includes(l.venue) || firedOf(l));
function firedStrategies(){ return [...new Set((D.deps || []).filter(d => (d.live || []).some(firedOf)).map(d => d.strategy))]; }
/* The rule's state on a live card, in numbers: how far each armed rule is from firing, and which
   venue it switched off and why. Empty when no rule covers the strategy. */
function ruleCardLine(strat){
  const rows = (D.deps || []).filter(d => d.strategy === strat).flatMap(d => (d.live || []).map(l => ({d, l})));
  const fired = rows.filter(x => firedOf(x.l));
  const armed = rows.filter(x => !firedOf(x.l) && (x.d.trading_on || []).includes(x.l.venue) && x.l.switch_off_status && x.l.switch_off_status.rule && Object.keys(x.l.switch_off_status.rule).length);
  const nm = x => { const c = conns().find(y => y.name === x.l.venue); return c ? accountLabel(c) : x.l.venue; };
  const prog = x => { const R = x.l.switch_off_status.rule, n = x.l.switch_off_status.now || {};
    return [isNum(R.max_losing_streak) && `streak ${n.losing_streak || 0} of ${R.max_losing_streak}`,
      isNum(R.max_drawdown_usd) && `drawdown ${usd2(n.drawdown_usd || 0)} of ${usd2(R.max_drawdown_usd)}`,
      isNum(R.min_win_rate_pct) && `win ${isNum(n.win_rate_pct) ? n.win_rate_pct + "%" : "n/a"}, min ${R.min_win_rate_pct}% after ${R.min_win_rate_after}`].filter(Boolean).join(" · "); };
  const many = armed.length + fired.length > 1;
  return fired.map(x => `<div class="grule fired">Switched off on ${esc(nm(x))}: ${esc(firedOf(x.l).reason || "its rule fired")}</div>`).join("")
    + armed.map(x => `<div class="grule">Switch-off rule${many ? ` on ${esc(nm(x))}` : ""}: ${esc(prog(x))}</div>`).join("");
}
function modeSeg(strat, symbol, venue, mode, floorSet){
  return `<span class="mxseg2" role="radiogroup" aria-label="Trading mode for ${esc(strat)} on ${esc(venue)}">${
    ["off", "ask", "auto"].map(m => {
      const on = m === mode, word = m === "off" ? "Off" : m === "ask" ? "Ask" : "Auto";
      const dis = (floorSet || m === "off") ? "" : "disabled";   // Off is always allowed; Ask/Auto need a floor
      return `<button class="mxseg2b${on ? " sel" : ""}${on && m === "auto" ? " auto" : ""}" type="button" role="radio" aria-checked="${on}" ${dis}
        data-mx="${esc(strat)}|${esc(symbol)}|${esc(venue)}" data-mxmode="${m}" aria-label="${word} · ${esc(strat)} on ${esc(venue)}">${word}</button>`;
    }).join("")}</span>`;
}
function modeRow2(strat, symbol, venue, approval, floorSet){
  const c = conns().find(x => x.name === venue), v = c && venueOf(c), tag = c ? stakesTag(c) : {word: "Real money", cls: "t-real"};
  const label = c ? accountLabel(c) : venue, mode = approval || "off";
  return `<div class="mxrow2">
    <span class="mxrow2-id">${markHTML(v && v.k, (v && v.mark) || (c ? exName(c) : venue).slice(0, 2).toUpperCase())}<span class="mxrow2-nm">${esc(label)}</span><span class="gv-tag ${tag.cls}">${esc(tag.word)}</span></span>
    ${modeSeg(strat, symbol, venue, mode, floorSet)}</div>`;
}
// the controls for a strategy (all its live deployments, or one symbol), reused by the card and the
// detail page. Pass a falsy symbol for every deployment of the strategy.
function modeControlsFor(strat, symbol){
  const floorSet = floorIsSet();
  const deps = (D.deps || []).filter(d => d.strategy === strat && shownLive(d).length && (!symbol || d.symbol === symbol));
  if (!deps.length) return "";
  const body = deps.map(d => {
    const live = shownLive(d);
    const onV = new Set(live.map(l => l.venue));
    const avail = conns().filter(c => !onV.has(c.name));
    const rows = live.map(l => modeRow2(d.strategy, d.symbol, l.venue, l.approval, floorSet) + ruleLine2(l)).join("");
    const add = avail.length ? `<div class="mxadd2">${avail.map(c => `<button class="mxadd2b" type="button" data-mxadd="${esc(d.strategy)}|${esc(d.symbol)}|${esc(c.name)}" ${floorSet ? "" : "disabled"} title="${floorSet ? "Trade it on this exchange too (adds in Ask)" : "Set a loss floor first"}">+ ${esc(accountLabel(c))}</button>`).join("")}</div>` : "";
    return `<div class="mxgrp">${deps.length > 1 ? `<div class="mxgrp-h">${esc(shortSym(d.symbol))}</div>` : ""}${rows}${add}</div>`;
  }).join("");
  const guard = floorSet ? "" : `<div class="mxnofloor">Ask and Auto unlock once you set a loss floor on <a data-view="connections" role="button" tabindex="0">Connections</a>. You can still switch Off.</div>`;
  return `<div class="mxctl">${guard}${body}</div>`;
}
function liveCard(x){
  const {s, strat, syms, mine, openPnl, atRisk, nearest, refusal, skip, attn, offBy, st} = x;
  const inTrade = mine.length > 0;
  let big, bigTone, sub;
  if (offBy && !inTrade){ big = "switched off"; bigTone = "down"; sub = "by your rule · no new entries"; }
  else if (attn && refusal){ big = "needs attention"; bigTone = "down"; sub = `refused ${ago((refusal.at || 0) * 1000)}: ${friendlyError(refusal)}`; }
  else if (inTrade && isNum(openPnl)){
    big = Math.abs(openPnl) < 0.005 ? "$0.00" : fmtUsdS(openPnl); bigTone = Math.abs(openPnl) < 0.005 ? "flat" : toneOf(openPnl);
    sub = `${fmtUsd(atRisk)} at risk${isNum(nearest) ? ` · ${nearest.toFixed(1)}% to nearest stop` : ""}`;
  } else if (skip){ big = "waiting"; bigTone = "flat"; sub = `skipped · ${skipReason(refusal, skip)}`; }
  else { big = "waiting"; bigTone = "flat"; sub = "deployed · waiting for a signal"; }
  // when a strategy trades more than one connection, the headline P&L is the sum; break it down on hover
  const byVen = liveConns(strat);
  const pnlBreak = inTrade && byVen.length > 1 ? byVen.map(e => {
    const mp = mine.filter(p => p.connection === e.venue), vp = mp.reduce((a, p) => a + (p.openPnl || 0), 0);
    return `${e.c ? accountLabel(e.c) : e.venue}: ${mp.length ? fmtUsdS(vp) : "waiting"}`;
  }).join(" · ") : "";
  const symLabel = syms.length > 3 ? syms.slice(0, 3).map(shortSym).join(" · ") + ` +${syms.length - 3}` : syms.map(shortSym).join(" · ");
  return `<div class="d3-gcard pc ${attn ? "attn" : ""}" data-detopen="live|${esc(strat)}|${esc(syms[0] || "")}" data-search="${searchData(strat, syms.join(" "), s.description)}" title="Open the live detail for ${esc(strat)}">
    <div class="gh"><a class="snm" href="${stratHref(strat)}" title="Open the ${esc(strat)} strategy page">${esc(strat)}</a>${syms.length ? `<span class="sy">${esc(symLabel)}</span>` : ""}</div>
    <div class="gp ${bigTone}"${pnlBreak ? ` title="${esc(pnlBreak)}"` : ""}>${big}</div>
    <div class="gsub" title="${esc(sub)}">${esc(sub)}</div>
    ${liveConnLine(strat, mine)}${ruleCardLine(strat)}${nextCheckLine(strat, syms)}${newsCardLine(s)}
    ${oooNote(st)}${cardSpark(cardSeries("live", strat, mine), inTrade ? (toneOf(openPnl) === "down" ? "down" : "up") : undefined)}${gnext(offBy ? "next: you decide if it goes back on" : st.next)}</div>`;
}
function backtestCards(pos){
  // a strategy shows here when it has a saved run, or (UI-ready) when a backtest is running now
  const rows = (D.stages || []).filter(s => s.latest_run || s.running);
  if (!rows.length) return stageEmpty("No backtests yet", "Ask your agent to back-test an idea in the chat.");
  const ws = rows.map(s => ({s, st: stageState(s, pos)}));
  const bm = w => (w.st.btRun && w.st.btRun.metrics) || {};
  const btSort = {
    steadiness: (a, b) => (bm(b).sharpe ?? -99) - (bm(a).sharpe ?? -99),
    return: (a, b) => (bm(b).return_pct ?? -1e9) - (bm(a).return_pct ?? -1e9),
    drawdown: (a, b) => Math.abs(bm(a).max_drawdown_pct ?? 1e9) - Math.abs(bm(b).max_drawdown_pct ?? 1e9),
    trades: (a, b) => (bm(b).trades ?? -1) - (bm(a).trades ?? -1),
    newest: (a, b) => ((b.st.btRun && b.st.btRun.n) || 0) - ((a.st.btRun && a.st.btRun.n) || 0),
  };
  ws.sort((a, b) => (b.st.btPass - a.st.btPass) || (btSort[DV.sort.backtest] || btSort.steadiness)(a, b) || a.s.strategy.localeCompare(b.s.strategy));
  const nPass = ws.filter(w => w.st.btPass).length;
  return stageHint(`${rows.length} back-tested · ${nPass} passed your rules`) + toolbar("backtest") + `<div class="d3-ggrid">${ws.map(({s, st}) => backtestCard(s, st)).join("")}</div>`;
}
/* A single amber note when a strategy is on paper or live without a passing backtest, so the
   journey never implies a step it skipped. */
const barsShort = n => isNum(n) ? (n >= 1000 ? `${Math.round(n / 1000)}k bars` : `${n} bars`) : "";
/* The quiet one-line "which run · costs" caption under a card's numbers. Amber only when no costs
   were charged, so a best-case result is never read as a real one. Full detail is in the hover. */
const runLine = ri => ri ? `<div class="btrun">${esc(ri.which)} · ${ri.amber ? `<span class="amber">${esc(ri.cost)}</span>` : esc(ri.cost)}</div>` : "";
const oooNote = st => st.outOfOrder
  ? `<div class="goo">${st.outOfOrder === "live" ? "live" : "on paper"} without a passing backtest</div>`
  : st.latestFail
    ? `<div class="goo">Latest run failed ${pctInt(st.latestFail.ret)}${st.latestFail.bars ? ` (${barsShort(st.latestFail.bars)})` : ""}</div>`
    : "";
/* A backtest is running NOW. The dashboard has no such signal today (backtests run offline via
   the CLI and only completed runs are read): this renders only when a stage carries a real
   `running` marker, which the backend would need to add. See the report for what that takes. */
/* The running banner from a marker: "loading prices" while prices are being fetched (phase
   "loading" or no progress yet), then "Running · N% · since hh:mm" with a progress bar. */
function runningBan(r){
  if (!r) return "";
  const loading = r.phase === "loading" || !isNum(r.progress) || r.progress <= 0;
  const pct = isNum(r.progress) ? Math.round(Math.max(0, Math.min(1, r.progress)) * 100) : 0;
  return `<div class="bt-running"><span class="bt-spin" aria-hidden="true"></span>`
    + `<span class="bt-rtx">Running · ${loading ? "loading prices" : pct + "%"} · since ${esc(fmtClock((r.since || 0) * 1000))}</span>`
    + (loading ? "" : `<span class="bt-prog"><i style="width:${pct}%"></i></span>`) + `</div>`;
}
const runningBanner = s => s.running ? runningBan(s.running) : "";
/* The running marker for a strategy (on any market), as a banner, for the backtest detail page. */
export function runningBannerFor(strategy){
  const st = (D.stages || []).find(x => x.strategy === strategy);
  return st && st.running ? `<div class="btv-runbar">${runningBan(st.running)}</div>` : "";
}
function backtestCard(s, st){
  // one run per card: numbers, verdict and reason all come from st.btRun, the run it actually trades
  const r = st.btRun || {}, m = r.metrics || {}, pass = st.btPass, reason = (r.says || [])[0] || "";
  const syms = (r.symbols || []).filter(Boolean);
  const tf = r.timeframe || s.timeframe;
  const costs = r.costs && (r.costs.fee_bps || r.costs.slippage_bps);
  const stat = (v, label, tone) => `<div class="btstat"><b class="${tone || ""}">${v}</b><span>${esc(label)}</span></div>`;
  const marketNote = syms.length ? `on ${esc(syms.slice(0, 2).map(shortSym).join(", "))}${tf ? " " + esc(tf) : ""}${!st.btOnMkt ? ", not its live market" : ""}` : "";
  if (s.running && !st.hasBt){
    const mk = (s.markets || []);
    return `<a class="d3-gcard rn" href="${stratHref(s.strategy)}" data-search="${searchData(s.strategy, mk.join(" "), s.description)}" title="Open the ${esc(s.strategy)} strategy page">
      <div class="gh"><b>${esc(s.strategy)}</b>${mk.length ? `<span class="sy">${esc(mk.slice(0, 2).map(shortSym).join(" · "))}</span>` : ""}</div>
      ${runningBanner(s)}
      <div class="bt-runnote">Back-testing now. The numbers appear when it finishes.</div>
      ${gnext(st.next)}</a>`;
  }
  return `<div class="d3-gcard pc${s.running ? " rn" : ""}" data-detopen="bt|${esc(s.strategy)}${st.btRun && st.btRun.n ? "|" + st.btRun.n : ""}" data-search="${searchData(s.strategy, syms.join(" "), s.description)}" title="Open the backtest for ${esc(s.strategy)}">
    <div class="gh"><a class="snm" href="${stratHref(s.strategy)}" title="Open the ${esc(s.strategy)} strategy page">${esc(s.strategy)}</a>${syms.length ? `<span class="sy">${esc(syms.slice(0, 2).map(shortSym).join(" · "))}${tf ? " · " + esc(tf) : ""}</span>` : ""}</div>
    ${runningBanner(s)}
    <div class="btnums">
      ${stat(isNum(m.return_pct) ? pctInt(m.return_pct) : "n/a", costs ? "return · net" : "return", toneOf(m.return_pct) === "down" ? "down" : toneOf(m.return_pct) === "up" ? "up" : "")}
      ${stat(isNum(m.sharpe) ? m.sharpe.toFixed(2) : "n/a", "steadiness")}
      ${stat(isNum(m.max_drawdown_pct) ? Math.abs(m.max_drawdown_pct).toFixed(1) + "%" : "n/a", "worst drop")}
      ${stat(isNum(m.trades) ? String(m.trades) : "n/a", "trades")}
    </div>
    <div class="btverdict"><span class="rpill ${st.latestFail ? "warn" : pass ? "yes" : "no"}">${st.latestFail ? "Passed earlier" : pass ? "Passed" : "Failed"}</span>${!pass && reason ? `<span class="btreason">${esc(reason)}</span>` : ""}${marketNote ? `<span class="btmkt">${marketNote}</span>` : ""}<span class="bttries">${s.runs} saved tr${s.runs === 1 ? "y" : "ies"}</span></div>
    ${runLine(st.runInfo)}${newsCardLine(s)}${oooNote(st)}${cardSpark(cardSeries("bt", st.btCurve))}${gnext(st.next)}</div>`;
}
/* A tiny equity line from a run's saved curve, no axes, coloured by whether it ended up. */
function sparkline(curve){
  const ys = (Array.isArray(curve) ? curve : []).map(p => Array.isArray(p) ? p[1] : p).filter(isNum);
  if (ys.length < 2) return "";
  const min = Math.min(...ys), max = Math.max(...ys), span = (max - min) || 1, W = 100, H = 30;
  const pts = ys.map((y, i) => `${(i / (ys.length - 1) * W).toFixed(1)},${(H - (y - min) / span * (H - 2) - 1).toFixed(1)}`).join(" ");
  const up = ys[ys.length - 1] >= ys[0];
  return `<svg class="spark ${up ? "up" : "down"}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`;
}
/* Downsample an array to about `target` points by an even stride, keeping the first and last. */
function downsample(arr, target){
  if (arr.length <= target) return arr.slice();
  const step = (arr.length - 1) / (target - 1), out = [];
  for (let i = 0; i < target; i++) out.push(arr[Math.round(i * step)]);
  return out;
}
/* item B: the per-card sparkline that replaces the four-segment journey bars. One helper per card
   type builds a [time, value] series and draws it through the shared hoverChart, so every card gets
   the same crosshair + tooltip. Backtest: the latest run's equity curve (about 40 points). Paper:
   the track's cumulative simulated P&L. Live: cumulative realised P&L from the journal plus the
   current open P&L. Fewer than two points falls back to a flat "no trades yet" line. */
function cardSeries(kind, a, b){
  const asMs = x => isNum(x) ? (x > 1e12 ? x : x > 1e8 ? x * 1000 : null) : null;
  if (kind === "bt"){
    // the latest run's equity curve as return-since-start (%), so the line and the headline return
    // are the same series and the end value equals the card's return
    const curve = Array.isArray(a) ? a : [];
    const raw = curve.map(p => Array.isArray(p) ? [asMs(p[0]), p[1]] : [null, p]).filter(p => isNum(p[1]));
    const ds = downsample(raw, 40);
    if (ds.length < 2 || !ds[0][1]) return {pts: [], unit: "pct", end: null, label: "Return"};
    const eq0 = ds[0][1], pts = ds.map(p => [p[0], (p[1] / eq0 - 1) * 100]);
    return {pts, unit: "pct", end: pts[pts.length - 1][1], label: "Return"};
  }
  if (kind === "paper"){
    // the track's cumulative simulated P&L, expressed as return (% of the notional) from a 0 start.
    // Trades carry a timestamp when we have one; without it the chart still plots in recorded order.
    const raw = (a || []).filter(r => isNum(r.pct));
    if (!raw.length) return {pts: [], unit: "pct", end: null, label: "Return"};
    const dated = raw.every(r => r.at);
    const rows = dated ? raw.map(r => [tsMs(r.at), r.pct]).sort((x, y) => x[0] - y[0]) : raw.map(r => [null, r.pct]);
    let cum = 0; const pts = [[dated ? rows[0][0] - 1 : null, 0]].concat(rows.map(r => { cum += PAPER_NOTIONAL * r[1] / 100; return [r[0], cum / PAPER_NOTIONAL * 100]; }));
    return {pts, unit: "pct", end: pts[pts.length - 1][1], label: "Return"};
  }
  // live: cumulative realised P&L from the journal (from a 0 start) plus the current open P&L
  const closed = (tr().journal || []).filter(e => e.event === "closed" && e.strategy === a && isNum(e.pnl)).map(e => [tsMs(e.at), e.pnl]).sort((x, y) => x[0] - y[0]);
  let cum = 0; let pts = closed.map(c => [c[0], (cum += c[1])]);
  const unreal = (b || []).reduce((acc, p) => acc + (isNum(p.openPnl) ? p.openPnl : 0), 0);
  if (pts.length) pts = [[pts[0][0] - 1, 0]].concat(pts, [[Date.now(), cum + unreal]]);
  else if (unreal) pts = [[Date.now() - 36e5, 0], [Date.now(), unreal]];
  return {pts, unit: "usd", end: pts.length ? pts[pts.length - 1][1] : null, label: "P&L"};
}
// a sparkline earns its place only with enough points to show a shape: fewer than five is noise (a
// flat line or two dots), so it is hidden and the card's numbers carry the story (review step 4, Desk)
function cardSpark(s, color){ const pts = (s && s.pts) || []; if (pts.length < 5) return ""; return hoverChart(pts, {h: 40, baseline: 0, unit: (s && s.unit) || "usd", label: (s && s.label) || "P&L", color}); }
function ideaCards(pos){
  const rows = (D.stages || []).filter(s => s.runs > 0 || s.stage !== "describe");
  if (!rows.length) return stageEmpty("No ideas yet", "Describe one to your agent in the chat.");
  const ideaSort = {
    name: (a, b) => a.strategy.localeCompare(b.strategy),
    timeframe: (a, b) => String(a.timeframe || "").localeCompare(String(b.timeframe || "")) || a.strategy.localeCompare(b.strategy),
    code: (a, b) => (b.built - a.built) || a.strategy.localeCompare(b.strategy),
  };
  const sorted = rows.slice().sort(ideaSort[DV.sort.idea] || ideaSort.name);
  const nCode = rows.filter(s => s.built).length;
  return stageHint(`${rows.length} idea${rows.length === 1 ? "" : "s"} · ${nCode} with code written`) + toolbar("idea") + `<div class="d3-ggrid">${sorted.map(s => {
    const mk = (s.markets || []);
    const chips = `<span class="ichip">${esc(s.timeframe || "no timeframe")}</span>`
      + mk.slice(0, 3).map(m => `<span class="ichip">${esc(shortSym(m))}</span>`).join("")
      + (mk.length > 3 ? `<span class="ichip mut">+${mk.length - 3}</span>` : "");
    // the idea card reads the same run the Desk and Backtest cards do (st.btRun / st.btCurve), so its
    // number, sparkline and the "which run" line below never come from a different, rosier try
    const st = stageState(s, pos), best = st.btRun;
    let body;
    if (best && best.metrics){
      const m = best.metrics, stat = (v, l) => `<span class="istat"><b>${v}</b><i>${esc(l)}</i></span>`;
      body = `${sparkline(st.btCurve) ? `<div class="ispark">${sparkline(st.btCurve)}</div>` : ""}
        <div class="istats">${stat(isNum(m.return_pct) ? pctInt(m.return_pct) : "n/a", "return")}${stat(isNum(m.sharpe) ? m.sharpe.toFixed(2) : "n/a", "steadiness")}${stat(isNum(m.trades) ? String(m.trades) : "n/a", "trades")}</div>${runLine(st.runInfo)}`;
    } else {
      body = `<div class="inotest">not tested yet</div>`;
    }
    return `<a class="d3-gcard" href="${stratHref(s.strategy)}" data-search="${searchData(s.strategy, mk.join(" "), s.description)}" title="Open the ${esc(s.strategy)} strategy page${s.description ? ` · ${esc(s.description)}` : ""}">
      <div class="gh"><b>${esc(s.strategy)}</b></div>
      <div class="ichips">${chips}</div>
      ${body}
      ${gnext(st.next)}</a>`;
  }).join("")}</div>`;
}

/** The saved run paper is compared against. ONE shared rule, the same the paper page's pickRun
 *  uses: a run that charged costs first, then the last run that passed, then simply the last
 *  (newest). So the paper card and the paper page never compare against different runs. */
function expectedRunFor(strategy, symbol){
  const runs = ((D.runs || {}).runs || []).filter(r => r.strategy === strategy && r.metrics);
  if (!runs.length) return null;
  const match = runs.filter(r => (r.symbols || []).includes(symbol));
  const pool = (match.length ? match : runs).slice().sort((a, b) => (a.n || 0) - (b.n || 0));
  const base = pool.filter(costed).length ? pool.filter(costed) : pool;
  const passed = base.filter(r => r.verdict === "pass");
  return (passed.length ? passed : base).slice(-1)[0] || null;
}
/* A short "try N · costs" caption for the run paper is compared against, for the Paper hover. */
function comparedWith(run){
  if (!run) return null;
  const tag = isNum(run.n) ? `try ${run.n}` : "last run";
  const c = run.costs;
  return `${tag} · ${costed(run) ? `${bps(c.fee_bps)} + ${bps(c.slippage_bps)} bps` : c ? "no costs" : "costs not recorded"}`;
}
function expectedFor(strategy, symbol){ const r = expectedRunFor(strategy, symbol); return r ? r.metrics : null; }
const tsMs = t => isNum(t) ? (t < 1e12 ? t * 1000 : t) : Date.now();
const sharedCosts = tracks => { const s = new Set(tracks.filter(t => isNum(t.fee_bps) || isNum(t.slippage_bps)).map(t => `${+t.fee_bps || 0}+${+t.slippage_bps || 0} bps`)); return s.size === 1 ? [...s][0] : ""; };
function paperView(){
  if (!paperReady()) return `<div class="d3-paperload" role="status"><span class="bt-spin" aria-hidden="true"></span>Paper tracks are still loading. The rest of the Desk is ready.</div>`;
  const tracks = D.paper || [];
  if (!tracks.length) return stageEmpty("Nothing on paper", "Press “Try it on paper” on an idea that passed its backtest.");
  const models = tracks.map(paperModel);
  const paperSort = {
    verdict: (a, b) => (a.verdictIn ?? 1e9) - (b.verdictIn ?? 1e9),
    win: (a, b) => (b.paperWin ?? -1) - (a.paperWin ?? -1),
    return: (a, b) => (b.ret ?? -1e9) - (a.ret ?? -1e9),
    days: (a, b) => (b.days ?? -1) - (a.days ?? -1),
  };
  const cmp = paperSort[DV.sort.paper] || paperSort.verdict;
  const rank = {ready: 0, drift: 1, proving: 2};   // Ready, then Needs a look, then Proving, within the sort
  models.sort((a, b) => (rank[a.group] - rank[b.group]) || cmp(a, b) || a.strategy.localeCompare(b.strategy));
  const costs = sharedCosts(tracks);
  const byStrat = {}; (D.stages || []).forEach(s => { byStrat[s.strategy] = s; });
  const pos = openPositions();
  return stageHint(`Forward test, is each market behaving like its backtest?${costs ? ` Returns are after ${esc(costs)}${tracks.some(t => (t.costs || {}).assumed) ? ", assumed for lack of a known venue cost" : ""}.` : ""}`)
    + toolbar("paper") + `<div class="d3-ggrid">${models.map(r => paperCard(r, byStrat, pos)).join("")}</div>`;
}
/* One paper track's real state: progress toward a verdict (the slower of days and trades), the
   trades so far as W/L markers, the holding if any, and how far it drifts from the backtest. */
function paperModel(t){
  const rd = t.readiness || {}, m = t.metrics || null, exp = expectedFor(t.strategy, t.symbol);
  const days = isNum(rd.days) ? rd.days : (isNum(t.days) ? t.days : null);
  const dNeed = isNum(rd.days_need) ? rd.days_need : 30;
  const trades = isNum(rd.trades) ? rd.trades : (isNum(t.trades) ? t.trades : 0);
  const tNeed = isNum(rd.trades_need) ? rd.trades_need : 10;
  const fill = clamp(Math.min(days != null ? days / dNeed : 0, tNeed ? trades / tNeed : 1) * 100);
  const remD = days != null ? Math.max(0, dNeed - days) : null;
  const rate = days ? trades / days : 0;
  const remT = rate > 0 ? Math.max(0, (tNeed - trades) / rate) : (trades >= tNeed ? 0 : Infinity);
  const verdictIn = remD == null ? null : Math.ceil(Math.max(remD, remT));
  const ready = !!rd.ready;
  const paperWin = m && isNum(m.win_rate) ? m.win_rate * 100 : null;
  const expWin = exp && isNum(exp.win_rate) ? exp.win_rate * 100 : null;
  const ret = m && isNum(m.return_pct) ? m.return_pct : null;
  const drifting = paperWin != null && expWin != null && (expWin - paperWin) >= 15;
  const behind = ret != null && ret < 0;
  // the verdict gates (full proving run) decide calm vs alarm: only once days and trades are both
  // met does a losing track earn the red "Behind"; before that it is a calm amber "Early".
  const gatesMet = days != null && days >= dNeed && trades >= tNeed;
  const slower = (days != null ? days / dNeed : 1) <= (tNeed ? trades / tNeed : 1) ? "days" : "trades";
  let group, pill, why;
  if (t.error){ group = "drift"; pill = ["Error", "no"]; why = "This paper track could not run."; }
  else if (ready){ group = "ready"; pill = ["Ready", "yes"]; why = "Cleared every gate: ready for real money."; }
  else if (behind && gatesMet){ group = "drift"; pill = ["Behind", "no"]; why = `Losing on paper (${fmtPct(ret, 1)}) after its full proving run.`; }
  else if (behind || drifting){ group = "drift"; pill = ["Early", "warn"];
    why = behind ? `Behind the backtest (${fmtPct(ret, 1)}), but still early in its proving run.`
                 : `Win rate ${Math.round(paperWin)}% is under the backtest's ${Math.round(expWin)}%, still early.`; }
  else { group = "proving"; pill = ["Proving", "calm"]; why = "On track so far, still gathering its proving run."; }
  return {t, strategy: t.strategy, symbol: t.symbol, error: t.error, days, dNeed, trades, tNeed, fill, verdictIn,
          ready, paperWin, expWin, ret, group, pill, why, gatesMet, slower, recent: t.recent || [], position: t.position || null};
}
/* A paper track as a card, matching the Idea/Backtest/Live stage cards: the pill, a progress
   meter, the W/L dots, the holding and backtest reference, the numbers, and the journey track.
   The whole card opens the paper page; only the strategy name links to the strategy page. */
function paperCard(r, byStrat, pos){
  if (r.error) return `<div class="d3-gcard pc" data-detopen="paper|${esc(r.strategy)}|${esc(r.symbol)}" data-search="${searchData(r.strategy, r.symbol)}">
    <div class="gh"><b>${esc(r.strategy)}</b> <span class="sy">${esc(shortSym(r.symbol))}</span></div>
    <div class="pr-progl down">${esc(friendlyError(r.error))}</div></div>`;
  const [pw, pcls] = r.pill;
  const verdict = r.ready ? "ready now" : r.verdictIn == null ? "too early to tell" : !isFinite(r.verdictIn) ? "needs more trades" : `verdict in ~${r.verdictIn}d`;
  const prog = `${r.days != null ? Math.round(r.days) : "n/a"} of ${r.dNeed} days · ${r.trades} of ${r.tNeed} trade${r.tNeed === 1 ? "" : "s"} · ${verdict}`;
  const pillTip = tipHTML("", {title: pw, statusCls: pcls === "no" ? "bad" : pcls === "warn" ? "warn" : pcls === "yes" ? "good" : "none", note: r.why});
  // the backtest run paper is measured against: the SAME run the paper detail page picks, named
  // here so the card and the page never compare against different runs (item 5)
  const expRun = expectedRunFor(r.strategy, r.symbol);
  const progTip = tipHTML("", {title: "Progress to a verdict", kv: [
    ["Days", `${r.days != null ? Math.round(r.days) : "n/a"} / ${r.dNeed}`], ["Trades", `${r.trades} / ${r.tNeed}`],
    ["Slower gate", r.slower], ["Verdict", verdict], ["Compared with", comparedWith(expRun)]]});
  const dots = r.recent.map(x => `<i class="wl ${x.w ? "w" : "l"}" title="${x.w ? "Win" : "Loss"} ${x.w ? "+" : ""}${isNum(x.pct) ? x.pct : ""}%${x.at ? " · " + esc(ago(tsMs(x.at))) : ""}"></i>`).join("")
    + (r.position ? `<i class="wl open" title="Open ${esc(r.position.side || "")}${r.position.entry_ts ? " · since " + esc(ago(tsMs(r.position.entry_ts))) : ""}"></i>` : "");
  const dotsRow = (r.recent.length || r.position) ? `<span class="pr-dots" title="${r.recent.length} recent trade${r.recent.length === 1 ? "" : "s"}: a dot each, green win / red loss, hollow is the open trade">${dots}</span>` : "";
  const hold = r.position ? `<span class="pr-hold">${esc(r.position.side || "")} since ${ago(tsMs(r.position.entry_ts))}</span>` : "";
  const ref = r.expWin != null ? `<span class="pr-ref">backtest: ${Math.round(r.expWin)}% win</span>` : "";
  // the headline return and the sparkline are the same series (cumulative simulated P&L), so they
  // always agree; fall back to the saved metric when there are no recent trades to plot
  const ps = cardSeries("paper", r.recent), pret = ps.end != null ? ps.end : r.ret;
  const nums = (r.paperWin != null || pret != null) ? `<div class="pc-nums">
      ${pret != null ? `<span class="pr-pnl2 ${toneOf(pret)}" title="Return on paper so far, after costs">${fmtPct(pret, 1)}</span>` : ""}
      ${r.paperWin != null ? `<span class="pr-win2" title="Win rate on paper${r.expWin != null ? `, vs the backtest's ${Math.round(r.expWin)}%` : ""}">${Math.round(r.paperWin)}% win</span>` : ""}</div>` : "";
  const st = stageState(byStrat[r.strategy] || {strategy: r.strategy}, pos);
  return `<div class="d3-gcard pc ${r.group}" data-detopen="paper|${esc(r.strategy)}|${esc(r.symbol)}" data-search="${searchData(r.strategy, r.symbol)}">
    <div class="gh"><a class="snm" href="${stratHref(r.strategy, r.symbol)}">${esc(r.strategy)}</a> <span class="sy">${esc(shortSym(r.symbol))}</span><span class="rpill ${pcls} has-tip tip-r pc-pill">${pw}${pillTip}</span></div>
    <div class="pr-prog has-tip"><div class="pbar"><i style="width:${r.fill.toFixed(0)}%"></i></div><div class="pr-progl">${esc(prog)}</div>${progTip}</div>
    ${dotsRow || hold || ref ? `<div class="pc-foot">${dotsRow}${hold}${ref}</div>` : ""}
    ${nums}${newsCardLine(byStrat[r.strategy])}${cardSpark(ps)}
  </div>`;
}

/* ── activity (calm) + Claude card ────────────────────────────────────────── */
/* The most recent order refusal for a strategy (optionally one market) that is still relevant:
   within the last 24h, and not already cleared by a later successful order on the same pair.
   A stop-loss close at the exchange is not a refusal. Real data only. */
function recentRefusal(strategy, symbol){
  const BAD = ["rejected", "failed", "nofill", "skipped", "close_failed"];
  const OK = ["opened", "closed", "filled", "fill"];
  const j = tr().journal || [], cut = Date.now() - 24 * 3600 * 1000;
  let best = null;
  for (const e of j){
    if (e.strategy !== strategy || (symbol && e.symbol !== symbol)) continue;
    if (!BAD.includes(e.event)) continue;
    const ts = (e.at || 0) * 1000;
    if (ts < cut) continue;
    if (!best || ts > (best.at || 0) * 1000) best = e;
  }
  if (!best) return null;
  const clearedBy = j.some(e => e.strategy === strategy && e.symbol === best.symbol
    && OK.includes(e.event) && (e.at || 0) > (best.at || 0));
  return clearedBy ? null : best;
}
/* The reasons a journal row carries: the `reasons` list, or an older single reason/error. */
const reasonsOf = e => Array.isArray(e && e.reasons) ? e.reasons : (e && e.reason ? [e.reason] : (e && e.error ? [e.error] : []));
/* Some refusals are not a strategy fault, only a calm skip: the book is full, or the market is
   already held by another strategy. Returns {kind} with the detail, else null for a real problem
   (margin, a wrong-side stop, an exchange fault) that does deserve attention. */
function calmSkip(e){
  const raw = reasonsOf(e)[0] || "", txt = raw.toLowerCase();
  if (/already open|position limit|max[_ ]?open|slots?\s+in\s+use/.test(txt)){
    const m = txt.match(/your max is (\d+)/) || txt.match(/(\d+)\s+of\s+(\d+)/) || txt.match(/(\d+)\s+positions?/);
    return {kind: "full", cap: m ? Number(m[2] || m[1]) : (Number((tr().limits || {}).max_open_positions) || null)};
  }
  const held = raw.match(/already has a position from ([\w-]+)/i);
  if (held) return {kind: "held", by: held[1], symbol: e.symbol};
  return null;
}
/* The plain reason for a calm skip, without the "skipped" prefix. */
function skipReason(e, skip){
  if (skip.kind === "full") return `all ${skip.cap || "available"} slots in use`;
  if (skip.kind === "held") return `${shortSym(skip.symbol || "")} held by ${skip.by}`;
  return "skipped";
}
const EV_WORD = {signal: "Signal", fill: "Fill", close: "Close", skipped: "Skipped", refused: "Refused", risk: "Risk", claude: "Agent", news: "News check"};
const evTitle = x => (x.who && x.who.length > 1) ? x.who.join(", ") : (x.raw ? String(x.raw) : "");
// a glyph per event type, shown in a tinted circle (the type's colour comes from CSS). Calm,
// single-stroke marks at 14px so the timeline reads at a glance without shouting.
const _g = p => `<svg viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
export const EV_GLYPH = {
  signal: _g('<path d="M2 7h2l1.5-3L8.5 10 10 7h2"/>'),               // a pulse
  fill: _g('<path d="M7 2v7"/><path d="M4 6.5 7 9.5l3-3"/>'),          // arrow in / filled
  close: _g('<path d="M3.5 7.5 6 10l4.5-5"/>'),                        // a tick, position closed out
  skipped: _g('<path d="M4 3.5 8.5 7 4 10.5"/><path d="M10 3.5v7"/>'), // skip to next
  refused: _g('<circle cx="7" cy="7" r="4.5"/><path d="M4 4l6 6"/>'),  // blocked
  risk: _g('<path d="M7 2.5 12 11H2z"/><path d="M7 6v2.2"/><path d="M7 9.6v.1"/>'), // alert
  claude: _g('<path d="M7 2.5 8 6l3.5 1-3.5 1-1 3.5-1-3.5L2.5 7 6 6z"/>'),         // a spark
  news: _g('<rect x="2" y="2.5" width="10" height="9" rx="1.3"/><path d="M4 5.3h6M4 7.3h6M4 9.3h3.5"/>'),  // a notice
};
// the one word in each line that carries the meaning; only this is coloured, the rest stays calm
const EV_TONE = {signal: "k-sig", fill: "k-fill", close: "k-close", skipped: "k-skip", refused: "k-ref", risk: "k-risk", claude: "k-cl", news: "k-cl"};
const kword = (type, word, tone) => `<span class="ev-k ${tone || EV_TONE[type] || ""}">${word}</span>`;
const evPnl = x => x.type === "close" && isNum(x.pnl) ? `<span class="ev-pnl ${x.pnl >= 0 ? "up" : "down"}">${fmtUsdS(x.pnl)}</span>` : "";
/* A redacted-safe short form of an order id: only the last few characters. */
const shortId = id => { const s = String(id == null ? "" : id); return s.length > 6 ? "…" + s.slice(-6) : s; };
/* The structured per-event detail for the Activity page: whatever the journal row actually
   carries, nothing invented. */
function detOf(e){
  const kv = [];
  if (isNum(e.entry)) kv.push(["Entry", fmtP(e.entry)]);
  if (isNum(e.exit)) kv.push(["Exit", fmtP(e.exit)]);
  if (isNum(e.stop)) kv.push(["Stop", fmtP(e.stop)]);
  if (isNum(e.target)) kv.push(["Target", fmtP(e.target)]);
  if (isNum(e.qty)) kv.push(["Size", fmtQty(e.qty)]);
  if (isNum(e.risk_usd)) kv.push(["Risk", fmtUsd(e.risk_usd)]);
  if (e.exit_reason) kv.push(["Reason", e.exit_reason]);
  if (e.order_id || e.id) kv.push(["Order", shortId(e.order_id || e.id)]);
  return kv;
}
function activityItems(pos, withClaude){
  const out = [];
  sigLog().forEach(s => {
    const ts = s.logged_at ? s.logged_at * 1000 : s.bar_ts;
    const word = s.action === "long" ? "long" : s.action === "short" ? "short" : "exit";
    out.push({type: "signal", ts, symbol: s.symbol, strategy: s.strategy, title: word, sub: s.reason || "", det: detOf(s)});
  });
  (tr().journal || []).forEach(e => {
    const ts = (e.at || 0) * 1000, base = {ts, symbol: e.symbol, strategy: e.strategy, venue: e.connection, det: detOf(e)};
    if (e.event === "opened") out.push({...base, type: "fill", title: `${e.side || "opened"}`, sub: `${isNum(e.qty) ? fmtQty(e.qty) + " " : ""}@ ${isNum(e.entry) ? fmtP(e.entry) : "?"}`});
    else if (e.event === "closed") out.push({...base, type: "close", title: e.side || "", pnl: e.pnl, sub: e.exit_reason || e.reason || "exit"});
    // a failed CLOSE is not a refused order: nothing new opened, the position is still open and the
    // close is retried. Keep the refused style/colour, but say so (side when known).
    else if (e.event === "failed" && e.action === "close") out.push({...base, type: "refused", title: e.side || "", word: "close failed", tone: "k-ref", sub: "trying again", raw: reasonsOf(e)[0] || ""});
    else if (["rejected", "skipped", "failed", "nofill"].includes(e.event)){
      const sk = calmSkip(e);
      out.push({...base, type: sk ? "skipped" : "refused", skip: !!sk, title: "",
                sub: sk ? skipReason(e, sk) : friendlyError(e), raw: reasonsOf(e)[0] || ""});
    }
    else if (e.event === "close_failed") out.push({...base, type: "risk", title: "close failed", sub: friendlyError(e), raw: reasonsOf(e)[0] || ""});
    else if (withClaude && (e.event === "news_check" || e.event === "news_answer")) out.push({...base, type: "news", title: "", sub: "", ev: e});
    // the user's own switch-off rule fired: no new entries there, what it holds still exits
    else if (e.event === "switched_off") out.push({...base, type: "risk", word: "switched off by your rule", sub: e.reason || ""});
    // an entry whose fill is unknown: tracked as open and never sent again, then confirmed or dropped.
    // Its entry is only the price it was sized at until the venue shows it, so it is not called Entry.
    else if (e.event === "open_unknown") out.push({...base, type: "risk", title: e.side || "", word: "fill unknown", sub: "tracked as open, not sent again",
      det: [isNum(e.qty) ? ["Asked size", fmtQty(e.qty)] : null, isNum(e.entry) ? ["Sized at", fmtP(e.entry)] : null,
            isNum(e.stop) ? ["Stop", fmtP(e.stop)] : null, isNum(e.target) ? ["Target", fmtP(e.target)] : null].filter(Boolean)});
    else if (e.event === "open_confirmed") out.push({...base, type: "fill", title: e.side || "", word: "fill confirmed",
      sub: `${isNum(e.qty) ? fmtQty(e.qty) + " " : ""}@ ${isNum(e.entry) ? fmtP(e.entry) : "?"}${e.stop_seen === false ? " · no stop found at the venue" : ""}`});
    else if (e.event === "open_not_filled") out.push({...base, type: "risk", title: e.side || "", word: "did not fill", tone: "k-skip", sub: "nothing booked", det: []});
    // Position-tracking warnings the engine journals. Each is a warning only (risk glyph), never a
    // close and never P&L: when a position is really booked closed, a separate "closed" row carries it.
    else if (e.event === "missing_but_protected") out.push({...base, type: "risk", title: e.side || "", word: "not shown, stop live", sub: "kept open"});
    else if (e.event === "closed_after_missing") out.push({...base, type: "risk", title: e.side || "", word: "closed after missing", sub: "leftover orders cancelled"});
    else if (e.event === "exit_caught_up") out.push({...base, type: "risk", title: e.side || "", word: "exit caught up", sub: "closing it now"});
    // an agent action (CLI "claude-code"/"cli", legacy "claude", a deployment): shown as its own row
    else if (withClaude && isClaudeAction(e)) out.push({...base, type: "claude", title: "", sub: "", ev: e});
    // any other event the page does not name but that carries a human message: show that message so a
    // future engine event is never invisible. The message can hold text from an exchange, so it is
    // escaped like every other row (esc2 in evLine / the detail).
    else if (e.message && !isClaudeAction(e)) out.push({...base, type: "risk", title: e.side || "", word: "warning", sub: e.message});
  });
  // Activity is a record of things that happened (signals, fills, closes, refusals). A position
  // sitting near its stop has not happened yet, so the synthetic "near its stop · just now" row
  // (built at render with ts = Date.now()) is not activity; it is dropped. A position near its stop is
  // already called out on the Open positions panel and, when it breaches room, in the breach alert.
  return collapseRepeats(out.filter(x => isNum(x.ts)));
}
const whoOf = it => it.strategy ? `${it.strategy}${it.symbol ? ` (${shortSym(it.symbol)})` : ""}` : shortSym(it.symbol || "");
function collapseRepeats(items){
  const HOUR = 3600 * 1000, kept = [], seen = new Map();
  items.sort((a, b) => b.ts - a.ts);
  for (const it of items){
    if (it.type === "skipped"){
      // identical skips (same reason, same hour) merge into one line across strategies
      const key = `skipped|${it.sub}`, prev = seen.get(key);
      if (prev && Math.abs(prev.ts - it.ts) <= HOUR){ prev.count = (prev.count || 1) + 1; prev.who.push(whoOf(it)); continue; }
      it.count = 1; it.who = [whoOf(it)]; seen.set(key, it);
    } else if (it.type === "refused" || (it.type === "risk" && it.raw != null)){
      const key = `${it.type}|${it.symbol}|${it.sub}`, prev = seen.get(key);
      if (prev && prev.ts - it.ts <= HOUR){ prev.count = (prev.count || 1) + 1; continue; }
      it.count = 1; seen.set(key, it);
    }
    kept.push(it);
  }
  return kept;
}
function evLine(x){
  const sym = esc(shortSym(x.symbol || "")), cnt = x.count > 1 && x.type !== "skipped" ? ` <span class="d3-xn">×${x.count}</span>` : "";
  const sub = x.sub ? ` · ${esc2(x.sub)}` : "";
  let txt;   // colour only the verb/outcome word; the P&L is shown on the right, not inline
  if (x.word) txt = `${[sym, esc(x.title || "")].filter(Boolean).join(" ")} ${kword(x.type, esc(x.word), x.tone)}${sub}`.trim();   // an event with its own word, coloured
  else if (x.type === "signal") txt = `${sym} ${esc(x.title)} ${kword("signal", "signal")}${sub}`;
  else if (x.type === "fill") txt = `${sym} ${esc(x.title)} ${kword("fill", "filled")}${sub}`;
  else if (x.type === "close") txt = `${sym}${x.title ? " " + esc(x.title) : ""} ${kword("close", "closed", isNum(x.pnl) ? (x.pnl >= 0 ? "k-up" : "k-down") : "")}${x.sub ? ` at ${esc2(x.sub)}` : ""}`;
  else if (x.type === "skipped") txt = x.count > 1 ? `${x.count} strategies ${kword("skipped", "skipped")}${sub}` : `${sym} ${kword("skipped", "skipped")}${sub}`;
  else if (x.type === "refused") txt = `${sym} order ${kword("refused", "refused")}${sub}`;
  else if (x.type === "claude") txt = claudeLine(x.ev);
  else if (x.type === "news") txt = newsActivityLine(x.ev);
  else txt = `${sym} ${esc2(x.title)}${sub}`;
  return txt + cnt;
}
function activityCard(pos){
  const all = activityItems(pos);
  const shown = all.slice(0, 6);
  const body = shown.length ? shown.map(x => {
    const tt = evTitle(x);
    // the venue is shown so two fills/closes on different venues are not read as one duplicate (item h)
    const ven = x.venue ? `<span class="ev-ven">${esc(venueTabName(x.venue))}</span>` : "";
    return `<div class="d3-ev"${tt ? ` title="${esc(tt)}"` : ""}><span class="eglyph ${x.type}" title="${esc(EV_WORD[x.type] || x.type)}">${EV_GLYPH[x.type] || ""}</span>
      <div class="etx">${evLine(x)}${ven}</div>${evPnl(x)}<span class="etm">${esc(ago(x.ts))}</span></div>`;
  }).join("")
    : emptyState(EMPTY_ICONS.feed, "No activity yet", "Fills, closes and alerts appear here as they happen.");
  // item 6: the "all activity" link sits at the card's top right, the same style as the Agents card's
  // "All actions ->", instead of a bottom "Show all (N)" button
  return `<div class="d3-act"><div class="d3-acth"><h2>Activity</h2>${all.length ? `<button class="d3-showall" data-goto="activity">All activity →</button>` : ""}</div>
    <div class="d3-feed">${body}</div>
  </div>`;
}
/* The dedicated Activity page: the whole timeline grouped by day, with filters and search. */
function dayLabel(ts){
  const d = new Date(ts), today = new Date(), same = (a, b) => a.toDateString() === b.toDateString();
  if (same(d, today)) return "Today";
  const y = new Date(today); y.setDate(y.getDate() - 1);
  if (same(d, y)) return "Yesterday";
  return d.toLocaleDateString(undefined, {weekday: "short", month: "short", day: "numeric"});
}
/* The day/time window an event must fall in: a custom from/to range when set, otherwise the
   chosen chip (today, last 24h, last 7 days, or all). */
function apInWindow(ts){
  const f = DV.ap;
  if (f.from || f.to){
    const fromMs = f.from ? Date.parse(f.from + "T00:00:00") : -Infinity;
    const toMs = f.to ? Date.parse(f.to + "T23:59:59.999") : Infinity;
    return ts >= fromMs && ts <= toMs;
  }
  if (f.when === "today"){ const d = new Date(); d.setHours(0, 0, 0, 0); return ts >= d.getTime(); }
  if (f.when === "24h") return ts >= Date.now() - 864e5;
  if (f.when === "7d") return ts >= Date.now() - 7 * 864e5;
  return true;
}
function apMatch(x){
  const f = DV.ap;
  if (!apInWindow(x.ts)) return false;
  if (f.type !== "all" && x.type !== f.type) return false;
  if (f.strat && x.strategy !== f.strat) return false;
  if (f.mkt && x.symbol !== f.mkt) return false;
  if (f.ven && x.venue !== f.ven) return false;
  const q = (f.q || "").trim().toLowerCase();
  return !q || `${x.strategy || ""} ${x.symbol || ""} ${x.sub || ""} ${x.title || ""}`.toLowerCase().includes(q);
}
function apFilters(all){
  const types = ["all", "signal", "fill", "close", "skipped", "refused", "risk", "news", "claude"];
  const counts = all.reduce((m, x) => { m[x.type] = (m[x.type] || 0) + 1; return m; }, {});
  const uniq = key => [...new Set(all.map(x => x[key]).filter(Boolean))].sort();
  const sel = (name, cur, opts, label, fmt) => opts.length ? `<div class="ap-sel"><span class="tb-sortl">${label}</span>${themedSelect("ap." + name, cur, [["", "All"], ...opts.map(o => [o, fmt ? fmt(o) : o])], label)}</div>` : "";
  return `<div class="ap-filters">
    <label class="tb-search ap-search">${SEARCH_ICON}<input type="search" placeholder="Search activity" data-apsearch value="${esc(DV.ap.q || "")}" aria-label="Search activity"></label>
    ${sel("strat", DV.ap.strat, uniq("strategy"), "Strategy")}
    ${sel("mkt", DV.ap.mkt, uniq("symbol"), "Market", shortSym)}
    ${sel("ven", DV.ap.ven, uniq("venue"), "Venue", venueTabName)}</div>
    <div class="ap-chips">${types.map(t => `<button class="d3-chip${DV.ap.type === t ? " on" : ""}" data-apfilter="${t}" aria-pressed="${DV.ap.type === t}">${t === "all" ? "All" : EV_WORD[t] || t}${t !== "all" && counts[t] ? ` ${counts[t]}` : ""}</button>`).join("")}</div>
    ${apTimeRow()}`;
}
/* The day/time filter: quick chips (Today, 24h, 7d, All) and a themed custom from/to range.
   Choosing a chip clears the range; typing a range takes over from the chips. */
const CAL_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const CAL_ICON = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="3" y="4.5" width="18" height="16" rx="2"/><path d="M3 9h18M8 3v3M16 3v3"/></svg>';
const isoDay = dt => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
function calLabel(){
  const d = s => { const [, m, dd] = s.split("-"); return `${CAL_MONTHS[+m - 1].slice(0, 3)} ${+dd}`; };
  const f = DV.ap.from, t = DV.ap.to;
  return f && t ? `${d(f)} – ${d(t)}` : f ? `from ${d(f)}` : t ? `to ${d(t)}` : "Custom range";
}
/* The month grid for the date-range picker: today marked, the two endpoints selected, the days
   between them highlighted. */
function calGrid(view){
  const [y, m] = view.split("-").map(Number);
  const startDow = new Date(y, m - 1, 1).getDay();        // 0 = Sunday
  const daysIn = new Date(y, m, 0).getDate();
  const today = isoDay(new Date()), f = DV.ap.from, t = DV.ap.to;
  const head = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"].map(w => `<span class="cal-h" aria-hidden="true">${w}</span>`).join("");
  const blanks = Array.from({length: startDow}, () => `<span class="cal-x" aria-hidden="true"></span>`).join("");
  const days = Array.from({length: daysIn}, (_, i) => {
    const d = i + 1, iso = `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const end = iso === f || iso === t, mid = f && t && iso > f && iso < t;
    const cls = `cal-d${end ? " sel" : ""}${mid ? " in" : ""}${iso === today ? " today" : ""}`;
    return `<button class="${cls}" data-calpick="${iso}" role="gridcell"${end ? ' aria-selected="true"' : ""} tabindex="${iso === (f || today) ? "0" : "-1"}">${d}</button>`;
  }).join("");
  return `<div class="cal-grid" role="grid"><div class="cal-week">${head}</div><div class="cal-days">${blanks}${days}</div></div>`;
}
function calPopover(){
  const view = DV.ap.cal.view || (DV.ap.from || isoDay(new Date())).slice(0, 7);
  const [y, m] = view.split("-").map(Number);
  return `<div class="cal-pop" role="dialog" aria-label="Pick a date range">
    <div class="cal-top">
      <button class="cal-nav" data-calnav="-1" aria-label="Previous month">‹</button>
      <span class="cal-title" aria-live="polite">${CAL_MONTHS[m - 1]} ${y}</span>
      <button class="cal-nav" data-calnav="1" aria-label="Next month">›</button></div>
    ${calGrid(view)}
    <div class="cal-foot"><button class="cal-act" data-caltoday>Today</button><button class="cal-act" data-calclear>Clear</button></div>
  </div>`;
}
function apTimeRow(){
  const custom = !!(DV.ap.from || DV.ap.to);
  const chips = [["all", "All"], ["today", "Today"], ["24h", "24h"], ["7d", "7d"]];
  return `<div class="ap-time">
    <span class="ap-timel">When</span>
    ${chips.map(([k, l]) => `<button class="d3-chip${!custom && DV.ap.when === k ? " on" : ""}" data-apwhen="${k}" aria-pressed="${!custom && DV.ap.when === k}">${l}</button>`).join("")}
    <span class="ap-cal${DV.ap.cal.open ? " open" : ""}${custom ? " set" : ""}">
      <button class="ap-calbtn" data-calopen aria-haspopup="dialog" aria-expanded="${DV.ap.cal.open ? "true" : "false"}">${CAL_ICON}<span>${esc(calLabel())}</span></button>
      ${custom ? `<button class="ap-rclear" data-calclear aria-label="Clear the custom range">×</button>` : ""}
      ${DV.ap.cal.open ? calPopover() : ""}
    </span>
  </div>`;
}
function activityPage(){
  // builds and backtests are research, not trading: the Agents page lists them, and hundreds of
  // them here would bury the trades
  const research = x => x.type === "claude" && ["built", "backtest"].includes((x.ev || {}).event);
  const all = activityItems(openPositions(), true).filter(x => isNum(x.ts) && !research(x)).sort((a, b) => b.ts - a.ts);
  const items = all.filter(apMatch);
  const days = [];
  let cur = null;
  items.forEach(x => { const key = new Date(x.ts).toDateString();
    if (!cur || cur.key !== key){ cur = {key, label: dayLabel(x.ts), items: []}; days.push(cur); } cur.items.push(x); });
  const row = x => {
    const sym = x.symbol ? `<span class="ap-sym">${esc(shortSym(x.symbol))}</span>` : "";
    const strat = x.strategy ? `<a class="ap-strat" href="${stratHref(x.strategy, x.symbol)}">${esc(x.strategy)}</a>` : "";
    const meta = strat || sym ? `<div class="ap-meta">${strat}${strat && sym ? " · " : ""}${sym}${x.venue ? ` · ${esc(venueTabName(x.venue))}` : ""}</div>` : "";
    const det = (x.det && x.det.length) ? `<div class="ap-det">${x.det.map(([k, v]) =>
      `<span class="ap-dkv"><span class="ap-dk">${esc(k)}</span><span class="ap-dv">${esc(String(v))}</span></span>`).join("")}</div>` : "";
    const tt = evTitle(x);
    return `<div class="ap-item"><span class="ap-ic ${x.type}" title="${esc(EV_WORD[x.type] || x.type)}">${EV_GLYPH[x.type] || ""}</span>
      <div class="ap-tx"><div class="ap-line"${tt ? ` title="${esc(tt)}"` : ""}>${evLine(x)}</div>${meta}${det}</div>
      <div class="ap-right">${evPnl(x)}<span class="ap-tm">${esc(fmtClock(x.ts))}</span></div></div>`;
  };
  const body = days.length ? days.map(d => `<section class="ap-day"><div class="ap-dayh">${esc(d.label)}</div>${d.items.map(row).join("")}</section>`).join("")
    : emptyState(EMPTY_ICONS.search, "No matching activity", "No events match these filters.");
  return `<div class="ap-wrap pagepad">
    <div class="ap-top ap-metaonly"><span class="ap-count">${items.length === all.length ? `${all.length}` : `${items.length} of ${all.length}`} event${all.length === 1 ? "" : "s"}</span></div>
    ${apFilters(all)}
    <div class="ap-timeline">${body}</div></div>`;
}
export function paintActivity(){
  const el = document.getElementById("v-activity");
  if (el) el.innerHTML = activityPage();
}
/* ── item C: the Positions page. Four tabs over the data we already have (positions state + the
   journal), scoped by the same global venue selector and Real | Paper switch as Overview. No new
   venue polling: open orders are the stop and target we track locally for each open position. ── */
function durWord(ms){ const s = Math.max(0, ms / 1000), d = s / 86400, h = s / 3600; return d >= 1 ? Math.round(d) + "d" : h >= 1 ? Math.round(h) + "h" : Math.max(1, Math.round(s / 60)) + "m"; }
function posEmpty(title, line){ return `<div class="pos-empty">${emptyState(EMPTY_ICONS.pos, title, line)}</div>`; }
function scopedJournal(){ return (tr().journal || []).filter(e => DV.gv === "all" || gvHas(e.connection)); }
function paperPositions(){
  return (D.paper || []).filter(t => t.position).map(t => ({symbol: t.symbol, side: t.position.side, strategy: t.strategy,
    connection: "Paper", entry: t.position.entry, price: null, stop: null, target: null, distPct: null, riskUsd: null,
    openPnl: null, openedAt: t.position.entry_ts ? tsMs(t.position.entry_ts) : null, qty: null}));
}
function sideBadge(side){ return side ? `<span class="pp-side ${side === "short" ? "s" : "l"}">${esc(side)}</span>` : ""; }
function mcard(l1, l2, l3){ return `<div class="pos-card"><div class="pc-l1">${l1}</div><div class="pc-l2">${l2}</div><div class="pc-l3">${l3}</div></div>`; }
// the Positions page shows a wide table on a desktop and a compact 3-line card per row on a phone
function posView(head, rows, cards, cls){
  return `<div class="pos-tbl ${cls || ""}"><table class="pm-table"><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>`
    + `<div class="pos-mcards">${cards}</div>`;
}
function joinDot(parts){ return parts.filter(Boolean).map(esc).join(" · "); }
function openPositionsTable(pos){
  if (!pos.length) return posEmpty("No open positions", "Nothing is open in this scope right now.");
  const sorted = pos.slice().sort((a, b) => (a.distPct ?? 1e9) - (b.distPct ?? 1e9));
  const cards = sorted.map(p => mcard(
    `${esc(shortSym(p.symbol))} ${sideBadge(p.side)}${fillUnknownTag(p)} <span class="pc-strat">${esc(p.strategy || "")}</span>`,
    `${isNum(p.entry) ? esc(fmtP(p.entry)) : "n/a"} → ${isNum(p.price) ? esc(fmtP(p.price)) : "n/a"} <span class="${toneOf(p.openPnl)}">${isNum(p.openPnl) ? esc(fmtUsdS(p.openPnl)) : "n/a"}</span>`,
    joinDot([isNum(p.stop) ? `stop ${fmtP(p.stop)}` : "", isNum(p.distPct) ? `${p.distPct.toFixed(1)}% to stop` : "", venueTabName(p.connection || "") || "", p.openedAt ? ago(p.openedAt) : ""])
  )).join("");
  // a total row: what is lost if every open stop hits at once (the sum of the Risk column). It never
  // sums across venues as a safety figure -- it is simply the total stop risk of what is shown.
  const risks = pos.filter(p => isNum(p.riskUsd));
  const totalRisk = risks.reduce((a, p) => a + p.riskUsd, 0);
  const totalRow = risks.length ? `<tr class="pm-total"><td colspan="8">If every stop hits</td><td class="num">${esc(fmtUsd(totalRisk))}</td><td></td><td></td></tr>` : "";
  const totalCard = risks.length ? mcard(`If every stop hits`, `<span class="down">${esc(fmtUsd(totalRisk))}</span> at risk across ${risks.length} open position${risks.length === 1 ? "" : "s"}`, "") : "";
  return posView(`<th>Market</th><th>Side</th><th>Strategy</th><th>Venue</th><th class="num">Entry</th><th class="num">Now</th><th class="num">Stop</th><th>To stop</th><th class="num">Risk</th><th class="num">P&amp;L</th><th class="num">Age</th>`, modalRows(pos) + totalRow, cards + totalCard);
}
// two journal events describe the same position when their venue, market, side and entry agree
function nearPx(a, b){ return isNum(a) && isNum(b) && Math.abs(a - b) <= Math.max(Math.abs(a), Math.abs(b)) * 1e-4 + 1e-9; }
function sameKey(a, b){ return (a.connection || null) === (b.connection || null) && a.symbol === b.symbol && (a.side || null) === (b.side || null) && nearPx(a.entry, b.entry); }
/* The "how it closed" label reads the journal and never upgrades it. A reason maps to stop / target /
   signal exit / reversed; a stop or target is only kept when the exit price actually sits within 25%
   of the entry-to-stop (or entry-to-target) distance of the paired stop or target. Otherwise, or when
   there is nothing to check against, it downgrades to "closed at the exchange" (so an old journal that
   calls a profitable short exit a "stop-loss hit" is not shown as a stop). */
function closedLabel(e, op){
  const r = String(e.reason || e.exit_reason || "").toLowerCase();
  let cand;
  if (/revers/.test(r)) cand = "reversed";
  else if (/stop/.test(r)) cand = "stop";
  else if (/target/.test(r)) cand = "target";
  else if (/signal|exit/.test(r)) cand = "signal exit";
  else return "closed at the exchange";
  if (cand === "stop" || cand === "target"){
    const px = op ? (cand === "stop" ? op.stop : op.target) : null;
    if (!isNum(px) || !isNum(e.exit) || !isNum(e.entry)) return "closed at the exchange";
    if (!(Math.abs(e.exit - px) <= Math.abs(e.entry - px) * 0.25)) return "closed at the exchange";
  }
  return cand;
}
/* Past positions, read faithfully from the journal: a closed event, paired with the latest earlier
   "opened" of the same venue, strategy, market and entry for its opened-at, stop and target. A close
   whose position is still open now is left out; an unfilled close (exit null) that a real fill follows
   within 120s is dropped as a duplicate of that fill. */
function pastPositions(){
  const journal = scopedJournal();
  const opened = journal.filter(e => e.event === "opened");
  const openNow = scopedPositions();
  const closed = journal.filter(e => e.event === "closed").sort((a, b) => (a.at || 0) - (b.at || 0));
  const rows = [];
  closed.forEach((e, i) => {
    if (openNow.some(p => sameKey(p, e))) return;                       // (e) still open now
    if (e.exit == null){                                               // (b) duplicate of a later fill
      const dup = closed.some((f, j) => j > i && f.exit != null && sameKey(f, e) && isNum(f.at) && isNum(e.at) && f.at - e.at >= 0 && f.at - e.at <= 120);
      if (dup) return;
    }
    const op = opened                                                 // (a) pair with latest earlier open
      .filter(o => (o.connection || null) === (e.connection || null) && o.strategy === e.strategy && o.symbol === e.symbol && nearPx(o.entry, e.entry) && (!isNum(o.at) || !isNum(e.at) || o.at <= e.at))
      .sort((a, b) => (b.at || 0) - (a.at || 0))[0] || null;
    rows.push({e, op});
  });
  rows.sort((a, b) => (b.e.at || 0) - (a.e.at || 0));                  // newest first
  return rows;
}
function pastPositionsTable(){
  const rows = pastPositions();
  if (!rows.length) return posEmpty("No closed positions yet", "Closed trades show here as they settle.");
  const body = rows.map(({e, op}) => {
    const openedMs = op ? (op.opened_at != null ? tsMs(op.opened_at) : (op.at != null ? tsMs(op.at) : null)) : null;
    const closedMs = e.at != null ? tsMs(e.at) : null;
    const held = openedMs != null && closedMs != null ? durWord(closedMs - openedMs) : "n/a";
    const noFill = e.exit == null;
    const est = e.estimated === true ? ` <span class="pp-est" title="Estimated, not a venue fill">est.</span>` : "";
    return `<tr>
      <td class="pm-mkt" data-label="Market">${esc(shortSym(e.symbol || ""))}</td>
      <td data-label="Side">${e.side ? `<span class="pp-side ${e.side === "short" ? "s" : "l"}">${esc(e.side)}</span>` : "n/a"}</td>
      <td data-label="Strategy">${e.strategy ? `<a class="pm-strat" href="${stratHref(e.strategy, e.symbol)}">${esc(e.strategy)}</a>` : "n/a"}</td>
      <td class="mut" data-label="Venue">${esc(venueTabName(e.connection || "") || "n/a")}</td>
      <td class="num" data-label="Entry">${isNum(e.entry) ? fmtP(e.entry) : "n/a"}</td>
      <td class="num ${noFill ? "mut" : ""}" data-label="Exit">${noFill ? "no fill recorded" : (isNum(e.exit) ? fmtP(e.exit) : "n/a")}</td>
      <td class="num ${noFill ? "" : toneOf(e.pnl)}" data-label="P&L">${noFill || !isNum(e.pnl) ? "n/a" : fmtUsdS(e.pnl)}${est}</td>
      <td class="num mut" data-label="Opened">${openedMs != null ? esc(ago(openedMs)) : "n/a"}</td>
      <td class="num mut" data-label="Held">${esc(held)}</td>
      <td data-label="How it closed">${esc(closedLabel(e, op))}</td></tr>`;
  }).join("");
  const cards = rows.map(({e, op}) => {
    const openedMs = op ? (op.opened_at != null ? tsMs(op.opened_at) : (op.at != null ? tsMs(op.at) : null)) : null;
    const closedMs = e.at != null ? tsMs(e.at) : null;
    const held = openedMs != null && closedMs != null ? durWord(closedMs - openedMs) : "n/a";
    const noFill = e.exit == null;
    const est = e.estimated === true ? ` <span class="pp-est" title="Estimated, not a venue fill">est.</span>` : "";
    const pnl = noFill || !isNum(e.pnl) ? `<span class="mut">n/a</span>` : `<span class="${toneOf(e.pnl)}">${esc(fmtUsdS(e.pnl))}</span>`;
    return mcard(
      `${esc(shortSym(e.symbol || ""))} ${sideBadge(e.side)} <span class="pc-strat">${esc(e.strategy || "")}</span>`,
      `${isNum(e.entry) ? esc(fmtP(e.entry)) : "n/a"} to ${noFill ? "no fill recorded" : (isNum(e.exit) ? esc(fmtP(e.exit)) : "n/a")}  ${pnl}${est}`,
      joinDot([closedLabel(e, op), `held ${held}`, venueTabName(e.connection || "") || ""])
    );
  }).join("");
  return posView(`<th>Market</th><th>Side</th><th>Strategy</th><th>Venue</th><th class="num">Entry</th><th class="num">Exit</th><th class="num">P&amp;L</th><th>Opened</th><th>Held</th><th>How it closed</th>`, body, cards);
}
export function positionsPage(){
  if (!conns().length) DV.heroMode = "paper";   // paper only when nothing is connected
  const paper = DV.heroMode === "paper", pt = paperTotals();
  const tab = DV.posTab || "open";
  const pos = paper ? paperPositions() : scopedPositions();
  const simCap = `<div class="pos-cap">Paper tracks are simulated, so they keep no venue orders or order journal.</div>`;
  // two tabs only (review step 4): Open orders was 100% derived from the open positions (the same stop
  // and target already on each row), and Order history was the Activity page re-tabulated. Both are
  // cut; Past positions, with "how it closed", is promoted beside Open positions.
  const tabs = [["open", "Open positions"], ["past", "Past positions"]];
  const tabBar = `<div class="pos-tabs" role="tablist" aria-label="Positions tabs">${tabs.map(([k, l]) =>
    `<button class="pos-tab${tab === k ? " on" : ""}" type="button" role="tab" aria-selected="${tab === k}" data-postab="${k}">${l}</button>`).join("")}</div>`;
  let body;
  if (tab === "past") body = paper ? simCap + posEmpty("No closed paper positions here", "Follow a track on the Desk Paper stage for its trades.") : pastPositionsTable();
  else body = openPositionsTable(pos);
  return `<div class="pos-wrap pagepad"><div class="pos-bar"><div class="pos-ctl">${gvBar()}${heroToggle(!!pt)}</div></div>
    <div class="pos-tabwrap">${tabBar}</div><div class="pos-body">${body}</div></div>`;
}
export function paintPositions(){
  const el = document.getElementById("v-positions");
  if (el) el.innerHTML = positionsPage();
}
/* ── the Claude actions page (item 64): every action Claude took, in one place, filterable by type,
   searchable and date-filtered, newest first, with the same colour-coded icons and keywords as the
   Desk card. Built only from the journal's Claude-attributed actions. ── */
export function claudeType(e){
  if (!e) return "other";
  if (e.event === "built") return "build";
  if (e.event === "backtest") return "backtest";
  if (e.event === "deployment"){ const k = e.event_kind || e.kind; return (k === "live" || k === "stopped") ? "live" : "paper"; }
  if (e.event === "trade_settings") return "trade settings";
  if (e.event === "limits_set" || e.event === "switch_off_rule") return "limits";   // a switch-off rule is a limit the user chose
  if (e.event === "kill_switch") return "kill";
  if (e.event === "news_check") return "news";
  return "other";
}
export const claudeKey = e => `${e.at || 0}|${e.event || ""}|${e.event_kind || e.kind || ""}|${e.strategy || ""}|${e.symbol || ""}`;
// two filter chips only: "Everything", and "Risk changes" (the limit, live and kill actions that
// change what can trade or how much it can lose). The old eight per-type chips were noise.
const CP_CHIPS = [["all", "Everything"], ["risk", "Risk changes"]];
const CP_RISK = new Set(["limits", "live", "kill"]);
export function claudeActionItems(){
  return (tr().journal || []).filter(isClaudeAction).map(e => ({e, ts: (e.at || 0) * 1000, type: claudeType(e)}));
}
// collapse a bulk flip: several "Mode" changes to the same mode within five minutes become one row
// ("Set 40 markets to AUTO"). Expects items newest-first.
function cpCollapse(items){
  const out = [], WIN = 5 * 60 * 1000;
  for (const it of items){
    const prev = out[out.length - 1];
    if (it.type === "trade settings" && prev && prev.type === "trade settings"
        && (prev.e.mode || "") === (it.e.mode || "") && Math.abs(prev.ts - it.ts) <= WIN){
      prev.bulk = (prev.bulk || [prev.e.symbol]).concat(it.e.symbol);
      continue;
    }
    out.push({...it});
  }
  return out;
}
function cpInWindow(ts){
  const w = DV.cp.when;
  if (w === "today"){ const d = new Date(); d.setHours(0, 0, 0, 0); return ts >= d.getTime(); }
  if (w === "7d") return ts >= Date.now() - 7 * 864e5;
  if (w === "30d") return ts >= Date.now() - 30 * 864e5;
  return true;
}
function cpMatch(it){
  if (!cpInWindow(it.ts)) return false;
  if (DV.cp.type === "risk" && !CP_RISK.has(it.type)) return false;
  const q = (DV.cp.q || "").trim().toLowerCase();
  if (!q) return true;
  const e = it.e;
  return `${e.strategy || ""} ${e.symbol || ""} ${e.event || ""} ${it.type}`.toLowerCase().includes(q);
}
/* ── item D: the Agents roster. Which agents (Claude, Codex, Grok, others) can drive this desk, each
   with its own brand mark, whether it has connected (acted), when it was last seen, and the model it
   reported (OPENTRADINGAGENTS_MODEL). "Connect" shows install steps, NEVER a key. ── */
// Item 5: the agents' original brand marks, inlined from Simple Icons (CC0). Claude in its clay
// brand colour; OpenAI and X are monochrome brands drawn in the current text colour so they read in
// both themes. A generic robot stands in for any other agent.
const SI_CLAUDE = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m4.7144 15.9555 4.7174-2.6471.079-.2307-.079-.1275h-.2307l-.7893-.0486-2.6956-.0729-2.3375-.0971-2.2646-.1214-.5707-.1215-.5343-.7042.0546-.3522.4797-.3218.686.0608 1.5179.1032 2.2767.1578 1.6514.0972 2.4468.255h.3886l.0546-.1579-.1336-.0971-.1032-.0972L6.973 9.8356l-2.55-1.6879-1.3356-.9714-.7225-.4918-.3643-.4614-.1578-1.0078.6557-.7225.8803.0607.2246.0607.8925.686 1.9064 1.4754 2.4893 1.8336.3643.3035.1457-.1032.0182-.0728-.164-.2733-1.3539-2.4467-1.445-2.4893-.6435-1.032-.17-.6194c-.0607-.255-.1032-.4674-.1032-.7285L6.287.1335 6.6997 0l.9957.1336.419.3642.6192 1.4147 1.0018 2.2282 1.5543 3.0296.4553.8985.2429.8318.091.255h.1579v-.1457l.1275-1.706.2368-2.0947.2307-2.6957.0789-.7589.3764-.9107.7468-.4918.5828.2793.4797.686-.0668.4433-.2853 1.8517-.5586 2.9021-.3643 1.9429h.2125l.2429-.2429.9835-1.3053 1.6514-2.0643.7286-.8196.85-.9046.5464-.4311h1.0321l.759 1.1293-.34 1.1657-1.0625 1.3478-.8804 1.1414-1.2628 1.7-.7893 1.36.0729.1093.1882-.0183 2.8535-.607 1.5421-.2794 1.8396-.3157.8318.3886.091.3946-.3278.8075-1.967.4857-2.3072.4614-3.4364.8136-.0425.0304.0486.0607 1.5482.1457.6618.0364h1.621l3.0175.2247.7892.522.4736.6376-.079.4857-1.2142.6193-1.6393-.3886-3.825-.9107-1.3113-.3279h-.1822v.1093l1.0929 1.0686 2.0035 1.8092 2.5075 2.3314.1275.5768-.3218.4554-.34-.0486-2.2039-1.6575-.85-.7468-1.9246-1.621h-.1275v.17l.4432.6496 2.3436 3.5214.1214 1.0807-.17.3521-.6071.2125-.6679-.1214-1.3721-1.9246L14.38 17.959l-1.1414-1.9428-.1397.079-.674 7.2552-.3156.3703-.7286.2793-.6071-.4614-.3218-.7468.3218-1.4753.3886-1.9246.3157-1.53.2853-1.9004.17-.6314-.0121-.0425-.1397.0182-1.4328 1.9672-2.1796 2.9446-1.7243 1.8456-.4128.164-.7164-.3704.0667-.6618.4008-.5889 2.386-3.0357 1.4389-1.882.929-1.0868-.0062-.1579h-.0546l-6.3385 4.1164-1.1293.1457-.4857-.4554.0608-.7467.2307-.2429 1.9064-1.3114Z"/></svg>`;
const SI_OPENAI = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M22.2819 9.8211a5.9847 5.9847 0 0 0-.5157-4.9108 6.0462 6.0462 0 0 0-6.5098-2.9A6.0651 6.0651 0 0 0 4.9807 4.1818a5.9847 5.9847 0 0 0-3.9977 2.9 6.0462 6.0462 0 0 0 .7427 7.0966 5.98 5.98 0 0 0 .511 4.9107 6.051 6.051 0 0 0 6.5146 2.9001A5.9847 5.9847 0 0 0 13.2599 24a6.0557 6.0557 0 0 0 5.7718-4.2058 5.9894 5.9894 0 0 0 3.9977-2.9001 6.0557 6.0557 0 0 0-.7475-7.0729zm-9.022 12.6081a4.4755 4.4755 0 0 1-2.8764-1.0408l.1419-.0804 4.7783-2.7582a.7948.7948 0 0 0 .3927-.6813v-6.7369l2.02 1.1686a.071.071 0 0 1 .038.052v5.5826a4.504 4.504 0 0 1-4.4945 4.4944zm-9.6607-4.1254a4.4708 4.4708 0 0 1-.5346-3.0137l.142.0852 4.783 2.7582a.7712.7712 0 0 0 .7806 0l5.8428-3.3685v2.3324a.0804.0804 0 0 1-.0332.0615L9.74 19.9502a4.4992 4.4992 0 0 1-6.1408-1.6464zM2.3408 7.8956a4.485 4.485 0 0 1 2.3655-1.9728V11.6a.7664.7664 0 0 0 .3879.6765l5.8144 3.3543-2.0201 1.1685a.0757.0757 0 0 1-.071 0l-4.8303-2.7865A4.504 4.504 0 0 1 2.3408 7.872zm16.5963 3.8558L13.1038 8.364 15.1192 7.2a.0757.0757 0 0 1 .071 0l4.8303 2.7913a4.4944 4.4944 0 0 1-.6765 8.1042v-5.6772a.79.79 0 0 0-.407-.667zm2.0107-3.0231l-.142-.0852-4.7735-2.7818a.7759.7759 0 0 0-.7854 0L9.409 9.2297V6.8974a.0662.0662 0 0 1 .0284-.0615l4.8303-2.7866a4.4992 4.4992 0 0 1 6.6802 4.66zM8.3065 12.863l-2.02-1.1638a.0804.0804 0 0 1-.038-.0567V6.0742a4.4992 4.4992 0 0 1 7.3757-3.4537l-.142.0805L8.704 5.459a.7948.7948 0 0 0-.3927.6813zm1.0976-2.3654l2.602-1.4998 2.6069 1.4998v2.9994l-2.5974 1.4997-2.6067-1.4997Z"/></svg>`;
// GrokBot's mark (xAI), the exact SVG from Fortell's own connect page (data-brand="grok"), inlined
// monochrome in the current text colour so it reads in both themes.
const SI_GROKBOT = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M9.27 15.29l7.978-5.897c.391-.29.95-.177 1.137.272.98 2.369.542 5.215-1.41 7.169-1.951 1.954-4.667 2.382-7.149 1.406l-2.711 1.257c3.889 2.661 8.611 2.003 11.562-.953 2.341-2.344 3.066-5.539 2.388-8.42l.006.007c-.983-4.232.242-5.924 2.75-9.383.06-.082.12-.164.179-.248l-3.301 3.305v-.01L9.267 15.292M7.623 16.723c-2.792-2.67-2.31-6.801.071-9.184 1.761-1.763 4.647-2.483 7.166-1.425l2.705-1.25a7.808 7.808 0 00-1.829-1A8.975 8.975 0 005.984 5.83c-2.533 2.536-3.33 6.436-1.962 9.764 1.022 2.487-.653 4.246-2.34 6.022-.599.63-1.199 1.259-1.682 1.925l7.62-6.815"/></svg>`;
// Other agent: the lucide "plug" mark from Fortell's connect page (data-brand="unknown").
const LOGO_PLUG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/></svg>`;
// Antigravity (Google): the official brand mark from antigravity.google (its /favicon.svg), inlined
// with its original colours. Kept ready so the def can carry the real logo if Antigravity is added
// to the roster later.
const LOGO_ANTIGRAV = `<svg viewBox="0 0 136 136" fill="none" aria-hidden="true" xmlns="http://www.w3.org/2000/svg"><circle cx="68" cy="68" r="65" fill="#FFFFFF"/><g transform="translate(12 10)"><path d="M89.6992 93.695C94.3659 97.195 101.366 94.8617 94.9492 88.445C75.6992 69.7783 79.7825 18.445 55.8659 18.445C31.9492 18.445 36.0325 69.7783 16.7825 88.445C9.78251 95.445 17.3658 97.195 22.0325 93.695C40.1159 81.445 38.9492 59.8617 55.8659 59.8617C72.7825 59.8617 71.6159 81.445 89.6992 93.695Z" fill="#3186FF"/><mask id="ag_fav_m" style="mask-type:alpha" maskUnits="userSpaceOnUse" x="13" y="18" width="85" height="78"><path d="M89.6992 93.695C94.3659 97.195 101.366 94.8617 94.9492 88.445C75.6992 69.7783 79.7825 18.445 55.8659 18.445C31.9492 18.445 36.0325 69.7783 16.7825 88.445C9.78251 95.445 17.3658 97.195 22.0325 93.695C40.1159 81.445 38.9492 59.8617 55.8659 59.8617C72.7825 59.8617 71.6159 81.445 89.6992 93.695Z" fill="black"/></mask><g mask="url(#ag_fav_m)"><g filter="url(#ag_fav_f0)"><ellipse cx="22.7873" cy="26.8098" rx="22.7873" ry="26.8098" transform="matrix(-0.112784 0.99362 -0.99362 -0.112781 66.2473 -15.5344)" fill="#FFE432"/></g><g filter="url(#ag_fav_f1)"><ellipse cx="96.491" cy="35.1231" rx="29.5007" ry="30.1492" transform="rotate(76.9243 96.491 35.1231)" fill="#FC413D"/></g><g filter="url(#ag_fav_f2)"><ellipse cx="9.02988" cy="41.6647" rx="30.832" ry="39.9417" transform="rotate(74.1257 9.02988 41.6647)" fill="#00B95C"/></g><g filter="url(#ag_fav_f3)"><ellipse cx="11.2212" cy="42.8915" rx="30.22" ry="33.2695" transform="rotate(45.6065 11.2212 42.8915)" fill="#00B95C"/></g><g filter="url(#ag_fav_f4)"><ellipse cx="75.7546" cy="104.822" rx="29.0177" ry="27.943" transform="rotate(76.9243 75.7546 104.822)" fill="#3186FF"/></g><g filter="url(#ag_fav_f5)"><ellipse cx="33.5661" cy="35.4043" rx="33.5661" ry="35.4043" transform="matrix(-0.409539 0.912293 -0.912294 -0.409537 101.25 -15.1674)" fill="#FBBC04"/></g><g filter="url(#ag_fav_f6)"><path d="M2.56802 149.695C-15.8116 142.48 15.5987 83.1163 23.4093 63.2203C31.22 43.3244 52.4514 33.0447 70.831 40.26C89.2107 47.4753 110.996 87.2162 103.185 107.112C95.3742 127.008 20.9477 156.91 2.56802 149.695Z" fill="#3186FF"/></g><g filter="url(#ag_fav_f7)"><path d="M113.934 75.8079C109.013 81.5509 96.1724 78.6224 85.253 69.2667C74.3335 59.911 69.4704 47.6711 74.391 41.928C79.3116 36.185 92.1525 39.1136 103.072 48.4692C113.991 57.8249 118.855 70.0648 113.934 75.8079Z" fill="#749BFF"/></g><g filter="url(#ag_fav_f8)"><ellipse cx="92.611" cy="23.7962" rx="44.2411" ry="27.5016" transform="rotate(34.0763 92.611 23.7962)" fill="#FC413D"/></g><g filter="url(#ag_fav_f9)"><ellipse cx="23.4949" cy="29.5887" rx="23.7071" ry="13.7869" transform="rotate(112.516 23.4949 29.5887)" fill="#FFEE48"/></g></g></g><defs><filter id="ag_fav_f0" x="2.49348" y="-26.5423" width="69.0899" height="61.2525" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="3.89034"/></filter><filter id="ag_fav_f1" x="28.7524" y="-32.0333" width="135.477" height="134.313" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="18.8078"/></filter><filter id="ag_fav_f2" x="-62.2884" y="-21.9253" width="142.637" height="127.18" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="15.9884"/></filter><filter id="ag_fav_f3" x="-52.5697" y="-20.8346" width="127.582" height="127.452" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="15.9884"/></filter><filter id="ag_fav_f4" x="17.3619" y="45.4646" width="116.786" height="118.715" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="15.1937"/></filter><filter id="ag_fav_f5" x="-7.44765" y="-60.4737" width="125.303" height="122.858" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="13.7698"/></filter><filter id="ag_fav_f6" x="-27.7086" y="13.3597" width="157.119" height="162.029" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="12.297"/></filter><filter id="ag_fav_f7" x="50.4638" y="16.981" width="87.3973" height="83.7738" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="11.0036"/></filter><filter id="ag_fav_f8" x="34.2604" y="-28.457" width="116.701" height="104.506" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="9.29385"/></filter><filter id="ag_fav_f9" x="-15.1522" y="-15.9493" width="77.2941" height="91.076" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="11.5027"/></filter></defs></svg>`;
// nobody was recorded: a question mark, so it is not mistaken for the "other agent" plug
const LOGO_NONE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 8.5a4 4 0 1 1 5.6 3.7c-1.1.5-1.6 1.2-1.6 2.3v.5"/><path d="M12 19.5v.01"/></svg>`;
const LOGO_AGENT = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><rect x="5" y="8" width="14" height="10" rx="2.6"/><path d="M12 8V5M9.6 13h.01M14.4 13h.01"/></svg>`;
// Gemini (Google): a generic four-point spark, drawn monochrome in the current text colour
const LOGO_GEMINI = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2c.35 5.1 4.9 9.65 10 10-5.1.35-9.65 4.9-10 10-.35-5.1-4.9-9.65-10-10 5.1-.35 9.65-4.9 10-10z"/></svg>`;
// Cursor (Anysphere), GitHub Copilot and Windsurf: the exact marks from Simple Icons (CC0), drawn
// monochrome in the current text colour so they read in both themes.
const SI_CURSOR = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M11.503.131 1.891 5.678a.84.84 0 0 0-.42.726v11.188c0 .3.162.575.42.724l9.609 5.55a1 1 0 0 0 .998 0l9.61-5.55a.84.84 0 0 0 .42-.724V6.404a.84.84 0 0 0-.42-.726L12.497.131a1.01 1.01 0 0 0-.996 0M2.657 6.338h18.55c.263 0 .43.287.297.515L12.23 22.918c-.062.107-.229.064-.229-.06V12.335a.59.59 0 0 0-.295-.51l-9.11-5.257c-.109-.063-.064-.23.061-.23"/></svg>`;
const SI_COPILOT = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M23.922 16.997C23.061 18.492 18.063 22.02 12 22.02 5.937 22.02.939 18.492.078 16.997A.641.641 0 0 1 0 16.741v-2.869a.883.883 0 0 1 .053-.22c.372-.935 1.347-2.292 2.605-2.656.167-.429.414-1.055.644-1.517a10.098 10.098 0 0 1-.052-1.086c0-1.331.282-2.499 1.132-3.368.397-.406.89-.717 1.474-.952C7.255 2.937 9.248 1.98 11.978 1.98c2.731 0 4.767.957 6.166 2.093.584.235 1.077.546 1.474.952.85.869 1.132 2.037 1.132 3.368 0 .368-.014.733-.052 1.086.23.462.477 1.088.644 1.517 1.258.364 2.233 1.721 2.605 2.656a.841.841 0 0 1 .053.22v2.869a.641.641 0 0 1-.078.256Zm-11.75-5.992h-.344a4.359 4.359 0 0 1-.355.508c-.77.947-1.918 1.492-3.508 1.492-1.725 0-2.989-.359-3.782-1.259a2.137 2.137 0 0 1-.085-.104L4 11.746v6.585c1.435.779 4.514 2.179 8 2.179 3.486 0 6.565-1.4 8-2.179v-6.585l-.098-.104s-.033.045-.085.104c-.793.9-2.057 1.259-3.782 1.259-1.59 0-2.738-.545-3.508-1.492a4.359 4.359 0 0 1-.355-.508Zm2.328 3.25c.549 0 1 .451 1 1v2c0 .549-.451 1-1 1-.549 0-1-.451-1-1v-2c0-.549.451-1 1-1Zm-5 0c.549 0 1 .451 1 1v2c0 .549-.451 1-1 1-.549 0-1-.451-1-1v-2c0-.549.451-1 1-1Zm3.313-6.185c.136 1.057.403 1.913.878 2.497.442.544 1.134.938 2.344.938 1.573 0 2.292-.337 2.657-.751.384-.435.558-1.15.558-2.361 0-1.14-.243-1.847-.705-2.319-.477-.488-1.319-.862-2.824-1.025-1.487-.161-2.192.138-2.533.529-.269.307-.437.808-.438 1.578v.021c0 .265.021.562.063.893Zm-1.626 0c.042-.331.063-.628.063-.894v-.02c-.001-.77-.169-1.271-.438-1.578-.341-.391-1.046-.69-2.533-.529-1.505.163-2.347.537-2.824 1.025-.462.472-.705 1.179-.705 2.319 0 1.211.175 1.926.558 2.361.365.414 1.084.751 2.657.751 1.21 0 1.902-.394 2.344-.938.475-.584.742-1.44.878-2.497Z"/></svg>`;
const SI_WINDSURF = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M23.55 5.067c-1.2038-.002-2.1806.973-2.1806 2.1765v4.8676c0 .972-.8035 1.7594-1.7597 1.7594-.568 0-1.1352-.286-1.4718-.7659l-4.9713-7.1003c-.4125-.5896-1.0837-.941-1.8103-.941-1.1334 0-2.1533.9635-2.1533 2.153v4.8957c0 .972-.7969 1.7594-1.7596 1.7594-.57 0-1.1363-.286-1.4728-.7658L.4076 5.1598C.2822 4.9798 0 5.0688 0 5.2882v4.2452c0 .2147.0656.4228.1884.599l5.4748 7.8183c.3234.462.8006.8052 1.3509.9298 1.3771.313 2.6446-.747 2.6446-2.0977v-4.893c0-.972.7875-1.7593 1.7596-1.7593h.003a1.798 1.798 0 0 1 1.4718.7658l4.9723 7.0994c.4135.5905 1.05.941 1.8093.941 1.1587 0 2.1515-.9645 2.1515-2.153v-4.8948c0-.972.7875-1.7594 1.7596-1.7594h.194a.22.22 0 0 0 .2204-.2202v-4.622a.22.22 0 0 0-.2203-.2203Z"/></svg>`;
// each install step is a short line plus an optional copyable command block, for the Connect modal
const STEP_IC = {
  install: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v11M7.5 10.5 12 15l4.5-4.5M5 20h14"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h3.5l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  tag: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 11.5 11 4l8.5 8.5-7.5 7.5-8.5-8.5z"/><circle cx="7.6" cy="7.6" r="1.1" fill="currentColor" stroke="none"/></svg>',
  chip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M10 3v2M14 3v2M10 19v2M14 19v2M3 10h2M3 14h2M19 10h2M19 14h2"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v10H9.5L5 19v-4H4z"/></svg>',
};
// one short line a naming step shows below its command: the saved name is one per computer, so two
// agents on one computer would both be credited to it unless each sets OPENTRADINGAGENTS_AGENT.
const NAME_NOTE = "One name is saved per computer. To run two agents here, set OPENTRADINGAGENTS_AGENT for each instead; it wins over the saved name.";
// the optional model line, shown once per modal (never a numbered step): the var name, no copyable
// command with a placeholder. The user fills a value only if they want the model shown.
const ACM_MODEL_VAR = "OPENTRADINGAGENTS_MODEL";
// each install step: an icon, a short line, a copyable command where there is one (never a placeholder,
// except "Other agent", where the user fills in a name), and an optional note below the command. No
// skills are copied: each agent reads AGENTS.md (Gemini reads GEMINI.md, Copilot reads
// .github/copilot-instructions.md) from the cloned folder, so the steps clone, open, name and check.
const AGENT_HOW_GENERIC = [
  {ic: "install", text: "Clone this repo. Your agent reads AGENTS.md from the cloned folder.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
  {ic: "folder", text: "Tell your agent to read AGENTS.md and run the CLI with python3 bin/opentradingagents."},
  {ic: "tag", text: "Name it once so the desk credits its actions. Fill in a short name.", cmd: "python3 bin/opentradingagents agent --set <name>", note: NAME_NOTE},
  {ic: "chat", text: "Ask it: what can opentradingagents do? The right answer confirms it."},
];
// The roster: any agent that can run this desk's commands can drive it. Each journal source maps to
// the first entry whose `re` matches, so specific entries precede the "other" catch-all. The legacy
// journal value "claude" maps to Claude Code; a missing source is credited to no one, never Claude.
const AGENT_DEFS = [
  {key: "claudecode", name: "Claude Code", by: "Anthropic", re: /claude|anthropic/, color: "#d97757", logo: SI_CLAUDE,
   how: [{ic: "install", text: "In Claude Code, add the opentradingagents marketplace.", cmd: "/plugin marketplace add FortellFi/opentradingagents"},
         {ic: "install", text: "Then install the plugin.", cmd: "/plugin install opentradingagents@opentradingagents"},
         {ic: "chat", text: "Start a new conversation and ask: what can opentradingagents do? The plugin loads only in a new conversation. Claude Code is named for itself, so no name step is needed."}]},
  {key: "codex", name: "Codex", by: "OpenAI", re: /codex/, color: "", mono: true, logo: SI_OPENAI,
   how: [{ic: "install", text: "Ask Codex to clone this repo. It reads AGENTS.md from the cloned folder.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
         {ic: "folder", text: "Open the folder and start Codex in it.", cmd: "cd opentradingagents && codex"},
         {ic: "tag", text: "Name it once so the desk credits its actions to Codex.", cmd: "python3 bin/opentradingagents agent --set codex", note: NAME_NOTE},
         {ic: "chat", text: "Ask it: what can opentradingagents do? The right answer confirms it."}]},
  {key: "cursor", name: "Cursor", by: "Anysphere", re: /cursor/, color: "", mono: true, logo: SI_CURSOR,
   how: [{ic: "install", text: "Clone this repo. Cursor reads AGENTS.md from the cloned folder.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
         {ic: "folder", text: "Open the cloned folder in Cursor with File then Open Folder."},
         {ic: "tag", text: "Name it once so the desk credits its actions to Cursor.", cmd: "python3 bin/opentradingagents agent --set cursor", note: NAME_NOTE},
         {ic: "chat", text: "In Agent chat, ask: what can opentradingagents do? The right answer confirms it."}]},
  {key: "gemini-cli", name: "Gemini CLI", by: "Google", re: /gemini/, color: "", mono: true, logo: LOGO_GEMINI,
   how: [{ic: "install", text: "Clone this repo. Gemini CLI reads GEMINI.md, which points to AGENTS.md.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
         {ic: "folder", text: "Open the folder and start Gemini CLI in it.", cmd: "cd opentradingagents && gemini"},
         {ic: "tag", text: "Name it once so the desk credits its actions to Gemini CLI.", cmd: "python3 bin/opentradingagents agent --set gemini-cli", note: NAME_NOTE},
         {ic: "chat", text: "Ask it: what can opentradingagents do? The right answer confirms it."}]},
  {key: "copilot", name: "GitHub Copilot", by: "GitHub", re: /copilot/, color: "", mono: true, logo: SI_COPILOT,
   how: [{ic: "install", text: "Clone this repo. Copilot reads .github/copilot-instructions.md, which points to AGENTS.md.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
         {ic: "folder", text: "Open the cloned folder in VS Code with File then Open Folder."},
         {ic: "tag", text: "Name it once so the desk credits its actions to Copilot.", cmd: "python3 bin/opentradingagents agent --set copilot", note: NAME_NOTE},
         {ic: "chat", text: "In Copilot Chat, ask: what can opentradingagents do? The right answer confirms it."}]},
  {key: "windsurf", name: "Windsurf", by: "Windsurf", re: /windsurf/, color: "", mono: true, logo: SI_WINDSURF,
   how: [{ic: "install", text: "Clone this repo. Windsurf reads AGENTS.md from the cloned folder.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
         {ic: "folder", text: "Open the cloned folder in Windsurf with File then Open Folder."},
         {ic: "tag", text: "Name it once so the desk credits its actions to Windsurf.", cmd: "python3 bin/opentradingagents agent --set windsurf", note: NAME_NOTE},
         {ic: "chat", text: "Ask Cascade: what can opentradingagents do? The right answer confirms it."}]},
  {key: "grokbot", name: "GrokBot", by: "xAI", re: /grok|xai/, color: "", mono: true, logo: SI_GROKBOT,
   how: [{ic: "install", text: "Ask GrokBot to clone this repo and read AGENTS.md.", cmd: "git clone https://github.com/FortellFi/opentradingagents.git"},
         {ic: "tag", text: "Name it once so its actions are credited to GrokBot.", cmd: "python3 bin/opentradingagents agent --set grokbot"},
         {ic: "chat", text: "GrokBot runs on its own cloud computer, so to see its dashboard from your own browser follow \"See the dashboard from another device\" in INSTALL.md."}]},
  // a command typed with no agent marker: we cannot tell whether a person or an agent ran it, so it
  // reads "Command line", never a named agent
  {key: "cli", name: "Command line", by: "", re: /^cli$/, color: "", mono: true, logo: LOGO_AGENT, how: AGENT_HOW_GENERIC},
  {key: "other", name: "Other agent", by: "", re: /./, color: "", mono: true, logo: LOGO_PLUG, how: AGENT_HOW_GENERIC},
];
// the agents offered in the Connect window's chooser row: every def except the bare command line,
// which is not an agent anyone connects.
const AGENT_TAB_DEFS = AGENT_DEFS.filter(d => d.key !== "cli");
const AGENT_GENERIC = {key: "other", name: "Agent", by: "", color: "", mono: true, logo: LOGO_AGENT, how: AGENT_HOW_GENERIC};
// map a journal source to its brand definition (or a generic agent), for marks, badges and the modal.
// A missing source is credited to no one: it reads "Not recorded", never Claude. The legacy literal
// "claude" still reads as Claude Code (its def's `re` matches).
function agentBrand(src){ const s = String(src || "").toLowerCase();
  if (!s) return {...AGENT_GENERIC, name: "Not recorded", logo: LOGO_NONE};
  return AGENT_DEFS.find(d => d.re.test(s)) || {...AGENT_GENERIC, name: src}; }
function agentRoster(){
  const journal = (tr().journal || []).filter(isClaudeAction);
  const rows = AGENT_DEFS.map(d => ({...d, events: []}));
  // each source maps to the first matching def; the "other" catch-all collects anything unrecognised.
  // an entry with no source (a legacy deployment row) is credited to no one, so it is never a card.
  journal.forEach(e => { const src = String(e.source || "").toLowerCase();
    if (!src) return;
    const d = rows.find(x => x.re.test(src)); if (d) d.events.push(e);
  });
  // only agents that have actually driven this desk are listed -- no empty "not connected" cards and no
  // "not available yet" placeholder. A bare command line ("cli") is not an agent, so it is never a card
  // here (its actions still appear in the log below), and an agent is dropped if its only actions are cli.
  const active = rows.filter(a => a.events.length > 0 && a.key !== "cli");
  const sub = `<span class="ar-sub">Any agent that can run this desk's commands can drive it. More than one can connect at once.</span>`;
  // the generic connect links open the window on the first choice (Claude Code), with the full agent
  // row, so the user can look at another. Only an unknown agent's own card opens on "Other agent".
  const connect = `<div class="ar-foot"><button class="agent-connectlink" data-agentmodal="claudecode">+ Connect another agent</button></div>`;
  if (!active.length){
    return `<section class="agents-roster"><div class="ar-h"><h2>Agents</h2>${sub}</div>
      <div class="agent-empty">${emptyState(EMPTY_ICONS.spark, "No agent has driven this desk yet", "Connect an agent and its actions show here.")}
        <button class="agent-connectlink" data-agentmodal="claudecode">+ Connect an agent</button></div></section>`;
  }
  const card = a => {
    const n = a.events.length, last = Math.max(...a.events.map(e => (e.at || 0) * 1000));
    return `<div class="agent-card on">
      <div class="agent-h"><span class="agent-logo" style="color:${a.color || "var(--text-2)"}">${a.logo}</span>
        <div class="agent-id"><b>${esc(a.name)}</b>${a.by ? `<span class="agent-by">${esc(a.by)}</span>` : ""}</div>
        <span class="agent-st on" title="Connected"><i class="agent-dot" aria-hidden="true"></i><span class="agent-stw">Connected</span></span></div>
      <div class="agent-ns">
        <div class="agent-n"><span>Last seen</span><b>${esc(ago(last))}</b></div>
        <div class="agent-n"><span>Actions</span><b>${n}</b></div></div>
      <button class="agent-conn" data-agentmodal="${esc(a.key)}">How it connects</button></div>`;
  };
  return `<section class="agents-roster"><div class="ar-h"><h2>Agents</h2>${sub}</div>
    <div class="ar-grid">${active.map(card).join("")}</div>${connect}</section>`;
}
const COPY_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>';
const ACM_INFO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.01"/></svg>';
const AGENT_STEP_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
/* Item 6: the Connect / How it connects modal. Clean numbered steps, one icon each, a copyable
   command block where there is a command, and the no-API-key note as a calm info line. Never a key. */
function agentConnectModal(){
  // the selected agent: the one whose card or chooser chip was clicked. An unknown key (an agent we
  // do not have a def for) falls back to "Other agent", so the window always opens on a real choice.
  const a = AGENT_TAB_DEFS.find(d => d.key === DV.agentModal) || AGENT_TAB_DEFS.find(d => d.key === "other");
  // when "Other agent" is the choice, the header reads "Connect an agent" rather than the tab's own
  // "Other agent" label, so it never looks like a named product
  const name = a.key === "other" ? "an agent" : a.name;
  // the chooser row: a proper tab list. The selected tab swaps the title, logo and steps in place.
  const tabs = AGENT_TAB_DEFS.map(d => { const on = d.key === a.key;
    return `<button class="acm-tab${on ? " on" : ""}" role="tab" id="acmtab-${esc(d.key)}" aria-controls="acm-panel"
        aria-selected="${on}" tabindex="${on ? "0" : "-1"}" data-agenttab="${esc(d.key)}">
        <span class="acm-tlogo" style="color:${on && d.color ? d.color : "var(--text-2)"}">${d.logo}</span>
        <span class="acm-tname">${esc(d.name)}</span></button>`; }).join("");
  const steps = (a.how || []).map((s, i) => `<li class="acm-step">
      <span class="acm-ic">${STEP_IC[s.ic] || AGENT_STEP_ICON}</span>
      <div class="acm-sb"><div class="acm-n">Step ${i + 1}</div><div class="acm-tx">${esc(s.text)}</div>
        ${s.cmd ? `<div class="acm-cmd"><code>${esc(s.cmd)}</code><button class="acm-copy" data-copy="${esc(s.cmd)}" title="Copy" aria-label="Copy command">${COPY_ICON}</button></div>` : ""}
        ${s.note ? `<div class="acm-note">${esc(s.note)}</div>` : ""}</div></li>`).join("");
  return `<div class="d3-modal acm-modal" role="dialog" aria-modal="true" aria-label="Connect ${esc(name)}">
    <div class="d3-modalbox acm-box" tabindex="-1">
      <div class="d3-modalhd"><span class="acm-logo" style="color:${a.color || "var(--text-2)"}">${a.logo}</span>
        <h2>Connect ${esc(name)}</h2><button class="d3-modalx" data-agentclose aria-label="Close">${esc("✕")}</button></div>
      <div class="acm-tabs" role="tablist" aria-label="Choose your agent">${tabs}</div>
      <div class="d3-modalbody acm-panel" role="tabpanel" id="acm-panel" aria-labelledby="acmtab-${esc(a.key)}" tabindex="0">
        <ol class="acm-steps">${steps}</ol>
        <div class="acm-model">Optional: set <code>${ACM_MODEL_VAR}</code> to show which model your agent runs on.</div>
        <div class="acm-info">${ACM_INFO}<span>Connecting an agent never needs an API key. If one asks you to paste a key, do not.</span></div></div>
    </div></div>`;
}
function claudePage(){
  const all = claudeActionItems().sort((a, b) => b.ts - a.ts);
  if (!["all", "risk"].includes(DV.cp.type)) DV.cp.type = "all";   // normalise an old per-type filter
  const items = cpCollapse(all.filter(cpMatch));
  const chips = CP_CHIPS.map(([k, l]) => `<button class="d3-chip${DV.cp.type === k ? " on" : ""}" data-cpfilter="${esc(k)}" aria-pressed="${DV.cp.type === k}">${esc(l)}</button>`).join("");
  const whenChips = [["all", "All"], ["today", "Today"], ["7d", "7d"], ["30d", "30d"]].map(([k, l]) => `<button class="d3-chip${DV.cp.when === k ? " on" : ""}" data-cpwhen="${k}" aria-pressed="${DV.cp.when === k}">${l}</button>`).join("");
  // pin the recent limit and kill changes at the top: they matter most and are easy to lose in the
  // timeline. Shown only on the "Everything" view (the Risk-changes view is already just these).
  const risk = items.filter(x => x.type === "limits" || x.type === "kill").slice(0, 4);
  const pinned = (DV.cp.type === "all" && risk.length)
    ? `<div class="ap-pinned"><div class="ap-pinh">Pinned · risk changes</div>${risk.map(claudeRowHTML).join("")}</div>` : "";
  const days = []; let cur = null;
  items.forEach(x => { const key = new Date(x.ts).toDateString();
    if (!cur || cur.key !== key){ cur = {key, label: dayLabel(x.ts), items: []}; days.push(cur); } cur.items.push(x); });
  // nothing logged at all reads differently from a real filter miss: with no filter and an empty log,
  // say there are no actions yet; only when the log has entries that the filters hide say "no match".
  const body = days.length ? days.map(d => `<section class="ap-day"><div class="ap-dayh">${esc(d.label)}</div>${d.items.map(claudeRowHTML).join("")}</section>`).join("")
    : all.length === 0
      ? emptyState(EMPTY_ICONS.spark, "No agent actions yet", "When an agent builds, backtests or changes a limit at the command line, it shows here.")
      : emptyState(EMPTY_ICONS.search, "No matching actions", "No agent actions match these filters.");
  return `<div class="ap-wrap pagepad">
    ${agentRoster()}
    <div class="ar-h"><h2>Actions</h2><span class="ar-sub">Every change an agent made at the command line, newest first. Changes you make in this dashboard are not listed here.</span></div>
    <div class="ap-chips">${chips}</div>
    <div class="ap-controls quiet">
      <label class="tb-search ap-search">${SEARCH_ICON}<input type="search" placeholder="Search actions" data-cpsearch value="${esc(DV.cp.q || "")}" aria-label="Search agent actions"></label>
      <div class="ap-time"><span class="ap-timel">When</span>${whenChips}</div>
    </div>
    ${pinned}
    <div class="ap-timeline">${body}</div>
    ${DV.agentModal ? agentConnectModal() : ""}</div>`;
}
/* Item B: the row's main icon is the ACTION (built, backtest, paper, live...), tinted by its
   OUTCOME, so the feed reads at a glance; the acting agent (Claude, Codex...) is a small logo badge
   in the node's corner, not the main mark. Titles are clean: a verb plus the strategy and a market
   chip, never the same "backtest ETHUSDT strategy" twice in title and subtitle. */
const CP_WORD = {build: "Built", backtest: "Backtest", paper: "Paper", live: "Live",
  "trade settings": "Mode", limits: "Limits", kill: "Kill switch", news: "News check", other: "Change"};
// what a deployment did: stopping and removing are not "Live" and "Paper", they are the end of them
const cpEnd = e => { const k = e.event === "deployment" ? (e.event_kind || e.kind) : ""; return k === "stopped" || k === "discarded" ? k : ""; };
const cpWord = (e, t) => ({stopped: "Stopped", discarded: "Removed"})[cpEnd(e)] || CP_WORD[t] || t;
const CP_GLYPH = {
  stopped: _g('<rect x="4" y="4" width="6" height="6" rx="1"/>'),  // stop
  discarded: _g('<path d="M4.2 4.2l5.6 5.6M9.8 4.2l-5.6 5.6"/>'),  // cross
  build: _g('<rect x="2.5" y="7" width="9" height="4.2" rx="1"/><rect x="4.3" y="3" width="5.4" height="3.2" rx="1"/>'),  // stacked blocks
  backtest: _g('<path d="M2.5 11.3h9"/><rect x="3" y="7" width="1.8" height="3.6"/><rect x="6.1" y="4.3" width="1.8" height="6.3"/><rect x="9.2" y="8.2" width="1.8" height="2.4"/>'),  // bars
  paper: _g('<rect x="3" y="2.3" width="8" height="9.4" rx="1.2"/><path d="M5 5h4M5 7h4M5 9h2.5"/>'),  // a sheet
  live: _g('<circle cx="7" cy="7" r="1.8"/><path d="M3.8 3.8a4.5 4.5 0 0 0 0 6.4M10.2 3.8a4.5 4.5 0 0 1 0 6.4"/>'),  // broadcast
  "trade settings": _g('<path d="M2.5 5h4M8.5 5h3M2.5 9h3M7.5 9h4"/><circle cx="7.5" cy="5" r="1.4"/><circle cx="6.5" cy="9" r="1.4"/>'),  // sliders
  limits: _g('<path d="M7 2.3 11 3.8v3.4c0 2.4-1.7 3.7-4 4.6-2.3-.9-4-2.2-4-4.6V3.8z"/>'),  // shield
  kill: _g('<path d="M7 2.3v4.3"/><path d="M4 4.4a4.6 4.6 0 1 0 6 0"/>'),  // power
  news: _g('<rect x="2" y="2.5" width="10" height="9" rx="1.3"/><path d="M4 5.3h6M4 7.3h6M4 9.3h3.5"/>'),  // a notice
};
function cpTone(e, t){
  if (cpEnd(e)) return "mut";
  if (t === "backtest"){ return e.verdict ? (e.verdict === "pass" ? "up" : "down") : "accent"; }
  if (t === "trade settings") return e.mode === "auto" ? "up" : e.mode === "ask" ? "warn" : "mut";
  if (t === "kill") return e.on ? "down" : "up";
  if (t === "live") return "down";   // live spends real money: the attention colour, as the Desk card uses
  if (t === "news") return (e.result === "clear" || e.decision === "go") ? "up" : e.decision === "reject" ? "down" : "warn";
  if (t === "build" || t === "paper" || t === "limits") return "accent";
  return "mut";
}
// the action node, tinted by outcome, with the agent's real brand mark as a small corner badge on a
// neutral circular backing (item 8), so the ACTION reads first and the agent second
function cpNode(e, t){
  const br = agentBrand(e.source);
  return `<span class="ap-ic cp-ic tone-${cpTone(e, t)}" title="${esc(cpWord(e, t))}\n${esc(br.name)}">${CP_GLYPH[cpEnd(e) || t] || EV_GLYPH.claude}<span class="cp-agent" title="${esc(br.name)}"${br.color ? ` style="color:${br.color}"` : ""}>${br.logo}</span></span>`;
}
// a mode change reads like a backtest: verb + strategy + market chip + one mode badge, e.g.
// "Mode coppock-curve-turn ONDO AUTO" (not "Switched ONDOUSDT to auto coppock-curve-turn AUTO")
const CP_STRAT_TYPES = new Set(["build", "backtest", "paper", "live", "trade settings", "news"]);
// the clean title: a verb plus strategy + market chip for a strategy action; for the settings / limits
// / kill events (no strategy) keep claudeLine's own readable sentence instead of a bare verb
function cpTitle(e, t){
  if (!CP_STRAT_TYPES.has(t)) return claudeLine(e).replace(/^<span class="ca-ic [^"]*" aria-hidden="true"><\/span>/, "");
  // the strategy name links straight to its own page and uses the app-wide name style (.snm), not a
  // raw underlined link; the click handler lets this link win over the row's action-detail open
  const strat = e.strategy ? ` <a class="snm" href="${stratHref(e.strategy, e.symbol)}" title="Open the ${esc(e.strategy)} strategy page">${esc(e.strategy)}</a>` : "";
  const mkt = e.symbol ? ` <span class="cp-mkt">${esc(shortSym(e.symbol))}</span>` : "";
  return `<b class="cp-verb">${esc(cpWord(e, t))}</b>${strat}${mkt}`;
}
/* Small badges beside the action line: the trading mode, a backtest's pass/fail and its return. */
function cpBadges(e){
  const t = claudeType(e), out = [];
  if (t === "trade settings" && e.mode){ const c = e.mode === "auto" ? "good" : e.mode === "ask" ? "warn" : "mut"; out.push(`<span class="cp-badge ${c}">${esc(e.mode.toUpperCase())}</span>`); }
  if (t === "backtest"){
    if (e.verdict) out.push(`<span class="cp-badge ${e.verdict === "pass" ? "good" : "bad"}">${esc(e.verdict)}</span>`);
    if (isNum(e.return_pct)) out.push(`<span class="cp-ret ${e.return_pct >= 0 ? "up" : "down"}">${e.return_pct >= 0 ? "+" : ""}${e.return_pct}%</span>`);
  }
  if (t === "news"){
    const word = e.result === "clear" ? "clear" : (e.decision || "concern");
    const c = (e.result === "clear" || e.decision === "go") ? "good" : e.decision === "reject" ? "bad" : "warn";
    out.push(`<span class="cp-badge ${c}">${esc(word)}</span>`);
  }
  return out.length ? `<span class="cp-badges">${out.join("")}</span>` : "";
}
/* The secondary meta line: timeframe, data source, bars and costs where present. Strategy and market
   now live in the title, so they are not repeated here. */
function cpMeta(e){
  const parts = [];
  if (e.timeframe) parts.push(esc(e.timeframe));
  if (e.data_source) parts.push(esc(e.data_source));
  if (isNum(e.bars)) parts.push(`${+e.bars} bars`);
  if (isNum(e.fee_bps) || isNum(e.slippage_bps)) parts.push(`${+e.fee_bps || 0}+${+e.slippage_bps || 0} bps`);
  return parts.length ? `<div class="cp-meta">${parts.join(" · ")}</div>` : "";
}
function claudeRowHTML(x){
  const e = x.e, t = x.type;
  // a collapsed bulk flip: one row for many same-mode changes made together ("Set 40 markets to AUTO")
  if (x.bulk && x.bulk.length > 1){
    const mode = String(e.mode || "").toUpperCase(), c = e.mode === "auto" ? "good" : e.mode === "ask" ? "warn" : "mut";
    return `<button class="ap-item cp-row" data-claudeact="${esc(claudeKey(e))}">
      ${cpNode(e, t)}
      <div class="ap-tx"><div class="ap-line"><b class="cp-verb">Set</b> ${x.bulk.length} markets to <span class="cp-badge ${c}">${esc(mode)}</span></div></div>
      <div class="ap-right"><span class="ap-tm">${esc(fmtClock(x.ts))}</span></div></button>`;
  }
  return `<button class="ap-item cp-row" data-claudeact="${esc(claudeKey(e))}">
    ${cpNode(e, t)}
    <div class="ap-tx"><div class="ap-line">${cpTitle(e, t)}${cpBadges(e)}</div>${cpMeta(e)}</div>
    <div class="ap-right"><span class="ap-tm">${esc(fmtClock(x.ts))}</span></div></button>`;
}
/* The detail page for one Claude action (item 65): what it did, when, its parameters and its result,
   with a link out to the related page. If that related thing no longer exists, it says so calmly. */
function claudeDetail(key){
  const back = `<button class="d3-back2" data-cpback>‹ Agents</button>`;
  const e = (tr().journal || []).filter(isClaudeAction).find(x => claudeKey(x) === key);
  if (!e) return `<div class="ap-wrap pagepad"><div class="ap-top">${back}<h1>Agent action</h1></div>
    <div class="d3-emptyfeed" style="padding:30px 20px">This action is no longer in the journal.</div></div>`;
  const t = claudeType(e), br = agentBrand(e.source);
  // one details grid: parameters, results, then agent / model / time. Only fields present are shown.
  const grid = [];
  if (e.timeframe) grid.push(["Timeframe", e.timeframe]);
  if (e.data_source) grid.push(["Data", e.data_source]);
  if (isNum(e.bars)) grid.push(["Bars", String(+e.bars)]);
  if (isNum(e.fee_bps) || isNum(e.slippage_bps)) grid.push(["Costs", `${+e.fee_bps || 0}+${+e.slippage_bps || 0} bps`]);
  if (isNum(e.return_pct)) grid.push(["Return", `${e.return_pct}%`, e.return_pct >= 0 ? "up" : "down"]);
  if (isNum(e.max_drawdown_pct)) grid.push(["Worst drop", `${e.max_drawdown_pct}%`, "down"]);
  if (isNum(e.sharpe)) grid.push(["Sharpe", String(e.sharpe)]);
  if (isNum(e.profit_factor)) grid.push(["Profit factor", String(e.profit_factor)]);
  if (isNum(e.trades)) grid.push(["Trades", String(e.trades)]);
  if (isNum(e.oos_return_pct)) grid.push(["Out-of-sample return", `${e.oos_return_pct}%`, e.oos_return_pct >= 0 ? "up" : "down"]);
  if (isNum(e.oos_trades)) grid.push(["Out-of-sample trades", String(e.oos_trades)]);
  if (t === "trade settings" && e.mode) grid.push(["Mode", e.mode]);
  if (e.event === "limits_set" && e.changed) for (const [k, v] of Object.entries(e.changed)) grid.push([k.replace(/_usd$/, "").replace(/_/g, " "), String(v)]);
  grid.push(["Agent", br.name]);
  if (e.model) grid.push(["Model", e.model]);
  grid.push(["When", fmtDT((e.at || 0) * 1000)]);
  // the title: the action node, verb + strategy (its own hover style) + market chip + the result badge
  const strat = e.strategy ? ` <a class="snm" href="${stratHref(e.strategy, e.symbol)}" title="Open the ${esc(e.strategy)} strategy page">${esc(e.strategy)}</a>` : "";
  const mkt = e.symbol ? ` <span class="cp-mkt">${esc(shortSym(e.symbol))}</span>` : "";
  const title = `${cpNode(e, t)}<div class="cd-ttx"><div class="cd-title"><b class="cp-verb">${esc(cpWord(e, t))}</b>${strat}${mkt}${cpBadges(e)}</div>
    <div class="cd-when">${esc(br.name)}${e.model ? ` · ${esc(e.model)}` : ""} · ${esc(fmtDT((e.at || 0) * 1000))}</div></div>`;
  const known = (D.stages || []).find(s => s.strategy === e.strategy);
  let link = "";
  if (e.strategy && !known) link = `<p class="cd-gone">The ${esc(e.strategy)} strategy no longer exists.</p>`;
  else if (t === "backtest" && e.strategy) link = `<a class="dbtn" href="#desk/1/bt/${encodeURIComponent(e.strategy)}${e.run ? "/" + e.run : ""}">Open its backtest →</a>`;
  else if (t === "build" && e.strategy) link = `<a class="dbtn" href="${stratHref(e.strategy)}">Open the strategy →</a>`;
  else if (t === "paper" && e.strategy && e.symbol) link = `<a class="dbtn" href="#desk/2/paper/${encodeURIComponent(e.strategy)}/${encodeURIComponent(e.symbol)}">Open its paper track →</a>`;
  else if ((t === "live" || t === "trade settings") && e.strategy && e.symbol) link = `<a class="dbtn" href="#desk/3/live/${encodeURIComponent(e.strategy)}/${encodeURIComponent(e.symbol)}">Open its live page →</a>`;
  return `<div class="ap-wrap pagepad"><div class="ap-top">${back}<h1>Agent action</h1></div>
    <div class="cd">
      <div class="cd-hd">${title}</div>
      <div class="cd-grid">${grid.map(([k, v, tone]) => `<div class="cd-kv"><span class="cd-k">${esc(k)}</span><span class="cd-v ${tone || ""}">${esc(v)}</span></div>`).join("")}</div>
      ${link ? `<div class="cd-link">${link}</div>` : ""}
    </div></div>`;
}
export function paintClaude(){
  const el = document.getElementById("v-agents");
  if (el) el.innerHTML = DV.cpSel ? claudeDetail(DV.cpSel) : claudePage();
}
/* The live detail page for one strategy: its open positions, where it trades (venue, mode, what
   is at stake), its risk against the account room, the journey, and its recent fills, closes,
   refusals and skips. Built entirely from the live state, real data only. */
export function liveDetail(strategy){
  const hl = DV.hilite; DV.hilite = "";   // one-shot: a notification can ask to flag one market's row
  const pos = openPositions();
  const mine = pos.filter(p => p.strategy === strategy).slice().sort((a, b) => (a.distPct ?? 1e9) - (b.distPct ?? 1e9));
  const s = (D.stages || []).find(x => x.strategy === strategy) || {strategy};
  const st = stageState(s, pos), h = accountHealth(pos), room = h.roomToFloor;
  const offRule = !liveStrategies().includes(strategy) && firedStrategies().includes(strategy);   // its own rule switched it off
  const atRisk = mine.reduce((a, p) => a + (p.riskUsd || 0), 0);
  const openPnl = mine.length ? mine.reduce((a, p) => a + (p.openPnl || 0), 0) : null;
  const items = activityItems(pos, true).filter(x => x.strategy === strategy && isNum(x.ts)).sort((a, b) => b.ts - a.ts);
  const fills = items.filter(x => x.type === "fill" || x.type === "close").slice(0, 12);
  const issues = items.filter(x => ["skipped", "refused", "risk"].includes(x.type)).slice(0, 8);
  const posTable = mine.length ? `<div class="ld-scroll"><table class="pm-table"><thead><tr>
      <th>Market</th><th>Side</th><th>Venue</th><th class="num">Entry</th><th class="num">Now</th><th class="num">Stop</th><th>To stop</th><th class="num">Risk</th><th class="num">P&amp;L</th><th class="num">Age</th></tr></thead>
    <tbody>${mine.map(p => {
      const near = isNum(p.distPct) && p.distPct <= 1.5, mid = isNum(p.distPct) && p.distPct <= 7, prox = isNum(p.distPct) ? clamp(100 - Math.min(p.distPct, 10) / 10 * 100) : 0;
      return `<tr${hl && p.symbol === hl ? ' class="hl"' : ""}><td class="pm-mkt" data-label="Market">${esc(shortSym(p.symbol))}</td><td data-label="Side"><span class="pp-side ${p.side === "short" ? "s" : "l"}">${esc(p.side || "")}</span>${fillUnknownTag(p)}</td>
        <td class="mut" data-label="Venue">${esc(venueTabName(p.connection || "") || "n/a")}</td>
        <td class="num" data-label="Entry">${isNum(p.entry) ? fmtP(p.entry) : "n/a"}</td><td class="num" data-label="Now">${isNum(p.price) ? fmtP(p.price) : "n/a"}</td><td class="num" data-label="Stop">${isNum(p.stop) ? fmtP(p.stop) : "n/a"}</td>
        <td class="pm-stopc" data-label="To stop"><div class="pp-bar ${near ? "down" : mid ? "warn" : "ok"}"><i style="width:${prox.toFixed(0)}%"></i></div><span class="pm-dist">${isNum(p.distPct) ? p.distPct.toFixed(1) + "%" : "n/a"}</span></td>
        <td class="num" data-label="Risk">${isNum(p.riskUsd) ? fmtUsd(p.riskUsd) : "n/a"}</td><td class="num ${toneOf(p.openPnl)}" data-label="P&L">${isNum(p.openPnl) ? fmtUsdS(p.openPnl) : "n/a"}</td><td class="num mut" data-label="Age">${p.openedAt ? ago(p.openedAt) : "n/a"}</td></tr>`;
    }).join("")}</tbody></table></div>`
    : `<div class="ld-empty">${offRule ? "No open position. Switched off, so no new entries." : "No open position right now. Watching for a signal."}</div>`;
  const evItem = x => `<div class="ld-ev"><span class="ap-ic ${x.type}" title="${esc(EV_WORD[x.type] || x.type)}">${EV_GLYPH[x.type] || ""}</span>
    <div class="ld-evtx"><div class="ld-evl">${evLine(x)}</div><div class="ld-evm">${esc(shortSym(x.symbol || ""))}${x.venue ? " · " + esc(venueTabName(x.venue)) : ""}</div></div><div class="ap-right">${evPnl(x)}<span class="ld-evtm">${esc(ago(x.ts))}</span></div></div>`;
  return `<div class="det ld">
    <button class="crumb" data-detback="0">‹ Desk</button>
    <div class="ld-head"><h1><a class="stratlink" href="${stratHref(strategy)}" title="Open the ${esc(strategy)} strategy page">${esc(strategy)}<span class="mxgo" aria-hidden="true">→</span></a></h1>${offRule ? '<span class="dtag bad">Switched off by your rule</span>' : '<span class="dtag good">Live</span>'}</div>
    <div class="ld-conn">${liveConnLine(strategy, mine) || '<span class="mut">No connection switched on.</span>'}</div>
    <div class="ld-grid">
      <div class="ld-card"><div class="ld-ct">Open positions<span class="pp-ct">${mine.length}</span></div>${posTable}</div>
      <div class="ld-side">
        <div class="ld-card"><div class="ld-ct">Risk vs room</div>
          <div class="ld-stat"><span>At risk</span><b>${fmtUsd(atRisk)}</b></div>
          <div class="ld-stat"><span>Open P&amp;L</span><b class="${toneOf(openPnl)}">${isNum(openPnl) ? fmtUsdS(openPnl) : "n/a"}</b></div>
          ${room != null ? `<div class="ld-stat"><span>Account room</span><b class="${room <= 0 ? "down" : ""}">${fmtUsd(room)}</b></div>` : ""}</div>
        <div class="ld-card"><div class="ld-ct">Trading mode</div><div class="ld-hint">Set how this strategy places orders on each venue here: Off, Ask or Auto. Auto asks you to confirm.</div>${modeControlsFor(strategy, "") || '<div class="ld-empty">Not switched on anywhere.</div>'}</div>
        <div class="ld-card"><div class="ld-ct">Journey</div><div class="ld-journey">${journeyTrack(st.steps, st.next)}${gnext(offRule ? "next: you decide if it goes back on" : st.next)}</div></div>
      </div>
    </div>
    <div class="ld-grid two">
      <div class="ld-card"><div class="ld-ct">Recent fills and closes</div><div class="ld-evs">${fills.length ? fills.map(evItem).join("") : '<div class="ld-empty">Nothing yet.</div>'}</div></div>
      <div class="ld-card"><div class="ld-ct">Refusals and skips</div><div class="ld-evs">${issues.length ? issues.map(evItem).join("") : '<div class="ld-empty">None.</div>'}</div></div>
    </div>
  </div>`;
}
/** Only journal entries whose source is Claude. A stop-loss close at the exchange has no
 *  Claude source, so it never appears here, it is not a Claude action. */
function claudeCard(){
  // the Overview card is a safety summary, not a full log: it shows only the changes that matter to
  // risk -- limit changes and the kill switch -- newest first. Mode flips (the old "Mode AUTO" rows),
  // the lifetime action count and the info (i) are dropped; the whole log, every agent, every type,
  // lives on the Agents page behind "All actions".
  const all = (tr().journal || []).filter(isClaudeAction);
  const acts = all.filter(e => { const t = claudeType(e); return t === "limits" || t === "kill"; }).slice(0, 6);
  const header = `<h2>Agents</h2><span class="cc-sub">limit changes</span>`;
  const body = acts.length
    ? acts.map(e => { const t = claudeType(e);
        return `<button class="row cc-row" data-claudeact="${esc(claudeKey(e))}">${cpNode(e, t)}<span class="what">${cpTitle(e, t)}${cpBadges(e)}</span><span class="when">${esc(ago((e.at || 0) * 1000))}</span></button>`; }).join("")
    : emptyState(EMPTY_ICONS.spark, "No limit changes yet", "When an agent changes a hard limit or uses the kill switch, it shows here.");
  return `<div class="d3-claude"><div class="d3-acth">${header}<button class="d3-showall" data-goto="agents">All actions →</button></div>
    <div class="d3-ca">${body}</div></div>`;
}

/* item B: a breached hard limit is an alert, not a neutral stat. When any global cap is over its
   limit (open positions, daily loss) or a venue's own open stop risk is past its room to the loss
   floor, a toned alert states the breach in numbers and what it blocks, and sits FIRST on the
   Overview. Per-venue room is judged per venue, never on a sum across venues. Returns "" when all
   is within limits. */
function limitBreachAlerts(pos){
  const limits = tr().limits || {};
  const all = openPositions();   // caps are global, so count every open position, not the scoped set
  const rows = [];
  const maxPos = num(limits.max_open_positions);
  if (maxPos != null && all.length > maxPos){
    const over = all.length - maxPos;
    rows.push(`<b>${all.length} of ${maxPos} positions</b>, ${over} over your cap. No new entries until it is ${maxPos} or fewer.`);
  }
  const dayCap = num(limits.max_daily_loss_usd);
  const dayLoss = (((D.scores || {}).today_closed) || []).reduce((a, t) => a + (isNum(t.pnl) && t.pnl < 0 ? t.pnl : 0), 0);
  if (dayCap != null && Math.abs(dayLoss) > dayCap){
    rows.push(`<b>Daily loss ${fmtUsd(Math.abs(dayLoss))} of ${fmtUsd(dayCap, 0)}</b>, ${fmtUsd(Math.abs(dayLoss) - dayCap)} over. No new orders until the day resets.`);
  }
  // per venue: open stop risk past the room to the binding floor -- the LESS room of the user's own
  // loss floor and the venue's own loss room (whichever is tighter). Every connected venue is checked,
  // including a demo/testnet one that has a floor set: a floor is a floor, and risk past it is worth the
  // same alert. Each venue stands alone -- never a sum across venues.
  gvConns().forEach(c => {
    const v = venueStats(c, all);
    if (!(v.atRisk > 0)) return;
    const opts = [];
    if (isNum(v.room)) opts.push({room: v.room, kind: "floor"});
    if (isNum(v.venueRoom)) opts.push({room: v.venueRoom, kind: "venue"});
    if (!opts.length) return;
    const tight = opts.reduce((a, b) => (b.room < a.room ? b : a));
    if (!(v.atRisk > tight.room)) return;
    if (tight.kind === "floor")
      rows.push(`<b>${esc(v.brand)}: open stop risk ${fmtUsd(v.atRisk)}</b> is past the ${fmtUsd(tight.room)} room to your loss floor. A full stop-out would breach it.`);
    else
      rows.push(`<b>${esc(v.brand)}: open stop risk ${fmtUsd(v.atRisk)}</b> is past the venue's ${fmtUsd(tight.room)} loss room. A full stop-out would end the account.`);
  });
  if (!rows.length) return "";
  const warn = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l9 16H3z"/><path d="M12 9v4M12 16h.01"/></svg>`;
  return `<div class="d3-breaches" role="alert">${rows.map(r =>
    `<div class="d3-breach">${warn}<span>${r}</span></div>`).join("")}</div>`;
}

/* item A: the Limits card follows the global venue selector. The global caps (open-position cap, risk
   per trade, position cap, daily loss) apply across the whole desk; the floor and room are per venue,
   from each venue's own baseline. A single venue in scope lists that venue's floor/room plus the
   global caps; "All" is a table whose rows are the limit names, with one aligned column per connected
   venue and a Global column, so every venue's numbers line up. No paper column. */
function limitsCard(pos){
  const limits = tr().limits || {};
  const cs = gvConns().filter(c => stakesTag(c).cls !== "t-paper");   // the real venues in scope, no paper
  const dayLoss = (((D.scores || {}).today_closed) || []).reduce((a, t) => a + (isNum(t.pnl) && t.pnl < 0 ? t.pnl : 0), 0);
  const maxPos = num(limits.max_open_positions);
  const rptPct = num(limits.risk_per_trade_pct) ?? num(limits.risk_per_trade), rptUsd = num(limits.max_risk_per_trade_usd);
  const cap = num(limits.max_position_usd) ?? num(limits.max_notional_usd);
  const dayCap = num(limits.max_daily_loss_usd);
  const globalRows = [];
  globalRows.push(["Open positions", maxPos != null ? `${pos.length} / ${maxPos}` : String(pos.length)]);
  if (rptPct != null) globalRows.push(["Risk per trade", `${rptPct}%`]); else if (rptUsd != null) globalRows.push(["Risk per trade", fmtUsd(rptUsd)]);
  if (cap != null) globalRows.push(["Position cap", fmtUsd(cap, 0)]);
  if (dayCap != null) globalRows.push(["Daily loss used", `${fmtUsd(Math.abs(dayLoss))} / ${fmtUsd(dayCap, 0)}`]);
  // step 5: no real venue connected means no per-venue floor or room, but the global caps still bound
  // every strategy (paper included), so show them in a plain card instead of hiding the limits entirely.
  if (!cs.length){
    const hasCaps = maxPos != null || rptPct != null || rptUsd != null || cap != null || dayCap != null;
    if (!hasCaps) return "";
    const head = `<div class="d3-acth"><h2>Limits</h2><span class="d3-limsub">apply to every strategy, paper included</span></div>`;
    return `<div class="d3-lim">${head}<div class="d3-limrows">${globalRows.map(([l, val]) =>
      `<div class="d3-limrow"><span class="lab">${esc(l)}</span><span class="val">${esc(val)}</span></div>`).join("")}</div></div>`;
  }
  const stats = cs.map(c => venueStats(c, pos));
  const hasVenue = stats.some(v => v.room != null || v.floor != null);
  if (!globalRows.length && !hasVenue) return "";
  const head = `<div class="d3-acth"><h2>Limits</h2><span class="d3-limsub">your hard stops</span></div>`;
  const ktag = k => `<span class="lim-k ${k}">${k === "venue" ? "per venue" : "global"}</span>`;
  // a single venue in scope: a plain list of that venue's floor/room, then the global caps
  if (cs.length === 1){
    const v = stats[0], rows = [];
    if (v.room != null) rows.push(["Room left", fmtUsd(v.room), "venue"]);
    if (v.floor != null) rows.push(["Loss floor", floorUsd(v.floor), "venue"]);
    if (v.venueRoom != null) rows.push([`${v.brand} loss room`, fmtUsd(v.venueRoom), "venue"]);
    globalRows.forEach(([l, val]) => rows.push([l, val, "global"]));
    return `<div class="d3-lim">${head}<div class="d3-limrows">${rows.map(([l, val, kind]) =>
      `<div class="d3-limrow"><span class="lab">${esc(l)}${ktag(kind)}</span><span class="val">${esc(val)}</span></div>`).join("")}</div></div>`;
  }
  // "All": a per-venue table (one column per venue, so their numbers line up), then the global caps
  // stacked below under a sub-heading. The global caps are not a column, so the table is only Limit +
  // the venue columns and fits the card at every width -- no clipping, no horizontal scroll.
  const venueRows = [
    ["Room left", stats.map(v => v.room != null ? fmtUsd(v.room) : "–")],
    ["Loss floor", stats.map(v => v.floor != null ? floorUsd(v.floor) : "–")],
    ["Loss room", stats.map(v => v.venueRoom != null ? fmtUsd(v.venueRoom) : "–")],
  ].filter(r => r[1].some(x => x !== "–"));
  const th = `<tr><th>Per venue</th>${stats.map(v => `<th class="num">${esc(v.brand)}</th>`).join("")}</tr>`;
  const vtr = venueRows.map(([l, vals]) => `<tr><td>${esc(l)}</td>${vals.map(x => `<td class="num">${esc(x)}</td>`).join("")}</tr>`).join("");
  const table = venueRows.length ? `<div class="d3-limtbl-wrap"><table class="d3-limtbl">${th}${vtr}</table></div>` : "";
  const gcaps = globalRows.length ? `<div class="d3-limg"><div class="d3-limgh">Global caps<span class="d3-limgs">apply to every venue</span></div>${globalRows.map(([l, val]) => `<div class="d3-limrow"><span class="lab">${esc(l)}</span><span class="val">${esc(val)}</span></div>`).join("")}</div>` : "";
  return `<div class="d3-lim wide">${head}${table}${gcaps}</div>`;
}
// item 15: a small "next check in m:ss" line on a live card, ticked by paintClock via data-cd
function nextCheckLine(strat, syms){
  const a = active().find(x => x.strategy === strat && x.candle && isNum(x.candle.close_ts) && (!syms.length || x.symbol === syms[0]))
         || active().find(x => x.strategy === strat && x.candle && isNum(x.candle.close_ts));
  if (!a) return "";
  // the countdown runs to the close of the strategy's current candle, when it re-evaluates. The title
  // explains it so a "–" (no live candle yet) reads as "waiting for the next candle", not a broken n/a.
  return `<div class="gc-next" title="Time until ${esc(strat)} next re-checks this market, at the close of its current candle. A dash means it is waiting for the next candle.">
    <span class="gc-nk">next check in</span> <span class="gc-nv" data-cd="${esc(a.id)}">…</span></div>`;
}

/* ── the whole Option C Desk ──────────────────────────────────────────────── */
/* The two Desk sub-views (item C): Overview is the account overview, open positions and the activity
   summary; Pipeline is the four idea -> backtest -> paper -> live steps. A new user lands on Overview
   and does not see the whole pipeline until they switch to it. */
export function renderDeskV3(){
  // with no real venue connected the account is paper only, so default the Real | Paper view to Paper
  // (the Overview then shows the paper account instead of "No account yet")
  if (!conns().length) DV.heroMode = "paper";
  const pos = scopedPositions();
  gvNorm();
  // count every strategy that exists, and how many have code, the same source as `opentradingagents
  // list` (D.stages is spec.discover()). The old count filtered to runs>0 || stage!=describe, which
  // silently dropped un-backtested strategies, so it read 72 while the list had 97.
  const nStrat = (D.stages || []).length;
  const nBuilt = (D.stages || []).filter(s => s.built).length;
  // item 4 (round 5): one definition of "live" everywhere -- DISTINCT live strategies, the same number
  // the pipeline Live tile shows (healthy + needs attention + skipped). The old meta counted strategy x
  // market deployments, so it read 9 while the tile read 7.
  const liveN = liveStrategies().length;
  // Overview and Desk are two sidebar nav pages; DV.deskTab is set from the current view. The page name
  // is in the top bar, so there is no in-body title; a slim bar carries a compact meta line and the
  // venue selector (round 5 item 1).
  const overview = DV.deskTab === "overview";
  // the Desk meta summary line is cut on both views: on the Overview "N strategies trading live"
  // contradicted other counts, and on the pipeline the "N strategies · N built · N live" line just
  // repeated what the stage tiles already say. The data-livecount attribute stays (it keeps the Live
  // tile and this count in step in a test) but carries no visible text. nStrat/nBuilt still feed it.
  const meta = "";
  return `<div id="deskv3" class="pagepad ${overview ? "d3-overview" : "d3-pipeline"}">
    <div class="d3-bar"><span class="d3-meta" data-livecount="${liveN}">${esc(meta)}</span>
      <div class="d3-topctl">${gvBar()}${heroToggle(!!paperTotals())}</div></div>
    <section class="d3-sub d3-ov"${overview ? "" : " hidden"} aria-label="Overview">
      ${limitBreachAlerts(pos)}
      <div class="d3-toprow">${heroHTML(pos)}${positionsPanel(pos)}</div>
      <div class="d3-body ov"><div class="d3-right wide">${activityCard(pos)}${claudeCard()}${limitsCard(pos)}</div></div>
    </section>
    <section class="d3-sub d3-pl"${overview ? " hidden" : ""} aria-label="Desk">
      <div class="d3-body pl">
        <div class="d3-stagecard">${pipeline(pos)}
          <div class="d3-stagein">${stageContent(pos)}</div></div>
      </div>
    </section>
  </div>`;
}
