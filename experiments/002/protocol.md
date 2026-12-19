# Experiment 002 protocol (frozen 2026-12-19)

Written and committed, with `config.yaml` and the code, after the exploration on games dated 2026-10-20 to
2026-11-30 and before the check on 2026-12-01 to 2026-12-18 was run. No game dated 2026-12-19 or later existed on
disk when this was committed.

## Question

The owner believes he can read how a game is running and wants that tested through Kalshi game-winner prices.
Experiments 001 and 001r found nothing in ten-possession box-score cues and a 120-second taker round trip that costs
about 4.5 cents against a 2.4 cent move per basket. 002 searches wider (signals nearer the reads, the market's
reaction to runs, cheaper trade designs) and keeps exploration, check and confirmation apart so that a result means
something.

## Three blocks

| Block | Dates | Use |
|---|---|---|
| Explore | 2026-10-20 to 2026-11-30 (303 games, 286 market-eligible, 38 game days with eligible games) | Everything in `exploration_log.md`. Selection only |
| Check | 2026-12-01 to 2026-12-18 | The frozen candidates, once (`access_log.jsonl` refuses a second run). **This block was already used by 001a and 001r for other comparisons, so it is a check, not a pristine test.** Verdict words: "survives check" or "fails check", nothing else |
| Confirm | 2026-12-19 onward | Untouched. `python -m runmon.exp002 confirm` downloads newly closed games and evaluates the same frozen candidates |

The exploration code reads only `data/derived/dataset_002_explore.parquet`, which is built from games dated up to
2026-11-30. The check and confirmation datasets are built by their own commands. Shot-bucket and start-value tables
(`tables.json`) were fitted on 2026-10-20 to 2026-11-08 and are frozen.

## What exploration looked at

565 recorded looks in `exploration_log.md` (plus the hand looks listed at its end). 44 were flagged; about 14 flags
are expected from noise alone at this number of looks. In short:

- **Basketball cues, seven horizons (1, 2, 4, 8, 16 possessions, rest of quarter, rest of game), 161 looks.** Shot
  value by time and source (H-B), early and late offence, blocked share, stop streaks, stop-then-score chains,
  creator silence and leading scorers silent (H-A), foul trouble, team fouls, timeouts, back-to-back, run state.
  Out of fold, only how the next possession starts (after a steal, a rebound, a score) adds anything, and only for
  the next one or two possessions (0.2% to 0.5% of squared error). Nothing adds at eight possessions or beyond.
  Boosted trees on every cue: no gain.
- **Creator silence (H-A), step 1.** In the 14 exploration games with substitution events, "silent" means "off the
  floor" with precision 84% (71% among creators who played), recall 31% (17%). It passes the 70% rule narrowly and
  then fails step 2: no forecast value, and the sign on the rest-of-game margin is the opposite of the hypothesis.
- **Market reaction to runs, 118 looks.** After an 8-0 run or +8 in eight possessions the print mid keeps moving
  0.3 to 1.0 cents toward the running side over 2 to 10 minutes, but quotes taken from the first minute close after
  the decision do not move (0.0 to 0.1 cents). The move is the print mid catching up, not drift. To settlement the
  mean is -0.7 cents with an interval of about plus or minus 3 cents: no over- or under-reaction that can be seen.
- **Signals to price drift beyond the market's own features, 100 looks.** Start source predicts the 120-second print
  drift (the same catching-up effect). No other cue predicts drift at 10 minutes or to settlement in a stable way.
- **Calibration, 18 looks.** Favourites priced 90 to 99 cents after half time settled 2 to 5 cents above their price.
- **Trade designs, 108 looks**, costed with `runmon/fees.py`, +1 s receipt, two-sided worst-of-bracket print fills.
  Every 5- and 10-minute round trip lost. Hold-to-settlement designs have a break-even of 1.5 cents at the extremes
  and 2.75 cents at mid prices. Three of 108 were flagged: the two below and a narrower version of the second.

A resting (passive) exit cannot be simulated from prints and is not reported anywhere.

## Frozen candidates (at most three)

All numbers are in `config.yaml`. Designs: 10 contracts, first qualifying decision per game, bought at the worse of
the bracketing prints for the smaller of their sizes, taker fee, held to settlement. An entry with no print evidence
is no trade (it counts $0 and is reported). Benchmark for a design is never trading ($0).

| Id | Hypothesis | Metric | Benchmark | Hurdle | Exploration |
|---|---|---|---|---|---|
| H1 | In the second half, a favourite priced 90 cents or more is under-priced: buy it the first time its print mid is at or above 90 cents (and at most 95), hold to settlement | mean net $ per eligible game | never trade | +$0.03 | +$0.098 [+0.009, +0.165], 136 filled of 207 attempts, 131 wins, folds +0.13, +0.10, +0.00, +0.12 |
| H2 | The market over-rates a burst by the underdog: when a team priced below 35 cents starts a burst (+8 or more over the last eight possessions, or 8 unanswered points), buy the other team, hold to settlement | mean net $ per eligible game | never trade | +$0.03 | +$0.105 [-0.002, +0.196], 61 filled of 114 attempts, folds +0.13, +0.16, -0.02, +0.11. The narrower +8-in-eight version was flagged (+$0.075 [+0.008, +0.141], 33 fills, four folds positive); the union was chosen for sample size |
| H3 | How the next possession starts carries information beyond context: ridge(context + four start-source dummies) beats ridge(context) on the margin of the next two fresh possessions (label C) | relative squared-error gain | ridge on context | 0.1%, lower bound above zero | 0.23% [0.15%, 0.31%], folds 0.29%, 0.20%, 0.20% |

Why these. H1 and H2 are the only hold-to-settlement designs whose exploration interval excluded or touched zero
with agreement across date folds; both rest on one mechanism (favourites under-priced, longshots over-priced), which
is documented in other betting markets, and both trade where the fee is smallest. H3 is the one basketball
statement about how a game runs that held up out of fold; it is a forecast claim about one or two possessions, not
a trade: section 4E of the ledger shows the price has already moved by the time an order could arrive.

What was not frozen, and why: fourth-quarter momentum in close games (+$0.17 [-0.01, +0.35], two folds of four
negative); runs made of hot shooting drifting on to settlement (+4.3 cents, flagged among 30 looks of that round,
no effect as a costed design); every proxy for the owner's three reads (no out-of-fold effect at any horizon).

## Verdict rules

- **Check.** "survives check" if the point estimate is at or above the hurdle (H3 also needs its one-sided 97.5%
  lower bound above zero). Otherwise "fails check". The check block has about 16 game days: its interval is
  reported and not relied on. Surviving the check is not evidence of an edge; it only says the sign and rough size
  repeated on days the selection did not see.
- **Confirmation.** No verdict before the minimum sample: **40 game days, 300 market-eligible games, and for each
  design 100 filled attempts.** Then "supported (print scenario)" if the point estimate is at or above the hurdle
  and the one-sided lower bound at level 1 - 0.025/3 (three candidates) is above zero; "unsupported" if the point
  estimate is at or below zero or the upper bound is below the hurdle; otherwise "inconclusive". The verdict is
  taken at the first run that meets the minimum sample and logged; later runs are labelled follow-ups. All three
  candidates are evaluated on the confirmation set whatever the check says; a candidate that failed the check is
  reported as such.
- Power, stated before the data: at the exploration effect sizes the per-game standard deviation is about $0.70
  (H1) and $0.87 (H2). 300 games give a standard error of about $0.04 to $0.05, enough to see +$0.10 and not enough
  to see half of it. Selected effects shrink, so "inconclusive" is the likeliest outcome at the minimum sample.
- Every price result is a scenario on historical prints: fills are assumed only where prints bracket the order, no
  depth is known, and an entry without evidence is dropped, which may favour active moments. Even "supported (print
  scenario)" is not a live result and not a paper-book result; that needs recorded books (001b). Synthetic data
  never enters. No orders, no keys.

## Order of work

1. Commit this file, `config.yaml`, the code and the ledger. 2. `python -m runmon.exp002 check` once, commit the
result. 3. `python -m runmon.exp002 confirm --dry-run` now (no game dated 2026-12-19 or later is closed yet);
`python -m runmon.exp002 confirm` whenever new games have closed.

## Incidents

None. The check ran once, without a crash.

## Added after the check (2026-12-19; nothing above was changed, `config.yaml` is byte-identical)

Check result, 2026-12-01 to 2026-12-18, 107 games, 106 market-eligible, 16 game days (`results/check.json`):

| Id | Result | Counts | Verdict |
|---|---|---|---|
| H1 | -$0.212 per eligible game, bounds [-0.524, +0.066], hurdle +$0.03 | 798 qualifying decisions, 75 attempts, 61 filled (26.4 full lots), 14 entries without print evidence, 0 unresolved; 55 wins in 61 at a mean entry of 92.5 cents | fails check |
| H2 | +$0.008 per eligible game, bounds [-0.162, +0.147], hurdle +$0.03 | 70 qualifying decisions, 42 attempts, 18 filled (7.7 full lots), 24 entries without print evidence, 0 unresolved; 11 wins in 18 at a mean entry of 76.6 cents | fails check |
| H3 | +0.20% relative squared-error gain, bounds [+0.09%, +0.30%], hurdle 0.10% | 18,759 decisions, 107 games; trained on 44,030 exploration rows | survives check |

Changes to code after the freeze, none of which touches a candidate rule, a filter, a fill or a verdict rule:
`eval002.closed_confirmation_games` now dates a game by its ticker (an evening game of 2026-12-18 starts after 00:00 UTC
on the 19th and was being counted as a confirmation game in the dry run's message); `confirm()` and `exp002.build()`
take a temporary root and output path for tests; `report.py` renders the 002 block of the scorecard.

One more look at the exploration block was made after the check and is recorded at the end of `exploration_log.md`
(boosted trees on the rest-of-game margin, split by cue group: not a signal). It changed nothing.

Confirmation dry run on 2026-12-19: the exchange lists 0 closed regular-season games dated 2026-12-19 or later, so
nothing was downloaded or evaluated.
