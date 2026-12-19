# Experiment 004 protocol

A pure basketball question on 2015-16 SportVU player-tracking logs: do the owner's three reads, measured as court
states, forecast the margin of the next eight possessions beyond ordinary context? No market data is used anywhere.
Optical tracking sees every player and the ball 25 times a second, more than a broadcast-video detector could
recover, so this is the ceiling for a computer-vision path. If the reads show nothing here, a vision detector cannot
rescue them. If they do, the next step is a detector.

This file is written in three stages, each committed before the next begins: (1) sources, build and state
definitions, before any label is read; (2) exploration and the freeze; (3) the confirm result.

## Stage 1 (committed before any label was read)

### Source gate (orchestrator decision)

| Item | Source | Status |
|---|---|---|
| Tracking logs, 636 game archives, 2015-10-27 to 2016-01-23 | `github.com/linouk23/NBA-Player-Movements` | Community copy, no licence, of data the NBA once published |
| Play-by-play, one CSV per game, 632 games | `github.com/sealneaward/nba-movement-data` (`data/events/`) | Community copy of the same kind. The repository's MIT licence covers its code, not the data. The copy named in the brief (`sumitrodatta/nba-alt-awards`) holds no 2015-16 play-by-play at its head, so this public copy was used instead |

Decision: use offline for this research only; store under the git-ignored `data/raw/sportvu/`; never commit or
redistribute; never join to Kalshi data; **flagged to the owner as an open item**. No NBA.com endpoint was called.
Both were fetched with `git clone`. The files are treated as untrusted: each archive is extracted into its own
fresh directory, the single JSON member is parsed with the `json` module, and the directory is deleted. Nothing in
them is executed. Derived per-game tables live under the git-ignored `data/derived/exp004/`.

### Build (no outcome read)

- `runmon/tracking/extract.py`: one archive to one compact file of moments de-duplicated by (period, wall-clock
  millisecond), home five first. 631 of 636 archives hold usable moments (four are empty, one has no moment with ten
  players); all 631 have a play-by-play file.
- `runmon/tracking/pbp.py`: the play-by-play rows become the event dictionaries of `runmon/possession.py`, and
  possessions come from that reducer unchanged (`reduce_possessions`, `close_final`). Points per possession
  reconcile with the final score in 631 of 631 games.
- `runmon/tracking/features.py`: the court is oriented per period from where the ball is at the logged time of
  field-goal attempts; a possession owns the frames whose game clock lies between the previous hand-over and its
  own. A possession is **half-court** when the ball is in the front court for at least 0.5 s with at least 4 s of
  shot clock used (game clock since the hand-over when the shot clock is blank).
- Join key. The brief asked for event id and game clock. The event ids in these logs are unreliable: in the median
  game 98% of logged events fall inside the clock window of the tracking event with the same id, but the mean is
  83% and some games are near zero. The game clock is therefore the join key and the event id is reported only as a
  check.

### Alignment gate, and a departure from the brief that the owner should know about

The brief: drop a game if more than 10% of its possessions fail alignment; at least 500 usable games, otherwise
stop. Two different things can go wrong with a possession:

1. **Misaligned**: frames exist and contradict the log (the ball is at the wrong end at the time of the
   possession's last shot, or the period's orientation is ambiguous). Median 1.4% of possessions per game.
2. **Missing**: the source log has a hole (no frames for at least 30% of the possession). Median 3.9% per game,
   mean 6.2%, up to 35%. These are holes in the published files, checked against the raw JSON, not a join error.

Counting both as failures, 441 games pass the 10% rule, which is below 500. Counting only the first, 630 pass (one
game has 29% misaligned). **Decision taken here, before any label: the 10% rule is applied to misalignment; a
possession with a hole is treated as unobserved (it enters no state window), and a game is also dropped if more
than 40% of its possessions are unobserved.** Reason: a hole removes measurements without corrupting the ones that
remain, and each state window must sit inside the team's last 30 possessions (15 for the five-possession
variant), so a hole cannot make a state stale. 630 games are usable: 346 in EXPLORE, 284 in CONFIRM. The strict
count (441: 255 and 186) is reported, and the confirm result is also shown on the strict games as a descriptive
check. If the orchestrator reads the brief's rule strictly, this experiment should be regarded as having failed
its gate and everything below as descriptive.

### Splits

EXPLORE = games dated 2015-10-27 to 2015-12-13 (346 usable games, 47 game days), four date folds
(to 11-07, to 11-19, to 12-01, to 12-13). CONFIRM = 2015-12-14 to 2016-01-23 (284 usable games, 38 game days). For
CONFIRM games only the label-free tracking tables exist. Points per possession, shot results and final scores are
written to a separate sealed file per game; `runmon.exp004.decisions` refuses to read the running score or build a
label for a CONFIRM game unless it is called by the one confirm run, which checks and writes
`experiments/004/access_log.jsonl` first.

### States (per team; windows count only observed, aligned half-court possessions)

- **R1, weak-side corner conceded.** For a defence D: the share of the opponent's last 10 half-court possessions
  (available after 5) in which an offensive player stood in the weak-side corner for at least 1.0 s without a break
  while his nearest defender was at least 8 ft away. Corner: within 14 ft of the baseline, at least 21 ft to the
  side of the hoop, in bounds, on the side of the court opposite the ball, ball in the front court and at least
  6 ft off the line through the hoops. Shots play no part. Feature: share conceded by the away team minus share
  conceded by the home team (positive should favour the home team). Variants that may be chosen on EXPLORE: 6 or
  8 ft, 0.5 or 1.0 s, 5 or 10 possessions.
- **R2, no creator.** 1 for a team when neither of its top two players by front-court ball-handling seconds per
  minute on the floor in EARLIER games is on the floor at the decision. Handler: the nearest player within 3 ft of
  a ball below 8 ft, credited only to the offence with the ball in the front court. A player needs 60 minutes in
  the earlier games to be ranked (added here so that a few minutes of garbage time cannot rank). Available from the
  team's sixth game. Feature: away flag minus home flag.
- **R3, better looks while behind.** A team trails by 5 or more and its expected points per shot minus the
  opponent's, over each team's last 10 half-court possessions (at least 3 shots each), is in the top fifth of that
  difference over EXPLORE decisions. Expected points come from a shooter-blind table of shot zone (five two-point
  distance bands, corner three, other three) by nearest-defender distance (0-2, 2-4, 4-6, 6+ ft) at release, fitted
  on usable games before 2015-11-20 (172 games, 29,146 attempts; `tables.json`), cells shrunk toward the zone mean
  with 50 pseudo-attempts. Release frame: the last frame with the ball within 3.5 ft of the shooter before the ball
  reaches the rim near the logged time. Where tracked and logged distance differ by more than 5 ft the release frame
  is not trusted and the zone mean is used. Feature: home flag minus away flag. Variant: 5 or 10 possessions.

Decisions: every possession that ends in a defensive rebound or a turnover. Label (label C): home minus away
points over the next eight possessions, none of which has begun at such a decision. Secondary horizons 2, 4, 16
possessions and the rest of the quarter.

Context benchmark: ridge (alpha 10) on score margin, margin x time left, who has the ball next, time left, Elo
difference from earlier final scores (K 20, margin-of-victory multiplier, home advantage 100, all teams start at
1500), Elo x bench time, rest-day difference and back-to-back flags (from the games in this data, capped at 4),
bench time (last 3 minutes of the first and third quarters, first 4 minutes of the second and fourth), overtime,
and 16 period-by-three-minute clock bins. Home advantage is the intercept. This context is weaker than the
pre-game market price used in experiments 001 and 002 because no earlier-season strength is available; a weaker
benchmark makes it easier, not harder, for a read to show a gain.

### Prevalence, stability and the geometry check (EXPLORE, no label read)

346 games, 47 days, 66,781 possessions (86% half-court), 35,228 decisions.

| State | Prevalence | Game-to-game stability |
|---|---|---|
| R1 event (8 ft, 1.0 s) | 59% of half-court possessions (6 ft: 61%; 0.5 s: 68%). Ten-possession share: mean 0.59, SD 0.19; feature available at 94% of decisions | Correlation of a defence's per-game share between consecutive games 0.00; 8% of team-game variance is between teams |
| R2 no creator | 15% of team-decisions; one team flagged and not the other at 6,679 decisions; available at 75% (from the sixth game) | Consecutive-game correlation 0.57; 42% between teams |
| R3 flag (10 possessions) | 3,790 decisions of 20,609 with a team trailing by 5+; cut +0.079 points per shot | Looks difference: consecutive-game correlation 0.22; 25% between teams |

Hand check of 30 rendered frames per state (`out/exp004/frames/`, not committed; contact sheets viewed):

- R1: 30 of 30 satisfy the definition (measured on the same frames: depth 4 to 14 ft, 22 to 24 ft to the side,
  ball 8 to 21 ft off the mid-line on the opposite side, nearest defender 9 to 19 ft). **Concept note:** the
  pictures are ordinary help defence. A weak-side defender sagging to the lane is 10 to 15 ft from the corner as a
  matter of routine, which is why the state occurs in 59% of half-court possessions. The definition is met; whether
  it captures what the owner means by "conceding" the corner is a separate question (see the summary).
- R2: 30 of 30 handler frames show the ball with the ringed offensive player (ball 0.3 to 2.9 ft away, below 8 ft).
  The ranking, read team by team at the end of EXPLORE, names each team's two main ball handlers, almost always
  its point guards (Cleveland: Williams and James; Miami still lists Chalmers after his trade, so a ranking can go
  stale when a roster changes).
- R3: the tracked shot distance is within 3 ft of the logged distance for 85% of 50,483 attempts with both
  (95% within 5 ft, correlation 0.91); 98% of threes are placed beyond 21 ft. A first version (63% within 3 ft)
  was fixed on EXPLORE by anchoring on the ball reaching the rim.

All three pass the 80% rule.

### Selection rule for the freeze, stated before the labels are read

Primary horizon is eight possessions. For each read the frozen variant is the allowed variant with the largest
EXPLORE slope in the hypothesised direction relative to its bootstrap standard deviation; if no variant has a
positive slope the brief's default is frozen (R1: 8 ft, 1.0 s, 10 possessions; R3: 10 possessions). R2 has one
definition. Every look is written to `exploration_log.md` with the number of flags expected from noise.

## Stage 2: exploration and freeze (committed before any CONFIRM label, running score or final score was read)

Exploration is in `exploration_log.md`: 60 recorded looks plus 3 rehearsal looks on EXPLORE (346 games, 47 days,
35,228 decisions), **none flagged; about 3 flags are expected from noise**. No read forecasts the next-eight
margin on EXPLORE, at any allowed threshold or at any horizon.

Frozen by the rule stated in stage 1 (`config.yaml`, `tables.json`):

| Test | Frozen definition | Statistic | Hypothesised direction | EXPLORE value |
|---|---|---|---|---|
| R1 | Corner event at 6 ft and 0.5 s; share over the opponent's last 10 half-court possessions; away share minus home share, divided by the EXPLORE standard deviation 0.2396 | context-adjusted slope per SD | positive | +0.030 [-0.050, +0.104] |
| R2 | Neither of the top two front-court ball handlers from earlier games on the floor; away flag minus home flag | flagged minus unflagged | positive | +0.078 [-0.084, +0.252] |
| R3 | Trailing by 5+ with the looks difference over 10 half-court possessions at or above +0.0789 points per shot; home flag minus away flag | flagged minus unflagged | positive | +0.105 [-0.090, +0.313] |

Exactly three primary tests, all on the eight-possession label at defensive rebounds and turnovers in CONFIRM
(2015-12-14 to 2016-01-23, 284 usable games, 38 game days).

- Slope: least squares of the label on the context columns plus the read, fitted on CONFIRM, with 10,000
  game-day block resamples (model refitted in each). Bounds are one-sided at level 1 - 0.025/3 = 0.99167.
- Gain: ridge(context + read) against ridge(context), both fitted on all of EXPLORE, squared error on CONFIRM,
  relative gain with the same resampling.
- **Supported**: slope at least 0.10 points per eight possessions, lower bound above zero, relative gain at least
  0.2%. **Unsupported**: slope at or below zero, or upper bound below 0.10. Otherwise **inconclusive**.
- Secondary and descriptive only: horizons 2, 4, 16 and rest of quarter; the same three tests on the 186 CONFIRM
  games that pass the strict 10% rule; persistence of each state.
- One run. `python -m runmon.exp004 confirm` checks `access_log.jsonl`, writes its line, and only then builds
  CONFIRM labels. A second run is refused.

Power, stated before the run. On EXPLORE the bootstrap standard deviations of the three statistics are 0.04 (R1),
0.09 (R2) and 0.10 (R3). CONFIRM has 82% as many games, so about 0.045, 0.10 and 0.11. At the corrected level
(2.39 standard deviations) "supported" needs a slope of about 0.11 for R1, 0.24 for R2 and 0.27 for R3, and
"unsupported" by the upper bound needs a slope below about -0.01, -0.14 and -0.17. The design can settle R1. For R2
and R3 it can only detect effects two to three times the hurdle, so "inconclusive" is the likeliest word for a
small true effect, and a point estimate at or below zero is the only realistic route to "unsupported".

Changes to the code between the stage 1 commit and this freeze: shot cells distrust a release frame that
contradicts the logged distance by more than 5 ft (made before any label was read); a stricter R1 look (3 s) was
added for exploration only; the confirm run also reports the strict-game subset.

## Stage 3: confirm result (one run, 2026-12-19, config hash `1b01be7bad2f3e4a`, `results/confirm.json`)

CONFIRM: 284 games, 38 game days, 54,101 possessions, 27,913 decisions at defensive rebounds and turnovers, 26,828
with a complete eight-possession label (standard deviation 3.32 points). Models for the gain were fitted on 346
EXPLORE games (35,228 decisions). Bounds are one-sided at 0.99167.

| Test | Slope (points per eight possessions) | Bounds | Relative gain over context | Counts | Verdict |
|---|---|---|---|---|---|
| R1 corner conceded, per SD | -0.003 | [-0.098, +0.090] | -0.005% [-0.058%, +0.046%] | 25,131 decisions, 284 games | **unsupported** (slope not above zero; upper bound below 0.10) |
| R2 no creator, flagged minus unflagged | +0.231 | [+0.064, +0.418] | +0.098% [+0.014%, +0.181%] | 26,176 decisions; 12,986 team flags; one team flagged at 8,746 decisions in 260 games | **inconclusive** (slope and lower bound pass; the gain is below 0.2%) |
| R3 better looks while behind, flagged minus unflagged | +0.142 | [-0.123, +0.394] | +0.018% [-0.033%, +0.070%] | 25,110 decisions; 2,949 flags in 243 games | **inconclusive** |

Secondary, descriptive (two-sided 95% intervals): R1 is flat at every horizon (2: +0.012, 4: +0.006, 16: -0.021,
quarter: -0.007). R2 grows with the horizon (2: +0.04 [0.00, 0.08]; 4: +0.10 [0.03, 0.18]; 16: +0.44 [0.18, 0.75];
rest of quarter +0.43 [0.01, 0.83]). R3 is zero at 2 and 4 possessions and +0.39 [-0.00, +0.77] at 16.
On the 186 CONFIRM games that pass the strict 10% rule: R1 +0.017 [-0.100, +0.135], R2 +0.250 [+0.050, +0.476]
with gain +0.108%, R3 +0.041 [-0.398, +0.411]. The same picture.

Incidents: none. The run completed at the first attempt; `access_log.jsonl` holds one line.

After the run (nothing above was changed; `config.yaml` is byte-identical):

- `adjusted_slope` now drops a bootstrap resample in which the read is constant instead of raising. This cannot
  alter the confirm numbers, which ran without it.
- A label-free split of the R2 flag was added (`results/r2_split_explore.json`): "neither creator played in the
  game at all" accounts for 96 of 8,268 flagged team-decisions in EXPLORE and 1,615 of 13,598 in CONFIRM (12%), so
  most of the CONFIRM flag is creators resting, not creators missing the game. With labels the split was run on
  EXPLORE only (two more looks, neither flagged: absence +0.00 [-0.37, +0.35], bench stints +0.08 [-0.08, +0.26]).
  No second read of CONFIRM labels was made.
- The R2 flag is more common in CONFIRM (23% of team-decisions against 15%), because rankings from earlier games
  go stale as rosters and injuries change.
