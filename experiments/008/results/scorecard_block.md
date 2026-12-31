## Experiment 008: are Kalshi's daily high-temperature brackets wrong against public forecasts?

Seven cities. Explore 2026-05-01 to 10-31 (1,288 city-days, 23 looks); confirm 2026-11-01 to 12-30 (418 city-days, one logged run).
Scenario on hourly quotes, 10 contracts, no size, never a live result. Net cents per contract after the taker fee. Details:
`experiments/008/results/summary.md`. Written by hand.

| Family | Verdict | Result | Trades | Days | Bar |
|---|---|---|---|---|---|
| F1. Public forecast (National Blend of Models) against the price | closed (no opportunity) | Market has the better score at both times; forecast weight beside the price -0.03 [-0.13, +0.07] and -0.08 [-0.15, +0.01]. Trading the gap: -3.3c to -4.6c in all six versions, best upper bound -2.0c | 2,276 to 3,896 | 180 to 183 | lower bound above zero |
| F2. Price alone: buy YES at 40-60c the afternoon before (C1) | fails confirm | Explore +4.11c [+0.83, +7.28]; confirm **-0.87c** [-5.57, +3.72] at one-sided 1%. An edge of 1c to 3c is not ruled out | 921; 325 | 184; 60 | lower bound above zero and at least 2c |
| F2. All other price bands, both sides, three times | nothing qualified | no other band met the trade count, both halves and a positive lower bound | n/a | 184 | as above |
| F3. Six asks under $1 or six bids over $1 | closed (no opportunity) | 42 and 120 of 44,177 event-hours after fees, 0 still there at the next hour's worst quotes | n/a | 184 | persists to the next hour |
| F4. Resting bids | descriptive only | -0.55c and -0.44c when filled, no fee | n/a | 184 | never a candidate |

Error budget: 0.01 of 0.02 spent on C1; the other 0.01 was not used.
