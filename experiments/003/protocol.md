# Experiment 003 protocol (frozen 2026-12-19)

Written and committed with `config.yaml`, the frozen context model (`models/context_m8.json`), the hurdle surface
(`hurdles.json`) and the code (`runmon/exp003.py`) before any confirmation tap existed: test mode, which every
confirmation session needs, did not exist before commit d936871 of the same day, and `freeze_utc` in the config is
later than this commit. Nothing here reads a confirmation outcome except `python -m runmon.exp003 look`.

## Question

Experiments 001, 001r and 002 found nothing in box-score cues beyond one or two possessions. The owner says he can
read how a game is running while he watches it. 003 tests that read directly, in three separate claims:

| Claim | Statement | Where |
|---|---|---|
| W1 | The read is real: the next eight possessions after a tap go toward the tapped side by more than ordinary context forecasts | this protocol, primary |
| W2 | The market did not already know: the price moves toward the tapped side after the tap | this protocol, secondary S1 |
| W3 | Net paper profit after costs | forward paper trial 001b, not here |

Nothing in 003 is a profit claim, and nothing here can ever be called a live result.

## Data

Taps come from the tap screen (`/tap`) of the recorder (`python -m runmon record --serve`), written into the game's
hash-chained log with the server's receipt time. A session has a mode:

- **test** (the default): the screen shows no score, clock, last play or decision. The data feed runs ahead of the
  TV picture, so showing it would leak the future into a read.
- **practice**: shows score, clock and last play. Never counted.

Every tap records the session mode, the list of fields that were on screen (`shown`) and what the browser displayed.
The **SYNC** button is pressed when the owner sees the first made basket of a quarter on his screen. For a session,
D = median over syncs of (sync receipt time minus the feed wall clock of that quarter's first made field goal); a
sync that cannot be matched within 90 s is dropped. Nothing about D is shown to the viewer.

## Tiers

| Tier | Which sessions | Use |
|---|---|---|
| PILOT | started before `freeze_utc` (2026-12-19 12:00 UTC), or in practice mode, or with no mode (older logs) | rates, D, skip rate, the spread of s, bug finding. Never in a verdict |
| CONFIRM | test-mode sessions started at or after `freeze_utc` | the looks |

## Counted tap

A tap is counted when all hold: CONFIRM tier; spontaneous (not an answer to a random prompt); direction home or
away; the session is blinded; the "a price or betting app is visible to me" box is off; the game's play-by-play is
complete (at least 300 plays, four periods, final score equal to the recorded live score); its label window is
complete; and no earlier counted tap of the same game has an eight-possession window still open (its window start
is at least eight possessions after the previous counted tap's). Every excluded tap is listed with its reasons by
`python -m runmon.exp003 pilot`.

## Label, forecast and score

- **m8**: home minus away points over the eight fresh possessions starting at the first possession that had not
  begun at the tap's receipt time (label C of 001r and 002: the window starts after the last possession confirmed
  in the plays received up to the tap, and after any possession already under way).
- **c**: the frozen context forecast of m8, a ridge regression (alpha 10, standardised) on the 002 context features
  (pre-game strength, score margin, who has the ball now and next, time left, bonus, last-eight margin and two time
  interactions) plus run state (unanswered run, last 4 and last 12 possession margins) and possession-start source
  (after a steal, dead-ball turnover, defensive rebound or score). Trained on games 2026-10-20 to 2026-12-18
  (72,342 decisions, 408 games); in-sample residual SD 3.49 against an SD of m8 of 3.51. Features at a tap are
  computed from the plays received up to the tap.
- **s** = direction x (m8 - c), with direction +1 for home and -1 for away.

## Primary: W1

Mean s over counted taps, taken in receipt order. Interval: game-day block bootstrap (10,000 resamples); z = mean /
bootstrap standard deviation. Check (reported, not a gate): circular time-shift permutation within game, 10,000
shifts of each game's tap pattern over its possession starts.

Group-sequential looks at exactly the first 100, 200 and 400 counted taps (information fractions 0.25, 0.5, 1).
Lan-DeMets O'Brien-Fleming spending, one-sided total alpha 0.02. Exact boundaries, by recursive numerical
integration and checked against the multivariate normal (total crossing probability 0.02000):

| Look | Counted taps | Cumulative alpha | z boundary |
|---|---|---|---|
| 1 | 100 | 0.0000033 | 4.5077 |
| 2 | 200 | 0.0010020 | 3.0900 |
| 3 | 400 | 0.0200000 | 2.0607 |

- **Supported**: the look's z crosses its boundary and the estimate is at least 0.5 points.
- **Unsupported**: at look 2 the estimate is at or below 0, or at look 3 the upper 97.5% bound is below 0.5.
- **Inconclusive**: anything else.

Each look runs once (`access_log.jsonl`, ids 003-look1..3) and no look runs after a terminal verdict.

## Secondary (only if W1 is supported; fixed order, each needs the previous one; one-sided alpha 0.02)

- **S1 (W2)**: signed recorded-book mid change toward the tapped side from tap + 5 s to tap + 600 s, home-market
  book mid from snapshots at most 10 s old. Passes if the lower 98% bound is above 0. Book mid only, never prints.
- **S2**: per reason tag (weak-side corner open; no creator on floor; better looks than the score), mean s; Holm
  across the three; a tag with fewer than 100 tagged counted taps is "insufficient".
- **S3**: counted taps against the same viewer's prompted directional answers (difference of mean s), and |m8|
  after counted taps against |m8| after a prompted "no read".

## Descriptive only (never a verdict)

E_tap paper result on recorded books (taker in at the best offer at tap + 2 s, out at the best bid at tap + 600 s,
fee both legs); comparison with the hurdle surface below; maker bounds (join the back of the best bid at tap + 2 s
behind the displayed size; conservative fill = a print strictly through the price or traded volume at the price of
at least the queue ahead + 10 contracts; optimistic = any touch; cancel at 30 s; maker fee 0.0175 x P x (1 - P),
NOT VERIFIED); taps from sessions with a price visible; sensitivity with the label window starting at feed time
tap - D.

## Negative controls (at every look)

- **N1**: direction x margin of the previous eight possessions known at the tap. Says how much reads follow runs.
- **N2**: direction x points scored in feed time [tap - D, tap] (what the feed had and the viewer's screen had not
  yet shown). If its lower 97.5% bound is above zero, that is a leak: the CONFIRM tier is void and the look says so.
  A session without matched syncs uses the median D of all sessions.
- **N3**: prompt skip rate in CONFIRM sessions (an unanswered prompt counts as skipped). Above 20% marks the
  prompted baseline "selective".

## Power, stated before the data

The SD of m8 is about 3.5 points and context removes almost none of it (residual SD 3.49), so the SD of s is about
3.5. Fixed-sample, one-sided alpha 0.02: about 115 counted taps detect a 1.0-point read (103 at 80% power, 136 at
90%), about 400 detect 0.6 (285 at 80%, 379 at 90%), and 0.25 points would need about 1,650 to 2,200: not feasible.
Under this design (simulated, independent taps, SD 3.5) the chance of "supported" by look 3 is 0.4% with no effect,
52% at 0.5 points, 73% at 0.6, 96% at 0.8 and 99.8% at 1.0. At about ten counted taps per game watched, 400 counted
taps is about 40 games.

## Error budget for the project

One-sided alpha 0.05 in all: 0.025 is committed to the 002 confirmation, 0.02 to this experiment, and 0.005 is held
for one later distilled or vision candidate. Exploratory work spends none of it and can only propose.

## Hurdle surface (frozen from exploration games 2026-10-20 to 2026-11-30 only)

How big must a read be to pay a taker round trip? Per quarter and home price band: the slope of the 600 s print-mid
move (cents) on the next-eight margin (points), a taker round trip (mean print spread clipped to 1..10 cents plus the
taker fee on entry and exit at the cell's mean price, 10 contracts) and the required read R = cost / slope, in
points of next-eight margin. Full numbers, intervals and counts: `hurdles.json`.

| Required read R (points) | 5-20c | 20-35c | 35-65c | 65-80c | 80-95c |
|---|---|---|---|---|---|
| Q1 | 2.29 | 2.69 | 2.65 | 2.55 | 2.63 |
| Q2 | 2.67 | 2.52 | 2.27 | 2.56 | 2.69 |
| Q3 | 1.70 | 1.67 | 1.78 | 1.70 | 1.83 |
| Q4 (and overtime) | 1.13 | 1.11 | 1.15 | 1.08 | 1.22 |

At 35-65c: 1.86, 2.24, 3.05 and 4.95 cents of mid per point and round trips of 4.9 to 5.7 cents in Q1 to Q4. An
adviser's figures (about 2.8, 2.3, 1.7 and 1.0 points at 35-65c) were checked, not copied: with the median print
spread (1 cent) instead of the mean the 35-65c values are 2.42, 2.01, 1.48 and 0.91. Either way a read must add more
than one point of next-eight margin in the fourth quarter and more than two in the first half to pay a taker, which
is more than W1's 0.5-point bar: W1 can be supported while W3 stays out of reach. Print spreads understate a taker's
real cost at the book; recorded books replace them in 001b.

## Distillation (exploratory)

Opens at 300 directional taps (any tier). Logistic models of whether a tap happens (against matched non-tap moments
from the same sessions, at least 60 s from any tap) and of which side is tapped, from feed features only, with
grouped-by-game AUC (`python -m runmon.exp003 distill`). If an AUC is at least 0.65 the model is frozen and
registered as a new experiment on later games, using the reserved 0.005. "Which taps were correct" is never fitted.

## Order of work

1. Commit this file, `config.yaml`, `models/`, `hurdles.json` and the code. 2. Deploy the tap screen to the
recorder (test mode). 3. `python -m runmon.exp003 pilot` after each night (PILOT summary; counts for CONFIRM taps
only). 4. `python -m runmon.exp003 status` to see when a look is due. 5. `python -m runmon.exp003 look` once at
each of 100, 200 and 400 counted taps, then commit the result.

## Incidents

None yet.
