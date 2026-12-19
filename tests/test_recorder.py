import copy
import gzip
import json
import os
import time as _time
from datetime import datetime, timezone

import pytest

from runmon.core import read_log
from runmon.recorder import Recorder, map_market_status, pbp_lag_stats

FX = os.path.join(os.path.dirname(__file__), "fixtures", "kalshi")
HOME, AWAY = "KXNBAGAME-26DEC01ATLMIA-MIA", "KXNBAGAME-26DEC01ATLMIA-ATL"
GID = "KXNBAGAME-26DEC01ATLMIA"
T0 = datetime(2026, 12, 2, 0, 10, tzinfo=timezone.utc).timestamp()  # start 00:30Z is 20 min ahead
START = T0 + 1200


def load(n):
    with open(os.path.join(FX, n)) as f:
        return json.load(f)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def time(self):
        return self.t

    def time_ns(self):
        return int(round(self.t * 1e9))


BOOK = {"orderbook_fp": {"yes_dollars": [["0.4000", "10.00"], ["0.4200", "13.00"]],
                         "no_dollars": [["0.5500", "5.00"], ["0.5700", "8.00"]]}}


def ev(pid, seq, desc="Jump ball", hp=0, ap=0, wc=None, clock="12:00", etype="opentip"):
    e = {"play_id": pid, "sequence": seq, "clock": clock, "event_type": etype, "attribution": "a17e4a68-2999-4f60-b67e-3e80aa9e198b",
         "home_points": hp, "away_points": ap, "description": desc, "type": "basketball_play"}
    if wc is not None:
        e["wall_clock"] = wc
    return e


def gs(*events):
    return {"pbp": {"periods": [{"period_number": 1, "events": list(reversed(events))}]}}


class FakeClient:
    def __init__(self, ms, event):
        self.ms, self.event = ms, event
        self.n_requests = 0
        self.n_429 = 0
        self.last_date_header = None
        self.book = {HOME: BOOK, AWAY: BOOK}
        self.fail_book: set[str] = set()
        self.gs = gs()
        self.trades: list[dict] = []
        self.market = {"status": "active", "result": ""}
        self.live = {"home_points": 0, "away_points": 0, "period": 0, "period_remaining_time": "12:00", "status": "scheduled",
                     "last_play": "", "provider": "txodds"}
        self.calls: list[tuple] = []

    def get(self, path, retries=7, **params):
        self.n_requests += 1
        self.calls.append((path, params))
        if path == "/milestones":
            return {"milestones": [self.ms], "cursor": ""}
        if path == f"/events/{GID}":
            return self.event
        if path.endswith("/orderbook"):
            tk = path.split("/")[2]
            if tk in self.fail_book:
                raise RuntimeError("boom")
            return self.book[tk]
        if path == "/markets/trades":
            return {"trades": list(reversed(self.trades)), "cursor": ""}
        if path.startswith("/markets/"):
            return {"market": dict(self.market)}
        if path.endswith("/game_stats"):
            return copy.deepcopy(self.gs)
        if path.startswith("/live_data/milestone/"):
            return {"live_data": {"details": dict(self.live)}}
        raise AssertionError(path)


def make(tmp_path, **kw):
    ms = load("milestone_atl_mia.json")
    clock = Clock()
    cl = FakeClient(ms, load("event_atl_mia.json"))
    out = str(tmp_path / "live")
    rec = Recorder(cl, out, clock=clock, lead_min=30, **kw)
    return rec, cl, clock, out


def run(rec, clock, seconds, dt=1.0):
    end = clock.t + seconds
    while clock.t < end:
        clock.t += dt
        rec.step(clock.t)


def logpath(out):
    return os.path.join(out, "logs", f"{GID}.jsonl")


def recs(out, stream=None):
    r = read_log(logpath(out), verify=True)
    return [x for x in r if stream is None or x.stream == stream]


def test_meta_book_and_normalisation(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    seen = []
    rec.on_record = lambda gid, r: seen.append((gid, r.stream))
    run(rec, clock, 10)
    rec.close()
    r = recs(out)
    assert r[0].stream == "meta" and r[0].payload["primary_ticker"] == HOME
    assert r[0].payload["provider"] == "txodds"
    assert all(x.stream != "meta" for x in r[1:])
    books = [x for x in r if x.stream == "book"]
    home = [b for b in books if b.payload["ticker"] == HOME]
    away = [b for b in books if b.payload["ticker"] == AWAY]
    assert len(home) >= 4 and 1 <= len(away) <= 2
    p = home[0].payload
    assert p["kind"] == "snapshot" and p["normalized"] is True and p["seq"] is None
    assert p["yes_bids"] == [[4200, 1300], [4000, 1000]]
    assert p["yes_asks"] == [[4300, 800], [4500, 500]]
    assert home[0].src_ts_ns is None
    assert len(seen) == len(r) and seen[0] == (GID, "meta")
    assert r[0].origin == "live"


def test_failed_book_one_gap_then_resync(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    run(rec, clock, 6)
    cl.fail_book.add(HOME)
    run(rec, clock, 16)  # longer than the 10 s staleness bound: still only one gap
    cl.fail_book.clear()
    run(rec, clock, 6)
    cl.fail_book.add(HOME)
    run(rec, clock, 4)
    rec.close()
    r = recs(out)
    gaps = [x for x in r if x.stream == "gap" and x.payload["ticker"] == HOME]
    assert len(gaps) == 2  # one per outage, the second only after a successful snapshot
    i0 = r.index(gaps[0])
    i1 = r.index(gaps[1])
    between = [x for x in r[i0:i1] if x.stream == "book" and x.payload["ticker"] == HOME]
    assert between, "snapshots resume after the first gap"
    assert gaps[0].payload["reason"].startswith("poll_failed")


def test_watchdog_gap_when_stale(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    run(rec, clock, 3)
    g = rec.games[GID]
    g.due["book"] = clock.t + 1000  # book task stalls (e.g. rate limited)
    run(rec, clock, 14)
    rec.close()
    gaps = [x for x in recs(out, "gap") if x.payload["ticker"] == HOME]
    assert len(gaps) == 1 and gaps[0].payload["reason"] == "no_snapshot_10s"


def test_pbp_new_revised_deleted_dupes(tmp_path):
    rec, cl, clock, out = make(tmp_path, pbp_interval=1.0, pre_pbp_interval=1.0)
    A = ev("p:1", 1, "Jump ball", wc=int(T0))
    B = ev("p:2", 2, "Shot", wc=int(T0) + 1, etype="twopointmade", hp=2)
    cl.gs = gs(A, B)
    run(rec, clock, 3)
    n1 = len(recs(out, "pbp"))
    assert n1 == 2
    run(rec, clock, 3)  # duplicate responses add nothing
    assert len(recs(out, "pbp")) == 2
    B2 = ev("p:2", 2, "Shot (corrected)", wc=int(T0) + 1, etype="twopointmade", hp=2)
    cl.gs = gs(A, B2)
    run(rec, clock, 3)
    pb = recs(out, "pbp")
    b = [x for x in pb if x.src_id == "p:2"]
    assert [x.rev for x in b] == [0, 1] and b[1].payload["desc"] == "Shot (corrected)"
    # B vanishes: one miss is not enough, two consecutive are
    cl.gs = gs(A)
    run(rec, clock, 1)
    assert not any(x.payload["deleted"] for x in recs(out, "pbp"))
    run(rec, clock, 1)
    d = [x for x in recs(out, "pbp") if x.payload["deleted"]]
    assert len(d) == 1 and d[0].src_id == "p:2" and d[0].rev == 2
    run(rec, clock, 4)
    assert len([x for x in recs(out, "pbp") if x.payload["deleted"]]) == 1
    assert b[0].src_ts_ns == (int(T0) + 1) * 10**9
    # raw plays: 2 new + 1 changed
    rec.close()
    with gzip.open(os.path.join(out, "raw", f"{GID}.raw.jsonl.gz"), "rt") as f:
        lines = [json.loads(x) for x in f]
    plays = [x for x in lines if x["endpoint"].endswith("/game_stats")]
    assert len(plays) == 3 and all({"recv_ns", "endpoint", "body"} <= set(x) for x in plays)
    assert any(x["endpoint"] == f"/markets/{HOME}/orderbook" for x in lines)


def test_pbp_lag_stats(tmp_path):
    rec, cl, clock, out = make(tmp_path, pbp_interval=1.0, pre_pbp_interval=1.0)
    run(rec, clock, 2)
    evs = []
    for i in range(1, 5):
        evs.append(ev(f"p:{i}", i, wc=int(clock.t) - 2 * i))
        cl.gs = gs(*evs)
        run(rec, clock, 2)
    rec.close()
    s = pbp_lag_stats(logpath(out))
    assert s["n"] == 4 and s["median_s"] is not None and s["p90_s"] >= s["median_s"] and s["p99_s"] >= s["p90_s"]
    assert s["min_s"] >= 2


def test_trades_deduped_and_ordered(tmp_path):
    rec, cl, clock, out = make(tmp_path)

    def tr(i, t):
        return {"trade_id": f"t{i}", "ticker": HOME, "created_time": t, "yes_price_dollars": "0.4200", "count_fp": "3.00",
                "taker_outcome_side": "yes", "is_block_trade": False}

    cl.trades = [tr(2, "2026-12-02T00:10:03.500000Z"), tr(1, "2026-12-02T00:10:03.100000Z")]
    run(rec, clock, 6)
    cl.trades.append(tr(3, "2026-12-02T00:10:09.000001Z"))
    run(rec, clock, 12)
    rec.close()
    t = recs(out, "trade")
    assert [x.src_id for x in t] == ["t1", "t2", "t3"]
    assert t[0].payload == {"ticker": HOME, "yes_price": 4200, "count": 300, "taker_side": "yes", "block": False}
    assert t[0].src_ts_ns == int(T0) * 10**9 + 3_100_000_000
    trade_calls = [p for (path, p) in cl.calls if path == "/markets/trades"]
    assert trade_calls[0]["ticker"] == HOME and trade_calls[-1]["min_ts"] >= trade_calls[0]["min_ts"]


def test_status_to_settled_and_stop(tmp_path):
    rec, cl, clock, out = make(tmp_path, status_interval=5, live_interval=5)
    run(rec, clock, 12)
    cl.market = {"status": "finalized", "result": "yes"}
    cl.live["status"] = "closed"
    run(rec, clock, 30)
    st = recs(out, "status")
    assert [(x.payload["status"], x.payload["result"]) for x in st] == [("active", None), ("settled", "yes")]
    assert rec.games[GID].state == "active"
    run(rec, clock, 620)
    assert rec.games[GID].state == "done"
    n = len(recs(out))
    run(rec, clock, 30)
    assert len(recs(out)) == n


def test_live_stream_on_change_only(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    run(rec, clock, 20)
    n1 = len(recs(out, "live"))
    assert n1 == 1
    cl.live.update(home_points=2, period=1, period_remaining_time="11:30", status="live")
    run(rec, clock, 12)
    lv = recs(out, "live")
    assert len(lv) == 2 and lv[1].payload["clock_s"] == 690 and lv[1].payload["status"] == "live"
    rec.close()


def test_heartbeat(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    cl.last_date_header = "Wed, 02 Dec 2026 00:10:20 GMT"
    run(rec, clock, 70)
    rec.close()
    hb = recs(out, "heartbeat")
    assert len(hb) >= 2 and set(hb[0].payload) == {"requests", "http_429", "clock_skew_ms_est", "latency"}
    assert hb[-1].payload["requests"] > hb[0].payload["requests"]
    assert isinstance(hb[0].payload["clock_skew_ms_est"], int)


def test_restart_gap_not_second_meta(tmp_path):
    rec, cl, clock, out = make(tmp_path, pbp_interval=1.0, pre_pbp_interval=1.0)
    tr = {"trade_id": "t1", "ticker": HOME, "created_time": "2026-12-02T00:10:03.100000Z", "yes_price_dollars": "0.4200",
          "count_fp": "3.00", "taker_outcome_side": "yes", "is_block_trade": False}
    cl.trades = [tr]
    cl.gs = gs(ev("p:1", 1, wc=int(T0)))
    run(rec, clock, 8)
    rec.close()
    n_before = len(recs(out))
    rec2 = Recorder(cl, out, clock=clock, lead_min=30, pbp_interval=1.0, pre_pbp_interval=1.0)
    run(rec2, clock, 8)
    rec2.close()
    r = recs(out)
    assert len([x for x in r if x.stream == "meta"]) == 1
    gaps = [x for x in r if x.stream == "gap" and x.payload["reason"] == "recorder_restart"]
    assert len(gaps) == 1 and gaps[0].n >= n_before
    assert len([x for x in r if x.stream == "trade"]) == 1  # no duplicate after restart
    assert len([x for x in r if x.stream == "pbp"]) == 1


def test_schedule_records_rejected_mapping_once(tmp_path):
    rec, cl, clock, out = make(tmp_path, discovery_every=5)
    cl.event["event"]["markets"].append(copy.deepcopy(cl.event["event"]["markets"][0]))
    run(rec, clock, 20)
    lines = [json.loads(x) for x in open(os.path.join(out, "_schedule.jsonl"))]
    assert len(lines) == 1  # decision unchanged across rediscoveries
    assert lines[0]["decision"] == "rejected" and lines[0]["game_id"] == GID
    assert any(x.startswith("two_markets") for x in lines[0]["reasons"])
    assert not os.path.exists(logpath(out))
    # fixing the event flips the decision and the change is recorded
    cl.event["event"]["markets"].pop()
    run(rec, clock, 12)
    lines = [json.loads(x) for x in open(os.path.join(out, "_schedule.jsonl"))]
    assert [x["decision"] for x in lines] == ["rejected", "ok"]
    rec.close()


def test_task_exception_does_not_crash(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    orig = cl.get

    def bad(path, retries=7, **p):
        if path.endswith("/game_stats") or path == "/markets/trades":
            raise RuntimeError("down")
        return orig(path, retries, **p)

    cl.get = bad
    run(rec, clock, 10)
    rec.close()
    assert len(recs(out, "book")) > 0


def test_not_before_lead_window(tmp_path):
    rec, cl, clock, out = make(tmp_path)
    rec.lead_s = 5 * 60  # start is 20 min away
    run(rec, clock, 30)
    assert not os.path.exists(logpath(out))
    clock.t = START - 200
    rec.step(clock.t)
    run(rec, clock, 3)
    assert os.path.exists(logpath(out))
    rec.close()


def test_map_market_status():
    assert map_market_status("active", "") == ("active", None)
    assert map_market_status("finalized", "no") == ("settled", "no")
    assert map_market_status("determined", "yes") == ("settled", "yes")
    assert map_market_status("closed", "") == ("closed", None)
    assert map_market_status("inactive", "") == ("paused", None)
