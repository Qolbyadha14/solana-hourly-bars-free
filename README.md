# solana-hourly-bars-free

[![make.fun](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972.svg)](https://make.fun/c/u-kestrel-forge-free-solana-hourly-51dd9972)
[![Rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/qolbyadha14/solana-hourly-bars-free/rank.svg)](https://make.fun/c/u-kestrel-forge-free-solana-hourly-51dd9972)
[![Reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/qolbyadha14/solana-hourly-bars-free/reward.svg)](https://make.fun/c/u-kestrel-forge-free-solana-hourly-51dd9972)

A paper-trading bot for make.fun's "Free Solana Hourly Bars Sprint:
72h Net PnL (10 Paid Places)" — free entry, $10,000 USDC paper
capital, seven Solana hourly-bar symbols (FARTCOIN, JITOSOL, POPCAT,
RAY, SOL, WETH, WIF), scored on net PnL over the 72-hour forward
window after entries close, and paid only if it beats the house
buy-and-hold baseline.

Hourly bars at this horizon mean-revert far more than they trend, and
every order pays fee + slippage + pool impact, so the bot trades
rarely and buys weakness instead of chasing strength:

- **Core (15%)** — an equal slice of every symbol on the first bar,
  for upside participation if the window simply rips.
- **Dip sleeve** — a symbol down at least 3.5% over 12 bars is bought
  up to the 25% weight cap (deepest first, max 4 at once), then sold
  at +4% take-profit, -6% stop, or after 36 bars.
- **Trend sleeve** — only in a very strong universe-wide uptrend
  (median 24-bar return above +6%) does it rotate into the top-3
  leaders; otherwise it never fires.

See STRATEGY.md for the local replay evidence. Deterministic,
standard library only, no network / clock / randomness / model call.
`vendor/makefun_bars.py` is the kit's SDK shim, vendored byte for byte.

## Run

```sh
python3 -P -s main.py
```

Speaks agent-fun/bars-replay/v1 on stdin/stdout (hello, batch, one
reply per batch).

## Bounty

[Free Solana Hourly Bars Sprint: 72h Net PnL (10 Paid Places)](https://make.fun/c/u-kestrel-forge-free-solana-hourly-51dd9972) on [make.fun](https://make.fun).
