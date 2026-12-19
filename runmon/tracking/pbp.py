"""Play-by-play CSV (stats-style, one file per game) -> the event dictionaries `runmon.possession` reduces.

Parse only. The mapping keeps the engine's rules: points come from the running score, technical free throws do
not change control, flagrant and clear-path free throws keep the ball, an offensive foul ends the trip.
"""
from __future__ import annotations

import csv
import re

from ..possession import close_final, reduce_possessions

_TECH_FT = re.compile(r"technical", re.I)
_DIST = re.compile(r"(\d+)'")
OFFENSIVE_FOULS = {4, 26}
SHOOTING_FOULS = {2, 29}
FLAGRANT_FOULS = {14, 15, 9}          # flagrant 1, flagrant 2, clear path: free throws and the ball


def _clock(s: str) -> float:
    m, _, sec = s.partition(":")
    return int(m) * 60 + float(sec or 0)


def _int(s: str) -> int | None:
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return None


def load_events(path: str, home_id: int, away_id: int) -> list[dict]:
    """Engine events in file order. Extra keys (player, dist_ft, three, made, eventnum, mtype) ride along."""
    out: list[dict] = []
    hp = ap = 0
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for i, r in enumerate(rows):
        mt = _int(r["EVENTMSGTYPE"]); act = _int(r["EVENTMSGACTIONTYPE"]) or 0
        if mt is None:
            continue
        desc = " | ".join(x for x in (r["HOMEDESCRIPTION"], r["NEUTRALDESCRIPTION"], r["VISITORDESCRIPTION"]) if x)
        p1 = _int(r["PLAYER1_ID"]); t1 = _int(r["PLAYER1_TEAM_ID"])
        tid = t1 if t1 in (home_id, away_id) else (p1 if p1 in (home_id, away_id) else None)
        team = "home" if tid == home_id else ("away" if tid == away_id else None)
        if r["SCORE"] and "-" in r["SCORE"]:
            a, _, h = r["SCORE"].partition("-")
            try:
                ap, hp = int(a), int(h)       # the column reads "visitor - home"
            except ValueError:
                pass
        own = r["HOMEDESCRIPTION"] if team == "home" else r["VISITORDESCRIPTION"] if team == "away" else desc
        e = dict(play_id=f"{i}", seq=i, period=_int(r["PERIOD"]) or 0, clock_s=_clock(r["PCTIMESTRING"]),
                 team=team, home_pts=hp, away_pts=ap, desc=desc, eventnum=_int(r["EVENTNUM"]), mtype=mt,
                 player=p1 if team and t1 else None)
        et = "other"
        if mt in (1, 2):
            three = "3PT" in (own or desc)
            et = ("made3" if three else "made2") if mt == 1 else ("miss3" if three else "miss2")
            m = _DIST.search(own or desc)
            e.update(three=three, made=mt == 1, dist_ft=float(m.group(1)) if m else None,
                     blocked="BLOCK" in desc)
        elif mt == 3:
            miss = (own or desc).lstrip().startswith("MISS")
            et = "ft_miss" if miss else "ft_made"
            if _TECH_FT.search(desc) and team:
                # the engine counts a technical free throw off a preceding technical foul by the other team
                out.append(dict(e, play_id=f"{i}t", etype="foul_technical", team="away" if team == "home" else "home",
                                player=None, mtype=6))
        elif mt == 4:
            et = "rebound"
        elif mt == 5:
            et = "turnover" if team else "other"
            if act == 0 and "turnover" not in desc.lower():
                et = "other"
        elif mt == 6:
            if act in OFFENSIVE_FOULS:
                et = "foul_offensive"
            elif act in FLAGRANT_FOULS:
                et = "foul_flagrant"
            elif act in SHOOTING_FOULS:
                et = "foul_shooting"
            elif act in (11, 12, 13, 16, 17, 18, 19, 25, 30):
                et = "other"                   # technicals are signalled at the free throw (see above)
            else:
                et = "foul_personal"
        elif mt == 8:
            et = "substitution"
        elif mt == 9:
            et = "timeout"
        elif mt == 10:
            et = "jump_ball"
        elif mt == 12:
            et = "start_period"
        elif mt == 13:
            et = "end_period"
        e["etype"] = et
        out.append(e)
    return out


def possessions(events: list[dict]):
    """Adjudicated possessions (the engine's reducer on the full, final event list)."""
    return close_final(reduce_possessions(events))
