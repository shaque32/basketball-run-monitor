# Decision log

Decisions made by the orchestrator on Arsh's behalf. Newest last.

| # | Date | Decision | Why |
| --- | --- | --- | --- |
| 1 | 2026-12-19 | Do not use NBA.com data. Use the play-by-play Kalshi publishes through its own API (`/live_data/milestone/{id}/game_stats`) | NBA.com terms were read as barring gambling-linked use and the host refused us. Kalshi's feed is the exchange's own data, covers every game this season, and carries per-second timestamps |
| 2 | 2026-12-19 | Trade only the home team's market. Home exposure is YES, Away exposure is NO on the same book | The two team markets are one economic bet. One book avoids counting it twice |
| 3 | 2026-12-19 | Lot of ten contracts as primary, one contract as sensitivity | Agreed in the debate. Fee rounding dominates at one contract |
| 4 | 2026-12-19 | Split experiment 001 into 001a (forecast), 001s (historical price scenario) and 001b (forward paper trial) | Historical order book depth does not exist. Only self-recorded books can support a paper profit claim |
| 5 | 2026-12-19 | Use historical trade prints with taker side as liquidity evidence for scenarios, limited to print size, with "unknown" when no print exists | A print proves a resting order existed at that price and time. Depth is never reconstructed |
| 6 | 2026-12-19 | Historical receipt time is the provider timestamp with zero extra delay, plus a stress grid | Our real lag is unknown until the recorder measures it. Zero delay is stated as favourable |
| 7 | 2026-12-19 | Decide at confirmed possession ends, not provisional ones | Matches the brief. The cost is a few seconds after made baskets, which is logged |
| 8 | 2026-12-19 | Defer video detection, model F, the two-viewer study and line-up strength | No authorized video, no second observer, and the feed has no real-time substitutions for most games |
| 9 | 2026-12-19 | Freeze dates: train from 2026-10-20, development folds from 2026-11-09, sealed period 2026-12-01 to 2026-12-18 | Set before any model was fitted |
| 10 | 2026-12-19 | Keep all exchange data local and git-ignored. Slow the download and use exponential backoff | Kalshi's Developer Agreement limits API data to facilitating a member's own trading and forbids sharing. Flagged to Arsh as an open item |
| 11 | 2026-12-19 | Run experiment 001r as a corrected re-run of 001: label C (window starts at the first possession not yet begun), dataset rebuilt with current code, +1 s play receipt base, two-sided print-match stress beside every headline, unresolved attempts bounded both ways, fills counted in full lots. 001 stays as the historical record | Three reviews found label overlap with visible points, a stale dataset and optimistic print-scenario accounting. The sealed period was already seen once in 001a, so 001r-a is stated as a corrected re-run, capped at inconclusive by its 16 day blocks |
| 12 | 2026-12-19 | Experiment 002: search wider (signals nearer the reads, market reaction to runs, hold-to-settlement and price-extreme designs) with three separate blocks. Explore on 2026-10-20..11-30 with every look in a ledger; at most three frozen candidates; one check on 2026-12-01..12-18, stated as already used; games from 2026-12-19 are the untouched confirmation set with a minimum of 40 game days, 300 eligible games and 100 fills before any verdict | The owner asked to keep working until a winning model is found. A search that wide finds something by chance (565 looks, about 14 false flags expected), so a win only counts if it holds on days the search never saw |
