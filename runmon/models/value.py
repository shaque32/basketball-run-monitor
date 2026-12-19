"""Value models: expected net dollars of one round-trip attempt for each side.

Two competing estimates (experiments/001/protocol.md):
  PathValueModel    basketball model. Projects the score margin over the hold from the
                    possession forecast, maps margin and time to a win probability, and
                    anchors on the current bid: expected exit bid = bid now + expected change
                    in win probability. No future state is ever supplied at inference.
  DirectValueModel  regression fitted on development data that predicts the net cash flow per
                    entry attempt under the frozen execution rule. Its training target already
                    includes known no-fills as zero, so a fill probability must not be applied
                    to it again.
Both return micro-dollars per lot for HOME and AWAY. Passing is defined as zero.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from statistics import NormalDist

from ..book import Quote
from ..fees import FeeModel, OrderFeeState
from .forecast import Forecast, design_row, _lin

_N = NormalDist()
# 7-point Gauss-Hermite nodes/weights for E[f(Z)], Z ~ N(0,1)
_GH = [(-3.750439717725742, 0.000548268855972), (-2.366759410734541, 0.030757123967586),
       (-1.154405394739968, 0.240123178605013), (0.0, 0.457142857142857),
       (1.154405394739968, 0.240123178605013), (2.366759410734541, 0.030757123967586),
       (3.750439717725742, 0.000548268855972)]


@dataclass
class ValueEstimate:
    side: str
    status: str                       # ok | insufficient_data
    net_micro: int | None = None      # expected net cash per lot
    entry_pips: int | None = None
    exp_exit_pips: float | None = None
    fees_micro: int | None = None
    breakeven_entry_pips: float | None = None   # entry price at which the estimate is exactly zero
    detail: dict = field(default_factory=dict)
    why: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def win_prob(margin: float, sec_rem: float, pre_home_prob: float | None, sigma: float = 13.0) -> float:
    """Home win probability from margin and time left (Brownian score model, Stern 1994)."""
    t = max(sec_rem, 1.0) / 2880.0
    mu = 0.0
    if pre_home_prob is not None and 0.0 < pre_home_prob < 1.0:
        mu = sigma * _N.inv_cdf(pre_home_prob)
    return _N.cdf((margin + mu * t) / (sigma * math.sqrt(t)))


def round_trip_fees(fee: FeeModel, entry_pips: int, exit_pips: int, lot: int, now_ns: int) -> int:
    e = max(1, min(9_999, int(entry_pips)))
    x = max(1, min(9_999, int(round(exit_pips))))
    return fee.fill(OrderFeeState(), "buy", e, lot, now_ns).net_fee + fee.fill(OrderFeeState(), "sell", x, lot, now_ns).net_fee


class PathValueModel:
    def __init__(self, sigma: float = 13.0, poss_per_hold: float = 3.0, game_sec_per_hold: float = 42.0,
                 pass_through: float = 1.0, model_id: str = "path_v1"):
        self.sigma, self.pph, self.gsh, self.pass_through, self.model_id = sigma, poss_per_hold, game_sec_per_hold, pass_through, model_id

    def spec(self) -> dict:
        return {"kind": "path", "model_id": self.model_id, "sigma": self.sigma, "poss_per_hold": self.pph,
                "game_sec_per_hold": self.gsh, "pass_through": self.pass_through}

    def delta_win_prob(self, feat: dict, fc: Forecast) -> tuple[float, float] | None:
        """(expected change in home win probability over the hold, sensitivity per point of margin)."""
        if fc.status != "ok" or feat.get("a_sec_rem") is None or feat.get("a_margin") is None:
            return None
        m, t, pre = float(feat["a_margin"]), float(feat["a_sec_rem"]), feat.get("a_pre_home_prob")
        frac = self.pph / 8.0
        mean_h, sd_h = fc.mean * frac, fc.sd * math.sqrt(frac)
        base_h = (fc.base_mean or 0.0) * frac
        t2 = max(t - self.gsh, 1.0)
        # expectation under the forecast minus expectation under the no-read baseline: only the
        # part of the projected move that the read adds is treated as not yet in the price
        ew = sum(w * win_prob(m + mean_h + sd_h * z, t2, pre, self.sigma) for z, w in _GH)
        eb = sum(w * win_prob(m + base_h + sd_h * z, t2, pre, self.sigma) for z, w in _GH)
        sens = win_prob(m + 0.5, t, pre, self.sigma) - win_prob(m - 0.5, t, pre, self.sigma)
        return (ew - eb) * self.pass_through, sens

    def estimate(self, feat: dict, fc: Forecast, quotes: dict[str, Quote], lot: int, fee: FeeModel, now_ns: int) -> dict[str, ValueEstimate]:
        out = {}
        dw = self.delta_win_prob(feat, fc)
        for side in ("home", "away"):
            q = quotes[side]
            if dw is None or q.bid is None or q.ask is None:
                out[side] = ValueEstimate(side, "insufficient_data", why="no forecast" if dw is None else "no two-sided quote")
                continue
            d = dw[0] if side == "home" else -dw[0]
            exp_exit = q.bid + d * 10_000
            fees = round_trip_fees(fee, q.ask, exp_exit, lot, now_ns)
            net = int(round((exp_exit - q.ask) * lot)) - fees
            out[side] = ValueEstimate(side, "ok", net, q.ask, exp_exit, fees, q.ask + net / lot,
                                      {"delta_win_prob": d, "sensitivity_per_point": dw[1], "model": self.model_id})
        return out


class DirectValueModel:
    """Linear model per side, exported as JSON by runmon.models.train (no pickles)."""

    def __init__(self, spec: dict):
        self.s = spec
        self.model_id = spec["model_id"]

    @staticmethod
    def load(path: str) -> "DirectValueModel":
        with open(path) as f:
            return DirectValueModel(json.load(f))

    def spec(self) -> dict:
        return self.s

    def estimate(self, feat: dict, fc: Forecast, quotes: dict[str, Quote], lot: int, fee: FeeModel, now_ns: int) -> dict[str, ValueEstimate]:
        s = self.s
        out = {}
        f2 = dict(feat)
        f2.update({"fc_mean": fc.mean, "fc_p_home6": fc.p_home6, "fc_p_away6": fc.p_away6,
                   "fc_base_mean": fc.base_mean})
        need_fc = any(n.startswith("fc_") for n in s["features"])
        for side in ("home", "away"):
            q = quotes[side]
            if q.bid is None or q.ask is None or (need_fc and fc.status != "ok"):
                out[side] = ValueEstimate(side, "insufficient_data", why="no quote or forecast")
                continue
            if any(f2.get(r) is None for r in s.get("required", [])):
                out[side] = ValueEstimate(side, "insufficient_data", why="missing required feature")
                continue
            row = design_row(f2, s["features"], s.get("impute", {}), s.get("scale", {}))
            per_lot = _lin(s[side], row) * (lot / s.get("lot_centi", lot))
            net = int(round(per_lot))
            out[side] = ValueEstimate(side, "ok", net, q.ask, None, None, q.ask + net / lot, {"model": self.model_id})
        return out


class ZeroValueModel:
    """Never sees an edge. Used for the do-nothing benchmark."""
    model_id = "zero"

    def spec(self) -> dict:
        return {"kind": "zero", "model_id": "zero"}

    def estimate(self, feat, fc, quotes, lot, fee, now_ns):
        return {s: ValueEstimate(s, "ok", -1, quotes[s].ask, None, None, None) for s in ("home", "away")}


def load_value_model(spec: dict):
    k = spec.get("kind")
    if k == "path":
        return PathValueModel(spec.get("sigma", 13.0), spec.get("poss_per_hold", 3.0), spec.get("game_sec_per_hold", 42.0),
                              spec.get("pass_through", 1.0), spec.get("model_id", "path_v1"))
    if k == "zero":
        return ZeroValueModel()
    return DirectValueModel(spec)
