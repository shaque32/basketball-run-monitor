# Signal registry

Owner: basketball review. One entry per read or feature that claims to say something about the next eight possessions. Nothing here is a profit claim.

Evidence columns use the development period only (303 games, 2026-10-20 to 2026-11-30, `data/derived/dataset_001.parquet` as built for experiment 001a). No December label was read.

## How to read the evidence

- Outcome: home points minus away points over the next eight possessions (`y_margin`), standard deviation 3.53 points.
- "Clean" decisions: the 27,418 decisions (302 games) taken at a defensive rebound or a turnover, where nothing of the window has been seen yet. The other 46% of decisions are taken when the opponent's first shot of the window has already happened (see "Timing artefact"), so they are not used for the headline numbers.
- Effect: change in the next-eight margin per one standard deviation of the cue, with game-clustered standard error. "Adjusted" also holds pre-game strength (`a_pre_logit`), score margin and who has the ball.
- Detectable size: a standard error of 0.04 means an effect below about 0.09 points per eight possessions per standard deviation cannot be told from zero in this sample.

## Summary

| Signal | Status | What the feed can measure | Development evidence (clean decisions) |
| --- | --- | --- | --- |
| Read 1: defence keeps conceding the weak-side corner | needs tracking or video; human tag now | Nothing. No shot location, no defender position | none possible |
| Read 2: second unit has no creator | human tag now; proxy deferred | Nothing in txodds (no substitutions). Statsperform has substitutions for 14 games; `rotations` line-ups exist for about 8% of games, none in the development period | none possible |
| Read 3: better looks while falling behind | implemented only as a shot-type proxy; real version needs video or the human tag | Shot type only (two, three, free throw). Not openness | trailing by 5+: +0.03 ± 0.13 (n=2,125 flagged decisions, 255 games). Not distinguishable from zero |
| `d_xpts_diff` shot-type mix | implemented | shot type | 0.00 ± 0.04 |
| `d_luck_diff` points minus shot-type expectation | implemented | shot type and score | +0.06 ± 0.05 |
| `d_tov_diff` turnovers | implemented | turnover events | +0.02 ± 0.04 |
| `d_live_tov_*` steals against | implemented | "stolen by" text | +0.01 ± 0.04 |
| `d_orb_*` offensive rebounds | implemented | rebound events | +0.04 ± 0.05 |
| `d_fta_*` free-throw rate | implemented | free-throw events | -0.03 ± 0.04 |
| `d_fg3a_rate_*` three-point attempt rate | implemented | shot type | -0.03 ± 0.04 |
| For comparison: pre-game strength | context | pre-game price | +0.33 ± 0.04 |
| For comparison: who has the ball | context | possession state | 0.38 points between the two states (± 0.03) |

No implemented cue is distinguishable from zero, alone, adjusted, or among trailing teams. Ordinary context is: pre-game strength moves the window by about a third of a point per standard deviation and holding the ball is worth about 0.19 points.

## The three reads

### Read 1: the defence keeps conceding the weak-side corner

| Field | Value |
| --- | --- |
| Mechanism | A defence that helps off the weak-side corner gives up catch-and-shoot corner threes, the most valuable jump shot. The score lags because those shots fall at about 39% |
| Data source | Tracking or video. Not in this feed: no shot coordinates, no "corner" in any description, no defender data |
| Exact calculation | Not computable. With tracking: weak-side corner three attempts with the closest defender more than six feet away, per team half-court possession |
| Denominator | Half-court possessions of the offence |
| Lookback | Last 10 half-court possessions |
| First available | After the 5th half-court possession |
| Expected direction | More open corner attempts for a team raises its next-eight margin |
| Falsification | With the human tag: tagged calls must beat the same viewer's untagged calls and the random-prompt baseline on next-eight margin, with a game-clustered interval that excludes zero, in at least 100 tagged calls |
| Competing explanation | The viewer notices the open corner only after a make (outcome bias). The defence is conceding it on purpose to a poor shooter |
| Status | Needs tracking or video. Human tag only ("weak-side corner open" in the tap tool) |

### Read 2: a substitution leaves the second unit without a creator

| Field | Value |
| --- | --- |
| Mechanism | With no primary ball handler on the floor, possessions end in late-clock shots and turnovers until he returns |
| Data source | Line-ups. txodds has no substitution events. Statsperform has `lineupchange` (14 games). `rotations` line-ups exist in about 8% of games and in none of the development games |
| Exact calculation | Not computable in general. Where line-ups exist: 1 if none of the team's top two players by assists per 36 minutes in earlier games is on the floor |
| Denominator | Decisions with a known line-up |
| Lookback | Current line-up |
| First available | At the substitution |
| Expected direction | Creator off for a team lowers its next-eight margin |
| Falsification | Proxy below. For the human tag: same rule as Read 1 |
| Competing explanation | Bench minutes are weaker for every team and happen at fixed times (end of first and third quarters), so a clock indicator may explain all of it |
| Status | Human tag only ("no creator on floor"). Proxy deferred to a later experiment |

### Read 3: one team is getting better looks while falling behind

| Field | Value |
| --- | --- |
| Mechanism | Shot quality is steadier than shot making. A trailing team that creates better shots should catch up when results follow quality |
| Data source | What the read needs: shot location and openness (video or tracking). What exists: shot type |
| Exact calculation (proxy as tested) | Team T trails by at least 5. `x_T` = (T's `d_xpts` minus the opponent's) is in the top fifth of `d_xpts_diff` (at least +0.237 points per possession). T's own `d_luck` is below zero |
| Denominator | Each team's last 10 confirmed possessions |
| Lookback | 10 possessions per team |
| First available | When both teams have 5 confirmed possessions |
| Expected direction | T's next-eight margin above other trailing teams |
| Falsification | Adjusted difference for flagged against other trailing decisions must be above zero with a game-clustered 95% interval that excludes zero |
| Competing explanation | Cold shooting is partly real (who is shooting, how contested). A shot-type model calls that "luck" |
| Status | Proxy implemented and tested. The read itself needs video or the human tag ("better looks, cold shooting") |
| Evidence | Trailing by 5+, clean decisions: flagged +0.10 ± 0.12 (n=2,125, 255 games), other trailing +0.05 ± 0.06 (n=15,692), adjusted difference +0.03 ± 0.13. Trailing by 1+: adjusted difference 0.00 ± 0.11 (n=3,103). All decisions, trailing by 5+: +0.10 ± 0.12. Falsification test not passed. This rejects the shot-type proxy, not the read: the proxy cannot see whether a shot was open |

## Implemented `d_` features

All use each team's last 10 confirmed possessions (`runmon/state.py`), are available once that team has 5 confirmed possessions, and are `None` before. "diff" is home minus away. Shot values are fitted on games before 2026-11-09: two 1.1127, three 1.0398, free throw 0.7769 points per attempt.

| Feature | Mechanism claimed | Exact calculation | Expected direction | Falsification | Competing explanation | Evidence: per SD, raw then adjusted (n=27,074 clean decisions, 302 games) |
| --- | --- | --- | --- | --- | --- | --- |
| `d_xpts_{side}`, `d_xpts_diff` | A better shot-type mix predicts scoring | (2PA x 1.1127 + 3PA x 1.0398 + FTA x 0.7769) / possessions | positive | adjusted slope above zero, interval excludes zero | It mostly counts shots per possession, so it rises with offensive rebounds and falls with turnovers. Twos and threes are worth nearly the same, so the mix carries little | +0.03 ± 0.04, 0.00 ± 0.04. Bottom fifth -0.05 ± 0.08, top fifth +0.05 ± 0.09 |
| `d_luck_{side}`, `d_luck_diff` | Points above or below the shot-type expectation are noise and will not persist; a cold team is not "due" | (points - xpts) / possessions | zero. A negative slope would mean a bounce-back bonus | slope differs from zero | The residual holds real shot quality and shooter skill, so a small positive slope is expected | +0.04 ± 0.04, +0.06 ± 0.05. Own-team slope +0.13 ± 0.09 (home), +0.10 ± 0.12 (away). Coldest tenth (-6.6 points over 10 possessions): own next-eight margin +0.07 ± 0.13 against +0.06 ± 0.04 for all. No bounce-back bonus |
| `d_tov_{side}`, `d_tov_diff` | Turnover trouble persists | turnovers / possessions | negative | adjusted slope below zero | Opponent pressure is already in pre-game strength | -0.02 ± 0.04, +0.02 ± 0.04 |
| `d_live_tov_{side}` | Steals feed the opponent's transition | turnovers with "stolen" or "steal" in the text / possessions | negative | as above | Same | -0.02 ± 0.04, +0.01 ± 0.04 |
| `d_orb_{side}` | Second chances persist | offensive rebounds / possessions | positive | adjusted slope above zero | Offensive rebounds follow misses, so the rate is high when shooting is cold | +0.05 ± 0.05, +0.04 ± 0.05 |
| `d_fta_{side}` | Getting to the line persists (bonus, foul trouble) | free-throw attempts / possessions | positive | as above | The bonus is already in `a_*_in_bonus` | -0.01 ± 0.04, -0.03 ± 0.04 |
| `d_fg3a_rate_{side}` | Three-point volume | 3PA / max(1, FGA) | unclear | slope differs from zero | Trailing teams shoot more threes | -0.04 ± 0.04, -0.03 ± 0.04 |

Recent scoring (`c_` features, same sample): `c_margin_last4` +0.10 ± 0.03 raw, +0.04 ± 0.03 adjusted; `c_margin_last8` +0.06 ± 0.03, +0.03 ± 0.04; `c_run_home` +0.06 ± 0.03, +0.03 ± 0.04. The raw effect is team strength showing through recent score.

In-sample fit on clean decisions: context explains 1.48% of the variance of the window margin; adding all eleven `c_` and `d_` cues gives 1.63%. Out of fold the structure model lost to context plus recent scoring (experiment 001a).

Among decisions where a team trails by 5 or more (17,757 clean decisions), every cue oriented to the trailing team has an adjusted effect between -0.07 and +0.06 with standard errors of 0.05.

## Is there an excess of runs at all?

Target here is the eight-possession margin, not the longest unanswered streak (Schilling's question). 301 development games, 56,903 windows of eight consecutive possessions.

| Statistic | Observed | Possession outcomes shuffled within game and team | Ratio |
| --- | --- | --- | --- |
| Share of windows won by 6 or more | 11.74% | 10.74% ± 0.25% | 1.09 (z = +4.0) |
| Share won by 8 or more | 2.98% | 2.59% ± 0.11% | 1.15 (z = +3.5) |
| Variance of the window margin | 12.42 | 11.73 ± 0.14 | 1.06 |
| Longest unanswered run per game, mean (a different question) | 11.8 | 11.2 ± 0.15 | 1.05 |

There are about 9% more six-point windows than independent possessions would give. One mechanical link accounts for it: a possession is worth more after a stop than after a made basket (1.32 points after a steal, 1.17 after a defensive rebound, 1.14 after a dead-ball turnover, 1.11 after a made basket). A simulation in which a possession depends only on how the previous one ended gives 12.4% ± 0.3%, at or above the observed share. So runs are slightly more common than chance, the stop-then-score link is enough to produce them, and none of the cues above predicts which side gets the next one.

## Timing artefact that affects every number in experiment 001a

A made basket is confirmed by a later play. In 17.0% of development decisions (36% of decisions after a score) that play is the opponent's own made shot, so two or three points of the label are already on the scoreboard when the forecast is made. In a further 21% the opponent has already missed. Those known points explain 3.1% of the label's variance, more than any feature in the models (pre-game strength 0.7%). `a_next_off_home` partly encodes them, which is why it looks strong on all decisions (t = -28) and changes sign on clean ones. `a_pending_margin` (feature) and `y_seen_margin` (label side) now expose the overlap; neither is in an experiment-001 model.

The team that holds the ball at a clean decision also gets five of the eight possessions in 5.9% of windows and three in 0.1% (period breaks, plus feed gaps), worth about 0.19 points.

## Hypotheses H-A and H-B as registered before experiment 002 (tested there; results in the next section)

### H-A, for Read 2: creator silence

| Field | Value |
| --- | --- |
| Mechanism | A creator who is on the floor produces named events. Long silence means he is off or not involved |
| Data source | txodds descriptions name the player on made shots (98%), assists, made free throws, turnovers (90%), rebounds, fouls, steals and blocks. Missed shots are not named |
| Exact calculation | Creator C of team T = the player with the most (assists + made field goals + turnovers) for T in T's games before this date; before T's fourth game, in T's first 24 possessions of this game. `creator_silent_T` = 1 if C has no named event of any kind in the last 300 game seconds and none in T's last 8 offensive possessions. Feature = `creator_silent_home - creator_silent_away` |
| Denominator | T's offensive possessions in the lookback |
| Lookback | 300 game seconds and 8 team possessions |
| First available | T's 9th possession (with a prior-games creator), otherwise T's 33rd |
| Expected direction | Negative for the silent team's next-eight margin |
| Falsification | Step 1, proxy validity: in games with `rotations` line-ups (none before December, so this needs forward games), `creator_silent` must match "C not on the floor" with precision of at least 70%. If not, stop. Step 2: adjusted slope on clean decisions below zero with a game-clustered 95% interval excluding zero, and an out-of-fold Brier gain of at least 0.2% over context plus recent scoring. Placebo: the same flag built on the team's fifth-ranked player must show no effect |
| Competing explanation | Bench minutes by the clock; a creator who is on the floor but denied the ball; garbage time |

### H-B, for Read 3: shot value by time and source

| Field | Value |
| --- | --- |
| Mechanism | Early shots after a stop and put-backs are better looks than late-clock shots. This is the nearest thing to shot quality in a feed without locations |
| Data source | Clock and event order (all games). Development first shots, txodds: 1.20 points per attempt within 7 seconds of the previous possession's end (1.34 after a steal), 1.10 at 8 to 15 seconds, 1.04 at 16 to 20, 0.95 after 20; two-point put-backs within 4 seconds of an offensive rebound 1.32 |
| Exact calculation | For every field-goal attempt: bucket = put-back (within 4 seconds of the team's offensive rebound), else seconds since the previous possession's last play (0-7, 8-15, 16-20, 21+), crossed with shot type and with how the previous possession ended (steal, defensive rebound, score, other). Value of each bucket fitted on training dates only. `xpts2` = sum of bucket values plus free throws x 0.777, per possession; `luck2` = points - `xpts2`. Use the previous possession's end clock: `start_clock_s` is the possession's own first play after a made basket |
| Denominator | Team possessions in the lookback (at least 5) |
| Lookback | Last 10 team possessions |
| First available | Each team's 5th possession |
| Expected direction | `xpts2` difference positive; `luck2` zero |
| Falsification | Context plus recent scoring plus `xpts2` must beat context plus recent scoring by at least 0.2% Brier out of fold with a lower bound above zero. The trailing-team flag (top fifth of the `xpts2` difference with `luck2` below zero) must have an adjusted difference above zero with an interval excluding zero. If the plain `d_xpts_diff` does as well, the buckets add nothing |
| Competing explanation | Early shots follow stops, which is the stop-then-score link already present in who has the ball; pace differences between teams |

A third, cheaper candidate for Read 3 is the blocked-shot share ("blocked by" appears on 4.2% of attempts): attempts that were certainly contested.

## Experiment 002 findings (exploration 2026-10-20 to 2026-11-30, check 2026-12-01 to 2026-12-18)

Full record: `experiments/002/exploration_log.md` (565 looks, 44 flagged, about 14 expected from noise),
`experiments/002/protocol.md`, `experiments/002/results/check.json`. Code: `runmon/feat002.py` (features and labels),
`runmon/explore002.py`, `runmon/eval002.py`. Features at a decision use only plays received by then
(`tests/test_exp002.py` holds the canary). Targets use label C at 1, 2, 4, 8 and 16 fresh possessions, the rest of the
quarter and the rest of the game. "Gain" is the out-of-fold relative squared-error gain over context (pre-game
strength, margin, who has the next fresh possession, time, bonus, margin of the last eight possessions), with a
day-block interval; "slope" is points per standard deviation of the cue, adjusted, game-clustered t in brackets.

| Signal | What was computed | Next 8 possessions | Rest of game | Status |
| --- | --- | --- | --- | --- |
| H-B `x_xq_diff`: shot value by time since the previous possession ended and by source | Each attempt valued by bucket (put-back; else first-shot delay 0-7, 8-15, 16-20, 21+ s by how the possession started by shot type), fitted on games to 2026-11-08, last 10 possessions per team | gain -0.03% [-0.09%, +0.03%], slope -0.03 (t -0.6) | slope -0.17 (t -0.9) | No effect at any horizon. Not better than the plain shot-type mix |
| H-B `x_luck2_diff`: points minus that value | same window | slope +0.03 (t 0.5) | slope +0.19 (t 0.9) | No effect. No bounce-back for cold teams |
| Early and late offence (`x_early_diff`, `x_late_diff`, `x_fsdt_diff`), blocked share | share of first shots within 7 s, after 20 s, mean delay, blocked attempts | all gains at or below zero | all at or below zero | No effect |
| Stop streak, stops in last five, stop-then-score chain | consecutive empty opponent possessions; scores that followed a stop | slopes -0.02 to -0.05 (t -0.5 to -1.1) | none | No effect. Stops do not predict more stops |
| H-A `x_creator_silent_diff` | creator = most (assists + made shots + turnovers) in the team's EARLIER games; silent = no named event for 300 game seconds and for the team's last 8 possessions | slope +0.05 (t 1.2), gain -0.15% | slope +0.87 (t 2.9), the OPPOSITE sign to the hypothesis; out-of-fold gain +0.07% [-1.4%, +1.4%], one fold of three negative | Step 1 passes narrowly (below). Step 2 fails. Not a usable cue |
| Both leading scorers silent, creator recency, placebo (fifth-ranked player) | same construction | slopes within +-0.06 | stars silent +0.61 (t 2.6), same wrong sign, not stable out of fold; placebo +0.12 (t 0.4) | No effect that survives folds |
| Foul trouble of key players, team fouls, back-to-back, after a timeout | named fouls against the period limit; schedule; timeout events received | none | none | No effect |
| Run state (unanswered run, margin of last 4 and 12) | as 001 | none | none | Recent scoring does not forecast beyond context (as in 001r) |
| How the next possession starts (`x_src_*`: after a steal, dead-ball turnover, defensive rebound, score) | known at the decision when no possession is under way | +0.04% [-0.01%, +0.09%] | none | **Real but short.** Next possession: +0.50% [0.38%, 0.62%]; next two: +0.23% [0.15%, 0.31%], three folds of three; check block: +0.20% [0.09%, 0.30%], "survives check" (H3) |
| Every cue together (ridge, and boosted trees) | 25 columns | -0.6% (ridge), -0.6% (trees) | -2.5% (ridge); trees +5.1% [-0.5%, +11.5%] but against a tree baseline that is worse than ridge on context | Adding them makes the forecast worse out of fold |

Points per possession by how it starts (fitted to 2026-11-08, 146 games): after a steal 1.29, after a defensive
rebound 1.18, after a dead-ball turnover 1.12, after a score 1.10. Points per first shot: two-pointer within 7 s of a
steal 1.42 (870 attempts), within 7 s of a defensive rebound 1.29 (1,506), put-back 1.31 (1,431), two-pointer more than
20 s after a score 0.94 (1,319). These bucket values are real and stable; a team's recent mix of them does not forecast
its next possessions.

**H-A step 1 (does "silent" mean "off the floor"?).** In the 14 exploration games with substitution events:
precision 84%, recall 31% over 4,346 team-decisions. Two of the 26 creators did not play at all and are silent all game;
among creators who played, precision 71%, recall 17%. The on-floor truth is rebuilt from substitution events and is
itself imperfect. The proxy catches long absences and misses ordinary rest. It tells us nothing about a creator who is
on the floor and denied the ball, which is what the read is about.

**Read 3 as an event (trailing with better looks and cold shooting).** Trailing by 10 or more and flagged: the trailing
team wins the next eight possessions by +0.32 points [+0.10, +0.55] against +0.09 for other teams trailing by 10 or
more, and the rest of the game by +2.0 [+0.5, +3.3] against +1.4 (unadjusted; big leads shrink for everyone). Trailing by
5 or more: +0.18 [+0.01, +0.33] against +0.07. The adjusted regressions above show nothing, the price moved the other
way to settlement (-4.7 cents [-10.8, +1.7], 291 events) and buying the flagged trailing team and holding lost money on
exploration (-$0.02 and -$0.17 per eligible game). A hint in the direction of the read at most; not support.

**What the market does around runs** (print-based, scenarios; 100 pips = 1 cent):

- After an 8-0 run or +8 over eight possessions, the print mid moves a further 0.3 to 1.0 cents toward the running
  side in the next 2 to 10 minutes. Quotes taken from the first one-minute close after the decision do not move (0.0
  to 0.1 cents). So that is the last-print mid being a few seconds stale, not drift after the run.
- To settlement after an 8-0 run: -0.7 cents [-3.3, +2.0] toward the running side (709 runs, 267 games). The data
  cannot tell over-reaction from under-reaction from neither.
- A stop moves the price about 1.5 cents toward the team that got it, within the minute. The two-sided fill price at
  the decision is already 1.1 to 1.4 cents above the print mid, so nothing is left to buy.
- Favourites priced 90 to 99 cents after half time settled 2 to 5 cents above their price on exploration. As a costed
  design (H1) it earned +$0.098 per eligible game there and lost $0.212 per eligible game on the check block (55 wins
  in 61 fills at 92.5 cents): "fails check".
- Bursts by an underdog priced below 35 cents looked over-rated on exploration (H2: +$0.105 per eligible game, 61
  fills). Check block: +$0.008 [-0.16, +0.15], 18 fills: "fails check".

**Cost of each design** (cents per contract; fee from `runmon/fees.py`, measured two-sided print slippage):

| Bought side price | Fee per leg | Break-even, hold to settlement | Break-even, 10-minute round trip |
| --- | --- | --- | --- |
| 5-20c | 0.76 | 1.5 | 2.9 |
| 20-35c | 1.39 | 2.3 | 4.3 |
| 35-65c | 1.75 | 2.75 | 5.2 |
| 65-80c | 1.41 | 2.4 | 4.4 |
| 80-95c | 0.78 | 1.55 | 2.9 |

Print evidence for an entry exists at 54% to 60% of decisions. Every 5- and 10-minute round trip tested lost money. A
resting (passive) exit would remove one fee leg and the exit spread, but it cannot be simulated from prints and is not
reported.

**Bottom line for the registry.** With this feed, the only thing that forecasts how the next possessions go, beyond
score, strength, time and who has the ball, is how the possession starts, and it lasts one or two possessions and is in
the price within seconds. The three reads remain untested by any automatic proxy that works: the tap record below is
still the only instrument that can test them.

## What the human tap must capture

The feed cannot see Reads 1 and 2 and sees Read 3 only as shot type. To test the intuition the tap record needs, for every call: the side, the receipt time, the reason tag (one of the three reads or "other") entered after the direction is locked, the score and last play shown, whether the market was visible, and calls at random prompts (including "no read") as the baseline. A read is supported only if tagged calls beat the same viewer's prompted calls on the next-eight margin measured from the first possession that starts after the tap.

## The three reads measured from player tracking (experiment 004, 2015-16 SportVU, no market data)

Full detail in `experiments/004/` (`protocol.md`, `exploration_log.md`, `results/summary.md`). Optical tracking is
the ceiling for what a video detector could see. Outcome: next-eight margin (label C) at defensive rebounds and
turnovers, adjusted for score, possession, clock, Elo, rest and bench time. Explore 346 games (63 looks, none
flagged, about 3 expected from noise); confirm 284 games, 38 days, one run.

| Read | Tracking definition (frozen) | Confirm slope, points per eight possessions | Gain over context | Verdict |
| --- | --- | --- | --- | --- |
| Read 1 | Share of the opponent's last 10 half-court possessions with a man in the weak-side corner 0.5 s or more and no defender within 6 ft; difference between teams, per SD | -0.003 [-0.098, +0.090] | -0.005% | Unsupported |
| Read 2 | Neither of the team's top two front-court ball handlers from earlier games is on the floor | +0.231 [+0.064, +0.418] | +0.098% | Inconclusive (gain below the 0.2% hurdle) |
| Read 3 | Trailing by 5+ with expected points per shot (zone by nearest defender) in the top fifth above the opponent's | +0.142 [-0.123, +0.394] | +0.018% | Inconclusive |

Read 1 as a positional state is ordinary help defence (59% to 70% of half-court possessions) and is not a stable
team trait. Read 2 needs line-ups, not vision. Read 3 lasts a median of two possessions.

## Read 2 on many seasons of line-ups (experiment 005, ESPN play-by-play 2006-2026, Kalshi 2026-27)

Full detail in `experiments/005/` (`protocol.md`, `exploration_log.md`, `results/summary.md`). Line-ups rebuilt
from substitutions (2.96% of games dropped by a box-minutes check). Outcome: next-eight margin (label C) at defensive
rebounds and turnovers, garbage time excluded, adjusted for score, possession, clock, pregame spread and Elo, recent
scoring and Q, the five's prior on-court margin relative to the team. Rankings use each team's earlier games only.

| Flag (team-level) | Explore 2006-2019, 1.30M decisions | Confirm 2022-2026, 0.51M decisions | Status |
|---|---|---|---|
| S stars off (top two by minutes per game off) | +0.106 [+0.081, +0.131] | **+0.071 [+0.023, +0.115]** (0.005 bounds), gain +0.026%, 5 of 5 seasons | Carried. **Inconclusive**: real, below the 0.10 hurdle |
| C creators off ((assists + unassisted makes + turnovers) per 36, top two) | +0.072 | +0.053 [+0.019, +0.086] | secondary |
| C-pure (creators off, a star on) | +0.039 | -0.010 [-0.058, +0.036] | no creator-specific effect |
| S-only (stars off, a creator on) | +0.075 | +0.008 [-0.034, +0.054] | |
| Both off | +0.094 | +0.092 [+0.051, +0.133] | where the loss sits |
| Placebo (top two non-creators off) | +0.072 | +0.036 [+0.003, +0.070] | |

Decomposition word on confirm: **"neither"** (creator-specific and star-without-creator parts both indistinguishable
from zero; the loss is when the top players sit together). The effect has shrunk over time (about +0.2 in 2006-2007,
+0.05 in 2014-2019). A stint lasts a median 14 to 16 possessions, about 3.5 minutes.

Market (2026-10-20 to 11-30, 371 eligible stints): price drift to stint end -0.01 cents [-0.88, +0.82] against an
expected unpriced drift of -0.23 cents: the data cannot tell priced from unpriced, and the effect is about 1/19 of a
taker round trip. A forward market test would need 2,000 to 5,000 stints (`market_confirm_protocol.md`, not
registered).
