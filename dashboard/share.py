"""Turn a backtest run or a paper track into a short, shareable Markdown report.

The point of ``opentradingagents share`` is that a result -- above all a *failed* one -- is
worth more to the next trader than it is sitting on one machine. This module builds the
report and a pre-filled GitHub "new issue" URL for it. It never submits anything: the whole
report is printed for the person to read, and opening the URL is their decision.

**What a report never carries.** API keys, connection names, venue account ids, wallet
addresses, balances, account sizes, dollar profit or loss, and any file path inside the
user's home. The structured fields are built only from numbers (returns, drawdown, trade
counts) that carry none of that, and every piece of free text -- the trader's note and the
"what was tried" lines -- is passed through :func:`redact` before it reaches the report or
the URL. :func:`redact` also takes a list of the user's own connection names and account
ids and scrubs them literally, so a note that happens to mention one is still clean. Those
literals are matched only where they stand on their own (see :func:`_literal_patterns`),
and two kinds are never used as literals at all: bare numbers that are amounts (an account
size of ``100`` must not blank ``100`` out of a return, a profit factor or a setting; money
amounts have their own pattern) and venue names (a connection called ``binance`` must not
blank the venue out of the data source the report exists to show). A number that is an
identifier -- an account id ``48213`` -- is still a literal.

**The offer memory.** The agent offers to share once at the right moment; a "no" is
remembered per result in ``~/.opentradingagents/share.json`` (see :mod:`dashboard.state`),
and the whole offer can be switched off. ``share_key`` names a result so a decline sticks to
exactly that run or track.
"""
import re
import sys
import time
from functools import lru_cache
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Optional

from . import backtest, paper, spec, state, variants

#: The upstream repository reports are shared to.
REPO = "FortellFi/opentradingagents"
LABEL = "strategy-result"
#: GitHub truncates very long issue URLs and some browsers refuse them. Past this many
#: characters we put a short body in the URL and keep the full report for --copy / --out.
MAX_URL = 8000

_HOME = str(Path.home())


# ---------------------------------------------------------------- redaction

def redact(text: Optional[str], secrets: Iterable[str] = ()) -> str:
    """Strip anything a shared report must never carry from a piece of free text.

    ``secrets`` are literal strings -- the user's own connection names and account ids -- to
    remove by exact match, because those are arbitrary and no pattern can catch them. Each is
    matched case-insensitively where it stands on its own, and venue names are skipped (see
    :func:`_literal_patterns`). The regex passes then take out file paths inside the home
    directory, e-mail addresses, EVM and base58 wallet addresses, API-key-like tokens, long
    account-number-like digit runs and $ / EUR / GBP money amounts (balances, account sizes,
    P/L)."""
    if not text:
        return ""
    out = str(text)
    for pat in _literal_patterns(secrets):
        out = pat.sub("<redacted>", out)
    # file paths inside the user's home
    out = out.replace(_HOME, "~")
    out = re.sub(r"/(?:Users|home)/[^/\s]+", "~", out)
    out = re.sub(r"~?/?\.opentradingagents[^\s)]*", "<redacted path>", out)
    # e-mail, then wallet addresses, then key-like tokens
    out = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", "<redacted email>", out)
    out = re.sub(r"\b0x[a-fA-F0-9]{40}\b", "<redacted address>", out)
    out = re.sub(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b", "<redacted address>", out)
    # a 20+ char run with both a letter and a digit is a key/secret, not prose
    out = re.sub(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{20,}\b",
                 "<redacted secret>", out)
    # account-number-like digit runs, then money amounts ($, EUR and GBP signs)
    out = re.sub(r"\b\d{9,}\b", "<redacted>", out)
    out = re.sub(r"([$\u20ac\u00a3])\s?-?\d[\d,]*(?:\.\d+)?", r"\1<redacted>", out)
    return out


#: A bare quantity: optional currency sign, optional +/-, digits with thousands separators,
#: an optional decimal part and an optional percent sign (``100``, ``100.0``, ``$100``,
#: ``1,000``, ``-5%``). An id with a marker such as ``#9XYV`` or ``#123`` is not a quantity.
_NUMERIC = re.compile(r"[$\u20ac\u00a3]?\s?[+-]?(?:\d[\d,]*)?\.?\d+%?")


def _is_numeric(s: str) -> bool:
    """True for a token that is only a number. A number that is an amount (an account size,
    a baseline, a ``$100`` piece of a label) is never redacted literally: ``100`` would
    otherwise blank every ``100`` in returns, drawdowns, profit factors and settings. Money
    amounts are still caught by :func:`redact`'s own pattern. A number that is an identifier
    is kept, and matched with :data:`_NUM_BEFORE` / :data:`_NUM_AFTER`."""
    return bool(_NUMERIC.fullmatch(str(s).strip()))


def _venue_key(s: str) -> str:
    """One spelling per venue name: ``Jupiter Perps``, ``jupiter_perps`` and ``jupiter-perps``
    are the same venue."""
    return re.sub(r"[\s_\-]+", "-", str(s).strip().lower())


@lru_cache(maxsize=1)
def _known_venues() -> FrozenSet[str]:
    """Every venue / exchange / candle-source name this codebase knows, from its own
    registries: the built-in candle sources and their cost table, the natively supported
    venues (id, kind and display name) and their adapters, and the CCXT exchange ids --
    those only when CCXT is already installed, because it is never a hard dependency.

    A secret equal to one of these is not redacted: it is the venue, which the report is
    meant to show, and a connection is very often named after its venue."""
    names = set()
    try:
        from . import data
        names.update(data.BUILTIN)
        names.update(data.VENUE_COSTS)
    except Exception:  # noqa: BLE001 - a missing registry only makes redaction stricter
        pass
    try:
        from . import adapters
        for ex in adapters.NATIVE_EXCHANGES:
            # the kind is also the adapter's module name (fortell, phoenix, jupiter_perps, ...)
            names.update(str(ex.get(k)) for k in ("id", "kind", "name") if ex.get(k))
    except Exception:  # noqa: BLE001
        pass
    try:
        from .adapters import ccxt_connector
        names.update(ccxt_connector.DEMO_TRADING)
        names.update(ccxt_connector.PRACTICE_KEYS_URL)
        ccxt = sys.modules.get("ccxt")
        if ccxt is None:
            ccxt = ccxt_connector._import_ccxt()   # ImportError when it is not installed
        names.update(getattr(ccxt, "exchanges", []) or [])
    except Exception:  # noqa: BLE001 - CCXT is optional
        pass
    return frozenset(_venue_key(n) for n in names if n)


def _is_venue(s: str, extra: Iterable[str] = ()) -> bool:
    key = _venue_key(s)
    return key in _known_venues() or key in {_venue_key(e) for e in extra if e}


def _usable_literal(s: str, venues: Iterable[str] = (), numeric_ok: bool = True) -> bool:
    """Whether ``s`` may be redacted literally: 3+ characters and not a venue name. With
    ``numeric_ok=False`` (an amount, or a piece split out of a label) a bare number is
    refused too."""
    s = str(s).strip()
    if len(s) < 3 or _is_venue(s, venues):
        return False
    return numeric_ok or not _is_numeric(s)


#: Separators for a literal: anything but a letter or digit, so ``_`` and ``-`` separate
#: (``acct`` is found in ``acct_main`` and ``main-acct``, not in ``account``).
_BEFORE = r"(?<![A-Za-z0-9])"
_AFTER = r"(?![A-Za-z0-9])"
#: A numeric literal also must not be part of a longer number: not after a digit, ``.`` or
#: ``,``, and not before a digit, a ``%`` or a decimal/thousands part. So an account id
#: ``48213`` is taken out of "account 48213." but not out of "148213", "48213.4%" or "0.48213".
_NUM_BEFORE = r"(?<![A-Za-z0-9.,])"
_NUM_AFTER = r"(?![A-Za-z0-9%])(?![.,]\d)"


def _is_id_like(s: str) -> bool:
    """8+ characters with both a letter and a digit: an id no venue name or metric can look
    like, and one that may sit inside a longer token, so it is matched as a plain substring."""
    return (len(s) >= 8 and any(ch.isdigit() for ch in s)
            and any(ch.isalpha() for ch in s))


def _literal_patterns(secrets: Iterable[str]) -> List["re.Pattern"]:
    """One compiled, case-insensitive pattern per usable secret, longest first so a whole
    label is replaced before a token inside it. Venue names are never used. Then:

    - an id-like literal (:func:`_is_id_like`) matches anywhere, as a plain substring;
    - a bare number (an identifier; amounts never get here) matches only when it is not
      part of a longer number, a decimal or a percentage;
    - anything else matches only between non-alphanumerics, with lookarounds rather than
      ``\\b`` so a literal that starts with a mark (``#9XYV``) still anchors and ``_``
      counts as a separator."""
    uniq = {}
    for s in secrets:
        s = str(s).strip()
        if _usable_literal(s) and s.lower() not in uniq:
            uniq[s.lower()] = s
    out = []
    for s in sorted(uniq.values(), key=len, reverse=True):
        lit = re.escape(s)
        if _is_id_like(s):
            pat = lit
        elif _is_numeric(s):
            pat = _NUM_BEFORE + lit + _NUM_AFTER
        else:
            pat = _BEFORE + lit + _AFTER
        out.append(re.compile(pat, re.IGNORECASE))
    return out


#: The identity fields a connection stores that must never reach a shared report: the
#: connection's own name, the account label/size/id the connect check saved, the floor
#: baseline, the chosen dex, and any wallet address an adapter keeps. The venue/exchange
#: name is deliberately NOT here -- that is the "data source" the report is meant to show.
_SECRET_KEYS = ("account_id", "dex",
                "wallet", "wallet_address", "address", "venue_account_id", "subaccount",
                "login", "account")
#: Free-text labels (``"Eval $100 · #9XYV"``): private as a whole and for their id-like
#: pieces, but a number inside one is usually the account size, so it is not a literal.
_LABEL_KEYS = ("account_label", "label")
#: Amount fields: private too, but a bare number here is a quantity, not an id, so it is not
#: used as a literal (the money pattern and the report's own field choice cover it).
_SIZE_KEYS = ("capital_usd", "baseline_equity", "balance", "equity", "capital",
              "account_size")


def _secrets_from_env(cfg: Dict) -> List[str]:
    """Every string a shared report must scrub by exact match: the user's connection names
    and the identity fields saved on each connection (account label, size, id, baseline,
    dex, wallet). Labels like ``"Eval $100 · #9XYV"`` are also split into their id-like
    tokens, so ``#9XYV`` is caught on its own even when the whole label is not quoted. Bare
    numbers that are amounts (the account size, the baseline, ``100`` out of a label) and
    venue names (a connection called ``binance``, or the CCXT exchange a connection trades
    on) are left out. A bare number in an identifier field (an account id) is kept.

    Defensive: a venue that cannot be read must never stop a report, so any failure here
    just yields what was gathered so far."""
    found: List[str] = []
    labels: List[str] = []
    sizes: List[str] = []
    venues: List[str] = []
    try:
        from . import trader
        conns = trader.Trader(cfg).connections()
        for name, c in (conns or {}).items():
            found.append(name)                       # the connection name itself is private
            c = c or {}
            if c.get("kind") != "local" and c.get("exchange"):
                venues.append(str(c["exchange"]))    # e.g. a CCXT id: the venue, not a secret
            for keys, into in ((_SECRET_KEYS, found), (_LABEL_KEYS, labels),
                               (_SIZE_KEYS, sizes)):
                for k in keys:
                    v = c.get(k)
                    if v not in (None, ""):
                        into.append(str(v))
    except Exception:  # noqa: BLE001 - redaction is a safety net, never a dependency
        pass
    return _expand_secret_tokens(found, venues, sizes, labels)


def _expand_secret_tokens(found: Iterable[str], venues: Iterable[str] = (),
                          sizes: Iterable[str] = (), labels: Iterable[str] = ()) -> List[str]:
    """Keep each whole value, and add the id-like tokens inside it: a piece is id-like when
    it carries a digit (``#9XYV``, ``9XYV``), so a plain word in a label (``Eval``) is not
    redacted everywhere it happens to appear.

    ``found`` holds identifiers (connection names, account ids, wallets): a value is kept
    even when it is a bare number, because an account id ``48213`` is private, and so is a
    one-piece id without its marker (``#48213`` -> ``48213``). ``labels`` and ``sizes`` are
    free text and amounts: a bare number there is dropped. A piece split out of a longer
    value that is only a number (``$100``, ``100``) is dropped too: as a literal it would
    blank that number out of every return, drawdown and setting. Venue names (the registry
    plus ``venues``) are never kept.
    De-duplicated, case-insensitively, and only strings of 3+ characters, which is the
    shortest :func:`redact` will act on."""
    out: List[str] = []
    seen = set()
    venues = list(venues)

    def add(s: str, numeric_ok: bool) -> None:
        s = str(s).strip()
        if _usable_literal(s, venues, numeric_ok) and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)

    tagged = ([(v, True) for v in found] + [(v, False) for v in labels]
              + [(v, False) for v in sizes])
    for value, is_id in tagged:
        value = str(value).strip()
        if not value:
            continue
        add(value, numeric_ok=is_id)
        toks = [t.strip() for t in re.split(r"[\s·•|,/]+", value) if t.strip()]
        one_piece_id = is_id and len(toks) == 1
        for tok in toks:
            if any(ch.isdigit() for ch in tok):
                add(tok, numeric_ok=one_piece_id)
                stripped = tok.strip("#$*-•·")      # the id without its marker
                if stripped != tok:
                    add(stripped, numeric_ok=one_piece_id)
    return out


# ---------------------------------------------------------------- offer memory

def share_key(strategy: str, symbol: Optional[str], run: Optional[int], is_paper: bool) -> str:
    """A stable name for one result, so a remembered "no" sticks to exactly it."""
    sym = (symbol or "").upper()
    what = "paper" if is_paper else (f"run{run}" if run else "backtest")
    return f"{strategy}:{sym}:{what}"


# ---------------------------------------------------------------- field gathering

def _dt(ms: Optional[int]) -> str:
    if not ms:
        return "?"
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def _run_fields(s: spec.Strategy, run: dict, cfg: Dict, secrets: List[str]) -> Dict:
    m = run.get("metrics") or {}
    oos = run.get("out_of_sample") or {}
    verdict = run.get("verdict")
    says = run.get("says") or []
    if verdict == "pass":
        result = "Passed - cleared every pass rule."
    elif verdict == "fail":
        result = "Failed - " + " ".join(says)
    else:
        result = "Not scored against pass rules."
    tried = _tried(s.name, upto=run.get("n"), secrets=secrets)
    return {
        "result": result,
        "stage": "Backtest",
        "built_from": s.built_from,
        "market": ", ".join(run.get("symbols") or []),
        "timeframe": run.get("timeframe") or s.timeframe,
        "data_source": run.get("data_source") or "?",
        "params": run.get("params") or {},
        "period": f"{_dt(run.get('from_ts'))} to {_dt(run.get('to_ts'))}",
        "trades": m.get("trades"),
        "costs": run.get("costs") or {},
        "performance": {
            "return_pct": m.get("return_pct"), "max_drawdown_pct": m.get("max_drawdown_pct"),
            "sharpe": m.get("sharpe"), "profit_factor": m.get("profit_factor"),
            "win_rate": m.get("win_rate"), "win_rate_says": m.get("win_rate_says"),
        },
        "recent": {"return_pct": oos.get("return_pct"), "trades": oos.get("trades")},
        # report-only edge checks (see edge.py); all numbers, nothing to redact
        "break_even": run.get("break_even"),
        "buy_and_hold": run.get("buy_and_hold"),
        "bad_luck": run.get("bad_luck"),
        "recent": {"return_pct": oos.get("return_pct"), "trades": oos.get("trades"),
                   "gap_bars": oos.get("gap_bars")},
        "walk_forward": run.get("walk_forward"),
        "tried": tried,
        # How many distinct variants this market was the best of, and the weaker-evidence
        # caution on a pass after many tries. The numbers carry no user-specific data.
        "variants": variants.for_run(state.read_runs(s.name), run),
        "version": s.version,
    }


def _paper_fields(s: spec.Strategy, t: dict, cfg: Dict, secrets: List[str]) -> Dict:
    m = t.get("metrics") or {}
    r = paper.readiness(t, cfg)
    return {
        "result": r.get("says", ""),
        "stage": "Paper",
        "built_from": s.built_from,
        "market": t.get("symbol") or "",
        "timeframe": t.get("timeframe") or s.timeframe,
        "data_source": s.data or cfg["data"]["source"],
        "params": s.params,
        "period": f"{_dt(t.get('from_ts'))} to {_dt(int(time.time() * 1000))}",
        "trades": t.get("trades"),
        "costs": {"fee_bps": t.get("fee_bps"), "slippage_bps": t.get("slippage_bps")},
        "performance": {
            "return_pct": m.get("return_pct"), "max_drawdown_pct": m.get("max_drawdown_pct"),
            "sharpe": m.get("sharpe"), "profit_factor": m.get("profit_factor"),
            "win_rate": m.get("win_rate"), "win_rate_says": m.get("win_rate_says"),
        },
        # A paper track is scored over its whole run (no held-out tail), so there is no
        # separate untuned period or walk-forward to report.
        "recent": None,
        "walk_forward": None,
        "tried": _tried(s.name, upto=None, secrets=secrets),
        "version": s.version,
    }


def _tried(strategy: str, upto: Optional[int], secrets: Iterable[str]) -> List[Dict]:
    """What earlier runs changed and how they came out -- the lead another trader actually
    wants. Free-text ``changed`` lines are redacted."""
    out = []
    for r in state.read_runs(strategy):
        if upto is not None and r.get("n", 0) >= upto:
            continue
        changed = [redact(c, secrets) for c in (r.get("changed_from_previous") or [])]
        if not changed and not r.get("verdict"):
            continue
        out.append({"n": r.get("n"), "changed": changed, "verdict": r.get("verdict"),
                    "says": [redact(x, secrets) for x in (r.get("says") or [])]})
    return out


# ---------------------------------------------------------------- rendering

def _fmt_pct(v) -> str:
    return "n/a" if v is None else f"{v}%"


def _fmt_num(v) -> str:
    return "n/a" if v is None else f"{v}"


def _fmt_rate(v) -> str:
    return "n/a" if v is None else f"{round(v * 100, 1)}%"


def _edge_lines(f: Dict) -> List[str]:
    """Report-only edge checks as a short block. All numbers, so nothing is redacted."""
    be, bh, bl = f.get("break_even"), f.get("buy_and_hold"), f.get("bad_luck")
    if not (be or bh or bl):
        return []
    out = ["**Is the edge real? (report only, does not change the verdict)**", ""]
    if be and be.get("win_rate_needed") is not None:
        out.append(f"- **Break-even win rate (after costs):** needs "
                   f"{_fmt_rate(be['win_rate_needed'])}, got {_fmt_rate(be['win_rate_actual'])} "
                   f"(margin {_fmt_rate(be['margin'])})")
    if bh and bh.get("return_pct") is not None:
        out.append(f"- **Buy and hold the same window:** {_fmt_pct(bh['return_pct'])} return, "
                   f"{_fmt_pct(bh['max_drawdown_pct'])} worst drop; raw edge "
                   f"{_fmt_pct(bh['edge_pct'])}, but risk-adjusted edge "
                   f"{_fmt_pct(bh.get('risk_adjusted_edge_pct'))} (both sized to the strategy's "
                   f"worst drop); made per unit of drop {_fmt_num(bh.get('return_per_drawdown'))} "
                   f"strategy against {_fmt_num(bh.get('baseline_return_per_drawdown'))} baseline")
    if bl and bl.get("median_return_pct") is not None:
        out.append(f"- **Bad-luck range ({_fmt_num(bl['runs'])} reshuffles):** return "
                   f"{_fmt_pct(bl['median_return_pct'])} typical, {_fmt_pct(bl['worst_return_pct'])} "
                   f"at the 1-in-20 worst; worst drop {_fmt_pct(bl['median_max_drawdown_pct'])} "
                   f"typical, {_fmt_pct(bl['worst_max_drawdown_pct'])} at the 1-in-20 worst; "
                   f"{_fmt_rate(bl['share_losing'])} of draws lost money")
    out.append("")
    return out


def _wf_lines(wf: Optional[Dict]) -> List[str]:
    """The walk-forward block of the report: one row per test block, plus the headline of how
    many held up. Report only, and said so, so no reader mistakes it for a second verdict."""
    if not wf or not wf.get("results"):
        return []
    res = wf["results"]
    out = [
        f"**Walk-forward (report only, fixed rule, no refit):** {wf.get('positive_blocks')} of "
        f"{len(res)} blocks positive, best-to-worst spread {_fmt_pct(wf.get('return_spread_pct'))}, "
        f"{_fmt_num(wf.get('gap_bars'))}-bar embargo before each block.",
        "",
        "| Block | Period | Return | Worst drop | Trades | Profit factor |",
        "|---|---|---|---|---|---|",
    ]
    for b in res:
        out.append(
            f"| {b['index']} | {_dt(b.get('from_ts'))} to {_dt(b.get('to_ts'))} | "
            f"{_fmt_pct(b.get('return_pct'))} | {_fmt_pct(b.get('max_drawdown_pct'))} | "
            f"{_fmt_num(b.get('trades'))} | {_fmt_num(b.get('profit_factor'))} |")
    out += ["", "_The params are fixed, so this is not a refit per block: it asks whether the "
            "one rule holds up in every later window, not whether a re-tuned rule would._", ""]
    return out


def render(f: Dict, strategy: str, note: str, version: str, secrets: Iterable[str] = ()) -> str:
    def red(x):
        return redact(x, secrets)

    perf = f["performance"]
    costs = f["costs"]
    params = ", ".join(f"{k}: {v}" for k, v in (f["params"] or {}).items()) or "(defaults)"
    built = ", ".join(red(b) for b in f["built_from"]) if f.get("built_from") else "(not stated)"
    lines = [
        f"## Strategy result: {red(strategy)}",
        "",
        f"- **Result:** {red(f['result'])}",
        f"- **Stage:** {f['stage']}",
        f"- **Built from:** {built}",
        f"- **Market / timeframe / data source:** {red(f['market']) or '?'} / "
        f"{red(f['timeframe'])} / {red(f['data_source'])}",
        f"- **Settings:** {red(params)}",
        f"- **Period and trades:** {f['period']}, {_fmt_num(f['trades'])} trades",
        f"- **Costs (per side):** fee {_fmt_num(costs.get('fee_bps'))} bps, "
        f"slippage {_fmt_num(costs.get('slippage_bps'))} bps",
        "",
        "**Performance**",
        "",
        f"| Return | Worst drawdown | Sharpe | Profit factor | Win rate |",
        f"|---|---|---|---|---|",
        f"| {_fmt_pct(perf['return_pct'])} | {_fmt_pct(perf['max_drawdown_pct'])} | "
        f"{_fmt_num(perf['sharpe'])} | {_fmt_num(perf['profit_factor'])} | "
        f"{_fmt_rate(perf['win_rate'])} |",
        "",
    ]
    if perf.get("win_rate_says"):
        # The win rate is a point estimate standing on however many trades there were. The
        # Wilson range beside it is the honest read: on a short run it is wide, which is the
        # fact, not a flaw in the number.
        lines += [f"Win rate range (95%): {red(perf['win_rate_says'])}", ""]
    if f.get("recent"):
        rc = f["recent"]
        gap = rc.get("gap_bars")
        gap_say = f" (after a {gap}-bar embargo gap)" if gap else ""
        lines += [f"**Most recent 30% (untuned period){gap_say}:** {_fmt_pct(rc['return_pct'])} over "
                  f"{_fmt_num(rc['trades'])} trades", ""]
    else:
        lines += ["**Most recent 30% (untuned period):** n/a for a paper track", ""]
    lines += _edge_lines(f)
    v = f.get("variants") or {}
    if v.get("warn") and v.get("warning"):
        lines += ["**Multiple testing**", "",
                  f"- {v['warning'].capitalize()}."]
        if v.get("note"):
            lines.append(f"- {v['note']}")
        lines.append("")
    elif v.get("on_market_tried"):
        lines += [f"_{v['on_market_tried']} distinct variants tried on this market "
                  f"({v.get('on_market_passed', 0)} passed)._", ""]
    lines += _wf_lines(f.get("walk_forward"))
    lines.append("**What was tried**")
    lines.append("")
    if f["tried"]:
        for t in f["tried"]:
            change = "; ".join(t["changed"]) if t["changed"] else "first run"
            verdict = (t.get("verdict") or "").upper()
            tail = f" -> {verdict}" if verdict else ""
            lines.append(f"- Run {t['n']}: {change}{tail}")
    else:
        lines.append("- (nothing earlier on record)")
    lines += [
        "",
        "**Why it failed / passed, in the trader's view**",
        "",
        red(note) if note else "_(not filled in)_",
        "",
        f"_Plugin version {version}. Shared with `opentradingagents share`; numbers are "
        f"hypothetical backtest/paper results, not a promise._",
    ]
    return "\n".join(lines)


def _short_result(f: Dict) -> str:
    r = f["result"]
    if r.lower().startswith("passed"):
        return "Passed"
    if r.lower().startswith("failed"):
        return "Failed"
    return f["stage"]


def issue_url(title: str, body: str) -> str:
    """A pre-filled GitHub new-issue URL carrying the report in ``body`` and the
    ``strategy-result`` label. Percent-encoded; never opened or submitted here."""
    params = [("title", title), ("labels", LABEL), ("body", body)]
    return (f"https://github.com/{REPO}/issues/new?"
            + urllib.parse.urlencode(params, quote_via=urllib.parse.quote))


# ---------------------------------------------------------------- top level

def build(strategy: str, cfg: Dict, symbol: Optional[str] = None, run: Optional[int] = None,
          is_paper: bool = False, note: str = "", version: Optional[str] = None) -> Dict:
    """Assemble the whole thing: the report, its title, the (possibly truncated) URL and the
    gathered fields. Raises ValueError with a plain message when the result does not exist."""
    s = spec.get(strategy)
    from . import __version__ as plugin_version
    # Gathered once and threaded through every field and the URL, so no free-text or
    # user-derived value reaches the report without passing the same scrub.
    secrets = _secrets_from_env(cfg)
    if is_paper:
        sym = symbol or (s.markets[0] if s.markets else None)
        if not sym:
            raise ValueError(f"{strategy} lists no market; pass --symbol")
        # a paper record is described by the version that made it, not by the files now
        from . import versions
        s = versions.paper_strategy(strategy, sym, cfg)
    version = version or s.version
    if is_paper:
        t = paper.track(strategy, sym, cfg)
        f = _paper_fields(s, t, cfg, secrets)
        key = share_key(strategy, sym, None, True)
    else:
        runs = state.read_runs(strategy)
        if not runs:
            raise ValueError(f"no backtest on record for {strategy}. Run `backtest {strategy}` first, "
                             f"or pass --paper to share a forward test.")
        if run is not None:
            chosen = next((r for r in runs if r.get("n") == run), None)
            if chosen is None:
                raise ValueError(f"{strategy} has no run {run}. It has runs "
                                 f"{', '.join(str(r.get('n')) for r in runs)}.")
        else:
            chosen = max(runs, key=lambda r: r.get("n", 0))
        if symbol:
            syms = [x.upper() for x in (chosen.get("symbols") or [])]
            if syms and symbol.upper() not in syms:
                raise ValueError(f"run {chosen.get('n')} of {strategy} was on {', '.join(syms)}, "
                                 f"not {symbol.upper()}.")
        f = _run_fields(s, chosen, cfg, secrets)
        key = share_key(strategy, symbol or (f["market"].split(", ")[0] if f["market"] else None),
                        chosen.get("n"), False)
    report = render(f, strategy, note, plugin_version, secrets)
    title = redact(f"Strategy result: {strategy} ({f['market'] or '?'} {f['timeframe']}) "
                   f"- {_short_result(f)}", secrets)
    url = issue_url(title, report)
    truncated = False
    if len(url) > MAX_URL:
        truncated = True
        short = ("\n".join(report.splitlines()[:12])
                 + "\n\n_...report truncated for the URL. The whole report is printed above; "
                   "use --copy or --out to keep all of it._")
        url = issue_url(title, short)
    return {"strategy": strategy, "key": key, "title": title, "label": LABEL,
            "report": report, "url": url, "url_truncated": truncated, "fields": f,
            "warnings": s.warnings}
