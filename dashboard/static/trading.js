/** Connections: exchanges, keys, limits, positions and the journal. */
import {$, DASH, cls, esc, friendlyError, isNum, setHTML} from "./util.js";
/** A raw venue reason, shown as one plain sentence with the raw text behind a hover. */
function whySpan(parts){
  const raw = parts.filter(Boolean).join("; ");
  // data-tip (not title) so the structured tooltip system shows it on hover, focus and tap, even
  // inside a toast; a plain title left the dotted phrase with a help cursor and no visible tooltip
  return raw ? `<span class="jar" data-tip="${esc(raw)}">${esc(friendlyError(raw))}</span>` : "";
}
import {alertOnce} from "./alerts.js";
import {deactivate, getJSON, post} from "./app.js";
import {L} from "./library.js";
import {connect, loadState} from "./live.js";
import {P} from "./profile.js";
import {S, active, ago, byId, fmtClock, fmtDT, fmtDay, fmtP, fmtUsd, fmtUsdS, human, idOf, itip, now, p2, paint, render, sideHTML} from "./state.js";

/* ── trading ────────────────────────────── */
export const T = {
  ex: null, exBusy: false, exAt: 0,
  form: {kind: "ccxt", name: "", nameAuto: true, exchange: "", q: "", testnet: true, leverage: "1", margin_mode: "isolated", adapter: "", dex: "", api_key: "", secret: "", password: "", wallet_address: "", private_key: "", floor: "", confirm: false, adv: false},
  formBusy: false, formMsg: null, installReq: false, installErr: "",
  connBusy: {}, connMsg: {}, setBusy: null, setErr: {}, apprBusy: {}, decided: new Set(), killBusy: false,
  dialog: null, notices: [], nid: 0, sub: "overview", formOpen: null, actFilter: "all", actShow: 50,
  setup: null,   // the "Finish setup" overlay for one connection; see openSetup
};
export const FOOT = $(".foot").textContent;
export const trading = () => (S.data && S.data.trading) || {};
export const conns = () => trading().connections || [];
export const connBy = n => conns().find(c => c.name === n);
export const positions = () => trading().positions || [];
export const effectiveBets = () => trading().effective_bets || null;
export const tsMs = v => isNum(v) ? (v < 1e12 ? v * 1000 : v) : NaN;
export const posKey = p => `${p.connection}|${p.strategy}|${p.symbol}`;
export const isLive = c => !!c && c.testnet === false;
export const netTag = c => !c ? "" : isLive(c) ? `<span class="tag live" title="Real money. Orders on this connection use your actual funds.">LIVE</span>` : `<span class="tag" title="Testnet: practice with fake money.">TESTNET</span>`;
export const netWord = c => isLive(c) ? "real money" : "TESTNET";
export function exName(c){
  if (!c) return "";
  if (c.kind === "local") return `${c.adapter || c.exchange || "local"} (local adapter)`;
  const x = ((T.ex && T.ex.exchanges) || []).find(e => e.id === c.exchange);
  return x ? x.name : (c.exchange || "");
}
export const sideOf = v => /short|sell/i.test(String(v || "")) ? "short" : "long";
export const fmtQty = q => isNum(q) ? String(+q.toPrecision(6)) : DASH;
export function ccxtState(){
  const c = trading().ccxt || (T.ex ? {installed: T.ex.ccxt_installed, installing: T.ex.installing, error: T.ex.error} : {});
  if (c.installed || c.error) T.installReq = false;
  return {installed: !!c.installed, installing: !c.installed && (!!c.installing || T.installReq), error: c.error || T.installErr || ""};
}
export function exList(){
  const first = ["fortell", "binanceusdm", "bybit", "okx"], rank = e => { const i = first.indexOf(e.id); return i < 0 ? 99 : i; };
  return ((T.ex && T.ex.exchanges) || []).slice().sort((a, b) => rank(a) - rank(b) || String(a.name).localeCompare(String(b.name)));
}
export async function loadExchanges(force){
  if (T.exBusy || (!force && Date.now() - T.exAt < 5000)) return;
  T.exBusy = true; T.exAt = Date.now();
  try { const r = await fetch("/api/exchanges", {cache: "no-store"}); if (r.ok) T.ex = await r.json(); } catch (e){ /* shown as "not loaded" in the form */ }
  T.exBusy = false; render();
}
export function notice(text, kind){
  const n = {id: ++T.nid, text, kind: kind || ""};
  T.notices = [n, ...T.notices].slice(0, 3);
  setTimeout(() => dismissNotice(n.id), 12000); paintBar();
}
export function dismissNotice(id){ T.notices = T.notices.filter(n => n.id !== id); paintBar(); }
export function askConfirm(d){ T.dialog = d; paintDialog(); }
export function paintDialog(){
  const el = $("#modal"), d = T.dialog;
  if (setHTML(el, d ? `<div class="modal" data-tr="dlg-cancel"><div class="dialog" role="alertdialog" aria-modal="true" aria-labelledby="dlg-t">
      <h3 id="dlg-t">${esc(d.title)}</h3>${d.body}
      <div class="acts"><button class="btn" data-tr="dlg-cancel">${esc(d.cancel || "Cancel")}</button><button class="btn ${d.danger ? "stop" : "primary"}" data-tr="dlg-ok">${esc(d.ok)}</button></div>
    </div></div>` : "") && d){ const b = el.querySelector("[data-tr=dlg-cancel].btn"); if (b) b.focus(); }
}

/* approvals, kill switch and notices: visible on every tab */
export function pendingApprovals(){
  const t = now(), seen = new Set();
  return (trading().approvals || []).filter(a => a && (a.status || "pending") === "pending" && !T.decided.has(a.id) && !(tsMs(a.expires_at) <= t) && !seen.has(a.id) && seen.add(a.id));
}
export function driftHTML(q){
  // How far price has moved since the signal, so you can see what you are approving against.
  if (!q || !isNum(q.drift_pct)) return "";
  const up = !!q.favourable, sign = q.drift_pct >= 0 ? "+" : "";
  const ofStop = isNum(q.drift_frac_of_stop) ? ` · ${Math.round(q.drift_frac_of_stop * 100)}% of the stop distance` : "";
  const note = up ? "Re-sized at the price now."
    : q.capped ? "Size held to what you approved; risk re-sized down."
    : "Re-sized at the price now to keep your risk within its limit.";
  return `<div class="why">Price has moved <b class="${up ? "up" : "down"}">${sign}${q.drift_pct.toFixed(2)}%</b> ${up ? "your way" : "against you"} since the signal${ofStop}. ${note}</div>`;
}
export function approvalHTML(a){
  const sg = a.signal || {}, o = a.order || {}, q = a.quote || null, c = connBy(a.connection), side = sideOf(sg.action || o.side), busy = !!T.apprBusy[a.id];
  // The card shows the trade you would actually get now (re-priced), not the signal-time numbers:
  // a polled 1m signal arrives late, so on approval opentradingagents re-sizes at the current price.
  const price = q ? q.price : (isNum(o.price) ? o.price : sg.ref_price);
  const qty = q ? q.qty : o.qty, risk = q && isNum(q.risk_usd) ? q.risk_usd : o.risk_usd;
  const stop = isNum(o.stop) ? o.stop : sg.stop, target = isNum(o.target) ? o.target : sg.target;
  const num = (k, v) => `<span>${k} <b>${v}</b></span>`;
  return `<div class="appr" role="group" aria-label="Order waiting for your approval">
    <div class="q">Approve this order?${netTag(c)}<span>${esc(c ? exName(c) : a.connection || "")}${c ? ` · ${esc(c.name)}` : ""}</span>${isLive(c) ? `<span class="down">Real money</span>` : ""}</div>
    <div class="what"><span class="${side === "short" ? "down" : "up"}">${side === "short" ? "SHORT" : "LONG"}</span> ${esc(sg.symbol || o.symbol || "")} <span class="mut">${esc(sg.strategy || "")}${sg.timeframe ? " · " + esc(sg.timeframe) : ""}</span></div>
    <div class="nums">${num(q ? "Quantity now" : "Quantity", fmtQty(qty))}${num(q ? "Price now" : "Price about", fmtP(price))}${num("Stop", fmtP(stop))}${num("Target", fmtP(target))}${
      isNum(risk) ? `<span title="What this trade loses if the stop is hit, at the price now.">At risk <b>${fmtUsd(risk)}</b></span>` : ""}${isNum(o.leverage) ? num("Leverage", `${o.leverage}× ${esc(o.margin_mode || "")}`) : ""}</div>
    ${driftHTML(q)}
    ${q && q.invalid ? `<div class="why down">This can no longer be placed: ${esc(q.invalid)}</div>` : ""}
    ${sg.reason ? `<div class="why">Why: ${esc(sg.reason)}</div>` : ""}
    <div class="do"><span class="left" data-exp="${tsMs(a.expires_at) || ""}"></span>
      <button class="btn primary" data-tr="approve" data-k="${esc(a.id)}" ${busy ? "disabled" : ""}>${busy ? "Sending…" : "Approve order"}</button>
      <button class="btn" data-tr="skip" data-k="${esc(a.id)}" ${busy ? "disabled" : ""} title="Do not place this order. The strategy keeps running.">Skip</button></div>
  </div>`;
}
export function paintBar(){
  if (!S.data) return;
  const tr = trading(), kill = !!tr.kill_switch;
  if (!T.ex && (T.formOpen || conns().some(c => c.kind !== "local"))) loadExchanges();   // for the exchanges' display names
  setHTML($("#bar"),
    (kill ? `<div class="banner kill" role="alert"><div class="grow"><b>All trading is stopped.</b> The kill switch is on: no orders are placed and new approval requests are skipped. Your strategies keep showing signals.</div>
      <button class="btn" data-tr="resume" ${T.killBusy ? "disabled" : ""}>${T.killBusy ? "Resuming…" : "Resume trading"}</button></div>` : "") +
    pendingApprovals().map(approvalHTML).join(""));
  // passing notices are toasts at the bottom right; the kill banner and approvals stay on top,
  // because they ask for something and must not slide away
  const tz = $("#toasts");
  if (tz) setHTML(tz, T.notices.map(n => `<div class="toast ${n.kind}" role="${n.kind === "bad" ? "alert" : "status"}">
      <div class="tmsg">${n.text}</div>
      <button class="tx" data-tr="notice-x" data-k="${n.id}" aria-label="Dismiss"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>`).join(""));
  const killBtn = conns().length && !kill ? `<button class="topstop" data-tr="kill" aria-label="Stop all trading" title="Emergency stop: closes the positions Open Trading Agents opened and stops placing orders."><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg><span class="topstop-lab">Stop all trading</span></button>` : "";
  setHTML($("#topkill"), killBtn);
  // the first-run overlay can cover the top bar, so mirror the same stop button into the overlay: the
  // one control that stops trading is always reachable, even mid-onboarding with a position open.
  const frk = $("#frKill");
  if (frk) setHTML(frk, killBtn);
  const np = positions().length, nt = $("#n-trading");   // Trading has no rail seat at the moment
  if (nt) nt.textContent = np ? np : "";
  // n-connections and the other nav badges are owned by paintNav (sidebar), not set here
  const foot = FOOT + (conns().some(isLive) ? " Trading on a LIVE connection uses real money, and you can lose it." : "");
  if ($(".foot").textContent !== foot) $(".foot").textContent = foot;
  paintExpiry(); paintPosLive();
}
export function paintExpiry(){
  const t = now(); let gone = false;
  document.querySelectorAll("[data-exp]").forEach(el => {
    const ms = Number(el.dataset.exp) - t;
    if (!el.dataset.exp){ return; }
    if (ms <= 0){ gone = true; return; }
    const s = Math.ceil(ms / 1000), txt = `Expires in ${Math.floor(s / 60)}:${p2(s % 60)}`;
    if (el.textContent !== txt) el.textContent = txt;
  });
  if (gone) render();
}
export function paintPosLive(){
  const ps = positions();
  document.querySelectorAll("[data-pl]").forEach(el => {
    const p = ps.find(x => posKey(x) === el.dataset.pl), l = p && p.live;
    let t = DASH, c = "";
    if (el.dataset.f === "pnl"){ if (l && isNum(l.unrealized_pnl)){ t = fmtUsdS(l.unrealized_pnl); c = cls(l.unrealized_pnl); } }
    else if (l && isNum(l.liquidation)) t = fmtP(l.liquidation);
    if (el.textContent !== t) el.textContent = t;
    if (el.className !== c) el.className = c;
  });
}
export async function decide(id, approve){
  T.apprBusy[id] = true; paintBar();
  try { await post("/api/approvals/decide", {id, approve}); if (!approve) notice("Skipped. No order was placed."); }
  catch (e){ notice(`<b>${approve ? "The order was not placed." : "Could not skip."}</b> ${esc(e.message)}`, "bad"); }
  T.decided.add(id); delete T.apprBusy[id];
  await loadState(); paintBar();
}
export async function setKill(on){
  T.killBusy = true; paintBar();
  try {
    const j = await post("/api/kill", {on});
    if (S.data && S.data.trading) S.data.trading.kill_switch = j.kill_switch != null ? !!j.kill_switch : on;
    const n = (j.closed || []).length, bad = j.failed || [];
    const done = n ? ` ${n} position${n === 1 ? " was" : "s were"} closed.` : "";
    if (on && bad.length) notice(`<b>Trading stopped, but ${bad.length} position${bad.length === 1 ? " is" : "s are"} still open:</b> ${bad.map(e => `${esc(e.symbol || "?")} on ${esc(e.connection || "?")}`).join(", ")}.${done} Your agent keeps trying to close ${bad.length === 1 ? "it" : "them"}. Check on the exchange itself.`, "bad");
    else if (on) notice(`Trading stopped.${done || " There were no open positions to close."}`);
    else notice("Trading resumed. Strategies set to Ask me or Auto can place orders again.");
  } catch (e){ notice(`<b>${on ? "Could not stop trading." : "Could not resume."}</b> ${esc(e.message)}${on ? " Close your positions on the exchange itself if you need to." : ""}`, "bad"); }
  T.killBusy = false; await loadState(); paint();
}
export function confirmKill(){
  const n = positions().length, a = pendingApprovals().length;
  const close = n
    ? `<li>Close <b>${n} open position${n === 1 ? "" : "s"}</b> that Open Trading Agents opened.</li>`
    : `<li>No positions are open, so none are closed.</li>`;
  const skip = a
    ? `<li>Skip <b>${a} pending approval${a === 1 ? "" : "s"}</b> waiting for you.</li>`
    : `<li>Skip any pending approval requests.</li>`;
  askConfirm({title: "Stop all trading?", danger: true, ok: "Stop all trading",
    body: `<p>Open Trading Agents will:</p><ul class="cf-list">${close}${skip}<li>Place no new orders until you press <b>Resume</b>.</li></ul>
      <p class="dnote">Positions you opened yourself on the exchange are not touched.</p>`,
    onOk: () => setKill(true)});
}

export function askStopWatching(strategy, symbol){
  // a real position keeps running after the card goes: the strategy can no longer decide to
  // exit it, so only the stop it placed at the exchange is left looking after it
  const live = positions().find(p => p.strategy === strategy && p.symbol === symbol);
  if (!live) return deactivate(strategy, symbol);
  const c = connBy(live.connection);
  askConfirm({title: "Stop watching while a trade is open?", danger: isLive(c), ok: "Stop watching anyway",
    body: `<p><b>${esc(strategy)} is in a ${esc(live.side)} on ${esc(symbol)}</b> on ${esc(c ? exName(c) : live.connection)}${isLive(c) ? " with real money" : ""}.</p>
      <p>Stopping here only stops the watching. The position stays open, and because the strategy
      will no longer be deciding anything, <b>nothing will close it except the stop-loss it already
      placed at the exchange</b>.</p>
      <p>If you only want it to stop trading, set its trading to <b>Off</b> instead: it keeps
      watching, opens nothing new, and still closes this position when the strategy decides to
      exit. To close the position right now, press <b>Stop all trading</b>.</p>`,
    onOk: () => deactivate(strategy, symbol)});
}

/* per-strategy trading control (Active detail) */
export async function setTrade(id, connection, mode){
  const it = byId(id); if (!it) return;
  const prev = it.trade, body = {strategy: it.strategy, symbol: it.symbol, connection, mode};
  it.trade = {...(prev || {}), connection, mode}; T.setBusy = id; delete T.setErr[id]; paint();
  try { await post("/api/trade-settings", body); }
  catch (e){ const cur = byId(id); if (cur) cur.trade = prev; T.setErr[id] = `Not saved: ${e.message}`; }
  T.setBusy = null; await loadState(); paint();
}
export function chooseTrade(id, connection, mode){
  const it = byId(id); if (!it) return;
  if (!connection) return setTrade(id, null, "off");
  if (mode !== "auto") return setTrade(id, connection, mode);
  const c = connBy(connection);
  askConfirm({title: "Place orders automatically?", ok: "Turn on Auto", danger: isLive(c),
    body: `<p>Orders will be placed on <b>${esc(exName(c))} (${netWord(c)})</b> without asking, every time ${esc(it.strategy)} signals on ${esc(it.symbol)}.</p>
      ${isLive(c) ? `<p><b>This connection uses real money.</b> You can lose it.</p>` : `<p>This is a testnet connection, so no real money is involved.</p>`}
      <p>You can switch back to Ask me or Off at any time, or press Stop all trading.</p>`,
    onOk: () => setTrade(id, connection, "auto"), onCancel: () => paintDetailFresh()});
}
export function paintDetailFresh(){ const el = $("#detail"); el._h = null; paint(); }   // resets a <select> the user changed but did not confirm

/* trading tab */
export function journalHTML(e, timeOnly){
  const sym = esc(e.symbol || ""), side = e.side ? `<span class="${sideOf(e.side) === "short" ? "down" : "up"}">${sideOf(e.side) === "short" ? "SHORT" : "LONG"}</span> ` : "";
  // a reason the venue did not report is a guess from the exit price, and says so
  const reason = e.reason && e.reason_estimated ? `${e.reason} (estimated from the exit price)` : e.reason;
  const on = e.connection ? ` on ${esc(e.connection)}` : "", why = whySpan([...(Array.isArray(e.reasons) ? e.reasons : []), reason, e.error]);
  let t;
  switch (e.event){
    case "opened": t = `Opened ${side}${sym}${isNum(e.qty) ? ` · ${fmtQty(e.qty)}` : ""}${isNum(e.entry) ? ` at ${fmtP(e.entry)}` : ""}${on}`; break;
    case "closed": t = `Closed ${side}${sym}${isNum(e.exit) ? ` at ${fmtP(e.exit)}` : ""}${isNum(e.pnl) ? ` · <span class="${cls(e.pnl)}">${fmtUsdS(e.pnl)}</span>` : ""}${on}`; break;
    case "rejected": t = `<span class="down">Order rejected</span> for ${side}${sym}${on}`; break;
    case "failed": t = `<span class="down">${e.action === "close" ? "Close failed" : "Order failed"}</span> for ${side}${sym}${on}${isNum(e.attempt) ? ` · try ${e.attempt}, trying again` : ""}`; break;
    case "close_failed": t = `<span class="down">Could not close</span> ${side}${sym}${on}: it is still open`; break;
    case "exit_caught_up": t = `Missed exit caught up: closing ${side}${sym}${on}`; break;
    case "missing_but_protected": t = `<span class="down">Not shown, but its stop is live</span>: ${side}${sym}${on}; kept open`; break;
    case "closed_after_missing": t = `<span class="down">Closed after missing</span>: ${side}${sym}${on} was not shown for a while; leftover orders cancelled`; break;
    case "open_unknown": t = `<span class="down">Fill unknown</span> for ${side}${sym}${on}: tracked as open, not sent again`; break;
    case "open_confirmed": t = `Fill confirmed: ${side}${sym}${isNum(e.qty) ? ` · ${fmtQty(e.qty)}` : ""}${isNum(e.entry) ? ` at ${fmtP(e.entry)}` : ""}${on}`; break;
    case "open_not_filled": t = `Did not fill: ${side}${sym}${on}, nothing booked`; break;
    case "open_unprotected": t = `<span class="down">Open without a stop</span>: ${side}${sym}${on}. The stop was refused and the close failed; still trying to close it`; break;
    case "skipped": t = `Skipped ${side}${sym}${on}`; break;
    case "nofill": t = `No fill for ${side}${sym}${on}${isNum(e.attempt) && isNum(e.of) ? ` · try ${e.attempt} of ${e.of}` : ""}`; break;
    case "approval_requested": t = `Asked for your approval: ${side}${sym}${on}`; break;
    case "kill_switch": t = e.on === false ? "Kill switch turned off. Trading resumed." : "Kill switch turned on. All trading stopped."; break;
    case "foreign_positions": t = `<span class="down">Positions opened elsewhere</span> on ${esc(e.connection || "")}: ${(Array.isArray(e.positions) ? e.positions : []).map(f => `${esc(f.symbol || "")} ${esc(f.side || "")}`).join(", ")}`; break;
    case "switched_off": t = `<span class="down">Switched off by your rule</span>: ${esc(e.strategy || "")} on ${sym}${on}`; break;
    case "switch_off_rule": t = `Switch-off rule ${e.cleared ? "cleared" : "set"} for ${esc(e.strategy || "")} on ${sym}${on}`; break;
    case "connection_added": t = `Connection ${esc(e.connection || e.name || "")} added`; break;
    case "connection_removed": t = `Connection ${esc(e.connection || e.name || "")} removed`; break;
    case "trade_settings": t = `${esc(e.strategy || "")} on ${sym} set to ${e.mode === "auto" ? "Auto" : e.mode === "ask" ? "Ask me" : "Off"}${e.connection && e.mode !== "off" ? on : ""}`; break;
    case "news_check": t = `News check for ${esc(e.strategy || "")}${sym ? ` on ${sym}` : ""} · ${e.result === "clear" ? "nothing in the way" : "news found"}${e.decision && e.decision !== "recheck" ? ` · ${esc(e.decision)}` : ""}`; break;
    case "news_answer": t = `You answered the news check${sym ? ` for ${sym}` : ""} · ${esc(e.decision || "")}`; break;
    default: t = esc(human(e.event || "event")) + (sym ? ` · ${sym}` : "");
  }
  const sub = [e.strategy && !["trade_settings", "news_check", "news_answer", "switched_off", "switch_off_rule"].includes(e.event) ? esc(e.strategy) : "", why].filter(Boolean).join(" · ");
  return `<div class="jrow"><span class="t">${isNum(e.at) ? (timeOnly ? fmtClock(tsMs(e.at)) : fmtDT(tsMs(e.at))) : ""}</span><span>${t}</span>${sub ? `<span class="x">${sub}</span>` : ""}</div>`;
}
/* The picker used to be a search over 57 exchanges, which asked the user to have an opinion
   before they had any reason to. Three, each explained in a line. */
export const VENUES = [
  {k: "fortell-eval", mark: "FT", name: "Fortell evaluation", brand: "fortell", brandName: "Fortell", env: "Evaluation", kind: "fortell", exchange: "fortell", testnet: true,
   stakes: "evaluation", say: "A paper balance with real Phoenix fills and real stakes, since losing the loss room ends the run. Nothing to install."},
  {k: "binance-demo", mark: "BN", name: "Binance demo", brand: "binance", brandName: "Binance", env: "demo", kind: "ccxt", exchange: "binanceusdm", testnet: true,
   brandSay: "Binance's own futures. A demo account on fake money, or live on your real funds.",
   say: "Binance's own practice account. Fake money, real prices."},
  {k: "binance-live", mark: "BN", name: "Binance live", brand: "binance", brandName: "Binance", env: "live", kind: "ccxt", exchange: "binanceusdm", testnet: false,
   say: "Real money. Orders spend your actual funds."},
  {k: "hyperliquid-testnet", mark: "HL", name: "Hyperliquid testnet", brand: "hyperliquid", brandName: "Hyperliquid", env: "testnet", kind: "ccxt", exchange: "hyperliquid", wallet: true, testnet: true,
   brandSay: "Hyperliquid perps. A practice network on fake money, or live on your real funds.",
   say: "Hyperliquid's practice network. Fake money, real order books."},
  {k: "hyperliquid-live", mark: "HL", name: "Hyperliquid live", brand: "hyperliquid", brandName: "Hyperliquid", env: "live", kind: "ccxt", exchange: "hyperliquid", wallet: true, testnet: false,
   say: "Real money. Orders spend your actual funds."},
  {k: "tradexyz-testnet", mark: "XYZ", name: "trade.xyz testnet", brand: "tradexyz", brandName: "trade.xyz", env: "testnet", kind: "ccxt", exchange: "hyperliquid", dex: "xyz", wallet: true, testnet: true,
   brandSay: "Stocks, indices and commodities on Hyperliquid, margin kept apart from its other perps.",
   say: "Stocks, indices and commodities on Hyperliquid's practice network. Fake money."},
  {k: "tradexyz-live", mark: "XYZ", name: "trade.xyz live", brand: "tradexyz", brandName: "trade.xyz", env: "live", kind: "ccxt", exchange: "hyperliquid", dex: "xyz", wallet: true, testnet: false,
   say: "Real money. Stocks, indices and commodities on Hyperliquid, with margin kept apart from its other perps."},
  {k: "phoenix", mark: "PX", name: "Phoenix", brand: "phoenix", brandName: "Phoenix", env: "account", kind: "phoenix", exchange: "phoenix", testnet: false,
   say: "Real money, your own account on Solana. Trades with a key that cannot withdraw."},
  {k: "pacifica", mark: "PF", name: "Pacifica", brand: "pacifica", brandName: "Pacifica", env: "account", experimental: true, kind: "pacifica", exchange: "pacifica", testnet: false,
   say: "Real money, your own account on Solana. Trades with an API Agent Key. A Pacifica agent key can also withdraw, so turn on withdrawal 2FA and keep only trading funds in the account."},
  {k: "imperial", mark: "IM", name: "Imperial", brand: "imperial", brandName: "Imperial", env: "account", experimental: true, kind: "imperial", exchange: "imperial", testnet: false,
   say: "Real money, your own Imperial perps account on Solana. Trades with a signer-delegate key that cannot withdraw."},
  {k: "bullet", mark: "BU", name: "Bullet", brand: "bullet", brandName: "Bullet", env: "account", experimental: true, kind: "bullet", exchange: "bullet", testnet: false,
   say: "Real money, your own Bullet account on Solana (gated mainnet, needs an access code). Trades with a delegate key that cannot withdraw."},
  {k: "jupiter-perps", mark: "JUP", name: "Jupiter Perps", brand: "jupiter-perps", brandName: "Jupiter Perps", env: "wallet", experimental: true, kind: "jupiter_perps", exchange: "jupiter-perps", testnet: false,
   say: "Real money, a dedicated wallet on Solana (SOL, ETH, BTC). Jupiter has no withdraw-proof key, so fund this wallet with only what you will trade. Stops are keeper-run and best-effort."},
];
/* A ccxt connection is one of several on an exchange, told apart by exchange, testnet and dex.
   A non-ccxt venue (Fortell, Phoenix) is the only one of its kind, and is saved without an
   exchange (e.g. {kind: "fortell", exchange: null, testnet: false}), so match it on kind. */
export const venueOf = c => VENUES.find(v => v.kind === "ccxt" ? (v.exchange === (c.exchange || c.adapter) && v.testnet === !!c.testnet && (v.dex || "") === (c.dex || "")) : v.kind === c.kind);
/* Each venue's own logo, keyed by venue k, served from /static/venues. The two-letter text
   mark stays the fallback when a logo is missing or fails to load. The new venues other agents
   are adding on their own branches (pacifica, gmtrade, jupiter-perps, velocity, bullet,
   imperial) are listed here too, so their logo shows the moment their VENUES entry merges in. */
export const VENUE_LOGOS = {
  "fortell-eval": "fortell.svg",
  "binance-demo": "binance.png", "binance-live": "binance.png",
  "hyperliquid-testnet": "hyperliquid.png", "hyperliquid-live": "hyperliquid.png",
  "tradexyz-testnet": "tradexyz.png", "tradexyz-live": "tradexyz.png",
  "phoenix": "phoenix.svg",
  "pacifica": "pacifica.svg",
  "gmtrade": "gmtrade.svg",
  "jupiter-perps": "jupiter.svg",
  "velocity": "drift.svg",
  "bullet": "bullet.png",
  "imperial": "imperial.png"
};
/* The mark box: the venue's logo laid over its two-letter fallback. If the logo is unknown or
   fails to load the <img> drops out and the text shows through. An <img>, never inline SVG, so
   a logo file can never run script. The venue's name sits right beside it, so the box is
   aria-hidden. */
export function markHTML(key, text){
  const logo = key && VENUE_LOGOS[key];
  return `<span class="cmark" aria-hidden="true">${logo
    ? `<img class="cmark-logo" src="/static/venues/${logo}" alt="" aria-hidden="true" loading="lazy" onerror="this.remove()">` : ""
  }<span class="cmark-txt">${esc(text)}</span></span>`;
}
/* An evaluation is paper money bought with real money: neither "Paper" nor "real money". */
// Venue-neutral: an account is an evaluation when its venue is marked stakes:"evaluation", or when
// the adapter stamps a generic evaluation flag on the saved connection. No venue is special-cased;
// absent any such field the account falls back to the plain Practice (testnet/demo) vs Real money split.
export const isEvaluation = (c, v) => (v && v.stakes === "evaluation") || (!!c && (c.stakes === "evaluation" || c.account_type === "evaluation" || c.evaluation === true));
const EVAL_TAG = `<span class="dtag warn" title="A paper balance, but real stakes: losing the loss room ends the run you paid for.">Evaluation</span>`;
/* The four newest venues are built and tested offline but not yet run against a live order.
   Driven by `experimental: true` on the VENUES entry, so the tag is one line to remove later. */
export const EXP_TAG = `<span class="dtag warn" title="Built and tested offline; not yet verified with a live order.">Experimental</span>`;
/* One shared read of what a connection has at stake, used by the Connections tree and by the
   Desk's step 4 so the two can never disagree. An evaluation is amber and never reads as "Real
   money"; real money is red; a testnet / demo is green "Paper". */
export function stakesTag(c){
  const v = venueOf(c);
  if (isEvaluation(c, v)) return {word: "Evaluation", cls: "t-eval"};
  if (isLive(c)) return {word: "Real money", cls: "t-real"};
  return {word: "Paper", cls: "t-paper"};
}
/* The account's own label, from only what the page already holds (saved at connect / Test
   time): "Eval $100 · #9XYV", or the name and connect-time balance when the venue reported no
   size. No call is ever made to the venue. */
export function accountLabel(c){
  if (!c) return "";
  const isEval = isEvaluation(c, venueOf(c));
  const size = isNum(c.capital_usd) ? c.capital_usd : (isNum(c.baseline_equity) ? c.baseline_equity : null);
  const id = c.account_id ? ` · #${String(c.account_id)}` : "";
  if (isNum(size)) return `${isEval ? "Eval" : "Acct"} ${fmtUsd(size, 0)}${id}`;
  return `${c.name || ""}${id}`;
}
/* Which venue's candles a connection trades on, for the "prices from <venue>" line. The brand
   name, since the engine routes each connection's orders to signals from its own venue. */
export const priceFeed = c => { const v = venueOf(c); return (v && v.brandName) || exName(c); };
/* One connection's floor-hit odds, as the background thread last computed them. Null until
   the first compute, or when the account's room cannot be read. */
export const floorOdds = name => ((trading().floor_odds || {}).connections || {})[name] || null;
/* A compact line near the room-left area: the chance of reaching the loss floor within N
   trades at the current risk size, with a structured hover that lays out the trade-off at
   smaller risk sizes. Report-only, and it never suggests a number. Nothing is shown until the
   odds are computed or when there are too few trades to say. */
export function floorOddsHTML(name){
  const r = floorOdds(name);
  if (!r || !r.ok || !Array.isArray(r.rows) || !r.rows.length) return "";
  const atNow = x => Math.abs((x.risk_fraction ?? 0) - 1) < 1e-9;
  const now = r.rows.find(atNow) || r.rows[0];
  const pct = isNum(now.prob) ? Math.round(now.prob * 100) : null;
  if (pct == null) return "";
  const rowLines = r.rows.map(x => {
    const p = isNum(x.prob) ? `${Math.round(x.prob * 100)}%` : DASH;
    const med = isNum(x.median_trades_to_floor) ? `, ${Math.round(x.median_trades_to_floor)} trades to it` : "";
    return `${fmtUsd(x.risk_per_trade_usd)} a trade${atNow(x) ? " (now)" : ""}: ${p}${med}`;
  });
  const tip = [
    `Chance of reaching the loss floor within ${r.n_trades} trades.`,
    `Room left ${fmtUsd(r.room_left_usd)} to ${r.room_basis === "the venue" ? "the venue's floor" : "your floor"}.`,
    `From ${r.trades_used} ${r.source} trades.`,
    ...rowLines,
    `Report only. Smaller risk lowers the odds. You decide.`,
  ].join("\n");
  const cls = pct >= 50 ? "down" : pct >= 20 ? "warn" : "";
  return `<span class="jar floorodds ${cls}" data-tip="${esc(tip)}">Floor in ${r.n_trades}: ~${pct}%</span>`;
}
/* Plain words lead and the jargon follows quietly, so each block asks one thing and says
   what it costs. Leverage, margin and the label have safe defaults and live behind "more". */
/* What key a venue needs, whether it can withdraw, and where to make it. One source for the connect
   form and the venue info modal, so the facts never drift. Facts from the code, nothing invented. */
export function venueKeyHelp(v){
  const wallet = !!(v && v.wallet), k = v && v.kind;
  return k === "fortell"
    ? `Fortell gives you one key. <a class="link" href="https://fortell.finance/developers/authentication" target="_blank" rel="noopener">Create it here</a>.`
    : wallet
    ? `Use an <b>API wallet</b>: it can trade but cannot withdraw. <a class="link" href="https://app.hyperliquid${v.testnet ? "-testnet" : ""}.xyz/API" target="_blank" rel="noopener">Create one here</a>, then paste its private key. Never your wallet's own key.`
    : k === "phoenix" ? `Never your main wallet's key: it can withdraw, and is refused. Make a separate trading wallet, set it as your account's <a class="link" href="https://docs.phoenix.trade/sdk/accounts#set-position-authority" target="_blank" rel="noopener">position authority</a> (it can trade but not withdraw), and send it a little SOL for fees.`
    : k === "pacifica" ? `Create an <b>API Agent Key</b> at <a class="link" href="https://app.pacifica.fi/apikey" target="_blank" rel="noopener">pacifica.fi</a> and paste its private key; your main wallet's key is refused. Note: a Pacifica agent key can still withdraw, so turn on withdrawal 2FA and keep only trading funds in the account.`
    : k === "imperial" ? `Never your main wallet's key: it can withdraw, and is refused. Register a separate <a class="link" href="https://docs.imperial.trade" target="_blank" rel="noopener">signer delegate</a> on your Imperial account (it can trade but not withdraw) and paste its key.`
    : k === "bullet" ? `Never your main wallet's key: it can withdraw, and is refused. Register a separate <a class="link" href="https://tradingapi.bullet.xyz/docs/delegate-accounts.html" target="_blank" rel="noopener">delegate</a> on your ${esc(v.name)} account (it can trade but not withdraw) and paste its key.`
    : k === "jupiter_perps" ? `Jupiter has no withdraw-proof key: the key that trades can also move funds. So make a <b>dedicated wallet</b> (e.g. <code>solana-keygen new</code>), fund it with only the money you will trade here (USDC for shorts, the asset for longs) plus a little SOL for fees, and paste that wallet's key. Never your main wallet.`
    : `Make a <b>trade-only</b> key with withdrawals disabled. Type it here, never into the chat.`;
}
/* Per-side fee and slippage (bps), mirroring dashboard/data.py VENUE_COSTS. Only the brands the
   backend actually prices are listed; a brand not here has no known cost default, so the modal omits
   the Costs row rather than guess. */
export const VENUE_COSTS = {
  fortell: [3.5, 2.0], phoenix: [10, 5], binance: [10, 5],
  hyperliquid: [4.5, 3.0], tradexyz: [4.5, 3.0], "jupiter-perps": [6.0, 3.0],
};
export function formHTML(){
  const f = T.form, tr = trading(), locals = tr.local_adapters || (T.ex && T.ex.local_adapters) || [];
  const v = VENUES.find(x => x.kind === f.kind && x.exchange === f.exchange && x.testnet === !!f.testnet && (x.dex || "") === (f.dex || ""));
  const lev = Number(f.leverage) || 1, real = v && !v.testnet;
  const q = (title, help, body, say) => `<section class="cxq"><h4>${title}</h4>${help ? `<p class="help">${help}</p>` : ""}${body}${say || ""}</section>`;
  const say = (t, warn) => `<p class="cxsay ${warn ? "warn" : ""}">${t}</p>`;

  const wallet = !!(v && v.wallet);   // signs with a wallet key: an address plus an API wallet's private key
  const px = v && v.kind === "phoenix";
  const pf = v && v.kind === "pacifica";
  const imp = v && v.kind === "imperial";
  const bul = v && v.kind === "bullet";
  const jup = v && v.kind === "jupiter_perps";
  const solKeys = px || jup;          // a Solana wallet address + its key + an optional RPC
  const keyHelp = venueKeyHelp(v);
  const row = (id, ff, label, type, auto, ph) => `<div class="cxrow"><label for="${id}">${label}</label><input class="in" id="${id}" data-ff="${ff}" type="${type}"${ph ? ` placeholder="${ph}"` : ""} autocomplete="${auto}" spellcheck="false"></div>`;
  const check = (id, ff, label) => `<div class="cxrow"><label for="${id}" style="order:2"><input id="${id}" data-ff="${ff}" type="checkbox"${T.form[ff] ? " checked" : ""} style="width:auto;margin-right:.5em"> ${label}</label></div>`;
  const keys = q("Its keys", keyHelp,
    wallet
    ? row("ff-wal", "wallet_address", "Wallet address", "text", "off", "0x…")
      + row("ff-pk", "private_key", "API wallet private key", "password", "new-password")
    : solKeys ? row("ff-key", "api_key", jup ? "Dedicated wallet address" : "Wallet address", "text", "off")
      + row("ff-sec", "secret", "Trading key", "password", "new-password")
      + row("ff-rpc", "password", "Solana RPC (optional)", "password", "off")
      + (jup ? check("ff-confirm", "confirm", "This wallet holds only money I'm willing to trade here.") : "")
    : pf ? row("ff-key", "api_key", "Wallet address", "text", "off") + row("ff-sec", "secret", "Agent key", "password", "new-password")
    : (imp || bul) ? row("ff-key", "api_key", "Wallet address", "text", "off") + row("ff-sec", "secret", "Delegate trading key", "password", "new-password")
    : row("ff-key", "api_key", "API key", "password", "off") +
    (v && v.kind === "fortell" ? "" : row("ff-sec", "secret", "Secret", "password", "new-password")),
    say(`Stored in ${esc(tr.keys_stored_in || "a private store")} on this computer. Your agent never sees them.`));

  const floor = q("Stop everything after losing", "Once this account is down by that much, every position closes and nothing new is placed until you change it.",
    `<div class="money"><span class="cur">$</span><input id="ff-floor" data-ff="floor" type="number" min="1" step="1" placeholder="50"></div>`,
    f.floor ? "" : say("The one limit nobody should leave empty.", true));

  const LEV = [1, 2, 5, 10, 25];
  const more = `<details class="cxmore" ${f.adv ? "open" : ""} data-tr="adv"><summary>More: borrowing, margin and a name</summary><div class="inner">
    <div><div class="cxrow"><label>Borrowing</label><span class="seg">${LEV.map(n => `<button type="button" data-tr="lev" data-v="${n}" aria-pressed="${lev === n}">${n}×</button>`).join("")}</span></div>
      ${lev <= 1 ? say("No borrowing: a position can only lose what you put into it.")
        : say(`At ${lev}× a move of about ${(100 / lev).toFixed(lev > 20 ? 1 : 0)}% against you wipes out the whole position.`, lev > 3)}</div>
    <div><div class="cxrow"><label>Margin</label><span class="seg">${[["isolated", "Isolated"], ["cross", "Cross"]].map(([k, l]) => `<button type="button" data-tr="margin" data-v="${k}" aria-pressed="${f.margin_mode === k}">${l}</button>`).join("")}</span></div>
      ${f.margin_mode === "cross" ? say("Cross: one bad trade can drain your whole futures balance.", true) : say("Isolated: each trade can only lose the money set aside for it.")}</div>
    <div class="cxrow"><label for="ff-name">Call it</label><input class="in" id="ff-name" data-ff="name" placeholder="${esc(v ? v.k : "my-broker")}" autocomplete="off" spellcheck="false" maxlength="40" style="max-width:220px"></div>
    ${locals.length ? `<div class="cxrow"><label>Your own</label><span class="seg">${locals.map(a => `<button type="button" data-tr="adapter" data-v="${esc(a)}" aria-pressed="${f.kind === "local" && f.adapter === a}">${esc(a)}</button>`).join("")}</span></div>` : ""}
  </div></details>`;

  void real;
  return keys + floor + more;
}
/* The whole flow lives in one overlay: the page behind it is the answer, not a step. */
export function connectModalHTML(){
  const f = T.form, cc = ccxtState();
  const v = VENUES.find(x => x.kind === f.kind && x.exchange === f.exchange && x.testnet === !!f.testnet && (x.dex || "") === (f.dex || ""));
  const needsCcxt = f.kind === "ccxt" && !cc.installed;
  const body = needsCcxt
    ? `<section class="cxq"><h4>One-time setup</h4>
       <p class="help">${esc(v ? v.name : "This broker")} needs exchange support: a download of about 60 MB, around a minute. Fortell needs none of it.</p>
       ${cc.installing ? `<p class="cxsay">Installing… you can keep using the rest of the dashboard.</p>`
         : `${cc.error ? say_err(cc.error) : ""}<button class="dbtn primary" data-tr="install">${cc.error ? "Try the install again" : "Install exchange support"}</button>`}</section>`
    : formHTML();
  const title = v ? `Connect ${esc(v.name)}` : f.kind === "local" ? `Connect ${esc(f.adapter || "your adapter")}` : "Connect a broker";
  const sub = v && !v.testnet
    ? `<p class="cxsay warn" style="margin:0">Real money. Every order this places spends your actual funds.</p>`
    : `<p class="dnote">${esc(v ? v.say : "Nothing can trade until a broker is connected.")}</p>`;
  return `<div class="cxwrap" data-tr="cx-bg"><div class="cx" role="dialog" aria-modal="true" aria-labelledby="cx-t">
    <form data-tr-form="conn" autocomplete="off">
      <div class="cxhead"><h3 id="cx-t">${title}</h3>${v && v.experimental ? " " + EXP_TAG : ""}
        <button type="button" class="iconbtn" data-tr="form-close" aria-label="Close">✕</button>
        ${sub}</div>
      ${body}
      <div class="cxfoot"><span class="msg">${T.formMsg && !T.formMsg.ok ? `<span class="bad">${esc(T.formMsg.text)}</span>`
        : `Checks the keys by reading your balance. Nothing is bought or sold.`}</span>
        <span class="right"><button type="button" class="dbtn" data-tr="form-close">Cancel</button>
          <button class="dbtn primary" type="submit" ${T.formBusy || needsCcxt ? "disabled" : ""}>${T.formBusy ? "Testing your keys…" : "Connect &amp; test"}</button></span></div>
    </form></div></div>`;
}
const say_err = t => `<p class="cxsay warn">The install did not finish: ${esc(t)}</p>`;
export const journal = () => (trading().journal || []).slice().sort((x, y) => (tsMs(y.at) || 0) - (tsMs(x.at) || 0));   // newest first, whatever order it arrives in
export const TSUBS = [["overview", "Overview"], ["activity", "Activity"], ["limits", "Limits"]];
export const JCAT = {opened: "trades", closed: "trades", approval_requested: "trades", rejected: "problems", failed: "problems", close_failed: "problems", open_unprotected: "problems", skipped: "problems", nofill: "problems", exit_caught_up: "trades",
  missing_but_protected: "problems", closed_after_missing: "problems",
  open_unknown: "problems", open_confirmed: "trades", open_not_filled: "trades",
  trade_settings: "settings", kill_switch: "settings", switched_off: "settings", switch_off_rule: "settings", connection_added: "settings", connection_removed: "settings",
  news_check: "settings", news_answer: "settings"};
export const jIn = (e, f) => f === "all" || JCAT[e.event] === f;
export function dayLabel(ms){
  const d = new Date(ms), t = new Date(), y = new Date(Date.now() - 864e5);
  return d.toDateString() === t.toDateString() ? "Today" : d.toDateString() === y.toDateString() ? "Yesterday" : fmtDay(ms, d.getFullYear() !== t.getFullYear());
}
export function positionsTableHTML(ps){
  return `<div class="tw"><table><thead><tr><th>Market</th><th>Side</th><th class="num">Quantity</th><th class="num">Entry</th><th class="num">Unrealized P/L</th><th class="num">Liquidation${itip(`If the price reaches this level the exchange closes the position and its margin is lost.`)}</th><th class="num">Stop</th><th class="num">Target</th><th>Exchange</th><th>Opened</th></tr></thead><tbody>${
    ps.map(p => { const c = connBy(p.connection), k = esc(posKey(p)); return `<tr><td><button class="link" data-id="${esc(idOf(p.strategy, p.symbol))}" style="font-weight:600;color:inherit">${esc(p.symbol)}</button> <span class="faint">${esc(p.strategy)}</span></td><td>${sideHTML(p.side)}</td><td class="num">${fmtQty(p.qty)}</td><td class="num">${fmtP(p.entry)}</td>
      <td class="num"><span data-pl="${k}" data-f="pnl"></span></td><td class="num"><span data-pl="${k}" data-f="liq"></span></td><td class="num">${fmtP(p.stop)}</td><td class="num">${fmtP(p.target)}</td><td>${esc(p.connection || "")} ${netTag(c)}</td><td class="mut">${isNum(p.opened_at) ? fmtDT(tsMs(p.opened_at)) : DASH}</td></tr>`; }).join("")
  }</tbody></table></div>`;
}
/* How many truly independent bets the open positions are, report only. A compact line with
   a structured hover; the sign-adjusted correlation maths runs on the server. */
export function betsLineHTML(){
  const b = effectiveBets();
  if (!b || !isNum(b.n_eff) || b.n_with_data < 2) return "";
  const pairs = (b.top_pairs || []).map(p => `${p.a} + ${p.b}: ${isNum(p.rho) ? p.rho.toFixed(2) : "?"}`).join("\n");
  const tip = [
    b.method ? `Method: ${b.method}.` : "",
    `Average pairwise correlation: ${isNum(b.rho_avg) ? b.rho_avg.toFixed(2) : "n/a"}`,
    isNum(b.points) ? `Window: last ${b.points} daily returns, sign adjusted for long and short` : "",
    pairs ? `Most correlated:\n${pairs}` : "",
    b.missing && b.missing.length ? `No data: ${b.missing.map(m => m.symbol || "?").join(", ")}` : "",
    "Report only. No limit is applied.",
  ].filter(Boolean).join("\n");
  return `<p class="note betsline" style="padding-top:0;margin-top:2px">
    <b>~${b.n_eff} independent ${b.n_eff === 1 ? "bet" : "bets"}</b> from ${b.n_with_data} positions${itip(tip)}
    <span class="mut"> ${esc(b.sentence || "")}</span></p>`;
}
export function overviewHTML(){
  const tr = trading(), cs = conns(), ps = positions(), kill = !!tr.kill_switch, ap = pendingApprovals(), log = journal();
  const live = cs.filter(isLive).length, on = active().filter(a => a.trade && a.trade.connection && a.trade.mode && a.trade.mode !== "off"), auto = on.filter(a => a.trade.mode === "auto").length;
  const today = new Date().toDateString(), closed = log.filter(e => e.event === "closed" && isNum(e.pnl) && isNum(e.at) && new Date(tsMs(e.at)).toDateString() === today), pnl = closed.reduce((s, e) => s + e.pnl, 0);
  const cell = (k, v, s) => `<div><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s || "&nbsp;"}</div></div>`;
  const status = kill ? cell("Trading", `<span class="down">Stopped</span>`, "by the kill switch")
    : !cs.length ? cell("Trading", `<span class="mut">Not set up</span>`, "no exchange connected")
    : on.length ? cell("Trading", "Running", `${auto} automatic · ${on.length - auto} ask first`)
    : cell("Trading", `<span class="mut">Idle</span>`, "no strategy is set to trade");
  return `<div class="grid ov5">
      ${status}
      ${cell("Connections", cs.length, cs.length ? `${cs.length - live} testnet · ${live ? `<span style="color:var(--warn)">${live} LIVE</span>` : "0 live"}` : `<a class="link" href="#connections">Connect a broker</a>`)}
      ${cell("Open positions", ps.length, ps.length ? esc([...new Set(ps.map(p => p.symbol))].join(", ")) : "none")}
      ${cell("Today's profit / loss" + itip("Profit and loss of the trades Open Trading Agents closed today, added up. Open positions are not included."), closed.length ? `<span class="${cls(pnl)}">${fmtUsdS(pnl)}</span>` : `<span class="mut">${fmtUsd(0)}</span>`, `${closed.length} closed`)}
      ${cell("Pending approvals" + itip("Orders that a strategy set to Ask me wants to place. Each one expires if you do not answer in time."), ap.length, "")}
    </div>
    ${!cs.length ? `<p class="note">Nothing is traded until you <a class="link" href="#connections">connect a broker</a>.</p>` : ""}
    ${ap.length ? `<div class="sec"><h3>Pending approvals</h3></div><div class="jlist">${ap.map(a => {
      const sg = a.signal || {}, o = a.order || {}, c = connBy(a.connection), side = sideOf(sg.action || o.side);
      return `<div class="jrow"><span class="t" data-exp="${tsMs(a.expires_at) || ""}"></span><span><span class="${side === "short" ? "down" : "up"}">${side === "short" ? "SHORT" : "LONG"}</span> ${esc(sg.symbol || o.symbol || "")} · ${fmtQty(o.qty)} at about ${fmtP(isNum(o.price) ? o.price : sg.ref_price)} on ${esc(a.connection || "")} ${netTag(c)} <button class="link" data-tr="goto-appr" data-k="${esc(a.id)}" style="margin-left:8px">Review</button></span>
        <span class="x">${esc(sg.strategy || "")}</span></div>`; }).join("")}</div>` : ""}
    <div class="sec"><h3>Open positions${itip("Positions Open Trading Agents opened for you. Profit, loss and the liquidation price come from the exchange and refresh about every 15 seconds.")}</h3></div>
    ${ps.length ? betsLineHTML() : ""}
    ${ps.length ? positionsTableHTML(ps) : `<p class="note" style="padding-top:0">No open positions.</p>`}
    <div class="sec"><h3>Recent activity</h3><span class="aux">${log.length ? `<a class="link" href="#trading/activity">View all activity →</a>` : ""}</span></div>
    ${log.length ? `<div class="jlist">${log.slice(0, 5).map(e => journalHTML(e)).join("")}</div>` : `<p class="note" style="padding-top:0">Nothing yet.</p>`}
    ${cs.length || kill ? `<div class="sec"><h3>Emergency stop${itip("Stops everything at once: closes the positions Open Trading Agents opened, skips pending approval requests, and places no new orders until you resume.")}</h3></div><div class="trow">
      ${kill ? `<button class="btn primary" data-tr="resume" ${T.killBusy ? "disabled" : ""}>Resume trading</button>` : `<button class="btn stop" data-tr="kill" ${T.killBusy ? "disabled" : ""}>Stop all trading</button>`}</div>` : ""}`;
}
export function activityHTML(){
  const all = journal(), f = T.actFilter, list = all.filter(e => jIn(e, f)), shown = list.slice(0, T.actShow);
  const chips = [["all", "All"], ["trades", "Trades"], ["problems", "Problems"], ["settings", "Settings"]];
  let day = "", rows = "";
  for (const e of shown){
    const d = isNum(e.at) ? dayLabel(tsMs(e.at)) : "";
    if (d !== day){ rows += `<div class="dayh">${esc(d || "Undated")}</div>`; day = d; }
    rows += journalHTML(e, true);
  }
  return `<div class="chips"><span class="seg" role="group" aria-label="Filter activity">${chips.map(([k, l]) => { const n = all.filter(e => jIn(e, k)).length; return `<button data-tr="act-filter" data-v="${k}" aria-pressed="${k === f}">${l}<span class="n">${n}</span></button>`; }).join("")}</span></div>
    ${shown.length ? `<div class="jlist">${rows}</div>` : `<p class="note">${all.length ? "Nothing of this kind yet." : "Nothing yet."}</p>`}
    ${list.length > shown.length ? `<div class="morerow"><button class="btn" data-tr="act-more">Show more</button><span class="faint">${shown.length} of ${list.length}</span></div>` : ""}`;
}
export function limitsHTML(){
  const tr = trading(), L = tr.limits || {}, X = tr.execution || {}, na = `<span class="mut">set in ~/.opentradingagents/config.yaml</span>`;
  const usd = v => isNum(v) ? fmtUsd(v, v % 1 ? 2 : 0) : na, num = v => isNum(v) ? String(v) : na;
  const syms = Array.isArray(L.allowed_symbols) ? (L.allowed_symbols.length ? esc(L.allowed_symbols.join(", ")) : "Any market") : na;
  /* optional caps: null means off, and the open amount sits beside the cap so the room left reads at a glance */
  const E = tr.exposure || {}, off = `<span class="mut">Off</span>`, sides = E.open_sides || {};
  const openRisk = isNum(L.max_open_risk_usd) ? `${fmtUsd(L.max_open_risk_usd, L.max_open_risk_usd % 1 ? 2 : 0)}${isNum(E.open_risk_usd) ? ` <span class="mut">now ${fmtUsd(E.open_risk_usd)} open</span>` : ""}` : off;
  const oneSide = isNum(L.max_same_side_positions) ? `${L.max_same_side_positions} per side <span class="mut">now ${sides.long || 0} long, ${sides.short || 0} short</span>` : off;
  const rows = [
    ["Max risk per trade", usd(L.max_risk_per_trade_usd), "The most a single trade may lose if its stop is hit. A strategy's own risk setting can be lower, never higher."],
    ["Max position size", usd(L.max_notional_usd), "The largest position value allowed, leverage included."],
    ["Max open positions", num(L.max_open_positions), "While this many positions are open, new entries are rejected."],
    ["Max open risk", openRisk, "Lost if every open stop is hit, the new entry included. An entry that would go above it is rejected. Off until you choose a number."],
    ["Max on one side", oneSide, "Most positions open long, or short, at once. Markets that move together act like one bet. Off until you choose a number."],
    ["Max daily loss", usd(L.max_daily_loss_usd), "Once today's losses reach this amount, no new orders are placed for the rest of the day."],
    ["Max orders per hour", num(L.max_orders_per_hour), "A brake in case a strategy starts firing far more often than it should."],
    ["Allowed symbols", syms, "Only these markets may be traded. An empty list means any market."],
    ["Max slippage", isNum(X.max_slippage_pct) ? `${X.max_slippage_pct}%` : na, "An entry only fills within this distance of the current price; whatever does not fill is cancelled."],
    ["Adverse limit", isNum(X.max_adverse_drift) ? `${Math.round(X.max_adverse_drift * 100)}% of the stop distance` : na, "A late signal is re-sized at the current price and placed, never at a larger size than you approved. But if price has already moved this far toward the stop since the signal, the setup is too far gone and the entry is refused."],
    ["Chase limit", isNum(X.max_favourable_drift) ? `${Math.round(X.max_favourable_drift * 100)}% of the stop distance` : na, "The other side of the same idea: if price has already run this far your way since the signal, entering now would be chasing, so it is refused."],
    ["Missed-fill retries", isNum(X.nofill_retries) ? String(X.nofill_retries) : na, "If nothing fills within the max slippage, how many more times to try with a fresh price before giving up."],
  ];
  return `<div class="sec"><h3>Hard limits${itip("Checked before every order, for every strategy. They cannot be changed from this page.")}</h3></div>
    <div class="tw"><table><thead><tr><th>Limit</th><th style="width:70%">Value</th></tr></thead><tbody>${rows.map(([k, v, d]) => `<tr><td style="font-weight:600">${k}${itip(d)}</td><td>${v}</td></tr>`).join("")}</tbody></table></div>
    <p class="note">Change them by asking your agent, or edit <code>~/.opentradingagents/config.yaml</code>.</p>`;
}
/* one row per connection: what it is, whether it spends real money, and the two things
   you can do to it */
/* Whether any strategy is already set to trade on this connection: decides whether its card
   invites you to finish setup or to review the limits you chose. */
export const tradesHere = name => active().some(a => (a.trade || {}).connection === name && (a.trade || {}).mode && (a.trade || {}).mode !== "off");
/* The on-page estimate of an account's worth: the balance recorded at connect time, plus the
   profit and loss booked in the journal, plus the open position's unrealized profit and loss.
   It is only an estimate: it misses fees, funding and anything closed outside the app, which
   is why the live read below is preferred and this is shown labelled "estimate". */
export function estimateValue(c, tr){
  const base = Number(c.baseline_equity);
  if (!isNum(base)) return null;
  const booked = (tr.journal || []).filter(e => e.event === "closed" && e.connection === c.name && isNum(e.pnl))
    .reduce((s, e) => s + e.pnl, 0);
  const open = (tr.positions || []).filter(p => p.connection === c.name)
    .reduce((s, p) => s + (p.live && isNum(p.live.unrealized_pnl) ? p.live.unrealized_pnl : 0), 0);
  return base + booked + open;
}
/* What to show for one connection's account: the value (the venue's own balance when we have
   it, else the estimate), the room left to the user's own loss floor computed from that value,
   and the venue's OWN remaining loss room when the venue has such a line. The live read comes
   from /api/state (live_accounts), cached and refreshed on a slow cadence. */
export function accountStanding(c, tr){
  const la = (tr.live_accounts || {})[c.name] || null;
  const floor = (tr.limits || {}).max_total_loss_usd;
  const base = Number(c.baseline_equity);
  const stopAt = isNum(base) && isNum(floor) ? base - floor : null;   // value at which trading stops
  const venueRoom = la && isNum(la.loss_room) ? la.loss_room : null;
  if (la && isNum(la.balance)){
    return {live: true, value: la.balance, asOf: la.as_of, error: null, venueRoom,
            roomToFloor: stopAt != null ? la.balance - stopAt : null};
  }
  const est = estimateValue(c, tr);
  return {live: false, value: est, asOf: la ? la.as_of : null, error: la ? la.error : null, venueRoom,
          roomToFloor: est != null && stopAt != null ? est - stopAt : null};
}
/* The live-standing line under a connection: value, room to your floor, the venue's own loss
   room, and either an "as of" time (live) or a plain "estimate" note when the venue was not
   read. Venue-agnostic: a venue with no loss room simply omits that part. */
export function standingLineHTML(c, tr){
  const st = accountStanding(c, tr);
  if (!isNum(st.value) && !isNum(st.venueRoom)) return "";
  // the standing leads in bold with the one number that matters -- how much this account can still lose
  // before it stops -- then the value it is read from and the venue's own loss room.
  const lead = isNum(st.roomToFloor) ? `<b class="stand-lead">${fmtUsd(st.roomToFloor)} left before this account stops</b>` : "";
  const parts = [];
  if (isNum(st.value)) parts.push(`${st.live ? "Value" : "Value (estimate)"} ${fmtUsd(st.value)}`);
  if (isNum(st.venueRoom)) parts.push(`venue loss room ${fmtUsd(st.venueRoom)}`);
  let tail;
  if (st.live && isNum(st.asOf)) tail = `as of ${ago(tsMs(st.asOf))}`;
  else if (st.error) tail = `could not read the live account, showing an estimate`;
  else tail = `estimate, live account not read yet`;
  const rest = [...parts, tail].filter(Boolean).join(" · ");
  return `<small class="mut stand" title="Prefers the venue's own balance and loss room; falls back to an estimate that misses fees and funding.">${lead}${lead && rest ? "<br>" : ""}${rest}</small>`;
}
/* One connected account, nested under its brand. The brand header carries the logo and name,
   so the child row stays short: a twig off the guide line, the account's own label, its
   stakes tag, and every action it had before (Finish setup / Review limits, Test, Remove).
   The label is built ONLY from what the page already holds -- the name you typed (which is
   how the three evaluations tell themselves apart, your "#xyz") and the balance recorded at
   connect time. The evaluation's bought size and account id never reach the page, so when
   that balance is missing the name alone stands in; no call is ever made to the venue. */
export function connRowHTML(c, tr){
  const busy = T.connBusy[c.name], m = T.connMsg[c.name], v = venueOf(c);
  const lev = Number(c.leverage), isEval = isEvaluation(c, v);
  // the account's size and id are saved at connect / Test time, never a call to the venue
  const size = isNum(c.capital_usd) ? c.capital_usd : Number(c.baseline_equity);
  const id = c.account_id ? ` <span class="bk-hint">#${esc(String(c.account_id))}</span>` : "";
  // the trading mode is what this account's live strategies are set to, read from the active list
  const ms = [...new Set((active() || []).filter(a => (a.trade || {}).connection === c.name
    && (a.trade || {}).mode && a.trade.mode !== "off").map(a => a.trade.mode))];
  const mode = ms.length ? ms.map(x => x === "auto" ? "Auto" : x === "ask" ? "Ask" : "Off").join(" · ") : "Off";
  const kv = (k, val) => `<div class="bk-kv"><span class="bk-k">${k}</span><span class="bk-v">${val}</span></div>`;
  // the account's own facts only. The hard limits (loss floor, max risk per trade, max open
  // positions) are one global set, not per account, so they are shown once for the whole page (see
  // pageLimitsHTML) instead of being repeated on every row where they would read as per-account.
  // leverage is shown only when it is above 1x (where it adds risk); 1x (no borrowing) is the quiet
  // default and earns no chip
  const acctKvs = kv("Mode", esc(mode))
    + (isNum(lev) && lev > 1 ? kv("Leverage", `${lev}×`) : "")
    + kv("Size", isNum(size) && size > 0 ? esc(fmtUsd(size)) : "not recorded");
  const acts = `<span class="acts"><button class="dbtn" data-tr="conn-setup" data-name="${esc(c.name)}">${tradesHere(c.name) ? "Review limits" : "Finish setup"}</button><button class="dbtn" data-tr="conn-test" data-name="${esc(c.name)}" ${busy ? "disabled" : ""}>${busy === "test" ? "Testing…" : "Test"}</button><button class="dbtn danger" data-tr="conn-remove" data-name="${esc(c.name)}" ${busy ? "disabled" : ""}>${busy === "remove" ? "Removing…" : "Remove"}</button></span>`;
  // the live standing line (real balance + the venue's own loss room, "as of") from PR #79
  return `<div class="brow child acct">
    <span class="nm"><b>${esc(c.name)}</b>${id}${standingLineHTML(c, tr)}${floorOddsHTML(c.name)}${checkHTML((tr.checks || {})[c.name])}</span>

    ${isEval ? EVAL_TAG : isLive(c) ? `<span class="dtag bad" title="Orders on this connection use your actual funds.">LIVE · real money</span>`
      : `<span class="dtag good" title="Practice money.">Paper</span>`}
    <div class="bk-ov">
      <div class="bk-groups">
        <div class="bk-grp"><span class="bk-gl">Account</span><div class="bk-kvs">${acctKvs}</div></div>
      </div>
      ${acts}
    </div>
    ${m ? `<span class="msg ${m.ok ? "up" : "down"}" role="status">${esc(m.text)}</span>` : ""}</div>`;
}
/* Whether this app's positions on a connection were checked at the venue, said plainly: when
   it was last read, or that it could not be and why, or that the dashboard has not run. Under
   it, anything open on the account that this app did not open. */
export function checkHTML(ck){
  if (!ck) return "";
  const when = isNum(ck.checked_at) ? fmtDT(tsMs(ck.checked_at)) : null;
  let line;
  if (ck.ok === false) line = `<small class="down">Could not check positions${when ? ` (last checked ${when})` : ""}: ${esc(ck.error || "no answer")}</small>`;
  else if (ck.stale) line = `<small class="down">Positions last checked ${when}. Nothing is checked while the dashboard is stopped.</small>`;
  else if (when) line = `<small>Positions checked ${when}</small>`;
  else line = ck.note ? `<small>${esc(ck.note)}</small>` : "";
  const fs = Array.isArray(ck.foreign) ? ck.foreign : [];
  const foreign = fs.length ? `<small class="down" role="status">Positions opened elsewhere on this account: ${fs.map(f => `${esc(f.symbol || "")} ${sideOf(f.side) === "short" ? "short" : "long"}`).join(", ")}. This app leaves them alone and will not trade those markets.</small>` : "";
  return line + foreign;
}
/* The one claim worth making on this page: what the thing reading your account may do with
   it. Every line matches a real rule, not a promise. */
export function canDoHTML(){
  const yes = ["Read your balances, positions and order status", "Place paper trades and run backtests",
    "Stop everything, and switch any strategy's trading off"];
  const no = ["Connect a broker, or see any key you typed here", "Turn on live trading for a strategy, on any venue",
    "Raise a risk limit without you changing it yourself"];
  return `<div class="can">${yes.map(t => `<div><span class="y">✓</span><span>${t}</span></div>`).join("")
    }${no.map(t => `<div><span class="n">✗</span><span>${t}</span></div>`).join("")}</div>`;
}
/* Brands group the venues: Binance's demo and live are two environments of one brand, and
   Fortell is one brand you may hold several evaluations on. Derived from VENUES in order, so
   a venue added on another branch joins its brand (or starts a new one) the moment its entry
   lands -- no second list to keep in step. */
export function brandsOf(venues = VENUES){
  const order = [], by = {};
  for (const v of venues){
    const key = v.brand || v.k;
    if (!by[key]){ by[key] = {key, name: v.brandName || v.name, logo: v.k, mark: v.mark, say: v.brandSay || v.say, venues: []}; order.push(key); }
    by[key].venues.push(v);
  }
  return order.map(k => by[k]);
}
/* One environment of a brand. The accounts you hold on it -- each a child row -- followed by
   a quiet "Connect another", so a second account on the same venue (three Fortell evaluations,
   say) is always one click away; or, when you hold none, the single line that offers Connect.
   A connected environment no longer loses its Connect: that is the bug this fixes. */
export function brokerRowHTML(v, cs, tr){
  const mine = cs.filter(c => venueOf(c) === v);
  const word = isEvaluation(null, v) ? "evaluation" : "account";
  const another = `<div class="badd"><button class="dbtn ghost" data-tr="connect-venue" data-v="${v.k}">+ Connect another ${esc(word)}</button></div>`;
  if (mine.length) return mine.map(c => connRowHTML(c, tr)).join("") + another;
  // a real-money venue's Connect looks different from a paper one and says so, so "live · Real money ·
  // Connect" never reads the same as "demo · Paper · Connect"; the click then asks before the form opens
  const realMoney = !v.testnet && !isEvaluation(null, v);
  const tag = isEvaluation(null, v) ? EVAL_TAG
    : v.testnet ? `<span class="dtag good">Paper</span>`
    : `<span class="dtag bad" title="Orders here spend your actual funds.">Real money</span>`;
  return `<div class="brow child${realMoney ? " real" : ""}">
    <span class="nm"><b>${esc(v.env || v.name)}</b></span>
    ${tag}
    <span class="acts"><button class="dbtn${realMoney ? " danger" : ""}" data-tr="connect-venue" data-v="${v.k}" ${realMoney ? 'title="Spends real money - asks before the form opens"' : ""}>Connect</button></span></div>`;
}
/* A brand and everything under it: the logo and one calm line up top (for Pacifica that line
   is the withdraw/2FA warning, kept in view right above its Connect), its environments and
   your accounts nested below along a faint guide line. */
export function brandGroupHTML(brand, cs, tr){
  const n = cs.filter(c => brand.venues.includes(venueOf(c))).length, id = `bg-${brand.key}`;
  return `<div class="bgroup" role="group" aria-labelledby="${id}" id="ven-${esc(brand.key)}">
    <div class="bghead">
      ${markHTML(brand.logo, brand.mark)}
      <span class="nm"><span class="brand-name-row"><b id="${id}">${esc(brand.name)}</b><button class="vinfo" data-tr="veninfo" data-v="${esc(brand.key)}" aria-label="About ${esc(brand.name)}">i</button></span></span>
      ${n ? `<span class="dnote">${n} connected</span>` : ""}
    </div>
    <div class="bgkids">${brand.venues.map(v => brokerRowHTML(v, cs, tr)).join("")}</div>
  </div>`;
}
/* A read-only overview of every supported venue: whether it is connected, the redacted account
   hint, the trading mode, loss floor, leverage and a preview of the hard limits. It only reads
   what /api already returns and never a key, a secret or a full address; where a value is not
   available it shows "not wired yet". No control here changes anything. */
/* One rich card for a connected account: its overview (trading mode, loss floor, leverage, max
   risk, max positions, account size, live status) and the existing actions (Review limits /
   Finish setup, Test, Remove), wired to the same handlers. The label suffix (#id) is shown when
   present; no "not wired yet" placeholders where real data exists. */
export function connCard(c, tr){
  const L = tr.limits || {}, floor = L.max_total_loss_usd;
  const v = venueOf(c), lev = Number(c.leverage);
  const size = isNum(c.capital_usd) ? c.capital_usd : Number(c.baseline_equity);
  const ms = [...new Set((active() || []).filter(a => (a.trade || {}).connection === c.name
    && (a.trade || {}).mode && a.trade.mode !== "off").map(a => a.trade.mode))];
  const mode = ms.length ? ms.map(m => m === "auto" ? "Auto" : m === "ask" ? "Ask" : "Off").join(" · ") : "Off";
  // an evaluation is paper bought with real money: its own kind, checked BEFORE isLive (an eval
  // is saved testnet-off, so isLive would otherwise mislabel it as real money)
  const isEval = isEvaluation(c, v);
  const scls = isEval ? "eval" : isLive(c) ? "real" : "paper";
  const stakes = isEval ? "Evaluation" : isLive(c) ? "LIVE · real money" : "Paper";
  const hint = c.account_id ? ` <span class="vc-hint">#${esc(String(c.account_id))}</span>` : "";
  const busy = T.connBusy[c.name], m = T.connMsg[c.name];
  const kv = (k, val) => `<div class="vc-kv"><span class="vc-k">${k}</span><span class="vc-v">${val}</span></div>`;
  return `<div class="vcon on ${scls}">
    <div class="vc-top">${markHTML(v && v.k, (v && v.mark) || c.name.slice(0, 2).toUpperCase())}
      <span class="vc-nm"><b>${esc(c.name)}</b>${hint}</span>
      <span class="dtag ${isEval ? "eval" : isLive(c) ? "bad" : "good"}">${stakes}</span></div>
    <div class="vc-kvs">
      ${kv("Trading mode", esc(mode))}
      ${kv("Loss floor", isNum(floor) ? esc(fmtUsd(floor)) : "no floor set")}
      ${kv("Leverage", isNum(lev) && lev > 1 ? `${lev}×` : "1× (no borrowing)")}
      ${kv("Max risk / trade", isNum(L.max_risk_per_trade_usd) ? esc(fmtUsd(L.max_risk_per_trade_usd)) : "not set")}
      ${kv("Max open positions", isNum(L.max_open_positions) ? String(L.max_open_positions) : "not set")}
      ${kv("Account size", isNum(size) && size > 0 ? esc(fmtUsd(size)) : "not recorded")}
    </div>
    <div class="vc-acts">
      <button class="dbtn" data-tr="conn-setup" data-name="${esc(c.name)}">${tradesHere(c.name) ? "Review limits" : "Finish setup"}</button>
      <button class="dbtn" data-tr="conn-test" data-name="${esc(c.name)}" ${busy ? "disabled" : ""}>${busy === "test" ? "Testing…" : "Test"}</button>
      <button class="dbtn danger" data-tr="conn-remove" data-name="${esc(c.name)}" ${busy ? "disabled" : ""}>${busy === "remove" ? "Removing…" : "Remove"}</button>
    </div>
    ${c.experimental || (v && v.experimental) ? EXP_TAG : ""}
    ${m ? `<span class="msg ${m.ok ? "up" : "down"}" role="status">${esc(m.text)}</span>` : ""}</div>`;
}
/* A compact card for a venue with no connection: logo, name, what it needs, and Connect (which
   opens the existing connect flow for that venue). */
export function offCard(b){
  const v0 = b.venues[0];
  const needs = v0 && v0.wallet ? "a wallet" : v0 && v0.kind === "phoenix" ? "a Solana wallet"
    : v0 && v0.kind === "fortell" ? "a Fortell key" : "an API key";
  return `<div class="vcon off" id="ven-${esc(b.key)}">
    <div class="vc-top">${markHTML(b.logo, b.mark)}<span class="vc-nm"><b>${esc(b.name)}</b><small>needs ${esc(needs)}</small></span>${b.venues.every(x => x.experimental) ? EXP_TAG : ""}</div>
    <div class="vc-acts"><button class="dbtn" data-tr="connect-venue" data-v="${esc(v0.k)}">Connect</button></div></div>`;
}
/* The "i" info modal body for a brand: only facts the venue data already holds, nothing invented.
   What it is (the brand line), and per environment the money type, what key it needs and whether that
   key can move money out, plus the venue's own description (which carries markets, stops and safety in
   its own words). A fact the data does not hold is left out, never guessed. */
export function venueInfoBody(brand){
  const vs = brand.venues, v0 = vs[0], k = v0.kind, wallet = !!v0.wallet;
  const money = v => v.stakes === "evaluation" ? "Evaluation" : v.testnet ? "Paper" : "Real money";
  const hasEval = vs.some(v => v.stakes === "evaluation");
  const hasReal = vs.some(v => !v.testnet && v.stakes !== "evaluation");
  const headMoney = hasEval ? "Evaluation" : hasReal ? "Real money" : "Paper";
  const headCls = hasEval ? "warn" : hasReal ? "bad" : "good";
  const isExp = vs.every(v => v.experimental);
  const summary = String(brand.say || v0.say || "").split(". ")[0].replace(/\.$/, "") + ".";
  const envs = vs.map(v => { const m = money(v), e = v.env || v.name;
    return (e && e.toLowerCase() !== m.toLowerCase()) ? `${esc(e)} (${m})` : m; }).join(" · ");
  const needs = k === "fortell" ? "A Fortell API key" : k === "phoenix" ? "A Solana trading wallet key"
    : k === "pacifica" ? "An API agent key" : k === "imperial" ? "A signer-delegate key"
    : k === "bullet" ? "A delegate key, plus a mainnet access code" : k === "jupiter_perps" ? "A dedicated Solana wallet"
    : wallet ? "An API wallet key" : "An API key";
  const withdraw = k === "pacifica" ? "Yes, so turn on withdrawal 2FA"
    : k === "jupiter_perps" ? "The wallet can; fund it with only what you will trade"
    : (k === "phoenix" || k === "imperial" || k === "bullet" || wallet) ? "No, the key cannot withdraw" : "";
  const stops = k === "jupiter_perps" ? "Keeper-run, best-effort" : "On the venue";
  const data = k === "fortell" ? "Phoenix (live fills)" : "";
  const costs = VENUE_COSTS[brand.key];
  const kv = (label, val) => val ? `<div class="vi-kv"><span class="vi-k">${esc(label)}</span><span class="vi-v">${val}</span></div>` : "";
  const sec = (title, rows) => rows.filter(Boolean).length ? `<section class="vi-sec"><h3>${title}</h3><div class="vi-kvs">${rows.join("")}</div></section>` : "";
  const steps = [venueKeyHelp(v0),
    "Choose your loss floor: the account stops after losing that much.",
    `Paste the key on the Connect form, never into the chat. It is stored on this computer; your agent only ever sees “connected”.`];
  const safety = k === "pacifica" ? "A Pacifica agent key can withdraw. Turn on withdrawal 2FA and keep only trading funds in the account."
    : k === "jupiter_perps" ? "The trading key can move funds. Use a dedicated wallet holding only what you will trade."
    : "Use a trade-only key with withdrawals disabled. On a live venue, orders spend your actual funds.";
  return `<div class="vi">
    <div class="vi-hd">${markHTML(brand.logo, brand.mark)}<div class="vi-hdt"><b>${esc(brand.name)}</b><span class="dtag ${headCls}">${esc(headMoney)}</span>${isExp ? EXP_TAG : ""}</div></div>
    <p class="vi-lead">${esc(summary)}</p>
    ${sec("Account", [kv("Environments", esc(envs))])}
    ${sec("Access", [kv("Needs", esc(needs)), kv("Key can withdraw", esc(withdraw))])}
    ${sec("Trading", [kv("Stops", esc(stops))])}
    ${costs ? sec("Costs", [kv("Fee", costs[0] + " bps / side"), kv("Slippage", costs[1] + " bps / side")]) : ""}
    ${sec("Data", [kv("Price source", esc(data))])}
    <section class="vi-sec"><h3>How to connect</h3><ol class="vi-steps">${steps.map(s => `<li>${s}</li>`).join("")}</ol></section>
    <p class="vi-safety">${esc(safety)}</p>
  </div>`;
}
/* The brand-group structure: one group per brand, its environments and your accounts nested under
   it, several accounts per venue. Each connected account row carries its overview (trading mode,
   loss floor, leverage, max risk, max open positions, size) and the Review/Test/Remove actions.
   No separate read-only overview section and no merged card grid. */
/* The hard limits are one global set that applies to every connected account, so they are shown
   once for the whole page instead of being repeated on each account row (where they read as
   per-account limits that do not exist). The floor is the one limit nobody should leave unset, so
   its absence is called out. Changing a limit still happens where it always did (the connect /
   Review-limits form and Trading > Limits); this block only states them. */
export function pageLimitsHTML(tr){
  const L = tr.limits || {};
  const kv = (k, val, cls) => `<div class="pl-kv"><span class="pl-k">${k}</span><span class="pl-v ${cls || ""}">${val}</span></div>`;
  const floor = L.max_total_loss_usd;
  const rows = kv("Loss floor", isNum(floor) ? esc(fmtUsd(floor)) : "no loss floor set", isNum(floor) ? "" : "down")
    + kv("Max risk / trade", isNum(L.max_risk_per_trade_usd) ? esc(fmtUsd(L.max_risk_per_trade_usd)) : "not set")
    + kv("Max open positions", isNum(L.max_open_positions) ? String(L.max_open_positions) : "not set")
    + (isNum(L.max_daily_loss_usd) ? kv("Daily loss", esc(fmtUsd(L.max_daily_loss_usd))) : "");
  return `<div class="pl-kvs">${rows}</div>`;
}
/* The two OPTIONAL entry pauses (see dashboard/pauses.py). They are the one set of limits a
   user could not edit on this page before. Both ship off; switching them on and picking the
   numbers is the user's choice. They refuse only NEW entries; open trades are never touched.
   Loosening or switching one off asks first (askConfirm); tightening saves straight away.
   Saved through /api/connections/limits, the same path the CLI's limits --set uses. */
export function seedPauses(L){
  L = L || {};
  const sig = [L.pause_after_stops, L.pause_stops_window_hours, L.pause_stops_hours, L.pause_after_loss_candles].join("|");
  if (T.pauses && T.pauses._sig === sig) return T.pauses;   // keep the user's unsaved edits between polls
  T.pauses = {_sig: sig, err: {}, busy: {},
    stops: {on: L.pause_after_stops != null, n: L.pause_after_stops != null ? L.pause_after_stops : 3,
            win: isNum(L.pause_stops_window_hours) ? L.pause_stops_window_hours : 24,
            pause: isNum(L.pause_stops_hours) ? L.pause_stops_hours : 24},
    loss: {on: L.pause_after_loss_candles != null, n: L.pause_after_loss_candles != null ? L.pause_after_loss_candles : 1}};
  return T.pauses;
}
function stopsLoosens(L, s){
  if (!s.on) return L.pause_after_stops != null;    // switching off
  if (L.pause_after_stops == null) return false;    // off -> on is never a loosening, whatever the hours
  if (Number(s.n) > L.pause_after_stops) return true;   // more stops before the pause
  if (isNum(L.pause_stops_window_hours) && Number(s.win) < L.pause_stops_window_hours) return true;   // shorter window
  if (isNum(L.pause_stops_hours) && Number(s.pause) < L.pause_stops_hours) return true;                // shorter pause
  return false;
}
function lossLoosens(L, s){
  if (!s.on) return L.pause_after_loss_candles != null;
  if (L.pause_after_loss_candles == null) return false;   // off -> on is never a loosening
  return Number(s.n) < L.pause_after_loss_candles;        // fewer candles
}
// whether a row's edited values differ from what is saved, so Save can disable when nothing changed
// and a "Not saved yet" note can appear when they do
export function pauseDirty(L, P, row){
  if (row === "stops"){
    const s = P.stops;
    if (s.on !== (L.pause_after_stops != null)) return true;
    if (!s.on) return false;
    return Number(s.n) !== Number(L.pause_after_stops) || Number(s.win) !== Number(L.pause_stops_window_hours)
        || Number(s.pause) !== Number(L.pause_stops_hours);
  }
  const s = P.loss;
  if (s.on !== (L.pause_after_loss_candles != null)) return true;
  if (!s.on) return false;
  return Number(s.n) !== Number(L.pause_after_loss_candles);
}
// update the Save button and the "Not saved yet" note for one row without a re-render, so typing
// in a field never loses focus (the 60s poll re-render is handled by seedPauses keeping the edits)
export function refreshPauseRow(row){
  const P = T.pauses; if (!P) return;
  const dirty = pauseDirty(trading().limits || {}, P, row);
  const btn = document.querySelector(`#tr-conn [data-tr="pause-save"][data-row="${row}"]`);
  const tag = document.querySelector(`#tr-conn [data-unsaved="${row}"]`);
  if (btn && !P.busy[row]) btn.disabled = !dirty;
  if (tag) tag.hidden = !dirty;
  const old = btn && btn.closest(".prow").querySelector(".pf-err");
  if (old && !P.err[row]) old.remove();   // the value it was about has just been edited
}
export function pausesHTML(tr){
  const L = tr.limits || {}, P = seedPauses(L), pz = tr.pauses || {};
  const NUMF = (pf, val, lab) => `<input class="pf-num" type="number" min="1" step="1" inputmode="numeric" data-pf="${pf}" value="${esc(String(val))}" aria-label="${esc(lab)}">`;
  const sw = (row, on) => `<button type="button" class="pswitch" role="switch" aria-label="${row === "stops" ? "Pause after stops" : "Pause after a loss"}" aria-checked="${on}" data-tr="pause-toggle" data-row="${row}"><span class="psw-dot"></span></button>`;
  const err = row => P.err[row] ? `<p class="pf-err" role="alert">${esc(P.err[row])}</p>` : "";
  const save = (row, dirty) => `<span class="pf-saverow"><span class="pf-unsaved" data-unsaved="${row}" ${dirty && !P.busy[row] ? "" : "hidden"}>Not saved yet</span>`
    + `<button class="dbtn primary pf-save" data-tr="pause-save" data-row="${row}" ${(!dirty || P.busy[row]) ? "disabled" : ""}>${P.busy[row] ? "Saving…" : "Save"}</button></span>`;
  // running right now: one calm line per pause, built from the structured fields in the page's own
  // local time (the server also sends a UTC reason for the CLI and journal). Everything made by a
  // venue or strategy is escaped.
  const until = u => isNum(u) ? esc(fmtDT(u * 1000)) : "";
  const line = (main, sub) => `<div class="prun-row"><span class="prun-main">${main}</span>${sub ? `<span class="prun-sub">${sub}</span>` : ""}</div>`;
  const run = [];
  for (const [name, p] of Object.entries(pz.stops || {})){
    if (p && p.error) run.push(line(`${esc(name)}: ${esc(p.error)}`, ""));
    else if (p && isNum(p.until)) run.push(line(`${esc(name)}: new trades paused until ${until(p.until)}`,
                                                `${esc(String(p.count))} stops within ${esc(String(p.window_hours))} hours`));
  }
  for (const p of (pz.losses || [])) if (p && isNum(p.until))
    run.push(line(`${esc(p.strategy || "")}, ${esc(p.symbol || "")} ${esc(p.side || "")}: paused until ${until(p.until)}`, "after a loss"));
  const running = run.length ? `<div class="prun" role="status">${run.join("")}</div>` : "";
  const stopsTip = "Pauses new entries on a connection after a run of stop-outs. Open trades are never touched; exits, stops and targets still work.";
  const lossTip = "Pauses new entries for one strategy, market and side for a few candles after a losing close. Open trades are never touched.";
  const rowHTML = (row, on, tip, inner, title) => `<div class="prow${on ? "" : " off"}">
    <div class="prow-head">${sw(row, on)}<span class="prow-t">${title}${itip(tip)}</span>${save(row, pauseDirty(L, P, row))}</div>
    <div class="prow-body" ${on ? "" : "aria-hidden=\"true\""}>${inner}</div>${err(row)}</div>`;
  const stopsInner = `<div class="pf-line">Pause after ${NUMF("stops.n", P.stops.n, "stops before the pause")} stop${P.stops.n == 1 ? "" : "s"} within ${NUMF("stops.win", P.stops.win, "window in hours")} hours, for ${NUMF("stops.pause", P.stops.pause, "pause length in hours")} hours.</div>`;
  const lossInner = `<div class="pf-line">Pause that side for ${NUMF("loss.n", P.loss.n, "candles paused after a loss")} candle${P.loss.n == 1 ? "" : "s"} after a losing close.</div>`;
  return `<div class="sec" style="padding-top:18px"><h3>Pauses${itip("Two optional brakes on NEW entries. Off until you switch them on. Open trades are never affected.")}</h3><span class="aux">off by default</span></div>
    ${running}
    <div class="prows">
      ${rowHTML("stops", P.stops.on, stopsTip, (P.stops.on ? stopsInner : `<span class="pf-off">Off. New entries are never paused by stop-outs.</span>`), "After stops")}
      ${rowHTML("loss", P.loss.on, lossTip, (P.loss.on ? lossInner : `<span class="pf-off">Off. New entries are never paused after a loss.</span>`), "After a loss")}
    </div>`;
}
export async function savePauseRow(row){
  const P = seedPauses((trading().limits || {})), L = trading().limits || {};
  let limits;
  if (row === "stops"){
    const s = P.stops;
    if (!s.on) limits = {pause_after_stops: null};
    else {
      const n = Number(s.n), win = Number(s.win), pau = Number(s.pause);
      if (!(Number.isInteger(n) && n >= 1)){ P.err.stops = "Stops must be a whole number, 1 or more."; return paint(); }
      if (!(win > 0)){ P.err.stops = "The window must be more than 0 hours."; return paint(); }
      if (!(pau > 0)){ P.err.stops = "The pause must be more than 0 hours."; return paint(); }
      limits = {pause_after_stops: n, pause_stops_window_hours: win, pause_stops_hours: pau};
    }
  } else {
    const s = P.loss;
    if (!s.on) limits = {pause_after_loss_candles: null};
    else {
      const n = Number(s.n);
      if (!(Number.isInteger(n) && n >= 1)){ P.err.loss = "Candles must be a whole number, 1 or more."; return paint(); }
      limits = {pause_after_loss_candles: n};
    }
  }
  P.err[row] = null;
  const go = async () => {
    P.busy[row] = true; paint();
    try {
      const j = await post("/api/connections/limits", {limits});
      if (S.data && S.data.trading){ S.data.trading.limits = j.limits; S.data.trading.limits_chosen_by_you = j.chosen_by_you; }
      T.pauses = null;   // reseed from the saved values
      await loadState();   // what is paused right now follows the new settings
    } catch (e){ P.err[row] = friendlyError(e.message || String(e)); }
    finally { P.busy[row] = false; paint(); }
  };
  const loosens = row === "stops" ? stopsLoosens(L, P.stops) : lossLoosens(L, P.loss);
  const off = !(row === "stops" ? P.stops.on : P.loss.on);
  if (loosens){
    askConfirm({title: off ? "Switch this pause off?" : "Loosen this pause?", danger: true,
      ok: off ? "Switch it off" : "Loosen it", cancel: "Keep it",
      body: `<p>This lets more new entries through than before. Open trades are never affected either way.</p>`,
      onOk: go});
  } else go();
}
export function connectionsHTML(cs, tr){
  const card = (title, body, aside) => `<div class="dcard"><div class="dhead"><h2>${title}</h2>${aside || ""}</div>${body}</div>`;
  const known = new Set(VENUES);
  const rest = cs.filter(c => !known.has(venueOf(c)));   // a local adapter, or a venue we no longer offer
  // experimental venues go in one section with a single Experimental heading, instead of repeating
  // the badge on every brand and every account row
  const isExp = b => b.venues.every(v => v.experimental);
  const brands = brandsOf();
  // connected accounts come first, each brand that holds one shown as a card. Every other venue folds
  // into one collapsed "Add a connection" picker, so the 13-venue catalogue no longer fills the page.
  const isConn = b => cs.some(c => b.venues.includes(venueOf(c)));
  const nonExp = brands.filter(b => !isExp(b));
  const connectedGroups = nonExp.filter(isConn).map(b => brandGroupHTML(b, cs, tr)).join("")
    + (rest.length ? `<div class="bgroup" role="group" aria-label="Other connections"><div class="bghead"><span class="cmark" aria-hidden="true"><span class="cmark-txt">··</span></span><span class="nm"><b>Other connections</b><small>Local adapters and venues no longer offered.</small></span></div><div class="bgkids">${rest.map(c => connRowHTML(c, tr)).join("")}</div></div>` : "");
  const addGroups = nonExp.filter(b => !isConn(b)).map(b => brandGroupHTML(b, cs, tr)).join("");
  const expGroups = brands.filter(isExp).map(b => brandGroupHTML(b, cs, tr)).join("");
  const n = cs.length;
  // the picker is open by default when nothing is connected yet (the one next step), collapsed once an
  // account exists so the connected cards and limits lead
  const addPicker = `<div class="dcard"><details class="addconn"${n ? "" : " open"}>
      <summary class="dhead"><h2>Add a connection</h2><span class="dnote">${n ? "connect another venue" : "connect your first venue"}</span></summary>
      <div class="addconn-body">${addGroups}
        ${expGroups ? `<details class="addexp"><summary><b>Experimental venues</b> <span class="dnote">built and tested offline, not yet verified with a live order - use only money you can lose</span></summary>${expGroups}</details>` : ""}</div>
    </details></div>`;
  return `<div class="cwrap">
    <div class="guard" role="note"><div><b>Your keys stay on this computer.</b> Type them only on this page, never into the chat. They are stored in ${esc(tr.keys_stored_in || "a private store")}, and your agent only ever sees "connected" or "not connected".</div></div>
    ${T.formMsg && T.formMsg.ok ? `<div class="guard" role="status" style="border-color:var(--up)"><div><b>${esc(T.formMsg.text)}</b> Next: set a strategy's trading mode under Trading.</div></div>` : ""}
    ${n ? card("Connected accounts", connectedGroups, `<span class="dnote">${n} connected</span>`) : `<div class="guard" role="note"><div><b>Nothing connected yet, so nothing can trade.</b> Add a venue below to trade on real or demo money, or keep testing on paper.</div></div>`}
    ${n ? card("Your limits", pageLimitsHTML(tr) + pausesHTML(tr), `<span class="dnote">apply to every account</span>`) : ""}
    ${addPicker}
    ${card("What your agent can and cannot do", `<div class="dbody">${canDoHTML()}</div>`)}
  </div>`;
}
export function paintConnections(){
  const tr = trading(), cs = conns(), cc = ccxtState();
  if (cc.installed && !(T.ex && (T.ex.exchanges || []).length) && !T.exAfter){ T.exAfter = true; loadExchanges(true); }
  else if (!T.ex) loadExchanges();
  // keep a pause number field usable across the 60s state polls: note which one has focus (and
  // the caret), then restore it after the re-render so typing is not interrupted
  const a0 = document.activeElement, pf = a0 && a0.dataset ? a0.dataset.pf : null;
  let caret = null; try { caret = pf ? a0.selectionStart : null; } catch (e){ /* not applicable */ }
  setHTML($("#tr-conn"), connectionsHTML(cs, tr));
  if (pf){ const n2 = document.querySelector(`#tr-conn [data-pf="${CSS.escape(pf)}"]`); if (n2){ n2.focus(); try { if (caret != null) n2.setSelectionRange(caret, caret); } catch (e){ /* ignore */ } } }
  paintConnectModal();
}
export function paintConnectModal(){
  const el = $("#cxmodal"); if (!el) return;
  const open = !!T.formOpen;
  document.body.classList.toggle("cx-open", open);
  const fresh = setHTML(el, open ? connectModalHTML() : "");
  if (!open) return;
  const a = document.activeElement, ff = a && el.contains(a) ? a.dataset.ff : null;
  let caret = null; try { caret = ff && a.type !== "number" ? a.selectionStart : null; } catch (e){ /* not a text field */ }
  el.querySelectorAll("[data-ff]").forEach(i => { const v = String(T.form[i.dataset.ff] ?? ""); if (i.value !== v && i !== document.activeElement) i.value = v; });
  if (fresh && ff){ const n = el.querySelector(`[data-ff="${ff}"]`); if (n){ n.focus(); try { if (caret != null) n.setSelectionRange(caret, caret); } catch (e){ /* ignore */ } } }
  else if (fresh){ const first = el.querySelector(".vopt, [data-ff]"); if (first) first.focus(); }
}
export function paintTrading(){
  const cs = conns(), sub = TSUBS.some(t => t[0] === T.sub) ? T.sub : "overview";
  const count = {overview: pendingApprovals().length ? `<i class="dot" title="An order is waiting for your approval"></i>` : ""};
  setHTML($("#tr-head"), `<h2>Trading</h2><nav class="tabs subtabs" aria-label="Trading sections">${TSUBS.map(([k, l]) =>
    `<a href="#trading${k === "overview" ? "" : "/" + k}" aria-current="${k === sub ? "page" : "false"}">${l}${k === "overview" ? count.overview : ""}</a>`).join("")}</nav>`);
  setHTML($("#tr-main"), sub === "overview" ? overviewHTML() : sub === "activity" ? activityHTML() : sub === "limits" ? limitsHTML() : "");
  if (!cs.length && !T.ex) loadExchanges();   // the Overview links to Connections and names the venues
}
export function autoName(){
  const f = T.form, xa = exList().find(e => e.id === f.exchange);
  if (!f.nameAuto) return;
  const suffix = f.testnet && !(xa && xa.fixed_testnet) ? "-testnet" : "";   // a venue with one account kind needs no suffix
  const v = VENUES.find(x => x.kind === f.kind && x.exchange === f.exchange && x.testnet === !!f.testnet && (x.dex || "") === (f.dex || ""));
  const base = f.kind === "local" ? f.adapter : v ? v.k : f.exchange ? `${f.exchange}${suffix}` : "";
  // A brand can hold several accounts (e.g. three Fortell evaluations), but the store keys on
  // the name, so a repeat of the default would overwrite the first. When "Connect another" is
  // used, suggest the next free name instead of silently colliding.
  const taken = new Set(conns().map(c => c.name));
  let name = base;
  for (let i = 2; base && taken.has(name); i++) name = `${base}-${i}`;
  f.name = name;
}
export async function submitConnection(){
  const f = T.form, x = exList().find(e => e.id === f.exchange), name = f.name.trim(), lev = Number(f.leverage);
  const vw = VENUES.find(v => v.kind === f.kind && v.exchange === f.exchange && v.testnet === !!f.testnet && (v.dex || "") === (f.dex || "")), wallet = !!(vw && vw.wallet);
  const picked = !!vw || f.kind === "local";
  const bad = !picked ? "Choose a broker first." : !name ? "Give the connection a name." : !(lev >= 1) ? "Leverage must be 1 or more."
    : !(Number(f.floor) > 0) ? "Set the most you are willing to lose on this account."
    : wallet && !/^0x[0-9a-fA-F]{40}$/.test(f.wallet_address.trim()) ? "Enter your wallet address: 0x followed by 40 characters."
    : wallet && !f.private_key.trim() ? "Enter the private key of an API wallet."
    : f.kind === "ccxt" && !wallet && !f.api_key.trim() ? "Enter your API key."
    : f.kind === "ccxt" && !wallet && !(x && x.no_secret) && !f.secret.trim() ? "Enter both the API key and the API secret."
    : f.kind === "ccxt" && x && x.needs_password && !f.password ? `${x.name} also needs the passphrase you set for this key.`
    : f.kind === "phoenix" && !(f.api_key.trim() && f.secret.trim()) ? "Enter your wallet address and the trading key."
    : f.kind === "pacifica" && !(f.api_key.trim() && f.secret.trim()) ? "Enter your wallet address and the API Agent Key."
    : f.kind === "imperial" && !(f.api_key.trim() && f.secret.trim()) ? "Enter your wallet address and the delegate trading key."
    : f.kind === "bullet" && !(f.api_key.trim() && f.secret.trim()) ? "Enter your wallet address and the delegate trading key."
    : f.kind === "jupiter_perps" && !(f.api_key.trim() && f.secret.trim()) ? "Enter the dedicated wallet address and its trading key."
    : f.kind === "jupiter_perps" && !f.confirm ? "Confirm that this wallet holds only money you are willing to trade here." : "";
  if (bad){ T.formMsg = {ok: false, text: bad}; paint(); return; }
  const body = {name, max_total_loss_usd: Number(f.floor),
    kind: (x && x.kind) || f.kind, testnet: f.kind === "ccxt" ? !!f.testnet : false, leverage: lev, margin_mode: f.margin_mode, api_key: f.api_key.trim(), secret: f.secret.trim()};
  if (f.kind === "local") body.adapter = f.adapter; else body.exchange = f.exchange;   // a native venue is found again by it
  if (f.dex) body.dex = f.dex;
  if (wallet) Object.assign(body, {api_key: "", secret: "", wallet_address: f.wallet_address.trim(), private_key: f.private_key.trim()});
  if (x && x.needs_password) body.password = f.password;
  else if ((f.kind === "phoenix" || f.kind === "jupiter_perps") && f.password.trim()) body.password = f.password.trim();   // an RPC of your own
  T.formBusy = true; T.formMsg = null; paint();
  try {
    const j = await post("/api/connections/add", body);
    T.formMsg = {ok: true, text: `Connected to ${j.exchange || name}${j.testnet ? " testnet" : ""}.${isNum(j.balance) ? ` Balance: ${j.balance.toLocaleString("en-US", {maximumFractionDigits: 2})} ${j.currency || ""}.` : ""}`};
    Object.assign(f, {name: "", nameAuto: true, exchange: "", q: "", testnet: true, leverage: "1", margin_mode: "isolated", adapter: "", dex: "", api_key: "", secret: "", password: "", wallet_address: "", private_key: "", floor: "", confirm: false});
    T.formOpen = false;
    openSetup(name);   // straight into choosing the account's limits, what to trade, and how
  } catch (e){ T.formMsg = {ok: false, text: `Not connected. ${e.message}`}; }
  T.formBusy = false; await loadState(); paint();
}
export async function connAction(name, what){
  T.connBusy[name] = what; delete T.connMsg[name]; paint();
  try {
    const j = await post(`/api/connections/${what}`, {name});
    if (what === "test") T.connMsg[name] = {ok: true, text: `Working.${isNum(j.balance) ? ` Balance ${j.balance.toLocaleString("en-US", {maximumFractionDigits: 2})} ${j.currency || ""}` : ""}`};
  } catch (e){ T.connMsg[name] = {ok: false, text: e.message}; }
  delete T.connBusy[name]; await loadState(); paint();
}
export async function installCcxt(){
  T.installReq = true; T.installErr = ""; paint();
  try { await post("/api/ccxt/install", {}); } catch (e){ T.installReq = false; T.installErr = e.message; }
  paint();
}

/* ── Finish setup ───────────────────────────────────────────────────
   The step after a connection succeeds: pick the account and its limits, pick what to
   trade, and choose Ask or Auto. One overlay, the same shape as the connect one, reachable
   again later from the connection's card. Limits go in through /api/connections/limits
   (the limits --set path); the strategy and mode go in through the paths the rest of the
   page already uses, so nothing here can drift from what Trading shows. */
const INT_LIMITS = new Set(["max_open_positions", "max_orders_per_hour"]);
/* What is really at stake, kept distinct from testnet-or-not: an evaluation is paper money
   bought with real money, so it is neither "real" nor "practice". */
const STAKES = {
  real: {tag: `<span class="dtag bad">Real money</span>`, warn: true,
    line: "Real money. Orders on this connection spend your actual funds."},
  evaluation: {tag: `<span class="dtag warn">Evaluation</span>`, warn: true,
    line: "Evaluation, a paper balance, but real stakes: losing the loss room ends the run you paid for."},
  practice: {tag: `<span class="dtag good">Practice</span>`, warn: false,
    line: "Practice money, a safe place to see it work, with nothing at risk."},
};
const stakesOf = d => STAKES[(d && d.stakes) || (d && d.real_money ? "real" : "practice")] || STAKES.practice;
const LIMIT_NAMES = {
  max_total_loss_usd: "Total loss limit", max_risk_per_trade_usd: "Risk per trade",
  max_daily_loss_usd: "Daily loss", max_open_positions: "Positions open at once",
  max_notional_usd: "Biggest position", max_orders_per_hour: "Orders per hour",
};
export function openSetup(name){
  T.setup = {name, loading: true, err: null, data: null, acct: 0, edits: {}, limitErr: null,
    busy: false, limitsDone: false, pick: null, pickBusy: null, pickErr: null, mode: null,
    modeBusy: false, modeErr: null};
  paintSetup();
  loadSetup(name);
}
export async function loadSetup(name){
  try {
    const j = await getJSON(`/api/connections/setup?name=${encodeURIComponent(name)}`);
    if (!T.setup || T.setup.name !== name) return;
    T.setup.data = j; T.setup.loading = false;
    // if a strategy is already set to trade here, show it as the current pick
    const on = (j.strategies.active || []).find(a => a.connection === name && a.mode && a.mode !== "off");
    if (on){ T.setup.pick = {strategy: on.strategy, symbol: on.symbol}; T.setup.mode = on.mode; T.setup.limitsDone = !j.limits_chosen_by_you ? false : true; }
  } catch (e){ if (T.setup && T.setup.name === name){ T.setup.loading = false; T.setup.err = e.message; } }
  paintSetup();
}
export function closeSetup(){ T.setup = null; paintSetup(); }
const curAcct = () => { const su = T.setup, d = su && su.data; return d && (d.accounts || [])[su.acct || 0]; };
export async function applySetupLimits(){
  const su = T.setup, acct = curAcct(), rec = acct && acct.recommended;
  if (!rec || !rec.limits) return;
  const limits = {};
  // every limit here is a ceiling (the floor is an amount too), so a larger number is looser. A
  // value the user edited ABOVE the recommended one loosens it, and loosening from the dashboard
  // must be confirmed with "was X, now Y" and what it allows (item C).
  const loosened = [];
  for (const [k, v] of Object.entries(rec.limits)){
    const raw = su.edits[k] != null ? su.edits[k] : v, n = Number(raw);
    if (!isFinite(n) || (INT_LIMITS.has(k) ? n < 1 : n <= 0)){ su.limitErr = `${LIMIT_NAMES[k] || k} must be a number greater than zero.`; return void paintSetup(); }
    limits[k] = INT_LIMITS.has(k) ? Math.round(n) : n;
    const was = Number(v);
    if (isFinite(was) && limits[k] > was) loosened.push([k, was, limits[k]]);
  }
  const commit = async () => {
    su.busy = true; su.limitErr = null; paintSetup();
    try {
      const j = await post("/api/connections/limits", {limits});
      su.data.limits = j.limits; su.data.limits_chosen_by_you = j.chosen_by_you; su.limitsDone = true;
      await loadState();
    } catch (e){ su.limitErr = e.message; }
    su.busy = false; paintSetup();
  };
  if (!loosened.length) return commit();
  const fmtOne = (k, v) => INT_LIMITS.has(k) ? String(v) : fmtUsd(v);
  askConfirm({title: "Loosen " + (loosened.length === 1 ? "this limit?" : "these limits?"), danger: true, ok: "Loosen " + (loosened.length === 1 ? "it" : "them"),
    body: `<p>You have raised ${loosened.length === 1 ? "a limit" : "some limits"} above the recommended level, which allows more risk:</p>
      <ul class="cf-list">${loosened.map(([k, was, now]) =>
        `<li><b>${esc(LIMIT_NAMES[k] || k)}</b>: was ${esc(fmtOne(k, was))}, now ${esc(fmtOne(k, now))}</li>`).join("")}</ul>
      <p class="dnote">Tightening a limit does not ask; only loosening one does.</p>`,
    onOk: commit});
}
export async function setupPick(strategy, symbol){
  const su = T.setup; su.pickBusy = `${strategy}|${symbol}`; su.pickErr = null; paintSetup();
  try { await post("/api/activate", {strategy, symbol}); su.pick = {strategy, symbol: String(symbol || "").toUpperCase()}; await loadState(); }
  catch (e){ su.pickErr = e.message; }
  su.pickBusy = null; paintSetup();
}
export function setupMode(mode){
  const su = T.setup; if (!su || !su.pick) return;
  const {strategy, symbol} = su.pick, name = su.name, c = connBy(name), d = su.data || {}, L = d.limits || {};
  const st = (d.stakes) || (d.real_money ? "real" : "practice");
  if (mode !== "auto") return void applySetupMode(strategy, symbol, name, mode);
  const where = `<b>${esc(exName(c) || name)}</b>`;
  const stakeLine = st === "real" ? `<p><b>This connection uses real money.</b> You can lose it.</p>`
    : st === "evaluation" ? `<p><b>This is an evaluation: a paper balance, but real stakes.</b> Losing its loss room ends the run you paid for.</p>`
    : `<p>This is practice money, so nothing real is at stake.</p>`;
  askConfirm({title: "Place orders automatically?", ok: "Turn on Auto", danger: st !== "practice",
    body: `<p>Orders will be placed on ${where} without asking, every time ${esc(strategy)} signals on ${esc(symbol)}.</p>
      ${stakeLine}
      ${isNum(L.max_total_loss_usd) ? `<p>It still stops at your limits: everything closes once this account is down ${fmtUsd(L.max_total_loss_usd)}.</p>` : ""}
      <p>You can switch back to Ask me or Off at any time, or press Stop all trading.</p>`,
    onOk: () => applySetupMode(strategy, symbol, name, "auto")});
}
async function applySetupMode(strategy, symbol, connection, mode){
  const su = T.setup; su.modeBusy = true; su.modeErr = null; paintSetup();
  try { await post("/api/trade-settings", {strategy, symbol, connection, mode}); su.mode = mode; await loadState(); }
  catch (e){ su.modeErr = e.message; }
  su.modeBusy = false; paintSetup();
}
function acctCardHTML(a, d){
  const size = isNum(a.capital_usd) ? a.capital_usd : a.equity_usd;
  const room = a.loss_room_usd, days = a.days_left, isEval = (d && d.stakes) === "evaluation";
  const head = isNum(room)
    ? `You're on the ${isNum(size) ? fmtUsd(size) : esc(a.label || "account")} ${isEval ? "evaluation" : "account"}, with <b>${fmtUsd(room)}</b> of loss room left${isNum(days) ? ` · ${Math.round(days)} day${Math.round(days) === 1 ? "" : "s"} left` : ""}.`.replace(/\s+/g, " ")
    : `This account holds about <b>${isNum(a.equity_usd) ? fmtUsd(a.equity_usd) : "n/a"}</b>.`;
  const stake = isNum(room) ? `<p class="cxsay${isEval ? " warn" : ""}" style="margin:0 0 11px">${isEval ? "Lose that loss room and the run you paid for ends, real stakes, even though the balance is paper." : "The venue closes this account once that loss room is gone."}</p>` : "";
  const goal = isNum(a.profit_target_usd)
    ? `<p class="help" style="margin:0 0 11px">Passes at <b>${fmtUsd(a.profit_target_usd)}</b> profit${isNum(a.to_target_usd) ? ` · ${fmtUsd(a.to_target_usd)} still to make` : ""}${a.drawdown_mode === "trailing" ? " · the loss line follows your best balance up" : ""}.${Array.isArray(a.pass_rules) && a.pass_rules.length ? ` Rules: ${a.pass_rules.map(esc).join(" · ")}.` : ""}</p>`
    : "";
  return `<p class="help" style="margin-bottom:${stake || goal ? "6px" : "11px"}">${head}</p>${stake}${goal}${leverageNoteHTML(d)}`;
}
/* Leverage lives on the connection, not in the hard limits, but it decides how much of the
   chosen per-trade risk a tight stop can actually use (size is capped at free margin ×
   leverage × 0.95). Worth a word on Fortell, where the default of 1× often leaves the risk
   unreached. Changed where it was set: the connection's "More" options. */
function leverageNoteHTML(d){
  if (!d || d.source !== "fortell") return "";
  const lev = Number(d.leverage) || 1;
  const caps = "Fortell allows up to 5× on crypto, 2× on stocks.";
  return `<p class="cxsay" style="margin:0 0 11px">Borrowing is <b>${lev}×</b> on this connection. At 1× a tight stop can hold back most of your per-trade risk, so if trades come out smaller than the risk you set, raise it a little when you connect. ${caps}</p>`;
}
function recTableHTML(su, acct){
  const rec = acct.recommended;
  if (!rec || rec.basis === "none" || !Object.keys(rec.limits).length)
    return `<p class="cxsay">This venue did not report enough to suggest limits. You can still set them by asking your agent.</p>`;
  const rows = Object.entries(rec.limits).map(([k, v]) => {
    const val = su.edits[k] != null ? su.edits[k] : v, cents = !INT_LIMITS.has(k) && (Number(v) % 1 !== 0);
    return `<tr><td style="font-weight:600;white-space:normal">${esc(LIMIT_NAMES[k] || k)}</td>
      <td class="num"><span class="money" style="gap:3px;justify-content:flex-start">${INT_LIMITS.has(k) ? "" : `<span class="cur" style="font-size:14px">$</span>`}<input data-sf="${esc(k)}" type="number" min="${INT_LIMITS.has(k) ? 1 : 0}" step="${INT_LIMITS.has(k) ? 1 : cents ? "0.01" : "any"}" value="${esc(String(val))}" style="width:72px;font-size:14px"></span></td>
      <td class="faint" style="font-size:11.5px;white-space:normal;line-height:1.35">${esc((rec.how || {})[k] || "")}</td></tr>`;
  }).join("");
  const done = su.limitsDone && !su.busy;
  return `<div class="tw"><table><thead><tr><th>Limit</th><th class="num">Recommended</th><th>How it's worked out</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${su.limitErr ? `<p class="cxsay warn">${esc(su.limitErr)}</p>` : ""}
    <div class="trow" style="margin-top:11px;display:flex;align-items:center;gap:10px">
      <button class="dbtn primary" data-tr="setup-limits" ${su.busy ? "disabled" : ""}>${su.busy ? "Saving…" : done ? "Save again" : "Use these"}</button>
      ${done ? `<span class="up" role="status">✓ Limits saved.</span>` : `<span class="faint" style="font-size:12px">Edit any number, then save. They apply to every strategy on every venue.</span>`}</div>`;
}
function tradeStepHTML(su){
  const d = su.data, passed = (d.strategies.passed || []), active = (d.strategies.active || []);
  const picked = su.pick;
  const row = (strat, sym, note, busyKey) => {
    const on = picked && picked.strategy === strat && picked.symbol === String(sym || "").toUpperCase();
    return `<div class="brow" style="grid-template-columns:minmax(0,1fr) auto">
      <span class="nm"><b>${esc(strat)}</b><small>${esc(sym || "")}${note ? ` · ${note}` : ""}</small></span>
      <span class="acts">${on ? `<span class="dtag good">Trading this</span>`
        : `<button class="dbtn" data-tr="setup-pick" data-strategy="${esc(strat)}" data-symbol="${esc(sym || "")}" ${su.pickBusy ? "disabled" : ""}>${su.pickBusy === `${strat}|${sym}` ? "Setting…" : "Trade this"}</button>`}</span></div>`;
  };
  let body;
  if (passed.length){
    body = `<p class="help">These passed your checks on ${esc(d.source || "this venue")}'s prices. Pick one to trade on this connection.</p>
      <div class="dcard" style="margin-top:6px">${passed.map(p => row(p.strategy, p.symbol, p.metrics && isNum(p.metrics.trades) ? `${p.metrics.trades} trades` : "", )).join("")}</div>`;
  } else if (active.length){
    body = `<p class="cxsay">No strategy has passed the checks on ${esc(d.source || "this venue")}'s prices yet. You can still trade one you already have running:</p>
      <div class="dcard" style="margin-top:6px">${active.map(a => row(a.strategy, a.symbol, a.mode && a.mode !== "off" ? `already ${a.mode}` : "", )).join("")}</div>`;
  } else {
    body = `<p class="cxsay">Nothing is ready to trade here yet. Back a strategy, backtest it on ${esc(d.source || "this venue")}'s prices, and run it on paper first, then it shows up here.</p>`;
  }
  return body + (su.pickErr ? `<p class="cxsay warn">${esc(su.pickErr)}</p>` : "");
}
function modeStepHTML(su){
  const picked = su.pick, L = (su.data || {}).limits || {}, cur = su.mode;
  if (!picked) return `<p class="cxsay">Pick what to trade first, then choose how orders go in.</p>`;
  const opt = (k, title, note) => `<button class="dbtn optcard ${cur === k ? "primary" : ""}" data-tr="setup-mode" data-v="${k}" ${su.modeBusy ? "disabled" : ""}><b>${title}</b><small class="${cur === k ? "" : "faint"}">${note}</small></button>`;
  return `<p class="help">Every time <b>${esc(picked.strategy)}</b> signals on ${esc(picked.symbol)}:</p>
    <div class="modeopts">
      ${opt("ask", "Ask me", "Nothing is placed until you approve it.")}
      ${opt("auto", "Auto", `Orders go in without asking${isNum(L.max_total_loss_usd) ? `, stopping at ${fmtUsd(L.max_total_loss_usd)} lost` : ""}.`)}
    </div>
    ${cur ? `<p class="cxsay up" role="status">✓ ${esc(picked.strategy)} is set to ${cur === "auto" ? "Auto" : "Ask me"} on this connection.</p>` : `<p class="cxsay">Default is Ask me. Auto asks you to confirm once.</p>`}
    ${su.modeErr ? `<p class="cxsay warn">${esc(su.modeErr)}</p>` : ""}`;
}
export function setupModalHTML(){
  const su = T.setup; if (!su) return "";
  const d = su.data;
  const title = `Finish setting up ${esc(su.name)}`;
  const st = stakesOf(d);
  const sub = st.warn ? `<p class="cxsay warn" style="margin:0">${st.line}</p>` : `<p class="dnote">${st.line}</p>`;
  let body;
  if (su.loading) body = `<section class="cxq"><p class="help">Reading your account…</p></section>`;
  else if (su.err) body = `<section class="cxq"><p class="cxsay warn">${esc(su.err)}</p></section>`;
  else {
    const accts = (d.accounts || []);
    let step1;
    if (!accts.length){
      const msg = d.account_error
        ? (d.source === "fortell"
          ? "We couldn't read an account on this connection. Start an evaluation at the venue first, then reopen this."
          : "This venue didn't report an account, so there are no numbers to suggest limits from. You can still set your limits by asking your agent.")
        : "No account is active on this connection yet. Start one at the venue first.";
      step1 = `<p class="cxsay">${esc(msg)}</p>`;
    } else {
      const acct = accts[su.acct || 0] || accts[0];
      const chooser = accts.length > 1
        ? `<p class="help">This connection has more than one account. Which one will you trade with?</p>
           <div class="dcard" style="margin-bottom:11px">${accts.map((a, i) => `<div class="brow" style="grid-template-columns:auto minmax(0,1fr)"><span class="seg"><button data-tr="setup-acct" data-i="${i}" aria-pressed="${(su.acct || 0) === i}">${(su.acct || 0) === i ? "Using" : "Use"}</button></span><span class="nm"><b>${esc(a.label || `account ${i + 1}`)}</b><small>${isNum(a.loss_room_usd) ? `${fmtUsd(a.loss_room_usd)} loss room left` : isNum(a.equity_usd) ? fmtUsd(a.equity_usd) : ""}${isNum(a.days_left) ? ` · ${Math.round(a.days_left)} days left` : ""}</small></span></div>`).join("")}</div>`
        : "";
      step1 = chooser + acctCardHTML(acct, d) + recTableHTML(su, acct);
    }
    body = `<section class="cxq"><h4>1 · Which account, and your limits</h4>${step1}</section>
      <section class="cxq"><h4>2 · What should it trade?</h4>${tradeStepHTML(su)}</section>
      <section class="cxq"><h4>3 · Ask me, or auto?</h4>${modeStepHTML(su)}</section>`;
  }
  return `<div class="cxwrap" data-tr="setup-bg"><div class="cx" role="dialog" aria-modal="true" aria-labelledby="su-t">
    <div class="cxhead"><h3 id="su-t">${title}</h3>
      <button type="button" class="iconbtn" data-tr="setup-close" aria-label="Close">✕</button>${sub}</div>
    ${body}
    <div class="cxfoot"><span class="msg faint">Set up once; you can reopen this from the connection later.</span>
      <span class="right"><button type="button" class="dbtn primary" data-tr="setup-close">Done</button></span></div>
  </div></div>`;
}
export function paintSetup(){
  const el = $("#setupmodal"); if (!el) return;
  const open = !!(T.setup && T.setup.name);
  document.body.classList.toggle("cx-open", open || !!T.formOpen);
  const fresh = setHTML(el, open ? setupModalHTML() : "");
  if (!open || !fresh) return;
  // keep the caret in a limit field being edited across repaints
  const a = document.activeElement;
  el.querySelectorAll("[data-sf]").forEach(i => { const v = T.setup.edits[i.dataset.sf]; if (v != null && i.value !== v && i !== a) i.value = v; });
}
document.addEventListener("click", e => {
  const t = e.target.closest && e.target.closest("[data-tr]");
  if (!t) return;
  const a = t.dataset.tr, f = T.form;
  if (a === "dlg-cancel"){ if (e.target !== t) return; const d = T.dialog; T.dialog = null; paintDialog(); if (d && d.onCancel) d.onCancel(); return; }
  if (a === "dlg-ok"){ const d = T.dialog; T.dialog = null; paintDialog(); if (d && d.onOk) d.onOk(); return; }
  if (a === "veninfo"){
    const brand = brandsOf().find(x => x.key === t.dataset.v);
    if (brand) askConfirm({title: brand.name, body: venueInfoBody(brand), ok: "Connect", cancel: "Close",
      onOk: () => { const v = brand.venues[0]; Object.assign(f, {kind: v.kind, exchange: v.exchange, dex: v.dex || "", testnet: v.testnet, adapter: "", q: "", confirm: false, adv: false}); autoName(); T.formMsg = null; T.formOpen = true; paint(); }});
    return;
  }
  if (a === "approve" || a === "skip") return void decide(t.dataset.k, a === "approve");
  if (a === "kill") return confirmKill();
  if (a === "resume") return void setKill(false);
  if (a === "notice-x") return dismissNotice(Number(t.dataset.k));
  if (a === "mode"){ const it = byId(t.dataset.k); if (it) chooseTrade(it.id, (it.trade || {}).connection || null, t.dataset.v); return; }
  if (a === "install") return void installCcxt();
  if (a === "conn-setup") return void openSetup(t.dataset.name);
  if (a === "setup-close") return closeSetup();
  if (a === "setup-bg"){ if (e.target === t) closeSetup(); return; }
  if (a === "setup-limits") return void applySetupLimits();
  if (a === "setup-pick") return void setupPick(t.dataset.strategy, t.dataset.symbol);
  if (a === "setup-mode") return setupMode(t.dataset.v);
  if (a === "setup-acct"){ if (T.setup){ T.setup.acct = Number(t.dataset.i) || 0; T.setup.edits = {}; T.setup.limitsDone = false; } return void paintSetup(); }
  if (a === "pause-toggle"){ const r = t.dataset.row, P = seedPauses(trading().limits || {}); P[r].on = !P[r].on; P.err[r] = null; paint();
    const sw = document.querySelector(`#tr-conn .pswitch[data-row="${CSS.escape(r)}"]`); if (sw) sw.focus(); return; }   // the re-render must not lose the keyboard's place
  if (a === "pause-save") return void savePauseRow(t.dataset.row);
  if (a === "conn-test") return void connAction(t.dataset.name, "test");
  if (a === "conn-remove"){
    const c = connBy(t.dataset.name), name = t.dataset.name;
    return askConfirm({title: `Remove ${name}?`, ok: "Remove connection", danger: true,
      body: `<p>Open Trading Agents forgets the API keys for <b>${esc(name)}</b>${c ? ` (${esc(exName(c))})` : ""}. Strategies trading on it go back to signals only. To be fully safe, also delete the key on the exchange's website.</p>`,
      onOk: () => connAction(name, "remove")});
  }
  if (a === "ex-reload") return void loadExchanges(true);
  if (a === "connect-venue"){
    const v = VENUES.find(x => x.k === t.dataset.v);
    const openForm = () => {
      if (v){ Object.assign(f, {kind: v.kind, exchange: v.exchange, dex: v.dex || "", testnet: v.testnet, adapter: "", q: "", confirm: false, adv: false}); autoName(); }
      T.formMsg = null; T.formOpen = true; paint();
    };
    // a real-money venue (not a paper testnet, not an evaluation) asks before even opening the connect
    // form, so the real-money path is never one careless click from the key field
    if (v && !v.testnet && !isEvaluation(null, v)){
      return askConfirm({title: "Connect a real-money account?", ok: "Continue", danger: true,
        body: `<p><b>${esc(v.env || v.name)} spends your actual funds.</b> You will type your own key on the next screen - your agent never sees it, and nothing trades until you switch it on yourself.</p>`,
        onOk: openForm});
    }
    openForm(); return;
  }
  if (a === "cx-bg"){ if (e.target !== t) return; T.formOpen = false; T.formMsg = null; paint(); return; }
  if (a === "adv"){ return; }   // <details> keeps its own state; the next paint reads it
  if (a === "lev"){ f.leverage = t.dataset.v; }
  else if (a === "venue"){ const v = VENUES.find(x => x.k === t.dataset.v); if (v){ Object.assign(f, {kind: v.kind, exchange: v.exchange, dex: v.dex || "", testnet: v.testnet, adapter: "", q: "", confirm: false}); T.formMsg = null; autoName(); } }
  else if (a === "kind"){ f.kind = t.dataset.v; T.formMsg = null; autoName(); }
  else if (a === "adapter"){ f.kind = "local"; f.adapter = t.dataset.v; autoName(); }
  else if (a === "ex"){ const x = exList().find(v => v.id === t.dataset.k); f.exchange = t.dataset.k; f.dex = ""; f.q = ""; f.testnet = !!(x && x.testnet); T.formMsg = null; autoName(); }
  else if (a === "ex-clear"){ f.exchange = ""; autoName(); }
  else if (a === "testnet"){ f.testnet = !f.testnet; autoName(); }
  else if (a === "margin"){ f.margin_mode = t.dataset.v; }
  else if (a === "form-close"){ T.formOpen = false; T.formMsg = null; }
  else if (a === "act-filter"){ T.actFilter = t.dataset.v; T.actShow = 50; }
  else if (a === "act-more"){ T.actShow += 50; }
  else if (a === "goto-appr"){ $("#bar").scrollIntoView({block: "start"}); const b = document.querySelector(`#bar [data-tr="approve"][data-k="${CSS.escape(t.dataset.k)}"]`); if (b) b.focus(); return; }
  else return;
  paint();
});
document.addEventListener("toggle", e => {
  if (e.target && e.target.classList && e.target.classList.contains("cxmore")) T.form.adv = e.target.open;
}, true);
document.addEventListener("input", e => {
  const pf = e.target.dataset && e.target.dataset.pf;
  if (pf){ const [row, field] = pf.split("."); const P = seedPauses(trading().limits || {}); P[row][field] = e.target.value; P.err[row] = null; refreshPauseRow(row); return; }
  const sf = e.target.dataset && e.target.dataset.sf;
  if (sf && T.setup){ T.setup.edits[sf] = e.target.value; if (T.setup.limitsDone){ T.setup.limitsDone = false; paintSetup(); } return; }
  const k = e.target.dataset && e.target.dataset.ff; if (!k) return;
  T.form[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  if (k === "name") T.form.nameAuto = false;
  if (k === "confirm") paint();
  if (k === "q" || k === "leverage") paint();
});
document.addEventListener("change", e => {
  const id = e.target.dataset && e.target.dataset.trset; if (!id) return;
  const it = byId(id), mode = ((it && it.trade) || {}).mode || "off";
  chooseTrade(id, e.target.value || null, mode);
});
document.addEventListener("submit", e => {
  if (!e.target.closest("form[data-tr-form]")) return;
  e.preventDefault(); if (!T.formBusy) submitConnection();
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && T.dialog){ const d = T.dialog; T.dialog = null; paintDialog(); if (d.onCancel) d.onCancel(); return; }
  if (e.key === "Escape" && T.setup && T.setup.name){ closeSetup(); return; }
  if (e.key === "Escape" && T.formOpen){ T.formOpen = false; T.formMsg = null; paint(); return; }
});
export function onApproval(a){
  if (!S.data || !a || a.id == null) return;
  const tr = S.data.trading = S.data.trading || {};
  if (!(tr.approvals || []).some(x => x.id === a.id)) tr.approvals = [a, ...(tr.approvals || [])];
  const sg = a.signal || {}, o = a.order || {}, c = connBy(a.connection), side = sideOf(sg.action || o.side) === "short" ? "SHORT" : "LONG";
  const sym = sg.symbol || o.symbol || "", id = sg.strategy ? idOf(sg.strategy, sym) : null;
  const line = [sg.strategy, isNum(o.qty) ? `qty ${fmtQty(o.qty)}` : "", isNum(o.price) ? `about ${fmtP(o.price)}` : "", isNum(o.stop) ? `stop ${fmtP(o.stop)}` : "", isNum(o.risk_usd) ? `at risk ${fmtUsd(o.risk_usd)}` : ""].filter(Boolean).join(" · ");
  alertOnce(`approval|${a.id}`, `Approve? ${side} · ${sym}`, line + (c ? `\n${exName(c)} (${netWord(c)})` : ""), `approval:${a.id}`, id);
  S.lastMsg = Date.now(); render();
}
export function onTrade(ev){
  if (!S.data || !ev) return;
  const tr = S.data.trading = S.data.trading || {};
  tr.journal = [ev, ...(tr.journal || [])].slice(0, 200);
  const sym = esc(ev.symbol || ""), side = ev.side ? (sideOf(ev.side) === "short" ? "SHORT " : "LONG ") : "", why = whySpan([...(Array.isArray(ev.reasons) ? ev.reasons : []), ev.reason, ev.error]);
  if (ev.event === "opened") notice(`<b>Order placed.</b> Opened ${side}${sym}${isNum(ev.qty) ? ` · ${fmtQty(ev.qty)}` : ""}${isNum(ev.entry) ? ` at ${fmtP(ev.entry)}` : ""}${ev.connection ? ` on ${esc(ev.connection)}` : ""}.`);
  else if (ev.event === "closed") notice(`<b>Position closed.</b> ${side}${sym}${isNum(ev.exit) ? ` at ${fmtP(ev.exit)}` : ""}${isNum(ev.pnl) ? ` · <span class="${cls(ev.pnl)}">${fmtUsdS(ev.pnl)}</span>` : ""}.`);
  else if (ev.event === "failed") notice(`<b>Order failed</b> for ${side}${sym}. ${why}`, "bad");
  else if (ev.event === "open_unprotected") notice(`<b>${side}${sym} is open without a stop.</b> ${esc(ev.message || why)}`, "bad");
  else if (ev.event === "close_failed") notice(`<b>Could not close ${side}${sym}.</b> ${esc(ev.message || why)}`, "bad");
  else if (ev.event === "missing_but_protected") notice(`<b>Not shown, but its stop is live.</b> ${esc(ev.message || "")}`, "bad");
  else if (ev.event === "closed_after_missing") notice(`<b>Closed after missing.</b> ${esc(ev.message || "")}`, "bad");
  else if (ev.event === "open_unknown") notice(`<b>Fill unknown</b> for ${side}${sym}. ${esc(ev.message || "")}`, "bad");
  else if (ev.event === "rejected") notice(`<b>Order rejected</b> for ${side}${sym}. ${why}`, "bad");
  else if (ev.event === "stop_moved") notice(`<b>Stop moved.</b> ${side}${sym}${isNum(ev.stop_to) ? ` to ${fmtP(ev.stop_to)}` : ""} (trailing stop).`);
  else if (ev.event === "switched_off") notice(`<b>Switched off by your rule.</b> ${esc(ev.strategy || "")} on ${sym}${ev.connection ? ` (${esc(ev.connection)})` : ""} opens no new trades. ${why}`, "bad");
  S.lastMsg = Date.now(); render(); loadState();
}
export function onPositions(m){
  if (!S.data || !m || !Array.isArray(m.positions)) return;
  const tr = S.data.trading = S.data.trading || {}, sig = ps => (ps || []).map(p => `${posKey(p)}|${p.side}|${p.qty}|${p.entry}|${p.stop}|${p.target}`).join(",");
  const same = sig(tr.positions) === sig(m.positions);
  tr.positions = m.positions; S.lastMsg = Date.now();
  if (same) paintPosLive(); else render();
}
