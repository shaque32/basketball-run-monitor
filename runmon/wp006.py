"""Experiment 006, stage 1: game states from play-by-play, a win-probability model for the leader, the lock table and
the Bill James rule. ESPN only here; `ball_after` and `state_of` are shared with the Kalshi feed (runmon/mkt006.py).

Time `s` is regulation seconds remaining in periods 1-4 and period seconds remaining in overtime.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from multiprocessing import Pool

import numpy as np
import pandas as pd

RAW = "data/raw/espn_sdv"
DERIVED = "data/derived/exp006"
KNOTS = [0, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 330, 450, 600, 720, 960, 1200, 1440, 1800, 2160, 2520, 2880]
ABBR = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"}
OTHER = {"home": "away", "away": "home"}


# ------------------------------------------------------------------------------------------------ states
def ball_after(etype: str, team: str | None, prev: int, desc: str = "") -> int:
    """Who has the ball after a play: +1 home, -1 away, 0 unknown. Uses this play and the previous answer only."""
    if etype in ("start_period", "end_period"):
        return 0
    if team not in OTHER:
        return prev
    own, opp = (1, -1) if team == "home" else (-1, 1)
    if etype == "ft_made" and "echnical" in desc:
        return prev
    if etype in ("made2", "made3", "ft_made", "turnover", "foul_offensive", "foul_shooting", "foul_personal", "foul_flagrant"):
        return opp
    if etype in ("miss2", "miss3", "ft_miss", "rebound"):
        return own
    return prev


def seconds_left(period: int, clock_s: float) -> float:
    return (4 - period) * 720 + clock_s if period <= 4 else clock_s


def to_states(events: list[dict]) -> np.ndarray:
    """(period, s, home margin, ball) after every play, in play order."""
    out, ball, per = [], 0, None
    for e in events:
        if e["period"] != per:
            per, ball = e["period"], 0
        ball = ball_after(e["etype"], e["team"], ball, e.get("desc") or "")
        c = e["clock_s"]
        if c is None or c != c:
            continue
        out.append((per, seconds_left(per, c), e["home_pts"] - e["away_pts"], ball))
    return np.array(out, dtype=np.float32).reshape(-1, 4)


def _game(args):
    from .lineups.espn import game_events
    g, fin = args
    r = g.iloc[0]
    hid, aid = int(r.home_team_id), int(r.away_team_id)
    ev = game_events(g, hid, aid)
    if not ev:
        return None
    ok = fin is not None and ev[-1]["home_pts"] == fin.get(hid) and ev[-1]["away_pts"] == fin.get(aid)
    st = to_states(ev)
    return dict(game_id=int(r.game_id), date=str(r.game_date)[:10], home=r.home_team_abbrev, away=r.away_team_abbrev,
                ok=bool(ok), margin=(fin or {}).get(hid, 0) - (fin or {}).get(aid, 0), n=len(ev),
                last_period=int(st[-1, 0]) if len(st) else 0), st


def build_season(season: int, workers: int = 4) -> tuple[pd.DataFrame, pd.DataFrame]:
    from .lineups.espn import load_season
    d = os.path.join(DERIVED, f"{season}_games.parquet")
    if os.path.exists(d):
        return pd.read_parquet(d), pd.read_parquet(d.replace("_games", "_states"))
    p, b = load_season(f"{RAW}/play_by_play_{season}.parquet", f"{RAW}/player_box_{season}.parquet")
    p = p[p.season_type == 2]
    b = b[b.season_type == 2]
    b = b.drop_duplicates(["game_id", "team_id"])
    fin: dict = {}
    for r in b.itertuples(index=False):
        if r.team_score == r.team_score:
            fin.setdefault(int(r.game_id), {})[int(r.team_id)] = int(r.team_score)
    with Pool(workers) as pool:
        res = [r for r in pool.imap(_game, [(g, fin.get(int(k))) for k, g in p.groupby("game_id")], chunksize=16) if r]
    games = pd.DataFrame([r[0] for r in res])
    games["season"] = season
    parts = []
    for meta, st in res:
        if meta["ok"]:
            x = pd.DataFrame(st, columns=["period", "s", "m", "ball"])
            x.insert(0, "game_id", meta["game_id"])
            parts.append(x)
    states = pd.concat(parts, ignore_index=True)
    os.makedirs(DERIVED, exist_ok=True)
    states.to_parquet(d.replace("_games", "_states"), index=False)
    games.to_parquet(d, index=False)
    return games, states


# ------------------------------------------------------------------------------------------------ strength
def strengths(games: pd.DataFrame, k: float, carry: float, prev: dict | None = None) -> tuple[pd.Series, dict]:
    """Expected home margin before the home edge, from strictly earlier dates of this season and last season's final
    margin per game (prev). Returns (value per row, this season's margin per game by team)."""
    prev = prev or {}
    tot: dict = {}
    n: dict = {}
    out = pd.Series(0.0, index=games.index)

    def rate(t):
        return (tot.get(t, 0.0) + k * carry * prev.get(t, 0.0)) / (n.get(t, 0) + k)

    for _, day in games.sort_values("date").groupby("date"):
        for r in day.itertuples():
            out[r.Index] = rate(r.home) - rate(r.away)
        for r in day.itertuples():
            if r.margin:
                for t, m in ((r.home, r.margin), (r.away, -r.margin)):
                    tot[t] = tot.get(t, 0.0) + m
                    n[t] = n.get(t, 0) + 1
    return out, {t: tot[t] / n[t] for t in tot}


# ------------------------------------------------------------------------------------------------ model
def sample_states(states: pd.DataFrame, grid: np.ndarray, ot: bool) -> pd.DataFrame:
    """One row per game and grid time: the state after the last play at or before that moment (never a later play)."""
    x = states[(states.period > 4) if ot else (states.period <= 4)]
    if ot:
        x = x.assign(gid=x.game_id * 10 + (x.period - 4).astype(int))
    else:
        x = x.assign(gid=x.game_id)
    out = []
    for gid, g in x.groupby("gid", sort=False):
        s = g.s.to_numpy()
        # -s is non-decreasing in play order; last play with s >= t
        i = np.searchsorted(-s, -grid, side="right") - 1
        k = i >= 0
        out.append(np.column_stack([np.full(k.sum(), g.game_id.iloc[0]), grid[k], g.m.to_numpy()[i[k]], g.ball.to_numpy()[i[k]]]))
    d = pd.DataFrame(np.concatenate(out), columns=["game_id", "s", "m", "ball"])
    d["game_id"] = d.game_id.astype(np.int64)
    d["ot"] = ot
    return d


def _design(s, m, ball, strength):
    # scales keep the ridge penalty comparable across knots
    sd = 0.45 * np.sqrt(np.asarray(s, float) + 8.0)
    x = np.asarray(m, float) / sd
    return np.column_stack([x, x * np.abs(x), np.asarray(ball, float) / sd, np.asarray(strength, float) * np.asarray(s, float) / 2880.0 / sd])


def fit_model(rows: pd.DataFrame, ridge: float = 1e-3) -> dict:
    """rows: s, m, ball, strength (home expected margin incl. home edge), y (home won), w. Local logistic fits."""
    from scipy.optimize import minimize
    from scipy.special import expit, log_expit
    coefs = []
    s_all = rows.s.to_numpy()
    for i, k in enumerate(KNOTS):
        lo = KNOTS[i - 1] if i else 0
        hi = KNOTS[i + 1] if i + 1 < len(KNOTS) else k
        d = np.where(s_all <= k, (k - s_all) / max(k - lo, 1), (s_all - k) / max(hi - k, 1))
        sel = d < 0.999
        r = rows[sel]
        w = (1 - d[sel]) * r.w.to_numpy()
        X = _design(r.s, r.m, r.ball, r.strength)
        sgn = np.where(r.y.to_numpy() > 0, 1.0, -1.0)
        W = w.sum()

        def f(b):
            z = X @ b * sgn
            return -(w * log_expit(z)).sum() / W + ridge * (b @ b) / 2, -(X.T @ (w * sgn * expit(-z))) / W + ridge * b

        b = minimize(f, np.array([1.0, 0.0, 0.5, 0.5]), jac=True,  # L-BFGS-B, the default with bounds
                     bounds=[(0.01, None), (0.0, None), (None, None), (0.0, None)]).x
        coefs.append([float(round(v, 6)) for v in b])
    return {"knots": KNOTS, "coef": coefs, "terms": ["m/sd", "m|m|/sd^2", "ball/sd", "strength*s/2880/sd"],
            "sd": "0.45*sqrt(s+8)", "clip": 0.9998}


def predict_home(model: dict, s, m, ball, strength) -> np.ndarray:
    s = np.clip(np.asarray(s, float), 0, 2880)
    K, C = np.sqrt(np.array(model["knots"], float)), np.array(model["coef"])
    b = np.column_stack([np.interp(np.sqrt(s), K, C[:, j]) for j in range(4)])
    z = (b * _design(s, m, ball, strength)).sum(axis=1)
    p = 1 / (1 + np.exp(-np.clip(z, -40, 40)))
    return np.clip(p, 1 - model["clip"], model["clip"])


# ------------------------------------------------------------------------------------------------ lock table
def cp_upper(k: int, n: int, conf: float = 0.95) -> float:
    from scipy.stats import beta
    return 1.0 if n == 0 or k >= n else float(beta.ppf(conf, k + 1, n - k))


def cp_two(k: int, n: int) -> tuple[float, float]:
    from scipy.stats import beta
    return (0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1)), 1.0 if k >= n else float(beta.ppf(0.975, k + 1, n - k)))


def lock_table(q: pd.DataFrame, level: float, bucket: int = 30, margin: int = 60, smax: int = 720, max_lead: int = 45) -> dict:
    """q: one row per game and s (grid of `bucket`): lead (>0) and lost (0/1). d*(bucket upper edge) from states at
    edge + margin; every larger lead threshold must meet the level too; then non-decreasing in s."""
    edges = list(range(0, smax + 1, bucket))
    d, info, run = [], [], 1
    for e in edges:
        x = q[q.s == e + margin]
        lead, lost = x.lead.to_numpy(), x.lost.to_numpy()
        best = max_lead + 1
        for t in range(max_lead, 0, -1):
            k = lead >= t
            if k.sum() == 0 or cp_upper(int(lost[k].sum()), int(k.sum())) > level:
                if best <= max_lead or k.sum() >= math.log(0.05) / math.log(1 - level):
                    break                      # enough games, bound too high: smaller leads cannot qualify
                continue                       # too few games this far out: keep going down
            best = t
        run = max(run, best)
        k = lead >= run
        d.append(int(run))
        info.append({"s": e, "d": int(run), "games": int(k.sum()), "lost": int(lost[k].sum()), "upper95": round(cp_upper(int(lost[k].sum()), int(k.sum())), 6)})
    return {"level": level, "bucket_s": bucket, "margin_s": margin, "edges": edges, "d": d, "detail": info}


def d_star(table: dict, s: float) -> float:
    """Smallest safe lead with s seconds left (harder edge of the bucket); infinity before the fourth quarter."""
    i = int(math.ceil(max(0.0, float(s)) / table["bucket_s"] - 1e-9))
    return table["d"][i] if i < len(table["d"]) else math.inf


def d_star_vec(table: dict, s: np.ndarray) -> np.ndarray:
    i = np.ceil(np.maximum(0, s) / table["bucket_s"] - 1e-9).astype(int)
    d = np.append(np.array(table["d"], float), np.inf)
    return d[np.minimum(i, len(d) - 1)]


def replay(states: pd.DataFrame, fires: np.ndarray, margin: pd.Series) -> pd.DataFrame:
    """First play at which `fires` is true, per game: s, period, lead at that play, and whether that leader lost."""
    f = states[fires].drop_duplicates("game_id", keep="first").copy()
    fm = f.game_id.map(margin).to_numpy()
    f["lost"] = np.sign(f.m.to_numpy()) != np.sign(fm)
    return f


def james_fires(st: pd.DataFrame) -> np.ndarray:
    lead = st.m.abs().to_numpy()
    has = np.sign(st.m.to_numpy()) * st.ball.to_numpy()
    v = np.maximum(0.0, lead - 3 + 0.5 * has)
    return (v * v > st.s.to_numpy()) & (lead > 0)


def sha(path: str) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def dump(obj, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True, default=float)
        f.write("\n")
