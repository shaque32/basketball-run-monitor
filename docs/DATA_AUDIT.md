# Data audit: Kalshi KXNBAGAME exchange data and play-by-play

Verified on 2026-12-19. Private, non-commercial research; read-only market data and local paper trading; no orders are ever placed.
Evidence is a URL, a file path, or a script output reproduced below. "NOT VERIFIED" marks anything I could not confirm.
Scope of data: 410 finished games, 2026-10-20 to 2026-12-01 (`data/raw/kalshi/KXNBAGAME-*`), 76 of which have trades CSVs at the time of the audit (the backfill is still running). About 20 live API calls were made.

## 0. Read this first: terms of use (decision-relevant)

The Kalshi Developer Agreement v1.1 (https://assets.kalshi.com/Kalshi-Developer-Agreement.pdf, linked from https://kalshi.com/developer-agreement and from https://docs.kalshi.com/welcome/index.md: "By continuing to use or access Kalshi's API, you are agreeing to be bound to our Developer Agreement") says:

- Section 3: "Use of Kalshi APIs is expressly limited to facilitating a members own trading on the Exchange; all other usages are disallowed and may result in account suspension."
- Section 3.1 prohibits "Collecting, caching, aggregating, or storing data or content accessed via the API except for purposes of facilitating your own trading on Kalshi. You may not share such data or content with third parties in any manner without prior written authorization from Kalshi."
- Section 3.5 prohibits access "for purposes of monitoring the availability, performance, or functionality of any of Kalshi's services or for any other benchmarking or competitive purposes."
- Section 4.1.1: users "must be a Member of Kalshi's Exchange".
- Section 4.3 requires exponential backoff on 429; section 5 lets Kalshi set limits without notice and cut access; section 4.4 gives Kalshi audit rights.

Reading: bulk download and local storage of several hundred games of trades, candles and play-by-play for research, with no trading by the owner, is not clearly inside "facilitating your own trading". This is a legal and terms question, not a technical one. I did not resolve it. Options for the owner: get written consent from Kalshi, confirm whether the owner is a Member and counts paper-trading preparation as "own trading", or reduce storage to what is needed. Until decided, keep `data/` git-ignored and never share it (this is already the project rule).

The separate Kalshi Data Terms of Use (https://kalshi-public-docs.s3.amazonaws.com/kalshi-data-terms-of-service.pdf, 3 pages, no version date printed) covers the website, not the API, but is stricter: personal non-commercial use only; "Non-commercial use does not include ... the development of any software program, including ... training a machine learning or artificial intelligence system" or "providing archived or cached data sets ... to another person"; prohibits scraping, systematic compilation into databases, text and data mining, and any use "for any machine learning and/or artificial intelligence". Whether this applies to API data is unclear (it speaks of "the Website"); a forecasting model trained on the play-by-play would be the sensitive case under the literal wording. NOT VERIFIED: whether Kalshi treats API data under these terms.

## 1. Source inventory

Base URLs `https://external-api.kalshi.com/trade-api/v2` and `https://api.elections.kalshi.com/trade-api/v2` (docs openapi servers, https://docs.kalshi.com/api-reference/live-data/get-game-stats.md). All rows below were fetched unauthenticated.

| Source / endpoint | Coverage | Timestamps (source vs receipt) | Precision | Auth / cost | Historical | Revisions | Missing |
|---|---|---|---|---|---|---|---|
| `GET /series/KXNBAGAME` | series metadata, fee_type, contract URLs | `last_updated_ts` 2026-12-15 (Kalshi) | n/a | none, free | current only | overwritten in place | fee coefficients not exposed (only `fee_type`, `fee_multiplier`) |
| `GET /events/{t}` (+nested markets) / `GET /markets` | 410 events, 820 markets, all `finalized` | `open_time`, `close_time`, `settlement_ts`, `updated_time` (Kalshi, microseconds) | prices 4 dp strings, sizes 2 dp | none | settled markets before `market_settled_ts` move to `/historical/markets` (below) | final state only; no status history | status transitions not recorded; cached several seconds |
| `GET /markets/{t}/orderbook` | live full depth, bids only | none in body; receipt time is ours | price 0.0100 steps, size 2 dp | none | none (current only) | n/a | no sequence number, no exchange timestamp |
| `GET /markets/trades` | public prints | `created_time` microsecond (Kalshi match time) | 6 dp fractional seconds, size 2 dp | none | before 2026-10-21 via `/historical/trades` | none seen | no quotes at print time; downloaded CSV drops `trade_id`, `no_price_dollars`, `taker_side` |
| `GET /series/{s}/markets/{t}/candlesticks` | 1/60/1440 min | `end_period_ts` seconds | 4 dp | none | pre-cutoff via `/historical/markets/{t}/candlesticks` | last candles "a few seconds behind" (docs) | no depth; zero-volume minutes have null `price` |
| `GET /milestones`, `/live_data/milestone/{id}` | one milestone per game, 410/410 | `last_event_created_ts`, `score_last_updated_ts`, `last_updated_ts` (unix s) | 1 s | none | finished games available back to at least 2026-10-20 (our earliest) | final state | `live_data_delayed` absent in 26 of 410 |
| `GET /live_data/milestone/{id}/game_stats` | play-by-play, 410/410 non-empty | per-event `wall_clock` (unix s) | 1 s | none | back to 2026-10-20 | not observed (single snapshot; replay of revisions NOT VERIFIED) | see section 5 |
| `GET /historical/cutoff` | partition dates | n/a | n/a | none | n/a | moves forward | n/a |
| WebSocket `wss://` | sequenced depth, ticker, trades | exchange timestamps | n/a | API key required | none | n/a | not available to us |
| NBA.com / cdn.nba.com | not used | n/a | n/a | HTTP 403 from here | n/a | n/a | project decision: not used |

Evidence: raw files under `data/raw/kalshi/<EVENT>/`; calls in section 3, 4, 8; docs https://docs.kalshi.com/getting_started/historical_data.md, https://docs.kalshi.com/api-reference/market/get-market-candlesticks.md, https://docs.kalshi.com/getting_started/quick_start_market_data.md ("Data Freshness": market responses "can lag the exchange by several seconds").

`GET /historical/cutoff` on 2026-12-19: `market_settled_ts` 2026-10-21T00:00:00Z, `trades_created_ts` 2026-10-21T00:00:00Z, `orders_updated_ts` 2026-12-04, `market_positions_last_updated_ts` 2026-10-21. The cutoffs advance ("regularly updated", historical_data.md), so every game will eventually need `/historical/*` (already on the client allow list). Our oldest games (2026-10-20) predate the cutoff.

## 2. Contract audit (KXNBAGAME)

Documents read in full: contract terms https://assets.kalshi.com/contract_terms/BASKETBALLGAMEWIN.pdf (4 pp, Appendix A and B) and product certification https://assets.kalshi.com/regulatory/product-certifications/BASKETBALLGAMEWIN.pdf (14 pp, CFTC Rule 40.2(a) filing dated June 23, 2026; Appendices C to E confidential and not public).

- Wording: "Will <team> win <time period> of <basketball game>?" Payout: "<team> records a strictly greater number of points than the opposing team during <time period>". Where the time period is unspecified it "shall be understood to refer to the sum of regulation time and any officially designated overtime periods". So overtime counts for the game-winner contract; the same text says a quarter or half does not include overtime unless stated. In our data 16 games went to overtime (17 overtime periods) and settled on the final score, consistent with this (`live_data.winner` equals the Yes market in 410 of 410 games).
- Team direction (data): each event has exactly 2 markets (410 of 410); `custom_strike.basketball_team` is the team id; the market whose team id equals `live_data.winner` has `result = yes`, the other `no` (820 of 820 consistent). Title "Atlanta wins" for ticker suffix `-ATL`. `mutually_exclusive: true` on the event. Ticker `KXNBAGAME-26DEC01ATLMIA` is AWAY then HOME (ATL at MIA); the home team id is `milestone.details.home_team_id`.
- The two team markets are the same economic bet: Yes on one team is No on the other (there is no tie in an NBA game; terms give $0.50/$0.50 only for a tie when no "Tie" strike exists). They are not independent, must not be counted as two opportunities, and the project already designates the home market as primary.
- Game date semantics: terms say "All times are interpreted in Eastern Time (ET)". The ticker date equals the ET date of the scheduled tip in 410 of 410 games and the UTC date in only 75 of 410. `rules_primary` says "originally scheduled for Dec 1, 2026".
- Postponement/cancellation: terms: a game cancelled before start and not rescheduled to commence within 48 hours resolves "to the last fair price as determined by the Exchange in its sole discretion"; a delay that re-commences within 48 hours keeps markets open; a game suspended/abandoned after the start settles on the official record only if 48 minutes (NBA) were played or the league declared the outcome official, otherwise last fair price; pre-start forfeit gives fair price, post-start forfeit follows the league; if results data is unavailable, Kalshi may wait 48 hours then use fair price. Data: `latest_expiration_time` is start plus about 48 h (47 to 49.5 h). No such event occurs in our 410 games (all finalized yes/no), so fair-price settlement has never been observed. Last-fair-price outcomes are not 0 or 1 and must be treated as an unresolved bound in paper P&L.
- Settlement source: terms: "in hierarchical order, the league or association governing <basketball game>, ESPN, The Associated Press, Reuters, Fox Sports, and the official broadcast partner"; official record includes "official final result and/or official box score and/or play-by-play"; corrections after Expiration are ignored. The series object lists only two: "the Governing League" (nba.com) and ESPN.
- Timing: terms say Expiration time 10:00 AM ET, Settlement Date "no later than the day after the Expiration Date", latest expiration one week after the game. Data differs (section 10): `early_close_condition` is "This market will close and expire after a winner is declared", `settlement_timer_seconds` is 45 for all 820 markets, and `settlement_ts` is a median 107 s after `close_time` (range 49 to 304 s).
- Status transitions seen: only the final state `finalized` survives in event.json (820 of 820), with `result` yes/no and `settlement_value_dollars` 0.0000 or 1.0000. The active to closed to finalized path is documented by field names (`status`, `close_time`, `settlement_ts`) but the intermediate states and times are NOT VERIFIED historically; the live market in the sample call was `active`. Open to tip: markets open a median 96 h before tip (range 66 to 1474 h).
- Quantity/tick: Minimum Tick $0.01; `price_ranges` 0.0000 to 1.0000 step 0.0100, `price_level_structure: linear_cent`; certification: price bands "at least $0.01 and at most $0.99", $1 notional. Fractional contracts: `count_fp` and `*_fp` strings with 2 decimals; 70% of historical prints have non-integer size and 5.6% are below 1 contract. Position Accountability Level $25,000 per strike per Member (an accountability level, not a hard limit). Trading "available at all times outside of any maintenance windows" (Rule 5.16).
- Trading prohibitions (Appendix B): players, coaches, officials, league and team employees, owners, and persons with material non-public information; under 18 not permitted.
- Wording differences: the certification text says the Underlying is reflected in "the first official final result", the contract terms PDF drops "first". Immaterial for us.

Fixture: `tests/fixtures/kalshi_samples/event_market_finalized.json`.

## 3. Fee audit

- Series: `fee_type: quadratic_with_maker_fees`, `fee_multiplier: 1` (GET /series/KXNBAGAME, 2026-12-19). `GET /series/fee_changes?series_ticker=KXNBAGAME&show_historical=true` returned `{"series_fee_change_arr": []}`: no scheduled or past changes. Caveat: the doc says only that it returns changes ordered by time; an empty list is not proof the multiplier never changed before the endpoint's history. NOT VERIFIED for history before 2026-10-20.
- Fee schedule PDF https://kalshi.com/docs/kalshi-fee-schedule.pdf: NOT VERIFIED. Three plain `curl` attempts returned HTTP 429 with an HTML page (kalshi.com blocks this environment); I did not work around it. So the schedule's version and effective date (the code comment says 2026-07-07) and the maker coefficient 0.0175 are NOT VERIFIED from the primary document.
- Taker formula: indirectly verified. The Kalshi Fee Rounding page (https://docs.kalshi.com/getting_started/fee_rounding.md) gives a worked example with model fee $0.00363825 for signed revenue -$0.055; that equals exactly `0.07 * 1 * 0.055 * 0.945` (1 contract at $0.055). So taker = 0.07 x C x P x (1-P) holds. The docs state no settlement fee; neither contract terms nor series mention one. "Settlement fee none" is therefore only absence of evidence.
- Rounding rules (fee_rounding.md): trade fee = ceil to $0.000001; balance aligned to $0.0001 (direct member) or $0.01 (non-direct); rounding fee goes to a per-order accumulator, rebated in grid steps, net fee never below zero; accumulator spans taker and maker fills of one order.
- Reproduction with `runmon.fees.KalshiTakerFee` (the doc example, non-direct grid): `model_fee_micro(550, 100)` = 3639; `fill(buy, 550, 100)` gives trade_fee 3639, rounding_fee 1361, rebate 0, net_fee 5000 micro-dollars, cash change -$0.060000. This matches the doc ("trade fee plus rounding fee is exactly $0.005", balance -$0.06).
- Round-trip taker cost for 10 contracts, buy then sell at the same price (zero price move), both legs taker, from `KalshiTakerFee(grid_micro=...)`, cents per contract:

| Price | Model fee per leg (10 ct) | Direct member ($0.0001): net per leg, round trip | Non-direct ($0.01): round trip |
|---|---|---|---|
| 20c | $0.1120 | $0.1120; **2.24c** | $0.2400; 2.40c |
| 35c | $0.15925 | $0.1593; **3.19c** (3.186) | $0.3200; 3.20c |
| 50c | $0.1750 | $0.1750; **3.50c** | $0.3600; 3.60c |
| 65c | $0.15925 | $0.1593; **3.19c** | $0.3200; 3.20c |
| 80c | $0.1120 | $0.1120; **2.24c** | $0.2400; 2.40c |

Holding to settlement pays one fee leg (half of the figures above). Which grid applies to the owner is NOT VERIFIED (the owner may not have an account). Maker fees are not modelled by the repo; the series type implies maker fees exist.

## 4. Order book convention

Sample: `GET /markets/KXNBAGAME-26DEC20SASNOP-SAS/orderbook` on 2026-12-19, saved trimmed (6 best levels per side) to `tests/fixtures/kalshi_samples/orderbook.json`.

- Shape: `{"orderbook_fp": {"yes_dollars": [[price, size], ...], "no_dollars": [[price, size], ...]}}`, strings; levels ascending by price, best bid LAST (confirmed: yes best `["0.7800","318.00"]`, no best `["0.2000","1384.45"]`). No timestamp and no sequence number in the body.
- Bids only. YES ask = 1 - best NO bid = 0.80; the sibling `GET /markets` row showed `yes_bid 0.78`, `yes_ask 0.80`, `no_bid 0.20`, `no_ask 0.22`: consistent.
- `runmon.adapters.kalshi_norm.normalize_book` output: `yes_bids [[7800,31800],[7700,50553],[7600,26300],[7500,833],[7400,17500],[7200,5800]]`, `yes_asks [[8000,138445],[8100,242500],[8200,335555],[8300,172353],[8400,14000],[8500,10900]]` (pips of $0.0001; sizes in centi-contracts, so 318.00 contracts = 31800).
- Sizes are fractional (2 dp: 505.53, 1384.45, 8.33). Depth: the unauthenticated call returned the full book (61 YES levels, 20 NO levels; total about 412k YES and 365k NO contracts, including 329,902 contracts at $0.01), no depth parameter used, no truncation seen.
- Size mismatch between sources: the cached `/markets` row said `yes_ask_size_fp` 1305.45 while the book said 1384.45 at the same price; consistent with the documented several-second market cache. Treat `/markets` quotes as stale relative to `/orderbook`. REST books have no sequence, so they cannot be stitched into a replay.

## 5. Play-by-play audit (410 games; script outputs on 2026-12-19)

- Providers (`live_data.details.provider`): txodds 396, statsperform 14. play_id prefix counts agree: 158,707 txodds events, 6,657 statsperform events. The 14 statsperform games are KXNBAGAME-26OCT20BOSDET and 13 games from 26NOV23 to 26NOV25: not "a few early ones"; they are a cluster of 13 games on three days plus the first game, and txodds covers 26OCT20 to 26DEC01 otherwise. 410 of 410 games have non-empty pbp and `status closed / widget_status finished`.
- Fields per event: `play_id, sequence, type ("basketball_play"), event_type, clock ("M:SS"), description, attribution (team id or ""), possession (team id), home_points, away_points, wall_clock`; statsperform events add `wall_clock_source: "first_seen"` (6,657 events). Period object: `period_number, period_type, events`, plus `overtime_number` (17 periods) and optionally `rotations` (120 periods in 30 games, all txodds; line-ups by clock with full player names for `home`/`away`, 5 each). Rotation presence rate: 30 of 410 games (7%), 30 of 396 txodds games (7.6%).
- Period counts: 4 periods 392, 5 periods 15, 6 periods 1, 1 period 2. Events per game: mean 403, min 8, max 512; about 195 possessions per game from `reduce_possessions`.
- event_type vocabulary (all providers, 165,364 events): rebound 39,489; twopointmade 22,044; threepointmiss 19,916; twopointmiss 17,672; freethrowmade 15,299; turnover 11,948; threepointmade 10,889; shootingfoul 8,206; personalfoul 7,531; officialtimeout 4,384; freethrowmiss 4,340; offensivefoul 1,573; lineupchange 760; technicalfoul 494; opentip 424; teamtimeout 154; flagrantone 94; endperiod 56; startperiod 56; heave 10; jumpball 9; kickball 9; delay 7. Note: no `flagranttwo`, `review` or `challenge` occurs although `ETYPE_MAP` maps them.
- What is missing:
  - No shot coordinates in either provider (no x/y/location keys in any of 165,364 events). Statsperform descriptions include shot distance ("misses a 3-point jump shot from 27 feet out", 1,715 events, all statsperform); txodds descriptions carry no distance.
  - Substitutions: `lineupchange` occurs only in statsperform (760 events); txodds has 0. Txodds has no `startperiod` or `endperiod` events (all 56 each are statsperform) and no `heave`. Txodds line-ups come only through `rotations` in 7.6% of games.
  - Txodds `opentip` appears 411 times (about once per game), so period starts for periods 2+ are not marked and must be inferred from the clock.
- Order inside a period: events are listed newest first (sequence descending) in 1,642 of 1,651 period objects; 9 are mixed. Always sort by `(period, sequence)`. No duplicate sequences in any game.
- `wall_clock` semantics:
  - Granularity 1 second (integers); 5.0% of consecutive events (by sequence) share a second.
  - Not strictly monotone in sequence: 16 of 410 games have at least one decrease (23 decreases in 164,954 steps, down to -154 s).
  - It is the same clock as `live_data.last_event_created_ts`: the maximum event `wall_clock` equals it in 98.8% of games (txodds: 0 difference in all but a few, min -103 s; statsperform: 0 in all 14). It differs from `score_last_updated_ts` (median 23 s apart, range -815 to +700 s), which should not be used as the event time.
  - For statsperform the field is labelled `first_seen`: that is Kalshi's receipt time, not the game event time. For txodds there is no label. NOT VERIFIED whether txodds `wall_clock` is the provider's event time or Kalshi's ingest time.
  - Behavioural evidence it tracks real time rather than batch publication: consecutive events with the same game clock are a median 17 s apart (free-throw and dead-ball sequences, n=18,136); events 1 to 3 game-seconds apart are a median 1 s apart in wall time (n=43,428). The first event is a median 11 min after scheduled tip and the last 151 min after.
- Data gaps: 2 txodds games are truncated to the 4th period only: KXNBAGAME-26NOV25SACGSW (8 events) and KXNBAGAME-26NOV25SASPOR (57 events); their first event already shows score 123-105 and 104-100. 4 games have score-continuity violations (running score change does not match the scoring play): 26NOV11BKNNOP (2), 26NOV25SACGSW, 26NOV25SASPOR, 26OCT20OKCSAS (1 each). Candles: 4 of 820 markets have an empty file with `"error": "HTTP Error 404: Not Found"` (26NOV30WASCHA-CHA, 26DEC04SASDAL-DAL, 26OCT25MEMSAC-MEM, 26OCT28CHADET-CHA).
- Final score reconciliation: `normalize_game_stats` then `reduce_possessions`: 410 of 410 games reconcile (`red.reconciles()`, no unassigned points, no warnings, possession points sum equals `live_data` home/away points). This is weaker than it looks: the two truncated games also reconcile because the reducer absorbs the starting score. The honest clean count is 406 of 410 (excluding the 2 truncated and the 2 other games with continuity violations; the BKNNOP and OKCSAS violations are single-play score mismatches I did not inspect further). The last play's running score equals live final score in 410 of 410.

Fixtures: `tests/fixtures/kalshi_samples/game_stats_txodds.json` (12 events), `game_stats_statsperform.json` (8 events), `live_data.json`. Player names in descriptions are public athlete names as the API returns them; no rotation sample is stored because rotations carry full names.

## 6. Trades and candles audit

Trades (76 CSVs, all the home-team market, 75 txodds games and 1 statsperform; 1,328,875 prints; script outputs):
- Columns of our CSV: `created_time, yes_price_dollars, count_fp, taker_outcome_side, is_block_trade`. The live API row also has `trade_id, no_price_dollars, taker_book_side, taker_side` (fixture `trades.json`). Files are in mixed order (46 mixed, 30 ascending): sort by time before use; ties keep arrival order, and 35% of consecutive prints share an identical timestamp (one taker order sweeping several resting orders).
- Timestamp precision: microseconds (91% show 6 fractional digits; trailing zeros are trimmed in the string). Prints per game: median 12,409 (min 2,125, max 77,988). Prints per minute during play (first to last pbp event): median 79.6, range 12.6 to 456. Taker side: 75% yes, 25% no. Block trades: 0 of 1,328,875 (`is_block_trade`). Size: median 28.4 contracts, p90 300, p99 2,318, max 287,347; minimum 0.01.
- Trading continues before and after play: median first print is 41 min before the first pbp event and the last print about 1.7 min after the last pbp event.

Candles (820 market files; 74,332 candles): fields `end_period_ts, price{open,high,low,close,mean,previous}_dollars, yes_bid{open,high,low,close}_dollars, yes_ask{...}, volume_fp, open_interest_fp`; 60 s apart; the window starts 30 min before scheduled tip and ends 0.1 to 2.0 min after `close_time`; median 184 candles. 669 zero-volume candles have null price fields. Candle volume equals summed trade volume (ratio 1.000 to 1.003, 15 games checked) and candle `price.close` equals the last print of the minute in 98 to 100% of minutes. Bid/ask in candles are minute OHLC of the quote, with no size and no sequence.

What each tier can and cannot support:

| Tier | Needs | Supports | Our datasets |
|---|---|---|---|
| 1 | play-by-play alone | basketball forecast quality (calibration, possession/run labels); no market claims | Reached: 410 games, 406 clean |
| 2 | candles or trade prints | coarse price behaviour at the available resolution (1-minute candles; trade prints to microseconds) | Reached: 820 candle files (816 usable), 76 trades CSVs and growing |
| 3 | timestamped two-sided quotes with uncertain size or receipt delay | conditional scenarios with explicit fill and timing assumptions | Only partially: candle yes_bid/yes_ask OHLC are two-sided quotes per minute, but no size, no receipt delay; prints give no quote |
| 4 | sequenced depth, market status, aligned feed receipts, fee history | conservative execution replay with uncertainty | Not reached: no historical depth (docs and our data), no status history, no feed receipt times for pbp (`wall_clock` is not our receipt time), fee history only an empty change list |
| 5 | frozen forward predictions and contemporaneously recorded books | prospective paper evidence, fill risk still present | Not reached yet; reachable going forward by recording REST books (about 1 s cache, no sequence) or, with an API key, WebSocket sequenced depth |

Conclusion: historical data reaches tier 1 for play-by-play and tier 2 for prices (tier 3 only at minute resolution without sizes). Any execution claim needs tier 5 data we have to record ourselves.

## 7. First descriptive lead-lag measurement (descriptive only, not an execution claim)

Method: the first 40 txodds games with trades CSVs (KXNBAGAME-26OCT20OKCSAS to 26OCT26CHIBOS), home-team market only. Event time T = `wall_clock` of each made field goal (twopointmade or threepointmade; 3,254 events with a prior and later trade in every window). p(t) = yes_price (cents) of the last print at or before t. Sign = +1 if the scoring team is home (`attribution` equals home team id), -1 if away, so a favourable move is positive. Script: `/tmp/aud/scripts/leadlag.py` (not in the repo).

| Window | Median absolute change (cents) | Share of events with any change |
|---|---|---|
| T-10 to T-5 | 0 | 40% |
| T-5 to T | 1 | 61% |
| T to T+5 | 1 | 60% |
| T+5 to T+10 | 0 | 37% |

Mean signed move from T-30 (cents): T-20 -0.07, T-10 -0.29, T-5 -0.09, T 1.16, T+5 2.05, T+10 2.13, T+30 2.32. Share of the signed [T-30, T+30] move that occurred before T: 50.1% in aggregate (sum of pre-T moves over sum of total moves); per-event median 0.50 among 1,994 events with total move at least 2c, and 56% of those events had at least half the move before T. Finer view (cumulative fraction of the mean signed move over T-10 to T+10): 8% by T-5, 21% by T-2, 35% by T-1, 60% at T, 79% at T+1, 92% at T+3, 100% by T+7.
Robustness: made threes only (1,009 events): 3.2c total, aggregate share before T 0.50. Isolated baskets (no other made shot or free throw within 30 s; 994 events): 3.7c total, share before T 0.54. Made free throws (1,639 events): median change 0 in all windows, mean move 1.07c, share before T 0.57 (noisy). Placebo (same events shifted by 40 to 120 s): median change 0 in all windows and mean signed move about 0 (-0.03c at T+30), so the pattern is tied to the basket times.

Reading: the price response is centred within about one second of the play-by-play `wall_clock`, with roughly a third of the response in the second before T and a fifth before T-2. There is no sign of a large systematic lead (such as a 5 to 10 s lead) in these data: the move from T-30 to T-5 is about zero. A few seconds' lead is not excluded: the feed time has 1 s resolution, `wall_clock` may be a publish or ingest time, and the last print is a stale proxy for the price. It cannot say whether the market moves because the play happened (TV, venue) or because the same data feed moved. It says nothing about fills or net edge: average move per basket is 2.4c against a 3.5c round-trip taker fee at 50c.

## 8. Rate limits and access

- Measured (this IP, backfill running): 12 requests to `/exchange/status` at about 4 per second, all HTTP 200, no 429; responses carry `Cache-Control: public, max-age=1` and no `X-RateLimit-*` headers (docs: publicly cacheable responses carry none). Elsewhere about 20 calls with `KalshiRest(per_second=1)`: 0 429. The brief reports 429s are common during the backfill; I did not reproduce them. Unauthenticated limits are not published: "Unauthenticated public requests are subject to separate limits. Authenticate requests where supported and back off on 429." (https://docs.kalshi.com/getting_started/rate_limits.md). 429 has no `Retry-After`; no cooldown; use exponential backoff.
- Documented tiers (authenticated, same page): Basic read 200 tokens/s, most requests cost 10 tokens (so about 20 reads/s), Advanced 300, Expert 600, Premier 1,200, Paragon 2,400, Prime 4,800, Prestige 12,000. Basic: complete signup. Advanced requires an API-created order, so is not available to a read-only user. Public endpoints charge the IP budget first.
- WebSocket: authentication required, confirmed: "Authentication is required to establish the connection; include API key headers during the WebSocket handshake. Some channels carry only public market data, but the connection itself still requires authentication" (https://docs.kalshi.com/websockets/websocket-connection.md). Max concurrent connections 200 on Basic to Expert.
- What a key adds: WebSocket orderbook updates (sequenced deltas, https://docs.kalshi.com/websockets/orderbook-updates.md), ticker and public trades channels, lifecycle messages (market state changes), and token-based limits instead of IP-based. A key created without `scopes` gets `read` (https://docs.kalshi.com/getting_started/api_keys.md); creating it needs an account, so the owner must do it, and the Developer Agreement (section 0) requires membership. NOT VERIFIED: that a read-only key is free (the docs imply but do not state a fee) and what account verification the key requires.

## 9. Terms and retention

Found by following https://docs.kalshi.com/welcome/index.md to https://kalshi.com/developer-agreement (the page itself is only navigation; HTTP 429 to plain curl, read through a fetch tool) and its two PDFs. Summary is in section 0. Not found: any statement that permits caching for research; the docs index (https://docs.kalshi.com/llms.txt, 330 lines) has no terms page other than the glossary. The Rulebook and Member Agreement were not read (NOT VERIFIED; attempts to guess PDF URLs returned 404).

Project handling: raw exchange data stays in the git-ignored `data/` directory, is never committed or redistributed; only tiny trimmed samples (each under 6 KB, listed below) live in `tests/fixtures/kalshi_samples/` as test fixtures; no personal data (player names appear only as the API publishes them in descriptions). The audit says this handling is necessary but not sufficient under Developer Agreement 3.1 until the owner resolves the question in section 0.

Fixtures: `orderbook.json`, `trades.json`, `candles_1min.json`, `event_market_finalized.json`, `live_data.json`, `game_stats_txodds.json`, `game_stats_statsperform.json`.

## 10. Differences between documentation and data

1. Statsperform games: brief said "a few early ones"; actual 14 (1 on 26OCT20, 13 on 26NOV23 to 26NOV25).
2. Terms: Expiration 10:00 AM ET and settlement up to the next day; data: `close_time` shortly after the last pbp event (median 102 s after the last event, but from -898 s to +2,685 s), `settlement_ts` a median 107 s after close, `settlement_timer_seconds` 45, `early_close_condition` "close and expire after a winner is declared".
3. Certification wording says "first official final result"; terms PDF omits "first".
4. Series lists 2 settlement sources; terms list 6 in hierarchy.
5. `occurrence_datetime` is not the tip: it is about 3 h after scheduled tip (2.0 to 4.5 h) and equals `expected_expiration_time` in all but a few games; the tip is milestone `start_date`.
6. `/markets` cache vs `/orderbook`: ask size 1305.45 vs 1384.45 at the same moment.
7. Orderbook docs example and data agree on ascending order with best last; the docs do not state this explicitly, so code must not assume the opposite.
8. Trades: docs rows carry `trade_id`, `no_price_dollars`, `taker_side`; our CSVs keep only 5 columns and are in mixed order.
9. game_stats docs describe no ordering; data are newest first inside each period (1,642 of 1,651).
10. Txodds lacks substitutions, period start/end events and shot distance that statsperform has; rotations only in 30 games.
11. `live_data_delayed` missing in 26 of 410 (docs warn some feeds never set it); it is never true in the rest.
12. Candles: 4 markets return HTTP 404 (empty files); zero-volume minutes have null price fields.
13. Historical cutoff: `trades_created_ts` is 2026-10-21 yet games from 26OCT20 are downloadable; where the oldest ones came from (live or historical endpoints) is NOT VERIFIED.
14. `wall_clock` is a receipt time (`first_seen`) for statsperform but unlabelled for txodds.

## 11. Reference notes (general knowledge, not read from the papers: web access to the papers was not attempted, so wording and bibliographic details are NOT VERIFIED)

Schilling, "Is Basketball a Game of Runs?" (Chance, 2012 from memory): measures the longest streaks of unanswered points in real games and compares them with what chance alone (independent scoring with the same rates) would produce, to test whether streakiness exceeds chance. This project differs: it does not test for streakiness against a null; it defines a conditional label (the margin change over the next eight possessions given the current state, with a swing threshold) and asks whether a forecast and market price that condition on state predict it, so a "run" is an outcome to forecast, not a statistic to explain.

Cervone, D'Amour, Bornn, Goldsberry, "A Multiresolution Stochastic Process Model for Predicting Basketball Possession Outcomes" (JASA, 2016 from memory): builds an expected possession value (EPV), the expected points of the current possession given the continuous positions of all ten players and the ball from optical tracking, at macro (decisions) and micro (movement) resolution. Play-by-play event summaries record only discrete outcomes (shot, rebound, turnover, foul) after they happen, so they cannot see player openness, spacing, or who has the ball between events; this project's play-by-play state is therefore a coarse summary, and any edge from possession-level detail is out of reach of this data.

## 12. What remains unverified

- Kalshi fee schedule PDF (version, effective date, maker coefficient 0.0175): kalshi.com returned 429.
- Whether the Developer Agreement and Data Terms permit this project's storage; Rulebook and Member Agreement not read.
- Whether txodds `wall_clock` is event time or ingest time; whether play-by-play events are revised or deleted after first publication (only one snapshot per game exists).
- Intermediate market status transitions (active, closed, finalized) and their times; behaviour on postponement, suspension or fair-price settlement (never observed in 410 games).
- Direct vs non-direct member status for rounding.
- The exact unauthenticated rate limit; whether 429s recur at the backfill's request rate.
- Fee history before 2026-10-20; whether the maker fee applies as 0.0175 x C x P x (1-P).
- Where the oldest games (before the 2026-10-21 cutoff) were fetched from.
- Whether a read-only API key has any cost or verification requirement.
- The Schilling and Cervone et al. summaries (general knowledge).
- Inspection of the 2 non-truncated continuity-violation games (26NOV11BKNNOP, 26OCT20OKCSAS).
- Lead-lag: single-market last-print proxy, 40 games, 1 s time resolution; no quote-based or statsperform comparison.

## 13. Added 2026-12-31 for experiment 007: Kalshi ladders and Polymarket

| Source / endpoint | Coverage | Timestamps | Precision | Auth / cost | Historical | Missing |
|---|---|---|---|---|---|---|
| Kalshi series `KXNBASPREAD`, `KXNBATOTAL` | about 33 spread and 29 total strikes per game; earliest market created 2026-10-16 (for 26OCT20BOSDET). Earlier seasons not checked | as KXNBAGAME | cents | same fee type and multiplier (1) as KXNBAGAME | yes | strikes are added during play around the running score, so filter on `created_time` before choosing any. Totals include overtime: all 7,347 total strikes of 241 explore games settled on the final score, and in 5 overtime games all 54 strikes between the regulation and the final score settled yes (experiment 009; contract text not read) |
| Kalshi `GET /markets/candlesticks` (batch, up to 100 tickers, 10,000 periods) | markets settled after the cutoff | `end_period_ts` | 4 dp | 50 tokens however many tickers | no | minutes with no quote change are left out: carry forward (211 gaps, 0 mismatches in one file); no size |
| Kalshi `GET /historical/markets`, `/historical/markets/{t}/candlesticks`, `/historical/trades` | markets settled before the cutoff, 2026-11-25 on this date | same | fields without the `_dollars` suffix in candles | 100, 50 and 10 tokens | yes | one request per market |
| Polymarket `GET gamma-api.polymarket.com/events?slug=nba-{away}-{home}-{date}` | 410 of 410 explore games; date is US Eastern; team codes equal Kalshi's; away team is outcome 0 | `gameStartTime` | n/a | none | yes | live best bid and ask only |
| Polymarket `GET data-api.polymarket.com/v2/trades?condition=` | winner prints, 1,177,253 in 410 games from 6 h before the start | `timestamp` = settlement **block** time, later than the match by an unmeasured delay | 1 s; price 0.001 | none; the documented limit is 300 per 10 s, we use at most 2 per s | yes | no historical quotes. v1 is retired (HTTP 410). Rows carry wallet addresses and names, which we drop |

- **The public Kalshi allowance is a token bucket** (seen in the 429 headers: limit 600, refilling about 200 a second,
  shared by everyone behind one address). `/markets` costs 100, `/events/{t}` with nested markets costs too little to be
  reported. This answers part of the "exact unauthenticated rate limit" item in section 12.
- **Hole in the shared winner download (2026-12-31).** `scripts/backfill_kalshi.py` reads markets from `/events/{t}`, which
  returns an empty list for games settled before the cutoff. 197 of 410 explore games therefore have no candles or trades
  in `data/raw/kalshi`, and the script still prints "ok". Six more games failed on 429. Experiment 007 fetched what it
  needed into `data/raw/kalshi_x`; the script itself is unchanged.
- Polymarket taker fee: 0 for games up to 2026-10-31, 0.05 x P x (1-P) from 2026-11-01 (`feeSchedule`).

## 14. Added 2026-12-31 for experiment 008: weather brackets and public forecasts

| Source / endpoint | Coverage | Timestamps | Precision | Auth / cost | Historical | Missing |
|---|---|---|---|---|---|---|
| NOAA National Blend of Models text bulletins, `https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.YYYYMMDD/HH/text/blend_{nbptx,nbhtx,nbstx}.tHHz` | 9,591 stations; every 07Z and 13Z percentile file and 13Z hourly file from 2026-02-28 to 10-31 present (738 files) | S3 `LastModified` is the only publication time and is used as such. Median delay after the nominal hour: 75 min (07Z percentiles), 65 min (13Z percentiles), 64 min (13Z hourly); 99% within 116 min | whole degrees F; 10, 25, 50, 75, 90% points | none, free; US government data | yes | five late files: both 13Z files of 2026-05-04 (29 h, re-uploaded or late) and 05-05 (version change), 13Z hourly 08-31, 07Z 09-24. Late files are not used |
| Same, layout | version 4.3 until the 07Z run of 2026-05-05, version 5.0 from the 13Z run that day; column layout differs, row names do not | issue time in each station header | n/a | | | the percentile and short-range files of 13Z no longer hold the same day's maximum; the 07Z percentile file does |
| NWS daily climate reports through the Iowa Environmental Mesonet, `https://mesonet.agron.iastate.edu/geojson/cli.py?dt=YYYY-MM-DD` | all 7 stations, 2026-03-01 to 10-31 | product id carries the issue time of the text used; may be a corrected later issue | whole degrees F | none; used at 1 request per second | yes | KMIA one day in the warm-up |
| Kalshi `KXHIGH*` events and hourly candles | see `experiments/008/results/settlement.json` | as section 1 and 13 | cents | as section 13 | yes, from `/historical/markets` | no size, nothing inside the hour. `rules_primary` names the station and the settlement source; `expiration_value` holds the settled temperature |

- **Settlement source of `KXHIGH*`:** NWS climate report up to event date 2026-08-13, The Weather Company from 2026-08-14, all seven
  cities. Stations named in the rules: Central Park, Midway, Miami International, Austin-Bergstrom, Denver, Los Angeles Airport,
  Philadelphia International. 1,287 of 1,288 explore events settled as the NWS report implies (exception KXHIGHMIA-26AUG29: 90
  against 85), and 398 of 398 confirm events against NOAA's daily summaries.
- `expiration_value` is not always a number (blank once, "70° to 71°" once in 1,288).
- **Frozen side in the candle archive:** on two events of 2026-05-13 (PHIL, CHI) the ask stayed fixed while the bid and trades moved to
  99c (26 of 291,522 quote hours). Reject any candle whose ask is at or below its bid.
- The Iowa Environmental Mesonet moved to `iem.weather.im` during 2026-12-31 and now refuses Python's default client (HTTP 403). We did
  not disguise the client. Confirm highs come from NOAA daily summaries instead (`https://www.ncei.noaa.gov/access/services/data/v1`,
  `TMAX`), which equal the climate reports on 426 of 427 city-days in September and October.
- The public allowance (600 tokens, about 200 a second) was often drained by others behind the same address on 2026-12-31:
  about 4 in 10 requests were refused with nothing else of ours running. We backed off and did not use a second host name.

## 15. Added 2026-12-31 for experiment 010: 15-minute markets, pregame winners, mentions

| Source / endpoint | Coverage | Timestamps | Precision | Auth / cost | Historical | Missing |
|---|---|---|---|---|---|---|
| Kalshi `*15M` up/down series, `GET /markets?series_ticker=&status=settled` and batch `/markets/candlesticks` (1 minute) | 51 series listed, 28 with markets from 2026-11-25 to 12-14; 1,897 markets per coin. All 39,424 requested markets returned candles | scheduled close = `open_time` + 900 s; every actual close equalled it | cents; 12 of the 28 series use tenths of a cent below 10c and above 90c (`tapered_deci_cent`) | none; 100 a page, 50 a batch of up to 100 tickers and 10,000 candles | one request per market once older than the cutoff | empty side at 120 s in 7% (BTC) to 30% (USDJPY) of markets |
| Kalshi pregame winners KXNCAAMBGAME, KXNFLGAME, KXNHLGAME, KXATPMATCH (hourly) | 839, 45, 149 and 15 events listed | `expected_expiration_time`; 13 closed more than 2 h from it, 3 before the bet could fill | cents | as above | as above | 71 college games with an empty side |
| Kalshi mention markets, `/historical/markets?event_ticker=` and per-market candles | 132 of 348 usable events, 2,440 words | see milestones | cents | 100 and 50 | yes | **no candle is written for a minute without a change** |
| Kalshi `GET /milestones?category=Mentions` | 4,148 events since May 2025, no outcomes in it, 9 pages | `start_date` is the planned start; `last_updated_ts` tells whether it was set beforehand. A bulk edit on 2026-08-17 overwrote it for 3,285 older rows | minutes | none; cost not reported | yes | n/a |

- **Fees (series list, 2026-12-31):** all series used have `fee_multiplier` 1. The 15-minute and mention series are `quadratic`, the four winner series
  `quadratic_with_maker_fees`; the taker fee is 0.07 x C x P x (1-P) in both. Values are today's; past values are not published there.
- `occurrence_datetime` of mention markets is filled in after the event and must not be used as a start time.
- `max_close_ts` is inclusive.
- `mve_filter=exclude` on `/markets` removes parlay markets, which otherwise swamp any listing by time.
- About half of our requests were refused (429) with one request a second or less; we backed off and used one host name.

## 16. Added 2027-01-01 for experiment 011: trade prints of 15-minute markets, maker fees, Binance archive

| Source / endpoint | Coverage | Timestamps | Precision | Auth / cost | Historical | Missing |
|---|---|---|---|---|---|---|
| Kalshi `GET /markets/trades` for eight non-coin 15-minute series | 4,293 of 5,811 markets with a qualifying quote, 1,533,209 prints in 13,233 market-minutes, no block trade | `created_time`, microseconds | tenths of a cent where the series allows it | none; 50 tokens of a 600 bucket per address (`x-ratelimit-*` headers on a refusal). 43% of requests refused | older markets need `/historical/trades` | 1,518 markets, at random (time limit) |
| Binance archive `https://data.binance.vision/data/spot/daily/aggTrades/{pair}/` | ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT, every UTC day 2026-11-25 to 12-14, 34.8 million rows | exchange time, microseconds | n/a | none, free | yes | none seen |

- **Maker fees.** `quadratic` series charge resting orders nothing. Sources: `https://docs.kalshi.com/api-reference/market/get-series.md` (`quadratic` = General Trading Fees table; `quadratic_with_maker_fees` adds
  the Maker Fees section, multiplier 0.25 of the taker rate) and the fee schedule, July 7, 2026 update: general fees "only charged for orders that are immediately matched"; maker
  fee round up(M x 0.0175 x C x P x (1-P)), M zero unless listed. This also settles the 0.0175 left open in section 3. The PDF still answers our direct request with 429; it was read through a reading tool's stored
  copy, whose table was partly garbled. `GET /series/fee_changes` lists no change for the eight series.
- **Quotes against prints.** In the first second after a minute boundary the first trade agrees with the candle's closing quote 83% of the time, in the last second before it the last trade does 77% of the time.
  Agreement falls off about equally on both sides, so the stamp is right to within about a second; a fraction of a second of looking ahead cannot be excluded.
- 15-minute tickers carry the scheduled close in Eastern time (`-26DEC101015-` = December 10, 10:15).

## 17. Added 2027-01-01 for experiment 012: historical endpoints for older 15-minute markets

| Source / endpoint | Coverage | Timestamps | Precision | Auth / cost | Historical | Missing |
|---|---|---|---|---|---|---|
| Kalshi `GET /historical/markets?series_ticker=` | eight series, 41,450 markets closing 2026-08-17 to 11-24 ET. Natural gas and copper start 08-27, the currencies 09-23, the S&P 500 11-05 | `open_time`; close = open + 900 s | `price_level_structure` per market | none | close-time filters are ignored; newest first, follow the cursor | markets settled after the cutoff (2026-11-25 00:00 UTC) were asked from `/markets` |
| Kalshi `GET /historical/markets/{ticker}/candlesticks` | 20,651 markets, one a request | minute end, seconds | dollars; field names without `_dollars` and `_fp` | 50 tokens | yes | 3 markets without candles; 19,596 not reached (time limit, balanced random) |
| Kalshi `GET /historical/trades` | 3,978,228 prints in runs of qualifying minutes, no block trade | `created_time`, microseconds | tenths of a cent where the series allows it | 10 tokens | yes | as above |

- On two November 25 markets the historical candles and prints equal the live ones exactly, and candle volume equals the prints of its minute in 30 of 30 candles (`experiments/012/results/plumbing.json`).
- Gold, oil and silver traded in whole cents for their first 301 markets of the window, then in tenths of a cent below 10c and above 90c. The other five series are in whole cents throughout.
- 27% of 50,190 requests were refused. The allowance is per address and shared. Fee type `quadratic`, multiplier 1, for all eight; no past or future change listed.
