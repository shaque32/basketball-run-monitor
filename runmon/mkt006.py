"""Experiment 006, stages 2 and 3: Kalshi games against the frozen win-probability model and lock tables.

Reads raw downloads only. The home market's prints carry both sides: a yes-taker buys the home team at the yes price, a
no-taker buys the away team at one minus it. Every dollar figure is a print scenario, never a live result.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
from dataclasses import dataclass, field
from multiprocessing import Pool

import numpy as np
import pandas as pd
import yaml

from . import wp006 as W
from .backfill import NS, _load_json, _pbp_with_wall, load_raw_game, parse_rfc3339_ns, ticker_date
from .eval.guards import ExperimentAccessLog, SealedTestReused
from .fees import KalshiTakerFee, OrderFeeState

EXP_DIR = "experiments/006"
RES = f"{EXP_DIR}/results"
ROOT = "data/raw/kalshi"
EXPLORE = ("2026-10-20", "2026-12-18")
CONFIRM_FROM = "2026-12-19"
LOOK_CAP = 30
CAP_CONTRACTS = 200
GAP_CONTRACTS = 25
MIN_TRADES = 1000
MIN_PLAYS = 300


# ------------------------------------------------------------------------------------------------ games
@dataclass
class Game:
    ev: str
    day: str
    home: str
    away: str
    home_win: int
    strength: float
    recv: np.ndarray            # receipt second of each play, never decreasing in play order
    per: np.ndarray
    s: np.ndarray
    m: np.ndarray               # home margin
    ball: np.ndarray
    t: np.ndarray               # prints: time ns, yes price pips, centi-contracts, yes-taker flag
    px: np.ndarray
    q: np.ndarray
    yes: np.ndarray
    candles: pd.DataFrame       # end, bid, bid_low, ask, ask_high (home yes, pips)
    settle_ns: int
    notes: dict = field(default_factory=dict)


def day_dirs(lo: str, hi: str, root: str = ROOT) -> list[str]:
    return [os.path.join(root, n) for n in sorted(os.listdir(root)) if n.startswith("KX") and lo <= (ticker_date(n) or "") <= hi]


def kalshi_strengths(hi: str, model: dict, root: str = ROOT) -> dict[str, float]:
    """Expected home margin per game from final scores on strictly earlier dates. Opens no game dated after `hi`."""
    rows = []
    for d in day_dirs("2026-10-01", hi, root):
        ev = os.path.basename(d)
        ld = ((_load_json(f"{d}/live_data.json") or {}).get("live_data") or {}).get("details") or {}
        h, a = ld.get("home_points"), ld.get("away_points")
        fin = ld.get("status") in ("closed", "finished") and isinstance(h, int) and isinstance(a, int)
        rows.append(dict(ev=ev, date=ticker_date(ev), home=ev[-3:], away=ev[-6:-3], margin=(h - a) if fin else 0))
    g = pd.DataFrame(rows)
    sp = model["strength"]
    s, _ = W.strengths(g, sp["k"], sp["carry"], sp["last_season_margin"])
    return dict(zip(g.ev, sp["home_edge"] + sp["slope"] * s))


def _pips(x) -> float:
    try:
        return round(float(x) * 10_000)
    except (TypeError, ValueError):
        return math.nan


def candle_frame(cs: list) -> pd.DataFrame:
    r = [(int(c["end_period_ts"]), _pips((c.get("yes_bid") or {}).get("close_dollars")), _pips((c.get("yes_bid") or {}).get("low_dollars")),
          _pips((c.get("yes_ask") or {}).get("close_dollars")), _pips((c.get("yes_ask") or {}).get("high_dollars"))) for c in cs or []]
    return pd.DataFrame(r, columns=["end", "bid", "bid_low", "ask", "ask_high"]).sort_values("end", ignore_index=True)


def load_game(args) -> Game | dict:
    d, strength = args
    ev = os.path.basename(d)
    raw = load_raw_game(d)
    why = None
    if not raw.mapped:
        why = "no market record"
    elif raw.home_market.get("result") not in ("yes", "no"):
        why = "not settled yes or no"
    elif not raw.trades_files.get(raw.primary_ticker):
        why = "no trades file"
    if why:
        return dict(ev=ev, why=why)
    plays = _pbp_with_wall(raw)
    if len(plays) < MIN_PLAYS:
        return dict(ev=ev, why="short play-by-play")
    tr = [r for r in raw.trades() if not r[4]]
    if len(tr) < MIN_TRADES:
        return dict(ev=ev, why=f"fewer than {MIN_TRADES} prints")
    st = W.to_states([dict(p, desc=p["raw_type"] if p["etype"] != "ft_made" else p["desc"]) for p, _ in plays if p["clock_s"] is not None])
    wall = np.maximum.accumulate(np.array([w for p, w in plays if p["clock_s"] is not None], dtype=np.int64))
    hm = raw.home_market
    fs = raw.final_score()
    return Game(ev, ticker_date(ev), ev[-3:], ev[-6:-3], int(hm["result"] == "yes"), strength, wall, st[:, 0], st[:, 1], st[:, 2], st[:, 3],
                np.array([r[0] for r in tr], dtype=np.int64), np.array([r[1] for r in tr], dtype=np.int64),
                np.array([r[2] for r in tr], dtype=np.int64), np.array([r[3] == "yes" for r in tr]),
                candle_frame(raw.candles.get(raw.primary_ticker, [])), parse_rfc3339_ns(hm.get("settlement_ts") or hm["close_time"]),
                dict(score_matches=bool(fs and fs[0] - fs[1] == st[-1, 2])))


def load_block(lo: str, hi: str, root: str = ROOT, workers: int = 4) -> tuple[list[Game], list[dict], dict]:
    model = json.load(open(f"{EXP_DIR}/model.json"))
    last = min(hi, max(ticker_date(os.path.basename(d)) for d in day_dirs(lo, hi, root)))
    S = kalshi_strengths(last, model, root)
    with Pool(workers) as pool:
        res = pool.map(load_game, [(d, S[os.path.basename(d)]) for d in day_dirs(lo, hi, root)], chunksize=2)
    return [g for g in res if isinstance(g, Game)], [r for r in res if isinstance(r, dict)], model


# ------------------------------------------------------------------------------------------------ fills
def order_cost(px: list[int], q: list[int], grid: int) -> tuple[int, int]:
    """(cash out, net fee) in micro-dollars of one buy order filled in pieces."""
    f, o = KalshiTakerFee(grid_micro=grid), OrderFeeState()
    r = [f.fill(o, "buy", int(p), int(c), 0) for p, c in zip(px, q)]
    return -sum(x.cash_change for x in r), sum(x.net_fee for x in r)


def take(px: np.ndarray, q: np.ndarray, share: float, cap: int) -> np.ndarray:
    """Centi-contracts taken from each print in time order: `share` of it, until `cap` contracts."""
    want = np.floor(q * share + 1e-9).astype(np.int64)
    cum = np.minimum(np.cumsum(want), cap * 100)
    return np.diff(np.concatenate([[0], cum]))


def lock_trigger(g: Game, table: dict, hold_s: int = 20) -> tuple[int, int, int] | None:
    """(trigger second, side +1 home / -1 away, play index at the trigger). The lead must be at or above d*(s) on every
    play received in the hold window, for the same team. Uses only plays received by the trigger second."""
    ok = (g.per >= 4) & (g.m != 0) & (np.abs(g.m) >= W.d_star_vec(table, g.s))
    side = np.sign(g.m).astype(int)
    t0, cur = None, 0
    n = len(ok)
    for i in range(n):
        if t0 is not None and g.recv[i] > t0 + hold_s:
            return int(t0 + hold_s), cur, i - 1
        if ok[i]:
            if t0 is None or side[i] != cur:
                t0, cur = int(g.recv[i]), int(side[i])
        else:
            t0 = None
    return None if t0 is None else (int(t0 + hold_s), cur, n - 1)


def leader_prints(g: Game, side: int, from_ns: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Prints where a taker bought `side` at or below 99c, at or after from_ns: (time, price paid in pips, size)."""
    k = (g.t >= from_ns) & (g.yes if side > 0 else ~g.yes)
    p = g.px[k] if side > 0 else 10_000 - g.px[k]
    ok = p <= 9900
    return g.t[k][ok], p[ok], g.q[k][ok]


def lock_game(g: Game, table: dict, extra_delay_s: float = 0.0, max_px: int = 9900) -> dict:
    row = dict(ev=g.ev, day=g.day, trig=False)
    tr = lock_trigger(g, table)
    if tr is None:
        return row
    T, side, i = tr
    win = (side > 0) == bool(g.home_win)
    t, p, q = leader_prints(g, side, int((T + 5 + extra_delay_s) * NS))
    k = p <= max_px
    t, p, q = t[k], p[k], q[k]
    row.update(trig=True, win=win, side=side, s=float(g.s[i]), period=int(g.per[i]), lead=int(abs(g.m[i])), prints=len(p),
               avail=float(q.sum() / 100), avail_le98=float(q[p <= 9800].sum() / 100), avail_le97=float(q[p <= 9700].sum() / 100),
               vwap=float((p * q).sum() / q.sum() / 100) if len(p) else math.nan,
               span_s=float((t[-1] - t[0]) / NS) if len(t) else 0.0, first_wait_s=float((t[0] / NS - T)) if len(t) else math.nan)
    for name, share in (("con", 0.1), ("opt", 1.0)):
        x = take(p, q, share, CAP_CONTRACTS)
        z = x > 0
        n = x.sum() / 100
        for gname, grid in (("", 100), ("_cent", 10_000)):
            cash, fee = order_cost(p[z], x[z], grid) if z.any() else (0, 0)
            row[f"{name}_net{gname}"] = ((1e6 * n if win else 0) - cash) / 1e6
            row[f"{name}_cost{gname}"] = cash / 1e6
        row[f"{name}_n"] = float(n)
        row[f"{name}_px"] = float((p * x).sum() / x.sum() / 100) if n else math.nan
        row[f"{name}_locksec"] = float((((g.settle_ns - t[z]) / NS) * x[z]).sum() / x.sum()) if n else math.nan
        row[f"{name}_fillsec"] = float((t[z][-1] - t[z][0]) / NS) if n else math.nan
    return row


def passive_game(g: Game, table: dict, bid: int) -> dict:
    """Resting bid on the locked leader from trigger + 5 s. Conservative: filled only by prints strictly below it."""
    row = dict(ev=g.ev, day=g.day, trig=False)
    tr = lock_trigger(g, table)
    if tr is None:
        return row
    T, side, _ = tr
    win = (side > 0) == bool(g.home_win)
    k = (g.t >= (T + 5) * NS) & (~g.yes if side > 0 else g.yes)     # a taker sold the leader
    p = g.px[k] if side > 0 else 10_000 - g.px[k]
    n = min(CAP_CONTRACTS, g.q[k][p < bid].sum() / 100)
    fee = 0.0175 * bid / 1e4 * (1 - bid / 1e4)
    row.update(trig=True, win=win, n=float(n), at_level=float(g.q[k][p == bid].sum() / 100), net=float(n * ((1 if win else 0) - bid / 1e4 - fee)))
    return row


# ------------------------------------------------------------------------------------------------ minutes, gap
def minute_rows(g: Game, model: dict) -> pd.DataFrame:
    """One row per minute close from the first to the last play: the state known then, the model and the quotes."""
    c = g.candles
    c = c[(c.end > g.recv[0]) & (c.end <= g.recv[-1])]
    if not len(c):
        return pd.DataFrame()
    i = np.searchsorted(g.recv, c.end.to_numpy(), side="right") - 1
    nxt = g.candles.set_index("end")
    e2 = c.end.to_numpy() + 60
    r = pd.DataFrame(dict(ev=g.ev, day=g.day, y=g.home_win, end=c.end.to_numpy(), age=c.end.to_numpy() - g.recv[i], per=g.per[i], s=g.s[i],
                          m=g.m[i], ball=g.ball[i], bid=c.bid.to_numpy(), ask=c.ask.to_numpy(),
                          n_ask_high=nxt.ask_high.reindex(e2).to_numpy(), n_bid_low=nxt.bid_low.reindex(e2).to_numpy()))
    r["p"] = W.predict_home(model, r.s, r.m, r.ball, np.full(len(r), g.strength))
    return r


REGIONS = {"q4": lambda r, ask: (r.per >= 4) & (ask >= 9000) & (ask <= 9850),
           "q3": lambda r, ask: (r.per == 3) & (ask >= 9000) & (ask <= 9850),
           "h1_lead15": lambda r, ask: (r.per <= 2) & (r.m.abs() >= 15)}


def gap_trades(rows: pd.DataFrame, region: str, theta_c: float) -> pd.DataFrame:
    """First qualifying minute per game: buy the leader, 25 contracts, at the worse of this close and next high."""
    r = rows[(rows.m != 0) & (rows.age >= 20) & (rows.bid > 0) & (rows.ask < 10_000)]
    hm = r.m > 0
    ask = np.where(hm, r.ask, 10_000 - r.bid)
    p = np.where(hm, r.p, 1 - r.p)
    fee = 0.07 * ask / 1e4 * (1 - ask / 1e4)
    k = REGIONS[region](r, pd.Series(ask, index=r.index)).to_numpy() & (100 * (p - ask / 1e4 - fee) >= theta_c)
    f = r[k].assign(side=np.where(hm, 1, -1)[k], ask_l=ask[k], p_l=p[k]).drop_duplicates("ev", keep="first")
    nx = np.where(f.side > 0, f.n_ask_high, 10_000 - f.n_bid_low)
    f = f.assign(entry=np.where(np.isnan(nx), np.nan, np.maximum(f.ask_l, nx)))
    f["win"] = (f.side > 0) == (f.y == 1)
    f["filled"] = f.entry <= 9900
    net, cent = [], []
    for x in f.itertuples():
        for out, grid in ((net, 100), (cent, 10_000)):
            out.append(((1e6 * GAP_CONTRACTS if x.win else 0) - order_cost([x.entry], [GAP_CONTRACTS * 100], grid)[0]) / 1e6 if x.filled else 0.0)
    f["net"], f["net_cent"] = net, cent
    return f


# ------------------------------------------------------------------------------------------------ statistics
def boot(values: dict[str, float], games: list[Game], alpha: float, seed: int = 6, n_boot: int = 10_000) -> dict:
    """Mean per eligible game (zeros kept), whole days resampled; one-sided bounds at alpha."""
    days = sorted({g.day for g in games})
    pos = {d: i for i, d in enumerate(days)}
    S, N = np.zeros(len(days)), np.zeros(len(days))
    for g in games:
        S[pos[g.day]] += values.get(g.ev, 0.0)
        N[pos[g.day]] += 1
    idx = np.random.default_rng(seed).integers(0, len(days), size=(n_boot, len(days)))
    b = S[idx].sum(1) / N[idx].sum(1)
    # smallest true mean this sample would catch 80% of the time at this alpha
    from scipy.stats import norm
    return dict(mean=float(S.sum() / N.sum()), lo=float(np.quantile(b, alpha)), hi=float(np.quantile(b, 1 - alpha)), alpha=alpha,
                per_day=float(S.sum() / len(days)), days=len(days), games=int(N.sum()),
                detectable=float((norm.ppf(1 - alpha) + norm.ppf(0.8)) * b.std(ddof=1)))


def logit(p):
    p = np.clip(p, 0.002, 0.998)
    return np.log(p / (1 - p))


def _irls(X, y, w, b0=None, it=30):
    b = np.zeros(X.shape[1]) if b0 is None else b0.copy()
    for _ in range(it):
        z = np.clip(X @ b, -30, 30)
        p = 1 / (1 + np.exp(-z))
        h = np.maximum(w * p * (1 - p), 1e-12)
        step = np.linalg.solve((X * h[:, None]).T @ X + 1e-8 * np.eye(X.shape[1]), X.T @ (w * (y - p)))
        b = b + np.clip(step, -5, 5)
        if np.abs(step).max() < 1e-7:
            break
    return b


def encompass(rows: pd.DataFrame, n_boot: int = 1000, seed: int = 6) -> dict:
    r = rows[(rows.bid > 0) & (rows.ask < 10_000) & (rows.ask - rows.bid <= 1000) & (rows.ask >= rows.bid)]
    X = np.column_stack([np.ones(len(r)), logit((r.bid + r.ask).to_numpy() / 2e4), logit(r.p.to_numpy())])
    y = r.y.to_numpy(float)
    days, inv = np.unique(r.day, return_inverse=True)
    b = _irls(X, y, np.ones(len(y)))
    rng = np.random.default_rng(seed)
    B = []
    for _ in range(n_boot):
        w = np.bincount(rng.integers(0, len(days), len(days)), minlength=len(days)).astype(float)
        B.append(_irls(X, y, w[inv], b, 12))
    lo, hi = np.percentile(np.array(B), [2.5, 97.5], axis=0)

    def ll(p):
        return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())

    mid, pm = np.clip((r.bid + r.ask).to_numpy() / 2e4, .002, .998), np.clip(r.p.to_numpy(), .002, .998)
    return dict(minutes=len(r), games=int(r.ev.nunique()), days=len(days), coef_price=float(b[1]), ci_price=[float(lo[1]), float(hi[1])],
                coef_model=float(b[2]), ci_model=[float(lo[2]), float(hi[2])], logloss_price=ll(mid), logloss_model=ll(pm),
                subsumed=bool(lo[2] <= 0 <= hi[2] and b[2] < 0.25))


def price_calibration(rows: pd.DataFrame, seed: int = 6) -> list[dict]:
    r = rows[(rows.bid > 0) & (rows.ask < 10_000) & (rows.ask - rows.bid <= 1000)]
    mid = (r.bid + r.ask) / 2
    fav = np.where(mid >= 5000, mid, 10_000 - mid) / 100
    win = np.where(mid >= 5000, r.y, 1 - r.y)
    days, inv = np.unique(r.day, return_inverse=True)
    idx = np.random.default_rng(seed).integers(0, len(days), size=(4000, len(days)))
    out = []
    for lo, hi in ((80, 90), (90, 95), (95, 97), (97, 98.5), (98.5, 99.6)):
        k = (fav >= lo) & (fav < hi)
        N = np.bincount(inv[k], minlength=len(days))
        D = np.bincount(inv[k], weights=(100 * win - fav)[k], minlength=len(days))
        b = D[idx].sum(1) / np.maximum(N[idx].sum(1), 1)
        out.append(dict(band=f"{lo:g}-{hi:g}c", minutes=int(k.sum()), games=int(r.ev[k].nunique()), win_minus_price_c=float(D.sum() / max(1, N.sum())),
                        ci=[float(x) for x in np.percentile(b, [2.5, 97.5])]))
    return out


def lock_summary(rows: list[dict], games: list[Game], bound: float, alpha: float) -> dict:
    d = pd.DataFrame(rows)
    t = d[d.trig]
    out = dict(games=len(d), days=int(d.day.nunique()), triggers=len(t), lost_triggers=int((~t.win.astype(bool)).sum()),
               with_print=int((t.prints > 0).sum()), share_with_print=float((t.prints > 0).mean()) if len(t) else None,
               median_avail=float(t.avail.median()), median_avail_le98=float(t.avail_le98.median()), median_vwap=float(t.vwap.median()),
               median_span_s=float(t.span_s.median()), median_s_left=float(t.s.median()), median_lead=float(t.lead.median()), loss_bound=bound,
               loss_rate_upper95=W.cp_upper(int((~t.win.astype(bool)).sum()), len(t)))
    for c in ("con", "opt"):
        f = t[t[f"{c}_n"] > 0]
        s = boot(dict(zip(t.ev, t[f"{c}_net"])), games, alpha)
        st = boot(dict(zip(t.ev, t[f"{c}_net"] - bound * t[f"{c}_n"])), games, alpha)
        cost = float(f[f"{c}_cost"].sum())
        out[c] = dict(net=s, stressed=st, net_cent_grid=float(t[f"{c}_net_cent"].sum() / len(d)), fills=len(f), full_fills=int((f[f"{c}_n"] >= CAP_CONTRACTS).sum()),
                      contracts=float(f[f"{c}_n"].sum()), mean_price_c=float((f[f"{c}_px"] * f[f"{c}_n"]).sum() / f[f"{c}_n"].sum()) if len(f) else None,
                      total_net=float(f[f"{c}_net"].sum()), total_cost=cost, return_on_cost=float(f[f"{c}_net"].sum() / cost) if cost else None,
                      median_lock_s=float(f[f"{c}_locksec"].median()) if len(f) else None, median_fill_s=float(f[f"{c}_fillsec"].median()) if len(f) else None,
                      lost_fills=int((~f.win.astype(bool)).sum()), max_day_cost=float(f.groupby("day")[f"{c}_cost"].sum().max()) if len(f) else 0.0,
                      break_even_loss_rate=(float((f.loc[f.win.astype(bool), f"{c}_net"]).sum() / f.loc[f.win.astype(bool), f"{c}_n"].sum()) if f.win.any() else None))
    out["losses"] = t[~t.win.astype(bool)][["ev", "period", "s", "lead", "vwap", "con_n", "con_net", "opt_net"]].to_dict("records")
    return out


def history_view(rows: list[dict], games: list[Game], replay: dict, bound: float, alpha: float, seed: int = 6, n_boot: int = 10_000) -> dict:
    """The same fills with the loss rate taken from ESPN history instead of the few losses a short sample can show.

    A leader who loses always trades down through 99c, so a losing game is always filled in full, while many winning
    games offer nothing. The expected cost of losses is therefore loss rate x triggers x 200 contracts, not loss rate x
    contracts filled. Interval: game days resampled for the fills, a beta draw for the historical loss rate."""
    d = pd.DataFrame(rows)
    d["w"] = 0.0
    k = d.trig
    win = d.loc[k, "win"].astype(bool)
    d.loc[k, "w"] = d.loc[k, "con_net"] + np.where(win, 0.0, d.loc[k, "con_n"])      # what the fills would earn if the leader won
    lost, fired = replay["lost"], replay["fired"]
    days, inv = np.unique(d.day, return_inverse=True)
    A = np.column_stack([np.bincount(inv, weights=v, minlength=len(days)) for v in (d.w, k.astype(float), np.ones(len(d)))])
    rng = np.random.default_rng(seed)
    S = A[rng.integers(0, len(days), size=(n_boot, len(days)))].sum(1)
    r = rng.beta(lost + 0.5, fired - lost + 0.5, n_boot)
    b = (S[:, 0] - r * CAP_CONTRACTS * S[:, 1]) / S[:, 2]
    n, trig = len(d), float(k.mean())
    from scipy.stats import norm
    sd = CAP_CONTRACTS * math.sqrt(lost / fired * trig)
    return dict(net_if_no_losses=float(d.w.mean()), history_loss_rate=lost / fired, history_games=fired, expected_losses=lost / fired * int(k.sum()),
                chance_of_no_loss=float((1 - lost / fired) ** int(k.sum())), mean=float(d.w.mean() - lost / fired * CAP_CONTRACTS * trig),
                lo=float(np.quantile(b, alpha)), hi=float(np.quantile(b, 1 - alpha)), alpha=alpha,
                stressed_mean=float(d.w.mean() - bound * CAP_CONTRACTS * trig),
                detectable_from_outcomes=float((norm.ppf(1 - alpha) + norm.ppf(0.8)) * sd / math.sqrt(n)),
                games_to_detect_hurdle=int(((norm.ppf(1 - alpha) + norm.ppf(0.8)) * sd / 0.25) ** 2))


def gap_summary(f: pd.DataFrame, games: list[Game], alpha: float) -> dict:
    x = f[f.filled]
    return dict(signals=len(f), filled=len(x), no_fill=int((~f.filled).sum()), wins=int(x.win.sum()), signal_days=int(f.day.nunique()),
                mean_entry_c=float(x.entry.mean() / 100) if len(x) else None, mean_model_c=float(100 * x.p_l.mean()) if len(x) else None,
                net=boot(dict(zip(f.ev, f.net)), games, alpha), net_cent_grid=float(f.net_cent.sum() / len(games)), total_net=float(f.net.sum()),
                losses=x[~x.win.astype(bool)][["ev", "per", "s", "m", "p_l", "entry", "net"]].to_dict("records"))


# ------------------------------------------------------------------------------------------------ explore
class Looks:
    def __init__(self, path: str, cap: int = LOOK_CAP, start: int = 0):
        self.path, self.cap, self.n = path, cap, start
        if start:
            return
        with open(path, "a") as f:
            f.write("# Experiment 006 exploration log\n\nKalshi games 2026-10-20 to 2026-12-18. At most 30 looks. Money is dollars per eligible game "
                    "unless stated; print scenario, never a live result.\n\n| # | Look | Result |\n|---|---|---|\n")

    def add(self, name: str, result: str) -> None:
        self.n += 1
        if self.n > self.cap:
            raise RuntimeError("look cap reached")
        with open(self.path, "a") as f:
            f.write(f"| {self.n} | {name} | {result} |\n")
        print(self.n, name, "|", result, flush=True)


def _b(b: dict) -> str:
    return f"{b['mean']:+.3f} [{b['lo']:+.3f}, {b['hi']:+.3f}]"


def lock_text(s: dict) -> str:
    c, o = s["con"], s["opt"]
    return (f"{s['triggers']} triggers in {s['games']} games, {s['days']} days, {s['lost_triggers']} lost; {s['with_print']} with a print at 99c or less; "
            f"conservative {_b(c['net'])}, stressed {_b(c['stressed'])}, {c['fills']} fills, {c['contracts']:.0f} contracts at {c['mean_price_c'] or 0:.2f}c, "
            f"{c['lost_fills']} lost fills; optimistic {_b(o['net'])}, {o['fills']} fills")


def history_look(games: list[Game], tabs: dict, out: dict, L: Looks) -> None:
    out["history_view"], txt = {}, []
    for k, tab, mx in (("0.2", "0.2", 9900), ("0.5", "0.5", 9900), ("1.0", "1.0", 9900), ("1.0_max98", "1.0", 9800)):
        t = tabs[tab]
        h = history_view([lock_game(g, t, max_px=mx) for g in games], games, t["replay"]["fit_and_holdout"], t["stress_loss_bound"], 0.02)
        out["history_view"][k] = h
        txt.append(f"{k}: {_b(h)}, stressed {h['stressed_mean']:+.3f}, {h['expected_losses']:.1f} losses expected, 0 seen")
    L.add("LOCK with the loss rate from ESPN history charged to every trigger", "; ".join(txt))


def explore() -> None:
    log = f"{EXP_DIR}/exploration_log.md"
    if os.path.exists(log):
        raise SystemExit("exploration already run; looks are not repeated")
    games, bad, model = load_block(*EXPLORE)
    tabs = json.load(open(f"{EXP_DIR}/lock_table.json"))["tables"]
    L = Looks(log)
    out = dict(games=len(games), days=len({g.day for g in games}), first=min(g.day for g in games), last=max(g.day for g in games),
               excluded=pd.Series([b["why"] for b in bad]).value_counts().to_dict() if bad else {},
               score_mismatch=int(sum(not g.notes["score_matches"] for g in games)))
    rows = pd.concat([minute_rows(g, model) for g in games], ignore_index=True)
    enc = {}
    for name, r in (("all minutes", rows), ("fourth quarter and overtime", rows[rows.per >= 4])):
        enc[name] = e = encompass(r)
        L.add(f"Encompassing, {name}", f"model {e['coef_model']:+.3f} [{e['ci_model'][0]:+.3f}, {e['ci_model'][1]:+.3f}], price {e['coef_price']:+.3f} "
              f"[{e['ci_price'][0]:+.3f}, {e['ci_price'][1]:+.3f}]; log loss price {e['logloss_price']:.4f}, model {e['logloss_model']:.4f}; {e['minutes']} minutes, {e['games']} games")
    out["encompassing"] = enc
    out["price_calibration"] = pc = price_calibration(rows)
    L.add("Favourite win rate minus price, by price", "; ".join(f"{c['band']}: {c['win_minus_price_c']:+.2f}c [{c['ci'][0]:+.2f}, {c['ci'][1]:+.2f}] ({c['games']} games)" for c in pc))
    out["lock"], frames = {}, {}
    for k in tabs:
        rr = [lock_game(g, tabs[k]) for g in games]
        frames[k] = rr
        out["lock"][k] = s = lock_summary(rr, games, tabs[k]["stress_loss_bound"], 0.02)
        L.add(f"LOCK, {k}% table", lock_text(s))
    for k in ("0.2", "1.0"):
        rr = [lock_game(g, tabs[k], extra_delay_s=30) for g in games]
        out["lock"][k + "_delay30"] = s = lock_summary(rr, games, tabs[k]["stress_loss_bound"], 0.02)
        L.add(f"LOCK, {k}% table, 30 s later", lock_text(s))
    rr = [lock_game(g, tabs["1.0"], max_px=9800) for g in games]
    out["lock"]["1.0_max98"] = s = lock_summary(rr, games, tabs["1.0"]["stress_loss_bound"], 0.02)
    L.add("LOCK, 1.0% table, pay at most 98c", lock_text(s))
    out["gap"] = {}
    for reg in REGIONS:
        for th in (1.0, 1.5, 2.0):
            f = gap_trades(rows, reg, th)
            out["gap"][f"{reg}_{th}"] = s = gap_summary(f, games, 0.02)
            L.add(f"GAP, {reg}, at least {th}c", f"{s['signals']} signals, {s['filled']} filled, {s['wins']} won, mean entry {s['mean_entry_c'] or 0:.2f}c, model {s['mean_model_c'] or 0:.2f}c; {_b(s['net'])}")
    out["passive"] = {}
    for bid in (9900, 9800):
        d = pd.DataFrame([passive_game(g, tabs["0.2"], bid) for g in games])
        t = d[d.trig]
        b = boot(dict(zip(t.ev, t.net)), games, 0.02)
        out["passive"][str(bid)] = dict(triggers=len(t), filled=int((t.n > 0).sum()), contracts=float(t.n.sum()), median_at_level=float(t.at_level.median()), net=b,
                                        lost_fills=int(((t.n > 0) & ~t.win.astype(bool)).sum()))
        L.add(f"Passive bid at {bid // 100}c, 0.2% table", f"{(t.n > 0).sum()} of {len(t)} triggers filled strictly through, {t.n.sum():.0f} contracts; {_b(b)}; median volume printed exactly at the bid {t.at_level.median():.0f}")
    history_look(games, tabs, out, L)
    out["looks"] = L.n
    W.dump(out, f"{RES}/explore.json")
    pd.DataFrame([dict(r, table=k) for k in frames for r in frames[k]]).to_csv("data/derived/exp006/lock_explore.csv", index=False)
    rows.to_parquet("data/derived/exp006/minutes_explore.parquet", index=False)


# ------------------------------------------------------------------------------------------------ freeze, confirm
def load_config() -> dict:
    with open(f"{EXP_DIR}/config.yaml") as f:
        return yaml.safe_load(f)


def config_hash() -> str:
    """One hash over the frozen rule, the model, the tables and the code that evaluates them."""
    return W.hashlib.sha256("".join(W.sha(p) for p in (f"{EXP_DIR}/config.yaml", f"{EXP_DIR}/model.json", f"{EXP_DIR}/lock_table.json",
                                                      "runmon/mkt006.py", "runmon/wp006.py")).encode()).hexdigest()[:16]


def qualifies(kind: str, s: dict, enc: dict) -> tuple[bool, str]:
    """The explore gate of the protocol for one candidate summary."""
    b = s["con"]["net"] if kind == "lock" else s["net"]
    if b["days"] < 25:
        return False, f"only {b['days']} game days"
    if not (b["mean"] > 0 and b["lo"] > 0):
        return False, "lower bound not above zero"
    if kind == "gap" and enc["coef_model"] <= 0:
        return False, "model coefficient not positive"
    return True, "ok"


def freeze() -> None:
    cfg, ex = load_config(), json.load(open(f"{RES}/explore.json"))
    for c in cfg["candidates"] or []:
        s = ex["lock"][c["table"]] if c["kind"] == "lock" else ex["gap"][f"{c['region']}_{float(c['theta_c'])}"]
        ok, why = qualifies(c["kind"], s, ex["encompassing"]["all minutes"])
        if not ok:
            raise SystemExit(f"candidate {c['id']} does not qualify: {why}")
    if len(cfg["candidates"] or []) > 2:
        raise SystemExit("at most two candidates")
    W.dump(dict(config_hash=config_hash(), frozen_at=dt.datetime.now(dt.timezone.utc).isoformat(), candidates=[c["id"] for c in cfg["candidates"] or []]),
           f"{RES}/freeze.json")
    print(open(f"{RES}/freeze.json").read())


def verdict(b: dict, stressed_mean: float, hurdle: float, cfg: dict) -> str:
    v = cfg["verdict"]
    enough = b["days"] >= v["min_days"] and b["games"] >= v["min_games"]
    if enough and b["mean"] >= hurdle and b["lo"] > 0 and stressed_mean > 0:
        return "holds on unseen data (print scenario)"
    if enough and (b["mean"] <= 0 or b["hi"] < hurdle):
        return "fails"
    return "inconclusive, keep accruing"


def open_confirm(look: int, cfg: dict, log: ExperimentAccessLog, n_days: int, n_games: int) -> str:
    """Refuse a repeat, an unplanned look, or an accrual look before its planned sample. Returns the access id."""
    if look == 0:
        eid = "006-confirm"
    else:
        plan = {a["look"]: a for a in cfg.get("accrual_looks") or []}
        if look not in plan:
            raise SystemExit(f"accrual look {look} was not planned in config.yaml")
        if not log.sealed_accesses("006-confirm"):
            raise SystemExit("the first confirm run comes before any accrual look")
        if n_days < plan[look]["min_days"] or n_games < plan[look]["min_games"]:
            raise SystemExit(f"accrual look {look} needs {plan[look]['min_days']} game days and {plan[look]['min_games']} games on disk")
        eid = f"006-confirm-accrual-{look}"
    log.require_first_access(eid, config_hash())
    return eid


def confirm(look: int = 0) -> None:
    cfg = load_config()
    fz = json.load(open(f"{RES}/freeze.json"))
    if fz["config_hash"] != config_hash():
        raise SystemExit("config, model, tables or code changed since the freeze")
    dirs = day_dirs(CONFIRM_FROM, "2099-12-31")
    dirs = [d for d in dirs if glob.glob(f"{d}/trades_*.csv")]
    log = ExperimentAccessLog(f"{EXP_DIR}/access_log.jsonl")
    eid = open_confirm(look, cfg, log, len({ticker_date(os.path.basename(d)) for d in dirs}), len(dirs))
    log.record(eid, config_hash(), f"{len(dirs)} game folders with prints on disk", "runmon.exp006")
    games, bad, model = load_block(CONFIRM_FROM, "2099-12-31")
    tabs = json.load(open(f"{EXP_DIR}/lock_table.json"))["tables"]
    rows = pd.concat([minute_rows(g, model) for g in games], ignore_index=True)
    out = dict(access_id=eid, config_hash=config_hash(), games=len(games), days=len({g.day for g in games}), first=min(g.day for g in games),
               last=max(g.day for g in games), excluded=pd.Series([b["why"] for b in bad]).value_counts().to_dict() if bad else {},
               score_mismatch=int(sum(not g.notes["score_matches"] for g in games)), candidates={}, descriptive={})
    for c in cfg["candidates"] or []:
        alpha = c["alpha_look"][look]
        if c["kind"] == "lock":
            s = lock_summary([lock_game(g, tabs[c["table"]]) for g in games], games, tabs[c["table"]]["stress_loss_bound"], alpha)
            t = tabs[c["table"]]
            s["history_view"] = h = history_view([lock_game(g, t) for g in games], games, t["replay"]["fit_and_holdout"], t["stress_loss_bound"], alpha)
            b, stressed = s["con"]["net"], min(s["con"]["stressed"]["mean"], h["stressed_mean"])
        else:
            s = gap_summary(gap_trades(rows, c["region"], c["theta_c"]), games, alpha)
            b = s["net"]
            stressed = b["mean"]
        s["verdict"] = verdict(b, stressed, c["hurdle"], cfg)
        out["candidates"][c["id"]] = s
    for k in tabs:
        out["descriptive"][f"lock_{k}"] = lock_summary([lock_game(g, tabs[k]) for g in games], games, tabs[k]["stress_loss_bound"], 0.02)
    out["encompassing"] = {"all minutes": encompass(rows), "fourth quarter and overtime": encompass(rows[rows.per >= 4])}
    W.dump(out, f"{RES}/confirm.json" if look == 0 else f"{RES}/confirm_accrual_{look}.json")
    print(json.dumps(out, indent=1, default=float))
