# Experiment 007 protocol (written 2026-12-31, after exploration, with no confirm price opened)

## Question

Are Kalshi's NBA winner, spread (KXNBASPREAD) or total (KXNBATOTAL) quotes ever wrong by more than costs, against each
other or against Polymarket's price for the same game, in a way a one-second REST poller could act on? Paper research
only: no orders, no keys, no money.

## Blocks

| Block | Games | Use |
|---|---|---|
| Explore | 2026-10-20 to 2026-12-18, 410 games | `exploration_log.md`, 36 looks of a cap of 40 |
| Confirm | 2026-12-19 onward, without 26DEC30HOUGSW and 26DEC30PHIPHX (an adviser saw their results) | one run of at most two frozen candidates |

Error budget: 0.02 one-sided in total. **Nothing was frozen, so none of it was spent and there is no confirm run.** No
confirm ladder, confirm Polymarket print or confirm winner file was downloaded or opened by this experiment. (The shared
winner download put confirm winner files on disk for experiment 006.)

## Data and its limits

- **Polymarket: prints only.** Historical quotes do not exist in the public API. Times are settlement-block times with
  one-second resolution, later than the match by an unmeasured delay, so Polymarket looks slower than it is. Looks 29-34
  and 36 move its clock 2 to 4 s earlier to see whether that hides an edge.
- **Kalshi winner prints:** microsecond match times with taker side, home-team market only.
- **Kalshi ladders:** one-minute candles with the open, high, low and close of bid and ask, for the 9 spread and 9 total
  strikes nearest the main line among those listed before the tip, plus both winner markets, 6 h before the start to the
  close. **No size and nothing shorter than a minute.** Minutes missing from the API had no quote change (checked: 211
  gaps, 0 mismatches) and are carried forward. An empty side of the book is no quote.
- Strikes Kalshi adds during play around the running score are not covered.
- Sample: every game from 2026-11-25 (149), every third older game (87) and 7 more fetched before the download was
  stopped; the rule was written before the download.

## Rules

All in `config.yaml`. Every spread and winner market is mapped to one axis, the home margin, so ladder order, winner
against spread, exclusive pairs and the winner complement are one inequality: for x1 <= x2, bid{margin > x2} may not
exceed ask{margin > x1}. Totals are the same on points. Taker fee 0.07 x P x (1-P) per contract on every leg, rounded up
to $0.0001 on a lot of 10; both ladder series have the same fee type and multiplier as the winner series (API,
2026-12-31).

- **F1** counts a pair at a minute close if it pays after both fees, and calls it persistent if it still pays at the
  worse of that close and the worst quote of the next minute.
- **F2** compares each Polymarket print with Kalshi's last print of the same taker side; entry at the worst Kalshi print
  bracketing signal + delay within 3 s, "unknown" if there is none; one position per 120 s; exit at 120 s or settlement.
- **F3** buys (or sells) a ladder strike quoted beyond a monotone fit through the ladder's own tighter strikes by the
  fee plus 1 cent, first signal per game, ladder and phase, held to settlement.

Kill rules, fixed before any comparison: F1 if persistent violations occur in fewer than 1 in 50 game-ladders or the pool
is under $0.03 per game; F2 if Kalshi follows by under 2 s or gaps occur in under 0.5% of minutes; F3 if no one-sided
97.5% lower bound is above zero.

## Verdict words

"closed (no opportunity)", "fails confirmation", "inconclusive", "consistent so far (scenario: minute quotes / prints, no
depth)". Never "profitable". Nothing above "inconclusive" before 30 game days and 50 filled signals per candidate.

## Outcome

F1, F2 and F3 are all **closed (no opportunity)**. See `results/summary.md`. A new cross-market idea needs a new experiment
id, and should be tested on quotes recorded at the same time (`runmon/xmkt/ladder_recorder.py`), not on this archive.
