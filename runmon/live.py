"""Forward paper mode: the recorder with the SAME decision and accounting code attached.

`LiveRunner` owns a `runmon.recorder.Recorder`. Every record the recorder appends to a game's log is fed, in
receipt order, to a per-game `Engine` (liquidity mode "snapshot"), exactly as `runmon.replay.run_replay` feeds a
stored log. Every `DecisionRecord` is appended at decision time to

    <out>/decisions/<game_id>.jsonl      append-only, flushed and fsynced at once: the frozen forward predictions,
                                         passes and abstentions included
    <out>/outcomes/<game_id>.jsonl       written when the game ends (`replay.build_outcomes` on the finished log)
    <out>/timing.jsonl                   measured compute time per decision plus play-by-play lag statistics and, per
                                         finished game, a `latency` row (rtt percentiles, clock offset, book staleness)

Paper only. The only network access is the recorder's read-only client; nothing here can place an order.

Restart: the first record seen for a game rebuilds its engine by replaying the existing log. Decisions already on
disk are not appended again (dedupe by decision_id). A decision that the rebuild produces but that is not on disk
(a crash between record and decision) is appended with `late_replay: true` so nobody mistakes it for a live one.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

from .core import NS, EventLog, Record, read_log
from .recorder import Recorder, latency_from_log, pbp_lag_stats
from .replay import Engine
from .web.providers import GameTrack


class _LockedRecorder(Recorder):
    """Recorder whose every append holds the runner lock, so records written for viewers (taps, tags, sessions)
    can never interleave with the recorder's own appends in the same hash-chained log."""

    def __init__(self, *a, lock, **kw):
        super().__init__(*a, **kw)
        self._append_lock = lock

    def _append(self, g, stream, payload, src_ts_ns=None, src_id=None):
        with self._append_lock:
            return super()._append(g, stream, payload, src_ts_ns, src_id)


class LiveRunner:
    def __init__(self, out_dir: str, policies_factory, client=None, clock=time, paper: bool = True, rate: float = 4.0,
                 recorder_kwargs: dict | None = None, liquidity_mode: str = "snapshot", stream=None,
                 inbound_floor_ms: float = 1000.0):
        self.out = out_dir
        self.factory = policies_factory
        self.clock = clock
        self.paper = paper
        self.liquidity_mode = liquidity_mode
        self.err = stream if stream is not None else sys.stderr
        self.lock = threading.RLock()
        self.tracks: dict[str, GameTrack] = {}
        self.finalized: set[str] = set()
        self.seen: dict[str, set[str]] = {}
        self.errors = 0
        self._closing = False
        self.stop_event = threading.Event()  # set by stop(); wakes the loop's sleep at once
        self.started_s: float | None = None
        self.ended = False  # True once run() has returned (after close and finalize)
        self.end_reason: str | None = None
        self.dec_dir = os.path.join(out_dir, "decisions")
        self.out_dir_outcomes = os.path.join(out_dir, "outcomes")
        self.timing_path = os.path.join(out_dir, "timing.jsonl")
        for d in (self.dec_dir, self.out_dir_outcomes):
            os.makedirs(d, exist_ok=True)
        if client is None:
            from .adapters.kalshi_rest import KalshiRest

            client = KalshiRest(per_second=rate)
        # Conservative book timing: a poll is credited at min(send, receipt - max(floor, rolling p90 rtt)), so the poll
        # "after" an order's arrival must have been sent after it (see runmon/recorder.py). The decision engine reads
        # that credited time from the record's src_ts_ns, so offline replay of the log reproduces it exactly.
        rk = {"inbound_floor_ms": inbound_floor_ms, **(recorder_kwargs or {})}
        self.recorder = _LockedRecorder(client, out_dir, clock=clock, on_record=self._on_record, lock=self.lock,
                                        stream=stream, **rk)

    # ------------------------------------------------------------------ small accessors (thread-safe)
    def now_ns(self) -> int:
        return self.recorder._now_ns()

    def track(self, game_id) -> GameTrack:
        with self.lock:
            tr = self.tracks.get(game_id)
            if tr is None:
                raise LookupError(f"unknown game_id {game_id!r}")
            return tr

    def game_status(self, game_id) -> str:
        with self.lock:
            g = self.recorder.games.get(game_id)
            if game_id in self.finalized or (g is not None and g.state == "done"):
                return "finished"
            return "recording" if g is not None and g.state == "active" else "scheduled"

    def games_info(self) -> list[dict]:
        with self.lock:
            return [{"game_id": gid, "title": tr.title(), "origin": tr.recs[0].origin if tr.recs else "live",
                     "tier": tr.state.liq.tier, "status": self.game_status(gid), "n_records": tr.n_records}
                    for gid, tr in sorted(self.tracks.items())]

    def decisions(self, game_id) -> list:
        with self.lock:
            return list(self.track(game_id).decisions)

    # ------------------------------------------------------------------ record intake
    def _new_track(self, gid: str, rec: Record) -> GameTrack:
        pols, ex, fee = self.factory()
        skw = getattr(self.factory, "state_kwargs", None)
        eng = Engine(pols if self.paper else [], ex, fee, self.liquidity_mode, state_kwargs=skw)
        tr = GameTrack(eng)
        self.tracks[gid] = tr
        path = os.path.join(self.dec_dir, f"{gid}.jsonl")
        seen: set[str] = set()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            seen.add(json.loads(line)["decision_id"])
                        except (ValueError, KeyError):
                            pass
        self.seen[gid] = seen
        log_path = self.recorder._log_path(gid)
        if os.path.exists(log_path):
            for r in read_log(log_path, verify=False):
                if r.n < rec.n:
                    self._persist(gid, tr.feed(r), replayed=True)
        return tr

    def _on_record(self, gid: str, rec: Record) -> None:
        try:
            with self.lock:
                tr = self.tracks.get(gid) or self._new_track(gid, rec)
                if rec.n < tr.n_records:
                    return
                decs = tr.feed(rec)
                self._persist(gid, decs, replayed=False)
                if decs:
                    self._timing(gid, tr, rec, decs)
        except Exception as e:  # noqa: BLE001 - the recorder must keep recording
            self.errors += 1
            print(f"[live] engine error on {gid} n={rec.n}: {type(e).__name__}: {e}", file=self.err, flush=True)

    def _persist(self, gid: str, decs: list, replayed: bool) -> None:
        if not decs:
            return
        seen = self.seen[gid]
        fresh = [d for d in decs if d.decision_id not in seen]
        if not fresh:
            return
        with open(os.path.join(self.dec_dir, f"{gid}.jsonl"), "a", encoding="utf-8") as f:
            for d in fresh:
                f.write(json.dumps(dict(d.to_dict(), written_ns=self.now_ns(), late_replay=bool(replayed)),
                                   sort_keys=True) + "\n")
                seen.add(d.decision_id)
            f.flush()
            os.fsync(f.fileno())

    def _timing(self, gid: str, tr: GameTrack, rec: Record, decs: list) -> None:
        lag = (rec.recv_ns - rec.src_ts_ns) / NS if (rec.stream == "pbp" and rec.src_ts_ns) else None
        self._write_timing({"kind": "decision_compute", "game_id": gid, "record_n": rec.n, "recv_ns": rec.recv_ns,
                            "trigger_stream": rec.stream, "n_decisions": len(decs),
                            "policies": [d.policy_id for d in decs], "feed_wall_ms": round(tr.last_feed_ns / 1e6, 3),
                            "assumed_compute_ms": [round(d.decision_ns - d.feature_cutoff_ns) / 1e6 for d in decs][:1],
                            "pbp_lag_s": lag})

    def _write_timing(self, row: dict) -> None:
        with open(self.timing_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
            f.flush()

    # ------------------------------------------------------------------ records written for viewers
    def append_record(self, game_id: str, stream: str, payload_or_builder):
        """Append one human record (tap, tag, session, prompt) to the game's real log, stamped with this machine's
        receipt time, and feed it to the engine like any other record. `payload_or_builder` may be a callable
        (track, recv_ns) -> payload evaluated under the lock at the stamping instant."""
        with self.lock:
            tr = self.track(game_id)
            g = self.recorder.games.get(game_id)
            if g is None:
                raise ValueError("game is not being recorded")
            recv = max(self.now_ns(), g.last_recv_ns, g.log._last_recv if g.log is not None else 0)
            payload = payload_or_builder(tr, recv) if callable(payload_or_builder) else payload_or_builder
            if g.state == "active" and g.log is not None:
                rec = g.log.append(stream, payload, recv_ns=recv)
                g.last_recv_ns = rec.recv_ns
            elif os.path.exists(self.recorder._log_path(game_id)):
                with EventLog(self.recorder._log_path(game_id), origin="live") as lg:
                    rec = lg.append(stream, payload, recv_ns=max(recv, lg._last_recv))
            else:
                raise ValueError("game is not being recorded")
            self._on_record(game_id, rec)
            return rec

    # ------------------------------------------------------------------ end of game
    def finalize(self, gid: str) -> None:
        with self.lock:
            tr = self.tracks.get(gid)
            if tr is None or gid in self.finalized:
                return
            tr.finish(True)
            self._persist(gid, [], replayed=False)
            rows = tr._outcomes()
            path = os.path.join(self.out_dir_outcomes, f"{gid}.jsonl")
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                for d in tr.decisions:
                    f.write(json.dumps(dict(rows[d.decision_id], origin=tr.state.origin), sort_keys=True) + "\n")
            os.replace(path + ".tmp", path)
            try:
                lag = pbp_lag_stats(self.recorder._log_path(gid))
            except Exception as e:  # noqa: BLE001
                lag = {"error": f"{type(e).__name__}: {e}"}
            self._write_timing({"kind": "pbp_lag", "game_id": gid, "stats": lag, "n_decisions": len(tr.decisions)})
            try:
                lat = latency_from_log(self.recorder._log_path(gid))
            except Exception as e:  # noqa: BLE001
                lat = {"error": f"{type(e).__name__}: {e}"}
            self._write_timing({"kind": "latency", "game_id": gid, "stats": lat,
                                "inbound_floor_ms": self.recorder.inbound_floor_ns / 1e6 if self.recorder.inbound_floor_ns is not None else None})
            self.finalized.add(gid)

    def _poll_finished(self) -> None:
        with self.lock:
            for gid, g in list(self.recorder.games.items()):
                if g.state == "done" and gid in self.tracks and gid not in self.finalized:
                    if g.market_done or not self._closing:
                        self.finalize(gid)

    # ------------------------------------------------------------------ main loop
    def step(self, now: float | None = None) -> None:
        self.recorder.step(now)
        self._poll_finished()

    def stop(self) -> None:
        self.recorder.stop_requested = True
        self.stop_event.set()

    def run(self, hours: float | None = None, once: bool = False) -> None:
        """Run until stopped. `hours` None (or 0 or less) means until stop() is called. Discovery is scheduled by the
        recorder (every `discovery_every` seconds, forever), so with no games due this loop makes one cheap
        wake-up a second at most and no requests between discoveries."""
        if hours is not None and hours <= 0:
            hours = None
        self.started_s = self.clock.time()
        t_end = self.clock.time() + hours * 3600 if hours is not None else None
        reason = "stopped"
        try:
            while not self.recorder.stop_requested:
                self.step()
                now = self.clock.time()
                if once:
                    reason = "once"
                    break
                if t_end is not None and now >= t_end:
                    reason = "hours limit reached"
                    break
                wait = max(0.05, min(1.0, self.recorder.next_wakeup(now) - now))
                if t_end is not None:
                    wait = min(wait, max(0.0, t_end - now))
                self.stop_event.wait(wait)
        finally:
            try:
                self.close()
            finally:
                self.end_reason = reason
                self.ended = True

    def health(self) -> dict:
        with self.lock:
            now = self.clock.time()
            ok = self.recorder.last_ok_s
            recording = sorted(gid for gid, g in self.recorder.games.items() if g.state == "active")
            return {"recorder_alive": not self.ended, "loop_ended": self.ended, "end_reason": self.end_reason,
                    "started_s": self.started_s, "now_s": now, "last_poll_s": ok,
                    "last_poll_age_s": None if ok is None else round(max(0.0, now - ok), 3),
                    "games_recording": recording, "n_games_known": len(self.recorder.games),
                    "errors": self.errors}

    def close(self) -> None:
        self._closing = True
        self.recorder.close()
        self._poll_finished()
