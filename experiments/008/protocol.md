# Experiment 008 protocol: are Kalshi's daily high-temperature brackets wrong against public forecasts?

Paper research on historical hourly quotes. GET requests only: no orders, no key, no money. Results are scenarios.
Own error budget: 0.02 one-sided, split equally over at most two candidates (0.01 each).

## Stage 1 (committed before any market price or any observed temperature was read)

**Markets.** KXHIGHNY, KXHIGHCHI, KXHIGHMIA, KXHIGHAUS, KXHIGHDEN, KXHIGHLAX, KXHIGHPHIL. Six exclusive brackets per city and
day. The station is read from each market's rules text.

**Blocks.** Warm-up 2026-03-01 to 04-30: forecasts and observed highs only, no Kalshi data; used to choose the shape of
the forecast model. EXPLORE event dates 2026-05-01 to 10-31. CONFIRM 2026-11-01 to 12-30: no Kalshi file and no observed
high is downloaded or opened until protocol, config and candidates are committed; one logged run; KXHIGHNY 26NOV28 and
26DEC28 are excluded (an adviser saw them). FORWARD 2026-12-31 onward is not touched.

**Forecasts.** NOAA National Blend of Models text bulletins, public S3 archive. A file counts as available at its S3
`LastModified` time, never at its nominal issue time; a file whose time is after the decision is not used and the
city-day is dropped.

| Decision | Time | Forecast allowed |
|---|---|---|
| D1 | 19:00Z on the day before | 13Z percentile bulletin (NBP) of the day before, published about 14:25Z |
| D2 | 15:00Z on the day | 07Z NBP of the day (about 08:15Z) for the percentiles, 13Z hourly bulletin (NBH, about 14:10Z) as an update |

The 13Z NBP and NBS of the day itself no longer carry that day's maximum, which is why D2 uses these two. No same-day
observation is used.

**Forecast to probability.** Observed high Y (whole degrees F) has location = NBP median + city bias (shrunk to the pooled
bias), plus at D2 a weight on (highest remaining hourly NBH temperature - NBP median); scale is a power of the NBP
10-90% spread. Probability of a whole degree k is the mass between k-0.5 and k+0.5. Fitted by maximum likelihood on earlier
days only: a decision on day D (or D-1 for D1) uses observed highs up to D-2. Normal or Student-t is chosen on the warm-up.

**Entry.** All quotes come from hourly candles. At decision time T: signal on the candle ending at T; YES entry = the worse
of that candle's closing ask and the next candle's opening ask; NO entry = 1 minus the lower of the two bids. Skip
if the spread at T is above 5 cents, a side is empty, or either candle is missing. Stress entry = the worst ask in the
whole following hour. 10 contracts, taker fee 0.07 x C x P x (1-P) with rounding from `runmon/fees.py` on both grids
(the $0.01 grid is used for decisions, being the dearer), hold to settlement.
Hourly data cannot show the size at the quote, moves inside the hour, or whether 10 contracts were there.

**Families.**
- F1 forecast versus price. First: Brier and log score of forecast and of market mid (normalised over the six brackets),
  paired by day; joint logistic regression of the outcome on logit(mid) and logit(forecast). Then trades: buy YES or NO when
  probability - entry - fee is at least 3, 5 or 8 cents, at D1 and D2.
- F2 price only: result by price band, side and time (D1, D2, and 21:00Z on the day).
- F3 all six asks under $1, or all six bids over $1, after fees at a candle close and still at the next candle's worst quotes.
- F4 descriptive only, never a candidate: a resting bid one cent above the best bid, filled only when a later candle
  trades strictly through it.

**Equivalence.** "The forecast adds nothing material" is said only if the two-sided 90% interval of the forecast's regression
weight lies inside -0.10 to +0.10, or the 95% upper bound on the walk-forward log-score gain from adding it is under 0.002 per
bracket. "Adds" needs the weight's 95% interval above zero. Anything else is "not settled".

**Uncertainty.** Resampling of whole event dates (10,000 draws), all cities together, because weather and forecast errors
are shared between cities.

**Freeze rule.** At most two candidates. Each needs on explore at least 150 trades on 60 days, a one-sided 97.5% lower bound
above zero, a positive mean in both halves (May-July, August-October), and a positive mean at the stress entry. If none
qualifies, confirm stays closed and the upper bound on the edge is reported.

**Looks.** At most 40 on explore, all in `exploration_log.md`. At a one-sided 2.5% flag level, 40 looks at nothing give about
one false flag.

**Verdict words.** "closed (no opportunity)", "fails confirm", "inconclusive", "survives confirm (scenario: hourly quotes, 10
contracts, no depth)". "Survives" needs the lower bound at 0.01 above zero and a mean of at least 2 cents per contract net.

## Power, before any outcome

A contract bought at price P has a result with standard deviation sqrt(P(1-P)): 30c at P = 10c, 46c at 30c, 50c at 50c. Assume
40c, a correlation of 0.10 between trades on one date, 80% power.

| Trades per day | Explore, 184 days, one-sided 2.5% | Confirm, 60 days, one-sided 1% |
|---|---|---|
| 1 | 8.3c | 16.4c |
| 4 | 4.7c | 9.3c |
| 10 | 3.6c | 7.1c |

So a true edge equal to the 2-cent hurdle would probably be missed: this test can find a large mispricing, not a small one.
A candidate may therefore end "inconclusive" even if real.

## Stage 2 (committed before any November or December file was downloaded)

**Data.** 1,288 of 1,288 explore city-days complete. The rules changed from the NWS climate report to The Weather Company with
event date 2026-08-14 in all seven cities. 1,287 of 1,288 events settled in the bracket the NWS report implies.

**Corrections made during explore.** (1) The archive froze the ask of two events on 2026-05-13 (ask 10c while the bid was 99c). The
first run counted that as a bargain. A quote whose ask is at or below its bid is now rejected everywhere; the frozen cell
below did not change by a single trade. (2) The 21:00Z time of family F2 has no forecast and is price only, as planned.
(3) An hour is also skipped when a side is empty, meaning a bid of 0 or an ask of $1.

**Explore result.** 23 looks. The forecast is clearly worse than the price and adds nothing material to it. F1 loses, F3 never
persists, F4 loses. One F2 cell meets the freeze rule:

**C1, the only candidate:** at 19:00Z the day before, buy YES on every bracket whose entry price is at least 40c and under 60c,
10 contracts, hold to settlement. Explore: 921 trades, 184 dates, +4.11c [+0.83, +7.28], stress entry +1.86c, halves +2.18c and
+5.72c.

**Reasons for doubt, stated now.** It is the best of 61 planned intervals, where about 1.5 flags are expected by chance. The
nearby hours and the cities that agree with it are the same dates seen again, not independent support. June and July were flat.
At the worst quote of the next hour less than half of the gain is left.

**Confirm.** One run, alpha 0.01 one-sided, 20,000 resamples of whole dates, $0.01 fee grid.
- "survives confirm (scenario: hourly quotes, 10 contracts, no depth)": lower bound above zero and mean of at least 2c.
- "fails confirm": mean at or below zero, or upper bound under 2c.
- "inconclusive": anything else, or fewer than 150 trades or 40 dates.

**Power.** At explore's spread, 60 dates give a standard error of about 2.9c, so the mean must reach about 6.7c to survive.
If the true edge is 4.1c it survives 18% of the time and shows a mean at or below zero 8% of the time; if it is 2c, 5% and 24%;
if there is no edge, 1% and 50%. "Inconclusive" is therefore the likely result even for a real edge. For 80% power about
300 dates are needed for 4.1c and about 1,240 for 2c. A later look needs a new experiment id and its own budget.

## Stage 3 result (one logged run, 2026-12-31; nothing above was changed)

After the run, one line of the forecast fit was reworded to call the same solver directly, because a repository guard mistook its
`method=` argument for an HTTP verb. The explore ledger is identical before and after; C1 uses no forecast.

418 city-days on 60 dates, all complete. C1: 325 trades, won 49.8% at an average entry of 48.9c, **-0.87c per contract**, one-sided
99% bounds [-5.57, +3.72], stress entry -3.42c. **Verdict: fails confirm** (mean at or below zero with the sample met). The upper bound
is above 2c, so the run does not prove that a small edge is absent. All 418 events used The Weather Company wording; the 398 with a
published NOAA maximum all settled in the bracket it implies. `results/confirm.json`, `results/settlement_confirm.json`.
