# Experiment 011 protocol: does selling the overpriced longshot with a resting order pay?

Paper research on historical quotes and trade prints. GET requests only: no key, no orders, no money. Every result is a scenario.
Written and committed before any trade print of these markets was read and before any new outcome was read.

## What was seen before this was written

- An adviser's probe on the minute candles of the same search period, outcomes included: selling longshots quoted 2-10c, 2 to 13 minutes
  before the close, gives +1.4c to +1.8c if every quote filled and -6c to -8.5c if filled only when the next minute's quote moved through.
  So the search period is not fresh for the question "are longshots overpriced"; it is fresh for "which orders fill".
- We counted qualifying quotes without outcomes: 17,951 market-minutes in 5,814 markets; 3,983 of them have a spread of 2c or more
  (nearly all in natural gas, copper, the S&P 500 and the two currencies; gold, silver and oil have almost none).
- For Part B: an adviser's measurement on 20 BTC events (Kalshi crosses half its move a median 0.08 s after a spot jump).

## Fee gate (done first)

Fee type `quadratic`, multiplier 1, for all eight series, read again 2026-12-31 from `GET /series/{ticker}`; `GET /series/fee_changes` lists no past
or future change. Kalshi's API reference defines `quadratic` as the General Trading Fees table and `quadratic_with_maker_fees` as the same
table plus the Maker Fees section. The fee schedule (July 7, 2026 update) says general fees are "only charged for orders that are immediately matched",
and maker fees are round up(M x 0.0175 x C x P x (1-P)) with M zero unless listed; none of our series is listed. The schedule answers our direct download with
HTTP 429, so it was read through a reading tool's stored copy whose table was partly garbled. **Maker fee charged: 0.** A stress charges 0.0175 x P x (1-P).

## Part A. Orders

- Clock: the scheduled close is open time + 900 s. At every minute boundary t with 180 to 780 s left, read the candle that ended at t and
  nothing later. No candle, no order.
- Longshot: YES when the YES ask is 2-10c; NO when the YES bid is 90-98c (NO ask = 1 - YES bid). Both ends included. A longshot with no bid
  counts as a bid of zero. Ask at or below bid: no order.
- **C1**: spread 2c or more; sell the longshot at its ask minus 1c. Filled by takers buying the longshot at our price or higher.
- **C2**: any spread; sell at the ask. Filled only by takers buying strictly above our price.
- Both: fills add up trade by trade to at most 10 contracts; block trades are ignored; held to settlement.
- Arrival at t + 1 s; life 10 s (stress 30 and 55 s; arrival 2 s). One order per market at a time; after any fill, even partial, no more
  orders in that market.
- **Not placed:** if the last print between t and arrival is a taker selling the longshot at our price or higher, a bid stood there and our order would have
  crossed. Orders whose quote was contradicted by a print before arrival (a purchase above the ask) are kept, counted, and shown separately.
- **Hidden bad fills (our addition, a stress):** a bid that rises to our price would hit our order, but leaves no purchase print in history. The stress also
  fills us, in full, when a taker sells the longshot at our price or higher during the order's life.
- **C1 assumes no other maker matches or undercuts the new price.** History cannot test that. C2 assumes the back of the queue.

## Numbers

Main number: net cents per contract filled (each contract counts once). Beside it: the same if every order filled, fill rate, fills a day, loss rate of
filled orders and of all qualifying quotes, and the result with losses charged at the rate of all qualifying quotes with the same ask in whole cents.

**Error.** Resample ET trading days, and separately 15-minute windows across all underlyings; quote the wider. The error is never
smaller than the binomial error at the larger of the observed loss rate and the break-even rate; if it is, the interval is stretched to it. Each candidate is judged at one-sided 0.5% (0.01 over two); tables also show 97.5%.

**Smallest edge that can show** (80% power, one-sided 0.5%, mean price about 5.5c, so one contract has a standard deviation of about 23c), before clustering:
1,000 fills 2.5c; 2,000 fills 1.8c; 4,000 fills 1.2c. The most C1 can have is about 2,000 markets with a wide quote, C2 5,814. So C1 is unlikely to reach
1,000 fills at 10 s, and an edge of the size the probe suggests (1.4c to 1.8c) needs about 2,000 to 3,300 fills. Both are stated now. The figure from
the realised error is recorded again before any freeze.

## Decision, in this order

1. A candidate with under 1,000 fills or 15 days at 10 s: "untestable". Its figures are still printed.
2. Both upper bounds (99.5%) at or below zero at 10 s: "closed (no opportunity)". A single one: that candidate is closed.
3. C2 below zero (estimate) and C1's lower bound not above zero: "undetermined by public data"; confirm stays sealed.
4. Freeze only if: lower bound above zero, both date halves positive, positive at 30 s life, at 2 s delay and under hidden bad fills, and the confirm
   sample can detect the explore estimate. Anything else: "not frozen".
5. Confirm: closes 2026-12-16 to 12-30, one logged run. "Survives confirm as a scenario" needs a lower bound above zero and at least +0.3c.

December 15 is dropped: 23 of its markets were fetched by an earlier slip. The client raises an error when asked to list or fetch anything
closing at or after 2026-12-15 00:00 ET before a committed freeze. `max_close_ts` includes its last second.

**Download.** Prints only for runs of qualifying minutes, markets in the order of a hash of their ticker, 1 request a second with exponential
backoff, stopping after 9,000 s of wall time whatever has arrived. Stopping early leaves a random sample of markets.

At most 25 looks in all, Part B included.

## Part B. Coin lag, closing test (no candidate, no budget)

ETH, SOL, XRP and BNB (the thinnest coin series by contracts per market with a Binance tick archive).

- **Signal, causal:** the first Binance trade at which the price differs from the price 2 s earlier by at least 5 bp and at least m times the standard
  deviation of 2 s changes over the previous 30 minutes; 60 s pause between signals. m is the smallest whole number from 6 up that leaves at most 1,000
  events per coin (chosen from spot data and Kalshi quotes only). 120 to 780 s before the close, last Kalshi candle's midpoint 20-80c. 60 events per coin in hash order.
- **Lag:** from the signal to the first Kalshi print past half of the move from the last print at least 2 s before the signal to the median print 20 to 30 s after.
  Only events where that move is 2c or more in the spot's direction. It can be negative: the signal comes after the jump began.
- **Trade:** buy in the direction of the jump 0.5, 1 or 2 s after the signal at the worst same-side print of the next 0.5 s, pay the taker fee,
  value at the median print 20 to 30 s after the signal. No same-side print: no trade, counted. The mark charges no cost of getting out, which flatters the result.
- A median lag above 1 s **and** a lower bound (97.5%) above zero at 1 s: "deserves its own experiment". Otherwise "closed for a slow taker".
- The two exchanges' clocks are taken as they are.

## Amendment 1, 2027-01-01 00:10 UTC, before any print or outcome was read

The download runs at about a third of the planned speed (42% of requests refused; the response headers show that the allowance belongs to our internet address and is nearly used up, so
we seem to share it). At 9,000 s only about a third of the markets would arrive. The limit is raised once, to 21,600 s from the original start. Only the
progress log (counts of markets and requests) had been looked at. Nothing else changes: same order, same rules, same stopping on time alone.
