# Experiment 009 protocol: do Kalshi's in-play NBA totals over- or under-react to a fast or slow start?

Paper research only: no orders, no keys, no money. Prices are one-minute quotes without size, so every dollar figure is a
scenario. Written in stages; this first part is committed before any price is matched to a game state, any model is fitted or any
final total is read.

## Question

A game that starts fast has more points on the board than expected. The market moves its expected final total. Does it move too
far (over-react) or not far enough (under-react), by more than it costs to trade?

## Blocks

| Block | Games | Status |
|---|---|---|
| EXPLORE | 2026-10-20 to 2026-12-18 | 243 games with total ladders on disk. Not pristine: experiment 007 held total strikes to settlement on these games in its F3 looks |
| CHECK | 2026-12-19 to 2026-12-30 | outcomes already seen by experiment 006 (it read final results and winner prices, not totals ladders). Ladders not downloaded |
| CONFIRM | 2026-12-31 onward | no file opened before a freeze commit. Ladders not downloaded |

Nothing is downloaded by this experiment. If a candidate is frozen, the fetch it needs is written below and marked pending.

## Budget

0.02 one-sided in total, over at most two candidates (0.01 each if two). At most 25 looks at explore, all logged. The project
table is in `docs/DECISIONS.md`. Stage 0 and the model fit are not looks: they read no final total of a Kalshi game.

## Definitions

- **Implied total**: the strike at which the mid price crosses 50c, by straight-line interpolation between neighbouring strikes, after
  forcing the mids to fall with the strike (isotonic fit). Both bracketing strikes need a two-sided quote no wider than 10c. If every
  mid is above 50c or every mid is below it, the crossing is **outside the available strikes** (censored).
- Each ladder on disk has the 9 strikes, 2 points apart, nearest the middle of the ladder listed before the tip: about 8 points
  either way. Kalshi lists more; this is a limit of our download, not of the market.
- **Pre-tip implied total**: the same at the last minute close before the first play.
- **What is known at a minute close**: plays whose wall time is at least 10 seconds before that close (the recorder's typical delay is 6
  to 7 s). Clock lag at a random minute: the model uses the clock of the last known play minus the average time since run off, measured
  from play times only.
- **Checkpoints**: end of Q1, half-time and end of Q3 are the first minute close at least 40 s after the quarter's last play and
  before the next quarter's first play; "6:00 left" is the first minute close at which the known clock is at or under 6:00 in Q4.
- **Panel**: every minute close from 5 minutes played to 3:00 left in Q4.
- **Surprise**: points so far minus what the pre-tip implied total led one to expect by that time.
- **Gap**: model's expected final total minus the implied total.

## Stage 0: power gate (before any final total is read)

At each checkpoint: share censored, cents per point (slope of the mids at the crossing), spread and fee of the strike nearest 50c. **A
checkpoint with more than 25% censored is dropped.** Censoring removes exactly the games that started fastest or slowest, the ones the question is
about. It biases the answer toward "no reaction error" if errors grow with the surprise, and it leaves the trade rule with the mildest cases.

From ESPN 2015 to 2024: the spread (SD) of the final total around the best forecast at each checkpoint. Then the smallest edge a
hold-to-settlement test can detect with 80% power at 0.02 and 0.01 one-sided, for explore, check, and the games that will exist by 2027-02-15. If that is
larger than any believable edge, outcome tests are called hopeless and the convergence test decides.

## Stage 1: model (ESPN only)

Remaining points (overtime included) by least squares at a ladder of times left, coefficients interpolated between: constant, prior total,
points so far minus expected so far, margin size and its square. The prior total comes from both teams' season-to-date game totals from strictly
earlier dates, shrunk toward the league level. Fit on 2015 to 2024; holdout 2025 and 2026 read once. On Kalshi games the prior is replaced by the
pre-tip implied total. `model.json` is hashed before any Kalshi price is joined to it.

Known flaw, stated now: the market's prior is better than the season-to-date one, so part of what the fitted model learns from a fast start
("these teams play faster than their averages") is already in the market's prior. The model will lean a little too far toward the surprise. One
sensitivity look removes that part using the variance of (pre-tip implied total minus season-to-date prior).

Overtime: whether the contract counts it is checked from the market titles and, after the gate, from how overtime games settled.

## Stage 2: explore

(a) **Reaction**: final total minus implied total, regressed on surprise, at each retained checkpoint. Positive slope: under-reaction. Whole game days resampled.

(b) **Convergence** (panel): change over the next 10 and 20 minutes in the mid of the strike nearest 50c, in cents, regressed on surprise and on gap;
and the mean move toward the model when the gap is at least 2, 3 or 4 points, compared with the cost of buying (half spread plus fee) and of a round trip. Using
one strike's price avoids censoring in the outcome.

(c) **Rule**: the first panel minute in a game with an implied total inside the strikes and a gap of at least 2, 3 or 4 points. Buy over (gap positive) or under
at the strike nearest 50c, 10 contracts, at the worse of that minute's closing quote and the next minute's worst quote, taker fee 0.07 x P x (1 - P). Either hold to
settlement or sell after 20 minutes on the same terms.

**Freeze** only a rule version with a mean and a lower bound (0.01 one-sided) above zero on at least 25 game days that is also supported by (a) or (b): a slope of the
matching sign whose 95% interval excludes zero. Otherwise the experiment closes and reports the upper bound on the edge against cost.

## Verdict words

"closed (bounded below cost)": the 97.5% upper bound of the move toward the model is below the cost of buying. "untestable this season": it
is not, and no later sample this season can settle it. "fails", "inconclusive", "consistent (scenario: minute quotes, no depth)" for a
frozen candidate on check or confirm. Never "profitable".

## Fetch needed if anything is frozen (pending, not run)

`runmon/xmkt/ladders.py` with every total strike listed before the tip instead of 9 (about 25 to 30 a game), one-minute candles from 1 h before the
start to the close, for games dated 2026-12-19 to 2026-12-30 (check), then 2026-12-31 onward (confirm, only after the freeze commit). One market list and one
candle request a game: about 90 games is under 5 minutes at 1.8 requests a second.
