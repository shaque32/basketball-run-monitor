"""Experiment 004: do the owner's three reads, measured as court states on 2015-16 optical tracking, forecast the
margin of the next eight possessions beyond ordinary context? See experiments/004/protocol.md.

  python -m runmon.exp004 stage1                per-game state tables from compact frames + play-by-play (no labels)
  python -m runmon.exp004 gate                  alignment gate and the usable-game list
  python -m runmon.exp004 prevalence            state prevalence and game-to-game stability on EXPLORE (no labels)
  python -m runmon.exp004 frames                30 rendered frames per state for the hand check
  python -m runmon.exp004 explore               exploration battery on EXPLORE (appends to the ledger json)
  python -m runmon.exp004 confirm               the frozen tests on CONFIRM, once (access log)

No market data is read anywhere in this module. Labels are built only by `decisions(..., with_labels=True)`, which
refuses the confirm block unless called from `confirm()` after the access-log check.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import pickle
import sys
from multiprocessing import Pool

import numpy as np
import pandas as pd
import yaml

from .eval.guards import ExperimentAccessLog

EXP_DIR = "experiments/004"
RAW_PBP = "data/raw/sportvu/pbp_repo/data/events"
DERIVED = "data/derived/exp004"
OUT = "out/exp004"
EXPERIMENT_ID = "004-confirm"


def load_config(path: str | None = None) -> dict:
    with open(path or os.path.join(EXP_DIR, "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def config_hash(path: str | None = None) -> str:
    with open(path or os.path.join(EXP_DIR, "config.yaml"), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def block_of(date: str, cfg: dict) -> str | None:
    for name in ("explore", "confirm"):
        lo, hi = cfg["blocks"][name]
        if lo <= date <= hi:
            return name
    return None


# ------------------------------------------------------------------------------------------------ stage 1
def _stage1_one(gid: str) -> tuple[str, str]:
    from .tracking import features, pbp
    try:
        fr = dict(np.load(os.path.join(DERIVED, "frames", gid + ".npz")))
        meta = json.loads(str(fr["meta"]))
        csvp = os.path.join(RAW_PBP, gid + ".csv")
        if not os.path.exists(csvp):
            return gid, "no play-by-play"
        ev = pbp.load_events(csvp, meta["home_id"], meta["away_id"])
        open_, sealed = features.game_tables(fr, ev)
        with open(os.path.join(DERIVED, "open", gid + ".pkl"), "wb") as f:
            pickle.dump(open_, f)
        with open(os.path.join(DERIVED, "sealed", gid + ".pkl"), "wb") as f:
            pickle.dump(sealed, f)
        return gid, "ok"
    except Exception as ex:
        return gid, f"error {type(ex).__name__}: {ex}"


def stage1(workers: int = 3, redo: bool = False) -> dict:
    for d in ("open", "sealed"):
        os.makedirs(os.path.join(DERIVED, d), exist_ok=True)
    gids = sorted(f[:-4] for f in os.listdir(os.path.join(DERIVED, "frames")) if f.endswith(".npz"))
    if not redo:
        gids = [g for g in gids if not os.path.exists(os.path.join(DERIVED, "open", g + ".pkl"))]
    res = {}
    with Pool(workers) as pool:
        for gid, st in pool.imap_unordered(_stage1_one, gids, chunksize=4):
            res[gid] = st
    bad = {k: v for k, v in res.items() if v != "ok"}
    print(f"stage1: {len(res)} games, {len(bad)} not ok")
    for k, v in sorted(bad.items())[:20]:
        print("  ", k, v)
    return res


def load_open(gid: str) -> dict:
    with open(os.path.join(DERIVED, "open", gid + ".pkl"), "rb") as f:
        return pickle.load(f)


def _load_sealed(gid: str) -> dict:
    with open(os.path.join(DERIVED, "sealed", gid + ".pkl"), "rb") as f:
        return pickle.load(f)


def gate(cfg: dict) -> pd.DataFrame:
    """One row per game with tracking tables: QA numbers, block, usable flag. Reads no points."""
    rows = []
    for f in sorted(os.listdir(os.path.join(DERIVED, "open"))):
        qa = load_open(f[:-4])["qa"]
        r = {k: qa[k] for k in ("gameid", "date", "home", "away", "home_id", "away_id", "n_poss", "fail_share", "missing_share", "misaligned_share",
                                "n_live", "event_id_checked", "event_id_ok", "reconciles")}
        r["n_periods"] = len(qa["periods"])
        r["block"] = block_of(qa["date"], cfg)
        r["strict_usable"] = bool(r["fail_share"] <= cfg["gate"]["max_misaligned_share"] and r["reconciles"])
        r["usable"] = bool(r["misaligned_share"] <= cfg["gate"]["max_misaligned_share"]
                           and r["missing_share"] <= cfg["gate"]["max_missing_share"] and r["reconciles"]
                           and r["n_periods"] >= cfg["gate"]["min_periods"] and r["n_poss"] >= cfg["gate"]["min_possessions"]
                           and r["block"] is not None)
        rows.append(r)
    g = pd.DataFrame(rows).sort_values(["date", "gameid"]).reset_index(drop=True)
    g.to_csv(os.path.join(DERIVED, "games.csv"), index=False)
    return g


# ------------------------------------------------------------------------------------------------ prior-game inputs
def creators(games: pd.DataFrame, cfg: dict) -> dict:
    """{(gameid, team_id): [player ids of the top two front-court ball handlers]} from EARLIER games only.

    Rate = seconds as front-court handler per minute on the floor, summed over the team's games dated before
    this one. A player needs `min_floor_min` minutes in those games. None before the team's sixth game."""
    c = cfg["r2"]
    hist: dict[int, list] = {}
    out = {}
    for date, day in games.sort_values(["date", "gameid"]).groupby("date", sort=True):
        tabs = {gid: load_open(gid)["players"] for gid in day.gameid}
        for r in day.itertuples():
            for tid in (r.home_id, r.away_id):
                prev = hist.get(tid, [])
                if len(prev) < c["min_earlier_games"]:
                    out[(r.gameid, tid)] = None
                    continue
                tot = pd.concat(prev).groupby("player")[["floor_s", "hand_s"]].sum()
                tot = tot[tot.floor_s >= c["min_floor_min"] * 60.0]
                rate = (tot.hand_s / (tot.floor_s / 60.0)).sort_values(ascending=False, kind="stable")
                out[(r.gameid, tid)] = [int(v) for v in rate.index[:c["top_n"]]]
        for r in day.itertuples():          # a day's games enter the history only after the whole day is ranked
            pl = tabs[r.gameid]
            for tid in (r.home_id, r.away_id):
                hist.setdefault(tid, []).append(pl[pl.team_id == tid][["player", "floor_s", "hand_s"]])
    return out


def elo_and_rest(games: pd.DataFrame, finals: dict, cfg: dict) -> dict:
    """{gameid: dict(elo_diff, rest_home, rest_away)} from earlier final scores and dates only."""
    c = cfg["context"]
    elo: dict[int, float] = {}
    last: dict[int, dt.date] = {}
    out = {}
    for date, day in games.sort_values(["date", "gameid"]).groupby("date", sort=True):
        d = dt.date.fromisoformat(date)
        for r in day.itertuples():
            eh, ea = elo.get(r.home_id, 1500.0), elo.get(r.away_id, 1500.0)
            rest = [min(c["rest_cap"], (d - last[t]).days) if t in last else c["rest_cap"] for t in (r.home_id, r.away_id)]
            out[r.gameid] = dict(elo_diff=eh - ea, rest_home=rest[0], rest_away=rest[1])
        for r in day.itertuples():
            last[r.home_id] = last[r.away_id] = d
            if r.gameid not in finals:
                continue
            fh, fa = finals[r.gameid]
            eh, ea = elo.get(r.home_id, 1500.0), elo.get(r.away_id, 1500.0)
            exp_h = 1.0 / (1.0 + 10 ** (-(eh - ea + c["elo_home_adv"]) / 400.0))
            mov = math.log(abs(fh - fa) + 1.0) * 2.2 / (((eh - ea + c["elo_home_adv"]) * (1 if fh > fa else -1)) * 0.001 + 2.2)
            delta = c["elo_k"] * mov * ((1.0 if fh > fa else 0.0) - exp_h)
            elo[r.home_id], elo[r.away_id] = eh + delta, ea - delta
    return out


ZONES = ["2:0-3", "2:3-6", "2:6-10", "2:10-16", "2:16+", "3:corner", "3:above"]
DEF_EDGES = [0.0, 2.0, 4.0, 6.0, 1e9]


def shot_zone(three: np.ndarray, dist: np.ndarray) -> np.ndarray:
    z = np.where(dist < 3, 0, np.where(dist < 6, 1, np.where(dist < 10, 2, np.where(dist < 16, 3, 4))))
    return np.where(three, np.where(dist < 23.2, 5, 6), z)


def shot_cells(sh: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """(zone 0..6, defender bin 0..3 or -1 when the release frame is unknown). Shooter-blind.

    Where the tracked distance and the distance in the log differ by more than 5 ft the release frame is not
    trusted: the zone comes from the log and the defender bin is unknown."""
    trk = sh.trk_dist.to_numpy(float)
    log = pd.to_numeric(sh.pbp_dist, errors="coerce").to_numpy(float)
    bad = np.isnan(trk) | (np.isfinite(log) & (np.abs(trk - log) > 5.0))
    dist = np.where(bad, np.where(np.isnan(log), np.where(np.isnan(trk), 12.0, trk), log), trk)
    z = shot_zone(sh.three.to_numpy(bool), dist)
    dd = sh.def_dist.to_numpy(float)
    b = np.where(bad | np.isnan(dd), -1, np.clip(np.searchsorted(DEF_EDGES, dd, "right") - 1, 0, 3))
    return z, b


def fit_xp_table(games: pd.DataFrame, cfg: dict) -> dict:
    """Points per attempt by zone x nearest-defender bin from usable games dated before `table_fit_before`.
    Cells are shrunk toward the zone mean with `shrink_n` pseudo-attempts. Reads shot results of those games only."""
    fit = games[(games.date < cfg["table_fit_before"]) & games.usable]
    pts = np.zeros((7, 4)); n = np.zeros((7, 4)); zp = np.zeros(7); zn = np.zeros(7)
    for gid in fit.gameid:
        sh = load_open(gid)["shots"]
        if not len(sh):
            continue
        made = _load_sealed(gid)["shots"].set_index("seq").made.reindex(sh.seq).to_numpy(bool)
        z, b = shot_cells(sh)
        val = made * np.where(sh.three.to_numpy(bool), 3.0, 2.0)
        np.add.at(zp, z, val); np.add.at(zn, z, 1)
        k = b >= 0
        np.add.at(pts, (z[k], b[k]), val[k]); np.add.at(n, (z[k], b[k]), 1)
    zone = zp / np.maximum(zn, 1)
    s = cfg["r3"]["shrink_n"]
    cell = (pts + s * zone[:, None]) / (n + s)
    return dict(zones=ZONES, def_edges=DEF_EDGES[:-1], zone=zone.round(4).tolist(), cell=cell.round(4).tolist(),
                n=n.astype(int).tolist(), n_games=int(len(fit)), n_shots=int(zn.sum()))


def xp_table(games: pd.DataFrame, cfg: dict) -> dict:
    """The frozen table in experiments/004/tables.json; fitted and written there the first time."""
    path = os.path.join(EXP_DIR, "tables.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    t = fit_xp_table(games, cfg)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(t, f, indent=1)
    return t


def shot_xp(sh: pd.DataFrame, table: dict) -> np.ndarray:
    z, b = shot_cells(sh)
    cell = np.asarray(table["cell"]); zone = np.asarray(table["zone"])
    return np.where(b >= 0, cell[z, np.maximum(b, 0)], zone[z])


# ------------------------------------------------------------------------------------------------ states
HORIZONS = (2, 4, 8, 16)
R1_VARIANTS = [(ft, s, L) for ft in (8, 6) for s in (1.0, 0.5) for L in (10, 5)]
R1_EXTRA = [(8, 3.0, 10)]            # a stricter look outside the allowed variants: explored, never frozen
R3_VARIANTS = [10, 5]


def game_states(gid: str, cfg: dict, crea: dict, table: dict | None, with_points: bool) -> pd.DataFrame:
    """One row per possession end with the three states as known at that instant. With `with_points` the running
    score (context, R3) and nothing else is read from the sealed file; labels are added by `add_labels`."""
    o = load_open(gid)
    p = o["poss"].sort_values("idx").reset_index(drop=True)
    qa = o["qa"]
    n = len(p)
    team_home = (p.team == "home").to_numpy()
    ok = (p.halfcourt & p.aligned).to_numpy()
    out = dict(gameid=np.repeat(gid, n), day=np.repeat(qa["date"], n), idx=p.idx.to_numpy(),
               team_home=team_home, period=p.period.to_numpy(), clock=p.end_clock.to_numpy(float),
               end_reason=p.end_reason.to_numpy(), is_decision=p.end_reason.isin(["def_rebound", "turnover"]).to_numpy(),
               observed=p.observed.to_numpy(bool))
    stale = cfg["states"]["stale_factor"]
    npos = {True: np.cumsum(team_home), False: np.cumsum(~team_home)}
    # ---- R1: share of a team's half-court possessions in which the weak-side corner was left open
    for ft, s, L in R1_VARIANTS + R1_EXTRA:
        ev = (p[f"run{ft}_s"].to_numpy(float) >= s)
        col = {True: np.full(n, np.nan), False: np.full(n, np.nan)}     # keyed by OFFENCE is home
        for off_home in (True, False):
            sel = np.flatnonzero(ok & (team_home == off_home))
            if not len(sel):
                continue
            cs = np.r_[0, np.cumsum(ev[sel])]
            k = np.searchsorted(sel, np.arange(n), "right")
            lo = np.maximum(0, k - L)
            share = (cs[k] - cs[lo]) / np.maximum(1, k - lo)
            need = min(L, cfg["states"]["min_available"])
            fresh = (npos[off_home] - npos[off_home][sel[np.minimum(lo, len(sel) - 1)]]) < stale * L
            col[off_home] = np.where((k - lo >= need) & fresh, share, np.nan)
        tag = r1_tag((ft, s, L))
        out[f"r1c_home_{tag}"] = col[False]          # conceded BY home = measured on the away offence
        out[f"r1c_away_{tag}"] = col[True]
        out[f"r1_{tag}"] = col[True] - col[False]    # positive favours home: away concedes more
    # ---- R2: neither of the team's two main ball handlers (from earlier games) is on the floor
    for side, tid in (("home", qa["home_id"]), ("away", qa["away_id"])):
        cr = crea.get((gid, tid))
        f = np.full(n, np.nan)
        if cr:
            lus = p[f"lu_{side}"].to_numpy(object)
            for i in range(n):
                if lus[i] is not None and isinstance(lus[i], str):
                    f[i] = 0.0 if set(json.loads(lus[i])) & set(cr) else 1.0
        out[f"r2f_{side}"] = f
    out["r2"] = out["r2f_away"] - out["r2f_home"]    # positive favours home: away has no creator
    # ---- R3 inputs: expected points per shot over each team's last L half-court possessions
    if table is not None:
        sh = o["shots"]
        xp_sum = np.zeros(n); xp_n = np.zeros(n)
        if len(sh):
            xp = shot_xp(sh, table)
            np.add.at(xp_sum, sh.idx.to_numpy(int), xp); np.add.at(xp_n, sh.idx.to_numpy(int), 1)
        for L in R3_VARIANTS:
            xpps = {}
            for off_home in (True, False):
                sel = np.flatnonzero(ok & (team_home == off_home))
                v = np.full(n, np.nan)
                if len(sel):
                    cs = np.r_[0, np.cumsum(xp_sum[sel])]; cn = np.r_[0, np.cumsum(xp_n[sel])]
                    k = np.searchsorted(sel, np.arange(n), "right")
                    lo = np.maximum(0, k - L)
                    shots = cn[k] - cn[lo]
                    need = min(L, cfg["states"]["min_available"])
                    fresh = (npos[off_home] - npos[off_home][sel[np.minimum(lo, len(sel) - 1)]]) < stale * L
                    good = (k - lo >= need) & fresh & (shots >= cfg["r3"]["min_shots"])
                    v = np.where(good, (cs[k] - cs[lo]) / np.maximum(shots, 1), np.nan)
                xpps[off_home] = v
            out[f"xdiff_{L}"] = xpps[True] - xpps[False]      # home looks minus away looks
    df = pd.DataFrame(out)
    if with_points:
        s = _load_sealed(gid)["poss"].sort_values("idx")
        df["margin"] = np.cumsum(s.pts_home.to_numpy() - s.pts_away.to_numpy())
    return df


def add_labels(df: pd.DataFrame, gid: str) -> pd.DataFrame:
    """Label C at defensive rebounds and turnovers: home minus away points over the next h possessions, none of
    which has begun. Also the rest of the quarter. NaN when the window is incomplete."""
    s = _load_sealed(gid)["poss"].sort_values("idx")
    m = (s.pts_home.to_numpy() - s.pts_away.to_numpy()).astype(float)
    cs = np.r_[0.0, np.cumsum(m)]
    n = len(m)
    i = np.arange(n)
    for h in HORIZONS:
        y = np.full(n, np.nan)
        okk = i + h < n
        y[okk] = cs[i[okk] + 1 + h] - cs[i[okk] + 1]
        df[f"y{h}"] = y
    per = df.period.to_numpy()
    last = np.array([np.flatnonzero(per == q).max() for q in per])
    df["yq"] = cs[last + 1] - cs[i + 1]
    return df


def add_context(df: pd.DataFrame, er: dict, cfg: dict) -> pd.DataFrame:
    c = cfg["context"]
    per = np.minimum(df.period.to_numpy(), 5)
    clock = df.clock.to_numpy(float)
    left = np.where(per <= 4, (4 - per) * 720.0 + clock, clock)
    df["sec_frac"] = left / 2880.0
    df["next_off"] = np.where(df.team_home.to_numpy(), -1.0, 1.0)      # the other team has the ball next
    df["margin_x_time"] = df.margin * df.sec_frac
    for k in ("elo_diff", "rest_home", "rest_away"):
        df[k] = df.gameid.map(lambda g: er[g][k]).astype(float)
    df["elo_diff"] = df.elo_diff / 100.0
    df["rest_diff"] = df.rest_home - df.rest_away
    df["b2b_home"] = (df.rest_home <= 1).astype(float)
    df["b2b_away"] = (df.rest_away <= 1).astype(float)
    b = c["bench"]
    df["bench"] = (((per == 1) | (per == 3)) & (clock <= b["late_first_third_s"])
                   | ((per == 2) | (per == 4)) & (clock >= b["early_second_fourth_s"])).astype(float)
    df["elo_x_bench"] = df.elo_diff * df.bench
    pb = np.minimum(per, 4) - 1
    cb = np.minimum(3, (clock // 180).astype(int))
    for q in range(4):
        for k in range(4):
            df[f"bin_{q + 1}_{k}"] = ((pb == q) & (cb == k) & (per <= 4)).astype(float)
    df["ot"] = (per > 4).astype(float)
    return df


def context_cols() -> list[str]:
    return (["margin", "margin_x_time", "next_off", "sec_frac", "elo_diff", "elo_x_bench", "rest_diff", "b2b_home",
             "b2b_away", "bench", "ot"] + [f"bin_{q}_{k}" for q in range(1, 5) for k in range(4)])


class ConfirmSealed(Exception):
    """Confirm-block labels were requested outside the one logged confirm run."""


def decisions(cfg: dict, block: str, with_labels: bool = False, _confirm_token: str | None = None,
              table: dict | None = None) -> pd.DataFrame:
    """Every possession end of the block's usable games with states and context; labels only on request.

    EXPLORE: scores and labels are free to use. CONFIRM: the running score, Elo and labels are read only when
    `_confirm_token` equals the hash logged by `confirm()`."""
    games = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str})
    games = games[games.block.notna()]
    use = games[games.usable & (games.block == block)]
    points = block == "explore" or _confirm_token is not None
    if block == "confirm" and (with_labels or points) and _confirm_token != config_hash():
        raise ConfirmSealed("confirm labels are sealed until the frozen confirm run")
    crea = creators(games, cfg)                       # every game with tracking tables; no points involved
    if table is None and points:
        table = xp_table(games, cfg)
    parts = []
    er = None
    if points:
        allowed = games if block == "confirm" else games[games.block == "explore"]
        finals = {}
        for gid in allowed.gameid:
            s = _load_sealed(gid)
            finals[gid] = (s["final_home"], s["final_away"])
        er = elo_and_rest(games, finals, cfg)
    for gid in use.gameid:
        d = game_states(gid, cfg, crea, table if points else None, points)
        if points:
            d = add_context(d, er, cfg)
        if with_labels:
            d = add_labels(d, gid)
        parts.append(d)
    return pd.concat(parts, ignore_index=True)


def add_r3(df: pd.DataFrame, cfg: dict, thr: dict) -> pd.DataFrame:
    """R3 flag per team: trailing by `trail` or more and looks difference at or above the frozen top-fifth cut."""
    tr = cfg["r3"]["trail"]
    for L in R3_VARIANTS:
        x = df[f"xdiff_{L}"].to_numpy(float)
        t = thr[L]
        fh = ((df.margin.to_numpy() <= -tr) & (x >= t)).astype(float)
        fa = ((df.margin.to_numpy() >= tr) & (-x >= t)).astype(float)
        fh[np.isnan(x)] = np.nan; fa[np.isnan(x)] = np.nan
        df[f"r3f_home_{L}"] = fh; df[f"r3f_away_{L}"] = fa
        df[f"r3_{L}"] = fh - fa                         # positive favours home: home is the flagged team
    return df


def r3_thresholds(df: pd.DataFrame, q: float) -> dict:
    """Top-fifth cut of the team-oriented looks difference (both orientations pooled) over decisions."""
    out = {}
    d = df[df.is_decision]
    for L in R3_VARIANTS:
        x = d[f"xdiff_{L}"].dropna().to_numpy(float)
        out[L] = float(np.quantile(np.r_[x, -x], q))
    return out


# ------------------------------------------------------------------------------------------------ statistics
def _design(df: pd.DataFrame, cols: list[str], mu=None, sd=None):
    X = df[cols].to_numpy(float)
    if mu is None:
        mu = X.mean(axis=0); sd = X.std(axis=0); sd[sd == 0] = 1.0
    return np.c_[np.ones(len(X)), (X - mu) / sd], mu, sd


def _ridge(X: np.ndarray, y: np.ndarray, alpha: float) -> np.ndarray:
    P = np.eye(X.shape[1]) * alpha
    P[0, 0] = 0.0
    return np.linalg.solve(X.T @ X + P, X.T @ y)


def adjusted_slope(df: pd.DataFrame, ycol: str, col: str, scale: float = 1.0, n_boot: int = 10000, seed: int = 4,
                   level: float = 0.975) -> dict:
    """Coefficient of `col / scale` in a least-squares fit of ycol on context + col, with a game-day block
    bootstrap (whole days resampled, model refitted each time). One-sided bounds at `level`, and the two-sided 95%."""
    d = df[np.isfinite(df[ycol].to_numpy(float)) & np.isfinite(df[col].to_numpy(float))]
    if len(d) < 200 or d[col].std() == 0:
        return dict(n=int(len(d)), slope=None)
    ctx = context_cols()
    X, _, _ = _design(d, ctx)
    X = np.c_[X, d[col].to_numpy(float) / scale]
    y = d[ycol].to_numpy(float)
    days, inv = np.unique(d.day.to_numpy(), return_inverse=True)
    k = X.shape[1]
    A = np.zeros((len(days), k, k)); b = np.zeros((len(days), k))
    for j in range(len(days)):
        m = inv == j
        A[j] = X[m].T @ X[m]; b[j] = X[m].T @ y[m]
    eps = np.eye(k) * 1e-6 * np.trace(A.sum(0)) / k
    eps[-1, -1] = 0.0                                  # nuisance columns only (the bins are collinear by design)
    point = float(np.linalg.solve(A.sum(0) + eps, b.sum(0))[-1])
    rng = np.random.default_rng(seed)
    boots = np.empty(n_boot)
    for lo in range(0, n_boot, 500):
        w = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=min(500, n_boot - lo)).astype(float)
        Ab = np.tensordot(w, A, axes=(1, 0)) + eps
        bb = w @ b
        try:
            boots[lo:lo + len(w)] = np.linalg.solve(Ab, bb[:, :, None])[:, -1, 0]
        except np.linalg.LinAlgError:       # a resample without a single flagged day (rare flags only): drop it
            for j in range(len(w)):
                try:
                    boots[lo + j] = np.linalg.solve(Ab[j], bb[j])[-1]
                except np.linalg.LinAlgError:
                    boots[lo + j] = np.nan
    boots = boots[np.isfinite(boots)]
    a = 1.0 - level
    return dict(n=int(len(d)), n_days=int(len(days)), n_games=int(d.gameid.nunique()), slope=point,
                lo=float(np.quantile(boots, a)), hi=float(np.quantile(boots, 1 - a)),
                lo95=float(np.quantile(boots, 0.025)), hi95=float(np.quantile(boots, 0.975)),
                boot_sd=float(boots.std(ddof=1)), level=level)


def _ratio_boot(day: np.ndarray, gain: np.ndarray, base: np.ndarray, n_boot: int, seed: int, level: float) -> dict:
    days, inv = np.unique(day, return_inverse=True)
    g = np.bincount(inv, gain); b = np.bincount(inv, base)
    rng = np.random.default_rng(seed)
    w = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=n_boot).astype(float)
    r = (w @ g) / (w @ b)
    return dict(rel_gain=float(g.sum() / b.sum()), lo=float(np.quantile(r, 1 - level)), hi=float(np.quantile(r, level)),
                lo95=float(np.quantile(r, 0.025)), hi95=float(np.quantile(r, 0.975)), n_days=int(len(days)))


def gain_fixed(train: pd.DataFrame, test: pd.DataFrame, ycol: str, col: str, alpha: float, n_boot: int = 10000,
               seed: int = 4, level: float = 0.975) -> dict:
    """Relative squared-error gain on `test` of ridge(context + col) over ridge(context), both fitted on `train`."""
    ctx = context_cols()
    tr = train[np.isfinite(train[ycol].to_numpy(float)) & np.isfinite(train[col].to_numpy(float))]
    te = test[np.isfinite(test[ycol].to_numpy(float)) & np.isfinite(test[col].to_numpy(float))]
    if len(tr) < 500 or len(te) < 100:
        return dict(n=int(len(te)), rel_gain=None)
    Xc, mu, sd = _design(tr, ctx); bc = _ridge(Xc, tr[ycol].to_numpy(float), alpha)
    Xf, mu2, sd2 = _design(tr, ctx + [col]); bf = _ridge(Xf, tr[ycol].to_numpy(float), alpha)
    yte = te[ycol].to_numpy(float)
    e0 = (yte - _design(te, ctx, mu, sd)[0] @ bc) ** 2
    e1 = (yte - _design(te, ctx + [col], mu2, sd2)[0] @ bf) ** 2
    r = _ratio_boot(te.day.to_numpy(), e0 - e1, e0, n_boot, seed, level)
    r.update(n=int(len(te)), n_train=int(len(tr)), mse_context=float(e0.mean()), var_y=float(yte.var()))
    return r


def oof_gain(df: pd.DataFrame, ycol: str, col: str, folds: list, alpha: float, n_boot: int = 4000) -> dict:
    """Out-of-fold version on EXPLORE: train on dates before each of the later folds, test on the fold."""
    ctx = context_cols()
    d = df[np.isfinite(df[ycol].to_numpy(float)) & np.isfinite(df[col].to_numpy(float))]
    G, B, D = [], [], []
    per_fold = []
    for lo, hi in folds[1:]:
        tr, te = d[d.day < lo], d[(d.day >= lo) & (d.day <= hi)]
        if len(tr) < 500 or len(te) < 100:
            per_fold.append(None)
            continue
        Xc, mu, sd = _design(tr, ctx); bc = _ridge(Xc, tr[ycol].to_numpy(float), alpha)
        Xf, mu2, sd2 = _design(tr, ctx + [col]); bf = _ridge(Xf, tr[ycol].to_numpy(float), alpha)
        yte = te[ycol].to_numpy(float)
        e0 = (yte - _design(te, ctx, mu, sd)[0] @ bc) ** 2
        e1 = (yte - _design(te, ctx + [col], mu2, sd2)[0] @ bf) ** 2
        per_fold.append(float((e0 - e1).sum() / e0.sum()))
        G.append(e0 - e1); B.append(e0); D.append(te.day.to_numpy())
    if not G:
        return dict(rel_gain=None)
    r = _ratio_boot(np.concatenate(D), np.concatenate(G), np.concatenate(B), n_boot, 4, 0.975)
    r["folds"] = per_fold
    return r


def persistence(df: pd.DataFrame, flag_col: str) -> dict:
    """How long a team-level flag lasts once it is on, in game possessions and game seconds, and the chance it is
    still on 1, 2, 4, 8 and 16 possessions later. Descriptive; uses no outcome."""
    runs_p, runs_s = [], []
    still = {k: [0, 0] for k in (1, 2, 4, 8, 16)}
    for _, g in df.groupby("gameid", sort=False):
        f = g[flag_col].to_numpy(float)
        left = np.where(g.period.to_numpy() <= 4, (4 - g.period.to_numpy()) * 720.0 + g.clock.to_numpy(), -g.clock.to_numpy())
        on = f == 1.0
        n = len(f)
        i = 0
        while i < n:
            if on[i] and (i == 0 or not on[i - 1]):
                j = i
                while j + 1 < n and on[j + 1]:
                    j += 1
                if j + 1 < n:                       # runs cut by the end of the game are left out
                    runs_p.append(j - i + 1); runs_s.append(float(left[i] - left[j + 1]))
                i = j + 1
            else:
                i += 1
        for k in still:
            a = on[:-k] if k < n else np.zeros(0, bool)
            b = f[k:] if k < n else np.zeros(0)
            m = a & np.isfinite(b)
            still[k][0] += int((b[m] == 1.0).sum()); still[k][1] += int(m.sum())
    rp = np.asarray(runs_p, float); rs = np.asarray(runs_s, float)
    return dict(n_runs=int(len(rp)), share_on=float((df[flag_col] == 1.0).mean()),
                median_possessions=float(np.median(rp)) if len(rp) else None,
                mean_possessions=float(rp.mean()) if len(rp) else None,
                median_seconds=float(np.median(rs)) if len(rs) else None,
                share_gone_within_2=float((rp <= 2).mean()) if len(rp) else None,
                still_on={str(k): (v[0] / v[1] if v[1] else None) for k, v in still.items()})


# ------------------------------------------------------------------------------------------------ hand check
def render_frames(cfg: dict, n: int = 30, seed: int = 4) -> dict:
    """30 pictures per state from EXPLORE games (no outcome involved): R1 the middle frame of an open-corner run,
    R2 a frame in which a front-court handler is credited, R3 the release frame of a field-goal attempt."""
    from .tracking import geometry as G
    from .tracking import render as R
    games = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str})
    use = games[games.usable & (games.block == "explore")]
    rng = np.random.default_rng(seed)
    picks = rng.choice(use.gameid.to_numpy(), size=n, replace=False)
    items = {"r1": [], "r2": [], "r3": []}
    meta = {"r1": [], "r2": [], "r3": []}
    for gid in picks:
        o = load_open(gid)
        fr = np.load(os.path.join(DERIVED, "frames", gid + ".npz"))
        xy, ball, gc, q, pid = fr["xy"], fr["ball"], fr["gc"], fr["q"], fr["pid"]
        names = {int(a): str(b) for a, b in zip(fr["roster_pid"], fr["roster_name"])}
        lab = f"{o['qa']['away']} at {o['qa']['home']} {o['qa']['date']}"
        # R1
        c = o["corner"]
        c = c[c.run_s >= 1.0]
        if len(c):
            r = c.iloc[int(rng.integers(len(c)))]
            j = int(r.frame); home = r.team == "home"
            mark = (0 if home else 5) + int(r.k)
            de = np.arange(5, 10) if home else np.arange(0, 5)
            link = int(de[np.linalg.norm(xy[j, de] - xy[j, mark], axis=1).argmin()])
            items["r1"].append(dict(xy=xy[j], ball=ball[j], offence_home=home, mark=mark, link=link,
                                    title=f"R1 {lab} Q{q[j]} {gc[j]:.0f}s  open {r.run_s:.1f}s  {names.get(int(pid[j, mark]), '')}"))
            nb = G.normalise(ball[j, :2], bool(r.attack_right)); nx = G.normalise(xy[j], bool(r.attack_right))
            meta["r1"].append(dict(gameid=gid, frame=j, depth=float(nx[mark, 0]), lateral=float(abs(nx[mark, 1] - 25)),
                                   ball_off_mid=float(abs(nb[1] - 25)), opposite=bool(np.sign(nx[mark, 1] - 25) != np.sign(nb[1] - 25)),
                                   def_dist=float(np.linalg.norm(xy[j, de] - xy[j, mark], axis=1).min()),
                                   ball_front=bool(nb[0] < 47)))
        # R3
        s = o["shots"]
        s = s[s.frame >= 0]
        if len(s):
            r = s.iloc[int(rng.integers(len(s)))]
            j = int(r.frame); home = r.team == "home"
            mark = int(np.argmax(pid[j] == r.shooter))
            de = np.arange(5, 10) if home else np.arange(0, 5)
            link = int(de[np.linalg.norm(xy[j, de] - xy[j, mark], axis=1).argmin()])
            items["r3"].append(dict(xy=xy[j], ball=ball[j], offence_home=home, mark=mark, link=link,
                                    title=f"R3 {lab} Q{q[j]} {gc[j]:.0f}s  {'3PT' if r.three else '2PT'} log {r.pbp_dist}ft, "
                                          f"tracked {r.trk_dist:.1f}ft, defender {r.def_dist:.1f}ft"))
            meta["r3"].append(dict(gameid=gid, frame=j, pbp_dist=r.pbp_dist, trk_dist=float(r.trk_dist),
                                   def_dist=float(r.def_dist), ball_z=float(ball[j, 2])))
        # R2: a handler frame from a random half-court possession
        p = o["poss"]
        p = p[p.halfcourt & p.aligned]
        if len(p):
            r = p.iloc[int(rng.integers(len(p)))]
            ii = np.flatnonzero((q == r.period) & (gc <= r.start_clock) & (gc > r.end_clock))
            h = G.handler(xy[ii], ball[ii])
            home = r.team == "home"
            lo = 0 if home else 5
            okk = np.flatnonzero((h >= lo) & (h < lo + 5))
            if len(okk):
                j = int(ii[okk[int(rng.integers(len(okk)))]])
                mark = int(G.handler(xy[j:j + 1], ball[j:j + 1])[0])
                items["r2"].append(dict(xy=xy[j], ball=ball[j], offence_home=home, mark=mark, link=None,
                                        title=f"R2 {lab} Q{q[j]} {gc[j]:.0f}s  handler {names.get(int(pid[j, mark]), '')}  "
                                              f"ball {np.linalg.norm(xy[j, mark] - ball[j, :2]):.1f}ft away, {ball[j, 2]:.1f}ft high"))
                meta["r2"].append(dict(gameid=gid, frame=j, dist=float(np.linalg.norm(xy[j, mark] - ball[j, :2])),
                                       ball_z=float(ball[j, 2])))
    out = {}
    for k in items:
        out[k] = R.save_examples(items[k][:n], os.path.join(OUT, "frames"), k)
    with open(os.path.join(OUT, "frames", "meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return out


# ------------------------------------------------------------------------------------------------ prevalence
def r1_tag(v) -> str:
    ft, s, L = v
    return f"{int(ft)}_{str(float(s)).replace('.', '')}_{int(L)}"


def _stability(df: pd.DataFrame, home_col: str, away_col: str) -> dict:
    """Team-game means of a team-level state, then (a) correlation between a team's consecutive games and (b) the
    share of team-game variance that sits between teams."""
    a = df.groupby("gameid").agg(day=("day", "first"), home=(home_col, "mean"), away=(away_col, "mean"))
    g = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str}).set_index("gameid")
    rows = []
    for gid, r in a.iterrows():
        rows.append((g.loc[gid, "home_id"], r.day, r.home)); rows.append((g.loc[gid, "away_id"], r.day, r.away))
    t = pd.DataFrame(rows, columns=["team", "day", "v"]).dropna().sort_values(["team", "day"])
    t["prev"] = t.groupby("team").v.shift(1)
    lag = t.dropna()
    between = t.groupby("team").v.mean().var()
    return dict(team_games=int(len(t)), lag1_corr=float(np.corrcoef(lag.v, lag.prev)[0, 1]) if len(lag) > 10 else None,
                between_team_share=float(between / t.v.var()) if t.v.var() > 0 else None,
                team_game_mean=float(t.v.mean()), team_game_sd=float(t.v.std()))


def prevalence(cfg: dict) -> dict:
    """State prevalence and stability on EXPLORE. Reads the running score (R3 needs who trails); reads no label."""
    df = decisions(cfg, "explore")
    thr = r3_thresholds(df, cfg["r3"]["top_quantile"])
    df = add_r3(df, cfg, thr)
    d = df[df.is_decision]
    out = dict(games=int(df.gameid.nunique()), days=int(df.day.nunique()), possessions=int(len(df)), decisions=int(len(d)),
               r3_thresholds={str(k): v for k, v in thr.items()}, r1={}, r2={}, r3={})
    games = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str})
    ev = {f"{ft}_{s}": [0, 0] for ft in (8, 6) for s in (1.0, 0.5)}
    hc = [0, 0]
    for gid in games[games.usable & (games.block == "explore")].gameid:
        p = load_open(gid)["poss"]
        hc[0] += int((p.halfcourt & p.aligned).sum()); hc[1] += len(p)
        k = p[p.halfcourt & p.aligned]
        for ft in (8, 6):
            for s in (1.0, 0.5):
                ev[f"{ft}_{s}"][0] += int((k[f"run{ft}_s"] >= s).sum()); ev[f"{ft}_{s}"][1] += len(k)
    out["halfcourt_share"] = hc[0] / hc[1]
    out["r1"]["event_rate_per_halfcourt_possession"] = {k: v[0] / v[1] for k, v in ev.items()}
    for v in R1_VARIANTS:
        t = r1_tag(v)
        x = d[f"r1_{t}"]
        out["r1"][t] = dict(available=float(x.notna().mean()), conceded_mean=float(d[f"r1c_home_{t}"].mean()),
                            conceded_sd=float(d[f"r1c_home_{t}"].std()), diff_sd=float(x.std()),
                            stability=_stability(d, f"r1c_home_{t}", f"r1c_away_{t}"))
    f = pd.concat([d.r2f_home, d.r2f_away])
    out["r2"] = dict(available=float(d.r2.notna().mean()), flagged_team_share=float(f.mean()),
                     decisions_any_flag=int(((d.r2f_home == 1) | (d.r2f_away == 1)).sum()),
                     decisions_one_sided=int((d.r2.abs() == 1).sum()), stability=_stability(d, "r2f_home", "r2f_away"))
    for L in R3_VARIANTS:
        x = d[f"r3_{L}"]
        out["r3"][str(L)] = dict(available=float(x.notna().mean()), flagged_decisions=int((x.abs() == 1).sum()),
                                 trailing_decisions=int((d.margin.abs() >= cfg["r3"]["trail"]).sum()),
                                 xdiff_sd=float(d[f"xdiff_{L}"].std()),
                                 stability=_stability(d.assign(xh=d[f"xdiff_{L}"], xa=-d[f"xdiff_{L}"]), "xh", "xa"))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "prevalence.json"), "w") as fjs:
        json.dump(out, fjs, indent=1)
    return out


def r1_event_dependence(cfg: dict, block: str = "explore") -> dict:
    """Does the open-corner event repeat? Chance of the event in a defence's next half-court possession after a
    possession with and without it, within games. No outcome involved."""
    games = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str})
    out = {}
    for ft, sec in ((8, 1.0), (6, 0.5)):
        a = np.zeros((2, 2))
        for gid in games[games.usable & (games.block == block)].gameid:
            p = load_open(gid)["poss"]
            p = p[p.halfcourt & p.aligned]
            for _, g in p.groupby("team"):
                e = (g[f"run{ft}_s"].to_numpy() >= sec).astype(int)
                np.add.at(a, (e[:-1], e[1:]), 1)
        out[f"{ft}_{sec}"] = dict(after_event=float(a[1, 1] / a[1].sum()), after_no_event=float(a[0, 1] / a[0].sum()),
                                  pairs=int(a.sum()))
    return out


# ------------------------------------------------------------------------------------------------ exploration
def explore_folds(cfg: dict) -> list:
    return [tuple(f) for f in cfg["explore_folds"]]


def explore(cfg: dict, n_boot: int = 4000) -> dict:
    """The recorded exploration battery on EXPLORE: every allowed variant of each read at five horizons."""
    df = decisions(cfg, "explore", with_labels=True)
    thr = r3_thresholds(df, cfg["r3"]["top_quantile"])
    df = add_r3(df, cfg, thr)
    df.to_parquet(os.path.join(DERIVED, "decisions_explore.parquet"))
    d = df[df.is_decision].copy()
    folds = explore_folds(cfg)
    alpha = cfg["context"]["ridge_alpha"]
    cands = [("R1", f"r1_{r1_tag(v)}", float(d[f"r1_{r1_tag(v)}"].std())) for v in R1_VARIANTS]
    cands += [("R1x", f"r1_{r1_tag(v)}", float(d[f"r1_{r1_tag(v)}"].std())) for v in R1_EXTRA]
    cands += [("R2", "r2", 1.0)] + [("R3", f"r3_{L}", 1.0) for L in R3_VARIANTS]
    looks = []
    for read, col, scale in cands:
        for y in ("y8", "y2", "y4", "y16", "yq"):
            s = adjusted_slope(d, y, col, scale, n_boot=n_boot)
            g = oof_gain(d, y, col, folds, alpha) if y == "y8" else dict(rel_gain=None)
            flag = bool(s.get("slope") is not None and (s["lo95"] > 0 or s["hi95"] < 0))
            looks.append(dict(read=read, col=col, horizon=y, scale=scale, **{k: s.get(k) for k in
                              ("n", "n_days", "n_games", "slope", "lo95", "hi95", "boot_sd")},
                              oof_rel_gain=g.get("rel_gain"), oof_lo95=g.get("lo95"), oof_hi95=g.get("hi95"),
                              oof_folds=g.get("folds"), flag=flag))
    pers = {}
    q80 = {}
    for v in R1_VARIANTS:
        t = r1_tag(v)
        cut = float(pd.concat([df[f"r1c_home_{t}"], df[f"r1c_away_{t}"]]).quantile(0.8))
        q80[t] = cut
        f = np.where(df[f"r1c_home_{t}"].isna(), np.nan, (df[f"r1c_home_{t}"] >= cut).astype(float))
        pers[f"r1_{t}_home_top_fifth"] = persistence(df.assign(_f=f), "_f")
    pers["r2_home"] = persistence(df, "r2f_home")
    pers["r2_away"] = persistence(df, "r2f_away")
    for L in R3_VARIANTS:
        pers[f"r3_{L}_home"] = persistence(df, f"r3f_home_{L}")
    ctx = context_cols()
    dd = d[np.isfinite(d.y8)]
    Xc, _, _ = _design(dd, ctx)
    b = _ridge(Xc, dd.y8.to_numpy(float), alpha)
    out = dict(games=int(df.gameid.nunique()), days=int(df.day.nunique()), decisions=int(len(d)),
               decisions_with_label=int(len(dd)), y8_sd=float(dd.y8.std()),
               context_r2_in_sample=float(1 - ((dd.y8 - Xc @ b) ** 2).sum() / ((dd.y8 - dd.y8.mean()) ** 2).sum()),
               r3_thresholds={str(k): v for k, v in thr.items()}, r1_top_fifth_cut=q80,
               r1_event_dependence=r1_event_dependence(cfg), looks=looks, n_looks=len(looks), n_flagged=int(sum(k["flag"] for k in looks)),
               expected_noise_flags=0.05 * len(looks), persistence=pers)
    with open(os.path.join(EXP_DIR, "results", "explore.json"), "w") as f:
        json.dump(out, f, indent=1)
    return out


# ------------------------------------------------------------------------------------------------ confirm
def verdict(slope: float, lo: float, hi: float, rel_gain: float, h: dict) -> str:
    if slope >= h["min_slope"] and lo > 0 and rel_gain is not None and rel_gain >= h["min_rel_gain"]:
        return "supported"
    if slope <= 0 or hi < h["min_slope"]:
        return "unsupported"
    return "inconclusive"


def evaluate(train: pd.DataFrame, test: pd.DataFrame, cfg: dict, n_boot: int = 10000) -> dict:
    """The three frozen primary tests on `test` (models for the gain fitted on `train`). Pure: no file access."""
    fz = cfg["frozen"]
    level = 1.0 - cfg["hurdles"]["alpha_one_sided"] / cfg["hurdles"]["n_primary"]
    alpha = cfg["context"]["ridge_alpha"]
    tests = [("R1", f"r1_{r1_tag((fz['r1']['defender_ft'], fz['r1']['seconds'], fz['r1']['lookback']))}", fz["r1"]["scale_sd"]),
             ("R2", "r2", 1.0), ("R3", f"r3_{fz['r3']['lookback']}", 1.0)]
    tr = train[train.is_decision]; te = test[test.is_decision]
    res = {}
    for read, col, scale in tests:
        s = adjusted_slope(te, "y8", col, scale, n_boot=n_boot, level=level)
        g = gain_fixed(tr, te, "y8", col, alpha, n_boot=n_boot, level=level)
        d = te[np.isfinite(te.y8.to_numpy(float)) & np.isfinite(te[col].to_numpy(float))]
        counts = dict(decisions=int(len(d)), games=int(d.gameid.nunique()), days=int(d.day.nunique()))
        if read == "R1":
            counts.update(feature_sd=float(d[col].std()))
        else:
            hcol, acol = (("r2f_home", "r2f_away") if read == "R2" else
                          (f"r3f_home_{fz['r3']['lookback']}", f"r3f_away_{fz['r3']['lookback']}"))
            counts.update(flagged_home=int((d[hcol] == 1).sum()), flagged_away=int((d[acol] == 1).sum()),
                          flagged_one_sided=int((d[col].abs() == 1).sum()), games_with_flag=int(d[d[col].abs() == 1].gameid.nunique()))
        sec = {}
        for y in ("y2", "y4", "y16", "yq"):
            k = adjusted_slope(te, y, col, scale, n_boot=2000)
            sec[y] = {a: k.get(a) for a in ("n", "slope", "lo95", "hi95")}
        word = verdict(s["slope"], s["lo"], s["hi"], g.get("rel_gain"), cfg["hurdles"]) if s.get("slope") is not None else "no data"
        res[read] = dict(column=col, slope=s.get("slope"), lo=s.get("lo"), hi=s.get("hi"), lo95=s.get("lo95"),
                         hi95=s.get("hi95"), level=level, rel_gain=g.get("rel_gain"), rel_gain_lo=g.get("lo"),
                         rel_gain_hi=g.get("hi"), counts=counts, secondary=sec, verdict=word)
    return res


def confirm(cfg: dict, n_boot: int = 10000) -> dict:
    """One run. The access log is checked and written BEFORE any confirm label is built."""
    if not cfg.get("frozen_flag"):
        raise RuntimeError("config is not frozen")
    h = config_hash()
    log = ExperimentAccessLog(os.path.join(EXP_DIR, "access_log.jsonl"))
    log.require_first_access(EXPERIMENT_ID, h)
    log.record(EXPERIMENT_ID, h, "confirm block labels built and the three frozen tests evaluated")
    with open(os.path.join(EXP_DIR, "tables.json"), encoding="utf-8") as f:
        table = json.load(f)
    thr = {int(k): v for k, v in cfg["frozen"]["r3"]["thresholds"].items()}
    train = add_r3(decisions(cfg, "explore", with_labels=True, table=table), cfg, thr)
    test = add_r3(decisions(cfg, "confirm", with_labels=True, _confirm_token=h, table=table), cfg, thr)
    res = evaluate(train, test, cfg, n_boot=n_boot)
    games = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str})
    strict = set(games[games.strict_usable].gameid)
    res_strict = evaluate(train, test[test.gameid.isin(strict)], cfg, n_boot=n_boot)
    d = test[test.is_decision]
    pers = dict(r2_home=persistence(test, "r2f_home"),
                r3_home=persistence(test, f"r3f_home_{cfg['frozen']['r3']['lookback']}"))
    out = dict(experiment_id=EXPERIMENT_ID, config_hash=h, run_at=dt.datetime.now(dt.timezone.utc).isoformat(),
               block=cfg["blocks"]["confirm"], games=int(test.gameid.nunique()), days=int(test.day.nunique()),
               possessions=int(len(test)), decisions=int(len(d)), decisions_with_label=int(np.isfinite(d.y8).sum()),
               y8_sd=float(d.y8.std()), train_games=int(train.gameid.nunique()),
               train_decisions=int(train.is_decision.sum()), tests=res,
               strict_games_descriptive=dict(games=int(test[test.gameid.isin(strict)].gameid.nunique()), tests=res_strict),
               persistence_confirm=pers)
    with open(os.path.join(EXP_DIR, "results", "confirm.json"), "w") as f:
        json.dump(out, f, indent=1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="runmon.exp004")
    ap.add_argument("cmd", choices=["stage1", "gate", "prevalence", "frames", "explore", "confirm"])
    ap.add_argument("--redo", action="store_true")
    a = ap.parse_args(argv)
    cfg = load_config()
    if a.cmd == "stage1":
        stage1(redo=a.redo)
    elif a.cmd == "gate":
        g = gate(cfg)
        print(g.groupby("block", dropna=False).agg(games=("gameid", "size"), usable=("usable", "sum"),
                                                   strict=("strict_usable", "sum")).to_string())
    elif a.cmd == "prevalence":
        print(json.dumps(prevalence(cfg), indent=1))
    elif a.cmd == "frames":
        print(json.dumps(render_frames(cfg), indent=1))
    elif a.cmd == "explore":
        o = explore(cfg)
        print(o["n_looks"], "looks", o["n_flagged"], "flagged")
    elif a.cmd == "confirm":
        o = confirm(cfg)
        print(json.dumps({k: (v["slope"], v["lo"], v["hi"], v["rel_gain"], v["verdict"]) for k, v in o["tests"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())


# ------------------------------------------------------------------------------------------------ after the confirm run
def r2_absent(cfg: dict) -> dict:
    """{(gameid, 'home'|'away'): True when neither ranked creator set foot on the floor in that game}. Label-free.

    Added after the confirm run to separate two things the R2 flag mixes: a creator who is out for the whole
    game (known before tip-off) and a creator who is resting on the bench (the in-game read)."""
    games = pd.read_csv(os.path.join(DERIVED, "games.csv"), dtype={"gameid": str})
    games = games[games.block.notna()]
    crea = creators(games, cfg)
    out = {}
    for r in games.itertuples():
        pl = load_open(r.gameid)["players"]
        played = set(pl[pl.floor_s > 0].player)
        for side, tid in (("home", r.home_id), ("away", r.away_id)):
            c = crea.get((r.gameid, tid))
            out[(r.gameid, side)] = None if not c else not (set(c) & played)
    return out


def r2_split_explore(cfg: dict, n_boot: int = 4000) -> dict:
    """EXPLORE only: the R2 coefficient split into whole-game absence and bench stints, and (label-free, both
    blocks) how the flagged decisions divide between the two."""
    ab = r2_absent(cfg)
    df = pd.read_parquet(os.path.join(DERIVED, "decisions_explore.parquet"))
    d = df[df.is_decision].copy()
    for side in ("home", "away"):
        a = d.gameid.map(lambda g: ab.get((g, side))).astype(float)
        d[f"abs_{side}"] = np.where(d[f"r2f_{side}"].isna(), np.nan, a * (d[f"r2f_{side}"] == 1))
        d[f"stint_{side}"] = np.where(d[f"r2f_{side}"].isna(), np.nan, (d[f"r2f_{side}"] == 1) * (1 - a))
    d["r2_absent"] = d.abs_away - d.abs_home
    d["r2_stint"] = d.stint_away - d.stint_home
    out = dict(explore={k: {a: adjusted_slope(d, "y8", k, n_boot=n_boot).get(a)
                            for a in ("n", "slope", "lo95", "hi95")} for k in ("r2_absent", "r2_stint")},
               composition={})
    out["composition"]["explore"] = dict(flagged_team_decisions=int((d.r2f_home == 1).sum() + (d.r2f_away == 1).sum()),
                                         whole_game_absence=int((d.abs_home == 1).sum() + (d.abs_away == 1).sum()))
    c = decisions(cfg, "confirm")                     # states only: no score, no label
    c = c[c.is_decision]
    tot = wg = 0
    for side in ("home", "away"):
        f = c[f"r2f_{side}"] == 1
        a = c.gameid.map(lambda g: ab.get((g, side))).astype(float)
        tot += int(f.sum()); wg += int((f & (a == 1)).sum())
    out["composition"]["confirm"] = dict(flagged_team_decisions=tot, whole_game_absence=wg)
    with open(os.path.join(EXP_DIR, "results", "r2_split_explore.json"), "w") as f:
        json.dump(out, f, indent=1)
    return out
