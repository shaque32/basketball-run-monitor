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
| 13 | 2026-12-31 | Post-review corrections: wording of 006, 007, 001r and 002 on the scorecard made weaker where the numbers did not carry it; verdict words and stored results left as they were. Recommend cancelling the 006 accrual look | An audit found claims stronger than their intervals. Details: "Post-review notes" in `docs/SCORECARD.md` |
| 14 | 2026-12-31 | Experiment 009: do Kalshi's in-play totals over- or under-react to a fast or slow start? 0.02 one-sided over at most two candidates, at most 25 looks | The last liquid NBA market family not yet tested against a forecast. The same start can be tested as a price move, which needs far fewer games than outcomes |
| 15 | 2026-12-31 | Close work on 009 with nothing frozen; do not download check or confirm ladders for it | No rule version qualified, a 20-minute trade is bounded below its round-trip cost, and bets held to the end cannot be settled this season |
| 16 | 2026-12-31 | Experiment 010: do price-only rules held to settlement beat fees in markets that settle in bulk? Two primary tests at 0.01 each. The second look of 006 (0.015) is cancelled and the unused 0.01 of 008 is retired to pay for them | The owner asked for any trade that makes money. Markets that settle thousands of times a month can show a small edge that basketball cannot |
| 17 | 2026-12-31 | Close 010 with nothing frozen; leave its December markets unopened | Favourites lose in all nine versions, and too few word-market events remain |
| 18 | 2026-12-31 | Experiment 011: does selling the overpriced longshot with a resting order pay in eight non-coin 15-minute series? 0.01 one-sided over at most two candidates, new budget. Beside it a closing test of the coin lag on ETH, SOL, XRP and BNB, with no candidate and no budget | Longshots there are overpriced by 1c to 2c on the search period and these series charge resting orders no fee. Past trades show which orders would have filled |
| 19 | 2027-01-01 | Close work on 011 with nothing frozen; leave December 16 to 30 unopened. Coin lag closed for a slow taker | Both versions are within luck of zero, and the unseen period could only show an edge of about 3c |
| 20 | 2027-01-01 | Experiment 012: one confirmatory test of 011's C2 (sell the longshot at the ask, back of the queue) on 2026-08-17 to 11-24, never opened before except for traded volumes at 11:00 ET on about ten dates. 0.01 one-sided, new budget; 12 hours of download, no extension. December 16 to 30 stays closed | 011 ended within luck of zero with too few days. Older months give several times the fills. Any verdict but survival ends historical testing of this idea |
| 21 | 2027-01-01 | Close 012 as run: C2 survives as a paper scenario, by +0.04c. Leave December 16 to 30 unopened and report back; nobody acts on it | The pass is narrow and fades to zero by November. The sealed days could show only about 2c, so whether to spend them, or to record new days first, is the owner's decision |
| 22 | 2027-01-01 | Experiment 013: 012's test again on the 19,596 markets that 012 did not download (same days, same rule). 0.01 one-sided, new budget; 12 hours, no extension. Stricter than 012: widest of four errors including 5-day blocks, a taker fee on orders that may have crossed, halves split at a fixed date. Recency is reported apart from the verdict. Closes from November 25 stay closed | An audit found that 012's pass does not survive a wider error and that its decline is clear. The unread half of the window is the only data left that costs no sealed days. Its likeliest outcome is "undecided" |

## Error budgets spent so far

One-sided levels. Each experiment controls its own level only. **The project as a whole does not control one.**

| Experiment | Confirmatory tests | Level allotted | State |
|---|---|---|---|
| 001a forecast | 1 | 0.025 | spent: unsupported |
| 001r-a forecast, corrected | 1 | 0.025 | spent: unsupported, same games as 001a |
| 001r-s price prediction; net profit | 2 | 0.025 each | spent: unsupported twice (the second never traded) |
| 002 confirmation of H1, H2, H3 | 3 | 0.025 in all | allotted, waiting for 40 game days and 300 games |
| 003 the owner's taps | 1 (three looks) | 0.02 | allotted, no taps yet |
| 004 three tracking reads | 3 | 0.025 in all | spent: one unsupported, two inconclusive |
| 005 stars off the floor | 1 | 0.005 | spent: inconclusive |
| 006 locked leader, L1 and L2 | 2 | 0.02 and 0.01 (half of each at the first look) | first look spent (0.015): fails; inconclusive. Second look (0.015) formally cancelled 2026-12-31, decision 16 |
| 007 markets against each other | 0 | 0.02 | not spent: nothing frozen |
| 008 daily high temperatures | 1 | 0.02 | 0.01 spent on C1: fails confirm. The other 0.01 was never used and is retired, decision 16 |
| 009 in-play totals | 0 | 0.02 | not spent: nothing frozen |
| 010 price-only rules held to settlement | 0 | 0.01 each | not spent: nothing frozen (favourites closed, mentions untestable) |
| 011 resting orders on longshots, C1 and C2 | 0 | 0.01 over both | not spent: nothing frozen |
| 012 the C2 order of 011 on older months | 1 | 0.01 | spent: survives as a paper scenario (lower limit +0.04c), repeat needed |
| 013 the same order on the rest of 012's window | 1 | 0.01 | allotted 2027-01-01, before any request |

Twelve confirmatory tests have been run (001 to 006, 008 and 012), each under its own budget. The levels spent add up to 0.165 with 012
and 0.175 once 013 has run (0.155 before 012; an earlier version of this page said 0.145 and left out 008). With everything still allotted (002, 003 and 013) the sum is 0.22; 007, 009, 010 and 011 spent nothing. So if every
idea were worthless, there would still be up to about a one in six chance that one of the tests so far had passed by luck, and up to about one in five by the end. One has passed, narrowly: 012. It and any later pass have to be read with that in mind: it needs a repeat on
new games before anyone acts on it.
