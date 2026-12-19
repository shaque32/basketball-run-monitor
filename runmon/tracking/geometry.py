"""Court geometry on normalised coordinates: the offence always attacks the hoop at (5.25, 25); baseline x = 0.

All functions are vectorised over frames. Distances in feet.
"""
from __future__ import annotations

import numpy as np

COURT_X, COURT_Y = 94.0, 50.0
HOOP = np.array([5.25, 25.0])
MID_Y = 25.0
HZ = 25.0


def normalise(xy: np.ndarray, attack_right: bool) -> np.ndarray:
    """Flip both axes when the offence attacks the hoop at x = 88.75, so every possession looks the same."""
    if not attack_right:
        return xy
    out = np.empty_like(xy)
    out[..., 0] = COURT_X - xy[..., 0]
    out[..., 1] = COURT_Y - xy[..., 1]
    return out


def weak_corner_open(off: np.ndarray, deff: np.ndarray, ball: np.ndarray, corner_depth: float = 14.0,
                     lateral: float = 21.0, ball_off_mid: float = 6.0) -> tuple[np.ndarray, np.ndarray]:
    """Per frame and offensive player: is he in the weak-side corner, and how far is his nearest defender.

    off, deff: [N,5,2] normalised; ball: [N,2] normalised. Returns (in_corner [N,5] bool, def_dist [N,5]).
    Weak-side corner: within `corner_depth` of the baseline, at least `lateral` feet to the side of the hoop,
    in bounds, on the side of the court opposite the ball, with the ball in the front court and at least
    `ball_off_mid` feet off the line through the two hoops.
    """
    x, y = off[..., 0], off[..., 1]
    by = ball[:, 1][:, None] - MID_Y
    side = y - MID_Y
    ball_ok = (np.abs(by) >= ball_off_mid) & (ball[:, 0][:, None] < COURT_X / 2) & (ball[:, 0][:, None] >= 0)
    inb = (x >= 0) & (x <= corner_depth) & (y >= 0) & (y <= COURT_Y) & (np.abs(side) >= lateral)
    in_corner = inb & ball_ok & (np.sign(side) == -np.sign(by))
    d = np.linalg.norm(off[:, :, None, :] - deff[:, None, :, :], axis=-1).min(axis=2)
    return in_corner, d


def longest_run(flag: np.ndarray, breaks: np.ndarray) -> tuple[int, int]:
    """Longest run of True in a 1-D bool array where `breaks[i]` True means frame i does not follow frame i-1
    in time. Returns (length in frames, index of the run's first frame); (0, -1) if none."""
    n = len(flag)
    if n == 0 or not flag.any():
        return 0, -1
    start = flag & (np.r_[True, ~flag[:-1]] | breaks)
    gid = np.cumsum(start)
    gid = np.where(flag, gid, 0)
    cnt = np.bincount(gid)
    cnt[0] = 0
    g = int(cnt.argmax())
    return int(cnt[g]), int(np.argmax(gid == g))


def handler(players: np.ndarray, ball: np.ndarray, max_dist: float = 3.0, max_height: float = 8.0) -> np.ndarray:
    """Index (0..9) of the nearest player to the ball when he is within `max_dist` and the ball is below
    `max_height`; -1 otherwise. players [N,10,2], ball [N,3]."""
    d = np.linalg.norm(players - ball[:, None, :2], axis=-1)
    i = d.argmin(axis=1)
    ok = (d[np.arange(len(d)), i] <= max_dist) & (ball[:, 2] < max_height)
    return np.where(ok, i, -1)
