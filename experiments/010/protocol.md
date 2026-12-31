# Experiment 010 protocol: does any simple price-only rule beat fees and spread when held to settlement?

Paper research on historical quotes. GET requests only: no key, no orders, no money. Every result is a scenario.
Written and committed before any outcome in a test period was read.

## What was seen before this was written

- An adviser's probe (same day) read some settled markets of the search period to learn the formats: KXSOL15M closing 2026-12-07 to 12-08
  and the winner series around 2026-12-13 to 12-14. No confirm-period market.
- We read: the public series list; settled markets of one hour (2026-11-28 00:00-01:00Z) to find 15-minute series, an hour that is left out of
  every test; the list of mention "milestones" (scheduled start times, no outcomes) for all dates; the market fields of five mention
  events of July to October with their outcome fields removed from the printout.

## Budget

0.01 one-sided for each of two primary tests. Paid for by cancelling the second look of 006 (0.01 + 0.005 = 0.015) and retiring the 0.01
that 008 never used. Nothing outside the two tests can become a candidate.

## Test H-FAV: favourites are underpriced

Rule: buy the side whose ask at the decision is inside the band, at least the lower edge and below the upper edge; hold to settlement.

- **Family A, 15-minute up/down markets.** Every series in the public list whose ticker ends in 15M, without the two that are not up/down
  markets (KXCRYPTOLEAD15M, which picks one coin of several, and KXKPOWMID15M). The discovery hour fell on a Friday evening when
  metals and currencies were shut, so the series list is the rule and the hour is only a check. Scheduled close = open time +
  900 s and must fall on a quarter hour. Decisions 600, 300 and 120 s before it, from one-minute candles. The actual close is never used.
- **Family B, pregame winners.** KXNCAAMBGAME, KXNFLGAME, KXATPMATCH, KXNHLGAME. One market per event, the alphabetically first
  ticker, both sides considered. Decision = the last hourly candle ending at least 5 h before `expected_expiration_time`. Events
  that closed before the candle after the decision had ended are dropped and counted. Events whose close is more than 2 h
  from the expected time are reported, with the result without them.
- The primary number is the mean net cents per contract over all trades of A and B together, each trade counting once. A will
  dominate the count. Each family is shown separately, but neither alone can be a candidate.
- Search may choose only the time for A and one band of {85-97, 90-97, 90-98} cents: nine combinations. The choice is the one with
  the highest lower bound.
- Search 2026-11-25 to 12-14, confirm 2026-12-15 to 12-30 (US Eastern dates). Confirm markets are not listed or downloaded before the freeze.

## Test H-MENTION: YES is overpriced in "will X say word W" markets

Rule: buy NO at 1 minus the YES bid when the YES midpoint is in the band, 60 minutes before the scheduled start.

- **Which events.** Kalshi milestones of category "Mentions"; markets with a `Word` in `custom_strike`.
- **Start time.** The milestone's `start_date`, and only when the milestone was last edited no later than the decision. `occurrence_datetime`
  is not usable: it is filled in after the fact. `expected_expiration_time` is about two weeks late. An event edited later than the decision
  is dropped and counted.
- **Search period.** A bulk edit on 2026-08-17 overwrote the edit time of 3,285 older milestones, so for them nobody can prove
  the start was set in advance. Search is therefore 2026-08-18 to 10-31: 506 events, 348 with a proven start time.
- **Confirm 2026-11-01 to 12-30**: 183 events listed, 153 with a proven start time, before any quote filter.
- These markets are older than Kalshi's archive cutoff and need one request each. Events are fetched in the order of a hash of
  their ticker, so stopping early leaves a random sample. The decision to stop may depend on time only.
- Search may choose one band of {20-50, 20-70, 40-70} cents. Clusters are events.
- **Testability gate.** Share of search events with at least one trade in the widest band x 153. Under 150: "untestable",
  confirm stays sealed and the 0.01 is not spent. With 153 before filters this is the likely outcome, stated now.
- Series with no event scheduled on or after 2026-12-01 (2027 dates included) are called "apparently stopped". They are left out of the
  three primary cells and reported separately. To be generous, the testability gate counts them; if it fails even so, the test is untestable.

## Fill, fee and filters (both tests)

- Headline price = the worse of the closing quote of the decision candle and the worst quote of the next candle. If that is $1 or
  more, we pay $1: a loss is counted in full and a win earns nothing.
- Rejected: decision or next candle missing; an empty side; ask at or below bid; spread above 10c (mentions 6c); quotes identical in
  every candle seen up to the next one.
- No candle that ends less than 60 s before the scheduled close is ever read in family A. The code raises an error if asked to.
- 10 contracts; taker fee 0.07 x C x P x (1 - P), rounded up to the cent; `fee_type` and `fee_multiplier` are read from the series list.
  Prices may be in tenths of a cent.
- Beside every number: (1) headline plus 1c; (2) only trades with at least 10 contracts traded in the next candle; (3) the
  whole order one candle later: closing quote of the next candle and the worst quote of the one after. For the 120 s decision that second candle
  would show the outcome, so the price is the later closing quote plus 1c; (4) a favourable reference, the
  decision candle's closing quote, which nobody can be sure of getting. For A one candle is one minute, for B one hour.
- Markets that did not settle yes or no (void, fair price, tie) are dropped and counted.

## Uncertainty, power and the freeze

- 20,000 resamples of whole Eastern days; also of 15-minute windows (A) and events (B, mentions). The wider bound is quoted.
- **Before outcomes:** at 92c one contract has a standard deviation of 27c. With 4,000 trades in 16 days and three correlated trades per
  independent one, the smallest edge confirm would find with 80% power at 0.01 is about 2.3c. For mentions, 45c, 5 trades per event,
  correlation 0.2 and 150 events: about 7c. The published net estimate is about zero. Both are stated again from search variance.
- **Freeze** a primary only if: lower bound at one-sided 2.5% above zero at the headline price; both date halves positive; no series gives over
  half of the total gain; confirm can detect 2c.
- **Not frozen:** the one-sided 99% upper bound is compared with cost. "closed (no opportunity)" when the upper bound of the chosen cell is
  under 0.5c, otherwise "inconclusive" with the bound stated.
- At most 40 looks, all in `exploration_log.md`. One descriptive grid (series group x time x price band, shrunk toward the pooled mean,
  Benjamini-Hochberg q = 0.10) is allowed and cannot produce candidates.

## Verdict words

"closed (no opportunity)", "untestable", "fails confirm", "inconclusive", "passes confirm (paper scenario, no size)". Passing needs a lower
bound at 0.01 above zero, a mean of at least 0.5c and a positive result one candle later. "Fails confirm" is a mean at or below
zero, or an upper bound under 0.5c. Never "profitable". Confirm is run once.

## Result (2026-12-31; nothing above was changed after the first commit)

20 looks. H-FAV: closed (no opportunity), no version met the freeze rule. H-MENTION: untestable, 78 to 117 confirm events expected. No
freeze file exists. Departures: (0) the end-time limit of the listing is inclusive, so 23 markets closing exactly at 2026-12-15 00:00 Eastern, the first
instant of confirm, were downloaded with the search block; the code excluded them from every row and they were not looked at; (1) one look at two generous prices and one with mention
quotes carried over silent minutes were added after the planned looks; (2) the grid's error was given a binomial floor after a cell without a
loss was flagged; (3) the H-FAV looks were read while mention data was still downloading, unread; the full run repeated them with the same seeds;
(4) mentions stopped at the time limit of 2.5 hours, 132 of 348 events.
