"""Verdict rules and the Markdown scorecard."""
from __future__ import annotations

import math

_RANK = {"none": 0, "unsupported": 0, "inconclusive": 1, "supported": 2}


def _bad(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def verdict_two_bounds(lo_profit, lo_incremental, point_profit, point_incremental, hurdle_profit,
                       hurdle_incremental, sample_ok: bool, enough_blocks: bool, max_verdict: str,
                       hi_profit=None, hi_incremental=None) -> dict:
    """Verdict for the two primary claims (net profit, incremental value over the comparator).

    "supported" iff ALL hold: lo_profit > 0 and lo_incremental > 0 (one-sided 97.5% lower bounds);
    point_profit >= hurdle_profit and point_incremental >= hurdle_incremental; sample_ok; enough_blocks;
    max_verdict == "supported". NaN/None bounds never support.
    Otherwise "unsupported" iff (hi_profit is given and hi_profit < hurdle_profit) or
    (point_profit < 0 and sample_ok). Otherwise "inconclusive".
    max_verdict caps the result: "inconclusive"/"none" turns a would-be "supported" into "inconclusive".
    hi_incremental is accepted for reporting but is not used by the rule.
    """
    reasons = []
    vals = (lo_profit, lo_incremental, point_profit, point_incremental)
    ok = not any(_bad(v) for v in vals)
    if not ok:
        reasons.append("missing/NaN statistics")
    else:
        if not lo_profit > 0:
            reasons.append(f"profit lower bound {lo_profit:.4g} <= 0")
        if not lo_incremental > 0:
            reasons.append(f"incremental lower bound {lo_incremental:.4g} <= 0")
        if point_profit < hurdle_profit:
            reasons.append(f"profit point {point_profit:.4g} < hurdle {hurdle_profit:.4g}")
        if point_incremental < hurdle_incremental:
            reasons.append(f"incremental point {point_incremental:.4g} < hurdle {hurdle_incremental:.4g}")
    if not sample_ok:
        reasons.append("minimum sample not met")
    if not enough_blocks:
        reasons.append("too few independent blocks")
    if max_verdict != "supported":
        reasons.append(f"evidence tier caps verdict at {max_verdict!r}")
    if not reasons:
        return dict(verdict="supported", reasons=["both lower bounds > 0 and hurdles met"])
    verdict = "inconclusive"
    if not _bad(hi_profit) and hi_profit is not None and not _bad(hurdle_profit) and hi_profit < hurdle_profit:
        verdict = "unsupported"
        reasons.append(f"profit upper bound {hi_profit:.4g} below hurdle {hurdle_profit:.4g}")
    elif not _bad(point_profit) and point_profit < 0 and sample_ok:
        verdict = "unsupported"
        reasons.append("negative profit point estimate with adequate sample")
    return dict(verdict=verdict, reasons=reasons)


def verdict_forecast(delta_point, delta_lo, delta_hi, n_games, n_days, min_games: int = 100,
                     min_days: int = 20) -> dict:
    """Does model X beat benchmark Y on a loss metric (delta = loss_Y - loss_X, positive = improvement)?

    supported if delta_lo > 0; unsupported if delta_hi < 0 or (delta_point <= 0 and n_games >= min_games);
    else inconclusive. A positive lower bound from fewer than `min_days` independent day blocks is not
    trusted (the bootstrap interval is unreliable there, see bootstrap.enough_blocks): inconclusive.
    """
    n_ok = n_games >= min_games
    if delta_lo > 0:
        if n_days < min_days:
            return dict(verdict="inconclusive", reasons=[
                f"delta lower bound {delta_lo:.4g} > 0 but only {n_days} independent day blocks (< {min_days}); "
                "bootstrap interval unreliable"])
        return dict(verdict="supported", reasons=[f"delta lower bound {delta_lo:.4g} > 0 over {n_games} games, {n_days} days"])
    if delta_hi < 0:
        return dict(verdict="unsupported", reasons=[f"delta upper bound {delta_hi:.4g} < 0"])
    if delta_point <= 0 and n_ok:
        return dict(verdict="unsupported", reasons=[f"delta point {delta_point:.4g} <= 0 with {n_games} games"])
    r = [f"interval [{delta_lo:.4g}, {delta_hi:.4g}] spans 0"]
    if not n_ok:
        r.append(f"only {n_games} games (< {min_games})")
    return dict(verdict="inconclusive", reasons=r)


COLUMNS = ["Claim", "Verdict", "Result", "Strongest benchmark", "Games", "Independent days", "Decisions", "Calls",
           "Attempts", "Fills", "Missed exits", "Unresolved", "Evidence tier", "Notes"]
_KEYS = ["claim", "verdict", "result", "benchmark", "games", "days", "decisions", "calls", "attempts", "fills",
         "missed_exits", "unresolved", "tier", "notes"]
_COUNTS = {"games", "days", "decisions", "calls", "attempts", "fills", "missed_exits", "unresolved"}


def _cell(key, v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return "n/a"
    return str(v).replace("|", "\\|").replace("\n", " ")


def render_scorecard(rows: list[dict]) -> str:
    """Markdown table. Row keys: claim, verdict, result, benchmark, games, days, decisions, calls, attempts, fills,
    missed_exits, unresolved, tier, notes. Missing or None values render as "n/a" (an explicit 0 renders 0)."""
    out = ["| " + " | ".join(COLUMNS) + " |", "|" + "|".join(["---"] * len(COLUMNS)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_cell(k, r.get(k)) for k in _KEYS) + " |")
    return "\n".join(out) + "\n"
