---
name: opentradingagents-new-strategy
description: Write a new opentradingagents strategy from an idea, a description of trading rules, or a markdown file someone shared. Use when the user describes entry/exit rules, pastes a strategy written in words, or wants an idea turned into a strategy that can be backtested, shared and traded.
---


## Where the ideas come from

`$CLI library` holds 856 indicators and 801 concepts to build from (see the
opentradingagents skill). A concept article gives you the technique; write from that, not
from the Pine source beside it, which is mostly non-commercial and share-alike licensed.

The indicator helpers already cover what those concepts lean on most: `swings`,
`fair_value_gaps`, `structure` (break of structure and change of character), `order_blocks`,
`liquidity_levels`, `volume_profile` and `vwap`, alongside the classical `sma`, `ema`, `rsi`
and `atr`. Each structural helper returns events with the bar index they happened at, and
all of them are confirmed-only - a pivot does not exist until the bars after it do, so
reading the newest bar as a swing high is a lookahead that backtests beautifully and loses
money.

# Writing a opentradingagents strategy

<HARD-GATE>
Do NOT write signal.py until you have asked the questions below and the user has answered
them. This applies however simple the idea sounds. A strategy written from an incomplete
description backtests fine and loses real money, because the gaps were filled silently.
</HARD-GATE>

## 0. Is the idea already written down?

Nothing ships prebuilt: every strategy on this machine is one you wrote. So check what is
already there with `$CLI list` before writing another, and if a folder exists with
`built: false`, the idea is already captured - the rules, the markets, the timeframe, the
params. **Do not re-ask what that file answers.** Read it, ask only about what it genuinely
leaves open (usually the stop), and write `signal.py`.

The questions below are for a new idea that exists only in the user's head.

## 1. Settle the rules first — one question at a time

Ask about each missing piece below, **one question per message, waiting for the answer**.
Skip anything the user already said. Prefer a multiple choice over an open question.

1. **What closes a losing trade?** Every entry needs a `stop` — it sets the position size,
   and an entry without one is refused by the risk gate. A strategy with no stop cannot run.
2. **What closes a winning trade?** A fixed target, an opposite signal, a trailing stop?
3. **Long only, or short too?** Shorting is a separate decision, not a mirror image.
4. **Which market and timeframe?** These become `markets:` and `timeframe:`.
5. **Which numbers should stay adjustable?** Those go in `params:` so a backtest can sweep
   them; the rest are fixed parts of the idea.
6. **When should it NOT trade?** Chop, news, thin volume, the weekend.

Then read the rules back in two or three sentences and get a yes before writing any code.
If the user does not know an answer, propose a default, **say it is your choice**, and
write it into strategy.md so nothing invented is invisible.

## 2. The folder

Write it to the user's own strategy folder, **not** to a `strategies/` folder beside
whatever directory this session started in. `~/.opentradingagents/strategies` (or
`$OPENTRADINGAGENTS_HOME/strategies`) is the one place every session and the dashboard both
read, so a strategy written here is on their Desk whatever folder they open next time.

```
~/.opentradingagents/strategies/<name>/   # name: lowercase, digits, dashes; matches the frontmatter
  strategy.md               # frontmatter + the idea in plain words
  signal.py                 # the rules as a pure function
  backtest.json             # written by `opentradingagents backtest --write`
```

## 3. strategy.md

Only `name`, `markets` and `timeframe` are required. Add the rest when they say something.

```markdown
---
name: my-strategy
timeframe: 4h              # 1m, 15m, 1h, 4h, 1d ...
markets: [BTCUSDT]         # what it was designed for
data: binance              # whose candles the rules run on (default: the user's config)
lookback: 200              # closed bars passed to generate(); enough for the slowest indicator (default 300)
params: {fast: 12, slow: 26}
risk:
  risk_per_trade_pct: 1.0  # % of equity lost if the stop is hit, max 5 (the user's limits still win)
tags: [trend]
# for a strategy you intend to share:
version: 0.1.0
author: <github handle>
license: Apache-2.0
source_url: null
---

# My strategy

What it does, in plain words. The first paragraph becomes the description shown in the
library, so write it for someone who has never traded.

**When it works:** ...

**When it fails:** ... (be honest; every strategy has a market that eats it)

**Decisions made while writing this:** anything you chose because the user did not say.
```

### Which data source

`data:` says where the candles come from, because the rules only mean something against
specific candles. `opentradingagents list --sources` shows what is available:

- `binance` - crypto, free, no key, streamed live
- `fortell` - crypto, US stocks and commodities; needs the Fortell connection; polled live
- `phoenix` - Phoenix perps: crypto, US stocks, ETFs, commodities and FX; no key; history from
  each market's listing (about a year for BTC); polled live
- `hyperliquid` - Hyperliquid perps; no key; the last 5000 candles of a timeframe; polled live
- `tradexyz` - trade.xyz on Hyperliquid: US stocks, indices, commodities and FX (`AAPL`,
  `XYZ100`, `GOLD`); no key; the last 5000 candles; polled live
- `csv:<path>` - a file the user has
- a name the user wrote themselves in `~/.opentradingagents/data/<name>.py`

Leave it out and the user's configured default is used. A strategy on a stock must set it:
Binance has no AAPL.

## 4. signal.py

```python
from dashboard.indicators import atr, closes, ema   # sma, rsi, highest, lowest, crossed_above/below

def generate(candles, params, position):
    # candles: list of CLOSED bars, oldest first: {ts, open, high, low, close, volume}
    # position: "long" | "short" | "flat"
    return {"action": "long" | "short" | "flat" | "hold",
            "stop": float | None, "target": float | None, "reason": "why"}
```

- `long`/`short` = be in that position (enter or flip). Every entry needs a `stop`.
- `flat` = exit or stay out. `hold` = change nothing.
- Pure function: no network, no files, no randomness, no state between calls.
- Use only `candles` up to the last element. Never peek ahead.
- Return `hold` while indicators are warming up.
- **If an indicator you need is not in `dashboard.indicators`, write it in this file.**
  It is an ordinary Python file; nothing is blocked by a missing helper.

## 5. Debug it before you report anything

```
opentradingagents validate my-strategy                                   # does generate() run at all
opentradingagents backtest my-strategy --symbol BTCUSDT --trades         # does it do what you meant
opentradingagents backtest my-strategy --symbol BTCUSDT --fee-bps 10 --slippage-bps 5   # with costs
```

Read the result and check each of these. Every one is a real bug that passes `validate`:

| What you see | What it usually means |
|---|---|
| `trades: 0` | the entry condition never fires — a warm-up `hold` that never ends, or an indicator that is always `None` |
| `skipped_entries` > 0 | entries had no stop, or the stop was on the wrong side of the price |
| every trade the same side | a crossover tested in one direction only, or `allow_short` off without meaning to |
| `win_rate` above ~0.7 | usually look-ahead: an indicator using the bar it is deciding on |
| `exit_reason` is almost never `stop` | the stop is so wide it never binds; the size is then wrong too |
| out-of-sample much worse than `all` | the parameters fit the past, not the market |
| the result changes a lot with `--param x=<nearby value>` | fragile; a real edge survives small changes |

Then report honestly, **quoting the numbers you just ran, including out-of-sample and with
costs on**. Do not tune parameters until the rules are right: a strategy that only works at
one exact setting does not work.
