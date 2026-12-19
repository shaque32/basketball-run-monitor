"""ReplayProvider: hiding rule, "what the system knew then", practice sessions, shapes, policies loader."""
import hashlib
import json
import os
import shutil
import threading
import urllib.request

import pytest

from runmon import demo
from runmon.core import EventLog, read_log
from runmon.policies import load_config, load_policies, mini_yaml
from runmon.replay import Engine
from runmon.web.mock_provider import MockProvider
from runmon.web.providers import PRACTICE_LABEL, ReplayProvider
from runmon.web.server import make_server

GID = demo.GAME_ID


class Clock:
    def __init__(self, t=1_900_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def time(self):
        return self.t


@pytest.fixture(scope="module")
def demo_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("demo")
    demo.run_demo(str(d))
    return d


@pytest.fixture(scope="module")
def log_path(demo_dir):
    return str(demo_dir / "logs" / f"{GID}.jsonl")


@pytest.fixture(scope="module")
def records(log_path):
    return read_log(log_path)


@pytest.fixture()
def prov(log_path):
    return ReplayProvider([log_path], demo.make_policies, clock=Clock())


def test_games_shape(prov, records):
    g = prov.games()
    assert g == [{"game_id": GID, "title": g[0]["title"], "origin": "synthetic", "tier": "book", "status": "replay",
                  "n_records": len(records)}]
    assert "SYNTHETIC" in g[0]["title"]


def test_nothing_after_cursor_is_returned(prov, records):
    N = len(records)
    for c in (0, 5, 120, 399, 400, 1000, 2500, N // 2, N - 2, N - 1):
        tl = prov.timeline(GID, c)
        st = prov.state(GID, c)
        cur_ns = records[c].recv_ns
        assert st["cursor_n"] == c and st["cursor_ns"] == cur_ns and tl["hidden_after_n"] == c
        assert all(p["n"] <= c and p["recv_ns"] <= cur_ns for p in tl["plays"])
        assert all(q["recv_ns"] <= cur_ns for q in tl["quotes"])
        assert all(d["n"] <= c and d["recv_ns"] <= cur_ns for d in tl["decisions"])
        assert all(t["n"] <= c for t in tl["taps"]) and all(t["n"] <= c for t in st["taps"])
        assert all(a["t_ns"] <= cur_ns for a in tl["arrivals"])
        if st["last_play"]:
            assert st["last_play"]["recv_ns"] <= cur_ns
        if st["decision"]:
            assert st["decision"]["watermarks"]["record_n"] <= c and st["decision"]["decision_ns"] <= cur_ns + 10 ** 9
        for t in st["taps"]:
            assert all(g["n"] <= c for g in t["tags"])
    # reveal shows the future, and only then
    early = prov.timeline(GID, 100)
    full = prov.timeline(GID, 100, reveal=True)
    assert len(full["plays"]) > len(early["plays"]) and full["hidden_after_n"] is None
    assert max(p["n"] for p in full["plays"]) > 100 >= max(p["n"] for p in early["plays"])


def test_future_decision_is_not_found(prov):
    tl = prov.timeline(GID, None)
    late = tl["decisions"][-1]
    with pytest.raises(LookupError):
        prov.decision(GID, late["decision_id"], 10)
    assert prov.decision(GID, late["decision_id"], 10, reveal=True)["decision"]["decision_id"] == late["decision_id"]


def test_outcome_hidden_while_horizon_open(prov, records):
    N = len(records)
    tl = prov.timeline(GID, None)
    enters = [d for d in tl["decisions"] if d["action"] == "ENTER" and d["policy_id"] == "demo_read"]
    assert enters
    checked = 0
    for dd in enters[:8] + tl["decisions"][:4]:
        did, n = dd["decision_id"], dd["n"]
        rev = prov.decision(GID, did, n, reveal=True)
        assert rev["outcome"] is not None and rev["outcome_hidden_reason"] is None
        hn = rev["outcome"]["horizon_close_n"]
        at = prov.decision(GID, did, n)
        assert at["outcome"] is None and at["outcome_hidden_reason"] == "horizon_open"
        if hn is not None and hn > n:
            before = prov.decision(GID, did, hn - 1)
            assert before["outcome"] is None and before["outcome_hidden_reason"] == "horizon_open"
        end = prov.decision(GID, did, N - 1)
        assert end["outcome"] is not None and end["outcome_hidden_reason"] is None
        # once shown it stays shown for any later cursor
        shown = False
        for c in range(n, N, 97):
            o = prov.decision(GID, did, c)["outcome"] is not None
            assert not (shown and not o)
            shown = shown or o
        # the shown outcome is the revealed outcome
        assert end["outcome"]["net_micro"] == rev["outcome"]["net_micro"]
        checked += 1
    assert checked >= 8


def test_entry_outcome_needs_attempt_resolved(prov, records):
    """A decision whose eight-possession window closed is still hidden while its attempt is unresolved."""
    tr = prov.tracks[GID]
    found = 0
    for d in tr.primary_decisions():
        if not d.attempt_id:
            continue
        n = tr.dec_n[d.decision_id]
        a = tr._attempt_for(d)
        res_n = tr.resolved_n[a.attempt_id]
        closed, out = tr.outcome_state(d, res_n - 1) if res_n - 1 >= n else (False, None)
        if res_n - 1 >= n:
            assert not closed
        closed_at, _ = tr.outcome_state(d, len(records) - 1)
        assert closed_at
        if a.exit_done_ns is not None:
            # never shown before the exit time
            for c in range(n, len(records), 53):
                if prov.decision(GID, d.decision_id, c)["outcome"] is not None:
                    assert a.exit_done_ns <= records[c].recv_ns
        found += 1
    assert found >= 3


def test_snapshot_equals_engine_fed_records_so_far(prov, records, log_path):
    N = len(records)
    pols, ex, fee = demo.make_policies()
    sample = sorted({0, 1, 2, 60, 398, 399, 400, 401, 777, 1500, 2301, 2302, 2600, 4000, N - 2, N - 1})
    # one reference engine, fed incrementally, compared at each sampled index
    eng = Engine(pols, ex, fee, "snapshot")
    done = 0
    for c in sample:
        while done <= c:
            eng.feed(records[done])
            done += 1
        st = prov.state(GID, c)
        sc = eng.state.score()
        le = eng.state.last_event()
        assert (st["score"]["home"], st["score"]["away"]) == sc
        assert (st["last_play"]["play_id"] if st["last_play"] else None) == (le["play_id"] if le else None)
        if le:
            assert st["period"] == le["period"] and st["clock_s"] == le["clock_s"]
        ns = records[c].recv_ns
        for side in ("home", "away"):
            q = eng.state.liq.quote(side, ns)
            got = st["quotes"][side]
            assert (got["bid"], got["ask"], got["bid_size"], got["ask_size"], got["valid"], got["reason"]) == (
                q.bid, q.ask, q.bid_size, q.ask_size, q.valid, q.reason), (c, side)
        assert eng.state.market_status == st["feed"]["market_status"]
        prim = [d for d in eng.decisions if d.policy_id == "demo_read"]
        got = st["decision"]["decision_id"] if st["decision"] else None
        assert got == (prim[-1].decision_id if prim else None)
        if prim:
            assert st["decision"]["action"] == prim[-1].action and st["decision"]["cap_pips"] == prim[-1].cap_pips
        if eng.state.last_pbp_recv_ns is not None:
            assert st["feed"]["pbp_age_s"] == round((ns - eng.state.last_pbp_recv_ns) / 1e9, 2)


def test_other_policies_in_decision_detail(prov):
    tl = prov.timeline(GID, None)
    d = tl["decisions"][0]
    r = prov.decision(GID, d["decision_id"], None)
    assert d["policy_id"] == "demo_read"
    assert {o["policy_id"] for o in r["other_policies"]} >= {"never_trade", "human_assisted"}
    assert r["decision"]["policy_id"] == "demo_read"


def test_shapes_match_mock(prov):
    m = MockProvider()
    mid = m.games()[0]["game_id"]
    ms, ps = m.state(mid, 150), prov.state(GID, 2500)
    assert set(ms) <= set(ps)
    assert set(m.timeline(mid, 150)) == set(prov.timeline(GID, 2500))
    for k in ("home", "away"):
        assert set(ms["quotes"][k]) <= set(ps["quotes"][k])
    md = next(d for d in m.timeline(mid, 250)["decisions"])
    assert set(m.decision(mid, md["decision_id"], 250)) <= set(prov.decision(GID, prov.timeline(GID, 2500)["decisions"][0]["decision_id"], 2500))
    tl = prov.timeline(GID, 2500)
    mt = m.timeline(mid, 250)
    for key in ("plays", "quotes", "decisions"):
        assert tl[key] and mt[key] and set(mt[key][0]) <= set(tl[key][0]), key
    assert tl["taps"] and {"n", "tap_id", "recv_ns", "direction", "kind"} <= set(tl["taps"][0])


def test_practice_session_is_in_memory_only(prov, log_path):
    before = hashlib.sha256(open(log_path, "rb").read()).hexdigest()
    clock = prov._clock
    sid = prov.session({"action": "start", "game_id": GID, "viewer": "me", "blinded": False,
                        "market_visible_elsewhere": False})["session_id"]
    r = prov.tap({"game_id": GID, "session_id": sid, "direction": "home", "kind": "spontaneous",
                  "displayed": {"cursor_n": 1000, "client_ts_ms": 5}})
    assert r["recv_ns"] == int(clock.t * 1e9)               # the provider's clock, not the client's
    prov.tag({"game_id": GID, "tap_id": r["tap_id"], "confidence": 3, "reasons": ["a"], "note": "x"})
    with pytest.raises(ValueError):
        prov.tag({"game_id": GID, "tap_id": "nope", "confidence": 3, "reasons": [], "note": ""})
    prov.session({"action": "end", "session_id": sid})
    assert [p["stream"] for p in prov.practice] == ["session", "tap", "tag", "session"]
    assert all(p["label"] == PRACTICE_LABEL for p in prov.practice)
    tap = prov.practice[1]["payload"]
    assert tap["displayed"]["cursor_n"] == 1000 and tap["feed"]["last_play_id"] and tap["book"]["home"]["bid"] is not None
    assert hashlib.sha256(open(log_path, "rb").read()).hexdigest() == before
    # visible at its cursor, hidden before it
    assert any(t["tap_id"] == r["tap_id"] for t in prov.state(GID, 1000)["taps"])
    assert not any(t["tap_id"] == r["tap_id"] for t in prov.state(GID, 999)["taps"])
    with pytest.raises(ValueError):
        prov.tap({"game_id": GID, "session_id": sid, "direction": "home", "kind": "spontaneous", "displayed": {}})


def test_blinded_practice_session_hides_prices(prov):
    sid = prov.session({"action": "start", "game_id": GID, "viewer": "", "blinded": True,
                        "market_visible_elsewhere": False, "mode": "practice"})["session_id"]
    st = prov.state(GID, 2500)
    assert st["blinded"] is True and st["quotes"] is None and st["decision"] is None and st["position"] is None
    assert st["score"]["home"] >= 0
    assert prov.timeline(GID, 2500)["quotes"] == []
    with pytest.raises(ValueError):
        prov.decision(GID, prov.timeline(GID, 2500)["decisions"] and "x", 2500)
    prov.session({"action": "end", "session_id": sid})
    assert prov.state(GID, 2500)["quotes"] is not None


def test_prompt_schedule_is_seeded_and_independent_of_the_game(log_path):
    a = ReplayProvider([log_path], demo.make_policies, clock=Clock(), seed=3, prompt_mean_s=120.0)
    b = ReplayProvider([log_path], demo.make_policies, clock=Clock(), seed=3, prompt_mean_s=120.0)
    sa = a.session({"action": "start", "game_id": GID, "viewer": "", "blinded": False, "market_visible_elsewhere": False})["session_id"]
    sb = b.session({"action": "start", "game_id": GID, "viewer": "", "blinded": False, "market_visible_elsewhere": False})["session_id"]
    assert sa == sb and a.prompt_schedule(sa) == b.prompt_schedule(sb)
    sched = a.prompt_schedule(sa)
    gaps = [y - x for x, y in zip([0.0] + sched, sched)]
    assert min(gaps) >= 60.0 and 60 < sum(gaps) / len(gaps) < 200
    clk = a._clock
    assert a.prompt(sa) == {}
    clk.t += sched[0] + 1
    p = a.prompt(sa)
    assert p["prompt_id"].startswith(sa + "-p") and p["due_in_s"] == 0.0
    assert any(x["stream"] == "prompt" for x in a.practice)
    n_prompts = sum(x["stream"] == "prompt" for x in a.practice)
    a.prompt(sa)
    assert sum(x["stream"] == "prompt" for x in a.practice) == n_prompts      # logged once
    a.tap({"game_id": GID, "session_id": sa, "direction": "skipped", "kind": "prompted", "prompt_id": p["prompt_id"], "displayed": {}})
    assert a.practice[-1]["payload"]["direction"] == "skipped"
    clk.t += 31                       # unanswered prompts expire and the next one is not due yet
    assert a.prompt(sa) == {}
    with pytest.raises(ValueError):
        a.tap({"game_id": GID, "session_id": sa, "direction": "home", "kind": "prompted", "prompt_id": p["prompt_id"], "displayed": {}})


def test_liquidity_mode_autodetect(tmp_path, records):
    path = str(tmp_path / "bf.jsonl")
    with EventLog(path, origin="backfill") as lg:
        for r in records:
            if r.stream in ("meta", "pbp"):
                lg.append(r.stream, r.payload, recv_ns=r.recv_ns, src_id=r.src_id, src_ts_ns=r.src_ts_ns)
    p = ReplayProvider([path], demo.make_policies)
    assert p.tracks[GID].state.mode == "prints"
    assert p.games()[0]["tier"] == "prints"
    q = ReplayProvider([path], demo.make_policies, liquidity_mode="snapshot")
    assert q.tracks[GID].state.mode == "snapshot"


def test_http_end_to_end(prov):
    srv = make_server(prov, "127.0.0.1", 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        def get(path):
            with urllib.request.urlopen(base + path, timeout=10) as r:
                return json.loads(r.read())
        assert get("/api/games")[0]["game_id"] == GID
        st = get(f"/api/state?game_id={GID}&upto_n=1000")
        assert st["cursor_n"] == 1000
        tl = get(f"/api/timeline?game_id={GID}&upto_n=1000")
        did = tl["decisions"][-1]["decision_id"]
        assert get(f"/api/decision?game_id={GID}&decision_id={did}&upto_n=1000")["outcome"] is None
        assert get(f"/api/decision?game_id={GID}&decision_id={did}&upto_n=1000&reveal=true")["outcome"] is not None
        assert b"timeline" in urllib.request.urlopen(base + "/timeline").read().lower()
    finally:
        srv.shutdown()
        srv.server_close()


# ----------------------------------------------------------------------------------- policies loader
def test_unfitted_fallback_is_labelled(tmp_path):
    pols, ex, fee, info = load_policies(str(tmp_path / "nomodels"), str(tmp_path / "nosel.json"))
    assert info["fitted"] is False and "UNFITTED" in info["label"]
    assert [p.cfg.policy_id for p in pols] == ["VD_unfitted", "VP_unfitted", "never_trade_unfitted", "E_tap_unfitted"]
    assert info["primary"] == "VD_unfitted" and info["config_hash"] == load_config()[1]
    e = pols[3].cfg
    assert e.trigger == "both" and e.require_tap_agreement and pols[2].cfg.never_trade
    assert ex.lot_centi == 1000 and ex.hold_ns == 120 * 10 ** 9 and ex.outbound_ns == 250_000_000


def test_fitted_set_uses_frozen_files(tmp_path):
    md = tmp_path / "models"
    md.mkdir()
    shutil.copy("experiments/001/models/FD.json", md / "FD.json")
    lin = {"intercept": 0.0, "coef": [0.0]}
    (md / "VD.json").write_text(json.dumps({"kind": "direct", "model_id": "VD_direct", "features": ["a_margin"], "impute": {},
                                            "scale": {}, "lot_centi": 1000, "required": ["b_mid"], "home": lin, "away": lin}))
    (md / "shot_values.json").write_text(json.dumps({"fg2": 1.0, "fg3": 1.0, "ft": 0.7}))
    sel = tmp_path / "sel.json"
    cfg, h = load_config()
    sel.write_text(json.dumps({"chosen_buffer": {"VB": 1.0, "VC": 1.0, "VD": 0.05, "VP": 0.30}, "benchmark": "never_trade",
                               "challenger": "VD", "config_hash": h}))
    pols, ex, fee, info = load_policies(str(md), str(sel))
    assert info["fitted"] is True and info["warnings"] == []
    assert [p.cfg.policy_id for p in pols] == ["VD", "VP", "never_trade", "E_tap"]
    assert pols[0].cfg.buffer_micro == 50_000 and pols[1].cfg.buffer_micro == 300_000 and pols[3].cfg.buffer_micro == 300_000
    assert pols[0].version["forecaster"] == "FD_ridge" and info["value_models"]["VD"] == "VD_direct"
    assert info["shot_values"] == {"fg2": 1.0, "fg3": 1.0, "ft": 0.7}


def test_mini_yaml_matches_pyyaml():
    import os

    for d in ("experiments/001", "experiments/001r"):
        p = f"{d}/config.yaml"
        if os.path.exists(p):
            assert mini_yaml(open(p).read()) == load_config(p)[0], p
