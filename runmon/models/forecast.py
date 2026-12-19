"""Basketball forecasters: distribution of home-minus-away points over the next eight possessions.

Inference is pure Python from a JSON spec (no pickles), so the replay engine and
the forward paper engine run the identical arithmetic and a spec can be hashed.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from statistics import NormalDist

_N = NormalDist()


@dataclass
class Forecast:
    status: str                 # ok | insufficient_data
    model_id: str
    mean: float | None = None
    sd: float | None = None
    lo: float | None = None     # 80% interval
    hi: float | None = None
    p_home6: float | None = None
    p_away6: float | None = None
    base_p_home6: float | None = None   # same quantities from the no-read baseline
    base_p_away6: float | None = None
    base_mean: float | None = None
    why: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def design_row(feat: dict, names: list[str], impute: dict, scale: dict) -> list[float] | None:
    """Standardised row; a missing value becomes the training mean (0 after scaling)
    and sets its `__na` indicator if the spec has one."""
    row = []
    for nm in names:
        if nm.endswith("__na"):
            row.append(1.0 if feat.get(nm[:-4]) is None else 0.0)
            continue
        v = feat.get(nm)
        if v is None:
            v = impute.get(nm, 0.0)
        mu, sd = scale.get(nm, (0.0, 1.0))
        row.append((float(v) - mu) / (sd or 1.0))
    return row


def _lin(part: dict, row: list[float]) -> float:
    return part["intercept"] + sum(c * x for c, x in zip(part["coef"], row))


class PriorForecaster:
    """No-read baseline: no momentum term, only the pre-game strength prior.

    The window margin is modelled as Normal(mean, sd). `sd` and `ppp_edge_per_logit`
    are fitted on training games (defaults are placeholders used by the synthetic demo).
    """

    def __init__(self, sd: float = 4.6, edge_per_logit: float = 0.55, min_poss: int = 8, model_id: str = "prior_v1"):
        self.sd, self.edge, self.min_poss, self.model_id = sd, edge_per_logit, min_poss, model_id

    def spec(self) -> dict:
        return {"kind": "prior", "model_id": self.model_id, "sd": self.sd, "edge_per_logit": self.edge,
                "min_poss": self.min_poss}

    def mean(self, feat: dict) -> float:
        p = feat.get("a_pre_home_prob")
        if p is None or not 0.0 < p < 1.0:
            return 0.0
        return self.edge * math.log(p / (1.0 - p))

    def predict(self, feat: dict) -> Forecast:
        if (feat.get("a_n_poss") or 0) < self.min_poss or feat.get("a_sec_rem") is None:
            return Forecast("insufficient_data", self.model_id, why="fewer than %d confirmed possessions" % self.min_poss)
        m = self.mean(feat)
        d = NormalDist(m, self.sd)
        ph, pa = 1.0 - d.cdf(5.5), d.cdf(-5.5)
        return Forecast("ok", self.model_id, m, self.sd, m - 1.2816 * self.sd, m + 1.2816 * self.sd, ph, pa, ph, pa, m)


class LinearForecaster:
    """Regularised linear mean plus logistic run probabilities, exported as JSON by runmon.models.train."""

    def __init__(self, spec: dict):
        self.s = spec
        self.model_id = spec["model_id"]
        self.base = PriorForecaster(**{k: v for k, v in spec.get("baseline", {}).items()
                                       if k in ("sd", "edge_per_logit", "min_poss")}) if spec.get("baseline") else PriorForecaster()

    @staticmethod
    def load(path: str) -> "LinearForecaster":
        with open(path) as f:
            return LinearForecaster(json.load(f))

    def spec(self) -> dict:
        return self.s

    def predict(self, feat: dict) -> Forecast:
        s = self.s
        if (feat.get("a_n_poss") or 0) < s.get("min_poss", 8) or feat.get("a_sec_rem") is None:
            return Forecast("insufficient_data", self.model_id, why="too few confirmed possessions")
        for req in s.get("required", []):
            if feat.get(req) is None:
                return Forecast("insufficient_data", self.model_id, why=f"missing {req}")
        row = design_row(feat, s["features"], s.get("impute", {}), s.get("scale", {}))
        mean = _lin(s["mean"], row)
        ph = min(1 - 1e-6, max(1e-6, _sigmoid(_lin(s["p_home6"], row))))
        pa = min(1 - 1e-6, max(1e-6, _sigmoid(_lin(s["p_away6"], row))))
        q10, q90 = s.get("resid_q10", -1.2816 * s["sd"]), s.get("resid_q90", 1.2816 * s["sd"])
        b = self.base.predict(feat)
        return Forecast("ok", self.model_id, mean, s["sd"], mean + q10, mean + q90, ph, pa,
                        b.p_home6, b.p_away6, b.mean)


def load_forecaster(spec: dict):
    if spec.get("kind") == "prior":
        return PriorForecaster(spec.get("sd", 4.6), spec.get("edge_per_logit", 0.55), spec.get("min_poss", 8),
                               spec.get("model_id", "prior_v1"))
    return LinearForecaster(spec)
