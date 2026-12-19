# Architecture and contracts

Read-only market data and local paper trading only. There is no code path that can place an order.

## Modules

| Module | Role |
| --- | --- |
| `runmon/core.py` | Units, `Record`, append-only `EventLog` with hash chain, `GameMeta`, `shift_stream` |
| `runmon/possession.py` | Pure possession state machine and eight-possession window labels |
| `runmon/fees.py` | Exact fee models (Kalshi taker fee with rounding accumulator, flat test fee) |
| `runmon/book.py` | `BookLiquidity` (recorded books) and `PrintLiquidity` (historical trade prints) |
| `runmon/execution.py` | `PaperBroker`: entry, fixed-horizon exit, retries, settlement, unresolved bounds, ledger |
| `runmon/state.py` | `GameState` and the single feature builder |
| `runmon/models/` | Forecasters and value models (JSON specs, pure-Python inference), training |
| `runmon/decision.py` | `Policy.decide` and `DecisionRecord` |
| `runmon/replay.py` | `Engine.feed(record)`: same loop for offline replay and forward paper mode |
| `runmon/outcomes.py` | Adjudicated results. Never imported by features or policies |
| `runmon/adapters/` | Exchange adapters. Kalshi REST (read-only allow list), normaliser, mapping, WebSocket |
| `runmon/recorder.py` | Forward recorder |
| `runmon/eval/` | Metrics, date splits, block bootstrap, power, guards, scorecard |
| `runmon/web/` | Viewer tap screen, paper dashboard, synchronized timeline |
| `runmon/demo.py` | Deterministic synthetic demo (software test only) |
| `runmon/cli.py` | Commands |

## Units

Price in pips (1 pip = $0.0001). Quantity in centi-contracts (100 = 1 contract). Money in micro-dollars. Time in UTC nanoseconds. No floats in accounting.

## Log record

One JSON object per line, one file per game, append order equals local receipt order.

```
{"n": 12, "stream": "pbp", "recv_ns": 1797470011000000000, "mono_ns": null, "src_ts_ns": 1797470009000000000,
 "src_id": "txodds:604", "rev": 0, "origin": "live", "payload": {...}, "prev": "<sha256 of previous line>"}
```

`origin` is `live`, `backfill`, `synthetic` or `fixture`. Synthetic and fixture records test software only and are refused by every empirical report.

Payloads by stream:

- `meta` (first record): `GameMeta.to_payload()`. `primary_ticker` is the home team's market. Exposure to Home is long YES on it. Exposure to Away is long NO on it. The away team's own market is an equivalent contract and is never traded as a second opportunity. `mapping` holds the mapping verification and `mapping.priors` holds pre-game priors (`pre_home_prob`, `home_net`, `away_net`), all known before tip.
- `pbp`: `{play_id, seq, period, clock_s, etype, raw_type, team: "home"|"away"|null, home_pts, away_pts, desc, src_wall_s, deleted}`. A correction is a new record with the same `play_id` (the log assigns `rev`). A removed play is a record with `deleted: true`.
- `book`: snapshot `{ticker, kind: "snapshot", normalized: true, seq: int|null, yes_bids: [[pips, centi]], yes_asks: [[pips, centi]]}` best first, or delta `{ticker, kind: "delta", seq, side: "yes_bid"|"yes_ask", price, delta}`.
- `trade`: `{ticker, yes_price, count, taker_side: "yes"|"no", block}`.
- `status`: `{ticker, status: "active"|"paused"|"closed"|"settled", result: "yes"|"no"|null}`.
- `gap`: `{ticker|null, reason}`. Invalidates the book until the next snapshot.
- `heartbeat`: `{}`. Proves the recorder was alive.
- `live`: raw scoreboard state `{home_pts, away_pts, period, clock_s, status, last_play}`.
- `session`: `{session_id, action: "start"|"end", viewer, blinded, market_visible_elsewhere, game_id}`.
- `prompt`: `{prompt_id, session_id}` when a randomly timed prompt is shown.
- `tap`: `{tap_id, session_id, kind: "spontaneous"|"prompted", prompt_id, direction: "home"|"away"|"none"|"skipped", blinded, displayed: {score_home, score_away, period, clock, last_play}, feed: {...state the software had...}, book: {...contemporaneous quote...}}`. Direction and time are locked by the first tap.
- `tag`: `{tap_id, confidence, reasons, note}`. A tag is a later record with its own receipt time. It never alters the tap.

## Decision times

Automatic decisions happen once per newly confirmed possession end, at the local receipt time of the record that confirmed it. A turnover and a defensive rebound confirm themselves. A made basket or made free throw is provisional until a later play proves the change of control, because an and-one or another free throw may follow. Every automatic policy shares these instants. Tap-triggered policies decide at the tap's receipt time.

## Two timelines

What the model saw: the log in receipt order. What the simulated order met: liquidity evidence at `decision + human reaction + outbound latency`, evaluated independently of the decision snapshot. See `runmon/execution.py` for the exact sequence. Each delay is applied once.

## Evidence tiers

| Tier | Source | What it may support |
| --- | --- | --- |
| `book` + origin `live` | Self-recorded books and frozen forward decisions | Prospective paper evidence |
| `prints` + origin `backfill` | Historical trade prints with taker side | Scenario analysis with explicit assumptions. No profitability verdict |
| `synthetic`, `fixture` | Generated | Software tests only |

## Dashboard provider contract

`runmon/web/server.py` serves static pages and these JSON endpoints by calling a provider object. `upto_n` is a log record index: nothing after it may be returned unless `reveal` is true.

- `GET /api/games` -> `[{game_id, title, origin, tier, status, n_records}]`
- `GET /api/state?game_id=&upto_n=&reveal=` -> `{game_id, title, home: {code, name}, away: {code, name}, origin, tier, cursor_n, cursor_ns, n_records, score: {home, away}, period, clock_s, last_play: {desc, play_id, recv_ns}|null, feed: {pbp_age_s, market_age_s, market_status}, quotes: {home: {bid, ask, bid_size, ask_size, valid, reason}, away: {...}}, decision: <DecisionRecord dict>|null, position: {...}|null, taps: [...], blinded: bool}`
- `GET /api/timeline?game_id=&upto_n=&reveal=` -> `{plays: [{n, recv_ns, period, clock_s, desc, home_pts, away_pts, team}], quotes: [{recv_ns, bid, ask}], decisions: [{n, decision_id, recv_ns, action, side, reason_code, headline}], taps: [{n, tap_id, recv_ns, direction, kind}], arrivals: [{t_ns, kind: "entry"|"exit", attempt_id, status}], n_records, hidden_after_n}`
- `GET /api/decision?game_id=&decision_id=&upto_n=&reveal=` -> `{decision: {...}, outcome: {...}|null, outcome_hidden_reason: "horizon_open"|null}`. The outcome is returned only when its horizons closed at or before the cursor, or when `reveal` is true.
- `POST /api/session` `{action, session_id?, viewer, blinded, market_visible_elsewhere, game_id}` -> `{session_id}`
- `GET /api/prompt?session_id=` -> `{prompt_id, due_in_s}|{}`. Prompt times are drawn at session start from a seeded exponential clock, independent of the game.
- `POST /api/tap` `{game_id, session_id, direction, kind, prompt_id?, displayed}` -> `{tap_id, recv_ns}`
- `POST /api/tag` `{game_id, tap_id, confidence, reasons, note}` -> `{ok}`

When `blinded` is true the pages must not show forecasts, prices or decisions.
