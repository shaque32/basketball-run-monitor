# Experiment 010 in plain words

**Question.** Kalshi has markets that settle thousands of times a month. Does a very simple rule, using only the price, make money there
after the fee: buy the favourite, or bet against "will X say this word"?

**Answer.** No trade found. Buying favourites loses. The word markets cannot be tested on the events that are left. Nothing was frozen, and the unseen
December period was not opened (one slip, described under mistakes: 23 markets at its very first instant). All figures are paper scenarios from past quotes, in cents per $1 contract.

## 1. Buying favourites: closed (no opportunity)

We looked at 38,376 "up or down in 15 minutes" markets (28 active series: coins, metals, oil and gas, currencies, stock index, interest rates) and 949
college basketball, NFL, NHL and tennis matches with a usable quote before the start, November 25 to December 14, 2026.

Best of the nine versions (ask 90-98c, ten minutes before the close):

| Price we assume we pay | Result per contract |
|---|---|
| The worst quote of the next minute (the rule set in advance) | **-2.10c** [-3.34, -0.90]; 3,877 trades; at best -0.67c (99% limit) |
| Same, plus 1c | -3.03c |
| Same, only when 10 or more contracts traded in the next minute | -2.09c |
| The whole order one minute later | -1.96c |
| The quote one minute later, without the worst-quote rule | +0.25c [-0.99, +1.47] |
| The quote on the screen, with no delay at all | +0.13c [-1.11, +1.33] |

- All nine versions lose at the planned price, from -2.1c to -7.1c, in both halves of the period.
- At the two generous prices, none of the nine is clearly above zero, the best is +0.25c, and at two minutes before the close all are clearly below zero.
- Why: the favourites won about as often as their price says (93.6% at an ask of 93.0c). The fee and the moving price take the rest.
- **Not settled:** pregame sports alone. Only 98 trades, all college basketball: +1.78c [-3.32, +6.09]. That sample could only
  reveal an edge of about 9c. It was not a separate test and is not a lead.

## 2. Betting against "will X say this word": untestable

Kalshi publishes the planned start of each speech or call, but we can only trust it when it was last edited before the bet.
That leaves 153 of 183 events in November and December. In the search period 51% of events had a word we could have bet on, or 77% when an old quote is
carried over silent minutes. That gives about 78 to 117 events, against the 150 we required (140 even if every listed event is counted).
So the unseen period stays closed.

What the search period showed (132 of 348 usable events, a random sample, August 18 to October 31; description only):

| Buy "no" when "yes" is priced | Trades | Result |
|---|---|---|
| 20-50c, both candles present | 128 | +1.68c [-6.00, +8.67] |
| 20-50c, last quote carried over silent minutes | 297 | +0.21c [-5.65, +5.58] |
| 20-70c, carried | 481 | -1.28c [-6.35, +3.63] |
| 40-70c, carried | 250 | -1.84c [-9.25, +5.91] |

About zero, with a wide margin: this neither confirms nor rules out the published 4.5-point gap. **The markets are also disappearing.** Politicians' speeches and TV shows stop
after mid-November; of the 33 events in December, 31 are company earnings calls. Series still listed gave 15 trades in our sample, far too few to say anything.

## 3. Everything at once (description only)

97 combinations of market group, time and price band with 50 or more trades: 8 had a positive average and none passed a check for luck.
College basketball at 95-100c won 101 of 101, +2.2c each. That is less than it seems: a bet that only breaks even wins 101 in a row about one time
in ten, and one loss would remove nearly half the gain.

## How much money would it be?

None: there is no positive result to scale. The 15-minute markets are busy (about $2.5 million a day traded in the minutes we would have used), so size is
not the obstacle. Price and fee are.

## What this data cannot show

No order sizes and nothing inside the minute. A faster trader with a better price for the coin or metal itself was not tested; this
rule used only Kalshi's own price.

## Mistakes and corrections

- The one hour used to discover 15-minute series fell when metals and currencies were shut, so the public series list was used instead.
- Kalshi's end-time limit includes the last second. Our search download therefore also fetched 23 fifteen-minute markets closing exactly at midnight
  on December 15, the first instant of the unseen period. The code left them out of every result and nobody looked at them. The limit is fixed.
- The archive writes no candle for a minute in which nothing changed. Our rule threw away 1,553 of 2,440 words for that reason. A look with the last
  quote carried over was added; the verdict is the same.
- The first grid marked college basketball at 95-100c as real. With no loss in the sample the resampled error was nearly zero, which is wrong. The
  error now has a floor at what chance alone gives, and the mark is gone.
- 20 of 40 allowed looks were used. Two were added after the planned ones and are labelled.

## Correction after an audit (2026-12-31)

"Closed" for the favourites depends on the price we assumed. The planned price, the worst quote of the whole next minute, is on average 2.4c above the quote on the screen.
Someone checking every few seconds would probably not pay most of that. At the quote on the screen, ten minutes before the close, the best version earns +0.13c
[-1.11, +1.33], and at best +1.57c (99% limit): **no evidence of an edge, but not proof that there is none.** Five minutes before the close it is narrowly closed (at best +0.43c), and
two minutes before it is closed (at best -0.06c). The verdict word is unchanged because it followed the rule fixed in advance.
