"""Point, probabilistic and calibration metrics (numpy only)."""
from __future__ import annotations

import math

import numpy as np


def _a(x):
    return np.asarray(x, dtype=float)


def mae(y, pred) -> float:
    """Mean absolute error."""
    return float(np.mean(np.abs(_a(y) - _a(pred))))


def rmse(y, pred) -> float:
    """Root mean squared error."""
    return float(np.sqrt(np.mean((_a(y) - _a(pred)) ** 2)))


def bias(y, pred) -> float:
    """Mean signed error, mean(pred - y). Positive = over-prediction."""
    return float(np.mean(_a(pred) - _a(y)))


def brier(y_bin, p) -> float:
    """Brier score: mean((p - y)^2). Lower is better."""
    return float(np.mean((_a(p) - _a(y_bin)) ** 2))


def brier_skill(y_bin, p, p_ref) -> float:
    """1 - Brier(p)/Brier(p_ref). Positive = better than the reference."""
    ref = brier(y_bin, p_ref)
    if ref == 0.0:
        return 0.0 if brier(y_bin, p) == 0.0 else -math.inf
    return float(1.0 - brier(y_bin, p) / ref)


def log_loss(y_bin, p, eps: float = 1e-15) -> float:
    """Binary log loss with probabilities clipped to [eps, 1-eps]."""
    y = _a(y_bin)
    q = np.clip(_a(p), eps, 1.0 - eps)
    return float(-np.mean(y * np.log(q) + (1.0 - y) * np.log(1.0 - q)))


def calibration_table(y_bin, p, n_bins: int = 10, strategy: str = "quantile") -> list[dict]:
    """Reliability table. strategy 'quantile' (equal count) or 'uniform' (equal width on [0,1]).

    Returns a list of dict(bin_lo, bin_hi, n, mean_pred, obs_rate); empty bins are omitted.
    bin_lo/bin_hi are the min/max predictions actually inside the bin for 'quantile',
    and the edges for 'uniform'.
    """
    y, q = _a(y_bin), _a(p)
    if y.shape != q.shape:
        raise ValueError("shape mismatch")
    if strategy == "quantile":
        order = np.argsort(q, kind="stable")
        groups = [g for g in np.array_split(order, n_bins) if len(g)]
        out = []
        for g in groups:
            out.append(dict(bin_lo=float(q[g].min()), bin_hi=float(q[g].max()), n=int(len(g)),
                            mean_pred=float(q[g].mean()), obs_rate=float(y[g].mean())))
        return out
    if strategy == "uniform":
        edges = np.linspace(0.0, 1.0, n_bins + 1)
        idx = np.clip(np.digitize(q, edges[1:-1], right=False), 0, n_bins - 1)
        out = []
        for b in range(n_bins):
            m = idx == b
            if m.any():
                out.append(dict(bin_lo=float(edges[b]), bin_hi=float(edges[b + 1]), n=int(m.sum()),
                                mean_pred=float(q[m].mean()), obs_rate=float(y[m].mean())))
        return out
    raise ValueError(f"unknown strategy {strategy!r}")


def expected_calibration_error(y_bin, p, n_bins: int = 10, strategy: str = "quantile") -> float:
    """ECE = sum_b (n_b/N) * |obs_rate_b - mean_pred_b|."""
    tab = calibration_table(y_bin, p, n_bins, strategy)
    n = sum(r["n"] for r in tab)
    return float(sum(r["n"] / n * abs(r["obs_rate"] - r["mean_pred"]) for r in tab))


def interval_coverage(y, lo, hi) -> dict:
    """Fraction of y inside [lo, hi] (inclusive) and mean interval width."""
    y, lo, hi = _a(y), _a(lo), _a(hi)
    return dict(coverage=float(np.mean((y >= lo) & (y <= hi))), mean_width=float(np.mean(hi - lo)))


def _phi(z):
    return np.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


def _Phi(z):
    from math import erf
    return 0.5 * (1.0 + np.vectorize(erf)(z / math.sqrt(2.0)))


def crps_normal(y, mu, sd) -> float:
    """Mean closed-form CRPS of N(mu, sd^2) against y (lower is better).

    CRPS = sd * ( z*(2*Phi(z)-1) + 2*phi(z) - 1/sqrt(pi) ),  z = (y-mu)/sd.
    """
    y, mu, sd = np.broadcast_arrays(_a(y), _a(mu), _a(sd))
    if np.any(sd <= 0):
        raise ValueError("sd must be positive")
    z = (y - mu) / sd
    c = sd * (z * (2.0 * _Phi(z) - 1.0) + 2.0 * _phi(z) - 1.0 / math.sqrt(math.pi))
    return float(np.mean(c))


def paired_diff(per_unit_a, per_unit_b) -> dict:
    """Paired comparison of per-unit losses. diff = a - b per unit.

    Returns mean_a, mean_b, mean_diff, sd_diff, se_diff, n. For losses, mean_diff < 0 means a is better.
    """
    a, b = _a(per_unit_a), _a(per_unit_b)
    if a.shape != b.shape:
        raise ValueError("shape mismatch")
    d = a - b
    n = len(d)
    sd = float(np.std(d, ddof=1)) if n > 1 else float("nan")
    return dict(mean_a=float(a.mean()), mean_b=float(b.mean()), mean_diff=float(d.mean()),
                sd_diff=sd, se_diff=sd / math.sqrt(n) if n > 1 else float("nan"), n=n)
