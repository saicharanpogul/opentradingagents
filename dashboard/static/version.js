/* What was tested is what trades (dashboard/versions.py): one quiet line on a running strategy's
   card and detail page when its files were edited since it started (or its saved copy cannot be
   used), a small difference view, and the switch, behind the page's own confirm dialog.
   Names, settings and code all come from files on disk: every one of them is escaped. */
import {esc} from "./util.js";
import {getJSON, post} from "./app.js";
import {D, deskLoad, deskSay} from "./desk.js";
import {loadState} from "./live.js";
import {askConfirm} from "./trading.js";

const ICON = '<svg viewBox="0 0 14 14" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M4 2.5v9M4 5.5c0 1.6 1.2 2.4 3 2.4h1.5"/><circle cx="4" cy="2.5" r="1.2"/><circle cx="4" cy="11.5" r="1.2"/><circle cx="10" cy="7.9" r="1.2"/></svg>';

function rowsOf(strategy, symbol, mode){
  const out = [];
  for (const r of D.deps || []){
    if (r.strategy !== strategy || (symbol && r.symbol !== symbol)) continue;
    if (mode !== "live" && r.paper) out.push(r.paper);
    if (mode !== "paper") for (const d of r.live || []) out.push(d);
  }
  return out.filter(d => d && d.version);
}
// The one thing worth saying, most important first; nothing when there is nothing to say.
function pick(rows){
  const rank = d => { const v = d.version; return v.problem ? 4 : v.edited ? 3 : v.follows_files ? 2 : v.origin === "upgrade" ? 1 : 0; };
  return rows.slice().sort((a, b) => rank(b) - rank(a)).find(d => rank(d) > 0) || null;
}
function word(v){
  if (v.problem) return ["Opens nothing: its saved copy cannot be used", "down"];
  if (v.edited && v.follows_files) return ["Edited, and runs the edits (lock off)", "warn"];
  if (v.edited) return ["Edited since it started", "warn"];
  if (v.follows_files) return ["Follows its files (lock off)", "mut"];
  return [`Locked on ${day(v.locked_at)}, not known if tested`, "mut"];
}
function day(ts){ return ts ? new Date(ts * 1000).toISOString().slice(0, 10) : "an unknown date"; }
const TESTED = {passed: "passed", failed: "failed", not_backtested: "not backtested", other_market: "only on another market", unknown: "not known"};
function tested(t){ return t ? TESTED[t.state] || t.state : "not known"; }
function changed(v){
  const c = v.changes || {}, s = (c.settings || []).length, code = (c.code || []).reduce((a, x) => a + (x.added || 0) + (x.removed || 0), 0);
  return [s ? `${s} setting${s === 1 ? "" : "s"}` : "", (c.code || []).length ? `${code} code line${code === 1 ? "" : "s"}` : ""].filter(Boolean).join(", ");
}
// A short structured hover: what runs, what the files are now, what this exact version was tested as.
function tip(d){
  const v = d.version, where = d.mode === "live" ? `live on ${d.venue}` : "paper";
  return [`${where}: runs ${v.short || "n/a"}${v.locked_at ? ", locked " + day(v.locked_at) : ""}`,
          `This version: ${tested(v.tested)}`,
          v.edited ? `Files now: ${v.current_short} (${changed(v) || "changed"})` : "",
          v.edited ? `Edited version: ${tested(v.edited_tested)}` : "",
          (v.older_positions || []).length ? `Open position keeps ${v.older_positions.map(p => p.short).join(", ")}` : ""]
    .filter(Boolean).join("\n");
}

/** The line on a card or a detail page. ``mode``: "paper", "live" or "" (either). */
export function versionLine(strategy, symbol, mode){
  const d = pick(rowsOf(strategy, symbol, mode));
  if (!d) return "";
  const [w, tone] = word(d.version);
  const act = d.version.edited || d.version.problem ? `<span class="nc-n">see what changed</span>` : "";
  return `<div class="nc-line nc-${tone} vl-line" role="button" tabindex="0" data-vl="${esc(d.mode)}|${esc(strategy)}|${esc(d.symbol || symbol || "")}|${esc(d.venue || "")}" title="${esc(tip(d))}">${ICON}<span>${esc(w)}</span>${act}</div>`;
}

const val = v => typeof v === "string" ? v : JSON.stringify(v);
export function diffHTML(res){
  const v = res.version || {}, c = res.changes;
  const kv = [["Runs", `${v.short || "n/a"}${v.locked_at ? " · locked " + day(v.locked_at) : ""}`],
              ["Tested", tested(v.tested)],
              v.edited ? ["Files now", `${v.current_short}${changed(v) ? " · " + changed(v) : ""}`] : null,
              v.edited ? ["Edit tested", tested(v.edited_tested)] : null,
              v.problem ? ["Problem", `${v.problem}: opens no new trades`] : null,
              v.origin === "upgrade" ? ["Note", "locked at the upgrade, not known if this is what was tested"] : null]
    .filter(Boolean).map(([k, x]) => `<span class="tip-k">${esc(k)}</span><span class="tip-v">${esc(x)}</span>`).join("");
  const head = `<div class="vl-kv">${kv}</div>` + (!c && !v.edited ? `<p class="vl-p">${esc(res.says || "")}</p>` : "");
  if (!c) return head;
  const sets = (c.settings || []).length ? `<table class="vl-set"><thead><tr><th>Setting</th><th class="num">Runs now</th><th class="num">In the files</th></tr></thead><tbody>${
    c.settings.map(x => `<tr><td>${esc(x.setting)}</td><td class="num">${esc(val(x.old))}</td><td class="num">${esc(val(x.new))}</td></tr>`).join("")}</tbody></table>` : "";
  const code = (c.code || []).map(f => `<div class="vl-file"><b>${esc(f.file)}</b> <span class="mut">${esc(f.status)}</span> <span class="up">+${f.added}</span> <span class="down">-${f.removed}</span></div>
    <pre class="vl-diff">${(f.diff || []).filter(l => !l.startsWith("+++") && !l.startsWith("---")).map(l =>
      `<span class="${l.startsWith("+") ? "up" : l.startsWith("-") ? "down" : l.startsWith("@@") ? "mut" : ""}">${esc(l)}</span>`).join("\n")}${f.cut ? `\n<span class="mut">(cut short)</span>` : ""}</pre>`).join("");
  return head + `<div class="vl-scroll">${sets}${code}</div>`;
}

function after(res){ deskSay(res.says || "Switched."); return deskLoad().then(loadState); }

async function doSwitch(mode, strategy, symbol, venue, anyway){
  try {
    after(await post("/api/version/switch", {strategy, symbol, mode, venue: venue || null, ...(anyway ? {anyway: true} : {})}));
  } catch (err){
    const d = err.data || {};
    if (d.refused && d.can_anyway && !anyway){
      askConfirm({title: "Not checked for real money yet", danger: true, ok: "Switch anyway", cancel: "Keep the locked version",
        body: `<p>The edited version of <b>${esc(strategy)}</b> is missing:</p><ul class="vl-miss">${(d.missing || []).map(m => `<li>${esc(m.says)}</li>`).join("")}</ul>
          <p>If you switch now, real money trades rules nobody has checked. Open positions keep the version they opened under.</p>`,
        onOk: () => doSwitch(mode, strategy, symbol, venue, true)});
      return;
    }
    deskSay(err.message, true);
  }
}

export async function openVersion(mode, strategy, symbol, venue){
  let res;
  try {
    res = await getJSON(`/api/version?strategy=${encodeURIComponent(strategy)}&symbol=${encodeURIComponent(symbol)}&mode=${encodeURIComponent(mode)}${venue ? "&venue=" + encodeURIComponent(venue) : ""}`);
  } catch (e){ deskSay(e.message, true); return; }
  const v = res.version || {}, where = mode === "live" ? `live on ${venue}` : "paper";
  const canSwitch = !!(v.edited && !v.follows_files && v.folder === "ok");
  const what = mode === "live"
    ? "Switching checks this exact version the way going live does: its backtest, a ready paper record of it, and the news check if it has one. Open positions keep the version they opened under."
    : "Switching starts the paper record again from now, because the old one describes other rules. Its dates stay in the journal.";
  askConfirm({title: `${strategy} on ${where}`, danger: mode === "live",
    ok: canSwitch ? "Switch to the edit" : "Close", cancel: canSwitch ? "Keep it locked" : "Close",
    body: `<div class="vl-view">${diffHTML(res)}${canSwitch ? `<p class="vl-p vl-what">${esc(what)}</p>` : ""}</div>`,
    onOk: canSwitch ? () => doSwitch(mode, strategy, symbol, venue, false) : null});
}

function fromEl(el){ const [mode, strategy, symbol, venue] = el.dataset.vl.split("|"); openVersion(mode, strategy, symbol, venue); }
// capture: the line sits inside a card that opens its detail on click; this click is the line's own
if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("click", e => {
  const el = e.target.closest && e.target.closest("[data-vl]");
  if (!el) return;
  e.preventDefault(); e.stopPropagation(); fromEl(el);
}, true);
if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("keydown", e => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const el = e.target.closest && e.target.closest("[data-vl]");
  if (!el) return;
  e.preventDefault(); e.stopPropagation(); fromEl(el);
}, true);
