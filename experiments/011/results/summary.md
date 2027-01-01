# Experiment 011: does selling the overpriced longshot with a resting order pay?

**Answer: not shown. Both versions come out close to zero (+0.2c and +0.4c per contract), well inside what luck gives. Nothing was frozen and the unseen period
(December 16 to 30) stays closed.** A large edge is ruled out on this data; a small one is not. Paper research on past prices and trades. No orders, no money.

## The idea

In "up or down in 15 minutes" markets on metals, oil, gas, copper, the S&P 500 and two currencies, the unlikely side is priced too high. The sellers of it pay no fee if they wait
with a resting order instead of taking a price. The question is whether the orders that get filled are the bad ones.

**Fee, checked first:** these series charge a resting order nothing. Kalshi's series list gives them fee type `quadratic`; its API reference ties maker fees to a different type, and the fee
schedule (July 7, 2026 update) charges resting orders only in listed markets, and ours are not listed. We read the schedule through a tool's stored copy, because Kalshi's site refused our download.

## What we did

November 25 to December 14, 2026. At each minute with 3 to 13 minutes left, look at the quote; if the unlikely side is offered at 2-10c, place an order to sell 10 contracts one second later, leave
it for 10 seconds, and hold what fills to the end. Every recorded trade in those minutes tells us whether the order would have filled.
4,293 of 5,811 markets with such a quote were downloaded (74%, a random sample; the time limit ended it): 1.5 million trades on 19 trading days.

## Result

Net cents per contract. Brackets: 99% range (0.5% on each side).

| | C1: offer 1c cheaper than the best offer | C2: join the best offer, back of the queue |
|---|---|---|
| Orders, fills, days | 1,817, 1,172 (65%), 17 | 8,107, 2,605 (32%), 19 |
| Fills a day | 69 | 137 |
| **Result, 10 s order** | **+0.20c** [-1.81, +2.06] | **+0.41c** [-1.32, +1.81] |
| First half, second half | +0.26c, +0.14c | +1.13c, -0.27c |
| Order left 30 s | +0.34c [-1.44, +2.15] | +0.24c [-1.35, +1.54] |
| Order left 55 s | +0.35c [-1.37, +2.08] | -0.12c [-1.41, +1.09] |
| Order arrives after 2 s | -0.03c [-2.05, +1.89] | +0.05c [-1.82, +1.59] |
| Also filled by bids that rose to our price | +0.28c [-1.67, +2.14] | +0.23c [-1.39, +1.59] |
| If a maker fee were charged | +0.10c | +0.30c |
| Skipping orders whose quote had visibly gone | +0.19c | +0.21c |
| If every order filled (not achievable) | +0.61c [-1.11, +2.28] | +1.54c [+0.43, +2.53] |

**Why the advantage shrinks.** Longshots we could have sold lost 4.7% (C1) and 4.2% (C2) of the time; the ones that filled lost 6.0% and 6.4%. People buy the longshot when it is about to become
less of a longshot. Charged at the ordinary loss rate, the same fills would have made +0.97c and +1.37c.

**C1 assumes that no other seller matches or undercuts the new price.** They almost certainly would some of the time, and history cannot show how often. So C1 is flattered.
C2 assumes the back of the queue. At the front it would be +0.96c [-0.32, +2.02], still not clearly above zero, and nobody can promise the front.

## Why nothing was frozen

The rule needed a lower limit above zero, both halves positive, survival of every stress, and an unseen period long enough to see the effect. C1 fails the first, third and fourth; C2 the first, second and
fourth. The search period could reliably show an edge of about 2.5c (C1) or 2.1c (C2); the unseen period only 3.5c or 2.8c. To show a true +0.4c would take roughly 480 trading days; +1c about 80.

## How much money would it be?

At 10 contracts an order, the estimates are worth about $1.30 (C1) and $5.30 (C2) a day on the sampled markets, and both are indistinguishable from nothing. More size is not the limit (buyers took far
more than 10 contracts), but more size would also change who gets filled.

## Part B. Are Kalshi's coin markets slow to follow the coin?

No. After a jump on Binance, Kalshi's trades have crossed half of their own move almost at once. 60 random jumps per coin.

| Coin | Typical (median) delay after the signal | Slower than 1 s | Buy 0.5 s late | 1 s late | 2 s late |
|---|---|---|---|---|---|
| ETH | 0.04 s | 6% | -1.61c [-3.93, +0.83] | -0.41c [-2.90, +1.99] | -1.20c [-3.95, +1.43] |
| SOL | 0.05 s | 4% | -2.85c [-5.23, -0.48] | -2.26c [-4.66, +0.16] | -0.38c [-3.01, +2.13] |
| XRP | 0.02 s | 2% | -1.21c [-4.20, +1.46] | -1.82c [-5.34, +1.17] | -1.36c [-5.03, +1.92] |
| BNB (least traded) | 0.01 s | 8% | -1.31c [-4.79, +1.98] | -0.81c [-3.31, +1.64] | -4.93c [-12.72, +0.95] |

95% ranges, 12 to 50 trades in a cell, value 20 to 30 s later with no cost of getting out. All twelve averages are negative, but most ranges include zero: the
delay is well measured, the loss is not. By the rule set in advance all four are **closed for a slow taker**.

## Limits and mistakes

- The same search period had already shown an adviser that longshots are overpriced there, so that part was not a fresh finding.
- The download ran at about a third of the planned speed, since about 43% of requests were refused. The time limit was raised once, from 2.5 to 6 hours, before any trade was read.
- The protocol promised figures without orders whose quote had gone; they were coded after the first 19 looks. 21 of 25 looks used.
- Minute quotes may be stamped a fraction of a second loose. The result is sensitive to this: with a 2 s arrival both versions are at zero.
- An order of ours would have changed what others did. No record of past trades can show that.
