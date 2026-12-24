---
name: opentradingagents-trade
description: Trading opentradingagents strategy signals on an exchange (crypto futures via CCXT, a Fortell evaluation, or a local broker adapter). Use when the user wants to connect an exchange or broker, trade a strategy with real or paper money, set up trading on Fortell, Binance, Bybit or OKX, run a strategy on a prop evaluation, trade signals automatically or with approval, check positions or trades, set risk limits, or stop all trading.
---

# Trading opentradingagents signals

Trading is set up and controlled **in the opentradingagents dashboard**, not in this chat.

Answer by the three rules in the opentradingagents skill: never name a file, never end
with nothing running, do the work rather than listing commands. Setting up trading takes
minutes and several answers from the user - put the strategy on the dashboard to watch
first, so they have something real on screen while the rest is decided.

## Before anything trades: whose numbers are these?

Ask these **one at a time, waiting for each answer**, before switching any strategy on.
Never carry an answer over from a default, from the strategy's author, or from another
account. Risk appetite belongs to the person, not to the tool or the strategy.

1. **Which connection**, if more than one - and say whether it is real money or practice,
   in those words.
2. **The floor**: how much they are willing to lose on this account in total. Trading
   cannot be switched on without it (`limits.max_total_loss_usd`); the dashboard asks for
   it while connecting.
3. **How much per trade.** Read the balance first (`$CLI trading`) and propose a number
   from it. The strategy's `risk:` is a suggestion from its author about someone else's
   money.
4. **Ask me or auto.** Default to ask.
5. **If more than one position may be open at once:** how much they would lose if every
   open stop hit together (`max_open_risk_usd`), and how many positions may sit on one side
   at once (`max_same_side_positions`). Several altcoin longs move together and act like one
   big bet. Both are off until the user picks a number; propose one from the balance and the
   per-trade risk, never pick it silently.
6. **A switch-off rule, if they want one** (optional). Ask whether this strategy should switch
   itself off, and at what numbers: see "Switch-off rule" below. Never propose the numbers.

Check `limits_are_default` in `$CLI trading`: while it is true nobody has ever chosen the
hard limits, which ship at $100 a trade, $5,000 a position and $300 a day - sized for
nobody, and often larger than the whole balance. Treat it as a blocker, not a detail.

Apply the answers instead of leaving them in the chat:

```
$CLI limits --set max_risk_per_trade_usd=1 --set max_daily_loss_usd=2 --set max_open_positions=1
```

`limits --set` can only hold a limit the same or make it stricter (a smaller money or count
cap, a shorter symbol list). Loosening a limit, and setting the floor the first time, are
refused and have to be done in the dashboard (Connections, Limits), where the user is. So
never reach for the CLI to raise a cap; send the user there. The floor
(`max_total_loss_usd`) is set in the dashboard while connecting, as above; from the CLI you
may only lower it.

Then read back what you are about to do in two sentences and wait for a yes.
You explain, guide and report; the user connects and decides in the dashboard.

`$CLI` is `python3 "<this skill's base directory>/../../bin/opentradingagents"`, written out
in full in every call: not stored in a shell variable, which zsh does not split into words.

## Never handle API keys

- Never ask for, read, store or repeat API keys, secrets or passphrases.
- If the user pastes a key into the chat: do not use it. Tell them plainly that it has
  now been exposed, that they should **delete that key at the exchange and create a new
  one**, and enter the new one only in the dashboard.
- Keys entered in the dashboard go to the macOS Keychain (or an owner-only private file on
  other systems) on their own computer. opentradingagents and Claude never see them.

## Connecting an exchange: walk them through it, step by step

**First, look.** Run `$CLI trading` and read `connections` before saying anything. If the
venue they want is already there, do NOT walk them through connecting it - they will
rightly wonder why you are asking for a key they already gave you. Say it is connected,
name it, and go straight to the decisions that are still missing: the floor if it is
unset, how much per trade, and ask-or-auto. The same applies the moment you have read
anything out of that account, such as its balance or loss room: you could only have read
it through a connection that exists.

Only when there is no connection for that venue, walk them through it. The key goes into
the dashboard, never into the chat. Start the dashboard yourself (`$CLI dashboard --open`),
then give them one step at a time and wait - do not paste a wall of instructions. The
steps differ by venue.

### Fortell (a paper evaluation)

**If the Fortell MCP tools are connected, use them first.** They act for the user's wallet
already, so you can read their account with no key at all: which evaluation is running, its
equity, how much loss room is left, the markets, the prices. Do that BEFORE asking anything
- it turns "which evaluation are you on?" into "you are on the $100 evaluation with $4.34
of loss room, 17 days left".

**A key is still needed, because the engine is not you.** You read the account over this
connection; opentradingagents places the orders - a program on their computer, running at
candle close long after this conversation ends. It needs a credential of its own.

**Get the key over the Fortell connection if you can.** Check what the Fortell tools offer
before sending anyone to a website: if a key can be issued or read over the connection,
use that - it is faster and nothing is pasted anywhere. Fall back to the website steps
below only when it cannot.

However it arrives, the key goes **straight into the dashboard's connect form and nowhere
else**. Never print it, never repeat it back, never put it in a file. If the user pastes
one into the chat themselves, tell them to revoke it and make a new one.

1. **If the connection cannot issue one, on fortell.finance**: Settings -> API keys -> create one with the **`trade-evaluation`**
   scope. A read-only key connects fine and then fails at the first order. The key is shown
   once.
2. **In the dashboard**: Trading -> Connect exchange -> **Fortell** (first in the list).
   No download: it talks to Fortell directly.
3. Paste the key into **API key**. Leave **API secret** empty - Fortell has no secret, just
   the one key. Leverage **1**.
4. **"Stop everything after losing $..."** - this is the floor, and it is required. Read
   their evaluation's own drawdown limit first (`$CLI trading` shows the loss room once
   connected, or ask them) and set the floor **below** it, so opentradingagents stops
   before Fortell does.
5. **Connect & test** reads their balance back. Then come back to the chat and finish the
   questions above: how much per trade, and ask-or-auto.

Say plainly: an evaluation is paper money with real simulated fills, so this is the safest
possible way to see the whole thing work. But the drawdown rail is real, and fees alone can
end a run - a strategy trading several times a day burns it without a single bad call.

**Sharing the account with another agent.** Fortell keeps one position per market per
account. opentradingagents tags every order it sends, and only counts positions carrying its
own tag: it never manages, closes or cancels the stop of a position another agent opened,
and it will not open in a market where another agent already holds one.

### Phoenix (the user's own account, real money)

This is Phoenix directly, not Fortell: real USDC on Solana. Orders are signed on this
computer by a **trading wallet** that can trade but cannot withdraw. The connect form refuses
the main wallet's key, because that one can withdraw.

1. **One-time, outside the dashboard**: make a fresh Solana wallet for trading. From the main
   wallet, set it as the Phoenix account's **position authority** (the `DelegateTrader`
   instruction: https://docs.phoenix.trade/sdk/accounts#set-position-authority). Send the
   trading wallet about 0.02 SOL for network fees.
2. **In the dashboard**: Trading -> Connect exchange -> **Phoenix**. **Wallet address** is the
   main wallet's public address. **Trading key** is the trading wallet's secret key. Leave
   **Solana RPC** empty unless they have their own.
3. Positions are always **isolated**: each one is funded from the cross account when it opens.
4. Set the floor, then **Connect & test**. It reads the balance and the fee wallet's SOL.

Say plainly: this is real money, and a leaked trading key cannot withdraw but can still
place bad trades. Start with a very small size.

### Binance, Bybit, OKX or any CCXT exchange

1. **In the dashboard**: Trading -> Connect exchange -> pick it. First use installs exchange
   support (about a minute, one time).
2. **At the exchange**: create a **trade-only** key with **withdrawals disabled**, restricted
   to their IP if offered. Futures must be enabled - these are perpetual futures, not spot.
3. **Start on testnet** - Binance, Bybit and OKX all have one, and testnet keys are separate
   from real ones. Leave the testnet switch on.
4. Leverage **1x**, margin **isolated**. Higher leverage moves the liquidation price closer;
   cross margin lets one trade drain the whole balance.
5. Set the floor, then **Connect & test**, then finish the questions in the chat.

### Hyperliquid or trade.xyz

trade.xyz lists US stocks, indices, commodities and FX as perps on Hyperliquid (`xyz:AAPL`).
Each is its own row in the dashboard because each keeps its own margin: a strategy reading
`tradexyz` prices trades on a trade.xyz connection, one reading `hyperliquid` on a Hyperliquid one.

1. **At Hyperliquid**: More -> API -> create an **API wallet** and authorize it. It can trade
   but cannot withdraw. Testnet and mainnet each need their own.
2. **In the dashboard**: Connections -> the Hyperliquid or trade.xyz row (testnet first) ->
   **Wallet address** (the account's) and **API wallet private key**. The account wallet's
   own private key is refused, because it can withdraw.
3. Leverage, margin and the floor as above, then **Connect & test**. A trade.xyz balance is
   its own margin: if it shows 0, the user moves USDC to trade.xyz on Hyperliquid first.

### A broker CCXT does not cover

Copy `dashboard/adapters/TEMPLATE.py` to `~/.opentradingagents/adapters/<name>.py` and
implement it - you may write the code, but the keys still go only into the dashboard.

## Pausing

**Off is the pause.** The strategy keeps watching, keeps deciding and keeps its signal
history; it opens no new trades. The venue stays on record while it is off, which is what
lets that held position's exit still reach the exchange. A position it already holds is still closed when the
strategy decides to exit - stopping trading is not the same as abandoning a trade.

Two things that are NOT a pause, and say so when a user reaches for them:

- **Discarding it** removes the card entirely. A position it holds is left to the
  stop-loss at the exchange, because the strategy is no longer deciding anything. Paper has
  no stop of its own: an idea that is not worth running is discarded, which says something,
  where a quietly paused one says nothing.
- **Stop all trading** (the kill switch) closes every position opentradingagents opened,
  at once. That is an emergency stop, not a pause.

## Switch-off rule

A rule the user decides **before** it is needed: once one live strategy's own closed trades
cross it, that strategy is switched to **off** on that exchange (the pause above: no new
entries; a position it holds is still managed and exited, its stop stays at the exchange).
It never closes a position and never switches anything on. The user is notified like any
other trade event, and the reason is in the journal.

There are no default numbers. **Ask the user for each one and use only what they say.** Do
not suggest values from the balance, the backtest or the strategy. Any of:

| Key | Means |
|---|---|
| `max_drawdown_usd` | give back this many dollars from its best point |
| `max_losing_streak` | this many losing trades in a row |
| `min_win_rate_pct` + `min_win_rate_after` | win rate under this %, judged once it has this many trades (both needed) |

```
$CLI switch-off <strategy> --symbol BTCUSDT --set max_drawdown_usd=50 --set max_losing_streak=4
$CLI switch-off <strategy> --symbol BTCUSDT --set min_win_rate_pct=35 --set min_win_rate_after=20
$CLI switch-off <strategy> --symbol BTCUSDT --set max_losing_streak=3      # stricter: allowed
$CLI switch-off                                                            # every rule and where it stands
$CLI limits --set switch_off_max_losing_streak=4      # a default for every live strategy without its own; CLI can set or tighten it, not clear or loosen it
$CLI promote <strategy> --symbol BTCUSDT --to live --venue <name> --switch-off max_losing_streak=4
```

Add `--connection <name>` when the strategy trades on more than one exchange. Only that
strategy's own closed live trades on that exchange count, from the moment the rule is set.
After it fires, it stays off until the user switches it back on in the dashboard; counting
then starts again.

The CLI can only set a rule or make the one in force stricter (a smaller drawdown, streak or
trade count, a higher win rate). Removing a threshold, `--clear`, a looser number, an own rule
that drops a threshold of the default it follows, switching back on (`promote` or `trade`)
a strategy its rule switched off, going live with it on another connection while it is off,
and deleting a live entry a rule covers (`trade --remove`, `discard`) are refused: they are
the user's decision. A stricter change
keeps the losses already counted; only a change the user makes starts the count again.
`$CLI trading` and `$CLI deployments` show each rule, its count now, and why it fired.

## Turning trading on or off for a strategy

The user can do it in the dashboard (active strategy → Trading), or ask you:

```
$CLI trade <strategy> --symbol BTCUSDT --mode off          # always fine: reduces risk
$CLI trade <strategy> --symbol BTCUSDT --mode ask [--connection <name>]
$CLI trade <strategy> --symbol BTCUSDT --mode auto --confirm-auto [--connection <name>]
```

- Only change modes when the user asks. Never switch anything on by yourself.
- **Auto needs an explicit yes in the chat first.** Before running it, tell the user which
  exchange it is and whether it is **real money or testnet/demo** (see `$CLI trading`),
  that orders will be placed without asking, and the risk limits that apply. Only after they
  confirm, run it with `--confirm-auto`.
- The strategy must be active, and an exchange must already be connected in the dashboard.
- A running dashboard shows the change within a couple of seconds, and the activity log
  records that it came from Claude.

If the strategy has a news check, switching it from off to `ask` or `auto` is refused until the
news was looked at for the live step: `$CLI news-check <strategy> --symbol X --step live`. A
concern there is always the user's to answer, in the dashboard. One already trading is not asked
again.

| Mode | What happens on a signal |
|---|---|
| Off (default) | Nothing is traded. |
| Ask me | Every entry waits for Approve / Skip in the dashboard (with a notification). It expires with the signal. |
| Auto | Entries are placed immediately. |

Exits of positions opentradingagents opened are always placed immediately, and every position gets
its stop-loss **on the exchange** the moment it opens (if the exchange refuses the stop, the
position is closed at once). Hard limits from `~/.opentradingagents/config.yaml` apply to every order:
risk per trade, max position size, max open positions, max daily loss, orders per hour,
allowed symbols, and, when the user set them, max open risk (every open stop hit, plus the new
entry) and max positions on one side. Exits are never blocked by any limit. An exit for a
position opentradingagents holds for that strategy never expires, and if the dashboard was not
running on the exit bar, it closes the position once it sees, in the strategy's own history,
that the trade the position came from ended by an exit signal (`exit_caught_up` in the
journal), unless the strategy is on that same side again by then (its next exit closes it).
A simulated stop, target or trailing stop is not caught up: the venue runs the real stop and
target, and the trailing stop is a stop at the venue that is moved again at the next bar. A
time limit is not caught up this way either: it counts bars from the live position's own
open and closes it at the limit, also after a sleep.

```
$CLI limits --set max_open_risk_usd=3 --set max_same_side_positions=2   # on, or lower; off (null) or higher is dashboard only
```

One more check is always on: an entry is refused when the stops already open on its
connection plus its own could lose more than the room left before the nearer floor (the
user's `max_total_loss_usd` minus what is lost so far, or what the exchange still allows).
Stops fill past their price in fast moves, so every stop counts `stop_overshoot_pct` worse
(default 20; 0 switches the allowance off; the CLI may only raise it, lowering is done in the dashboard). An open position with no stop refuses new entries.
`$CLI trading` shows the numbers per connection under `floors`: `open_risk_usd`,
`room_to_floor_usd`, `room_to_venue_usd` and `new_risk_allowed_usd`, the most one more entry
may risk now. When entries keep being refused for room, say so plainly; your agent may suggest
closing a position or a smaller risk per trade, never a looser floor.

### Optional entry pauses

Two brakes on **new entries**, both off until the user switches them on. They refuse only new
entries; exits, stops, targets, trailing stops, the kill switch and anything already open are
never touched, and paper tracking is not affected.

- **Pause after stops** (per connection): after a number of stop-outs within a window, new
  entries on that connection are paused for a while. `pause_after_stops` is the number of
  stops (null is off); `pause_stops_window_hours` and `pause_stops_hours` are the window and
  the pause length. A losing close by the exchange itself (a liquidation), or one it gave no
  reason for, counts as a stop.
- **Pause after a loss** (per strategy, market, side and connection): after a losing close,
  new entries on that side are paused for a number of candle closes of the strategy's
  timeframe. `pause_after_loss_candles` is that number (null is off). The other side stays
  allowed, and a later winning close on the same strategy, market, side and connection clears
  it.

```
$CLI limits --set pause_after_stops=3 --set pause_stops_window_hours=24 --set pause_stops_hours=24
$CLI limits --set pause_after_loss_candles=1
```

The CLI can switch a pause on or make it stricter (fewer stops, a longer window or pause, more
candles); switching one off or loosening it is done in the dashboard, where the user is.
`$CLI trading` and `limits --set` show whether a pause is running right now. Choosing a pause
is not choosing the money limits, so it never flips `limits_are_default`.

Offer these only when the user asks for them or talks about a run of losses or a losing streak,
and never pick the numbers for them silently: say what each does and let the user choose. They
are not modelled in backtests or paper. Try them knowing: in one past-data test of 180 strategy
and market pairs on 4h crypto, pausing after 3 stops in 24 hours made the worst drop somewhat
smaller with no reliable gain in profit, and pausing a strategy after each loss did not improve
results. That is one test, not a promise.

A strategy with a **time limit** (`exits: {time_limit: ...}` in its strategy.md, or a default
in `execution.exits`) is closed at market just after the candle that uses up its time, if
neither its stop nor its target was hit first, whatever its trading mode. The activity log
says `time limit`. The backtest and paper track close at that same candle's close.

A strategy with a **trailing stop** (`exits: {trailing_stop: {activation_r, distance_r}}`)
has its stop moved **on the exchange** at a candle close once the trade is far enough in
profit; it only ever tightens, and the activity log shows each move. Only venues that can
move a stop take such a strategy (Fortell and CCXT exchanges do); on any other venue it is
refused when it is sent to trade, with the reason. If a move fails, the old stop stays and
the move is tried again at the next candle.

Polled venues (Fortell etc.) deliver 1m signals a little late, so by the time an entry is
placed — immediately in Auto, or when you approve in Ask me — price has usually moved. The
entry is **re-sized at the current price and placed**, not dropped: the stop distance is
measured from the price now, so the risk still stays within your per-trade limit (the
approval card shows how far price has moved and the size/risk you would actually get). The
size is **never raised above what you approved** (or, in Auto, what was sized when the signal
fired): an adverse move only ever shrinks it. An entry is refused only when the setup is
genuinely broken — price already past the stop or the target — or when price has moved too far
since the signal: more than the adverse limit (`execution.max_adverse_drift`, default 0.5× the
stop distance) toward the stop, or more than the chase limit
(`execution.max_favourable_drift`, default 1× the stop distance) your way, which would be
chasing. If nothing fills within `execution.max_slippage_pct`, the entry is retried with a
fresh price up to `execution.nofill_retries` times (default 2), re-checking the setup each
time, then given up. That retry happens only when the venue says plainly that nothing filled.
When the outcome is unknown (the reply was lost, or the venue took the order but the account
does not show the position yet), the entry is **never sent again**: the journal shows
**Fill unknown (`open_unknown`)** and your agent tracks it as a provisional position with its
stop and target, counted against the limits and covered by exits and the kill switch, until
the venue shows it (`open_confirmed`, with the real entry and size) or two reads in a row show
it is not there (`open_not_filled`, nothing booked).

A **close** is never given up. If the venue refuses one (a server fault, a rate limit, a
refusal on price), the position is marked as waiting to close and its stop-loss stays at the
exchange. The close is tried again about every 15 s, then 30 s, then 60 s: six tries in about
three minutes, each one in the journal. After that the journal shows **Could not close
(`close_failed`)** once, and the close is still tried every 2 minutes until it goes through or the
stop or target closes the position. The same happens to a close by the kill switch. If you see
`close_failed`, tell the user the position is still open and ask them to check it on the venue.

One account read that does not show a position is never taken as "already closed": a close
then cancels nothing, keeps the position with its stop, and tries again, and the position is
booked closed (and its leftover stop or target cancelled) only once two separate reads in a
row miss it with no stop or target of it still active, the same check the position monitor
uses. After a close order, its stop is cancelled only when one more fresh read agrees that the
position is gone.

## Reporting (read-only commands you may run)

```
$CLI trading      # connections (never keys), open positions, pending approvals, recent activity
$CLI review       # an honest review of the recorded trades (see the main skill); --text to read
```

Explain positions and the activity log in plain words: what opened, what closed with what
result, what was rejected and why. When the user asks how they are doing or what is going
wrong, run `review` and read its `says` lines, always with the sample-size caveat: it reads
their own journal, small samples mislead, and a finding is a thing to check, never a reason to
raise risk or loosen a limit. It is read-only and never places, closes or changes anything.

`checks` says, per connection, when its positions were last checked at the venue
(`checked_at`), or that the check failed and why (`ok: false`, `error`). Positions are only
checked while the dashboard runs: `stale: true` means nothing has checked them for a while,
so what `positions` shows may already be out of date - say so. `foreign` lists positions open
on the account that opentradingagents did not open (another agent's, or opened by hand).

## Stopping everything

If the user wants to stop, or anything looks wrong:
```
$CLI kill         # skips pending approvals and closes every position opentradingagents opened
$CLI unkill       # allow trading again
```
The dashboard has the same switch ("Stop all trading").

Backtests and signals are not promises. Trading futures can lose real money quickly; say so
when the user moves from testnet to a live connection.

## Evidence before claims

Say nothing about money you have not just read from `$CLI trading` or the journal in this
message. "I placed it", "it should be closed", "it is probably filled" are not results.
If a command failed or you could not check, say exactly that instead.

## Prices come from the exchange you trade on

A `stop` is an absolute price, so the venue that has to fill it is the venue whose candles
the strategy should be reading. Once a strategy is set to trade on a connection whose
exchange also publishes candles (Fortell, Binance, Phoenix, Hyperliquid, trade.xyz),
opentradingagents switches that strategy's data
to it automatically — the dashboard card shows "prices from <source>".

A strategy that pins `data:` in strategy.md keeps it, because the author chose it, but the
card then warns that prices and orders come from different venues. Tell the user plainly:
the backtest describes one market and the orders go to another, so the stop and target may
sit at levels the trading venue never printed.

## The floor

Before anything can trade, the user has to decide **the most they are willing to lose on
that account in total** (`limits.max_total_loss_usd`). There is no default: switching a
strategy to `ask` or `auto` is refused until it is set, because a number nobody chose is
not a decision. The dashboard asks for it while connecting the exchange, which is the only
moment the account's size is known.

It is counted from the account's balance when the connection was added. After a deposit or
a withdrawal it must be re-measured, or a withdrawal reads as a loss.

Some exchanges have a floor of their own — a prop-firm drawdown rail, a margin line — and
the adapter reports what is left of it. An entry risking more than that remaining room is
refused with the reason, so opentradingagents stops before the exchange does.
