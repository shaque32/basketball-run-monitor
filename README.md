# runmon: basketball run monitor

A research system that tests one intuition about how NBA games run: that a read of how the teams are playing
forecasts the next eight possessions better than ordinary game context, and that enough of the price move is left
on Kalshi game-winner contracts to matter after costs and delays. Prediction markets are the validation
instrument, not a business.

**What it is.** A read-only market-data recorder, a possession-level engine, frozen decision policies, a local paper
broker, an evaluation library with pre-registered verdict rules, and a local web UI (tap screen, paper dashboard,
synchronized timeline).

**What it is not.**
- It never places an order. There is no order code path: the only network client is a read-only allow-list, and the
  "broker" is a local ledger that reads recorded liquidity.
- It never claims live profit. Historical-price results are scenarios. Only the forward paper trial (001b), after its
  minimum sample, could ever be called supported, and then only as paper evidence.
- No data leaves your machine. `data/` is git-ignored and is private exchange data: do not share or redistribute it.

Python 3.11+ (developed on 3.13). The demo, replay, serve and record commands use the standard library only.

## Quick start (fresh checkout, no secrets, no network)

```bash
python -m runmon demo                      # 1. offline synthetic demo, then the test suite
python -m runmon record --out data/live --hours 6   # 2. record authorized feeds with the paper engine (read-only)
python -m runmon replay --event KXNBAGAME-26NOV01BKNIND --serve   # 3. replay one game (needs data/raw/kalshi)
python -m runmon evaluate                  # 4. reproduce the frozen evaluation, rewrite docs/SCORECARD.md
python -m runmon serve                     # 5. viewer + paper dashboard + timeline on the demo game
```

`make demo|test|record|replay|evaluate|serve` run the same commands. For a console script: `pip install -e .`
(then `runmon demo`). Extras: `pip install -e .[research]` (numpy, pandas, scikit-learn, pyarrow, pyyaml, scipy:
only the evaluation and dataset commands) and `.[ws]` (websockets, cryptography).

| Command | What it does |
| --- | --- |
| `demo [--out out/demo] [--no-tests]` | Writes the synthetic demo log and replay outputs to `out/demo`, prints the report, then runs `python -m pytest -q`. Everything is labelled SYNTHETIC: a software test, not evidence. |
| `record --out data/live --hours N [--no-paper] [--serve --host H --port P] [--once]` | Forward recorder. Writes `logs/<game>.jsonl` (hash-chained, receipt-ordered). With the paper engine on (default) every decision is appended at decision time to `decisions/<game>.jsonl`, outcomes to `outcomes/<game>.jsonl` when a game ends, and measured compute time plus play-by-play lag to `timing.jsonl`. `--serve` runs the viewer and dashboard in the same process so taps land in the same log. `--hours N` stops after N hours (default 6); `--hours 0` runs until you stop it. |
| `replay --log PATH` or `--event KXNBAGAME-...` `[--out DIR] [--serve]` | Replays one game with the frozen policies and writes `decisions.jsonl`, `outcomes.jsonl`, `ledger.jsonl`, `summary.json` (default `out/replay/<game>`). `--event` builds the backfill log from `data/raw/kalshi` if needed. `--serve` opens the timeline. |
| `evaluate [--rerun-dev]` | Prints the stored results in `experiments/001/results/` and re-renders `docs/SCORECARD.md`. `--rerun-dev` re-runs the development stages. Sealed stages are never re-run here (see below). |
| `serve [--demo \| --log PATH ... \| --live-dir data/live] [--host H] [--port P]` | Viewer and paper dashboard. No arguments: the synthetic demo game. |
| `backfill -- ARGS`, `dataset ARGS` | Pass-throughs to `scripts/backfill_kalshi.py` and `python -m runmon.dataset` (research extras). |
| `lag --dir data/live` | Measured play-by-play lag (receipt minus source time) for recorded games. Read the next section before trusting any forward number. |

## Latency and `python -m runmon lag`

Kalshi REST order books can be served from a cache of about 1 s and can lag the matching engine. A snapshot's
receipt time is therefore an optimistic statement of "when the book looked like this". What the recorder does:

- Every book poll record (and every pbp record) carries, as extra payload fields, `send_ns` (wall time just before
  the request), `rtt_ns` (monotonic send to fully received), `send_mono_ns`, `recv_mono_ns`, `http_recv_ns` and the
  HTTP `date` header. Older logs lack them; the hash chain and record schema are unchanged.
- Live mode (`LiveRunner`, so `record`) credits each book poll at `min(send, receipt - inbound)` with
  `inbound = max(floor, rolling p90 rtt)`, stored in the record's `src_ts_ns` and `inbound_ns`. The floor is
  `inbound_floor_ms` (default 1000; `--inbound-floor-ms` on `python -m runmon.recorder`; `LiveRunner(inbound_floor_ms=...)`).
  A poll can only be the "poll after" a simulated order if it was sent after the order arrived, and a poll received
  within about 1 s of the arrival cannot witness a fill. Offline replay of the log reproduces the same credited times.
- `timing.jsonl` gets a `latency` row per finished game and each heartbeat record carries a `latency` summary:
  per-stream rtt p50/p90/p99, the clock offset versus the server `Date` header, and book staleness.

`python -m runmon lag --dir data/live` prints the pbp lag table (receipt minus play wall clock). The latency rows
come from `runmon.recorder.latency_from_log(log_path)` and the `latency` rows of `timing.jsonl`. Read these before
trusting a forward number:

1. pbp lag (`lag` command): median, p90, p99. Decisions only see plays after this lag; a p99 of many seconds means
   the model acts on stale state in the tail.
2. Book rtt p90/p99: if p99 is well above the floor, the bound is already widening and fewer fills will be witnessed.
3. Book staleness (trade exchange time to the first poll that shows a change; best effort, other book changes
   shorten it, so treat it as close to a lower bound). Staleness much larger than rtt means cached responses.
4. Clock offset: derived from the `Date` header, which has 1 s resolution, so it is good to about +-0.5 s and only
   as a median. It cannot detect sub-second skew; use NTP-synced hosts.
5. Fill and abstain counts: a larger floor lowers the fill rate. Numbers produced with a different floor or with logs
   lacking timing fields (`inbound_ns` absent) are not comparable and should be treated as optimistic.

## The frozen policies

`runmon/policies.py` builds them from `experiments/001/models/*.json` and `selection_001s.json`: primary **VD**
(forecaster FD, direct value model, frozen buffer), **VP** (path model), **never_trade**, and the human-assisted
**E_tap** (decides at a viewer tap, enters only in the tapped direction). If the fitted files are not there yet,
an **unfitted** placeholder set is used, with ids ending `_unfitted`, and the dashboard and the CLI say so. Those
placeholders are not the frozen policies and mean nothing.

## Viewing and tapping from a phone

Same Wi-Fi as the computer running the recorder:

```bash
python -m runmon record --out data/live --hours 8 --serve --host 0.0.0.0 --port 8765
```

Open `http://<mac-ip>:8765/tap` on the phone (`ipconfig getifaddr en0` on a Mac). Pick the game, start a session
(test mode by default, see the next section; "blinded" hides prices from the tap view and the dashboard), and tap HOME / AWAY / NO READ when you think a run is
starting. Random prompts arrive on a seeded exponential clock (mean 6 minutes, never closer than 60 s) independent of
the game; an unanswered prompt is logged as "skipped". Every tap is stamped with the computer's receipt time, never the phone's.
There is no authentication: use `--host 0.0.0.0` only on a network you trust. The dashboard is `/dashboard`, the
timeline `/timeline`. The timeline never shows anything after its cursor; a decision's outcome stays hidden until its
eight-possession window and its simulated order have both resolved, unless you press Reveal.

On a replayed game (`serve`, `replay --serve`) sessions and taps are practice only ("replay practice, not recorded"):
stored logs are immutable.

## How to run a tap session (experiment 003)

1. Open the tap screen: `http://<mac-ip>:8765/tap` on your phone, or `http://127.0.0.1:8765/tap` on the Mac.
2. Pick tonight's game. Leave **Test** mode and **Blinded** ticked. Tick "A price or betting app is visible to me"
   only if one is (those taps are kept but not counted). Press **Start session**.
3. In test mode the screen shows no score, clock or last play. That is on purpose: the data feed is a few seconds
   ahead of your TV, so showing it would give away what is about to happen.
4. Press **SYNC** each time you SEE the first basket of a quarter on your screen (four times a game). It tells us
   how far your picture is behind the feed. It shows you nothing.
5. When you have a read, tap **HOME** or **AWAY** at once. After the lock, tag why if you can (weak-side corner open,
   no creator on floor, better looks than the score, other), then press **Next call**.
6. When a random prompt appears, answer what you see, including **NO READ**. Skipping is allowed but counts as a skip.
7. Press **End session** at the final buzzer.

Practice mode shows the score and clock; practice taps are never counted. After a night of games,
`python -m runmon.exp003 pilot` prints what was recorded and why any tap was not counted, and
`python -m runmon.exp003 status` says how many counted taps there are and when the next look is due (100, 200, 400).

## Recording all season on a Mac

Simple:

```bash
caffeinate -i python -m runmon record --out data/live --hours 0 --serve --host 0.0.0.0
```

Use `--hours 0` to keep recording until you stop it: with no games due it just sleeps and looks for new games every
10 minutes (a handful of requests), so it picks up each new game day without a restart. To stop it, run `kill <pid>`
(the pid is printed when it starts; Ctrl-C works in the terminal). It finishes the current write, saves and closes the
logs, shuts the web page down and exits within about 10 seconds. A second signal forces it to quit at once. The same
clean stop happens when `--hours` runs out. `http://<mac-ip>:8765/api/health` says whether the recorder is alive,
when it last got data and which games it is recording; if the recording loop ever ends while a page is still open, the
tap screen and dashboard show a red RECORDER STOPPED banner.

Recording a game takes about 1.4 requests per second; the default budget is 4 per second (`--rate`). Restarting
mid-game is safe: the log is appended, a gap is recorded, the engine rebuilds from the log and decisions already on
disk are not repeated. To restart automatically, a launchd agent at `~/Library/LaunchAgents/local.runmon.plist`
(replace `/Users/you/basketball-run-monitor`; load with `launchctl load ~/Library/LaunchAgents/local.runmon.plist`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.runmon</string>
  <key>WorkingDirectory</key><string>/Users/you/basketball-run-monitor</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-i</string>
    <string>/usr/bin/python3</string><string>-m</string><string>runmon</string>
    <string>record</string><string>--out</string><string>data/live</string><string>--hours</string><string>24</string>
    <string>--serve</string><string>--host</string><string>0.0.0.0</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>/tmp/runmon.err</string>
</dict></plist>
```

## Where data lives

`data/` is git-ignored and private (never commit or share it):

| Path | Contents |
| --- | --- |
| `data/raw/kalshi/<event>/` | Historical downloads for backfill (`scripts/backfill_kalshi.py`) |
| `data/derived/` | Datasets built from the raw files |
| `data/logs/backfill/` | Logs rebuilt from raw downloads (`replay --event`) |
| `data/live/logs/`, `decisions/`, `outcomes/`, `timing.jsonl` | Forward recording and the frozen forward paper decisions |

`out/` (demo and replay outputs) is git-ignored too.

Optional API key for WebSocket depth: set `KALSHI_API_KEY_ID` and `KALSHI_PRIVATE_KEY_PATH` in the environment
(never commit them, never print them; keys are not needed for anything above). The adapter
(`runmon/adapters/kalshi_ws.py`, extra `[ws]`) is read-only; `record` currently polls REST books.

## Evidence tiers

| Tier | Source | May support |
| --- | --- | --- |
| `book`, origin `live` | Self-recorded books and frozen forward decisions | Prospective paper evidence (001b) |
| `prints`, origin `backfill` | Historical trade prints with taker side | Scenario analysis with stated assumptions. No profitability verdict |
| `synthetic`, `fixture` | Generated | Software tests only. Refused by every empirical report |

## Reproducing the frozen evaluation

`python -m runmon evaluate` prints the stored results and rewrites `docs/SCORECARD.md`. Development stages can be
re-run with `python -m runmon evaluate --rerun-dev` (research extras and `data/` needed). **Sealed stages are never
re-run by this command.** A sealed period may be evaluated once per experiment id, enforced by
`experiments/001/access_log.jsonl`: run it yourself with `python -m runmon.exp001 sealed-a` or `sealed-s`; a second run
refuses, and re-evaluating needs a new experiment id (copy `experiments/001`, change `experiment_id` and the frozen
dates, freeze before looking at anything).

## Pointers

- `docs/ARCHITECTURE.md`: modules, units, log record, provider contract
- `docs/DATA_AUDIT.md`: what the historical data is and is not
- `docs/DECISIONS.md`: design decisions and why
- `experiments/001/protocol.md` and `config.yaml`: the frozen protocol and numbers
- `docs/SCORECARD.md`: current verdicts per claim
- `experiments/002/protocol.md`, `exploration_log.md`: the wider search (explore, one check, confirmation set)

## Experiment 002: confirmation run

```bash
python -m runmon.exp002 confirm --dry-run    # asks the exchange how many games dated 2026-12-19+ are closed; downloads nothing
python -m runmon.exp002 confirm              # downloads them (GET only, no key, 2.5 requests/s), rebuilds the
                                             # confirmation dataset, evaluates the three frozen candidates
```

Needs the research extras, `data/raw/kalshi` (the season so far, for pre-game priors and player roles) and
`data/derived/dataset_002_explore.parquet` (`python -m runmon.exp002 build --block explore` rebuilds it). It reports
counts and day-block bounds every time and gives no verdict before 40 game days, 300 market-eligible games and 100
filled attempts per design. The verdict is taken once, at the first run that meets that sample. Results are
print-based scenarios: never a live result. `python -m runmon.exp002 check` has been run and refuses a second run.

## Tests

```bash
python -m pytest -q
```
