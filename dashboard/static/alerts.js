/** Desktop alerts and the sound. */
import {$, esc, friendlyError, isNum, setHTML} from "./util.js";
import {setPane, writeHash} from "./app.js";
import {goDetail, openStrategy} from "./desk.js";
import {DV, EV_GLYPH} from "./desk-v3.js";
import {S, actCls, actWord, byId, fmtFeedTime, fmtP, idOf, itip, now, paint, sigKey, sigLog} from "./state.js";
import {connBy, exName, journal, pendingApprovals, sideOf, tsMs} from "./trading.js";

/* ── alerts ─────────────────────────────── */
// readTs is the "last opened" boundary: anything newer than it is unread. shownAgainst keeps
// the boundary from before this opening, so the panel can still mark what is new while open.
export const AL = {desktop: false, sound: false, open: false, msg: "", unread: 0, seen: [], ctx: null, readTs: 0, shownAgainst: 0};
export const TITLE = document.title, PREF_KEY = "opentradingagents.alerts", SEEN_KEY = "opentradingagents.alerted", READ_KEY = "opentradingagents.alertsRead";
export const hasNotif = typeof window.Notification === "function";
try { const p = JSON.parse(localStorage.getItem(PREF_KEY) || "{}") || {}; AL.desktop = p.desktop === true; AL.sound = p.sound === true; } catch (e){ /* storage unavailable: defaults */ }
try { const a = JSON.parse(sessionStorage.getItem(SEEN_KEY) || "[]"); if (Array.isArray(a)) AL.seen = a.map(String); } catch (e){ /* storage unavailable */ }
try { AL.readTs = +localStorage.getItem(READ_KEY) || 0; } catch (e){ /* storage unavailable */ }
AL.shownAgainst = AL.readTs;
export function savePrefs(){ try { localStorage.setItem(PREF_KEY, JSON.stringify({desktop: AL.desktop, sound: AL.sound})); } catch (e){ /* not persisted */ } }
export function saveRead(){ try { localStorage.setItem(READ_KEY, String(AL.readTs)); } catch (e){ /* not persisted */ } }
/* The panel's list is built from data the page already holds: the approvals waiting now, the
   trade journal, and the signal log. Nothing new is stored and no endpoint is added. */
const ALERTED = new Set(["opened", "closed", "approval_requested", "rejected", "failed", "close_failed", "open_unprotected", "nofill", "skipped", "kill_switch", "switched_off", "missing_but_protected", "open_unknown"]);
/* The alert title with only its key word coloured (rejected red, EXIT in the signal colour);
   the rest stays calm. The plain title is kept for desktop notifications. */
function alKeyTitle(it){
  const t = esc(it.title || "");
  if (it.key && it.ktone){
    const k = esc(it.key), i = t.indexOf(k);
    if (i >= 0) return t.slice(0, i) + `<span class="ev-k ${esc(it.ktone)}">${k}</span>` + t.slice(i + k.length);
  }
  return t;
}
function tradeTitle(e){
  const side = e.side ? (sideOf(e.side) === "short" ? "SHORT" : "LONG") : "";
  const sideSym = [side, e.symbol || ""].filter(Boolean).join(" · ");
  switch (e.event){
    case "opened": return `Opened ${sideSym} at the exchange`;
    case "closed": return `Closed ${sideSym} at the exchange`;
    case "approval_requested": return `Approval asked · ${sideSym}`;
    case "rejected": return `Order rejected · ${sideSym}`;
    case "failed": return e.action === "close" ? `Close failed · ${sideSym}, trying again` : `Order failed · ${sideSym}`;
    case "close_failed": return `Could not close · ${sideSym} is still open`;
    case "missing_but_protected": return `Not shown, but its stop is live · ${sideSym}`;
    case "open_unknown": return `Fill unknown · ${sideSym}, tracked as open`;
    case "open_unprotected": return `Open without a stop · ${sideSym}, closing it`;
    case "nofill": return `No fill · ${sideSym}`;
    case "skipped": return `Skipped · ${sideSym}`;
    case "kill_switch": return e.on === false ? "Trading resumed" : "All trading stopped";
    case "switched_off": return `Switched off by your rule · ${e.symbol || ""}`;
    default: return sideSym || String(e.event || "");
  }
}
export function recentAlerts(){
  const out = [];
  for (const a of pendingApprovals()){
    const sg = a.signal || {}, o = a.order || {}, c = connBy(a.connection);
    const side = sideOf(sg.action || o.side) === "short" ? "SHORT" : "LONG";
    const sym = sg.symbol || o.symbol || "";
    out.push({ts: tsMs(a.created_at) || tsMs(a.requested_at) || now(), title: `Waiting for you · ${side} · ${sym}`,
      sub: [sg.strategy, c ? exName(c) : a.connection].filter(Boolean).join(" · "), tone: "warn", id: idOf(sg.strategy, sym),
      kind: "approval", strategy: sg.strategy || "", symbol: sym, glyph: "risk", key: "Waiting", ktone: "k-risk"});
  }
  for (const e of journal()){
    if (!ALERTED.has(e.event)) continue;
    const tone = e.event === "closed" && isNum(e.pnl) ? (e.pnl >= 0 ? "up" : "down")
      : e.event === "rejected" || e.event === "failed" || e.event === "close_failed" || e.event === "open_unprotected" || e.event === "nofill" || e.event === "switched_off" || e.event === "missing_but_protected" || e.event === "open_unknown" ? "down"
      : e.event === "opened" ? "up" : "";
    // for a refusal/failure, add the plain reason (never the raw venue text) to the sub line
    const errish = ["rejected", "failed", "close_failed", "nofill", "skipped"].includes(e.event);
    const reason = errish && (e.reason || e.error) ? friendlyError(e.reason || e.error) : "";
    const kind = e.event === "closed" ? "close" : e.event === "opened" ? "trade" : errish ? "refusal" : "trade";
    // glyph type + the one word in the title to colour (the rest stays calm)
    const GK = {opened: ["fill", "Opened", "k-fill"], closed: ["close", "Closed", e.pnl >= 0 ? "k-up" : "k-down"],
                rejected: ["refused", "rejected", "k-down"], failed: ["refused", "failed", "k-down"],
                open_unprotected: ["refused", "Open without a stop", "k-down"],
                close_failed: ["refused", "close", "k-down"], nofill: ["refused", "No fill", "k-down"],
                skipped: ["skipped", "Skipped", "k-skip"], switched_off: ["risk", "Switched off", "k-down"], missing_but_protected: ["risk", "stop is live", "k-risk"], open_unknown: ["risk", "Fill unknown", "k-down"]};
    const [glyph, key, ktone] = GK[e.event] || ["signal", "", ""];
    out.push({ts: tsMs(e.at) || 0, title: tradeTitle(e),
      sub: [e.strategy, e.connection, reason].filter(Boolean).join(" · "),
      tone, id: e.strategy && e.symbol ? idOf(e.strategy, e.symbol) : "",
      kind, strategy: e.strategy || "", symbol: e.symbol || "", glyph, key, ktone});
  }
  for (const s of sigLog()){
    const word = actWord(s.action) || "SIGNAL";
    out.push({ts: s.logged_at ? s.logged_at * 1000 : s.bar_ts, title: `${word} · ${s.symbol}`,
      sub: [s.strategy, s.timeframe].filter(Boolean).join(" · "), tone: actCls(s.action), id: idOf(s.strategy, s.symbol),
      kind: "signal", strategy: s.strategy || "", symbol: s.symbol || "", glyph: "signal", key: word, ktone: "k-sig"});
  }
  return out.sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, 40);
}
export function newestTs(items){ return (items || []).reduce((m, it) => Math.max(m, it.ts || 0), 0); }
export function unreadCount(items){ return (items || []).filter(it => (it.ts || 0) > AL.readTs).length; }
export function markRead(){ AL.readTs = newestTs(recentAlerts()); AL.shownAgainst = AL.readTs; saveRead(); }
export function notifPerm(){ try { return hasNotif ? Notification.permission : "unsupported"; } catch (e){ return "unsupported"; } }
// none (API missing) | blocked (permission denied) | on | off
export function desktopState(){
  const p = notifPerm();
  return p === "unsupported" ? "none" : p === "denied" ? "blocked" : p === "granted" && AL.desktop ? "on" : "off";
}
export function paintAlerts(){
  const el = $("#alerts"); if (!el) return;
  const ds = desktopState(), items = recentAlerts(), unread = unreadCount(items);
  let panel = "";
  if (AL.open){
    const blockedWhy = window.isSecureContext === false
      ? "Desktop alerts need this page to be opened on localhost or over HTTPS."
      : "Notifications are blocked for this site. To allow them, click the icon at the left of the address bar, open Site settings, set Notifications to Allow, then reload this page.";
    const desk = ds === "none" ? "" : `<div class="alrow">
        <span class="t" id="al-dl">Desktop alerts${itip("A notification from your browser whenever an active strategy signals, even while this tab is in the background.")}</span>
        <span class="c">${ds === "blocked" ? `<span class="stt blk">Blocked by browser</span>`
          : `<span class="stt ${ds === "on" ? "on" : ""}">${ds === "on" ? "On" : "Off"}</span><button class="sw" role="switch" data-al="desktop" aria-checked="${ds === "on"}" aria-labelledby="al-dl"></button>`}</span>
        ${ds === "blocked" ? `<span class="d">${blockedWhy}</span>` : ""}
      </div>`;
    const list = items.length ? items.map(it => {
      const fresh = (it.ts || 0) > AL.shownAgainst;
      const g = it.glyph || "signal";
      return `<button class="alitem${fresh ? " is-new" : ""}" data-al="go" data-goid="${esc(it.id || "")}" data-gokind="${esc(it.kind || "")}" data-gostrat="${esc(it.strategy || "")}" data-gosym="${esc(it.symbol || "")}">
        <span class="al-ic ${esc(g)}" aria-hidden="true">${EV_GLYPH[g] || ""}</span>
        <span class="altm">${esc(fmtFeedTime(it.ts))}</span>
        <span class="albd"><span class="alti">${alKeyTitle(it)}</span>${it.sub ? `<span class="alsub">${esc(it.sub)}</span>` : ""}</span></button>`;
    }).join("") : `<div class="alempty"><b>No alerts yet.</b><span>Signals and trades from your active strategies show up here.</span></div>`;
    panel = `<div class="alpanel" role="dialog" aria-label="Alerts">
      <div class="alhd"><b>Alerts</b>${unread ? `<span class="alnew">${unread} new</span>` : ""}
        <button class="allink" data-al="read"${items.length ? "" : " disabled"}>Mark all read</button></div>
      <div class="allist">${list}</div>
      <div class="alset"><div class="alsech">Alert settings</div>${desk}
        <div class="alrow"><span class="t" id="al-sl">Sound${itip("A short chime with each signal. Browsers only play sound after you have clicked on the page once.")}</span>
          <span class="c"><span class="stt ${AL.sound ? "on" : ""}">${AL.sound ? "On" : "Off"}</span><button class="sw" role="switch" data-al="sound" aria-checked="${AL.sound}" aria-labelledby="al-sl"></button></span></div>
        <div class="alfoot"><button class="btn" data-al="test">Send test alert</button>${AL.msg ? `<span class="msg" role="status">${esc(AL.msg)}</span>` : ""}</div>
      </div></div>`;
  }
  const focus = document.activeElement && el.contains(document.activeElement) ? document.activeElement.dataset.al : null;
  const bell = `<button class="iconbtn albell" data-al="toggle" aria-haspopup="true" aria-expanded="${AL.open}" aria-label="Alerts${unread ? `, ${unread} unread` : ""}" title="Alerts">
      <svg viewBox="0 0 24 24"><path d="M6 8a6 6 0 0112 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M9.5 21a2.5 2.5 0 005 0"/></svg>
      ${unread ? `<span class="albadge">${unread > 9 ? "9+" : unread}</span>` : ""}</button>`;
  if (setHTML(el, bell + panel) && focus){
    const n = el.querySelector(`[data-al="${focus}"]`) || el.querySelector("[data-al=toggle]"); if (n) n.focus();
  }
}
export function askPermission(){
  return new Promise(res => {
    const done = () => res(notifPerm());
    try { const r = Notification.requestPermission(done); if (r && r.then) r.then(done, done); } catch (e){ done(); }
  });
}
export async function toggleDesktop(){
  const p = notifPerm();
  if (p === "granted") AL.desktop = !AL.desktop;
  else if (p === "default") AL.desktop = (await askPermission()) === "granted";   // only ever asked from this click
  else return;
  AL.msg = ""; savePrefs(); paintAlerts();
}
export function showNote(title, body, tag, id){
  try {
    const n = new Notification(title, {body, tag, renotify: true});
    n.onclick = () => {
      try { window.focus(); } catch (e){ /* not allowed: ignore */ }
      if (id && byId(id)){ S.sel = id; openStrategy(id); setPane("list"); paint(); writeHash(); }
      n.close();
    };
    return true;
  } catch (e){ return false; }   // e.g. browsers that only allow notifications from a service worker
}
export function audioCtx(){
  if (!AL.ctx){ const C = window.AudioContext || window.webkitAudioContext; if (!C) return null; AL.ctx = new C(); }
  return AL.ctx;
}
export function playChime(ctx){
  const t0 = ctx.currentTime + 0.02;
  [[659.25, 0], [880, 0.17]].forEach(([freq, at]) => {
    const o = ctx.createOscillator(), g = ctx.createGain(), t = t0 + at;
    o.type = "sine"; o.frequency.value = freq;
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.11, t + 0.015); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.5);
    o.connect(g); g.connect(ctx.destination); o.start(t); o.stop(t + 0.55);
  });
}
export function chime(){
  try {
    const ctx = audioCtx(); if (!ctx) return;
    if (ctx.state === "running"){ playChime(ctx); return; }
    // not unlocked yet: play only if the browser lets us start right away, never a stale chime later
    const asked = Date.now();
    ctx.resume().then(() => { if (Date.now() - asked < 1000) playChime(ctx); }).catch(() => {});
  } catch (e){ /* no audio: stay silent */ }
}
export function unlockAudio(){ if (!AL.sound) return; try { const c = audioCtx(); if (c && c.state === "suspended") c.resume().catch(() => {}); } catch (e){ /* ignore */ } }
export function paintTitle(){ const t = AL.unread ? `(${AL.unread}) ${TITLE}` : TITLE; if (document.title !== t) document.title = t; }
export function alertSignal(s){
  const id = idOf(s.strategy, s.symbol);
  const line = [s.strategy, s.timeframe, isNum(s.price) ? `price ${fmtP(s.price)}` : "", isNum(s.stop) ? `stop ${fmtP(s.stop)}` : ""].filter(Boolean).join(" · ");
  alertOnce(sigKey(s), `${actWord(s.action) || "SIGNAL"} · ${s.symbol}`, line + (s.reason ? "\n" + s.reason : ""), id, id);
}
export function alertOnce(key, title, body, tag, id){
  if (AL.seen.includes(key)) return;
  AL.seen.push(key); if (AL.seen.length > 300) AL.seen = AL.seen.slice(-300);
  try { sessionStorage.setItem(SEEN_KEY, JSON.stringify(AL.seen)); } catch (e){ /* dedupe lasts for this page load only */ }
  if (document.hidden){ AL.unread++; paintTitle(); }
  if (desktopState() === "on") showNote(title, body, tag, id);
  if (AL.sound) chime();
}
export function testAlert(){
  const ds = desktopState();
  let sent = false;
  if (ds === "on") sent = showNote("Test alert · Open Trading Agents", "Desktop alerts are working.\nA real one looks like: LONG · BTCUSDT", "opentradingagents:test", null);
  if (AL.sound) chime();
  AL.msg = ds === "on" ? (sent ? "Sent. Nothing appeared? Check your system's notification settings and Do Not Disturb." : "Your browser refused to show the notification.")
    : AL.sound ? "Chime played. Desktop alerts are not on."
    : ds === "blocked" ? "Desktop alerts are blocked and sound is off, so there is nothing to send."
    : ds === "none" ? "Turn on sound first." : "Turn on desktop alerts or sound first.";
  paintAlerts();
}
document.addEventListener("click", e => {
  const t = e.target.closest && e.target.closest("[data-al]");
  if (!t){ if (AL.open && !(e.target.closest && e.target.closest("#alerts"))){ AL.open = false; paintAlerts(); } return; }
  const a = t.dataset.al;
  if (a === "toggle"){
    AL.open = !AL.open; AL.msg = "";
    // opening marks everything read, but keeps the previous boundary so the just-arrived
    // lines are still flagged "new" in this view
    if (AL.open){ AL.shownAgainst = AL.readTs; AL.readTs = Math.max(AL.readTs, newestTs(recentAlerts())); saveRead(); }
    paintAlerts();
  }
  else if (a === "read"){ markRead(); paintAlerts(); }
  else if (a === "go"){
    const id = t.dataset.goid, kind = t.dataset.gokind, strat = t.dataset.gostrat, sym = t.dataset.gosym;
    AL.open = false;
    if (kind === "refusal"){
      // a refused or skipped order: the Activity timeline, filtered to this strategy and market
      S.view = "activity";
      Object.assign(DV.ap, {type: "refused", strat: strat || "", mkt: sym || "", when: "all", from: "", to: ""});
      setPane("list"); writeHash(); paint();
    } else if ((kind === "trade" || kind === "close") && strat){
      // a fill or close: the live detail, with that market's row flagged
      DV.hilite = sym || "";
      S.view = "desk"; setPane("list"); paint();
      goDetail("live", strat, sym);
    } else {
      // an approval (or a signal): the strategy's own card
      if (id && byId(id)){ S.sel = id; openStrategy(id); setPane("list"); }
      writeHash(); paint();
    }
    paintAlerts();
  }
  else if (a === "desktop") toggleDesktop();
  else if (a === "sound"){ AL.sound = !AL.sound; AL.msg = ""; savePrefs(); if (AL.sound) chime(); paintAlerts(); }
  else if (a === "test") testAlert();
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && AL.open){ AL.open = false; paintAlerts(); const b = $("#alerts [data-al=toggle]"); if (b) b.focus(); }
});
document.addEventListener("pointerdown", unlockAudio, true);
document.addEventListener("keydown", unlockAudio, true);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden){ AL.unread = 0; paintTitle(); paintAlerts(); }
});
