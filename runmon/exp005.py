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


def stage1_season(season: int, workers: int = 3, derived: str | None = None, raw: str | None = None) -> dict:
    derived, raw = derived or DERIVED, raw or RAW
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
def open_table(season: int, kind: str, derived: str | None = None) -> pd.DataFrame:
    derived = derived or DERIVED
    return pd.read_parquet(os.path.join(derived, "open", f"{season}_{kind}.parquet"))


def _sealed(season: int, kind: str, cfg: dict, token: str | None = None, derived: str | None = None) -> pd.DataFrame:
    """Possession points, final scores and on-court margins. CONFIRM seasons only with the confirm token."""
    derived = derived or DERIVED
    if season in cfg["seasons"]["confirm"] and (token is None or token != config_hash()):
        raise ConfirmSealed(f"season {season} is a CONFIRM season: points are sealed until the frozen confirm run")
    return pd.read_parquet(os.path.join(derived, "sealed", f"{season}_{kind}.parquet"))



# ------------------------------------------------------------------------------------------------ quality
def quality(cfg: dict, derived: str | None = None) -> dict:
    derived = derived or DERIVED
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


def season_table(season: int, cfg: dict, token: str | None = None, derived: str | None = None,
                 with_points: bool = True, max_date: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Every possession of the season's usable games with flags, Q, context and labels (decisions marked).

    With `with_points=False` only label-free columns are built (rankings, flags) and no sealed table is read;
    games are then those passing the line-up gate only."""
    from .lineups.rankings import flags_matrix, player_ratings, team_rankings
    g = open_table(season, "games", derived)
    g = g[g.status == "ok"].copy()
    g["date"] = g.date.astype(str)
    if max_date is not None:                      # later games are never read (rankings use earlier games anyway)
        g = g[g.date <= max_date]
    players = open_table(season, "players", derived)
    players = players[players.game_id.isin(set(g.game_id))]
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




# ------------------------------------------------------------------------------------------------ statistics
def _std(X: np.ndarray, mu=None, sd=None):
    if mu is None:
        mu = X.mean(axis=0); sd = X.std(axis=0); sd[sd == 0] = 1.0
    return (X - mu) / sd, mu, sd


def ols_boot(df: pd.DataFrame, ycol: str, controls: list[str], tests: list[str], n_boot: int = 4000, seed: int = 5,
             level: float = 0.975) -> dict:
    """Least squares of ycol on [1, standardised controls, raw test columns]; coefficients of the test columns
    (points per unit of the column) with whole game days resampled `n_boot` times (model refitted in each).
    Returns {test: dict(slope, lo, hi (one-sided at `level`), lo95, hi95, boot_sd)} plus counts."""
    cols = controls + tests
    d = df[np.isfinite(df[[ycol] + cols].to_numpy(float)).all(axis=1)]
    if len(d) < 200 or any(d[t].std() == 0 for t in tests):
        return dict(n=int(len(d)), tests={t: dict(slope=None) for t in tests})
    Xc, _, _ = _std(d[controls].to_numpy(float))
    X = np.c_[np.ones(len(d)), Xc, d[tests].to_numpy(float)]
    y = d[ycol].to_numpy(float)
    days, inv = np.unique(d.day.astype(str).to_numpy(), return_inverse=True)
    k = X.shape[1]
    A = np.zeros((len(days), k, k)); b = np.zeros((len(days), k))
    order = np.argsort(inv, kind="stable")
    bounds = np.r_[0, np.cumsum(np.bincount(inv, minlength=len(days)))]
    Xs, ys = X[order], y[order]
    for j in range(len(days)):
        sl = slice(bounds[j], bounds[j + 1])
        A[j] = Xs[sl].T @ Xs[sl]; b[j] = Xs[sl].T @ ys[sl]
    nt = len(tests)
    eps = np.eye(k) * 1e-6 * np.trace(A.sum(0)) / k
    for t in range(nt):
        eps[k - nt + t, k - nt + t] = 0.0
    point = np.linalg.solve(A.sum(0) + eps, b.sum(0))[-nt:]
    rng = np.random.default_rng(seed)
    boots = np.full((n_boot, nt), np.nan)
    for lo in range(0, n_boot, 250):
        m = min(250, n_boot - lo)
        w = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=m).astype(float)
        Ab = np.tensordot(w, A, axes=(1, 0)) + eps
        bb = w @ b
        for j in range(m):
            try:
                boots[lo + j] = np.linalg.solve(Ab[j], bb[j])[-nt:]
            except np.linalg.LinAlgError:
                pass
    out = {}
    a = 1.0 - level
    for t, name in enumerate(tests):
        bt = boots[:, t][np.isfinite(boots[:, t])]
        out[name] = dict(slope=float(point[t]), lo=float(np.quantile(bt, a)), hi=float(np.quantile(bt, 1 - a)),
                         lo95=float(np.quantile(bt, 0.025)), hi95=float(np.quantile(bt, 0.975)), boot_sd=float(bt.std(ddof=1)),
                         level=level, n_boot_ok=int(len(bt)))
    return dict(n=int(len(d)), n_days=int(len(days)), n_games=int(d.game_id.nunique()), tests=out)


def _ridge(X: np.ndarray, y: np.ndarray, alpha: float) -> np.ndarray:
    P = np.eye(X.shape[1]) * alpha
    P[0, 0] = 0.0
    return np.linalg.solve(X.T @ X + P, X.T @ y)


def _fit_predict(tr: pd.DataFrame, te: pd.DataFrame, ycol: str, cols: list[str], alpha: float) -> np.ndarray:
    Xtr, mu, sd = _std(tr[cols].to_numpy(float))
    bcoef = _ridge(np.c_[np.ones(len(tr)), Xtr], tr[ycol].to_numpy(float), alpha)
    Xte, _, _ = _std(te[cols].to_numpy(float), mu, sd)
    return np.c_[np.ones(len(te)), Xte] @ bcoef


def _ratio_boot(day: np.ndarray, gain: np.ndarray, base: np.ndarray, n_boot: int, seed: int, level: float) -> dict:
    days, inv = np.unique(day, return_inverse=True)
    g = np.bincount(inv, gain); b = np.bincount(inv, base)
    rng = np.random.default_rng(seed)
    r = np.empty(n_boot)
    for lo in range(0, n_boot, 1000):
        m = min(1000, n_boot - lo)
        w = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=m).astype(float)
        r[lo:lo + m] = (w @ g) / (w @ b)
    return dict(rel_gain=float(g.sum() / b.sum()), lo=float(np.quantile(r, 1 - level)), hi=float(np.quantile(r, level)),
                lo95=float(np.quantile(r, 0.025)), hi95=float(np.quantile(r, 0.975)), n_days=int(len(days)), level=level)


def gain(train: pd.DataFrame, test: pd.DataFrame, ycol: str, base: list[str], add: list[str], alpha: float,
         n_boot: int = 4000, seed: int = 5, level: float = 0.975) -> dict:
    """Relative squared-error gain on `test` of ridge(base + add) over ridge(base), both fitted on `train`."""
    cols = base + add
    tr = train[np.isfinite(train[[ycol] + cols].to_numpy(float)).all(axis=1)]
    te = test[np.isfinite(test[[ycol] + cols].to_numpy(float)).all(axis=1)]
    y = te[ycol].to_numpy(float)
    e0 = (y - _fit_predict(tr, te, ycol, base, alpha)) ** 2
    e1 = (y - _fit_predict(tr, te, ycol, cols, alpha)) ** 2
    r = _ratio_boot(te.day.astype(str).to_numpy(), e0 - e1, e0, n_boot, seed, level)
    r.update(n=int(len(te)), n_train=int(len(tr)))
    return r


def oof_gain_seasons(df: pd.DataFrame, ycol: str, base: list[str], add: list[str], alpha: float, n_boot: int = 4000) -> dict:
    """Leave-one-season-out out-of-fold gain of ridge(base + add) over ridge(base), pooled over seasons."""
    cols = base + add
    d = df[np.isfinite(df[[ycol] + cols].to_numpy(float)).all(axis=1)]
    G, B, D, per = [], [], [], {}
    for s in sorted(d.season.unique()):
        tr, te = d[d.season != s], d[d.season == s]
        y = te[ycol].to_numpy(float)
        e0 = (y - _fit_predict(tr, te, ycol, base, alpha)) ** 2
        e1 = (y - _fit_predict(tr, te, ycol, cols, alpha)) ** 2
        per[int(s)] = float((e0 - e1).sum() / e0.sum())
        G.append(e0 - e1); B.append(e0); D.append(te.day.astype(str).to_numpy())
    r = _ratio_boot(np.concatenate(D), np.concatenate(G), np.concatenate(B), n_boot, 5, 0.975)
    r["per_season"] = per
    return r


def persistence(df: pd.DataFrame, flag_col: str) -> dict:
    """Runs of a team-level flag (possession table, one game at a time): length in possessions and game seconds."""
    from .exp004 import persistence as p4
    d = df[["game_id", "period", "clock", flag_col]].rename(columns={"game_id": "gameid"})
    d["clock"] = d.groupby(["gameid", "period"]).clock.transform(lambda c: c.ffill().bfill()).fillna(0.0)
    return p4(d, flag_col)


# ------------------------------------------------------------------------------------------------ exploration
def _explore_season(args):
    season, cfg = args
    t, info = season_table(season, cfg)
    pers = {f: persistence(t, f"{f}_home") for f in FLAGS}
    d = t[t.is_decision & ~t.garbage].copy()
    keep = (["season", "game_id", "day", "idx", "period", "clock", "team_home", "y8", "y16", "Q_raw", "Q_home", "Q_away"]
            + context_cols() + [f"{f}{s}" for f in FLAGS for s in ("", "_home", "_away")])
    d = d[keep]
    for c in d.columns:
        if d[c].dtype == np.float64 and c not in ("y8", "y16", "margin", "Q_raw"):
            d[c] = d[c].astype(np.float32)
    info.update(decisions=int(len(d)), decisions_y8=int(np.isfinite(d.y8).sum()), possessions=int(len(t)),
                garbage_decisions=int((t.is_decision & t.garbage).sum()))
    return d, info, pers


def explore_table(cfg: dict, workers: int = 3) -> tuple[pd.DataFrame, list, dict]:
    with Pool(workers) as pool:
        res = pool.map(_explore_season, [(s, cfg) for s in cfg["seasons"]["explore"]])
    df = pd.concat([r[0] for r in res], ignore_index=True)
    return df, [r[1] for r in res], {int(r[1]["season"]): r[2] for r in res}


def explore(cfg: dict, n_boot: int = 4000) -> dict:
    """The recorded exploration battery on EXPLORE seasons (writes results/explore.json and the decision table)."""
    df, infos, pers = explore_table(cfg)
    q_sd = float(df.Q_raw.std())
    df["Q"] = df.Q_raw / q_sd
    df.to_parquet(os.path.join(DERIVED, "decisions_explore.parquet"))
    ctx = context_cols()
    alpha = cfg["context"]["ridge_alpha"]
    looks = []

    def add(kind, flag, horizon, controls, res, extra=None):
        t = res["tests"].get(flag, {})
        lk = dict(kind=kind, flag=flag, horizon=horizon, controls=controls, n=res.get("n"), n_days=res.get("n_days"),
                  slope=t.get("slope"), lo95=t.get("lo95"), hi95=t.get("hi95"), boot_sd=t.get("boot_sd"))
        if extra:
            lk.update(extra)
        lk["flag_95"] = bool(lk["slope"] is not None and (lk["lo95"] > 0 or lk["hi95"] < 0))
        looks.append(lk)
        return lk

    add("Q alone", "Q", "y8", "context", ols_boot(df, "y8", ctx, ["Q"], n_boot))
    summary = {}
    for f in FLAGS:
        a1 = add("flag", f, "y8", "context", ols_boot(df, "y8", ctx, [f], n_boot))
        a2 = add("flag", f, "y8", "context+Q", ols_boot(df, "y8", ctx + ["Q"], [f], n_boot))
        g = oof_gain_seasons(df, "y8", ctx + ["Q"], [f], alpha)
        a2.update(oof_gain=g["rel_gain"], oof_lo95=g["lo95"], oof_hi95=g["hi95"], oof_per_season=g["per_season"])
        a3 = add("flag", f, "y16", "context+Q", ols_boot(df, "y16", ctx + ["Q"], [f], n_boot))
        seas = {}
        for s in cfg["seasons"]["explore"]:
            r = add("flag by season", f, "y8", f"context+Q, season {s}", ols_boot(df[df.season == s], "y8", ctx + ["Q"], [f], 1000))
            seas[int(s)] = r["slope"]
        pos = sum(1 for v in seas.values() if v is not None and v > 0)
        summary[f] = dict(slope_ctx=a1["slope"], slope_q=a2["slope"], lo95_q=a2["lo95"], hi95_q=a2["hi95"],
                          oof_gain=g["rel_gain"], oof_lo95=g["lo95"], oof_hi95=g["hi95"], y16=a3["slope"],
                          seasons_positive=pos, seasons=len(seas), season_slopes=seas,
                          share_one_sided=float((df[f].abs() == 1).mean()), share_team_on=float(pd.concat([df[f"{f}_home"], df[f"{f}_away"]]).mean()))
    dec = ols_boot(df, "y8", ctx + ["Q"], ["C_pure", "Both", "S_only"], n_boot)
    for f in ("C_pure", "Both", "S_only"):
        add("decomposition (joint)", f, "y8", "context+Q+C_pure+Both+S_only", dict(dec, tests={f: dec["tests"][f]}))
    need = math.ceil(cfg["selection"]["min_season_share"] * len(cfg["seasons"]["explore"]))
    elig = [f for f in CANDIDATES if summary[f]["slope_q"] > 0 and summary[f]["seasons_positive"] >= need]
    pool_ = elig if elig else list(CANDIDATES)
    carried = max(pool_, key=lambda f: summary[f]["oof_gain"])
    yy = df[np.isfinite(df.y8)]
    out = dict(seasons=infos, games=int(df.game_id.nunique()), days=int(df.day.nunique()), decisions=int(len(df)),
               decisions_y8=int(len(yy)), y8_sd=float(yy.y8.std()), q_sd=q_sd, summary=summary,
               decomposition={k: v for k, v in dec["tests"].items()}, eligible=elig, carried=carried,
               carried_failed_stability=not bool(elig), min_seasons_positive=need, looks=looks, n_looks=len(looks),
               n_flagged=int(sum(lk["flag_95"] for lk in looks)), expected_noise_flags=0.05 * len(looks),
               persistence={str(s): p for s, p in pers.items()})
    with open(os.path.join(EXP_DIR, "results", "explore.json"), "w") as f:
        json.dump(out, f, indent=1, default=float)
    return out


# ------------------------------------------------------------------------------------------------ confirm
def verdict(slope: float, lo: float, hi: float, g: dict, n_pos: int, h: dict) -> str:
    if (slope >= h["min_slope"] and lo > 0 and g.get("rel_gain") is not None and g["rel_gain"] > 0 and g["lo"] > 0
            and n_pos >= h["min_seasons_correct_sign"]):
        return "supported"
    if slope <= 0 or hi < h["min_slope"]:
        return "unsupported"
    return "inconclusive"


def decomposition_word(dec: dict) -> str:
    if dec["C_pure"]["lo95"] > 0:
        return "creator"
    if dec["S_only"]["lo95"] > 0:
        return "stars-only"
    return "neither"


def confirm(cfg: dict, n_boot: int = 10000) -> dict:
    """One run. The access log is checked and written BEFORE any CONFIRM point is read."""
    if not cfg.get("frozen_flag"):
        raise RuntimeError("config is not frozen")
    h = config_hash()
    log = ExperimentAccessLog(os.path.join(EXP_DIR, "access_log.jsonl"))
    log.require_first_access(EXPERIMENT_ID, h)
    log.record(EXPERIMENT_ID, h, "confirm seasons' points and labels built; frozen primary test and secondaries evaluated")
    fz = cfg["frozen"]
    F = fz["carried_flag"]
    ctx = context_cols()
    alpha = cfg["context"]["ridge_alpha"]
    level = 1.0 - cfg["hurdles"]["alpha_one_sided"]
    train = pd.read_parquet(os.path.join(DERIVED, "decisions_explore.parquet"))
    train["Q"] = train.Q_raw / fz["q_sd"]
    parts, infos, pers = [], [], {}
    for season in cfg["seasons"]["confirm"]:
        t, info = season_table(season, cfg, token=h)
        pers[int(season)] = persistence(t, f"{F}_home")
        d = t[t.is_decision & ~t.garbage]
        info.update(decisions=int(len(d)), decisions_y8=int(np.isfinite(d.y8).sum()))
        infos.append(info)
        parts.append(d[["season", "game_id", "day", "y8", "y16", "Q_raw"] + ctx + [f"{f}{x}" for f in FLAGS for x in ("", "_home", "_away")]])
    test = pd.concat(parts, ignore_index=True)
    test["Q"] = test.Q_raw / fz["q_sd"]
    prim = ols_boot(test, "y8", ctx + ["Q"], [F], n_boot, seed=5, level=level)
    pt = prim["tests"][F]
    g = gain(train, test, "y8", ctx + ["Q"], [F], alpha, n_boot, seed=5, level=level)
    g_ctx = gain(train, test, "y8", ctx, [F], alpha, 2000, seed=5)
    by_season = {}
    for s_ in cfg["seasons"]["confirm"]:
        r = ols_boot(test[test.season == s_], "y8", ctx + ["Q"], [F], 2000)
        by_season[int(s_)] = {k: r["tests"][F].get(k) for k in ("slope", "lo95", "hi95")} | {"n": r.get("n")}
    n_pos = sum(1 for v in by_season.values() if v["slope"] is not None and v["slope"] > 0)
    word = verdict(pt["slope"], pt["lo"], pt["hi"], g, n_pos, cfg["hurdles"])
    yy = test[np.isfinite(test.y8.to_numpy(float)) & np.isfinite(test[F].to_numpy(float)) & np.isfinite(test.Q)]
    counts = dict(seasons=len(cfg["seasons"]["confirm"]), games=int(yy.game_id.nunique()), days=int(yy.day.nunique()),
                  decisions=int(len(yy)), team_flags_home=int((yy[f"{F}_home"] == 1).sum()),
                  team_flags_away=int((yy[f"{F}_away"] == 1).sum()), one_sided=int((yy[F].abs() == 1).sum()),
                  games_with_flag=int(yy[yy[F].abs() == 1].game_id.nunique()))
    sec = {}
    for f in FLAGS:
        r = ols_boot(test, "y8", ctx + ["Q"], [f], 2000)["tests"][f]
        r16 = ols_boot(test, "y16", ctx + ["Q"], [f], 2000)["tests"][f]
        rc = ols_boot(test, "y8", ctx, [f], 2000)["tests"][f]
        sec[f] = dict(y8_q={k: r.get(k) for k in ("slope", "lo95", "hi95")}, y16_q={k: r16.get(k) for k in ("slope", "lo95", "hi95")},
                      y8_context_only={k: rc.get(k) for k in ("slope", "lo95", "hi95")},
                      share_one_sided=float((test[f].abs() == 1).mean()))
    qa = ols_boot(test, "y8", ctx, ["Q"], 2000)["tests"]["Q"]
    dec = ols_boot(test, "y8", ctx + ["Q"], ["C_pure", "Both", "S_only"], n_boot)["tests"]
    out = dict(experiment_id=EXPERIMENT_ID, config_hash=h, run_at=dt.datetime.now(dt.timezone.utc).isoformat(),
               carried_flag=F, seasons=infos, counts=counts, y8_sd=float(yy.y8.std()),
               primary=dict(flag=F, slope=pt["slope"], lo=pt["lo"], hi=pt["hi"], lo95=pt["lo95"], hi95=pt["hi95"],
                            level=level, n=prim["n"], n_days=prim["n_days"], n_games=prim["n_games"],
                            gain=g, gain_over_context_without_q=g_ctx, by_season=by_season, seasons_correct_sign=n_pos,
                            verdict=word),
               secondary=sec, q_alone={k: qa.get(k) for k in ("slope", "lo95", "hi95")},
               decomposition={k: {a: v.get(a) for a in ("slope", "lo95", "hi95")} for k, v in dec.items()},
               decomposition_word=decomposition_word(dec), persistence={str(k): v for k, v in pers.items()})
    with open(os.path.join(EXP_DIR, "results", "confirm.json"), "w") as f:
        json.dump(out, f, indent=1, default=float)
    return out


# ------------------------------------------------------------------------------------------------ Part 2: market
def market_rows(cfg: dict) -> tuple[list[dict], dict]:
    """Stints of the carried flag in season-2027 games dated within the market EXPLORE block, with wall times,
    candle mids, points during the stint and the frozen 003 context forecast. Reads no later game."""
    from .backfill import _pbp_with_wall, build_meta, iter_event_dirs, load_raw_game
    from .eval.splits import game_date
    from .exp002 import candle_at_or_after, candle_mids
    from .exp003 import derive_ctx, load_spec, predict_context
    from .lineups import espn
    from .lineups import market as M
    from .lineups.build import remap_unknown_ids
    from .lineups.rankings import flags_matrix, team_rankings
    from .lineups.rebuild import rebuild_repaired

    mk = cfg["market"]
    lo, hi = mk["block"]
    F = cfg["frozen"]["carried_flag"]
    season = cfg["seasons"]["market"]
    p, b = espn.load_season(os.path.join(RAW, f"play_by_play_{season}.parquet"), os.path.join(RAW, f"player_box_{season}.parquet"))
    p = p[(p.season_type == 2)]
    p = p[(p.game_date.astype(str) >= lo) & (p.game_date.astype(str) <= hi)]
    gtab = open_table(season, "games")
    gtab["date"] = gtab.date.astype(str)
    gtab = gtab[(gtab.status == "ok") & (gtab.date >= lo) & (gtab.date <= hi)]
    players = open_table(season, "players")
    players = players[players.game_id.isin(set(gtab.game_id))]
    rk = team_rankings(gtab, players, cfg["flags"]["min_team_games"], cfg["flags"]["min_player_games"],
                       cfg["flags"]["min_mpg"], cfg["flags"]["top_n"])
    gate_ok = set(gtab.game_id[(gtab.mc_max_err <= cfg["gate"]["max_minutes_err"]) & (gtab.n_periods >= 4)])
    # Kalshi games on disk within the block
    kal = {}
    for d in iter_event_dirs("data/raw/kalshi"):
        tk = os.path.basename(d)
        try:
            gd = game_date(tk).isoformat()
        except ValueError:
            continue
        if not (lo <= gd <= hi):
            continue
        raw = load_raw_game(d)
        if not raw.mapped:
            continue
        meta = build_meta(raw, {})
        kal[(gd, meta.home.code, meta.away.code)] = raw
    spec = load_spec()
    dec = pd.read_parquet("data/derived/dataset_002_explore.parquet")
    dec = dec[(dec.date >= lo) & (dec.date <= hi)]
    dec_by_game = {k: v for k, v in dec.groupby("game_id")}
    hz = json.load(open(os.path.join("experiments", "003", "hurdles.json")))
    flag_key = {"S": "stars", "C": "creators", "C_pure": "creators", "Both": "creators", "S_only": "stars", "P": "placebo"}[F]
    rows, align, gaps = [], [], []
    stats = dict(espn_games=int(p.game_id.nunique()), gate_pass=0, matched=0, kalshi_games=len(kal))
    hist: dict[int, list] = {}
    bg = dict(tuple(b.groupby("game_id")))
    games_sorted = gtab.sort_values(["date", "game_id"])
    for r in games_sorted.itertuples(index=False):
        gid = int(r.game_id)
        g = p[p.game_id == gid]
        if gid not in gate_ok or not len(g) or gid not in bg:
            continue
        stats["gate_pass"] += 1
        bx = bg[gid]
        bx = bx[bx.team_id.isin([r.home_id, r.away_id]) & bx.athlete_id.notna()].drop_duplicates("athlete_id")
        side_of = {int(r.home_id): "home", int(r.away_id): "away"}
        team_of = {int(a): side_of[int(t)] for a, t in zip(bx.athlete_id, bx.team_id)}
        bmin = {int(a): (float(m) if m == m else 0.0) for a, m in zip(bx.athlete_id, bx.minutes)}
        starters = {s_: [int(a) for a, t, st in zip(bx.athlete_id, bx.team_id, bx.starter) if side_of[int(t)] == s_ and bool(st)]
                    for s_ in ("home", "away")}
        ev = espn.game_events(g, int(r.home_id), int(r.away_id))
        remap_unknown_ids(ev, team_of, bmin)
        rb, lev, _ = rebuild_repaired(ev, team_of, starters, bmin)
        red = espn.possessions(ev)
        pend = [(M.game_seconds(q.period, q.end_clock_s if q.end_clock_s is not None else 0.0), q.pts_home - q.pts_away)
                for q in red.possessions]
        raw = kal.get((r.date, M.kalshi_code(r.home_abbr), M.kalshi_code(r.away_abbr)))
        for side, tid in (("home", int(r.home_id)), ("away", int(r.away_id))):
            k = rk.get((gid, tid))
            lus = [lu if lu is not None else ((), ()) for lu in rb.lineups]
            Mx = np.array([list(lu[0 if side == "home" else 1])[:5] + [-1] * (5 - len(lu[0 if side == "home" else 1][:5])) for lu in lus])
            states = flags_matrix(Mx, k)[F].tolist() if k is not None else [float("nan")] * len(lev)
            minute = np.full(48, np.nan)
            for i, e in enumerate(lev):
                if e["period"] <= 4 and e["clock_s"] == e["clock_s"]:
                    mi = int(min(47, M.game_seconds(e["period"], e["clock_s"]) // 60))
                    minute[mi] = states[i]
            prev_hist = list(hist.get(tid, []))
            hist.setdefault(tid, []).append(minute)
            if k is None or raw is None:
                continue
            ranked = k.get(flag_key) or []
            if any(bmin.get(a, 0.0) <= 0 for a in ranked):
                continue                                        # a flagged player never plays in this game
            plays = _pbp_with_wall(raw)
            pc = M.PlayClock(plays)
            ct, cm = candle_mids(raw.candles.get(raw.primary_ticker or "", []))
            if side == "home":
                align.extend(M.clock_alignment(lev, [q for q, _ in plays]))
            dg = dec_by_game.get(raw.event_ticker)
            sgn = 1.0 if side == "home" else -1.0
            for st in M.stints(lev, states):
                if st["onset_kind"] != "substitution" or st["period"] > 4:
                    continue
                t0 = M.game_seconds(st["period"], st["onset_clock"])
                t1 = M.game_seconds(st["end_period"], st["end_clock"])
                w0, gap0 = pc.wall(st["period"], st["onset_clock"])
                w1, _ = pc.wall(st["end_period"], st["end_clock"])
                if w0 is None:
                    continue
                if gap0 is not None:
                    gaps.append(gap0)
                cs = [(gs, m) for gs, m in pend if gs <= t0]
                margin0 = sum(m for _, m in cs)
                inside = [m for gs, m in pend if t0 < gs <= t1]
                mid0 = candle_at_or_after(ct, cm, w0 + 5) if len(ct) else math.nan
                row = dict(day=r.date, game_id=gid, ticker=raw.event_ticker, side=side, period=st["period"],
                           onset_clock=st["onset_clock"], end_period=st["end_period"], end_clock=st["end_clock"],
                           end_kind=st["end_kind"], dur_s=t1 - t0, wall0=w0, wall1=w1, gap0=gap0,
                           margin0_team=sgn * margin0, n_poss=len(inside), pts_team=sgn * sum(inside), mid0=mid0)
                row["eligible"] = bool(abs(margin0) <= mk["max_margin"] and mid0 == mid0
                                       and mk["mid_lo_pips"] <= mid0 <= mk["mid_hi_pips"])
                for name, t in (("end", w1), ("p600", w0 + 600), ("m60", w0 - 60), ("p60", w0 + 60)):
                    v = candle_at_or_after(ct, cm, t) if (len(ct) and t is not None) else math.nan
                    row[f"mid_{name}"] = v
                row["drift_end"] = sgn * (row["mid_end"] - mid0) / 100.0
                row["drift_600"] = sgn * (row["mid_p600"] - mid0) / 100.0
                row["jump_60"] = sgn * (row["mid_p60"] - row["mid_m60"]) / 100.0
                row["after_jump_600"] = sgn * (row["mid_p600"] - row["mid_p60"]) / 100.0
                # frozen 003 context forecast at the first decision after onset (home minus away per 8 possessions)
                row["c8_team"] = math.nan
                row["resid_team"] = math.nan
                if dg is not None and len(dg):
                    per = dg.a_period.to_numpy(); sr = dg.a_sec_rem.to_numpy(float)
                    gsec = 2880.0 - sr
                    after = np.flatnonzero((per <= 4) & (gsec >= t0))
                    if len(after):
                        f0 = dg.iloc[int(after[0])].to_dict()
                        row["c8_team"] = sgn * predict_context(spec, derive_ctx(f0))
                    ins = np.flatnonzero((per <= 4) & (gsec > t0) & (gsec <= t1) & np.isfinite(dg.y2_m8.to_numpy(float)))
                    if len(ins):
                        res = [sgn * (dg.iloc[int(j)].y2_m8 - predict_context(spec, derive_ctx(dg.iloc[int(j)].to_dict()))) for j in ins]
                        row["resid_team"] = float(np.mean(res))
                        row["n_dec"] = int(len(ins))
                row["loss_vs_003"] = row["pts_team"] - (row["c8_team"] * row["n_poss"] / 8.0 if row["c8_team"] == row["c8_team"] else math.nan)
                cell = M.hurdle_cell(hz, st["period"], mid0) if mid0 == mid0 else None
                row["cents_per_point"] = cell["cents_per_point"] if cell else math.nan
                row["round_trip_cents"] = cell["round_trip_cents"] if cell else math.nan
                row["surprise"] = M.surprise(prev_hist, int(min(47, t0 // 60)))
                # foul trouble: the leaving flagged player had 2/3/4/5+ fouls in Q1/Q2/Q3/Q4 at the exit
                e0 = lev[st["onset_i"]]
                out_p = e0.get("sub_out")
                nf = sum(1 for e in lev[:st["onset_i"]] if e["etype"].startswith("foul_") and e["etype"] != "foul_technical"
                         and e.get("a1") == out_p)
                row["leaver_fouls"] = nf
                row["foul_trouble"] = bool(out_p in ranked and nf >= {1: 2, 2: 3, 3: 4, 4: 5}[st["period"]])
                rows.append(row)
        if raw is not None:
            stats["matched"] += 1
    stats["clock_alignment_s"] = dict(n=len(align), median=float(np.median(align)) if align else None,
                                      p90=float(np.quantile(align, 0.9)) if align else None,
                                      share_exact=float(np.mean(np.asarray(align) == 0)) if align else None)
    stats["onset_wall_bracket_gap_s"] = dict(n=len(gaps), median=float(np.median(gaps)) if gaps else None,
                                             p90=float(np.quantile(gaps, 0.9)) if gaps else None)
    return rows, stats


def market(cfg: dict) -> dict:
    """Part 2, descriptive: does the price already carry the carried flag's stints? Writes results/market_explore.json."""
    from .lineups import market as M
    rows, stats = market_rows(cfg)
    df = pd.DataFrame(rows)
    el = df[df.eligible].copy()
    day = el.day.to_numpy()
    slope8 = cfg["frozen"]["explore_slope_q"]                   # Part 1 explore estimate, points per 8 possessions
    el["loss_part1"] = -slope8 * el.n_poss / 8.0                 # expected points of the stint team from Part 1
    el["D_part1"] = el.loss_part1 * el.cents_per_point          # expected unpriced drift, cents (negative)
    el["D_obs"] = el.loss_vs_003 * el.cents_per_point
    B = lambda v, sub=None: M.day_boot_mean((el if sub is None else el[sub]).day.to_numpy(),
                                            (el if sub is None else el[sub])[v].to_numpy(float))
    out = dict(carried_flag=cfg["frozen"]["carried_flag"], block=cfg["market"]["block"], counts=stats,
               stints_all=int(len(df)), stints_eligible=int(len(el)), games=int(el.game_id.nunique()),
               days=int(el.day.nunique()), team_games=int(el.groupby(["game_id", "side"]).ngroups),
               stint_possessions=dict(median=float(el.n_poss.median()), mean=float(el.n_poss.mean())),
               stint_seconds=dict(median=float(el.dur_s.median()), mean=float(el.dur_s.mean())))
    out["a_points"] = dict(points_team=B("pts_team"), loss_vs_003=B("loss_vs_003"), resid8_vs_003=B("resid_team"),
                           expected_loss_part1=B("loss_part1"))
    el["drift_resid"] = el.drift_end - el.cents_per_point * el.pts_team      # price move not explained by the score
    out["b_drift"] = dict(to_end=B("drift_end"), to_600=B("drift_600"), to_end_minus_score=B("drift_resid"),
                          note=("to_end_minus_score = drift to stint end minus cents-per-point x the stint team's points "
                                "during the stint: near +|D| if the onset was priced (the market expected the loss), "
                                "near 0 if not"))
    out["c_expected_unpriced_drift"] = dict(D_part1=B("D_part1"), D_observed=B("D_obs"),
                                            cents_per_point=B("cents_per_point"))
    de, dp = out["b_drift"]["to_end"], out["c_expected_unpriced_drift"]["D_part1"]
    if de.get("lo95") is not None and dp.get("mean") is not None:
        zero_in = de["lo95"] <= 0 <= de["hi95"]
        D_in = de["lo95"] <= dp["mean"] <= de["hi95"]
        out["c_reading"] = ("cannot distinguish priced from unpriced" if zero_in and D_in else
                            "consistent with priced, not with unpriced" if zero_in else
                            "consistent with unpriced, not with priced" if D_in else "neither 0 nor -D inside the interval")
        out["c_resolution"] = dict(drift_interval_width_cents=de["hi95"] - de["lo95"], D_cents=dp["mean"],
                                   ratio_width_to_D=(de["hi95"] - de["lo95"]) / abs(dp["mean"]) if dp["mean"] else None)
    out["d_onset"] = dict(jump_minus60_to_plus60=B("jump_60"), after_jump_60_to_600=B("after_jump_600"))
    sp = el.surprise
    med = float(sp.median()) if sp.notna().any() else math.nan
    out["e_surprise"] = dict(median_surprise=med, high=B("drift_end", sp > med), low=B("drift_end", sp <= med),
                             high_points=B("loss_vs_003", sp > med), low_points=B("loss_vs_003", sp <= med))
    out["e_foul_trouble"] = dict(n=int(el.foul_trouble.sum()), drift_end=B("drift_end", el.foul_trouble),
                                 loss_vs_003=B("loss_vs_003", el.foul_trouble))
    rt = float(el.round_trip_cents.mean())
    out["f_costs"] = dict(mean_taker_round_trip_cents=rt, hold_to_settlement_break_even_35_65c=2.75,
                          effect_cents_part1=float(el.D_part1.mean()), effect_cents_observed=float(el.D_obs.mean()),
                          ratio_round_trip_to_effect=rt / abs(float(el.D_part1.mean())) if el.D_part1.mean() else None)
    with open(os.path.join(EXP_DIR, "results", "market_explore.json"), "w") as f:
        json.dump(out, f, indent=1, default=float)
    df.to_parquet(os.path.join(DERIVED, "market_stints.parquet"))
    return out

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
