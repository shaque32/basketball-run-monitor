"""Violation detection on one-minute quotes (experiment 007, families F1 and F3).

Every spread and winner contract is put on ONE axis, the home margin M:
  home by over k  = {M > k}          home wins = {M > 0}
  away by over k  = {M < -k} = not {M > -k}     away wins = not {M > 0}
A YES quote on an away market therefore becomes a quote on {M > x} with bid = 1 - ask(away), ask = 1 - bid(away).
Totals use the axis "points > x". On one axis every no-arbitrage rule is the same sentence: for x1 <= x2,
bid{> x2} may not exceed ask{> x1}. Buying {> x1} and selling {> x2} (that is, buying its NO) pays at least $1 per
$1 of notional whatever happens, so bid2 - ask1 minus both taker fees is locked in at settlement.

Quotes at minute t are the candle closes. Execution uses the worse of the close at t and the worst quote seen in
minute t+1. Candles carry no size, so size is always unknown here.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

LOT = 10


def taker_fee(p, lot: int = LOT, rate: float = 0.07):
    """Kalshi taker fee per contract in dollars for a lot, rounded up to $0.0001 on the lot (matches runmon.fees)."""
    p = np.asarray(p, dtype=float)
    raw = np.round(rate * lot * p * (1.0 - p) * 1e4, 6)
    return np.ceil(raw) / 1e4 / lot


@dataclass
class Contract:
    ticker: str
    kind: str                 # winner | spread | total
    team: str                 # home | away | "" for totals
    x: float                  # threshold on the axis {> x}
    bid: np.ndarray           # close of minute t on the axis (already flipped for away markets)
    ask: np.ndarray
    bid_lo: np.ndarray        # worst quote inside minute t
    ask_hi: np.ndarray
    pays: float = np.nan      # 1.0 if {> x} happened, 0.0 if not, nan unknown (axis side, not the ticker's YES)


@dataclass
class Game:
    ev: str
    day: str
    minutes: np.ndarray       # end-of-minute epoch seconds, step 60
    tip: float                # first play
    contracts: list = field(default_factory=list)


def _px(side: dict, name: str):
    v = side.get(name + "_dollars", side.get(name)) if side else None
    return np.nan if v is None else float(v)


def quote_arrays(candles: list, minutes: np.ndarray, last_ts: float | None = None) -> dict:
    """Closes and worst quotes on the grid. The API leaves out minutes in which nothing changed: the quote stands.
    A bid of 0 or an ask of 1 means that side of the book was empty: nan."""
    n = len(minutes)
    out = {k: np.full(n, np.nan) for k in ("bid", "ask", "bid_lo", "ask_hi")}
    if not candles or not n:
        return out
    t0 = int(minutes[0])
    cur_b = cur_a = np.nan
    by = {}
    for c in sorted(candles, key=lambda c: c["end_period_ts"]):
        i = (int(c["end_period_ts"]) - t0) // 60
        if i < 0:
            cur_b, cur_a = _px(c.get("yes_bid"), "close"), _px(c.get("yes_ask"), "close")
        elif i < n:
            by[i] = c
    stop = n if last_ts is None else int(np.searchsorted(minutes, last_ts, side="right"))
    for i in range(min(n, stop)):
        c = by.get(i)
        if c is None:
            b, a, bl, ah = cur_b, cur_a, cur_b, cur_a
        else:
            b, a = _px(c.get("yes_bid"), "close"), _px(c.get("yes_ask"), "close")
            bl, ah = np.fmin(_px(c.get("yes_bid"), "low"), b), np.fmax(_px(c.get("yes_ask"), "high"), a)
        out["bid"][i], out["ask"][i], out["bid_lo"][i], out["ask_hi"][i] = b, a, bl, ah
        cur_b, cur_a = b, a
    for k in ("bid", "bid_lo"):
        out[k][~(out[k] > 0)] = np.nan
    for k in ("ask", "ask_hi"):
        out[k][~(out[k] < 1)] = np.nan
    return out


def to_axis(ticker: str, kind: str, team: str, strike: float, q: dict, yes_won: float = np.nan) -> Contract:
    """strike: the 'over k' value; 0 for the winner market."""
    if team == "away":
        return Contract(ticker, kind, team, -strike if strike else 0.0, 1 - q["ask"], 1 - q["bid"], 1 - q["ask_hi"],
                        1 - q["bid_lo"], 1 - yes_won)
    return Contract(ticker, kind, team, strike, q["bid"], q["ask"], q["bid_lo"], q["ask_hi"], yes_won)


def next_minute_worst(c: Contract) -> tuple[np.ndarray, np.ndarray]:
    """(bid to sell at, ask to buy at) for a decision at close t: worse of close(t) and the worst quote of minute t+1.
    nan if either side is missing in minute t+1 (the quote did not persist)."""
    b, a = np.full(len(c.bid), np.nan), np.full(len(c.ask), np.nan)
    b[:-1] = np.minimum(c.bid[:-1], c.bid_lo[1:])
    a[:-1] = np.maximum(c.ask[:-1], c.ask_hi[1:])
    return b, a


def rule_of(lo: Contract, hi: Contract) -> str:
    """a ladder monotonicity | b winner vs spread, same team | c exclusive pair | d winner complement."""
    if lo.kind == "total":
        return "a_total"
    if lo.kind == hi.kind == "winner":
        return "d"
    if lo.team != hi.team:
        return "c"
    return "a_spread" if lo.kind == hi.kind else "b"


def hard_arbs(g: Game, lot: int = LOT, before_fees: bool = False) -> list[dict]:
    """Every (minute, pair) whose net edge at the minute close is positive, with the edge that survives to t+1.
    before_fees=True returns every pair out of order before fees (a crossed pair that costs may eat)."""
    out = []
    worst = [next_minute_worst(c) for c in g.contracts]
    fee_b = [taker_fee(c.bid, lot) for c in g.contracts]
    fee_a = [taker_fee(c.ask, lot) for c in g.contracts]
    for i, lo in enumerate(g.contracts):
        for j, hi in enumerate(g.contracts):
            if i == j or (lo.kind == "total") != (hi.kind == "total") or lo.x > hi.x:
                continue
            with np.errstate(invalid="ignore"):
                gross = hi.bid - lo.ask
                net0 = gross - fee_b[j] - fee_a[i]
                k = np.flatnonzero((gross if before_fees else net0) > 1e-9)
            if not len(k):
                continue
            sb, ba = worst[j][0][k], worst[i][1][k]
            net1 = sb - ba - taker_fee(sb, lot) - taker_fee(ba, lot)
            for m, t in enumerate(k):
                out.append(dict(ev=g.ev, day=g.day, i=int(t), ts=int(g.minutes[t]), ingame=bool(g.minutes[t] >= g.tip),
                                rule=rule_of(lo, hi), buy=lo.ticker, sell=hi.ticker, x1=lo.x, x2=hi.x,
                                gross=float(gross[t]), net_close=float(net0[t]), net_exec=float(net1[m])))
    return out


def episodes(rows: list[dict], key=("ev", "rule"), field_: str = "net_exec") -> list[dict]:
    """Runs of consecutive minutes with a persistent net-positive pair. One fill per run: the best pair of its first minute."""
    best: dict = {}
    for r in rows:
        if not (r[field_] > 1e-9):
            continue
        k = tuple(r[c] for c in key), r["i"]
        if k not in best or r[field_] > best[k][field_]:
            best[k] = r
    out, last = [], None
    for (g, i) in sorted(best):
        if last and last[0] == g and i == last[1] + 1:
            out[-1]["minutes"] += 1
            out[-1]["max_net"] = max(out[-1]["max_net"], best[(g, i)][field_])
        else:
            out.append({**best[(g, i)], "minutes": 1, "max_net": best[(g, i)][field_]})
        last = (g, i)
    return out


def isotonic_nonincreasing(mid, use):
    """Least-squares non-increasing fit over strikes (rows) for each minute (column), on the cells where use is True."""
    return -monotone_fit_nondecreasing(-np.asarray(mid, float), use)


def monotone_fit_nondecreasing(y: np.ndarray, use: np.ndarray) -> np.ndarray:
    """fit_i = max over a <= i of min over b >= i of mean(y[a..b])."""
    n, T = y.shape
    w = use.astype(float)
    cw = np.vstack([np.zeros(T), np.cumsum(w, 0)])
    cy = np.vstack([np.zeros(T), np.cumsum(np.where(use, np.nan_to_num(y), 0.0), 0)])
    fit = np.full((n, T), np.nan)
    for i in range(n):
        outer = np.full(T, -np.inf)
        for a in range(i + 1):
            inner = np.full(T, np.inf)
            for b in range(i, n):
                with np.errstate(invalid="ignore", divide="ignore"):
                    m = (cy[b + 1] - cy[a]) / (cw[b + 1] - cw[a])
                inner = np.where(use[b], np.fmin(inner, m), inner)
            outer = np.where(use[a] & np.isfinite(inner), np.maximum(outer, inner), outer)
        fit[i] = np.where(use[i] & np.isfinite(outer), outer, np.nan)
    return fit


def stale_quotes(g: Game, kind: str, margin: float = 0.01, max_ref_spread: float = 0.03, min_refs: int = 3,
                 lot: int = LOT) -> list[dict]:
    """F3: a quote beyond a monotone fit through the ladder's own tighter strikes by at least fee + margin.
    Tighter = bid-ask spread smaller than the tested strike's and at most max_ref_spread. The fit is interpolated in the
    strike, never extrapolated. side +1 buys {> x} at the ask, -1 sells it at the bid (buys NO)."""
    cs = sorted([c for c in g.contracts if c.kind == kind], key=lambda c: c.x)
    if len(cs) < min_refs + 1:
        return []
    x = np.array([c.x for c in cs])
    bid, ask = np.array([c.bid for c in cs]), np.array([c.ask for c in cs])
    spr, mid = ask - bid, (ask + bid) / 2
    out = []
    for s, c in enumerate(cs):
        with np.errstate(invalid="ignore"):
            use = (spr < spr[s] - 1e-9) & (spr <= max_ref_spread + 1e-9) & (spr > 0)
        # one-sided books at the tested strike are allowed on the quoted side: spread counts as infinite
        one = np.isnan(spr[s]) & (np.isfinite(ask[s]) | np.isfinite(bid[s]))
        use = np.where(one, (spr <= max_ref_spread + 1e-9) & (spr > 0), use)
        use[s] = False
        ok = (use.sum(0) >= min_refs) & use[:s].any(0) & use[s + 1:].any(0) if 0 < s < len(cs) - 1 else np.zeros(bid.shape[1], bool)
        k = np.flatnonzero(ok)
        if not len(k):
            continue
        f = isotonic_nonincreasing(mid[:, k], use[:, k])
        fit = np.array([np.interp(x[s], x[u], f[u, m]) for m, u in enumerate(use[:, k].T)])
        wb, wa = next_minute_worst(c)
        for side, q, w, edge in ((1, ask[s][k], wa[k], fit - ask[s][k]), (-1, bid[s][k], wb[k], bid[s][k] - fit)):
            with np.errstate(invalid="ignore"):
                hit = np.flatnonzero(edge >= taker_fee(q, lot) + margin - 1e-9)
            for m in hit:
                p = w[m]
                won = c.pays if side > 0 else 1 - c.pays
                cost = p if side > 0 else 1 - p
                out.append(dict(ev=g.ev, day=g.day, i=int(k[m]), ts=int(g.minutes[k[m]]), ingame=bool(g.minutes[k[m]] >= g.tip),
                                kind=kind, ticker=c.ticker, side=side, quote=float(q[m]), fit=float(fit[m]), fill=float(p),
                                net=float(won - cost - taker_fee(p, lot)) if np.isfinite(p) else np.nan))
    return out
