# Experiment 012 protocol: does the resting longshot order of 011 earn more than zero on older, unopened months?

Paper research on historical quotes and trade prints. GET requests only: no key, no orders, no money. Every result is a scenario. One confirmatory test.
Written and committed, with config, code and tests, before any market list, candle or print of the window was fetched.

## What was seen before this was written

- 011's search period (2026-11-25 to 12-14), outcomes included: C2 gave +0.41c [-1.32, +1.81] on 2,605 fills. C2 was the better of two versions there, and the rule was written after
  an adviser had seen that longshots are overpriced in that period.
- **Volume-only probes inside the window:** an adviser asked for the traded volume of markets around 11:00 ET on about ten dates of the window, to see which series existed. Its
  scripts for the shape of the historical endpoints also asked for KXGOLD15M lists around September 1 and candles and prints of one or two KXGOLD15M markets of September 1 and November 10; they print counts, field names,
  stamps and taker sides, no price and no outcome. Nothing else.
- Plumbing was checked on two markets of November 25 that 011 had already opened (below).

## The order: C2 exactly as coded in 011

`runmon/exp011.py` is used unchanged (`quotes`, `runs`, `work`, `simulate`, `summary`, `base_rates`). At every minute boundary with 180 to 780 s left, if YES is offered at 2-10c, or YES is bid at 90-98c
(the NO side is then offered at 2-10c): sell 10 contracts of that longshot at its ask. Arrival 1 s later, life 10 s. Filled only by takers buying it strictly above our price, trade by trade, up to 10
contracts. Not placed if the last print before arrival shows a standing bid at our price. One filled order per market. Held to settlement. Maker fee 0. C1 is not run.

## Markets

- KXGOLD15M, KXWTI15M, KXSILVER15M, KXNATGAS15M, KXCOPPER15M, KXINX15M, KXEURUSD15M, KXUSDJPY15M, pooled, each wherever it exists. Closes on Eastern dates 2026-08-17 to 2026-11-24.
- Close = open time + 900 s, in UTC. Eastern dates only label days. The clocks change on November 1.
- Burn-in: a series that starts inside the window loses its first five dates with markets, decided from lists alone. A series already listed before August 17 loses none.
- **Seal:** the client refuses anything closing at or after 2026-11-25 00:00 ET, and drops such markets from a list on arrival (the historical list ignores time filters and comes newest first). The
  only exceptions are the two plumbing markets. December 16 to 30 is not opened, whatever comes out.
- Counted, not hidden: no candles; void (neither yes nor no; cannot be settled, not requested); closed early (kept, as in 011, with the scheduled close); odd close times (left out, as in 011).

## Download

- Order: inside each (Eastern date, series) cell rank by sha256(ticker), from 0; sort everything by (rank + u)/n, with n the size of the cell and u in [0, 1) from sha256("date|series"). Any prefix is then a
  balanced random sample. The order is saved and its hash committed before the first candle.
- `/historical/markets`; `/markets` for the few that settled after the historical cutoff (November 25 00:00 UTC, which is 19:00 ET on November 24); `/historical/markets/{ticker}/candlesticks`;
  `/historical/trades` for the runs of qualifying minutes, same windows as 011. At most 1 candle request and 2 other requests a second. On a refusal: wait by the remaining-token header plus jitter,
  doubled on each repeat, at most 60 s. The allowance (600 tokens, 200 a second) belongs to our address and is shared.
- Market by market: candles, quotes, prints, one line, fsync. A restart continues where it stopped, with the same deadline.
- **It stops on time alone: 12 hours of wall time from the first candle request, or when complete.** No extension. During the download only counts of requests and markets are looked at.

## Plumbing, done first on KXGOLD15M-26NOV251015-15 and KXEURUSD15M-26NOV251245-30

Historical candles and prints equal the live ones on every field we use (30 candles, 8,347 prints). Historical fields lack the `_dollars` and `_fp` suffixes and are in dollars all the same; the code stops on a
price outside 0 to 1. Taker side is present and agrees with `taker_side`. Stamps carry microseconds. Candle volume equals the prints of its minute in 30 of 30. Fee type `quadratic`, multiplier 1, for all eight series; the
list of fee changes, past ones included, names none of them. Result: `results/plumbing.json`. Tick structure is recorded per market in the lists.

## Inference

011's summary function: net cents per contract filled; resample trading days, and 15-minute windows across series; the wider counts; never narrower than the binomial error. One-sided 0.01, one test.
The budget table carries 012 before the run: 0.155 becomes 0.165. One logged access for the download, one for the single look at the primary.

**Smallest edge that can show** (80% power, one-sided 0.01), scaled from 011's error of 0.60c at 2,605 fills: 2,000 fills 2.2c; 5,000 fills 1.4c; 10,000 fills 1.0c; 15,000 fills 0.8c. In 011, 100 listed markets gave about 37 fills,
so 10,000 fills need about 27,000 markets. **A true edge of the size 011 suggests (0.4c) would most likely not show.** The figure from the realised error is reported with the result.

## Verdict, in this order

1. Under 2,000 fills or under 40 dates with fills: "untestable".
2. Upper 99% bound below +1.0c: "closed: no edge of 1c or more".
3. Lower 99% bound above zero, and estimate at least +0.3c, and estimates above zero at 2 s arrival, under hidden bad fills (a taker selling the longshot at our price or higher also fills us in full) and in both
   date halves: "survives as a paper scenario, needs a repeat on sealed December 16-30 before anyone acts".
4. Otherwise "not shown".

Any verdict but survival ends historical testing of this idea.

## Description only, never changing the verdict

Arrival 0, 2, 3, 5 s; life 30 s; front of the queue; every order filled; by tick structure, series and month; range when one day is left out; loss rate of filled orders against all qualifying quotes; dollars a day at 10 contracts
on the downloaded sample; the figure pooled with 011, labelled as including the days that chose the rule.
