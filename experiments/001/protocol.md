# Experiment 001 protocol (frozen 2026-12-19)

Frozen before any model was fitted and before any forecast or price result was looked at. The versioned numbers are in `config.yaml`; the hash of that file is written into every result. A second evaluation of the sealed period needs a new experiment id (`runmon.eval.guards.ExperimentAccessLog` enforces this).

What had been seen before freezing: raw data shapes, the possession reduction reconciling against final scores, and one descriptive lead-lag table from 40 October games in `docs/DATA_AUDIT.md` section 7. No forecast, value model or profit figure existed.

## Question

Can a read of how the teams are playing forecast the next eight possessions better than ordinary game context, and is enough of the price move left to make a 120-second round trip pay after costs and delays? Profit is a hypothesis. "No" is an acceptable result.

## Three parts

| Part | Data | What it can conclude |
| --- | --- | --- |
| 001a basketball forecast | Kalshi play-by-play, 2026-10-20 to 2026-12-18 | Forecast quality on a sealed period. Verdict allowed |
| 001s price scenario | Same games plus historical trade prints with taker side | Conditional scenarios with stated fill and timing assumptions. It can say "unsupported" or "inconclusive". It can never say "supported" |
| 001b forward paper trial | Books and play-by-play recorded by `runmon.recorder` from 2026-12-19 on | Prospective paper evidence. Declared here, not yet evaluated |

No dollar figure is reported from candles alone. Synthetic and fixture records never enter any of these.

## Universe and exclusions

Every NBA regular-season game Kalshi listed with a start between 2026-10-20 and 2026-12-18. `python -m runmon.backfill schedule` writes one row per scheduled game with its mapping result, data gaps and exclusion reasons. Eligibility uses data availability only, never the result or volume. The rules are in `config.yaml`.

## Decision times

Once per newly confirmed possession end, at the local receipt time of the record that confirmed it, the same instants for every automatic model. A made basket is provisional until a later play proves the change of control. Historical play-by-play has only the final version of each play and its provider timestamp, so historical receipt time is `wall_clock + pbp_extra_delay`. The base case is zero extra delay, which favours us, and the stress grid adds 1, 3, 5, 10 and 20 seconds. The forward recorder measures the real lag.

## Basketball target (001a)

Home points minus away points over the next eight completed possessions, both teams together, from the adjudicated feed. Windows cross period breaks. A window cut short by the end of the game is incomplete and is excluded from forecast metrics only. Reported: mean, 80% interval, probability each team wins the window by six or more. Recorded separately: whether a side first reached a six-point swing inside the window and gave it back.

Models F0, FA, FC, FD and FG are defined in `config.yaml`. The primary challenger is FD. The strongest benchmark is whichever of F0, FA, FC has the best primary metric on development out-of-fold forecasts. Training is expanding by date; preprocessing, shot values and calibration are fitted on earlier dates only; team strength priors use earlier dates only; the pre-game price is read at least ten minutes before the scheduled start.

Verdict rule: paired game-day block bootstrap on the sealed period of benchmark loss minus challenger loss (primary metric). Supported if the one-sided 97.5% lower bound is above zero. Unsupported if the upper bound is below zero, or the point estimate is not positive. Otherwise inconclusive. An improvement below 0.2% of the benchmark's Brier score is reported as too small to matter even if it clears zero.

## Market target (001s and 001b)

Expected net cash from trying to buy ten contracts of one side, then starting a sale 120 seconds of wall time after the entry fill, with delay on both legs, Kalshi taker fees and rounding on both legs. One outstanding attempt or position per game. No averaging down, no stacking, no reversing before flat. Exposure to Home is YES on the home market; exposure to Away is NO on the same market. Passing is zero. One contract is reported as a sensitivity and never scaled.

Historical liquidity evidence (001s): a simulated order arriving at time t is matched to the first print of the needed taker side within three seconds, limited to that print's size, at that print's price. Buy only at or below the cap. No print in the window is "unknown", not a fill and not a known miss. This uses no order book depth, because none exists historically.

Value models VB, VC, VD (direct regressions on the net cash of a forced attempt at every decision, known no-fills counted as zero, unknowns excluded) and VP (basketball path model). Direct models are fitted on games up to 2026-11-22. The entry buffer is chosen from the frozen grid on the validation block 2026-11-23 to 2026-11-30 by mean net dollars per eligible game, ties to the larger buffer. The strongest benchmark is the best of never-trade, VB and VC on the same block. Then models are refitted on everything before 2026-12-01 with the family, features and buffer unchanged, and the sealed period is run once.

Main metric: mean net simulated dollars per eligible game, games with no entries included. Two primary claims, each needing a one-sided 97.5% lower bound above zero from paired game-day blocks: mean net above zero, and mean net above the strongest benchmark. Hurdles: +$0.50 per eligible game and +$0.20 over the benchmark at ten contracts.

## What each tier may say about profit

| Evidence | Best verdict available |
| --- | --- |
| 001s, historical prints | unsupported or inconclusive |
| 001b forward, below 60 game days, 300 eligible games or 200 fills | inconclusive |
| 001b forward, frozen policy, minimum sample met, both bounds above zero, hurdles met, robust to delay and cost stress | supported, as paper evidence only |

Live profitability is never claimed from simulation.

## Robustness that is always reported

Feed delays of 1, 3, 5, 10 and 20 seconds; non-direct fee rounding; one-contract lot; results without the best day and without the five best games; three-day blocks; shuffled-label and future-canary leakage checks; fill rate, unknown entries, delayed and forced exits, drawdown and worst day.

## Viewer (E) and video (F)

The tap tool records sessions, spontaneous calls, random prompts, skips and tags from the first watched game. There are no calls yet, so every viewer verdict is "inconclusive, 0 calls". Video detection and the second blinded viewer are deferred: no authorized video and no second observer.

## Stopping rule for 001b

Development window: forward-recorded games until the direct model can be refitted on at least 100 recorded games. Confirmation window: the following games until 60 game days, 300 eligible games and 200 fills are reached. The policy, features, thresholds and evaluation date are locked before the confirmation window opens. No early stop after a winning streak.
