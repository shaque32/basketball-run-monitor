"""Regression tests from the independent statistical review of experiment 001.

Each test pins one finding (leakage, selection or protocol hygiene). Everything is synthetic
(origin "fixture" or hand-written raw game directories), deterministic and offline.
"""
from __future__ import annotations

import copy
import json
import math
import os

import numpy as np
import pytest

from runmon import backfill as bf
from runmon import outcomes
from runmon.core import NS
from runmon.state import GameState

from helpers import T0, build_records, meta_payload, plays, sec

START = "2026-11-03T00:00:00Z"
HID, AID = "h1", "a1"
RAW = {"made2": "twopointmade", "made3": "threepointmade", "miss2": "twopointmiss", "turnover": "turnover",
       "rebound": "rebound"}


# ------------------------------------------------------------------ fixtures
def _cycle(n_poss: int) -> list[tuple]:
    """Alternating possessions, home first: made2, made3, miss2 + defensive rebound, turnover, made2 ...
    Made baskets are often confirmed by the other team's made basket (the case under review)."""
    spec = []
    for i in range(n_poss):
        team, opp = ("home", "away") if i % 2 == 0 else ("away", "home")
        k = i % 5
        if k in (0, 4):
            spec.append(("made2", team))
        elif k == 1:
            spec.append(("made3", team))
        elif k == 2:
            spec += [("miss2", team), ("rebound", opp)]
        else:
            spec.append(("turnover", team))
    return spec


def _pbp_records(spec, gap_s: float = 6.0):
    evs = plays(spec)
    items = [("meta", T0, meta_payload())]
    for j, pl in enumerate(evs):
        items.append(("pbp", T0 + sec(10 + gap_s * j), pl, pl["play_id"]))
    return build_records(items), evs


def _decisions(records):
    """Receipt-order pass: (trigger, visible score, features) at every automatic decision."""
    st = GameState("prints")
    out = []
    for r in records:
        trig = st.on_record(r)
        if trig is not None:
            out.append((trig, st.score(), st.features(r.recv_ns), r))
    return out


def write_raw_game(root, ticker="KXNBAGAME-26NOV03AWYHOM", n_poss=40, trades=True, mutate_after=None):
    """Raw Kalshi-style game directory with one play every 7 s and (optionally) a thin trade tape."""
    d = os.path.join(root, ticker)
    os.makedirs(d, exist_ok=True)
    st = bf.parse_rfc3339_ns(START) // NS
    iso = lambda s: __import__("datetime").datetime.fromtimestamp(s, __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    json.dump({"id": "ms", "start_date": START, "details": {"home_team_id": HID, "away_team_id": AID,
                                                            "main_game_event_ticker": ticker, "status": "closed"}},
              open(os.path.join(d, "milestone.json"), "w"))
    mk = lambda code, tid, res: {"ticker": f"{ticker}-{code}", "custom_strike": {"basketball_team": tid}, "result": res,
                                 "close_time": iso(st + 3 * 3600), "yes_sub_title": code}
    json.dump({"event": {"event_ticker": ticker, "markets": [mk("AWY", AID, "no"), mk("HOM", HID, "yes")]}},
              open(os.path.join(d, "event.json"), "w"))
    evs = plays(_cycle(n_poss))
    base = st + 600
    es = []
    for i, e in enumerate(evs):
        h, a, et = e["home_pts"], e["away_pts"], RAW[e["etype"]]
        if mutate_after is not None and i > mutate_after:     # the future canary: later plays are rewritten
            h, a, et = h + 50, a + 7, "threepointmade"
        es.append({"play_id": f"txodds:{i}", "sequence": 10 * (i + 1), "clock": f"{11 - i // 8}:{59 - i % 8}",
                   "event_type": et, "attribution": HID if e["team"] == "home" else AID, "home_points": h,
                   "away_points": a, "description": "Defensive rebound" if e["etype"] == "rebound" else et,
                   "wall_clock": base + 7 * i})
    json.dump({"pbp": {"periods": [{"period_number": 1, "events": es}]}}, open(os.path.join(d, "game_stats.json"), "w"))
    json.dump({"live_data": {"details": {"home_points": es[-1]["home_points"], "away_points": es[-1]["away_points"],
                                         "status": "closed"}}}, open(os.path.join(d, "live_data.json"), "w"))
    if trades:
        with open(os.path.join(d, f"trades_{ticker}-HOM.csv"), "w") as f:
            f.write("created_time,yes_price_dollars,count_fp,taker_outcome_side,is_block_trade\n")
            for i in range(len(evs)):
                t = base + 7 * i
                f.write(f"{iso(t - 2)},0.5000,20.00,no,0\n")          # bid evidence before every play
                f.write(f"{iso(t - 1)},0.5200,20.00,yes,0\n")         # offer evidence before every play
                if i % 3 == 0:
                    f.write(f"{iso(t + 1)},0.5200,20.00,yes,0\n")     # offer print inside the entry window
                if mutate_after is not None and i > mutate_after:
                    f.write(f"{iso(t + 2)},0.9900,50.00,yes,0\n")     # canary prints after the cutoff
    return d, evs


def _game_rows(d, **opt):
    from runmon.dataset import game_rows

    pri = {"pre_home_prob": 0.55, "home_net": 1.0, "away_net": -1.0}
    return game_rows((d, {os.path.basename(d): pri}, opt))


def _feature_view(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("y_")}


def _same(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


# ------------------------------------------------------------------ f) window / label overlap
def test_points_visible_at_decision_are_separated_from_the_window_label():
    """A made basket is confirmed by the next possession's first event. When that event is itself a made
    basket, its points are already in the visible score (a_margin) AND inside the eight-possession window.
    The outcome module must report that overlap so a forecast target can exclude what was already seen."""
    # home scores (poss 0, provisional); away's made three confirms it and is the first window possession
    spec = [("made2", "home"), ("made3", "away")] + _cycle(12)
    recs, evs = _pbp_records(spec)
    adj = outcomes.adjudicated_possessions(recs)
    dec = _decisions(recs)
    trig, (hs, as_), feat, rec = dec[0]
    assert rec.payload["etype"] == "made3" and trig.possession.end_play_id == evs[0]["play_id"]
    assert feat["a_margin"] == -1                      # the confirming three is visible to the features
    lab = outcomes.basketball_outcome(adj, trig.possession.end_play_id, trig.possession.end_seq)
    ov = outcomes.visible_overlap(adj, lab["after_idx"], hs, as_)
    assert (ov["seen_home"], ov["seen_away"], ov["seen_margin"], ov["seen_points"]) == (0, 3, -3, 3)
    # what is left to forecast: the window margin without the points already received
    final_h = evs[lab_end(adj, lab)]["home_pts"]
    final_a = evs[lab_end(adj, lab)]["away_pts"]
    assert lab["margin"] - ov["seen_margin"] == (final_h - final_a) - (hs - as_)


def lab_end(adj, lab) -> int:
    """Index (in play order) of the last play of the label window."""
    end_seq = lab["window_end_seq"]
    return end_seq - 1          # helpers.plays numbers seq from 1


def test_overlap_is_zero_when_the_end_confirms_itself_and_never_exceeds_the_score_shown():
    recs, evs = _pbp_records(_cycle(30))
    adj = outcomes.adjudicated_possessions(recs)
    seen_any = 0
    for trig, (hs, as_), feat, rec in _decisions(recs):
        lab = outcomes.basketball_outcome(adj, trig.possession.end_play_id, trig.possession.end_seq)
        ov = outcomes.visible_overlap(adj, lab["after_idx"], hs, as_)
        if rec.payload["etype"] in ("made2", "made3"):
            assert ov["seen_points"] == (2 if rec.payload["etype"] == "made2" else 3)
            seen_any += 1
        else:                       # turnover, defensive rebound, missed shot: nothing of the window seen yet
            assert ov["seen_points"] == 0
        if lab["complete"]:
            i = lab_end(adj, lab)
            assert lab["margin"] - ov["seen_margin"] == (evs[i]["home_pts"] - evs[i]["away_pts"]) - (hs - as_)
    assert seen_any >= 3


def test_dataset_rows_carry_overlap_and_unseen_label(tmp_path):
    d, evs = write_raw_game(str(tmp_path), trades=False)
    rows = _game_rows(d, trades=False)
    assert rows and "error" not in rows[0]
    by_play = {f"txodds:{i}": e for i, e in enumerate(evs)}
    n_overlap = 0
    for r in rows:
        after_end = by_play[r["end_play_id"]]
        expect = r["a_margin"] - (after_end["home_pts"] - after_end["away_pts"])
        assert r["y_seen_margin"] == expect
        n_overlap += r["y_seen_points"] > 0
        if r["y_complete"]:
            assert r["y_margin_unseen"] == r["y_margin"] - r["y_seen_margin"]
            assert r["y_home6_unseen"] == (r["y_margin_unseen"] >= 6) and r["y_away6_unseen"] == (r["y_margin_unseen"] <= -6)
        else:
            assert r["y_margin_unseen"] is None
    assert n_overlap >= 3


# ------------------------------------------------------------------ a) future canary, b) truncation
def test_future_canary_rewriting_later_raw_plays_and_prints_leaves_earlier_feature_rows_identical(tmp_path):
    cut = 30                                              # index of the last untouched play
    d0, evs = write_raw_game(str(tmp_path / "a"))
    d1, _ = write_raw_game(str(tmp_path / "b"), mutate_after=cut)
    r0, r1 = _game_rows(d0), _game_rows(d1)
    cut_ns = (bf.parse_rfc3339_ns(START) // NS + 600 + 7 * cut) * NS
    early0 = [r for r in r0 if r["recv_ns"] <= cut_ns]
    early1 = [r for r in r1 if r["recv_ns"] <= cut_ns]
    assert len(early0) >= 10 and len(early0) == len(early1)
    for a, b in zip(early0, early1):
        assert _same(_feature_view(a), _feature_view(b))
    # power: the canary did change the future, so labels of early rows moved
    assert any(a["y_margin"] != b["y_margin"] for a, b in zip(early0, early1))
    assert any(not _same(a, b) for a, b in zip(early0, early1))


@pytest.mark.parametrize("k", [25, 61, 118, 200])
def test_truncating_the_record_list_does_not_change_feature_rows_before_the_cut(tmp_path, k):
    d, _ = write_raw_game(str(tmp_path))
    raw = bf.load_raw_game(d)
    recs = bf.build_records(raw, {"pre_home_prob": 0.55})
    k = min(k, len(recs) - 1)

    def run(rs):
        st, out = GameState("prints"), []
        for r in rs:
            if st.on_record(r) is not None:
                f = st.features(r.recv_ns)
                f["quotes"] = [st.liq.quote(s, r.recv_ns).to_dict() for s in ("home", "away")]
                out.append((r.n, f))
        return out

    full, part = run(recs), run(recs[:k])
    assert part and _same(part, full[:len(part)])


def test_feature_sets_hold_no_label_or_diagnostic_columns_and_a_leaked_label_would_show():
    from runmon.models import train as T

    for name, cols in T.FEATURE_SETS.items():
        assert all(c[:2] in ("a_", "b_", "c_", "d_") for c in cols), name
    pd = pytest.importorskip("pandas")
    rng = np.random.default_rng(0)
    n = 4000
    df = pd.DataFrame({c: rng.normal(size=n) for c in T.FEATURE_SETS["FA"]})
    df["y_margin"] = rng.normal(0, 3.5, n).round()
    df["y_home6"], df["y_away6"] = df.y_margin >= 6, df.y_margin <= -6
    tr, te = df.iloc[:3000], df.iloc[3000:]
    prior = T.fit_prior(tr)

    def brier(feats):
        T.FEATURE_SETS["_tmp"] = feats
        try:
            p = T.np_predict_forecaster(te, T.fit_forecaster(tr, "_tmp", prior))
        finally:
            del T.FEATURE_SETS["_tmp"]
        return float(np.mean((p["p_home6"] - te.y_home6.to_numpy(float)) ** 2))

    clean, leaked = brier(T.FEATURE_SETS["FA"]), brier(T.FEATURE_SETS["FA"] + ["y_margin"])
    assert leaked < 0.5 * clean          # the check has power: a label among the features is unmistakable


# ------------------------------------------------------------------ i) forced-probe labels
def test_unknown_probe_is_not_a_number_and_known_no_fill_is_zero(tmp_path):
    d, _ = write_raw_game(str(tmp_path))
    rows = _game_rows(d)
    states = {}
    for r in rows:
        for s in ("home", "away"):
            stt = r[f"y_state_{s}"]
            if stt is None:
                continue
            states[stt] = states.get(stt, 0) + 1
            if stt in ("entry_unresolved", "exit_unresolved"):
                assert math.isnan(r[f"y_net_{s}"])
            elif stt == "no_fill":
                assert r[f"y_net_{s}"] == 0.0
            else:
                assert not math.isnan(r[f"y_net_{s}"])
    assert states.get("entry_unresolved", 0) > 0 and sum(states.values()) > 10


# ------------------------------------------------------------------ g/i) selection hygiene for 001s
CFG = {"splits": {"value_fit_end": "2026-11-22", "validation": ["2026-11-23", "2026-11-30"]}}


def test_sealed_scenario_refuses_a_selection_made_on_another_block():
    from runmon import exp001s

    good = {"config_hash": "abc", "fit_end": "2026-11-22", "validation": ["2026-11-23", "2026-11-30"],
            "chosen_buffer": {"VD": 0.05}, "benchmark": "never_trade", "challenger": "VD"}
    exp001s.require_frozen_selection(good, CFG, "abc")
    smoke = dict(good, fit_end="2026-10-27", validation=["2026-10-28", "2026-10-30"])
    legacy = {k: v for k, v in good.items() if k not in ("fit_end", "validation")}
    for bad, h in ((smoke, "abc"), (legacy, "abc"), (good, "other-hash")):
        with pytest.raises(AssertionError):
            exp001s.require_frozen_selection(bad, CFG, h)


def test_smoke_validation_never_writes_the_frozen_selection_file():
    from runmon import exp001s

    assert exp001s.selection_path(CFG, "2026-11-22", ("2026-11-23", "2026-11-30")).endswith("selection_001s.json")
    p = exp001s.selection_path(CFG, "2026-10-27", ("2026-10-28", "2026-10-30"))
    assert not p.endswith("selection_001s.json") and "smoke" in p


def test_print_tier_scenario_can_never_say_supported():
    from runmon import exp001s
    from runmon.eval.guards import tier_allows_verdict
    from runmon.eval.scorecard import verdict_two_bounds

    _, cap, _ = tier_allows_verdict("prints", "backfill", "net_paper_profitability")
    v = verdict_two_bounds(5.0, 5.0, 9.0, 9.0, 0.5, 0.2, True, True, cap, hi_profit=12.0, hi_incremental=12.0)
    assert cap != "supported" and v["verdict"] != "supported"
    capped = exp001s.cap_scenario_verdict({"verdict": "supported", "reasons": ["delta lower bound > 0"]})
    assert capped["verdict"] == "inconclusive" and any("001s" in r for r in capped["reasons"])
    for other in ("unsupported", "inconclusive"):
        assert exp001s.cap_scenario_verdict({"verdict": other, "reasons": []})["verdict"] == other


# ------------------------------------------------------------------ h) bootstrap / verdict
def test_forecast_verdict_is_not_supported_on_fewer_than_twenty_day_blocks():
    from runmon.eval import scorecard as sc

    few = sc.verdict_forecast(1.6e-4, 7e-5, 2.5e-4, 107, 16)
    assert few["verdict"] == "inconclusive" and any("16" in r and "block" in r for r in few["reasons"])
    assert sc.verdict_forecast(1.6e-4, 7e-5, 2.5e-4, 107, 20)["verdict"] == "supported"
    # the negative directions do not depend on the interval being reliable
    assert sc.verdict_forecast(-5e-5, -1.3e-4, 2e-5, 107, 16)["verdict"] == "unsupported"


def test_paired_bootstrap_resamples_whole_days_with_the_same_days_for_both_arms():
    from runmon.eval import bootstrap as bs

    rng = np.random.default_rng(3)
    rows = []
    for d in range(12):
        shock = rng.normal(0, 5)
        for g in range(1 + d % 4):
            rows.append({"day": f"d{d:02d}", "game_id": f"g{d}-{g}", "a": shock + 1.0, "b": shock})
    r = bs.paired_day_block_bootstrap(rows, n_boot=2000, seed=1)
    # a - b is exactly 1 for every game: a paired day bootstrap has zero width on the difference
    assert r["diff"]["point"] == pytest.approx(1.0) and r["diff"]["boot_sd"] == pytest.approx(0.0, abs=1e-12)
    assert r["a"]["boot_sd"] > 0.5 and r["diff"]["n_days"] == 12 and r["diff"]["n_games"] == len(rows)
    lo, hi = r["a"]["lo_one_sided_975"], r["a"]["hi_one_sided_975"]
    assert lo < r["a"]["point"] < hi
    # brute force with the same generator: whole days, ratio of sums
    days = sorted({x["day"] for x in rows})
    S = np.array([sum(x["a"] for x in rows if x["day"] == d) for d in days])
    N = np.array([sum(1 for x in rows if x["day"] == d) for d in days])
    idx = np.random.default_rng(1).integers(0, len(days), size=(2000, len(days)))
    boot = S[idx].sum(axis=1) / N[idx].sum(axis=1)
    assert lo == pytest.approx(np.percentile(boot, 2.5)) and hi == pytest.approx(np.percentile(boot, 97.5))


# ------------------------------------------------------------------ 001r accounting
def test_001r_scenario_verdict_uses_the_best_case_upper_bound_and_never_supports():
    from runmon import exp001s

    assert exp001s.verdict_best_case(0.49, 0.50, -0.3, -0.6)["verdict"] == "unsupported"
    assert exp001s.verdict_best_case(0.51, 0.50, -0.3, -0.6)["verdict"] == "inconclusive"
    assert exp001s.verdict_best_case(9.0, 0.50, 5.0, 4.0)["verdict"] == "inconclusive"


def test_001r_ids_and_selection_files_are_separate_from_001():
    from runmon import exp001, exp001s

    cfg_r = dict(CFG, experiment_id="001r", ids={"a": "001r-a", "s": "001r-s"})
    assert exp001.part_id(CFG, "a") == "001a" and exp001.part_id(cfg_r, "s") == "001r-s"
    assert exp001s.selection_path(cfg_r, "2026-11-22", ("2026-11-23", "2026-11-30")).endswith("selection_001r-s.json")
    assert exp001s.selection_path(cfg_r, "2026-10-27", ("2026-10-28", "2026-10-30")).endswith("selection_001r-s_smoke.json")
