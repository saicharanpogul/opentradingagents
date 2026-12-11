/* The connection cards, rendered for real and checked.
 *
 * A card is the page's only statement of whether an exchange spends real money, so the
 * LIVE / TESTNET line and the loss floor are worth a check that fails if they drift. The
 * two renderers are lifted out of trading.js rather than imported: importing the module
 * graph boots the whole app (app.js does, at import time), and the two functions need
 * nothing from it but eight small helpers.
 */
import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import {dirname, join} from "node:path";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..", "dashboard", "static", "trading.js");
const src = readFileSync(SRC, "utf8");

function lift(name){
  const at = src.indexOf(`export function ${name}(`);
  if (at < 0) throw new Error(`${name} is no longer in trading.js`);
  let depth = 0;
  for (let j = src.indexOf("{", at); j < src.length; j++){
    if (src[j] === "{") depth++;
    else if (src[j] === "}" && !--depth) return src.slice(at + "export ".length, j + 1);
  }
  throw new Error(`${name} never closes`);
}

/* the real ones, from util.js / state.js / trading.js */
const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const isNum = v => typeof v === "number" && isFinite(v);
const fmtUsd = v => "$" + Number(v).toLocaleString("en-US", {maximumFractionDigits: 0});
const fmtDay = ms => new Date(ms).toDateString();
const tsMs = v => v * 1000;
const exName = c => c.exchange || c.adapter || c.name;
const isLive = c => !!c && c.testnet === false;
const T = {connBusy: {}, connMsg: {}, formMsg: null};

const VENUES = JSON.parse(/VENUES = (\[[\s\S]*?\n\];)/.exec(src)[1].slice(0, -1)
  .replace(/(\w+):/g, '"$1":').replace(/,(\s*[\]}])/g, "$1"));
const venueOf = c => VENUES.find(v => v.exchange === (c.exchange || c.adapter) && v.testnet === !!c.testnet && (v.dex || "") === (c.dex || ""));
const {connRowHTML, connectionsHTML, canDoHTML, brokerRowHTML} = new Function(
  "esc", "isNum", "fmtUsd", "fmtDay", "tsMs", "exName", "isLive", "T", "venueOf", "VENUES",
  `${lift("connRowHTML")}\n${lift("canDoHTML")}\n${lift("brokerRowHTML")}\n${lift("connectionsHTML")}\nreturn {connRowHTML, connectionsHTML, canDoHTML, brokerRowHTML};`
)(esc, isNum, fmtUsd, fmtDay, tsMs, exName, isLive, T, venueOf, VENUES);
const connCardHTML = connRowHTML;

const tr = {keys_stored_in: "the macOS keychain", limits: {max_total_loss_usd: 50}};
const real = {name: "binance-live", exchange: "binanceusdm", kind: "ccxt", testnet: false, leverage: 25, margin_mode: "cross", added_at: 1765000000, baseline_equity: 1240.5};
const paper = {name: "fortell-eval", exchange: "fortell", kind: "fortell", testnet: true, leverage: 1, margin_mode: "isolated", added_at: 1765400000};
const local = {name: "my-adapter", kind: "local", adapter: "my-adapter", testnet: false};

const fail = [];
const ok = (cond, what) => cond ? console.log(`ok  ${what}`) : fail.push(what);

/* An unclosed tag swallows the rest of the card, and innerHTML does it silently. */
function balanced(html){
  const stack = [], VOID = new Set(["br", "hr", "img", "input", "meta", "link"]);
  for (const [, close, tag] of html.matchAll(/<(\/?)([a-zA-Z][\w-]*)\b[^>]*?>/g)){
    if (VOID.has(tag.toLowerCase())) continue;
    if (close){ if (stack.pop() !== tag) return false; }
    else stack.push(tag);
  }
  return !stack.length;
}
ok(balanced(connectionsHTML([], tr)), "the empty state's tags balance");
ok(balanced(connectionsHTML([real, paper], tr)), "two cards' tags balance");
ok(balanced(connCardHTML(local, {limits: {}})), "a row with no loss floor balances");

/* real money must never be mistakable for practice money */
ok(connCardHTML(real, tr).includes("LIVE"), "a live connection says LIVE");
ok(!connCardHTML(real, tr).includes("TESTNET"), "a live connection never also says TESTNET");
ok(connCardHTML(paper, tr).includes("Paper"), "a practice connection says Paper");
ok(!connCardHTML(paper, tr).includes("LIVE"), "a practice connection never says LIVE");
ok(connCardHTML(local, tr).includes("LIVE"), "a local adapter counts as real money");

/* the floor is the one limit nobody should leave unset, so its absence has to show */
ok(connCardHTML(real, tr).includes("$50"), "the loss floor is on the row");
ok(/no loss floor/.test(connCardHTML(real, {limits: {}})), "an unset floor is called out");
ok(VENUES.length === 7 && VENUES.every(v => /^(fortell|binanceusdm|hyperliquid)$/.test(v.exchange)),
   "only Fortell, Binance and Hyperliquid (with trade.xyz) can be connected");
ok(canDoHTML().includes("Connect a broker"), "the page says Claude cannot connect a broker");

/* the empty state is the only thing that explains the page when nothing is connected */
ok(VENUES.every(v => connectionsHTML([], tr).includes(`data-v="${v.k}"`)),
   "with nothing connected, every broker is still offered");
ok((connectionsHTML([], tr).match(/data-tr="connect-venue"/g) || []).length === VENUES.length,
   "each broker row has its own Connect");
ok(connectionsHTML([real], tr).includes('data-tr="conn-remove"'), "a row offers Remove");
ok(!brokerRowHTML(VENUES.find(v => v.k === "binance-live"), [real], tr).includes("connect-venue"),
   "a broker you have connected stops offering Connect");
ok(brokerRowHTML(VENUES.find(v => v.k === "binance-demo"), [real], tr).includes("connect-venue"),
   "but the ones you have not still do");
ok(connectionsHTML([real], tr).includes("the macOS keychain"), "the page says where keys are kept");

T.connMsg = {"binance-live": {ok: false, text: "Invalid API key"}};
ok(connectionsHTML([real], tr).includes("Invalid API key"), "a failed Test shows its reason");
T.connMsg = {};

ok(!connCardHTML({...paper, name: '<img src=x onerror=alert(1)>'}, tr).includes("<img"),
   "a connection name cannot inject markup");

/* ---- the connect form, which is where real money gets switched on ---- */
const itip = () => "";
const trading = () => ({keys_stored_in: "macOS Keychain", local_adapters: []});
const ccxtState = () => ({installed: true});
const connsOf = [];
const formHTML = new Function("esc", "isNum", "T", "VENUES", "trading",
  `${lift("formHTML")}\nreturn formHTML;`)(esc, isNum, T, VENUES, trading);

T.form = {kind: "ccxt", exchange: "binanceusdm", testnet: true, leverage: "1", margin_mode: "isolated",
          api_key: "", secret: "", floor: "", name: "", adapter: "", adv: false};
const demo = formHTML();
ok(balanced(demo), "the demo form's tags balance");
ok(!/real money/i.test(demo), "a demo account is never called real money");
ok(demo.includes('data-ff="secret"'), "Binance asks for a secret");

T.form.testnet = false;
ok(balanced(formHTML()), "the live form's tags balance");
const live = VENUES.find(v => v.k === "binance-live");
ok(live && !live.testnet && /real money/i.test(live.say), "the live venue row says it spends real money");

T.form = {...T.form, kind: "fortell", exchange: "fortell", testnet: true};
const fortell = formHTML();
ok(!fortell.includes('data-ff="secret"'), "Fortell, which has one key, is not asked for a secret");
ok(/fortell\.finance/.test(fortell), "and is pointed at its own key page");

/* Hyperliquid signs with a wallet: the form must ask for what it really needs, by name */
T.form = {...T.form, kind: "ccxt", exchange: "hyperliquid", dex: "", testnet: true};
const hl = formHTML();
ok(hl.includes('data-ff="wallet_address"') && hl.includes('data-ff="private_key"'),
   "Hyperliquid asks for a wallet address and a private key");
ok(!hl.includes('data-ff="api_key"') && !hl.includes('data-ff="secret"'), "and not for an API key and secret");
ok(/API wallet/.test(hl) && /cannot withdraw/.test(hl), "and says the key must be an API wallet, which cannot withdraw");
ok(hl.includes("hyperliquid-testnet.xyz"), "a testnet connection points at the testnet's API wallet page");
T.form = {...T.form, dex: "xyz", testnet: false};
ok(formHTML().includes('data-ff="private_key"'), "trade.xyz is Hyperliquid too, so it asks the same");
ok(!formHTML().includes("hyperliquid-testnet.xyz"), "and a live one points at the live page");
const xyzLive = {name: "tradexyz-live", exchange: "hyperliquid", dex: "xyz", kind: "ccxt", testnet: false, leverage: 1};
const hlPaper = {name: "hyperliquid-testnet", exchange: "hyperliquid", kind: "ccxt", testnet: true, leverage: 1};
ok(venueOf(xyzLive).k === "tradexyz-live" && venueOf(hlPaper).k === "hyperliquid-testnet",
   "a trade.xyz connection is never mistaken for a plain Hyperliquid one");
ok(connCardHTML(xyzLive, tr).includes("LIVE") && connCardHTML(hlPaper, tr).includes("Paper"),
   "and its row says whether it spends real money");
ok(!brokerRowHTML(VENUES.find(v => v.k === "tradexyz-live"), [xyzLive], tr).includes("connect-venue") &&
   brokerRowHTML(VENUES.find(v => v.k === "hyperliquid-live"), [xyzLive], tr).includes("connect-venue"),
   "connecting trade.xyz leaves Hyperliquid's own perps still on offer");

T.form = {...T.form, kind: "ccxt", exchange: "binanceusdm", dex: "", testnet: true, floor: "", leverage: "25"};
ok(/wipes out the whole position/.test(formHTML()), "25x leverage spells out what it costs");
ok(/nobody should leave empty/.test(formHTML()), "an empty loss floor is pushed back on");

if (fail.length){
  console.error("\nFAILED:\n  " + fail.join("\n  "));
  process.exit(1);
}
