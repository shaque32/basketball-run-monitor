"""Tests for the deterministic synthetic demo (runmon.demo).  Software-test data only."""
import ast
import bisect
import json
import os
import time

import pytest

from runmon import demo
from runmon.core import ETYPES, NS, log_digest, read_log
from runmon.models.value import win_prob
from runmon.possession import effective_events, reduce_possessions
from runmon.replay import run_replay

GAME = demo.GAME_ID
FILES = ["logs/%s.jsonl" % GAME, "replay/decisions.jsonl", "replay/outcomes.jsonl", "replay/ledger.jsonl",
         "replay/summary.json", "demo_report.json"]


def _jsonl(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    out = []
    for i in (1, 2):
        d = str(tmp_path_factory.mktemp("demo%d" % i))
        t0 = time.perf_counter()
        rep = demo.run_demo(d)
        out.append({"dir": d, "report": rep, "seconds": time.perf_counter() - t0})
    return out


@pytest.fixture(scope="module")
def run(runs):
    return runs[0]


@pytest.fixture(scope="module")
def records(run):
    return read_log(os.path.join(run["dir"], "logs", GAME + ".jsonl"), verify=True)


@pytest.fixture(scope="module")
def decisions(run):
    return _jsonl(os.path.join(run["dir"], "replay", "decisions.jsonl"))


@pytest.fixture(scope="module")
def outcomes(run):
    return _jsonl(os.path.join(run["dir"], "replay", "outcomes.jsonl"))


@pytest.fixture(scope="module")
def ledger(run):
    return _jsonl(os.path.join(run["dir"], "replay", "ledger.jsonl"))


# ---------------------------------------------------------------- determinism and hygiene
def test_two_runs_are_byte_identical(runs):
    a, b = runs
    assert a["report"]["log"]["sha256"] == b["report"]["log"]["sha256"]
    for rel in FILES:
        with open(os.path.join(a["dir"], rel), "rb") as fa, open(os.path.join(b["dir"], rel), "rb") as fb:
            assert fa.read() == fb.read(), rel
    assert log_digest(os.path.join(a["dir"], FILES[0])) == a["report"]["log"]["sha256"]


def test_runs_fast(runs):
    for r in runs:
        assert r["seconds"] < 20.0


def test_module_is_stdlib_only_and_has_no_clock():
    src = open(demo.__file__).read()
    allowed = {"__future__", "argparse", "bisect", "json", "os", "random", "sys", "dataclasses"}
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            assert {n.name.split(".")[0] for n in node.names} <= allowed
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            assert node.module.split(".")[0] in allowed
    assert "time.time" not in src and "datetime" not in src and "urandom" not in src


def test_log_verifies_and_is_synthetic(records):
    assert records[0].stream == "meta" and records[0].n == 0
    assert {r.origin for r in records} == {"synthetic"}
    meta = records[0].payload
    assert meta["primary_ticker"] == "SYNTH-HOM" and meta["tick_pips"] == 100
    assert meta["home"]["code"] == "HOM" and meta["away"]["code"] == "AWY"
    assert meta["mapping"]["priors"]["pre_home_prob"] == 0.5 and meta["mapping"]["synthetic"] is True
    assert all(r.recv_ns >= demo.T0_S * NS - 200 * NS for r in records)
    streams = {r.stream for r in records}
    assert {"meta", "pbp", "book", "status", "session", "tap", "tag"} <= streams


def test_every_output_carries_origin_synthetic(run, decisions, outcomes, ledger):
    rep = run["report"]
    assert rep["origin"] == "synthetic"
    assert all(d["origin"] == "synthetic" for d in decisions)
    assert all(o["origin"] == "synthetic" for o in outcomes)
    assert all(e["origin"] == "synthetic" for e in ledger)
    with open(os.path.join(run["dir"], "replay", "summary.json")) as f:
        assert json.load(f)["origin"] == "synthetic"
    assert all(s["origin"] == "synthetic" for s in rep["scenarios"])
    assert all(p["origin"] == "synthetic" for p in rep["policies"].values())
    assert rep["log"]["origin"] == "synthetic"


# ---------------------------------------------------------------- the invented game
def test_play_by_play_shape_and_score(records):
    pbp = [r for r in records if r.stream == "pbp"]
    keys = {"play_id", "seq", "period", "clock_s", "etype", "raw_type", "team", "home_pts", "away_pts", "desc",
            "src_wall_s", "deleted"}
    for r in pbp:
        assert set(r.payload) == keys
        assert r.payload["etype"] in ETYPES and r.payload["deleted"] is False
        assert r.payload["team"] in ("home", "away", None)
    assert {r.payload["period"] for r in pbp} == {1, 2, 3, 4}
    ev = effective_events([r.payload for r in pbp])
    red = reduce_possessions(ev)
    assert red.reconciles() and not red.warnings
    final = max(ev, key=lambda e: (e["period"], e["seq"]))
    assert (red.final_home, red.final_away) == (final["home_pts"], final["away_pts"])
    n_home = sum(1 for p in red.possessions if p.team == "home")
    n_away = sum(1 for p in red.possessions if p.team == "away")
    assert 95 <= n_home <= 105 and 95 <= n_away <= 105
    assert all(e["clock_s"] >= 0 and e["clock_s"] <= 720 for e in ev)
    # event variety required by the brief
    et = {e["etype"] for e in ev}
    assert {"made2", "made3", "miss2", "miss3", "rebound", "turnover", "foul_shooting", "ft_made", "ft_miss",
            "foul_technical", "timeout", "substitution"} <= et
    assert any("stolen by" in e["desc"] for e in ev if e["etype"] == "turnover")
    assert any("defensive rebound" in e["desc"] for e in ev) and any("offensive rebound" in e["desc"] for e in ev)
    assert sum(1 for p in red.possessions if "and_one" in p.flags) >= 2
    assert sum(1 for p in red.possessions if "technical_ft" in p.flags) >= 1
    assert all("unusual_points" not in p.flags and "score_correction" not in p.flags for p in red.possessions)


def test_late_correction_and_duplicate(records):
    pbp = [r for r in records if r.stream == "pbp"]
    by_id = {}
    for r in pbp:
        by_id.setdefault(r.payload["play_id"], []).append(r)
    revised = {k: v for k, v in by_id.items() if len(v) > 1}
    assert len(revised) == 2
    corrections = [v for v in revised.values() if v[0].payload != v[1].payload]
    duplicates = [v for v in revised.values() if v[0].payload == v[1].payload]
    assert len(corrections) == 1 and len(duplicates) == 1
    first, second = corrections[0]
    assert (second.rev, second.recv_ns - first.recv_ns) == (1, 40 * NS)
    assert (first.payload["home_pts"], first.payload["away_pts"]) != (second.payload["home_pts"], second.payload["away_pts"])
    assert duplicates[0][1].rev == 1


def test_book_snapshots_and_market_behaviour(records):
    books = [r for r in records if r.stream == "book"]
    assert all(r.payload["ticker"] == "SYNTH-HOM" and r.payload["kind"] == "snapshot" and r.payload["normalized"]
               for r in books)
    t = [r.recv_ns for r in books]
    gaps = sorted(b - a for a, b in zip(t, t[1:]))
    assert gaps[len(gaps) // 2] == NS                      # about once per second
    spreads = set()
    for r in books:
        bids, asks = r.payload["yes_bids"], r.payload["yes_asks"]
        assert all(p % 100 == 0 and 100 <= p <= 9900 and 3000 <= s <= 8000 for p, s in bids + asks)
        assert bids == sorted(bids, reverse=True) and asks == sorted(asks)
        if bids and asks:
            spreads.add((asks[0][0] - bids[0][0]) // 100)
            assert len(asks) >= 1 and 1 <= (asks[0][0] - bids[0][0]) // 100 <= 2
    assert spreads == {1, 2}
    # the market leads the feed: after each scoring play the first snapshot at or after the event time
    # reached us before the play-by-play record did, and sits near win_prob at the new score
    snap_t = [r.recv_ns for r in books]
    pbp = [r for r in records if r.stream == "pbp" and r.rev == 0]
    ev_t = [r.src_ts_ns for r in pbp]
    checked = 0
    for i, r in enumerate(pbp):
        p = r.payload
        if p["etype"] not in ("made2", "made3", "ft_made") or p["play_id"] in ("SYN-0000",):
            continue
        assert r.recv_ns - r.src_ts_ns >= 1.0 * NS
        j = bisect.bisect_left(snap_t, r.src_ts_ns)
        assert snap_t[j] <= r.recv_ns
        nxt = ev_t[i + 1] if i + 1 < len(pbp) else 10 ** 30
        b = books[j].payload
        if snap_t[j] < nxt and b["yes_bids"] and b["yes_asks"] and p["etype"] != "made3":
            sec = (4 - p["period"]) * 720 + p["clock_s"]
            fair = win_prob(p["home_pts"] - p["away_pts"], sec, 0.5) * 100
            mid = (b["yes_bids"][0][0] + b["yes_asks"][0][0]) / 200
            if abs(mid - fair) <= 1.6:
                checked += 1
    assert checked > 40


def test_viewer_records(records):
    taps = [r for r in records if r.stream == "tap"]
    assert 2 <= len(taps) <= 3
    assert all(r.payload["label"] == "human_input" for r in taps)
    home = [r for r in taps if r.payload["direction"] == "home"]
    assert len(home) == 1
    tags = [r for r in records if r.stream == "tag"]
    assert len(tags) == 1 and tags[0].payload["tap_id"] in {r.payload["tap_id"] for r in taps}
    tap_of_tag = [r for r in taps if r.payload["tap_id"] == tags[0].payload["tap_id"]][0]
    assert tags[0].recv_ns > tap_of_tag.recv_ns
    sess = [r for r in records if r.stream == "session"]
    assert [r.payload["action"] for r in sess] == ["start", "end"]
    # settlement agrees with the final score
    st = [r for r in records if r.stream == "status" and r.payload["status"] == "settled"]
    assert len(st) == 1
    last = [r for r in records if r.stream == "pbp"][-1].payload
    assert st[0].payload["result"] == ("yes" if last["home_pts"] > last["away_pts"] else "no")


# ---------------------------------------------------------------- replay, policies, ledger
def test_never_trade_has_no_attempts_and_cash_unchanged(run, decisions, ledger):
    nt = [d for d in decisions if d["policy_id"] == "never_trade"]
    assert nt and all(d["action"] == "PASS" and d["attempt_id"] is None for d in nt)
    assert not [e for e in ledger if e["policy_id"] == "never_trade"]
    blk = run["report"]["policies"]["never_trade"]
    assert blk["n_attempts"] == 0 and blk["final_cash_micro"] == blk["start_cash_micro"]
    # same decision instants for the two automatic policies
    ids = lambda pid: [d["decision_id"].rsplit(":", 1)[0] for d in decisions
                       if d["policy_id"] == pid and d["trigger"]["kind"] == "possession_end"]
    assert ids("demo_read") == ids("never_trade") == ids("human_assisted")


def test_policy_configuration(decisions):
    assert {d["policy_id"] for d in decisions} == {"demo_read", "never_trade", "human_assisted"}
    assert {d["versions"]["forecaster"] for d in decisions} == {"demo_read_v0_handwritten"}
    ha = [d for d in decisions if d["policy_id"] == "human_assisted"]
    assert any(d["trigger"]["kind"] == "tap" for d in ha)
    assert all(d["action"] != "ENTER" or d["features"]["e_tap_dir"] is not None for d in ha)
    entered = [d for d in ha if d["action"] == "ENTER"]
    assert entered and all((d["side"] == ("home" if d["features"]["e_tap_dir"] > 0 else "away")) for d in entered)


def test_ledger_reconciles_and_units_balance(run, records, outcomes, ledger):
    pols, ecfg, fee = demo.make_policies()
    res = run_replay(records, pols, ecfg, fee, "snapshot")
    for pid, b in res.brokers.items():
        b.reconcile()                                           # raises on any mismatch
        assert b.cash == b.cfg.capital_micro + sum(e.cash_change for e in b.ledger)
        for a in b.attempts:
            assert a.qty_open == 0 and a.qty_bought == a.qty_sold + a.qty_settled + a.qty_unresolved
            assert a.resolved
    rep = run["report"]
    assert rep["reconciliation"]["all_policies_ok"] and rep["reconciliation"]["score_reconciles"]
    for pid, blk in rep["policies"].items():
        assert blk["reconcile_ok"] and blk["cash_equals_ledger"] and blk["all_units_sold_settled_or_unresolved"]
        rows = [e for e in ledger if e["policy_id"] == pid]
        assert blk["final_cash_micro"] == blk["start_cash_micro"] + sum(e["cash_change"] for e in rows)
        if rows:
            assert rows[-1]["cash_after"] == blk["final_cash_micro"]
    for o in outcomes:
        a = o["attempt"]
        if a:
            assert a["qty_open"] == 0
            assert a["qty_bought"] == a["qty_sold"] + a["qty_settled"] + a["qty_unresolved"]


def _outcome_by_decision(outcomes):
    return {o["decision_id"]: o for o in outcomes}


def test_all_scenarios_present_and_meet_definitions(run, outcomes, decisions):
    scen = {s["scenario"]: s for s in run["report"]["scenarios"]}
    assert {"A", "B", "C", "D", "E"} <= set(scen)
    out = _outcome_by_decision(outcomes)
    dec = {d["decision_id"]: d for d in decisions}
    for k, s in scen.items():
        assert s["decision_id"] in dec and s["policy_id"] == "demo_read"
        assert dec[s["decision_id"]]["action"] == "ENTER" and dec[s["decision_id"]]["side"] == s["side"]
    # A: correct read, losing completed round trip
    a = out[scen["A"]["decision_id"]]
    att, bo = a["attempt"], a["basketball"]
    assert att["state"] == "flat" and att["net_micro"] < 0 and att["qty_sold"] == att["qty_bought"] > 0
    assert bo["complete"] and ((att["side"] == "home" and bo["margin"] >= 6) or (att["side"] == "away" and bo["margin"] <= -6))
    assert a["hold"]["possessions_during_hold"] == 0
    # B: ordinary exit at the fixed horizon, positive after fees on both legs
    b = out[scen["B"]["decision_id"]]["attempt"]
    assert b["state"] == "flat" and b["exit_class"] == "ordinary" and b["net_micro"] > 0 and b["fees_micro"] > 0
    assert b["exit_fills"][0][2] - b["entry_fills"][0][2] == 120 * NS + 250_000_000
    fees = [e for e in _jsonl(os.path.join(run["dir"], "replay", "ledger.jsonl")) if e["attempt_id"] == b["attempt_id"]]
    assert [e["kind"] for e in fees] == ["buy", "sell"] and all(e["fee"] > 0 for e in fees)
    # C: the offer was above the cap when the order arrived: no fill, cash unchanged
    c = out[scen["C"]["decision_id"]]["attempt"]
    assert c["state"] == "no_fill" and c["reason"] == "offer_above_cap" and c["qty_bought"] == 0
    assert c["net_micro"] == 0 and not [e for e in _jsonl(os.path.join(run["dir"], "replay", "ledger.jsonl"))
                                        if e["attempt_id"] == c["attempt_id"]]
    # D: entry filled, no bid at the horizon or ever after: carried to settlement
    d = out[scen["D"]["decision_id"]]["attempt"]
    assert d["state"] == "settled" and d["exit_class"] == "forced_settlement"
    assert d["qty_bought"] > 0 and d["qty_sold"] == 0 and d["qty_settled"] == d["qty_bought"] and d["n_exit_tries"] >= 1
    # E: a recording outage across the exit is bounded, never invented
    e = out[scen["E"]["decision_id"]]["attempt"]
    assert e["state"] == "exit_unresolved" and e["exit_class"] == "unresolved" and e["net_micro"] is None
    assert e["bound_worst_micro"] < 0 < e["bound_best_micro"] and e["qty_unresolved"] == e["qty_bought"]


def test_pass_example_price_moved(run, decisions):
    pe = run["report"]["pass_example"]
    assert pe and pe["reason_code"] == "read_favors_but_price_moved"
    text = " ".join(pe["text"])
    assert "The read still favors" in text and "but the price is too high" in text
    assert any(d["reason_code"] == "read_favors_but_price_moved" and d["action"] == "PASS" for d in decisions)
    assert any("the price is too high" in " ".join(d["reason_text"]) for d in decisions)


def test_report_content(run):
    rep = run["report"]
    for pid in ("demo_read", "never_trade", "human_assisted"):
        blk = rep["policies"][pid]
        assert sum(blk["decisions_by_action"].values()) == blk["n_decisions"] == sum(blk["decisions_by_reason"].values())
    assert rep["policies"]["demo_read"]["decisions_by_action"]["ENTER"] >= 5
    assert rep["synthetic_parameters"]["forecaster_spec"]["model_id"] == "demo_read_v0_handwritten"
    assert "HAND-WRITTEN" in rep["synthetic_parameters"]["forecaster_spec"]["note"]
    assert rep["log"]["score_reconciles"] and rep["log"]["possessions"]["home"] >= 95
    for s in rep["scenarios"]:
        for k in ("scenario", "decision_id", "side", "entry_price_cents", "exit_prices_cents", "net_dollars",
                  "window_margin", "what_happened"):
            assert k in s


def test_cli_prints_banner_first_and_scenarios_last(tmp_path, capsys):
    assert demo.main(["--out", str(tmp_path / "o")]) == 0
    lines = capsys.readouterr().out.rstrip("\n").split("\n")
    assert lines[0] == "SYNTHETIC DEMO — software test only. These numbers are not evidence about real games."
    tail = lines[-5:]
    assert [ln[0] for ln in tail] == ["A", "B", "C", "D", "E"]
    assert all(demo.GAME_ID in ln for ln in tail)
    assert os.path.exists(tmp_path / "o" / "demo_report.json")
