"""Basketball-review regressions (possession logic, labels, read features).

Every test is a small event list shaped like a sequence found in the real Kalshi feed during the
development period (txodds unless stated); the game, period and clock are in each docstring.
Software tests only: no network, no clock, no randomness.
"""
from runmon.core import NS
from runmon.possession import close_final, reduce_possessions, window_label
from runmon.state import GameState

from helpers import T0, build_records, meta_payload, plays


def red(spec, **kw):
    return reduce_possessions(plays(spec, **kw))


def teams(r):
    return [p.team for p in r.possessions]


# ------------------------------------------------------------------ rebounds the feed attributes to the wrong team
def test_team_offensive_rebound_attributed_to_the_defence_does_not_split_the_possession():
    """KXNBAGAME-26NOV02BOSHOU Q3 7:48-7:39 (and 79 more in 303 development games): the shooting team
    misses, the feed says "Team offensive rebound." but attributes it to the defending team, and the
    shooting team shoots again. It is one possession with an offensive rebound, not two."""
    r = red([("made2", "home"),
             ("miss3", "away", "BOS misses a three-point shot."),
             ("rebound", "home", "Team offensive rebound."),
             ("miss3", "away", "BOS misses a three-point shot."),
             ("rebound", "home", "Defensive rebound by F.VanVleet."),
             ("made3", "home")])
    assert teams(r) == ["home", "away", "home"]
    away = r.possessions[1]
    assert away.fg3a == 2 and away.orb == 1 and away.end_reason == "def_rebound"
    assert "rebound_overturned" in away.flags
    assert r.reconciles()


def test_offensive_rebound_text_with_defence_attribution_stands_when_the_defence_plays_next():
    """Same feed quirk, but the attributed team really has the ball (26 development cases): the next
    live action is theirs, so the change of control stands."""
    r = red([("miss3", "away", "BOS misses a three-point shot."),
             ("rebound", "home", "Team offensive rebound."),
             ("made2", "home"), ("miss2", "away")])
    assert teams(r) == ["away", "home", "away"]
    assert r.possessions[0].orb == 0 and r.possessions[0].end_reason == "def_rebound"


def test_loose_ball_foul_on_the_rebounder_keeps_the_shooting_teams_possession():
    """KXNBAGAME-26NOV02MILMIN Q3 3:00: home misses both free throws, "Defensive rebound" by the away
    team, personal foul on the away team at the same clock, home shoots two more. The away team never
    had control (free throws are never awarded for an offensive foul), so it is one home possession."""
    r = red([("foul_shooting", "away"),
             ("ft_miss", "home", "MIN misses free throw 1 of 2."),
             ("ft_miss", "home", "MIN misses free throw 2 of 2."),
             ("rebound", "away", "Defensive rebound by B.Burries."),
             ("foul_personal", "away", "Personal foul on K.Kuzma."),
             ("ft_made", "home", "L.Ball makes free throw."),
             ("ft_made", "home", "L.Ball makes free throw."),
             ("turnover", "away", "T.Herro turnover (out of bounds).")])
    assert teams(r)[:2] == ["home", "away"]
    p0 = r.possessions[0]
    assert p0.fta == 4 and p0.ftm == 2 and p0.pts_home == 2 and p0.orb == 1
    assert p0.end_reason == "ft_made" and "rebound_overturned" in p0.flags


def test_ordinary_defensive_rebound_followed_by_the_other_teams_shot_is_not_merged():
    """A plain "Defensive rebound by <player>" followed by the shooting team's next shot with nothing in
    between (62 development cases, e.g. KXNBAGAME-26NOV01BKNIND Q2 1:48) is a dropped turnover in the
    feed, not a wrong rebound: the first possession still ends at the rebound."""
    r = red([("miss3", "away", "BKN misses a three-point shot."),
             ("rebound", "home", "Defensive rebound by J.Walker."),
             ("made2", "away", "M.Porter Jr. makes a two-point shot."),
             ("miss2", "home")])
    assert r.possessions[0].end_reason == "def_rebound" and r.possessions[0].fg3a == 1
    assert r.possessions[1].team == "away" and r.possessions[1].pts_away == 2


# ------------------------------------------------------------------ offensive foul without a turnover event
def test_offensive_foul_without_a_paired_turnover_event_is_a_possession_that_ended_in_a_turnover():
    """KXNBAGAME-26NOV02MILMIN Q3 7:27-7:10: home scores, "Offensive foul" on the away team with no
    turnover event, home scores again. The away trip happened and ended in a turnover; it must not be
    discarded (it was, leaving two home possessions in a row)."""
    r = red([("made2", "home"),
             ("foul_offensive", "away", "Offensive foul on K.Kuzma."),
             ("made2", "home"),
             ("miss2", "away")])
    assert teams(r) == ["home", "away", "home", "away"]
    lost = r.possessions[1]
    assert lost.tov == 1 and lost.end_reason == "turnover" and lost.pts_away == 0
    assert "offensive_foul" in lost.flags and lost.status == "confirmed"


def test_offensive_foul_with_its_turnover_event_is_counted_once():
    r = red([("made2", "home"),
             ("foul_offensive", "away", "Offensive foul on A.Nembhard."),
             ("turnover", "away", "A.Nembhard turnover (other)."),
             ("made2", "home")])
    assert teams(r) == ["home", "away", "home"]
    assert r.possessions[1].tov == 1 and r.possessions[1].end_reason == "turnover"


# ------------------------------------------------------------------ offsetting technicals
def test_double_technical_awards_no_free_throw_and_the_next_trip_counts_both_shots():
    """KXNBAGAME-26OCT27BKNBOS Q2 8:04 (30 double technicals in 303 development games): shooting foul,
    technical on each team, then the two free throws of the shooting foul. Offsetting technicals carry
    no free throw; neither shot is a technical free throw."""
    r = red([("made3", "home"),
             ("foul_shooting", "home", "Shooting foul on J.Walsh."),
             ("foul_technical", "home", "Technical foul on M.Robinson."),
             ("foul_technical", "away", "Technical foul on N.Clowney."),
             ("ft_made", "away", "J.Randle makes free throw."),
             ("ft_made", "away", "J.Randle makes free throw."),
             ("made2", "home")])
    assert teams(r) == ["home", "away", "home"]
    trip = r.possessions[1]
    assert trip.fta == 2 and trip.ftm == 2 and trip.pts_away == 2
    assert "technical_ft" not in trip.flags


def test_and_one_miss_after_offsetting_technicals_keeps_the_offensive_rebound_in_one_possession():
    """KXNBAGAME-26OCT23MEMGSW Q3: basket, shooting foul, a technical on each side, the and-one is
    missed and the shooting team rebounds and scores. One possession worth five."""
    r = red([("made2", "away"),
             ("foul_shooting", "home"),
             ("foul_technical", "home"), ("foul_technical", "away"),
             ("ft_miss", "away", "GSW misses free throw 1 of 1."),
             ("rebound", "away", "Offensive rebound by D.Green."),
             ("made3", "away"),
             ("miss2", "home")])
    assert teams(r) == ["away", "home"]
    p0 = r.possessions[0]
    assert p0.pts_away == 5 and p0.orb == 1 and p0.fta == 1 and "and_one" in p0.flags


def test_single_technical_free_throw_still_does_not_change_control():
    r = red([("made2", "home"), ("foul_technical", "home"), ("ft_made", "away", "makes free throw."),
             ("miss2", "away"), ("rebound", "home", "Defensive rebound")])
    assert teams(r) == ["home", "away"]
    assert "technical_ft" in r.possessions[0].flags and r.possessions[1].fta == 0
    assert r.reconciles()


# ------------------------------------------------------------------ free-throw trips in the txodds shape
def test_txodds_two_shot_trip_without_x_of_y_on_made_free_throws_is_one_possession():
    """txodds writes "X makes free throw." (no "1 of 2") for makes and "misses free throw 2 of 2." for
    misses. A made first shot is only a provisional end; the second shot reopens the same possession."""
    r = red([("foul_shooting", "home", "Shooting foul on J.McDaniels."),
             ("ft_made", "away", "R.Rollins makes free throw."),
             ("ft_miss", "away", "MIL misses free throw 2 of 2."),
             ("rebound", "home", "Defensive rebound by J.Kuminga."),
             ("miss3", "home")])
    assert teams(r) == ["away", "home"]
    p0 = r.possessions[0]
    assert p0.fta == 2 and p0.ftm == 1 and p0.pts_away == 1 and p0.end_reason == "def_rebound"


# ------------------------------------------------------------------ decision timing and the label window
def _state_at_last_trigger(spec):
    evs = plays(spec)
    items = [("meta", T0, meta_payload())] + [("pbp", T0 + (10 + 5 * i) * NS, e, e["play_id"]) for i, e in enumerate(evs)]
    st = GameState("snapshot")
    out = None
    for rec in build_records(items):
        trig = st.on_record(rec)
        if trig is not None:
            out = (trig, st.features(rec.recv_ns))
    return out, evs


def test_points_already_scored_inside_the_label_window_are_exposed_at_decision_time():
    """In 36% of made-basket decisions (17% of all decisions in the development period) the event that
    confirms the possession end is the opponent's own made shot. Those points are already on the
    scoreboard (a_margin) and are also the first possession of the eight-possession label. The
    feature builder must say so, so a model or a reader can tell known points from forecast points."""
    (trig, f), evs = _state_at_last_trigger([("made2", "home"), ("made3", "away")])
    assert trig.possession.team == "home" and trig.possession.end_reason == "made_fg"
    assert f["a_margin"] == -1
    assert f["a_pending_margin"] == -3.0            # away's three belongs to the window, not to history
    adj = close_final(reduce_possessions(evs))
    lab = window_label(adj.possessions, trig.idx, n=1)
    assert lab.margin == -3                          # the label starts at the very next possession


def test_no_pending_points_when_a_defensive_rebound_confirms_the_end():
    (trig, f), _ = _state_at_last_trigger([("made2", "home"), ("miss3", "away"),
                                           ("rebound", "home", "Defensive rebound by X.")])
    assert trig.possession.team == "away" and trig.possession.end_reason == "def_rebound"
    assert f["a_pending_margin"] == 0.0


# ------------------------------------------------------------------ bonus
def _fouls_then_trigger(fouls):
    spec = [("made2", "home"), ("made2", "away")] + fouls + [("miss2", "home"),
                                                             ("rebound", "away", "Defensive rebound by Y.")]
    (trig, f), _ = _state_at_last_trigger(spec)
    return f


def test_bonus_starts_once_the_opponent_has_four_team_fouls_in_the_period():
    """Development period, txodds, more than two minutes left: a personal foul by a team with four
    earlier non-offensive fouls in the period sent the opponent to the line 98% of the time (320 of
    327); with three earlier fouls 16%. The flag used to wait for a fifth foul."""
    f = _fouls_then_trigger([("foul_personal", "away")] * 4)
    assert f["a_home_in_bonus"] == 1.0 and f["a_away_in_bonus"] == 0.0
    f = _fouls_then_trigger([("foul_personal", "away")] * 3)
    assert f["a_home_in_bonus"] == 0.0


def test_offensive_fouls_do_not_count_towards_the_bonus():
    f = _fouls_then_trigger([("foul_personal", "away")] * 3 + [("foul_offensive", "away"), ("turnover", "away")])
    assert f["a_home_in_bonus"] == 0.0
    assert f["a_fouls_away"] == 4                  # the raw count is unchanged
