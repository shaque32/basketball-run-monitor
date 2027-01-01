# Experiment 013 protocol: does 012's result repeat on the part of its window that 012 never downloaded?

Paper research on historical quotes and trade prints. GET requests only: no key, no orders, no money. Every result is a scenario. One confirmatory test.
Written and committed, with config, code and tests, before any candle or print of these markets was fetched.

## What was seen before this was written

- 012 in full: +0.74c on 7,556 fills of the first 20,651 markets, 99% lower limit +0.04c, by month +2.27, +1.27, +0.46, +0.01c. 011 in full (2026-11-25 to 12-14, +0.41c).
- An audit of 012, done after its result. The result recomputes exactly, but 5-day blocks or weeks with a t quantile put the lower limit at -0.18c and -0.14c, and the decline is clear (slope -0.027c a day, z -2.7).
  The stricter rules below come from that audit. They were fixed before any market of 013 was fetched and make a pass harder.
- Of 013's own markets: the lists, outcomes included, sit on disk since 012, unread except for counts. No quote, no print, no outcome tabulated.
- **This is not an independent period.** 013 has the same days and mostly the same 15-minute windows as 012, often a neighbouring market. Shared days and weeks can help it pass.

## Data

- The 19,596 markets from position 20,651 (counting from 0) of 012's saved order, in that order. The code refuses any order whose hash is not 012's, or if 012 did not take exactly the first part. **012's fills never enter the verdict.**
- Same sealed client, pacing, endpoints, windows of prints and one-line-per-market storage as 012. Trade ids are now stored; a repeated id is dropped and counted.
- **It stops on time alone: 12 hours of wall time from the first candle request, or when complete.** No extension. A restart keeps the deadline. Meanwhile only counts of requests and markets are looked at.
- Closes from 2026-11-25 stay closed. Burn-in as in 012 (already applied to the order).

## The order

011's C2 through the same code, unchanged: 10 contracts of the longshot offered at its ask (2-10c), 180 to 780 s before the close, at a minute boundary; 1 s arrival, 10 s life; filled only by takers buying strictly
above our price; one filled order a market; held to settlement; maker fee 0.

**Maker fee, looked up again on 2027-01-01.** Kalshi's fee schedule is headed "Last updated and effective: July 7, 2026" and gives makers a multiplier of 0 "unless otherwise indicated"; none of our series is indicated.
Outside sites read the same version on September 9 and December 22 and say that about 160 series charge makers. Kalshi's list of fee changes names none of ours. CFTC filings found for July to October concern
combinations, perpetual futures and a taker rebate. **No dated Kalshi statement that names our series for August to November was found.** So 0.0175 x P x (1-P) on every fill is also reported, as description.

## Inference

Net cents per contract filled. One-sided 0.01, one test. The lower (upper) limit is the lowest (highest) of four:
resampled trading days, resampled 15-minute windows (100,000 draws each, neither narrower than the binomial error), the binomial error alone, and blocks of five consecutive dates with fills (error clustered by block,
t quantile with blocks minus one degrees of freedom).

**Crossing orders.** Our order may meet a bid at our price and trade at once, as a taker. Sign of it: between arrival and our first fill, both included, a taker sold the longshot at our price or higher.
Those fills are charged 0.07 x P x (1-P) in a second estimate. In 012 they were 1,259 of 7,556, and the charge took 0.07c off the result.

**Halves:** up to and including 2026-10-06, and after it.

## Verdict, in this order

1. Under 2,000 fills or 40 dates with fills: "untestable".
2. Lower limit above zero; estimate at least +0.3c; and above zero: at 2 s arrival, under hidden bad fills, with the taker fee on crossing orders, and in both halves: "repeated on the other half of the same days".
3. Upper limit below +0.74c: "not repeated: below 012's figure".
4. Otherwise "undecided".

No verdict says anything about the time after November 24. One logged access for the download, one for the single look.

## What it can show, computed beforehand from 012's fills (`results/power.json`)

Expected error 0.37c in 5-day blocks (012: 0.36c), so the lower limit will lie about 0.94c below the estimate. **The smallest edge shown reliably (80%) is about 1.25c, far above anything seen so far.**

| True edge | "repeated" | "not repeated" | "undecided" |
|---|---|---|---|
| 0 | 1% | 38% | 61% |
| +0.3c | 8% | 9% to 10% | 82% to 83% |
| +0.5c | 20% | 2% to 4% | 76% to 79% |
| +0.74c | 34% to 43% | under 1% | 57% to 66% |
| +1.0c | 50% to 69% | 0% | 31% to 50% |

The range: edge falling as in 012, or the same in both halves. The blocks were resampled inside each half, which makes the scatter look a little too small (0.31c against 0.37c), so pass chances near 0.74c are
if anything lower, about 30%. Given that 012 passed, a truth of zero would still pass here 1% to 3% of the time, because the halves share days and weeks. With the narrower error first planned
(0.30c) the pass chance at +0.74c was about 50%: the wider error costs that. **The most likely outcome is "undecided".**

## The practical question, declared beforehand, separate from the verdict: is anything left at the end?

- The slope of net cents per calendar day (contract-weighted line; the larger error of days and 5-day blocks, t quantile).
- The result for November 1 to 24 with the same limits as above.
- Both for 013 alone, and for all 40,247 markets of 012 and 013 together. Also November with 011's days added, labelled as including the days that chose the rule.

If November is not clearly above zero, the summary says so beside the verdict, whatever the verdict.

## Description only

Maker fee 0.0175; arrival 0, 2, 3, 5 s; life 30 s; front of the queue; every order filled; gold, oil and silver without their first five dates; week-clustered limits; other starting days for the 5-day blocks;
months, series, price steps; all 40,247 markets together ("description, no verdict").

**Whatever the verdict, historical testing of this window ends here.**
