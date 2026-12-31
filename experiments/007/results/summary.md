# Experiment 007: summary

**All three families are closed: no opportunity.** Nothing was frozen and the confirm games were not opened. These are
scenarios on past quotes and prints, not live results. Dollars are for 10 contracts.

## What was looked at

- Polymarket winner prints for all 410 explore games (410 matched, 0 failed; 1,177,253 prints).
- Kalshi spread and total quotes by the minute for 243 games on 55 game days; 242 used (one has no usable play times).
- Both venues' winner prints for 283 games on 55 days (5.9 million Kalshi, 0.77 million Polymarket).
- 36 looks out of a cap of 40.

## F1. Do Kalshi's own markets contradict each other? Closed.

- **Persistent contradictions that pay after fees: 0**, in 484 game-ladders and 124,510 game-minutes. The bar was 1 in 50.
- Before fees, two markets were out of order 280 times in 117 of the 242 games, usually by 1 cent. Fees ate it.
- At a single minute close, 15 cases paid after fees: median 0.15 cents a contract, best 0.79 cents. None was still there
  in the next minute.
- Taking all 15 at once, with no delay, would be worth $0.002 per game.
- **What this cannot see:** contradictions that last only seconds between two minute closes. If they lasted 5 seconds each,
  the same count implies about 180 of them, worth about $0.02 per game in all, still under the $0.03 bar.

## F2. Does Kalshi follow Polymarket? Closed.

- In play, prices line up best with **Kalshi moving 1 second before Polymarket's recorded time**, not after. Before the
  tip the two are in the same second, and the link is weak.
- Polymarket's recorded time is when the blockchain settled the trade, so its real moves are earlier than shown. The true
  order is probably within a second or two and cannot be settled from this data.
- Gaps are common (3 cents or more in 5.9% of in-play minutes), but trading them loses:

| Trade (in play, 1 s delay) | Filled | Net per contract | Per game (97.5% bounds) |
|---|---|---|---|
| Gap 2c, sell after 120 s | 3,126 | -3.6c | -$3.92 [-4.56, -3.32] |
| Gap 3c, sell after 120 s | 1,592 | -4.1c | -$2.30 [-2.89, -1.79] |
| Gap 4c, sell after 120 s | 1,001 | -4.4c | -$1.56 [-1.91, -1.21] |
| Gap 3c, hold to the end | 1,592 | -2.2c | -$1.22 [-2.76, +0.44] |
| Gap 3c, sell after 120 s, as if Polymarket were seen 4 s earlier | 3,854 | -0.8c | -$1.11 [-1.63, -0.58] |

- All 21 versions lost on average, including the three before the tip (9 to 46 trades each).
- Buying on one venue and selling on the other at once: 5,926 apparent locks, median 0.5 cents. One second later the
  average was -1.3 cents, and 29% still paid.
- For scale only: 2% of in-play Kalshi trades printed 3 cents or more worse than a Polymarket print stamped in the same
  second. That mostly reflects the time stamps, and it is not money a taker could collect.

## F3. Is one strike left behind by its neighbours? Closed.

| Ladder | Trades | Net per contract | Per game (97.5% bounds) |
|---|---|---|---|
| Spread, before the tip | 18 | -7.5c | -$0.06 [-0.22, +0.11] |
| Spread, in play | 139 | -2.5c | -$0.15 [-0.57, +0.31] |
| Total, before the tip | 1 | -38.6c | -$0.02 [-0.05, 0.00] |
| Total, in play | 185 | -8.6c | -$0.66 [-1.08, -0.23] |

In play the odd quote had moved back by the next minute: the fill was on average 2 to 3 cents worse than the fit.

## Judgement

The gaps are real but not reachable. Kalshi's own markets are kept in line to within fees, and the exceptions are under a
cent and gone within a minute. Between venues, the gaps are mostly one venue catching up over a second or two, and the
fee and the bid-ask spread cost more than the gap. One question stays open: how long the seconds-long gaps last and how
much size is behind them. Only quotes recorded at the same moment can answer it. A recorder for that is written,
tested on fixtures and tried for one live cycle, but not running (`runmon/xmkt/ladder_recorder.py`), and these numbers do not suggest it would find much.

## Note added after review (2026-12-31)

F2 in one line: **it loses to costs; which venue moves first is unknown.** Polymarket's times are blockchain settlement times with an unknown
delay, so "Kalshi moves 1 second before Polymarket's recorded time" says nothing about the true order.
