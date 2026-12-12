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
| Paper tracks read the prices of the venue the strategy trades on (stocks showed HTTP 400) | #25 open | desk |
| Fortell: respect rate limits (shared back-off, one markets read for live prices, cached history) | #26 open | desk |
| Fortell: record Fortell's own net result when a stop or target closes a trade | #23 merged upstream | upstream |
