"""Per-team player rankings from the team's EARLIER games of the same season (experiment 005).

For a game on date D, a team's ranking uses only that team's games dated before D (a day's games enter the history
after the whole day is ranked, so a double-header or a same-day game can never leak). Rankings need at least
`min_team_games` earlier games. A player is eligible with at least `min_player_games` earlier games played for the
team and at least `min_mpg` minutes per game played.

  stars      top two by minutes per game
  creators   top two by creator score = (assists + unassisted made field goals + turnovers) per 36 minutes
  placebo    top two by minutes per game among eligible players who are not creators
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def team_rankings(games: pd.DataFrame, players: pd.DataFrame, min_team_games: int = 5, min_player_games: int = 3,
                  min_mpg: float = 15.0, top_n: int = 2) -> dict:
    """{(game_id, team_id): dict(stars=[...], creators=[...], placebo=[...], n_team_games=k) or None}.

    `games`: game_id, date, home_id, away_id (every game whose box score is usable). `players`: game_id, team_id,
    athlete_id, minutes, assists, turnovers, unassisted_fgm."""
    pl = players[players.minutes > 0]
    rows: dict[int, list] = {}
    for r in pl[["game_id", "team_id", "athlete_id", "minutes", "assists", "turnovers", "unassisted_fgm"]].itertuples(index=False):
        rows.setdefault(int(r.game_id), []).append((int(r.team_id), int(r.athlete_id), float(r.minutes), float(r.assists),
                                                     float(r.turnovers), float(r.unassisted_fgm)))
    acc: dict[int, dict[int, list]] = {}           # team -> athlete -> [games, minutes, assists, turnovers, unassisted]
    n_games: dict[int, int] = {}
    out: dict = {}
    for date, day in games.sort_values(["date", "game_id"]).groupby("date", sort=True):
        for r in day.itertuples(index=False):
            for tid in (int(r.home_id), int(r.away_id)):
                if n_games.get(tid, 0) < min_team_games:
                    out[(int(r.game_id), tid)] = None
                    continue
                el = []
                for a, (gp, mins, ast, tov, ufg) in acc[tid].items():
                    if gp >= min_player_games and mins / gp >= min_mpg:
                        el.append((a, mins / gp, (ast + ufg + tov) / mins * 36.0))
                if len(el) < top_n:
                    out[(int(r.game_id), tid)] = None
                    continue
                stars = [a for a, _, _ in sorted(el, key=lambda x: (-x[1], x[0]))[:top_n]]
                crea = [a for a, _, _ in sorted(el, key=lambda x: (-x[2], x[0]))[:top_n]]
                non = [x for x in el if x[0] not in crea]
                plc = [a for a, _, _ in sorted(non, key=lambda x: (-x[1], x[0]))[:top_n]]
                out[(int(r.game_id), tid)] = dict(stars=stars, creators=crea, placebo=plc if len(plc) >= top_n else None,
                                                 n_team_games=n_games[tid], n_eligible=len(el))
        for r in day.itertuples(index=False):        # the day's games enter the history only after the day is ranked
            rr = rows.get(int(r.game_id))
            if rr is None:
                continue
            for tid in (int(r.home_id), int(r.away_id)):
                n_games[tid] = n_games.get(tid, 0) + 1
                t = acc.setdefault(tid, {})
                for team, a, mins, ast, tov, ufg in rr:
                    if team != tid:
                        continue
                    v = t.setdefault(a, [0, 0.0, 0.0, 0.0, 0.0])
                    v[0] += 1; v[1] += mins; v[2] += ast; v[3] += tov; v[4] += ufg
    return out


def player_ratings(games: pd.DataFrame, players: pd.DataFrame, on_margin: pd.DataFrame, prior_poss: float = 1000.0) -> dict:
    """{(game_id, team_id): (ratings {athlete: r}, team minutes-weighted mean r)} from EARLIER games only.

    r = 100 x on-court margin / (on-court possessions + prior_poss): on-court margin per 100 possessions shrunk to
    zero with a `prior_poss`-possession prior. On-court margin is the player's team's points minus the opponent's
    over possessions that ended with him on the floor (from the rebuilt line-ups). `games` should hold only games
    whose line-ups and points are trusted; `players` supplies minutes (weights) and on-court possessions."""
    m = players.merge(on_margin, on=["game_id", "athlete_id"], how="left")
    m["on_margin"] = m.on_margin.fillna(0.0)
    rows: dict[int, list] = {}
    for r in m[["game_id", "team_id", "athlete_id", "minutes", "on_poss", "on_margin"]].itertuples(index=False):
        rows.setdefault(int(r.game_id), []).append((int(r.team_id), int(r.athlete_id), float(r.minutes),
                                                     float(r.on_poss), float(r.on_margin)))
    acc: dict[int, dict[int, list]] = {}          # team -> athlete -> [minutes, on_poss, on_margin]
    out: dict = {}
    for date, day in games.sort_values(["date", "game_id"]).groupby("date", sort=True):
        for r in day.itertuples(index=False):
            for tid in (int(r.home_id), int(r.away_id)):
                t = acc.get(tid)
                if not t:
                    out[(int(r.game_id), tid)] = ({}, 0.0)
                    continue
                rr = {a: 100.0 * v[2] / (v[1] + prior_poss) for a, v in t.items()}
                w = sum(v[0] for v in t.values())
                mean = sum(rr[a] * v[0] for a, v in t.items()) / w if w > 0 else 0.0
                out[(int(r.game_id), tid)] = (rr, mean)
        for r in day.itertuples(index=False):
            for team, a, mins, n, mg in rows.get(int(r.game_id), []):
                v = acc.setdefault(team, {}).setdefault(a, [0.0, 0.0, 0.0])
                v[0] += mins; v[1] += n; v[2] += mg
    return out


def flags_for_five(five: np.ndarray, rk: dict | None) -> dict:
    """Team-level flags for one five (athlete ids; a five with a padded slot gives NaN everywhere)."""
    nan = dict(S=np.nan, C=np.nan, C_pure=np.nan, Both=np.nan, S_only=np.nan, P=np.nan)
    if rk is None or (five < 0).any():
        return nan
    on = set(int(x) for x in five)
    star_on = bool(on & set(rk["stars"]))
    crea_on = bool(on & set(rk["creators"]))
    S = 0.0 if star_on else 1.0
    C = 0.0 if crea_on else 1.0
    out = dict(S=S, C=C, C_pure=float(C == 1 and star_on), Both=float(C == 1 and S == 1),
               S_only=float(S == 1 and crea_on), P=np.nan)
    if rk.get("placebo"):
        out["P"] = 0.0 if on & set(rk["placebo"]) else 1.0
    return out


def flags_matrix(M: np.ndarray, rk: dict | None) -> dict:
    """Vectorised `flags_for_five` over rows of an (n, 5) array of athlete ids (-1 = unknown slot)."""
    n = len(M)
    out = {f: np.full(n, np.nan) for f in ("S", "C", "C_pure", "Both", "S_only", "P")}
    if rk is None or n == 0:
        return out
    full = (M >= 0).all(1)
    star_on = np.isin(M, rk["stars"]).any(1)
    crea_on = np.isin(M, rk["creators"]).any(1)
    S = (~star_on).astype(float)
    C = (~crea_on).astype(float)
    vals = dict(S=S, C=C, C_pure=((C == 1) & star_on).astype(float), Both=((C == 1) & (S == 1)).astype(float),
                S_only=((S == 1) & crea_on).astype(float))
    if rk.get("placebo"):
        vals["P"] = (~np.isin(M, rk["placebo"]).any(1)).astype(float)
    for f, v in vals.items():
        out[f] = np.where(full, v, np.nan)
    return out
