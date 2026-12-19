# Experiment 005 market confirmation protocol (written, NOT run, NOT registered)

A frozen forward test of whether the Kalshi game price already carries the "stars off" state (S: neither of a
team's top two by minutes per game, from its earlier games, on the floor). Written 2026-12-19 from experiment 005's
Part 2 exploration (games 2026-10-20 to 2026-11-30).

## Registration condition, and why it is not met

The brief: register this as a new experiment only if Part 1 is **supported** and Part 2 leaves "unpriced" possible.
Part 2 does leave "unpriced" possible (it cannot tell priced from unpriced). **Part 1 is "inconclusive"** (+0.071
points per eight possessions, bounds [+0.023, +0.115] at 0.005, below the 0.10 hurdle). The condition is not met, so
this protocol is not registered. It is kept so that a later decision does not start from scratch, and because the
sample arithmetic below is itself a finding: even a supported Part 1 could not be priced-tested in one season.

## Design (frozen if ever registered under a new id)

- Games: regular-season games dated 2026-12-19 or later with a Kalshi home market on disk (recorder or backfill),
  ESPN line-ups from the same sportsdataverse release (or the recorder's own feed if it carries substitutions).
- Line-ups, rankings, flag S, stint definition, eligibility (periods 1-4, margin within 20 at onset, home mid 10-90
  cents at onset+5 s, every ranked star plays in the game) and the wall-time mapping: exactly as experiment 005
  Part 2 (`runmon/exp005.py market_rows`, `runmon/lineups/market.py`).
- Price: recorded order books where available (seconds resolution, `runmon.recorder`), else one-minute candle mids.
- **Primary statistic**: score-adjusted drift R = (mid at stint end - mid at onset+5 s), signed to the stint team, in
  cents, minus cents-per-point x the stint team's points minus the opponent's during the stint, where cents per
  point is the frozen 003 hurdle cell (`experiments/003/hurdles.json`, quarter x price band at onset). Reasoning: the
  price moves by about cents-per-point x (points scored - points the market expected). If the market prices S, it
  expected the stint team to lose L points and E[R] = +cents-per-point x L; if it does not, E[R] = 0.
- Expected value under "priced": +D with D = 0.071 x (stint possessions / 8) x cents per point, using the CONFIRM
  slope of experiment 005 (about +0.15 cents per stint at the explore block's median of 8 possessions and 2.16 cents
  per point). Under "unpriced": 0.
- Test: one-sided, mean R with whole game days resampled 10,000 times. "Priced" if the lower bound at 0.025 is above
  0 and the interval contains D; "unpriced" if the upper bound is below D/2; otherwise "cannot tell". Alpha: this
  project's budget is spent (see experiment 005's protocol): a new allotment must be decided by the owner before
  registration.

## Minimum sample, stated now

Part 2 exploration: the day-clustered standard deviation of R per stint is about 3.9 cents (0.20 cents for the mean
of 371 stints). To separate 0 from D = 0.15 cents with one-sided 0.025 and 80% power needs
n = ((1.96 + 0.84) x 3.9 / 0.15)^2, about **5,300 eligible stints**; with D = 0.23 (the explore slope) about 2,250.
The explore block yielded about 12 eligible stints per game day. The rest of the 2026-27 regular season (to mid
April) has roughly 110 game days, so about 1,300 stints: **one season is not enough**; two to four seasons would be.
Minimum before any reading: 5,300 eligible stints on at least 300 game days. Recorded books would shrink the noise
from the one-minute candle resolution but not the noise from what happens on the floor, which dominates.

## What would change the plan

- A supported Part 1 on a stronger flag (the confirm block points at "Both": stars and creators off together,
  +0.09 to +0.10, which is a bench-unit state rather than a creator read) would need its own registration.
- Cost check, regardless of the outcome: the whole effect is about 0.15 to 0.23 cents per stint against a taker round
  trip of about 4.4 cents and a hold-to-settlement break-even of about 2.75 cents at 35-65c. Even fully unpriced, it
  cannot pay a taker; this test is an information question, not a trading design.
