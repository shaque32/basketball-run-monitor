"""Forward recorder: polls Kalshi public market data and live game data into per-game EventLogs.

Read-only. Single process, single scheduler loop, stdlib only. All network access goes through an
injected `client` exposing `get(path, **params) -> dict` (KalshiRest in production, a fake in tests),
so one shared rate limiter bounds the overall request budget.

    python -m runmon.recorder --out data/live --hours 6 [--rate 4] [--book-interval 2] [--pbp-interval 3]
                              [--lead-min 30] [--inbound-floor-ms 1000] [--once]

Layout under --out:
    _schedule.jsonl             one line per discovery decision change (append-only)
    logs/<game_id>.jsonl        EventLog (origin "live"), first record `meta`
    raw/<game_id>.raw.jsonl.gz  raw book responses and raw new/changed plays {recv_ns, endpoint, body}

Latency. Every book poll record (and every pbp record) carries, additively in its payload, `send_ns` (wall ns just
before the request went out), `rtt_ns` (monotonic send-to-fully-received), `send_mono_ns`, `recv_mono_ns`,
`http_recv_ns` (wall ns at receipt) and `date` (the HTTP Date header, 1 s resolution) when present. With
`--inbound-floor-ms` set (live mode default 1000) a book record also gets `inbound_ns = max(floor, rolling p90 rtt)`
and `src_ts_ns = min(send_ns, http_recv_ns - inbound_ns)`: the time the book is *credited* as describing, never later
than the moment the request left. A poll is therefore only the "poll after" an order's arrival if it was sent after
that arrival. Summaries: `Recorder.latency_summary()`, heartbeat records, `latency_from_log()` and `python -m runmon lag`.

Request budget note: one active game costs about 1.4 requests/second at default intervals, so a
4 req/s budget saturates around three simultaneous games; when saturated, tasks run late (book
intervals stretch and `gap` records are written honestly) rather than exceeding the budget.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import os
import signal
import sys
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Callable

from .adapters.kalshi_mapping import map_game, parse_rfc3339, rfc3339_to_ns
from .adapters.kalshi_norm import clock_to_seconds, normalize_book, normalize_play, normalize_trade
from .core import NS, EventLog, GameMeta, Record, read_log

DISCOVERY_EVERY_S = 600.0
HARD_CAP_S = 5 * 3600
STOP_AFTER_DONE_S = 600.0
BOOK_STALE_S = 10.0
RTT_WINDOW = 200            # rolling window (polls) for the p90 used by the inbound bound
RTT_KEEP = 20000            # polls kept per stream for the summary
TIMING_KEYS = ("send_ns", "rtt_ns", "send_mono_ns", "recv_mono_ns", "http_recv_ns", "date", "inbound_ns")


def _pct(sorted_vals: list, p: float):
    """Nearest-rank percentile of an ascending list (None when empty)."""
    n = len(sorted_vals)
    return None if n == 0 else sorted_vals[min(n - 1, max(0, int(-(-p * n // 1)) - 1))]


def _rtt_summary(rtts_ns) -> dict:
    v = sorted(rtts_ns)
    f = lambda x: None if x is None else round(x / 1e6, 3)  # noqa: E731
    return {"n": len(v), "p50_ms": f(_pct(v, 0.5)), "p90_ms": f(_pct(v, 0.9)), "p99_ms": f(_pct(v, 0.99)),
            "max_ms": f(v[-1] if v else None)}


def _date_offset_ms(recv_wall_ns: int, rtt_ns: int, date: str | None) -> float | None:
    """Local wall clock minus server clock, ms. COARSE: the Date header has 1 s resolution (truncated), so the
    server's true time is in [Date, Date+1 s). We compare the response midpoint (receipt minus rtt/2) with
    Date + 0.5 s; the estimate is good to about +-500 ms plus path asymmetry and is only meaningful as a median
    over many polls. It cannot resolve sub-second skew."""
    if not date:
        return None
    try:
        srv = parsedate_to_datetime(date).timestamp() + 0.5
    except (TypeError, ValueError):
        return None
    return (recv_wall_ns - rtt_ns / 2) / 1e6 - srv * 1000.0
SETTLED_STATUSES = ("settled", "finalized", "determined")


def _utc_rfc3339(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def map_market_status(status: str | None, result: str | None) -> tuple[str, str | None]:
    """Kalshi market status/result -> (canonical status, result)."""
    res = result if result in ("yes", "no") else None
    s = (status or "").lower()
    if s in SETTLED_STATUSES:
        return ("settled", res) if res else ("closed", None)
    if s == "closed":
        return "closed", res
    if s == "active":
        return "active", None
    return "paused", res


@dataclass
class Game:
    game_id: str
    meta: GameMeta
    milestone: dict
    start_s: float
    state: str = "pending"  # pending | active | done
    log: EventLog | None = None
    raw: Any = None
    last_recv_ns: int = -1
    due: dict = field(default_factory=dict)
    # book
    book_ok_at: dict = field(default_factory=dict)
    gap_open: dict = field(default_factory=dict)
    # trades
    trade_ids: set = field(default_factory=set)
    last_trade_s: int | None = None
    # pbp
    plays: dict = field(default_factory=dict)  # play_id -> last logged normalised payload (with deleted flag)
    misses: dict = field(default_factory=dict)
    # live / status
    last_live: dict | None = None
    live_status: str | None = None
    last_status: tuple | None = None
    market_done: bool = False
    end_since: float | None = None
    # heartbeat bookkeeping
    stats: dict = field(default_factory=dict)


class Recorder:
    def __init__(self, client, out_dir: str, clock=time, on_record: Callable[[str, Record], None] | None = None,
                 book_interval: float = 2.0, away_book_interval: float = 15.0, pbp_interval: float = 3.0,
                 trade_interval: float = 5.0, live_interval: float = 5.0, status_interval: float = 15.0,
                 heartbeat_interval: float = 30.0, pre_pbp_interval: float = 30.0, lead_min: float = 30.0,
                 discovery_every: float = DISCOVERY_EVERY_S, stream=None, inbound_floor_ms: float | None = None):
        self.client = client
        self.out = out_dir
        self.clock = clock
        self.on_record = on_record
        self.book_interval = book_interval
        self.away_book_interval = away_book_interval
        self.pbp_interval = pbp_interval
        self.trade_interval = trade_interval
        self.live_interval = live_interval
        self.status_interval = status_interval
        self.heartbeat_interval = heartbeat_interval
        self.pre_pbp_interval = pre_pbp_interval
        self.lead_s = lead_min * 60.0
        self.discovery_every = discovery_every
        self.err = stream if stream is not None else sys.stderr
        # None: legacy, book records carry no credited time. Otherwise the floor of the inbound bound (see module doc).
        self.inbound_floor_ns = None if inbound_floor_ms is None else int(round(inbound_floor_ms * 1e6))
        self.rtts: dict[str, collections.deque] = {"book": collections.deque(maxlen=RTT_KEEP),
                                                   "pbp": collections.deque(maxlen=RTT_KEEP)}
        self.offsets_ms: collections.deque = collections.deque(maxlen=RTT_KEEP)
        self.games: dict[str, Game] = {}
        self.decisions: dict[str, tuple] = {}
        self.next_discovery = 0.0
        self.stop_requested = False
        self.last_ok_s: float | None = None  # wall time of the last request that returned without raising
        os.makedirs(os.path.join(out_dir, "logs"), exist_ok=True)
        os.makedirs(os.path.join(out_dir, "raw"), exist_ok=True)
        self.schedule_path = os.path.join(out_dir, "_schedule.jsonl")

    # ---------------------------------------------------------------- utilities
    def _t(self) -> float:
        return float(self.clock.time())

    def _now_ns(self) -> int:
        f = getattr(self.clock, "time_ns", None)
        return int(f()) if f else int(round(self.clock.time() * NS))

    def _log(self, msg: str) -> None:
        try:
            print(f"[recorder {_utc_rfc3339(self._t())}] {msg}", file=self.err, flush=True)
        except Exception:  # noqa: BLE001
            pass

    def _get(self, path: str, **params):
        body = self.client.get(path, retries=2, **params)
        self.last_ok_s = self._t()
        return body

    def _mono_ns(self) -> int:
        f = getattr(self.clock, "monotonic_ns", None)
        return int(f()) if f else self._now_ns()

    def _timed_get(self, stream: str, path: str, **params) -> tuple[Any, dict]:
        """GET with request timing. Uses the client's own final-attempt timing when it provides one (so rate-limiter
        waits and retries do not inflate rtt); otherwise measures around the call. Returns (body, timing payload
        fields) and feeds the per-stream rtt and clock-offset statistics."""
        if hasattr(self.client, "last_timing"):
            self.client.last_timing = None
        s_mono, s_wall = self._mono_ns(), self._now_ns()
        body = self._get(path, **params)
        r_mono, r_wall = self._mono_ns(), self._now_ns()
        t = getattr(self.client, "last_timing", None)
        if t:
            s_mono, r_mono, s_wall, r_wall, date = t["send_mono_ns"], t["recv_mono_ns"], t["send_wall_ns"], t["recv_wall_ns"], t.get("date")
        else:
            date = getattr(self.client, "last_date_header", None)
        rtt = max(0, r_mono - s_mono)
        tm = {"send_ns": int(s_wall), "rtt_ns": int(rtt), "send_mono_ns": int(s_mono), "recv_mono_ns": int(r_mono),
              "http_recv_ns": int(r_wall)}
        if date:
            tm["date"] = date
            off = _date_offset_ms(int(r_wall), int(rtt), date)
            if off is not None:
                self.offsets_ms.append(off)
        self.rtts[stream].append(int(rtt))
        return body, tm

    def inbound_ns(self) -> int | None:
        """max(configured floor, rolling p90 book rtt); None when the bound is not enabled."""
        if self.inbound_floor_ns is None:
            return None
        recent = sorted(list(self.rtts["book"])[-RTT_WINDOW:])
        return max(self.inbound_floor_ns, _pct(recent, 0.9) or 0)

    def latency_summary(self) -> dict:
        """Per-stream rtt percentiles and the coarse clock-offset estimate over everything polled so far."""
        offs = sorted(self.offsets_ms)
        return {"rtt": {k: _rtt_summary(v) for k, v in self.rtts.items()},
                "clock_offset_ms_est": None if not offs else round(_pct(offs, 0.5), 1), "clock_offset_n": len(offs),
                "clock_offset_note": "local minus server, from HTTP Date (1 s resolution): +-500 ms, median only",
                "inbound_ns": self.inbound_ns()}

    def _append(self, g: Game, stream: str, payload: dict, src_ts_ns: int | None = None, src_id: str | None = None) -> Record:
        recv = max(self._now_ns(), g.last_recv_ns)
        mono = None
        f = getattr(self.clock, "monotonic_ns", None)
        if f:
            mono = int(f())
        rec = g.log.append(stream, payload, recv_ns=recv, mono_ns=mono, src_ts_ns=src_ts_ns, src_id=src_id)
        g.last_recv_ns = rec.recv_ns
        if self.on_record:
            try:
                self.on_record(g.game_id, rec)
            except Exception as e:  # noqa: BLE001
                self._log(f"on_record error: {type(e).__name__}: {e}")
        return rec

    def _raw(self, g: Game, endpoint: str, body: Any, recv_ns: int, **extra) -> None:
        if g.raw is None:
            g.raw = gzip.open(os.path.join(self.out, "raw", f"{g.game_id}.raw.jsonl.gz"), "ab")
        g.raw.write((json.dumps({"recv_ns": recv_ns, "endpoint": endpoint, "body": body, **{k: v for k, v in extra.items() if v is not None}}, sort_keys=True, separators=(",", ":")) + "\n").encode())
        g.raw.flush()

    # ---------------------------------------------------------------- discovery
    def _schedule_line(self, d: dict) -> None:
        d = {"recv_ns": self._now_ns(), **d}
        with open(self.schedule_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(d, sort_keys=True) + "\n")

    def _list_milestones(self, lo_s: float, hi_s: float) -> list[dict]:
        out: list[dict] = []
        cursor = None
        for _ in range(6):
            d = self._get("/milestones", limit=500, type="basketball_game", minimum_start_date=_utc_rfc3339(lo_s), cursor=cursor)
            items = d.get("milestones") or []
            out.extend(items)
            cursor = d.get("cursor")
            if not cursor or not items:
                break
            starts = [m.get("start_date") for m in items if m.get("start_date")]
            if starts and max(starts) > _utc_rfc3339(hi_s + 86400):  # ascending by start: past our horizon
                break
        return out

    def discover(self, now: float) -> None:
        lo, hi = now - 4 * 3600, now + self.lead_s + 900
        try:
            milestones = self._list_milestones(lo, hi)
        except Exception as e:  # noqa: BLE001
            self._log(f"discovery list failed: {type(e).__name__}: {e}")
            return
        for ms in milestones:
            d = ms.get("details") or {}
            if d.get("league") != "NBA" or d.get("season_type") != "REG" or not ms.get("start_date"):
                continue
            gid = d.get("main_game_event_ticker")
            try:
                start_s = parse_rfc3339(ms["start_date"]).timestamp()
            except ValueError:
                continue
            if not gid or not (lo <= start_s <= hi) or gid in self.games:
                continue
            try:
                ev = self._get(f"/events/{gid}", with_nested_markets="true")
                res = map_game(ms, ev)
                decision = ("ok", ()) if res.ok else ("rejected", tuple(res.reasons))
            except Exception as e:  # noqa: BLE001
                res, decision = None, ("error", (f"{type(e).__name__}: {e}",))
            if self.decisions.get(gid) != decision:
                self.decisions[gid] = decision
                self._schedule_line({"game_id": gid, "milestone_id": ms.get("id"), "title": ms.get("title"),
                                     "start_date": ms.get("start_date"), "milestone_status": d.get("status"),
                                     "decision": decision[0], "reasons": list(decision[1]),
                                     "checks": res.checks if res is not None else None})
            if res is not None and res.ok:
                self.games[gid] = Game(game_id=gid, meta=res.meta, milestone=ms, start_s=start_s)
                self._log(f"mapped {gid} ok, starts {ms['start_date']}")

    # ---------------------------------------------------------------- lifecycle
    def _log_path(self, gid: str) -> str:
        return os.path.join(self.out, "logs", f"{gid}.jsonl")

    def _restore(self, g: Game) -> None:
        for r in read_log(g.log.path, verify=False):
            if r.stream == "trade" and r.src_id:
                g.trade_ids.add(r.src_id)
                if r.src_ts_ns:
                    g.last_trade_s = max(g.last_trade_s or 0, r.src_ts_ns // NS)
            elif r.stream == "pbp" and r.src_id:
                g.plays[r.src_id] = {k: v for k, v in r.payload.items() if k not in TIMING_KEYS}
            elif r.stream == "book" and r.payload.get("rtt_ns") is not None:
                self.rtts["book"].append(int(r.payload["rtt_ns"]))
            elif r.stream == "live":
                g.last_live = r.payload
            elif r.stream == "status":
                g.last_status = (r.payload.get("status"), r.payload.get("result"))
        g.last_recv_ns = g.log._last_recv

    def activate(self, g: Game, now: float) -> None:
        existed = os.path.exists(self._log_path(g.game_id))
        g.log = EventLog(self._log_path(g.game_id), origin="live")
        g.state = "active"
        first_live = None
        if not existed:
            try:
                first_live = self._get(f"/live_data/milestone/{g.meta.mapping.get('milestone_id')}")
                g.meta.provider = ((first_live.get("live_data") or {}).get("details") or {}).get("provider")
            except Exception as e:  # noqa: BLE001
                self._log(f"{g.game_id}: initial live fetch failed: {type(e).__name__}: {e}")
        if existed:
            self._restore(g)
            self._append(g, "gap", {"ticker": None, "reason": "recorder_restart"})
        else:
            self._append(g, "meta", g.meta.to_payload())
        tickers = [g.meta.home.market_ticker, g.meta.away.market_ticker]
        for tk in tickers:
            g.book_ok_at[tk] = now
            g.gap_open[tk] = False
        for i, task in enumerate(("book", "away_book", "trades", "pbp", "live", "status", "heartbeat")):
            g.due[task] = now + 0.05 * i
        self._log(f"recording {g.game_id}" + (" (restart)" if existed else ""))

    def finish(self, g: Game, reason: str) -> None:
        if g.state == "done":
            return
        g.state = "done"
        try:
            if g.log:
                g.log.close()
            if g.raw:
                g.raw.close()
        except Exception as e:  # noqa: BLE001
            self._log(f"close error {g.game_id}: {e}")
        self._log(f"stopped {g.game_id}: {reason}")

    def close(self) -> None:
        for g in self.games.values():
            if g.state == "active":
                self.finish(g, "shutdown")

    # ---------------------------------------------------------------- tasks
    def task_book(self, g: Game, ticker: str) -> None:
        ep = f"/markets/{ticker}/orderbook"
        try:
            raw, tm = self._timed_get("book", ep)
            recv = tm["http_recv_ns"]
            snap = normalize_book(raw, ticker)
        except Exception as e:  # noqa: BLE001
            self._book_fail(g, ticker, f"poll_failed: {type(e).__name__}: {e}")
            return
        self._raw(g, ep, raw, recv, send_ns=tm["send_ns"], rtt_ns=tm["rtt_ns"], date=tm.get("date"))
        snap["seq"] = None
        snap.update(tm)
        src_ts = None
        inb = self.inbound_ns()
        if inb is not None:
            snap["inbound_ns"] = inb
            src_ts = min(tm["send_ns"], recv - inb)   # credited observation time: never after the request left
        self._append(g, "book", snap, src_ts_ns=src_ts)
        g.book_ok_at[ticker] = self._t()
        g.gap_open[ticker] = False

    def _book_fail(self, g: Game, ticker: str, reason: str) -> None:
        self._log(f"{g.game_id} {ticker} book {reason}")
        if not g.gap_open.get(ticker):
            g.gap_open[ticker] = True
            self._append(g, "gap", {"ticker": ticker, "reason": reason[:200]})

    def watchdog(self, g: Game, now: float) -> None:
        for tk, ok_at in g.book_ok_at.items():
            if tk == g.meta.primary_ticker and not g.gap_open[tk] and now - ok_at > BOOK_STALE_S:
                g.gap_open[tk] = True
                self._append(g, "gap", {"ticker": tk, "reason": "no_snapshot_10s"})

    def task_trades(self, g: Game) -> None:
        tk = g.meta.primary_ticker
        min_ts = g.last_trade_s if g.last_trade_s is not None else int(self._t()) - 5
        new: list[dict] = []
        cursor = None
        for _ in range(5):
            d = self._get("/markets/trades", ticker=tk, min_ts=min_ts, limit=1000, cursor=cursor)
            items = d.get("trades") or []
            new.extend(t for t in items if t.get("trade_id") and t["trade_id"] not in g.trade_ids)
            cursor = d.get("cursor")
            if not cursor or len(items) < 1000:
                break
        seen: set = set()
        uniq = []
        for t in new:
            if t["trade_id"] not in seen:
                seen.add(t["trade_id"])
                uniq.append(t)
        uniq.sort(key=lambda t: (t.get("created_time") or "", t["trade_id"]))
        for t in uniq:
            ts_ns = rfc3339_to_ns(t["created_time"]) if t.get("created_time") else None
            self._append(g, "trade", normalize_trade({**t, "ticker": t.get("ticker") or tk}), src_ts_ns=ts_ns, src_id=t["trade_id"])
            g.trade_ids.add(t["trade_id"])
            if ts_ns:
                g.last_trade_s = max(g.last_trade_s or 0, ts_ns // NS)

    def task_pbp(self, g: Game) -> None:
        mid = g.meta.mapping.get("milestone_id")
        ep = f"/live_data/milestone/{mid}/game_stats"
        gs, tm = self._timed_get("pbp", ep)
        recv = tm["http_recv_ns"]
        home_id, away_id = g.meta.home.team_id, g.meta.away.team_id
        cur: dict[str, tuple[dict, dict, int]] = {}
        for p in (gs.get("pbp") or {}).get("periods") or []:
            pn = p.get("period_number") or 0
            for e in p.get("events") or []:
                if e.get("play_id") is None:
                    continue
                cur[e["play_id"]] = (normalize_play(e, pn, home_id, away_id), e, pn)
        for pid, (norm, e, pn) in sorted(cur.items(), key=lambda kv: (kv[1][0]["period"], kv[1][0]["seq"], kv[0])):
            prev = g.plays.get(pid)
            g.misses[pid] = 0
            if prev is not None and not prev.get("deleted") and {k: v for k, v in prev.items() if k != "deleted"} == {k: v for k, v in norm.items() if k != "deleted"}:
                continue
            self._raw(g, ep, {"period_number": pn, "event": e}, recv, send_ns=tm["send_ns"], rtt_ns=tm["rtt_ns"], date=tm.get("date"))
            wc = e.get("wall_clock")
            self._append(g, "pbp", {**norm, **tm}, src_ts_ns=int(wc * NS) if isinstance(wc, (int, float)) else None, src_id=pid)
            g.plays[pid] = norm
        if not cur:  # an empty response is not evidence that plays were removed
            return
        for pid, prev in list(g.plays.items()):
            if pid in cur or prev.get("deleted"):
                continue
            g.misses[pid] = g.misses.get(pid, 0) + 1
            if g.misses[pid] >= 2:
                dele = {**prev, "deleted": True}
                wc = prev.get("src_wall_s")
                self._append(g, "pbp", {**dele, **tm}, src_ts_ns=int(wc * NS) if isinstance(wc, (int, float)) else None, src_id=pid)
                g.plays[pid] = dele

    def task_live(self, g: Game) -> None:
        d = self._get(f"/live_data/milestone/{g.meta.mapping.get('milestone_id')}")
        det = (d.get("live_data") or {}).get("details") or {}
        payload = {"home_pts": det.get("home_points"), "away_pts": det.get("away_points"), "period": det.get("period"),
                   "clock_s": clock_to_seconds(det.get("period_remaining_time")), "status": det.get("status"),
                   "last_play": det.get("last_play")}
        g.live_status = det.get("status")
        if payload != g.last_live:
            self._append(g, "live", payload)
            g.last_live = payload

    def task_status(self, g: Game) -> None:
        tk = g.meta.primary_ticker
        m = self._get(f"/markets/{tk}").get("market") or {}
        st, res = map_market_status(m.get("status"), m.get("result"))
        g.market_done = res is not None
        if (st, res) != g.last_status:
            self._append(g, "status", {"ticker": tk, "status": st, "result": res})
            g.last_status = (st, res)

    def task_heartbeat(self, g: Game) -> None:
        skew = None
        dh = getattr(self.client, "last_date_header", None)
        if dh:
            try:
                skew = int(round((self._t() - parsedate_to_datetime(dh).timestamp()) * 1000))
            except (TypeError, ValueError):
                skew = None
        self._append(g, "heartbeat", {"requests": int(getattr(self.client, "n_requests", 0)),
                                      "http_429": int(getattr(self.client, "n_429", 0)), "clock_skew_ms_est": skew,
                                      "latency": self.latency_summary()})

    def _interval(self, g: Game, task: str, now: float) -> float:
        if task == "book":
            return self.book_interval
        if task == "away_book":
            return self.away_book_interval
        if task == "trades":
            return self.trade_interval
        if task == "live":
            return self.live_interval
        if task == "status":
            return self.status_interval
        if task == "heartbeat":
            return self.heartbeat_interval
        # pbp: fast while live or about to start, slow before tip-off and after the game closed
        if g.live_status == "closed":
            return self.pre_pbp_interval
        if g.live_status == "live" or now >= g.start_s - 120:
            return self.pbp_interval
        return self.pre_pbp_interval

    def _run_task(self, g: Game, task: str) -> None:
        if task == "book":
            self.task_book(g, g.meta.primary_ticker)
        elif task == "away_book":
            self.task_book(g, g.meta.away.market_ticker)
        else:
            getattr(self, f"task_{task}")(g)

    # ---------------------------------------------------------------- scheduler
    def step(self, now: float | None = None) -> None:
        """Run everything that is due at `now`. Exceptions are contained per task."""
        now = self._t() if now is None else now
        if now >= self.next_discovery:
            self.next_discovery = now + self.discovery_every
            try:
                self.discover(now)
            except Exception as e:  # noqa: BLE001
                self._log(f"discovery error: {type(e).__name__}: {e}")
        for g in list(self.games.values()):
            try:
                if g.state == "pending":
                    if now > g.start_s + HARD_CAP_S:
                        g.state = "done"
                    elif now >= g.start_s - self.lead_s:
                        self.activate(g, now)
                if g.state == "active":
                    self._step_game(g, now)
            except Exception as e:  # noqa: BLE001
                self._log(f"{g.game_id} step error: {type(e).__name__}: {e}")

    def _step_game(self, g: Game, now: float) -> None:
        for task, due in sorted(g.due.items(), key=lambda kv: kv[1]):
            if due > now:
                continue
            try:
                self._run_task(g, task)
            except Exception as e:  # noqa: BLE001
                self._log(f"{g.game_id} {task} error: {type(e).__name__}: {e}")
            iv = self._interval(g, task, now)
            g.due[task] = due + iv if due + iv > now else now + iv
            if self.stop_requested:
                return
        self.watchdog(g, self._t())
        # stop rules
        if now > g.start_s + HARD_CAP_S:
            self.finish(g, "hard cap 5h past start")
            return
        if g.market_done and g.live_status == "closed":
            g.end_since = g.end_since if g.end_since is not None else now
            if now - g.end_since >= STOP_AFTER_DONE_S:
                self.finish(g, "settled and live closed")
        else:
            g.end_since = None

    def next_wakeup(self, now: float) -> float:
        dues = [self.next_discovery]
        for g in self.games.values():
            if g.state == "pending":
                dues.append(g.start_s - self.lead_s)
            elif g.state == "active":
                dues.extend(g.due.values())
        return min(dues)

    def run(self, duration_s: float | None = None, once: bool = False) -> None:
        t_end = self._t() + duration_s if duration_s is not None else None
        try:
            while not self.stop_requested:
                now = self._t()
                self.step(now)
                if once or (t_end is not None and self._t() >= t_end):
                    break
                wait = max(0.05, min(1.0, self.next_wakeup(self._t()) - self._t()))
                if t_end is not None:
                    wait = min(wait, max(0.0, t_end - self._t()))
                time.sleep(wait)
        finally:
            self.close()


# -------------------------------------------------------------------- analysis helpers
def pbp_lag_stats(log_path: str) -> dict:
    """Distribution of recv_ns - src_ts_ns (seconds) over first-sight (rev 0) pbp records with a source time.

    The batch of pbp records received at the first pbp poll after `meta` or a `recorder_restart` gap is a
    catch-up dump (plays that happened before we looked) and is excluded when it holds more than 5 plays.
    """
    recs = read_log(log_path, verify=False)
    catch_ns: int | None = None
    fresh = True
    batch: list[Record] = []
    lags: list[float] = []
    excluded = 0

    def flush() -> None:
        nonlocal excluded, batch
        if len(batch) > 5:
            excluded += len([r for r in batch if r.rev == 0 and r.src_ts_ns is not None])
        else:
            lags.extend((r.recv_ns - r.src_ts_ns) / NS for r in batch if r.rev == 0 and r.src_ts_ns is not None)
        batch = []

    for r in recs:
        if r.stream == "meta" or (r.stream == "gap" and r.payload.get("reason") == "recorder_restart"):
            fresh = True
            continue
        if r.stream != "pbp":
            continue
        if fresh:
            catch_ns, fresh = r.recv_ns, False
        if catch_ns is not None and r.recv_ns == catch_ns:
            batch.append(r)
            continue
        if batch:
            flush()
            catch_ns = None
        if r.rev == 0 and r.src_ts_ns is not None:
            lags.append((r.recv_ns - r.src_ts_ns) / NS)
    if batch:
        flush()
    lags.sort()
    n = len(lags)

    def q(p: float) -> float | None:
        return None if n == 0 else lags[min(n - 1, max(0, int(-(-p * n // 1)) - 1))]

    med = None if n == 0 else (lags[n // 2] if n % 2 else (lags[n // 2 - 1] + lags[n // 2]) / 2)
    return {"n": n, "median_s": med, "p90_s": q(0.90), "p99_s": q(0.99), "min_s": lags[0] if n else None,
            "max_s": lags[-1] if n else None, "excluded_catchup": excluded}


def book_staleness_stats(recs: list[Record], max_s: float = 60.0) -> dict:
    """Best-effort book staleness: lag between a trade's exchange timestamp and the first book poll received after
    it that reflects a change.

    Method, per trade record with a source timestamp T on ticker K: the baseline is the last book poll of K received
    at or before T (receipt = `http_recv_ns`, else `recv_ns`); the answer is (receipt of the first later poll of K
    whose yes_bids/yes_asks differ from the baseline) - T. A trade consumes resting size, so the book that follows it
    should differ. Caveats: other adds/cancels can change the book first, which shortens the lag (so this is closer
    to a lower bound on staleness), and a trade that is refilled at once may show no change at all. Trades with no
    baseline, no later change within `max_s`, or whose change would have to precede T are skipped. Compare with the
    rtt percentiles: lag well above the rtt means cached or lagging responses, not just transit time.
    """
    polls: dict[str, list[tuple[int, tuple]]] = {}
    for r in recs:
        if r.stream == "book" and r.payload.get("kind") == "snapshot":
            rv = int(r.payload.get("http_recv_ns") or r.recv_ns)
            key = (tuple(map(tuple, r.payload["yes_bids"])), tuple(map(tuple, r.payload["yes_asks"])))
            polls.setdefault(r.payload.get("ticker"), []).append((rv, key))
    lags: list[float] = []
    for r in recs:
        if r.stream != "trade" or r.src_ts_ns is None:
            continue
        seq = polls.get(r.payload.get("ticker"))
        if not seq:
            continue
        t = r.src_ts_ns
        base = None
        for rv, key in seq:
            if rv <= t:
                base = key
                continue
            if base is None:
                break
            if key != base:
                if (rv - t) / NS <= max_s:
                    lags.append((rv - t) / NS)
                break
    lags.sort()
    return {"n": len(lags), "p50_s": _pct(lags, 0.5), "p90_s": _pct(lags, 0.9), "p99_s": _pct(lags, 0.99)}


def latency_from_log(log_path: str) -> dict:
    """Latency summary of one recorded game from its log alone: per-stream rtt percentiles (book polls, and pbp
    records, i.e. polls that produced a change), the coarse clock-offset estimate versus the HTTP Date header
    (1 s resolution: +-500 ms, median only) and book staleness (see `book_staleness_stats`)."""
    recs = read_log(log_path, verify=False)
    rtt: dict[str, list[int]] = {"book": [], "pbp": []}
    offs: list[float] = []
    for r in recs:
        if r.stream in rtt and r.payload.get("rtt_ns") is not None:
            rtt[r.stream].append(int(r.payload["rtt_ns"]))
            o = _date_offset_ms(int(r.payload.get("http_recv_ns") or r.recv_ns), int(r.payload["rtt_ns"]), r.payload.get("date"))
            if o is not None:
                offs.append(o)
    offs.sort()
    return {"rtt": {k: _rtt_summary(v) for k, v in rtt.items()},
            "clock_offset_ms_est": None if not offs else round(_pct(offs, 0.5), 1), "clock_offset_n": len(offs),
            "clock_offset_note": "local minus server from HTTP Date, 1 s resolution: +-500 ms, median only",
            "book_staleness": book_staleness_stats(recs)}


# -------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    from .adapters.kalshi_rest import KalshiRest

    ap = argparse.ArgumentParser(description="Read-only forward recorder for Kalshi NBA game-winner markets")
    ap.add_argument("--out", default="data/live")
    ap.add_argument("--hours", type=float, default=6.0, help="run for this many hours")
    ap.add_argument("--rate", type=float, default=4.0, help="overall request budget per second")
    ap.add_argument("--book-interval", type=float, default=2.0)
    ap.add_argument("--pbp-interval", type=float, default=3.0)
    ap.add_argument("--lead-min", type=float, default=30.0)
    ap.add_argument("--inbound-floor-ms", type=float, default=None,
                    help="credit book polls with time min(send, receipt - max(floor, rolling p90 rtt)); omit for none")
    ap.add_argument("--once", action="store_true", help="one discovery plus one pass over due tasks, then exit")
    a = ap.parse_args(argv)
    rec = Recorder(KalshiRest(per_second=a.rate), a.out, book_interval=a.book_interval, pbp_interval=a.pbp_interval,
                   lead_min=a.lead_min, inbound_floor_ms=a.inbound_floor_ms)

    def stop(signum, frame):  # noqa: ARG001
        rec.stop_requested = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    rec.run(duration_s=a.hours * 3600, once=a.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
