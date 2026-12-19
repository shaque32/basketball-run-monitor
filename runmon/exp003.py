"""Experiment 003: does the owner's live read (a tap while watching) forecast the next eight possessions beyond
context, has the price already absorbed it, and how big must a read be to pay? See experiments/003/protocol.md.

  python -m runmon.exp003 freeze-context   fit and store the frozen context forecast (games 2026-10-20..12-18) and
                                           the hurdle surface (exploration games 2026-10-20..11-30). Refuses to
                                           overwrite a frozen file
  python -m runmon.exp003 pilot            PILOT summary on data/live: taps per game, D per session, prompt skip
                                           rate, SD of s on PILOT taps only, exclusions with reasons. Never computes
                                           s for a CONFIRM tap
  python -m runmon.exp003 status           counts only (no outcome is read): counted taps, next look, looks done
  python -m runmon.exp003 look             the next group-sequential look, once (access log refuses a repeat)
  python -m runmon.exp003 distill          exploratory distillation, opens at 300 directional taps

Read-only: this reads local logs written by the recorder. No network, no orders, no keys. Synthetic and fixture
logs never enter a look (tests pass allow_synthetic explicitly).
"""
from __future__ import annotations

import datetime as dt
import glob
import hashlib
import json
import math
import os
import sys
from dataclasses import dataclass, field

import numpy as np

from .core import NS, read_log
from .possession import close_final, effective_events, reduce_possessions

EXP_DIR = "experiments/003"
LIVE_DIR = "data/live"
TRAIN_BLOCK = ("2026-10-20", "2026-12-18")
HURDLE_BLOCK = ("2026-10-20", "2026-11-30")
BB_CTX = ["a_pre_logit", "a_margin", "a_next_off", "a_fresh_off", "sec_frac", "a_bonus_diff", "x_m8", "pre_x_time",
          "margin_x_time"]
RUN_STATE = ["x_run", "x_m4", "x_m12"]
START_SRC = ["x_src_steal", "x_src_deadtov", "x_src_dreb", "x_src_score"]
CTX_COLS = BB_CTX + RUN_STATE + START_SRC
RIDGE_ALPHA = 10.0
BANDS = [(500, 2000, "5-20"), (2000, 3500, "20-35"), (3500, 6500, "35-65"), (6500, 8000, "65-80"), (8000, 9500, "80-95")]
REASON_TAGS = ("weak-side corner open", "no creator on floor", "better looks than the score")
MADE_FG = ("made2", "made3")
WINDOW = 8


class LookRefused(Exception):
    pass


# ============================================================================================ config and frozen files
def load_cfg(exp_dir: str = EXP_DIR) -> tuple[dict, str]:
    import yaml

    raw = open(os.path.join(exp_dir, "config.yaml"), "rb").read()
    return yaml.safe_load(raw), hashlib.sha256(raw).hexdigest()[:16]


def _sha(path: str) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


def load_spec(exp_dir: str = EXP_DIR) -> dict:
    return json.load(open(os.path.join(exp_dir, "models", "context_m8.json")))


_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_tables() -> dict:
    """The frozen 002 shot-bucket and start-value tables (needed by feat002.decision_features)."""
    return json.load(open(os.path.join(_ROOT, "experiments", "002", "tables.json")))


def derive_ctx(f: dict) -> dict:
    """The derived context columns of explore002.derive, for one row."""
    out = dict(f)
    sr = f.get("a_sec_rem")
    sec = None if sr is None else min(max(float(sr), 0.0), 2880.0) / 2880.0
    out["sec_frac"] = sec
    pl, mg = f.get("a_pre_logit"), f.get("a_margin")
    out["pre_x_time"] = None if pl is None or sec is None else pl * sec
    out["margin_x_time"] = None if mg is None or sec is None else mg * sec
    return out


def predict_context(spec: dict, f: dict) -> float:
    """Frozen ridge forecast of the home-minus-away margin over the next eight fresh possessions."""
    x = []
    for col, mu, sd in zip(spec["columns"], spec["mu"], spec["sd"]):
        v = f.get(col)
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = math.nan
        z = (v - mu) / sd
        x.append(z if math.isfinite(z) else 0.0)
    b = spec["coef"]
    return float(b[0] + sum(bi * xi for bi, xi in zip(b[1:], x)))


def freeze_context(exp_dir: str = EXP_DIR, force: bool = False) -> dict:
    """Fit ridge(context + run state + start source) on y2_m8 over 2026-10-20..12-18 and store it; write the hurdle
    surface from the exploration block. Never overwrites a frozen file unless force (a new id is then required)."""
    import pandas as pd

    from . import exp002 as X
    from . import explore002 as E

    mpath = os.path.join(exp_dir, "models", "context_m8.json")
    hpath = os.path.join(exp_dir, "hurdles.json")
    if not force and (os.path.exists(mpath) or os.path.exists(hpath)):
        raise LookRefused(f"{mpath} or {hpath} already frozen; a change needs a new experiment id")
    parts = []
    for b in ("explore", "check"):
        p = X.dataset_path(b)
        parts.append(E.derive(pd.read_parquet(p)).assign(_src=os.path.basename(p)))
    df = pd.concat(parts, ignore_index=True)
    df = df[(df.date >= TRAIN_BLOCK[0]) & (df.date <= TRAIN_BLOCK[1]) & df.eligible_basketball]
    df = df[np.isfinite(df.y2_m8.to_numpy(float))]
    Xm, mu, sd = E._design(df, CTX_COLS)
    y = df.y2_m8.to_numpy(float)
    coef = E._ridge(Xm, y, RIDGE_ALPHA)
    resid = y - Xm @ coef
    spec = {"experiment": "003", "target": "y2_m8 (label C, next eight fresh possessions, home minus away)",
            "columns": CTX_COLS, "mu": [float(v) for v in mu], "sd": [float(v) for v in sd],
            "coef": [float(v) for v in coef], "ridge_alpha": RIDGE_ALPHA,
            "standardise": "z = (x - mu) / sd, missing -> 0; intercept first in coef",
            "train_block": list(TRAIN_BLOCK), "train_rows": int(len(df)), "train_games": int(df.game_id.nunique()),
            "train_days": int(df.date.nunique()), "sd_y": float(y.std()), "sd_resid_in_sample": float(resid.std()),
            "datasets": {os.path.basename(X.dataset_path(b)): _sha(X.dataset_path(b)) for b in ("explore", "check")},
            "frozen_on": dt.date.today().isoformat()}
    os.makedirs(os.path.dirname(mpath), exist_ok=True)
    json.dump(spec, open(mpath, "w"), indent=1)
    ex = E.load()
    hz = hurdle_surface(ex)
    json.dump(hz, open(hpath, "w"), indent=1)
    return {"model": spec, "hurdles": hz}


def hurdle_surface(df, n_boot: int = 2000, seed: int = 20261219) -> dict:
    """Per quarter x home-price band (exploration block only): cents of print-mid move over 600 s per point of the
    next-eight margin (slope), a taker round trip in cents (mean print spread clipped to 1..10c, plus the taker fee
    on entry and on exit at the cell's mean mid, 10-contract lot) and the required read R = cost / slope in points.
    The interval on R comes from a game-day block bootstrap of the slope."""
    from .exp002 import fee_cents

    assert df.date.max() <= HURDLE_BLOCK[1] and df.date.min() >= HURDLE_BLOCK[0]
    d0 = df[df.eligible_market & np.isfinite(df.yp_d600.to_numpy(float)) & np.isfinite(df.y2_m8.to_numpy(float))
            & np.isfinite(df.m_mid.to_numpy(float))]
    cells = []
    rng = np.random.default_rng(seed)
    for q in (1, 2, 3, 4):
        for lo, hi, name in BANDS:
            d = d0[(d0.a_period == q) & (d0.m_mid >= lo) & (d0.m_mid < hi)]
            x, y = d.y2_m8.to_numpy(float), d.yp_d600.to_numpy(float) / 100.0
            slope = float(np.cov(x, y)[0, 1] / np.var(x, ddof=1))
            days, inv = np.unique(d.date.to_numpy(), return_inverse=True)
            Sx, Sy = np.bincount(inv, x, len(days)), np.bincount(inv, y, len(days))
            Sxx, Sxy = np.bincount(inv, x * x, len(days)), np.bincount(inv, x * y, len(days))
            N = np.bincount(inv, minlength=len(days)).astype(float)
            idx = rng.integers(0, len(days), size=(n_boot, len(days)))
            n, sx, sy, sxx, sxy = N[idx].sum(1), Sx[idx].sum(1), Sy[idx].sum(1), Sxx[idx].sum(1), Sxy[idx].sum(1)
            bs = (sxy - sx * sy / n) / (sxx - sx * sx / n)
            s_lo, s_hi = np.percentile(bs, [2.5, 97.5])
            spread = float(d.m_spread.clip(100, 1000).mean() / 100.0)
            spread_med = float(np.median(d.m_spread.clip(lower=100)) / 100.0)
            mid = float(d.m_mid.mean() / 100.0)
            fee = float(fee_cents(mid))
            cost = spread + 2 * fee
            cells.append({"quarter": q, "band": name, "band_pips": [lo, hi], "n": int(len(d)), "games": int(d.game_id.nunique()),
                          "days": int(len(days)), "cents_per_point": round(slope, 3),
                          "cents_per_point_95": [round(float(s_lo), 3), round(float(s_hi), 3)],
                          "mean_spread_cents": round(spread, 2), "median_spread_cents": round(spread_med, 2),
                          "fee_cents_per_leg": round(fee, 2), "round_trip_cents": round(cost, 2),
                          "required_read_points": round(cost / slope, 2),
                          "required_read_points_95": [round(cost / float(s_hi), 2), round(cost / float(s_lo), 2)],
                          "required_read_points_median_spread": round((spread_med + 2 * fee) / slope, 2)})
    return {"block": list(HURDLE_BLOCK), "source": "data/derived/dataset_002_explore.parquet (print mids, scenario tier)",
            "slope": "OLS of the 600 s print-mid change (cents, home market) on the next-eight margin (label C), per cell",
            "cost": "mean print spread clipped to [1c, 10c] + taker fee on entry and exit at the cell's mean mid, 10 contracts",
            "required_read": "round-trip cost / cents per point: the mean next-eight margin a read must add to break even as a taker",
            "cells": cells}


def hurdle_for(hz: dict, period: int | None, mid_pips: float | None) -> float | None:
    if hz is None or period is None or mid_pips is None or not math.isfinite(mid_pips):
        return None
    q = min(int(period), 4)
    for c in hz["cells"]:
        if c["quarter"] == q and c["band_pips"][0] <= mid_pips < c["band_pips"][1]:
            return c["required_read_points"]
    return None


# ============================================================================================ group-sequential design
def ld_obf_spend(alpha: float, t: float) -> float:
    """Lan-DeMets O'Brien-Fleming-type spending function, one-sided."""
    from scipy.stats import norm

    return float(2 - 2 * norm.cdf(norm.ppf(1 - alpha / 2) / math.sqrt(t)))


def ld_obf_boundaries(alpha: float, fractions: list[float], n_grid: int = 6001) -> list[float]:
    """Exact one-sided efficacy boundaries (z scale) by recursive numerical integration of the score process."""
    from scipy.optimize import brentq
    from scipy.stats import norm

    trap = getattr(np, "trapezoid", None) or np.trapz
    out, cum, dens, grid, prev = [], 0.0, None, None, 0.0
    for t in fractions:
        target = ld_obf_spend(alpha, t) - cum
        if dens is None:
            c = float(norm.isf(target)) * math.sqrt(t)
            g = np.linspace(-12 * math.sqrt(t), c, n_grid)
            f = norm.pdf(g, 0, math.sqrt(t))
        else:
            inc = math.sqrt(t - prev)
            c = brentq(lambda c: trap(dens * norm.sf((c - grid) / inc), grid) - target, grid[-1] * 0.2,
                       grid[-1] + 12 * inc, xtol=1e-12)
            g = np.linspace(-12 * math.sqrt(t), c, n_grid)
            f = trap(norm.pdf((g[:, None] - grid[None, :]) / inc) / inc * dens[None, :], grid, axis=1)
        out.append(c / math.sqrt(t))
        cum, dens, grid, prev = ld_obf_spend(alpha, t), f, g, t
    return out


def gs_power(effect: float, sd: float, looks: list[int], bounds: list[float], min_effect: float = 0.5,
             n_sim: int = 20000, seed: int = 1) -> float:
    """Probability of 'supported' under the design (normal data, iid taps)."""
    rng = np.random.default_rng(seed)
    x = rng.normal(effect, sd, size=(n_sim, looks[-1]))
    cs = np.cumsum(x, axis=1)
    done = np.zeros(n_sim, bool)
    sup = np.zeros(n_sim, bool)
    for n, b in zip(looks, bounds):
        m = cs[:, n - 1] / n
        z = m / (sd / math.sqrt(n))
        hit = ~done & (z >= b) & (m >= min_effect)
        sup |= hit
        done |= hit
    return float(sup.mean())


# ============================================================================================ logs
@dataclass
class GameLog:
    game_id: str
    path: str
    origin: str
    meta: dict
    pbp: list = field(default_factory=list)          # (recv_ns, wall_ns or None, payload) in receipt order
    sessions: dict = field(default_factory=dict)
    prompts: list = field(default_factory=list)      # (recv_ns, prompt_id, session_id)
    taps: list = field(default_factory=list)         # dict(recv_ns, n, **payload)
    tags: dict = field(default_factory=dict)         # tap_id -> latest tag payload with recv_ns
    book_t: list = field(default_factory=list)
    book: list = field(default_factory=list)         # primary-ticker snapshots (payload)
    trades: list = field(default_factory=list)       # (t_ns, yes_price, count_centi, taker_side)
    live_last: dict | None = None
    _adj: object = None
    _wall: dict | None = None

    @property
    def day(self) -> str:
        from .backfill import ticker_date

        d = ticker_date(self.game_id)
        if d:
            return d
        s = self.meta.get("scheduled_start_ns")
        return (dt.datetime.fromtimestamp(s / NS, dt.timezone.utc) - dt.timedelta(hours=6)).date().isoformat() if s else "?"

    def adjudicated(self):
        if self._adj is None:
            self._adj = close_final(reduce_possessions(effective_events([p for _, _, p in self.pbp])))
        return self._adj

    def play_wall(self) -> dict:
        """play_id -> feed wall clock (ns) of its first appearance."""
        if self._wall is None:
            w: dict = {}
            for _, wall, p in self.pbp:
                if p.get("play_id") not in w:
                    v = wall
                    if v is None and isinstance(p.get("src_wall_s"), (int, float)) and p["src_wall_s"] > 0:
                        v = int(p["src_wall_s"] * NS)
                    w[p.get("play_id")] = v
            self._wall = w
        return self._wall


def load_game(path: str, verify: bool = True) -> GameLog | None:
    recs = read_log(path, verify=verify)
    if not recs or recs[0].stream != "meta":
        return None
    meta = recs[0].payload
    g = GameLog(meta.get("game_id") or os.path.basename(path)[:-6], path, recs[0].origin, meta)
    prim = meta.get("primary_ticker")
    for r in recs:
        s, p = r.stream, r.payload
        if s == "pbp":
            g.pbp.append((r.recv_ns, r.src_ts_ns, p))
        elif s == "session":
            sid = p.get("session_id")
            a = p.get("action")
            if a == "start":
                g.sessions[sid] = {"session_id": sid, "start_ns": r.recv_ns, "mode": p.get("mode"),
                                   "blinded": bool(p.get("blinded")), "price_visible": bool(p.get("market_visible_elsewhere")),
                                   "viewer": p.get("viewer") or "", "syncs": [], "end_ns": None}
            elif a == "sync" and sid in g.sessions:
                g.sessions[sid]["syncs"].append(r.recv_ns)
            elif a == "end" and sid in g.sessions:
                g.sessions[sid]["end_ns"] = r.recv_ns
        elif s == "prompt":
            g.prompts.append((r.recv_ns, p.get("prompt_id"), p.get("session_id")))
        elif s == "tap":
            g.taps.append(dict(p, recv_ns=r.recv_ns, n=r.n))
        elif s == "tag":
            g.tags[p.get("tap_id")] = dict(p, recv_ns=r.recv_ns)
        elif s == "book" and p.get("kind") == "snapshot" and (prim is None or p.get("ticker") == prim):
            g.book_t.append(r.recv_ns)
            g.book.append(p)
        elif s == "trade" and (prim is None or p.get("ticker") == prim):
            g.trades.append((r.src_ts_ns or r.recv_ns, int(p.get("yes_price") or 0), int(p.get("count") or 0), p.get("taker_side")))
        elif s == "live":
            g.live_last = p
    g.trades.sort()
    return g


def load_games(live_dir: str = LIVE_DIR, verify: bool = True) -> list[GameLog]:
    out = []
    for p in sorted(glob.glob(os.path.join(live_dir, "logs", "*.jsonl"))):
        try:
            g = load_game(p, verify)
        except Exception as e:  # noqa: BLE001 - a broken log is reported, never silently used
            print(f"[003] skipped {p}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        if g is not None:
            out.append(g)
    return out


def pbp_complete(g: GameLog) -> tuple[bool, str]:
    ev = effective_events([p for _, _, p in g.pbp])
    if len(ev) < 300:
        return False, f"{len(ev)} plays (< 300)"
    if max(e["period"] for e in ev) < 4:
        return False, "fewer than 4 periods"
    if g.live_last and isinstance(g.live_last.get("home_pts"), int) and isinstance(g.live_last.get("away_pts"), int):
        if (ev[-1]["home_pts"], ev[-1]["away_pts"]) != (g.live_last["home_pts"], g.live_last["away_pts"]):
            return False, "final play-by-play score differs from the live score"
    return True, ""


# ============================================================================================ delay D (SYNC)
def first_basket_walls(g: GameLog) -> dict[int, int]:
    """period -> feed wall clock (ns) of the first made field goal of that period."""
    wall = g.play_wall()
    out: dict[int, int] = {}
    for e in effective_events([p for _, _, p in g.pbp]):
        if e["etype"] in MADE_FG and e["period"] not in out and wall.get(e["play_id"]) is not None:
            out[e["period"]] = wall[e["play_id"]]
    return out


def session_delay(g: GameLog, sid: str, match_s: float = 90.0) -> dict:
    """D = median over syncs of (sync receipt - feed wall clock of the matched quarter's first made basket), seconds.
    A sync is matched to the nearest first basket within match_s; unmatched syncs are dropped."""
    s = g.sessions.get(sid)
    fb = first_basket_walls(g)
    diffs = []
    for u in (s or {}).get("syncs", []):
        best = None
        for w in fb.values():
            d = (u - w) / NS
            if abs(d) <= match_s and (best is None or abs(d) < abs(best)):
                best = d
        if best is not None:
            diffs.append(best)
    return {"D_s": float(np.median(diffs)) if diffs else None, "n_sync": len((s or {}).get("syncs", [])),
            "n_matched": len(diffs), "diffs_s": diffs}


# ============================================================================================ label and context at a tap
def _prefix_events(g: GameLog, t_ns: int, by: str = "recv") -> list[dict]:
    if by == "recv":
        pl = [p for r, _, p in g.pbp if r <= t_ns]
    else:
        wall = g.play_wall()
        pl = [p for _, _, p in g.pbp if (wall.get(p.get("play_id")) or 1 << 62) <= t_ns]
    return effective_events(pl)


def window_at(g: GameLog, t_ns: int, by: str = "recv") -> dict:
    """Where the eight-possession label window starts for a tap at t_ns, and what the feed knew then. Label C: the
    window starts at the first possession of the adjudicated feed that had not begun at the tap (receipt time)."""
    from . import feat002 as F

    events = _prefix_events(g, t_ns, by)
    red = reduce_possessions(events)
    poss = red.possessions
    conf = [p for p in poss if p.status == "confirmed"]
    adj = g.adjudicated()
    if conf:
        trig = conf[-1]
        trig_idx = trig.idx
        after = F.find_after_idx(adj, trig.end_play_id, trig.end_seq)
    else:
        trig_idx, after = -1, -1
    n_begun = max(0, len(poss) - 1 - trig_idx)
    period = events[-1]["period"] if events else 1
    lab = F.fresh_labels(adj, after, n_begun, period)
    return {"events": events, "red": red, "trig_idx": trig_idx, "start_idx": lab["y2_start_idx"], "m8": lab["y2_m8"],
            "period": period}


def tap_features(g: GameLog, w: dict, tables: dict) -> dict:
    from . import feat002 as F

    pre = ((g.meta.get("mapping") or {}).get("priors") or {}).get("pre_home_prob")
    pl = math.log(pre / (1 - pre)) if isinstance(pre, (int, float)) and 0 < pre < 1 else None
    if w["events"]:
        f = F.decision_features(w["events"], w["red"], w["trig_idx"], tables, None)
    else:
        f = {"a_period": 1, "a_sec_rem": 2880.0, "a_margin": 0, "a_next_off": 0.0, "a_fresh_off": 0.0, "a_bonus_diff": 0.0}
    f["a_pre_logit"] = pl
    return derive_ctx(f)


def margin_at_wall(g: GameLog, t_ns: int) -> int:
    ev = _prefix_events(g, t_ns, by="wall")
    return (ev[-1]["home_pts"] - ev[-1]["away_pts"]) if ev else 0


def score_tap(g: GameLog, t_ns: int, direction: str, spec: dict, tables: dict, by: str = "recv") -> dict:
    """m8, the frozen context forecast c and s = direction x (m8 - c) for one tap."""
    w = window_at(g, t_ns, by)
    f = tap_features(g, w, tables)
    c = predict_context(spec, f)
    sgn = 1.0 if direction == "home" else -1.0 if direction == "away" else 0.0
    m8 = w["m8"]
    return {"m8": m8, "c": c, "s": None if m8 is None else sgn * (m8 - c), "start_idx": w["start_idx"],
            "period": f.get("a_period"), "x_m8": f.get("x_m8"), "sgn": sgn}


def residual_table(g: GameLog, spec: dict, tables: dict) -> dict[int, float]:
    """start index -> m8 - c at the first possession end (in receipt order) whose label window starts there. Used by
    the circular time-shift permutation check."""
    from . import feat002 as F

    adj = g.adjudicated()
    payloads, emitted, out = [], set(), {}
    pre = ((g.meta.get("mapping") or {}).get("priors") or {}).get("pre_home_prob")
    pl = math.log(pre / (1 - pre)) if isinstance(pre, (int, float)) and 0 < pre < 1 else None
    for _, _, p in g.pbp:
        payloads.append(p)
        events = effective_events(payloads)
        red = reduce_possessions(events)
        new = [q for q in red.possessions if q.status == "confirmed" and q.end_play_id and q.end_play_id not in emitted]
        if not new:
            continue
        emitted.update(q.end_play_id for q in new)
        t = new[-1]
        after = F.find_after_idx(adj, t.end_play_id, t.end_seq)
        n_begun = max(0, len(red.possessions) - 1 - t.idx)
        lab = F.fresh_labels(adj, after, n_begun, events[-1]["period"])
        k = lab["y2_start_idx"]
        if lab["y2_m8"] is None or k in out:
            continue
        f = F.decision_features(events, red, t.idx, tables, None)
        f["a_pre_logit"] = pl
        out[k] = lab["y2_m8"] - predict_context(spec, derive_ctx(f))
    return out


# ============================================================================================ book helpers
def book_at(g: GameLog, t_ns: int, max_age_s: float = 10.0) -> dict | None:
    import bisect

    i = bisect.bisect_right(g.book_t, t_ns) - 1
    if i < 0 or (t_ns - g.book_t[i]) > max_age_s * NS:
        return None
    return g.book[i]


def _best(snap: dict | None):
    if not snap or not snap.get("yes_bids") or not snap.get("yes_asks"):
        return None
    b, a = snap["yes_bids"][0], snap["yes_asks"][0]
    return int(b[0]), int(b[1]), int(a[0]), int(a[1])


def home_mid(g: GameLog, t_ns: int) -> float | None:
    x = _best(book_at(g, t_ns))
    return None if x is None else (x[0] + x[2]) / 2.0


def taker_paper(g: GameLog, t_ns: int, direction: str, entry_s: float = 2.0, exit_s: float = 600.0) -> dict | None:
    """E_tap paper result on recorded books: buy the tapped side at the best offer at tap + 2 s, sell at the best bid
    at tap + 600 s, taker fee both legs, 10 contracts. Cents per contract. Descriptive only."""
    from .exp002 import _FEE, LOT_CENTI
    from .fees import OrderFeeState

    a, b = _best(book_at(g, t_ns + int(entry_s * NS))), _best(book_at(g, t_ns + int(exit_s * NS)))
    if a is None or b is None:
        return None
    if direction == "home":
        px, xpx = a[2], b[0]
    else:
        px, xpx = 10_000 - a[0], 10_000 - b[2]
    f1 = _FEE.fill(OrderFeeState(), "buy", int(px), LOT_CENTI, 0).net_fee
    f2 = _FEE.fill(OrderFeeState(), "sell", int(xpx), LOT_CENTI, 0).net_fee
    net = (xpx - px) / 100.0 - (f1 + f2) / 1e6 / (LOT_CENTI / 100) * 100
    return {"entry_pips": px, "exit_pips": xpx, "net_cents": net}


def maker_bounds(g: GameLog, t_ns: int, direction: str, join_s: float = 2.0, cancel_s: float = 30.0,
                 lot_contracts: int = 10, mark_s: float = 600.0) -> dict | None:
    """Descriptive bounds for a resting (maker) entry. Join the back of the best bid of the tapped side at tap + 2 s
    behind the displayed size; cancel after 30 s.
      conservative fill: a print strictly through our price, or traded volume at our price (sellers hitting it) of at
                         least the queue ahead + our 10 contracts
      optimistic fill:   any touch (a print at or through our price, or the opposite best quote reaching it)
    Value marked to the tapped side's mid at tap + 600 s minus the maker fee 0.0175 x P x (1 - P) per contract
    (NOT VERIFIED against the exchange's current schedule). Cents per contract."""
    t0 = t_ns + int(join_s * NS)
    snap = book_at(g, t0)
    x = _best(snap)
    if x is None:
        return None
    bid, bsz, ask, asz = x
    if direction == "home":
        level, queue = bid, bsz            # resting YES bid at `level`
        price = level
    else:
        level, queue = ask, asz            # a resting NO bid = a resting YES offer at `level`
        price = 10_000 - level
    t1 = t0 + int(cancel_s * NS)
    through = touch = False
    vol = 0
    for tt, yp, cnt, side in g.trades:
        if tt <= t0:
            continue
        if tt > t1:
            break
        if direction == "home":
            if yp < level:
                through = True
            if yp <= level:
                touch = True
            if yp == level and side == "no":
                vol += cnt
        else:
            if yp > level:
                through = True
            if yp >= level:
                touch = True
            if yp == level and side == "yes":
                vol += cnt
    import bisect

    i0, i1 = bisect.bisect_right(g.book_t, t0), bisect.bisect_right(g.book_t, t1)
    for s in g.book[i0:i1]:
        y = _best(s)
        if y is not None and ((direction == "home" and y[2] <= level) or (direction == "away" and y[0] >= level)):
            touch = True
    cons = through or vol >= queue + lot_contracts * 100
    p = price / 10_000
    fee_c = 0.0175 * p * (1 - p) * 100
    m = home_mid(g, t_ns + int(mark_s * NS))
    mtm = None
    if m is not None:
        side_mid = m if direction == "home" else 10_000 - m
        mtm = (side_mid - price) / 100.0 - fee_c
    return {"price_pips": price, "queue_centi": queue, "level_volume_centi": vol, "conservative_fill": bool(cons),
            "optimistic_fill": bool(cons or touch), "maker_fee_cents": fee_c, "maker_fee_verified": False,
            "mtm_600_cents": mtm}


# ============================================================================================ classification
def _ns_of(iso: str) -> int:
    return int(dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * NS)


def classify(games: list[GameLog], cfg: dict) -> list[dict]:
    """Every tap with its tier, exclusion reasons and (for spontaneous directional taps) whether it is counted.
    Reads where each label window starts (to apply the no-overlap rule) but never an outcome."""
    freeze = _ns_of(cfg["freeze_utc"])
    rows = []
    for g in games:
        ok_pbp, why_pbp = pbp_complete(g)
        last_start: int | None = None
        for t in sorted(g.taps, key=lambda x: x["recv_ns"]):
            s = g.sessions.get(t.get("session_id"))
            tier = "confirm" if (s is not None and s["mode"] == "test" and s["start_ns"] >= freeze) else "pilot"
            reasons = []
            if s is None:
                reasons.append("unknown session")
            if tier == "pilot":
                reasons.append("pilot tier" + ("" if s is None else f" (mode {s['mode'] or 'none'}, started "
                                               f"{'before' if s['start_ns'] < freeze else 'after'} the freeze)"))
            if t.get("kind") != "spontaneous":
                reasons.append("prompted")
            if t.get("direction") not in ("home", "away"):
                reasons.append(f"direction {t.get('direction')}")
            if s is not None and not s["blinded"]:
                reasons.append("not blinded")
            if s is not None and s["price_visible"]:
                reasons.append("price visible")
            if not ok_pbp:
                reasons.append(f"play-by-play incomplete: {why_pbp}")
            start = None
            if ok_pbp:
                w = window_at(g, t["recv_ns"])
                start = w["start_idx"]
                if w["m8"] is None:
                    reasons.append("label window incomplete")
            counted = False
            if not reasons:
                if last_start is not None and start < last_start + WINDOW:
                    reasons.append("earlier counted tap's window still open")
                else:
                    counted = True
                    last_start = start
            tags = (g.tags.get(t.get("tap_id")) or {}).get("reasons") or []
            rows.append({"game_id": g.game_id, "day": g.day, "origin": g.origin, "tap_id": t.get("tap_id"),
                         "session_id": t.get("session_id"), "recv_ns": t["recv_ns"], "kind": t.get("kind"),
                         "direction": t.get("direction"), "tier": tier, "counted": counted, "reasons": reasons,
                         "start_idx": start, "tags": list(tags), "mode": (s or {}).get("mode"),
                         "blinded": (s or {}).get("blinded"), "price_visible": (s or {}).get("price_visible")})
    return rows


def counted_taps(rows: list[dict]) -> list[dict]:
    return sorted((r for r in rows if r["counted"] and r["tier"] == "confirm"), key=lambda r: r["recv_ns"])


def skip_rate(games: list[GameLog], tier_of_session) -> dict:
    """Prompted skips over prompts shown (a prompt with no answer counts as skipped)."""
    shown = answered = skipped = 0
    for g in games:
        ans = {t.get("prompt_id"): t for t in g.taps if t.get("kind") == "prompted"}
        for _, pid, sid in g.prompts:
            if not tier_of_session(g, sid):
                continue
            shown += 1
            a = ans.get(pid)
            if a is None or a.get("direction") == "skipped":
                skipped += 1
            else:
                answered += 1
    return {"prompts": shown, "answered": answered, "skipped": skipped, "rate": skipped / shown if shown else None}


# ============================================================================================ statistics
def day_boot_mean(day, v, n_boot: int = 10_000, seed: int = 20261219, level: float = 0.975) -> dict:
    v = np.asarray(v, float)
    days, inv = np.unique(np.asarray(day), return_inverse=True)
    S = np.bincount(inv, v, len(days))
    N = np.bincount(inv, minlength=len(days)).astype(float)
    point = float(v.mean()) if len(v) else math.nan
    if len(days) < 2:
        return {"point": point, "lo": None, "hi": None, "se": None, "n": int(len(v)), "days": int(len(days)), "boot": None}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(days), size=(n_boot, len(days)))
    b = S[idx].sum(1) / N[idx].sum(1)
    lo, hi = np.percentile(b, [100 * (1 - level), 100 * level])
    return {"point": point, "lo": float(lo), "hi": float(hi), "se": float(b.std(ddof=1)), "n": int(len(v)),
            "days": int(len(days)), "boot": b}


def day_boot_diff(day_a, a, day_b, b, n_boot: int = 10_000, seed: int = 20261219, level: float = 0.975) -> dict:
    """mean(a) - mean(b), resampling whole game days of both groups together."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    days = np.unique(np.concatenate([np.asarray(day_a), np.asarray(day_b)]))
    ix = {d: i for i, d in enumerate(days)}
    ia, ib = np.array([ix[d] for d in day_a], int), np.array([ix[d] for d in day_b], int)
    Sa, Na = np.bincount(ia, a, len(days)), np.bincount(ia, minlength=len(days)).astype(float)
    Sb, Nb = np.bincount(ib, b, len(days)), np.bincount(ib, minlength=len(days)).astype(float)
    point = float(a.mean() - b.mean()) if len(a) and len(b) else math.nan
    if len(days) < 2 or not len(a) or not len(b):
        return {"point": point, "lo": None, "hi": None, "n_a": int(len(a)), "n_b": int(len(b))}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(days), size=(n_boot, len(days)))
    with np.errstate(invalid="ignore", divide="ignore"):
        d = Sa[idx].sum(1) / Na[idx].sum(1) - Sb[idx].sum(1) / Nb[idx].sum(1)
    lo, hi = np.nanpercentile(d, [100 * (1 - level), 100 * level])
    return {"point": point, "lo": float(lo), "hi": float(hi), "n_a": int(len(a)), "n_b": int(len(b))}


def circular_shift_p(taps: list[dict], tables_by_game: dict[str, dict[int, float]], n_perm: int = 10_000,
                     seed: int = 20261219) -> dict:
    """Circular time-shift permutation within game: every game's tap pattern is rotated by one random offset over
    that game's possession starts; statistic = mean of direction x (m8 - c) from the per-possession table."""
    rng = np.random.default_rng(seed)
    per_game = {}
    for t in taps:
        tab = tables_by_game.get(t["game_id"]) or {}
        keys = sorted(tab)
        if len(keys) < 2:
            continue
        pos = int(np.argmin([abs(k - t["start_idx"]) for k in keys]))
        per_game.setdefault(t["game_id"], (keys, np.array([tab[k] for k in keys]), [], []))
        per_game[t["game_id"]][2].append(pos)
        per_game[t["game_id"]][3].append(1.0 if t["direction"] == "home" else -1.0)
    if not per_game:
        return {"observed": None, "p": None, "n_perm": n_perm}
    obs_sum, n = 0.0, 0
    perm_sum = np.zeros(n_perm)
    for keys, r, pos, sg in per_game.values():
        pos, sg = np.array(pos), np.array(sg)
        L = len(keys)
        obs_sum += float((sg * r[pos]).sum())
        n += len(pos)
        off = rng.integers(1, L, size=n_perm) if L > 1 else np.zeros(n_perm, int)
        perm_sum += (sg[None, :] * r[(pos[None, :] + off[:, None]) % L]).sum(1)
    obs = obs_sum / n
    perm = perm_sum / n
    return {"observed": obs, "p": float((1 + (perm >= obs).sum()) / (1 + n_perm)), "n_perm": n_perm}


def holm(pvals: dict, alpha: float) -> dict:
    items = sorted((p, k) for k, p in pvals.items() if p is not None)
    out, m, stop = {}, len(items), False
    for i, (p, k) in enumerate(items):
        ok = (not stop) and p <= alpha / (m - i)
        stop = stop or not ok
        out[k] = ok
    return out


def w1_verdict(k: int, est: dict, bound: float, min_effect: float, n_looks: int) -> tuple[str, dict]:
    """Verdict word at look k (1-based) from the W1 estimate dict (point, lo, hi, se)."""
    z = est["point"] / est["se"] if est.get("se") else None
    crossed = z is not None and z >= bound
    info = {"z": z, "boundary": bound, "crossed": bool(crossed)}
    if crossed and est["point"] >= min_effect:
        return "supported", info
    if k == 2 and est["point"] <= 0:
        return "unsupported", info
    if k == n_looks and est.get("hi") is not None and est["hi"] < min_effect:
        return "unsupported", info
    return "inconclusive", info


# ============================================================================================ commands
def _origin_guard(games: list[GameLog], allow_synthetic: bool) -> None:
    from .eval.guards import assert_empirical

    if not allow_synthetic:
        assert_empirical({g.origin for g in games})


def _session_tier(cfg):
    freeze = _ns_of(cfg["freeze_utc"])

    def f(g, sid, want="confirm"):
        s = g.sessions.get(sid)
        t = "confirm" if (s is not None and s["mode"] == "test" and s["start_ns"] >= freeze) else "pilot"
        return t == want
    return f


def pilot(live_dir: str = LIVE_DIR, exp_dir: str = EXP_DIR, write: bool = True) -> dict:
    cfg, h = load_cfg(exp_dir)
    games = load_games(live_dir, verify=False)
    rows = classify(games, cfg)
    spec, tables = load_spec(exp_dir), load_tables()
    gmap = {g.game_id: g for g in games}
    sess = []
    for g in games:
        for sid, s in g.sessions.items():
            d = session_delay(g, sid, cfg["sync"]["match_s"])
            tier = "confirm" if _session_tier(cfg)(g, sid) else "pilot"
            sess.append({"game_id": g.game_id, "session_id": sid, "mode": s["mode"], "tier": tier, "blinded": s["blinded"],
                         "price_visible": s["price_visible"], "n_sync": d["n_sync"], "n_matched": d["n_matched"], "D_s": d["D_s"]})
    Ds = [s["D_s"] for s in sess if s["D_s"] is not None]
    s_vals = []
    for r in rows:                                   # s only ever on PILOT taps
        if r["tier"] != "pilot" or r["direction"] not in ("home", "away"):
            continue
        g = gmap[r["game_id"]]
        if not pbp_complete(g)[0]:
            continue
        sc = score_tap(g, r["recv_ns"], r["direction"], spec, tables)
        if sc["s"] is not None:
            s_vals.append(sc["s"])
    excl: dict[str, int] = {}
    for r in rows:
        for why in r["reasons"]:
            key = why.split(" (")[0].split(":")[0]
            excl[key] = excl.get(key, 0) + 1
    per_game = {}
    for r in rows:
        k = per_game.setdefault(r["game_id"], {"pilot": 0, "confirm": 0, "spontaneous": 0, "prompted": 0, "counted": 0})
        k[r["tier"]] += 1
        k[r["kind"]] = k.get(r["kind"], 0) + 1
        k["counted"] += int(r["counted"])
    out = {"experiment": "003", "config_hash": h, "kind": "pilot (never in a verdict)",
           "games": len(games), "taps": len(rows), "per_game": per_game, "sessions": sess,
           "D_s": {"n_sessions": len(Ds), "median": float(np.median(Ds)) if Ds else None,
                   "p25": float(np.percentile(Ds, 25)) if Ds else None, "p75": float(np.percentile(Ds, 75)) if Ds else None,
                   "min": min(Ds) if Ds else None, "max": max(Ds) if Ds else None},
           "skip_rate_pilot": skip_rate(games, lambda g, sid: _session_tier(cfg)(g, sid, "pilot")),
           "skip_rate_confirm": skip_rate(games, _session_tier(cfg)),
           "s_pilot": {"n": len(s_vals), "sd": float(np.std(s_vals, ddof=1)) if len(s_vals) > 1 else None},
           "exclusions": excl, "counted_confirm": len(counted_taps(rows)),
           "taps_detail": [{k: r[k] for k in ("game_id", "tap_id", "tier", "kind", "direction", "counted", "reasons")} for r in rows]}
    if write:
        os.makedirs(os.path.join(exp_dir, "results"), exist_ok=True)
        json.dump(out, open(os.path.join(exp_dir, "results", "pilot_latest.json"), "w"), indent=1, default=str)
    return out


def looks_done(exp_dir: str = EXP_DIR) -> list[dict]:
    out = []
    for k in (1, 2, 3):
        p = os.path.join(exp_dir, "results", f"look{k}.json")
        if os.path.exists(p):
            out.append(json.load(open(p)))
    return out


def status(live_dir: str = LIVE_DIR, exp_dir: str = EXP_DIR, write: bool = True) -> dict:
    cfg, h = load_cfg(exp_dir)
    games = load_games(live_dir, verify=False)
    rows = classify(games, cfg)
    n = len(counted_taps(rows))
    done = looks_done(exp_dir)
    looks = cfg["looks"]["counted_taps"]
    nxt = len(done) + 1 if len(done) < len(looks) else None
    terminal = next((d for d in done if d.get("verdict") in ("supported", "unsupported", "void (leak)")), None)
    out = {"experiment": "003", "config_hash": h, "games": len(games), "taps": len(rows),
           "confirm_taps": sum(1 for r in rows if r["tier"] == "confirm"), "counted": n,
           "looks_done": [{"look": d["look"], "verdict": d["verdict"], "n": d["n"]} for d in done],
           "next_look": None if (nxt is None or terminal) else {"look": nxt, "needs": looks[nxt - 1]},
           "terminal_verdict": terminal["verdict"] if terminal else None}
    if write:
        os.makedirs(os.path.join(exp_dir, "results"), exist_ok=True)
        json.dump(out, open(os.path.join(exp_dir, "results", "status.json"), "w"), indent=1)
    return out


def look(live_dir: str = LIVE_DIR, exp_dir: str = EXP_DIR, allow_synthetic: bool = False, verify: bool = True) -> dict:
    """The next pre-registered look, once. Refuses a repeat (access log) and anything after a terminal verdict."""
    from .eval.guards import ExperimentAccessLog

    cfg, h = load_cfg(exp_dir)
    done = looks_done(exp_dir)
    if any(d.get("verdict") in ("supported", "unsupported", "void (leak)") for d in done):
        raise LookRefused("a terminal verdict was already reached; later looks are not run")
    looks, bounds = cfg["looks"]["counted_taps"], cfg["looks"]["boundaries_z"]
    k = len(done) + 1
    if k > len(looks):
        raise LookRefused("all looks have been run")
    games = load_games(live_dir, verify=verify)
    rows = classify(games, cfg)
    cnt = counted_taps(rows)
    need = looks[k - 1]
    if len(cnt) < need:
        return {"look": k, "status": "not yet", "counted": len(cnt), "needs": need}
    alog = ExperimentAccessLog(os.path.join(exp_dir, "access_log.jsonl"))
    lid = f"003-look{k}"
    alog.require_first_access(lid, h)
    use = cnt[:need]
    used_games = {r["game_id"] for r in use}
    _origin_guard([g for g in games if g.game_id in used_games], allow_synthetic)
    alog.record(lid, h, f"look {k}: first {need} counted taps")
    spec, tables = load_spec(exp_dir), load_tables()
    hz = json.load(open(os.path.join(exp_dir, "hurdles.json"))) if os.path.exists(os.path.join(exp_dir, "hurdles.json")) else None
    gmap = {g.game_id: g for g in games}
    t_last = use[-1]["recv_ns"]
    st = cfg["stats"]
    boot = dict(n_boot=st["n_boot"], seed=st["seed"])
    D_by = {}
    for g in games:
        for sid in g.sessions:
            D_by[(g.game_id, sid)] = session_delay(g, sid, cfg["sync"]["match_s"])["D_s"]
    pooled_D = [v for v in D_by.values() if v is not None]
    D_fallback = float(np.median(pooled_D)) if pooled_D else None
    for r in use:
        g = gmap[r["game_id"]]
        sc = score_tap(g, r["recv_ns"], r["direction"], spec, tables)
        r.update(m8=sc["m8"], c=sc["c"], s=sc["s"], period=sc["period"], x_m8=sc["x_m8"], sgn=sc["sgn"])
        D = D_by.get((r["game_id"], r["session_id"]))
        r["D_s"] = D if D is not None else D_fallback
        r["D_source"] = "session" if D is not None else ("pooled" if D_fallback is not None else None)
    day = [r["day"] for r in use]
    s = [r["s"] for r in use]
    w1 = day_boot_mean(day, s, level=0.975, **boot)
    verdict, info = w1_verdict(k, w1, bounds[k - 1], cfg["w1"]["min_effect"], len(looks))
    perm = circular_shift_p(use, {gid: residual_table(gmap[gid], spec, tables) for gid in used_games},
                            n_perm=st["n_perm"], seed=st["seed"])
    # ---- negative controls
    n1v = [(r["day"], r["sgn"] * r["x_m8"]) for r in use if r.get("x_m8") is not None]
    n1 = day_boot_mean([a for a, _ in n1v], [b for _, b in n1v], level=0.975, **boot) if n1v else None
    n2v = []
    for r in use:
        if r["D_s"] is None:
            continue
        g = gmap[r["game_id"]]
        t = r["recv_ns"]
        n2v.append((r["day"], r["sgn"] * (margin_at_wall(g, t) - margin_at_wall(g, t - int(r["D_s"] * NS)))))
    n2 = day_boot_mean([a for a, _ in n2v], [b for _, b in n2v], level=0.975, **boot) if n2v else None
    leak = bool(n2 and n2.get("lo") is not None and n2["lo"] > 0)
    conf_sess = _session_tier(cfg)
    n3 = skip_rate(games, lambda g, sid: conf_sess(g, sid) and any(pt <= t_last for pt, p, ss in g.prompts if ss == sid))
    n3["selective"] = bool(n3["rate"] is not None and n3["rate"] > cfg["controls"]["skip_rate_selective"])
    if leak:
        verdict = "void (leak)"
    out = {"experiment": "003", "look": k, "config_hash": h, "n": need, "counted_available": len(cnt),
           "days": w1["days"], "games": len(used_games), "first_tap_ns": use[0]["recv_ns"], "last_tap_ns": t_last,
           "W1": {k2: v for k2, v in w1.items() if k2 != "boot"}, "W1_test": info, "verdict": verdict,
           "permutation": perm, "sd_s": float(np.std(s, ddof=1)),
           "controls": {"N1_prev8": _strip(n1), "N2_leak": _strip(n2), "N2_leak_flag": leak, "N3_skip": n3,
                        "D_fallback_s": D_fallback},
           "note": ("W1 = the read is real; W2 = the market did not already know; W3 = net paper profit (forward trial "
                    "001b). Never a live profit claim.")}
    # ---- secondaries, gatekept in order, only if W1 supported
    sec = {"gate": "W1 supported" if verdict == "supported" else "closed (W1 not supported)"}
    if verdict == "supported":
        a2 = cfg["secondary"]["alpha"]
        lvl = 1 - a2
        mv = []
        for r in use:
            g = gmap[r["game_id"]]
            m0, m1 = home_mid(g, r["recv_ns"] + 5 * NS), home_mid(g, r["recv_ns"] + 600 * NS)
            if m0 is not None and m1 is not None:
                mv.append((r["day"], r["sgn"] * (m1 - m0) / 100.0))
        s1 = day_boot_mean([a for a, _ in mv], [b for _, b in mv], level=lvl, **boot) if len(mv) > 1 else None
        s1_pass = bool(s1 and s1.get("lo") is not None and s1["lo"] > 0)
        sec["S1_W2_mid_change_cents"] = dict(_strip(s1) or {}, passed=s1_pass)
        if s1_pass:
            pv, res = {}, {}
            for tag in REASON_TAGS:
                tr = [r for r in use if tag in r["tags"]]
                if len(tr) < cfg["secondary"]["min_tagged"]:
                    res[tag] = {"n": len(tr), "result": "insufficient"}
                    continue
                e = day_boot_mean([r["day"] for r in tr], [r["s"] for r in tr], level=lvl, **boot)
                pv[tag] = float((1 + (e["boot"] <= 0).sum()) / (1 + len(e["boot"])))
                res[tag] = dict(_strip(e), p_one_sided=pv[tag])
            hh = holm(pv, a2)
            for tag in pv:
                res[tag]["holm_pass"] = hh[tag]
            sec["S2_reason_tags"] = res
            s2_pass = bool(hh) and all(hh.values())
            if s2_pass or not pv:
                sec["S3"] = _s3(games, gmap, rows, use, spec, tables, conf_sess, t_last, boot, lvl)
            else:
                sec["S3"] = "not tested (S2 did not pass)"
        else:
            sec["S2_reason_tags"] = sec["S3"] = "not tested (S1 did not pass)"
    out["secondary"] = sec
    # ---- descriptive only
    desc = {}
    tp = [(r["day"], x["net_cents"]) for r in use for x in [taker_paper(gmap[r["game_id"]], r["recv_ns"], r["direction"])] if x]
    desc["E_tap_taker_paper_cents"] = _strip(day_boot_mean([a for a, _ in tp], [b for _, b in tp], **boot)) if len(tp) > 1 else {"n": len(tp)}
    mb = [x for r in use for x in [maker_bounds(gmap[r["game_id"]], r["recv_ns"], r["direction"])] if x]
    desc["maker_bounds"] = {"n": len(mb), "fee_verified": False,
                            "conservative_fill_rate": float(np.mean([x["conservative_fill"] for x in mb])) if mb else None,
                            "optimistic_fill_rate": float(np.mean([x["optimistic_fill"] for x in mb])) if mb else None,
                            "mtm_600_cents_conservative": _mean([x["mtm_600_cents"] for x in mb if x["conservative_fill"]]),
                            "mtm_600_cents_optimistic": _mean([x["mtm_600_cents"] for x in mb if x["optimistic_fill"]])}
    hc = []
    for r in use:
        R = hurdle_for(hz, r["period"], home_mid(gmap[r["game_id"]], r["recv_ns"]))
        if R is not None:
            hc.append((min(int(r["period"] or 1), 4), r["s"], R))
    desc["hurdle_comparison"] = {
        "n": len(hc), "mean_s": _mean([x[1] for x in hc]), "mean_required_read": _mean([x[2] for x in hc]),
        "by_quarter": {q: {"n": sum(1 for x in hc if x[0] == q), "mean_s": _mean([x[1] for x in hc if x[0] == q]),
                           "mean_required_read": _mean([x[2] for x in hc if x[0] == q])} for q in (1, 2, 3, 4)}}
    vis = [r for r in rows if r["tier"] == "confirm" and r["kind"] == "spontaneous" and r["direction"] in ("home", "away")
           and r["reasons"] == ["price visible"] and r["recv_ns"] <= t_last]
    vs = [(r["day"], score_tap(gmap[r["game_id"]], r["recv_ns"], r["direction"], spec, tables)["s"]) for r in vis]
    vs = [(a, b) for a, b in vs if b is not None]
    desc["market_visible_sessions"] = _strip(day_boot_mean([a for a, _ in vs], [b for _, b in vs], **boot)) if len(vs) > 1 else {"n": len(vs)}
    sens = []
    for r in use:
        if r["D_s"] is None:
            continue
        sc = score_tap(gmap[r["game_id"]], r["recv_ns"] - int(r["D_s"] * NS), r["direction"], spec, tables, by="wall")
        if sc["s"] is not None:
            sens.append((r["day"], sc["s"]))
    desc["sensitivity_label_from_tap_minus_D"] = _strip(day_boot_mean([a for a, _ in sens], [b for _, b in sens], **boot)) if len(sens) > 1 else {"n": len(sens)}
    out["descriptive"] = desc
    os.makedirs(os.path.join(exp_dir, "results"), exist_ok=True)
    json.dump(out, open(os.path.join(exp_dir, "results", f"look{k}.json"), "w"), indent=1, default=float)
    return out


def _s3(games, gmap, rows, use, spec, tables, conf_sess, t_last, boot, lvl) -> dict:
    """Counted taps against the same viewer's prompted directional answers; |m8| after spontaneous directional taps
    against |m8| after prompted 'no read'."""
    pr_dir, pr_none = [], []
    for r in rows:
        if r["tier"] != "confirm" or r["kind"] != "prompted" or r["recv_ns"] > t_last:
            continue
        other = [x for x in r["reasons"] if x not in ("prompted",) and not x.startswith("direction")]
        if other:
            continue
        g = gmap[r["game_id"]]
        sc = score_tap(g, r["recv_ns"], r["direction"] if r["direction"] in ("home", "away") else "none", spec, tables)
        if sc["m8"] is None:
            continue
        if r["direction"] in ("home", "away"):
            pr_dir.append((r["day"], sc["s"]))
        elif r["direction"] == "none":
            pr_none.append((r["day"], abs(sc["m8"])))
    a = day_boot_diff([r["day"] for r in use], [r["s"] for r in use], [d for d, _ in pr_dir], [v for _, v in pr_dir],
                      level=lvl, **boot)
    b = day_boot_diff([r["day"] for r in use], [abs(r["m8"]) for r in use], [d for d, _ in pr_none], [v for _, v in pr_none],
                      level=lvl, **boot)
    return {"spontaneous_minus_prompted_s": dict(a, passed=bool(a.get("lo") is not None and a["lo"] > 0)),
            "abs_m8_spontaneous_minus_prompted_no_read": b}


def _mean(v):
    v = [x for x in v if x is not None]
    return float(np.mean(v)) if v else None


def _strip(d):
    return None if d is None else {k: v for k, v in d.items() if k != "boot"}


# ============================================================================================ distillation (exploratory)
DISTILL_FEATURES = CTX_COLS + ["x_xq_diff", "x_luck2_diff", "x_stopstreak_diff", "x_stops5_diff", "x_chain_diff",
                               "x_early_diff", "x_late_diff", "x_blk_diff", "a_teamfouls_diff"]


def distill(live_dir: str = LIVE_DIR, exp_dir: str = EXP_DIR, min_taps: int = 300, seed: int = 20261219,
            allow_synthetic: bool = False) -> dict:
    """EXPLORATORY. Logistic models of (a) whether a spontaneous directional tap happens at a moment, against matched
    non-tap moments from the same sessions, and (b) which side is tapped, from feed features only. Grouped-by-game
    AUC. Never fits 'which taps were correct'. Opens at min_taps directional spontaneous taps (any tier)."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import GroupKFold

    games = load_games(live_dir, verify=False)
    _origin_guard(games, allow_synthetic)
    tables = load_tables()
    taps = [(g, t) for g in games for t in g.taps if t.get("kind") == "spontaneous" and t.get("direction") in ("home", "away")]
    if len(taps) < min_taps:
        return {"status": "closed", "directional_taps": len(taps), "opens_at": min_taps}
    rng = np.random.default_rng(seed)
    X, y, side, grp = [], [], [], []
    for g in games:
        tt = [t for t in g.taps if t.get("kind") == "spontaneous" and t.get("direction") in ("home", "away")]
        if not tt:
            continue
        for t in tt:
            f = tap_features(g, window_at(g, t["recv_ns"]), tables)
            X.append([f.get(c) for c in DISTILL_FEATURES])
            y.append(1)
            side.append(1 if t["direction"] == "home" else 0)
            grp.append(g.game_id)
        for sid, s in g.sessions.items():
            lo, hi = s["start_ns"], s["end_ns"] or (g.pbp[-1][0] if g.pbp else s["start_ns"])
            mine = [t["recv_ns"] for t in tt if t.get("session_id") == sid]
            for _ in range(3 * len(mine)):
                for _try in range(20):
                    u = int(rng.integers(lo, max(lo + 1, hi)))
                    if all(abs(u - m) > 60 * NS for m in mine):
                        f = tap_features(g, window_at(g, u), tables)
                        X.append([f.get(c) for c in DISTILL_FEATURES])
                        y.append(0)
                        side.append(-1)
                        grp.append(g.game_id)
                        break
    A = np.array([[np.nan if v is None else float(v) for v in row] for row in X])
    mu, sd = np.nanmean(A, 0), np.nanstd(A, 0)
    sd[~(sd > 0)] = 1
    A = np.nan_to_num((A - mu) / sd)
    y, side, grp = np.array(y), np.array(side), np.array(grp)

    def grouped_auc(Xm, yy, gg):
        k = min(5, len(set(gg)))
        if k < 2 or len(set(yy)) < 2:
            return None
        pred = np.zeros(len(yy))
        for tr, te in GroupKFold(n_splits=k).split(Xm, yy, gg):
            m = LogisticRegression(max_iter=2000, C=1.0).fit(Xm[tr], yy[tr])
            pred[te] = m.predict_proba(Xm[te])[:, 1]
        return float(roc_auc_score(yy, pred))

    occ = grouped_auc(A, y, grp)
    st = side >= 0
    sd_auc = grouped_auc(A[st], side[st], grp[st])
    out = {"status": "exploratory", "directional_taps": int(y.sum()), "non_tap_moments": int((y == 0).sum()),
           "games": int(len(set(grp))), "auc_occurrence": occ, "auc_side": sd_auc, "features": DISTILL_FEATURES,
           "next": ("AUC >= 0.65: freeze the model and register it as a new experiment on later games"
                    if max(occ or 0, sd_auc or 0) >= 0.65 else "below 0.65: nothing to register")}
    os.makedirs(os.path.join(exp_dir, "results"), exist_ok=True)
    json.dump(out, open(os.path.join(exp_dir, "results", "distill_latest.json"), "w"), indent=1)
    return out


# ============================================================================================ CLI
def _print_pilot(r: dict) -> None:
    print(f"003 PILOT (never in a verdict): {r['games']} games, {r['taps']} taps, {r['counted_confirm']} counted CONFIRM taps")
    for gid, c in r["per_game"].items():
        print(f"  {gid}: {c}")
    print(f"  D (s) over {r['D_s']['n_sessions']} sessions: median {r['D_s']['median']}, IQR [{r['D_s']['p25']}, {r['D_s']['p75']}]")
    for s in r["sessions"]:
        print(f"    {s['session_id']} {s['mode']} {s['tier']} syncs {s['n_matched']}/{s['n_sync']} D {s['D_s']}")
    print(f"  prompt skip rate, pilot: {r['skip_rate_pilot']}; confirm: {r['skip_rate_confirm']}")
    print(f"  SD of s on PILOT taps: {r['s_pilot']}")
    print(f"  exclusions: {r['exclusions']}")


def main(argv: list[str]) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m runmon.exp003")
    ap.add_argument("cmd", choices=["freeze-context", "pilot", "status", "look", "distill"])
    ap.add_argument("--live-dir", default=LIVE_DIR)
    ap.add_argument("--exp-dir", default=EXP_DIR)
    a = ap.parse_args(argv)
    if a.cmd == "freeze-context":
        r = freeze_context(a.exp_dir)
        print(f"context model: {r['model']['train_rows']} rows, {r['model']['train_games']} games; "
              f"hurdle cells: {len(r['hurdles']['cells'])}")
    elif a.cmd == "pilot":
        _print_pilot(pilot(a.live_dir, a.exp_dir))
    elif a.cmd == "status":
        print(json.dumps(status(a.live_dir, a.exp_dir), indent=1))
    elif a.cmd == "look":
        r = look(a.live_dir, a.exp_dir)
        print(json.dumps({k: v for k, v in r.items() if k not in ("descriptive",)}, indent=1, default=float))
    else:
        print(json.dumps(distill(a.live_dir, a.exp_dir), indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
