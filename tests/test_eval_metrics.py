import math

import numpy as np
import pytest

from runmon.eval import metrics as m


def test_point_metrics():
    y, p = [1, 2, 3], [2, 2, 5]
    assert m.mae(y, p) == pytest.approx(1.0)
    assert m.rmse(y, p) == pytest.approx(math.sqrt(5 / 3))
    assert m.bias(y, p) == pytest.approx(1.0)


def test_brier_logloss_skill():
    y = [1, 0, 1, 0]
    assert m.brier(y, [1, 0, 1, 0]) == 0
    assert m.brier(y, [0.5] * 4) == pytest.approx(0.25)
    assert m.brier_skill(y, [1, 0, 1, 0], [0.5] * 4) == pytest.approx(1.0)
    assert m.brier_skill(y, [0.5] * 4, [0.5] * 4) == 0
    assert m.log_loss(y, [0.5] * 4) == pytest.approx(math.log(2))
    assert math.isfinite(m.log_loss([1], [0.0]))


def test_calibration():
    rng = np.random.default_rng(0)
    p = rng.uniform(size=20000)
    y = (rng.uniform(size=20000) < p).astype(float)
    tab = m.calibration_table(y, p, 10)
    assert sum(r["n"] for r in tab) == 20000 and len(tab) == 10
    assert m.expected_calibration_error(y, p) < 0.03
    assert m.expected_calibration_error(y, np.full_like(p, 0.9)) > 0.3
    u = m.calibration_table(y, p, 5, "uniform")
    assert len(u) == 5 and u[0]["bin_lo"] == 0.0
    with pytest.raises(ValueError):
        m.calibration_table(y, p, 5, "bogus")


def test_coverage_crps():
    c = m.interval_coverage([0, 5, 1], [-1, -1, -1], [1, 1, 1])
    assert c["coverage"] == pytest.approx(2 / 3) and c["mean_width"] == 2
    # CRPS of N(0,1) at y=0 is (sqrt2-1)/sqrt(pi)
    assert m.crps_normal(0, 0, 1) == pytest.approx((math.sqrt(2) - 1) / math.sqrt(math.pi))
    assert m.crps_normal(3, 0, 1) > m.crps_normal(0, 0, 1)
    with pytest.raises(ValueError):
        m.crps_normal(0, 0, 0)


def test_paired_diff():
    d = m.paired_diff([1, 2, 3], [2, 2, 2])
    assert d["mean_diff"] == 0 and d["n"] == 3 and d["mean_a"] == 2
