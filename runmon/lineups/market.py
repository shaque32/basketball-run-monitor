"""Experiment 005 Part 2 helpers: ESPN line-up stints joined to the Kalshi games on disk (descriptive only).

Nothing here places orders or calls an API: it reads the recorded Kalshi files under data/raw/kalshi.
"""
from __future__ import annotations

import bisect
import math

import numpy as np

ESPN_TO_KALSHI = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}


def kalshi_code(espn_abbr: str) -> str:
    return ESPN_TO_KALSHI.get(espn_abbr, espn_abbr)


def game_seconds(period: int, clock: float) -> float:
    """Game seconds elapsed at (period, clock)."""
    if period <= 4:
        return (period - 1) * 720.0 + (720.0 - clock)
    return 2880.0 + (period - 5) * 300.0 + (300.0 - clock)


def flag_timeline(events: list[dict], lineups: list, side: str, flag_fn) -> list[tuple[int, float]]:
    """(event index, flag after the event) for every event; flag_fn(five) -> 0/1/nan."""
    k = 0 if side == "home" else 1
    return [(i, flag_fn(np.array(lu[k] if lu else (), dtype=np.int64))) for i, lu in enumerate(lineups)]


def stints(events: list[dict], states: list[float]) -> list[dict]:
    """Stints of a team-level flag: onset at the substitution after which the flag is 1 (it was 0, or unknown, before
    within the same period), end at the substitution after which it is 0, or at the period end. Period starts that
    open with the flag on are kept with onset_kind 'period_start'."""
    out = []
    cur = None
    for i, e in enumerate(events):
        prev = states[i - 1] if i > 0 and events[i - 1]["period"] == e["period"] else None
        st = states[i]
        new_period = i == 0 or events[i - 1]["period"] != e["period"]
        if new_period and cur is not None:
            cur.update(end_i=i - 1, end_period=events[i - 1]["period"], end_clock=0.0, end_kind="period_end")
            out.append(cur)
            cur = None
        if cur is None and st == 1.0 and (prev is None or prev != 1.0):
            kind = "period_start" if new_period or prev is None else "substitution"
            cur = dict(onset_i=i, period=e["period"], onset_clock=e["clock_s"] if kind == "substitution" else
                       (720.0 if e["period"] <= 4 else 300.0), onset_kind=kind)
        elif cur is not None and st != 1.0:
            cur.update(end_i=i, end_period=e["period"], end_clock=e["clock_s"],
                       end_kind="substitution" if e["etype"] == "substitution" else "unknown")
            out.append(cur)
            cur = None
    if cur is not None:
        cur.update(end_i=len(events) - 1, end_period=events[-1]["period"], end_clock=0.0, end_kind="period_end")
        out.append(cur)
    return out


class PlayClock:
    """Map (period, game clock) of one game to wall time with the Kalshi play stream of the same game."""

    def __init__(self, plays_with_wall: list[tuple[dict, int]]):
        self.by_period: dict[int, list[tuple[float, int]]] = {}
        for p, w in plays_with_wall:
            c = p.get("clock_s")
            if c is None or not w:
                continue
            self.by_period.setdefault(int(p["period"]), []).append((game_seconds(int(p["period"]), float(c)), int(w)))
        for k in self.by_period:
            self.by_period[k].sort()

    def wall(self, period: int, clock: float) -> tuple[float | None, float | None]:
        """(wall seconds, bracket gap seconds). The last Kalshi play at the same game time if any, else the first
        play after it. The gap is the wall time between the plays just before and just after (alignment spread)."""
        lst = self.by_period.get(int(period))
        if not lst:
            return None, None
        t = game_seconds(period, clock)
        keys = [x[0] for x in lst]
        lo = bisect.bisect_left(keys, t)
        hi = bisect.bisect_right(keys, t)
        if hi > lo:
            w = max(x[1] for x in lst[lo:hi])
            before = lst[lo - 1][1] if lo > 0 else w
            after = lst[hi][1] if hi < len(lst) else w
            return float(w), float(max(0, after - before))
        if lo >= len(lst):
            return float(lst[-1][1]), None
        before = lst[lo - 1][1] if lo > 0 else lst[lo][1]
        return float(lst[lo][1]), float(max(0, lst[lo][1] - before))


def clock_alignment(espn_events: list[dict], kalshi_plays: list[dict]) -> list[float]:
    """Game-clock differences (seconds) between the two feeds for scoring plays matched on period and the running
    score after the play."""
    k = {}
    for p in kalshi_plays:
        if p.get("clock_s") is None:
            continue
        k.setdefault((int(p["period"]), int(p["home_pts"]), int(p["away_pts"])), float(p["clock_s"]))
    out = []
    for e in espn_events:
        if not e.get("pts"):
            continue
        key = (int(e["period"]), int(e["home_pts"]), int(e["away_pts"]))
        if key in k and e["clock_s"] == e["clock_s"]:
            out.append(abs(k[key] - e["clock_s"]))
    return out


def day_boot_mean(day: np.ndarray, v: np.ndarray, n_boot: int = 4000, seed: int = 5) -> dict:
    """Mean of v with whole game days resampled; two-sided 95% interval."""
    m = np.isfinite(v)
    day, v = np.asarray(day)[m], np.asarray(v, float)[m]
    if len(v) < 5:
        return dict(n=int(len(v)), mean=float(v.mean()) if len(v) else None)
    days, inv = np.unique(day, return_inverse=True)
    s = np.bincount(inv, v); c = np.bincount(inv).astype(float)
    rng = np.random.default_rng(seed)
    w = rng.multinomial(len(days), np.full(len(days), 1.0 / len(days)), size=n_boot).astype(float)
    b = (w @ s) / (w @ c)
    return dict(n=int(len(v)), n_days=int(len(days)), mean=float(v.mean()), lo95=float(np.quantile(b, 0.025)),
                hi95=float(np.quantile(b, 0.975)), sd=float(b.std(ddof=1)))


def hurdle_cell(hz: dict, period: int, mid_pips: float) -> dict | None:
    q = min(int(period), 4)
    for c in hz["cells"]:
        if c["quarter"] == q and c["band_pips"][0] <= mid_pips < c["band_pips"][1]:
            return c
    return None


def surprise(team_hist: list[np.ndarray], minute: int) -> float:
    """1 minus the share of the team's previous (up to 10) games with the flag on at this game minute."""
    v = [h[minute] for h in team_hist[-10:] if minute < len(h) and math.isfinite(h[minute])]
    return float("nan") if not v else 1.0 - float(np.mean(v))
