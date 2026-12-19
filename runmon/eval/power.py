"""Power and minimum-detectable-effect calculations (normal approximation)."""
from __future__ import annotations

import math
from statistics import NormalDist

from .bootstrap import _day_arrays


def _z(alpha_one_sided: float, power: float) -> float:
    nd = NormalDist()
    return nd.inv_cdf(1 - alpha_one_sided) + nd.inv_cdf(power)


def days_needed(day_means_sd: float, effect: float, alpha_one_sided: float = 0.025, power: float = 0.8) -> int:
    """n = ((z_alpha + z_power) * sd / effect)^2, rounded up. sd is the across-day sd of the daily statistic."""
    if effect <= 0:
        raise ValueError("effect must be positive")
    return int(math.ceil((_z(alpha_one_sided, power) * day_means_sd / effect) ** 2))


def mde(n_days: int, sd: float, alpha_one_sided: float = 0.025, power: float = 0.8) -> float:
    """Minimum detectable effect: (z_alpha + z_power) * sd / sqrt(n_days)."""
    return _z(alpha_one_sided, power) * sd / math.sqrt(n_days)


def day_level_sd(table, value: str = "value") -> dict:
    """From a development table (day, game_id, value): sd across days of the per-day mean per game
    and of day totals (ddof=1), plus n_days and mean games per day."""
    import numpy as np
    days, N, S = _day_arrays(table, [value])
    tot = S[value]
    if len(days) < 2:
        raise ValueError("need at least 2 days")
    return dict(sd_day_mean_per_game=float(np.std(tot / N, ddof=1)), sd_day_total=float(np.std(tot, ddof=1)),
                n_days=len(days), mean_games_per_day=float(N.mean()))


def power_report(day_means_sd: float, effect: float, n_days_available: int | None = None,
                 alpha_one_sided: float = 0.025, power: float = 0.8) -> str:
    """Plain-text power statement with its assumptions."""
    need = days_needed(day_means_sd, effect, alpha_one_sided, power)
    lines = [f"Days needed to detect {effect:g} per day-unit with sd {day_means_sd:g} "
             f"(one-sided alpha {alpha_one_sided}, power {power}): {need}."]
    if n_days_available is not None:
        lines.append(f"With {n_days_available} days the minimum detectable effect is "
                     f"{mde(n_days_available, day_means_sd, alpha_one_sided, power):.4g}.")
    lines.append("Assumptions: independent days, stable variance (development sd carries forward), "
                 "normal approximation of the mean of day-level values.")
    return " ".join(lines)
