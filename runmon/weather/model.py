"""Forecast bulletin -> probability of each whole-degree maximum, calibrated on earlier days only."""
from __future__ import annotations

import datetime as dt

import numpy as np
from scipy import optimize, stats

from . import nbm

Z90 = 2.5631          # 10-90% width of a normal in standard deviations
MIN_SPREAD = 0.8      # degrees; percentiles are whole degrees, so a narrower reported spread is rounding
HALF_LIFE = 60.0      # days, weight of older days in the fit
BIAS_SD = 1.0         # degrees, prior spread of a city's bias around the pooled one
SPEC = {"D1": dict(day_offset=-1, hour=19, nbp=(-1, 13), nbh=None), "D2": dict(day_offset=0, hour=15, nbp=(0, 7), nbh=(0, 13))}


def decision_time(day: dt.date, which: str) -> dt.datetime:
    s = SPEC[which]
    return dt.datetime.combine(day + dt.timedelta(days=s["day_offset"]), dt.time(s["hour"]), dt.timezone.utc)


def features(day: dt.date, station: str, which: str, fetch=nbm.fetch) -> dict:
    """Median, spread and (D2) hourly maximum, from files public before the decision. Raises NotYetPublished otherwise."""
    s, t = SPEC[which], decision_time(day, which)
    off, hh = s["nbp"]
    b = nbm.usable(fetch(day + dt.timedelta(days=off), hh, "nbptx"), t)
    q = nbm.day_max(nbm.parse_nbp(b[station]), day)
    if q is None:
        raise ValueError(f"no maximum for {day} in the bulletin")
    f = {"med": float(q[50]), "spread": max(MIN_SPREAD, (q[90] - q[10]) / Z90), "upd": 0.0}
    if s["nbh"]:
        off, hh = s["nbh"]
        b = nbm.usable(fetch(day + dt.timedelta(days=off), hh, "nbhtx"), t)
        end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(6), dt.timezone.utc)
        f["upd"] = max(v for k, v in nbm.parse_hourly(b[station]).items() if k <= end) - f["med"]
    return f


def _loc_scale(theta, X):
    n = X["n_city"]
    loc = X["med"] + theta[0] + theta[3:3 + n][X["city"]] + theta[2] * X["upd"]
    return loc, np.exp(theta[1] + theta[3 + n] * np.log(X["spread"]))


def _cdf(z, df):
    return stats.norm.cdf(z) if df is None else stats.t.cdf(z, df)


def fit(X: dict, y, age_days, df=None, start=None):
    """Weighted maximum likelihood with whole-degree bins. X: med, spread, upd, city (index), n_city."""
    w = 0.5 ** (np.asarray(age_days, float) / HALF_LIFE)
    n = X["n_city"]
    use_upd = bool(np.any(X["upd"] != 0))

    def nll(th):
        loc, sc = _loc_scale(th, X)
        p = _cdf((y + 0.5 - loc) / sc, df) - _cdf((y - 0.5 - loc) / sc, df)
        pen = 0.5 * np.sum((th[3:3 + n] / BIAS_SD) ** 2) + 0.5 * ((th[3 + n] - 1) / 0.5) ** 2
        return -np.sum(w * np.log(np.maximum(p, 1e-12))) + pen + (0.0 if use_upd else 50 * th[2] ** 2)

    th0 = np.concatenate([[0.0, 0.0, 0.5 if use_upd else 0.0], np.zeros(n), [1.0]]) if start is None else start
    return optimize.fmin_l_bfgs_b(nll, th0, approx_grad=True)[0]


def interval_prob(theta, f: dict, city: int, n_city: int, lo, hi, df=None) -> float:
    """P(lo <= whole-degree maximum <= hi); None means open-ended."""
    X = {"med": np.array([f["med"]]), "spread": np.array([f["spread"]]), "upd": np.array([f["upd"]]),
         "city": np.array([city]), "n_city": n_city}
    loc, sc = _loc_scale(theta, X)
    a = 0.0 if lo is None else _cdf((lo - 0.5 - loc[0]) / sc[0], df)
    b = 1.0 if hi is None else _cdf((hi + 0.5 - loc[0]) / sc[0], df)
    return float(b - a)


def walk_forward(rows: list, cities: list, first: dt.date, df=None, lag_days: int = 2) -> dict:
    """rows: {day, city, y (or None), med, spread, upd}. {day: theta} for every day >= first, each fitted only on rows whose
    observed day is at most `lag_days` before the event day."""
    out, th = {}, None
    ci = {c: i for i, c in enumerate(cities)}
    known = [r for r in rows if r["y"] is not None]
    for day in sorted({r["day"] for r in rows if r["day"] >= first}):
        tr = [r for r in known if r["day"] <= day - dt.timedelta(days=lag_days)]
        X = {k: np.array([r[k] for r in tr], float) for k in ("med", "spread", "upd")}
        X.update(city=np.array([ci[r["city"]] for r in tr]), n_city=len(cities))
        th = fit(X, np.array([r["y"] for r in tr], float), [(day - r["day"]).days for r in tr], df, th)
        out[day] = th
    return out
