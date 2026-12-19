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

## New hypotheses for a later experiment (not implemented)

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

## What the human tap must capture

The feed cannot see Reads 1 and 2 and sees Read 3 only as shot type. To test the intuition the tap record needs, for every call: the side, the receipt time, the reason tag (one of the three reads or "other") entered after the direction is locked, the score and last play shown, whether the market was visible, and calls at random prompts (including "no read") as the baseline. A read is supported only if tagged calls beat the same viewer's prompted calls on the next-eight margin measured from the first possession that starts after the tap.
