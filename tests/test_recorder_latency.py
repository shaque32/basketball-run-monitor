"""Book poll timing, the conservative inbound bound, and the latency summary."""
import os

from runmon.book import BookLiquidity
from runmon.core import NS, EventLog, read_log
from runmon.live import LiveRunner
from runmon.recorder import Recorder, book_staleness_stats, latency_from_log

from test_recorder import AWAY, BOOK, GID, HOME, FakeClient, Clock, T0, load, logpath, run

A = 1_000 * NS   # an order arrives at this wall time (synthetic)


class TimedClock(Clock):
    def monotonic_ns(self):
        return int(round(self.t * 1e9))


class TimedClient(FakeClient):
    """FakeClient that reports its own request timing like KalshiRest.last_timing."""
    rtt_s = 0.2
    date = "Tue, 01 Dec 2026 23:59:59 GMT"

    def __init__(self, *a, clock, **kw):
        super().__init__(*a, **kw)
        self.clock = clock
        self.last_timing = None

    def get(self, path, retries=7, **params):
        t0 = self.clock.t
        out = super().get(path, retries, **params)
        self.last_timing = {"send_mono_ns": int(t0 * 1e9), "recv_mono_ns": int((t0 + self.rtt_s) * 1e9),
                            "send_wall_ns": int(t0 * 1e9), "recv_wall_ns": int((t0 + self.rtt_s) * 1e9), "date": self.date}
        return out


def _make(tmp_path, floor=None, rtt=0.2):
    clock = TimedClock()
    cl = TimedClient(load("milestone_atl_mia.json"), load("event_atl_mia.json"), clock=clock)
    cl.rtt_s = rtt
    rec = Recorder(cl, str(tmp_path / "live"), clock=clock, lead_min=30, inbound_floor_ms=floor)
    return rec, cl, clock, str(tmp_path / "live")


def _books(out):
    return [r for r in read_log(logpath(out), verify=True) if r.stream == "book"]


def test_book_records_carry_timing_and_chain_verifies(tmp_path):
    rec, cl, clock, out = _make(tmp_path)
    run(rec, clock, 10)
    rec.close()
    bs = _books(out)
    assert bs
    for r in bs:
        p = r.payload
        assert p["rtt_ns"] == int(0.2 * 1e9) and p["http_recv_ns"] - p["send_ns"] == p["rtt_ns"]
        assert p["recv_mono_ns"] - p["send_mono_ns"] == p["rtt_ns"] and p["date"] == cl.date
        assert r.src_ts_ns is None and "inbound_ns" not in p     # legacy mode: no credited time


def test_inbound_bound_uses_floor_and_rolling_p90(tmp_path):
    rec, cl, clock, out = _make(tmp_path, floor=1000.0, rtt=0.2)
    run(rec, clock, 6)
    assert rec.inbound_ns() == 1_000_000_000
    cl.rtt_s = 3.0                                    # slow responses push the bound above the floor
    run(rec, clock, 40, dt=1.0)
    rec.close()
    bs = _books(out)
    assert bs[0].payload["inbound_ns"] == 1_000_000_000
    assert bs[-1].payload["inbound_ns"] >= 3_000_000_000
    for r in bs:                                      # credited time never later than the request send time
        assert r.src_ts_ns <= r.payload["send_ns"]
        assert r.src_ts_ns <= r.payload["http_recv_ns"] - r.payload["inbound_ns"]


def test_latency_summary_and_clock_offset(tmp_path):
    rec, cl, clock, out = _make(tmp_path)
    run(rec, clock, 10)
    s = rec.latency_summary()
    assert s["rtt"]["book"]["p50_ms"] == 200.0 and s["rtt"]["book"]["p99_ms"] == 200.0 and s["rtt"]["book"]["n"] >= 3
    assert s["clock_offset_ms_est"] is not None and "1 s resolution" in s["clock_offset_note"]
    rec.close()
    lat = latency_from_log(logpath(out))
    assert lat["rtt"]["book"]["p90_ms"] == 200.0
    hb = [r for r in read_log(logpath(out)) if r.stream == "heartbeat"]
    assert hb and hb[-1].payload["latency"]["rtt"]["book"]["n"] >= 1


def test_works_with_client_without_timing(tmp_path):
    from test_recorder import make
    rec, cl, clock, out = make(tmp_path, inbound_floor_ms=1000.0)
    run(rec, clock, 6)
    rec.close()
    r = [x for x in read_log(logpath(out)) if x.stream == "book"][0]
    assert r.payload["rtt_ns"] == 0 and r.src_ts_ns == r.payload["http_recv_ns"] - 1_000_000_000


def _snap(log, t_recv, send, asks, floor=1 * NS):
    rec_t = t_recv
    p = {"ticker": "T", "kind": "snapshot", "normalized": True, "yes_bids": [[400, 1000]], "yes_asks": asks,
         "send_ns": send, "rtt_ns": rec_t - send, "http_recv_ns": rec_t, "inbound_ns": floor}
    return log.append("book", p, recv_ns=rec_t, src_ts_ns=min(send, rec_t - floor))


def _liq(tmp_path, polls, name="x"):
    path = str(tmp_path / f"{name}.jsonl")
    log = EventLog(path, origin="live")
    for recv, send, asks in polls:
        _snap(log, recv, send, asks)
    log.close()
    liq = BookLiquidity("snapshot")
    for r in read_log(path):
        liq.on_record(r)
    return liq


ASK = [[600, 1000]]


def test_poll_sent_before_arrival_cannot_witness_fill(tmp_path):
    # poll 1 before; poll 2 was SENT 0.3 s before the order arrived but RECEIVED 0.4 s after it
    liq = _liq(tmp_path, [(A - 5 * NS, A - 5 * NS - 10**8, ASK), (A + int(0.4 * NS), A - int(0.3 * NS), ASK)])
    t = liq.take("yes", "buy", A, 100, None)
    assert t.status == "pending" and t.reason == "await_next_snapshot"


def test_poll_sent_after_arrival_can_witness_fill(tmp_path):
    liq = _liq(tmp_path, [(A - 5 * NS, A - 5 * NS - 10**8, ASK), (A + int(3.2 * NS), A + 3 * NS, ASK)])
    t = liq.take("yes", "buy", A, 100, None)
    assert t.status == "filled"


def test_staleness_stat(tmp_path):
    log = EventLog(str(tmp_path / "s.jsonl"), origin="live")
    for recv, asks in [(95, ASK), (101, ASK), (103, ASK), (105, [[600, 500]]), (107, [[600, 500]])]:
        log.append("book", {"ticker": "T", "kind": "snapshot", "yes_bids": [], "yes_asks": asks, "http_recv_ns": recv * NS},
                   recv_ns=recv * NS)
    log.append("trade", {"ticker": "T", "yes_price": 600, "count": 5, "taker_side": "yes", "block": False}, recv_ns=110 * NS,
               src_ts_ns=100 * NS, src_id="x")
    log.close()
    st = book_staleness_stats(read_log(str(tmp_path / "s.jsonl")))
    assert st["n"] == 1 and st["p50_s"] == 5.0


def test_live_runner_defaults_floor_1s(tmp_path):
    r = LiveRunner(str(tmp_path / "o"), lambda: None, client=object(), clock=Clock())
    assert r.recorder.inbound_floor_ns == 1_000_000_000
    r2 = LiveRunner(str(tmp_path / "o2"), lambda: None, client=object(), clock=Clock(), inbound_floor_ms=2500)
    assert r2.recorder.inbound_floor_ns == 2_500_000_000
