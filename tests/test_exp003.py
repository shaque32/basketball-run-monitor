"""Experiment 003 machinery on SYNTHETIC taps (software test only; synthetic logs never enter a real look).

A synthetic game reuses the demo game's play-by-play and books; sessions, syncs and taps are placed by the test."""
import copy
import json
import os
import shutil
import tempfile

import numpy as np
import pytest
import yaml

from runmon import demo
from runmon import exp003 as X
from runmon.core import NS, EventLog
from runmon.eval.guards import FixtureLeak, SealedTestReused

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL = os.path.join(ROOT, "experiments", "003")
FREEZE_NS = X._ns_of("2026-12-19T12:00:00Z")


# ----------------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def base_items():
    items = demo.build_records(demo.build_game())
    human = ("session", "tap", "tag", "prompt")
    return [it for it in items if it[3] not in human]


def _exp_dir(tmp, looks=(40, 80, 120)):
    d = tmp / "exp003"
    (d / "models").mkdir(parents=True)
    shutil.copy(os.path.join(REAL, "models", "context_m8.json"), d / "models" / "context_m8.json")
    shutil.copy(os.path.join(REAL, "hurdles.json"), d / "hurdles.json")
    cfg = yaml.safe_load(open(os.path.join(REAL, "config.yaml")))
    cfg["looks"]["counted_taps"] = list(looks)
    cfg["stats"] = {"n_boot": 2000, "n_perm": 500, "seed": 7}
    yaml.safe_dump(cfg, open(d / "config.yaml", "w"))
    return str(d)


class Game:
    """Synthetic game log builder: demo pbp and books shifted to a chosen wall time, plus human records."""

    def __init__(self, base_items, gid, shift_ns):
        self.gid, self.shift = gid, shift_ns
        self.items = []
        for recv_ms, rank, o, stream, payload, src_id, src_ts in base_items:
            payload = copy.deepcopy(payload)
            if stream == "meta":
                payload["game_id"] = gid
            if stream == "pbp" and isinstance(payload.get("src_wall_s"), (int, float)):
                payload["src_wall_s"] = payload["src_wall_s"] + shift_ns / NS
            self.items.append((demo._ns(recv_ms) + shift_ns, rank, o, stream, payload, src_id,
                               None if src_ts is None else src_ts + shift_ns))
        self.pbp = [(it[0], it[6], it[4]) for it in self.items if it[3] == "pbp"]
        self.n_s = 0
        self.n_t = 0

    def add(self, t_ns, stream, payload):
        self.items.append((t_ns, 9, len(self.items) + 10_000, stream, payload, None, None))

    def session(self, t_ns, mode="test", blinded=True, price_visible=False):
        self.n_s += 1
        sid = f"{self.gid}-s{self.n_s}"
        p = {"session_id": sid, "action": "start", "viewer": "", "blinded": blinded,
             "market_visible_elsewhere": price_visible, "game_id": self.gid}
        if mode is not None:
            p["mode"] = mode
        self.add(t_ns, "session", p)
        return sid

    def sync(self, t_ns, sid):
        self.add(t_ns, "session", {"session_id": sid, "action": "sync", "game_id": self.gid})

    def tap(self, t_ns, sid, direction, kind="spontaneous", prompt_id=None, reasons=None):
        self.n_t += 1
        tid = f"{self.gid}-t{self.n_t}"
        self.add(t_ns, "tap", {"tap_id": tid, "session_id": sid, "kind": kind, "prompt_id": prompt_id,
                               "direction": direction, "blinded": True, "displayed": {}})
        if reasons:
            self.add(t_ns + 5 * NS, "tag", {"tap_id": tid, "confidence": None, "reasons": reasons, "note": ""})
        return tid

    def write(self, live_dir, origin="synthetic"):
        path = os.path.join(live_dir, "logs", f"{self.gid}.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            os.remove(path)
        with EventLog(path, origin=origin) as log:
            for t, _r, _o, stream, payload, src_id, src_ts in sorted(self.items, key=lambda x: (x[0], x[1], x[2])):
                log.append(stream, payload, recv_ns=t, src_id=src_id, src_ts_ns=src_ts)
        return path


def _gid(i):
    return f"KXNBAGAME-26DEC{20 + i:02d}AWYHOM"


def _tap_times(g, n, start_pos=12, step=9):
    """Receipt times shortly after possession-ending plays, spaced so that windows do not overlap."""
    recv = [r for r, _, _ in g.pbp]
    out, i = [], start_pos
    while len(out) < n and i < len(recv) - 40:
        out.append(recv[i] + 500_000_000)
        i += step
    return out


def _oracle_dirs(path, times, spec, tables):
    g = X.load_game(path, verify=False)
    out = []
    for t in times:
        r = X.score_tap(g, t, "home", spec, tables)
        out.append(None if r["s"] is None else ("home" if r["s"] > 0 else "away"))
    return out


def _build(tmp, base_items, n_games=6, per_game=20, mode="test", after_freeze=True, oracle=False, seed=3,
           leak=False, extra=None):
    live = str(tmp / "live")
    rng = np.random.default_rng(seed)
    spec, tables = X.load_spec(REAL), X.load_tables()
    base_shift = (FREEZE_NS + 3600 * NS if after_freeze else FREEZE_NS - 30 * 86400 * NS) - demo._ns(0)
    for i in range(n_games):
        g = Game(base_items, _gid(i), base_shift + i * 86400 * NS)
        sid = g.session(g.pbp[0][0] - 60 * NS, mode=mode)
        times = _tap_times(g, per_game, start_pos=10 + 3 * i, step=9 + i % 3)
        if oracle:
            tmp_path = g.write(str(tmp / f"probe{i}"))
            dirs = _oracle_dirs(tmp_path, times, spec, tables)
        else:
            dirs = list(rng.choice(["home", "away"], size=len(times)))
        if leak:
            # sync 30 s after the first basket of each period; taps 5 s (feed time) after a made shot, toward the scorer
            gl = X.load_game(g.write(str(tmp / f"probe{i}")), verify=False)
            for per, w in X.first_basket_walls(gl).items():
                g.sync(w + 30 * NS, sid)
            made = [(wall, p["team"]) for _, wall, p in g.pbp if p["etype"] in ("made2", "made3") and wall]
            times, dirs = [], []
            last = -10**30
            for wall, team in made:
                if wall - last > 400 * NS:
                    times.append(wall + 5 * NS)
                    dirs.append(team)
                    last = wall
        for t, d in zip(times, dirs):
            if d is not None:
                g.tap(t, sid, d)
        if extra:
            extra(g, sid)
        g.write(live)
    return live


# ----------------------------------------------------------------------------------------------- design numbers
def test_boundaries_match_config_and_spend_exactly():
    cfg, _ = X.load_cfg(REAL)
    b = X.ld_obf_boundaries(0.02, cfg["looks"]["information_fractions"])
    assert np.allclose(b, cfg["looks"]["boundaries_z"], atol=1e-4)
    from scipy.stats import multivariate_normal
    ts = cfg["looks"]["information_fractions"]
    C = np.array([[np.sqrt(min(a, c) / max(a, c)) for c in ts] for a in ts])
    assert abs(1 - multivariate_normal(mean=np.zeros(3), cov=C).cdf(np.array(b)) - 0.02) < 2e-4
    assert sum(cfg["error_budget"][k] for k in ("committed_002_confirmation", "this_experiment",
                                                  "reserved_later_distilled_or_vision_candidate")) == pytest.approx(0.05)


def test_frozen_files_match_config_hashes():
    cfg, _ = X.load_cfg(REAL)
    assert X._sha(os.path.join(REAL, "models", "context_m8.json")) == cfg["context_forecast"]["model_sha256_16"]
    assert X._sha(os.path.join(REAL, "hurdles.json")) == cfg["hurdles"]["sha256_16"]
    spec = X.load_spec(REAL)
    assert spec["columns"] == cfg["context_forecast"]["columns"] == X.CTX_COLS
    with pytest.raises(X.LookRefused):
        X.freeze_context(REAL)                      # frozen files are never overwritten


def _sequential(s, day, looks, bounds):
    for k, n in enumerate(looks, 1):
        est = X.day_boot_mean(day[:n], s[:n], n_boot=2000, seed=1)
        v, _ = X.w1_verdict(k, est, bounds[k - 1], 0.5, len(looks))
        if v != "inconclusive":
            return v, k
    return v, len(looks)


def test_planted_one_point_effect_is_found_and_zero_is_not():
    cfg, _ = X.load_cfg(REAL)
    looks, bounds = cfg["looks"]["counted_taps"], cfg["looks"]["boundaries_z"]
    day = np.repeat(np.arange(40), 10)
    found = 0
    for seed in range(5):
        rng = np.random.default_rng(seed)
        v, _ = _sequential(1.0 + rng.normal(0, 3.5, 400), day, looks, bounds)
        found += v == "supported"
        v0, _ = _sequential(rng.normal(0, 3.5, 400), day, looks, bounds)
        assert v0 != "supported"
    assert found >= 4


def test_verdict_rules():
    est = {"point": 0.7, "se": 0.1, "hi": 0.9}
    assert X.w1_verdict(1, est, 4.5077, 0.5, 3)[0] == "supported"
    assert X.w1_verdict(1, {"point": 0.4, "se": 0.05, "hi": 0.5}, 4.5077, 0.5, 3)[0] == "inconclusive"   # crossed, too small
    assert X.w1_verdict(2, {"point": -0.1, "se": 0.3, "hi": 0.4}, 3.09, 0.5, 3)[0] == "unsupported"
    assert X.w1_verdict(1, {"point": -0.1, "se": 0.3, "hi": 0.4}, 4.5, 0.5, 3)[0] == "inconclusive"
    assert X.w1_verdict(3, {"point": 0.1, "se": 0.17, "hi": 0.45}, 2.06, 0.5, 3)[0] == "unsupported"
    assert X.w1_verdict(3, {"point": 0.3, "se": 0.17, "hi": 0.6}, 2.06, 0.5, 3)[0] == "inconclusive"


def test_holm():
    assert X.holm({"a": 0.001, "b": 0.009, "c": 0.5}, 0.02) == {"a": True, "b": True, "c": False}
    assert X.holm({"a": 0.008, "b": 0.0099}, 0.02) == {"a": True, "b": True}
    assert X.holm({"a": 0.011, "b": 0.012}, 0.02) == {"a": False, "b": False}


# ----------------------------------------------------------------------------------------------- end to end
def test_sync_delay_is_matched_within_90s(tmp_path, base_items):
    g = Game(base_items, _gid(0), 0)
    sid = g.session(g.pbp[0][0] - 60 * NS)
    gl = X.load_game(g.write(str(tmp_path / "a")), verify=False)
    fb = X.first_basket_walls(gl)
    assert sorted(fb) == [1, 2, 3, 4]
    g.sync(fb[1] + 20 * NS, sid)
    g.sync(fb[2] + 24 * NS, sid)
    g.sync(fb[3] + 400 * NS, sid)                   # cannot be matched: dropped
    gl = X.load_game(g.write(str(tmp_path / "b")), verify=False)
    d = X.session_delay(gl, sid)
    assert d["n_sync"] == 3 and d["n_matched"] == 2 and d["D_s"] == pytest.approx(22.0)


def test_classification_tiers_and_exclusions(tmp_path, base_items):
    live = str(tmp_path / "live")
    g = Game(base_items, _gid(0), FREEZE_NS + 3600 * NS - demo._ns(0))
    t0 = g.pbp[0][0]
    sp = g.session(t0 - 90 * NS, mode="practice")
    so = g.session(t0 - 80 * NS, mode=None)                          # an old log: no mode
    st = g.session(t0 - 70 * NS, mode="test")
    sv = g.session(t0 - 60 * NS, mode="test", price_visible=True)
    su = g.session(t0 - 50 * NS, mode="test", blinded=False)
    times = _tap_times(g, 12, step=4)
    g.tap(times[0], sp, "home")
    g.tap(times[1], so, "away")
    a = g.tap(times[2], st, "home")
    g.tap(times[3], st, "away")                                       # inside a's window: overlap
    g.tap(times[4], st, "none")
    g.tap(times[5], st, "home", kind="prompted", prompt_id=f"{st}-p0")
    g.tap(times[6], sv, "home")
    g.tap(times[7], su, "away")
    b = g.tap(times[8], st, "away")
    g.write(live)
    cfg, _ = X.load_cfg(REAL)
    rows = {r["tap_id"]: r for r in X.classify(X.load_games(live), cfg)}
    assert [r["tap_id"] for r in X.counted_taps(list(rows.values()))] == [a, b]
    why = {k: " | ".join(r["reasons"]) for k, r in rows.items()}
    assert "pilot tier (mode practice" in why[f"{g.gid}-t1"] and "pilot tier (mode none" in why[f"{g.gid}-t2"]
    assert "window still open" in why[f"{g.gid}-t4"] and "direction none" in why[f"{g.gid}-t5"]
    assert "prompted" in why[f"{g.gid}-t6"] and "price visible" in why[f"{g.gid}-t7"] and "not blinded" in why[f"{g.gid}-t8"]


def _extras(g, sid):
    """Syncs (D = 25 s), prompts with answers (one in four skipped), and reason tags on some taps."""
    gl = X.load_game(g.write(tempfile.mkdtemp()), verify=False)
    for w in X.first_basket_walls(gl).values():
        g.sync(w + 25 * NS, sid)
    recv = [r for r, _, _ in g.pbp]
    for j, i in enumerate(range(15, len(recv) - 60, 37)):
        pid = f"{sid}-p{j}"
        g.add(recv[i] + 200_000_000, "prompt", {"prompt_id": pid, "session_id": sid})
        g.tap(recv[i] + 2 * NS, sid, ["home", "away", "none", "skipped"][j % 4], kind="prompted", prompt_id=pid)
    for it in [x for x in g.items if x[3] == "tap" and x[4]["kind"] == "spontaneous"][::3]:
        g.add(it[0] + 4 * NS, "tag", {"tap_id": it[4]["tap_id"], "confidence": 3, "reasons": ["no creator on floor"], "note": ""})


def test_look_finds_a_planted_read_and_refuses_a_repeat(tmp_path, base_items):
    live = _build(tmp_path, base_items, oracle=True, extra=_extras)
    ed = _exp_dir(tmp_path)
    st = X.status(live, ed)
    assert st["counted"] >= 40 and st["next_look"] == {"look": 1, "needs": 40}
    with pytest.raises(FixtureLeak):
        X.look(live, ed)                            # synthetic logs never enter a real look
    shutil.rmtree(os.path.join(ed, "results"), ignore_errors=True)
    os.remove(os.path.join(ed, "access_log.jsonl")) if os.path.exists(os.path.join(ed, "access_log.jsonl")) else None
    r = X.look(live, ed, allow_synthetic=True, verify=False)
    assert r["look"] == 1 and r["n"] == 40 and r["W1"]["point"] > 1.0 and r["verdict"] == "supported"
    assert r["permutation"]["p"] < 0.05 and not r["controls"]["N2_leak_flag"]
    assert isinstance(r["secondary"]["S1_W2_mid_change_cents"], dict)
    assert r["descriptive"]["maker_bounds"]["fee_verified"] is False
    n3 = r["controls"]["N3_skip"]
    assert n3["prompts"] == 50 and n3["rate"] == pytest.approx(0.2) and n3["selective"] is False   # > 20% is selective
    assert r["controls"]["D_fallback_s"] == pytest.approx(25.0, abs=1.5)
    assert r["controls"]["N2_leak"]["n"] == 40 and r["descriptive"]["sensitivity_label_from_tap_minus_D"]["n"] > 0
    if r["secondary"]["S1_W2_mid_change_cents"]["passed"]:
        assert r["secondary"]["S2_reason_tags"]["no creator on floor"]["result"] == "insufficient"
        assert r["secondary"]["S3"]["spontaneous_minus_prompted_s"]["n_b"] > 0
    # a terminal verdict stops the sequence
    with pytest.raises(X.LookRefused):
        X.look(live, ed, allow_synthetic=True, verify=False)
    # the same look id can never run twice, even if its result file is removed
    os.remove(os.path.join(ed, "results", "look1.json"))
    with pytest.raises(SealedTestReused):
        X.look(live, ed, allow_synthetic=True, verify=False)


def test_zero_effect_is_not_supported(tmp_path, base_items):
    live = _build(tmp_path, base_items, oracle=False, seed=11)
    ed = _exp_dir(tmp_path)
    r = X.look(live, ed, allow_synthetic=True, verify=False)
    assert r["verdict"] != "supported" and r["secondary"]["gate"].startswith("closed")


def test_not_yet_does_not_touch_the_access_log(tmp_path, base_items):
    live = _build(tmp_path, base_items, n_games=1, per_game=5)
    ed = _exp_dir(tmp_path)
    r = X.look(live, ed, allow_synthetic=True, verify=False)
    assert r["status"] == "not yet" and not os.path.exists(os.path.join(ed, "access_log.jsonl"))


def test_pilot_taps_never_enter_a_verdict(tmp_path, base_items):
    # perfect (oracle) reads in PILOT sessions: practice mode after the freeze, and test mode before the freeze
    live = _build(tmp_path, base_items, oracle=True, mode="practice")
    ed = _exp_dir(tmp_path)
    assert X.status(live, ed)["counted"] == 0
    assert X.look(live, ed, allow_synthetic=True, verify=False)["status"] == "not yet"
    shutil.rmtree(live)
    live = _build(tmp_path, base_items, oracle=True, mode="test", after_freeze=False)
    assert X.status(live, ed)["counted"] == 0
    p = X.pilot(live, ed, write=False)
    assert p["counted_confirm"] == 0 and p["s_pilot"]["n"] > 0 and p["exclusions"]["pilot tier"] > 0


def test_leak_control_fires(tmp_path, base_items):
    live = _build(tmp_path, base_items, leak=True, n_games=6)
    ed = _exp_dir(tmp_path, looks=(30, 60, 90))
    st = X.status(live, ed)
    assert st["counted"] >= 30, st
    r = X.look(live, ed, allow_synthetic=True, verify=False)
    assert r["controls"]["N2_leak"]["lo"] > 0 and r["controls"]["N2_leak_flag"] is True
    assert r["verdict"] == "void (leak)"
    with pytest.raises(X.LookRefused):
        X.look(live, ed, allow_synthetic=True, verify=False)


def test_maker_bounds_conservative_and_optimistic(tmp_path, base_items):
    from runmon.core import NS as _NS

    g = Game(base_items, _gid(0), 0)
    gl = X.load_game(g.write(str(tmp_path / "m")), verify=False)
    t = gl.book_t[100]
    snap = X.book_at(gl, t + 2 * _NS)
    bid, bsz, ask, asz = X._best(snap)
    # no trades at all: neither bound fills
    gl.trades = []
    mb = X.maker_bounds(gl, t, "home")
    assert mb["price_pips"] == bid and not mb["conservative_fill"] and mb["maker_fee_verified"] is False
    # a print at our level but below the queue: optimistic only
    gl.trades = [(t + 5 * _NS, bid, 100, "no")]
    mb = X.maker_bounds(gl, t, "home")
    assert mb["optimistic_fill"] and not mb["conservative_fill"]
    # volume at the level >= queue + 10 contracts: conservative
    gl.trades = [(t + 5 * _NS, bid, bsz + 1000, "no")]
    assert X.maker_bounds(gl, t, "home")["conservative_fill"]
    # a print strictly through, but after the 30 s cancel: nothing
    gl.trades = [(t + 40 * _NS, bid - 100, 100, "no")]
    mb = X.maker_bounds(gl, t, "home")
    assert not mb["conservative_fill"]
    # away side: a resting NO bid = YES offer at the best ask
    gl.trades = [(t + 5 * _NS, ask + 100, 100, "yes")]
    mb = X.maker_bounds(gl, t, "away")
    assert mb["price_pips"] == 10_000 - ask and mb["conservative_fill"]
    p = mb["price_pips"] / 10_000
    assert mb["maker_fee_cents"] == pytest.approx(0.0175 * p * (1 - p) * 100)


def test_distillation_is_closed_below_300(tmp_path, base_items):
    live = _build(tmp_path, base_items, n_games=1, per_game=5)
    ed = _exp_dir(tmp_path)
    r = X.distill(live, ed, allow_synthetic=True)
    assert r["status"] == "closed" and r["opens_at"] == 300
