# Experiment 001r protocol (frozen 2026-12-19)

001r is a corrected re-run of experiment 001. It was written and committed, with its `config.yaml` and code, before
any 001r model was fitted, before any 001r development result was looked at and before any 001r sealed run.
Experiment 001 (`experiments/001/`) stays untouched as the historical record.

## Why this exists

Three independent reviews of experiment 001, after 001a had been run once on the sealed period (verdict
"unsupported"), found:

1. **The label saw part of its own answer.** A made basket is only confirmed by the next play. When that play is the
   opponent's basket, its points were already on the scoreboard at the decision and also inside the
   eight-possession window. That happened in about 17% of decision rows. In about 21% more, the first window
   possession was already under way at the decision (a defensive rebound or the opponent's shot had been received).
2. **The stored dataset no longer matched the code.** Possession fixes (rebound overturns, offensive fouls without a
   turnover event, offsetting technicals) and a bonus-flag fix (offensive fouls are not team fouls) changed features
   after `dataset_001.parquet` was built.
3. **The print scenario was optimistic.** Play timestamps are whole seconds, so zero extra receipt delay favours us; the
   print-matching rule credits a price that may only have appeared after our order arrived; tiny partial ("dust")
   fills counted as full fills toward the sample minimum; and attempts whose exit could not be resolved counted as $0
   in the main metric without showing what they could have been.

## Honest status of the sealed period

The sealed period 2026-12-01 to 2026-12-18 was already evaluated once, in 001a, with the flawed label. 001r-a is a
corrected re-run on the same days, not a pristine out-of-sample test. The sealed period has only 16 game-day blocks,
fewer than the 20 the verdict rule needs to trust a bootstrap lower bound, so 001r-a cannot say "supported": the best
possible verdict is "inconclusive". The 001s price scenario was never run on the sealed period, so 001r-s is its first
sealed run.

## What is the same as 001

Universe and eligibility rules, date splits (train from 2026-10-20, development folds from 2026-11-09, 11-16, 11-23,
value models fitted to 2026-11-22, validation 2026-11-23 to 11-30, sealed 2026-12-01 to 12-18), decision instants,
models F0, FA, FC, FD, FG and VB, VC, VD, VP with the same fixed hyperparameters, the primary metric (mean of the two
six-point-run Brier scores), 10-contract lot with 1 contract as sensitivity, 120-second hold, fees, policy filters,
buffer grid, hurdles, paired game-day block bootstrap (10,000 draws, seed 20261219) and the 20-block rule.

Feature sets are identical to 001. `a_pending_margin` (points of possessions not yet confirmed, visible information)
is computed but deliberately not added to any model, so the change between 001 and 001r is the label and the data,
nothing else. `a_next_off_home` stays in the shared context set used by FA, FC and FD alike; it is the team that has or
will next have the ball, visible at the decision, and because all three models carry it, it cannot give FD an
advantage over the benchmark.

## What changed

| Item | 001 | 001r |
| --- | --- | --- |
| 001r-a target | next 8 possessions after the confirmed one | **label C**: next 8 possessions starting at the first possession not yet begun at the decision (no play of it received). A possession already under way is skipped. No point visible at the decision can be in the window (`tests/test_label_c.py`) |
| Dataset | `dataset_001.parquet`, older code | `data/derived/dataset_001r.parquet`, rebuilt with current code, feature version f2, after the trade download finished |
| Play receipt delay, base | +0 s | **+1 s** (timestamps are whole seconds). +0 s is reported as a stress next to 3, 5, 10 and 20 s |
| Print match | first print after arrival | same base rule; the **two-sided** stress (a print before arrival is also required, worse price, smaller size) is reported next to every headline number |
| Fills toward the minimum | count of attempts with any fill | **full-lot equivalents** (filled quantity / lot); raw count also reported |
| Unresolved attempts | $0 in main metric | still $0 in the main metric (known outcomes), but **worst-case and best-case totals** are always reported and bootstrapped, with unknown rates |
| Scenario verdict | two-bound rule, capped | **"unsupported" only if the best-case one-sided 97.5% upper bound of mean net per eligible game is below the +$0.50 hurdle**; otherwise "inconclusive". Never "supported" |

## Parts and verdicts

- **001r-a, basketball forecast.** Benchmark = best of F0, FA, FC on development out-of-fold forecasts; challenger FD.
  Paired game-day bootstrap of benchmark loss minus FD loss on the sealed period. Supported needs a positive lower
  bound from at least 20 day blocks (impossible here); unsupported if the upper bound is below zero or the point
  estimate is not positive with at least 100 games; otherwise inconclusive.
- **001r-s, price scenario on historical prints.** Value models fitted to 2026-11-22; buffer per family and the
  benchmark (never-trade, VB, VC) chosen on 2026-11-23..11-30 by mean net per eligible game; then refitted on
  everything before 2026-12-01 and run once on the sealed period. Main metric: mean net $ per eligible game from known
  outcomes, games without entries included. Always reported with it: worst and best case, two-sided print-match
  stress, delay stresses, non-direct fee rounding, one-contract lot, unknown rates, raw and lot-equivalent fills.
  Incremental price prediction (does VD beat VB at forecasting the 120-second mid change) is reported at print
  resolution, capped at inconclusive.
- **Viewer.** No taps exist: inconclusive, 0 taps.
- No live profitability is ever claimed. Synthetic or fixture data never enter results.

## Order of work

1. Commit this protocol, `config.yaml` and the code. 2. Build the dataset. 3. `python -m runmon.exp001 --exp
experiments/001r dev-a`, commit the selection. 4. `sealed-a` once (the access log refuses a second run), commit.
5. `dev-s` on the protocol dates, commit the frozen selection. 6. `sealed-s` once, commit.
If a sealed run crashes midway because of a code bug, it is not quietly re-run: the incident is recorded below, the
bug is fixed, and the re-run says so in its result.

## Incidents

None. Both sealed runs (001r-a, 001r-s) ran once, without a crash.

## Clarification added after the sealed runs

The table above says label C starts at the first possession of which "no play" had been received. The code frozen
with this protocol (`runmon/outcomes.py` `begun_after` / `basketball_outcome_fresh`, `tests/test_label_c.py`, commit
148ceb5) is more precise, and it is what ran: a possession has begun once one of its shots, free throws, turnovers
or points has been received. A defensive rebound or a turnover only hands the ball over; the next possession has not
begun at that decision and stays first in the window. This is the reviewers' variant C (window moved by one
possession in about 40% of rows: 17% with visible points plus 22% with an action under way). No code or setting
changed; only this wording is added.
