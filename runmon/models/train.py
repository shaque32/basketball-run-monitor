"""Fit forecasters and direct value models and export them as JSON specs.

Fitting uses scikit-learn; the exported spec is evaluated by the pure-Python code in
forecast.py / value.py. `np_predict_*` are vectorised twins used for evaluation speed;
tests/test_train_parity.py checks they agree with the pure-Python path.
"""
from __future__ import annotations

import math

import warnings

import numpy as np

warnings.filterwarnings("ignore", category=FutureWarning)

A_FEATS = ["a_sec_rem", "a_margin", "a_abs_margin", "a_total", "a_period", "a_n_poss", "a_next_off_home",
           "a_fouls_home", "a_fouls_away", "a_home_in_bonus", "a_away_in_bonus", "a_pre_logit", "a_home_net", "a_away_net"]
C_FEATS = ["c_margin_last4", "c_margin_last8", "c_margin_last12", "c_run_home"]
D_FEATS = ["d_xpts_diff", "d_luck_diff", "d_tov_diff", "d_xpts_home", "d_xpts_away", "d_luck_home", "d_luck_away",
           "d_tov_home", "d_tov_away", "d_live_tov_home", "d_live_tov_away", "d_orb_home", "d_orb_away",
           "d_fta_home", "d_fta_away", "d_fg3a_rate_home", "d_fg3a_rate_away"]
B_FEATS = ["b_mid", "b_spread", "b_age_s", "b_dmid_10", "b_dmid_30", "b_dmid_60", "b_dmid_120", "b_trades_30", "b_signed_vol_30"]
FEATURE_SETS = {"FA": A_FEATS, "FC": A_FEATS + C_FEATS, "FD": A_FEATS + C_FEATS + D_FEATS,
                "VB": B_FEATS, "VC": A_FEATS + B_FEATS + C_FEATS, "VD": A_FEATS + B_FEATS + C_FEATS + D_FEATS}
RIDGE_ALPHA = 30.0     # fixed, not tuned
LOGIT_C = 0.05         # fixed, not tuned


def _col(df, name):
    return df[name].astype("float64").to_numpy() if name in df else np.full(len(df), np.nan)


def make_prep(df, feats: list[str]) -> dict:
    """Imputation means, NA indicators and scaling, from training rows only."""
    names, impute, scale = [], {}, {}
    for f in feats:
        x = _col(df, f)
        ok = ~np.isnan(x)
        mu = float(x[ok].mean()) if ok.any() else 0.0
        sd = float(x[ok].std()) if ok.sum() > 1 else 1.0
        impute[f] = mu
        scale[f] = [mu, sd if sd > 1e-9 else 1.0]
        names.append(f)
        if (~ok).any():
            names.append(f + "__na")
    return {"features": names, "impute": impute, "scale": scale}


def design(df, prep: dict) -> np.ndarray:
    cols = []
    for nm in prep["features"]:
        if nm.endswith("__na"):
            cols.append(np.isnan(_col(df, nm[:-4])).astype("float64"))
        else:
            x = _col(df, nm)
            x = np.where(np.isnan(x), prep["impute"][nm], x)
            mu, sd = prep["scale"][nm]
            cols.append((x - mu) / sd)
    return np.column_stack(cols) if cols else np.zeros((len(df), 0))


def fit_prior(df, min_poss: int = 8) -> dict:
    x = _col(df, "a_pre_logit")
    y = _col(df, "y_margin")
    ok = ~np.isnan(x) & ~np.isnan(y)
    slope = float((x[ok] * y[ok]).sum() / max(1e-9, (x[ok] ** 2).sum()))
    resid = y[ok] - slope * x[ok]
    return {"kind": "prior", "model_id": "F0_prior", "sd": float(resid.std()), "edge_per_logit": slope, "min_poss": min_poss}


def fit_forecaster(df, set_name: str, prior: dict, min_poss: int = 8) -> dict:
    from sklearn.linear_model import LogisticRegression, Ridge

    prep = make_prep(df, FEATURE_SETS[set_name])
    X = design(df, prep)
    y = _col(df, "y_margin")
    r = Ridge(alpha=RIDGE_ALPHA).fit(X, y)
    resid = y - r.predict(X)
    spec = dict(prep, model_id=f"{set_name}_ridge", kind="linear", min_poss=min_poss, required=[],
                mean={"intercept": float(r.intercept_), "coef": [float(c) for c in r.coef_]},
                sd=float(resid.std()), resid_q10=float(np.quantile(resid, 0.10)), resid_q90=float(np.quantile(resid, 0.90)),
                baseline={"sd": prior["sd"], "edge_per_logit": prior["edge_per_logit"], "min_poss": min_poss},
                n_train=int(len(df)))
    for key, col in (("p_home6", "y_home6"), ("p_away6", "y_away6")):
        lr = LogisticRegression(C=LOGIT_C, max_iter=500).fit(X, df[col].astype(int).to_numpy())
        spec[key] = {"intercept": float(lr.intercept_[0]), "coef": [float(c) for c in lr.coef_[0]]}
    return spec


def np_predict_forecaster(df, spec: dict) -> dict:
    if spec.get("kind") == "prior":
        x = _col(df, "a_pre_logit")
        mean = np.where(np.isnan(x), 0.0, spec["edge_per_logit"] * x)
        from scipy.stats import norm
        return {"mean": mean, "sd": np.full(len(df), spec["sd"]), "p_home6": 1 - norm.cdf(5.5, mean, spec["sd"]),
                "p_away6": norm.cdf(-5.5, mean, spec["sd"]), "lo": mean - 1.2816 * spec["sd"], "hi": mean + 1.2816 * spec["sd"]}
    X = design(df, spec)
    mean = spec["mean"]["intercept"] + X @ np.array(spec["mean"]["coef"])
    out = {"mean": mean, "sd": np.full(len(df), spec["sd"]), "lo": mean + spec["resid_q10"], "hi": mean + spec["resid_q90"]}
    for key in ("p_home6", "p_away6"):
        z = spec[key]["intercept"] + X @ np.array(spec[key]["coef"])
        out[key] = np.clip(1.0 / (1.0 + np.exp(-z)), 1e-6, 1 - 1e-6)
    return out


def fit_gbt(df, set_name: str = "FD"):
    """Gradient-boosted challenger (fixed hyper-parameters). Returns fitted sklearn models (evaluation only)."""
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

    feats = FEATURE_SETS[set_name]
    X = np.column_stack([_col(df, f) for f in feats])
    kw = dict(max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=200, random_state=0)
    reg = HistGradientBoostingRegressor(**kw).fit(X, _col(df, "y_margin"))
    ch = HistGradientBoostingClassifier(**kw).fit(X, df["y_home6"].astype(int).to_numpy())
    ca = HistGradientBoostingClassifier(**kw).fit(X, df["y_away6"].astype(int).to_numpy())
    sd = float((_col(df, "y_margin") - reg.predict(X)).std())
    return {"feats": feats, "reg": reg, "ch": ch, "ca": ca, "sd": sd}


def predict_gbt(df, m) -> dict:
    X = np.column_stack([_col(df, f) for f in m["feats"]])
    mean = m["reg"].predict(X)
    return {"mean": mean, "sd": np.full(len(df), m["sd"]), "p_home6": m["ch"].predict_proba(X)[:, 1],
            "p_away6": m["ca"].predict_proba(X)[:, 1], "lo": mean - 1.2816 * m["sd"], "hi": mean + 1.2816 * m["sd"]}


def fit_direct_value(df, set_name: str, lot_centi: int = 1000) -> dict:
    """Ridge on the net dollars of a forced attempt per side (known no-fills are zero, unknowns dropped).
    Output is in micro-dollars per lot to match DirectValueModel."""
    from sklearn.linear_model import Ridge

    prep = make_prep(df, FEATURE_SETS[set_name])
    spec = dict(prep, model_id=f"{set_name}_direct", kind="direct", lot_centi=lot_centi, required=["b_mid"], n_train={})
    for side in ("home", "away"):
        y = _col(df, f"y_net_{side}")
        ok = ~np.isnan(y)
        X = design(df[ok], prep)
        r = Ridge(alpha=RIDGE_ALPHA).fit(X, y[ok] * 1e6)
        spec[side] = {"intercept": float(r.intercept_), "coef": [float(c) for c in r.coef_]}
        spec["n_train"][side] = int(ok.sum())
    return spec


def np_predict_direct(df, spec: dict) -> dict:
    X = design(df, spec)
    return {s: (spec[s]["intercept"] + X @ np.array(spec[s]["coef"])) / 1e6 for s in ("home", "away")}
