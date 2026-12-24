"""Turns opentradingagents signals into exchange orders through an adapter (CCXT or local).

Per active strategy the user picks a connection and a mode:
  off  - signals only, never touches the exchange (default)
  ask  - every ENTRY waits for Approve/Skip in the dashboard; it expires with the signal
  auto - entries are placed immediately
Exits of positions opentradingagents opened are always placed immediately (ask and auto); the
stop-loss sits on the exchange from the moment the position opens.

Files in ~/.opentradingagents: connections.json (no keys), positions.json (what opentradingagents opened),
approvals.json, trades.jsonl (append-only journal), kill.json, day_equity.json.
"""
import json
import math
import os
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from . import adapters, exits, markets, pauses, risk, secrets, signals, state, switchoff

CONNECTIONS, POSITIONS, APPROVALS, JOURNAL = "connections.json", "positions.json", "approvals.json", "trades.jsonl"
CHECKS = "checks.json"   # per connection: when its positions were last read at the venue, and how it went
#: A connection with nothing of ours open is still read (for positions opened elsewhere on the
#: account), but no more often than this: every read counts against a metered key.
IDLE_CHECK_EVERY = 300.0
MODES = ("off", "ask", "auto")
# A close the venue refuses (a 5xx, a rate limit, a refusal on slippage) is tried again by
# reconcile: after these many seconds (the reconcile loop ticks every 15 s), six attempts in
# about three minutes. Then a loud "close_failed", and a retry every CLOSE_RETRY_SLOW seconds
# for as long as the position is open. The record is never dropped; its stop stays at the venue.
CLOSE_RETRY_DELAYS = (15, 15, 30, 60, 60)
CLOSE_RETRY_SLOW = 120
# On a venue that lists its closed deals, the deals since a position opened must cover at least
# this share of it to prove it closed: a part taken off earlier is not the close of the rest.
DEAL_COVERS = 0.9
# A venue read that does not show an open position is not enough to book it closed: one read
# can miss positions that are still open (seen live while the user closed other positions by
# hand). Reconcile books the close only after MISS_CONFIRM_READS reads in a row miss it, each
# a fresh read at least MISS_CONFIRM_SECONDS after the one before.
MISS_CONFIRM_READS = 2
MISS_CONFIRM_SECONDS = 5.0
# While the venue still reports a stop or target of a missing position active, it is kept open,
# but not forever: a venue may leave the sibling order live after a stop or target fills. Once
# the position has been missing for this long without a break, it is booked closed anyway and
# its leftover orders are cancelled.
MISS_PROTECTED_MAX_SECONDS = 600.0
# Misses count as one run only while the reads go on: when more than this many seconds (or three
# of the connection's reconcile intervals, if longer) pass between two reads that miss it (the
# computer slept, the venue or the network was down), the count and the clock above start over.
MISS_GAP_SECONDS = 120.0
# A close the venue made is labelled a stop or a target hit only when its exit price is within
# this fraction of the entry-to-stop distance of that level; otherwise "closed at the exchange".
LABEL_TOLERANCE = 0.25
# The daily loss (limits.max_daily_loss_usd) is what each account is worth now against what it
# was worth when the UTC day began, so fees, funding and open trades count, not only closed
# trades. Kept here per connection: {"day", "start", "start_at", "last", "last_at"}.
DAY_EQUITY = "day_equity.json"
DAY_EQUITY_SAVE_SECONDS = 60.0   # an unchanged reading is written again only this often


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


class TradeError(RuntimeError):
    pass


#: The simulated exit that is the strategy's own decision, and the only one caught up when the
#: live engine missed it. Not caught up: a simulated stop, stop gap or target (the venue runs
#: the real stop and target on its own prices), a trailing stop (the live trail is a stop at
#: the venue too: ``manage_exits`` moves it from the best close since entry, and the venue
#: fills it), and a time limit (``manage_exits`` counts bars from the live position's own
#: open and closes it at the limit, also after a sleep).
SIGNAL_EXIT = "signal"


def missed_exit(pos: Dict, strategy: str, symbol: str, timeframe: str, candle_ts: List[int],
                sim_trades: List[Dict], now_side: Optional[str] = None) -> Tuple[Optional[Dict], str]:
    """Whether the live position ``pos`` came from a trade that the strategy's simulated
    history shows has since ended by an exit SIGNAL, and so should be closed now. Returns
    (that simulated trade, why) or (None, why not). Strict, because a wrong close costs money:

    * same strategy and market, the position's own timeframe when it was recorded, its fill
      confirmed (not provisional);
    * its entry signal (``pos["signal"]``: ``strategy:symbol:bar_ts:enter_side``) names a bar
      in ``candle_ts``, and the simulated trade on the same side filled on the very next candle
      (where the simulation fills a signal), exactly one such trade;
    * that trade ended by an exit signal (``SIGNAL_EXIT``), on a bar later than its entry;
    * the strategy is not on the same side again now (``now_side``: the side of its open or
      about to fill simulated trade). Then the position is what the strategy wants today, and
      its next exit signal closes it: closing it here would only pay the costs twice.

    Anything else, including a simulated stop, target, trailing stop or time limit, an open
    simulated trade, a missing or malformed signal id, or an entry older than the history, is
    (None, reason)."""
    if pos.get("strategy") != strategy:
        return None, "another strategy's position"
    if str(pos.get("symbol") or "").upper() != symbol.upper():
        return None, "another market"
    if pos.get("provisional"):
        return None, "its fill is not confirmed yet"
    if pos.get("timeframe") and pos["timeframe"] != timeframe:
        return None, f"opened on {pos['timeframe']}, the strategy now runs on {timeframe}"
    side = pos.get("side")
    sid = pos.get("signal")
    if side not in ("long", "short") or not isinstance(sid, str):
        return None, "no entry signal on record"
    prefix, _, rest = sid.rpartition(":")
    head, _, bar = prefix.rpartition(":")
    if head != f"{strategy}:{symbol}" or rest != f"enter_{side}":
        return None, f"entry signal {sid!r} does not match this strategy, market and side"
    try:
        bar_ts = int(bar)
    except ValueError:
        return None, f"entry signal {sid!r} has no bar time"
    ts = sorted(int(x) for x in candle_ts)
    try:
        i = ts.index(bar_ts)
    except ValueError:
        return None, "its entry bar is not in the strategy's history"
    if i + 1 >= len(ts):
        return None, "its entry has not filled in the strategy's history yet"
    fill_ts = ts[i + 1]
    same = [t for t in sim_trades or [] if t.get("entry_ts") == fill_ts and t.get("side") == side]
    if len(same) != 1:
        return None, ("no closed simulated trade from that entry (it may still be open there, or the "
                      "simulation never took it)" if not same
                      else "more than one simulated trade from that entry")
    t = same[0]
    if t.get("exit_reason") != SIGNAL_EXIT:
        return None, ("its simulated trade is still open" if t.get("exit_reason") == "end"
                      else f"its simulated trade ended by {t.get('exit_reason')}, which is not caught up here")
    exit_ts = t.get("exit_ts")
    if not (isinstance(exit_ts, (int, float)) and not isinstance(exit_ts, bool) and exit_ts > fill_ts):
        return None, "the simulated exit is not after the entry"
    if now_side == side:
        return None, f"the strategy left that trade but is {side} again now; its next exit closes this position"
    return t, "the trade it came from ended by an exit signal the live engine missed"


def _journal(event: str, **fields) -> Dict:
    """Append one entry. One write call on a file opened for appending, so entries from two
    processes never interleave; and if the last entry was cut off (a crash mid-write), a new
    line is started first, so the next entry is never glued onto the torn one."""
    entry = {"at": int(time.time()), "event": event, **fields}
    data = (json.dumps(entry, sort_keys=True, default=str) + "\n").encode()
    fd = os.open(str(state.home() / JOURNAL), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        end = os.lseek(fd, 0, os.SEEK_END)
        if end:
            with open(state.home() / JOURNAL, "rb") as f:
                f.seek(end - 1)
                if f.read(1) != b"\n":
                    data = b"\n" + data
        os.write(fd, data)
    finally:
        os.close(fd)
    return entry


def _journal_rows() -> Tuple[List[Dict], List[Optional[int]]]:
    """Every readable entry, oldest first, and for each line that cannot be read (cut off by a
    crash, or not an entry) the time of the next readable entry: the latest it can have been
    written (None when it is after the last one, so it may be from now). Unreadable lines are
    skipped, never fatal."""
    p = state.home() / JOURNAL
    if not p.exists():
        return [], []
    rows: List[Dict] = []
    torn: List[Optional[int]] = []
    waiting = 0   # unreadable lines not yet followed by a readable entry
    for line in p.read_text(errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            r = None
        if isinstance(r, dict) and isinstance(r.get("event"), str) and _finite(r.get("at")):
            rows.append(r)
            torn += [int(r["at"])] * waiting
            waiting = 0
        else:
            waiting += 1
    return rows, torn + [None] * waiting


def journal(limit: int = 100) -> List[Dict]:
    """The newest ``limit`` readable entries, newest first. Lines that cannot be read are
    skipped (``Trader._ctx`` counts them, reports them once and keeps the limits safe)."""
    return _journal_rows()[0][-limit:][::-1]


def expire_pending_for(strategy: str, symbol: str, connection: str, reason: str) -> int:
    """Cancel every still-pending approval for this exact strategy, symbol and connection, so a
    connection being removed from an entry cannot have a request approved onto it afterwards.
    Returns how many were cancelled. ``Trader.decide`` re-checks the same thing at the moment of
    placing, so this is the tidy, user-visible half of the guard, not its only line of defence."""
    symbol = (symbol or "").upper()
    all_ = state.read_json(APPROVALS, {})
    cancelled = 0
    for a in all_.values():
        sig = a.get("signal") or {}
        if (a.get("status") == "pending" and a.get("connection") == connection
                and sig.get("strategy") == strategy and (sig.get("symbol") or "").upper() == symbol):
            a["status"] = "expired"
            a["decided_at"] = int(time.time())
            a["reason"] = reason
            cancelled += 1
    if cancelled:
        state.write_json(APPROVALS, all_)
        _journal("approvals_cancelled", strategy=strategy, symbol=symbol, connection=connection,
                 count=cancelled, reason=reason)
    return cancelled


#: What the journal says for each of ``adapters.CLOSE_REASONS`` when the venue closed it.
CLOSE_LABELS = {"stop_loss": "stop-loss hit at the exchange", "take_profit": "target hit at the exchange",
                "trailing_stop": "trailing stop hit at the exchange", "app": "closed by this app",
                "system": "closed by the exchange", "elsewhere": "closed elsewhere"}


def _close_reason(pos: Dict, fills: Optional[Dict], exit_px: Optional[float]):
    """Why a position the venue reports closed was closed: (words, journal fields).

    The venue's own record wins (``exit_fills`` -> ``close_reason``). A close by anything
    other than this app reads "closed elsewhere (<who>)", including a stop or target someone
    else set or moved. Only when the venue says nothing is the reason guessed from where the
    exit price landed, and the entry says so (``reason_estimated: true``)."""
    fills = fills or {}
    kind, by_app, who = fills.get("close_reason"), fills.get("closed_by_app"), fills.get("closed_by")
    if kind in adapters.CLOSE_REASONS:
        fields = {"close_reason": kind, "reason_estimated": False}
        if who:
            fields["closed_by"] = who
        if kind == "elsewhere" or (by_app is False and kind != "system"):
            fields["closed_elsewhere"] = True
            return f"closed elsewhere ({who or 'not by this app'})", fields
        if kind == "system" and who:
            return f"{CLOSE_LABELS[kind]} ({who})", fields
        return CLOSE_LABELS[kind], fields
    unknown = "closed at the exchange", {"close_reason": None, "reason_estimated": True}
    if exit_px is None:
        return unknown
    # A guess from the exit price. A stop or a target hit only when the price is near that
    # level (LABEL_TOLERANCE of the entry-to-stop distance), the nearer of the two. The
    # distance is the one at entry (``initial_stop``): a trailed stop may sit near the entry.
    # A trailed stop is still the stop that fired, but it reads as the trailing stop (#54).
    tol = LABEL_TOLERANCE * abs(float(pos["entry"]) - float(pos.get("initial_stop") or pos["stop"]))
    to_stop = abs(exit_px - pos["stop"])
    to_target = abs(exit_px - pos["target"]) if pos.get("target") else float("inf")
    if min(to_stop, to_target) <= tol:
        if to_stop <= to_target:
            kind = "trailing_stop" if pos.get("trailed") else "stop_loss"
        else:
            kind = "take_profit"
        return CLOSE_LABELS[kind], {"close_reason": kind, "reason_estimated": True}
    # With no target on the position, a stop-loss never fills on the profit side of the
    # entry, so a close in profit is the take-profit (it used to read "stop-loss hit" for
    # every profitable close without a target). A *trailed* stop is moved into profit on
    # purpose, so for it the line is the trailed stop, not the entry.
    d = 1 if pos["side"] == "long" else -1
    ref = pos["stop"] if pos.get("trailed") else pos["entry"]
    if not pos.get("target") and (exit_px - ref) * d > 0:
        return CLOSE_LABELS["take_profit"], {"close_reason": "take_profit", "reason_estimated": True}
    # Anywhere else (closed by hand on the venue, a liquidation, or an estimate from a price
    # that has moved on): no label is guessed.
    return unknown


class Trader:
    def __init__(self, cfg: Dict, publish: Callable[[str, Dict], None] = lambda e, p: None):
        self.cfg = cfg
        self.publish = publish
        self.lock = threading.RLock()
        self._adapters: Dict[str, adapters.BaseAdapter] = {}
        self._checked_at: Dict[str, float] = {}   # connection -> when reconcile last read it
        self._checks: Dict[str, Dict] = {}         # connection -> the status of that read (``checks``)
        self._live: Dict[str, Optional[Dict]] = {}  # position key -> what that read said
        self._exit_bar: Dict[str, int] = {}  # position key -> last closed bar its exits were checked on
        self._missing: Dict[str, Dict] = {}  # position key -> reads in a row that did not show it

    def _refresh_config(self) -> None:
        """Re-read the hard limits (and execution) from config.yaml so a change the user just
        made with ``opentradingagents limits --set`` or in the dashboard takes effect on the
        very next order, not only after a restart. ``self.cfg`` is the same dict object the
        dashboard's ``Live`` holds, so we update its ``limits``/``execution`` keys in place
        and both see the fresh values. config.yaml is tiny, so this is cheap to do per signal.

        Fail closed: a broken or half-written config file must never crash the engine or
        loosen a limit. On any read error we keep the last good values that are already on
        ``self.cfg`` -- never the shipped defaults, which could be looser than what the user
        chose."""
        try:
            path = state.config_path()
            user = state.yaml.safe_load(path.read_text()) if path.exists() else None
            fresh = state.load_config()
        except Exception:
            return  # keep the last good limits; a bad file never loosens or crashes
        if path.exists() and not (isinstance(user, dict) and isinstance(user.get("limits"), dict)):
            # An empty or cut-off file parses without error but has no limits in it, and
            # load_config would then fill in the shipped defaults ($100 a trade). Keep what
            # was being enforced instead.
            return
        for section in ("limits", "execution"):
            if isinstance(fresh.get(section), dict):
                self.cfg[section] = fresh[section]

    # ------------------------------------------------------------ connections
    def connections(self) -> Dict[str, Dict]:
        return state.read_json(CONNECTIONS, {})

    def add_connection(self, name: str, conn: Dict, secret: Dict[str, str]) -> Dict:
        name = name.strip()
        if not name or not all(c.isalnum() or c in "-_ " for c in name):
            raise TradeError("give the connection a simple name (letters, numbers, spaces, - or _)")
        dex = conn.get("dex")   # which of a venue's markets this connection trades (Hyperliquid's HIP-3 dexes)
        conn = {"kind": conn.get("kind", "ccxt"), "exchange": conn.get("exchange"), "adapter": conn.get("adapter"),
                "testnet": bool(conn.get("testnet", True)), "leverage": float(conn.get("leverage") or 1),
                "margin_mode": conn.get("margin_mode") or "isolated", "added_at": int(time.time())}
        if dex:
            conn["dex"] = str(dex)
        if conn["leverage"] < 1 or conn["leverage"] > 125:
            raise TradeError("leverage must be between 1 and 125")
        try:
            result = adapters.build(conn, secret).check()  # test BEFORE saving anything
        except adapters.AdapterError as e:
            hint = ""
            if not conn["testnet"] and any(w in str(e).lower() for w in ("api-key", "apikey", "api key", "invalid key",
                                                                          "-2008", "-2014", "-2015", "10003")):
                hint = (" If these are Demo Trading or testnet keys, switch 'practice with fake money' on: "
                        "practice keys only work on the practice servers.")
            raise TradeError(f"{e}.{hint}") from e
        if isinstance(result.get("balance"), (int, float)):
            conn["baseline_equity"] = float(result["balance"])   # the floor is measured from here
            conn["baseline_at"] = int(time.time())
        # What the connect check already read about the account, saved so the Connections tree
        # and step 4 can label it ("Eval $100 · #9XYV") without ever calling the venue again.
        self._store_account_label(conn, result)
        secrets.save(name, secret)
        self._reset_day(name, result.get("balance"))
        all_ = self.connections()
        all_[name] = conn
        state.write_json(CONNECTIONS, all_)
        self._adapters.pop(name, None)
        _journal("connection_added", connection=name, exchange=conn["exchange"] or conn["adapter"],
                 testnet=conn["testnet"])
        return {"ok": True, "connection": name, **result}

    def remove_connection(self, name: str) -> None:
        if any(p["connection"] == name for p in self.positions().values()):
            raise TradeError("close the positions on this connection first (or use the kill switch)")
        all_ = self.connections()
        all_.pop(name, None)
        state.write_json(CONNECTIONS, all_)
        secrets.delete(name)
        self._adapters.pop(name, None)
        self._reset_day(name, None)
        _journal("connection_removed", connection=name)

    def adapter(self, name: str) -> adapters.BaseAdapter:
        if name not in self._adapters:
            conn = self.connections().get(name)
            if not conn:
                raise TradeError(f"no connection called {name!r}")
            secret = secrets.load(name)
            if secret is None:
                raise TradeError(f"the keys for {name!r} are missing from the keychain; reconnect it")
            self._adapters[name] = adapters.build(conn, secret)
        return self._adapters[name]

    @staticmethod
    def _store_account_label(conn: Dict, result: Dict) -> None:
        """Copy the account label fields a ``check()`` reported onto the saved connection.
        Only the label, size and id -- never the floor baseline, which is set once at connect
        time so a later Test cannot quietly re-measure it and mask a loss."""
        for k in ("account_label", "capital_usd", "account_id"):
            if result.get(k) is not None:
                conn[k] = result[k]

    def test_connection(self, name: str) -> Dict:
        """Re-check the keys and refresh the stored account label (size, id, label) from what
        the check read. A user-initiated single call; it never touches the floor baseline."""
        res = self.adapter(name).check()
        all_ = self.connections()
        conn = all_.get(name)
        if conn is not None:
            before = {k: conn.get(k) for k in ("account_label", "capital_usd", "account_id")}
            self._store_account_label(conn, res)
            if {k: conn.get(k) for k in before} != before:
                state.write_json(CONNECTIONS, all_)
        return res

    # ------------------------------------------------------------ state
    def positions(self) -> Dict[str, Dict]:
        return state.read_json(POSITIONS, {})

    def _save_positions(self, p: Dict) -> None:
        state.write_json(POSITIONS, p)

    def approvals(self, pending_only: bool = True) -> List[Dict]:
        now = time.time()
        all_ = state.read_json(APPROVALS, {})
        changed = False
        for a in all_.values():
            if a["status"] == "pending" and now > a["expires_at"]:
                a["status"] = "expired"
                changed = True
        if changed:
            state.write_json(APPROVALS, all_)
        rows = sorted(all_.values(), key=lambda a: -a["created_at"])
        return [a for a in rows if a["status"] == "pending"] if pending_only else rows[:50]

    def kill_on(self) -> bool:
        return bool(state.read_json("kill.json", {}).get("on"))

    def account_state(self, connection: str) -> Dict:
        """What this connection has lost since it was added, and how close the exchange's
        own floor is. Both None when they cannot be read: the gate then says so."""
        conn = self.connections().get(connection) or {}
        out = {"account_loss": None, "venue_loss_room": None, "baseline_equity": conn.get("baseline_equity"),
               "equity": None}
        try:
            ad = self.adapter(connection)
            out["venue_loss_room"] = ad.loss_room()
            out["equity"] = ad.balance("")
            base = conn.get("baseline_equity")
            if base is not None:
                out["account_loss"] = round(float(base) - out["equity"], 6)
        except (adapters.AdapterError, TradeError, KeyError):
            pass
        return out

    def _day_rows(self) -> Dict[str, Dict]:
        try:
            rows = state.read_json(DAY_EQUITY, {})
        except ValueError:   # cut off mid-write: closed trades still count, and it is written afresh
            return {}
        return {k: r for k, r in rows.items() if isinstance(r, dict) and _finite(r.get("start"))
                and _finite(r.get("last")) and _finite(r.get("last_at"))} if isinstance(rows, dict) else {}

    def _note_equity(self, connection: str, equity, now: Optional[float] = None) -> None:
        """Remember an equity reading for the daily loss. The day starts from the reading closest
        to 00:00 UTC: the last one before it or the first one after it, so a loss overnight while
        this was not running still counts. An unreadable number is ignored."""
        if not (_finite(equity) and equity > 0):
            return
        now = time.time() if now is None else now
        day = risk.utc_day_start(now)
        with self.lock:
            rows = self._day_rows()
            row = rows.get(connection)
            if row is None or row.get("day") != day:
                start, start_at = float(equity), now
                if row is not None and 0 <= day - row["last_at"] <= now - day:
                    start, start_at = row["last"], row["last_at"]
                row = {"day": day, "start": start, "start_at": start_at}
            elif row["last"] == equity and now - row["last_at"] < DAY_EQUITY_SAVE_SECONDS:
                return
            rows[connection] = {**row, "last": float(equity), "last_at": now}
            state.write_json(DAY_EQUITY, rows)

    def _reset_day(self, connection: str, equity) -> None:
        """Start the day again from ``equity`` (None: forget it). Only when the user connects,
        removes or re-measures an account in the dashboard, since money moved in or out is not a
        profit or a loss. Trades closed today still count."""
        with self.lock:
            rows = self._day_rows()
            had = rows.pop(connection, None)
            if had is not None:
                state.write_json(DAY_EQUITY, rows)
            self._note_equity(connection, equity)

    def today(self, rows: Optional[List[Dict]] = None, torn: Optional[List[Optional[int]]] = None) -> Dict:
        """Today's result (UTC) as the daily loss limit counts it, from what is already on disk.

        Per connection it is the worse of two: the trades closed today, and how far the account
        has moved since the day began. The second includes fees, funding and open trades. The
        first still holds when the account cannot be read, or a deposit hides a loss.
        A journal line that cannot be read and may be from today could be a closed trade. Its
        loss is then still counted by any account whose movement today is known; ``uncounted``
        is True when one connection's is not, so ``risk.check`` refuses entries rather than
        count less than was lost.
        Returns {"pnl", "from_account", "connections": {name: {"pnl", "closed", "account"}},
        "unreadable", "uncounted"}."""
        day = risk.utc_day_start()
        closed: Dict[str, float] = {}
        if rows is None:
            rows, torn = _journal_rows()
        for r in rows:
            if r["event"] == "closed" and r["at"] >= day:
                name = r.get("connection") or ""
                pnl = r.get("pnl")   # one that is not a number is unknown, like None: never summed
                closed[name] = closed.get(name, 0.0) + (pnl if _finite(pnl) else 0)
        moved = {k: round(r["last"] - r["start"], 6) for k, r in self._day_rows().items() if r.get("day") == day}
        out = {}
        for name in sorted(set(closed) | set(moved)):
            c, m = closed.get(name, 0.0), moved.get(name)
            out[name] = {"pnl": round(c if m is None else min(c, m), 6), "closed": round(c, 6), "account": m}
        unreadable = sum(1 for at in torn or [] if at is None or at >= day)   # may be from today
        return {"pnl": round(sum(r["pnl"] for r in out.values()), 6), "connections": out,
                "from_account": any(r["account"] is not None and r["account"] < r["closed"] for r in out.values()),
                "unreadable": unreadable,
                "uncounted": bool(unreadable) and any(moved.get(n) is None for n in self.connections())}

    def _ctx(self, connection: Optional[str] = None) -> Dict:
        rows, torn = _journal_rows()
        self._report_unreadable(rows, torn)
        acct = self.account_state(connection) if connection else {}
        if connection:
            self._note_equity(connection, acct.get("equity"))
        today = self.today(rows, torn)
        hour = time.time() - 3600
        held = list(self.positions().values())
        # the floors are per account, so the room check counts this connection's stops only
        mine = risk.exposure([p for p in held if p.get("connection") == connection])
        return {"kill": self.kill_on(), "open_positions": len(held), **risk.exposure(held),
                # the journal, now and connection the entry pauses are worked out from (risk.check)
                "connection": connection, "now": time.time(), "journal_rows": rows, "journal_torn": torn,
                "account_open_risk_usd": mine["open_risk_usd"],
                "account_open_risk_unmeasured": mine["open_risk_unmeasured"],
                "account_loss": acct.get("account_loss"), "venue_loss_room": acct.get("venue_loss_room"),
                "pnl_today": today["pnl"], "pnl_today_from_account": today["from_account"],
                "pnl_today_uncounted": today["uncounted"],
                # an entry whose fill is unknown may be a real order: it counts too. An unreadable
                # line that may be from the last hour counts as one order: never fewer
                "orders_last_hour": sum(1 for r in rows if r["event"] in ("opened", "open_unknown")
                                        and r["at"] >= hour)
                                    + sum(1 for at in torn if at is None or at >= hour)}

    def _report_unreadable(self, rows: List[Dict], torn: List[Optional[int]]) -> None:
        """Say once that journal lines could not be read: a new entry only when the count
        differs from the one last reported (so not on every check, and not again after a
        restart for the same lines)."""
        if not torn:
            return
        last = next((r for r in reversed(rows) if r["event"] == "journal_unreadable"), None)
        if last and last.get("count") == len(torn):
            return
        self.publish("trade", _journal(
            "journal_unreadable", count=len(torn),
            message=f"{len(torn)} line{'s' if len(torn) != 1 else ''} of the trade journal could not be read "
                    f"(cut off, most likely by a crash while it was written) and {'are' if len(torn) != 1 else 'is'} "
                    f"skipped. The daily loss and orders per hour count {'them' if len(torn) != 1 else 'it'} on "
                    f"the safe side."))

    # ------------------------------------------------------------ signals
    def handle_signal(self, sig: Dict, settings: Optional[Dict], strategy_risk: Dict) -> Optional[Dict]:
        """Called once per NEW signal. settings = {"connection", "mode": off|ask|auto}."""
        if not settings or not settings.get("connection"):
            return None
        self._refresh_config()  # size and check against the limits on disk right now
        if settings.get("mode", "off") == "off":
            # Off means stop TRADING, not abandon a trade. An exit for a position this engine
            # opened still goes through, because the alternative is a live position whose
            # strategy has decided to leave and cannot - left to its stop-loss alone.
            held = self.positions().get(f"{settings['connection']}:{sig['symbol']}")
            if not (sig["action"] == "exit" and held and held["strategy"] == sig["strategy"]):
                return None
        if time.time() > sig["expires_at"]:
            # An exit never expires for a position this app holds for that strategy: a late
            # exit still beats a position its strategy has left. Entries expire as before.
            held = self.positions().get(f"{settings['connection']}:{sig['symbol']}")
            if not (sig["action"] == "exit" and held and held["strategy"] == sig["strategy"]):
                return _journal("skipped", signal=sig["id"], reason="signal expired before it could be traded")
        with self.lock:
            key = f"{settings['connection']}:{sig['symbol']}"
            pos = self.positions().get(key)
            if sig["action"] == "exit":
                if pos and pos["strategy"] == sig["strategy"]:
                    return self._close(key, "exit signal")
                return None
            want = signals.side(sig)
            if want == "short" and not strategy_risk.get("allow_short", True):
                # As in the backtest: a short this strategy may not take means "flat". It closes
                # this strategy's position on the market, and opens nothing.
                if pos and pos["strategy"] == sig["strategy"]:
                    return self._close(key, "exit signal (the strategy turned short, and it does not short)")
                return self._no_short(sig, settings)
            if pos and pos["strategy"] != sig["strategy"]:
                return self._reject(sig, settings, [f"{sig['symbol']} already has a position from {pos['strategy']}"])
            if pos and pos["side"] == want:
                return None  # already in it
            if pos:  # opposite signal from the same strategy: flip = close now, then enter
                closed = self._close(key, "reversed by a new signal")
                if closed.get("event") != "closed":
                    return closed  # still open: entering now would overwrite its record
            order = self._size(sig, settings, strategy_risk)
            problems = risk.check(order, self._ctx(settings["connection"]), self.cfg)
            if problems:
                return self._reject(sig, settings, problems)
            # entries are placed one at a time, each sized on fresh price and free margin. The
            # signal-time qty is the ceiling: a later adverse re-price may lower the size, never
            # raise it past what was sized (and, in ask, approved) here.
            return self._place(sig, settings, strategy_risk, settings["mode"], cap_qty=order["qty"])

    def _place(self, sig: Dict, settings: Dict, strategy_risk: Dict, mode: str,
               cap_qty: Optional[float] = None) -> Dict:
        """Re-price on the CURRENT price and free margin, refuse only a broken setup, check limits,
        then ask or open. A polled 1m signal often arrives after price has drifted; we re-size at
        the price now (so risk stays within the per-trade limit, stop distance measured from the
        price now) rather than drop the trade. This runs for an auto entry at signal time and for
        an approved entry when it is decided - the same late-delivery problem, handled the same way.

        ``cap_qty`` is the ceiling the size may never exceed: the qty sized at signal time (auto) or
        the qty on the approval (ask). An adverse move shrinks the stop distance, which would grow the
        re-sized qty past what the user saw; the cap keeps the size at or below that. Risk can fall,
        size never rises."""
        if time.time() > sig["expires_at"]:
            ev = _journal("skipped", signal=sig["id"], strategy=sig["strategy"], symbol=sig["symbol"],
                          reason="the signal expired before it could be placed")
            self.publish("trade", ev)
            return ev
        # The user's switch-off rule is checked at the door of every entry, so a rule crossed
        # while the engine was down (or by a close a moment ago) stops this entry too. A rule
        # that cannot be read refuses the entry: it never lets one through.
        try:
            self.check_switch_off(sig["strategy"], sig["symbol"], settings["connection"], raise_errors=True)
            off = switchoff.switched_off_by_rule(sig["strategy"], sig["symbol"], settings["connection"])
        except Exception as e:  # noqa: BLE001
            return self._reject(sig, settings, [f"the switch-off rule could not be checked: {e}"])
        if off:
            ev = _journal("skipped", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                          symbol=sig["symbol"], reason=f"switched off by your rule: {off}")
            self.publish("trade", ev)
            return ev
        if signals.side(sig) == "short" and not strategy_risk.get("allow_short", True):
            return self._no_short(sig, settings)   # e.g. an approval asked before this was enforced
        order = self._size(sig, settings, strategy_risk)
        self._cap_qty(order, cap_qty)
        broken = self._setup_invalid(sig, order["price"])
        if broken:
            ev = _journal("skipped", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                          symbol=sig["symbol"], reason=broken)
            self.publish("trade", ev)
            return ev
        # Positions are keyed connection:symbol, so a second strategy opening the same market
        # would overwrite the first one's record and leave it open at the exchange with
        # nothing tracking it. handle_signal checks this when the signal arrives; an approval
        # is decided later, by which time the market may be taken: by another strategy, or by
        # another request of this same one that was approved first. Either way this entry is
        # refused. (A reversal never gets here with a position: handle_signal closes it first.)
        held = self.positions().get(f"{settings['connection']}:{sig['symbol']}")
        if held:
            return self._reject(sig, settings, [
                f"{sig['symbol']} already has a position from {held['strategy']}"
                if held["strategy"] != sig["strategy"] else
                f"{sig['symbol']} already has a {held['side']} open from this strategy, so a second one was not opened"])
        problems = risk.check(order, self._ctx(settings["connection"]), self.cfg)
        if problems:
            return self._reject(sig, settings, problems)
        if mode == "ask":
            return self._ask(sig, settings, order, strategy_risk)
        return self._open(sig, settings, order, strategy_risk, cap_qty)

    def _no_short(self, sig: Dict, settings: Dict) -> Dict:
        ev = _journal("skipped", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                      symbol=sig["symbol"], reason="this strategy does not trade short (allow_short: false)")
        self.publish("trade", ev)
        return ev

    @staticmethod
    def _cap_qty(order: Dict, cap_qty: Optional[float]) -> Dict:
        """Hold the size at or below ``cap_qty`` (the approved / signal-time qty), re-pricing the
        risk to match. Fail closed: a re-price may only lower the size, never raise it."""
        if cap_qty is not None and order["qty"] > cap_qty:
            order["qty"] = cap_qty
            if order.get("stop") is not None:
                order["risk_usd"] = round(abs(order["price"] - order["stop"]) * order["qty"], 2)
        return order

    def _setup_invalid(self, sig: Dict, price: float) -> Optional[str]:
        """Why this setup can no longer be entered at ``price`` (None = fine; re-size and place).

        We re-price rather than reject on a small drift, so the reasons to refuse are a genuinely
        broken setup, a move most of the way to the stop, or chasing: price past the stop, past the
        target, more than ``max_adverse_drift`` stop distances TOWARD the stop, or more than
        ``max_favourable_drift`` stop distances our way. Within those bounds an adverse move is
        re-sized (smaller) and placed, never dropped; the qty cap keeps the size from growing."""
        d = 1 if signals.side(sig) == "long" else -1
        ref, stop, target = sig["ref_price"], sig.get("stop"), sig.get("target")
        if stop is not None and (price - stop) * d <= 0:
            return f"price {price:,.2f} is already past the stop {stop:,.2f}"
        if target is not None and (target - price) * d <= 0:
            return f"price {price:,.2f} already reached the target {target:,.2f}"
        dist = abs(ref - stop) if stop is not None else 0.0
        favour = (price - ref) * d  # >0 our way, <0 toward the stop, since the signal
        if dist > 0:
            adverse = float(self.cfg["execution"].get("max_adverse_drift", 0.5))
            if -favour > adverse * dist:
                return (f"price has moved most of the way to the stop since the signal: "
                        f"{-favour / ref * 100:.2f}% ({-favour / dist:.0%} of the stop distance, "
                        f"limit {adverse:.0%})")
            chase = float(self.cfg["execution"].get("max_favourable_drift", 1.0))
            if favour > chase * dist:
                return (f"price moved {favour / ref * 100:.2f}% our way since the signal "
                        f"({favour / dist:.0%} of the stop distance, limit {chase:.0%}); "
                        f"entering now would be chasing")
        return None

    def approval_quote(self, a: Dict) -> Optional[Dict]:
        """A fresh re-price for a pending approval: where price is now versus the signal, and the
        size/risk you would actually get if you approved this instant (exactly what ``decide`` does,
        cap included). None when it cannot be priced, or for an exit. Shown on the approval card so
        you decide on the real trade, not the signal-time numbers. Kept out of approvals.json."""
        sig = a.get("signal") or {}
        conn = a.get("connection")
        if not conn or signals.side(sig) is None:
            return None
        try:
            order = self._size(sig, {"connection": conn}, a.get("strategy_risk") or {})
        except (adapters.AdapterError, TradeError, KeyError):
            return None
        cap = (a.get("order") or {}).get("qty")
        raw_qty = order["qty"]
        self._cap_qty(order, cap)
        price, ref, stop = order["price"], sig.get("ref_price"), sig.get("stop")
        d = 1 if signals.side(sig) == "long" else -1
        dist0 = abs(ref - stop) if (ref is not None and stop is not None) else 0.0
        drift = (price - ref) if ref is not None else 0.0
        return {"price": price, "qty": order["qty"], "risk_usd": order["risk_usd"],
                "stop": order["stop"], "target": order["target"], "drift": round(drift, 8),
                "drift_pct": round(drift / ref * 100, 4) if ref else None,
                "drift_frac_of_stop": round(abs(drift) / dist0, 4) if dist0 else None,
                "favourable": (drift * d) > 0, "capped": order["qty"] < raw_qty - 1e-12,
                "invalid": self._setup_invalid(sig, price)}

    def _size(self, sig: Dict, settings: Dict, strategy_risk: Dict) -> Dict:
        ad = self.adapter(settings["connection"])
        conn = self.connections()[settings["connection"]]
        price = ad.price(sig["symbol"])
        bal = ad.balance(sig["symbol"])
        free = ad.free_margin(sig["symbol"])
        # a limit that is not a number sizes to nothing, and risk.check then refuses it by name
        lim = {k: v if _finite(v) else 0.0 for k, v in self.cfg["limits"].items()
               if k in ("max_risk_per_trade_usd", "max_notional_usd")}
        stop = sig["stop"]
        risk_usd = min(bal * float(strategy_risk.get("risk_per_trade_pct", 1.0)) / 100, lim["max_risk_per_trade_usd"])
        dist = abs(price - stop) if stop is not None else 0.0
        qty = risk_usd / dist if dist > 0 else 0.0
        # never ask for more margin than is free (other positions use some); how much of it a
        # position may use is the venue's rule (fees, reserves), so the adapter says
        slip = float(self.cfg["execution"].get("max_slippage_pct", 0.2))
        cap = ad.max_notional(sig["symbol"], max(free, 0.0), conn["leverage"], slip)
        for what, x in (("price", price), ("balance", bal), ("free margin", free), ("size cap", cap)):
            if not _finite(x):   # min() drops a NaN, and a cap with it: refuse as if it were not read
                raise adapters.AdapterError(f"the exchange's {what} for {sig['symbol']} is {x!r}, not a number, "
                                            f"so nothing is placed")
        qty = min(qty, min(cap, lim["max_notional_usd"]) / price)
        if strategy_risk.get("max_leverage") is not None:
            # the strategy's own cap, as in the backtest: never more than max_leverage x equity
            qty = min(qty, max(bal, 0.0) * float(strategy_risk["max_leverage"]) / price)
        wanted = qty
        qty = ad.round_qty(sig["symbol"], qty)
        mkt = markets.resolve(sig["symbol"], ad, conn.get("exchange") or conn.get("kind"))
        return {"symbol": sig["symbol"], "side": signals.side(sig), "qty": qty, "price": price, "stop": stop,
                # the entry pauses (risk.check) read these to find this strategy's own losing closes
                "strategy": sig["strategy"], "timeframe": sig.get("timeframe"),
                "market": mkt.as_dict(), "wanted_qty": wanted,
                "target": sig["target"], "risk_usd": round(dist * qty, 2), "balance": bal, "free_margin": free,
                "leverage": conn["leverage"], "margin_mode": conn["margin_mode"]}

    def _reject(self, sig, settings, problems) -> Dict:
        e = _journal("rejected", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                     symbol=sig["symbol"], reasons=problems)
        self.publish("trade", e)
        return e

    def _ask(self, sig, settings, order, strategy_risk=None) -> Dict:
        # one waiting request per strategy, market and connection: a newer signal replaces the
        # older one, so the two cannot both be approved
        expire_pending_for(sig["strategy"], sig["symbol"], settings["connection"], "replaced by a newer signal")
        all_ = state.read_json(APPROVALS, {})
        # The id carries the connection: the same signal on two connections is two separate
        # approvals, each decided on its own, not one overwriting the other.
        # Record whether this request is backed by a live deployment on this connection. When it
        # is, approving it must re-confirm the connection still trades the entry (ask/auto) before
        # placing, so a connection removed or switched off while the request waited never gets an
        # orphan position. A request raised with no deployment (the trader driven directly, as in
        # unit tests) is not deployment-managed and is approved as before.
        managed = self._connection_still_trades(sig["strategy"], sig["symbol"], settings["connection"])
        a = {"id": f"{sig['id']}@{settings['connection']}", "signal": sig,
             "connection": settings["connection"], "order": order,
             "strategy_risk": strategy_risk or {}, "managed": managed,
             "status": "pending", "created_at": int(time.time()), "expires_at": sig["expires_at"]}
        all_[a["id"]] = a
        state.write_json(APPROVALS, all_)
        _journal("approval_requested", signal=sig["id"], connection=settings["connection"], order=order)
        self.publish("approval", a)
        return a

    @staticmethod
    def _connection_still_trades(strategy: str, symbol: str, connection: str) -> bool:
        """Whether a live deployment for this strategy, symbol and connection still exists and is
        set to open (ask or auto). Read fresh from the one record of what is being traded, so a
        connection removed or switched off since the request was raised reads as no longer trading."""
        from . import deployments
        symbol = (symbol or "").upper()
        return any(d["strategy"] == strategy and (d["symbol"] or "").upper() == symbol
                   and d["mode"] == "live" and d["venue"] == connection
                   and d.get("approval") in ("ask", "auto")
                   for d in deployments.load())

    def decide(self, approval_id: str, approve: bool) -> Dict:
        self._refresh_config()  # the approval re-sizes and re-checks: use the limits on disk now
        with self.lock:
            all_ = state.read_json(APPROVALS, {})
            a = all_.get(approval_id)
            if not a or a["status"] != "pending":
                raise TradeError("this request is no longer waiting for an answer")
            if time.time() > a["expires_at"]:
                a["status"] = "expired"
                state.write_json(APPROVALS, all_)
                raise TradeError("this request expired: the signal is too old to trade")
            sig = a["signal"]
            if approve and a.get("managed") and not self._connection_still_trades(
                    sig["strategy"], sig["symbol"], a["connection"]):
                # The connection was switched off or removed from this entry while the request
                # waited. Placing now would open a position on a connection the entry no longer
                # lists on ask/auto, and its later exit signals would never reach it. Refuse, and
                # leave nothing open. The authoritative check is here, at the moment of placing,
                # so it holds even against a remove in another thread or the CLI.
                a["status"] = "skipped"
                a["decided_at"] = int(time.time())
                a["reason"] = "the connection was switched off or removed before you approved"
                state.write_json(APPROVALS, all_)
                e = _journal("skipped", signal=a["id"], connection=a["connection"],
                             strategy=sig["strategy"], symbol=sig["symbol"], reason=a["reason"])
                self.publish("trade", e)
                return a
            a["status"] = "approved" if approve else "skipped"
            a["decided_at"] = int(time.time())
            state.write_json(APPROVALS, all_)
            if not approve:
                e = _journal("skipped", signal=a["id"], reason="you skipped it")
                self.publish("trade", e)
                return a
            settings = {"connection": a["connection"], "mode": "ask"}
            # the world moved while you decided: re-size on fresh price/margin and place, but never
            # above the qty you approved (an adverse move may only shrink it); refuse only a broken
            # setup (past the stop or target, most of the way to the stop, or chasing a run our way)
            return self._place(a["signal"], settings, a.get("strategy_risk") or {}, "auto",
                               cap_qty=(a.get("order") or {}).get("qty"))

    def _open(self, sig, settings, order, strategy_risk=None, cap_qty=None) -> Dict:
        ad = self.adapter(settings["connection"])
        slip = float(self.cfg["execution"].get("max_slippage_pct", 0.2))
        retries = max(0, int(self.cfg["execution"].get("nofill_retries", 2)))
        attempt = 0
        while True:
            try:
                res = ad.open(sig["symbol"], order["side"], order["qty"], order["stop"], order["target"],
                              order["leverage"], order["margin_mode"], slip)
                break
            except adapters.UnknownOrderError as e:
                # The entry may have filled. Never sent again (a second order could open a second
                # position): booked as provisional so reconcile, exits and the kill switch cover it.
                return self._record_provisional(sig, settings, order, e)
            except adapters.NoFillError as e:
                # Journal every attempt. A missed fill is transient (a thin or fast book), so retry
                # with a fresh price up to the configured count, re-checking the setup each time.
                self.publish("trade", _journal(
                    "nofill", signal=sig["id"], connection=settings["connection"], strategy=sig["strategy"],
                    symbol=sig["symbol"], attempt=attempt + 1, of=retries + 1, reason=str(e)))
                if attempt >= retries:
                    ev = _journal("skipped", signal=sig["id"], connection=settings["connection"],
                                  strategy=sig["strategy"], symbol=sig["symbol"],
                                  reason=f"no fill within the allowed slippage after {attempt + 1} "
                                         f"attempt{'s' if attempt else ''} ({e})")
                    self.publish("trade", ev)
                    return ev
                attempt += 1
                order = self._size(sig, settings, strategy_risk or {})
                self._cap_qty(order, cap_qty)
                broken = self._setup_invalid(sig, order["price"])
                if broken:  # the setup turned invalid between tries: stop retrying
                    ev = _journal("skipped", signal=sig["id"], connection=settings["connection"],
                                  strategy=sig["strategy"], symbol=sig["symbol"],
                                  reason=f"after a missed fill, {broken}")
                    self.publish("trade", ev)
                    return ev
                problems = risk.check(order, self._ctx(settings["connection"]), self.cfg)
                if problems:
                    return self._reject(sig, settings, problems)
            except adapters.AdapterError as e:  # ProtectionError and any other: never retried
                if isinstance(e, adapters.ProtectionError) and e.still_open is not None:
                    return self._record_unprotected(sig, settings, order, e)
                ev = _journal("failed", signal=sig["id"], connection=settings["connection"],
                              strategy=sig["strategy"], symbol=sig["symbol"], error=str(e),
                              protection=isinstance(e, adapters.ProtectionError))
                self.publish("trade", ev)
                return ev
        key = f"{settings['connection']}:{sig['symbol']}"
        pos = {"connection": settings["connection"], "strategy": sig["strategy"], "symbol": sig["symbol"],
               "side": order["side"], "qty": res["qty"], "entry": res["price"], "stop": order["stop"],
               "target": order["target"], "order_id": res["order_id"], "stop_order_id": res["stop_order_id"],
               "target_order_id": res.get("target_order_id"), "signal": sig["id"], "opened_at": int(time.time()),
               "expected_price": order["price"], "timeframe": sig.get("timeframe"),
               # the stop it opened with is 1R for a trailing stop; "stop" is the one in force
               "initial_stop": order["stop"], "trailed": False}
        p = self.positions()
        p[key] = pos
        self._save_positions(p)
        ev = _journal("opened", **pos, warnings=res.get("warnings", []))
        self.publish("trade", ev)
        return ev

    def catch_up_exit(self, key: str, pos: Dict, sim_trade: Dict, why: str) -> Dict:
        """Close ``pos`` because the trade it came from ended by an exit signal the engine
        missed (``missed_exit``). Through the normal close path, only if it is still that same
        position, so a refused close is retried and a newer position is never touched."""
        with self.lock:
            if not self._same_position(self.positions().get(key), pos):
                return {}
        exit_at = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(sim_trade["exit_ts"]) // 1000))
        self.publish("trade", _journal(
            "exit_caught_up", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
            side=pos["side"], signal=pos.get("signal"), sim_exit_ts=sim_trade["exit_ts"], reason=why,
            message=f"{pos['strategy']} left this {pos['side']} {pos['symbol']} at {exit_at}, but the exit was "
                    f"not sent then. Your agent is closing it now."))
        return self._close(key, f"exit signal missed at {exit_at}, caught up", expect=pos)

    def _record_provisional(self, sig: Dict, settings: Dict, order: Dict, err: Exception) -> Dict:
        """Book an entry whose outcome is unknown (``UnknownOrderError``) as a provisional
        position: the signal, stop and target, the size asked for and the price it was sized
        at. It counts against the position, risk and order limits like any other, exits and the
        kill switch close it, and reconcile resolves it: seen at the venue, its real entry and
        size are filled in (``open_confirmed``); gone on two reads in a row, it is dropped with
        no P&L (``open_not_filled``). No P&L is ever booked from its guessed entry."""
        now = int(time.time())
        key = f"{settings['connection']}:{sig['symbol']}"
        pos = {"connection": settings["connection"], "strategy": sig["strategy"], "symbol": sig["symbol"],
               "side": order["side"], "qty": order["qty"], "entry": order["price"], "stop": order["stop"],
               "target": order["target"], "order_id": getattr(err, "order_id", None) or f"unknown:{sig['id']}",
               "stop_order_id": None, "target_order_id": None, "signal": sig["id"], "opened_at": now,
               "expected_price": order["price"], "timeframe": sig.get("timeframe"),
               "initial_stop": order["stop"], "trailed": False,
               "provisional": {"since": now, "reason": str(err)}}
        with self.lock:
            p = self.positions()
            p[key] = pos
            self._save_positions(p)
        ev = _journal("open_unknown", **{k: v for k, v in pos.items() if k != "provisional"},
                      error=str(err),
                      message=f"The {order['side']} {sig['symbol']} order was sent but the venue's answer did not "
                              f"say whether it filled. It is not sent again. Your agent tracks it as open, with "
                              f"its stop and target, until the venue shows it or shows it is not there.")
        self.publish("trade", ev)
        return ev

    def _resolve_provisional(self, key: str, pos: Dict, live: Dict) -> Optional[Dict]:
        """The venue shows the position a provisional record stood for: fill in its real entry
        and size. Returns the record as it is now (None if it was closed meanwhile)."""
        with self.lock:
            p = self.positions()
            if not self._same_position(p.get(key), pos) or not p[key].get("provisional"):
                return p.get(key)
            rec = p[key]
            rec.pop("provisional", None)
            entry, qty = live.get("entry"), live.get("qty")
            if _finite(entry) and entry > 0:
                rec["entry"] = float(entry)
            if _finite(qty) and qty > 0:
                rec["qty"] = float(qty)
            self._save_positions(p)
        try:
            protected = self.adapter(pos["connection"]).protection_active(pos["symbol"])
        except Exception:  # noqa: BLE001 - only a hint for the message below
            protected = None
        self.publish("trade", _journal(
            "open_confirmed", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
            side=rec["side"], qty=rec["qty"], entry=rec["entry"], signal=pos.get("signal"), stop_seen=protected,
            message=f"The {rec['side']} {pos['symbol']} whose fill was unknown is open at the venue."
                    + (" No stop-loss of it was found there: check it on the venue." if protected is False else "")))
        return rec

    def _drop_provisional(self, key: str, pos: Dict, why: str) -> Optional[Dict]:
        """A provisional record the venue confirms is not there: take it off the books with no
        P&L (nothing filled, so nothing was made or lost on it)."""
        with self.lock:
            p = self.positions()
            if not self._same_position(p.get(key), pos):
                return None
            p.pop(key)
            self._save_positions(p)
            self._live.pop(key, None)
            self._missing.pop(key, None)
        ev = _journal("open_not_filled", connection=pos["connection"], strategy=pos["strategy"],
                      symbol=pos["symbol"], side=pos["side"], signal=pos.get("signal"), reason=why,
                      message=f"The {pos['side']} {pos['symbol']} whose fill was unknown is not at the venue: "
                              f"it did not fill. Nothing was booked for it.")
        self.publish("trade", ev)
        return ev

    def _record_unprotected(self, sig: Dict, settings: Dict, order: Dict, err: Exception) -> Dict:
        """The entry filled, the venue refused its stop-loss, and the adapter's own close failed
        too: the position is open with no stop. It stays on the books with what filled, marked
        ``unprotected`` (its risk counts as unmeasured, not as if a stop held it) and
        ``pending_close``, so reconcile retries the close on the usual backoff and the kill
        switch covers it. Never journalled as a plain failure."""
        got = getattr(err, "still_open", None) or {}
        qty = got.get("qty") if _finite(got.get("qty")) and got["qty"] > 0 else order["qty"]
        qty = min(qty, order["qty"])   # some venues read it off the whole position: never more than was asked
        price = got.get("price") if _finite(got.get("price")) and got["price"] > 0 else order["price"]
        now = int(time.time())
        key = f"{settings['connection']}:{sig['symbol']}"
        pos = {"connection": settings["connection"], "strategy": sig["strategy"], "symbol": sig["symbol"],
               "side": order["side"], "qty": float(qty), "entry": float(price), "stop": order["stop"],
               "target": order["target"], "order_id": got.get("order_id") or f"unprotected:{sig['id']}",
               "stop_order_id": None, "target_order_id": None, "signal": sig["id"], "opened_at": now,
               "expected_price": order["price"], "timeframe": sig.get("timeframe"),
               "initial_stop": order["stop"], "trailed": False, "unprotected": True}
        with self.lock:
            p = self.positions()
            p[key] = pos
            self._save_positions(p)
        ev = _journal("open_unprotected", **pos, error=str(err),
                      message=f"The {order['side']} {sig['symbol']} opened, but the venue refused its stop-loss and "
                              f"the close that followed failed too. It is OPEN WITHOUT A STOP. Your agent keeps "
                              f"trying to close it. Close it on the venue now if you can.")
        self.publish("trade", ev)
        self._close_refused(key, pos, "its stop-loss was refused", err)
        return ev

    def _close(self, key: str, why: str, expect: Optional[Dict] = None) -> Dict:
        """Close the position at ``key``. With ``expect``, only if it is still that position: a
        retry from an older snapshot never closes one that has since replaced it."""
        with self.lock:
            pos = self.positions().get(key)
            if not pos or (expect is not None and not self._same_position(pos, expect)):
                return {}
            if pos.get("provisional"):   # learn its real entry first, so the close is booked on it
                try:
                    live = self.adapter(pos["connection"]).position(pos["symbol"])
                except Exception:  # noqa: BLE001 - the close below decides
                    live = None
                if live:
                    pos = self._resolve_provisional(key, pos, live) or pos
            try:
                res = self.adapter(pos["connection"]).close(pos["symbol"])
            except Exception as e:  # noqa: BLE001 - refused, keys missing, venue down: all retried
                return self._close_refused(key, pos, why, e)
            if not res:
                return self._close_unseen(key, pos, why)
            return self._finalize_close(key, pos, why, res) or {}

    def _close_unseen(self, key: str, pos: Dict, why: str) -> Dict:
        """The venue's read before our close did not show the position ({} from ``close``).
        One read is not enough (it can miss a position that is still open), so this counts as
        one miss in reconcile's own check (``_confirm_missing``: two fresh reads in a row, no
        stop or target still active, and its deal listed where the venue lists deals). Confirmed gone: its stop or target closed it first, so
        that close is recorded (its real fill and cause, not an exit at no price) and the
        leftover orders are cancelled. Not yet: nothing is cancelled, the position stays on the
        books with its stop, and the close is tried again like a refused one."""
        verdict = self._confirm_missing(key, pos, time.time())
        if verdict == "no_deal_timeout":
            return self._booked_without_proof(key, pos) or {}
        if verdict:
            return self._finalize_close(key, pos, None, None) or {}
        return self._close_refused(key, pos, why, adapters.AdapterError(
            f"the venue's read did not show {pos['symbol']}, and one read is not enough to call it "
            f"closed; its stop-loss was kept and the close will be tried again"))

    def _close_refused(self, key: str, pos: Dict, why: str, err: Exception) -> Dict:
        """The venue refused our close: mark the position ``pending_close`` so reconcile tries
        again with backoff (``CLOSE_RETRY_DELAYS``, then every ``CLOSE_RETRY_SLOW`` s), and
        journal the attempt. The position stays on the books, and the adapter left its stop
        at the venue (the close contract), so it is never left unprotected and untracked."""
        now = time.time()
        before = pos.get("pending_close") or {}
        attempts = int(before.get("attempts") or 0) + 1
        fast = len(CLOSE_RETRY_DELAYS)
        delay = CLOSE_RETRY_DELAYS[attempts - 1] if attempts <= fast else CLOSE_RETRY_SLOW
        pending = {"reason": why, "attempts": attempts, "since": before.get("since") or int(now),
                   "next_try": now + delay, "error": str(err)}
        with self.lock:
            p = self.positions()
            if self._same_position(p.get(key), pos):
                p[key]["pending_close"] = pending
                self._save_positions(p)
        ev = _journal("failed", connection=pos["connection"], symbol=pos["symbol"], error=str(err),
                      action="close", reason=why, attempt=attempts, next_try=int(now + delay))
        self.publish("trade", ev)
        if attempts == fast + 1:
            self.publish("trade", _journal(
                "close_failed", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
                side=pos["side"], qty=pos["qty"], reason=why, attempts=attempts, error=str(err),
                message=f"{pos['symbol']} is still open: the venue refused {attempts} closes in a row. "
                        f"Still trying every {CLOSE_RETRY_SLOW} s; "
                        + ("it has NO stop-loss at the exchange. " if pos.get("unprotected") else
                           "its stop-loss stays at the exchange. ") +
                        f"Check the position on the venue."))
        return ev

    @staticmethod
    def _same_position(a: Optional[Dict], b: Optional[Dict]) -> bool:
        """Whether two records are the same position: the same opening order at the same time.
        A position closed and re-opened on the same market is a different one."""
        return bool(a and b) and a.get("order_id") == b.get("order_id") and a.get("opened_at") == b.get("opened_at")

    def _finalize_close(self, key: str, pos: Dict, why: Optional[str], res: Optional[Dict]) -> Optional[Dict]:
        """Take ``pos`` off the books and journal its close: exactly once per position.

        Both the signal threads (``_close``) and the reconcile thread come here. Under the lock,
        the record is re-read and must still be this same position (``_same_position``); if
        another path already closed it, or a new position has since opened on the key, this is
        a no-op and returns None. The lock is held to the end, so leftover orders are cancelled
        before any new position on this market can place its own stop.

        ``res`` is the venue's reply to our close, or None when the venue closed the position
        itself (stop or target hit). ``why`` None means: label it from the venue's own record
        of the close, or failing that from the exit price (marked ``reason_estimated``)."""
        with self.lock:
            p = self.positions()
            if not self._same_position(p.get(key), pos):
                return None
            if p[key].get("provisional") and res is None:
                # never seen at the venue and gone there: it did not fill. No P&L. A stop or
                # target the venue may have taken with it is cancelled, as for any close here.
                ev = self._drop_provisional(key, p[key], why or "not at the venue")
                try:
                    self.adapter(pos["connection"]).cleanup(pos["symbol"])
                except Exception as e:  # noqa: BLE001 - report loudly: a leftover order is dangerous
                    self.publish("trade", _journal("failed", connection=pos["connection"], symbol=pos["symbol"],
                                                   error=f"could not cancel leftover orders: {e}", action="cleanup"))
                return ev
            unconfirmed = bool(p[key].get("provisional"))
            p.pop(key)
            self._save_positions(p)
            self._live.pop(key, None)
            seen = (self._missing_for(key, pos) or {}).get("fills")   # read while confirming the miss
            self._missing.pop(key, None)
            ad = self.adapter(pos["connection"])
            if res is None:
                try:  # the other protective order (target after a stop, or stop after a target) is still live
                    ad.cleanup(pos["symbol"])
                except Exception as e:  # noqa: BLE001 - report loudly: a leftover order is dangerous
                    self.publish("trade", _journal("failed", connection=pos["connection"], symbol=pos["symbol"],
                                                   error=f"could not cancel leftover orders: {e}", action="cleanup"))
            exit_px, fee, estimated, venue_pnl = (res or {}).get("price"), 0.0, False, None
            if not (_finite(exit_px) and exit_px > 0):   # never a price that is not a number
                exit_px = None
            fills = None
            if not exit_px:  # the venue closed it, or took our close without a price: read its record
                try:
                    fills = seen or ad.exit_fills(pos["symbol"], pos["side"], int(pos["opened_at"]) * 1000)
                except Exception:  # noqa: BLE001
                    fills = None
                if fills and _finite(fills.get("price")) and fills["price"] > 0:
                    exit_px = fills["price"]
                    fee = fills.get("fee") if _finite(fills.get("fee")) else 0.0
                    # the venue's own net result, when it reports one as a number
                    venue_pnl = fills.get("pnl") if _finite(fills.get("pnl")) else None
                else:  # the venue cannot tell us: estimate from the current price
                    try:
                        exit_px = ad.price(pos["symbol"])
                    except Exception:  # noqa: BLE001
                        exit_px = None
                    if not (_finite(exit_px) and exit_px > 0):
                        exit_px = None
                    estimated = True
            if why is None:  # the venue closed it: its own record says why, else a marked guess
                why, why_fields = _close_reason(pos, fills, exit_px)
            else:            # our own close (an exit signal, the kill switch)
                why_fields = {"close_reason": "app", "reason_estimated": False}
            d = 1 if pos["side"] == "long" else -1
            pnl = round((exit_px - pos["entry"]) * pos["qty"] * d - fee, 4) if exit_px else None
            if venue_pnl is not None:
                pnl = round(float(venue_pnl), 4)
            elif unconfirmed:
                pnl = None   # its entry was never read from the venue: no P&L from a guess
            ev = _journal("closed", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
                          side=pos["side"], qty=pos["qty"], entry=pos["entry"], exit=exit_px, pnl=pnl, fee=fee,
                          # the timeframe the loss pause counts its candles in, so the status screen reads it back
                          timeframe=pos.get("timeframe"),
                          reason=why, estimated=estimated, order_id=(res or {}).get("order_id"), **why_fields)
            self.publish("trade", ev)
            # A close is what can cross a switch-off rule, so check it right here.
            self.check_switch_off(pos["strategy"], pos["symbol"], pos["connection"])
            return ev

    def check_switch_off(self, strategy: Optional[str] = None, symbol: Optional[str] = None,
                         connection: Optional[str] = None, raise_errors: bool = False) -> List[Dict]:
        """Apply the user's switch-off rules (``switchoff.check``) and announce every deployment
        switched off, the same way every other trading event is announced. It only ever turns
        a deployment off; it never closes a position."""
        try:
            fired = switchoff.check(strategy, symbol, connection)
        except Exception as e:  # noqa: BLE001 - report loudly, never kill the caller
            if raise_errors:
                raise
            msg = f"could not check the switch-off rule: {e}"
            if msg != getattr(self, "_switch_off_error", None):   # once per distinct problem, not every 15 s
                self._switch_off_error = msg
                self.publish("trade", _journal("failed", strategy=strategy, symbol=symbol,
                                               connection=connection, error=msg, action="switch_off"))
            return []
        self._switch_off_error = None
        for ev in fired:
            self.publish("trade", ev)
        return fired

    # ------------------------------------------------------------ extra exits
    def manage_exits(self, strategy: str, symbol: str, connection: str, candles: List[Dict],
                     timeframe: str, rules: Optional[Dict]) -> List[Dict]:
        """Apply a strategy's extra exits (``exits.py``) to the position it holds here, on
        closed ``candles`` of the prices it trades on. Called at each candle close.

        Checked once per closed bar per position, like the backtest, so a page refresh that
        re-evaluates the same bar does nothing twice. A close that fails is journalled by
        ``_close`` and tried again at the next evaluation. Exits run whatever the trading mode,
        like an exit signal: off stops new trades, not the way out of one.

        The trailing stop is moved at the venue (``move_stop``) when the best close since entry
        calls for a tighter stop than the one in force. If the move fails the old stop stays, a
        ``failed`` event is journalled, and the next bar tries again. The stop in force and the
        best close are saved in positions.json, so a restart neither forgets a moved stop nor
        loosens it."""
        if not rules or not candles:
            return []
        key = f"{connection}:{symbol}"
        out: List[Dict] = []
        with self.lock:
            pos = self.positions().get(key)
            if not pos or pos.get("strategy") != strategy:
                self._exit_bar.pop(key, None)
                return []
            bar = candles[-1]["ts"]
            if self._exit_bar.get(key) == bar:
                return []
            self._exit_bar[key] = bar
            limit = exits.time_limit_bars(rules, timeframe)
            if limit:
                held = exits.bars_held(int(pos["opened_at"]) * 1000, candles, timeframe)
                if held >= limit:
                    ev = self._close(key, "time limit")
                    if ev.get("event") != "closed":
                        self._exit_bar.pop(key, None)  # the close failed: try again next time
                    out.append(ev)
                    return out
            if exits.trailing(rules):
                ev = self._trail(key, pos, candles, timeframe, rules)
                if ev:
                    out.append(ev)
        return out

    def _trail(self, key: str, pos: Dict, candles: List[Dict], timeframe: str, rules: Dict) -> Optional[Dict]:
        """One trailing-stop step for a held position, at a candle close. Not while the
        position is provisional: there is no known stop order or entry to trail from yet."""
        if pos.get("provisional"):
            return None
        side, d = pos["side"], (1 if pos["side"] == "long" else -1)
        initial = pos.get("initial_stop", pos["stop"])
        r_dist = abs(pos["entry"] - initial)
        entry_bar = exits.entry_bar_ts(int(pos["opened_at"]) * 1000, timeframe)
        since = [c["close"] for c in candles if c["ts"] >= entry_bar]
        best = (max if d == 1 else min)([pos.get("best", pos["entry"]), pos["entry"], *since])
        p = self.positions()
        if key in p and p[key].get("best") != best:
            p[key]["best"] = best
            self._save_positions(p)
        new = exits.trail_stop(rules, side, pos["entry"], r_dist, best, pos["stop"])
        if new is None:
            return None
        last = candles[-1]["close"]
        if (last - new) * d <= 0:   # a stop past the price now would fire at once: wait for a bar
            return None
        try:
            ad = self.adapter(pos["connection"])
            if getattr(type(ad), "move_stop", None) is adapters.BaseAdapter.move_stop:
                if pos.get("trail_unsupported"):
                    return None
                p = self.positions()
                if key in p:
                    p[key]["trail_unsupported"] = True
                    self._save_positions(p)
                ev = _journal("skipped", connection=pos["connection"], strategy=pos["strategy"],
                              symbol=pos["symbol"], action="move_stop",
                              reason=f"{getattr(ad, 'label', 'this venue')} cannot move a stop, so the trailing "
                                     f"stop is not applied; the stop stays at {pos['stop']}")
                self.publish("trade", ev)
                return ev
            res = ad.move_stop(pos["symbol"], side, new, pos.get("stop_order_id"))
        except (adapters.AdapterError, TradeError) as e:
            ev = _journal("failed", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
                          action="move_stop", error=str(e), stop=pos["stop"], wanted_stop=new,
                          note="the old stop stays; tried again at the next bar")
            self.publish("trade", ev)
            return ev
        p = self.positions()
        if key not in p:          # closed meanwhile (reconcile or the kill switch): nothing to record
            return None
        old = p[key]["stop"]
        p[key].update({"stop": new, "trailed": True,
                       "stop_order_id": res.get("stop_order_id") or p[key].get("stop_order_id")})
        self._save_positions(p)
        ev = _journal("stop_moved", connection=pos["connection"], strategy=pos["strategy"], symbol=pos["symbol"],
                      side=side, reason="trailing stop", stop_from=old, stop_to=new, best_close=best,
                      warnings=res.get("warnings", []))
        self.publish("trade", ev)
        return ev

    # ------------------------------------------------------------ reconcile / kill
    def reconcile(self) -> List[Dict]:
        """Detect positions the exchange closed (stop or target hit). Returns live position details.

        A position is booked closed only when the venue's reads confirm it is gone
        (``_confirm_missing``): one read that does not show it never closes it.

        Runs on its own thread beside the signal threads. The venue reads are slow, so they run
        outside ``self.lock`` on a snapshot; this never writes that snapshot back. A position
        found closed is handed to ``_finalize_close``, which re-reads under the lock and acts
        only if the record is still that same position, so a close by an exit signal or the kill
        switch meanwhile is journalled once, and a position opened meanwhile is kept.

        It also retries closes the venue refused (``pending_close``, see ``_close_refused``).

        Every connection is due on the first round, so starting the dashboard checks them all
        at once rather than waiting out each venue's pace. A connection with nothing of ours
        open is still read when its venue can list positions opened elsewhere on the account,
        at most every ``IDLE_CHECK_EVERY`` seconds. How each read went is kept in ``checks``."""
        out = []
        with self.lock:
            p = self.positions()
        now = time.time()
        retried = False
        for key, pos in p.items():  # refused closes whose next try is due, whatever the read pace
            pending = pos.get("pending_close")
            if pending and self._missing_for(key, pos):
                continue   # the venue did not show it: the reads below settle that first
            if pending and now >= float(pending.get("next_try") or 0):
                self._close(key, pending.get("reason") or "retrying a refused close", expect=pos)
                retried = True
        if retried:
            with self.lock:
                p = self.positions()
        held = {pos["connection"] for pos in p.values()}
        due, pace = set(), {}
        for c in self.connections():
            pace[c] = self._reconcile_every(c) if c in held else max(self._reconcile_every(c), IDLE_CHECK_EVERY)
            if now - self._checked_at.get(c, 0.0) >= pace[c]:
                due.add(c)
        for c in due:
            self._checked_at[c] = now
        errors: Dict[str, str] = {}
        for key in [k for k in list(self._missing) if k not in p]:  # closed meanwhile
            self._missing.pop(key, None)
        for c in due:  # a read that would confirm a miss must be new, not the adapter's cached one
            if any(pos["connection"] == c and self._missing_for(key, pos) for key, pos in p.items()):
                try:
                    self.adapter(c).forget_cached_reads()
                except Exception:  # noqa: BLE001 - the read below reports a broken connection
                    pass
        for c in due & held:  # what the account is worth, for the daily loss
            try:
                self._note_equity(c, self.adapter(c).balance(""), now)
            except Exception:  # noqa: BLE001 - unreadable: the last reading and closed trades still count
                pass
        for key, pos in p.items():
            if pos["connection"] not in due:  # read recently: show what that read said
                out.append({**pos, "live": self._live.get(key)})
                continue
            try:
                live = self.adapter(pos["connection"]).position(pos["symbol"])
            except Exception as e:  # noqa: BLE001 - network: try again next round
                errors.setdefault(pos["connection"], str(e))
                out.append({**pos, "live": None, "error": str(e)})
                continue
            if pos.get("provisional"):   # an entry whose fill is unknown: the venue settles it
                if live is not None:
                    self._missing.pop(key, None)
                    self._live[key] = live
                    rec = self._resolve_provisional(key, pos, live) or pos
                    out.append({**rec, "live": live})
                    continue
                verdict = self._confirm_missing(key, pos, now)
                if verdict == "confirmed":
                    self._drop_provisional(key, pos, "two reads in a row did not show it")
                elif verdict == "protected_timeout":
                    if self._drop_provisional(key, pos, "not shown for a long time; leftover orders cancelled"):
                        try:
                            self.adapter(pos["connection"]).cleanup(pos["symbol"])
                        except Exception as e:  # noqa: BLE001 - report loudly: a leftover order is dangerous
                            self.publish("trade", _journal(
                                "failed", connection=pos["connection"], symbol=pos["symbol"],
                                error=f"could not cancel leftover orders: {e}", action="cleanup"))
                else:
                    out.append({**pos, "live": None, "missing_at_venue": True})
                continue
            if live is None:
                verdict = self._confirm_missing(key, pos, now)
                if verdict == "protected_timeout":
                    since = (self._missing_for(key, pos) or {}).get("since", now)
                    ev = self._finalize_close(key, pos, None, None)
                    if ev:
                        mins = int(round((now - since) / 60.0))
                        self.publish("trade", _journal(
                            "closed_after_missing", connection=pos["connection"], strategy=pos["strategy"],
                            symbol=pos["symbol"], side=pos["side"], qty=pos["qty"],
                            missing_seconds=int(now - since),
                            message=f"The venue has not shown the {pos['side']} {pos['symbol']} for "
                                    f"{mins} minutes while a stop or target of it stayed active, so it "
                                    f"is booked closed and its leftover orders were cancelled."))
                elif verdict == "confirmed":
                    self._finalize_close(key, pos, None, None)
                elif verdict == "no_deal_timeout":
                    self._booked_without_proof(key, pos)
                else:  # not confirmed gone: still ours to manage, shown with the last read of it
                    out.append({**pos, "live": self._live.get(key), "missing_at_venue": True})
            else:
                self._missing.pop(key, None)  # seen again: the earlier miss was a bad read
                self._live[key] = live
                out.append({**pos, "live": live})
        for c in due:
            self._record_check(c, now, pace[c], sum(1 for pos in p.values() if pos["connection"] == c),
                               errors.get(c))
        return out

    def _record_check(self, connection: str, at: float, every: float, held: int, error: Optional[str]) -> None:
        """Note how this round's read of ``connection`` went, and what else is open there."""
        foreign, ferr = None, None
        try:
            foreign = self.adapter(connection).foreign_positions()
        except Exception as e:  # noqa: BLE001 - a nicety on top of the check: never fatal
            ferr = str(e)
        prev = self._checks.get(connection) or {}
        if held == 0 and foreign is None and not ferr:
            # nothing of ours open, and this venue cannot list anyone else's: nothing was read
            self._checks[connection] = {"checked_at": None, "ok": True, "error": None, "positions": 0,
                                        "foreign": None, "every": every,
                                        "note": "nothing of this app's is open here"}
            self._save_checks()
            return
        if held == 0 and ferr:
            error = ferr
        self._checks[connection] = {
            "checked_at": prev.get("checked_at") if error else int(at),
            "ok": not error, "error": error, "failed_at": int(at) if error else None,
            "positions": held, "foreign": prev.get("foreign") if foreign is None else foreign,
            "every": every}
        new = {(f.get("symbol"), f.get("side")) for f in foreign or []} - \
              {(f.get("symbol"), f.get("side")) for f in prev.get("foreign") or []}
        if new:  # said once in the journal, the first time each one is seen
            _journal("foreign_positions", connection=connection, positions=foreign,
                     reason="positions opened elsewhere on this account")
        self._save_checks()

    def _save_checks(self) -> None:
        try:
            state.write_json(CHECKS, self._checks)
        except OSError:  # a status file is never worth failing a reconcile over
            pass

    def checks(self) -> Dict[str, Dict]:
        """Per connection: when its positions were last checked at the venue, or why they could
        not be. Read from this process when it has checked (the dashboard), otherwise from the
        last dashboard's file. ``stale`` says the last check is older than three rounds: the
        dashboard is stopped, or the venue has not answered since."""
        saved = self._checks or state.read_json(CHECKS, {})
        now = time.time()
        out = {}
        for name in self.connections():
            c = dict(saved.get(name) or {"checked_at": None, "ok": None, "error": None, "foreign": None,
                                         "note": "not checked yet: positions are only checked while "
                                                 "the dashboard runs"})
            last, every = c.get("checked_at"), float(c.get("every") or 15.0)
            c["stale"] = bool(last) and now - last > 3 * max(every, 15.0)
            out[name] = c
        return out

    def _missing_for(self, key: str, pos: Dict) -> Optional[Dict]:
        """The miss record of exactly this position (not one it replaced on the same market)."""
        miss = self._missing.get(key)
        return miss if self._same_position(miss, pos) else None

    def _confirm_missing(self, key: str, pos: Dict, now: float) -> Optional[str]:
        """One more venue read did not show ``pos``. Returns None while it is kept open,
        "confirmed" once the read missed it ``MISS_CONFIRM_READS`` times in a row, at least
        ``MISS_CONFIRM_SECONDS`` apart, with no stop or target of it reported active, and
        "protected_timeout" once it has been missing for ``MISS_PROTECTED_MAX_SECONDS`` without
        a break although a stop or target stayed active. On a venue that lists its closed deals
        (``LISTS_DEALS``) the reads alone are not proof: it is "confirmed" only once its deal is
        listed, and "no_deal_timeout" after the same wait without one. (An entry whose fill is
        unknown may never have had a deal, so for it the reads decide everywhere.) Until then the position stays on the
        books, its exits and the kill switch still act on it. A read that shows it again drops
        this record (``reconcile``), so every count and clock starts over; so does a gap of more
        than ``MISS_GAP_SECONDS`` between two reads that miss it, since nothing was read then."""
        miss = self._missing_for(key, pos)
        gap = max(MISS_GAP_SECONDS, 3 * self._reconcile_every(pos["connection"]))
        warned = bool(miss and miss["warned"])   # the user was told once already
        if miss is not None and now - miss.get("seen_at", now) > gap:
            miss = None   # the reads stopped meanwhile: the misses before the gap say nothing now
        if miss is None:
            miss = {"order_id": pos.get("order_id"), "opened_at": pos.get("opened_at"),
                    "reads": 0, "last_at": 0.0, "since": now, "warned": warned}
            self._missing[key] = miss
        miss["seen_at"] = now
        if not miss["reads"] or now - miss["last_at"] >= MISS_CONFIRM_SECONDS:
            miss["reads"] += 1  # a separate read, not one too soon after the last miss
            miss["last_at"] = now
        try:
            protected = self.adapter(pos["connection"]).protection_active(pos["symbol"])
        except Exception:  # noqa: BLE001 - cannot tell: the two-read check still applies
            protected = None
        if protected:
            # its stop or target is still live at the venue, so the position is probably open
            # too: keep managing it, and tell the user once that the venue's reads disagree
            if not miss["warned"]:
                miss["warned"] = True
                self.publish("trade", _journal(
                    "missing_but_protected", connection=pos["connection"], strategy=pos["strategy"],
                    symbol=pos["symbol"], side=pos["side"], qty=pos["qty"],
                    message=f"The venue's position read did not show the {pos['side']} {pos['symbol']}, "
                            f"but its stop or target is still active there, so it is kept as open. "
                            f"Check it on the venue; closing it here closes it there too."))
            if miss["reads"] >= MISS_CONFIRM_READS and now - miss["since"] >= MISS_PROTECTED_MAX_SECONDS:
                return "protected_timeout"
            return None
        if miss["reads"] < MISS_CONFIRM_READS:
            return None
        if pos.get("provisional"):   # it may never have filled, so no closed deal will be listed
            return "confirmed"
        if self._close_listed(pos, miss):
            return "confirmed"
        if now - miss["since"] >= MISS_PROTECTED_MAX_SECONDS:
            return "no_deal_timeout"
        if not miss.get("no_deal_said"):
            miss["no_deal_said"] = True
            self.publish("trade", _journal(
                "missing_no_close_shown", connection=pos["connection"], strategy=pos["strategy"],
                symbol=pos["symbol"], side=pos["side"], qty=pos["qty"],
                message=f"The venue no longer shows the {pos['side']} {pos['symbol']}, but its list of closed "
                        f"trades does not show it closed either, so it is kept as open: its exits, the kill "
                        f"switch and the limits still cover it. Check it on the venue."))
        return None

    def _close_listed(self, pos: Dict, miss: Dict) -> bool:
        """Whether the venue's own list shows ``pos`` closed. True on a venue that cannot list
        its deals: there the reads decide, as before. A list that cannot be read proves
        nothing. The deals found are kept in ``miss``, so booking them needs no second read."""
        ad = self.adapter(pos["connection"])
        if not getattr(ad, "LISTS_DEALS", False):
            return True
        try:
            fills = ad.exit_fills(pos["symbol"], pos["side"], int(pos["opened_at"]) * 1000)
        except Exception:  # noqa: BLE001 - unreadable is not "no deal", and not proof either
            return False
        if not fills or not (_finite(fills.get("qty")) and fills["qty"] >= DEAL_COVERS * float(pos["qty"])):
            return False
        miss["fills"] = fills
        return True

    def _booked_without_proof(self, key: str, pos: Dict) -> Optional[Dict]:
        """Book a position the venue showed neither open nor closed for the whole wait, and say
        plainly that this is an estimate to check."""
        ev = self._finalize_close(key, pos, None, None)
        if ev:
            self.publish("trade", _journal(
                "closed_without_proof", connection=pos["connection"], strategy=pos["strategy"],
                symbol=pos["symbol"], side=pos["side"], qty=pos["qty"], pnl=ev.get("pnl"),
                message=f"For {MISS_PROTECTED_MAX_SECONDS / 60:.0f} minutes the venue showed neither the "
                        f"{pos['side']} {pos['symbol']} nor its close, so it is booked closed at an estimate. "
                        f"Check on the venue that it is really closed."))
        return ev

    def _reconcile_every(self, connection: str) -> float:
        """Seconds between checks that this connection's positions are still open. The user's
        ``execution.reconcile_seconds`` wins; otherwise the venue's own pace, since a venue that
        holds the stop on its own server and meters every call can be read less often."""
        mine = self.cfg.get("execution", {}).get("reconcile_seconds")
        if isinstance(mine, (int, float)) and mine > 0:
            return float(mine)
        try:
            return float(getattr(self.adapter(connection), "reconcile_every", 15.0))
        except Exception:  # noqa: BLE001 - a connection that cannot be built: the default pace
            return 15.0

    def kill(self, on: bool, source: str = "user", model: str = "") -> Dict:
        """Stop (or resume) all trading. Stopping skips every waiting approval and closes every
        position this app opened. Each one is tried on its own: a connection that cannot be
        reached never keeps the others open. Returns the closes that went through in ``closed``
        and the ones that did not in ``failed``; reconcile keeps trying those."""
        state.write_json("kill.json", {"on": on, "at": int(time.time())})
        # who flipped it is recorded so the Desk can show "your agent turned the kill switch on"
        # apart from the user doing it themselves; it never changes what the switch does
        _journal("kill_switch", on=on, source=source, **({"model": model} if model else {}))
        closed, failed = [], []
        if on:
            with self.lock:
                try:
                    for a in self.approvals():
                        try:
                            self.decide(a["id"], False)
                        except TradeError:
                            pass  # it expired just now, so it cannot be approved either
                except Exception as e:  # noqa: BLE001 - nothing opens while the switch is on; go on to the closes
                    self.publish("trade", _journal("failed", action="skip_approvals", error=str(e)))
                for key, pos in list(self.positions().items()):
                    try:
                        ev = self._close(key, "kill switch", expect=pos)
                    except Exception as e:  # noqa: BLE001 - one position must never stop the rest
                        ev = _journal("failed", connection=pos.get("connection"), symbol=pos.get("symbol"),
                                      action="close", reason="kill switch", error=str(e))
                        self.publish("trade", ev)
                    if ev.get("event") == "closed":
                        closed.append(ev)
                    elif ev.get("event") == "failed":
                        failed.append(ev)
        self.publish("trade", {"event": "kill_switch", "on": on, "closed": len(closed), "failed": len(failed)})
        return {"kill_switch": on, "closed": closed, "failed": failed}

    def rebaseline(self, connection: str) -> Dict:
        """Measure the total-loss floor from the account's equity NOW. Needed after a deposit
        or a withdrawal, which would otherwise read as profit or loss."""
        conns = self.connections()
        if connection not in conns:
            raise TradeError(f"no connection called {connection!r}")
        conns[connection]["baseline_equity"] = float(self.adapter(connection).balance(""))
        conns[connection]["baseline_at"] = int(time.time())
        state.write_json(CONNECTIONS, conns)
        _journal("floor_rebaselined", connection=connection, equity=conns[connection]["baseline_equity"])
        self._reset_day(connection, conns[connection]["baseline_equity"])   # money moved in or out is not today's profit or loss
        return {"ok": True, "connection": connection, "baseline_equity": conns[connection]["baseline_equity"]}

    def floors(self) -> Dict:
        """Per connection: what it has lost since it was added, your floor, and the venue's,
        plus what its open stops could lose and the room left (``risk.loss_room``): the same
        numbers the entry check uses, so an agent can see why an entry would be refused."""
        out = {}
        lim = self.cfg["limits"]
        try:
            over = risk.validate_limit("stop_overshoot_pct", lim.get("stop_overshoot_pct", risk.STOP_OVERSHOOT_PCT))
        except ValueError:
            over = None  # the entry check refuses and says why; here the allowance is unknown
        held = list(self.positions().values())
        for name in self.connections():
            st = self.account_state(name)
            mine = risk.exposure([p for p in held if p.get("connection") == name])
            ctx = {**st, "account_open_risk_usd": mine["open_risk_usd"],
                   "account_open_risk_unmeasured": mine["open_risk_unmeasured"]}
            out[name] = {**st, "max_total_loss_usd": lim.get("max_total_loss_usd"),
                         **risk.loss_room(ctx, lim, over)}
        return out

    def _pauses_snapshot(self) -> Dict:
        """The entry pauses running right now, through ``pauses.snapshot`` (the same functions the
        check uses, and the same the CLI's ``limits --set`` uses), so the screen, the CLI and the
        gate cannot disagree."""
        rows, torn = _journal_rows()
        return pauses.snapshot(list(self.connections()), rows, torn, self.cfg["limits"], time.time())

    def summary(self) -> Dict:
        self._refresh_config()  # the snapshot shows the limits on disk now, not those loaded at startup
        return {"kill_switch": self.kill_on(), "keys_stored_in": secrets.backend(),
                "pauses": self._pauses_snapshot(),
                "connections": [{"name": n, **{k: v for k, v in c.items()}} for n, c in self.connections().items()],
                "positions": list(self.positions().values()), "approvals": self.approvals(),
                "checks": self.checks(), "today": self.today(),
                "journal": journal(200),
                "limits": dict(self.cfg["limits"]), "limits_are_default": state.limits_are_default(),
                # what the open-risk and same-side limits measure, so a status read shows the room left
                "exposure": risk.exposure(self.positions().values()),
                "switch_off": switchoff.overview(),
                "execution": {k: self.cfg["execution"].get(k) for k in
                              ("max_slippage_pct", "max_adverse_drift", "max_favourable_drift", "nofill_retries")}}
