# Experiment 008 in plain words

**Question.** Kalshi sells bets on each day's high temperature in seven US cities. Can public weather forecasts, or a simple
price rule, find bets that are priced wrong by more than the fee?

**Answer.** No. The market is a much better forecaster than the public government forecast we used. One simple price rule looked good
on May to October and then lost on November and December. All figures are paper scenarios from past hourly quotes, not real trades.

## What we had

- New York, Chicago, Miami, Austin, Denver, Los Angeles, Philadelphia. Six temperature ranges per city and day, one of which pays $1.
- Search period: May 1 to October 31, 2026, all 1,288 city-days. Unseen period: November 1 to December 30, 418 city-days (two New
  York days were left out because an adviser had seen them).
- Forecasts: the National Blend of Models, the US weather service's combined forecast, used only after the minute it was really published.
- We adjusted the forecast for each city's usual error, learning only from earlier days.

**How bets are settled.** Until August 13 the rules named the National Weather Service report; from August 14 they name The Weather
Company, in all seven cities. It made almost no difference: 1,287 of 1,288 days settled as the weather service report implies. The
exception is Miami on August 29 (settled on 90, the report said 85). In November and December 398 of 398 days that could be checked agreed.

## 1. Forecast against market

| | Day before, 19:00 UTC | Same day, 15:00 UTC |
|---|---|---|
| Error score, forecast (lower is better) | 0.736 | 0.687 |
| Error score, market price | 0.629 | 0.533 |
| Difference | +0.108 [+0.092, +0.124] | +0.154 [+0.134, +0.174] |
| Weight of the forecast once the price is known | -0.03 [-0.13, +0.07] | -0.08 [-0.15, +0.01] |

The second score we planned (log score) says the same. Adding the forecast to the price improves the prediction by nothing that
matters: the most it could add is a small fraction of the limit we set in advance.

**Trading on the disagreement loses.** Buying whenever our forecast said a bet was 3, 5 or 8 cents too cheap lost 3.3 to 4.6 cents per
$1 contract in all six versions, over 2,276 to 3,896 trades each. Even the best case the data allows is a loss of 2.0 cents. When
the forecast and the market disagree, the market is usually right.

This is a verdict on this forecast at these two times. Private or faster forecasts were not tested.

## 2. Price alone

Cheap long shots are bad buys: contracts under 10 cents lost about 2 to 3 cents each the day before. The opposite side, buying "no" at
90 cents or more, made +0.5 cents [-0.1, +1.1] the day before: too small and too uncertain.

**The one lead.** Buying every range priced 40 to 60 cents the afternoon before:

| | Search, May to October | Unseen, November and December |
|---|---|---|
| Trades | 921 on 184 days | 325 on 60 days |
| Won | 53.0% at 47.1c | 49.8% at 48.9c |
| Net per contract | +4.11c [+0.83, +7.28] | **-0.87c** [-5.57, +3.72] |
| Net at the worst price of the next hour | +1.86c | -3.42c |

It was the best of 61 results, where one or two lucky ones are expected. **Verdict: fails confirm.** The honest limit: 60 days could only
show an edge of about 9 cents reliably, so a small real edge of 1 to 3 cents is not ruled out. We found no evidence for one.

## 3. All six ranges for less than $1

The six bets together must pay exactly $1. In 44,177 city-hours they cost less than $1 after fees 42 times and could be sold for more than
$1 120 times, by at most 6 cents. None was still there at the next hour's worst prices. Hourly data cannot show whether they lasted
seconds or minutes. **Closed.**

## 4. Waiting at a price instead of taking one (description only)

Resting orders one cent better than the best bid, counted as filled only when a later trade went through them, lost about half a cent
per contract at both times, even with no fee.

## How much money would it be?

About five trades a day of 10 contracts tie up roughly $25. At the search period's result that is about $2 a day; at the unseen result
it is a loss of about 50 cents a day. The market is thin: the middle case had about 60 contracts traded in the next hour, and in one case in
six on unseen days fewer than 10. There is no positive capacity to report.

## What this data cannot show

No order sizes, and nothing inside the hour. Whether 10 contracts were really for sale at the quoted price is unknown.

## Mistakes and corrections

- The archive froze one side of the quotes on two events on May 13. Our first run counted that as an 84-cent bargain. Such quotes are
  now rejected; the tested rule did not change by one trade.
- The forecast needed two bulletins on the day itself, because the latest one no longer contains that day's high.
- 23 of 40 allowed looks were used. The unseen period was opened once, after the rule was committed.
