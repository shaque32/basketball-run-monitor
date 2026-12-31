"""Experiment 008: Kalshi daily-high brackets against public forecasts (paper research, hourly quotes).

  python -m runmon.exp008 download explore      Kalshi events and hourly candles of the explore block (confirm: after freeze)
  python -m runmon.exp008 settlement            settled values against the NWS climate report, rules wording by date
  python -m runmon.exp008 explore               all looks, written to results/explore.json and exploration_log.md
  python -m runmon.exp008 freeze                write results/freeze.json from the config, only for cells that met the rule
  python -m runmon.exp008 confirm               one logged run of the frozen candidates; refuses without a freeze
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import sys

import numpy as np
import yaml

from runmon.eval.bootstrap import day_block_bootstrap
from runmon.eval.guards import ExperimentAccessLog
from runmon.fees import KalshiTakerFee, OrderFeeState
from runmon.weather import brackets as B, cli_reports, kalshi_wx as K, model as M, nbm

EXP = "experiments/008"
RES = f"{EXP}/results"
EXPLORE = (dt.date(2026, 5, 1), dt.date(2026, 10, 31))
CONFIRM = (dt.date(2026, 11, 1), dt.date(2026, 12, 30))
WARM_FROM = dt.date(2026, 3, 1)
SEEN = {("NY", dt.date(2026, 11, 28)), ("NY", dt.date(2026, 12, 28))}
UTC = dt.timezone.utc
CENTS, MILLS = KalshiTakerFee(grid_micro=10_000), KalshiTakerFee(grid_micro=100)
# candle columns
END, BO, BH, BL, BC, AO, AH, AL, AC, VOL, OI, PL, PH = range(13)


def days(block) -> list:
    return [block[0] + dt.timedelta(i) for i in range((block[1] - block[0]).days + 1)]


def config() -> dict:
    return yaml.safe_load(open(f"{EXP}/config.yaml"))


def fee_cents(price: float, n: int = 10, model=CENTS) -> float:
    """Taker fee in cents per contract for one order of n contracts."""
    return model.fill(OrderFeeState(), "buy", round(price * 10_000), n * 100, 0).net_fee / 1e4 / n


def entry(cs: dict, t: int, side: str, max_spread: float = 0.05):
    """(signal price, entry, stress entry) in dollars for buying `side` at time t, or (None, reason).
    Entry is the worse of the closing quote of the candle ending at t and the opening quote of the next one; the stress entry
    is the worst quote of that whole next hour."""
    a, b = cs.get(t), cs.get(t + 3600)
    if a is None or b is None:
        return None, "no candle"
    if any(x is None for x in (a[BC], a[AC], b[BO], b[AO], b[BL], b[AH])):
        return None, "empty side"
    if side == "yes":
        now, e, s = a[AC], max(a[AC], b[AO]), max(a[AC], b[AH])
    else:
        now, e, s = 1 - a[BC], 1 - min(a[BC], b[BO]), 1 - min(a[BC], b[BL])
    if a[AC] <= a[BC] or b[AO] <= b[BO]:      # a frozen side in the archive (seen on two events of 2026-05-13)
        return None, "crossed"
    if a[AC] - a[BC] > max_spread + 1e-9:
        return None, "wide"
    if not 0 < e < 1 or a[BC] <= 0 or a[AC] >= 1:
        return None, "empty side"
    return (round(now, 4), round(e, 4), round(s, 4)), None


def observed(day: dt.date, city: str, stations: dict, sealed_from: dt.date):
    if day >= sealed_from:
        return None
    r = cli_reports.fetch(day, nbm.STATIONS, sealed_from).get(stations[city])
    return None if r is None else r["high"]


def panel(block, which: str, cfg: dict, sealed_from: dt.date = CONFIRM[0], warm_from: dt.date = WARM_FROM) -> tuple:
    """Forecast rows from the warm-up on, with walk-forward parameters. Returns ({(day, city): row}, thetas, counts of drops)."""
    st, cities = cfg["stations"], list(cfg["stations"])
    rows, drops = [], {}
    for d in days((warm_from, block[1])):
        for c in cities:
            try:
                f = M.features(d, st[c], which)
            except (nbm.NotYetPublished, KeyError, ValueError) as e:
                if d >= block[0]:
                    drops[type(e).__name__] = drops.get(type(e).__name__, 0) + 1
                continue
            rows.append(dict(day=d, city=c, y=observed(d, c, st, sealed_from), **f))
    th = M.walk_forward(rows, cities, block[0], cfg["model"]["df"], cfg["model"]["lag_days"])
    return {(r["day"], r["city"]): r for r in rows if r["day"] >= block[0]}, th, drops


def quotes(block, cfg: dict) -> dict:
    """{(day, city): {'b': [bounds], 'y': [0/1], 'c': [{end: candle}], 'close': ts}} for complete, settled events."""
    out = {}
    for d in days(block):
        for c in cfg["stations"]:
            if (c, d) in SEEN:
                continue
            p = os.path.join(K.ROOT, B.event_ticker(c, d) + ".json")
            r = json.load(open(p)) if os.path.exists(p) else {"markets": []}
            ms = [m for m in r["markets"] if m.get("result") in ("yes", "no")]
            bs = [B.bounds(m) for m in ms]
            if len(ms) != 6 or not B.is_partition(bs) or sum(m["result"] == "yes" for m in ms) != 1:
                continue
            o = sorted(range(6), key=lambda i: -math.inf if bs[i][0] is None else bs[i][0])
            out[(d, c)] = {"b": [bs[i] for i in o], "y": [int(ms[i]["result"] == "yes") for i in o],
                           "c": [{x[END]: x for x in r["candles"].get(ms[i]["ticker"], [])} for i in o],
                           "close": max(K._ts(m["close_time"]) for m in ms)}
    return out


def joined(block, which: str, cfg: dict, Q: dict, **kw) -> tuple:
    """One record per bracket: day, city, outcome, normalised mid, forecast probability and entries for both sides."""
    F, th, drops = panel(block, which, cfg, **kw)
    cities, out, n_ev = list(cfg["stations"]), [], 0
    for (d, c), q in sorted(Q.items()):
        t = int(M.decision_time(d, which).timestamp())
        if (d, c) not in F or d not in th or t >= q["close"]:
            continue
        cs = [x.get(t) for x in q["c"]]
        two = all(x is not None and x[AC] is not None and x[BC] is not None and x[AC] > x[BC] for x in cs)
        mids = [min(max((x[AC] + x[BC]) / 2, 0.005), 0.995) for x in cs] if two else [None] * 6
        s = sum(mids) if two else 1.0
        n_ev += 1
        for i in range(6):
            p = M.interval_prob(th[d], F[(d, c)], cities.index(c), len(cities), *q["b"][i], cfg["model"]["df"])
            out.append(dict(day=d, city=c, i=i, y=q["y"][i], p=min(max(p, 1e-4), 1 - 1e-4), mid=mids[i] / s if two else None,
                            yes=entry(q["c"][i], t, "yes"), no=entry(q["c"][i], t, "no")))
    return out, {"events": n_ev, "forecast_drops": drops}


def trade_rows(J: list, pick) -> list:
    """pick(record, side, signal price, entry) -> bool. Net cents per contract, $0.01 fee grid (value), $0.0001 grid, stress."""
    T = []
    for r in J:
        for side in ("yes", "no"):
            q, why = r[side]
            if q is None or not pick(r, side, *q[:2]):
                continue
            now, e, s = q
            win = r["y"] if side == "yes" else 1 - r["y"]
            net = lambda px, m=CENTS: 100 * (win - px) - fee_cents(px, model=m)
            T.append(dict(day=r["day"], game_id=f"{r['city']}{r['i']}{side}", value=net(e), direct=net(e, MILLS),
                          stress=net(s) if s < 1 else 100.0 * (win - 1), price=e, win=win, side=side, city=r["city"]))
    return T


def summary(T: list, alpha_pct: float = 2.5, n_boot: int = 10_000) -> dict:
    """Mean net cents per contract with day-block intervals, halves and stress. Empty when there is no trade."""
    if not T:
        return {"trades": 0}
    r = day_block_bootstrap(T, n_boot=n_boot)
    h = lambda k: [t["value"] for t in T if (t["day"].month < 8) == k]
    mean = lambda v: float(np.mean(v)) if len(v) else None
    return dict(trades=len(T), days=r["n_days"], mean=r["point"], lo=r["lo_one_sided_975"], hi=r["hi_one_sided_975"],
                win=mean([t["win"] for t in T]), price=mean([t["price"] for t in T]), direct_grid=mean([t["direct"] for t in T]),
                stress=mean([t["stress"] for t in T]), first_half=mean(h(True)), second_half=mean(h(False)))


def qualifies(s: dict) -> bool:
    return bool(s.get("trades", 0) >= 150 and s["days"] >= 60 and s["lo"] > 0 and (s["first_half"] or -1) > 0
                and (s["second_half"] or -1) > 0 and s["stress"] > 0)


def logit(p):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def logistic(X, y, w=None, iters: int = 30):
    """Newton logistic regression with an intercept already in X."""
    b = np.zeros(X.shape[1])
    w = np.ones(len(y)) if w is None else w
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))
        H = (X * (w * p * (1 - p))[:, None]).T @ X + 1e-8 * np.eye(X.shape[1])
        step = np.linalg.solve(H, X.T @ (w * (y - p)))
        b += step
        if np.max(np.abs(step)) < 1e-9:
            break
    return b


def scores(J: list, n_boot: int = 2000, seed: int = 0) -> dict:
    """Forecast against price: Brier, log score, joint regression and walk-forward gain, all with whole-day resampling."""
    R = [r for r in J if r["mid"] is not None]
    D = sorted({r["day"] for r in R})
    di = np.array([D.index(r["day"]) for r in R])
    y, p, m = (np.array([r[k] for r in R], float) for k in ("y", "p", "mid"))
    ev = len(R) / 6
    rng = np.random.default_rng(seed)
    W = np.array([np.bincount(rng.integers(0, len(D), len(D)), minlength=len(D)) for _ in range(n_boot)])
    day = lambda v: np.bincount(di, v, len(D))
    n = day(np.ones(len(R))) / 6

    def paired(vp, vm):
        d = day(vp - vm)
        b = (W @ d) / (W @ n)
        return dict(forecast=float(vp.sum() / ev), market=float(vm.sum() / ev), diff=float(d.sum() / ev),
                    ci95=[float(x) for x in np.percentile(b, [2.5, 97.5])])

    X = np.column_stack([np.ones(len(R)), logit(m), logit(p)])
    b0 = logistic(X, y)
    bs = np.array([logistic(X, y, w[di].astype(float), 12) for w in W[:1000]])
    # walk-forward gain: from the 61st date, both regressions refitted on strictly earlier dates every 7 dates
    gain = np.full(len(R), np.nan)
    ll = lambda b, Z, yy: -np.logaddexp(0, -(2 * yy - 1) * (Z @ b))
    for k in range(60, len(D), 7):
        tr, te = di < k, (di >= k) & (di < k + 7)
        gain[te] = ll(logistic(X[tr], y[tr]), X[te], y[te]) - ll(logistic(X[tr][:, :2], y[tr]), X[te][:, :2], y[te])
    ok = ~np.isnan(gain)
    out = dict(events=int(ev), days=len(D), brier=paired((p - y) ** 2, (m - y) ** 2),
               log=paired(-y * np.log(p), -y * np.log(m)),
               weights=dict(price=float(b0[1]), forecast=float(b0[2]),
                            forecast_ci95=[float(x) for x in np.percentile(bs[:, 2], [2.5, 97.5])],
                            forecast_ci90=[float(x) for x in np.percentile(bs[:, 2], [5, 95])],
                            price_ci95=[float(x) for x in np.percentile(bs[:, 1], [2.5, 97.5])]))
    if ok.any():
        g, c = np.bincount(di[ok], gain[ok], len(D)), np.bincount(di[ok], minlength=len(D))
        bb = (W @ g) / np.maximum(W @ c, 1)
        out["wf_gain_per_bracket"] = dict(mean=float(gain[ok].mean()), ci95=[float(x) for x in np.percentile(bb, [2.5, 97.5])],
                                          brackets=int(ok.sum()))
    lo, hi = out["weights"]["forecast_ci95"]
    l9, h9 = out["weights"]["forecast_ci90"]
    up = out.get("wf_gain_per_bracket", {"ci95": [0, 9]})["ci95"][1]
    out["reading"] = ("adds" if lo > 0 else "adds nothing material" if (l9 > -0.10 and h9 < 0.10) or up < 0.002 else "not settled")
    return out


def sum_arb(Q: dict) -> dict:
    """F3: six asks under $1 or six bids over $1 after fees at an hourly close, and at the next hour's worst quotes."""
    n = hits_a = hits_b = keep_a = keep_b = 0
    best, ex = -9.0, []
    for (d, c), q in sorted(Q.items()):
        ends = set.intersection(*[set(x) for x in q["c"]])
        for t in sorted(ends):
            if t >= q["close"]:
                continue
            now = [x[t] for x in q["c"]]
            nxt = [x.get(t + 3600) for x in q["c"]]
            if any(x[AC] is None or x[BC] is None or x[AC] <= x[BC] for x in now):
                continue
            n += 1

            def value(ask, bid):
                a = None if any(v is None or not 0 < v < 1 for v in ask) else 100 * (1 - sum(ask)) - sum(map(fee_cents, ask))
                no = None if any(v is None for v in bid) else [1 - v for v in bid if v > 0]
                # selling all six = buying NO on every bracket that has a bid; exactly one bracket (or none of ours) loses
                b = None if not no else 100 * (sum(1 - v for v in no) - 1) - sum(map(fee_cents, no))
                return a, b
            va, vb = value([x[AC] for x in now], [x[BC] for x in now])
            wa, wb = (value([x[AH] for x in nxt], [x[BL] for x in nxt]) if all(x is not None for x in nxt) else (None, None))
            for v, w, tag in ((va, wa, "asks"), (vb, wb, "bids")):
                if v is None:
                    continue
                best = max(best, v)
                if v > 0:
                    ok = w is not None and w > 0
                    ex.append([str(d), c, t, tag, round(v, 2), None if w is None else round(w, 2)])
                    if tag == "asks":
                        hits_a += 1
                        keep_a += ok
                    else:
                        hits_b += 1
                        keep_b += ok
    return dict(event_hours=n, asks_under=hits_a, asks_persist=keep_a, bids_over=hits_b, bids_persist=keep_b, best_cents=best,
                episodes=ex[:200])


def passive(Q: dict, which: str) -> dict:
    """F4, descriptive: bid one cent above the best YES bid (and the mirror on NO), left until the close, filled only when a later
    hour trades strictly through it. No maker fee for this series type. Filled and unfilled outcomes are both reported."""
    T, orders = [], 0
    for (d, c), q in sorted(Q.items()):
        t = int(M.decision_time(d, which).timestamp())
        for i, cs in enumerate(q["c"]):
            a = cs.get(t)
            if a is None or a[BC] is None or a[AC] is None or not a[BC] > 0 or a[AC] >= 1 or a[AC] - a[BC] < 0.0199:
                continue
            for side, px in (("yes", a[BC] + 0.01), ("no", 1 - a[AC] + 0.01)):
                orders += 1
                later = [x for e, x in cs.items() if t < e <= q["close"] and x[PL] is not None]
                hit = any(x[PL] < px - 1e-9 for x in later) if side == "yes" else any(1 - x[PH] < px - 1e-9 for x in later)
                if hit:
                    win = q["y"][i] if side == "yes" else 1 - q["y"][i]
                    T.append(dict(day=d, game_id=f"{c}{i}{side}", value=100 * (win - px), direct=0.0, stress=0.0, price=px,
                                  win=win))
    return dict(orders=orders, **{k: v for k, v in summary(T).items() if k not in ("direct_grid", "stress")})


def sha(path: str) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


def freeze_ok() -> dict:
    """The frozen candidates, only if results/freeze.json matches the committed protocol and config."""
    p = f"{RES}/freeze.json"
    if not os.path.exists(p):
        raise K.Sealed("no freeze: confirm stays closed")
    f = json.load(open(p))
    if f["config_sha"] != sha(f"{EXP}/config.yaml") or not f["candidates"]:
        raise K.Sealed("config changed since the freeze, or no candidate was frozen")
    return f


# ---------------------------------------------------------------- commands
def price_rows(Q: dict, when) -> list:
    """Bracket records without a forecast at when(day) -> datetime, for F2."""
    out = []
    for (d, c), q in sorted(Q.items()):
        t = int(when(d).timestamp())
        if t < q["close"]:
            out += [dict(day=d, city=c, i=i, y=q["y"][i], yes=entry(q["c"][i], t, "yes"), no=entry(q["c"][i], t, "no"))
                    for i in range(6)]
    return out


TIMES = {"D1": lambda d: M.decision_time(d, "D1"), "D2": lambda d: M.decision_time(d, "D2"),
         "21Z": lambda d: dt.datetime.combine(d, dt.time(21), UTC)}


def line(s: dict) -> str:
    if not s.get("trades"):
        return "no trades"
    f = lambda v: "n/a" if v is None else f"{v:+.2f}"
    return (f"{s['trades']} trades, {s['days']} days, won {100 * s['win']:.1f}% at {100 * s['price']:.1f}c; net {s['mean']:+.2f}c "
            f"[{s['lo']:+.2f}, {s['hi']:+.2f}]" + (f", stress {s['stress']:+.2f}c" if "stress" in s else "")
            + f", halves {f(s['first_half'])} / {f(s['second_half'])}")


class Looks:
    """Numbered explore looks with a hard cap; every one lands in the log, flagged or not."""

    def __init__(self, cap: int = 40):
        self.cap, self.rows, self.out = cap, [], {}

    def add(self, name: str, result, text: str, intervals: int = 1) -> None:
        if len(self.rows) >= self.cap:
            raise RuntimeError("look budget spent")
        self.rows.append((name, text, intervals))
        self.out[name] = result

    def write(self) -> None:
        n = sum(r[2] for r in self.rows)
        with open(f"{EXP}/exploration_log.md", "w") as f:
            f.write("# Experiment 008 exploration log\n\nEvent dates 2026-05-01 to 2026-10-31. At most "
                    f"{self.cap} looks. Money is net cents per contract (10 contracts, taker, held to settlement), hourly-quote "
                    "scenario. Brackets are one-sided 97.5% bounds from resampling whole dates.\n\n"
                    f"{len(self.rows)} looks holding {n} intervals. If nothing were there, about {0.025 * n:.1f} intervals would still "
                    "show a lower bound above zero by chance (fewer in practice, because every trade pays a fee).\n\n"
                    "| # | Look | Result |\n|---|---|---|\n")
            for i, (a, t, _) in enumerate(self.rows, 1):
                f.write(f"| {i} | {a} | {t} |\n")


def score_line(s: dict) -> str:
    c = lambda v: f"[{v[0]:+.4f}, {v[1]:+.4f}]"
    w = s["weights"]
    g = s.get("wf_gain_per_bracket")
    return (f"{s['events']} city-days, {s['days']} dates. Brier forecast {s['brier']['forecast']:.4f}, market {s['brier']['market']:.4f}, "
            f"difference {s['brier']['diff']:+.4f} {c(s['brier']['ci95'])}; log score {s['log']['forecast']:.4f} against "
            f"{s['log']['market']:.4f}, difference {s['log']['diff']:+.4f} {c(s['log']['ci95'])} (lower is better). Joint regression: price "
            f"{w['price']:.2f} {c(w['price_ci95'])}, forecast {w['forecast']:.2f} {c(w['forecast_ci95'])}"
            + (f"; walk-forward gain {g['mean']:+.5f} {c(g['ci95'])} per bracket" if g else "") + f". Reading: {s['reading']}")


def explore(cfg: dict) -> dict:
    Q, L = quotes(EXPLORE, cfg), Looks()
    cov = {c: sum(1 for k in Q if k[1] == c) for c in cfg["stations"]}
    meta, best = {"coverage": cov, "city_days_possible": len(days(EXPLORE))}, []
    J = {}
    for w in cfg["decisions"]:
        J[w], meta[w] = joined(EXPLORE, w, cfg, Q)
        why = {}
        for r in J[w]:
            why[r["yes"][1] or "ok"] = why.get(r["yes"][1] or "ok", 0) + 1
        meta[w]["quotes"] = why
    for w in cfg["decisions"]:
        s = scores(J[w])
        L.add(f"F1 scores {w}", s, score_line(s), 3)
    for w in cfg["decisions"]:
        for m in cfg["f1_margins_cents"]:
            def pick(r, side, now, e, m=m):
                p = r["p"] if side == "yes" else 1 - r["p"]
                return 100 * (p - e) - fee_cents(e) >= m
            s = summary(trade_rows(J[w], pick))
            L.add(f"F1 trade {w}, margin {m}c", s, line(s))
            best.append((f"F1 {w} {m}c", s))
    e = cfg["f2_bands"]
    for w, when in TIMES.items():
        P = price_rows(Q, when)
        for side in ("yes", "no"):
            t = {}
            for a, b in zip(e, e[1:]):
                t[f"{100 * a:.0f}-{100 * b:.0f}c"] = summary(trade_rows(P, lambda r, sd, now, en, a=a, b=b: sd == side and a <= en < b))
            L.add(f"F2 buy {side.upper()} at {w}, by price", t, "; ".join(
                f"{k}: {v['mean']:+.2f} [{v['lo']:+.2f}, {v['hi']:+.2f}] n={v['trades']}" for k, v in t.items() if v["trades"]),
                sum(1 for v in t.values() if v["trades"]))
            best += [(f"F2 {side} {w} {k}", v) for k, v in t.items()]
    a = sum_arb(Q)
    L.add("F3 six-way sums, every hour", a, f"{a['event_hours']} event-hours; asks under $1 after fees {a['asks_under']}, still there at the "
          f"next hour's worst quotes {a['asks_persist']}; bids over $1 {a['bids_over']}, persisting {a['bids_persist']}; best {a['best_cents']:+.2f}c")
    for w in cfg["decisions"]:
        s = passive(Q, w)
        L.add(f"F4 resting bids {w} (descriptive)", s, f"{s['orders']} orders; filled: {line(s)}")
    follow_up(cfg, Q, L)
    out = dict(meta=meta, looks=L.out, qualifying=[n for n, s in best if qualifies(s)])
    json.dump(out, open(f"{RES}/explore.json", "w"), indent=1, default=str)
    L.write()
    return out


def band(side: str, lo: float, hi: float):
    return lambda r, sd, now, e: sd == side and lo <= e < hi


def day_before(hour: int):
    return lambda d: dt.datetime.combine(d - dt.timedelta(days=1), dt.time(hour), UTC)


def volume(Q: dict, when, lo: float, hi: float) -> dict:
    """Contracts traded, both sides, in the hour after the decision in the YES band: an upper limit on what could be bought."""
    v = []
    for (d, c), q in Q.items():
        t = int(when(d).timestamp())
        for cs in q["c"]:
            e, _ = entry(cs, t, "yes")
            if e and lo <= e[1] < hi:
                v.append(cs[t + 3600][VOL] or 0.0)
    return dict(n=len(v), quartiles=[float(x) for x in np.percentile(v, [25, 50, 75])], share_under_10=float(np.mean(np.array(v) < 10)))


def follow_up(cfg: dict, Q: dict, L: Looks) -> None:
    """Looks taken after the first 17, on the one cell that met the freeze rule: YES at 40-60c at D1."""
    pick, short = band("yes", .4, .6), lambda v: f"{v['mean']:+.2f} [{v['lo']:+.2f}, {v['hi']:+.2f}] stress {v['stress']:+.2f} n={v['trades']}"
    show = lambda t: "; ".join(f"{k}: {short(v)}" for k, v in t.items())
    h = {f"{x}Z": summary(trade_rows(price_rows(Q, day_before(x)), pick)) for x in range(15, 24)}
    L.add("Follow-up: same cell at other hours of the day before", h, show(h), 9)
    T = trade_rows(price_rows(Q, TIMES["D1"]), pick)
    for name, key, vals in (("city", lambda t: t["city"], list(cfg["stations"])), ("month", lambda t: t["day"].month, range(5, 11)),
                            ("entry price", lambda t: 5 * int(t["price"] * 20 + 1e-6), (40, 45, 50, 55))):
        r = {str(v): summary([t for t in T if key(t) == v]) for v in vals}
        L.add(f"Follow-up: same cell by {name}", r, show(r), len(r))
    best = max({t["day"] for t in T}, key=lambda d: sum(t["value"] for t in T if t["day"] == d))
    s = summary([t for t in T if t["day"] != best])
    L.add("Follow-up: same cell without its best date", s, line(s))
    v = volume(Q, TIMES["D1"], .4, .6)
    L.add("Follow-up: contracts traded in the next hour (no outcome)", v, f"quartiles {[round(x) for x in v['quartiles']]}, under 10 contracts in "
          f"{100 * v['share_under_10']:.0f}% of {v['n']} cases", 0)


def verdict(s: dict, rule: dict) -> str:
    """Frozen wording. s: summary at the candidate's alpha."""
    if not s.get("trades") or s["trades"] < rule["min_trades"] or s["days"] < rule["min_days"]:
        return "inconclusive"
    if s["lo"] > 0 and s["mean"] >= rule["min_mean_cents"]:
        return "survives confirm (scenario: hourly quotes, 10 contracts, no depth)"
    if s["mean"] <= 0 or s["hi"] < rule["min_mean_cents"]:
        return "fails confirm"
    return "inconclusive"


def bounds_at(T: list, alpha: float, n_boot: int = 20_000, seed: int = 1) -> tuple:
    """One-sided bounds at alpha for the mean per trade, resampling whole dates."""
    D = sorted({t["day"] for t in T})
    n, v = np.zeros(len(D)), np.zeros(len(D))
    for t in T:
        n[D.index(t["day"])] += 1
        v[D.index(t["day"])] += t["value"]
    i = np.random.default_rng(seed).integers(0, len(D), (n_boot, len(D)))
    b = v[i].sum(1) / n[i].sum(1)
    return float(np.quantile(b, alpha)), float(np.quantile(b, 1 - alpha))


def committed(paths) -> bool:
    import subprocess
    g = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout
    return not g("status", "--porcelain", "--", *paths).strip() and all(g("ls-files", "--", p).strip() for p in paths)


def unlock() -> dict:
    f = freeze_ok()
    if not committed([f"{EXP}/protocol.md", f"{EXP}/config.yaml", f"{RES}/freeze.json", "runmon/exp008.py", "runmon/weather"]):
        raise K.Sealed("protocol, config, freeze and code must be committed first")
    return f


def freeze(cfg: dict) -> None:
    ok = set(json.load(open(f"{RES}/explore.json"))["qualifying"])
    if not cfg["candidates"] or any(c["explore_cell"] not in ok for c in cfg["candidates"]):
        raise SystemExit("a candidate did not meet the freeze rule on explore")
    json.dump({"config_sha": sha(f"{EXP}/config.yaml"), "explore_sha": sha(f"{RES}/explore.json"), "candidates": cfg["candidates"],
               "rule": cfg["confirm_rule"]}, open(f"{RES}/freeze.json", "w"), indent=1)


def confirm(cfg: dict) -> dict:
    f, log = unlock(), ExperimentAccessLog(f"{EXP}/access_log.jsonl")
    missing = [B.event_ticker(c, d) for d in days(CONFIRM) for c in cfg["stations"] if (c, d) not in SEEN
               and not os.path.exists(os.path.join(K.ROOT, B.event_ticker(c, d) + ".json"))]
    if missing:
        raise SystemExit(f"{len(missing)} confirm events not downloaded, e.g. {missing[:3]}")
    log.require_first_access("008-confirm", f["config_sha"])
    log.record("008-confirm", f["config_sha"], "one run of the frozen candidates, event dates 2026-11-01 to 12-30", "runmon.exp008")
    Q, out = quotes(CONFIRM, cfg), {}
    for c in f["candidates"]:
        T = trade_rows(price_rows(Q, TIMES[c["time"]]), band(c["side"], c["lo"], c["hi"]))
        s = summary(T)
        s["lo"], s["hi"] = bounds_at(T, c["alpha"]) if T else (None, None)
        s.pop("first_half", None), s.pop("second_half", None)
        out[c["name"]] = dict(**s, alpha=c["alpha"], verdict=verdict(s, f["rule"]), volume=volume(Q, TIMES[c["time"]], c["lo"], c["hi"]),
                              rows=[{k: (str(v) if k == "day" else v) for k, v in t.items()} for t in T])
    json.dump({"events": len(Q), "candidates": out}, open(f"{RES}/confirm.json", "w"), indent=0)
    return out


def settlement(cfg: dict, block=EXPLORE) -> dict:
    """Rules wording by date, station named in the rules, and settled brackets against the NWS climate report."""
    rows, wording = [], {}
    for d in days(block):
        for c, st in cfg["stations"].items():
            p = os.path.join(K.ROOT, B.event_ticker(c, d) + ".json")
            if not os.path.exists(p):
                continue
            ms = json.load(open(p))["markets"]
            if not ms:
                continue
            r = ms[0].get("rules_primary", "") + " " + ms[0].get("rules_secondary", "")
            src = B.source(r)
            wording.setdefault(f"{c}|{src}", []).append(str(d))
            y = cli_reports.fetch(d, nbm.STATIONS, CONFIRM[0]).get(st)
            win = [m for m in ms if m.get("result") == "yes"]
            rows.append(dict(day=str(d), city=c, src=src, cli=y and y["high"], value=win[0].get("expiration_value") if win else None,
                             match=None if not (y and win) else B.settles_yes(B.bounds(win[0]), y["high"]), n=len(ms)))
    out = {"rules_dates": {k: [min(v), max(v), len(v)] for k, v in wording.items()}, "rows": rows}
    json.dump(out, open(f"{RES}/settlement.json", "w"), indent=0)
    return out


def main(argv=None) -> None:
    a = argv or sys.argv[1:]
    cfg = config()
    if a[:2] == ["download", "explore"]:
        K.download(days(EXPLORE), log=lambda s: print(s, flush=True))
    elif a[:2] == ["download", "confirm"]:
        f = unlock()
        ExperimentAccessLog(f"{EXP}/access_log.jsonl").record("008-confirm-download", f["config_sha"], "download only", "runmon.exp008")
        K.download(days(CONFIRM), log=lambda s: print(s, flush=True), confirm_unlocked=True, skip=SEEN)
    elif a[0] == "freeze":
        freeze(cfg)
    elif a[0] == "confirm":
        for n, r in confirm(cfg).items():
            print(n, {k: v for k, v in r.items() if k != "rows"})
    elif a[0] == "settlement":
        print(json.dumps(settlement(cfg)["rules_dates"], indent=1))
    elif a[0] == "explore":
        r = explore(cfg)
        print(json.dumps(r["meta"], indent=1, default=str), "\nqualifying:", r["qualifying"])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
