# Resting orders: what past trades say about waiting instead of taking (adviser measurement)

A descriptive measurement, not a registered experiment: no hypothesis was frozen, no error budget was spent, 1,510
intervals were printed, and nothing here is a result a trade could rest on. Explore games only (2026-10-20 to 2026-12-18): 204 games on 30 game
days with home-market prints on disk, 4,603,916 prints. Re-run and matched on 2026-12-31.

Every trade had someone waiting on the other side. The scripts mark that waiting side against the market's mid price
60 seconds to 30 minutes later, and simulate one 55-second order a minute at the best quote.

| Case (joining the best quote) | Before the tip | In the game |
|---|---|---|
| Orders **certain** to have filled (a later trade went past the price), 1 to 5 minutes later | about -0.7c a contract | about -1.5c to -1.4c |
| Any trade at the price counts as a fill (front of the queue), 1 to 5 minutes later | +0.12c to +0.13c | -0.19c to -0.16c |
| Before the tip, one order placed 5, 15 or 25 minutes ahead, marked at the tip | front +0.12c [+0.11, +0.13]; behind 500 contracts +0.02c; behind 10,000 -0.19c; last -0.65c | n/a |

- The real answer lies between the two rows and depends on the place in the queue, which past trades do not show.
- The maker fee used is 0.0175 x P x (1 - P) per contract. **It is not verified** against Kalshi's fee schedule.
- The mark is a one-minute quote. Being marked at the mid is not the same as getting out there: selling costs more.
- Held to the end instead, the front of the queue shows +0.47c [+0.01, +0.93] before the tip. It is one of many
  intervals looked at and barely clears zero, so it is not evidence.

To re-run from the repository root (needs `data/raw/kalshi`; writes about 850 MB to `$RESTING_WORK`, default
`/tmp/resting_orders`): `load.py`, `prep.py`, then `tab.py` (prints), `tab2.py` (one order a minute), `q.py`
(pregame, by place in the queue). No data and no keys are stored here.
