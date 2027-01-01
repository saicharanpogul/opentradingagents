# This fork

- `main` mirrors FortellFi/opentradingagents `main`. Nothing of ours is committed to it.
- `desk` is what we run: upstream `main` + every PR branch + fork-only changes.
- PR branches start from `upstream/main`, never from `desk`.

## Update from upstream (rebase)

```
git fetch upstream
git push origin upstream/main:main                   # keep the mirror in step
git checkout desk && git rebase --rebase-merges upstream/main
.venv/bin/pytest -q
git push --force-with-lease origin desk
```

Open PR branches get the same treatment (`git rebase upstream/main`, then
`git push --force-with-lease`), which also keeps them mergeable upstream. A PR the
maintainers merged drops out of `desk` during the rebase because its commits are already in
upstream. A rejected one stays on `desk`.

Nothing is merged into `desk` -- or upstream -- unless the owner says so for that change.

`desk` follows upstream `main` automatically: when the maintainer pushes, `desk` is rebuilt as the new upstream `main` plus the open PR branches listed below, tested, and the dashboard restarted on it.

## Status of our changes

| Change | Upstream | Where it lives |
|---|---|---|
| #2–#9: imports, backtest rows, sidebar, chosen flag, zsh, miniyaml, Open link, paper warm-up | merged | upstream |
| A paper row shows what the strategy is doing now | #10 closed: upstream built its own | — |
| Phoenix, Hyperliquid and trade.xyz as candle sources | #11 merged | upstream |
| Trading on trade.xyz and Hyperliquid | #12 merged | upstream |
| Trading on Phoenix | #13 merged (while draft: argument checks still to do) | upstream |
| Fortell sizing: use its exact margin rule, not a 5% reserve | #14 merged upstream | upstream |
| Finish setup after connecting: account-aware limits, what to trade, ask or auto | #15 merged upstream | upstream |
| Fortell candles: a short page no longer ends the history silently | #16 merged upstream | upstream |
| Live toggle asks "Trade it anyway?" instead of dead-ending on a CLI flag | #17 merged upstream | upstream |
| Limits set while the dashboard runs are enforced on the next order | #18 merged upstream | upstream |
| Phoenix: check every instruction's accounts and arguments before signing (security follow-up to #13) | #19 merged upstream | upstream |
| Approved entries re-price at the current price instead of being dropped as stale; retry a missed fill | #21 merged upstream | upstream |
| Fortell: every order names its ledger (orders were refused with ledger_required) | #22 merged upstream | upstream |
| Fortell: free margin is the cash, not the evaluation's margin limit (entries were refused with margin_short) | #24 merged upstream | upstream |
| Paper tracks read the prices of the venue the strategy trades on (stocks showed HTTP 400) | #25 merged upstream | upstream |
| Fortell: respect rate limits (shared back-off, one markets read for live prices, cached history) | #26 merged upstream | upstream |
| Fortell: record Fortell's own net result when a stop or target closes a trade | #23 merged upstream | upstream |
| Reconcile at the venue's pace: Fortell positions checked every 60 s, one shared positions read (a 15 s check spent ~5,800 of Fortell's 6,000 calls/day) | #28 merged upstream | upstream |
| Paper readiness also requires the track not to have lost money after costs (a losing strategy showed "Ready for real money") | #29 merged upstream | upstream |
| Connections: a connected Fortell/Phoenix account fills its own catalogue row (Fortell showed Connect and Connected at once) | #30 merged upstream | upstream |
| Paper tracks charge the venue's typical fee and slippage by default (they charged nothing: +14.9% costless vs -66.6% with costs) | #31 merged upstream | upstream |
| Phoenix: honour 429/Retry-After, cache candles on disk, back off failing pairs, stagger restarts (5,669 429s and no signals for 9 h) | #32 merged upstream | upstream |
| One strategy on several exchanges (+ orphaned-position fix) | #37 merged upstream | upstream |
| Activity log records who changed kill switch / limits | #38 merged upstream | upstream |
| Library detail API + broken S3 image fix | #39 merged upstream | upstream |
| Venues: Pacifica #33, Imperial #34, Bullet #35, Jupiter Perps #36 (experimental) | merged upstream | upstream |
| Dashboard redesign (incl. strategy page, Experimental venue tags) | #40 merged upstream | upstream |
| Contribution flow (CONTRIBUTING, community/, checks, Library Source filter) | #44 merged upstream (via #63) | upstream |
| Jupiter Perps: read-only check refuses writable accounts (security review) | #45 merged upstream | upstream |
| Fortell: cap slippage at 300 bps (every close, incl. kill switch, was refused) | #46 merged upstream | upstream |
| README dashboard screenshots + versioning 0.2.0 + CHANGELOG + `--version` | #47 merged upstream (via #63) | upstream |
| INSTALL.md: install guide per device and agent (closes #20) | #48 merged upstream | upstream |
| `share` command: share strategy results incl. failures (closes #41) | #49 merged upstream (via #63) | upstream |
| Trader: close each position once; reconcile never drops one | #51 merged upstream (via #63) | upstream |
| Retry a refused close; never cancel a stop before flat | #52 open | maintainer reviews |
| Exits: time limit (backtest, paper, live) | #53 merged upstream (via #63) | upstream |
| Exits: trailing stop moved at the venue (rebased on main 2026-12-17) | #54 open | maintainer reviews |
| IDEA: optional Hummingbot API adapter | issue #50 | discussion |
| Paper step: HOLDING stat overlap (fixes #56) | #57 merged upstream (via #63) | upstream |
| #55 A: Fortell counts only this app's positions | #58 merged upstream (via #63) | upstream |
| #55 B: close reason from the venue | #59 open | maintainer reviews |
| #55 C: check every connection at start | #60 open | maintainer reviews |
| #55 D: paper vs live apart on the card | #61 merged upstream (via #63) | upstream |
| Phoenix: about 70% fewer live poll requests (shared marks, local forming, request budget) | #64 open | maintainer reviews |
| `yahoo` source: years of daily history for stocks/ETFs/commodities/FX, cached locally | #65 open | maintainer reviews |
| Phoenix: drop the flat zero-volume placeholder candles from before a market listed | #73 open | maintainer reviews |
| Community: Fortell evaluation pipeline + two strategies (draft, by fortell-current) | #74 draft | maintainer reviews |
| tests: community structural check accepts real submissions (unblocks #74) | #75 open | maintainer reviews |
| adapters: client order IDs, look up a lost order reply before deciding | #76 open | maintainer reviews |
| risk: optional max open risk and max positions on one side | #77 open | maintainer reviews |
| per-strategy switch-off rule the user decides in advance | #78 open | maintainer reviews |
| dashboard: live account balance and venue loss room | #79 open | maintainer reviews |
| backtest: break-even win rate, buy-and-hold baseline, bad-luck range | #80 open | maintainer reviews |
| backtest: random-entry baseline for the entry signal | #82 open | maintainer reviews |
| count variants tried, warn when a pass was the best of many | #83 open | maintainer reviews |
| effective number of independent bets for open positions | #84 open | maintainer reviews |
| honest uncertainty for win rate and average P&L per trade | #85 open | maintainer reviews |
| backtest: walk-forward report with embargo gaps | #86 open | maintainer reviews |
| floor-hit odds: chance of reaching the loss floor | #87 open | maintainer reviews |
| reconcile: confirm a position is gone before booking it closed | #88 open | maintainer reviews |
