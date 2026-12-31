"""Experiment 009: do Kalshi's in-play NBA totals over- or under-react to a fast or slow start?
See experiments/009/protocol.md. Paper research on one-minute quotes: no orders, no size, never a live result.

  python -m runmon.exp009 fit        ESPN only: model, hash, holdout once
  python -m runmon.exp009 gate       stage 0: censoring, cents per point, spread, power. Reads no Kalshi final total
  python -m runmon.exp009 explore    stage 2 looks (cap 25, logged); `spare` runs look 25
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import math
import os
from dataclasses import dataclass
from multiprocessing import Pool

import numpy as np
import pandas as pd

from . import wp006 as W
from .xmkt import detect as D

EXP = "experiments/009"
RES = f"{EXP}/results"
DER = "data/derived/exp009"
ROOT_K, ROOT_X = "data/raw/kalshi", "data/raw/kalshi_x"
EXPLORE = ("2026-10-20", "2026-12-18")
FIT, HOLD = list(range(2015, 2025)), [2025, 2026]
CHECKPOINTS = {"end Q1": 2160.0, "half-time": 1440.0, "end Q3": 720.0, "6:00 left": 360.0}
FEED_LAG = 10                 # a play counts as known this many seconds after its wall time
MAX_SPREAD = 0.10
PANEL = (2580.0, 180.0)       # seconds of regulation left, from and to
LOT = 10
LOOK_CAP = 25


# ------------------------------------------------------------------------------------------------ ESPN states
def _game(args):
    from .lineups.espn import game_events
    g, fin = args
    r = g.iloc[0]
    hid, aid = int(r.home_team_id), int(r.away_team_id)
    ev = game_events(g, hid, aid)
    if not ev:
        return None
    ok = fin is not None and ev[-1]["home_pts"] == fin.get(hid) and ev[-1]["away_pts"] == fin.get(aid)
    st = [(e["period"], W.seconds_left(e["period"], e["clock_s"]), e["home_pts"] - e["away_pts"], e["home_pts"] + e["away_pts"])
          for e in ev if e["clock_s"] is not None and e["clock_s"] == e["clock_s"]]
    return dict(game_id=int(r.game_id), date=str(r.game_date)[:10], home=r.home_team_abbrev, away=r.away_team_abbrev, ok=bool(ok),
                total=sum((fin or {}).values()), last_period=ev[-1]["period"]), np.array(st, dtype=np.float32).reshape(-1, 4)


def build_season(y: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    from .lineups.espn import load_season
    p1, p2 = f"{DER}/{y}_games.parquet", f"{DER}/{y}_states.parquet"
    if os.path.exists(p1):
        return pd.read_parquet(p1), pd.read_parquet(p2)
    p, b = load_season(f"{W.RAW}/play_by_play_{y}.parquet", f"{W.RAW}/player_box_{y}.parquet")
    p, b = p[p.season_type == 2], b[b.season_type == 2].drop_duplicates(["game_id", "team_id"])
    fin: dict = {}
    for r in b.itertuples(index=False):
        if r.team_score == r.team_score:
            fin.setdefault(int(r.game_id), {})[int(r.team_id)] = int(r.team_score)
    with Pool(4) as pool:
        res = [r for r in pool.imap(_game, [(g, fin.get(int(k))) for k, g in p.groupby("game_id")], chunksize=16) if r]
    games = pd.DataFrame([r[0] for r in res]).assign(season=y)
    n = pd.concat([games.home, games.away]).value_counts()          # All-Star games sit in the regular season
    games = games[games.home.map(n).ge(20) & games.away.map(n).ge(20)].reset_index(drop=True)
    keep = set(games.game_id[games.ok])
    parts = [pd.DataFrame(st, columns=["period", "s", "m", "pts"]).assign(game_id=m["game_id"]) for m, st in res if m["game_id"] in keep]
    os.makedirs(DER, exist_ok=True)
    states = pd.concat(parts, ignore_index=True)
    states.to_parquet(p2, index=False)
    games.to_parquet(p1, index=False)
    return games, states


def prior_totals(games: pd.DataFrame, k_team: float, k_league: float, last: float | None) -> tuple[pd.Series, float]:
    """Expected final total from strictly earlier dates of the season: league level (shrunk to last season's) plus each
    team's shrunk difference from it. Returns (value per row, this season's mean total)."""
    out = pd.Series(np.nan, index=games.index)
    tot, n, S, N = {}, {}, 0.0, 0
    for _, day in games.sort_values("date").groupby("date"):
        L = (S + k_league * last) / (N + k_league) if last else (S / N if N else np.nan)
        for r in day.itertuples():
            out[r.Index] = L + sum((tot.get(t, 0.0) - n.get(t, 0) * L) / (n.get(t, 0) + k_team) for t in (r.home, r.away))
        for r in day.itertuples():
            S, N = S + r.total, N + 1
            for t in (r.home, r.away):
                tot[t], n[t] = tot.get(t, 0.0) + r.total, n.get(t, 0) + 1
    return out, S / max(N, 1)


def all_priors(games: pd.DataFrame, k_team: float, k_league: float) -> pd.Series:
    last, parts = None, []
    for _, g in games.groupby("season"):
        s, last = prior_totals(g, k_team, k_league, last)
        parts.append(s)
    return pd.concat(parts).reindex(games.index)


def sample(states: pd.DataFrame, grid: np.ndarray) -> pd.DataFrame:
    """One row per game and time: the state after the last play at or before that moment, regulation only."""
    x = states[states.period <= 4]
    out = []
    for gid, g in x.groupby("game_id", sort=False):
        s = g.s.to_numpy()
        i = np.searchsorted(-s, -grid, side="right") - 1
        k = i >= 0
        out.append(np.column_stack([np.full(k.sum(), gid), grid[k], g.m.to_numpy()[i[k]], g.pts.to_numpy()[i[k]]]))
    d = pd.DataFrame(np.concatenate(out), columns=["game_id", "s", "m", "pts"])
    d["game_id"] = d.game_id.astype(np.int64)
    return d


# ------------------------------------------------------------------------------------------------ model
KNOTS = [0.0, 30.0, 60.0, 120.0, 180.0, 240.0, 360.0, 480.0, 600.0, 720.0, 960.0, 1200.0, 1440.0, 1680.0, 1920.0, 2160.0, 2400.0, 2640.0, 2880.0]


def _x(prior, sur, m) -> np.ndarray:
    am = np.minimum(np.abs(np.asarray(m, float)), 40.0) / 10
    return np.column_stack([np.ones(len(am)), np.asarray(prior, float) / 100, np.asarray(sur, float), am, am * am])


def fit_model(r: pd.DataFrame) -> dict:
    """r: s (exactly on KNOTS), m, pts, prior, total. Two regressions per knot: points so far on the prior, then points
    remaining on (1, prior, surprise, margin size, its square)."""
    out = {"knots": KNOTS, "exp": [], "rem": [], "sd": [], "terms": ["1", "prior/100", "surprise", "|m|/10", "(|m|/10)^2"]}
    for k in KNOTS:
        q = r[r.s == k]
        A = np.column_stack([np.ones(len(q)), q.prior / 100])
        e, *_ = np.linalg.lstsq(A, q.pts.to_numpy(float), rcond=None)
        sur = q.pts.to_numpy(float) - A @ e
        if k == 2880.0:
            sur = np.zeros(len(q))
        X, y = _x(q.prior, sur, q.m), (q.total - q.pts).to_numpy(float)
        b = np.linalg.lstsq(X, y, rcond=None)[0]
        out["exp"].append([float(v) for v in e])
        out["rem"].append([float(v) for v in b])
        out["sd"].append(float((y - X @ b).std()))
    return out


def _interp(model: dict, name: str, s) -> np.ndarray:
    C = np.array(model[name], float)
    s = np.clip(np.asarray(s, float), 0, 2880)
    if C.ndim == 1:
        return np.interp(s, model["knots"], C)
    return np.column_stack([np.interp(s, model["knots"], C[:, j]) for j in range(C.shape[1])])


def expected_so_far(model: dict, s, prior) -> np.ndarray:
    e = _interp(model, "exp", s)
    return e[:, 0] + e[:, 1] * np.asarray(prior, float) / 100


def predict_total(model: dict, s, m, pts, prior, slope_shift=0.0) -> np.ndarray:
    """Expected final total, overtime included, from the state now and the prior total. Uses nothing later than s."""
    s = np.atleast_1d(np.asarray(s, float))
    pts, prior, m = (np.broadcast_to(np.asarray(v, float), s.shape) for v in (pts, prior, m))
    sur = pts - expected_so_far(model, s, prior)
    b = _interp(model, "rem", s)
    b[:, 2] = b[:, 2] + slope_shift
    return pts + (b * _x(prior, sur, m)).sum(1)


def fit() -> None:
    parts, st = [], {}
    for y in FIT + HOLD:
        g, s = build_season(y)
        parts.append(g)
        st[y] = s
    games = pd.concat(parts, ignore_index=True)
    best = None
    f = games.season.isin(FIT[1:]) & games.ok                         # 2015 has no earlier season to start from
    for kt in (5, 10, 15, 25, 40):
        for kl in (30, 60, 120, 240):
            p = all_priors(games[games.season.isin(FIT)], kt, kl)
            e = float(np.sqrt(((games.total - p)[f] ** 2).mean()))
            if best is None or e < best["rmse"]:
                best = dict(k_team=kt, k_league=kl, rmse=e, slope=float(np.polyfit(p[f], games.total[f], 1)[0]))
    games["prior"] = all_priors(games, best["k_team"], best["k_league"])
    grid = np.array(KNOTS)

    def rows(ys):
        r = pd.concat([sample(st[y], grid) for y in ys], ignore_index=True)
        return r.merge(games.loc[games.ok & games.prior.notna(), ["game_id", "season", "prior", "total"]], on="game_id")
    r = rows(FIT)
    model = fit_model(r)
    model.update(prior=best, fit_seasons=FIT, games=int(r.game_id.nunique()))
    W.dump(model, f"{EXP}/model.json")
    path = f"{RES}/model_holdout.json"
    if os.path.exists(path):
        print("holdout already read: not recomputed")
        return
    h = rows(HOLD)
    out = dict(model_sha256=W.sha(f"{EXP}/model.json"), games=int(h.game_id.nunique()), fit_games=model["games"], prior=best, checkpoints={})
    for name, s in CHECKPOINTS.items():
        q = h[h.s == s]
        p = predict_total(model, q.s, q.m, q.pts, q.prior)
        e = (q.total - p).to_numpy()
        share = 1 - s / 2880
        sur = q.pts - expected_so_far(model, q.s, q.prior)
        c = np.polyfit(p - q.prior, q.total - q.prior, 1)
        out["checkpoints"][name] = dict(games=len(q), bias=float(e.mean()), bias_se=float(e.std() / math.sqrt(len(q))), sd=float(e.std()),
                                        sd_fit=float(model["sd"][KNOTS.index(s)]), slope_of_actual_on_predicted_change=float(c[0]),
                                        slope_se=float((q.total - q.prior - np.polyval(c, p - q.prior)).std() / ((p - q.prior).std() * math.sqrt(len(q)))),
                                        sd_prior_only=float((q.total - q.prior).std()), sd_current_pace=float((q.total - q.pts / share).std()),
                                        sd_no_reaction=float((q.total - q.prior - sur).std()), sd_surprise=float(sur.std()),
                                        surprise_kept=float(1 + _interp(model, "rem", [s])[0, 2]))
    W.dump(out, path)
    print(json.dumps(out, indent=1))


# ------------------------------------------------------------------------------------------------ implied total
def one_sided_mid(bid, ask) -> np.ndarray:
    """Mid with an empty side taken as 0 or 1; nan when both sides are empty."""
    b, a = np.asarray(bid, float), np.asarray(ask, float)
    m = (np.where(np.isnan(b), 0.0, b) + np.where(np.isnan(a), 1.0, a)) / 2
    return np.where(np.isnan(b) & np.isnan(a), np.nan, m)


def pava_down(y: np.ndarray) -> np.ndarray:
    """Least-squares fit that never rises."""
    blocks: list[list[float]] = []
    for v in y:
        blocks.append([float(v), 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            v2, n2 = blocks.pop()
            v1, n1 = blocks.pop()
            blocks.append([(v1 * n1 + v2 * n2) / (n1 + n2), n1 + n2])
    return np.concatenate([np.full(int(n), v) for v, n in blocks])


def implied_total(strikes, bid, ask, max_spread: float = MAX_SPREAD) -> dict:
    """status ok | above (every mid over 50c: the total is beyond the top strike) | below | wide | none."""
    x, b, a = (np.asarray(v, float) for v in (strikes, bid, ask))
    mid = one_sided_mid(b, a)
    k = ~np.isnan(mid)
    x, b, a, mid = x[k], b[k], a[k], mid[k]
    if len(x) < 3:
        return dict(status="none")
    o = np.argsort(x)
    x, b, a, mid = x[o], b[o], a[o], pava_down(mid[o])
    if mid[-1] > 0.5:
        return dict(status="above")
    if mid[0] < 0.5:
        return dict(status="below")
    j = int(np.argmax(mid <= 0.5))
    if j == 0:                                      # exactly 50c at the lowest strike
        j = 1
    if not (a[j] - b[j] <= max_spread + 1e-9 and a[j - 1] - b[j - 1] <= max_spread + 1e-9):
        return dict(status="wide")
    d = mid[j - 1] - mid[j]
    w = (mid[j - 1] - 0.5) / d if d > 0 else 0.5
    lo, hi = max(0, j - 2), min(len(x) - 1, j + 1)          # slope over up to four strikes: less rounding noise than two
    return dict(status="ok", total=float(x[j - 1] + w * (x[j] - x[j - 1])), cpp=float(100 * (mid[lo] - mid[hi]) / (x[hi] - x[lo])))


def censored_share(status: list[str]) -> dict:
    n = len(status)
    c = {s: status.count(s) for s in ("ok", "above", "below", "wide", "none")}
    return dict(c, n=n, censored=(c["above"] + c["below"]) / n if n else float("nan"))


# ------------------------------------------------------------------------------------------------ Kalshi games
@dataclass
class Game:
    ev: str
    day: str
    wall: np.ndarray            # wall second of each play, never decreasing
    per: np.ndarray
    s: np.ndarray
    m: np.ndarray
    pts: np.ndarray
    minutes: np.ndarray
    x: np.ndarray               # strikes
    q: dict                     # bid, ask, bid_lo, ask_hi: strikes x minutes
    tickers: list


def day_of(ev: str) -> str:
    from .backfill import ticker_date
    return ticker_date(ev)


def load_game(ev: str) -> Game | dict:
    """Plays, quotes and strikes. Never returns a contract's result or the game's final total by name."""
    from .backfill import _pbp_with_wall, load_raw_game
    day = day_of(ev)
    if not EXPLORE[0] <= day <= EXPLORE[1]:
        raise RuntimeError(f"{ev} is outside the explore block")
    raw = load_raw_game(f"{ROOT_K}/{ev}")
    pl = [(p, w) for p, w in _pbp_with_wall(raw) if p["clock_s"] is not None]
    if len(pl) < 300:
        return dict(ev=ev, why="short play-by-play")
    mk = json.load(open(f"{ROOT_X}/{ev}/markets.json"))
    cd = json.load(open(f"{ROOT_X}/{ev}/candles.json"))
    lo, hi = mk["window"]
    mins = np.arange(lo // 60 * 60 + 60, hi + 1, 60)
    ms = sorted((m for m in mk["markets"]["total"] if cd.get(m["ticker"])), key=lambda m: float(m["floor_strike"]))
    if len(ms) < 3:
        return dict(ev=ev, why="fewer than 3 total strikes")
    close = [dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")).timestamp() for m in ms]
    qs = [D.quote_arrays(cd[m["ticker"]], mins, last_ts=c) for m, c in zip(ms, close)]
    P = [p for p, _ in pl]
    return Game(ev, day, np.maximum.accumulate(np.array([w for _, w in pl], dtype=np.int64)), np.array([p["period"] for p in P]),
                np.array([W.seconds_left(p["period"], p["clock_s"]) for p in P], float),
                np.array([p["home_pts"] - p["away_pts"] for p in P], float), np.maximum.accumulate(np.array([p["home_pts"] + p["away_pts"] for p in P], float)),
                mins, np.array([float(m["floor_strike"]) for m in ms]), {k: np.array([q[k] for q in qs]) for k in ("bid", "ask", "bid_lo", "ask_hi")},
                [m["ticker"] for m in ms])


def known(g: Game, t: float, lag: int = FEED_LAG) -> int:
    """Index of the last play known at wall time t (-1 before the first). Nothing after t - lag is visible."""
    return int(np.searchsorted(g.wall, t - lag, side="right")) - 1


def implied_at(g: Game, i: int) -> dict:
    return implied_total(g.x, g.q["bid"][:, i], g.q["ask"][:, i])


def pretip(g: Game) -> dict:
    i = int(np.searchsorted(g.minutes, g.wall[0], side="right")) - 1
    return implied_at(g, i) if i >= 0 else dict(status="none")


def checkpoint_minute(g: Game, name: str) -> int | None:
    """Minute index at which the checkpoint is decided (see protocol)."""
    s = CHECKPOINTS[name]
    if name == "6:00 left":
        for i in range(len(g.minutes)):
            k = known(g, g.minutes[i])
            if k >= 0 and g.per[k] == 4 and g.s[k] <= s:
                return i
        return None
    p = {2160.0: 1, 1440.0: 2, 720.0: 3}[s]
    a, b = g.wall[g.per == p], g.wall[g.per == p + 1]
    if not len(a) or not len(b):
        return None
    i = int(np.searchsorted(g.minutes, a[-1] + 40))
    return i if i < len(g.minutes) and g.minutes[i] < b[0] else None


def nearest_half(g: Game, i: int) -> int | None:
    """Strike nearest 50c among those with a two-sided quote no wider than 10c."""
    b, a = g.q["bid"][:, i], g.q["ask"][:, i]
    ok = ~np.isnan(b) & ~np.isnan(a) & (a - b <= MAX_SPREAD + 1e-9)
    if not ok.any():
        return None
    return int(np.argmin(np.where(ok, np.abs((a + b) / 2 - 0.5), 9.0)))


def clock_lag(games: list[Game], feed_lag: int = FEED_LAG) -> float:
    """Average game-clock seconds run off since the last known play, at panel minutes. Uses play times only."""
    d = []
    for g in games:
        for t in g.minutes[(g.minutes > g.wall[0]) & (g.minutes < g.wall[-1])]:
            k = known(g, t, feed_lag)
            if k < 0 or k + 1 >= len(g.s) or g.per[k] > 4:
                continue
            j = int(np.searchsorted(g.wall, t, side="right")) - 1
            if j + 1 >= len(g.s) or g.per[j + 1] != g.per[k]:
                continue
            w = (t - g.wall[j]) / max(1, g.wall[j + 1] - g.wall[j])
            d.append(g.s[k] - (g.s[j] + w * (g.s[j + 1] - g.s[j])))
    return float(np.mean(d))


def panel_rows(g: Game, T0: float, model: dict, lag_s: float, feed_lag: int = FEED_LAG, shift=None) -> list[dict]:
    """Every minute close of the panel: state known then, surprise, model total, implied total, strike nearest 50c."""
    out = []
    for i, t in enumerate(g.minutes):
        k = known(g, t, feed_lag)
        if k < 0 or g.per[k] > 4 or t > g.wall[-1]:
            continue
        in_period = k + 1 < len(g.per) and g.per[k] == g.per[min(k + 1, len(g.per) - 1)]
        floor = (4 - g.per[k]) * 720.0
        s = max(floor, g.s[k] - lag_s) if in_period else floor
        if not PANEL[1] <= s <= PANEL[0]:
            continue
        im, j = implied_at(g, i), nearest_half(g, i)
        r = dict(ev=g.ev, day=g.day, i=i, t=int(t), s=s, per=int(g.per[k]), m=g.m[k], pts=g.pts[k], T0=T0, status=im["status"], implied=im.get("total", np.nan),
                 cpp=im.get("cpp", np.nan), j=-1 if j is None else j)
        if j is not None:
            r.update(strike=g.x[j], bid=g.q["bid"][j, i], ask=g.q["ask"][j, i])
        out.append(r)
    return out


def add_model(p: pd.DataFrame, model: dict, slope_shift=0.0) -> pd.DataFrame:
    p = p.copy()
    p["surprise"] = p.pts - expected_so_far(model, p.s, p.T0)
    p["model"] = predict_total(model, p.s, p.m, p.pts, p.T0, slope_shift)
    p["gap"] = p.model - p.implied
    return p


def fee_c(p) -> np.ndarray:
    """Taker fee in cents per contract on a lot of 10."""
    return 100 * D.taker_fee(p, LOT)


def add_future(p: pd.DataFrame, games: dict[str, Game], horizons=(10, 20)) -> pd.DataFrame:
    """Mid of the same strike h minutes later. Missing when the game has ended by then (that would be the result)."""
    p = p.copy()
    for h in horizons:
        mv, sp = np.full(len(p), np.nan), np.full(len(p), np.nan)
        for n, r in enumerate(p.itertuples()):
            g = games[r.ev]
            i2 = r.i + h
            if r.j < 0 or i2 >= len(g.minutes) or g.minutes[i2] > g.wall[-1]:
                continue
            b, a = g.q["bid"][r.j, i2], g.q["ask"][r.j, i2]
            m2 = float(one_sided_mid(b, a))
            mv[n] = 100 * (m2 - (r.bid + r.ask) / 2)
            sp[n] = 100 * ((1.0 if np.isnan(a) else a) - (0.0 if np.isnan(b) else b)) / 2 + fee_c(m2)
        p[f"move{h}"], p[f"exit{h}"] = mv, sp
    p["cost"] = 100 * (p.ask - p.bid) / 2 + fee_c((p.bid + p.ask) / 2)
    return p


# ------------------------------------------------------------------------------------------------ statistics
def boot_slope(x, y, day, n_boot: int = 4000, seed: int = 9) -> dict:
    """Least-squares slope with intercept; whole game days resampled; 95% interval."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    k = ~(np.isnan(x) | np.isnan(y))
    x, y, day = x[k], y[k], np.asarray(day)[k]
    d, inv = np.unique(day, return_inverse=True)
    M = np.column_stack([np.bincount(inv, weights=w, minlength=len(d)) for w in (np.ones(len(x)), x, y, x * x, x * y)])
    f = lambda A: (A[..., 4] - A[..., 1] * A[..., 2] / A[..., 0]) / (A[..., 3] - A[..., 1] ** 2 / A[..., 0])
    B = f(M[np.random.default_rng(seed).integers(0, len(d), (n_boot, len(d)))].sum(1))
    lo, hi = np.percentile(B, [2.5, 97.5])
    return dict(slope=float(f(M.sum(0))), lo=float(lo), hi=float(hi), n=int(len(x)), days=len(d))


def boot_mean(v, day, weights=None, alphas=(0.01, 0.025), n_boot: int = 10_000, seed: int = 9) -> dict:
    """Mean of v (over weights), whole days resampled, one-sided bounds at each alpha."""
    v = np.asarray(v, float)
    w = np.ones(len(v)) if weights is None else np.asarray(weights, float)
    d, inv = np.unique(np.asarray(day), return_inverse=True)
    A, N = np.bincount(inv, weights=v, minlength=len(d)), np.bincount(inv, weights=w, minlength=len(d))
    i = np.random.default_rng(seed).integers(0, len(d), (n_boot, len(d)))
    b = A[i].sum(1) / np.maximum(N[i].sum(1), 1e-12)
    out = dict(mean=float(A.sum() / N.sum()), n=int(len(v)), days=len(d), se=float(b.std(ddof=1)))
    for a in alphas:
        out[f"lo{a}"], out[f"hi{a}"] = float(np.quantile(b, a)), float(np.quantile(b, 1 - a))
    return out


def detectable_c(n: int, alpha: float, power: float = 0.8, sd_c: float = 50.0) -> float:
    """Smallest edge in cents per contract that n independent even-money bets show with this power."""
    from scipy.stats import norm
    return float((norm.ppf(1 - alpha) + norm.ppf(power)) * sd_c / math.sqrt(n))


# ------------------------------------------------------------------------------------------------ stage 0
def explore_games() -> tuple[list[Game], list[dict]]:
    evs = [e for e in sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(f"{ROOT_X}/KX*/candles.json")) if EXPLORE[0] <= day_of(e) <= EXPLORE[1]]
    with Pool(4) as pool:
        r = pool.map(load_game, evs, chunksize=4)
    return [g for g in r if isinstance(g, Game)], [g for g in r if isinstance(g, dict)]


def games_until(day: str) -> int:
    """Regular-season games between 2026-12-31 and `day` (exclusive of neither), counted from last season's ESPN calendar."""
    g = pd.read_parquet(f"{DER}/2026_games.parquet")
    return int(((g.date >= "2025-12-31") & (g.date <= str(int(day[:4]) - 1) + day[4:])).sum())


def gate() -> None:
    model = json.load(open(f"{EXP}/model.json"))
    games, bad = explore_games()
    pre = [pretip(g) for g in games]
    n_check = len([d for d in glob.glob(f"{ROOT_K}/KX*") if "2026-12-19" <= (day_of(os.path.basename(d)) or "") <= "2026-12-30"])
    n_late = games_until("2027-02-15")
    out = dict(games=len(games), days=len({g.day for g in games}), excluded=bad, pretip=censored_share([p["status"] for p in pre]), clock_lag_s=clock_lag(games),
               check_games=n_check, games_2026_12_31_to_2027_02_15=n_late, checkpoints={})
    ok = [(g, p["total"]) for g, p in zip(games, pre) if p["status"] == "ok"]
    out["pretip_implied"] = dict(mean=float(np.mean([t for _, t in ok])), sd=float(np.std([t for _, t in ok])))
    for name, s in CHECKPOINTS.items():
        st, cpp, spr, fee, sur, cen = [], [], [], [], [], []
        for g, T in ok:
            i = checkpoint_minute(g, name)
            if i is None:
                st.append("no_minute")
                continue
            im, j = implied_at(g, i), nearest_half(g, i)
            st.append(im["status"])
            k = known(g, g.minutes[i])
            u = float(g.pts[k] - expected_so_far(model, [s], [T])[0])
            sur.append(u)
            cen.append(im["status"] in ("above", "below"))
            if im["status"] == "ok":
                cpp.append(im["cpp"])
            if j is not None:
                b, a = g.q["bid"][j, i], g.q["ask"][j, i]
                spr.append(100 * (a - b))
                fee.append(float(fee_c((a + b) / 2)))
        had = [x for x in st if x != "no_minute"]
        c = censored_share(had)
        sd = float(_interp(model, "sd", [s])[0])
        au, cen = np.abs(np.array(sur)), np.array(cen)
        n_ok = c["ok"]
        row = dict(c, no_minute=st.count("no_minute"), kept=bool(c["censored"] <= 0.25), cents_per_point=float(np.median(cpp)), cents_per_point_theory=100 * 0.39894 / sd,
                   spread_c=float(np.mean(spr)), fee_c=float(np.mean(fee)), cost_c=float(np.mean(spr) / 2 + np.mean(fee)), residual_sd=sd,
                   mean_abs_surprise_censored=float(au[cen].mean()) if cen.any() else None, mean_abs_surprise_not_censored=float(au[~cen].mean()), detectable={})
        for block, n in (("explore", n_ok), ("check", round(n_check * n_ok / len(had))), ("to 2027-02-15", round(n_late * n_ok / len(had))),
                         ("to 2027-02-15, no censoring", n_late)):
            row["detectable"][block] = {"bets": n, **{f"alpha_{a}_c": detectable_c(n, a) for a in (0.02, 0.01)}}
        out["checkpoints"][name] = row
    # what the convergence test can see: spread of the price change only, no link to surprise or gap is read here
    gd = {g.ev: g for g, _ in ok}
    p = pd.DataFrame([r for g, T in ok for r in panel_rows(g, T, model, out["clock_lag_s"])])
    p = add_future(p, gd)
    out["panel"] = dict(minutes=len(p), games=int(p.ev.nunique()), days=int(p.day.nunique()), **{f"status_{k}": int(v) for k, v in p.status.value_counts().items()},
                        censored=float(p.status.isin(["above", "below"]).mean()), cost_c=float(p.cost.mean()))
    from scipy.stats import norm
    for h in (10, 20):
        q = p[p[f"move{h}"].notna() & (p.status == "ok")]
        sign = np.random.default_rng(9).choice([-1, 1], q.ev.nunique())            # random sign per game: the noise a signed test faces
        v = q[f"move{h}"] * q.ev.map(dict(zip(q.ev.unique(), sign)))
        b = boot_mean(v, q.day)
        out["panel"][f"move{h}"] = dict(minutes=len(q), sd_c=float(q[f"move{h}"].std()), detectable_mean_move_c=float((norm.ppf(.98) + norm.ppf(.8)) * b["se"]))
    W.dump(out, f"{RES}/power_gate.json")
    print(json.dumps(out, indent=1))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m runmon.exp009")
    ap.add_argument("cmd", choices=["fit", "gate", "explore", "spare"])
    a = ap.parse_args(argv)
    if a.cmd in ("explore", "spare"):
        from . import exp009_explore as X
        X.explore() if a.cmd == "explore" else X.spare_look()
    else:
        {"fit": fit, "gate": gate}[a.cmd]()


if __name__ == "__main__":
    main()
