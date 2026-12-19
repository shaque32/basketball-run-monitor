"""Experiment 005: is the "no shot creator on the floor" effect creator-specific or "the team's best players
sitting", on many seasons of public play-by-play line-ups, and does the Kalshi price already carry it?
See experiments/005/protocol.md.

  python -m runmon.exp005 stage1 [--seasons 2006 ...]   per-season open and sealed tables (line-ups, possessions)
  python -m runmon.exp005 quality                       line-up gate and reconciliation report (label-free for CONFIRM)
  python -m runmon.exp005 explore                       exploration battery on EXPLORE seasons (ledger json)
  python -m runmon.exp005 confirm                       the frozen tests on CONFIRM seasons, once (access log)
  python -m runmon.exp005 market                        Part 2 descriptive market study (season 2027, Oct 20 - Nov 30)

Open tables (label-free) and sealed tables (possession points, final scores, on-court margins) are written
separately. For a CONFIRM season the sealed tables are read only by `confirm()` after the access-log check
(`_sealed()` refuses otherwise).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sys
from multiprocessing import Pool

import numpy as np
import pandas as pd
import yaml

from .eval.guards import ExperimentAccessLog

EXP_DIR = "experiments/005"
RAW = "data/raw/espn_sdv"
DERIVED = "data/derived/exp005"
EXPERIMENT_ID = "005-confirm"
EXPLORE_SEASONS = list(range(2006, 2016)) + [2017, 2018, 2019]
CONFIRM_SEASONS = [2022, 2023, 2024, 2025, 2026]
MARKET_SEASON = 2027
ALL_SEASONS = EXPLORE_SEASONS + CONFIRM_SEASONS + [MARKET_SEASON]


def load_config(path: str | None = None) -> dict:
    with open(path or os.path.join(EXP_DIR, "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def config_hash(path: str | None = None) -> str:
    with open(path or os.path.join(EXP_DIR, "config.yaml"), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


class ConfirmSealed(Exception):
    """A CONFIRM season's points were requested outside the one logged confirm run."""


# ------------------------------------------------------------------------------------------------ stage 1
def _one(args):
    from .lineups.build import process_game
    g, b = args
    try:
        return process_game(g, b)
    except Exception as ex:                                   # one bad game must not stop a season
        return dict(game=dict(game_id=int(g.game_id.iloc[0]), status=f"error {type(ex).__name__}: {ex}"))


def stage1_season(season: int, workers: int = 3, derived: str = DERIVED, raw: str = RAW) -> dict:
    from .lineups import espn
    p, b = espn.load_season(os.path.join(raw, f"play_by_play_{season}.parquet"), os.path.join(raw, f"player_box_{season}.parquet"))
    p = p[p.season_type == 2]
    b = b[b.season_type == 2] if "season_type" in b else b
    bg = dict(tuple(b.groupby("game_id")))
    jobs = [(g, bg.get(gid, b.iloc[0:0])) for gid, g in p.groupby("game_id")]
    with Pool(workers) as pool:
        res = list(pool.imap(_one, jobs, chunksize=8))
    os.makedirs(os.path.join(derived, "open"), exist_ok=True)
    os.makedirs(os.path.join(derived, "sealed"), exist_ok=True)
    games = pd.DataFrame([r["game"] for r in res])
    games["season"] = season
    games.to_parquet(os.path.join(derived, "open", f"{season}_games.parquet"))
    for k in ("poss", "players", "subs", "fouls"):
        parts = [r[k] for r in res if k in r and len(r[k])]
        if parts:
            pd.concat(parts, ignore_index=True).to_parquet(os.path.join(derived, "open", f"{season}_{k}.parquet"))
    pd.DataFrame([r["sealed_game"] for r in res if "sealed_game" in r]).to_parquet(
        os.path.join(derived, "sealed", f"{season}_games.parquet"))
    for k in ("poss", "players"):
        parts = [r[f"sealed_{k}"] for r in res if f"sealed_{k}" in r and len(r[f"sealed_{k}"])]
        pd.concat(parts, ignore_index=True).to_parquet(os.path.join(derived, "sealed", f"{season}_{k}.parquet"))
    ok = games.status == "ok"
    return dict(season=season, games=int(len(games)), ok=int(ok.sum()),
                gate_fail=int((games.loc[ok, "mc_max_err"] > 1.5).sum()))


def stage1(seasons: list[int], workers: int = 3) -> list[dict]:
    out = []
    for s in seasons:
        r = stage1_season(s, workers)
        print(json.dumps(r), flush=True)
        out.append(r)
    return out


# ------------------------------------------------------------------------------------------------ table access
def open_table(season: int, kind: str, derived: str = DERIVED) -> pd.DataFrame:
    return pd.read_parquet(os.path.join(derived, "open", f"{season}_{kind}.parquet"))


def _sealed(season: int, kind: str, cfg: dict, token: str | None = None, derived: str = DERIVED) -> pd.DataFrame:
    """Possession points, final scores and on-court margins. CONFIRM seasons only with the confirm token."""
    if season in cfg["seasons"]["confirm"] and token != config_hash():
        raise ConfirmSealed(f"season {season} is a CONFIRM season: points are sealed until the frozen confirm run")
    return pd.read_parquet(os.path.join(derived, "sealed", f"{season}_{kind}.parquet"))



# ------------------------------------------------------------------------------------------------ quality
def quality(cfg: dict, derived: str = DERIVED) -> dict:
    """Line-up gate per season (label-free) and, for EXPLORE seasons and season 2027, points reconciliation.
    CONFIRM reconciliation is reported by the confirm run."""
    rows = []
    for s in cfg["seasons"]["explore"] + cfg["seasons"]["confirm"] + [cfg["seasons"]["market"]] + cfg["seasons"].get("excluded_reported", []):
        g = open_table(s, "games", derived)
        ok = g.status == "ok"
        gate = ok & (g.mc_max_err <= cfg["gate"]["max_minutes_err"])
        r = dict(season=s, block=("explore" if s in cfg["seasons"]["explore"] else "confirm" if s in cfg["seasons"]["confirm"]
                                  else "market" if s == cfg["seasons"]["market"] else "excluded"),
                 games=int(len(g)), processed=int(ok.sum()), gate_pass=int(gate.sum()), gate_drop=int((ok & ~gate).sum()),
                 drop_rate=float((ok & ~gate).sum() / max(1, ok.sum())), repaired_games=int((g.loc[ok, "mc_repairs"] > 0).sum()),
                 id_remaps=int(g.loc[ok, "mc_id_remaps"].sum()), mean_abs_err_min=float(g.loc[gate, "mc_mean_err"].mean()),
                 players_within_1min=float(g.loc[ok, "mc_within_1"].sum() / g.loc[ok, "mc_n_players"].sum()))
        if s not in cfg["seasons"]["confirm"]:
            sg = pd.read_parquet(os.path.join(derived, "sealed", f"{s}_games.parquet"))
            rec = g[["game_id"]].merge(sg, on="game_id", how="left").reconciles.fillna(False).astype(bool)
            r["reconcile_rate"] = float(rec[ok.to_numpy()].mean())
            r["usable"] = int((gate.to_numpy() & rec.to_numpy()).sum())
        rows.append(r)
    t = pd.DataFrame(rows)
    used = t[t.block.isin(["explore", "confirm"])]
    out = dict(per_season=rows, overall_drop_rate=float(used.gate_drop.sum() / used.processed.sum()),
               explore_drop_rate=float(t[t.block == "explore"].gate_drop.sum() / t[t.block == "explore"].processed.sum()),
               confirm_drop_rate=float(t[t.block == "confirm"].gate_drop.sum() / t[t.block == "confirm"].processed.sum()),
               stop_rule=f"stop if overall drop rate > {cfg['gate']['max_drop_rate']}")
    out["stop"] = bool(out["overall_drop_rate"] > cfg["gate"]["max_drop_rate"])
    os.makedirs(os.path.join(EXP_DIR, "results"), exist_ok=True)
    with open(os.path.join(EXP_DIR, "results", "quality.json"), "w") as f:
        json.dump(out, f, indent=1)
    return out



# ------------------------------------------------------------------------------------------------ context inputs
def elo_by_game(games: pd.DataFrame, finals: pd.DataFrame, cfg: dict) -> dict:
    """{game_id: home Elo minus away Elo before the game} from EARLIER final scores of the same season (all teams
    start at 1500, K and margin multiplier as experiment 004, home advantage in the expectation)."""
    c = cfg["context"]
    fin = finals.set_index("game_id")
    elo: dict[int, float] = {}
    out = {}
    for date, day in games.sort_values(["date", "game_id"]).groupby("date", sort=True):
        for r in day.itertuples(index=False):
            out[int(r.game_id)] = elo.get(int(r.home_id), 1500.0) - elo.get(int(r.away_id), 1500.0)
        for r in day.itertuples(index=False):
            if int(r.game_id) not in fin.index:
                continue
            fh, fa = fin.loc[int(r.game_id), "final_home_box"], fin.loc[int(r.game_id), "final_away_box"]
            if not (fh == fh and fa == fa) or fh == fa:
                continue
            eh, ea = elo.get(int(r.home_id), 1500.0), elo.get(int(r.away_id), 1500.0)
            d = eh - ea + c["elo_home_adv"]
            exp_h = 1.0 / (1.0 + 10 ** (-d / 400.0))
            mov = math.log(abs(fh - fa) + 1.0) * 2.2 / ((d * (1 if fh > fa else -1)) * 0.001 + 2.2)
            delta = c["elo_k"] * mov * ((1.0 if fh > fa else 0.0) - exp_h)
            elo[int(r.home_id)], elo[int(r.away_id)] = eh + delta, ea - delta
    return out


FLAGS = ("S", "C", "C_pure", "Both", "S_only", "P")
CANDIDATES = ("S", "C", "C_pure", "Both", "S_only")


def context_cols() -> list[str]:
    return (["margin", "margin_x_time", "next_off", "sec_frac", "elo_diff", "spread", "spread_avail", "x_m8", "ot"]
            + [f"bin_{q}_{k}" for q in range(1, 5) for k in range(4)])


def season_table(season: int, cfg: dict, token: str | None = None, derived: str = DERIVED,
                 with_points: bool = True) -> tuple[pd.DataFrame, dict]:
    """Every possession of the season's usable games with flags, Q, context and labels (decisions marked).

    With `with_points=False` only label-free columns are built (rankings, flags) and no sealed table is read;
    games are then those passing the line-up gate only."""
    from .lineups.rankings import flags_matrix, player_ratings, team_rankings
    g = open_table(season, "games", derived)
    g = g[g.status == "ok"].copy()
    g["date"] = g.date.astype(str)
    players = open_table(season, "players", derived)
    rk = team_rankings(g, players, cfg["flags"]["min_team_games"], cfg["flags"]["min_player_games"],
                       cfg["flags"]["min_mpg"], cfg["flags"]["top_n"])
    gate = (g.mc_max_err <= cfg["gate"]["max_minutes_err"]) & (g.n_periods >= 4)
    info = dict(season=season, games_processed=int(len(g)), gate_pass=int(gate.sum()))
    if with_points:
        sg = _sealed(season, "games", cfg, token, derived)
        g = g.merge(sg, on="game_id", how="left")
        rec = g.reconciles.fillna(False).astype(bool)
        info["reconcile_rate"] = float(rec.mean())
        usable = gate.to_numpy() & rec.to_numpy()
        elo = elo_by_game(g, sg, cfg)
        spl = _sealed(season, "players", cfg, token, derived)
        rat = player_ratings(g[usable], players[players.game_id.isin(set(g.game_id[usable]))], spl, cfg["q"]["prior_poss"])
    else:
        usable = gate.to_numpy()
        elo, rat = {}, {}
    info["usable"] = int(usable.sum())
    gu = g[usable].set_index("game_id")
    poss = open_table(season, "poss", derived)
    poss = poss[poss.game_id.isin(set(gu.index))]
    if with_points:
        poss = poss.merge(_sealed(season, "poss", cfg, token, derived), on=["game_id", "idx"], how="left")
    parts = []
    for gid, p in poss.groupby("game_id", sort=False):
        p = p.sort_values("idx")
        r = gu.loc[gid]
        n = len(p)
        H = p[["h1", "h2", "h3", "h4", "h5"]].to_numpy()
        A = p[["a1", "a2", "a3", "a4", "a5"]].to_numpy()
        d = dict(season=np.full(n, season), game_id=np.full(n, gid), day=np.full(n, r.date), idx=p.idx.to_numpy(),
                 team_home=p.team_home.to_numpy(bool), period=p.period.to_numpy(), clock=p.end_clock.to_numpy(float),
                 end_reason=p.end_reason.to_numpy())
        for side, M, tid in (("home", H, int(r.home_id)), ("away", A, int(r.away_id))):
            fl = flags_matrix(M, rk.get((int(gid), tid)))
            for f in FLAGS:
                d[f"{f}_{side}"] = fl[f]
            if with_points:
                rr, mean = rat.get((int(gid), tid), ({}, 0.0))
                look = np.vectorize(lambda a: rr.get(int(a), 0.0), otypes=[float])(M) if n else np.zeros((0, 5))
                q = np.where((M >= 0).all(1), look.sum(1) - 5.0 * mean, np.nan)
                d[f"Q_{side}"] = q
        df = pd.DataFrame(d)
        for f in FLAGS:
            df[f] = df[f"{f}_away"] - df[f"{f}_home"]            # positive = home advantage
        if with_points:
            m = (p.pts_home - p.pts_away).to_numpy(float)
            cs = np.r_[0.0, np.cumsum(m)]
            i = np.arange(n)
            df["margin"] = cs[i + 1]
            df["x_m8"] = cs[i + 1] - cs[np.maximum(0, i + 1 - 8)]
            for h in (8, 16):
                y = np.full(n, np.nan)
                okk = i + h < n
                y[okk] = cs[i[okk] + 1 + h] - cs[i[okk] + 1]
                df[f"y{h}"] = y
            df["Q_raw"] = df.Q_home - df.Q_away
            df["elo_diff"] = elo.get(int(gid), 0.0) / 100.0
            sp = r.spread
            df["spread"] = float(sp) if sp == sp else 0.0
            df["spread_avail"] = 1.0 if sp == sp else 0.0
        parts.append(df)
    t = pd.concat(parts, ignore_index=True)
    t["is_decision"] = t.end_reason.isin(["def_rebound", "turnover"])
    per = np.minimum(t.period.to_numpy(), 5)
    clock = t.clock.to_numpy(float)
    left = np.where(per <= 4, (4 - per) * 720.0 + clock, clock)
    t["sec_frac"] = left / 2880.0
    t["next_off"] = np.where(t.team_home.to_numpy(), -1.0, 1.0)          # the other team has the ball next
    pb = np.minimum(per, 4) - 1
    cb = np.minimum(3, (np.nan_to_num(clock) // 180).astype(int))
    for q in range(4):
        for k in range(4):
            t[f"bin_{q + 1}_{k}"] = ((pb == q) & (cb == k) & (per <= 4)).astype(np.float32)
    t["ot"] = (per > 4).astype(np.float32)
    if with_points:
        t["margin_x_time"] = t.margin * t.sec_frac
        t["garbage"] = (t.period >= 4) & (t.margin.abs() >= cfg["decisions"]["garbage_margin"])
    return t, info



def explore(cfg: dict) -> dict:          # stage 2
    raise NotImplementedError


def confirm(cfg: dict) -> dict:          # stage 3
    raise NotImplementedError


def market(cfg: dict) -> dict:           # stage 4
    raise NotImplementedError

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="runmon.exp005")
    ap.add_argument("cmd", choices=["stage1", "quality", "explore", "confirm", "market"])
    ap.add_argument("--seasons", type=int, nargs="*", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "stage1":
        stage1(a.seasons or ALL_SEASONS)
    else:
        cfg = load_config()
        fn = {"quality": quality, "explore": explore, "confirm": confirm, "market": market}[a.cmd]
        r = fn(cfg)
        print(json.dumps(r, indent=1, default=str)[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
