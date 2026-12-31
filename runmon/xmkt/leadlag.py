"""Lead-lag between two print streams and the print-based follow trade (experiment 007, family F2).

Streams are home-team prices: k_* Kalshi, p_* Polymarket. side = +1 if the taker bought the home team (print at the
ask), -1 if the taker sold it (print at the bid). Times are epoch seconds. Polymarket times are settlement-block times.

Sign convention: xcorr at lag L is corr(change of Polymarket at s, change of Kalshi at s + L). A peak at L > 0 means
Kalshi moves AFTER Polymarket (Polymarket leads); a peak at L < 0 means Kalshi leads.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .detect import LOT, taker_fee


@dataclass
class Prints:
    ts: np.ndarray
    px: np.ndarray
    side: np.ndarray
    qty: np.ndarray

    def of(self, side: int) -> "Prints":
        m = self.side == side
        return Prints(self.ts[m], self.px[m], self.side[m], self.qty[m])

    def shifted(self, s: float) -> "Prints":
        return Prints(self.ts + s, self.px, self.side, self.qty)


def last_at(p: Prints, t: np.ndarray) -> np.ndarray:
    """Price of the last print at or before each time; nan before the first."""
    i = np.searchsorted(p.ts, t, side="right") - 1
    out = np.full(len(t), np.nan)
    out[i >= 0] = p.px[i[i >= 0]]
    return out


def side_mid(p: Prints, t: np.ndarray) -> np.ndarray:
    """Mean of the last taker-buy and last taker-sell print: removes the bounce between bid and ask."""
    return (last_at(p.of(1), t) + last_at(p.of(-1), t)) / 2


def xcorr_sums(dp: np.ndarray, dk: np.ndarray, lags) -> np.ndarray:
    """[n, sum p, sum k, sum pp, sum kk, sum pk] per lag, poolable over games. dp[s] is paired with dk[s + L]."""
    out = []
    for L in lags:
        a, b = (dp[: len(dp) - L], dk[L:]) if L >= 0 else (dp[-L:], dk[:L])
        m = np.isfinite(a) & np.isfinite(b)
        a, b = a[m], b[m]
        out.append([len(a), a.sum(), b.sum(), (a * a).sum(), (b * b).sum(), (a * b).sum()])
    return np.array(out, float)


def corr_from_sums(S: np.ndarray) -> np.ndarray:
    n, sp, sk, pp, kk, pk = S.T
    with np.errstate(invalid="ignore", divide="ignore"):
        return (pk / n - sp * sk / n ** 2) / np.sqrt((pp / n - (sp / n) ** 2) * (kk / n - (sk / n) ** 2))


def worst_bracket(p: Prints, t: float, direction: int, within: float = 3.0) -> tuple[float, int]:
    """Worse of the last print at or before t and the first after t, each within `within` s. direction +1: we pay, so
    the higher is worse; -1: we receive, so the lower is worse. (nan, 0) if neither exists; second value = how many."""
    i = int(np.searchsorted(p.ts, t, side="right"))
    c = []
    if i > 0 and t - p.ts[i - 1] <= within:
        # one order can sweep several levels at the same instant: take the worst print of that instant
        j = int(np.searchsorted(p.ts, p.ts[i - 1], side="left"))
        c.append((p.px[j:i].max() if direction > 0 else p.px[j:i].min()))
    if i < len(p.ts) and p.ts[i] - t <= within:
        c.append(p.px[i])
    return ((max(c) if direction > 0 else min(c)), len(c)) if c else (np.nan, 0)


def signals(k: Prints, p: Prints, g: float, t0: float, t1: float) -> list[tuple[float, int, float]]:
    """(time, direction, gap) at every Polymarket print inside [t0, t1] that is at least g beyond Kalshi's last
    same-side print. direction +1: Polymarket's ask print is above Kalshi's last ask print, buy home on Kalshi;
    -1: Polymarket's bid print is below Kalshi's last bid print, buy the other side."""
    out = []
    for s in (1, -1):
        ps, ks = p.of(s), k.of(s)
        m = (ps.ts >= t0) & (ps.ts <= t1)
        t, px = ps.ts[m], ps.px[m]
        if not len(t):
            continue
        gap = s * (px - last_at(ks, t))
        h = np.flatnonzero(gap >= g - 1e-9)
        out += [(float(t[i]), s, float(gap[i])) for i in h]
    return sorted(out)


def follow_trades(k: Prints, p: Prints, g: float, delay: float, t0: float, t1: float, home_won: float,
                  hold: float = 120.0, lock: float = 120.0, exit_wait: float = 60.0, lot: int = LOT) -> list[dict]:
    """One position at a time. Entry at the worst bracketing Kalshi print of the taker side we would use, at signal +
    delay. Exit A: `hold` s later at the worst bracketing print of the other taker side; if there is none, the next one
    within exit_wait s, else held to settlement. Exit B: settlement. Values are dollars per contract, fees included."""
    out, free = [], -np.inf
    buy, sell = k.of(1), k.of(-1)
    for t, s, gap in signals(k, p, g, t0, t1):
        if t < free:
            continue
        free = t + lock
        ta = t + delay
        px, nb = worst_bracket(buy if s > 0 else sell, ta, s)
        r = dict(ts=t, dir=s, gap=gap, entry=px, n_bracket=nb, net_hold=np.nan, net_settle=np.nan)
        out.append(r)
        if not nb:
            continue
        cost = (px if s > 0 else 1 - px) + float(taker_fee(px, lot))
        r["net_settle"] = (home_won if s > 0 else 1 - home_won) - cost
        other = sell if s > 0 else buy
        ex, n = worst_bracket(other, ta + hold, -s)
        if not n:
            i = int(np.searchsorted(other.ts, ta + hold, side="right"))
            ex = other.px[i] if i < len(other.ts) and other.ts[i] - ta - hold <= exit_wait else np.nan
        r["exit"] = float(ex)
        r["net_hold"] = r["net_settle"] if np.isnan(ex) else (ex if s > 0 else 1 - ex) - float(taker_fee(ex, lot)) - cost
    return out
