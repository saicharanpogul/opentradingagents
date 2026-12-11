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

Check `limits_are_default` in `$CLI trading`: while it is true nobody has ever chosen the
hard limits, which ship at $100 a trade, $5,000 a position and $300 a day - sized for
nobody, and often larger than the whole balance. Treat it as a blocker, not a detail.

Apply the answers instead of leaving them in the chat:

```
$CLI limits --set max_risk_per_trade_usd=1 --set max_daily_loss_usd=2 --set max_open_positions=1
```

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

| Mode | What happens on a signal |
|---|---|
| Off (default) | Nothing is traded. |
| Ask me | Every entry waits for Approve / Skip in the dashboard (with a notification). It expires with the signal. |
| Auto | Entries are placed immediately. |

Exits of positions opentradingagents opened are always placed immediately, and every position gets
its stop-loss **on the exchange** the moment it opens (if the exchange refuses the stop, the
position is closed at once). Hard limits from `~/.opentradingagents/config.yaml` apply to every order:
risk per trade, max position size, max open positions, max daily loss, orders per hour,
allowed symbols.

## Reporting (read-only commands you may run)

```
$CLI trading      # connections (never keys), open positions, pending approvals, recent activity
```

Explain positions and the activity log in plain words: what opened, what closed with what
result, what was rejected and why.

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
exchange also publishes candles (Fortell, Phoenix), opentradingagents switches that strategy's data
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
