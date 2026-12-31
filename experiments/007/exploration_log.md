# Experiment 007 exploration log (explore block 2026-10-20 to 2026-12-18 only)

Cap: 40 looks. The first 28 were listed here, with their kill rules, before any price from two markets was compared.
"Closed" = stopped by its own rule. Numbers are filled in by `python -m runmon.exp007 explore` (results/*.json).

## Planned looks

| # | Family | Look |
|---|---|---|
| 1-5 | F1 | persistent net-positive violations: ladder order in spreads (a), in totals (a), winner vs spread same team (b), exclusive pairs (c), two winner markets (d) |
| 6 | F1 | all five pooled: share of game-ladders and dollars per game at 10 contracts |
| 7 | F2 | cross-correlation of one-second last prints, in play |
| 8 | F2 | the same before the tip (last 30 minutes) |
| 9 | F2 | in play with the bid/ask bounce removed (mean of last buy and last sell print) |
| 10-21 | F2 | follow trade in play: gap 2, 3, 4 cents x delay 1, 2 s x exit at 120 s or settlement |
| 22-24 | F2 | follow trade before the tip: gap 2, 3, 4 cents, delay 1 s, settlement |
| 25-28 | F3 | stale ladder quote, bought and held: spreads and totals, before the tip and in play |

| 29-34 | F2 | added after a first pass on the 154 games then on disk: follow trade in play, gap 3 cents, delay 1 s, Polymarket clock moved 2, 3, 4 s earlier x both exits |
| 35-36 | F2 | added at the same time: cross-venue lock (buy the home team on one venue, sell it on the other, both fees, both legs 1 s later), Polymarket clock moved 0 and 2 s |

Kill rules (fixed by the task): F1 closed if persistent net-positive violations occur in fewer than 1 in 50 game-ladders
or the pool is below $0.03 per game. F2 closed if Kalshi follows Polymarket by under 2 s or qualifying gaps occur in
under 0.5% of minutes. F3 closed if no one-sided 97.5% lower bound is above zero.

Known bias, stated before looking: Polymarket print times are settlement-block times, later than the match by an unknown
delay. That makes Polymarket look slower than it is, so an apparent "Kalshi leads" is not proof. Looks that move the
Polymarket clock earlier are reserved for 29-34.

## Ladder sample rule (written before the ladder download)

Games settled after Kalshi's historical cutoff (2026-11-25) can be fetched in batches; older ones need one request per
strike. Rule: every explore game dated 2026-11-25 or later, plus every third older game by start time; the other older
games only if the request allowance leaves time. Strikes: the 9 nearest the main line among those LISTED BEFORE THE TIP
(Kalshi adds strikes around the running score during play). Spread line = the line implied by the last Polymarket
winner price before the scheduled start (normal, sd 12.5 points); totals = the middle of the listed ladder.
