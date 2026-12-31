# Experiment 006 protocol: is a near-certain winner still for sale below its true value?

Paper research on historical trade prints. No orders, no key, no live-profit claim. Results are print scenarios.
New program with its own error budget (familywise 0.05): 0.02 for one primary candidate, 0.01 for one secondary
candidate, 0.02 reserved for other experiments.

Kalshi prices stop at 99c. A taker pays 0.07 x P x (1-P) per contract: 0.07c at 99c, 0.20c at 97c. So a team that is
truly 99.8% to win and still sells at 99c is worth about 0.73c per contract after the fee. The question is whether
such contracts still trade, how many, and whether the rare loss (about 99c each) eats the gain.

This file is written in stages, each committed before the next begins.

## Stage 1 (committed before the fit, and before any Kalshi price is read)

**Data.** ESPN play-by-play and box scores, seasons 2010 to 2026 (end year), sportsdataverse-data GitHub releases
(same source, adapter and caveats as `experiments/005/protocol.md`; the owner has an open item on ESPN's terms).
Regular season only (`season_type` 2). A game is used when the points rebuilt from the plays equal both box finals.

**Blocks.** Fit 2015 to 2024. Holdout 2025 and 2026, read once for the calibration check. 2010 to 2014 are used only
for the era table and the Bill James history.

**State.** After every play: seconds remaining (regulation remaining in periods 1 to 4, period remaining in overtime),
signed score margin, team with the ball. Ball rule, the same function for ESPN and Kalshi plays: a made shot, made free
throw, turnover or offensive foul gives it to the other team; a rebound or a miss to that team; a defensive foul
to the fouled team; unknown at the start of a period.

**Strength.** Season-to-date margin per game from strictly earlier dates, shrunk toward a fraction of last season's
margin, plus a home edge. The shrinkage and home edge are chosen on 2015 to 2024 only.

**Model.** At a ladder of times remaining, a logistic regression without intercept, symmetric in home and away, on
margin, margin x |margin| (tail shape), ball and strength, each knot fitted on states near that time;
coefficients interpolated between knots, made monotone in the lead. Written to `model.json` and hashed.

**Calibration check (holdout, once).** The leader's predicted probability in bands 90-95, 95-97, 97-98.5, 98.5-99.5
and 99.5+, observed minus predicted, 95% intervals from resampling whole games. A band passes when observed is within
0.5c of predicted. The interval says whether the sample could have seen a 0.5c error.

**Bill James rule.** Subtract 3 from the lead, add half a point if the leader has the ball (subtract half if the
other team has it), square it (0 if negative); if that exceeds the seconds left the lead is "safe". Reported:
how often a team whose lead was once called safe lost, and when it first fires.

**Lock table.** For a time s in the fourth quarter or overtime, d*(s) is the smallest lead such that, among fit games
whose leader led by at least d at s + 60 seconds remaining, and also at every larger d, the one-sided 95%
Clopper-Pearson upper bound on "the leader lost" is at most 0.2% (tables at 0.5% and 1% likewise). The 60 seconds
are a staleness margin: the live feed's slowest plays arrive 30 seconds or more late. Buckets of 30 seconds,
rounded to the harder side, forced to be non-decreasing in s. Each game counts once per time. Overtime uses the same
table on overtime seconds. Because "at least d" mixes in larger, safer leads, the table is also replayed as a
rule (first play at which the lead reaches d*(s)) on fit and holdout games, and the replayed loss rate with its
bound is reported beside the table. Loss bounds used for stress are the larger of the table level and the replayed
holdout-plus-fit bound.

**Era drift.** The rule's replayed loss rate and the rate of comebacks from 10+, 15+ and 20+ by season.

## Stage 2 plan (Kalshi EXPLORE, games dated 2026-10-20 to 2026-12-18)

Every look goes in `exploration_log.md` (at most 30). No file of a game dated 2026-12-19 or later is opened before
the freeze commit. Those dates were already searched in experiments 001 to 005 for other questions, so EXPLORE is not
pristine. Some confirm games may also fall in experiment 002's confirmation set; 002 has its own budget.

- **Encompassing test**: at each minute close, outcome on logit(Kalshi mid) and logit(model), whole-day bootstrap.
  If the model coefficient's interval includes 0 and the coefficient is below 0.25, the market subsumes the model.
- **LOCK**: trigger when the feed has shown lead >= d*(s) for 20 seconds (every play in between must satisfy it). From
  trigger + 5 s to the market close, take the prints where a taker bought the leader. Conservative fill 10% of that
  volume capped at 200 contracts; optimistic 100% capped at 200. Hold to settlement. Fees on both rounding grids.
- **GAP**: the first minute close at which model - ask - fee >= theta (1.0, 1.5, 2.0c) in a region (Q4 with ask
  90-98.5c; Q3 with ask 90-98.5c; first half with a lead of 15+). Last play at least 20 s old. 25 contracts at the
  worse of that minute's closing ask and the next minute's highest ask. Hold to settlement.
- **Passive** (descriptive): a resting bid at 99c or 98c on the locked leader; filled only by volume printed
  strictly through the level.
- **Freeze rule**: at most two candidates; each needs a positive conservative net per game with a lower bound above 0
  on explore, at least 25 game days, and for GAP a positive model coefficient. Otherwise "no candidate; branch
  closed", and LOCK is still described on confirm.

## Stage 3 plan (CONFIRM, games dated 2026-12-19 or later on disk and closed)

One logged run. "Holds on unseen data (print scenario)" needs: conservative mean net of at least +$0.25 per eligible
game at 200 contracts (LOCK) or +$0.10 at 25 contracts (GAP); lower bound above 0 at the candidate's alpha; stressed
mean above 0; at least 8 game days and 40 games. "Fails" when the upper bound is below the hurdle or the mean is at or
below zero with the sample met. Otherwise "inconclusive, keep accruing", with the accrual needed. Never "profitable".

## Stage 1 results (ESPN only; no Kalshi price had been read)

19,122 of 20,316 games used (points reconcile; the 2016 and 2013 files miss plays and lose the most games). One data
fix after the first fit: ESPN files All-Star games under the regular season, so teams with fewer than 20 games in a
season are dropped (9 games; one was a "comeback" from an All-Star target-score finish). Fit and holdout check were
rerun once for that reason; the first holdout table is kept in `results/calibration_holdout_first.json`. Nothing else
was changed. Files: `model.json`, `lock_table.json`, `results/fit_manifest.json` (hashes).

| Holdout band | States | Games | Games the leader lost | Predicted | Observed | Difference (95% interval) | Within 0.5c |
|---|---|---|---|---|---|---|---|
| 90-95 | 24,044 | 2,327 | 205 | 92.58% | 93.82% | +1.24c [-0.02, +2.34] | no |
| 95-97 | 11,555 | 2,108 | 83 | 96.05% | 96.40% | +0.35c [-0.89, +1.38] | yes |
| 97-98.5 | 11,414 | 1,993 | 42 | 97.80% | 98.26% | +0.45c [-0.42, +1.18] | yes |
| 98.5-99.5 | 13,067 | 2,050 | 25 | 99.05% | 98.91% | -0.14c [-0.91, +0.40] | yes |
| 99.5+ | 56,109 | 2,028 | 9 | 99.92% | 99.91% | -0.01c [-0.14, +0.06] | yes |

The full check fails in the 90-95 band: the model was too cautious about the leader there. The other four bands
pass on the point estimate, but only the 99.5+ interval is narrow enough to prove an error under 0.5c.

The 0.2% table has no usable lead above 270 seconds: fewer than about 1,500 games per time point have such leads, so
even a perfect record cannot prove 0.2%. A value of 46 in the table means "never".
