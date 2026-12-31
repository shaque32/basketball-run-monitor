# Experiment 007 exploration log (explore block 2026-10-20 to 2026-12-18 only)

Status: 36 of 40 looks used, all three families closed, nothing frozen.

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

## Results

| # | Result | Status |
|---|---|---|
| 1-5 | persistent net-positive violations: 0, 0, 0, 0, 0 in 242 games (at one minute close: 3, 7, 2, 3, 0) | closed |
| 6 | 0 of 484 game-ladders, $0.00 per game; $0.002 per game if filled at that close without delay | closed (bars: 1 in 50, $0.03) |
| 7 | peak correlation 0.19 at lag -1 s: Kalshi first | closed (bar: Kalshi later by 2 s or more) |
| 8 | peak 0.05 at lag 0 | closed |
| 9 | peak 0.27 at lag -1 s | closed |
| 10-21 | all 12 negative, -$0.95 to -$3.98 per game; the best upper bound is +$0.55 | closed |
| 22-24 | -$0.07, -$0.08, -$0.10 per game on 46, 11 and 9 fills | closed |
| 25-28 | -$0.06, -$0.15, -$0.02, -$0.66 per game; no lower bound above zero | closed |
| 29-34 | all 6 negative: -$2.53, -$1.20, -$1.88, -$1.32, -$1.11, -$0.40 per game | closed |
| 35-36 | locks one second later: -1.3c and -2.2c a contract on average | closed |

F1 was also run on 23, 147 and 148 games while the download was going, F2 on 21 and 154 games, F3 on 23 and 148. The same
looks were repeated on more data; no threshold was changed after any of them. Looks 29-36 were added after the 154-game
pass, to give Polymarket a better chance, not to rescue a result. The same-second pool in f2_explore.json is descriptive.
