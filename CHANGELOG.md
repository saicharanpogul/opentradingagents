# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The version in `.claude-plugin/plugin.json` must be bumped for an update to reach users who
installed the plugin, so every release bumps it together with `dashboard/__init__.py`.

## [Unreleased]

### Added
- Old against new: `version-trial start <name> --symbol X` runs a strategy's edited files on paper
  next to the version that runs now, from the same candle, with the same market, timeframe, costs
  and size, so the change is measured by itself and not mixed with a new market. The candidate
  gets its own locked copy (the same one `versions/` keeps) and its own record in
  `version_trials.json`; it is never a deployment row, the doors that switch a row refuse it while
  the trial runs, and the trading engine refuses an entry of it, so it never places a real order,
  also when the current version trades live. `version-trial status` compares trades, return after
  costs, worst drop, win rate, the trades alike and the ones that differ, with a verdict: too
  early until 20 closed trades differ, then better or worse only when the gap in R is 3 times its
  noise, else no clear difference. Starting one counts as a try in the luck check. `version-trial
  end --drop`, or `--keep --confirm-switch` (switches paper through `version-switch`; live does not
  move). Both keep the record and offer a lesson line. The paper card shows a running trial and
  the strategy's paper detail a compact side by side with Keep and Drop.
- A **lessons** list: a short, editable note of what past work taught, so an agent reads it
  before building the next strategy instead of repeating a dead end. `opentradingagents lessons`
  lists; `--add "text"` (with `--about` and `--strategy`), `--edit ID "text"` and `--remove ID`
  change it. Naming a strategy attaches the numbers from its latest recorded run; the agent never
  types those. At most 20 are kept, so the list stays read: a 21st is refused with a plain ask to
  edit, merge or remove one first, and a near-duplicate is refused with the one it matches. A
  lesson is one person's result on past data, not a rule, and it never changes your limits,
  trading modes, permissions or any hard rule. Text is plain only: anything key-shaped, or with
  invisible or direction-changing characters, is refused. The dashboard's Agents page gets a
  compact Lessons card to add, edit and remove them, and add/edit/remove are journalled.
- What was tested is what trades. Starting paper or going live saves a locked copy of the
  strategy (`strategy.md` and its `.py` files) under `versions/<id>/`, and that row runs the copy:
  signals, exits, stops, targets, risk, timeframe, lookback and data source. An edit to the files
  no longer reaches a running strategy at the next candle. The row shows "Edited since it started"
  with the changes in plain words (settings old and new, code files with line counts) and keeps
  the locked version until the user switches it. `version-diff` and
  `version-switch --confirm-switch` (CLI) and the row line on the Desk (page) do this. A paper
  switch starts the paper record again from now, with the old dates in the journal. A live switch
  runs the go-live checks for the exact version, with the same `--anyway` escape and no other.
  An open position keeps the version it opened under, with its exits, until it closes; a switch
  never moves a stop at the exchange. Rows from before this release are locked at the first start
  to the files as they are (same signals, no order, no paper restart) and say "not known if this
  is what was tested". A missing or changed copy opens nothing and keeps exits running.
  `execution.lock_version` (default on) and `version-lock --on/--off` restore today's behaviour;
  a live row follows the files only with `--confirm-switch`.
- `backtest --nearby`: a report-only robustness check for your settings. It nudges each numeric
  parameter one at a time by about -20%, -10%, +10% and +20% (an integer setting moves by at
  least one, and two steps that land on the same whole number merge, so each row shows the real
  change next to the value it tried), re-runs the same backtest (same candles, costs, exits and
  funding; only that one parameter changes), and reports how many of those nearby settings still
  make money with at least half the base steadiness. It labels the result steady, mixed or
  fragile: steady needs both 80% or more holding overall AND no single setting that broke on
  half or more of its own steps, so one setting that falls apart makes the whole thing mixed and
  is named plainly. A step whose numbers come back exactly equal to the base run changed nothing,
  so it is marked "no effect" and kept out of the counts rather than padding the score. It names
  the weakest setting when something fails, and adds one plain sentence to the result. It is a
  check, not an optimiser: it never names or ranks a best
  setting, never changes the pass or fail verdict, and its neighbour runs are not recorded as
  runs or counted as tried variants. Works on single-market, ranking and pooled runs; with
  `--holdout` the neighbours never see the held-back tail. The backtest detail page shows it as
  a "Do nearby settings work too?" card in "Is the edge real?". Runs saved before this existed
  are unaffected, and without the flag the output is byte-for-byte as before.
- Two optional entry pauses, both off until you switch them on, under `limits` in the config
  (and on the Connections page, Your limits). They refuse only NEW entries; exits, stops,
  targets, trailing stops, the kill switch and anything already open are never touched, and
  paper tracking is not affected. **Pause after stops** (per connection): `pause_after_stops`
  stop-outs within `pause_stops_window_hours` pause new entries for `pause_stops_hours`.
  **Pause after a loss** (per strategy, market, side and connection): a losing close pauses
  new entries on that side for `pause_after_loss_candles` candle closes of the strategy's
  timeframe; the other side stays open and a later winning close clears it. The CLI can switch
  a pause on or make it stricter; switching one off or loosening it is done in the dashboard.
  Choosing a pause does not count as choosing your money limits. Not modelled in backtests.

### Changed
- The deflated Sharpe now counts every try, not every strategy. The trial count used to be the
  number of distinct strategies with a recorded backtest, so forty settings of one strategy
  counted as one try and an edited `signal.py` under the same `version:` was not counted at all.
  Each run now stores a `fingerprint` of its exact version (every `.py` file plus the settings
  that decide what it does), and the count has two honest ends: the **strict** end counts every
  distinct version on every distinct market, over all strategies (the same version run again
  with other costs or more bars is not a new try, but running one idea on several markets and
  keeping the best is, because that is a choice made on the results); the **lenient** end counts
  only the distinct strategies. The `deflated` block reports both counts and the probability at
  each (`deflated_sharpe` strict, `deflated_sharpe_lenient`), the `says` line names both, and the
  backtest page shows the range. `--nearby` neighbours are never counted. Old runs with no
  fingerprint fall back to strategy + version + params. **The pass rules, defaults and verdict
  logic do not change**, and `deflated_sharpe_min` stays opt-in and off by default. But that
  floor now reads the stricter count, so a user who has turned it on can see a run that used to
  pass now fail, because the honest trial count is higher. Nothing running on paper or live
  changes. `--trials N` still sets the count by hand and overrides both ends.
- `backtest --holdout` now records that the held-back window was looked at, with its dates and
  result, and says how many distinct versions of the strategy have now looked at an overlapping
  window ("3 versions have looked at this held-back window, so it is no longer unseen"). A second look by the same
  version is not a new look. Nothing is blocked; this is honesty, not a sealed exam.
- The "how many tries" counter (`variants.py`, the per-strategy variant count and its
  best-of-N warning) now uses the same fingerprint, so an edited `signal.py` counts as a new
  version and a re-run with other costs does not. It also reports "version N of this strategy"
  and how many versions have been tried in all.
- A strategy card now says which saved run its numbers come from and whether that run charged
  costs. One quiet line under the figures reads, for example, "Try 1 of 2 · best with costs ·
  costs 4.5 + 3 bps", or "Latest try · no costs charged" in amber, or "costs not recorded" for an
  older run. When several runs exist, a run that charged real costs is now picked over one that
  charged none or did not record them, so a no-cost best case never becomes the headline while a
  costed run exists. A no-cost run is used only when nothing else exists. The number, the
  sparkline, the verdict and the line always name the same run, and the paper page is compared
  against the costed backtest. Pass rules and saved results are unchanged.
- The paper detail page now reads as the twin of the backtest detail page: one header banner with
  the single answer to "how is it doing?" (ready, not ready yet with the plain reason, drifting,
  behind the backtest, or too early), its own glyph for each state, and the single Go live button
  inside the banner; a chip row; the same six tiles (each paper number against the backtest's);
  three columns for what it holds now, the last closed trade, and the readiness checklist; the
  equity curve; a two-column "Paper vs backtest" in the Tuned-vs-untuned style; the fills in the
  backtest trade-table style with every closed trade kept behind a "Show all" button; and a slim
  row naming the backtest it is the forward test of. The price source is shown as a safe label, so
  a file path or a feed URL never reaches the page. On a phone each trade row is two lines and the
  page never scrolls sideways. No number is shown three times any more, and there is only one Go
  live button.
- On a phone, the Connections tab no longer shows a blank blue dot when nothing is connected yet.
- Backtests, the strategy card and paper charge the costs of the venue you trade on, not of the
  source the prices come from. Pick the venue once: the one a strategy is set to trade on, else
  `execution.venue` in the config, else your only connected venue, else the one picked during
  setup. `backtest --venue <name>` tests another. Costs you type (`--fee-bps`, `--slippage-bps`,
  or `execution` in the config) always win. With no venue, or one whose costs are not known, a
  typical 10 + 5 bps per side is charged and the result warns that it is an assumption. Every
  result keeps where its costs came from. **Backtests run without cost flags, and strategy cards,
  charged nothing before, so they will now read lower;** `--fee-bps 0 --slippage-bps 0` still
  runs free. Results already saved are not changed.

### Fixed
- Sharing a backtest report no longer crashes. The "Is the edge real?" block of the report was
  built and then not returned, so any run saved with those checks could not be shared.
- A position whose stop was refused and whose emergency close failed too is no longer lost.
  Some adapters said it was closed, and the app journalled a plain failure with no record, so
  nothing tried the close again and the kill switch could not see it. It is now kept as open
  without a stop, said plainly, and closed as soon as the exchange allows it. Its risk counts as
  unmeasured until then.
- Stop all trading no longer gives up at the first connection it cannot use. Missing keys, or
  any error other than an adapter's own, stopped the loop and left every position after it
  open. Each position is now tried on its own, one that cannot be closed is retried like any
  refused close, and the page names what is still open instead of counting it as closed. The
  reply of `kill` keeps `closed` for closes that went through and adds `failed`.
- Live trading now honours a strategy's `allow_short` and `max_leverage`, as the backtest does.
  Live ignored both: a long-only strategy could open a short, and one capped at 1x its equity
  could open several times that. A short signal from a strategy that does not short closes its
  long and opens nothing. A strategy that sets no `max_leverage` has the default, 1.0, so its
  live positions are now held to 1x the account's equity, the size its backtest used.
- Two approval requests for one market can no longer open two positions. Approving a second
  request from the same strategy placed a second order and overwrote the first position's
  record. A newer signal now replaces the older waiting request, and an approval is refused
  while that market already has a position on the connection.
- One line of the trade journal cut off by a crash no longer stops every entry until the file is
  repaired by hand. The line is skipped, reported once, and counted on the safe side: as one order
  if it may be from the last hour, and as an unknown loss if it may be from today, which refuses
  entries when an account's balance today is not known either.

- On an exchange that lists its closed trades, a position is no longer booked closed only because
  a few reads did not show it. The app waits until the exchange lists the close, and books that
  figure. Until then it stays covered by its exits, the kill switch and the limits. After ten
  minutes with neither the position nor its close, it is booked as an estimate, and says so.
- `opentradingagents profile --set` is no longer a side door around the tighten-only
  limits. Its two money answers (risk per trade and the loss floor) land in the hard limits
  and were written with no direction check, no finite check and no journal entry, so
  `profile --set max_total_loss_usd=1000000` undid a floor `limits --set` would have kept.
  Every money answer from outside the dashboard now passes the same gate as `limits --set`
  (`state.limits_loosening_reason`): it can only tighten, a first floor is refused with the
  same sentence, and each change is journalled as `limits_set`. A refused answer writes
  nothing and is not marked answered. The dashboard's profile page keeps its own path and can
  still set or raise them. Money answers must be finite everywhere. `init --force` keeps the
  limits already in config.yaml and refuses to replace a file it cannot read.
- A position whose reads fail to show it is no longer booked closed across a gap in the reads.
  The clock ran from the first miss for ever, so one miss, ten minutes of sleep and one more
  miss booked a live position closed and cancelled its stop. A gap longer than two minutes (or
  three check intervals) now starts the count and the clock over.
- A close never trusts one empty read, and never cancels protection before the position is
  confirmed gone. An adapter's `close()` took one position read that did not show the position
  as "nothing to close": it cancelled the position's stop and target and returned `{}`, which
  the engine booked as closed at once. One such read can miss a position that is still open,
  which then had no stop and was no longer tracked. Now `close()` cancels nothing on an empty
  read; the engine counts it as one miss in the reconcile check that already books a close the
  venue made (two fresh reads in a row, no stop or target of it still active) and books it,
  with the venue's own fill and reason, and cancels the leftovers only once confirmed. Until
  then the position stays on the books with its stop and the close is retried like a refused
  one (not while a miss is being confirmed, so no extra orders). After a close order, every
  adapter cancels the stop only when one more fresh read agrees (`BaseAdapter.confirm_closed`).
  Fortell's `close()` cancelled the stop right after the order without checking the account; it
  now waits for the position to leave, and a refusal named in a 200 reply counts only while
  the position still shows. Covers CCXT (and Hyperliquid), Bullet, Imperial, Jupiter Perps,
  Pacifica, Phoenix and Fortell.
- One number that is not a number (NaN) no longer switches a limit off. Every comparison with
  NaN is false, so a single NaN P&L from an exchange let entries past the daily loss limit until
  midnight UTC, and a hand-written `.nan` or `.inf` limit in config.yaml did the same. An entry
  is now refused, naming the number, when a limit, the order or the account holds one; a close
  is never booked with one.
- Exits are no longer lost to a late or sleeping dashboard. An exit signal for a position
  your agent holds for that strategy never expires now (entries still do), and the live loop
  catches up an exit it never sent: if the dashboard was asleep or stopped on the exit bar,
  the simulated position is flat by the next bar and no exit signal comes again. It closes a
  live position only when its own entry signal (strategy, market, side, bar) matches exactly
  one simulated trade that filled on the next candle and ended by an exit signal on a later
  bar, and the strategy is not on that same side again now (then its next exit closes it, and
  closing early would only pay the costs twice). The close goes through the normal path
  (retried if refused), one at a time per position, journalled as `exit_caught_up`. Not
  caught up: a simulated stop, stop gap, target or trailing stop (the venue runs the real
  stop and target, and `manage_exits` moves the trailing stop at the venue again at the next
  bar), and a time limit (`manage_exits` already counts bars from the live position's own
  open, also after a sleep). New positions record their timeframe; one whose timeframe no
  longer matches the strategy is left alone.
- macOS: an exchange key is no longer put on a command line, where other programs could read it
  while it was saved, and never shows in an error. A failed Keychain write put the whole key in
  the message the page shows. The key now goes to `security` on stdin, a failed write gives a
  fixed message, and key values are hidden in an exchange's error text when connecting or
  testing.
- The daily loss limit (`limits.max_daily_loss_usd`) counts open trades, fees and funding, not
  only trades closed today. Per connection it uses the worse of today's closed trades and how
  far the account has moved since 00:00 UTC (`day_equity.json`). When the account cannot be
  read, closed trades count as before. `trading` shows the number under `today`.
- The redesigned dashboard's Activity shows every warning the engine writes: a position kept
  open while the exchange does not list it, one booked closed after going missing, and a missed
  exit being caught up. An event the page does not know is shown with its message. A failed
  close reads `close failed`, not `order refused`. Actions from the command line and from any
  agent are listed, under `Agent`. A loss floor keeps its cents (`$94.50`, not `$95`).
- An entry whose outcome is unknown is never sent again, and is tracked. Several adapters
  turned "the account does not show the position yet" (or a lost reply) into `NoFillError`,
  which the engine retries with a new order: a slow account view could open the position
  twice. Now only the venue saying plainly that nothing filled is a `NoFillError`; an order the
  venue took with no position showing yet, a reply lost to a timeout, a 5xx or an unreadable
  body, or a position read that fails after the order raises the existing
  `UnknownOrderError` (now with the order's ID). The engine records it as a provisional
  position (signal, stop, target, the size asked for): it counts against the position, risk
  and orders-per-hour limits, exits and the kill switch cover it, and reconcile settles it,
  filling in the real entry and size when the venue shows it (`open_confirmed`) or dropping it
  with no P&L after two reads in a row do not (`open_not_filled`). Before, an
  `UnknownOrderError` was journalled as failed and the position, if it existed, was not
  tracked at all. Covered: Fortell, Bullet, Pacifica, Phoenix (landed but not shown),
  Jupiter Perps (request landed, no keeper fill yet), Imperial (order taken, no position)
  and CCXT (no final order record and no position). A failed stop read-back after a real
  fill no longer loses the fill.

### Added
- An optional news check, off unless a strategy asks for it with `news_check: true`. The strategy
  is held between backtest and paper, and between paper and live, until the news was looked at.
  Your agent reads the news with its own tools and records it with `opentradingagents news-check`:
  nothing in the core uses a news feed or a key. Nothing found opens the step. Something found is
  weighed against the backtest: the agent picks go, wait or reject, or you do with `decide: user`.
  Before live it is always you, in the dashboard, and an agent cannot undo your answer.
  `news-checks --held-back` shows what a held strategy would have done on paper since.
- Pooled backtests: `backtest <name> --symbols A,B,C`, `--universe <list>` or `--all-markets`
  on a single-market strategy runs the same rule on every market with equal capital
  (`dashboard/pooled.py`). Curves are summed on a union calendar (daily bars bucketed to the
  UTC date, so session-open and midnight stamps line up; a market is held as cash before its
  first bar and after its last), trades are pooled, and the verdict, one common out-of-sample
  split, walk-forward and deflated Sharpe read the pooled result. The report adds
  `per_symbol`, `breadth`, `concentration`, `concurrency`, `n_eff` and an equal-weight
  buy-and-hold. One run is recorded per list, and each further list tried for a strategy
  adds a trial. `--holdout` and `--random-entry` are refused for pooled runs for now.
- Named lists of markets in `dashboard/universes/` (`us-sector-etfs`, `us-asset-class-etfs`,
  `commodities`, `crypto-majors`), overridable in `~/.opentradingagents/universes/`, and
  `list --universes`. Each notes that it is today's members, so backtests carry survivorship
  bias.
- `data.load_many` fetches a list of markets one at a time, skipping and listing a market
  that fails or is too short and stopping at once on a rate limit. `csv:<path>` accepts a
  `{symbol}` placeholder. The Yahoo provider and Binance klines are paced by token buckets.
- `opentradingagents review`: an honest review of your own trading journal over a window
  (default last 7 days; `--days N`, `--since YYYY-MM-DD`, `--connection`, `--strategy`). It
  reads only the desk's own recorded files and never calls a venue, fetches a price, or
  touches any order, mode, limit or connection. It reports totals (wins, losses, net P&L,
  fees, biggest win and loss); breakdowns by strategy, symbol, side, hour-of-day (UTC),
  weekday, holding time and close reason; stop overshoot (realised loss vs the risk planned at
  entry); refused entries grouped by reason, with a hypothetical outcome only where recorded
  signal prices can tell it; manual actions; and same-side concentration. Every slice carries
  its sample size, using the uncertainty helpers in `dashboard/stats.py`. A slice is only
  raised as a finding when it has at least 10 trades and its win-rate range, widened with a
  Bonferroni correction for the number of slices compared, still excludes the overall rate;
  everything thinner is listed as "too few trades to tell". Findings are phrased as
  observations to check, never as advice and never as a reason to raise risk or loosen a
  limit. JSON by default with a plain-English `says` list first; `--text` for a readable
  report. Ids, keys and signatures are redacted. (`dashboard/review.py`)
- A configurable schedule runs the review automatically. `review --schedule daily --at 18:00`,
  `--schedule weekly --weekday 6 --at 18:00`, `--schedule days --interval-days N --at 00:00
  --timezone Asia/Kolkata`, or `--schedule off`; `review --schedule` alone shows it. The time
  of day takes minutes and an IANA timezone (default UTC, read with the standard-library
  `zoneinfo`); an unknown zone is refused with a clear error. The every-N-days cadence is
  anchored to the last completed run so it does not drift, and a missed run (dashboard off)
  runs once at next start, not once per missed slot. The running dashboard writes each due
  report to `reviews/YYYY-MM-DD.json` (plus `.txt`), keeps the last N, records a
  `review_ready` journal event and raises a dashboard notification. `review --latest` prints
  the latest stored report. New config block `review` in `state.DEFAULT_CONFIG`. Changing the
  schedule is read-only, so it is allowed from the CLI.

### Fixed
- The review schedule reads an unquoted `every: off` as off. PyYAML reads that word as
  false, which the schedule refused, and a config written without PyYAML had it unquoted.
  The built-in parser now reads and writes `on` and `off` the way PyYAML does.

### Changed
- The Sharpe of a market that closes is no longer too high. It was annualised with 365 days of
  bars on every market, so daily US stocks, which print about 252 bars a year, read about 20%
  high and a true 0.84 passed the 1.0 rule as 1.01. The rate now comes from the data's own bar
  times (`backtest.bars_per_year`), holidays included, for single-market, holdout, universe and
  pooled runs, and is kept with each result. **Sharpe figures on stocks, ETFs and other markets
  with closing hours will read lower;** markets open every day are unchanged. Saved results are
  not rewritten, and the deflated Sharpe reads each one back at the rate it was made with.
- `backtest --symbols` on a single-market strategy used to be ignored silently; it now runs
  a pooled test. Strategies that rank markets against each other keep their `--symbols`.
- The first-run screen no longer covers the stop button. "Stop all trading" shows on it
  whenever an exchange is connected, its confirm dialog and any failed-close message appear
  above it, and it does not open by itself for someone who already has a connection or an
  open position.
- Paper, live and `signal` refuse a strategy that ranks markets against each other with a
  plain sentence, instead of failing with a confusing error.
- Paper is never "Ready for real money" on results that miss part of its run. When a track
  has run longer than the prices on hand, its figures cover only the latest part, while its
  day count ran from the start, so one that lost money earlier could read as ready. It now
  says how much of the run the prices still cover.
- `opentradingagents limits --set` can now only hold a hard limit the same or make it
  stricter: a smaller money or count cap, a shorter allow-list of symbols, or a lower
  total-loss floor. A change that loosens a limit, or that sets the floor for the first
  time, is refused whole (nothing is written) and points your agent to the dashboard
  (Connections, Limits), where you decide. Each limit's safe direction lives in one table
  in the code, so a new limit has to declare its own. The dashboard endpoint is unchanged
  and can still loosen. This is a guard rail on the supported agent path, not a sandbox: an
  agent with shell access could still edit the config file by hand.
### Fixed
- Yahoo candles: a stock split no longer reads as a crash. Yahoo re-adjusts its whole
  history after a split, and the cache joined the new prices onto the old ones. When a day
  held by both has a close more than 0.5% apart, the cache is dropped and fetched again.

### Added
- `backtest --funding-bps PER_8H`: perpetual funding as a backtest cost, charged on position notional and pro-rated by bar duration (positive means longs pay shorts). Off by default. Reported in `costs`, per trade and as `funding_usd`, with a line in `says` when it moves the return by more than a tenth.
### Fixed
- Library pictures are fetched only over https and only from the hosts the library uses. A
  card's `imageUrl` was opened as it stood, so a `file://` address read a local file and an
  `http://` one could reach the local network. A redirect to any other host is refused.

### Added
- Deflated Sharpe Ratio on every backtest (`dashboard/deflated.py`, pure standard library):
  `deflated_sharpe` (0 to 1) and `trials` report the chance the edge is real once the number
  of ideas tried is accounted for, following Bailey and Lopez de Prado (2014). It is computed
  on the same per-bar returns as the Sharpe. Report only by default; an opt-in rule
  `deflated_sharpe_min` lets a user make it gate the verdict.
- `opentradingagents backtest --trials N` sets how many ideas were tried (default: the
  distinct strategies with a recorded backtest). The across-trials Sharpe variance is read
  from the recorded runs when available, else a documented fallback.
- `opentradingagents backtest --holdout PCT` carves the last PCT of bars off first as an
  untouched final slice, reported separately under `holdout`; the usual in/out-of-sample
  split runs on the rest. Default off, so existing results are unchanged.
### Fixed
- `init --force` keeps the paper gate (`promotion`), the pass rules (`rules`) and the
  execution guards (`execution`), as it already kept the hard limits. It used to reset them
  to the shipped values without saying so, which could loosen a gate the user had set.

### Added
- Floor-hit odds: how likely an account is to reach its loss floor, from the room left and
  how the deployed strategies actually trade. A fixed-seed Monte Carlo over the next N trades,
  in R multiples read from live trades, then paper, then backtests (labelled which). Shown as
  `opentradingagents risk` and as a compact line with a structured hover on each connection in
  the dashboard, computed in the background and cached so it never blocks the page. Report
  only: it changes no limit and names no single number as the answer.
### Fixed
- `indicators.structure` reports a broken swing once. The same break used to come back on
  every bar that closed beyond the level. `order_blocks` lists a candle once, even when two
  breaks start from it.
- An order whose reply is lost (a timeout or a dropped connection) is no longer taken as "not
  placed". CCXT exchanges and Hyperliquid send a client order ID made before sending and look it
  up; Imperial checks the position and Jupiter Perps the transaction signature. Found: the stop
  goes on as usual. Not found: the error stands. Cannot tell: a new `UnknownOrderError`, never
  retried.
- Plain error messages: an expired API key is no longer shown as an expired signal, a venue
  that has paused new trades is no longer called a server fault that will be retried, and an
  amount such as $49.80 keeps its cents.
### Added
- Two optional hard limits on what is open as a whole: `max_open_risk_usd` (the most lost if
  every open stop hits, the new entry included) and `max_same_side_positions` (the most
  positions long, or short, at once). Both are off until the user sets them; exits are never
  blocked.
- An always-on check of the room left before a floor, with no setting needed: an entry is
  refused when the stops already open on its connection plus its own could lose more than the
  room left before the nearer floor (your `max_total_loss_usd` minus what is lost so far, or
  what the exchange still allows). Stops fill past their price in fast moves, so every stop,
  open or new, counts `stop_overshoot_pct` worse (default 20; 0 switches the allowance off).
  An open position with no stop to measure refuses new entries. Exits are never blocked.
- `opentradingagents trading` shows, per connection under `floors`, the open risk to the
  stops, the room to your floor and to the exchange's, and the most one more entry may risk
  (`new_risk_allowed_usd`).
- `limits --set` keeps to the tighten-only rule for these too: it may switch
  `max_open_risk_usd` or `max_same_side_positions` on or lower them, and may raise
  `stop_overshoot_pct`. Switching a cap off, raising it, or lowering the allowance is done in
  the dashboard. A limit with no declared direction is now refused by the CLI, not accepted.

### Added
- `opentradingagents agent` saves the name the desk credits your actions to, so a name survives
  a fresh shell where an exported `OPENTRADINGAGENTS_AGENT` would be lost: `agent --set <name>`
  saves it, `agent` shows the name in force and where it comes from, `agent --clear` removes it.
  Order of precedence: `OPENTRADINGAGENTS_AGENT`, then a confirmed host marker (`CLAUDECODE=1`),
  then the saved name, then `cli`. The name is only a label and grants no right; reserved words
  such as `dashboard` are refused. GrokBot is now a supported agent in the dashboard's Agents page.
- The Actions list shows each agent's own mark in a clearer badge, and a question mark when no
  agent was recorded. A stopped deployment reads "Stopped" and a discarded one "Removed", where
  they read "Live" and "Paper" before.
- The Agents page's "Connect an agent" window now lets you pick your agent at the top (Claude
  Code, Codex, Cursor, Gemini CLI, GitHub Copilot, Windsurf, GrokBot, or any other) and shows
  that agent's own true steps in place, matching `INSTALL.md`: clone and open it (or, for Claude
  Code, add and install the plugin), name it with `agent --set`, and ask "what can
  opentradingagents do?" to confirm. No step tells you to copy skills into a vague folder. Cursor,
  GitHub Copilot and Windsurf are supported agents too, each with its own card and mark.

### Fixed
- Every journalled action now records who did it, so the Agents page stops crediting actions to
  Claude that Claude never took. Starting, going live, stopping, discarding or removing a
  deployment, from the command line, stamps the acting agent (or `cli`); the same change made in
  the dashboard is stamped `dashboard` and is not listed as an agent action. An entry with no
  recorded source reads as unknown ("Not recorded"), never as Claude, and is credited to no one.

## [0.2.0] - 2026-12-16

### Added
- Phoenix, Hyperliquid and trade.xyz as candle sources (#11).
- Trade your own account on Hyperliquid and trade.xyz (#12) and on Phoenix (#13).
- Experimental venues: Pacifica (#33), Imperial (#34), Bullet (#35) and Jupiter Perps (#36).
- Run one strategy on several exchanges, each priced on its own venue (#37).
- Dashboard redesign: new visual language, Library detail pages, a Connections tree, a
  multi-exchange step 4 and per-strategy pages (#40).
- Library detail API: an item's relationships, concept cluster and tier, and what implements
  it (#39).
- Finish setup after connecting: account-aware limits, what to trade, and ask-or-auto (#15).
- Journal records who changed the kill switch and the risk limits (#38).
- `opentradingagents --version` prints the version.

### Changed
- Paper tracks charge realistic fees and slippage by default, and read the prices of the
  venue the strategy trades on (#31, #25).
- Paper warms up on history, like the live signal does (#9).
- A paper track must be profitable after costs before it can go to real money (#29).
- Position size follows the venue's own free-margin rule rather than a fixed reserve
  (#14, #24).
- Reconcile at the venue's pace: Fortell positions are checked every 60 s (#28).
- An approved entry re-prices at the current price instead of being dropped as stale, and a
  missed fill is retried (#21).
- The live toggle asks "trade it anyway?" instead of dead-ending on a CLI flag (#17).
- Limits set while the dashboard runs are enforced on the next order (#18).
- Fortell orders name their ledger, and a stop or target close records Fortell's own net
  result (#22, #23).
- "Open <strategy>" lands on its row on the Desk (#8); a backtest row says what it was
  tested on (#3); choosing the shipped rules is still a choice (#5).

### Fixed
- Fortell and Phoenix respect rate limits so the dashboard cannot exhaust an API key or the
  public API (#26, #32).
- Fortell free margin is read as the cash, not the evaluation's margin limit (#24).
- Fortell candles: a short page no longer ends the history silently (#16).
- Fortell never asks for more than 300 bps slippage, so a close is no longer refused and
  left open (#46).
- Connections: a connected venue fills its own catalogue row (#30).
- Library: broken S3 images, with image keys URL-encoded and the cache written atomically
  (#39).
- The zero-dependency YAML reader reads `{}` and `[]` (#7).

### Security
- Phoenix: every instruction's accounts and arguments are checked before signing (#19).
- Jupiter Perps: the read-only account check also refuses a writable account (#45).

[Unreleased]: https://github.com/FortellFi/opentradingagents/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/FortellFi/opentradingagents/releases/tag/v0.2.0
