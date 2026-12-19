"""One ESPN game -> label-free ("open") tables and a sealed points table (experiment 005).

Open tables hold nothing derived from points scored in the game itself except box-score counting stats that the
rankings of LATER games use (minutes, assists, turnovers, made field goals). Possession points, final scores,
reconciliation and on-court margins go to the sealed tables, which `runmon.exp005` reads for a CONFIRM season only
inside the one logged confirm run.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import espn
from .rebuild import lineup_before_clock, minutes_check, rebuild_repaired

PAD = -1


def _five(t: tuple) -> list[int]:
    t = list(t)[:5]
    return t + [PAD] * (5 - len(t))


def remap_unknown_ids(ev: list[dict], team_of: dict[int, str], bmin: dict[int, float]) -> int:
    """Play-by-play athlete ids missing from the box score (a known ESPN id mismatch for a few players). When a team
    has exactly one such id, seen as the acting player of that team's plays, and exactly one box player with
    minutes who never appears in the play-by-play, the id is mapped to him. Returns the number of ids mapped."""
    seen: set[int] = set()
    unknown: dict[int, dict[str, int]] = {}
    for e in ev:
        for k in ("a1", "a2", "a3", "sub_in", "sub_out"):
            a = e.get(k)
            if a is None:
                continue
            seen.add(a)
            if a not in team_of and k in ("a1", "sub_in", "sub_out") and e.get("team") in ("home", "away"):
                unknown.setdefault(a, {}).setdefault(e["team"], 0)
                unknown[a][e["team"]] += 1
    n = 0
    mapping = {}
    for side in ("home", "away"):
        u = [a for a, c in unknown.items() if max(c, key=c.get) == side]
        m = [a for a, t in team_of.items() if t == side and bmin.get(a, 0) > 0 and a not in seen]
        if len(u) == 1 and len(m) == 1:
            mapping[u[0]] = m[0]
            n += 1
    if mapping:
        for e in ev:
            for k in ("a1", "a2", "a3", "sub_in", "sub_out"):
                if e.get(k) in mapping:
                    e[k] = mapping[e[k]]
    return n


def process_game(g: pd.DataFrame, box: pd.DataFrame) -> dict:
    """g: the game's play-by-play rows; box: the game's box rows. Returns dict of small DataFrames/rows."""
    gid = int(g.game_id.iloc[0])
    home_id, away_id = int(g.home_team_id.iloc[0]), int(g.away_team_id.iloc[0])
    sp = g.home_team_spread.iloc[0] if "home_team_spread" in g else np.nan
    av = bool(g.game_spread_available.iloc[0]) if "game_spread_available" in g and g.game_spread_available.iloc[0] == g.game_spread_available.iloc[0] else False
    game = dict(game_id=gid, season=int(g.season.iloc[0]), date=str(g.game_date.iloc[0]), home_id=home_id, away_id=away_id,
                home_abbr=str(g.home_team_abbrev.iloc[0]), away_abbr=str(g.away_team_abbrev.iloc[0]),
                spread=float(sp) if av and sp == sp else np.nan, n_plays=int(len(g)), status="ok")
    b = box[box.team_id.isin([home_id, away_id]) & box.athlete_id.notna()].drop_duplicates("athlete_id")
    if "athlete_display_name" in b and b.duplicated(["team_id", "athlete_display_name"]).any():
        # the same player listed twice under two ids: keep the id the play-by-play uses
        in_pbp = set(pd.concat([g.athlete_id_1, g.athlete_id_2, g.athlete_id_3]).dropna().astype(int))
        dup = b.duplicated(["team_id", "athlete_display_name"], keep=False)
        b = b[~dup | b.athlete_id.astype(int).isin(in_pbp)].drop_duplicates(["team_id", "athlete_display_name"])
        game["box_duplicates"] = int(dup.sum())
    if len(b) == 0:
        game["status"] = "no box"
        return dict(game=game)
    side_of_team = {home_id: "home", away_id: "away"}
    team_of = {int(a): side_of_team[int(t)] for a, t in zip(b.athlete_id, b.team_id)}
    bmin = {int(a): (float(m) if m == m else 0.0) for a, m in zip(b.athlete_id, b.minutes)}
    starters = {s: [int(a) for a, t, st in zip(b.athlete_id, b.team_id, b.starter) if side_of_team[int(t)] == s and bool(st)]
                for s in ("home", "away")}
    ev = espn.game_events(g, home_id, away_id)
    n_remap = remap_unknown_ids(ev, team_of, bmin)
    rb, lev, n_rep = rebuild_repaired(ev, team_of, starters, bmin)
    mc = minutes_check(rb, bmin)
    mc["repairs"] = n_rep
    mc["id_remaps"] = n_remap
    game.update({f"mc_{k}": v for k, v in mc.items()})
    game["n_periods"] = int(max(e["period"] for e in ev)) if ev else 0
    game["starters_ok"] = bool(len(starters["home"]) == 5 and len(starters["away"]) == 5)
    fin = {s: b[b.team_id == t].team_score.iloc[0] if (b.team_id == t).any() else np.nan for s, t in (("home", home_id), ("away", away_id))}
    red = espn.possessions(ev)
    seq_to_i = {e["seq"]: i for i, e in enumerate(lev) if e["play_id"].isdigit()}
    rows, pts = [], []
    for p in red.possessions:
        i = seq_to_i.get(p.end_seq)
        lu = lineup_before_clock(lev, rb, i) if i is not None else ((), ())
        h, a = _five(lu[0]), _five(lu[1])
        rows.append(dict(game_id=gid, idx=p.idx, team_home=p.team == "home", period=p.period,
                         start_clock=p.start_clock_s if p.start_clock_s is not None else np.nan,
                         end_clock=p.end_clock_s if p.end_clock_s is not None else np.nan, end_reason=p.end_reason,
                         end_seq=p.end_seq if p.end_seq is not None else -1, n_home_on=len(lu[0]), n_away_on=len(lu[1]),
                         h1=h[0], h2=h[1], h3=h[2], h4=h[3], h5=h[4], a1=a[0], a2=a[1], a3=a[2], a4=a[3], a5=a[4]))
        pts.append(dict(game_id=gid, idx=p.idx, pts_home=p.pts_home, pts_away=p.pts_away))
    poss = pd.DataFrame(rows)
    ppts = pd.DataFrame(pts)
    # player-game: box counting stats, rebuilt minutes, unassisted made field goals, on-court possessions
    unast: dict[int, int] = {}
    for e in ev:
        if e["etype"] in ("made2", "made3") and e.get("a1") is not None and e.get("a2") is None:
            unast[e["a1"]] = unast.get(e["a1"], 0) + 1
    on_n: dict[int, int] = {}
    on_m: dict[int, float] = {}
    if len(poss):
        m = (ppts.pts_home - ppts.pts_away).to_numpy(float)
        H = poss[["h1", "h2", "h3", "h4", "h5"]].to_numpy()
        A = poss[["a1", "a2", "a3", "a4", "a5"]].to_numpy()
        for j in range(len(poss)):
            for a in H[j]:
                if a != PAD:
                    on_n[a] = on_n.get(a, 0) + 1; on_m[a] = on_m.get(a, 0.0) + m[j]
            for a in A[j]:
                if a != PAD:
                    on_n[a] = on_n.get(a, 0) + 1; on_m[a] = on_m.get(a, 0.0) - m[j]
    pl, plp = [], []
    for r in b.itertuples(index=False):
        a = int(r.athlete_id)
        pl.append(dict(game_id=gid, athlete_id=a, side=team_of[a], team_id=int(r.team_id),
                       minutes=float(r.minutes) if r.minutes == r.minutes else 0.0,
                       rebuilt_min=rb.seconds.get(a, 0.0) / 60.0, assists=float(r.assists or 0) if r.assists == r.assists else 0.0,
                       turnovers=float(r.turnovers) if r.turnovers == r.turnovers else 0.0,
                       fgm=float(r.field_goals_made) if r.field_goals_made == r.field_goals_made else 0.0,
                       unassisted_fgm=float(unast.get(a, 0)), on_poss=int(on_n.get(a, 0)), starter=bool(r.starter)))
        plp.append(dict(game_id=gid, athlete_id=a, on_margin=float(on_m.get(a, 0.0))))
    subs = [dict(game_id=gid, seq=e["seq"], espn_seq=e["espn_seq"], period=e["period"], clock=e["clock_s"],
                 side=team_of.get(e.get("sub_out")) or team_of.get(e.get("sub_in")),
                 a_in=e.get("sub_in") if e.get("sub_in") is not None else PAD,
                 a_out=e.get("sub_out") if e.get("sub_out") is not None else PAD)
            for e in ev if e["etype"] == "substitution"]
    # fouls per player with period and clock (foul-trouble exits in Part 2); label-free
    fouls = [dict(game_id=gid, seq=e["seq"], period=e["period"], clock=e["clock_s"], athlete_id=e["a1"])
             for e in ev if e["etype"].startswith("foul_") and e["etype"] != "foul_technical" and e.get("a1") is not None]
    sealed_game = dict(game_id=gid, final_home_box=float(fin["home"]), final_away_box=float(fin["away"]),
                       final_home_pbp=red.final_home, final_away_pbp=red.final_away,
                       reconciles=bool(red.final_home == fin["home"] and red.final_away == fin["away"] and red.reconciles()))
    return dict(game=game, poss=poss, players=pd.DataFrame(pl), subs=pd.DataFrame(subs), fouls=pd.DataFrame(fouls),
                sealed_game=sealed_game, sealed_poss=ppts, sealed_players=pd.DataFrame(plp))
