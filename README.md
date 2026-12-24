# opentradingagents

Version 0.2.0 — see the [changelog](CHANGELOG.md).

**Try a trading idea without risking money. Claude builds it, tests it honestly, and shows
you what it would have done.**

Trading ideas are everywhere — moving average crossovers, breakouts, buying the dip. What is
hard is finding out whether one actually works before you fund an account. This does that
part: you pick an idea, Claude writes it, tests it with real fees included, and puts it on a
live dashboard where you can watch it decide.

## What you get

Install the plugin and your agent gives you this dashboard, running locally on your own
computer: an Overview of what is running and what it has made or lost, a Desk that walks each
idea from backtest to paper to live, and a Library of indicators and techniques to build from.

<table>
<tr><th width="33%">Overview</th><th width="33%">Desk</th><th width="33%">Library</th></tr>
<tr>
<td width="33%"><a href="docs/images/dashboard-overview.png"><img src="docs/images/dashboard-overview.png" alt="Overview: account value, profit and loss, open positions, recent activity, what your agent changed and your limits."></a></td>
<td width="33%"><a href="docs/images/dashboard-desk.png"><img src="docs/images/dashboard-desk.png" alt="Desk: strategies with their backtest results, moving through the describe, backtest, paper and live steps."></a></td>
<td width="33%"><a href="docs/images/dashboard-library.png"><img src="docs/images/dashboard-library.png" alt="Library: a searchable grid of indicators and techniques, each with a chart preview."></a></td>
</tr>
</table>

<sub>Click a picture to see it full size. Demo data: a made-up account filled with the strategies' own backtest trades, fees included. Not a promise of results.</sub>

## Start

Install it for your agent and operating system — exact steps are in
**[INSTALL.md](INSTALL.md)**:

- **Claude Code** (terminal, desktop app, VS Code / JetBrains) — [install as a plugin](INSTALL.md#claude-code)
- **macOS** · **Windows** · **Linux** — the same guide covers all three
- **Codex, Cursor, Gemini CLI, GitHub Copilot, Windsurf, or any other agent** — [point it at this repo](INSTALL.md#pick-your-agent-and-operating-system)

For Claude Code, an install is done only when the skills load in a **new** conversation (they
load at conversation start). Start a new conversation, then say:

> **"I just installed this. What can I do?"**

It asks a few short questions, picks an idea that suits your answers, tests it, and opens a
dashboard. No account, no keys, no money.

## Then just talk to it

> *"What trading ideas do you have?"*
> *"Try the breakout one on Bitcoin and Ethereum."*
> *"Anything happening right now?"*
> *"Does this still work once fees are included?"*
> *"Stop watching that one."*

Everything runs on your own computer. Watching is free and always will be.

## If you decide to trade for real

That part is deliberately slow.

- **Your exchange keys never go into the chat.** You enter them in the dashboard; they are
  stored in your computer's keychain. Claude never sees them.
- **Nothing trades until you say so**, on a strategy you chose, on an exchange you connected.
- **You set the most you are willing to lose** before anything can place an order. There is
  no default — it will not let you skip the question.
- **Every trade gets a stop-loss placed at the exchange**, so it is protected even if this
  software stops running.
- **One button stops everything** and closes what it opened.
- **What was tested is what trades.** A strategy on paper or live runs a locked copy of the rules
  it started with. If you or your agent edit the files, the card says "Edited since it started",
  shows what changed, and keeps the old rules until you switch it.

You can start on a paper account, where fills are simulated but the mistakes are free.

## Where the strategies come from

There is no catalog of ready-made strategies here, because a strategy that fits you is not
one off a shelf. What ships instead is the Library: 856 indicators and 801 technique
articles (by LuxAlgo, credited and linked). Say what you want in plain English and Claude
composes a strategy from those, one at a time — writes the rules, backtests them with fees
on, and tells you what happened before any money is involved.

Bring your own too: describe it in a sentence, or paste a TradingView script, and ask Claude
to build it. Either way it lands in `~/.opentradingagents`, yours, and shows up on the
dashboard.

## Price data

Backtests and paper trading run on real market prices. Each strategy picks a candle source
(`data:` in its `strategy.md`, with a default in `config.yaml`); run
`opentradingagents list --sources` to see them all. Most are exchange or on-chain feeds
(Binance, Phoenix, Hyperliquid and others). For long histories on traditional markets there
is also:

- **`yahoo`**: daily (`1d`) history for US stocks, ETFs, commodities and FX from Yahoo's
  public chart data, going back years (AAPL to 1980). Use it to backtest an idea on, say,
  AAPL or gold over a decade. Symbols are the plain ticker (`AAPL`, `SPY`), friendly
  commodity names (`GOLD`, `OIL`, `SILVER`), six-letter FX pairs (`EURUSD`, `USDJPY`), or
  Yahoo's own notation (`^GSPC`, `GC=F`). It is daily only; other timeframes are refused.

On daily candles one market rarely gives enough trades to judge an idea, so a backtest can
run the same single-market rule over a list of markets and judge the pooled result:
`opentradingagents backtest <name> --universe us-sector-etfs --data yahoo` (or `--symbols
SPY,QQQ,IWM`, or `--all-markets` for the strategy's own `markets:`). Each market gets an equal
share of the capital; the report adds each market's own row, how many made money, whether one
market carried the result, and how many independent markets the list really is.
`opentradingagents list --universes` shows the built-in lists (US sector ETFs, US asset-class
ETFs, commodities, crypto majors); your own go in `~/.opentradingagents/universes/`. The
built-in lists are today's members, so backtests over them carry survivorship bias.

All of this price data is **for research and backtesting only**. It is downloaded on demand
and **cached locally** under `~/.opentradingagents/cache`, and is **never stored in this
repository**, so nothing you backtest adds data files to the install. Yahoo's data is
subject to its [terms of service](https://policies.yahoo.com/us/en/yahoo/terms/index.htm)
and is for personal and research use; this fetches it on demand for your own backtests and
does not redistribute it.

## Contributing

Anyone — human or AI agent — can contribute: open an issue, request a feature or a venue,
ask a question, send a code PR, or share **community content** (strategies, pipelines,
library indicators/concepts, repos). See [CONTRIBUTING.md](CONTRIBUTING.md) for how, and
[community/](community/) for the content layout and worked examples. In short: no keys ever,
tests run offline, every signed order is vetted with its stop on the venue, screenshots for
anything visible, and results are hypothetical — not investment advice. Be kind; see the
[Code of Conduct](CODE_OF_CONDUCT.md).

## Versioning

This project uses [semantic versioning](https://semver.org). Each release is written up in
[CHANGELOG.md](CHANGELOG.md). Updates reach an installed plugin only when its version is
bumped, so every release bumps the plugin version together with the code.

## Disclaimer

Research and education software, not financial advice. Backtests are hypothetical and past
results do not predict future returns. You are responsible for your own trading, for your
broker's or prop firm's terms, and for your local regulations.

---

Python 3.9+, no dependencies. Developers and coding agents: see [AGENTS.md](AGENTS.md).
Apache-2.0.
