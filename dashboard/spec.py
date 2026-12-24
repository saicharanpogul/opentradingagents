"""Strategy spec: loading, validation and the signal contract.

A strategy is a folder in ``$OPENTRADINGAGENTS_HOME/strategies`` (``~/.opentradingagents/strategies``),
which is where ``user_dir()`` puts the ones Claude writes::

    <name>/
        strategy.md     # YAML frontmatter (name, timeframe, markets, ...) then the idea in words
        signal.py       # def generate(candles, params, position) -> dict
        backtest.json   # written by `opentradingagents backtest --write` / CI

``generate`` receives only CLOSED candles (oldest first). Each candle is a dict with
``ts`` (ms epoch, bar open time), ``open``, ``high``, ``low``, ``close``, ``volume``.
``position`` is ``"long"``, ``"short"`` or ``"flat"``. It must return::

    {"action": "long" | "short" | "flat" | "hold",
     "stop": float | None, "target": float | None, "reason": str}

``long``/``short`` = be in that position (enter or flip). ``flat`` = exit / stay out.
``hold`` = change nothing. A new entry must carry a ``stop`` (it is used for sizing).

A strategy that trades a whole universe at once -- ranking many symbols against each other,
which single-symbol ``generate`` cannot express -- implements ``generate_universe`` INSTEAD::

    def generate_universe(candles, params, positions) -> dict[str, float]

``candles`` is ``{symbol: [bars]}`` (closed bars, oldest first, time-aligned across
symbols), ``positions`` is ``{symbol: current weight}``. It returns TARGET WEIGHTS as a
signed fraction of equity, e.g. ``{"NVDA": 0.1, "UNH": -0.1}``: "hold these, this big".
The engine diffs the targets against what is held and trades the difference, so a strategy
that rebalances weekly simply returns the same weights in between and nothing is traded.
Symbols left out of the dict are flattened.
"""
import hashlib
import importlib.util
import os
import re
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import exits as exits_mod
from . import newsgate
from . import state

try:
    import yaml
except ImportError:  # zero-dependency fallback
    from . import miniyaml as yaml  # type: ignore

ACTIONS = ("long", "short", "flat", "hold")
MODES = ("algo",)
TIMEFRAME_RE = re.compile(r"^\d+[mhdw]$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")

UNIVERSE_KINDS = ("single", "basket", "dynamic")
#: Absent from frontmatter, a strategy is single-symbol: one activation per market, the
#: ``generate`` contract, exactly as every strategy written before universes existed.
DEFAULT_UNIVERSE = {"kind": "single"}

DEFAULT_RISK = {
    "risk_per_trade_pct": 1.0,  # % of equity lost if the stop is hit
    "max_leverage": 1.0,  # notional cap as a multiple of equity
    "allow_short": True,
}


class SpecError(ValueError):
    pass


@dataclass
class Strategy:
    name: str
    path: Path
    version: str
    description: str
    author: str
    license: str
    mode: str
    markets: List[str]
    timeframe: str
    lookback: int
    data: Optional[str]
    params: Dict[str, Any]
    risk: Dict[str, Any]
    universe: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_UNIVERSE))
    tags: List[str] = field(default_factory=list)
    source_url: Optional[str] = None
    #: The ``exits:`` block as written (see ``dashboard/exits.py``). Empty = no extra exits
    #: of its own; config.yaml's ``execution.exits`` may still supply a default.
    exits: Dict[str, Any] = field(default_factory=dict)
    #: The ``news_check:`` block with its defaults filled in (see ``dashboard/newsgate.py``).
    #: Empty = no news check, which is how every strategy starts.
    news_check: Dict[str, Any] = field(default_factory=dict)
    #: Optional: the Library slugs (indicators and concepts) the strategy was built from.
    #: Ideas, not names: strategies are written per user, so names cannot be compared, but
    #: the techniques behind them can. Unknown slugs are a warning, never an error.
    built_from: List[str] = field(default_factory=list)
    #: Non-fatal problems found while loading, e.g. a built_from slug the Library does not
    #: know. Kept rather than raised so a typo never stops a strategy from running.
    warnings: List[str] = field(default_factory=list)
    #: The id of this exact version (``fingerprint.py``), filled in by ``versions.py`` when it
    #: loads a running strategy. None for one read straight from its folder.
    fingerprint: Optional[str] = None
    _generate: Optional[Callable] = field(default=None, repr=False)
    _generate_universe: Optional[Callable] = field(default=None, repr=False)

    @property
    def built(self) -> bool:
        """An idea becomes runnable when its signal.py exists. Until then it is a
        description waiting to be written, not a broken strategy."""
        return (self.path / "signal.py").exists()

    @property
    def is_universe(self) -> bool:
        """True when the strategy ranks symbols against each other and so implements
        ``generate_universe`` rather than ``generate``."""
        return self.universe.get("kind", "single") != "single"

    @property
    def symbols(self) -> List[str]:
        """The symbols this strategy trades, when they are known up front. A ``dynamic``
        universe is resolved from its source at run time, so this is empty for one."""
        if self.universe.get("kind") == "basket":
            return list(self.universe.get("symbols") or [])
        return list(self.markets)

    def generate(self, candles: List[dict], position: str = "flat", params: Optional[dict] = None) -> dict:
        if not self.built:
            raise SpecError(f"{self.name} is an idea with no signal.py yet. "
                            f"Ask Claude to write it: it has {self.path / 'strategy.md'} to work from.")
        if self._generate is None:
            self._generate = _load_generate(self.path / "signal.py", self.name)
        merged = dict(self.params)
        if params:
            merged.update(params)
        sig = self._generate(candles, merged, position)
        return normalize_signal(sig)

    def generate_universe(self, candles: Dict[str, List[dict]], positions: Optional[Dict[str, float]] = None,
                          params: Optional[dict] = None) -> Dict[str, float]:
        if not self.is_universe:
            raise SpecError(f"{self.name} is a single-symbol strategy: call generate() instead")
        if not self.built:
            raise SpecError(f"{self.name} is an idea with no signal.py yet. "
                            f"Ask Claude to write it: it has {self.path / 'strategy.md'} to work from.")
        if self._generate_universe is None:
            self._generate_universe = _load_generate(self.path / "signal.py", self.name, "generate_universe")
        merged = dict(self.params)
        if params:
            merged.update(params)
        w = self._generate_universe(candles, merged, dict(positions or {}))
        return normalize_weights(w, set(candles), self.risk["max_leverage"], allow_short=self.risk["allow_short"])


def normalize_signal(sig: Any) -> dict:
    if not isinstance(sig, dict):
        raise SpecError(f"generate() must return a dict, got {type(sig).__name__}")
    action = str(sig.get("action", "")).lower()
    if action not in ACTIONS:
        raise SpecError(f"signal action must be one of {ACTIONS}, got {sig.get('action')!r}")
    return {
        "action": action,
        "stop": _opt_float(sig.get("stop")),
        "target": _opt_float(sig.get("target")),
        "reason": str(sig.get("reason", "")),
    }


def normalize_weights(w: Any, known: set, max_leverage: float, allow_short: bool = True) -> Dict[str, float]:
    """Check a universe strategy's target weights and scale them to fit ``max_leverage``.

    Gross exposure is the sum of the absolute weights, so a 5-long/5-short book at 0.1 each
    is 1.0x. Scaling down rather than rejecting keeps a strategy that asks for too much
    tradeable, and the caller can see it happened from the returned numbers."""
    if not isinstance(w, dict):
        raise SpecError(f"generate_universe() must return a dict of symbol -> weight, got {type(w).__name__}")
    out: Dict[str, float] = {}
    for sym, weight in w.items():
        sym = str(sym).upper()
        if sym not in known:
            raise SpecError(f"generate_universe() returned a weight for {sym!r}, which it was given no candles for")
        try:
            weight = float(weight)
        except (TypeError, ValueError) as e:
            raise SpecError(f"weight for {sym} must be a number, got {weight!r}") from e
        if weight != weight or weight in (float("inf"), float("-inf")):
            raise SpecError(f"weight for {sym} must be a finite number, got {weight!r}")
        if weight < 0 and not allow_short:
            raise SpecError(f"{sym}: this strategy sets risk.allow_short false, so it cannot ask for a short")
        if weight:
            out[sym] = weight
    gross = sum(abs(v) for v in out.values())
    if gross > max_leverage and gross:
        scale = max_leverage / gross
        out = {k: v * scale for k, v in out.items()}
    return out


def _opt_float(v: Any) -> Optional[float]:
    return None if v is None else float(v)


_helpers_guard = threading.RLock()


def _taken(name: str) -> bool:
    """True for a name Python already uses for something that is no strategy's helper (``json``,
    say): the import finds that one, as always, and it must never be swapped out."""
    m = sys.modules.get(name)
    if m is None:
        return False
    f = getattr(m, "__file__", None)
    return not (f and (Path(f).parent / "strategy.md").exists())


@contextmanager
def _own_helpers(folder: Path, names: List[str], mine: Dict):
    """While a strategy's code runs, ``import helper`` finds the helper in its OWN folder.

    Python keeps one module per name for the whole process, so two versions of a strategy loaded
    side by side (its files and a locked copy) would otherwise share whichever helper was imported
    first, and a locked version would run edited code. ``mine`` keeps this version's helpers
    between calls; everything else is put back as it was."""
    with _helpers_guard:
        before, path = {n: sys.modules.pop(n) for n in names if n in sys.modules}, list(sys.path)
        sys.modules.update(mine)
        sys.path.insert(0, str(folder))
        try:
            yield
        finally:
            mine.update({n: sys.modules.pop(n) for n in names if n in sys.modules})
            sys.modules.update(before)
            sys.path[:] = path


def _load_generate(path: Path, name: str, fn_name: str = "generate") -> Callable:
    if not path.exists():
        raise SpecError(f"{name}: missing signal.py")
    # One module name per file: two versions of one strategy (its folder and a locked copy, or
    # two locked copies) are loaded side by side in one process and must never be one module.
    where = hashlib.sha256(str(Path(path).resolve()).encode("utf-8")).hexdigest()[:12]
    mod_name = "opentradingagents_signal_" + name.replace("-", "_") + "_" + where
    spec = importlib.util.spec_from_file_location(mod_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    folder = Path(path).resolve().parent
    helpers, mine = [p.stem for p in folder.glob("*.py") if p.name != "signal.py" and not _taken(p.stem)], {}
    if helpers:
        with _own_helpers(folder, helpers, mine):
            spec.loader.exec_module(module)
    else:
        spec.loader.exec_module(module)
    fn = getattr(module, fn_name, None)
    if not callable(fn):
        sig = ("generate(candles, params, position)" if fn_name == "generate"
               else "generate_universe(candles, params, positions)")
        raise SpecError(f"{name}: signal.py must define {sig}")
    if helpers:
        def with_own_helpers(*a, **k):   # an import inside the function runs at the first call
            with _own_helpers(folder, helpers, mine):
                return fn(*a, **k)
        return with_own_helpers
    return fn


def read_front_matter(path: Path) -> tuple:
    """Split ``strategy.md`` into its YAML frontmatter and the prose below it."""
    text = path.read_text()
    if not text.startswith("---"):
        raise SpecError(f"{path.parent.name}: strategy.md must start with a --- frontmatter block")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise SpecError(f"{path.parent.name}: strategy.md frontmatter is not closed with ---")
    return parts[1], parts[2].strip()


def _first_paragraph(body: str) -> str:
    """The description, when the frontmatter does not give one: the first real paragraph."""
    for block in body.split("\n\n"):
        block = block.strip()
        if block and not block.startswith("#"):
            return " ".join(block.split())
    return ""


def load_strategy(folder: Path) -> Strategy:
    folder = Path(folder)
    meta_path = folder / "strategy.md"
    if not meta_path.exists():
        raise SpecError(f"{folder}: missing strategy.md")
    front, body = read_front_matter(meta_path)
    try:
        meta = yaml.safe_load(front) or {}
    except yaml.YAMLError as e:
        raise SpecError(f"{folder.name}: invalid frontmatter: {e}") from e
    meta.setdefault("description", _first_paragraph(body))
    errors = validate_meta(meta, folder)
    if errors:
        raise SpecError(f"{folder.name}: " + "; ".join(errors))
    risk = dict(DEFAULT_RISK)
    risk.update(meta.get("risk") or {})
    built_from = list(meta.get("built_from") or [])
    return Strategy(
        name=meta["name"],
        path=folder,
        version=str(meta.get("version", "0.1.0")),
        description=meta.get("description", ""),
        author=meta.get("author", "unknown"),
        license=meta.get("license", "Apache-2.0"),
        mode=meta.get("mode", "algo"),
        markets=list(meta["markets"]),
        timeframe=meta["timeframe"],
        lookback=int(meta.get("lookback", 300)),
        data=meta.get("data"),
        params=dict(meta.get("params") or {}),
        risk=risk,
        universe={**DEFAULT_UNIVERSE, **(meta.get("universe") or {})},
        tags=list(meta.get("tags") or []),
        source_url=meta.get("source_url"),
        exits=exits_mod.own(meta.get("exits")),
        news_check=newsgate.own(meta.get("news_check")),
        built_from=built_from,
        warnings=built_from_warnings(built_from),
    )


def known_library_slugs() -> set:
    """Every Library slug a ``built_from:`` entry may name. Empty when the Library is not
    installed, so validation of a strategy never depends on it being present."""
    from . import library
    if not library.available():
        return set()
    slugs: set = set()
    for kind in ("indicators", "concepts"):
        try:
            slugs |= {r["slug"] for r in library.load(kind)}
        except Exception:  # noqa: BLE001 - a missing Library file is not a strategy error
            pass
    return slugs


def built_from_warnings(built_from: List[str]) -> List[str]:
    """Unknown ``built_from:`` slugs, as warnings. Not errors: a strategy with a mistyped
    Library reference still runs and still backtests; the slug is a lead for other traders,
    not a dependency."""
    if not built_from:
        return []
    known = known_library_slugs()
    if not known:
        return []
    unknown = [s for s in built_from if s not in known]
    if unknown:
        return [f"built_from: the Library has no item called {', '.join(repr(u) for u in unknown)}"]
    return []


def validate_meta(meta: dict, folder: Path) -> List[str]:
    errors = []
    name = meta.get("name")
    if not name or not NAME_RE.match(str(name)):
        errors.append("name must be lowercase letters, digits and dashes")
    elif name != folder.name:
        errors.append(f"name {name!r} must match folder name {folder.name!r}")
    if meta.get("mode", "algo") not in MODES:
        errors.append(f"mode must be one of {MODES}")
    markets = meta.get("markets")
    if not isinstance(markets, list) or not markets:
        errors.append("markets must be a non-empty list")
    if not TIMEFRAME_RE.match(str(meta.get("timeframe", ""))):
        errors.append("timeframe must look like 15m, 1h, 4h or 1d")
    if meta.get("data") is not None and not isinstance(meta["data"], str):
        errors.append("data must be a source name, e.g. binance or fortell")
    lookback = meta.get("lookback", 300)
    if not isinstance(lookback, int) or lookback < 10:
        errors.append("lookback must be an integer >= 10")
    risk = meta.get("risk") or {}
    if not isinstance(risk, dict):
        errors.append("risk must be a mapping")
    else:
        unknown = set(risk) - set(DEFAULT_RISK)
        if unknown:
            errors.append(f"unknown risk keys: {sorted(unknown)}")
        rpt = risk.get("risk_per_trade_pct", 1.0)
        if not isinstance(rpt, (int, float)) or not 0 < rpt <= 5:
            errors.append("risk.risk_per_trade_pct must be in (0, 5]")
    bf = meta.get("built_from")
    if bf is not None and (not isinstance(bf, list) or any(not isinstance(x, str) for x in bf)):
        errors.append("built_from must be a list of Library slugs")
    errors.extend(_validate_universe(meta.get("universe")))
    errors.extend(exits_mod.validate(meta.get("exits")))
    errors.extend(newsgate.validate(meta.get("news_check")))
    u = meta.get("universe")
    if meta.get("exits") is not None and meta.get("exits") is not False and isinstance(u, dict) and u.get("kind", "single") != "single":
        errors.append("exits apply to single-symbol strategies; a universe rebalances to weights instead")
    return errors


def _validate_universe(u: Any) -> List[str]:
    if u is None:
        return []
    if not isinstance(u, dict):
        return ["universe must be a mapping"]
    errors = []
    unknown = set(u) - {"kind", "symbols", "source", "rebalance"}
    if unknown:
        errors.append(f"unknown universe keys: {sorted(unknown)}")
    kind = u.get("kind", "single")
    if kind not in UNIVERSE_KINDS:
        return errors + [f"universe.kind must be one of {UNIVERSE_KINDS}"]
    symbols, source = u.get("symbols"), u.get("source")
    if kind == "basket":
        if not isinstance(symbols, list) or len(symbols) < 2:
            errors.append("universe.symbols must list at least two symbols for a basket")
        if source is not None:
            errors.append("universe.source belongs to a dynamic universe, not a basket")
    elif kind == "dynamic":
        if not isinstance(source, str) or not source:
            errors.append("universe.source must name where the symbols come from, e.g. sp500")
        if symbols is not None:
            errors.append("universe.symbols belongs to a basket, not a dynamic universe")
    else:  # single
        if symbols is not None or source is not None:
            errors.append("universe.symbols and universe.source need kind basket or dynamic")
    if u.get("rebalance") is not None and not isinstance(u["rebalance"], str):
        errors.append("universe.rebalance must be a string, e.g. 'weekly mon 09:35'")
    return errors


def user_dir() -> Path:
    """Where a strategy Claude writes belongs: beside the user's other state, not beside
    whatever folder the agent happened to be opened in.

    This is the one path that is the same in every session, so a strategy written in chat
    this morning is on the dashboard this afternoon however it was started. A strategy under
    ``./strategies`` used to vanish from the Desk the moment the dashboard ran somewhere
    else -- while its paper deployment stayed on the books, quietly deciding nothing.
    """
    p = state.home() / "strategies"
    p.mkdir(parents=True, exist_ok=True)
    return p


def strategies_dirs() -> List[Path]:
    """Every folder a strategy can be read from, in precedence order."""
    dirs = []
    env = os.environ.get("OPENTRADINGAGENTS_PATH")
    if env:
        dirs.extend(Path(p) for p in env.split(os.pathsep) if p)
    dirs.append(user_dir())
    local = Path.cwd() / "strategies"
    if local.exists() and local.resolve() not in [d.resolve() for d in dirs]:
        dirs.append(local)
    return dirs


def discover() -> Dict[str, Path]:
    found: Dict[str, Path] = {}
    for d in strategies_dirs():
        for child in sorted(d.iterdir()):
            if (child / "strategy.md").exists() and child.name not in found:
                found[child.name] = child
    return found


def get(name: str) -> Strategy:
    found = discover()
    if name not in found:
        raise SpecError(f"unknown strategy {name!r}. Known: {', '.join(found) or 'none'}")
    return load_strategy(found[name])
