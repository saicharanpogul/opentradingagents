"""The strategy page: one strategy's own page, read from local files only.

A strategy's name links here from every step of the Desk, so the page must always work and
must never touch a venue. It reads: ``strategy.md`` and its frontmatter through the spec
loader, ``backtest.json`` beside it if the author kept one, the recorded dashboard runs,
the deployments that say where it runs, and the trade journal filtered to this strategy.

The name is validated against the discovered strategies, which also refuses path traversal:
a name with a slash or ``..`` is not a discovered strategy, so :func:`info` raises
``spec.SpecError`` and the HTTP layer answers 404.
"""
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import deployments, exits, spec, state, trader, variants

#: Journal events worth showing as "recent activity", in the order the engine writes them.
ACTIVITY_EVENTS = ("opened", "closed", "rejected", "failed", "skipped", "stop_moved")

#: Tags that name a strategy's kind, mapped to the word shown. A strategy lists its kind in
#: ``tags``; anything not here (``idea`` and such) is housekeeping, not a kind, and is left
#: out of the hero's kind line. Nothing is invented: a strategy with no kind tag shows none.
KIND_TAGS = {"trend": "Trend", "momentum": "Momentum", "mean-reversion": "Mean reversion",
             "reversion": "Mean reversion", "breakout": "Breakout", "reversal": "Reversal",
             "range": "Range", "volatility": "Volatility", "carry": "Carry",
             "pattern": "Pattern", "seasonality": "Seasonality", "volume": "Volume",
             "scalp": "Scalp", "swing": "Swing"}


def _kind(tags: List[str]) -> str:
    words: List[str] = []
    for t in tags or []:
        w = KIND_TAGS.get(str(t).lower())
        if w and w not in words:
            words.append(w)
    return " · ".join(words)


def _backtest_json(folder: Path) -> Optional[Dict]:
    """The headline numbers from a ``backtest.json`` the author kept in the folder, with the
    data and costs it used. ``None`` when there is no file, or it cannot be read -- never an
    error, so the page still renders."""
    p = folder / "backtest.json"
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text())
    except (ValueError, OSError):
        return None
    # ``opentradingagents backtest --write`` keeps the metrics under ``all`` (the shape
    # backtest.run returns); a hand-written file may put them under ``metrics`` or at the top.
    m = next((raw[k] for k in ("metrics", "all") if isinstance(raw.get(k), dict)), raw)
    costs = raw.get("costs") or {}
    syms = raw.get("symbols") or raw.get("markets")
    if not syms and raw.get("symbol"):
        syms = [raw["symbol"]]
    return {
        "metrics": {k: m.get(k) for k in ("return_pct", "sharpe", "max_drawdown_pct", "trades",
                                          "profit_factor", "net_pnl", "final_equity")},
        "symbols": syms,
        "timeframe": raw.get("timeframe"),
        "data_source": raw.get("data_source") or raw.get("data"),
        "fee_bps": costs.get("fee_bps"), "slippage_bps": costs.get("slippage_bps"),
        "bars": raw.get("bars"), "from_ts": raw.get("from_ts"), "to_ts": raw.get("to_ts"),
    }


def _run_summary(name: str) -> Tuple[Optional[Dict], int]:
    """The latest recorded dashboard run, with the fields the page shows -- never its trade
    list, which the run page fetches on its own. ``(None, 0)`` when nothing is on record, so
    the page says so plainly rather than showing an error."""
    runs = state.read_runs(name)
    if not runs:
        return None, 0
    latest = max(runs, key=lambda r: r["n"])
    keep = ("n", "verdict", "missed", "says", "metrics", "symbols", "timeframe", "costs",
            "started_at", "data_source")
    out = {k: latest.get(k) for k in keep}
    # How many variants this market was the best of, with the weaker-evidence caution when
    # the latest run passed after many tries.
    out["variants"] = variants.for_run(runs, latest)
    return out, len(runs)


def _activity(name: str, limit: int = 6) -> List[Dict]:
    """The last few trade-journal events for this strategy, in plain fields. Read from the
    journal file; no venue is called."""
    out: List[Dict] = []
    for e in trader.journal(400):
        if e.get("strategy") != name or e.get("event") not in ACTIVITY_EVENTS:
            continue
        out.append({k: e.get(k) for k in ("at", "event", "symbol", "side", "connection",
                                          "pnl", "reason", "error", "stop_to")})
        if len(out) >= limit:
            break
    return out


def info(name: str) -> Dict:
    """Everything the strategy page shows, from local files only. Raises ``spec.SpecError``
    for an unknown name (and so for any path traversal), which the HTTP layer turns into 404."""
    s = spec.get(name)                       # validates against discovered strategies
    folder = s.path
    _, body = spec.read_front_matter(folder / "strategy.md")
    run, runs_count = _run_summary(s.name)
    rows = [r for r in deployments.summary() if r["strategy"] == s.name]
    try:   # each running row's locked version and whether the files were edited since
        from . import versions
        versions.annotate(rows)
    except Exception:  # noqa: BLE001 - a read-only page must not break on this
        pass
    try:
        cfg = state.load_config()
        default_source = cfg["data"]["source"]
    except Exception:  # noqa: BLE001 - a missing config must not break a read-only page
        cfg, default_source = None, None
    return {
        "name": s.name,
        "kind": _kind(s.tags),
        "tags": list(s.tags),
        "timeframe": s.timeframe,
        "markets": list(s.markets),
        "universe": s.universe.get("kind"),
        "data": s.data,
        "data_pinned": s.data is not None,
        "source": s.data or default_source,
        "description": s.description,
        "params": dict(s.params),
        "risk": dict(s.risk),
        # The extra exits it runs with (its own, else config.yaml's default), in plain words.
        "exits": exits.describe(exits.effective(s, cfg), s.timeframe),
        "built": s.built,
        "article": body,
        "markdown": (folder / "strategy.md").read_text(),
        "signal_path": f"{folder.name}/signal.py",
        "run": run,
        "runs_count": runs_count,
        "variants": variants.summary(state.read_runs(s.name)),
        "backtest_json": _backtest_json(folder),
        "deployments": rows,
        "activity": _activity(s.name),
    }
