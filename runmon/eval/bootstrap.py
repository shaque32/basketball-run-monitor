"""Day-block bootstrap for per-game dollar results (numpy only).

Tables are mappings of column -> sequence (dict, pandas DataFrame) or a list of row dicts.
Resampling unit is the game DAY (or circular block of block_days consecutive game days), so
within-day dependence between games is preserved.
"""
from __future__ import annotations

import math

import numpy as np


def _cols(table, names):
    if isinstance(table, (list, tuple)):
        return {n: [r[n] for r in table] for n in names}
    return {n: list(table[n]) for n in names}


def _day_arrays(table, value_cols):
    """Aggregate to per-day sums and counts. Returns (days, counts, {col: sums})."""
    c = _cols(table, ["day", "game_id"] + list(value_cols))
    days = sorted(set(c["day"]))
    pos = {d: i for i, d in enumerate(days)}
    counts = np.zeros(len(days))
    sums = {v: np.zeros(len(days)) for v in value_cols}
    for k, d in enumerate(c["day"]):
        i = pos[d]
        counts[i] += 1
        for v in value_cols:
            sums[v][i] += float(c[v][k])
    return days, counts, sums


def _indices(n_days, n_boot, block_days, rng):
    """(n_boot, n_days) resampled day indices; circular contiguous blocks of block_days."""
    if block_days <= 1:
        return rng.integers(0, n_days, size=(n_boot, n_days))
    nb = math.ceil(n_days / block_days)
    starts = rng.integers(0, n_days, size=(n_boot, nb))
    idx = (starts[:, :, None] + np.arange(block_days)[None, None, :]) % n_days
    return idx.reshape(n_boot, -1)[:, :n_days]


def _stat(S, N, idx, stat):
    s = S[idx].sum(axis=1)
    if stat == "mean_per_game":
        return s / N[idx].sum(axis=1)
    if stat == "mean_per_day":
        return s / idx.shape[1]
    raise ValueError(f"unknown stat {stat!r}")


def _point(S, N, stat):
    return float(S.sum() / N.sum()) if stat == "mean_per_game" else float(S.sum() / len(S))


def _summ(point, boot, n_days, n_games):
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return dict(point=point, lo_one_sided_975=float(lo), hi_one_sided_975=float(hi),
                two_sided_95=(float(lo), float(hi)), n_days=n_days, n_games=n_games,
                boot_sd=float(np.std(boot, ddof=1)))


def day_block_bootstrap(table, stat: str = "mean_per_game", n_boot: int = 10000, seed: int = 0,
                        block_days: int = 1, value: str = "value") -> dict:
    """Bootstrap the mean of `value` per game (or per day) resampling whole days.

    table: columns day, game_id, value (one row per eligible game, zeros included).
    lo_one_sided_975 is the 2.5th percentile (a one-sided 97.5% lower bound); hi_one_sided_975 the
    97.5th percentile; two_sided_95 the pair. block_days>1 uses circular blocks of consecutive game days.
    """
    days, N, S = _day_arrays(table, [value])
    rng = np.random.default_rng(seed)
    idx = _indices(len(days), n_boot, block_days, rng)
    boot = _stat(S[value], N, idx, stat)
    return _summ(_point(S[value], N, stat), boot, len(days), int(N.sum()))


def paired_day_block_bootstrap(table, stat: str = "mean_per_game", n_boot: int = 10000, seed: int = 0,
                               block_days: int = 1, a: str = "a", b: str = "b") -> dict:
    """Paired bootstrap using the SAME resampled days for policies a and b.

    Returns dict(a=..., b=..., diff=...) of the same summaries as day_block_bootstrap, plus
    both_lower_bounds_positive = lo(a) > 0 and lo(a-b) > 0 (the two primary-claim test).
    """
    days, N, S = _day_arrays(table, [a, b])
    rng = np.random.default_rng(seed)
    idx = _indices(len(days), n_boot, block_days, rng)
    ng = int(N.sum())
    out = {}
    for name, arr in (("a", S[a]), ("b", S[b]), ("diff", S[a] - S[b])):
        out[name] = _summ(_point(arr, N, stat), _stat(arr, N, idx, stat), len(days), ng)
    out["both_lower_bounds_positive"] = bool(out["a"]["lo_one_sided_975"] > 0 and out["diff"]["lo_one_sided_975"] > 0)
    return out


def enough_blocks(n_days: int, minimum: int = 20, block_days: int = 1):
    """(ok, message). Independent blocks = n_days // block_days must reach `minimum`."""
    n = n_days // max(1, block_days)
    if n >= minimum:
        return True, f"{n} independent blocks (>= {minimum})"
    return False, (f"only {n} independent blocks of {block_days} day(s) (< {minimum}); "
                   "bootstrap intervals are unreliable, treat result as inconclusive")


def leave_out_sensitivity(table, n_boot: int = 2000, seed: int = 0, value: str = "value",
                          block_days: int = 1) -> dict:
    """Bootstrap results for: full data, without the best day (largest day total), without the 5 best games."""
    c = _cols(table, ["day", "game_id", value])
    n = len(c["day"])
    v = np.array([float(x) for x in c[value]])
    totals: dict = {}
    for d, x in zip(c["day"], v):
        totals[d] = totals.get(d, 0.0) + x
    best_day = max(totals, key=lambda k: totals[k])
    keep_day = [i for i in range(n) if c["day"][i] != best_day]
    top5 = set(np.argsort(-v, kind="stable")[:5].tolist())
    keep_g = [i for i in range(n) if i not in top5]

    def run(keep):
        t = {"day": [c["day"][i] for i in keep], "game_id": [c["game_id"][i] for i in keep],
             "value": [v[i] for i in keep]}
        if not keep:
            return None
        return day_block_bootstrap(t, n_boot=n_boot, seed=seed, block_days=block_days)

    return dict(full=run(list(range(n))), without_best_day=run(keep_day), best_day=best_day,
                without_top5_games=run(keep_g))
