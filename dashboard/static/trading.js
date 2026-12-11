/** Connections: exchanges, keys, limits, positions and the journal. */
import {$, DASH, cls, esc, isNum, setHTML} from "./util.js";
import {alertOnce} from "./alerts.js";
import {deactivate, post} from "./app.js";
import {L} from "./library.js";
import {connect, loadState} from "./live.js";
import {P} from "./profile.js";
import {S, active, byId, fmtClock, fmtDT, fmtDay, fmtP, fmtUsd, fmtUsdS, human, idOf, itip, now, p2, paint, render, sideHTML} from "./state.js";

/* ── trading ────────────────────────────── */
export const T = {
  ex: null, exBusy: false, exAt: 0,
  form: {kind: "ccxt", name: "", nameAuto: true, exchange: "", q: "", testnet: true, leverage: "1", margin_mode: "isolated", adapter: "", dex: "", api_key: "", secret: "", password: "", wallet_address: "", private_key: "", floor: "", adv: false},
  formBusy: false, formMsg: null, installReq: false, installErr: "",
  connBusy: {}, connMsg: {}, setBusy: null, setErr: {}, apprBusy: {}, decided: new Set(), killBusy: false,
  dialog: null, notices: [], nid: 0, sub: "overview", formOpen: null, actFilter: "all", actShow: 50,
};
export const FOOT = $(".foot").textContent;
export const trading = () => (S.data && S.data.trading) || {};
export const conns = () => trading().connections || [];
export const connBy = n => conns().find(c => c.name === n);
export const positions = () => trading().positions || [];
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
export function approvalHTML(a){
  const sg = a.signal || {}, o = a.order || {}, c = connBy(a.connection), side = sideOf(sg.action || o.side), busy = !!T.apprBusy[a.id];
  const price = isNum(o.price) ? o.price : sg.ref_price, stop = isNum(o.stop) ? o.stop : sg.stop, target = isNum(o.target) ? o.target : sg.target;
  const num = (k, v) => `<span>${k} <b>${v}</b></span>`;
  return `<div class="appr" role="group" aria-label="Order waiting for your approval">
    <div class="q">Approve this order?${netTag(c)}<span>${esc(c ? exName(c) : a.connection || "")}${c ? ` · ${esc(c.name)}` : ""}</span>${isLive(c) ? `<span class="down">Real money</span>` : ""}</div>
    <div class="what"><span class="${side === "short" ? "down" : "up"}">${side === "short" ? "SHORT" : "LONG"}</span> ${esc(sg.symbol || o.symbol || "")} <span class="mut">${esc(sg.strategy || "")}${sg.timeframe ? " · " + esc(sg.timeframe) : ""}</span></div>
    <div class="nums">${num("Quantity", fmtQty(o.qty))}${num("Price about", fmtP(price))}${num("Stop", fmtP(stop))}${num("Target", fmtP(target))}${
      isNum(o.risk_usd) ? `<span title="What this trade loses if the stop is hit.">At risk <b>${fmtUsd(o.risk_usd)}</b></span>` : ""}${isNum(o.leverage) ? num("Leverage", `${o.leverage}× ${esc(o.margin_mode || "")}`) : ""}</div>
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
    T.notices.map(n => `<div class="banner ${n.kind}" role="status"><div class="grow">${n.text}</div><button class="link" data-tr="notice-x" data-k="${n.id}">Dismiss</button></div>`).join("") +
    pendingApprovals().map(approvalHTML).join(""));
  setHTML($("#topkill"), conns().length && !kill ? `<button class="albtn" data-tr="kill" title="Emergency stop: closes the positions opentradingagents opened and stops placing orders.">Stop all trading</button>` : "");
  const np = positions().length, nt = $("#n-trading");   // Trading has no rail seat at the moment
  if (nt) nt.textContent = np ? np : "";
  $("#n-connections").textContent = conns().length ? conns().length : "";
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
    const n = (j.closed || []).length;
    if (on) notice(`Trading stopped.${n ? ` ${n} position${n === 1 ? " was" : "s were"} closed.` : " There were no open positions to close."}`);
    else notice("Trading resumed. Strategies set to Ask me or Auto can place orders again.");
  } catch (e){ notice(`<b>${on ? "Could not stop trading." : "Could not resume."}</b> ${esc(e.message)}${on ? " Close your positions on the exchange itself if you need to." : ""}`, "bad"); }
  T.killBusy = false; await loadState(); paint();
}
export function confirmKill(){
  const n = positions().length;
  askConfirm({title: "Stop all trading?", danger: true, ok: "Stop all trading",
    body: `<p>opentradingagents will <b>close every position it opened</b>${n ? ` (${n} open now)` : ""}, skip pending approval requests, and place no new orders until you press Resume.</p><p>Positions you opened yourself on the exchange are not touched.</p>`,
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
  const on = e.connection ? ` on ${esc(e.connection)}` : "", why = [...(Array.isArray(e.reasons) ? e.reasons : []), e.reason, e.error].filter(Boolean).map(esc).join("; ");
  let t;
  switch (e.event){
    case "opened": t = `Opened ${side}${sym}${isNum(e.qty) ? ` · ${fmtQty(e.qty)}` : ""}${isNum(e.entry) ? ` at ${fmtP(e.entry)}` : ""}${on}`; break;
    case "closed": t = `Closed ${side}${sym}${isNum(e.exit) ? ` at ${fmtP(e.exit)}` : ""}${isNum(e.pnl) ? ` · <span class="${cls(e.pnl)}">${fmtUsdS(e.pnl)}</span>` : ""}${on}`; break;
    case "rejected": t = `<span class="down">Order rejected</span> for ${side}${sym}${on}`; break;
    case "failed": t = `<span class="down">Order failed</span> for ${side}${sym}${on}`; break;
    case "skipped": t = `Skipped ${side}${sym}${on}`; break;
    case "approval_requested": t = `Asked for your approval: ${side}${sym}${on}`; break;
    case "kill_switch": t = e.on === false ? "Kill switch turned off. Trading resumed." : "Kill switch turned on. All trading stopped."; break;
    case "connection_added": t = `Connection ${esc(e.connection || e.name || "")} added`; break;
    case "connection_removed": t = `Connection ${esc(e.connection || e.name || "")} removed`; break;
    case "trade_settings": t = `${esc(e.strategy || "")} on ${sym} set to ${e.mode === "auto" ? "Auto" : e.mode === "ask" ? "Ask me" : "Off"}${e.connection && e.mode !== "off" ? on : ""}`; break;
    default: t = esc(human(e.event || "event")) + (sym ? ` · ${sym}` : "");
  }
  const sub = [e.strategy && e.event !== "trade_settings" ? esc(e.strategy) : "", why].filter(Boolean).join(" · ");
  return `<div class="jrow"><span class="t">${isNum(e.at) ? (timeOnly ? fmtClock(tsMs(e.at)) : fmtDT(tsMs(e.at))) : ""}</span><span>${t}</span>${sub ? `<span class="x">${sub}</span>` : ""}</div>`;
}
/* The picker used to be a search over 57 exchanges, which asked the user to have an opinion
   before they had any reason to. Three, each explained in a line. */
export const VENUES = [
  {k: "fortell-eval", mark: "FT", name: "Fortell evaluation", kind: "fortell", exchange: "fortell", testnet: true,
   say: "Paper money with real Phoenix fills. Nothing to install."},
  {k: "binance-demo", mark: "BN", name: "Binance demo", kind: "ccxt", exchange: "binanceusdm", testnet: true,
   say: "Binance's own practice account. Fake money, real prices."},
  {k: "binance-live", mark: "BN", name: "Binance live", kind: "ccxt", exchange: "binanceusdm", testnet: false,
   say: "Real money. Orders spend your actual funds."},
  {k: "hyperliquid-testnet", mark: "HL", name: "Hyperliquid testnet", kind: "ccxt", exchange: "hyperliquid", wallet: true, testnet: true,
   say: "Hyperliquid's practice network. Fake money, real order books."},
  {k: "hyperliquid-live", mark: "HL", name: "Hyperliquid live", kind: "ccxt", exchange: "hyperliquid", wallet: true, testnet: false,
   say: "Real money. Orders spend your actual funds."},
  {k: "tradexyz-testnet", mark: "XYZ", name: "trade.xyz testnet", kind: "ccxt", exchange: "hyperliquid", dex: "xyz", wallet: true, testnet: true,
   say: "Stocks, indices and commodities on Hyperliquid's practice network. Fake money."},
  {k: "tradexyz-live", mark: "XYZ", name: "trade.xyz live", kind: "ccxt", exchange: "hyperliquid", dex: "xyz", wallet: true, testnet: false,
   say: "Real money. Stocks, indices and commodities on Hyperliquid, with margin kept apart from its other perps."},
];
export const venueOf = c => VENUES.find(v => v.exchange === (c.exchange || c.adapter) && v.testnet === !!c.testnet && (v.dex || "") === (c.dex || ""));
/* Plain words lead and the jargon follows quietly, so each block asks one thing and says
   what it costs. Leverage, margin and the label have safe defaults and live behind "more". */
export function formHTML(){
  const f = T.form, tr = trading(), locals = tr.local_adapters || (T.ex && T.ex.local_adapters) || [];
  const v = VENUES.find(x => x.kind === f.kind && x.exchange === f.exchange && x.testnet === !!f.testnet && (x.dex || "") === (f.dex || ""));
  const lev = Number(f.leverage) || 1, real = v && !v.testnet;
  const q = (title, help, body, say) => `<section class="cxq"><h4>${title}</h4>${help ? `<p class="help">${help}</p>` : ""}${body}${say || ""}</section>`;
  const say = (t, warn) => `<p class="cxsay ${warn ? "warn" : ""}">${t}</p>`;

  const wallet = !!(v && v.wallet);   // signs with a wallet key: an address plus an API wallet's private key
  const keyHelp = v && v.kind === "fortell"
    ? `Fortell gives you one key. <a class="link" href="https://fortell.finance/developers/authentication" target="_blank" rel="noopener">Create it here</a>.`
    : wallet
    ? `Use an <b>API wallet</b>: it can trade but cannot withdraw. <a class="link" href="https://app.hyperliquid${v.testnet ? "-testnet" : ""}.xyz/API" target="_blank" rel="noopener">Create one here</a>, then paste its private key. Never your wallet's own key.`
    : `Make a <b>trade-only</b> key with withdrawals disabled. Type it here, never into the chat.`;
  const keys = q("Its keys", keyHelp,
    wallet
    ? `<div class="cxrow"><label for="ff-wal">Wallet address</label><input class="in" id="ff-wal" data-ff="wallet_address" placeholder="0x…" autocomplete="off" spellcheck="false"></div>` +
      `<div class="cxrow"><label for="ff-pk">API wallet private key</label><input class="in" id="ff-pk" data-ff="private_key" type="password" autocomplete="new-password" spellcheck="false"></div>`
    : `<div class="cxrow"><label for="ff-key">API key</label><input class="in" id="ff-key" data-ff="api_key" type="password" autocomplete="off" spellcheck="false"></div>` +
    (v && v.kind === "fortell" ? "" : `<div class="cxrow"><label for="ff-sec">Secret</label><input class="in" id="ff-sec" data-ff="secret" type="password" autocomplete="new-password" spellcheck="false"></div>`),
    say(`Stored in ${esc(tr.keys_stored_in || "a private store")} on this computer. Claude never sees them.`));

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
      <div class="cxhead"><h3 id="cx-t">${title}</h3>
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
export const JCAT = {opened: "trades", closed: "trades", approval_requested: "trades", rejected: "problems", failed: "problems", skipped: "problems",
  trade_settings: "settings", kill_switch: "settings", connection_added: "settings", connection_removed: "settings"};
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
      ${cell("Today's profit / loss" + itip("Profit and loss of the trades opentradingagents closed today, added up. Open positions are not included."), closed.length ? `<span class="${cls(pnl)}">${fmtUsdS(pnl)}</span>` : `<span class="mut">${fmtUsd(0)}</span>`, `${closed.length} closed`)}
      ${cell("Pending approvals" + itip("Orders that a strategy set to Ask me wants to place. Each one expires if you do not answer in time."), ap.length, "")}
    </div>
    ${!cs.length ? `<p class="note">Nothing is traded until you <a class="link" href="#connections">connect a broker</a>.</p>` : ""}
    ${ap.length ? `<div class="sec"><h3>Pending approvals</h3></div><div class="jlist">${ap.map(a => {
      const sg = a.signal || {}, o = a.order || {}, c = connBy(a.connection), side = sideOf(sg.action || o.side);
      return `<div class="jrow"><span class="t" data-exp="${tsMs(a.expires_at) || ""}"></span><span><span class="${side === "short" ? "down" : "up"}">${side === "short" ? "SHORT" : "LONG"}</span> ${esc(sg.symbol || o.symbol || "")} · ${fmtQty(o.qty)} at about ${fmtP(isNum(o.price) ? o.price : sg.ref_price)} on ${esc(a.connection || "")} ${netTag(c)} <button class="link" data-tr="goto-appr" data-k="${esc(a.id)}" style="margin-left:8px">Review</button></span>
        <span class="x">${esc(sg.strategy || "")}</span></div>`; }).join("")}</div>` : ""}
    <div class="sec"><h3>Open positions${itip("Positions opentradingagents opened for you. Profit, loss and the liquidation price come from the exchange and refresh about every 15 seconds.")}</h3></div>
    ${ps.length ? positionsTableHTML(ps) : `<p class="note" style="padding-top:0">No open positions.</p>`}
    <div class="sec"><h3>Recent activity</h3><span class="aux">${log.length ? `<a class="link" href="#trading/activity">View all activity →</a>` : ""}</span></div>
    ${log.length ? `<div class="jlist">${log.slice(0, 5).map(e => journalHTML(e)).join("")}</div>` : `<p class="note" style="padding-top:0">Nothing yet.</p>`}
    ${cs.length || kill ? `<div class="sec"><h3>Emergency stop${itip("Stops everything at once: closes the positions opentradingagents opened, skips pending approval requests, and places no new orders until you resume.")}</h3></div><div class="trow">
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
  const rows = [
    ["Max risk per trade", usd(L.max_risk_per_trade_usd), "The most a single trade may lose if its stop is hit. A strategy's own risk setting can be lower, never higher."],
    ["Max position size", usd(L.max_notional_usd), "The largest position value allowed, leverage included."],
    ["Max open positions", num(L.max_open_positions), "While this many positions are open, new entries are rejected."],
    ["Max daily loss", usd(L.max_daily_loss_usd), "Once today's losses reach this amount, no new orders are placed for the rest of the day."],
    ["Max orders per hour", num(L.max_orders_per_hour), "A brake in case a strategy starts firing far more often than it should."],
    ["Allowed symbols", syms, "Only these markets may be traded. An empty list means any market."],
    ["Max slippage", isNum(X.max_slippage_pct) ? `${X.max_slippage_pct}%` : na, "An entry only fills within this distance of the current price; whatever does not fill is cancelled."],
    ["Stale-signal limit", isNum(X.max_signal_drift) ? `${Math.round(X.max_signal_drift * 100)}% of the stop distance` : na, "An entry is skipped if, by the time it is placed, price has already moved this far from the signal price."],
  ];
  return `<div class="sec"><h3>Hard limits${itip("Checked before every order, for every strategy. They cannot be changed from this page.")}</h3></div>
    <div class="tw"><table><thead><tr><th>Limit</th><th style="width:70%">Value</th></tr></thead><tbody>${rows.map(([k, v, d]) => `<tr><td style="font-weight:600">${k}${itip(d)}</td><td>${v}</td></tr>`).join("")}</tbody></table></div>
    <p class="note">Change them by asking Claude, or edit <code>~/.opentradingagents/config.yaml</code>.</p>`;
}
/* one row per connection: what it is, whether it spends real money, and the two things
   you can do to it */
export function connRowHTML(c, tr){
  const busy = T.connBusy[c.name], m = T.connMsg[c.name], v = venueOf(c), floor = (tr.limits || {}).max_total_loss_usd;
  const lev = Number(c.leverage);
  const where = [v ? esc(v.name) : esc(exName(c)), isNum(lev) && lev > 1 ? `${lev}× leverage` : "no borrowing",
    isNum(floor) ? `stops after losing ${fmtUsd(floor)}` : "no loss floor"].filter(Boolean).join(" · ");
  return `<div class="brow">
    <span class="cmark" aria-hidden="true">${esc((v ? v.mark : String(c.exchange || c.name || "?").slice(0, 2)).toUpperCase())}</span>
    <span class="nm"><b>${esc(c.name)}</b><small>Connected · ${where}</small></span>
    ${isLive(c) ? `<span class="dtag bad" title="Orders on this connection use your actual funds.">LIVE · real money</span>`
      : `<span class="dtag good" title="Practice money.">Paper</span>`}
    <span class="acts"><button class="dbtn" data-tr="conn-test" data-name="${esc(c.name)}" ${busy ? "disabled" : ""}>${busy === "test" ? "Testing…" : "Test"}</button><button class="dbtn danger" data-tr="conn-remove" data-name="${esc(c.name)}" ${busy ? "disabled" : ""}>${busy === "remove" ? "Removing…" : "Remove"}</button></span>
    ${m ? `<span class="msg ${m.ok ? "up" : "down"}" role="status">${esc(m.text)}</span>` : ""}</div>`;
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
/* A broker you could connect and one you have are the same row, a step apart: the list is
   what we support, and your account is what that row became. */
export function brokerRowHTML(v, cs, tr){
  const mine = cs.filter(c => venueOf(c) === v);
  if (mine.length) return mine.map(c => connRowHTML(c, tr)).join("");
  return `<div class="brow">
    <span class="cmark" aria-hidden="true">${esc(v.mark)}</span>
    <span class="nm"><b>${esc(v.name)}</b><small>${esc(v.say)}</small></span>
    ${v.testnet ? `<span class="dtag good">Paper</span>` : `<span class="dtag bad" title="Orders here spend your actual funds.">Real money</span>`}
    <span class="acts"><button class="dbtn" data-tr="connect-venue" data-v="${v.k}">Connect</button></span></div>`;
}
export function connectionsHTML(cs, tr){
  const card = (title, body, aside) => `<div class="dcard"><div class="dhead"><h2>${title}</h2>${aside || ""}</div>${body}</div>`;
  const known = new Set(VENUES);
  const rest = cs.filter(c => !known.has(venueOf(c)));   // a local adapter, or a venue we no longer offer
  const rows = VENUES.map(v => brokerRowHTML(v, cs, tr)).join("") + rest.map(c => connRowHTML(c, tr)).join("");
  const n = cs.length;
  return `<div class="cwrap">
    <div class="guard" role="note"><div><b>Your keys stay on this computer.</b> Type them only on this page, never into the Claude chat. They are stored in ${esc(tr.keys_stored_in || "a private store")}, and Claude only ever sees "connected" or "not connected".</div></div>
    ${T.formMsg && T.formMsg.ok ? `<div class="guard" role="status" style="border-color:var(--up)"><div><b>${esc(T.formMsg.text)}</b> Next: set a strategy's trading mode under Trading.</div></div>` : ""}
    ${card("Brokers &amp; exchanges", rows, `<span class="dnote">${n ? `${n} connected` : "Nothing connected, so nothing can trade"}</span>`)}
    ${card("What Claude can and cannot do", `<div class="dbody">${canDoHTML()}</div>`)}
  </div>`;
}
export function paintConnections(){
  const tr = trading(), cs = conns(), cc = ccxtState();
  if (cc.installed && !(T.ex && (T.ex.exchanges || []).length) && !T.exAfter){ T.exAfter = true; loadExchanges(true); }
  else if (!T.ex) loadExchanges();
  setHTML($("#tr-conn"), connectionsHTML(cs, tr));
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
  f.name = f.kind === "local" ? f.adapter : v ? v.k : f.exchange ? `${f.exchange}${suffix}` : "";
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
    : f.kind === "ccxt" && x && x.needs_password && !f.password ? `${x.name} also needs the passphrase you set for this key.` : "";
  if (bad){ T.formMsg = {ok: false, text: bad}; paint(); return; }
  const body = {name, max_total_loss_usd: Number(f.floor),
    kind: (x && x.kind) || f.kind, testnet: f.kind === "ccxt" ? !!f.testnet : false, leverage: lev, margin_mode: f.margin_mode, api_key: f.api_key.trim(), secret: f.secret.trim()};
  if (f.kind === "ccxt") body.exchange = f.exchange; else body.adapter = f.adapter;
  if (f.dex) body.dex = f.dex;
  if (wallet) Object.assign(body, {api_key: "", secret: "", wallet_address: f.wallet_address.trim(), private_key: f.private_key.trim()});
  if (x && x.needs_password) body.password = f.password;
  T.formBusy = true; T.formMsg = null; paint();
  try {
    const j = await post("/api/connections/add", body);
    T.formMsg = {ok: true, text: `Connected to ${j.exchange || name}${j.testnet ? " testnet" : ""}.${isNum(j.balance) ? ` Balance: ${j.balance.toLocaleString("en-US", {maximumFractionDigits: 2})} ${j.currency || ""}.` : ""}`};
    Object.assign(f, {name: "", nameAuto: true, exchange: "", q: "", testnet: true, leverage: "1", margin_mode: "isolated", adapter: "", dex: "", api_key: "", secret: "", password: "", wallet_address: "", private_key: "", floor: ""});
    T.formOpen = false;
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
document.addEventListener("click", e => {
  const t = e.target.closest && e.target.closest("[data-tr]");
  if (!t) return;
  const a = t.dataset.tr, f = T.form;
  if (a === "dlg-cancel"){ if (e.target !== t) return; const d = T.dialog; T.dialog = null; paintDialog(); if (d && d.onCancel) d.onCancel(); return; }
  if (a === "dlg-ok"){ const d = T.dialog; T.dialog = null; paintDialog(); if (d && d.onOk) d.onOk(); return; }
  if (a === "approve" || a === "skip") return void decide(t.dataset.k, a === "approve");
  if (a === "kill") return confirmKill();
  if (a === "resume") return void setKill(false);
  if (a === "notice-x") return dismissNotice(Number(t.dataset.k));
  if (a === "mode"){ const it = byId(t.dataset.k); if (it) chooseTrade(it.id, (it.trade || {}).connection || null, t.dataset.v); return; }
  if (a === "install") return void installCcxt();
  if (a === "conn-test") return void connAction(t.dataset.name, "test");
  if (a === "conn-remove"){
    const c = connBy(t.dataset.name), name = t.dataset.name;
    return askConfirm({title: `Remove ${name}?`, ok: "Remove connection", danger: true,
      body: `<p>opentradingagents forgets the API keys for <b>${esc(name)}</b>${c ? ` (${esc(exName(c))})` : ""}. Strategies trading on it go back to signals only. To be fully safe, also delete the key on the exchange's website.</p>`,
      onOk: () => connAction(name, "remove")});
  }
  if (a === "ex-reload") return void loadExchanges(true);
  if (a === "connect-venue"){
    const v = VENUES.find(x => x.k === t.dataset.v);
    if (v){ Object.assign(f, {kind: v.kind, exchange: v.exchange, dex: v.dex || "", testnet: v.testnet, adapter: "", q: "", adv: false}); autoName(); }
    T.formMsg = null; T.formOpen = true; paint(); return;
  }
  if (a === "cx-bg"){ if (e.target !== t) return; T.formOpen = false; T.formMsg = null; paint(); return; }
  if (a === "adv"){ return; }   // <details> keeps its own state; the next paint reads it
  if (a === "lev"){ f.leverage = t.dataset.v; }
  else if (a === "venue"){ const v = VENUES.find(x => x.k === t.dataset.v); if (v){ Object.assign(f, {kind: v.kind, exchange: v.exchange, dex: v.dex || "", testnet: v.testnet, adapter: "", q: ""}); T.formMsg = null; autoName(); } }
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
  const k = e.target.dataset && e.target.dataset.ff; if (!k) return;
  T.form[k] = e.target.value;
  if (k === "name") T.form.nameAuto = false;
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
  if (e.key === "Escape" && !T.dialog && T.formOpen){ T.formOpen = false; T.formMsg = null; paint(); return; }
  if (e.key === "Escape" && T.dialog){ const d = T.dialog; T.dialog = null; paintDialog(); if (d.onCancel) d.onCancel(); }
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
  const sym = esc(ev.symbol || ""), side = ev.side ? (sideOf(ev.side) === "short" ? "SHORT " : "LONG ") : "", why = [...(Array.isArray(ev.reasons) ? ev.reasons : []), ev.reason, ev.error].filter(Boolean).map(esc).join("; ");
  if (ev.event === "opened") notice(`<b>Order placed.</b> Opened ${side}${sym}${isNum(ev.qty) ? ` · ${fmtQty(ev.qty)}` : ""}${isNum(ev.entry) ? ` at ${fmtP(ev.entry)}` : ""}${ev.connection ? ` on ${esc(ev.connection)}` : ""}.`);
  else if (ev.event === "closed") notice(`<b>Position closed.</b> ${side}${sym}${isNum(ev.exit) ? ` at ${fmtP(ev.exit)}` : ""}${isNum(ev.pnl) ? ` · <span class="${cls(ev.pnl)}">${fmtUsdS(ev.pnl)}</span>` : ""}.`);
  else if (ev.event === "failed") notice(`<b>Order failed</b> for ${side}${sym}. ${why}`, "bad");
  else if (ev.event === "rejected") notice(`<b>Order rejected</b> for ${side}${sym}. ${why}`, "bad");
  S.lastMsg = Date.now(); render(); loadState();
}
export function onPositions(m){
  if (!S.data || !m || !Array.isArray(m.positions)) return;
  const tr = S.data.trading = S.data.trading || {}, sig = ps => (ps || []).map(p => `${posKey(p)}|${p.side}|${p.qty}|${p.entry}|${p.stop}|${p.target}`).join(",");
  const same = sig(tr.positions) === sig(m.positions);
  tr.positions = m.positions; S.lastMsg = Date.now();
  if (same) paintPosLive(); else render();
}
