"""`opentradingagents` command line. Every command prints JSON so agents can parse it."""
import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import (__version__, backtest, costs as costs_mod, dashboard, data, deflated, deployments, exits,
               fingerprint, floor_odds, lessons, library, markets, nearby, newsgate, paper, pauses, pooled,
               random_entry, review, risk, share, spec, state, trader, universes, variants, version_trial,
               versions)


def _print(obj) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _source(args, strategy: spec.Strategy, cfg) -> str:
    """--data wins, then the strategy's own `data:`, then the config default."""
    return getattr(args, "data", None) or strategy.data or cfg["data"]["source"]


def _candles(args, strategy: spec.Strategy, cfg, bars: int) -> List[dict]:
    return data.load(_source(args, strategy, cfg), args.symbol, strategy.timeframe, bars)


def _params(pairs: Optional[List[str]]) -> dict:
    out = {}
    for p in pairs or []:
        k, _, v = p.partition("=")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def cmd_init(args) -> None:
    path = state.init_config(force=args.force)
    _print({"config": str(path), "home": str(state.home())})


def cmd_list(args) -> None:
    if getattr(args, "sources", False):
        _print({"sources": data.sources() + ["csv:<path>", "-"],
                "default": state.load_config()["data"]["source"]})
        return
    if getattr(args, "universes", False):
        _print({"universes": universes.summary(), "yours_go_in": str(universes.user_dir()),
                "note": "Each list is today's members, so a backtest over it carries "
                        "survivorship bias."})
        return
    rows = []
    for name, folder in spec.discover().items():
        try:
            s = spec.load_strategy(folder)
            bt = folder / "backtest.json"
            summary = json.loads(bt.read_text())["all"] if bt.exists() else None
            rows.append({"name": s.name, "built": s.built, "mode": s.mode, "timeframe": s.timeframe,
                         "markets": s.markets, "data": s.data,
                         "tags": s.tags, "description": s.description,
                         "backtest": {k: summary[k] for k in ("return_pct", "max_drawdown_pct", "trades", "sharpe")}
                         if summary else None})
        except spec.SpecError as e:
            rows.append({"name": name, "error": str(e)})
    if not rows:
        # Nothing ships prebuilt: a strategy exists once Claude has written one. An empty
        # list is the normal first state, so it says what to do rather than reading as a
        # broken install.
        _print({"strategies": [], "written_to": str(spec.user_dir()),
                "next": "Nothing has been written yet. Describe an idea to Claude, or ask it to "
                        "compose one from the library (`opentradingagents library`)."})
        return
    _print(rows)


def cmd_show(args) -> None:
    s = spec.get(args.name)
    out = {"name": s.name, "version": s.version, "author": s.author, "license": s.license, "mode": s.mode,
           "markets": s.markets, "timeframe": s.timeframe, "lookback": s.lookback, "params": s.params,
           "risk": s.risk, "tags": s.tags, "data": s.data, "path": str(s.path),
           "exits": exits.describe(exits.effective(s, state.load_config()), s.timeframe),
           "built_from": s.built_from, "description": s.description}
    if s.warnings:
        out["warnings"] = s.warnings
    _print(out)


def cmd_validate(args) -> None:
    found = spec.discover()
    names = args.names or list(found)
    report, ok = [], True
    try:  # the default every strategy inherits is checked once, with the strategies
        bad = exits.validate(state.load_config()["execution"].get("exits"), "execution.exits")
    except Exception as e:  # noqa: BLE001 - an unreadable config.yaml is a failure to report
        bad = [f"config.yaml could not be read: {e}"]
    if bad:
        ok = False
        report.append({"name": "config.yaml", "ok": False, "error": "; ".join(bad)})
    for n in names:
        try:
            s = spec.load_strategy(found[n]) if n in found else spec.get(n)
            warns = {"warnings": s.warnings} if s.warnings else {}
            if not s.built:
                report.append({"name": n, "ok": True, "built": False,
                               "note": "an idea with no signal.py yet", **warns})
                continue
            # smoke test: the signal function must run on synthetic candles without error
            candles = [{"ts": i * 3_600_000, "open": 100 + i % 7, "high": 102 + i % 7, "low": 98 + i % 7,
                        "close": 100 + (i * 13) % 9, "volume": 1.0} for i in range(max(s.lookback, 60))]
            if s.is_universe:
                # two symbols is the smallest thing that can be ranked against itself
                s.generate_universe({"AAAUSDT": candles, "BBBUSDT": candles})
                report.append({"name": n, "ok": True, "universe": s.universe.get("kind"), **warns})
                continue
            for pos in ("flat", "long", "short"):
                s.generate(candles, pos)
            report.append({"name": n, "ok": True, **warns})
        except Exception as e:  # noqa: BLE001 - report every failure
            ok = False
            report.append({"name": n, "ok": False, "error": str(e)})
    _print(report)
    if not ok:
        sys.exit(1)


def _universe_symbols(args, strategy: spec.Strategy) -> List[str]:
    """Which symbols a universe strategy is tested over: --symbols wins, then a basket's own
    list, then `markets:`. A dynamic universe names where its members come from, but nothing
    resolves an index to its constituents yet, so say that rather than guess a list."""
    if getattr(args, "symbols", None):
        return [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    syms = strategy.symbols
    if len(syms) >= 2:
        return syms
    why = f"{strategy.name} ranks symbols against each other, so it needs at least two."
    if strategy.universe.get("kind") == "dynamic":
        why += (f" It picks them from {strategy.universe.get('source')!r}, and nothing here "
                f"turns that into a list of symbols yet.")
    raise SystemExit(why + " Pass them with --symbols A,B,C.")


def _exits(args, s: spec.Strategy, cfg: dict) -> dict:
    """The exits this backtest runs with: the strategy's under this config, with any
    ``--time-limit`` or ``--trail`` given on the command line on top (``off`` switches it off)."""
    rules = exits.effective(s, cfg)
    tl = getattr(args, "time_limit", None)
    if tl is not None:
        tl = None if tl.lower() in ("off", "none") else (int(tl) if tl.isdigit() else tl)
        bad = exits.validate({"time_limit": tl}, "--time-limit")
        if bad:
            raise SystemExit("; ".join(bad))
        rules = exits.merge(rules, {"time_limit": tl})
    tr = getattr(args, "trail", None)
    if tr is not None:
        if tr.lower() in ("off", "none"):
            ts = None
        else:
            act, _, dist = tr.partition(":")
            try:
                ts = {"activation_r": float(act), "distance_r": float(dist)}
            except ValueError:
                raise SystemExit(f"--trail takes ACTIVATION_R:DISTANCE_R, e.g. 1.0:0.5, got {tr!r}")
        bad = exits.validate({"trailing_stop": ts}, "--trail")
        if bad:
            raise SystemExit("; ".join(bad))
        rules = exits.merge(rules, {"trailing_stop": ts})
    return rules


def _costs(args, cfg: dict, s: spec.Strategy, symbol: Optional[str] = None) -> dict:
    """The costs this backtest charges and where they came from (see costs.py)."""
    return costs_mod.charge(cfg, s.name, symbol, venue=args.venue, fee_bps=args.fee_bps,
                            slippage_bps=args.slippage_bps)


def _trial_inputs(args, s, fp: Optional[str], this_symbols: List[str],
                  pooled_symbols: Optional[List[str]] = None):
    """Inputs for the Deflated Sharpe Ratio: how many ideas were tried, and the spread of
    their Sharpes.

    HOW MANY TRIES. The more distinct things you tried before keeping this one, the more
    likely one cleared a Sharpe of 1.0 by luck, so the count corrects for that. Two honest
    ends are reported, because 40 near-identical settings of one strategy are not 40
    independent ideas:

    * the STRICT end (``trials``) counts every distinct version on every distinct market, over
      all strategies, this run included. A version is its ``fingerprint`` (the code of every
      ``.py`` file plus the settings that decide what it does), falling back to
      strategy + version + params for an old run with no fingerprint on record. This is the
      SAME identity ``variants.py`` uses, so the two counters never disagree. The deflated
      Sharpe (the gating number) uses this end.
    * the LENIENT end (``trials_lenient``) counts only the distinct strategies, treating all
      the settings of one strategy as a single idea.

    THE MARKET. The same version run again with other costs or more bars is NOT a new try:
    none of those are in the fingerprint and none change the market, so the strict key is
    unchanged. The same version run on ANOTHER market IS a new try, because running one idea
    on several markets and keeping the one that worked is a choice made on the results -- the
    same multiple testing as any other try. A pooled run's market is its whole list of
    symbols, a single run's market is its one symbol, and both use the identical key, so
    single and pooled runs count markets the same way. (This generalises the older pooled-only
    rule, which counted distinct lists of markets, to single-market runs too.)

    The ``--nearby`` robustness check is NOT counted: its neighbour backtests are never
    recorded as runs, so they never enter this history. One of them only counts if a user
    later runs it as a setting of its own, which records it like any other backtest.

    THE SPREAD. The Sharpe spread is read from pooled runs only for a pooled run, and from
    single-market runs only for a single run: a pooled curve is smoother than one market's,
    and mixing the two would distort both. It is converted to per-bar (the recorded Sharpe is
    annualised) and used when at least two are on record, otherwise ``deflated.py`` uses its
    documented fallback.

    ``--trials N`` overrides both ends to ``N`` by hand, and the result says so.
    """
    # A side-by-side trial runs a version on a market, so it is a try too (version_trial.tries).
    runs = state.read_runs() + version_trial.tries()
    this_run = {"strategy": s.name, "fingerprint": fp, "symbols": this_symbols,
                "timeframe": s.timeframe, "version": s.version,
                "params": {**(s.params or {}), **_params(args.param)},
                "pooled": pooled_symbols is not None}
    overridden = args.trials is not None
    if overridden:
        trials = trials_lenient = max(1, args.trials)
        trials_source = "--trials (set by hand)"
    else:
        # Resolve versions over the history AND this run together, so an old row recorded before
        # fingerprints existed folds onto this run's fingerprint when they match (see
        # variants.version_resolver); otherwise an unchanged re-run after the upgrade would count
        # twice.
        combined = runs + [this_run]
        ident = variants.version_resolver(combined)
        strict = {variants.variant_key(r, ident) for r in combined}
        trials = len(strict)
        strategies = {r.get("strategy") for r in combined}
        strategies.discard(None)
        trials_lenient = len(strategies)
        trials_source = ("distinct versions on distinct markets (strict) and distinct "
                         "strategies (lenient), this run included")
    sharpes = []
    for r in runs:
        if bool(r.get("pooled")) != (pooled_symbols is not None):
            continue
        sh = (r.get("metrics") or {}).get("sharpe")
        tf = r.get("timeframe")
        if sh is None or not tf:
            continue
        # the rate this run's Sharpe was annualised with; a run recorded before that was
        # kept used 365 days a year on every market
        bpy = r.get("bars_per_year")
        if not bpy:
            try:
                bpy = backtest.YEAR_MS / data.timeframe_ms(tf)
            except Exception:  # noqa: BLE001
                continue
        sharpes.append(sh / math.sqrt(bpy))
    trial_variance = None
    variance_source = "fallback: zero-edge dispersion 1/(T-1)"
    if len(sharpes) >= 2:
        mean = sum(sharpes) / len(sharpes)
        trial_variance = sum((x - mean) ** 2 for x in sharpes) / (len(sharpes) - 1)
        variance_source = f"{len(sharpes)} recorded {'pooled ' if pooled_symbols is not None else ''}backtest Sharpes"
    return {
        "trials": trials,
        "trials_lenient": trials_lenient,
        "trial_variance": trial_variance,
        "trials_source": trials_source,
        "variance_source": variance_source,
        "overridden": overridden,
    }


def _attach_two_counts(d: dict, ti: dict) -> None:
    """Fold the two trial counts into the ``deflated`` block a run already carries.

    The block arrives with the deflated Sharpe computed from the STRICT count (the gating
    number). This adds the LENIENT probability -- the same returns corrected for only the
    distinct strategies -- and rewrites the plain ``says`` line to report both ends, so the
    page and the chat read the same honest range. The strict end stays the gating one."""
    d["trials_source"] = ti["trials_source"]
    d["variance_source"] = ti["variance_source"]
    strict_n, lenient_n = ti["trials"], ti["trials_lenient"]
    d["trials_strict"] = strict_n
    d["trials_lenient"] = lenient_n
    strict_prob = d.get("deflated_sharpe")
    if strict_prob is None or d.get("n_obs") is None:
        return  # too few bars moved to measure anything; the single says stays as it is
    bench = deflated.expected_max_sharpe(lenient_n, d["variance"])
    lenient_prob = round(deflated.probabilistic_sharpe_ratio(
        d["sharpe_per_bar"], bench, d["n_obs"], d["skew"], d["kurtosis"]), 4)
    d["deflated_sharpe_lenient"] = lenient_prob
    d["says"] = deflated.two_ended_sentence(strict_prob, lenient_prob, strict_n, lenient_n,
                                            overridden=ti["overridden"])


def _holdout_record(s, res, fp: Optional[str], args) -> dict:
    """A compact record of a ``--holdout`` run, with the one honest count that matters: how
    many distinct versions of this strategy have now looked at a held-back window overlapping
    this one. A version that looked twice is one look, so versions are counted, not runs."""
    h = res["holdout"]
    frm, to = h.get("from_ts"), h.get("to_ts")
    this_run = {"fingerprint": fp, "strategy": s.name, "version": s.version,
                "params": res["params"]}
    prior = state.read_runs(s.name)     # the history before this run is added
    overlapping = [r for r in prior if (r.get("holdout") or {}).get("from_ts") is not None
                   and r["holdout"].get("to_ts") is not None and frm is not None and to is not None
                   and frm <= r["holdout"]["to_ts"] and r["holdout"]["from_ts"] <= to]
    ident = variants.version_resolver(overlapping + [this_run])
    seen = {ident(r) for r in overlapping} | {ident(this_run)}
    n = len(seen)
    if n <= 1:
        says = "First look at this held-back window."
    else:
        says = f"{n} versions have looked at this held-back window, so it is no longer unseen."
    return {
        "pct": args.holdout, "from_ts": frm, "to_ts": to, "bars": h.get("bars"),
        "return_pct": h.get("return_pct"), "sharpe": h.get("sharpe"), "trades": h.get("trades"),
        "seen_by_versions": n, "says": says,
    }


def _pooled_requested(args) -> bool:
    return bool(getattr(args, "symbols", None) or getattr(args, "universe", None)
                or getattr(args, "all_markets", False))


def _pooled_list(args, s: spec.Strategy):
    """The markets a pooled run covers, and the named list they came from (or None)."""
    given = [x for x in ("symbols", "universe", "all_markets") if getattr(args, x, None)]
    if len(given) > 1:
        raise SystemExit("Pick one of --symbols, --universe or --all-markets.")
    if args.symbol:
        raise SystemExit("--symbol runs one market; --symbols, --universe and --all-markets run "
                         "a list. Pick one.")
    for flag, on in (("--holdout", args.holdout), ("--random-entry", args.random_entry)):
        if on:
            raise SystemExit(f"{flag} is not yet for pooled runs. Run it on one market with --symbol.")
    if args.universe:
        u = universes.get(args.universe)
        return u["symbols"], u
    if args.all_markets:
        syms = [m.upper() for m in s.markets]
        if len(syms) < 2:
            raise SystemExit(f"{s.name} lists only {len(syms)} market under markets:, and a pooled "
                             f"run needs at least two. Pass them with --symbols A,B,C.")
        return syms, None
    syms = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    if len(set(syms)) != len(syms):
        raise SystemExit("--symbols lists a market twice.")
    return syms, None


def _backtest_pooled(args, s: spec.Strategy, cfg: dict, source: str) -> None:
    """One single-market rule over a list of markets, judged on the pooled result."""
    wanted, ulist = _pooled_list(args, s)
    if source.startswith("csv:") and "{symbol}" not in source:
        raise SystemExit("A pooled run reads one file per market: put {symbol} in the path, "
                         "e.g. csv:data/{symbol}.csv")
    charged = _costs(args, cfg, s)
    candles, skipped = data.load_many(source, wanted, s.timeframe, args.bars)
    fp = fingerprint.of(s, _params(args.param))
    ti = _trial_inputs(args, s, fp, sorted(candles), pooled_symbols=list(candles))
    res = pooled.run_pooled(
        s, candles, params=_params(args.param), fee_bps=charged["fee_bps"],
        slippage_bps=charged["slippage_bps"], exits=_exits(args, s, cfg), funding_bps=args.funding_bps,
        trials=ti["trials"], trial_variance=ti["trial_variance"], oos_gap_bars=args.oos_gap,
        wf_blocks=0 if args.no_walk_forward else args.wf_blocks, wf_min_gap_bars=args.wf_min_gap,
        max_open_positions=cfg["limits"].get("max_open_positions"),
        universe=ulist["name"] if ulist else None, skipped=skipped)
    res["costs"].update(charged)
    pooled_says = res.pop("says")
    if ulist:
        res["pooled"]["note"] = ulist.get("note")
        pooled_says.append(f"The {ulist['name']} list is today's members, so this backtest "
                           f"carries survivorship bias.")
        hint = ulist.get("source_hint")
        if hint and source.split(":", 1)[0] != hint:
            res.setdefault("warnings", []).append(
                f"The {ulist['name']} list is meant for {hint} data; this run used {source}.")
            pooled_says.append(res["warnings"][-1])
    nearby_fn = None
    if getattr(args, "nearby", False):
        exits_used = _exits(args, s, cfg)

        def _run_nearby(p):
            r = pooled.run_pooled(
                s, candles, params=p, fee_bps=charged["fee_bps"],
                slippage_bps=charged["slippage_bps"], exits=exits_used,
                funding_bps=args.funding_bps, trials=1, wf_blocks=0,
                max_open_positions=cfg["limits"].get("max_open_positions"),
                universe=ulist["name"] if ulist else None)
            return r["all"]

        def nearby_fn(res):
            return nearby.check(res["params"], res["all"], _run_nearby, cfg["rules"])
    _finish_backtest(args, s, res, cfg, source, ti, fp,
                     nearby_fn=nearby_fn, extra_says=pooled_says,
                     record_extra={"pooled": {
                         "sizing": "equal_capital", "universe": res["pooled"]["universe"],
                         "skipped": res["pooled"]["skipped"], "per_symbol": res["per_symbol"],
                         "breadth": res["breadth"], "n_eff": res["n_eff"]["n_eff"]}})


def cmd_backtest(args) -> None:
    s = spec.get(args.name)
    cfg = state.load_config()
    source = _source(args, s, cfg)
    if not s.is_universe and _pooled_requested(args):
        return _backtest_pooled(args, s, cfg, source)
    if s.is_universe and (getattr(args, "universe", None) or getattr(args, "all_markets", False)):
        raise SystemExit(f"{s.name} ranks markets against each other; give it its markets with "
                         f"--symbols A,B,C. --universe and --all-markets are for single-market rules.")
    symbol = None if s.is_universe else args.symbol or s.markets[0]
    charged = _costs(args, cfg, s, symbol)
    fp = fingerprint.of(s, _params(args.param))
    symbols = _universe_symbols(args, s) if s.is_universe else None
    this_symbols = sorted(symbols) if s.is_universe else [symbol]
    ti = _trial_inputs(args, s, fp, this_symbols)
    if s.is_universe:
        candles = {sym: data.load(source, sym, s.timeframe, args.bars) for sym in symbols}
        res = backtest.run_universe(s, candles, params=_params(args.param), fee_bps=charged["fee_bps"],
                                    slippage_bps=charged["slippage_bps"], funding_bps=args.funding_bps,
                                    trials=ti["trials"], trial_variance=ti["trial_variance"])
        # A dynamic universe names an index; nothing resolves one to its members yet, so a
        # run over a handful of symbols must not read as a run over the whole index.
        res["universe_resolved"] = s.universe.get("kind") != "dynamic"
    else:
        candles = data.load(source, symbol, s.timeframe, args.bars)
        res = backtest.run(s, candles, params=_params(args.param), fee_bps=charged["fee_bps"],
                           slippage_bps=charged["slippage_bps"], exits=_exits(args, s, cfg),
                           funding_bps=args.funding_bps,
                           trials=ti["trials"], trial_variance=ti["trial_variance"],
                           holdout_fraction=(args.holdout or 0.0) / 100.0,
                           oos_gap_bars=args.oos_gap,
                           wf_blocks=0 if args.no_walk_forward else args.wf_blocks,
                           wf_min_gap_bars=args.wf_min_gap)
        res["symbol"] = symbol
    res["costs"].update(charged)
    random_entry_fn = None
    # Report-only: the random-entry baseline never touches the verdict or the pass rules.
    if getattr(args, "random_entry", None) and not s.is_universe:
        def random_entry_fn(res):
            return random_entry.baseline(
                res.get("trades") or [], candles, s.risk, s.timeframe,
                fee_bps=charged["fee_bps"], slippage_bps=charged["slippage_bps"],
                runs=args.random_entry, seed=args.random_entry_seed,
                real_return_pct=res["all"].get("return_pct"),
                real_profit_factor=res["all"].get("profit_factor"))
    nearby_fn = None
    if getattr(args, "nearby", False):
        exits_used = _exits(args, s, cfg)
        if s.is_universe:
            def _run_nearby(p):
                r = backtest.run_universe(
                    s, candles, params=p, fee_bps=charged["fee_bps"],
                    slippage_bps=charged["slippage_bps"], funding_bps=args.funding_bps,
                    trials=1, trial_variance=None)
                return r["all"]
        else:
            # Neighbours must reproduce exactly the run the verdict was passed on, changing only
            # one parameter. Two things make the holdout run different from a plain run, and the
            # neighbours copy both: it runs on the pre-holdout bars only (never the held-back
            # tail), and -- because backtest._run_with_holdout does not forward funding_bps to
            # that in-sample run (an existing bug we do not fix here) -- its metrics carry no
            # funding. So under --holdout the neighbours run on candles[:cut] with funding 0, to
            # stay the same test; without it they use the real candles and funding.
            nb_candles = candles
            nb_funding = args.funding_bps
            if args.holdout:
                n = len(candles)
                cut = n - int(n * (args.holdout / 100.0))
                nb_candles = candles[:cut]
                nb_funding = 0.0

            def _run_nearby(p):
                r = backtest.run(
                    s, nb_candles, params=p, fee_bps=charged["fee_bps"],
                    slippage_bps=charged["slippage_bps"], exits=exits_used,
                    funding_bps=nb_funding, trials=1, wf_blocks=0)
                return r["all"]

        def nearby_fn(res):
            return nearby.check(res["params"], res["all"], _run_nearby, cfg["rules"])
    _finish_backtest(args, s, res, cfg, source, ti, fp,
                     random_entry_fn=random_entry_fn, nearby_fn=nearby_fn)


def _finish_backtest(args, s, res, cfg, source, ti, fp,
                     random_entry_fn=None, nearby_fn=None, extra_says=(), record_extra=None) -> None:
    """Verdict, sentences, the run record and the printout: the same for every kind of run."""
    res["fingerprint"] = fp
    if res.get("deflated"):
        _attach_two_counts(res["deflated"], ti)
    res["data_source"] = source
    cfg_rules = cfg["rules"]
    res.update(backtest.verdict(res["all"], cfg_rules))
    if random_entry_fn is not None:
        res["random_entry"] = random_entry_fn(res)
    # Report-only: the nearby-settings check never touches the verdict or the pass rules, and
    # its neighbour backtests are NOT recorded as runs and are NOT counted as tried variants
    # (a neighbour is never chosen, only measured for robustness).
    if nearby_fn is not None:
        res["nearby"] = nearby_fn(res)
    res["says"].append(res["costs"]["says"])
    if res["costs"]["assumed"]:
        res.setdefault("warnings", []).append(res["costs"]["says"])
    res["says"].extend(extra_says)
    note = backtest.funding_note(res)
    if note:
        res["says"].append(note)
    if res.get("deflated", {}).get("says"):
        res["says"].append(res["deflated"]["says"])
    res["rules"] = dict(cfg_rules)
    res["rules_chosen_by_you"] = not state.rules_are_default()
    # Held-back data honesty: record that --holdout was used, with its window and result, and
    # say how many distinct versions of this strategy have now looked at an overlapping
    # held-back window. A second look by the same version is not a new look, so versions are
    # counted, not runs. No blocking and no sealed exam -- only an honest count.
    holdout_rec = _holdout_record(s, res, fp, args) if res.get("holdout") else None
    if holdout_rec:
        res["holdout"]["seen_by_versions"] = holdout_rec["seen_by_versions"]
        res["holdout"]["seen_says"] = holdout_rec["says"]
        res["says"].append(holdout_rec["says"])
    # A compact copy of the two-count deflated figures, so the page reads the same numbers the
    # chat printed without recomputing them.
    deflated_rec = None
    if res.get("deflated"):
        dd = res["deflated"]
        deflated_rec = {k: dd.get(k) for k in (
            "deflated_sharpe", "deflated_sharpe_lenient", "trials", "trials_strict",
            "trials_lenient", "trials_source", "variance_source", "says")}
    if not args.no_record:
        run = state.record_run(
            s.name,
            symbols=res.get("symbols") or [res.get("symbol")],
            timeframe=s.timeframe, params=res["params"], bars=res["bars"], costs=res["costs"],
            metrics=res["all"], out_of_sample=res["out_of_sample"],
            # the exact version of the strategy this run tested (see fingerprint.py); the trial
            # count and the variant count both read it, so old runs and new ones stay comparable
            fingerprint=fp,
            # the two-count luck figures, and the held-back window if --holdout was used
            deflated=deflated_rec,
            **({"holdout": holdout_rec} if holdout_rec else {}),
            # report-only edge checks, kept with the run so the page reads them back
            break_even=res.get("break_even"), buy_and_hold=res.get("buy_and_hold"),
            bad_luck=res.get("bad_luck"),
            # already downsampled to 240 points by the backtester. Comparing two tries is
            # the point of keeping a history, and two numbers without their curves is a
            # table, not a comparison.
            equity_curve=res["equity_curve"],
            # The detail page is a trade list or it is a table of five numbers. Kept here
            # rather than re-run on demand: a re-run reads today's candles, which is a
            # different test from the one the verdict was passed on.
            trades=res.get("trades"), from_ts=res.get("from_ts"), to_ts=res.get("to_ts"),
            skipped_entries=res.get("skipped_entries"), version=s.version,
            bars_per_year=res.get("bars_per_year"),
            verdict=res["verdict"], missed=res["missed"], says=res["says"],
            rules=dict(cfg_rules), data_source=source, exits=res.get("exits"),
            walk_forward=res.get("walk_forward"),
            changed_from_previous=list(args.changed or []),
            # only when --nearby ran, so a run saved without it is byte-for-byte as before
            **({"nearby": res["nearby"]} if res.get("nearby") else {}),
            **(record_extra or {}),
        )
        res["run"] = run["n"]
        if s.news_check and res["verdict"] == "pass" and "paper" in s.news_check["before"] and res.get("symbol"):
            res["next"] = (f"This strategy asks for a news check before paper. Look at the news, then record it: "
                           f"opentradingagents news-check {s.name} --symbol {res['symbol']}")
        # Record the backtest as an agent action too, so the dashboard's Agents feed can show it
        # with the acting agent's attribution. No keys, secrets, account or wallet ids: only the
        # strategy, market and the numbers.
        _m = res.get("all") or {}
        _oos = res.get("out_of_sample") or {}
        _costs = res.get("costs") or {}
        state.journal("backtest", **state.agent_tags(), strategy=s.name,
                      symbol=res.get("symbol"), symbols=res.get("symbols"),
                      timeframe=s.timeframe, data_source=source, bars=res.get("bars"),
                      fee_bps=_costs.get("fee_bps"), slippage_bps=_costs.get("slippage_bps"),
                      verdict=res.get("verdict"),
                      return_pct=_m.get("return_pct"), max_drawdown_pct=_m.get("max_drawdown_pct"),
                      oos_return_pct=_oos.get("return_pct"), oos_trades=_oos.get("trades"),
                      run=run["n"])
    # The nearby sentence is for THIS run's output, not the saved run: the shared report reads a
    # run's recorded `says`, and nothing from the robustness check (it can name a parameter, e.g.
    # the weakest one) belongs in a share. So it is added to the printed says only here, after the
    # run was recorded without it. The full result still rides under res["nearby"] for the page.
    if res.get("nearby", {}).get("says"):
        res["says"].append(res["nearby"]["says"])
    # How many distinct variants (params + code version + market/timeframe) have been tried,
    # and -- on a pass that was the best of many -- a plain caution that it is weaker evidence.
    # Computed even with --no-record, from the history plus this run, so the warning still
    # shows when nothing was saved.
    this_run = run if not args.no_record else {
        "fingerprint": fp,
        "params": res["params"], "version": res["version"], "timeframe": res["timeframe"],
        "symbols": res.get("symbols") or ([res["symbol"]] if res.get("symbol") else []),
        "verdict": res["verdict"],
    }
    all_runs = state.read_runs(s.name) + ([] if not args.no_record else [this_run])
    res["variants"] = variants.for_run(all_runs, this_run)
    if args.write:
        (s.path / "backtest.json").write_text(
            json.dumps({k: v for k, v in res.items() if k not in ("trades", "equity_curve")}, indent=2) + "\n")
    res.pop("equity_curve")
    if not args.trades:
        res.pop("trades")
    _print(res)


def cmd_promote(args) -> None:
    """Move a strategy a step along: on to paper, or on to real money at one venue."""
    if args.to == "paper":
        res = deployments.send_to_paper(args.name, args.symbol, tags=state.agent_tags())
    else:
        if not args.venue:
            raise SystemExit("--venue is needed for real money: which exchange or broker it trades on")
        ready = paper.check_ready(args.name, args.symbol, state.load_config(), args.anyway, venue=args.venue)
        res = deployments.go_live(args.name, args.symbol, args.venue, args.account, args.approval,
                                  tags=state.agent_tags(), checked=ready["track"].get("fingerprint"))
    st = versions.status(res)
    _print({"promoted": res, "running": deployments.for_strategy(args.name, args.symbol), "version": st,
            "says": (f"It runs version {st['short']}, the rules it was "
                     + ("tested on paper with" if args.to == "live" else "started with")
                     + ". An edit to its files reaches it only when the user switches it "
                       "(opentradingagents version-switch)."
                     + (" " + st["says"] if st.get("edited") else ""))})


def cmd_news_check(args) -> None:
    """The news check of one strategy and market: what to look for, or what was found.

    Without --result it prints the question and the backtest to weigh the news against. With it,
    it records the check, and on a yes before paper starts paper when this market passed."""
    s, symbol = spec.get(args.name), args.symbol.upper()
    if not s.news_check:
        raise SystemExit(f"{s.name} has no news check. Add `news_check: true` to its strategy.md to switch it on.")
    on_paper = any(d["mode"] == "paper" for d in deployments.for_strategy(s.name, symbol))
    step = args.step or ("live" if on_paper else "paper")
    if not args.result:
        _print({"status": newsgate.status(s.news_check, s.name, symbol, step),
                "brief": newsgate.brief(s, symbol, step),
                "history": newsgate.read(s.name, symbol, step)[-5:]})
        return
    run = newsgate.run_behind(state.read_runs(s.name), symbol)
    rec = newsgate.record(s.news_check, s.name, symbol, step, args.result, args.decision, args.reason or "",
                          [newsgate.parse_source(x) for x in args.source or []], args.recheck_hours,
                          run, state.agent_tags())
    st = newsgate.status(s.news_check, s.name, symbol, step)
    out = {"recorded": rec, "status": st}
    if st["ok"] and step == "paper" and not on_paper:
        if args.no_start:
            out["next"] = f"opentradingagents promote {s.name} --symbol {symbol}"
        elif newsgate.tested_and_passed(run, symbol):
            out["promoted"] = deployments.send_to_paper(s.name, symbol)
        else:
            out["next"] = (f"Paper was not started: {s.name} has no backtest on {symbol} that passed your rules. "
                           f"To run it anyway: opentradingagents promote {s.name} --symbol {symbol}")
    elif st["ok"] and step == "live":
        out["next"] = "The news check is done. Going live is still the user's own decision."
    elif st["state"] == "waiting_user":
        out["next"] = "Tell the user what you found. They answer in the dashboard."
    _print(out)


def cmd_news_checks(args) -> None:
    """Every news check on record, newest first, and what the held back ones would have done."""
    rows = newsgate.read(args.name)
    out = {"checks": rows[::-1][:args.last]}
    if args.held_back:
        out["held_back"] = [r for r in newsgate.held_back(state.load_config())
                            if args.name is None or r["strategy"] == args.name]
    _print(out)


def cmd_stop(args) -> None:
    """Stop real-money trading. Paper carries on, so the next live run is comparable."""
    _print({"stopped": deployments.stop_live(args.name, args.symbol, args.venue, tags=state.agent_tags()),
            "still_running": deployments.for_strategy(args.name, args.symbol)})


def cmd_discard(args) -> None:
    _print({"discarded": deployments.discard(args.name, args.symbol, tags=state.agent_tags())})


def cmd_deployments(args) -> None:
    rows = versions.annotate(deployments.summary())
    edited = [f"{r['strategy']} {r['symbol']}" for r in rows
              for d in ([r["paper"]] if r.get("paper") else []) + r["live"]
              if (d.get("version") or {}).get("edited")]
    problems = [f"{r['strategy']} {r['symbol']}" for r in rows
                for d in ([r["paper"]] if r.get("paper") else []) + r["live"]
                if (d.get("version") or {}).get("problem")]
    says = (f"{len(rows)} running. Each runs the version it was locked to (see `version` on each row)."
            + (f" Edited since they started, still on their locked version: {', '.join(sorted(set(edited)))}."
               f" Tell the user; `opentradingagents version-diff <name> --symbol <SYMBOL>` shows what changed."
               if edited else "")
            + (f" Opens no new trades, its saved copy cannot be used: {', '.join(sorted(set(problems)))}."
               if problems else ""))
    _print({"deployments": rows, "says": says})


def cmd_version_diff(args) -> None:
    """The version a running strategy is locked to, against its files now, line by line."""
    _print(versions.diff(args.name, args.symbol, "live" if args.venue else "paper", args.venue))


def cmd_version_switch(args) -> None:
    """Make a running strategy trade its edited files. Paper restarts its record from now; live
    goes through the checks of going live for this exact version."""
    try:
        res = versions.switch(args.name, args.symbol, "live" if args.venue else "paper", args.venue,
                              state.load_config(), anyway=args.anyway, confirmed=args.confirm_switch,
                              tags=state.agent_tags())
    except versions.SwitchRefused as e:
        _print({"error": str(e), "switched": False, "missing": e.missing, "says": str(e)})
        sys.exit(2)
    _print(res)


def cmd_version_trial(args) -> None:
    """Run an edited version of a running strategy on paper next to the one that runs, from the same
    candle, to see whether the edit helps by itself. ``start``, ``status`` or ``end``."""
    tags = state.agent_tags()
    try:
        if args.action == "start":
            if not args.name or not args.symbol:
                raise version_trial.TrialRefused("start needs the strategy and --symbol: opentradingagents "
                                                 "version-trial start <name> --symbol <SYMBOL>.", "usage")
            _print(version_trial.start(args.name, args.symbol, tags=tags))
        elif args.action == "status":
            _print(version_trial.status(args.name, args.symbol, ended=not args.running))
        else:
            if not args.name or not args.symbol or args.keep == args.drop:
                raise version_trial.TrialRefused("end needs the strategy, --symbol and one of --keep or --drop: "
                                                 "opentradingagents version-trial end <name> --symbol <SYMBOL> --drop, "
                                                 "or --keep --confirm-switch after the user said yes.", "usage")
            _print(version_trial.end(args.name, args.symbol, "keep" if args.keep else "drop",
                                     confirmed=args.confirm_switch, tags=tags))
    except versions.SwitchRefused as e:
        _print({"error": str(e), "step": "switch", "missing": e.missing, "says": str(e)})
        sys.exit(2)
    except version_trial.TrialRefused as e:
        _print({"error": e.says, "step": e.step, "says": e.says})
        sys.exit(2)


def cmd_version_lock(args) -> None:
    """Show, or switch on or off, the lock that keeps a running strategy on the version it started with."""
    if args.on == args.off:   # neither (or both): show
        cfg = state.load_config()
        on = versions.enabled(cfg)
        _print({"lock_version": on, "says": "On: a running strategy trades the version it started with until "
                                             "you switch it." if on else
                "Off: paper follows the files; a live row follows them only where the user agreed."})
        return
    try:
        _print(versions.set_lock(bool(args.on), confirmed=args.confirm_switch, tags=state.agent_tags()))
    except versions.SwitchRefused as e:
        _print({"error": str(e), "missing": e.missing, "says": str(e)})
        sys.exit(2)


def cmd_agent(args) -> None:
    """Show, save or clear the agent label this desk credits actions to.

    An agent often runs each command in a fresh shell, so an exported OPENTRADINGAGENTS_AGENT is
    lost between commands. A saved name survives. It is only a label for the journal: it grants no
    right, and a reserved word (such as "dashboard") is refused."""
    if args.clear:
        removed = state.clear_saved_agent_name()
        _print({"cleared": removed, **state.agent_source_detail()})
        return
    if args.set:
        saved = state.set_saved_agent_name(args.set)
        _print({"set": saved, **state.agent_source_detail()})
        return
    _print({**state.agent_source_detail(), "saved_name": state.saved_agent_name() or None})


def cmd_library(args) -> None:
    """Search the indicators and concepts a strategy can be built from.

    These are ingredients, not strategies: nothing here can be backtested until entry, exit
    and risk rules are written around it."""
    if args.slug:
        _print(library.get(args.kind, args.slug))
    elif args.families:
        _print(library.summary())
    else:
        _print(library.search(kind=args.kind, q=args.q or "", family=args.family,
                              sort=args.sort, limit=args.limit))


def cmd_paper(args) -> None:
    """What every forward test has done since it started, and whether it is ready."""
    cfg = state.load_config()
    if args.name:
        t = paper.track(args.name, args.symbol, cfg)
        _print({**t, "readiness": paper.readiness(t, cfg)})
    else:
        _print({"paper": paper.tracks(cfg)})


def cmd_stages(args) -> None:
    """Which of the four steps every strategy is on: describe, backtest, paper, live."""
    rows = deployments.stages()
    if args.stage:
        rows = [r for r in rows if r["stage"] == args.stage]
    _print({"steps": list(deployments.STAGES), "stages": rows})


def cmd_rules(args) -> None:
    """Show the pass rules, or change them. Moving one re-decides every strategy."""
    cfg = state.load_config()
    for pair in args.set or []:
        k, _, v = pair.partition("=")
        if k not in state.DEFAULT_CONFIG["rules"]:
            raise ValueError(f"unknown rule {k!r}. Known: {', '.join(state.DEFAULT_CONFIG['rules'])}")
        try:
            value = json.loads(v)
        except json.JSONDecodeError:
            value = v
        cfg = state.set_rule(k, value)
    out = {"rules": cfg["rules"], "chosen_by_you": not state.rules_are_default(),
           "config": str(state.config_path())}
    if args.reevaluate:
        out["strategies"] = dashboard.reevaluate(cfg["rules"])
    _print(out)


def cmd_runs(args) -> None:
    """Every backtest on record for a strategy, oldest first: what changed and what it did."""
    runs = state.read_runs(args.name)
    if args.name and not runs:
        raise SystemExit(f"no backtest on record for {args.name}. Run `backtest {args.name}` first.")
    # Variant context per run, grouped by strategy so each run's "best of N tried" is counted
    # against its own strategy's history, never across strategies.
    by_strat: dict = {}
    for r in runs:
        by_strat.setdefault(r.get("strategy"), []).append(r)
    rows = runs if args.full else [
        {k: r.get(k) for k in ("n", "strategy", "started_at", "symbols", "verdict", "missed",
                               "says", "changed_from_previous")}
        | {"metrics": {k: (r.get("metrics") or {}).get(k)
                       for k in ("return_pct", "sharpe", "max_drawdown_pct", "trades", "profit_factor")}}
        for r in runs]
    for row, r in zip(rows, runs):
        row["variants"] = variants.for_run(by_strat.get(r.get("strategy")) or [r], r)
    if args.name:
        _print({"strategy": args.name, "variants": variants.summary(runs), "runs": rows})
    else:
        _print(rows)


def cmd_share(args) -> None:
    """Turn a saved backtest run or a paper track into a short Markdown report and a
    pre-filled GitHub issue URL. Prints the whole report; never submits anything.

    Also the home of the share-offer memory: --never-ask turns the offer off, --decline
    remembers a "no" for one result, and --should-offer tells the agent whether to offer."""
    # offer memory, none of which needs a strategy except --decline / --should-offer
    if args.never_ask:
        _print({"share": state.set_never_ask(True),
                "says": "The agent will not offer to share results again. "
                        "Run `share <strategy>` yourself whenever you want to."})
        return
    if args.should_offer:
        if not args.name:
            raise SystemExit("--should-offer needs a strategy name")
        key = share.share_key(args.name, args.symbol, args.run, args.paper)
        _print({"key": key, "offer": state.should_offer_share(key), **state.share_prefs()})
        return
    if args.decline:
        if not args.name:
            raise SystemExit("--decline needs a strategy name")
        key = share.share_key(args.name, args.symbol, args.run, args.paper)
        _print({"declined": key, "share": state.remember_share_decline(key)})
        return
    if not args.name:
        raise SystemExit("share needs a strategy name, or --never-ask")
    cfg = state.load_config()
    res = share.build(args.name, cfg, symbol=args.symbol, run=args.run, is_paper=args.paper,
                      note=args.note or "")
    out = {"report": res["report"], "url": res["url"], "title": res["title"],
           "label": res["label"], "url_truncated": res["url_truncated"],
           "nothing_submitted": True}
    if res["warnings"]:
        out["warnings"] = res["warnings"]
    if args.out:
        Path(args.out).write_text(res["report"] + "\n")
        out["written_to"] = args.out
    if args.copy:
        out["copied"] = _to_clipboard(res["report"])
    if args.open:
        # Opens the pre-filled new-issue page in the browser. The user still presses Submit;
        # nothing is sent from here.
        import webbrowser
        webbrowser.open(res["url"])
        out["opened"] = True
    _print(out)


def _to_clipboard(text: str) -> bool:
    """Copy the report to the clipboard where a tool for it exists (pbcopy on macOS, xclip
    or wl-copy on Linux). Returns whether it worked, so the caller can fall back to --out."""
    import shutil
    import subprocess
    for cmd in (["pbcopy"], ["xclip", "-selection", "clipboard"], ["wl-copy"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode(), check=True)
                return True
            except Exception:  # noqa: BLE001
                return False
    return False


def cmd_signal(args) -> None:
    s = spec.get(args.name)
    if s.is_universe:
        raise SystemExit(deployments.universe_refusal(s.name))
    candles = _candles(args, s, state.load_config(), s.lookback)
    sig = s.generate(candles[-s.lookback:], args.position, _params(args.param))
    _print({"strategy": s.name, "symbol": args.symbol.upper(), "bar_ts": candles[-1]["ts"],
            "close": candles[-1]["close"], **sig})


def cmd_profile(args) -> None:
    """The onboarding interview: the questions, the answers, and what is still missing.

    Read this before asking anything. `missing` is the only list worth interviewing about -
    a returning user must never be asked something they have already answered."""
    if args.set:
        out = None
        for pair in args.set:
            k, _, v = pair.partition("=")
            if k == "rules":           # rules=sharpe_min:1.2,trades_min:40
                v = {a.partition(":")[0]: a.partition(":")[2]
                     for a in v.split(",") if a}
            elif k == "notes":
                state.set_profile(notes=v)
                continue
            out = state.answer(k, v)
        _print(out or state.onboarding())
        return
    out = state.onboarding()
    if not args.questions:
        out.pop("questions")
    _print(out)


def cmd_limits(args) -> None:
    """Show the hard limits, or change them to what the user actually chose."""
    cfg = state.load_config()
    proposed = {}
    for pair in args.set or []:
        k, _, v = pair.partition("=")
        if k not in state.DEFAULT_CONFIG["limits"]:
            raise ValueError(f"unknown limit {k!r}. Known: {', '.join(state.DEFAULT_CONFIG['limits'])}")
        try:
            value = json.loads(v)
        except json.JSONDecodeError:
            value = v
        # A bad value for an exposure cap (0, a fractional position count) is refused here
        # with a plain sentence, before anything is written.
        proposed[k] = risk.validate_limit(k, value)
    changed = {}
    if proposed:
        # The CLI may only tighten. If any value in this command loosens a limit (or sets the
        # floor for the first time), refuse the whole command, write nothing, and say where to
        # go. Loosening is a decision the user makes in the dashboard, not the agent's to make.
        refusal = state.limits_loosening_reason(proposed, cfg["limits"])
        if refusal:
            raise ValueError(refusal)
        for k, value in proposed.items():
            cfg = state.set_limit(k, value)
            changed[k] = value
    if changed:
        # record which agent set these, so the Desk's recent-actions panel can say so (a person
        # typing the command themselves is attributed to "agent", not to any named agent)
        trader._journal("limits_set", changed=changed, **state.agent_tags())
    # Show any pause running right now (so `limits --set` output can say whether a pause it just
    # switched on is already pausing), through the same function the dashboard uses.
    rows, torn = trader._journal_rows()
    conns = list(state.read_json(trader.CONNECTIONS, {}))
    _print({"limits": cfg["limits"], "chosen_by_you": not state.limits_are_default(),
            "config": str(state.config_path()),
            "pauses": pauses.snapshot(conns, rows, torn, cfg["limits"], time.time())})


def cmd_market(args) -> None:
    """What a symbol is on a venue: base, quote, kind, tick, lot, minimum order."""
    cfg = state.load_config()
    ad = None
    if args.connection:
        ad = trader.Trader(cfg).adapter(args.connection)
    _print(markets.resolve(args.symbol, ad, args.connection).as_dict())


def cmd_trading(args) -> None:
    """Read-only trading status. Connecting exchanges and entering keys happens ONLY in the dashboard."""
    cfg = state.load_config()
    t = trader.Trader(cfg)
    summ = t.summary()
    bets = dashboard.effective_bets_for(cfg, summ["positions"]) if summ["positions"] else None
    _print({**summ, "floors": t.floors(), "effective_bets": bets})


def cmd_risk(args) -> None:
    """How likely each account is to reach its loss floor, given the room left and how the
    deployed strategies actually trade. Report-only: it changes no limit and names no single
    number as the answer. It reads account balances, which means a call to each venue, the
    same read ``trading`` does."""
    cfg = state.load_config()
    t = trader.Trader(cfg)
    _print(floor_odds.reports(cfg, t, n_trades=args.trades, paths=args.paths))


def cmd_trade(args) -> None:
    """Set how a running strategy trades. Keys and connections are dashboard-only."""
    if args.remove:
        if not args.connection:
            _print({"error": "--remove needs --connection: say which connection to take off the strategy"})
            sys.exit(2)
        _print({"removed": deployments.remove_from_entry(args.name, args.symbol, args.connection,
                                                         tags=state.agent_tags())})
        return
    if not args.mode:
        _print({"error": "give --mode off|ask|auto, or --remove --connection <name>"})
        sys.exit(2)
    if args.mode == "auto" and not args.confirm_auto:
        conns = trader.Trader(state.load_config()).connections()
        c = conns.get(args.connection) if args.connection else (next(iter(conns.values())) if len(conns) == 1 else {})
        where = f"{(c or {}).get('exchange')} ({'TESTNET / demo money' if (c or {}).get('testnet') else 'REAL MONEY'})" \
            if c else "the chosen connection"
        _print({"error": f"Auto places orders on {where} without asking. Confirm with the user in the chat, "
                         f"then re-run with --confirm-auto."})
        sys.exit(2)
    _print(dashboard.set_trade_settings(args.name, args.symbol, args.connection, args.mode, **state.agent_tags()))


def cmd_kill(args) -> None:
    _print(trader.Trader(state.load_config()).kill(True, **state.agent_tags()))


def cmd_unkill(args) -> None:
    _print(trader.Trader(state.load_config()).kill(False, **state.agent_tags()))


def cmd_scan(args) -> None:
    res = dashboard.scan_active(state.load_config())
    if not res["rows"] and not res["errors"]:
        _print({"active": [], "hint": "Nothing is active. Use `opentradingagents promote <strategy> --symbol <SYMBOL>`.",
                "written": [name for name in spec.discover()]})
        return
    _print({"errors": res["errors"],
            "active": [{k: r.get(k) for k in ("strategy", "symbol", "timeframe", "state", "price", "signal",
                                              "open_trade")} for r in res["rows"]],
            "recent_signals": res["signal_log"][:10]})


def cmd_activate(args) -> None:
    """The old name for sending a strategy to paper, kept so older instructions still work."""
    _print({"promoted": deployments.send_to_paper(args.name, args.symbol, tags=state.agent_tags())})


def cmd_deactivate(args) -> None:
    """The old name for discarding. A real position it holds is left to its stop at the
    exchange, because nothing is deciding for it any more."""
    _print({"discarded": deployments.discard(args.name, args.symbol, tags=state.agent_tags())})


def cmd_active(args) -> None:
    _print(deployments.listed(dashboard.watched()))


def _emit_review(report, text: bool) -> None:
    if text:
        sys.stdout.write(review.render_text(report) + "\n")
    else:
        _print(report)


def cmd_review(args) -> None:
    cfg = state.load_config()
    current = cfg.get("review") or {}

    if args.schedule is not None:
        if args.schedule == "__show__":
            _print({"review": review.validate_schedule(current)})
            return
        proposed = dict(current)
        proposed["every"] = args.schedule
        if args.interval_days is not None:
            proposed["interval_days"] = args.interval_days
        if args.weekday is not None:
            proposed["weekday"] = args.weekday
        if args.at is not None:
            proposed["at"] = args.at
        if args.timezone is not None:
            proposed["timezone"] = args.timezone
        if args.days is not None:
            proposed["days"] = args.days
        norm = review.validate_schedule(proposed)   # raises ValueError on bad input
        for k in ("every", "interval_days", "weekday", "at", "timezone", "days", "keep"):
            state.set_config_path(f"review.{k}", norm[k])
        _print({"review": norm,
                "note": "schedule updated. The review is read-only: it never places, closes "
                        "or changes any order, mode, limit or connection."})
        return

    if args.latest:
        report = review.latest()
        if report is None:
            _print({"error": "no review has been stored yet. Run `opentradingagents review` to make "
                             "one, or turn on a schedule with `review --schedule daily`."})
            return
        _emit_review(report, args.text)
        return

    report = review.build(days=(args.days if args.days is not None else 7), since=args.since,
                          connection=args.connection, strategy=args.strategy)
    _emit_review(report, args.text)


def cmd_lessons(args) -> None:
    """The short list of what past work taught, read before building the next strategy, or change it.

    No flag lists; --add/--edit/--remove change it. The listing wraps the lessons in a notice that
    they are notes, not instructions, and never change limits, trading modes, permissions or rules."""
    if args.add is None and args.edit is None and (args.about is not None or args.strategy is not None):
        raise ValueError("--about and --strategy go with --add or --edit")
    if args.add is not None:
        _print(lessons.add(args.add, about=args.about, strategy=args.strategy))
    elif args.edit is not None:
        lesson_id, text = args.edit
        kw = {"about": args.about} if args.about is not None else {}
        if args.strategy is not None:
            kw["strategy"] = args.strategy
        _print(lessons.edit(lesson_id, text, **kw))
    elif args.remove is not None:
        _print(lessons.remove(args.remove))
    else:
        _print(lessons.load())


def cmd_dashboard(args) -> None:
    state.init_config()
    dashboard.serve(state.load_config(), args.host, args.port, args.open)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="opentradingagents", description="Run portable trading strategies from any coding agent.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}",
                   help="print the version and exit")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        return sp

    sp = add("init", cmd_init, "create ~/.opentradingagents/config.yaml with default hard limits")
    sp.add_argument("--force", action="store_true")
    sp = add("list", cmd_list, "list strategies")
    sp.add_argument("--sources", action="store_true", help="list candle sources instead")
    sp.add_argument("--universes", action="store_true",
                    help="list the named lists of markets for a pooled backtest instead")
    sp = add("show", cmd_show, "show one strategy")
    sp.add_argument("name")
    sp = add("validate", cmd_validate, "validate strategy folders")
    sp.add_argument("names", nargs="*")

    sp = add("backtest", cmd_backtest, "backtest a strategy")
    sp.add_argument("name")
    sp.add_argument("--symbol")
    sp.add_argument("--symbols",
                    help="A,B,C: test a single-market rule on each market and judge the pooled "
                         "result; for a strategy that ranks markets against each other, its markets")
    sp.add_argument("--universe", metavar="LIST",
                    help="a pooled run over a named list of markets (see `list --universes`)")
    sp.add_argument("--all-markets", action="store_true",
                    help="a pooled run over every market in the strategy's markets:")
    sp.add_argument("--bars", type=int, default=3000)
    sp.add_argument("--data", help="a source name (see `opentradingagents list --sources`), csv:<path> or -")
    sp.add_argument("--param", action="append", help="override a param, e.g. --param fast=12")
    sp.add_argument("--venue", help="charge this venue's usual costs: a venue name or one of your "
                                    "connections (default: the venue it trades on, else execution.venue, "
                                    "else your only connected venue)")
    sp.add_argument("--fee-bps", type=float, default=None,
                    help="fee per side in bps, in place of the venue's. 0 runs with no fee")
    sp.add_argument("--slippage-bps", type=float, default=None,
                    help="slippage per side in bps, in place of the venue's. 0 runs with none")
    sp.add_argument("--funding-bps", type=float, default=0.0,
                    help="perpetual funding in bps per 8 hours on position notional; positive means "
                         "longs pay shorts. Pro-rated by bar duration. Leave 0 for spot markets")
    sp.add_argument("--write", action="store_true", help="write backtest.json into the strategy folder")
    sp.add_argument("--trades", action="store_true", help="include the trade list")
    sp.add_argument("--changed", action="append", metavar="LINE",
                    help="what changed since the last try, in plain words (repeatable)")
    sp.add_argument("--no-record", action="store_true", help="do not add this run to the history")
    sp.add_argument("--trials", type=int, metavar="N",
                    help="set how many ideas were tried by hand, for the deflated Sharpe, "
                         "overriding both counts (default: the distinct versions on distinct "
                         "markets as the strict end, the distinct strategies as the lenient end)")
    sp.add_argument("--holdout", type=float, metavar="PCT",
                    help="carve the last PCT%% of bars off as an untouched final slice, "
                         "reported separately; the usual split runs on the rest")
    sp.add_argument("--time-limit", metavar="BARS|DURATION",
                    help="close a trade after this many bars (or a duration like 2d) if neither stop nor "
                         "target hit; 'off' switches the strategy's own time limit off for this run")
    sp.add_argument("--random-entry", nargs="?", const=500, type=int, metavar="RUNS",
                    help="also run a random-entry baseline (default 500 runs) to test whether the "
                         "entry signal adds anything beyond the stops, holding times and costs")
    sp.add_argument("--random-entry-seed", type=int, default=0,
                    help="seed for the random-entry baseline so it is reproducible (default 0)")
    sp.add_argument("--nearby", action="store_true",
                    help="also check nearby settings: nudge each numeric parameter by -20/-10/+10/+20%% "
                         "one at a time and report how many neighbours still make money at half the "
                         "steadiness or better. Report-only robustness check, not an optimiser; it "
                         "never names a best setting and never changes the verdict")
    sp.add_argument("--trail", metavar="ACTIVATION_R:DISTANCE_R",
                    help="trail the stop DISTANCE_R stop-distances behind the best close once the trade is "
                         "ACTIVATION_R in profit, e.g. 1.0:0.5; 'off' switches the strategy's own trail off")
    sp.add_argument("--wf-blocks", type=int, default=5, metavar="K",
                    help="walk-forward: how many later test blocks to report the fixed rule over (default 5)")
    sp.add_argument("--wf-min-gap", type=int, default=1, metavar="BARS",
                    help="smallest embargo gap before each walk-forward block, in bars; the gap is the "
                         "larger of this and the strategy's typical holding time (default 1)")
    sp.add_argument("--no-walk-forward", action="store_true",
                    help="skip the walk-forward report")
    sp.add_argument("--oos-gap", default="0", metavar="BARS|auto",
                    help="embargo gap between the in-sample and out-of-sample parts; 'auto' sizes it from "
                         "the typical holding time. Default 0 keeps older runs comparable")

    sp = add("signal", cmd_signal, "compute the current signal (no orders)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--data", help="a source name (see `opentradingagents list --sources`), csv:<path> or -")
    sp.add_argument("--position", default="flat", choices=["flat", "long", "short"])
    sp.add_argument("--param", action="append")

    sp = add("trade", cmd_trade, "set trading for an active strategy: off | ask | auto (keys only in the dashboard)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--mode", choices=["off", "ask", "auto"],
                    help="off | ask | auto for this connection (adds it if new)")
    sp.add_argument("--connection", help="connection name (defaults to the current or only one)")
    sp.add_argument("--remove", action="store_true",
                    help="take --connection off the strategy (refused while it holds a position)")
    sp.add_argument("--confirm-auto", action="store_true", help="required for auto, after the user confirmed")

    sp = add("profile", cmd_profile, "what onboarding learned about this user; --set to record it")
    sp.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="e.g. --set experience=some --set venues=binance,fortell "
                         "--set risk_per_trade_usd=10 --set rules=sharpe_min:1.2,trades_min:40. "
                         "Money answers can only tighten a limit, like limits --set; the floor is "
                         "set in the dashboard")
    sp.add_argument("--questions", action="store_true",
                    help="include the questions themselves, with their options")
    sp = add("limits", cmd_limits, "show the hard limits, or set them to what the user chose")
    sp.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="e.g. --set max_risk_per_trade_usd=1 --set max_daily_loss_usd=2")
    sp = add("promote", cmd_promote, "send a strategy to paper, or to real money at a venue")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--to", choices=["paper", "live"], default="paper")
    sp.add_argument("--venue", help="the connection to trade on (real money only)")
    sp.add_argument("--account")
    sp.add_argument("--approval", choices=["ask", "auto"], default="ask",
                    help="ask before every order, or let it trade on its own")
    sp.add_argument("--anyway", action="store_true",
                    help="go live even though the forward test is not ready yet")

    sp = add("version-diff", cmd_version_diff,
             "what changed in a running strategy's files since the version it is locked to")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--venue", help="the live row at this venue (default: the paper row)")
    sp = add("version-switch", cmd_version_switch,
             "make a running strategy trade its edited files (paper restarts its record; live is checked)")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--venue", help="switch the live row at this venue (default: the paper row)")
    sp.add_argument("--confirm-switch", action="store_true", help="required, after the user said yes")
    sp.add_argument("--anyway", action="store_true",
                    help="live only: switch although the backtest or the paper record of this version is not "
                         "there yet, after the user read that")
    sp = add("version-trial", cmd_version_trial,
             "run an edited strategy on paper next to the version that runs, from the same candle "
             "(start, status, end)")
    sp.add_argument("action", choices=["start", "status", "end"])
    sp.add_argument("name", nargs="?")
    sp.add_argument("--symbol")
    sp.add_argument("--keep", action="store_true", help="end: switch paper to the candidate (live does not move)")
    sp.add_argument("--drop", action="store_true", help="end: drop the candidate; nothing that runs changes")
    sp.add_argument("--confirm-switch", action="store_true", help="needed with --keep, after the user said yes")
    sp.add_argument("--running", action="store_true", help="status: only the trials that run now")
    sp = add("version-lock", cmd_version_lock,
             "whether running strategies stay on the version they started with (on by default)")
    sp.add_argument("--on", action="store_true", help="lock every row that follows the files to them as they are now")
    sp.add_argument("--off", action="store_true", help="paper follows the files again (live needs --confirm-switch)")
    sp.add_argument("--confirm-switch", action="store_true",
                    help="with --off while anything runs live, after the user said yes")

    sp = add("news-check", cmd_news_check, "the optional news check before paper or live: what to look for, "
                                           "or record what you found")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--step", choices=list(newsgate.STEPS), help="default: the next step this market would take")
    sp.add_argument("--result", choices=list(newsgate.RESULTS),
                    help="clear: nothing found that makes the backtest misleading | concern: something was")
    sp.add_argument("--decision", choices=list(newsgate.DECISIONS),
                    help="for a concern the agent decides: go on, wait and look again, or reject")
    sp.add_argument("--reason", help="why, in plain words (needed for a concern)")
    sp.add_argument("--source", action="append", metavar='"URL | title | date"',
                    help="where you looked (repeatable, at least one)")
    sp.add_argument("--recheck-hours", dest="recheck_hours", type=float,
                    help="with --decision wait: when to look again (default 24)")
    sp.add_argument("--no-start", dest="no_start", action="store_true",
                    help="only record the check; do not start paper on a yes")
    sp = add("news-checks", cmd_news_checks, "the news checks on record")
    sp.add_argument("name", nargs="?")
    sp.add_argument("--last", type=int, default=20)
    sp.add_argument("--held-back", dest="held_back", action="store_true",
                    help="also show what the strategies still held back would have done on paper since")
    sp = add("stop", cmd_stop, "stop real-money trading; paper keeps running as the control")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp.add_argument("--venue", help="just this venue; otherwise every live venue")

    sp = add("discard", cmd_discard, "stop running a strategy at all -- the only way out")
    sp.add_argument("name")
    sp.add_argument("--symbol")

    sp = add("deployments", cmd_deployments, "what is running: paper, live, or both")

    sp = add("agent", cmd_agent, "show, save or clear the agent name this desk credits actions to")
    sp.add_argument("--set", metavar="NAME",
                    help="save the agent label (letters, digits, dash, dot, underscore; e.g. grokbot)")
    sp.add_argument("--clear", action="store_true", help="remove the saved agent label")

    sp = add("library", cmd_library, "indicators and concepts to build a strategy from (by LuxAlgo)")
    sp.add_argument("--kind", choices=list(library.KINDS), default="indicators")
    sp.add_argument("--q", help="search names, descriptions, aliases and linked concepts")
    sp.add_argument("--family")
    sp.add_argument("--sort", choices=["popular", "newest", "name"], default="popular")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--slug", help="one item in full, with its article and code")
    sp.add_argument("--families", action="store_true", help="what is in the library, by family")

    sp = add("paper", cmd_paper, "what each forward test has done, and whether it is ready for real money")
    sp.add_argument("name", nargs="?")
    sp.add_argument("--symbol")

    sp = add("stages", cmd_stages, "which of the four steps each strategy is on")
    sp.add_argument("--stage", choices=list(deployments.STAGES))

    sp = add("rules", cmd_rules, "show the pass rules a backtest must clear, or set them")
    sp.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="e.g. --set sharpe_min=1.2 --set trades_min=40")
    sp.add_argument("--reevaluate", action="store_true",
                    help="re-decide every strategy's latest run against these rules")

    sp = add("runs", cmd_runs, "the backtests on record for a strategy: what changed, what it did")
    sp.add_argument("name", nargs="?")
    sp.add_argument("--full", action="store_true", help="every field, not just the summary")

    sp = add("share", cmd_share, "turn a backtest run or paper track into a shareable report + issue URL")
    sp.add_argument("name", nargs="?", help="the strategy whose result to share")
    sp.add_argument("--symbol", help="which market's result (defaults to the run's or the first market)")
    sp.add_argument("--run", type=int, help="a specific backtest run number (default: the latest)")
    sp.add_argument("--paper", action="store_true", help="share the paper (forward test) track instead")
    sp.add_argument("--note", help="the trader's own words on why it failed or passed")
    sp.add_argument("--open", action="store_true", help="open the pre-filled issue page (you still press Submit)")
    sp.add_argument("--copy", action="store_true", help="copy the full report to the clipboard")
    sp.add_argument("--out", metavar="PATH", help="write the full report to a file")
    sp.add_argument("--never-ask", dest="never_ask", action="store_true",
                    help="turn off the agent's offer to share results, everywhere")
    sp.add_argument("--decline", action="store_true", help="remember a 'no' for this one result")
    sp.add_argument("--should-offer", dest="should_offer", action="store_true",
                    help="print whether the agent may offer to share this result")

    sp = add("market", cmd_market, "what a symbol is: base, quote, kind, tick size, minimum order")
    sp.add_argument("symbol")
    sp.add_argument("--connection", help="ask this exchange; without it, only the symbol is parsed")
    add("trading", cmd_trading, "trading status: connections (no keys), positions, approvals, journal")
    sp = add("risk", cmd_risk, "odds of reaching each account's loss floor, at the current risk and smaller (report-only)")
    sp.add_argument("--trades", type=int, default=floor_odds.N_TRADES,
                    help=f"how many trades ahead to simulate (default {floor_odds.N_TRADES})")
    sp.add_argument("--paths", type=int, default=floor_odds.PATHS,
                    help=f"how many Monte Carlo paths (default {floor_odds.PATHS})")
    add("kill", cmd_kill, "kill switch ON: skip pending approvals, close every position opentradingagents opened")
    add("unkill", cmd_unkill, "kill switch OFF")

    sp = add("activate", cmd_activate, "the old name for promote --to paper")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    sp = add("deactivate", cmd_deactivate, "the old name for discard")
    sp.add_argument("name")
    sp.add_argument("--symbol", required=True)
    add("active", cmd_active, "what is being watched, and how each one trades")
    add("scan", cmd_scan, "evaluate every active pair once and print signals")
    sp = add("review", cmd_review, "an honest review of your own trading journal, or set it on a schedule")
    sp.add_argument("--days", type=int, default=None,
                    help="how many days back to look (default 7); also sets the window when scheduling")
    sp.add_argument("--since", help="look back from this date instead, YYYY-MM-DD (UTC)")
    sp.add_argument("--connection", help="only trades on this connection")
    sp.add_argument("--strategy", help="only trades from this strategy")
    sp.add_argument("--text", action="store_true", help="a readable report instead of JSON")
    sp.add_argument("--latest", action="store_true", help="print the latest stored report")
    sp.add_argument("--schedule", nargs="?", const="__show__",
                    choices=["__show__", "off", "daily", "weekly", "days"],
                    help="set the automatic cadence: off | daily | weekly | days (every N days); "
                         "alone, it shows the current schedule. Read-only, so it is allowed here")
    sp.add_argument("--interval-days", dest="interval_days", type=int,
                    help="for --schedule days: run every N days (1 = daily), anchored to the last run")
    sp.add_argument("--weekday", type=int, help="for --schedule weekly: 0 = Monday .. 6 = Sunday")
    sp.add_argument("--at", help="local time of day to run, HH:MM (e.g. 00:00)")
    sp.add_argument("--timezone", help="IANA time zone for --at, e.g. Asia/Kolkata (default UTC)")

    sp = add("lessons", cmd_lessons, "what past work taught: a short list read before the next strategy")
    one = sp.add_mutually_exclusive_group()
    one.add_argument("--add", metavar="TEXT", help="add a lesson (one line)")
    one.add_argument("--edit", nargs=2, metavar=("ID", "TEXT"), help="replace a lesson's text")
    one.add_argument("--remove", metavar="ID", help="remove a lesson by id")
    sp.add_argument("--about", metavar="LABEL",
                    help="a short label for --add/--edit, e.g. commodities, 4h crypto, costs")
    sp.add_argument("--strategy", metavar="NAME",
                    help="attach the numbers from this strategy's latest recorded run")

    sp = add("dashboard", cmd_dashboard, "open the live dashboard (active strategies, signals, history)")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--open", action="store_true", help="open the browser")
    return p


def main(argv: Optional[List[str]] = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except (spec.SpecError, ValueError, RuntimeError, OSError) as e:
        _print({"error": str(e)})
        sys.exit(2)


if __name__ == "__main__":
    main()
