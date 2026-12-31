"""Experiment 006: is a near-certain NBA winner still for sale on Kalshi below its true value?
See experiments/006/protocol.md. Paper research on historical prints: no orders, no live-profit claim.

  python -m runmon.exp006 fit                      ESPN only: model, holdout calibration, Bill James rule, lock table
  python -m runmon.exp006 explore                  Kalshi games 2026-10-20..12-18 (each look is logged, cap 30)
  python -m runmon.exp006 freeze                   check config.yaml against the explore results and record its hash
  python -m runmon.exp006 confirm [--accrual-look N]   games dated 2026-12-19+, once (access log); later looks only
                                                   as the accrual looks written in config.yaml
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np
import pandas as pd

from . import wp006 as W

EXP_DIR = "experiments/006"
RES = f"{EXP_DIR}/results"
FIT = list(range(2015, 2025))
HOLD = [2025, 2026]
OLD = list(range(2010, 2015))
BANDS = [(0.90, 0.95), (0.95, 0.97), (0.97, 0.985), (0.985, 0.995), (0.995, 1.01)]
LEVELS = {"0.2": 0.002, "0.5": 0.005, "1.0": 0.01}


# ------------------------------------------------------------------------------------------------ data
def load_all() -> tuple[pd.DataFrame, dict]:
    g, st = [], {}
    for y in OLD + FIT + HOLD:
        a, b = W.build_season(y)
        # ESPN files the All-Star games under the regular season: drop teams that play fewer than 20 games
        n = pd.concat([a.home, a.away]).value_counts()
        a = a[a.home.map(n).ge(20) & a.away.map(n).ge(20)]
        g.append(a)
        st[y] = b[b.game_id.isin(a.game_id)]
    return pd.concat(g, ignore_index=True), st


def add_strength(games: pd.DataFrame, k: float, carry: float) -> tuple[pd.Series, dict]:
    prev, parts = {}, []
    for y, g in games.groupby("season"):
        s, prev = W.strengths(g, k, carry, prev)
        parts.append(s)
    return pd.concat(parts).reindex(games.index), prev


def pick_strength(games: pd.DataFrame) -> dict:
    """Shrinkage, carry-over, home edge and slope by squared error of the final margin on fit seasons."""
    f = games.season.isin(FIT) & games.margin.ne(0)
    best = None
    for k in (5, 8, 12, 16, 24):
        for carry in (0.3, 0.5, 0.7, 0.9):
            s, _ = add_strength(games, k, carry)
            X = np.column_stack([np.ones(f.sum()), s[f]])
            y = games.margin[f].to_numpy(float)
            b, *_ = np.linalg.lstsq(X, y, rcond=None)
            e = float(np.sqrt(((y - X @ b) ** 2).mean()))
            if best is None or e < best["rmse"]:
                best = dict(k=k, carry=carry, home_edge=float(b[0]), slope=float(b[1]), rmse=e)
    return best


def rows_for(games: pd.DataFrame, st: dict, seasons: list[int]) -> pd.DataFrame:
    g1 = np.unique(np.concatenate([np.arange(0, 60, 5), np.arange(60, 720, 15), np.arange(720, 2881, 30)])).astype(float)
    g2 = np.unique(np.concatenate([np.arange(0, 60, 5), np.arange(60, 301, 15)])).astype(float)
    out = []
    for y in seasons:
        out += [W.sample_states(st[y], g1, False), W.sample_states(st[y], g2, True)]
    r = pd.concat(out, ignore_index=True)
    r = r.merge(games.loc[games.ok, ["game_id", "season", "margin", "strength"]], on="game_id")
    r["y"] = (r.margin > 0).astype(int)
    r["w"] = 1.0
    return r


def leader_view(r: pd.DataFrame, p_home: np.ndarray) -> pd.DataFrame:
    """Leader's predicted probability and result. At a tie the leader is the side the model favours."""
    side = np.where(r.m != 0, np.sign(r.m), np.where(p_home >= 0.5, 1, -1))
    return pd.DataFrame(dict(game_id=r.game_id.to_numpy(), s=r.s.to_numpy(), ot=r.ot.to_numpy(), lead=r.m.abs().to_numpy(),
                             p=np.where(side > 0, p_home, 1 - p_home),
                             win=np.where(side > 0, r.y, 1 - r.y).astype(float)))


def calibration(v: pd.DataFrame, n_boot: int = 2000, seed: int = 6) -> list[dict]:
    v = v[v.s > 0]                                     # the final horn is not a forecast
    ids, inv = np.unique(v.game_id, return_inverse=True)
    rng = np.random.default_rng(seed)
    wts = rng.multinomial(len(ids), np.full(len(ids), 1 / len(ids)), size=n_boot).astype(np.float32)
    out = []
    for lo, hi in BANDS:
        k = ((v.p >= lo) & (v.p < hi)).to_numpy()
        n = np.bincount(inv[k], minlength=len(ids))
        d = np.bincount(inv[k], weights=(v.win - v.p).to_numpy()[k], minlength=len(ids))
        bs = (wts @ d) / np.maximum(wts @ n, 1)
        a, b = np.percentile(bs, [2.5, 97.5])
        diff = d.sum() / n.sum()
        out.append(dict(band=f"{lo*100:g}-{min(hi, 1)*100:g}", states=int(k.sum()), games=int((n > 0).sum()),
                        games_leader_lost=int(v[k & (v.win == 0).to_numpy()].game_id.nunique()),
                        predicted=float(v.p[k].mean()), observed=float(v.win[k].mean()), diff_c=100 * float(diff),
                        ci_c=[100 * float(a), 100 * float(b)], within_half_cent=bool(abs(diff) <= 0.005)))
    return out


# ------------------------------------------------------------------------------------------------ fit
def fit() -> None:
    os.makedirs(RES, exist_ok=True)
    games, st = load_all()
    for c in ("home", "away"):
        games[c] = games[c].replace(W.ABBR)
    sp = pick_strength(games)
    raw, last = add_strength(games, sp["k"], sp["carry"])
    games["strength"] = sp["home_edge"] + sp["slope"] * raw
    r = rows_for(games, st, FIT)
    # season-fold check on fit seasons (reported, and the only thing looked at before the holdout)
    cv = np.full(len(r), np.nan)
    for y in FIT:
        k = (r.season == y).to_numpy()
        cv[k] = W.predict_home(W.fit_model(r[~k]), r.s[k], r.m[k], r.ball[k], r.strength[k])
    cal_cv = calibration(leader_view(r, cv))
    model = W.fit_model(r)
    model["strength"] = dict(sp, last_season_margin={k: round(v, 4) for k, v in sorted(last.items())}, last_season=max(HOLD))
    model["fit_seasons"] = FIT
    W.dump(model, f"{EXP_DIR}/model.json")
    W.dump(dict(fit_season_fold=cal_cv, games=int(r.game_id.nunique())), f"{RES}/calibration_fit.json")

    # lock tables on fit seasons
    q = []
    grid = np.arange(0, 841, 30).astype(float)
    for y in FIT:
        x = W.sample_states(st[y], grid, False).merge(games.loc[games.ok, ["game_id", "margin"]], on="game_id")
        x = x[x.m != 0]
        q.append(pd.DataFrame(dict(s=x.s, lead=x.m.abs(), lost=(np.sign(x.m) != np.sign(x.margin)).astype(int))))
    q = pd.concat(q, ignore_index=True)
    tables = {k: W.lock_table(q, v) for k, v in LEVELS.items()}
    marg = games[games.ok].set_index("game_id").margin
    seas = games[games.ok].set_index("game_id").season
    allst = pd.concat([st[y] for y in OLD + FIT + HOLD], ignore_index=True)
    rep = {}
    for k, t in tables.items():
        m = allst.m.abs().to_numpy()
        s = allst.s.to_numpy()
        late = allst.period.to_numpy() >= 4
        f = W.replay(allst, late & (m > 0) & (m >= W.d_star_vec(t, s)), marg)
        f["season"] = f.game_id.map(seas)
        rep[k] = {}
        for name, ys in (("fit", FIT), ("holdout", HOLD), ("fit_and_holdout", FIT + HOLD), ("older", OLD), ("all", OLD + FIT + HOLD)):
            z = f[f.season.isin(ys)]
            n, L = len(z), int(z.lost.sum())
            rep[k][name] = dict(games_total=int(seas.isin(ys).sum()), fired=n, lost=L, rate=L / n, upper95=W.cp_upper(L, n),
                                median_s_left=float(z.s.median()), ot_fires=int((z.period > 4).sum()))
        rep[k]["losses"] = [dict(game_id=int(a.game_id), season=int(a.season), period=int(a.period), s=float(a.s), lead=int(abs(a.m)))
                            for a in f[f.lost].itertuples()]
        t["stress_loss_bound"] = max(t["level"], rep[k]["fit_and_holdout"]["upper95"])
        t["replay"] = {a: rep[k][a] for a in ("fit", "holdout", "fit_and_holdout")}
    W.dump({"tables": tables, "fit_seasons": FIT}, f"{EXP_DIR}/lock_table.json")

    # Bill James rule and era drift
    jf = W.replay(allst, W.james_fires(allst), marg)
    jf["season"] = jf.game_id.map(seas)
    jm = {}
    for name, ys in (("fit", FIT), ("holdout", HOLD), ("older", OLD), ("all", OLD + FIT + HOLD)):
        z = jf[jf.season.isin(ys)]
        L = int(z.lost.sum())
        reg = z[z.period <= 4]
        jm[name] = dict(games=int(seas.isin(ys).sum()), fired=len(z), lost=L, rate=L / len(z), ci95=W.cp_two(L, len(z)),
                        median_s_left=float(reg.s.median()), q10_q90_s_left=[float(x) for x in reg.s.quantile([.1, .9])],
                        fired_before_q4=int((z.period < 4).sum()), fired_before_q4_lost=int(z[z.period < 4].lost.sum()))
    jm["losses"] = [dict(game_id=int(a.game_id), season=int(a.season), period=int(a.period), s=float(a.s), lead=int(abs(a.m))) for a in jf[jf.lost].itertuples()]
    W.dump(jm, f"{RES}/bill_james.json")
    era = []
    f2 = {}
    for k, t in tables.items():
        m, s = allst.m.abs().to_numpy(), allst.s.to_numpy()
        z = W.replay(allst, (allst.period.to_numpy() >= 4) & (m > 0) & (m >= W.d_star_vec(t, s)), marg)
        f2[k] = z.assign(season=z.game_id.map(seas))
    reg = allst[allst.period <= 4]
    mx = reg.groupby("game_id").m.agg(["max", "min"])
    q4 = pd.concat([W.sample_states(st[y], np.array([720.0]), False) for y in OLD + FIT + HOLD])
    q4["season"], q4["margin"] = q4.game_id.map(seas), q4.game_id.map(marg)
    for y in OLD + FIT + HOLD:
        ids = seas.index[seas == y]
        a, mm = mx.loc[ids], marg.loc[ids].to_numpy()
        row = dict(season=y, games=len(ids))
        for d in (10, 15, 20):
            led = np.concatenate([(a["max"] >= d).to_numpy(), (a["min"] <= -d).to_numpy()])
            lost = np.concatenate([mm < 0, mm > 0])
            row[f"led_{d}"] = int(led.sum())
            row[f"led_{d}_lost"] = int((led & lost).sum())
        z = q4[(q4.season == y) & (q4.m.abs() >= 10)]
        row["q4_start_lead10"] = len(z)
        row["q4_start_lead10_lost"] = int((np.sign(z.m) != np.sign(z.margin)).sum())
        for k in tables:
            z = f2[k][f2[k].season == y]
            row[f"lock_{k}_fired"], row[f"lock_{k}_lost"] = len(z), int(z.lost.sum())
        z = jf[jf.season == y]
        row["james_fired"], row["james_lost"] = len(z), int(z.lost.sum())
        era.append(row)
    W.dump(era, f"{RES}/era.json")
    W.dump(rep, f"{RES}/lock_replay.json")

    if os.environ.get("RUNMON_006_NO_HOLDOUT"):
        return
    # holdout calibration, once
    path = f"{RES}/calibration_holdout.json"
    if os.path.exists(path):
        print("holdout calibration already on file: not recomputed")
    else:
        h = rows_for(games, st, HOLD)
        v = leader_view(h, W.predict_home(model, h.s, h.m, h.ball, h.strength))
        W.dump(dict(all=calibration(v), q4_ot=calibration(v[(v.s <= 720)]), games=int(h.game_id.nunique()), model_sha256=W.sha(f"{EXP_DIR}/model.json")), path)
    W.dump(dict(model_sha256=W.sha(f"{EXP_DIR}/model.json"), lock_table_sha256=W.sha(f"{EXP_DIR}/lock_table.json"),
                games={str(y): dict(games=int((games.season == y).sum()), used=int(((games.season == y) & games.ok).sum())) for y in OLD + FIT + HOLD}),
           f"{RES}/fit_manifest.json")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m runmon.exp006")
    ap.add_argument("cmd", choices=["fit", "explore", "freeze", "confirm"])
    ap.add_argument("--accrual-look", type=int, default=0)
    a = ap.parse_args(argv)
    if a.cmd == "fit":
        fit()
    else:
        from . import mkt006
        {"explore": mkt006.explore, "freeze": mkt006.freeze}.get(a.cmd, lambda: mkt006.confirm(a.accrual_look))()


if __name__ == "__main__":
    main()
