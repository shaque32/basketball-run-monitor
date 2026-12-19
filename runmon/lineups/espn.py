"""ESPN play-by-play (sportsdataverse release files) -> the event dictionaries `runmon.possession` reduces.

Parse only. The files are treated as untrusted data: columns are read with pyarrow, nothing in them is executed.
Only ESPN-native columns are used (sequence number, type id and text, play text, period, clock, scoring flag,
score value, team id, athlete ids); the release's own derived columns (rebuilt scores, play order, possession
numbers) are ignored. Plays are sorted by ESPN's own `sequence_number`.

Points: the running score is rebuilt here from ESPN's scoring flag (a made free throw is one point, a made field
goal is its score value, or three when the text says "three point"), because the release's score columns are
partly rebuilt from another feed and ESPN's free-throw score value is zero in some seasons. A game reconciles when
these points equal both teams' final scores in the box score.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from ..possession import close_final, reduce_possessions

PBP_COLS = ["game_id", "season", "season_type", "game_date", "sequence_number", "type_id", "type_text", "text",
            "period_number", "clock_display_value", "scoring_play", "score_value", "shooting_play", "team_id",
            "athlete_id_1", "athlete_id_2", "athlete_id_3", "home_team_id", "away_team_id", "home_team_abbrev",
            "away_team_abbrev", "home_team_spread", "game_spread_available"]
BOX_COLS = ["game_id", "season", "season_type", "game_date", "athlete_id", "athlete_display_name", "team_id",
            "minutes", "field_goals_made", "assists", "turnovers", "starter", "did_not_play", "home_away",
            "team_score", "opponent_team_score", "team_abbreviation"]

OFFENSIVE_FOUL_IDS = {42, 24}                 # Offensive Foul, Offensive Charge (the turnover is a separate play)
FLAGRANT_IDS = {31, 32, 37}                   # flagrant 2, flagrant 1, clear path: free throws and the ball
SHOOTING_FOUL_IDS = {44}
PERSONAL_FOUL_IDS = {45, 43, 40, 41, 22, 257, 36}
TIMEOUT_IDS = {16, 17, 581}
NOT_TURNOVER = {61}                           # "No Turnover"
_TOV = re.compile(r"turnover|traveling", re.I)
_CLOCK = re.compile(r"^\s*(\d+):(\d+(?:\.\d+)?)\s*$")


def clock_seconds(s) -> float:
    if s is None:
        return float("nan")
    s = str(s)
    m = _CLOCK.match(s)
    if m:
        return int(m.group(1)) * 60 + float(m.group(2))
    try:
        return float(s)
    except ValueError:
        return float("nan")


def load_season(path_pbp: str, path_box: str, extra_cols: tuple = ()) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(play-by-play, box) of one season file pair, ESPN-native columns only."""
    have = set(pq.read_schema(path_pbp).names)
    cols = [c for c in PBP_COLS + list(extra_cols) if c in have]
    p = pq.read_table(path_pbp, columns=cols).to_pandas()
    bhave = set(pq.read_schema(path_box).names)
    b = pq.read_table(path_box, columns=[c for c in BOX_COLS if c in bhave]).to_pandas()
    return p, b


def _f(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else int(x)


_SUB = re.compile(r"^\s*(.*?)\s*enters the game for\s*(.*?)\s*$", re.S)


def sub_players(text: str, a1, a2) -> tuple:
    """(entering, leaving) athlete ids of a substitution play. ESPN names the entering player first ("A enters the
    game for B"). Some substitutions are split into two plays with one name blank: "A enters the game for " (a1 is
    A, entering) and " enters the game for B" (a1 is B, LEAVING)."""
    m = _SUB.match(text or "")
    if m and a2 is None:
        if not m.group(1) and m.group(2):
            return None, a1
        if m.group(1) and not m.group(2):
            return a1, None
    return a1, a2


def order_plays(g: pd.DataFrame) -> pd.DataFrame:
    """Plays in game order: period, then game clock counting down, then ESPN's sequence number.

    ESPN's sequence number alone is insertion order: a late-entered substitution or put-back can carry a sequence
    number several plays after its game-clock time (seen in 2019, label-free check). Sorting by ESPN's own clock
    first and its sequence number within the same clock reading keeps every tie in ESPN order."""
    c = g.clock_display_value.map(clock_seconds).to_numpy(float)
    c = np.where(np.isnan(c), -1.0, c)
    return g.assign(_c=-c).sort_values(["period_number", "_c", "sequence_number"], kind="stable").drop(columns="_c")


def points_of(r) -> int:
    """Points ESPN credits to the play (0 unless scoring_play)."""
    if not bool(r.scoring_play):
        return 0
    tt = str(r.type_text or "")
    if tt.startswith("Free Throw"):
        return 1
    sv = int(r.score_value) if r.score_value == r.score_value else 0
    if sv in (2, 3):
        return sv
    return 3 if "three point" in str(r.text or "").lower() else 2


def game_events(g: pd.DataFrame, home_id: int, away_id: int) -> list[dict]:
    """Engine events in ESPN sequence order. Extra keys ride along: a1, a2, a3 (athlete ids), tid (ESPN team id),
    type_id, pts (points credited by this play), made, three, ft."""
    g = order_plays(g)
    out: list[dict] = []
    hp = ap = 0
    for i, r in enumerate(g.itertuples(index=False)):
        tid = _f(r.team_id)
        team = "home" if tid == home_id else ("away" if tid == away_id else None)
        tt = str(r.type_text or "")
        tyid = int(r.type_id) if r.type_id == r.type_id else -1
        text = str(r.text or "")
        pts = points_of(r)
        if pts and team == "home":
            hp += pts
        elif pts and team == "away":
            ap += pts
        e = dict(play_id=str(i), seq=i, period=int(r.period_number), clock_s=clock_seconds(r.clock_display_value),
                 team=team, home_pts=hp, away_pts=ap, desc=f"{tt} | {text}", a1=_f(r.athlete_id_1),
                 a2=_f(r.athlete_id_2), a3=_f(r.athlete_id_3), tid=tid, type_id=tyid, pts=pts, ft=False,
                 made=False, three=False, espn_seq=int(r.sequence_number))
        et = "other"
        if tt.startswith("Free Throw"):
            e["ft"] = True
            e["made"] = bool(r.scoring_play)
            et = "ft_made" if e["made"] else "ft_miss"
            if "Technical" in tt and team:
                # the engine counts a technical free throw off a preceding technical foul by the other team
                out.append(dict(e, play_id=f"{i}t", etype="foul_technical", team="away" if team == "home" else "home",
                                pts=0, a1=None, a2=None, a3=None))
        elif bool(r.shooting_play):
            three = "three point" in text.lower() or (bool(r.scoring_play) and r.score_value == 3)
            e["three"] = three
            e["made"] = bool(r.scoring_play)
            et = ("made3" if three else "made2") if e["made"] else ("miss3" if three else "miss2")
        elif tyid in (155, 156) or "Rebound" in tt:
            et = "rebound"
        elif tyid not in NOT_TURNOVER and _TOV.search(tt):
            et = "turnover" if team else "other"
        elif tyid in OFFENSIVE_FOUL_IDS:
            et = "foul_offensive"
        elif tyid in FLAGRANT_IDS:
            et = "foul_flagrant"
        elif tyid in SHOOTING_FOUL_IDS:
            et = "foul_shooting"
        elif tyid in PERSONAL_FOUL_IDS:
            et = "foul_personal"
        elif tyid == 584 or tt == "Substitution":
            et = "substitution"
            e["sub_in"], e["sub_out"] = sub_players(text, e["a1"], e["a2"])
        elif tyid in TIMEOUT_IDS:
            et = "timeout"
        elif tyid in (11, 615) or tt in ("Jump Ball", "Jumpball"):
            et = "jump_ball"
        elif tyid == 412 or tt == "End Period":
            et = "end_period"
        elif tyid == 411 or tt == "Start Period":
            et = "start_period"
        e["etype"] = et
        out.append(e)
    return out


def possessions(events: list[dict]):
    """Adjudicated possessions: the project's reducer on the full, final event list."""
    return close_final(reduce_possessions(events))
