"""Experiment 002 exploration battery. Reads ONLY data/derived/dataset_002_explore.parquet (2026-10-20..11-30).

Every hypothesis looked at is appended to experiments/002/results/explore.json and rendered into
experiments/002/exploration_log.md, so the number of looks is on record. Nothing here is a verdict: the
exploration block is used for selection, and anything selected must pass the check and then the confirmation
set (see protocol.md). Price numbers are print-based scenarios.
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from . import exp002 as X
from .eval import bootstrap as bs

FOLDS = [("F0", "2026-10-20", "2026-11-08"), ("F1", "2026-11-09", "2026-11-15"), ("F2", "2026-11-16", "2026-11-22"),
         ("F3", "2026-11-23", "2026-11-30")]
N_BOOT = 2000
SEED = 20261219
RIDGE = 10.0

SIGNALS = {
    "HB-xq (shot value by time and source, last 10)": ["x_xq_diff"],
    "HB-luck2 (points minus that value)": ["x_luck2_diff"],
    "HB-early (share of first shots within 7 s)": ["x_early_diff"],
    "HB-late (share of first shots after 20 s)": ["x_late_diff"],
    "HB-fsdt (mean seconds to first shot)": ["x_fsdt_diff"],
    "HB-blk (blocked share of attempts)": ["x_blk_diff"],
    "ST-start (value of how the next possession starts)": ["x_start_val"],
    "ST-src (start source dummies)": ["x_src_steal", "x_src_deadtov", "x_src_dreb", "x_src_score"],
    "ST-ato (after a timeout)": ["x_ato"],
    "SC-streak (current stop streak)": ["x_stopstreak_diff"],
    "SC-stops5 (stops in last 5)": ["x_stops5_diff"],
    "SC-chain (stop-then-score in last 6)": ["x_chain_diff"],
    "HA-creator (creator silent)": ["x_creator_silent_diff"],
    "HA-stars (both leading scorers silent)": ["x_stars_silent_diff"],
    "HA-inv (creator involvement recency)": ["x_creator_inv_diff"],
    "HA-placebo (fifth-ranked player silent)": ["x_placebo_silent_diff"],
    "FT-trouble (key players in foul trouble)": ["x_foultrouble_diff"],
    "FT-teamfouls (team fouls this period)": ["a_teamfouls_diff"],
    "B2B (back-to-back)": ["x_b2b_diff"],
    "RUN (unanswered run points)": ["x_run"],
    "RUN-m4 (margin last 4)": ["x_m4"],
    "RUN-m12 (margin last 12)": ["x_m12"],
}
SIGNALS["ALL (every cue above)"] = sorted({c for v in SIGNALS.values() for c in v})
BB_CTX = ["a_pre_logit", "a_margin", "a_next_off", "a_fresh_off", "sec_frac", "a_bonus_diff", "x_m8", "pre_x_time", "margin_x_time"]
BB_TARGETS = ["y2_m1", "y2_m2", "y2_m4", "y2_m8", "y2_m16", "y2_mq", "y2_mfinal"]
MK_CTX = ["mid_c", "m_dmid_30", "m_dmid_60", "m_dmid_120", "m_spread", "sec_frac", "a_margin", "a_next_off", "a_fresh_off", "mid_x_time"]
MK_TARGETS = ["yp_d120", "yp_d300", "yp_d600", "yp_settle"]


# ----------------------------------------------------------------------------------------------- helpers
def load() -> pd.DataFrame:
    df = pd.read_parquet(X.dataset_path("explore"))
    assert df.date.max() <= X.BLOCKS["explore"][1], "exploration must never hold a row after 2026-11-30"
    return derive(df)


def derive(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["day"] = df["date"]
    df["sec_frac"] = df.a_sec_rem.clip(0, 2880) / 2880.0
    df["pre_x_time"] = df.a_pre_logit * df.sec_frac
    df["margin_x_time"] = df.a_margin * df.sec_frac
    df["mid_c"] = df.m_mid - 5000.0
    df["mid_x_time"] = df.mid_c * df.sec_frac
    mid = (df.m_mid / 10_000).clip(0.01, 0.99)
    df["mk_pre_gap"] = df.a_pre_logit - np.log(mid / (1 - mid))
    for c in df.columns:
        if c.startswith(("x_", "a_", "y2_", "yp_")) and df[c].dtype == object:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def fold_of(day: pd.Series) -> pd.Series:
    out = pd.Series(index=day.index, dtype=object)
    for name, lo, hi in FOLDS:
        out[(day >= lo) & (day <= hi)] = name
    return out


def ratio_boot(day: np.ndarray, num: np.ndarray, den: np.ndarray, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """Day-block bootstrap of sum(num) / sum(den): whole game days are resampled."""
    days, inv = np.unique(day, return_inverse=True)
    S = np.bincount(inv, weights=num, minlength=len(days))
    N = np.bincount(inv, weights=den, minlength=len(days))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(days), size=(n_boot, len(days)))
    d = N[idx].sum(axis=1)
    b = S[idx].sum(axis=1) / np.where(d == 0, np.nan, d)
    lo, hi = np.nanpercentile(b, [2.5, 97.5])
    return {"point": float(S.sum() / N.sum()) if N.sum() else float("nan"), "lo": float(lo), "hi": float(hi), "n_days": int(len(days))}


def mean_effect(d: pd.DataFrame, col: str) -> dict:
    """Mean of `col` per decision with a day-block interval, and the mean in each date fold."""
    d = d[np.isfinite(d[col].to_numpy(float))]
    if len(d) < 30 or d.day.nunique() < 5:
        return {"n": int(len(d)), "games": int(d.game_id.nunique()), "days": int(d.day.nunique()), "point": None}
    v = d[col].to_numpy(float)
    r = ratio_boot(d.day.to_numpy(), v, np.ones(len(d)))
    f = fold_of(d.day)
    folds = {name: (float(v[(f == name).to_numpy()].mean()) if (f == name).sum() >= 10 else None) for name, _, _ in FOLDS}
    sign = np.sign(r["point"])
    agree = sum(1 for x in folds.values() if x is not None and np.sign(x) == sign)
    return {"n": int(len(d)), "games": int(d.game_id.nunique()), "days": r["n_days"], "point": r["point"], "lo": r["lo"],
            "hi": r["hi"], "folds": folds, "folds_same_sign": int(agree),
            "flag": bool((r["lo"] > 0 or r["hi"] < 0) and agree >= 3)}


def _design(d: pd.DataFrame, cols: list[str], mu=None, sd=None):
    A = d[cols].to_numpy(float)
    if mu is None:
        mu = np.nanmean(A, axis=0)
        sd = np.nanstd(A, axis=0)
        sd[~(sd > 0)] = 1.0
    A = (A - mu) / sd
    A[~np.isfinite(A)] = 0.0
    return np.column_stack([np.ones(len(A)), A]), mu, sd


def _ridge(Xm: np.ndarray, y: np.ndarray, alpha: float = RIDGE) -> np.ndarray:
    P = np.eye(Xm.shape[1]) * alpha
    P[0, 0] = 0.0
    return np.linalg.solve(Xm.T @ Xm + P, Xm.T @ y)


def oof_gain(df: pd.DataFrame, ycol: str, ctx: list[str], add: list[str]) -> dict:
    """Out-of-fold squared-error gain of ridge(ctx + add) over ridge(ctx): train on dates before each of the
    three later folds, test on the fold. Relative gain = sum(se_ctx - se_full) / sum(se_ctx), day-block interval."""
    d = df[np.isfinite(df[ycol].to_numpy(float))]
    parts = []
    per_fold = {}
    for name, lo, hi in FOLDS[1:]:
        tr, te = d[d.day < lo], d[(d.day >= lo) & (d.day <= hi)]
        if len(tr) < 500 or len(te) < 100:
            per_fold[name] = None
            continue
        ytr, yte = tr[ycol].to_numpy(float), te[ycol].to_numpy(float)
        Xc, mu, sd = _design(tr, ctx)
        bc = _ridge(Xc, ytr)
        Xf, mu2, sd2 = _design(tr, ctx + add)
        bf = _ridge(Xf, ytr)
        e0 = (yte - _design(te, ctx, mu, sd)[0] @ bc) ** 2
        e1 = (yte - _design(te, ctx + add, mu2, sd2)[0] @ bf) ** 2
        per_fold[name] = float((e0 - e1).sum() / e0.sum())
        parts.append(pd.DataFrame({"day": te.day.to_numpy(), "g": e0 - e1, "b": e0}))
    if not parts:
        return {"n": int(len(d)), "rel_gain": None}
    p = pd.concat(parts)
    r = ratio_boot(p.day.to_numpy(), p.g.to_numpy(), p.b.to_numpy())
    pos = sum(1 for v in per_fold.values() if v is not None and v > 0)
    return {"n": int(len(p)), "days": r["n_days"], "rel_gain": r["point"], "lo": r["lo"], "hi": r["hi"], "folds": per_fold,
            "folds_positive": int(pos), "flag": bool(r["lo"] > 0 and pos == 3)}


def clustered_slope(df: pd.DataFrame, ycol: str, ctx: list[str], col: str) -> dict:
    """In-sample OLS slope of one cue per standard deviation, adjusted for ctx, game-clustered standard error."""
    d = df[np.isfinite(df[ycol].to_numpy(float)) & np.isfinite(df[col].to_numpy(float))]
    if len(d) < 500:
        return {"slope": None}
    Xm, _, _ = _design(d, ctx + [col])
    y = d[ycol].to_numpy(float)
    XtX = np.linalg.inv(Xm.T @ Xm)
    b = XtX @ Xm.T @ y
    u = y - Xm @ b
    g = pd.factorize(d.game_id)[0]
    Sg = np.zeros((g.max() + 1, Xm.shape[1]))
    np.add.at(Sg, g, Xm * u[:, None])
    V = XtX @ (Sg.T @ Sg) @ XtX
    se = float(np.sqrt(V[-1, -1]))
    return {"slope": float(b[-1]), "se": se, "t": float(b[-1] / se) if se > 0 else None, "n": int(len(d))}


def onset(df: pd.DataFrame, col: str, thr: float) -> tuple[np.ndarray, np.ndarray]:
    """First decision of each spell with |col| >= thr (same sign), per game. Returns (mask, direction)."""
    v = df[col].to_numpy(float)
    on = np.abs(v) >= thr
    sgn = np.sign(np.where(np.isfinite(v), v, 0.0))
    g = df.game_id.to_numpy()
    prev_on = np.r_[False, on[:-1]]
    prev_sgn = np.r_[0.0, sgn[:-1]]
    same_game = np.r_[False, g[1:] == g[:-1]]
    first = on & ~(prev_on & same_game & (prev_sgn == sgn))
    return first, sgn


# ----------------------------------------------------------------------------------------------- battery
def part1(df: pd.DataFrame, log: list) -> None:
    d = df[df.eligible_basketball & (df.a_n_poss >= 8)]
    for sname, cols in SIGNALS.items():
        for y in BB_TARGETS:
            r = oof_gain(d, y, BB_CTX, cols)
            if len(cols) == 1:
                r["slope"] = clustered_slope(d, y, BB_CTX, cols[0])
            log.append({"part": "1 basketball", "id": f"BB|{sname}|{y}", "hypothesis": f"{sname} improves the forecast of {y} beyond context",
                        "metric": "out-of-fold relative squared-error gain over context", **r})


def market_rows(df: pd.DataFrame) -> pd.DataFrame:
    return df[df.eligible_market & np.isfinite(df.m_mid) & (df.a_sec_rem >= 150) & (df.m_mid >= 500) & (df.m_mid <= 9500)
              & (df.a_n_poss >= 8)]


EVENTS = [("run>=6", "x_run", 6), ("run>=8", "x_run", 8), ("run>=10", "x_run", 10), ("run>=12", "x_run", 12),
          ("m8>=8", "x_m8", 8), ("m8>=10", "x_m8", 10), ("m12>=12", "x_m12", 12),
          ("price moved>=3c in 120s", "m_dmid_120", 300), ("price moved>=5c in 120s", "m_dmid_120", 500),
          ("price moved>=8c in 120s", "m_dmid_120", 800)]
DRIFTS = ["yp_d120", "yp_d300", "yp_d600", "yp_dq", "yp_settle"]


def part2_events(df: pd.DataFrame, log: list) -> None:
    for ename, col, thr in EVENTS:
        first, sgn = onset(df, col, thr)
        m = market_rows(df[first].assign(dir=sgn[first]))
        for y in DRIFTS + ["yc_d600", "yc_settle"]:
            r = mean_effect(m.assign(v=m.dir * m[y]), "v")
            log.append({"part": "2 market reaction", "id": f"EV|{ename}|{y}",
                        "hypothesis": f"after {ename} the price keeps moving toward (+) or back from (-) the running side: {y}",
                        "metric": "mean signed mid change, pips (100 pips = 1 cent)", **r})
        if ename in ("run>=8", "m8>=8", "price moved>=5c in 120s"):
            rp = m.dir * (m.m_mid - 5000)
            cells = {"running side price < 35c": rp < -1500, "35c to 65c": (rp >= -1500) & (rp <= 1500), "> 65c": rp > 1500,
                     "first half": m.a_period <= 2, "third quarter": m.a_period == 3, "fourth quarter+": m.a_period >= 4,
                     "running side still trails": m.dir * m.a_margin < 0, "running side leads or ties": m.dir * m.a_margin >= 0}
            for cname, mask in cells.items():
                for y in ("yp_d600", "yp_settle"):
                    mm = m[mask]
                    r = mean_effect(mm.assign(v=mm.dir * mm[y]), "v")
                    log.append({"part": "2 market reaction (conditional)", "id": f"EVC|{ename}|{cname}|{y}",
                                "hypothesis": f"after {ename}, {cname}: {y}", "metric": "mean signed mid change, pips", **r})


def part2_signals(df: pd.DataFrame, log: list) -> None:
    m = market_rows(df)
    sig = dict(SIGNALS)
    sig["MK-pregap (pre-game logit minus current price logit)"] = ["mk_pre_gap"]
    sig["CTX-pre (pre-game strength)"] = ["a_pre_logit", "pre_x_time"]
    for sname, cols in sig.items():
        for y in MK_TARGETS:
            r = oof_gain(m, y, MK_CTX, cols)
            if len(cols) == 1:
                r["slope"] = clustered_slope(m, y, MK_CTX, cols[0])
            log.append({"part": "2 signal to drift", "id": f"SD|{sname}|{y}",
                        "hypothesis": f"{sname} predicts {y} beyond the market's own features",
                        "metric": "out-of-fold relative squared-error gain over market features", **r})


def part2_calibration(df: pd.DataFrame, log: list) -> None:
    m = df[df.eligible_market & np.isfinite(df.m_mid) & (df.a_n_poss >= 8) & (df.a_sec_rem >= 60)]
    fav = np.where(m.m_mid >= 5000, 1.0, -1.0)
    favp = np.where(m.m_mid >= 5000, m.m_mid, 10_000 - m.m_mid)
    m = m.assign(v=fav * m.yp_settle, favp=favp)
    for lo, hi in ((5000, 6000), (6000, 7000), (7000, 8000), (8000, 9000), (9000, 9500), (9500, 9950)):
        for pname, pm in (("first half", m.a_period <= 2), ("third quarter", m.a_period == 3), ("fourth quarter+", m.a_period >= 4)):
            mm = m[(m.favp >= lo) & (m.favp < hi) & pm]
            r = mean_effect(mm, "v")
            log.append({"part": "2 calibration", "id": f"CAL|fav {lo // 100}-{hi // 100}c|{pname}",
                        "hypothesis": f"favourite priced {lo // 100}-{hi // 100}c in the {pname} settles above (+) or below (-) its price",
                        "metric": "mean (settlement - mid) for the favourite, pips", **r})


# ----------------------------------------------------------------------------------------------- trade designs
def simulate(m: pd.DataFrame, side: np.ndarray, hold) -> pd.DataFrame:
    """One row per attempt. side: +1 buy home, -1 buy away. hold: 'settle' | 300 | 600. Two-sided print fills."""
    rows = []
    for r, s in zip(m.itertuples(index=False), side):
        nm = "home" if s > 0 else "away"
        px, sz = getattr(r, f"e_{nm}_px"), getattr(r, f"e_{nm}_sz")
        if not np.isfinite(px):
            rows.append({"game_id": r.game_id, "day": r.day, "state": "entry_unknown", "net": 0.0, "lots": 0.0, "px": np.nan})
            continue
        if hold == "settle":
            win = (r.yp_result_home == 1.0) == (s > 0)
            net, lots = X.settle_net(px, sz, win)
            rows.append({"game_id": r.game_id, "day": r.day, "state": "settled", "net": net, "lots": lots, "px": px})
        else:
            net, lots = X.roundtrip_net(px, sz, getattr(r, f"x{hold}_{nm}_px"), getattr(r, f"x{hold}_{nm}_sz"))
            rows.append({"game_id": r.game_id, "day": r.day, "state": "exit_unresolved" if net is None else "flat",
                         "net": 0.0 if net is None else net, "lots": lots, "px": px})
    return pd.DataFrame(rows, columns=["game_id", "day", "state", "net", "lots", "px"])


def design_result(att: pd.DataFrame, games: pd.DataFrame, n_decisions: int) -> dict:
    """Mean net dollars per ELIGIBLE game (games with no attempt count 0), day-block bootstrap, and all counts.
    Entries with no print evidence and unresolved exits count 0 in the mean and are reported."""
    per = att.groupby("game_id").net.sum() if len(att) else pd.Series(dtype=float)
    g = games.assign(value=games.game_id.map(per).fillna(0.0))
    r = bs.day_block_bootstrap(g, n_boot=N_BOOT, seed=SEED)
    known = att[att.state.isin(["settled", "flat"])] if len(att) else att
    f = fold_of(g.day)
    folds = {name: float(g.value[(f == name).to_numpy()].mean()) if (f == name).any() else None for name, _, _ in FOLDS}
    return {"games": int(len(g)), "days": int(g.day.nunique()), "decisions": int(n_decisions), "attempts": int(len(att)),
            "filled": int(len(known)), "full_lot_fills": float(round(known.lots.sum(), 2)) if len(known) else 0.0,
            "entry_unknown": int((att.state == "entry_unknown").sum()) if len(att) else 0,
            "exit_unresolved": int((att.state == "exit_unresolved").sum()) if len(att) else 0,
            "net_per_game": r["point"], "lo": r["lo_one_sided_975"], "hi": r["hi_one_sided_975"],
            "net_per_fill": float(known.net.mean()) if len(known) else None,
            "mean_entry_cents": float(known.px.mean() / 100) if len(known) else None, "folds": folds,
            "flag": bool(r["lo_one_sided_975"] > 0)}


def eligible_games(df: pd.DataFrame) -> pd.DataFrame:
    return df[df.eligible_market][["game_id", "day"]].drop_duplicates()


def first_per_game(m: pd.DataFrame) -> pd.DataFrame:
    return m.sort_values(["game_id", "recv_ns"]).groupby("game_id", as_index=False).head(1)


FILTERS = {"any price": lambda m, s: np.ones(len(m), bool),
           "extremes (bought side <=20c or >=80c)": lambda m, s: (np.where(s > 0, m.m_mid, 10_000 - m.m_mid) <= 2000) | (np.where(s > 0, m.m_mid, 10_000 - m.m_mid) >= 8000),
           "1-cent spread": lambda m, s: (m.m_spread > 0) & (m.m_spread <= 100)}


def part3(df: pd.DataFrame, log: list) -> None:
    games = eligible_games(df)
    for ename, col, thr in (EVENTS[1], EVENTS[2], EVENTS[4], EVENTS[8]):
        first, sgn = onset(df, col, thr)
        m0 = market_rows(df[first].assign(dir=sgn[first]))
        for way, mult in (("follow", 1.0), ("fade", -1.0)):
            for fname, ff in FILTERS.items():
                s0 = (m0.dir * mult).to_numpy()
                mm = m0[ff(m0, s0)]
                for hold in ("settle", 600, 300):
                    if hold != "settle":
                        mm2 = mm[mm.a_sec_rem >= hold + 150]
                    else:
                        mm2 = mm
                    one = first_per_game(mm2)
                    att = simulate(one, (one.dir * mult).to_numpy(), hold)
                    r = design_result(att, games, len(mm2))
                    log.append({"part": "3 trade designs", "id": f"TD|{way} {ename}|{fname}|hold {hold}",
                                "hypothesis": f"{way} the running side after {ename}, {fname}, hold {hold}, first qualifying decision per game, 10 contracts",
                                "metric": "mean net $ per eligible game (two-sided print fills, taker fees)", **r})


def _event_looks(m: pd.DataFrame, d: np.ndarray, tag: str, hyp: str, log: list, part: str,
                 ys=("yp_d600", "yc_d600", "yp_settle", "yc_settle")) -> None:
    for y in ys:
        r = mean_effect(m.assign(v=d * m[y]), "v")
        log.append({"part": part, "id": f"{tag}|{y}", "hypothesis": f"{hyp}: {y}", "metric": "mean signed change toward the named side, pips", **r})


def _design_looks(m: pd.DataFrame, d: np.ndarray, tag: str, hyp: str, games: pd.DataFrame, log: list, part: str,
                  holds=("settle",)) -> None:
    m = m.assign(dir=d)
    for hold in holds:
        mm = m if hold == "settle" else m[m.a_sec_rem >= hold + 150]
        one = first_per_game(mm)
        att = simulate(one, one.dir.to_numpy(), hold)
        log.append({"part": part, "id": f"{tag}|hold {hold}", "hypothesis": f"{hyp}, hold {hold}, first qualifying decision per game, 10 contracts",
                    "metric": "mean net $ per eligible game (two-sided print fills, taker fees)", **design_result(att, games, len(mm))})


def part4(df: pd.DataFrame, log: list) -> None:
    """Second round, written after reading the first round's tables (order of looks is part of the record)."""
    games = eligible_games(df)
    mk = market_rows(df)
    # --- A. favourite at an extreme price, hold to settlement (from the calibration table) ---
    fav = np.where(mk.m_mid >= 5000, 1.0, -1.0)
    favp = np.where(mk.m_mid >= 5000, mk.m_mid, 10_000 - mk.m_mid)
    for lo in (8000, 8500, 9000):
        for pname, pm in (("second half", mk.a_period >= 3), ("fourth quarter+", mk.a_period >= 4)):
            k = ((favp >= lo) & pm).to_numpy()
            _design_looks(mk[k], fav[k], f"TD2|buy favourite first at >={lo // 100}c|{pname}",
                          f"buy the favourite the first time its print mid is >= {lo // 100}c in the {pname}", games, log, "4A favourite designs")
    # --- B. quiet leading scorers / creator: does the price under-rate the team whose key players are quiet? ---
    for col, nm in (("x_stars_silent_diff", "both leading scorers quiet"), ("x_creator_silent_diff", "creator quiet"),
                    ("x_placebo_silent_diff", "placebo: fifth-ranked player quiet")):
        v = mk[col].to_numpy(float)
        k = np.isfinite(v) & (v != 0)
        first, sgn = onset(mk.assign(z=np.where(k, v, 0.0)), "z", 1.0)
        m = mk[first]
        d = sgn[first]
        _event_looks(m, d, f"EV2|{nm} (one team only), onset", f"toward the team whose {nm}", log, "4B quiet key players")
        for lab, mask in (("any time", np.ones(len(m), bool)), ("first three quarters", (m.a_period <= 3).to_numpy()),
                          ("bought side 20-80c", (np.abs(m.m_mid - 5000) <= 3000).to_numpy())):
            _design_looks(m[mask], d[mask], f"TD2|buy the team whose {nm}|{lab}", f"buy the team whose {nm} ({lab})", games, log,
                          "4B quiet key players (designs)")
    # --- C. fourth-quarter price momentum ---
    first, sgn = onset(df, "m_dmid_120", 500)
    m = market_rows(df[first].assign(dir=sgn[first]))
    m = m[m.a_period >= 4]
    _design_looks(m, m.dir.to_numpy(), "TD2|follow price moved>=5c in 120s|fourth quarter+", "follow a 5c move in the fourth quarter", games, log,
                  "4C fourth-quarter momentum")
    ext = (np.abs(m.m_mid - 5000) >= 3000).to_numpy()
    _design_looks(m[ext], m.dir.to_numpy()[ext], "TD2|follow price moved>=5c in 120s|fourth quarter+, price <=20c or >=80c",
                  "follow a 5c move in the fourth quarter at an extreme price", games, log, "4C fourth-quarter momentum")
    # --- D. the owner's third read as an event: trailing team with better looks and cold shooting ---
    q80 = df[df.day <= FOLDS[0][2]].x_xq_diff.abs().quantile(0.6)          # threshold from the first fold only
    for lead in (5, 10):
        home_tr = (mk.a_margin <= -lead) & (mk.x_xq_diff >= q80) & (mk.x_luck2_home < 0)
        away_tr = (mk.a_margin >= lead) & (mk.x_xq_diff <= -q80) & (mk.x_luck2_away < 0)
        z = np.where(home_tr, 1.0, np.where(away_tr, -1.0, 0.0))
        first, sgn = onset(mk.assign(z=z), "z", 1.0)
        m, d = mk[first], sgn[first]
        _event_looks(m, d, f"EV2|trailing by {lead}+ with better looks and cold shooting, onset", "toward the trailing team with better looks",
                     log, "4D better looks while behind")
        bb = df[df.eligible_basketball & (df.a_n_poss >= 8)]
        hb = (bb.a_margin <= -lead) & (bb.x_xq_diff >= q80) & (bb.x_luck2_home < 0)
        ab = (bb.a_margin >= lead) & (bb.x_xq_diff <= -q80) & (bb.x_luck2_away < 0)
        zb = np.where(hb, 1.0, np.where(ab, -1.0, 0.0))
        other_tr = np.where(bb.a_margin <= -lead, 1.0, np.where(bb.a_margin >= lead, -1.0, 0.0))
        for y in ("y2_m8", "y2_m16", "y2_mfinal"):
            a = mean_effect(bb[zb != 0].assign(v=zb[zb != 0] * bb[y][zb != 0]), "v")
            b = mean_effect(bb[(zb == 0) & (other_tr != 0)].assign(v=other_tr[(zb == 0) & (other_tr != 0)] * bb[y][(zb == 0) & (other_tr != 0)]), "v")
            a["other_trailing_mean"] = b.get("point")
            a["flag"] = False      # descriptive pair: compare with other_trailing_mean, not with zero
            log.append({"part": "4D better looks while behind", "id": f"EV2|trailing by {lead}+ flagged vs other trailing|{y}",
                        "hypothesis": f"flagged trailing teams (by {lead}+) beat other trailing teams on {y} (points for the trailing team; compare with the other-trailing mean {_fmt(b.get('point'), 3)})",
                        "metric": "mean margin for the trailing team, points", **a})
        _design_looks(m, d, f"TD2|buy trailing team (by {lead}+) with better looks", "buy the trailing team with better looks and cold shooting",
                      games, log, "4D better looks while behind (design)")
    # --- E. stop-then-ball: the 120 s print drift toward the team that just got a stop, costed ---
    for src in ("steal", "dreb"):
        k = (mk[f"x_src_{src}"] != 0).to_numpy()
        m, d = mk[k], mk[f"x_src_{src}"].to_numpy()[k]
        _design_looks(m, d, f"TD2|buy the team that just got the ball by {src}", f"buy the team that just got the ball by {src}", games, log,
                      "4E after a stop (designs)", holds=(300, 600, "settle"))
    # --- F. non-linear model on every cue (gradient-boosted trees), out of fold ---
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
    except Exception:      # research extra not installed
        return
    cols = SIGNALS["ALL (every cue above)"]
    for rows, ctx, ys, tag in ((df[df.eligible_basketball & (df.a_n_poss >= 8)], BB_CTX, ("y2_m8", "y2_mfinal"), "BB"),
                               (mk, MK_CTX, ("yp_d600", "yp_settle"), "SD")):
        for y in ys:
            d = rows[np.isfinite(rows[y].to_numpy(float))]
            parts, pf = [], {}
            for name, lo, hi in FOLDS[1:]:
                tr, te = d[d.day < lo], d[(d.day >= lo) & (d.day <= hi)]
                kw = dict(max_iter=150, learning_rate=0.05, max_leaf_nodes=8, min_samples_leaf=200, l2_regularization=1.0, random_state=0)
                g0 = HistGradientBoostingRegressor(**kw).fit(tr[ctx], tr[y])
                g1 = HistGradientBoostingRegressor(**kw).fit(tr[ctx + cols], tr[y])
                e0 = (te[y].to_numpy(float) - g0.predict(te[ctx])) ** 2
                e1 = (te[y].to_numpy(float) - g1.predict(te[ctx + cols])) ** 2
                pf[name] = float((e0 - e1).sum() / e0.sum())
                parts.append(pd.DataFrame({"day": te.day.to_numpy(), "g": e0 - e1, "b": e0}))
            p = pd.concat(parts)
            r = ratio_boot(p.day.to_numpy(), p.g.to_numpy(), p.b.to_numpy())
            pos = sum(1 for v in pf.values() if v > 0)
            log.append({"part": "4F boosted trees", "id": f"{tag}|GBT all cues|{y}", "hypothesis": f"boosted trees on context plus every cue beat boosted trees on context for {y}",
                        "metric": "out-of-fold relative squared-error gain", "n": int(len(p)), "days": r["n_days"], "rel_gain": r["point"],
                        "lo": r["lo"], "hi": r["hi"], "folds": pf, "folds_positive": pos, "flag": bool(r["lo"] > 0 and pos == 3)})


def part5(df: pd.DataFrame, log: list) -> None:
    """Third round, written after reading rounds one and two."""
    games = eligible_games(df)
    # --- A. fade a run by the underdog: buy the favourite after the underdog's burst, hold to settlement ---
    for ename, col, thr in (EVENTS[4], EVENTS[1], EVENTS[8]):
        first, sgn = onset(df, col, thr)
        m = market_rows(df[first].assign(dir=sgn[first]))
        for cut in (3500, 2500):
            k = (m.dir * (m.m_mid - 5000) < -(5000 - cut)).to_numpy()
            _design_looks(m[k], -m.dir.to_numpy()[k], f"TD3|fade underdog burst ({ename}, underdog < {cut // 100}c)",
                          f"after {ename} by a team priced below {cut // 100}c, buy the favourite", games, log, "5A fade underdog bursts (designs)")
    # --- B. follow a 5c move in a close game ---
    first, sgn = onset(df, "m_dmid_120", 500)
    m = market_rows(df[first].assign(dir=sgn[first]))
    close = (np.abs(m.m_mid - 5000) <= 1500).to_numpy()
    _design_looks(m[close], m.dir.to_numpy()[close], "TD3|follow price moved>=5c in 120s|35-65c", "follow a 5c move while the price is 35-65c",
                  games, log, "5B momentum in close games (designs)")
    k = close & (m.a_period >= 4).to_numpy()
    _design_looks(m[k], m.dir.to_numpy()[k], "TD3|follow price moved>=5c in 120s|35-65c, fourth quarter+",
                  "follow a 5c move in the fourth quarter while the price is 35-65c", games, log, "5B momentum in close games (designs)")
    # --- C. what the run was made of: shot quality and stops, or hot shooting ---
    bb = df[df.eligible_basketball & (df.a_n_poss >= 8)]
    first, sgn = onset(bb, "x_m8", 8)
    m = bb[first].assign(dir=sgn[first])
    luck_run = np.where(m.dir > 0, m.x_luck2_home, m.x_luck2_away)
    chain_run = np.where(m.dir > 0, m.x_chain_home, m.x_chain_away)
    xq_run = m.dir * m.x_xq_diff
    cut_l = float(np.nanmedian(luck_run[(m.day <= FOLDS[0][2]).to_numpy()]))
    cells = {"hot shooting (running side's luck2 above the first-fold median)": luck_run > cut_l,
             "not hot shooting": luck_run <= cut_l,
             "built on stops (3+ stop-then-score in last 6)": chain_run >= 3, "not built on stops": chain_run < 3,
             "running side has the better shot value": xq_run > 0, "running side has the worse shot value": xq_run <= 0}
    for cname, mask in cells.items():
        mm = m[np.asarray(mask, bool)]
        for y in ("y2_m8", "y2_m16", "y2_mq"):
            r = mean_effect(mm.assign(v=mm.dir * mm[y]), "v")
            log.append({"part": "5C what the run was made of", "id": f"EV3|m8>=8, {cname}|{y}",
                        "hypothesis": f"after m8>=8, {cname}: {y} toward the running side", "metric": "mean margin toward the running side, points", **r})
        mk = market_rows(mm)
        _event_looks(mk, mk.dir.to_numpy(), f"EV3|m8>=8, {cname}", f"after m8>=8, {cname}: price toward the running side", log,
                     "5C what the run was made of (price)", ys=("yc_d600", "yp_settle"))


def burst_onsets(df: pd.DataFrame) -> pd.DataFrame:
    """Decisions at which a burst starts: 8+ unanswered points, or +8 or more over the last eight possessions
    (whichever fires; direction = the bursting side). Market-eligible rows only."""
    f1, s1 = onset(df, "x_m8", 8)
    f2, s2 = onset(df, "x_run", 8)
    d = np.where(f1, s1, s2)
    return market_rows(df[f1 | f2].assign(dir=d[f1 | f2]))


HOT_CUT = 0.25      # running side's luck2 (points per possession above shot value, last 10); a round number set before this look (first-fold median: 0.36)


def part6(df: pd.DataFrame, log: list) -> None:
    """Fourth round: the exact designs considered for freezing (so their exploration numbers are on record)."""
    games = eligible_games(df)
    m = burst_onsets(df)
    k = (m.dir * (m.m_mid - 5000) < -1500).to_numpy()
    _design_looks(m[k], -m.dir.to_numpy()[k], "TD4|fade underdog burst (m8>=8 or run>=8, underdog < 35c)",
                  "after a burst (m8>=8 or run>=8) by a team priced below 35c, buy the favourite", games, log, "6 designs considered for freezing")
    f1, s1 = onset(df, "x_m8", 8)
    m = market_rows(df[f1].assign(dir=s1[f1]))
    luck = np.where(m.dir > 0, m.x_luck2_home, m.x_luck2_away)
    for nm, k in (("hot shooting", luck > HOT_CUT), ("not hot shooting", luck <= HOT_CUT)):
        _design_looks(m[k], m.dir.to_numpy()[k], f"TD4|follow m8>=8 burst, {nm} (luck2 {'>' if nm == 'hot shooting' else '<='} {HOT_CUT})",
                      f"after m8>=8 with {nm}, buy the running side", games, log, "6 designs considered for freezing")


def creator_precision() -> dict:
    """H-A step 1: how often does `creator silent` mean `creator not on the floor`? Checked on the exploration
    games that carry substitution events (statsperform). Features only; no outcome is read."""
    from . import feat002 as F
    from .backfill import _pbp_with_wall, iter_event_dirs, load_raw_game, ticker_date

    lo, hi = X.BLOCKS["explore"]
    tables = X.load_tables()
    ctx = X.build_roles(X.ROOT, hi)
    tp = fp = fn = tn = games = 0
    ptp = pfp = pfn = 0          # the same counts for creators who appear in the game
    for d in iter_event_dirs(X.ROOT):
        ev = os.path.basename(d)
        if not (lo <= (ticker_date(ev) or "") <= hi):
            continue
        raw = load_raw_game(d)
        if raw.provider() != "statsperform":
            continue
        plays = _pbp_with_wall(raw)
        subs = [F.substitution(p) for p, _ in plays]
        if sum(1 for x in subs if x) < 10:
            continue
        roles = (ctx.get(ev) or {}).get("roles") or {}
        first_sub: dict = {}
        for x in subs:
            if x:
                first_sub.setdefault((x[0], x[1]), "in")
                first_sub.setdefault((x[0], x[2]), "out")
        games += 1
        appears = {(sd, nm) for p, _ in plays for _, sd, nm in F.players_in_event(p)} | set(first_sub)
        for recv, tidx, events, red in F.iter_decisions(plays):
            f = F.decision_features(events, red, tidx, tables, roles)
            for side in ("home", "away"):
                r = roles.get(side)
                s = f.get(f"x_creator_silent_{side}")
                if r is None or s is None:
                    continue
                c = r["creator"]
                # starter (first seen leaving) or never substituted; a creator who never appears is not playing
                on = (side, c) in appears and first_sub.get((side, c), "out") == "out"
                for e in events:
                    x = F.substitution(e)
                    if x and x[0] == side:
                        if x[1] == c:
                            on = True
                        elif x[2] == c:
                            on = False
                if (side, c) in appears:
                    ptp += int(s == 1.0 and not on)
                    pfp += int(s == 1.0 and on)
                    pfn += int(s == 0.0 and not on)
                if s == 1.0 and not on:
                    tp += 1
                elif s == 1.0 and on:
                    fp += 1
                elif s == 0.0 and not on:
                    fn += 1
                else:
                    tn += 1
    return {"games": games, "silent_and_off": tp, "silent_but_on": fp, "not_silent_but_off": fn, "not_silent_and_on": tn,
            "precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None,
            "off_floor_rate": (tp + fn) / max(1, tp + fp + fn + tn),
            "played_only_precision": ptp / (ptp + pfp) if ptp + pfp else None,
            "played_only_recall": ptp / (ptp + pfn) if ptp + pfn else None}


def break_even(df: pd.DataFrame) -> list[dict]:
    """Cost of each design by price level of the bought side: fee legs from runmon.fees, measured entry slippage
    (two-sided fill price minus mid) and measured exit slippage. Break-even = the favourable move needed."""
    m = market_rows(df)
    out = []
    for lo, hi in ((500, 2000), (2000, 3500), (3500, 6500), (6500, 8000), (8000, 9500)):
        rows = []
        for nm, sign in (("home", 1), ("away", -1)):
            mid = m.m_mid if sign > 0 else 10_000 - m.m_mid
            k = (mid >= lo) & (mid < hi)
            rows.append(pd.DataFrame({"mid": mid[k], "slip": (m[f"e_{nm}_px"] - mid)[k], "spread": m.m_spread[k],
                                      "xslip": (mid - m[f"x600_{nm}_px"] + sign * m.yp_d600)[k]}))
        a = pd.concat(rows)
        pc = float(a.mid.mean() / 100)
        fee = X.fee_cents(pc)
        slip = float(a.slip.mean() / 100)
        xslip = float(a.xslip.mean() / 100)
        out.append({"bought_side_price": f"{lo // 100}-{hi // 100}c", "mean_price_c": round(pc, 1), "fee_leg_c": round(fee, 2),
                    "entry_slip_c": round(slip, 2), "exit_slip_c": round(xslip, 2),
                    "median_print_spread_c": float(a.spread.median() / 100),
                    "entry_evidence_rate": round(float(a.slip.notna().mean()), 3),
                    "break_even_hold_to_settlement_c": round(fee + slip, 2),
                    "break_even_round_trip_600s_c": round(2 * fee + slip + xslip, 2)})
    return out


# ----------------------------------------------------------------------------------------------- output
def _fmt(x, nd=4):
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{nd}g}"


def render(res: dict) -> str:
    log = res["log"]
    L = ["# Experiment 002 exploration ledger", "",
         "Generated by `python -m runmon.exp002 explore` from games dated 2026-10-20 to 2026-11-30 only. Every hypothesis",
         "looked at is listed, with its result, so the number of looks is on record. Nothing in this file is a verdict.",
         "A flagged row is a candidate for the check, not a finding. Price numbers are print-based scenarios.", "",
         f"Looks in this run: **{len(log)}**. Flagged: **{sum(1 for r in log if r.get('flag'))}**. With this many looks, "
         f"about {0.025 * len(log):.0f} flags are expected from noise alone (each flag needs a one-sided 97.5% bound "
         "and agreement across date folds).", "",
         "Folds: F0 2026-10-20..11-08, F1 11-09..11-15, F2 11-16..11-22, F3 11-23..11-30. Out-of-fold rows train on the",
         "dates before F1, F2 and F3 and test on each. Intervals resample whole game days (2,000 draws).", ""]
    for part in sorted({r["part"] for r in log}):
        rows = [r for r in log if r["part"] == part]
        L += [f"## Part {part}", "", f"{len(rows)} looks, {sum(1 for r in rows if r.get('flag'))} flagged. Metric: {rows[0]['metric']}.", ""]
        if "rel_gain" in rows[0]:
            L += ["| id | relative gain | 95% interval | F1 | F2 | F3 | adjusted slope per SD (t) | rows | flag |", "|---|---|---|---|---|---|---|---|---|"]
            for r in rows:
                f = r.get("folds") or {}
                s = r.get("slope") or {}
                L.append(f"| {r['id']} | {_fmt(r.get('rel_gain'), 3)} | [{_fmt(r.get('lo'), 3)}, {_fmt(r.get('hi'), 3)}] | "
                         f"{_fmt(f.get('F1'), 2)} | {_fmt(f.get('F2'), 2)} | {_fmt(f.get('F3'), 2)} | "
                         f"{_fmt(s.get('slope'), 3)} ({_fmt(s.get('t'), 2)}) | {r.get('n')} | {'FLAG' if r.get('flag') else ''} |")
        elif "net_per_game" in rows[0]:
            L += ["| id | net $ per eligible game | bounds | per filled attempt | games | days | decisions | attempts | filled | full-lot fills | entry unknown | exit unresolved | F0 | F1 | F2 | F3 | flag |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
            for r in rows:
                f = r.get("folds") or {}
                L.append(f"| {r['id']} | {_fmt(r['net_per_game'], 3)} | [{_fmt(r['lo'], 3)}, {_fmt(r['hi'], 3)}] | {_fmt(r['net_per_fill'], 3)} | "
                         f"{r['games']} | {r['days']} | {r['decisions']} | {r['attempts']} | {r['filled']} | {r['full_lot_fills']} | "
                         f"{r['entry_unknown']} | {r['exit_unresolved']} | " + " | ".join(_fmt(f.get(k), 2) for k in ("F0", "F1", "F2", "F3"))
                         + f" | {'FLAG' if r.get('flag') else ''} |")
        else:
            L += ["| id | mean | 95% interval | F0 | F1 | F2 | F3 | decisions | games | days | flag |", "|---|---|---|---|---|---|---|---|---|---|---|"]
            for r in rows:
                f = r.get("folds") or {}
                L.append(f"| {r['id']} | {_fmt(r.get('point'), 3)} | [{_fmt(r.get('lo'), 3)}, {_fmt(r.get('hi'), 3)}] | "
                         + " | ".join(_fmt(f.get(k), 3) for k in ("F0", "F1", "F2", "F3"))
                         + f" | {r.get('n')} | {r.get('games')} | {r.get('days')} | {'FLAG' if r.get('flag') else ''} |")
        L.append("")
    L += ["## Break-even moves by design (cents per contract)", "",
          "Fee legs from `runmon/fees.py` (10 contracts, direct-member grid). Slippage is measured: two-sided print fill price",
          "minus the print mid at the decision, and the same at the exit 600 s later.", "",
          "| bought side price | fee per leg | entry slip | exit slip | median print spread | entry evidence rate | break-even, hold to settlement | break-even, 600 s round trip |",
          "|---|---|---|---|---|---|---|---|"]
    for b in res["break_even"]:
        L.append(f"| {b['bought_side_price']} | {b['fee_leg_c']} | {b['entry_slip_c']} | {b['exit_slip_c']} | {b['median_print_spread_c']} | "
                 f"{b['entry_evidence_rate']} | {b['break_even_hold_to_settlement_c']} | {b['break_even_round_trip_600s_c']} |")
    L.append("")
    L += ["## Looks outside the battery (also counted)", "",
          "- The first run of rounds one to three (469 looks) used a context that mis-stated who has the first fresh possession when a",
          "  possession was already under way. Run-state and start-source cues then looked strong at one possession (for example t = 45 for",
          "  the unanswered run). `a_fresh_off` was added to the context and everything was re-run before anything was selected. The",
          "  tables above are the corrected run.",
          "- By hand, 32 means: signed print-mid and candle-quote changes (120 s to settlement) toward the team that has the ball after a",
          "  steal, a dead-ball turnover, a defensive rebound or a score. Print mids move 1.3 to 1.6 cents toward the team that got the stop",
          "  within 120 s and stay there; candle quotes taken from the first minute close after the decision move 0.0 to 0.2 cents; the",
          "  two-sided fill price is already 1.1 to 1.4 cents above the print mid. So that drift is the print mid being stale by a few",
          "  seconds, not a move that can be bought. Section 4E costs it.",
          "- The creator-silence precision check was run three times (a bug in the on-floor truth for creators who did not play).",
          "- By hand, 15 numbers: the boosted-tree rest-of-game row (+5.1%, three folds positive, not flagged) was split by cue group and",
          "  fold. The gain is against a poor baseline: boosted trees on context have a squared error of 130.7, 105.4 and 104.6 in the three",
          "  folds against 106.7, 101.2 and 97.3 for ridge on context, so trees with every cue are still worse than the ridge context",
          "  model. No cue group is positive in all three folds by more than 2.6% of that weaker baseline. Not a signal.", ""]
    cp = res.get("creator_precision") or {}
    if cp:
        L += ["## H-A step 1: does `creator silent` mean `creator off the floor`?", "",
              f"Checked on the {cp['games']} exploration games that carry substitution events (features only, no outcome read). "
              f"Silent and off: {cp['silent_and_off']}; silent but on the floor: {cp['silent_but_on']}; not silent but off: "
              f"{cp['not_silent_but_off']}; not silent and on: {cp['not_silent_and_on']}. Precision {_fmt(cp.get('precision'), 3)}, "
              f"recall {_fmt(cp.get('recall'), 3)}; the creator is off the floor in {_fmt(cp.get('off_floor_rate'), 3)} of decisions. "
              f"Counting only creators who appear in the game (two of the creators did not play at all, which makes them "
              f"silent all game): precision {_fmt(cp.get('played_only_precision'), 3)}, recall {_fmt(cp.get('played_only_recall'), 3)}. "
              "The on-floor truth is rebuilt from substitution events and is itself imperfect (about 5% of named live events are by "
              "players tracked as off). The registry's rule was: below 70% precision, stop.", ""]
    return "\n".join(L)


def main(extra=None) -> dict:
    df = load()
    log: list = []
    part1(df, log)
    part2_events(df, log)
    part2_signals(df, log)
    part2_calibration(df, log)
    part3(df, log)
    part4(df, log)
    part5(df, log)
    part6(df, log)
    if extra is not None:
        extra(df, log)
    res = {"block": list(X.BLOCKS["explore"]), "rows": int(len(df)), "games": int(df.game_id.nunique()),
           "eligible_market_games": int(df[df.eligible_market].game_id.nunique()), "log": log, "break_even": break_even(df), "creator_precision": creator_precision()}
    os.makedirs(os.path.join(X.EXP_DIR, "results"), exist_ok=True)
    json.dump(res, open(os.path.join(X.EXP_DIR, "results", "explore.json"), "w"), indent=1, default=float)
    open(os.path.join(X.EXP_DIR, "exploration_log.md"), "w").write(render(res))
    print(len(log), "looks,", sum(1 for r in log if r.get("flag")), "flagged")
    return res


if __name__ == "__main__":
    main()
