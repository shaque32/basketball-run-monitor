import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from runmon.web.mock_provider import GAME_ID, MockProvider
from runmon.web.server import STATIC_DIR, make_server


class FakeClock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture()
def env():
    clock = FakeClock()
    prov = MockProvider(seed=7, clock=clock, prompt_mean_s=30.0, live_start=100)
    srv = make_server(prov, "127.0.0.1", 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, prov, clock
    srv.shutdown()
    srv.server_close()


def call(base, path, body=None):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, r.headers, raw
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def get(base, path):
    code, _, raw = call(base, path)
    return code, json.loads(raw)


def post(base, path, body):
    code, _, raw = call(base, path, body)
    return code, json.loads(raw)


def start(base, **kw):
    body = {"action": "start", "game_id": GAME_ID, "viewer": "t", "blinded": False, "market_visible_elsewhere": False}
    body.update(kw)
    code, r = post(base, "/api/session", body)
    assert code == 200, r
    return r["session_id"]


def test_games_and_state_contract(env):
    base, _, _ = env
    code, games = get(base, "/api/games")
    assert code == 200 and games[0].keys() >= {"game_id", "title", "origin", "tier", "status", "n_records"}
    assert games[0]["origin"] == "synthetic" and "SYNTHETIC" in games[0]["title"]
    code, st = get(base, f"/api/state?game_id={GAME_ID}&upto_n=150")
    assert code == 200
    assert st.keys() >= {"game_id", "title", "home", "away", "origin", "tier", "cursor_n", "cursor_ns", "n_records", "score",
                         "period", "clock_s", "last_play", "feed", "quotes", "decision", "position", "taps", "blinded"}
    assert st["cursor_n"] == 150 and st["blinded"] is False
    assert st["feed"].keys() >= {"pbp_age_s", "market_age_s", "market_status"}
    assert st["quotes"]["home"].keys() >= {"bid", "ask", "bid_size", "ask_size", "valid", "reason"}
    assert st["decision"]["reason_text"][0].startswith("Q")
    assert st["decision"]["decision_id"] and st["last_play"].keys() >= {"desc", "play_id", "recv_ns"}


def test_timeline_and_decision_contract_and_hiding(env):
    base, prov, _ = env
    k = 120
    code, tl = get(base, f"/api/timeline?game_id={GAME_ID}&upto_n={k}")
    assert code == 200
    assert tl.keys() >= {"plays", "quotes", "decisions", "taps", "arrivals", "n_records", "hidden_after_n"}
    assert tl["hidden_after_n"] == k
    assert all(p["n"] <= k for p in tl["plays"]) and all(d["n"] <= k for d in tl["decisions"])
    assert tl["plays"][0].keys() >= {"n", "recv_ns", "period", "clock_s", "desc", "home_pts", "away_pts", "team"}
    assert tl["decisions"][0].keys() >= {"n", "decision_id", "recv_ns", "action", "side", "reason_code", "headline"}
    cursor_ns = prov.recv[k]
    assert all(q["recv_ns"] <= cursor_ns for q in tl["quotes"])
    assert all(a["t_ns"] <= cursor_ns for a in tl["arrivals"])
    _, full = get(base, f"/api/timeline?game_id={GAME_ID}&upto_n={k}&reveal=true")
    assert len(full["plays"]) > len(tl["plays"]) and full["hidden_after_n"] is None
    assert {a["kind"] for a in full["arrivals"]} == {"entry", "exit"}
    # an ENTER decision with the horizon open: outcome hidden, then revealed
    enter = next(r for r in prov.decisions if r["decision"]["action"] == "ENTER" and r["n"] <= k and r["close_n"] > k)
    did = enter["decision"]["decision_id"]
    code, d = get(base, f"/api/decision?game_id={GAME_ID}&decision_id={did}&upto_n={k}")
    assert code == 200 and d["outcome"] is None and d["outcome_hidden_reason"] == "horizon_open"
    assert d["decision"]["decision_id"] == did
    _, d2 = get(base, f"/api/decision?game_id={GAME_ID}&decision_id={did}&upto_n={k}&reveal=true")
    assert d2["outcome"]["net_micro"] == enter["outcome"]["net_micro"] and d2["outcome_hidden_reason"] is None
    _, d3 = get(base, f"/api/decision?game_id={GAME_ID}&decision_id={did}&upto_n={enter['close_n']}")
    assert d3["outcome"] is not None
    # a decision in the future of the cursor is not returned
    future = next(r for r in prov.decisions if r["n"] > k)["decision"]["decision_id"]
    assert get(base, f"/api/decision?game_id={GAME_ID}&decision_id={future}&upto_n={k}")[0] == 404
    assert get(base, f"/api/decision?game_id={GAME_ID}&decision_id={future}&upto_n={k}&reveal=1")[0] == 200
    # state at the cursor shows no outcome and no future decision
    _, st = get(base, f"/api/state?game_id={GAME_ID}&upto_n={k}")
    assert "outcome" not in st["decision"] and st["decision"]["watermarks"]["record_n"] <= k


def test_action_mix(env):
    _, prov, _ = env
    acts = {r["decision"]["action"] for r in prov.decisions}
    assert acts == {"ENTER", "PASS", "ABSTAIN"}
    assert prov.n_records == 300


def test_taps_lock_server_time_and_tags_do_not_change_tap(env):
    base, prov, clock = env
    sid = start(base)
    clock.t += 1
    body = {"game_id": GAME_ID, "session_id": sid, "direction": "home", "kind": "spontaneous",
            "displayed": {"score_home": 1, "client_ts_ms": 1}}   # client time is reference only
    code, t1 = post(base, "/api/tap", body)
    assert code == 200 and t1["tap_id"]
    assert t1["recv_ns"] == int(clock.t * 1e9)               # stamped by the server clock, not the client
    code, t2 = post(base, "/api/tap", dict(body, direction="away"))
    assert t2["recv_ns"] > t1["recv_ns"]                      # monotone even with an identical clock reading
    before = json.dumps(prov.taps[0], sort_keys=True)
    code, r = post(base, "/api/tag", {"game_id": GAME_ID, "tap_id": t1["tap_id"], "confidence": 4,
                                      "reasons": ["energy / pace"], "note": "x"})
    assert code == 200 and r == {"ok": True}
    assert json.dumps(prov.taps[0], sort_keys=True) == before
    assert prov.tags[0]["recv_ns"] > t2["recv_ns"] and prov.tags[0]["confidence"] == 4
    _, tl = get(base, f"/api/timeline?game_id={GAME_ID}")
    assert {t["tap_id"] for t in tl["taps"]} == {t1["tap_id"], t2["tap_id"]}
    _, st = get(base, f"/api/state?game_id={GAME_ID}")
    assert st["taps"][0]["tags"][0]["note"] == "x"


def test_bad_inputs_400_and_404(env):
    base, _, _ = env
    sid = start(base, mode="practice")
    good = {"game_id": GAME_ID, "session_id": sid, "direction": "home", "kind": "spontaneous", "displayed": {}}
    for patch in ({"direction": "up"}, {"kind": "other"}, {"displayed": "x"}, {"session_id": "nope"},
                  {"direction": "skipped"}, {"kind": "prompted"}, {"prompt_id": "sess-0001-p0"}):
        assert post(base, "/api/tap", dict(good, **patch))[0] == 400, patch
    code, tap = post(base, "/api/tap", good)
    assert code == 200
    tagbase = {"game_id": GAME_ID, "tap_id": tap["tap_id"], "confidence": 3, "reasons": [], "note": ""}
    for patch in ({"confidence": 0}, {"confidence": 6}, {"confidence": "3"}, {"confidence": True}, {"reasons": "a"},
                  {"reasons": [1]}, {"note": 5}, {"tap_id": "tap-9999"}):
        assert post(base, "/api/tag", dict(tagbase, **patch))[0] == 400, patch
    assert post(base, "/api/tag", dict(tagbase, confidence=None))[0] == 200
    assert post(base, "/api/session", {"action": "bogus"})[0] == 400
    assert post(base, "/api/session", {"action": "start", "game_id": GAME_ID, "blinded": "yes"})[0] == 400
    assert get(base, f"/api/state?game_id={GAME_ID}&upto_n=abc")[0] == 400
    assert get(base, f"/api/state?game_id={GAME_ID}&upto_n=-1")[0] == 400
    assert get(base, f"/api/state?game_id={GAME_ID}&reveal=maybe")[0] == 400
    assert get(base, "/api/state")[0] == 400
    assert get(base, "/api/state?game_id=nope")[0] == 404
    assert get(base, "/api/timeline?game_id=nope")[0] == 404
    assert get(base, f"/api/decision?game_id={GAME_ID}&decision_id=zzz")[0] == 404
    assert post(base, "/api/tap", dict(good, game_id="nope"))[0] == 404
    assert get(base, "/api/nothing")[0] == 404
    code, _, raw = call(base, "/api/tap", None)
    assert code == 404                                       # GET on a POST route
    req = urllib.request.Request(base + "/api/tap", data=b"not json", method="POST")
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req)
    assert ei.value.code == 400 and "error" in json.loads(ei.value.read())


def test_prompts_follow_seeded_schedule_and_answers(env):
    base, prov, clock = env
    sid = start(base)
    sched = prov.prompt_schedule(sid)
    twin = MockProvider(seed=7, clock=FakeClock(), prompt_mean_s=30.0, live_start=100)
    twin_sid = twin.session({"action": "start", "game_id": GAME_ID})["session_id"]
    assert twin.prompt_schedule(twin_sid) == sched           # same seed, same schedule
    assert all(b - a >= 20 for a, b in zip(sched, sched[1:]))
    t0 = clock.t
    clock.t = t0 + sched[0] - 0.5
    assert get(base, f"/api/prompt?session_id={sid}") == (200, {})
    clock.t = t0 + sched[0] + 0.5
    code, p = get(base, f"/api/prompt?session_id={sid}")
    assert code == 200 and p["prompt_id"] == f"{sid}-p0" and p["due_in_s"] == 0
    tap = {"game_id": GAME_ID, "session_id": sid, "direction": "skipped", "kind": "prompted", "prompt_id": p["prompt_id"],
           "displayed": {}}
    assert post(base, "/api/tap", tap)[0] == 200
    assert post(base, "/api/tap", tap)[0] == 400             # already answered
    assert get(base, f"/api/prompt?session_id={sid}") == (200, {})
    clock.t = t0 + sched[1] + 0.5
    assert get(base, f"/api/prompt?session_id={sid}")[1]["prompt_id"] == f"{sid}-p1"
    clock.t = t0 + sched[1] + 29                             # p1 unanswered but still inside its window
    assert get(base, f"/api/prompt?session_id={sid}")[1]["prompt_id"] == f"{sid}-p1"
    assert get(base, "/api/prompt")[0] == 400
    assert get(base, "/api/prompt?session_id=nope")[0] == 400


def test_blinded_session(env):
    base, _, _ = env
    assert get(base, f"/api/state?game_id={GAME_ID}")[1]["blinded"] is False
    sid = start(base, blinded=True, market_visible_elsewhere=True, mode="practice")
    _, st = get(base, f"/api/state?game_id={GAME_ID}")
    assert st["blinded"] is True and st["decision"] is None and st["quotes"] is None and st["score"]
    assert post(base, "/api/session", {"action": "end", "session_id": sid})[0] == 200
    assert get(base, f"/api/state?game_id={GAME_ID}")[1]["blinded"] is False


def test_static_pages_served_and_offline():
    assert {p.name for p in STATIC_DIR.iterdir()} >= {"index.html", "tap.html", "dashboard.html", "timeline.html",
                                                       "style.css", "common.js", "tap.js", "dashboard.js", "timeline.js"}
    for f in STATIC_DIR.iterdir():
        txt = f.read_text()
        assert not re.search(r"https?://", txt), f"external URL reference in {f.name}"
        assert "//cdn" not in txt and "@import" not in txt


def test_static_over_http(env):
    base, _, _ = env
    for path, needle in (("/", "Basketball run monitor"), ("/tap", "NO READ"), ("/dashboard", "Dashboard"),
                         ("/timeline", "Timeline")):
        code, hdr, raw = call(base, path)
        assert code == 200 and "text/html" in hdr["Content-Type"] and needle in raw.decode()
    code, hdr, _ = call(base, "/static/common.js")
    assert code == 200 and "javascript" in hdr["Content-Type"]
    assert call(base, "/static/../server.py")[0] == 404
    assert call(base, "/static/%2e%2e/server.py")[0] == 404
    assert call(base, "/static/nope.js")[0] == 404


def test_session_modes_and_sync_over_http(env):
    base, prov, _ = env
    code, r = post(base, "/api/session", {"action": "start", "game_id": GAME_ID, "mode": "exam"})
    assert code == 400
    sid = start(base)                                           # no mode given: test mode
    _, st = get(base, f"/api/state?game_id={GAME_ID}")
    assert st["test_mode"] is True and st["score"] is None and st["clock_s"] is None and st["last_play"] is None
    assert get(base, f"/api/timeline?game_id={GAME_ID}")[1]["plays"] == []
    assert get(base, f"/api/decision?game_id={GAME_ID}&decision_id=zzz")[0] == 400
    code, r = post(base, "/api/session", {"action": "sync", "session_id": sid})
    assert code == 200 and r == {"ok": True}                    # nothing about the delay comes back
    assert prov.syncs[-1]["session_id"] == sid and prov.syncs[-1]["mode"] == "test"
    assert post(base, "/api/session", {"action": "sync"})[0] == 400
    assert post(base, "/api/session", {"action": "sync", "session_id": "nope"})[0] == 400
    code, t = post(base, "/api/tap", {"game_id": GAME_ID, "session_id": sid, "direction": "home", "kind": "spontaneous",
                                      "displayed": {"mode": "test"}})
    assert code == 200 and prov.taps[-1]["mode"] == "test" and prov.taps[-1]["shown"] == []
    post(base, "/api/session", {"action": "end", "session_id": sid})
    sp = start(base, mode="practice")
    _, st = get(base, f"/api/state?game_id={GAME_ID}")
    assert st["score"] is not None and "test_mode" not in st
    post(base, "/api/session", {"action": "end", "session_id": sp})
