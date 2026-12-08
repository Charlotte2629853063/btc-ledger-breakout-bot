# Strategy

The score is final BTC times (1 - worst drawdown), so this bot optimizes
for capital preservation first and trend capture second.

- **Stay in BTC by default.** Holding BTC scores exactly 1.0 with no
  drawdown; every trade must earn its 0.6% round-trip fee plus the
  drawdown risk it adds.
- **Enter only on confirmed strength.** An asset must close above its
  prior 18 closes (a breakout) while all three assets show positive
  24-step momentum against BTC (market-wide alt strength, not one
  asset's noise), with at least +0.4% momentum on the traded asset.
- **Concentrate, then cut fast.** The position is 80% of holdings in the
  single strongest asset. Exits: breakout failure (close back under the
  breakout level by 0.8%), a -3% hard stop, or a 4% trailing stop from
  the holding peak. Winners run; losers leave in a few steps.
- **Drawdown breaker.** Once equity falls 5% from its peak, no new
  entries ever: the (1 - D) multiplier is protected instead of chasing
  recovery.
- **Prize eligibility.** If nothing has traded by step 210, one
  minimum-size (20%) probe on the strongest-momentum asset guarantees a
  filled trade, exited within a few steps under the same rules.

Parameters were chosen on the practice window plus robustness variants
(block reshuffles, reversed and sign-flipped returns, synthetic paths),
favoring tail capture in trending windows while capping losses in
adverse ones. Practice-window result: score 1.0200, final BTC 1.0403,
worst drawdown 1.95%, 3 trades. The final window's market decides the
placing; this strategy does not bet on a direction it cannot see.
