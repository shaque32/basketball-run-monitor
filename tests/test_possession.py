"""POSSESSION acceptance checks (runmon/possession.py)."""
import random

from runmon.possession import (Possession, effective_events, reduce_possessions, window_label, close_final)

from helpers import plays


def red(spec, **kw):
    return reduce_possessions(plays(spec, **kw))


# ------------------------------------------------------------------ control changes
def test_offensive_rebound_continues_the_possession():
    r = red([("miss2", "home"), ("rebound", "home", "Offensive rebound"), ("made2", "home"), ("made2", "away")])
    assert len(r.possessions) == 2
    p0 = r.possessions[0]
    assert p0.team == "home" and p0.orb == 1 and p0.fg2a == 2 and p0.fg2m == 1 and p0.pts_home == 2
    assert p0.status == "confirmed" and p0.end_reason == "made_fg"
    assert r.possessions[1].team == "away"
    assert r.reconciles()


def test_defensive_rebound_changes_control_and_self_confirms():
    r = red([("miss3", "home"), ("rebound", "away", "Defensive rebound")])
    assert [p.status for p in r.possessions] == ["confirmed"]
    assert r.possessions[0].end_reason == "def_rebound" and r.possessions[0].fg3a == 1


def test_and_one_is_one_possession_worth_three_flagged():
    r = red([("made2", "home"), ("foul_shooting", "away"), ("ft_made", "home", "1 of 1"), ("made2", "away")])
    p0 = r.possessions[0]
    assert len(r.possessions) == 2
    assert p0.team == "home" and p0.pts_home == 3 and p0.fg2m == 1 and p0.ftm == 1 and p0.fta == 1
    assert "and_one" in p0.flags
    assert p0.status == "confirmed" and r.reconciles()


def test_and_one_with_missed_ft_then_defensive_rebound():
    r = red([("made2", "home"), ("foul_shooting", "away"), ("ft_miss", "home", "1 of 1"),
             ("rebound", "away", "Defensive rebound"), ("made2", "away")])
    p0 = r.possessions[0]
    assert p0.pts_home == 2 and "and_one" in p0.flags and p0.end_reason == "def_rebound"
    assert r.possessions[1].team == "away"


def test_two_ft_trip_made_made_is_one_possession_not_and_one():
    r = red([("foul_shooting", "away"), ("ft_made", "home", "1 of 2"), ("ft_made", "home", "2 of 2"),
             ("made2", "away")])
    p0 = r.possessions[0]
    assert len(r.possessions) == 2 and p0.team == "home"
    assert p0.fta == 2 and p0.ftm == 2 and p0.pts_home == 2
    assert "and_one" not in p0.flags and p0.status == "confirmed" and p0.end_reason == "ft_made"


def test_two_ft_trip_miss_then_made_ends_on_made_final_ft():
    r = red([("foul_shooting", "away"), ("ft_miss", "home", "1 of 2"), ("ft_made", "home", "2 of 2"),
             ("made3", "away")])
    p0 = r.possessions[0]
    assert len(r.possessions) == 2
    assert p0.fta == 2 and p0.ftm == 1 and p0.pts_home == 1 and p0.end_reason == "ft_made"
    assert r.possessions[1].team == "away" and r.possessions[1].pts_away == 3


def test_two_ft_trip_miss_miss_then_defensive_rebound_ends_possession():
    r = red([("foul_shooting", "away"), ("ft_miss", "home", "1 of 2"), ("ft_miss", "home", "2 of 2"),
             ("rebound", "away", "Defensive rebound"), ("made2", "away")])
    p0, p1 = r.possessions
    assert p0.team == "home" and p0.fta == 2 and p0.ftm == 0 and p0.end_reason == "def_rebound"
    assert p0.status == "confirmed"
    assert p1.team == "away" and p1.pts_away == 2


def test_two_ft_trip_miss_last_then_offensive_rebound_continues():
    r = red([("foul_shooting", "away"), ("ft_miss", "home", "1 of 2"), ("ft_miss", "home", "2 of 2"),
             ("rebound", "home", "Offensive rebound"), ("made2", "home"), ("made2", "away")])
    assert len(r.possessions) == 2
    p0 = r.possessions[0]
    assert p0.team == "home" and p0.orb == 1 and p0.fta == 2 and p0.fg2m == 1 and p0.pts_home == 2


def test_dead_ball_rebound_between_free_throws_is_ignored():
    r = red([("foul_shooting", "away"), ("ft_miss", "home", "1 of 2"), ("rebound", None, "team rebound"),
             ("ft_made", "home", "2 of 2"), ("made2", "away")])
    assert len(r.possessions) == 2 and r.possessions[0].pts_home == 1 and r.possessions[0].team == "home"


def test_technical_ft_does_not_change_control_and_points_keep_their_team():
    # Home has the ball, a home player gets a technical, Away shoots the free throw; Home keeps the ball.
    r = red([("miss3", "home"), ("foul_technical", "home"), ("ft_made", "away", "Technical FT"),
             ("rebound", "home", "Offensive rebound"), ("made2", "home"), ("made2", "away")])
    assert len(r.possessions) == 2
    p0 = r.possessions[0]
    assert p0.team == "home"                       # control unchanged
    assert "technical_ft" in p0.flags
    assert p0.pts_away == 1 and p0.pts_home == 2   # the point stays with Away although inside Home's possession
    assert p0.margin == 1
    assert r.possessions[1].team == "away" and r.possessions[1].pts_away == 2
    assert r.reconciles() and (r.final_home, r.final_away) == (2, 3)
    assert "unusual_points" not in p0.flags


def test_technical_ft_by_the_team_with_the_ball_keeps_possession_open():
    r = red([("made2", "home"), ("made2", "away"), ("foul_technical", "home"), ("ft_miss", "away", "Technical"),
             ("miss2", "away"), ("rebound", "home", "Defensive rebound")])
    # away possession: made2 (provisional) + technical FT flagged on the open possession of Away
    assert r.possessions[1].team == "away"
    assert "technical_ft" in r.possessions[1].flags
    assert r.possessions[1].fta == 0                # technical FTs are not counted as possession FTAs


def test_flagrant_free_throws_and_retained_ball_are_one_possession():
    r = red([("miss2", "away"), ("foul_flagrant", "home"), ("ft_made", "away", "1 of 2"),
             ("ft_made", "away", "2 of 2"), ("made2", "away"), ("made2", "home")])
    assert len(r.possessions) == 2
    p0 = r.possessions[0]
    assert p0.team == "away" and "flagrant" in p0.flags
    assert p0.fta == 2 and p0.ftm == 2 and p0.fg2m == 1 and p0.pts_away == 4
    assert p0.status == "confirmed" and r.reconciles()


def test_non_possession_events_do_not_change_control():
    r = red([("jump_ball", None, "Jump ball"), ("miss2", "home"), ("timeout", "away"), ("substitution", "home"),
             ("review", None), ("jump_ball", None), ("rebound", "home", "Offensive rebound"),
             ("made2", "home"), ("timeout", "home"), ("made2", "away")])
    assert len(r.possessions) == 2
    p0 = r.possessions[0]
    assert p0.team == "home" and p0.orb == 1 and p0.pts_home == 2
    assert r.possessions[0].status == "confirmed"


def test_turnover_ends_possession_and_next_belongs_to_other_team():
    r = red([("turnover", "home", "Bad pass, stolen by X"), ("made2", "away")])
    p0, p1 = r.possessions
    assert p0.team == "home" and p0.tov == 1 and p0.live_tov == 1 and p0.end_reason == "turnover"
    assert p0.status == "confirmed" and p1.team == "away"


# ------------------------------------------------------------------ periods
def test_end_of_period_closes_open_possession():
    r = red([("made2", "home"), ("miss2", "away"), ("end_period", None)])
    assert r.possessions[-1].team == "away" and r.possessions[-1].status == "confirmed"
    assert r.possessions[-1].end_reason == "period_end" and "period_end" in r.possessions[-1].flags


def test_end_of_period_confirms_a_provisional_made_basket():
    r = red([("made2", "home"), ("end_period", None)])
    assert r.possessions[0].status == "confirmed" and r.possessions[0].end_reason == "made_fg"


def test_new_period_can_start_with_same_team():
    p1 = plays([("made2", "home"), ("end_period", None)], period=1)
    h, a = p1[-1]["home_pts"], p1[-1]["away_pts"]
    p2 = plays([("start_period", None), ("made3", "home"), ("made2", "away")], period=2, seq0=1, home=h, away=a)
    r = reduce_possessions(p1 + p2)
    assert [(p.team, p.period) for p in r.possessions] == [("home", 1), ("home", 2), ("away", 2)]
    assert all(p.status == "confirmed" for p in r.possessions[:2])
    assert r.reconciles()


def test_period_change_without_end_period_event_still_closes():
    p1 = plays([("made2", "home")], period=1)
    p2 = plays([("made2", "home")], period=2, home=2)
    r = reduce_possessions(p1 + p2)
    assert [p.period for p in r.possessions] == [1, 2]
    assert r.possessions[0].status == "confirmed"


def test_rebound_at_the_horn_is_discarded():
    r = red([("made2", "home"), ("miss2", "away"), ("rebound", "home", "Defensive rebound"), ("end_period", None)])
    assert [p.team for p in r.possessions] == ["home", "away"]


def test_overtime_period_five_works():
    reg = plays([("made2", "home"), ("made2", "away"), ("end_period", None)], period=4)
    h, a = reg[-1]["home_pts"], reg[-1]["away_pts"]
    ot = plays([("start_period", None), ("miss2", "home"), ("rebound", "away", "Defensive rebound"),
                ("made3", "away"), ("turnover", "home")], period=5, home=h, away=a)
    r = reduce_possessions(reg + ot)
    assert max(p.period for p in r.possessions) == 5
    ots = [p for p in r.possessions if p.period == 5]
    assert [p.team for p in ots] == ["home", "away", "home"] and ots[1].pts_away == 3
    assert r.reconciles() and r.final_away == 1 * 2 + 3


# ------------------------------------------------------------------ effective_events: revisions
def test_duplicates_with_same_play_id_collapse():
    ev = plays([("made2", "home"), ("made2", "away")])
    dup = ev + [dict(ev[0]), dict(ev[1]), dict(ev[0])]
    out = effective_events(dup)
    assert [e["play_id"] for e in out] == [e["play_id"] for e in ev]
    assert reduce_possessions(out).possessions[0].pts_home == 2


def test_delayed_correction_changes_reduction_and_keeps_latest_only():
    ev = plays([("made2", "home"), ("made2", "away")])
    before = reduce_possessions(effective_events(ev))
    assert before.possessions[0].pts_home == 2 and before.possessions[0].fg3m == 0
    corrected = dict(ev[0])
    corrected.update(etype="made3", home_pts=3)
    # the second play's running score must follow the corrected first play
    second = dict(ev[1])
    second.update(home_pts=3)
    stream = ev + [corrected, second]          # corrections arrive later (receipt order)
    eff = effective_events(stream)
    assert len(eff) == 2 and eff[0]["etype"] == "made3" and eff[0]["home_pts"] == 3
    after = reduce_possessions(eff)
    assert after.possessions[0].pts_home == 3 and after.possessions[0].fg3m == 1
    assert after.possessions[0].fg2m == 0
    assert after.reconciles() and (after.final_home, after.final_away) == (3, 2)


def test_deleted_plays_disappear():
    ev = plays([("made2", "home"), ("turnover", "away"), ("made2", "away")])
    gone = dict(ev[1])
    gone["deleted"] = True
    eff = effective_events(ev + [gone])
    assert [e["play_id"] for e in eff] == [ev[0]["play_id"], ev[2]["play_id"]]
    # deleting a play that was never seen is harmless
    assert len(effective_events([dict(gone, play_id="zzz")])) == 0
    # a later revision of the same id after a deletion brings it back (latest message wins)
    back = dict(ev[1])
    assert len(effective_events(ev + [gone, back])) == 3


def test_same_clock_events_are_ordered_by_seq_not_arrival():
    ev = plays([("miss2", "home"), ("rebound", "home", "Offensive rebound"), ("made2", "home"), ("made2", "away")])
    for e in ev:
        e["clock_s"] = 300.0                    # identical clock on every play
    expected = [e["play_id"] for e in ev]
    for seed in range(5):
        shuffled = ev[:]
        random.Random(seed).shuffle(shuffled)
        assert [e["play_id"] for e in effective_events(shuffled)] == expected
    # seq decides, not play_id lexical order
    a = dict(ev[0], play_id="zz", seq=1)
    b = dict(ev[1], play_id="aa", seq=2)
    assert [e["play_id"] for e in effective_events([b, a])] == ["zz", "aa"]
    # period outranks seq
    c = dict(ev[0], play_id="late", seq=1, period=2)
    d = dict(ev[1], play_id="early", seq=99, period=1)
    assert [e["play_id"] for e in effective_events([c, d])] == ["early", "late"]


# ------------------------------------------------------------------ reconciliation
def test_totals_reconcile_on_a_normal_sequence():
    r = red([("made3", "home"), ("miss2", "away"), ("rebound", "home", "Defensive rebound"), ("made2", "home"),
             ("foul_shooting", "away"), ("ft_made", "home"), ("turnover", "away"), ("made2", "home")])
    assert r.reconciles()
    assert sum(p.pts_home for p in r.possessions) == r.final_home == 3 + 2 + 1 + 2
    assert not any("unusual_points" in p.flags for p in r.possessions)


def test_unusual_points_flagged_when_score_jumps_on_non_scoring_event():
    r = red([("miss2", "home"), ("timeout", "away", "", {"d": (2, 0)}), ("made2", "away")])
    p0 = r.possessions[0]
    assert "unusual_points" in p0.flags
    assert p0.pts_home == 2                       # points still land somewhere, so totals reconcile
    assert r.reconciles() and r.final_home == 2 and r.final_away == 2


def test_unusual_points_when_made_shot_does_not_move_score():
    r = red([("made2", "home", "", {"d": (0, 0)})])
    assert "unusual_points" in r.possessions[0].flags
    assert r.reconciles()


def test_points_before_any_possession_are_unassigned_but_reconcile():
    r = red([("timeout", None, "", {"d": (3, 1)}), ("made2", "home")])
    assert r.unassigned_home == 3 and r.unassigned_away == 1
    assert r.reconciles() and r.final_home == 5


def test_score_correction_flagged_and_totals_still_reconcile():
    r = red([("made2", "home"), ("made2", "away"), ("other", None, "score fix", {"score": (0, 2)}),
             ("miss2", "home")])
    flagged = [p for p in r.possessions if "score_correction" in p.flags]
    assert flagged
    assert r.final_home == 0 and r.final_away == 2
    assert r.reconciles()
    assert sum(p.pts_home for p in r.possessions) + r.unassigned_home == 0


# ------------------------------------------------------------------ provisional / confirmed
def test_made_basket_is_provisional_until_other_team_acts():
    r = red([("made2", "home")])
    p = r.possessions[0]
    assert p.status == "provisional" and r.confirmed() == []
    r = red([("made2", "home"), ("timeout", "away"), ("substitution", "home")])
    assert r.possessions[0].status == "provisional"      # dead-ball events prove nothing
    r = red([("made2", "home"), ("miss2", "away")])
    assert r.possessions[0].status == "confirmed" and r.confirmed()[0].team == "home"


def test_made_free_throw_is_provisional():
    r = red([("foul_shooting", "away"), ("ft_made", "home", "1 of 1")])
    assert r.possessions[0].status == "provisional" and r.confirmed() == []


def test_turnover_is_confirmed_immediately():
    r = red([("made2", "home"), ("made2", "away"), ("turnover", "home")])
    assert [p.status for p in r.possessions] == ["confirmed", "confirmed", "confirmed"]
    assert r.possessions[2].end_reason == "turnover" and r.possessions[2].team == "home"
    r = red([("turnover", "home")])
    assert r.possessions[0].status == "confirmed" and r.possessions[0].end_reason == "turnover"
    assert len(r.confirmed()) == 1


def test_defensive_rebound_is_confirmed_immediately():
    r = red([("miss2", "away"), ("rebound", "home", "Defensive rebound")])
    assert r.possessions[0].status == "confirmed" and r.possessions[0].team == "away"


def test_foul_by_scoring_team_after_made_basket_confirms_end():
    r = red([("made2", "home"), ("foul_personal", "home"), ("made2", "away")])
    assert r.possessions[0].status == "confirmed"
    assert r.possessions[0].pts_home == 2 and "and_one" not in r.possessions[0].flags


def test_close_final_confirms_last_possession():
    r = red([("made2", "home"), ("made2", "away")])
    assert r.possessions[-1].status == "provisional"
    close_final(r)
    assert r.possessions[-1].status == "confirmed"


# ------------------------------------------------------------------ windows
def _poss(margins, periods=None):
    out = []
    for i, m in enumerate(margins):
        p = Possession(i, "home", (periods or [1] * len(margins))[i], i)
        if m >= 0:
            p.pts_home = m
        else:
            p.pts_away = -m
        p.status = "confirmed"
        out.append(p)
    return out


def test_window_label_complete_margin():
    ps = _poss([9, 9, 2, 0, -1, 3, 0, 0, 2, 5, 7, 7])
    w = window_label(ps, after_idx=1, n=8)
    assert w.complete and w.n_observed == 8
    assert w.margin == 2 + 0 - 1 + 3 + 0 + 0 + 2 + 5 == 11
    assert w.path == [2, 2, 1, 4, 4, 4, 6, 11]
    assert w.home_run6 is True and w.away_run6 is False
    assert w.first_hit == "home" and w.first_hit_k == 7 and w.gave_back is False


def test_window_label_incomplete_at_end_of_game():
    ps = _poss([1, 2, 3, 4, 5, 6])
    w = window_label(ps, after_idx=2, n=8)
    assert w.complete is False and w.margin is None
    assert w.n_observed == 3 and w.margin_partial == 4 + 5 + 6
    assert w.home_run6 is None and w.away_run6 is None and w.gave_back is None


def test_window_label_after_last_possession_is_empty_and_incomplete():
    ps = _poss([1, 2, 3])
    w = window_label(ps, after_idx=2, n=8)
    assert not w.complete and w.n_observed == 0 and w.margin is None and w.margin_partial == 0


def test_window_first_hit_then_gave_back():
    # side reaches +6 at possession 3 then ends at +2
    ps = _poss([0, 2, 2, 2, -2, -2, 0, 0, 0])
    w = window_label(ps, after_idx=0, n=8)
    assert w.complete
    assert w.path == [2, 4, 6, 4, 2, 2, 2, 2]
    assert w.first_hit == "home" and w.first_hit_k == 3
    assert w.gave_back is True
    assert w.margin == 2 and w.home_run6 is False


def test_window_away_first_hit_and_held():
    ps = _poss([0, -3, -3, 0, 0, 0, 0, 0, -1])
    w = window_label(ps, after_idx=0, n=8)
    assert w.first_hit == "away" and w.first_hit_k == 2 and w.gave_back is False
    assert w.away_run6 is True and w.margin == -7


def test_window_no_hit_has_no_gave_back():
    w = window_label(_poss([0, 1, 1, 1, 1, 1, 0, 0, 0]), 0, 8)
    assert w.first_hit is None and w.first_hit_k is None and w.gave_back is None


def test_windows_cross_period_breaks():
    p1 = plays([("made3", "home"), ("made2", "away"), ("end_period", None)], period=1)
    h, a = p1[-1]["home_pts"], p1[-1]["away_pts"]
    p2 = plays([("start_period", None), ("made3", "home"), ("made3", "away"), ("made2", "home")], period=2,
               home=h, away=a)
    r = reduce_possessions(p1 + p2)
    assert [p.period for p in r.possessions] == [1, 1, 2, 2, 2]
    w = window_label(r.possessions, after_idx=0, n=4)
    assert w.complete and w.n_observed == 4
    assert w.margin == (-2) + 3 + (-3) + 2 == 0
    assert w.path == [-2, 1, -2, 0]
