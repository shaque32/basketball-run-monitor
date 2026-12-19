"""LiveRunner: the same decision code runs forward as offline; LiveProvider writes taps into the real log."""
import json
import os
import shutil

import pytest

from runmon import demo
from runmon.core import read_log
from runmon.live import LiveRunner
from runmon.policies import make_factory
from runmon.replay import build_outcomes, run_replay
from runmon.web.providers import LiveProvider

from test_recorder import GID as FX_GID
from test_recorder import FakeClient, Clock, T0, START, load, make

DEMO = demo.GAME_ID


@pytest.fixture(scope="module")
def demo_log(tmp_path_factory):
    d = tmp_path_factory.mktemp("livedemo")
    demo.run_demo(str(d))
    return str(d / "logs" / f"{DEMO}.jsonl")


@pytest.fixture(scope="module")
def records(demo_log):
    return read_log(demo_log)


def _runner(out, factory=demo.make_policies):
    # no network: the client is never called when records are injected directly
    return LiveRunner(str(out), factory, client=object(), clock=Clock())


def _lines(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(x) for x in f if x.strip()]


def _core(d):
    return {k: v for k, v in d.items() if k not in ("written_ns", "late_replay")}


def test_forward_decisions_equal_offline_replay(tmp_path, records):
    pols, ex, fee = demo.make_policies()
    off = run_replay(records, pols, ex, fee, liquidity_mode="snapshot")
    runner = _runner(tmp_path / "live")
    for r in records:
        runner._on_record(DEMO, r)
    assert runner.errors == 0
    fwd = _lines(tmp_path / "live" / "decisions" / f"{DEMO}.jsonl")
    assert [d["decision_id"] for d in fwd] == [d.decision_id for d in off.decisions]
    for f, o in zip(fwd, off.decisions):
        assert (f["action"], f["side"], f["cap_pips"], f["reason_code"], f["policy_id"]) == (o.action, o.side, o.cap_pips, o.reason_code, o.policy_id)
        assert _core(f) == o.to_dict()            # byte-for-byte the same decision, passes included
        assert f["late_replay"] is False and f["written_ns"] > 0
    assert any(d["action"] == "ENTER" for d in fwd) and any(d["action"] == "PASS" for d in fwd)
    # the brokers end in the same place
    tr = runner.track(DEMO)
    for pid, b in off.brokers.items():
        assert tr.engine.brokers[pid].summary() == b.summary()
    # outcomes written when the game ends equal the offline outcomes
    runner.finalize(DEMO)
    rows = _lines(tmp_path / "live" / "outcomes" / f"{DEMO}.jsonl")
    off_rows, _ = build_outcomes(records, off.decisions, off.brokers)
    assert [r["decision_id"] for r in rows] == [r["decision_id"] for r in off_rows]
    assert [r["basketball"] for r in rows] == [r["basketball"] for r in off_rows]
    assert [r["attempt"] for r in rows] == [r["attempt"] for r in off_rows]
    assert all(r["origin"] == "synthetic" for r in rows)


def test_decisions_are_written_at_decision_time(tmp_path, records):
    runner = _runner(tmp_path / "live")
    path = tmp_path / "live" / "decisions" / f"{DEMO}.jsonl"
    size, first_seen = 0, None
    for r in records:
        runner._on_record(DEMO, r)
        now = path.stat().st_size if path.exists() else 0
        if now > size and first_seen is None:
            first_seen = r.n
            # on disk, flushed, before the next record is fed
            assert _lines(path)[0]["watermarks"]["record_n"] == r.n
        size = now
        if first_seen is not None and r.n > first_seen + 400:
            break
    assert first_seen is not None


def test_restart_does_not_duplicate_decisions(tmp_path, records, demo_log):
    out = tmp_path / "live"
    os.makedirs(out / "logs")
    shutil.copy(demo_log, out / "logs" / f"{DEMO}.jsonl")      # the recorder's log (already on disk at restart)
    k = len(records) // 2
    r1 = _runner(out)
    for r in records[:k]:
        r1._on_record(DEMO, r)
    n1 = len(_lines(out / "decisions" / f"{DEMO}.jsonl"))
    assert n1 > 0
    r2 = _runner(out)                       # restart: rebuilds the engine from the log on the first record
    for r in records[k:]:
        r2._on_record(DEMO, r)
    lines = _lines(out / "decisions" / f"{DEMO}.jsonl")
    ids = [d["decision_id"] for d in lines]
    assert len(ids) == len(set(ids))
    pols, ex, fee = demo.make_policies()
    off = run_replay(records, pols, ex, fee)
    assert ids == [d.decision_id for d in off.decisions]
    assert not any(d["late_replay"] for d in lines)
    # a decision lost before it reached the disk is re-created and labelled late
    p = out / "decisions" / f"{DEMO}.jsonl"
    keep = lines[:-3]
    p.write_text("".join(json.dumps(d, sort_keys=True) + "\n" for d in keep))
    r3 = _runner(out)
    r3._on_record(DEMO, records[-1])
    after = _lines(p)
    assert len(after) == len(lines) and [d["late_replay"] for d in after[-3:]] == [True] * 3


def test_timing_file(tmp_path, records):
    runner = _runner(tmp_path / "live")
    for r in records:
        runner._on_record(DEMO, r)
    runner.finalize(DEMO)
    rows = _lines(tmp_path / "live" / "timing.jsonl")
    comp = [r for r in rows if r["kind"] == "decision_compute"]
    assert comp and all(r["feed_wall_ms"] > 0 and r["n_decisions"] >= 1 for r in comp)
    assert [r["kind"] for r in rows[-2:]] == ["pbp_lag", "latency"] and rows[-1]["game_id"] == DEMO


# ------------------------------------------------------------------------------ with the real recorder loop
def _live(tmp_path, steps=40):
    ms = load("milestone_atl_mia.json")
    clock = Clock()
    cl = FakeClient(ms, load("event_atl_mia.json"))
    out = str(tmp_path / "live")
    runner = LiveRunner(out, make_factory(), client=cl, clock=clock, recorder_kwargs={"lead_min": 30})
    for _ in range(steps):
        clock.t += 1.0
        runner.step(clock.t)
    return runner, clock, out


def _log(out):
    return read_log(os.path.join(out, "logs", f"{FX_GID}.jsonl"), verify=True)


def test_tap_is_appended_with_server_time_and_triggers_E_tap(tmp_path):
    runner, clock, out = _live(tmp_path)
    prov = LiveProvider(runner, clock=clock.time)
    assert prov.games()[0]["game_id"] == FX_GID and prov.games()[0]["status"] == "recording"
    sid = prov.session({"action": "start", "game_id": FX_GID, "viewer": "v", "blinded": False,
                        "market_visible_elsewhere": False})["session_id"]
    clock.t += 5
    r = prov.tap({"game_id": FX_GID, "session_id": sid, "direction": "home", "kind": "spontaneous",
                  "displayed": {"score_home": 0, "score_away": 0, "period": 1, "clock": "12:00", "client_ts_ms": 1}})
    assert r["recv_ns"] == int(round(clock.t * 1e9))              # server receipt time
    clock.t += 3
    prov.tag({"game_id": FX_GID, "tap_id": r["tap_id"], "confidence": 4, "reasons": ["x"], "note": "n"})
    prov.session({"action": "end", "session_id": sid})
    log = _log(out)                                               # chain verified: nothing interleaved or backdated
    tap = next(x for x in log if x.stream == "tap")
    assert tap.recv_ns == r["recv_ns"] and tap.origin == "live"
    p = tap.payload
    assert p["tap_id"] == r["tap_id"] and p["session_id"] == sid and p["kind"] == "spontaneous" and p["prompt_id"] is None
    assert p["direction"] == "home" and p["blinded"] is False and p["displayed"]["clock"] == "12:00"
    assert set(p["feed"]) >= {"score", "period", "clock_s", "last_play_id", "pbp_age_s"}
    assert set(p["book"]) == {"home", "away"} and p["book"]["home"]["bid"] == 4200 and p["book"]["home"]["ask"] == 4300
    assert p["book"]["away"] == {"bid": 5700, "ask": 5800}
    streams = [x.stream for x in log]
    assert streams.index("session") < streams.index("tap") < streams.index("tag") and streams.count("session") == 2
    assert [x.payload["action"] for x in log if x.stream == "session"] == ["start", "end"]
    # the tap triggered the human-assisted policy at the tap's receipt time
    dec = [d for d in _lines(os.path.join(out, "decisions", f"{FX_GID}.jsonl")) if d["trigger"]["kind"] == "tap"]
    # fitted 001r policies once experiments/001r holds its models and frozen selection, otherwise the unfitted set
    assert len(dec) == 1 and dec[0]["policy_id"] in ("E_tap", "E_tap_unfitted")
    assert dec[0]["watermarks"]["record_n"] == tap.n and dec[0]["watermarks"]["recv_ns"] == tap.recv_ns
    st = prov.state(FX_GID)
    assert st["taps"][0]["tap_id"] == r["tap_id"] and st["taps"][0]["tags"][0]["confidence"] == 4
    assert st["status"] == "recording"


def test_session_with_zero_calls_is_logged(tmp_path):
    runner, clock, out = _live(tmp_path, steps=15)
    prov = LiveProvider(runner, clock=clock.time)
    sid = prov.session({"action": "start", "game_id": FX_GID, "viewer": "", "blinded": False,
                        "market_visible_elsewhere": True})["session_id"]
    clock.t += 2
    prov.session({"action": "end", "session_id": sid})
    sess = [x.payload for x in _log(out) if x.stream == "session"]
    assert [s["action"] for s in sess] == ["start", "end"] and sess[0]["market_visible_elsewhere"] is True
    assert not [x for x in _log(out) if x.stream == "tap"]


def test_blinded_session_hides_prices(tmp_path):
    runner, clock, out = _live(tmp_path)
    prov = LiveProvider(runner, clock=clock.time)
    open_st = prov.state(FX_GID)
    assert open_st["quotes"]["home"]["bid"] == 4200 and open_st["blinded"] is False
    sid = prov.session({"action": "start", "game_id": FX_GID, "viewer": "", "blinded": True,
                        "market_visible_elsewhere": False})["session_id"]
    st = prov.state(FX_GID)
    assert st["blinded"] is True and st["quotes"] is None and st["decision"] is None and st["position"] is None
    assert "score" in st and prov.timeline(FX_GID)["quotes"] == []
    r = prov.tap({"game_id": FX_GID, "session_id": sid, "direction": "away", "kind": "spontaneous", "displayed": {}})
    tap = next(x for x in _log(out) if x.stream == "tap")
    assert tap.payload["blinded"] is True and tap.payload["book"]["home"]["bid"] == 4200     # recorded, never shown
    prov.session({"action": "end", "session_id": sid})
    assert prov.state(FX_GID)["quotes"] is not None and r["tap_id"]


def test_prompts_are_logged_when_shown(tmp_path):
    runner, clock, out = _live(tmp_path, steps=15)
    prov = LiveProvider(runner, clock=clock.time, seed=11, prompt_mean_s=100.0)
    sid = prov.session({"action": "start", "game_id": FX_GID, "viewer": "", "blinded": False,
                        "market_visible_elsewhere": False})["session_id"]
    sched = prov.prompt_schedule(sid)
    assert min(y - x for x, y in zip([0.0] + sched, sched)) >= 60.0
    assert prov.prompt(sid) == {}
    clock.t += sched[0] + 0.5
    p = prov.prompt(sid)
    assert p["prompt_id"] == f"{sid}-p0"
    assert prov.prompt(sid)["prompt_id"] == p["prompt_id"]
    assert [x.payload for x in _log(out) if x.stream == "prompt"] == [{"prompt_id": p["prompt_id"], "session_id": sid}]
    prov.tap({"game_id": FX_GID, "session_id": sid, "direction": "skipped", "kind": "prompted", "prompt_id": p["prompt_id"], "displayed": {}})
    t = [x for x in _log(out) if x.stream == "tap"][0]
    assert t.payload["direction"] == "skipped" and t.payload["kind"] == "prompted" and t.payload["prompt_id"] == p["prompt_id"]
    # a skipped prompt does not trigger a decision
    assert not [d for d in _lines(os.path.join(out, "decisions", f"{FX_GID}.jsonl")) if d["trigger"]["kind"] == "tap"]


def test_unknown_game_and_bad_input(tmp_path):
    runner, clock, out = _live(tmp_path, steps=15)
    prov = LiveProvider(runner, clock=clock.time)
    with pytest.raises(LookupError):
        prov.state("nope")
    with pytest.raises(ValueError):
        prov.tap({"game_id": FX_GID, "session_id": "ghost", "direction": "home", "kind": "spontaneous", "displayed": {}})
    with pytest.raises(LookupError):
        prov.session({"action": "start", "game_id": "nope"})


def test_test_mode_session_hides_game_state_and_logs_sync(tmp_path):
    """Experiment 003: a new session is in test mode unless asked otherwise; the screen gets no score, clock,
    last play or decision; SYNC is a session record stamped with the server's receipt time and returns nothing
    about the measured delay; every tap records the mode and what was shown."""
    runner, clock, out = _live(tmp_path)
    prov = LiveProvider(runner, clock=clock.time)
    assert prov.state(FX_GID)["score"] is not None
    sid = prov.session({"action": "start", "game_id": FX_GID, "viewer": "", "blinded": True,
                        "market_visible_elsewhere": False})["session_id"]
    st = prov.state(FX_GID)
    assert st["test_mode"] is True and st["score"] is None and st["clock_s"] is None and st["period"] is None
    assert st["last_play"] is None and st["home"]["code"] and st["away"]["code"]
    tl = prov.timeline(FX_GID)
    assert tl["plays"] == [] and tl["decisions"] == [] and tl["quotes"] == []
    clock.t += 4
    r = prov.session({"action": "sync", "session_id": sid})
    assert r == {"ok": True}
    clock.t += 2
    prov.tap({"game_id": FX_GID, "session_id": sid, "direction": "home", "kind": "spontaneous", "displayed": {"mode": "test"}})
    prov.session({"action": "end", "session_id": sid})
    log = _log(out)
    sess = [x for x in log if x.stream == "session"]
    assert [x.payload["action"] for x in sess] == ["start", "sync", "end"]
    assert sess[0].payload["mode"] == "test" and sess[0].payload["shown"] == []
    assert sess[1].recv_ns == int(round((clock.t - 2) * 1e9)) and sess[1].payload["session_id"] == sid
    tap = next(x for x in log if x.stream == "tap")
    assert tap.payload["mode"] == "test" and tap.payload["shown"] == [] and tap.payload["market_visible_elsewhere"] is False
    assert prov.state(FX_GID)["score"] is not None                 # session over: the dashboard shows the game again
    with pytest.raises(ValueError):
        prov.session({"action": "sync", "session_id": sid})        # ended session
    sp = prov.session({"action": "start", "game_id": FX_GID, "mode": "practice"})["session_id"]
    assert prov.state(FX_GID)["score"] is not None
    prov.tap({"game_id": FX_GID, "session_id": sp, "direction": "away", "kind": "spontaneous", "displayed": {}})
    tap2 = [x for x in _log(out) if x.stream == "tap"][-1]
    assert tap2.payload["mode"] == "practice" and tap2.payload["shown"] == ["score", "clock", "last_play"]
    with pytest.raises(ValueError):
        prov.session({"action": "start", "game_id": FX_GID, "mode": "exam"})
