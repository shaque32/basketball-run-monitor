import datetime as dt

import numpy as np
import pytest

from runmon.eval import bootstrap as b
from runmon.eval import power


def table(values_by_day, per_day=3):
    rows = {"day": [], "game_id": [], "value": []}
    for i, vs in enumerate(values_by_day):
        for j, v in enumerate(vs):
            rows["day"].append(dt.date(2026, 1, 1) + dt.timedelta(days=i))
            rows["game_id"].append(f"{i}-{j}")
            rows["value"].append(v)
    return rows


def synth(n_days=40, shift=0.0, seed=1, per_day=4):
    rng = np.random.default_rng(seed)
    return table([rng.normal(shift, 1, per_day) for _ in range(n_days)])


def test_constant_zero_width():
    r = b.day_block_bootstrap(table([[2.0] * 3] * 10), n_boot=500)
    assert r["point"] == 2 and r["lo_one_sided_975"] == pytest.approx(2) and r["hi_one_sided_975"] == pytest.approx(2)
    assert r["n_days"] == 10 and r["n_games"] == 30 and r["boot_sd"] == pytest.approx(0, abs=1e-12)


def test_shift_detected_and_null_not():
    assert b.day_block_bootstrap(synth(shift=1.0), n_boot=2000)["lo_one_sided_975"] > 0
    assert b.day_block_bootstrap(synth(shift=0.0, n_days=30, seed=3), n_boot=2000)["lo_one_sided_975"] < 0.2


def test_reproducible():
    t = synth()
    assert b.day_block_bootstrap(t, n_boot=300, seed=5) == b.day_block_bootstrap(t, n_boot=300, seed=5)
    assert b.day_block_bootstrap(t, n_boot=300, seed=5) != b.day_block_bootstrap(t, n_boot=300, seed=6)


def test_list_of_rows_and_stats():
    rows = [dict(day=1, game_id="a", value=1.0), dict(day=1, game_id="b", value=3.0), dict(day=2, game_id="c", value=2.0)]
    assert b.day_block_bootstrap(rows, n_boot=50)["point"] == pytest.approx(2.0)
    assert b.day_block_bootstrap(rows, stat="mean_per_day", n_boot=50)["point"] == pytest.approx(3.0)
    with pytest.raises(ValueError):
        b.day_block_bootstrap(rows, stat="x", n_boot=5)


def test_paired_narrower_when_correlated():
    rng = np.random.default_rng(0)
    rows = {"day": [], "game_id": [], "a": [], "b": []}
    for d in range(40):
        eff = rng.normal(0, 3)  # shared day effect
        for g in range(4):
            rows["day"].append(d); rows["game_id"].append(f"{d}-{g}")
            rows["a"].append(eff + 0.5 + rng.normal(0, 0.3)); rows["b"].append(eff + rng.normal(0, 0.3))
    r = b.paired_day_block_bootstrap(rows, n_boot=3000)
    assert r["diff"]["point"] == pytest.approx(r["a"]["point"] - r["b"]["point"])
    # unpaired difference sd approx sqrt(sd_a^2+sd_b^2)
    assert r["diff"]["boot_sd"] < 0.5 * r["a"]["boot_sd"]
    assert r["diff"]["lo_one_sided_975"] > 0 and not r["a"]["lo_one_sided_975"] > 0
    assert r["both_lower_bounds_positive"] is False


def test_block_days_widens_on_autocorrelation():
    widths = {1: [], 5: []}
    for seed in range(8):
        rng = np.random.default_rng(seed)
        x = np.zeros(60)
        for i in range(1, 60):
            x[i] = 0.9 * x[i - 1] + rng.normal()
        t = table([[v] for v in x])
        for bd in widths:
            widths[bd].append(b.day_block_bootstrap(t, n_boot=1500, seed=1, block_days=bd)["boot_sd"])
    assert np.mean(widths[5]) > np.mean(widths[1])


def test_enough_blocks_and_leave_out():
    ok, msg = b.enough_blocks(25)
    assert ok
    ok, msg = b.enough_blocks(10)
    assert not ok and "10" in msg
    assert not b.enough_blocks(30, block_days=5)[0]
    t = table([[0.0, 0.0]] * 10)
    t["value"][0] = 100.0
    lo = b.leave_out_sensitivity(t, n_boot=200)
    assert lo["full"]["point"] > 4 and lo["without_best_day"]["point"] == 0
    assert lo["without_top5_games"]["point"] == 0 or lo["without_top5_games"]["point"] < lo["full"]["point"]
    assert lo["best_day"] == dt.date(2026, 1, 1)


def test_power():
    n = power.days_needed(1.0, 0.5)
    assert n == 32  # ((1.96+0.8416)/0.5)^2 = 31.4
    assert power.mde(n, 1.0) <= 0.5 + 1e-9
    d = power.day_level_sd(synth(n_days=20))
    assert d["n_days"] == 20 and d["sd_day_total"] > d["sd_day_mean_per_game"]
    assert "independent days" in power.power_report(1.0, 0.5, 40)
    with pytest.raises(ValueError):
        power.days_needed(1, 0)
