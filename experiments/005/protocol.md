# Experiment 005 protocol

Experiment 004 left one read with evidence: "no shot creator on the floor" (R2), +0.23 points per eight possessions
[0.06, 0.42] on 284 tracking games of 2015-16, inconclusive. A reviewer then found, on 004's explore block, that the
effect looks like "the team's best players are sitting" (top two by minutes off: +0.28 [0.11, 0.45]; creators off
while a minutes leader stays on: +0.004) and that a non-handler placebo works about as well. This experiment settles
which it is on many seasons of public play-by-play line-ups (Part 1) and then asks whether the Kalshi price already
carries it (Part 2, descriptive only).

This file is written in stages, each committed before the next begins: (1) data, build, definitions, the selection
rule and the hurdles, before any explore label is read; (2) exploration and the freeze (config hash), before any
CONFIRM label is built; (3) the confirm result; (4) the market study.

## Stage 1 (committed before any EXPLORE or CONFIRM label was built)

### Data source (orchestrator decision; OPEN ITEM flagged to the owner)

| Item | Source | Status |
|---|---|---|
| Play-by-play, seasons 2006 to 2027 by end year | `sportsdataverse/sportsdataverse-data` GitHub release files `espn_nba_pbp/play_by_play_<YYYY>.parquet` | Repository labelled CC BY 4.0; the upstream is ESPN; play order partly rebuilt by the release from another feed |
| Box scores, same seasons | `espn_nba_player_boxscores/player_box_<YYYY>.parquet` | as above |

Downloaded by plain HTTPS from the release URLs into the git-ignored `data/raw/espn_sdv/` (44 files, 529 MB). Never
committed or redistributed. Treated as untrusted data: read with pyarrow, nothing executed. No NBA.com endpoint, no
ESPN API and no Kalshi API was called. **The owner should confirm that using this source for research is acceptable;
the licence label of a community copy of ESPN data does not settle ESPN's own terms.**

Only ESPN-native columns are used: sequence number, type id and text, play text, period, clock, scoring flag, score
value, team id, athlete ids, home and away team ids, pregame home spread. The release's own derived columns (rebuilt
scores, play order, possession numbers, garbage-time flags) are not used.

### Adapter (`runmon/lineups/espn.py`)

- **Play order (departure from the brief).** The brief said to sort by ESPN's sequence number. ESPN's sequence number
  is insertion order: a late-entered substitution or put-back can sit several plays after its game time (2019,
  label-free check: up to 9 clock reversals per game). Plays are sorted by period, then ESPN's game clock counting
  down, then ESPN's sequence number within one clock reading, so every tie keeps ESPN's order. With sequence order
  alone the line-up gate failed in about half of 2019 games; with clock order the failures fell to the figures below.
- **Points** are rebuilt from ESPN's scoring flag (made free throw 1, made field goal its score value, or 3 when the
  text says "three point"), because ESPN's free-throw score value is 0 in some seasons and the release's score
  columns are partly rebuilt. A game **reconciles** when these points equal both teams' box-score finals.
- Event mapping to the project's reducer (`runmon/possession.py`, unchanged): shooting plays are field goals or free
  throws; "Free Throw - Technical" is preceded by a synthetic technical foul by the other team (the engine's rule);
  flagrant 1/2 and clear-path fouls keep the ball; offensive fouls and charges mark the trip and the separate
  "Offensive Foul Turnover" ends it; every type with "Turnover" or "Traveling" is a turnover ("No Turnover"
  excepted).

### Line-up rebuild (`runmon/lineups/rebuild.py`, `build.py`)

- Period 1 starts with the box-score starters. A later period's five are the players who act, or are substituted out,
  before being substituted in during that period, filled from the previous period's final five. Technical fouls and
  ejections do not count as acting.
- Substitutions name the entering player first. ESPN sometimes splits one substitution into two plays with one name
  blank ("A enters the game for " and " enters the game for B"); in the second, athlete 1 is the LEAVING player.
- Repairs, chosen without box minutes (box minutes are the gate): a player who acts while not in the rebuilt five,
  and is not substituted in or out at that same clock reading, entered at an unrecorded substitution; it is inserted
  at his team's last recorded substitution before the play (period start if none), and the teammate who leaves is
  the one next mentioned being substituted in, else never mentioned again in the period, else mentioned latest. A
  full substitution whose leaving player was not on the floor removes a teammate by the same rule. A repair is kept
  only if it lowers the game's count of such problems (at most 12 tries per game).
- Box data fixes: a player listed twice under two ids keeps the id the play-by-play uses; a play-by-play id missing
  from the box is mapped when its team has exactly one such id and exactly one box player with minutes who never
  appears in the play-by-play.
- The five at a decision leave out every substitution at the decision play's own clock reading (those happen at the
  same dead ball and may come after it). This can make a flag one dead ball late; it cannot leak.
- **Gate**: a game is dropped if any player's rebuilt minutes differ from the box by more than 1.5. Stop and report if
  the overall drop rate exceeds 5%.

Gate results (`results/quality.json`, label-free; reconciliation shown for explore seasons and 2027):

| Season | Block | Games | Gate drop | Drop rate | Players within 1 min | Reconcile | Usable |
|---|---|---|---|---|---|---|---|
| 2006 | explore | 1,203 | 218 | 18.1% | 97.5% | 77.1% | 785 |
| 2007 | explore | 1,212 | 59 | 4.9% | 99.4% | 98.8% | 1,146 |
| 2008 | explore | 1,217 | 30 | 2.5% | 99.7% | 98.7% | 1,176 |
| 2009 | explore | 1,228 | 9 | 0.7% | 99.9% | 100% | 1,219 |
| 2010 | explore | 1,225 | 6 | 0.5% | 100% | 99.9% | 1,218 |
| 2011 | explore | 1,226 | 8 | 0.7% | 99.9% | 99.2% | 1,210 |
| 2012 | explore | 990 | 19 | 1.9% | 99.7% | 99.3% | 968 |
| 2013 | explore | 1,222 | 106 | 8.7% | 99.0% | 67.8% | 779 |
| 2014 | explore | 1,225 | 7 | 0.6% | 100% | 98.6% | 1,202 |
| 2015 | explore | 1,227 | 6 | 0.5% | 100% | 97.2% | 1,188 |
| 2017 | explore | 1,230 | 9 | 0.7% | 99.9% | 97.8% | 1,196 |
| 2018 | explore | 1,227 | 53 | 4.3% | 99.5% | 98.8% | 1,162 |
| 2019 | explore | 1,231 | 56 | 4.5% | 99.6% | 99.6% | 1,171 |
| 2022 | confirm | 1,231 | 2 | 0.2% | 100% | (confirm run) | |
| 2023 | confirm | 1,231 | 25 | 2.0% | 99.6% | (confirm run) | |
| 2024 | confirm | 1,232 | 3 | 0.2% | 100% | (confirm run) | |
| 2025 | confirm | 1,234 | 10 | 0.8% | 99.8% | (confirm run) | |
| 2026 | confirm | 1,234 | 19 | 1.5% | 99.9% | (confirm run) | |
| 2027 | market | 399 | 6 | 1.5% | 99.8% | 99.7% | 392 |

Overall drop rate 2.96% (explore 3.74%, confirm 0.96%): **the gate passes**. 2006 and 2013 are weak seasons (18% and
9% gate drops; 23% and 32% of games do not reconcile, because the release's play lists for those games are
incomplete). They stay in EXPLORE as the brief defines it; the season-sign rule below counts them like any season.

Two label-free looks at outcome-adjacent data were taken before this stage was committed, and are disclosed: (1) the
reconciliation rate of rebuilt points against box finals was computed for every season including CONFIRM (game
totals only: 99.4% to 99.8% for 2022-2026); (2) the sign of the pregame spread column was checked by correlating it
with the final home margin per season (0.41 to 0.53 from 2013, the column is "home expected margin"). No window
label, running score at a decision, or slope was computed for any season.

### Splits

EXPLORE seasons 2006-2015 and 2017-2019 (13 seasons). CONFIRM seasons 2022-2026, untouched: their possession points,
final scores and on-court margins are written to sealed tables that `runmon.exp005._sealed` refuses to read without
the token of the one logged confirm run (`access_log.jsonl`). Excluded: 2016 (seen in 004), 2020 and 2021 (bubble,
empty arenas). Season 2027 is for Part 2 only. Regular season only.

### Decisions and labels

Decisions: every possession that ends in a defensive rebound or a turnover. Label C: home minus away points over the
next 8 possessions (none has begun at such a decision); 16 as the secondary horizon. Windows run across period ends
and need 8 (16) more possessions in the game. Excluded: garbage time, the absolute margin 20 or more in the fourth
period or later.

### Flags (each team, from that team's EARLIER games of the season only)

A team needs at least 5 earlier games. A player is ranked if he has played at least 3 of them for the team (added here
so that one or two games cannot rank a player) and averages at least 15 minutes in the games he played. A day's
games enter the history only after the whole day is ranked. Code: `runmon/lineups/rankings.py`.

| Flag | Team is flagged when |
|---|---|
| S "stars off" | neither of the team's top two by minutes per game is on the floor |
| C "creators off" | neither of the top two by creator score, (assists + unassisted made field goals + turnovers) per 36 minutes, is on the floor |
| C-pure | C, with at least one S player on |
| Both | C and S |
| S-only | S, with at least one creator on |
| Placebo | neither of the top two by minutes per game among ranked players who are not top-two creators is on the floor |

Each enters as away flag minus home flag (positive = home advantage). Unassisted made field goals are made field goals
in the play-by-play with no assisting athlete.

**Q (quality control).** For each player, on-court margin per 100 possessions in the team's earlier games (possessions
that ended with him on the floor, from the rebuilt line-ups of usable games), shrunk to zero with a 1,000-possession
prior: r = 100 x margin / (possessions + 1000). A five's Q is the sum of its five r minus 5 x the team's
minutes-weighted mean r. Q = home Q minus away Q, divided by its EXPLORE standard deviation (frozen at stage 2).

### Benchmark context

Least squares / ridge (alpha 10) on: score margin, margin x share of regulation time left, who has the ball next, time
left, 16 period-by-three-minute clock bins and an overtime flag, pregame strength (ESPN's pregame home spread where
present, which is from 2013 on, with an availability flag; and Elo from earlier final scores of the same season, all
teams starting at 1500, K 20, margin-of-victory multiplier, home advantage 100), recent scoring (margin over the last
8 possessions). Home advantage is the intercept.

### Exploration (EXPLORE seasons only)

Every look goes to `exploration_log.md` with the number of flags expected from noise (5% of looks, a look is flagged
when its two-sided 95% interval excludes zero). Planned battery: for each of the six flags, the context-adjusted
slope on the 8-possession label without and with Q, the leave-one-season-out out-of-fold gain of ridge(context + Q +
flag) over ridge(context + Q), the slope in each explore season (with Q), and the 16-possession slope with Q; Q alone;
the three-way decomposition (C-pure, Both, S-only together, with Q). Slopes use whole game days resampled (4,000
times; 10,000 at confirm).

**Selection rule (stated before any explore label is read).** Candidates: S, C, C-pure, Both, S-only (the placebo
cannot be carried). A candidate is eligible if its pooled explore slope with Q is positive and its per-season slope
with Q is positive in at least 80% of explore seasons (11 of 13). The carried flag is the eligible candidate with the
largest leave-one-season-out out-of-fold gain with Q in. If none is eligible, the candidate with the largest
out-of-fold gain is carried and the protocol records that it failed the stability rule.

### Confirm tests (one run, CONFIRM seasons 2022-2026)

**Primary**: the carried flag's slope on the 8-possession label with context and Q, least squares fitted on CONFIRM,
10,000 game-day block resamples (model refitted in each), one-sided at **0.005** (bounds at the 0.5% and 99.5%
quantiles).

Error budget, said plainly: experiment 003's budget table allotted one-sided 0.025 to the 002 confirmation, 0.02 to
003 and held 0.005 for one later distilled or vision candidate. Experiment 004 then ran three primary tests at 0.025
in total, which that table did not anticipate. This experiment spends the 0.005 reserve. **The project-wide
familywise error level is therefore above 0.05 (0.025 + 0.02 + 0.025 + 0.005 = 0.075 if 003 completes)**; each
experiment controls its own level, the project as a whole does not.

Hurdles, decided now:

- **Supported**: slope at least 0.10 points per eight possessions; lower bound (0.005 level) above zero; out-of-fold
  gain of ridge(context + Q + flag) over ridge(context + Q), both fitted on all EXPLORE seasons and scored on
  CONFIRM, positive with its lower bound (same level, same resampling) above zero; correct sign in at least 4 of the 5
  confirm seasons.
- **Unsupported**: estimate at or below zero, or upper bound below 0.10.
- Otherwise **inconclusive**.

Why the gain hurdle is "positive" and not experiment 004's 0.2%: the gain from one binary flag is about slope^2 x
var(flag) / var(label). A flag on for one team at about one third of decisions has var about 1/3; the label variance
is about 11.6 (SD 3.4). A 0.2% gain needs slope^2 = 0.002 x 11.6 x 3 = 0.070, a slope near 0.26 points, two and a
half times the 0.10 slope hurdle. Requiring 0.2% would make the slope hurdle irrelevant.

Secondary and descriptive on CONFIRM (two-sided 95% intervals): the other five flags with Q; the decomposition and
its word; the placebo; 16 possessions; slope by season; persistence of the carried state in possessions and seconds.
Decomposition word: **"creator"** if C-pure's lower 95% bound in the joint model (C-pure, Both, S-only, Q, context)
is above zero; **"stars-only"** if not and S-only's lower bound is above zero; **"neither"** otherwise.

### Part 2 plan (market, season 2027, information test, not a profit claim)

Stated before any price is read. Games 2026-10-20 to 2026-11-30 only (EXPLORE of the market data); no price or label of
a later game is read in this experiment, and season 2027 line-ups are built only for games up to 2026-11-30.

- Join ESPN 2027 games to the Kalshi games on disk by date and team codes. Map each ESPN substitution to wall time
  with the Kalshi play stream of the same game: the wall clock of the last Kalshi play in the same period at the same
  game-clock reading, else the first play after that game time. Alignment error: for scoring plays in both feeds
  (same period and same running score after the play), the difference in game clock; and the gap in wall time
  between the Kalshi plays that bracket each substitution.
- Stints of the carried flag for one team: from the substitution that turns it on to the one that turns it off (or
  the period end). Kept: periods 1 to 4, absolute margin at most 20 at onset, home mid at onset+5 s between 10 and 90
  cents. Excluded: team-games where a flagged (ranked) player never plays.
- (a) points during the stint, stint team minus opponent, against the frozen 003 context forecast (per 8 possessions
  at the first decision of the stint, scaled to the stint's possessions); (b) change of the one-minute candle mid
  (first close at or after the time) from onset+5 s to stint end and to onset+600 s, signed to the stint team, with
  game-day block bootstrap; (c) expected unpriced drift D = estimated point loss x cents per point from
  `experiments/003/hurdles.json` (cell by quarter and price band), and whether the data can tell "priced" (drift near
  0) from "unpriced" (drift near -D); (d) price change from 60 s before to 60 s after onset; (e) drift by surprise
  (1 minus the share of the team's previous 10 games with the flag on at the same game minute) and for foul-trouble
  exits (leaving flagged player with 2+ fouls in Q1, 3+ in Q2, 4+ in Q3, 5+ in Q4); (f) the effect in cents against
  the taker round trip and the hold-to-settlement break-even. All descriptive, logged in the ledger.

## Stage 2: exploration and freeze (committed before any CONFIRM-season point, score or label was read)

Exploration is in `exploration_log.md` and `results/explore.json`: 13 seasons, 14,420 usable games, 2,078 game days,
1,295,628 decisions (1,252,314 with a complete eight-possession label, SD 3.29 points). **100 looks, 45 flagged;
about 5 are expected from noise.** At this sample size small real effects are flagged; every flag is positive,
including the placebo.

| Flag | Slope with Q [95%] | Seasons positive | Out-of-fold gain with Q |
|---|---|---|---|
| S stars off | +0.106 [+0.081, +0.131] | 12 of 13 | +0.023% [+0.012%, +0.034%] |
| C creators off | +0.072 [+0.049, +0.095] | 12 of 13 | +0.011% |
| C-pure | +0.039 [+0.013, +0.067] | 10 of 13 | +0.002% |
| Both | +0.094 [+0.061, +0.127] | 12 of 13 | +0.010% |
| S-only | +0.075 [+0.045, +0.103] | 11 of 13 | +0.007% |
| Placebo | +0.072 [+0.049, +0.095] | 13 of 13 | +0.012% |
| Q (per SD) | +0.096 [+0.085, +0.108] | | |

Joint decomposition with Q: C-pure +0.070 [+0.042, +0.098], Both +0.132, S-only +0.111 [+0.080, +0.140].

**Carried flag, by the stage-1 rule: S, "stars off"** (eligible: S, C, Both, S-only; C-pure fails the season rule at
10 of 13; S has the largest out-of-fold gain). The confirm test is therefore of "the team's two minutes leaders are
both off", not of the owner's creator read as such; whether creation adds anything is the decomposition, which is
secondary.

Two facts the owner should see before the confirm number:

- **The effect shrinks over time.** S's slope by season: 2006 to 2011 between +0.11 and +0.20; 2012 to 2019 between
  -0.00 and +0.09 (mean of 2014-2019 about +0.05). Rotations have become flatter (load management, deeper benches),
  so the top two by minutes are less special. The confirm seasons are later still.
- **The placebo works almost as well as the creator flag**, as the reviewer found on 004's block. Being without any
  two of the team's main rotation players costs something beyond what Q captures; Q (shrunk on-court margins) is a
  noisy measure of quality, so part of every flag is residual player quality.

Power, stated before the run. On EXPLORE the bootstrap SD of S's slope is 0.0128 for 1.25 million decisions. CONFIRM
has about 0.57 million, so about 0.019. At the 0.005 level (2.58 SD) "supported" needs an estimate of about 0.10 or
more (the lower bound then clears zero), and "unsupported" through the upper bound needs an estimate below about
0.05. If the confirm seasons look like 2014-2019 (+0.05), the likely word is "unsupported" or a borderline
"inconclusive".

Frozen in `config.yaml`: carried flag S; Q's explore SD 4.939; hurdles; Part 2 parameters (block, margin, mid band)
and Part 1's explore slope +0.106 for Part 2's expected drift. Code changes between stage 1 and this freeze: the
statistics and exploration functions were added; the persistence helper now fills missing clocks within a period
(the explore ledger shows "nan" seconds in some seasons for that reason; label-free).

## Stage 3: confirm result (one run, 2026-12-19, config hash `83b9890554089749`, `results/confirm.json`)

CONFIRM: seasons 2022-2026, 5,690 games with a ranked flag (each team from its sixth game), 769 game days, 514,290 decisions with a complete eight-possession label
(SD 3.48 points). The line-up gate passed 6,100 of 6,162 games; points reconcile in 99.4% to 99.8% of games per
season; 6,083 games usable. The carried flag S was on for the home team at 112,445 decisions and for the away team
at 118,222; one team only at 153,141 decisions (29.8%), in 5,344 games. Bounds are one-sided at 0.995.

| Test | Estimate | Bounds (0.005 one-sided) | Hurdle | Pass |
|---|---|---|---|---|
| S slope with Q, points per eight possessions | **+0.071** | [+0.023, +0.115] | at least 0.10 | **no** |
| Lower bound above zero | +0.023 | | above 0 | yes |
| Gain of ridge(context + Q + S) over ridge(context + Q), fitted on EXPLORE | +0.026% | [+0.003%, +0.047%] | positive, lower bound above 0 | yes |
| Correct sign by season | 5 of 5 (2022 +0.083, 2023 +0.073, 2024 +0.045, 2025 +0.066, 2026 +0.086) | | at least 4 of 5 | yes |

**Verdict: inconclusive.** The effect is real and in the hypothesised direction in every confirm season, it improves
the forecast out of sample, and it is smaller than the 0.10 hurdle set before the run; the upper bound (+0.115) does
not rule the hurdle out, so the word is not "unsupported".

Secondary, descriptive (two-sided 95% intervals, all with context and Q):

| Flag | Eight possessions | Sixteen possessions |
|---|---|---|
| S stars off | +0.071 [+0.037, +0.106] | +0.110 [+0.050, +0.173] |
| C creators off | +0.053 [+0.019, +0.086] | +0.073 [+0.007, +0.133] |
| C-pure (creators off, a star on) | -0.010 [-0.058, +0.036] | -0.044 [-0.127, +0.037] |
| Both | +0.092 [+0.051, +0.133] | +0.153 [+0.076, +0.228] |
| S-only (stars off, a creator on) | +0.008 [-0.034, +0.054] | +0.001 [-0.075, +0.086] |
| Placebo (top two non-creators off) | +0.036 [+0.003, +0.070] | +0.042 [-0.017, +0.104] |
| Q, per SD | +0.046 [+0.030, +0.064] | |

Decomposition (joint model): C-pure +0.015 [-0.032, +0.062], Both +0.103 [+0.058, +0.146], S-only +0.037 [-0.008,
+0.083]. **Word: "neither".** Losing the creators while a star stays on costs nothing measurable, and losing the
stars while a creator stays on costs little; the loss sits in "Both", when the team's top players are off together,
that is when a bench unit is on the floor. Persistence of S (home team, all possessions): median 14 to 16 possessions
and 200 to 235 s per stint, 4% to 7% gone within two possessions.

Incidents: none. The run completed at the first attempt; `access_log.jsonl` holds one line. Before the run the confirm
code was exercised once end to end on two EXPLORE seasons (2018, 2019) in a scratch directory under another
experiment id; that touched no CONFIRM data.

## Stage 4: Part 2, the market (descriptive; `results/market_explore.json`, ledger section in `exploration_log.md`)

Season 2027 games dated 2026-10-20 to 2026-11-30: 303 ESPN games, 299 pass the line-up gate and match a Kalshi game on
disk by date and team codes. Clock alignment between ESPN and the Kalshi play stream (scoring plays matched on period
and running score, 17,140 plays): median 0.9 s, 90th percentile 3.0 s, 44% exact. A substitution's wall time comes
from the Kalshi plays at the same game time; the wall-time gap between the Kalshi plays around it is a median 24 s
(90th percentile 200 s, long dead balls and reviews). Candle mids are one-minute closes, so the price side has about
one minute of resolution.

S stints with a substitution onset in periods 1 to 4: 617; eligible (margin within 20, mid 10-90 cents at onset+5 s,
every ranked star plays in the game): **371 stints, 215 team-games, 167 games, 31 days**; median 8 possessions and
128 s.

| Measure | Mean | 95% interval (game-day bootstrap) |
|---|---|---|
| (a) stint team's points minus opponent's during the stint | -0.14 | [-0.57, +0.25] |
| (a) the same minus the frozen 003 context forecast | -0.14 | [-0.56, +0.24] |
| (a) eight-possession residual against the 003 forecast at decisions inside stints (300 stints) | -0.21 | [-0.51, +0.11] |
| Part 1 expected loss per stint (explore slope x possessions / 8) | -0.11 | |
| (b) mid change, onset+5 s to stint end, signed to the stint team (cents) | -0.01 | [-0.88, +0.82] |
| (b) mid change, onset+5 s to onset+600 s | -0.53 | [-1.87, +0.86] |
| (b) stint-end change minus cents-per-point x the stint's points (+0.23 if priced, 0 if not) | +0.19 | [-0.24, +0.56] |
| (c) expected unpriced drift D = Part 1 loss x cents per point (2.16 c/pt) | -0.23 | |
| (d) mid change from 60 s before to 60 s after onset | +0.06 | [-0.59, +0.80] |
| (d) then from onset+60 s to onset+600 s | -0.47 | [-1.71, +0.73] |
| (e) drift to end, surprise above the median 0.70 (162) / at or below (179) | -0.14 / +0.02 | [-1.46, +1.13] / [-1.41, +1.54] |
| (e) foul-trouble exits (23 stints) | -0.11 | [-2.73, +2.20] |
| (f) taker round trip at these cells / hold-to-settlement break-even at 35-65c | 4.38 / 2.75 cents | |

(c) reading: **the data cannot distinguish "priced" from "unpriced".** The 95% interval of the drift to stint end is
1.7 cents wide, about seven times |D| = 0.23 cents; the score-adjusted version is 0.8 cents wide, still three and a
half times |D|. (f) The whole effect, priced or not, is about a fifth of a cent per stint against a 4.4-cent taker
round trip: even if it were entirely unpriced, it is roughly 19 times too small to trade.

Not done in Part 2: a check that a stint's onset wall time matches the broadcast (no recorded video or book for these
dates); stints of zero length (a substitution reversed at the same clock reading) were kept as recorded.
