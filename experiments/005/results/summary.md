# Experiment 005 summary: "no creator on the floor" or "the best players are sitting"?

## In plain words

- **Data.** 18 regular seasons of public ESPN play-by-play and box scores (13 to explore, 5 to confirm), plus the
  first six weeks of this season for the market. Line-ups were rebuilt from substitutions and checked against box
  minutes: 2.96% of games dropped (18% in 2006, under 1% in most seasons); points match the final score in 99.4% to
  99.8% of games in the confirm seasons (68% to 77% in 2006 and 2013, whose play lists are incomplete).
- **Explore** (2006-2015, 2017-2019): 14,420 games, 2,078 game days, 1,295,628 decisions. 100 looks, 45 flagged
  against about 5 expected from noise: every version of the flag, the placebo included, is positive. The rule picked
  **S, "stars off"** (neither of the team's top two by minutes per game on the floor) as the one flag to test.
- **Confirm** (2022-2026, one run): 5,690 games, 769 game days, 514,290 decisions; a team without both its stars at
  153,141 of them (30%), in 5,344 games. That team loses **0.071 points per eight possessions** more than context and
  line-up quality predict (bounds +0.023 to +0.115 at the 0.005 level), in all five seasons, and the flag improves the
  out-of-sample forecast by 0.026% (lower bound +0.003%). **Verdict: inconclusive**: real, consistent and smaller than
  the 0.10 hurdle set in advance.
- **Creator or stars?** On the confirm seasons: **"neither"**. Losing the creators while a star stays on costs
  nothing measurable (-0.010); losing the stars while a creator stays on costs little (+0.008); the loss sits in
  "both off", when the top players sit together and a bench unit plays (+0.092 alone, +0.103 in the joint model). A
  placebo (two other rotation regulars off) costs +0.036.
- **Market** (2026-10-20 to 11-30, 371 stints in 167 games over 31 days): over a stint the team loses about 0.14
  points (interval -0.57 to +0.25) and the price moves -0.01 cents (interval -0.88 to +0.82). If the market ignored
  the state entirely, the price would drift about -0.23 cents. **The data cannot tell priced from unpriced**; and a
  0.2-cent effect is about a nineteenth of a 4.4-cent taker round trip.

## Scorecard block

| | |
|---|---|
| Question | Does a team without its two minutes leaders (or its two creators) on the floor do worse over the next eight possessions than context and line-up quality predict, and is it creator-specific? Does the Kalshi price already carry it? |
| Data | sportsdataverse-data release files of ESPN play-by-play and box scores (CC BY 4.0 label; upstream ESPN; open item for the owner), regular seasons 2006-2027 by end year; Kalshi games on disk for Part 2 |
| Explore | 13 seasons, 14,420 games, 2,078 days, 1,295,628 decisions; 100 looks, 45 flagged (about 5 expected); carried flag S |
| Confirm | 5 seasons, 5,690 games, 769 days, 514,290 decisions; one run, config hash `83b9890554089749` |
| Hurdle | Supported = slope at least 0.10, lower bound (0.005 one-sided) above 0, out-of-sample gain positive with lower bound above 0, right sign in at least 4 of 5 seasons. Unsupported = estimate at most 0 or upper bound below 0.10 |
| Result | S +0.071 [+0.023, +0.115]; gain +0.026% [+0.003%, +0.047%]; 5 of 5 seasons; **inconclusive** (only the 0.10 size hurdle fails) |
| Decomposition | **neither** (C-pure +0.015 [-0.032, +0.062], S-only +0.037 [-0.008, +0.083], Both +0.103 [+0.058, +0.146]) |
| Market | 371 stints: drift -0.01 c [-0.88, +0.82] against D = -0.23 c; score-adjusted +0.19 c [-0.24, +0.56] against +0.23 (priced) or 0 (unpriced): **cannot distinguish**; 15 looks, 0 flagged |

## Reading the result

1. **The reviewer was right about 004, and so, partly, was the owner.** Across 18 seasons, teams do worse when their
   best players sit, by a small amount that survives a control for the five on the floor. But it is not the creator
   read: once the stars are accounted for, losing the ball handlers adds nothing in the confirm seasons, and on
   explore the creator-specific part was about two thirds of the star part. What the owner sees as "no creator out there" is, in
   the numbers, "the bench unit is out there".
2. **It is small, and shrinking.** 0.07 points per eight possessions is about 0.13 points over a typical 15-possession
   stint. On explore the same flag was +0.18 to +0.20 in 2006-2007 and +0.00 to +0.07 in 2014-2019; deeper benches
   and load management flatten the drop-off. The 0.10 hurdle was set before the run; the result sits below it with
   an interval that does not exclude it.
3. **Line-up quality explains part of it and not all.** Q (prior on-court margins of the five, relative to the team)
   is itself +0.05 to +0.10 per SD; the flag stays positive with Q in. Q is a noisy rating, so some of what remains is
   probably quality that Q misses rather than anything special about stars.
4. **The market part cannot answer its question with six weeks of data.** The expected footprint of an unpriced S
   stint is about a fifth of a cent; a stint's price move has a spread of about 8 cents (4 cents after removing what
   the score explains). Telling 0 from 0.15-0.23 cents needs roughly 2,000 to 5,000 stints, two to four seasons
   (`market_confirm_protocol.md`, written and not registered because Part 1 is not supported).
5. **Nothing here is tradeable.** Priced or not, the effect is twenty times smaller than a taker round trip.

## Error budget

This experiment spent the project's last reserved 0.005. Experiment 004's three tests (0.025) were not in the 003
budget table, so the project-wide familywise level is above 0.05 (0.075 if 003 completes its 0.02). Each experiment
controls its own level; the project as a whole does not.

## Departures and open items

- Play order: period, ESPN game clock, then ESPN sequence number (the brief said sequence number alone; that breaks
  line-ups because ESPN's sequence is insertion order).
- Line-up repairs for unrecorded substitutions, chosen without box minutes; duplicate and mismatched box ids fixed.
- Before stage 1 was committed, game-total reconciliation and the spread column's sign were checked on all seasons,
  CONFIRM included (no window label, running score or slope).
- 2006 and 2013 are weak seasons (gate drop 18% and 9%; reconciliation 77% and 68%).
- Data source licence: open item for the owner.
