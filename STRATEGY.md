# Strategy evidence (local replay, kit dev window)

Method: the kit's frozen dev dataset (136 hourly bars, 7 symbols; every
symbol finished down, -2.9% to -14.7%). Fills simulated per the SDK
contract: decision on bar k, fill at bar k+1 open with 5 bps slippage,
10 bps fee, constant-product impact from pool depth, 25% max weight,
flatten at the end. Buy-and-hold baseline simulated the same way.
Rolling 72h windows (65 starts inside the dev window) approximate the
final window's length; they overlap and share one bear/chop regime, so
treat them as a sanity check, not a forecast.

## What the dev data said

- Trailing-vs-forward return correlation is strongly negative at every
  lookback (12h→24h: -0.39; 24h→24h: -0.50). Hourly bars mean-revert.
- Momentum rotation (top-4 by 12h return, rebalanced 6h) lost heavily
  after costs: rolling-72h mean about -$299 to -$492 depending on
  variant, vs buy-and-hold -$257. Churn at ~25 bps one-way is fatal.
- Dip-buying (buy symbols down >=3.5% over 12h, +4%/-6%/36h exits)
  was the only family with positive rolling mean, and its parameter
  neighbourhood is a plateau, not a spike (entry -3% to -5%, lookback
  12-24h, take-profit 3-5% all similar).
- A small equal-weight core (15%) costs a little in a falling window
  but keeps upside participation: pure dip/cash cannot beat
  buy-and-hold if the final window rips, and beating it is the prize
  gate. The trend sleeve (median 24h return > +6%) is the same
  insurance for a strong-trend regime; at a +4% threshold it fired on
  a dev-window bounce and hurt, so the threshold sits at +6%.

## Shipped bot, protocol-level replay (main.py as-is)

- Dev 136h: net PnL +$37.71 on $10,000, 32 trades, max drawdown
  6.42%. Buy-and-hold same window: about -$869.
- Rolling 72h (65 windows): mean +$14.11, median +$27.93,
  min -$270.97, max +$380.56, trades >= 14 in every window
  (guardrail is >= 8), max drawdown 6.42% (guardrail <= 25%).
  Buy-and-hold rolling 72h: mean -$256.9, median -$360.7.
- Two identical runs produce byte-identical replies (deterministic).

Honest caveats: one dev regime, overlapping windows, fill model is an
approximation of the house harness. The final window is 72 forward
hours that do not exist yet; in a strong sustained uptrend this book
will likely trail buy-and-hold despite the core/trend insurance, and
in a crash the dip sleeve can catch falling knives up to its -6%
stops. Position sizing (max 25% per symbol, max 4 dip sleeves) bounds
that damage.
