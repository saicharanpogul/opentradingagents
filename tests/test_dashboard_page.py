"""The dashboard is ES modules with no build step, so nothing catches a typo before the
browser does. One syntax error stops that module and every button it wired goes dead.

Modules at least fail by name: an import that is not exported is an error naming the symbol
and the file, where the single script this replaced died silently in a paint frame.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "dashboard" / "dashboard.html"
STATIC = ROOT / "dashboard" / "static"
MODULES = sorted(STATIC.glob("*.js"))


def test_the_page_loads_one_module_and_nothing_inline():
    html = PAGE.read_text()
    assert '<script type="module" src="/static/app.js"></script>' in html
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>\s*\S", html), \
        "the page has inline script again; it belongs in a module"
    assert "<body" in html


@pytest.mark.skipif(not shutil.which("node"), reason="node is needed to parse the modules")
@pytest.mark.parametrize("mod", MODULES, ids=lambda p: p.name)
def test_each_module_parses(mod):
    r = subprocess.run(["node", "--check", str(mod)], capture_output=True, text=True)
    assert r.returncode == 0, f"{mod.name} does not parse:\n{r.stderr}"


def test_every_import_resolves_to_something_the_other_module_exports():
    """The reason for the split. A name that is not exported is an error at load, naming the
    symbol and the file -- not a dead frame with nothing in the log."""
    exports = _exports()
    problems = []
    for m in MODULES:
        for names, target in re.findall(r'^import \{([^}]*)\} from "\./([\w.]+)";', m.read_text(), re.M):
            for name in (n.strip() for n in names.split(",") if n.strip()):
                if name not in exports.get(target, set()):
                    problems.append(f"{m.name} imports {name} from {target}, which does not export it")
    assert not problems, "\n".join(problems)


def _exports():
    out = {}
    for m in MODULES:
        src = m.read_text()
        names = set(re.findall(r"^export (?:async function|function|class)\s+([A-Za-z_$][\w$]*)", src, re.M))
        # "export const a = 1, b = 2;" declares both
        for line in re.findall(r"^export (?:const|let|var)\s+(.*)$", src, re.M):
            names.update(re.findall(r"(?:^|,)\s*([A-Za-z_$][\w$]*)\s*=", line))
        out[m.name] = names
    return out


def _code_only(src: str) -> str:
    """Drop comments, so a name mentioned in prose does not count as a use. Strings stay:
    the bug this guards against was a call inside a template literal's ${...}."""
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
    return re.sub(r"(^|[^:\\])//[^\n]*", r"\1", src, flags=re.M)


def test_every_shared_name_a_module_uses_is_imported_there():
    """Splitting one script into modules left three helpers used where they were no longer
    in scope: actCls in the signal feed and the activity table, esc and cls in state.js.
    Each is a ReferenceError at render time. The first blanked the whole Desk as soon as
    any signal had been logged; the second blanked Connections -> Overview. Nothing in the
    suite saw it, because the render harness inlines every module into one scope.

    So: a name another module exports, used here, must be imported or declared here."""
    exports = _exports()
    owner = {}
    for mod, names in exports.items():
        for name in names:
            owner.setdefault(name, mod)
    problems = []
    for m in MODULES:
        src = m.read_text()
        imported = set()
        for names in re.findall(r"^import \{([^}]*)\} from", src, re.M):
            imported.update(n.strip().split(" as ")[-1] for n in names.split(",") if n.strip())
        local = set(re.findall(r"\b(?:const|let|var|function|class)\s+([A-Za-z_$][\w$]*)", src))
        # parameters, so a callback argument that shadows an export is not reported
        for params in re.findall(r"\(([^()]*)\)\s*=>|function\s*[\w$]*\s*\(([^()]*)\)", src):
            for p in ",".join(params).split(","):
                p = p.strip().split("=")[0].strip().lstrip(".")
                if re.fullmatch(r"[A-Za-z_$][\w$]*", p):
                    local.add(p)
        local.update(re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*=>", src))
        code = re.sub(r"^import .*$", "", _code_only(src), flags=re.M)
        for name, mod in owner.items():
            if mod == m.name or name in imported or name in local or name in exports[m.name]:
                continue
            if re.search(rf"(?<![\w$.]){re.escape(name)}\s*\(", code):
                problems.append(f"{m.name} calls {name}() but does not import it from {mod}")
    assert not problems, "\n".join(sorted(problems))


def test_nothing_imports_a_module_that_is_not_there():
    missing = []
    for m in MODULES:
        for target in re.findall(r'from "\./([\w.]+)";', m.read_text()):
            if not (STATIC / target).exists():
                missing.append(f"{m.name} imports {target}, which does not exist")
    assert not missing, "\n".join(missing)


def test_no_two_rules_claim_the_same_selector():
    """Four bugs came from this. A new view reuses a class the old page already had -- .seg,
    .foot, .chips, .safe -- and both rules apply: a ring inside a ring, a legal footer's
    border on every card, 16px of padding around a chip row, a warning border on a
    reassurance box. None of it errors anywhere.

    Anything genuinely shared is listed here on purpose, so adding to the list is a decision
    rather than an accident."""
    import re
    from collections import Counter
    SHARED = {".row .sym"}
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    selectors = [x.strip() for x in re.findall(r"^([.#][\w.#\s,>:\[\]=-]*?)\{", css, re.M)]
    clashes = sorted(s for s, n in Counter(selectors).items() if n > 1 and s not in SHARED)
    assert not clashes, "defined twice, and both apply:\n  " + "\n  ".join(clashes)


def test_no_new_view_borrows_a_class_the_old_page_owns():
    """The fifth collision, and the one the duplicate-selector test cannot see: `.in` and
    `.indcard .in` are two different selectors, each defined once, and both apply.

    `.in` is the Connections form's input -- 28px tall, bordered, capped at 320px. The
    Library's card used it for its text block, so the text was capped at 320px inside a
    wider card, with a border around it, while the thumbnail above ran the full width. It
    read as the image overflowing the card. `.lv` leaked the other way: the Desk's live row
    is a grid with padding and a border, and the signal feed uses `.lv` for its stop and
    target line.

    Only unscoped rules leak -- `.bad` inside `.dbtn.bad` cannot reach anything else -- so
    that is what this looks for.

    Shared-on-purpose classes are the exception: Connections was redrawn in the Desk's
    vocabulary, and the connect form borrows the profile's money field rather than growing a
    second one. The same control looking the same on both pages is the point, not a leak.
    """
    SHARED_ON_PURPOSE = {"dcard", "dhead", "dbody", "dbtn", "dtag", "dnote", "dempty", "guard",
                         "hero", "lead", "steps3", "jar", "money"}
    import re
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))

    def classes(name):
        out = set()
        for attr in re.findall(r'class="([^"${}]*)"', (STATIC / name).read_text()):
            out.update(c for c in attr.split() if c)
        return out

    def leaks(cls):
        """True when some rule selects this class with no ancestor to hold it in."""
        return bool(re.search(r"(?m)^\.%s(?:[:.\[][^\s,{]*)?\s*[,{]" % re.escape(cls), css))

    old = classes("trading.js") | classes("feed.js") | classes("alerts.js")
    new = {}
    for view in ("desk.js", "library.js", "profile.js"):
        for c in sorted(classes(view) & old - SHARED_ON_PURPOSE):
            if leaks(c):
                new.setdefault(c, []).append(view)
    assert not new, "classes the older page already owns, with a rule that reaches them:\n  " + \
        "\n  ".join(f".{c} -- also used by {', '.join(v)}" for c, v in new.items())


@pytest.mark.skipif(not shutil.which("node"), reason="node is needed to run the function")
def test_the_brand_header_status_follows_the_connection(tmp_path):
    """Round 6 item 1: the sidebar's "Live data / Streaming N markets" card is removed. The brand
    header status line (#brandStat) now carries the live state, so it still follows the connection
    instead of freezing. paintSideState must not depend on the removed #sideState/#sideTitle/#sideDot
    elements, and nothing may reference the removed session card any more."""
    import json
    src = (STATIC / "feed.js").read_text()
    fn = re.search(r"^function claudeShort\(.*?^export function paintSideState\(.*?^\}",
                   src, re.S | re.M).group(0).replace("export ", "")
    harness = r"""
let verHTML = "", statHTML = "";
const brandVer = {get innerHTML(){return verHTML;}, set innerHTML(v){verHTML=v;}, _h:null};
const brandStat = {get innerHTML(){return statHTML;}, set innerHTML(v){statHTML=v;}, _h:null};
const els = {"#brandVer": brandVer, "#brandStat": brandStat};   // the removed card's ids are gone
const $ = q => els[q];
const S = {data: {version: "0.1.0"}, lastMsg: 0};
const esc = x => String(x == null ? "" : x);
const isNum = v => typeof v === "number" && isFinite(v);
const fmtUsd = (v, d = 2) => "$" + Number(v).toFixed(d);
const fmtClock = () => "";
%s
const out = [];
for (const [s, txt, n] of [["wait", "Connecting…", 0], ["live", "Live", 3], ["idle", "Connected", 0]]) {
  paintSideState(s, txt, n);
  out.push([s, statHTML]);
}
console.log(JSON.stringify(out));
""" % fn
    f = tmp_path / "side.js"
    f.write_text(harness)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    by_state = {s: html for s, html in json.loads(r.stdout)}
    # the live state marks the dot live and shows its word; other states show their word, no nv-live
    assert "nv-live" in by_state["live"] and "Live" in by_state["live"]
    assert "nv-live" not in by_state["wait"] and "Connecting" in by_state["wait"]
    assert "nv-live" not in by_state["idle"] and "Connected" in by_state["idle"]
    # the removed session card and its elements are gone from the feed code
    assert "session-card" not in src and "#sideState" not in src and "#sideTitle" not in src
    assert "paintSideState(s, txt" in src, "paintClock no longer feeds the brand header"


def test_the_sidebar_no_longer_shows_per_venue_account_cards(tmp_path):
    """Round 4 item 12: the sidebar's per-connection account mini-cards are removed (the Overview
    account card carries value, P&L, room and open trades now). With a connection, paintSideState
    renders only the plain live-data status, never a venue card."""
    import json
    src = (STATIC / "feed.js").read_text()
    fn = re.search(r"^function claudeShort\(.*?^export function paintSideState\(.*?^\}",
                   src, re.S | re.M).group(0).replace("export ", "")
    harness = r"""
let stateHTML = "";
const sideState = {get innerHTML(){return stateHTML;}, set innerHTML(v){stateHTML=v;}, _h:null,
                   textContent:"", closest:()=>({classList:{add(){}, remove(){}}})};
const els = {"#sideDot":{dataset:{s:"wait"}}, "#sideState": sideState, "#sideTitle":{textContent:"Live data"}};
const $ = q => els[q];
const esc = x => String(x==null?"":x);
const isNum = v => typeof v==="number" && isFinite(v);
const fmtUsd = (v,d=2)=> (v<0?"-$":"$")+Math.abs(Number(v)).toFixed(d);
const venueOf = c => ({k:c.kind, mark:"FT", brandName:"Fortell"});
const stakesTag = c => c.kind==="fortell"?{word:"Evaluation",cls:"t-eval"}:{word:"Real money",cls:"t-real"};
const accountLabel = c => "Fortell · $100 Eval";
const exName = c => c.name;
const markHTML = (k,t)=>'<span class="cmark">'+esc(t)+'</span>';
const S = {data:{trading:{connections:[{name:"fortell-eval",kind:"fortell"}], limits:{max_total_loss_usd:5.5},
  positions:[{connection:"fortell-eval", live:{unrealized_pnl:0.71}}],
  journal:[{event:"closed", pnl:-3.82, connection:"fortell-eval"},
           {source:"claude", event:"trade_settings", symbol:"ONDOUSDT", mode:"auto", connection:"fortell-eval"}]},
  deployments:[]}};
%s
paintSideState("live","Live",3);
console.log(stateHTML);
""" % fn
    f = tmp_path / "venue.js"
    f.write_text(harness)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "vcard" not in out                                      # no per-venue account card in the sidebar
    assert "room left" not in out and "in a trade" not in out      # those numbers live on the Overview card now
    assert 'class="vc-ns"' not in out and 'class="vc-nl"' not in out


def test_every_view_a_module_can_switch_to_exists_on_the_page():
    """Desk 2 removed the "active" view but three places still set S.view = "active": every
    <main> was then hidden and the user saw a blank page under the topbar."""
    html = PAGE.read_text()
    views = set(re.findall(r'<main[^>]*\bid="v-([\w-]+)"', html))
    # Overview and Desk are two nav pages that share the #v-desk container (item 3), so "overview"
    # is covered even though there is no separate <main id="v-overview">.
    if "desk" in views:
        views.add("overview")
    used = set(re.findall(r'data-view="([\w-]+)"', html))
    for m in MODULES:
        src = m.read_text()
        used.update(re.findall(r'S\.view\s*=\s*"([\w-]+)"', src))
        used.update(re.findall(r'data-view="([\w-]+)"', src))
    missing = sorted(used - views)
    assert not missing, f"views set in code with no <main id=v-...> on the page: {missing}"


def test_module_urls_change_when_a_module_changes():
    """no-store should be enough, and was not in practice: a stale module left the Desk
    showing the empty-desk hero to somebody with strategies, and "have you reloaded?" is not
    a thing a user should ever have to answer. Every relative import carries the newest
    module's stamp, so one edited file changes the URL of everything that reaches it."""
    from dashboard import dashboard as dash
    stamp = dash._static_stamp()
    assert stamp.isdigit() and int(stamp) > 0
    stamped = dash._stamp_imports((STATIC / "app.js").read_text()).decode()
    imports = re.findall(r'from "(\./[^"]+)"', stamped)
    assert imports, "app.js imports nothing"
    assert all(f"?v={stamp}" in i for i in imports), imports
    # and the page's own entry point, which is the one nothing else can stamp
    page = PAGE.read_text()
    assert 'src="/static/app.js"' in page   # stamped when served, plain on disk


@pytest.mark.skipif(not shutil.which("node"), reason="node is needed to render the modules")
def test_the_connection_cards_render():
    """Parsing proves nothing about what a card SAYS. A connection card is the only place
    the page states whether an exchange spends real money, so that line and the loss floor
    get rendered and read back. The script lifts the two renderers out of trading.js."""
    r = subprocess.run(["node", str(ROOT / "tests" / "connections_render.mjs")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_kill_switch_stays_reachable_over_the_first_run_overlay():
    """Item 5: the first-run overlay used to cover the kill switch with no way out. The overlay now
    carries its own stop slot (#frKill, mirrored by paintBar), and the confirm dialog sits above the
    overlay, so the one control that stops trading is always reachable."""
    page = PAGE.read_text()
    # the stop slot lives inside the #firstrun overlay
    fr = page[page.index('id="firstrun"'):]
    assert 'id="frKill"' in fr[:400], "the overlay has no stop slot"
    # paintBar fills that slot with the same stop button as the top bar
    trading = (STATIC / "trading.js").read_text()
    assert '$("#frKill")' in trading and "frk" in trading
    # the confirm dialog must stack ABOVE the overlay, or the stop's confirmation would be hidden,
    # but ONLY while the overlay is open: raising the base .modal globally would bury toasts.
    fr_z = int(re.search(r"\.firstrun\{[^}]*z-index:(\d+)", page).group(1))
    base_modal_z = int(re.search(r"\.modal\{[^}]*z-index:(\d+)", page).group(1))
    open_modal_z = int(re.search(r"body\.fr-open \.modal\{[^}]*z-index:(\d+)", page).group(1))
    assert open_modal_z > fr_z, f"confirm dialog z-index {open_modal_z} is not above the overlay {fr_z}"
    assert base_modal_z <= fr_z, "the base .modal z-index should only be raised while the overlay is open"


def test_the_first_run_overlay_opens_when_a_question_is_missing_unless_set_up():
    """Gating on "nothing answered yet" would be wrong. A genuine new user answers
    experience/trader type/capital in the chat first, so only the chat-unanswerable loss floor is
    still missing by the time the desk loads, and that gate would never show them the wizard. The
    gate opens whenever a question is missing UNLESS the user is clearly set up (a
    connection exists or a position is open); set-up users keep the Profile nudge instead."""
    onboard = (STATIC / "onboard.js").read_text()
    # the old "only when nothing is answered" gate is gone
    assert "missing.length === questions.length" not in onboard
    # the decision is a pure, testable function and the gate reads a connection/position
    assert "export function shouldOpenFirstRun(" in onboard
    assert "conns().length" in onboard and "positions().length" in onboard
    assert "clearlySetUp()" in onboard


@pytest.mark.skipif(not shutil.which("node"), reason="node is needed to run the gate")
def test_the_first_run_gate_logic_both_ways():
    """The lifted gate opens for a new user with a missing question and no setup,
    and stays shut for a set-up user with the same missing question."""
    r = subprocess.run(["node", str(ROOT / "tests" / "onboard_gate.mjs")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "ok" in r.stdout


def test_no_em_dash_anywhere_on_the_branch():
    """Em dashes (U+2014) were swept from the dashboard UI and must not creep back: they read
    as a stylistic tell, and the design uses a comma, a colon, a period or " · " instead.
    An empty value is a plain word or an empty cell, never a dash. Scoped to the UI this PR
    owns (dashboard.html and dashboard/static); the backend and skills text are out of scope."""
    targets = []
    targets += sorted((ROOT / "dashboard" / "static").rglob("*.js"))
    targets += sorted((ROOT / "dashboard" / "static").rglob("*.css"))
    targets += sorted((ROOT / "dashboard").glob("*.html"))
    offenders = []
    for f in targets:
        if not f.exists():
            continue
        text = f.read_text(encoding="utf-8")
        if "\u2014" in text:
            lines = [i + 1 for i, ln in enumerate(text.splitlines()) if "\u2014" in ln]
            offenders.append(f"{f.relative_to(ROOT)}:{lines}")
    assert not offenders, "em dash (U+2014) found; use a comma, colon, period or ' · ':\n  " + "\n  ".join(offenders)


def test_v3_details_open_in_a_clean_frame():
    """A Backtest or Paper card lands on the new detail page in a clean v3 frame (its own Desk back
    link). The classic step view is unreachable: paintDesk no longer gates on classicOn, never renders
    the step strip, and shows the detail directly."""
    src = (STATIC / "desk.js").read_text()
    assert "classicOn" not in src                                        # the classic gating is gone
    assert '<div class="d3-detwrap">${detailHTML()}</div>' in src        # detail in the clean v3 frame
    # paintDesk never renders the classic step strip or the view toggle any more
    paint = re.search(r"export function paintDesk.*?\n\}", src, re.S).group(0)
    assert "deskStrip" not in paint and "deskViewToggle" not in paint and "stepDescribe" not in paint


def test_equity_chart_band_label_sits_at_the_top_not_over_the_axis():
    """The out-of-sample band label (untuned from ...) is anchored near the top of the band so it
    does not collide with the x-axis date labels or the start line at the bottom."""
    src = (STATIC / "detail.js").read_text()
    m = re.search(r"opt\.bandSay \? `<text[^`]*?`", src, re.S)
    assert m, "no band label render"
    label = m.group(0)
    assert "pad.t +" in label and "h - pad.b" not in label


def test_venue_logos_have_no_tile_behind_them():
    """A real venue logo renders on its own; the surface tile and border stay only for the
    two-letter text fallback used when a venue has no logo image."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    m = re.search(r"\.cmark:has\(\.cmark-logo\)\{([^}]*)\}", css)
    assert m, "no de-boxing rule for logo marks"
    rule = m.group(1)
    assert "background:none" in rule and "border:0" in rule
    # the logo image itself no longer paints its own surface background
    assert re.search(r"\.cmark \.cmark-logo\{[^}]*background:none", css)


def test_stage_cards_equal_height_footer_pinned_and_responsive_columns():
    """Round 9: cards are equal height WITHIN a row (grid-auto-rows:auto, grid items stretch), not to
    the whole grid's tallest, so a short card no longer gaps to a far-off card. The sparkline and the
    footer line after it stay pinned to the bottom (hchart margin-top:auto). The grid is responsive
    (auto-fill minmax)."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    grid = re.search(r"\.d3-ggrid\{([^}]*)\}", css)
    assert grid and "grid-auto-rows:auto" in grid.group(1) and "grid-auto-rows:1fr" not in grid.group(1)
    assert "auto-fill" in grid.group(1) and "minmax(330px" in grid.group(1)   # 3/2/1 columns by width
    assert ".d3-gcard .hchart{margin-top:auto" in css                         # sparkline + footer pinned to the bottom
    # the live card keeps a long error to one calm line but carries the full text on hover
    assert 'class="gsub" title="${esc(sub)}"' in (STATIC / "desk-v3.js").read_text()


def test_account_headline_stats_never_collide():
    """The account card's four headline numbers (account value, P&L, open P&L, room) must never
    touch, even with a five-digit balance on a narrow card. The columns are minmax(0,1fr) so a long
    value cannot push a neighbour or overrun its own cell, and the row drops to 2x2 by a CONTAINER
    query keyed to the card's own width (the card width tracks the page layout, not the viewport, so
    a viewport media query would not catch it). The card is a size container for that query to read."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    hero = re.search(r"\.d3-hero\{([^}]*)\}", css)
    assert hero and "container-type:inline-size" in hero.group(1)          # the card is a query container
    nums = re.search(r"\.d3-nums\{([^}]*)\}", css)
    assert nums and "minmax(0,1fr)" in nums.group(1)                       # cells share equally, never overrun
    assert "repeat(4,1fr)" not in nums.group(1)                            # the old non-shrinking grid is gone
    # a container query (not a viewport media query) drops the row to two columns on a narrow card
    cq = re.search(r"@container[^{]*\{\s*\.d3-nums\{([^}]*2,\s*minmax\(0,1fr\)[^}]*)\}", css)
    assert cq, "the account stats row must drop to 2x2 via an @container query when the card is narrow"


def test_profile_page_renders_on_the_upstream_backend(api):
    """The Your profile page reads /api/profile, which the upstream dashboard serves from
    state.onboarding(). The page renders on the upstream backend (this is NOT a missing endpoint):
    the response carries the onboarding shape the page needs, the interview questions, the saved
    answers and the still-missing list, so the page shows the interview and never a 'not found'."""
    status, body = api("/api/profile")
    assert status == 200
    assert isinstance(body, dict)
    assert isinstance(body.get("questions"), list) and body["questions"]   # the interview renders
    assert "answers" in body and "missing" in body                         # saved + still-missing


def test_positions_card_has_no_venue_dropdown_of_its_own():
    """Item 2 (corrected): the Open positions card and modal no longer carry their own venue tabs or
    a "+N" dropdown. The single global venue selector is the only one; the positions follow it."""
    src = (STATIC / "desk-v3.js").read_text()
    assert "function venueSelector" not in src and 'class="pp-vsel"' not in src
    assert 'class="pp-mi' not in src and "data-posvenue=" not in src


def test_phone_more_menu_reaches_agents_and_profile():
    """Review step 4 (Chrome): on a phone the bottom bar is five tabs plus a 'More' sheet so Activity,
    Library, Agents and Profile stay reachable at 360, instead of Agents/Profile being hidden with no
    way back."""
    html = PAGE.read_text()
    assert "data-more" in html and 'id="moreSheet"' in html
    sheet = html[html.index('id="moreSheet"'):html.index("</div>", html.index('id="moreSheet"'))]
    assert 'data-goto="agents"' in sheet and 'data-view="profile"' in sheet   # both reachable
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S))
    assert ".side .nav button.nav-more{display:none}" in css                  # desktop keeps the full rail (hidden with the right specificity)
    assert "body.more-open .more-sheet{display:flex}" in css                  # the sheet opens on a tap
    app = (STATIC / "app.js").read_text()
    assert "more-open" in app and "data-more" in app                          # the toggle is wired


def test_activity_badge_is_approvals_only_and_bell_is_the_unread_counter():
    """Review step 4 (Chrome): the Activity nav badge and the bell no longer show the same unread with
    different caps. The bell keeps the unread count; the Activity badge carries only the actionable
    'N waiting' approvals count."""
    desk = (STATIC / "desk.js").read_text()
    assert "pendingApprovals().length" in desk and 'class="nv-wait"' in desk and "waiting" in desk
    m = re.search(r'setNavCount\("n-activity".*', desk)
    assert m and "unread ? String(unread)" not in m.group(0)                  # no duplicated unread number
    al = (STATIC / "alerts.js").read_text()
    assert "albadge" in al and "unreadCount" in al                            # the bell is the unread counter


def test_the_topbar_ticker_is_gone():
    """Review step 4 (Chrome): the scrolling topbar ticker was truncated, unlabelled, duplicated the
    data on every page and was already hidden on mobile, so it is cut. No marquee element, no ticker
    CSS, and no marquee code in feed.js."""
    html = PAGE.read_text()
    assert 'id="marquee"' not in html and "topmarq" not in html
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S))
    assert ".tm-half" not in css and ".tm-track" not in css
    feed = (STATIC / "feed.js").read_text()
    assert "paintMarquee" not in feed and "mqPositions" not in feed and "mqRunning" not in feed


def test_the_chart_crosshair_is_wired():
    """The crosshair follows the mouse over any .chart and steps with the arrow keys, reading data
    the SVG already carries (no fetch)."""
    desk = (STATIC / "desk.js").read_text()
    assert "function cxShow" in desk and 'closest("svg.chart")' in desk
    assert "ArrowRight" in desk and "ArrowLeft" in desk      # keyboard stepping
    assert "fmtDT" in desk                                   # the tooltip's date/time


def test_notifications_route_to_their_source():
    """Clicking a notification goes to its source: a refusal to the filtered Activity, a fill or
    close to the live detail (flagging the row), an approval to the strategy card."""
    al = (STATIC / "alerts.js").read_text()
    assert 'kind: "approval"' in al and 'kind: "signal"' in al
    assert '"refusal"' in al and '"close"' in al and '"trade"' in al
    assert 'DV.ap, {type: "refused"' in al          # refusal -> Activity filtered
    assert 'DV.hilite = sym' in al and 'goDetail("live"' in al   # trade/close -> live detail, flag row
    assert "data-gokind=" in al


def test_the_positions_table_can_scroll_sideways():
    """The positions table grows to its content and its wrapper scrolls horizontally, so no column
    (the Age) is clipped. On the Positions page the wrapper is .pos-tbl; the Full-view chart modal
    still uses .d3-modalbody."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert re.search(r"\.pm-table\{[^}]*width:auto;min-width:100%", css)
    assert re.search(r"\.pos-tbl\{[^}]*overflow-x:auto", css)
    assert re.search(r"\.d3-modalbody\{[^}]*overflow:auto", css)


def test_activity_glyph_circles_are_opaque_over_the_timeline_line():
    """The Activity timeline's vertical line runs behind the glyph circles; each coloured circle
    has an opaque page-colour base under its tint so the line stops at the circle."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    for t in ("signal", "fill", "refused", "risk", "claude"):
        assert re.search(rf"\.ap-ic\.{t}\{{[^}}]*linear-gradient[^}}]*var\(--bg\)", css), t


def test_alerts_panel_uses_type_glyphs_and_colours_the_key_word():
    """The alerts panel uses the same type glyphs as the Activity timeline and colours only the
    key word in each line; the plain title is kept for desktop notifications."""
    al = (STATIC / "alerts.js").read_text()
    assert "EV_GLYPH[g]" in al and 'class="al-ic ' in al          # a glyph circle, not a bare dot
    assert "function alKeyTitle" in al and 'class="ev-k ' in al   # only the key word is coloured
    assert 'data-gokind=' in al                                  # clicking still routes (item 26)
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".al-ic.refused" in css and ".al-ic{" in css


def test_header_pill_word_carries_the_state_not_a_pulsing_dot():
    """The status pill drops the pulsing dot; the word Live is green and pulses (reduced-motion
    honoured), other states keep their colour. A polled source with its socket down reads
    the pill reads just 'Live' (the "polled" detail lives in the hover), never 'Market feed retrying'."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".conn[data-s=live] #conn-text{color:var(--up);animation:livepulse" in css
    assert re.search(r"@media \(prefers-reduced-motion:reduce\)\{\.conn\[data-s=live\] #conn-text\{animation:none", css)
    assert ".conn .dot{" not in css                               # the dot rule is gone
    conn = PAGE.read_text()
    seg = conn[conn.index('id="conn"'):conn.index('id="conn"') + 220]
    assert 'class="dot"' not in seg                               # and no dot in the pill markup
    feed = (STATIC / "feed.js").read_text()
    assert "!streams.length && polled.length" in feed            # the polled-source branch reads Live
    assert "Polled source" in feed and '"Live (polled)"' not in feed  # "polled" is in the hover, not the pill


def test_stop_all_trading_confirm_shows_what_will_happen():
    """The Stop all trading button opens a themed confirmation that spells out what happens: how
    many open positions it closes and that pending approvals are skipped."""
    tr = (STATIC / "trading.js").read_text()
    m = re.search(r"export function confirmKill\(\)\{.*?\n\}", tr, re.S)
    assert m
    body = m.group(0)
    assert "positions().length" in body and "pendingApprovals().length" in body
    assert "open position" in body and "pending approval" in body
    assert 'class="cf-list"' in body
    assert 'a === "kill") return confirmKill()' in tr          # the header button routes here


def test_sidebar_nav_is_richer_with_live_badges():
    """The sidebar carries a brand status line (version, live/polled, last update), an Activity
    nav item with an unread count, live badges on the nav, and an accent bar on the active item."""
    html = PAGE.read_text()
    assert 'data-goto="activity"' in html and 'id="n-activity"' in html    # Activity nav item -> #activity
    assert 'id="brandStat"' in html                                        # brand status line
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S))
    assert ".side .nav button[aria-current=true]::before{" in css          # the active accent bar
    desk = (STATIC / "desk.js").read_text()
    assert "export function paintNav" in desk
    assert "positions().length" in desk and "unreadCount(recentAlerts())" in desk
    # the app version is exposed to the page so the brand line can show it
    assert '"version": __version__' in (ROOT / "dashboard" / "dashboard.py").read_text()


def test_backtest_detail_shows_the_running_banner():
    """The backtest detail page shows the strategy's running banner at the top (any market)."""
    det = (STATIC / "detail.js").read_text()
    assert "runningBannerFor(r.strategy)" in det
    desk = (STATIC / "desk-v3.js").read_text()
    assert "export function runningBannerFor" in desk and "loading prices" in desk


def test_desk_v3_has_a_mobile_pass():
    """Desk v3 works on phones: a fixed bottom tab bar, a 2x2 overview, a full-screen positions
    sheet, a 2x2 stage-tile grid (no sideways scroll), the position ticker hidden, the structured
    hover card dropped from layout, and a tap equivalent for the structured hovers."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert "@media (max-width:760px)" in css
    assert ".side{position:fixed;left:0;right:0;bottom:0;top:auto" in css   # bottom tab bar
    assert ".d3-nums{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))" in css   # 2x2 overview
    assert ".d3-modalbox{width:100%;height:100%" in css                    # full-screen modal sheet
    assert ".d3-pipe{display:grid;grid-template-columns:1fr 1fr" in css     # 2x2 stage-tile grid
    assert ".htip{display:none}" in css                                    # structured hover dropped from layout
    assert ".has-tip.tip-open>.htip" in css                                # tap-toggled hover card
    desk = (STATIC / "desk.js").read_text()
    assert "(hover: none)" in desk and "tip-open" in desk                  # the tap handler, touch only


def test_activity_date_range_is_a_themed_calendar_popover():
    """The date range uses a themed calendar popover (month nav, today marker, range highlight,
    Today and Clear), not native date inputs."""
    src = (STATIC / "desk-v3.js").read_text()
    for fn in ("function calGrid", "function calPopover", "function apTimeRow"):
        assert fn in src
    assert "data-calnav" in src and "data-calpick" in src and "data-caltoday" in src and "data-calclear" in src
    assert 'type="date"' not in src                              # no native date inputs
    desk = (STATIC / "desk.js").read_text()
    assert "function calClick" in desk and '.cal-d' in desk      # pick + keyboard handlers
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".cal-pop{" in css and ".cal-d.in{" in css and ".cal-d.sel{" in css and ".cal-d.today{" in css


def test_desk_shows_a_quiet_placeholder_while_loading_never_a_step_strip():
    """While the desk is still loading, paintDesk shows a quiet placeholder, never the (removed)
    classic step strip. The status word is not hidden on mobile."""
    desk = (STATIC / "desk.js").read_text()
    assert 'class="d3-loading"' in desk
    assert re.search(r"if \(!DET\.kind\)\{[^}]*d3-loading[^}]*return;", desk, re.S)
    assert "deskViewToggle" not in desk and "classicOn" not in desk   # no view toggle / classic gating
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert "#conn-text{display:none}" not in css                 # the status word stays visible on mobile


def test_connections_uses_brand_groups_with_the_overview_folded_in():
    """The Connections page is the brand-group structure: one group per brand, several accounts per
    venue, each connected account row carrying its overview (trading mode, loss floor, leverage, max
    risk, max open positions, size) and the Review/Test/Remove actions. Not the merged card grid, and
    no separate read-only overview section. An evaluation is never mislabelled as LIVE."""
    tr = (STATIC / "trading.js").read_text()
    assert "export function brandGroupHTML" in tr and "export function connRowHTML" in tr
    assert "export function venuesOverviewHTML" not in tr          # folded into the rows, no separate section
    m = re.search(r"export function connectionsHTML.*?\n\}", tr, re.S)
    assert m and "brandGroupHTML" in m.group(0) and 'class="vgrid"' not in m.group(0)
    # the account row carries only the account's own facts (Mode, Leverage, Size); the hard limits are
    # one global set, so they are shown once for the whole page, never repeated per account row
    row = re.search(r"export function connRowHTML.*?\n\}", tr, re.S).group(0)
    assert 'class="bk-grp"' in row and ">Account<" in row
    for field in ("Mode", "Leverage", "Size"):
        assert field in row, field
    for glob in ("Loss floor", "Max risk", "Max open positions"):
        assert glob not in row, glob                               # global limits are not per account
    assert "export function pageLimitsHTML" in tr                  # the one global-limits block
    assert "Loss floor" in m.group(0) or "pageLimitsHTML" in m.group(0)
    assert "1× (no borrowing)" in tr                               # leverage of 1 spelled out
    assert "checked BEFORE isLive" in tr                           # evaluation safety ordering (connCard, still present)


def test_desk_renders_without_waiting_on_slow_paper():
    """The Desk renders from stages/runs/deployments; /api/paper (which can take many seconds) is
    loaded separately with a timeout and a calm 'still loading' state, so one slow endpoint never
    blocks the whole Desk."""
    desk = (STATIC / "desk.js").read_text()
    m = re.search(r"Promise\.all\(\s*\n?\s*\[([^\]]*)\]", desk)
    assert m, "no core Promise.all in deskLoad"
    core = m.group(1)
    assert "/api/paper" not in core                               # paper is not in the blocking wait
    assert "/api/stages" in core and "/api/deployments" in core and "/api/runs" in core
    assert "async function loadPaper" in desk and "paperSlow" in desk
    dv = (STATIC / "desk-v3.js").read_text()
    assert "paperReady()" in dv and "still loading" in dv         # the calm loading state


def test_account_chart_keeps_the_structured_stats():
    """The account card keeps small labelled stats (worst case, room left, past floor), not a
    monospace/prose sentence like "Worst case -$4.04, $2.01 past your floor"."""
    src = (STATIC / "desk-v3.js").read_text()
    m = re.search(r"function equityPanel.*?\n\}", src, re.S)
    assert m
    body = m.group(0)
    assert 'class="rk2-stats' in body and 'class="rk2-st"' in body   # labelled stats
    assert '"worst case"' in body and '"loss floor"' in body and '"past floor"' in body
    assert "past your floor" not in body and "inside your" not in body  # no prose sentence


def test_mobile_positions_rows_do_not_collapse():
    """On a phone the positions panel is content-height, so its rows (flex:1 inside a bounded
    panel on desktop) do not collapse to zero height; they grow and the page scrolls."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".d3-pospanel{height:auto;max-height:none;overflow:visible}" in css
    assert ".d3-pospanel .pp-rows{flex:none;overflow:visible;max-height:none}" in css


def test_focus_ring_is_not_painted_on_the_root_or_layout_containers():
    """The accent focus outline is for real controls only. The root, layout containers and
    programmatic (tabindex=-1) focus targets are excluded, so a re-render that drops focus onto the
    body never draws a blue line down the window's left edge."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    m = re.search(r"([^\n{}]*:focus-visible[^\n{}]*)\{outline:none\}", css)
    assert m, "no rule clearing the outline on body/containers"
    sel = m.group(1)
    for s in ("html:focus-visible", "body:focus-visible", ".app:focus-visible", ".main:focus-visible", '[tabindex="-1"]:focus-visible'):
        assert s in sel, s


def test_positions_show_all_routes_to_the_positions_page_no_modal():
    """Item D: the overview positions card is a compact preview. "Show all" opens the Positions page
    on the Open positions tab instead of a body-level expand modal. The modal and its live-refresh
    machinery (positionsModal, repaintModalRows, DV.modal, closeModal) are gone; a data tick
    re-renders the overview panel and, when it is open, the Positions page in place."""
    desk = (STATIC / "desk.js").read_text()
    dv = (STATIC / "desk-v3.js").read_text()
    # the modal and its helpers are gone from both files
    assert "positionsModal(" not in dv and "repaintModalRows" not in dv
    assert "data-posexpand" not in dv
    assert "repaintModalRows" not in desk and "function closeModal" not in desk
    assert 'DV.modal === "positions"' not in desk
    # the overview card routes to the Positions page (Open positions tab)
    assert 'href="#positions/open"' in dv
    # a data tick re-renders the overview panel and the open Positions page
    assert "export function repaintPositions" in dv
    m = re.search(r"function repaintPositions\(\)\{(.*?)\n\}", dv, re.S)
    assert m and ".d3-pospanel" in m.group(1) and "paintPositions()" in m.group(1)
    # one global venue selector only: no per-card selector
    assert "repaintModalSelector" not in dv and "function venueSelector" not in dv
    assert "pm-hdsel" not in dv and "pp-vsel" not in dv
    # renderDeskV3 never embeds a positions modal
    m = re.search(r"function renderDeskV3\(\)\{(.*?)\n\}", dv, re.S)
    assert m and "positionsModal(" not in m.group(1)


def test_active_nav_accent_bar_anchors_to_its_button_not_the_sidebar():
    """The active nav button's ::before accent bar is position:absolute with left:0;top:9px;bottom:9px.
    The button must be position:relative so the bar sits on the button. A stray trailing position:static
    on the button let the bar anchor to the sticky .side and paint a full-height blue line down the
    window's left edge (the reported bug)."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    m = re.search(r"(?<![-\w])\.side \.nav button\{([^}]*)\}", css, re.S)
    assert m, "no .side .nav button base rule found"
    body = m.group(1)
    assert "position:relative" in body, "the active nav button must be position:relative"
    assert "position:static" not in body, "position:static lets the accent bar escape to .side"


def test_hover_cards_flip_below_when_there_is_no_room_above():
    """Hover cards open above the trigger by default; near the top of the viewport (the hero Open P&L
    stat) that clips them, so flipTip adds tip-down to open the card below instead."""
    desk = (STATIC / "desk.js").read_text()
    assert "function flipTip" in desk and 'classList.toggle("tip-down"' in desk
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".has-tip.tip-down>.htip" in css and "top:calc(100% + 9px)" in css


def test_open_risk_stats_have_their_own_styles():
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".rk2-stats{" in css and ".rk2-st{" in css and ".rk2-k{" in css and ".rk2-v{" in css


def test_account_card_shows_an_equity_pnl_chart():
    """Round 8: the account card shows a hand-rolled chart (no new deps). The Equity / P&L toggle is
    gone; it is one real account on two scales (value $ / P&L) with trade dots, or one % line per
    account in the All view, with a calm empty state, 1D/1W/1M/All ranges, and the loss floor drawn as
    a dashed labelled line. It follows the venue scope and the Real | Paper toggle."""
    dv = (STATIC / "desk-v3.js").read_text()
    for fn in ("function equityPanel", "function realEquity", "function paperEquity", "function hoverChart",
               "function eqSingleChart", "function eqMultiChart"):
        assert fn in dv, fn
    assert "function eqBody" not in dv                                         # the Equity/P&L body is gone
    panel = re.search(r"function equityPanel.*?\n\}", dv, re.S).group(0)
    assert "data-eqtab" not in panel and '["pnl", "P&L"]' not in panel        # no Equity | P&L toggle
    assert 'data-eqrange="${k}"' in panel
    for r in ('["1d", "1D"]', '["1w", "1W"]', '["1m", "1M"]', '["all", "All"]'):
        assert r in panel, r
    # the panel picks paper / single real / multi real; the Real|Paper toggle wires the paper chart
    assert "paperEquity()" in panel and "realEquity(pos)" in panel
    assert "eqSingleChart(" in panel and "eqMultiChart(" in panel
    assert "DV.heroMode" in dv and "equityPanel({value: pt.value}, pos, true)" in dv
    assert "No data yet. The curve fills in as trades settle." in dv           # calm empty state
    chart = re.search(r"function hoverChart.*?\n\}", dv, re.S).group(0)
    assert "<polyline" in chart                                                # hand-rolled SVG, no deps
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".hchart-svg{" in css and ".eqc-dot{" in css and ".eq-empty{" in css


def test_the_venue_selector_lists_connected_and_connectable_venues():
    """Round 4 item 9: the single global venue selector (gvBar) is a dropdown listing All, each
    connected venue (selectable, with a Connected badge) and every other supported venue as a Connect
    entry that opens the Connections page. Paper is gone from the selector (the account card's Real |
    Paper toggle replaces it)."""
    dv = (STATIC / "desk-v3.js").read_text()
    assert "function gvBar" in dv and 'class="gv-cur"' in dv and "data-gv=" in dv
    assert 'key: "paper"' not in dv                                  # Paper is no longer a selector scope
    assert 'kind: "connect"' in dv and "data-connectven=" in dv      # not-connected venues route to Connections
    assert "gv-connected" in dv                                      # connected venues carry a "Connected" badge
    assert "function heroToggle" in dv                               # Real | Paper lives on the account card now
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".gv-cur{" in css and ".gv-menu{" in css


def test_sidebar_counts_are_only_attention_items_and_strategy_totals_moved():
    """Sidebar counts stay only for live attention: Desk open positions and new Activity. The Library
    badge (which wrongly showed a strategy count on the indicator library) is gone, and Connections
    keeps only its 'connect' prompt when nothing is connected. The strategy totals (same source as
    `opentradingagents list`: D.stages) now show on the Desk and Library page headers, counting every
    strategy and how many are built, not the old runs>0/stage!=describe subset that read 72 vs 97."""
    desk = (STATIC / "desk.js").read_text()
    assert 'setNavCount("n-library", "", "")' in desk
    assert 'setNavCount("n-connections", connected ? "" :' in desk     # no number once connected
    assert 'setNavCount("n-desk"' in desk and 'setNavCount("n-activity"' in desk
    dv = (STATIC / "desk-v3.js").read_text()
    m = re.search(r"export function renderDeskV3.*?d3-top", dv, re.S)
    assert m and "(D.stages || []).length" in m.group(0) and "filter(s => s.built)" in m.group(0)
    # the Library header's "N strategies · N built" line is cut (review step 4): it is a strategy count,
    # not a fact about the library, and it contradicted the Desk counts. The strategy totals live on the Desk.
    lib = (STATIC / "library.js").read_text()
    assert "lib-strats" not in lib

def test_the_loss_floor_is_drawn_on_the_equity_chart():
    """Round 8 keeps the loss-floor idea: the floor is a dashed, labelled horizontal line on the real
    account chart (a dashed SVG line plus a 'loss floor $x' overlay label)."""
    dv = (STATIC / "desk-v3.js").read_text()
    chart = re.search(r"function eqSingleChart.*?\n\}", dv, re.S).group(0)
    assert "stroke-dasharray" in chart                           # the floor (and start) are dashed lines
    assert "loss floor " in chart and 'class="eqc-lbl down"' in chart   # a dashed, labelled floor line
    # the start value is drawn as a dashed line and forced onto the axis as a tick (no floating pill)
    assert 'stroke="var(--text-3)"' in chart and "ticks.push(S.start)" in chart
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".eqc-lbl{" in css


def test_hint_elements_show_a_structured_tooltip():
    """Every dotted/help-cursor hint shows its structured tooltip on hover, focus and tap. The toast
    reason (.jar) and the sidebar venue labels (.vc-nl) carry data-tip (not a native title the system
    cannot read), the tooltip system handles .vc-nl, and the tooltip layer sits above toasts/modals."""
    st = (STATIC / "state.js").read_text()
    m = re.search(r'tipOf = .*?closest\("([^"]+)"\)', st)
    assert m, "tipOf selector not found"
    for klass in (".itip", ".jar", ".tipterm", ".vc-nl"):
        assert klass in m.group(1), klass
    tr = (STATIC / "trading.js").read_text()
    assert 'class="jar" data-tip=' in tr and 'class="jar" title=' not in tr      # toast reason
    # the sidebar's per-venue dotted labels (.vc-nl) are gone with the venue mini-cards (round 4 item 12)
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    tipz = int(re.search(r"#tipbox\{[^}]*z-index:(\d+)", css).group(1))
    toastz = int(re.search(r"#toasts\{[^}]*z-index:(\d+)", css).group(1))
    assert tipz > toastz, f"tooltip z-index {tipz} must sit above toasts {toastz}"


def test_a_toast_shows_above_the_first_run_overlay_and_its_confirm_dialog():
    """A failed stop or close is a toast. The first-run overlay raises the confirm
    dialog to z-index 320, so a toast must sit above BOTH the overlay and that raised dialog, or the one
    message telling the user the stop failed would be hidden behind the very dialog that stopped them."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    toastz = int(re.search(r"#toasts\{[^}]*z-index:(\d+)", css).group(1))
    overlayz = int(re.search(r"\.firstrun\{[^}]*z-index:(\d+)", css).group(1))
    open_modal_z = int(re.search(r"body\.fr-open \.modal\{[^}]*z-index:(\d+)", css).group(1))
    assert toastz > overlayz, f"toast z-index {toastz} must sit above the overlay {overlayz}"
    assert toastz > open_modal_z, f"toast z-index {toastz} must sit above the raised dialog {open_modal_z}"


def test_connections_header_renamed_and_brand_info_modal():
    """Review step 4: connected accounts come first (a 'Connected accounts' card), and the catalogue
    folds into one collapsed 'Add a connection' picker. The long per-brand description is replaced by
    an 'i' button that opens an info modal built only from facts the venue data holds."""
    tr = (STATIC / "trading.js").read_text()
    conn = re.search(r"export function connectionsHTML.*?\n\}", tr, re.S).group(0)
    assert '"Connected accounts"' in conn and "Add a connection" in conn and '"Your venues"' not in conn
    assert 'class="addconn"' in conn                               # the collapsed picker
    bg = re.search(r"export function brandGroupHTML.*?\n\}", tr, re.S).group(0)
    assert 'class="vinfo"' in bg and 'data-tr="veninfo"' in bg and "esc(brand.say)" not in bg
    vib = re.search(r"export function venueInfoBody.*?\n\}", tr, re.S).group(0)
    # a header money badge, labelled sections, numbered steps and a safety note, all from venue facts
    assert "Evaluation" in vib and "Real money" in vib
    for sect in ("Account", "Access", "Needs", "Key can withdraw", "Trading", "Stops", "Costs", "How to connect"):
        assert sect in vib, sect
    assert "VENUE_COSTS[brand.key]" in vib                  # costs only where the backend prices the venue
    assert "venueKeyHelp(v0)" in vib and "vi-safety" in vib
    assert 'a === "veninfo"' in tr                          # the click opens the modal
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".vinfo{" in css and ".vi-sec{" in css and ".vi-kvs{" in css


def test_new_version_reload_toast_markup_and_logic():
    """A calm, non-blocking 'new changes are live' toast with a Refresh button and a dismiss, driven by
    the server's ui_build fingerprint. Shown once per new fingerprint, never auto-reloading."""
    html = PAGE.read_text()
    m = re.search(r'<div id="reload-toast"[^>]*hidden[^>]*>(.*?)</div>', html, re.S)
    assert m, "reload toast element missing"
    body = m.group(0)
    assert "Refresh to see them" in body
    assert 'data-reload="refresh"' in body and 'data-reload="dismiss"' in body
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S))
    assert "#reload-toast{" in css
    live = (STATIC / "live.js").read_text()
    assert "checkUiBuild(d.ui_build)" in live               # the poll feeds the fingerprint
    assert "_uiOfferedFor" in live                          # shown once per new fingerprint
    assert 'b.dataset.reload === "refresh"' in live and "location.reload()" in live
    # the only reload is behind the Refresh button, never automatic
    assert live.count("location.reload()") == 1


@pytest.mark.skipif(not shutil.which("node"), reason="node renders the logic")
def test_reload_toast_shows_once_per_new_fingerprint(tmp_path):
    live = (STATIC / "live.js").read_text()
    fn = re.search(r"let _uiBuild = null.*?\n\}", live, re.S).group(0)
    harness = """
let shown = 0, hidden = true;
const document = {getElementById: () => ({ set hidden(v){ if (v === false){ hidden = false; shown++; } else hidden = v; } })};
%s
const log = [];
checkUiBuild("A");            // first load: remember, no toast
log.push(shown);
checkUiBuild("A");            // unchanged
log.push(shown);
checkUiBuild("B");            // new build: toast once
log.push(shown);
checkUiBuild("B");            // same new build: no repeat
log.push(shown);
checkUiBuild("C");            // another new build: toast again
log.push(shown);
console.log(JSON.stringify(log));
""" % fn
    f = tmp_path / "rt.js"; f.write_text(harness)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [0, 0, 1, 1, 2]


def test_claude_actions_page_is_wired_and_filterable():
    """Item 64: a Claude actions page, reached from the sidebar and the card's 'All actions' link,
    filterable by action type, searchable and date-filtered, newest first, with the card's icons."""
    html = PAGE.read_text()
    assert 'id="v-agents"' in html and 'data-goto="agents"' in html
    dv = (STATIC / "desk-v3.js").read_text()
    for s in ("function claudePage", "export function paintClaude", "function claudeType",
              "data-cpfilter", "data-cpwhen", "data-cpsearch"):
        assert s in dv, s
    for t in ("build", "backtest", "paper", "live", "trade settings", "limits", "kill"):
        assert f'"{t}"' in dv, t
    st = (STATIC / "state.js").read_text()
    assert '"#v-agents"' in st and "paintClaude()" in st
    app = (STATIC / "app.js").read_text()
    assert '"#agents"' in app and 'parts[0] === "claude"' in app   # #claude kept as alias
    desk = (STATIC / "desk.js").read_text()
    assert "DV.cp.type" in desk and "DV.cp.when" in desk and "DV.cp.q" in desk


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the mapping")
def test_claude_type_maps_each_event_kind(tmp_path):
    dv = (STATIC / "desk-v3.js").read_text()
    fn = re.search(r"function claudeType\(e\)\{.*?\n\}", dv, re.S).group(0)
    cases = [{"event": "built"}, {"event": "backtest"}, {"event": "deployment", "event_kind": "paper"},
             {"event": "deployment", "event_kind": "live"}, {"event": "deployment", "event_kind": "stopped"},
             {"event": "trade_settings"}, {"event": "limits_set"}, {"event": "kill_switch"}]
    harness = fn + "\nconsole.log(JSON.stringify(%s.map(claudeType)));" % json.dumps(cases)
    f = tmp_path / "ct.js"; f.write_text(harness)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ["build", "backtest", "paper", "live", "live", "trade settings", "limits", "kill"]


def test_claude_action_detail_page():
    """Item 65 + item 8: clicking an action (elsewhere on the row) opens its own detail page: a small
    logo badge (cpNode) next to a clean title (verb + strategy + market chip + result), then one
    details grid (timeframe, data, bars, costs, return, worst drop, ..., agent + model + time), with a
    link to the related page (or a calm note if it is gone)."""
    dv = (STATIC / "desk-v3.js").read_text()
    assert "function claudeDetail" in dv
    assert "DV.cpSel ? claudeDetail" in dv                  # paintClaude shows the detail when selected
    assert 'data-claudeact="' in dv and "data-cpback" in dv
    for link in ("Open its backtest", "Open the strategy", "Open its paper track", "Open its live page"):
        assert link in dv, link
    assert "no longer exists" in dv and "no longer in the journal" in dv
    # the restructured page: a title and a single details grid, not a huge unsized logo
    m = re.search(r"function claudeDetail\(key\)\{(.*?)\n\}", dv, re.S)
    assert m and 'class="cd-title"' in m.group(1) and 'class="cd-grid"' in m.group(1)
    assert "cpNode(e, t)" in m.group(1)                     # the small action node / agent badge, sized
    for field in ('"Return"', '"Worst drop"', '"Agent"', '"When"'):
        assert field in m.group(1), field
    app = (STATIC / "app.js").read_text()
    assert "dataset.claudeact" in app and "DV.cpSel = t.dataset.claudeact" in app
    # a strategy-name link inside the row navigates on its own, not into the action detail
    assert 'if (e.target.closest("a[href]")) return;' in app
    desk = (STATIC / "desk.js").read_text()
    assert "dataset.cpback" in desk and "DV.cpSel = null" in desk
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".cd{" in css and ".cd-kv{" in css
    assert ".cd-hd .ap-ic{position:relative" in css        # the detail's action node is sized and in flow (its badge stays inside)


def test_views_scroll_inside_the_fixed_main_area():
    """The view shells scroll within the bounded .main (which clips at 100vh for the fixed topbar and
    disclaimer footer). Without overflow-y on the shell, long pages like the Claude actions list were
    cut off behind the footer with no scroll."""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    m = re.search(r"\.main \.shell\{([^}]*)\}", css)
    assert m and "overflow-y:auto" in m.group(1) and "flex:1" in m.group(1)


def test_phone_tab_bar_never_draws_an_empty_connections_bubble():
    """On a phone the word "connect" was hidden but its bubble was not, leaving a blank blue dot
    over the Connections icon. The whole badge goes, not only its text."""
    page = (ROOT / "dashboard" / "dashboard.html").read_text(encoding="utf-8")
    assert ".side .nav #n-connections{display:none}" in page
    assert ".nav .count .nv-connect{display:none}" not in page


def test_scrolling_table_cards_get_a_fullscreen_button():
    """Any horizontally-scrolling table card (.tw / .ld-scroll / .btv-trades) gets a full-screen button
    when its content overflows, opening a shared focus-trapped modal with the full, unclipped view; the
    first column is sticky and the scrollbar does not overlap the row."""
    desk = (STATIC / "desk.js").read_text()
    assert "export function markScrollCards" in desk
    assert '.querySelectorAll(".tw, .ld-scroll, .btv-trades")' in desk
    assert "data-hexpand" in desk and "function openHExpand" in desk and "cloneNode(true)" in desk
    assert "MutationObserver" in desk                       # catches async detail renders too
    assert 'e.key === "Escape"' in desk and "closeHExpand" in desk
    st = (STATIC / "state.js").read_text()
    assert "markScrollCards" in st                          # also driven from paint
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", PAGE.read_text(), re.S))
    assert ".hexpand" in css and ".hcard" in css
    assert "position:sticky;left:0" in css                  # sticky first column
    assert "scrollbar-width:thin" in css                    # a thin scrollbar that clears the row


def test_agents_rename_and_source_icons():
    """Item 73 + items 5/8: the journal source is generalized to the acting agent. The sidebar, page
    and card read 'Agents'; each row shows the agent's real brand mark (agentBrand), not a lettermark;
    and #claude stays an alias."""
    desk = (STATIC / "desk.js").read_text()
    assert "export function agentOf" in desk and "export function agentIcon" in desk
    assert 'e.source !== "dashboard"' in desk                # user (dashboard) actions are not an agent's
    dv = (STATIC / "desk-v3.js").read_text()
    assert "agentBrand(e.source)" in dv                      # the row/badge uses the agent's brand mark
    assert "<h2>Agents</h2>" in dv                           # the agent-actions card title is "Agents"
    assert "cp-badge" in dv and "cp-meta" in dv              # richer rows: badges + meta
    html = PAGE.read_text()
    assert 'data-goto="agents"' in html and ">Agents<" in html             # sidebar nav renamed
    assert 'id="v-agents"' in html
    app = (STATIC / "app.js").read_text()
    assert '"#agents"' in app and 'parts[0] === "claude"' in app           # #claude kept as an alias
    py = (ROOT / "dashboard" / "state.py").read_text()
    assert "def agent_source" in py and "OPENTRADINGAGENTS_AGENT" in py


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the mapping")
def test_agent_of_maps_sources(tmp_path):
    desk = (STATIC / "desk.js").read_text()
    fn = re.search(r"export function agentOf\(src\)\{.*?\n\}", desk, re.S).group(0).replace("export ", "")
    srcs = ["claude", "codex", "chatgpt", "grok", "xai", "some-new-agent", None, "claude-code"]
    harness = fn + "\nconsole.log(JSON.stringify(%s.map(s => agentOf(s))));" % json.dumps(srcs)
    f = tmp_path / "ag.js"; f.write_text(harness)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out[0]["mark"] == "C" and out[0]["name"] == "Claude Code"   # legacy "claude" reads as Claude Code
    assert out[1]["mark"] == "O" and out[2]["mark"] == "O"      # codex / chatgpt
    assert out[3]["mark"] == "X" and out[3]["name"] == "GrokBot"  # grok
    assert out[4]["mark"] == "X" and out[4]["name"] == "GrokBot"  # xai, same name
    assert out[5]["mark"] == "A" and out[5]["name"] == "some-new-agent"   # unknown: generic mark + raw name
    assert out[6]["name"] == "Not recorded"                    # missing source: credited to no one, never Claude
    # the CLI writes "claude-code", not "claude": it must still read as Claude Code, never a raw name
    assert out[7]["mark"] == "C" and out[7]["name"] == "Claude Code"


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the mapping")
def test_a_switch_off_rule_firing_is_not_an_agent_action(tmp_path):
    """The Agents feed lists what an agent did. The user's own switch-off rule firing (journalled
    with source "rule", and the deployment it stops with "switch_off_rule") is not an agent's
    action; an agent setting a rule is, and it counts as a limit change."""
    desk = (STATIC / "desk.js").read_text()
    m = re.search(r"const RULE_SOURCES = [^\n]*\nexport const isClaudeAction = [^\n]*", desk)
    assert m, "isClaudeAction and RULE_SOURCES moved"
    dv = (STATIC / "desk-v3.js").read_text()
    fn = re.search(r"function claudeType\(e\)\{.*?\n\}", dv, re.S).group(0)
    cases = [{"event": "switched_off", "source": "rule"},
             {"event": "deployment", "event_kind": "stopped", "source": "switch_off_rule"},
             {"event": "switch_off_rule", "source": "codex"},
             {"event": "deployment", "event_kind": "live"},
             {"event": "trade_settings", "source": "dashboard"}]
    harness = (m.group(0).replace("export ", "") + "\n" + fn
               + "\nconst c = %s;\nconsole.log(JSON.stringify([c.map(isClaudeAction), claudeType(c[2])]));" % json.dumps(cases))
    f = tmp_path / "rule.js"; f.write_text(harness)
    r = subprocess.run(["node", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [[False, False, True, True, False], "limits"]
