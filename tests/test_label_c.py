"""Label variant C (experiment 001r): the eight-possession window starts at the first possession that had not
begun at the decision instant (none of its shots, free throws, turnovers or points received; a defensive rebound
or turnover only hands the ball over and does not begin the next possession).

Written failing-first: the same checks applied to the experiment-001 window (which starts right after the
confirmed possession) fail on this fixture, which the power assertions below pin. Everything is synthetic
(origin "fixture"), deterministic and offline.
"""
from __future__ import annotations

from runmon import outcomes
from runmon.state import GameState

from helpers import T0, build_records, meta_payload, plays, sec
from test_regress_stat import _cycle, _game_rows, write_raw_game


ACTIONS = {"made2", "made3", "miss2", "miss3", "ft_made", "ft_miss", "turnover"}


def _spec() -> list[tuple]:
    """Alternating possessions with every way a possession end gets confirmed: by the opponent's made shot
    (points visible), by the opponent's miss, by a defensive rebound (opens the next possession), by a
    turnover (self-confirming, next possession not begun), plus offensive rebounds and free throws."""
    spec = [("made2", "home"), ("made3", "away"), ("miss2", "home"), ("rebound", "home", "Offensive rebound"),
            ("made2", "home"), ("miss3", "away"), ("rebound", "home", "Defensive rebound"), ("turnover", "home"),
            ("made2", "away"), ("made2", "home")]
    return spec + _cycle(40)


def _run(spec):
    evs = plays(spec)
    items = [("meta", T0, meta_payload())] + [("pbp", T0 + sec(10 + 6 * j), pl, pl["play_id"]) for j, pl in enumerate(evs)]
    recs = build_records(items)
    st = GameState("prints")
    dec = []
    for r in recs:
        trig = st.on_record(r)
        if trig is not None:
            le = st.last_event()
            dec.append((trig, (le["period"], le["seq"]), st.score(), r.payload,
                        outcomes.begun_after(st.red.possessions, trig.idx)))
    return recs, evs, outcomes.adjudicated_possessions(recs), dec


def _window_events(adj, evs, first_idx: int, n: int = 8) -> list[dict]:
    """Plays of possessions first_idx .. first_idx + n - 1: after the last play of possession first_idx - 1,
    up to the last play of the window's last possession."""
    ps = adj.possessions
    lo = (ps[first_idx - 1].period, ps[first_idx - 1].end_seq) if first_idx > 0 else (0, 0)
    hi = (ps[first_idx + n - 1].period, ps[first_idx + n - 1].end_seq)
    return [e for e in evs if lo < (e["period"], e["seq"]) <= hi]


def test_no_point_visible_at_decision_is_inside_a_c_window_and_the_old_window_had_some():
    recs, evs, adj, dec = _run(_spec())
    assert len(dec) > 30
    n_checked = old_overlap = 0
    for trig, seen_key, (hs, as_), _, n_begun in dec:
        lab = outcomes.basketball_outcome(adj, trig.possession.end_play_id, trig.possession.end_seq)
        c = outcomes.basketball_outcome_fresh(adj, lab["after_idx"], n_begun)
        if not c["complete"]:
            continue
        n_checked += 1
        win = _window_events(adj, evs, c["start_idx"])
        # 1) no shot, free throw, turnover or scoring play of the C window had been received at the decision
        assert all((e["period"], e["seq"]) > seen_key for e in win if e["etype"] in ACTIONS)
        # 2) the C margin is made only of points scored after the decision: the score just before the window
        #    starts is at or after what the decision saw
        before = [e for e in evs if (e["period"], e["seq"]) < (win[0]["period"], win[0]["seq"])]
        base_h, base_a = before[-1]["home_pts"], before[-1]["away_pts"]
        assert c["margin"] == (win[-1]["home_pts"] - win[-1]["away_pts"]) - (base_h - base_a)
        assert base_h >= hs and base_a >= as_
        # the experiment-001 window: count rows where it contains a play already received (power check)
        if lab["complete"]:
            old = _window_events(adj, evs, lab["after_idx"] + 1)
            old_overlap += any((e["period"], e["seq"]) <= seen_key for e in old if e["etype"] in ACTIONS)
    assert n_checked > 20
    assert old_overlap >= 5          # the old label fails check 1 on this fixture; C must not


def test_a_possession_already_under_way_is_excluded_and_a_fresh_one_is_not():
    _, evs, adj, dec = _run(_spec())
    kinds: dict[str, list[str]] = {"under_way": [], "fresh": []}
    for trig, seen_key, _, payload, n_begun in dec:
        lab = outcomes.basketball_outcome(adj, trig.possession.end_play_id, trig.possession.end_seq)
        c = outcomes.basketball_outcome_fresh(adj, lab["after_idx"], n_begun)
        i = lab["after_idx"] + 1
        if i >= len(adj.possessions):
            continue
        nxt = adj.possessions[i]
        prev = adj.possessions[i - 1]
        # under way = an action or a point of the next possession had been received
        under_way = any(prev_key < (e["period"], e["seq"]) <= seen_key and e["etype"] in ACTIONS
                        for prev_key in [(prev.period, prev.end_seq)] for e in evs) and (nxt.period, nxt.end_seq) > (prev.period, prev.end_seq)
        if under_way:
            assert c["offset"] == 1 and c["start_idx"] == nxt.idx + 1
        else:
            assert c["offset"] == 0 and c["start_idx"] == nxt.idx
        kinds["under_way" if under_way else "fresh"].append(payload["etype"])
    # both situations occur: the opponent's shot confirmed a made basket (next possession under way), and a
    # turnover or a defensive rebound confirmed the end (the next possession only had the ball handed over)
    assert len(kinds["under_way"]) >= 5 and len(kinds["fresh"]) >= 5
    assert {"turnover", "rebound"} <= set(kinds["fresh"])
    assert {"made2", "made3"} & set(kinds["under_way"]) and not {"turnover", "rebound"} & set(kinds["under_way"])


def test_dataset_rows_carry_label_c(tmp_path):
    d, evs = write_raw_game(str(tmp_path), trades=False)
    rows = _game_rows(d, trades=False)
    assert rows and "error" not in rows[0]
    for c in ("y_margin_c", "y_home6_c", "y_away6_c", "y_complete_c", "y_offset_c"):
        assert all(c in r for r in rows)
    n_seen = 0
    for r in rows:
        if r["y_seen_points"] > 0:          # points of the next possession were visible: C must skip it
            assert r["y_offset_c"] >= 1
            n_seen += 1
        if r["y_complete_c"]:
            assert r["y_home6_c"] == (r["y_margin_c"] >= 6) and r["y_away6_c"] == (r["y_margin_c"] <= -6)
        else:
            assert r["y_margin_c"] is None
    assert n_seen >= 3
