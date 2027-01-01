# Experiment 012: does the resting longshot order of 011 earn more than zero on older, unopened months?

> **Correction, 2027-01-01, after an audit (`audit.json`).** The result recomputes exactly: 7,556 fills, +0.738c, and the verdict word below stays because the rule was fixed beforehand. **But the pass is not robust, and
> the text below was too kind in two places.**
> - **The error was too narrow.** Days close to each other are somewhat alike. With blocks of five trading days and a t quantile the 99% lower limit is **-0.18c**; with calendar weeks **-0.14c**. Neither is above zero.
> - **Some orders would have paid a fee.** In 1,259 fills someone sold at our price or better between our arrival and our first fill, so our order may have hit a standing bid and paid as a taker. Charging those takes the result to
>   +0.67c, and the lower limit by the original method to -0.02c (-0.05c with the fee rounded up to a cent an order; -0.25c with 5-day blocks).
> - **The fading is statistically clear, not "too noisy to prove".** A straight line falls 0.027c a day (z -2.7 by days, t -3.2 by 5-day blocks), from about +2.2c in mid August to about -0.5c in late November.

**Answer: yes on paper, by a hair. +0.74c per contract, 99% lower limit +0.04c. By the rule fixed in advance it "survives as a paper scenario, needs a repeat on sealed December 16-30 before anyone acts".**
This is not a reason to trade. The edge is small, it shrinks month by month to zero in November, and it depends on fills that past trades can only suggest. Paper research: no orders, no money.

## The idea

In "up or down in 15 minutes" markets on metals, oil, gas, copper, the S&P 500 and two currencies, the unlikely side is priced too high. Offer it for sale at the best offer, wait ten seconds,
hold what fills to the end, pay no fee (these series charge resting orders nothing). 011 found +0.41c, within luck of zero. Here the same rule, unchanged, met older months that nobody had opened.

## What we did

August 17 to November 24, 2026. Protocol, config, code and tests were committed first, then the market lists, then a fixed random order balanced over days and series. The download stopped on time, 12 hours.
**20,651 of 40,247 markets** (51%; 48% to 55% in every day and series with 20 or more markets), 4.0 million trades, 12,735 markets with a qualifying quote, 87 days with fills.
None was void or closed early; 3 had no quotes. Series that started inside the window lost their first five dates (natural gas, copper, S&P 500, both currencies).

## Result

Net cents per contract. Brackets: one-sided 99% limits on each side.

| | C2: join the best offer, back of the queue |
|---|---|
| Orders, fills, days | 25,916, 7,556 (29%), 87 |
| **Result, 10 s order, 1 s arrival** | **+0.74c** [+0.04, +1.41] |
| First half, second half of the dates | +1.52c, +0.15c |
| Lost: filled orders; all qualifying quotes | 5.8%; 3.9% |
| Range when any one day is left out | +0.67c to +0.83c |
| Smallest edge this sample shows reliably | 0.94c (expected beforehand: 1.1c at this many fills) |

| The verdict asked for | Found | |
|---|---|---|
| At least 2,000 fills and 40 dates | 7,556 and 87 | met |
| Upper limit not below +1.0c | +1.41c | met |
| Lower limit above zero | +0.04c | met, narrowly |
| Estimate at least +0.3c | +0.74c | met |
| Above zero at 2 s arrival; under hidden bad fills | +0.51c; +0.64c | met |
| Above zero in both date halves | +1.52c; +0.15c | met, the second narrowly |

## Description only (does not change the verdict)

| | Fills | Result |
|---|---|---|
| Arrives at once | 7,954 | +0.62c [-0.07, +1.27] |
| Arrives after 2 s | 7,356 | +0.51c [-0.19, +1.19] |
| Arrives after 3 s | 7,191 | +0.56c [-0.14, +1.25] |
| Arrives after 5 s | 6,918 | +0.32c [-0.40, +1.03] |
| Order left 30 s | 9,547 | +0.29c [-0.35, +0.93] |
| Also filled by bids that rose to our price | 7,911 | +0.64c [-0.07, +1.33] |
| Front of the queue (nobody can promise it) | 10,513 | +0.99c [+0.40, +1.57] |
| If every order filled (not achievable) | 12,537 | +1.63c [+1.07, +2.17] |
| Pooled with 011 (**includes the days that chose the rule**) | 10,161 | +0.65c [+0.02, +1.27] |

| Month | Fills | Result | | Series | Fills | Result |
|---|---|---|---|---|---|---|
| August (from the 17th) | 748 | +2.27c [-0.15, +4.31] | | Gold | 1,719 | +1.40c [-0.07, +2.75] |
| September | 2,152 | +1.27c [-0.05, +2.53] | | WTI oil | 1,699 | +0.37c [-1.11, +1.74] |
| October | 2,401 | +0.46c [-0.78, +1.61] | | Silver | 1,577 | +0.19c [-1.34, +1.63] |
| November (to the 24th) | 2,255 | +0.01c [-1.30, +1.25] | | Copper | 933 | +1.64c [-0.38, +3.50] |
| *011: Nov 25 to Dec 14* | *2,605* | *+0.41c* | | Natural gas | 778 | +2.10c [-0.25, +4.16] |
| | | | | EUR/USD | 425 | -1.91c [-5.55, +1.34] |
| | | | | USD/JPY | 389 | -0.14c [-3.35, +2.75] |
| | | | | S&P 500 | 36 | -5.48c [-19.80, +9.01] |

Price steps of 0.1c (gold, oil, silver, except their first days): 4,832 fills, +0.73c [-0.20, +1.57]. Whole cents: 2,724 fills, +0.76c [-0.43, +1.88]. No difference.

**Money:** about $6 a day at 10 contracts an order on the half we downloaded, so roughly $12 on all markets, if our orders had changed nothing. On November's days it is zero.

## How much to believe it

- **The pass is thin.** Every stress keeps the plus sign, but all of the delayed, longer or hidden-fill versions have a lower limit below zero. Resampling whole weeks instead of days, which we had not planned, puts the lower limit
  at zero (-0.02c to +0.01c).
- **It fades.** +2.3c, +1.3c, +0.5c, 0.0c by month. The months are too noisy to prove a decline, but this is what it would look like if other sellers had moved in. 011's later three weeks gave +0.4c.
- **An estimate that only just passes is usually too high.** The true edge, if there is one, is probably below 0.74c.
- **It is the first pass of twelve confirmatory tests.** If every idea were worthless, one of them passing by luck had up to about a one in six chance.
- **Being filled is bad news.** At the ordinary loss rate the same fills would have made +1.79c; more than half of that is lost because buyers come when the longshot is about to win.

## What a repeat on December 16 to 30 can and cannot do

About 10 trading days and 1,700 fills. It could reliably show only an edge of about 2c. **If the true edge were exactly +0.74c, it would pass about one time in eight.** So a failure there would say little, and only a
pass would be news. A fair repeat needs about 70 trading days of full download, which means recording new days. We did not open December 16 to 30; that is the owner's decision.

## Limits and mistakes

- An order of ours would have changed what others did, and its place in the queue is a guess. No record of past trades can settle that; only a live paper recorder can come closer.
- Minute quotes may be stamped a fraction of a second loose.
- Traded volumes at 11:00 ET on about ten dates of the window had been seen before the protocol was written. No price or outcome.
- The first commit said that the error budget table had been updated. The edit had gone to the wrong file; it was entered in the next commit, before the first candle was requested.
- The download ran at about half the planned speed (27% of requests refused, and slow answers). It stopped on time as planned. Nothing but counts was looked at while it ran.
- The result was recomputed with separate code: same 7,556 fills, same +0.738c (`checks.json`).
