"""Experiment 013: 012's test again on the part of its window that 012 never downloaded (paper research, history only).

  python -m runmon.exp013 audit012   012's opened fills under 013's wider errors, taker fee and trend -> experiments/012/results/audit.json
  python -m runmon.exp013 power      chance of each verdict under assumed true edges, from 012's fills -> results/power.json
  python -m runmon.exp013 fetch      candles, then prints, market by market in 012's saved order; stops on time alone; safe to restart
  python -m runmon.exp013 primary    one logged look at the primary, then recency and the descriptive table
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import math
import os
import sys
import time
import urllib.error

import numpy as np
import yaml
from scipy.stats import norm, t as student

from runmon import exp010 as X
from runmon import exp011 as E
from runmon import exp012 as Z
from runmon.eval.guards import ExperimentAccessLog

EXP, RAW = "experiments/013", "data/raw/kalshi_013"
RES, LOG = f"{EXP}/results", f"{EXP}/access_log.jsonl"
FILES = [f"{EXP}/protocol.md", f"{EXP}/config.yaml", "runmon/exp013.py", "runmon/exp012.py", "runmon/exp011.py", "runmon/exp010.py", "tests/test_exp013.py",
         "experiments/012/results/order.json"]
Sealed = X.Sealed
CROSS = "taker fee on crossing orders"


def config() -> dict:
    return yaml.safe_load(open(f"{EXP}/config.yaml"))


def locked() -> None:
    if not X.committed(FILES):
        raise Sealed("protocol, config, code and tests must be committed first")


# ---------------------------------------------------------------- order and download
def rest_of_order(cfg: dict) -> list:
    """012's saved order from cfg['skip'] on. Refuses another order, or one of which 012 did not take exactly the first part."""
    O = json.load(open(f"{Z.RAW}/order.json"))
    h = hashlib.sha256("\n".join(m["ticker"] for m in O).encode()).hexdigest()
    if h != cfg["order_sha256"] or h != json.load(open(f"{Z.RES}/order.json"))["order_sha256"]:
        raise Sealed("not the order that 012 fixed")
    if [r["ticker"] for r in Z.records(f"{Z.RAW}/markets.jsonl")] != [m["ticker"] for m in O[:cfg["skip"]]]:
        raise Sealed("012 did not take exactly the first part of the order")
    return O[cfg["skip"]:]


def one_market(k: Z.Client, m: dict, cfg: dict) -> dict:
    """As in 012, with the trade id kept as a fifth field of each print. A repeated id is dropped and counted."""
    a, missing = m["close"] - 900, False
    try:
        cs = Z.candles(k.get(f"/historical/markets/{m['ticker']}/candlesticks", start_ts=a, end_ts=m["close"], period_interval=1))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        cs, missing = [], True
    T, blocks, seen, repeated = [], 0, set(), 0
    for x, y in E.runs(E.quotes(cs, m["close"], cfg)):
        for p in k.paginate("/historical/trades", "trades", ticker=m["ticker"], min_ts=x, max_ts=y, limit=1000):
            i = p.get("trade_id")
            if i is not None and i in seen:
                repeated += 1
                continue
            seen.add(i)
            if p.get("is_block_trade"):
                blocks += 1
            else:
                T.append(Z.slim_print(p) + [i])
    return dict(ticker=m["ticker"], candles=cs, blocks=blocks, repeated=repeated, prints=sorted(T, key=lambda p: p[0]), **({"not_found": True} if missing else {}))


def fetch(log=print) -> None:
    """Logs counts of requests and markets only: no outcome, no fill, no money."""
    locked()
    cfg, O = config(), rest_of_order(config())
    k, p, start = Z.Client(cfg), f"{RAW}/markets.jsonl", f"{RAW}/started.json"
    k.closes = {m["ticker"]: m["close"] for m in O}
    done = {r["ticker"] for r in Z.records(p, repair=True)}
    sha = X.sha(f"{EXP}/config.yaml")
    if not os.path.exists(start):
        ExperimentAccessLog(LOG).record("013-download", sha, "candles and prints of the rest of 012's order", "runmon.exp013")
        X.save(start, dict(time=time.time(), config_sha=sha))
    s = json.load(open(start))
    if s["config_sha"] != sha:
        raise Sealed("config changed since the download started")
    log(f"{len(O)} markets, already {len(done)}")
    with open(p, "a") as f:
        for i, m in enumerate(O):
            if m["ticker"] in done:
                continue
            if time.time() - s["time"] > cfg["fetch_seconds"]:
                log(f"time limit after {i} of {len(O)} markets, requests {k.n_requests} refused {k.n_429}")
                return
            f.write(json.dumps(one_market(k, m, cfg)) + "\n")
            f.flush()
            os.fsync(f.fileno())
            if i % 100 == 0:
                log(f"{i}/{len(O)} requests {k.n_requests} refused {k.n_429} {time.time() - s['time']:.0f}s")
    log(f"done: all {len(O)} markets, requests {k.n_requests} refused {k.n_429}")


def dataset(cfg: dict) -> tuple:
    O, R = rest_of_order(cfg), {r["ticker"]: r for r in Z.records(f"{RAW}/markets.jsonl")}
    L = {m["ticker"]: m for s in cfg["series"] for m in json.load(open(f"{Z.RAW}/list/{s}.json"))}
    got = [m for m in O if m["ticker"] in R]
    if got != O[:len(got)] or len(got) != len(R):
        raise RuntimeError("the sample is not a prefix of the rest of the order")
    D, n = [], collections.Counter(no_candles=0, not_found=0, with_quote=0, quote_minutes=0, prints=0, prints_without_id=0, repeated_ids=0, block_trades=0, early_closed=0)
    for m in got:
        r, x = R[m["ticker"]], L[m["ticker"]]
        q = E.quotes(r["candles"], m["close"], cfg)
        n.update(no_candles=not r["candles"], not_found=bool(r.get("not_found")), with_quote=bool(q), quote_minutes=len(q), prints=len(r["prints"]), block_trades=r["blocks"],
                 prints_without_id=sum(p[4] is None for p in r["prints"]), repeated_ids=r["repeated"], early_closed=X.ts(x["close_time"]) < m["close"])
        if q:
            D.append(dict(m, day=dt.date.fromisoformat(m["day"]), quotes=q, prints=r["prints"], yes=int(x["result"] == "yes"), tick=x["price_level_structure"]))
    cells, have = (collections.Counter((m["day"], m["series"]) for m in S) for S in (O, got))
    sh = [have[c] / cells[c] for c in cells]
    return D, dict(n, available=len(O), fetched=len(got), days=len({m["day"] for m in got}), cell_share=[min(sh), max(sh)],
                   by_series=dict(sorted(collections.Counter(m["series"] for m in got).items())))


# ---------------------------------------------------------------- fills
def crossing(t: int, side: int, price: float, prints: list, arrive: float, life: float) -> bool:
    """True if, between arrival and our first fill (both included), a taker sold the longshot at our price or higher: a bid stood there, and our order may have hit it."""
    a, hit = t + arrive, False
    for p in prints:
        if p[0] < a:
            continue
        if p[0] >= a + life:
            break
        q, buy = E.shot(p, side)
        if buy and q > price + 1e-9:
            return hit or any(z[0] == p[0] and not E.shot(z, side)[1] and E.shot(z, side)[0] >= price - 1e-9 for z in prints)
        hit |= not buy and q >= price - 1e-9
    return hit


def fills(D: list, cfg: dict, **kw) -> tuple:
    """011's simulate, one market at a time, so that each fill also knows its market, side and tick."""
    out, n = [], collections.Counter()
    a, life = kw.get("arrive", cfg["arrival_s"]["primary"]), kw.get("life", cfg["life_s"]["primary"])
    for m in D:
        T, c = E.simulate("C2", [m], cfg, **kw)
        n.update(c)
        for f in T:
            t = m["close"] - f["left"]
            side = next(q[1] for q in m["quotes"] if q[0] == t)
            out.append(dict(f, ticker=m["ticker"], side=side, tick=m.get("tick"), cross=crossing(t, side, f["price"], m["prints"], a, life)))
    return out, dict(n)


def charge(T: list, rate: float, only=lambda f: True) -> list:
    return [dict(f, value=f["value"] - 100 * rate * f["price"] * (1 - f["price"]) * bool(only(f))) for f in T]


# ---------------------------------------------------------------- inference
def arrays(T: list) -> tuple:
    return np.array([f["n"] for f in T], float), np.array([f["value"] for f in T], float)


def day_blocks(T: list, size: int, offset: int = 0) -> np.ndarray:
    """Consecutive dates with fills in groups of `size`, from the first date (offset: the first group is that much shorter)."""
    ix = {d: (i + offset) // size for i, d in enumerate(sorted({f["day"] for f in T}))}
    return np.array([ix[f["day"]] for f in T])


def cluster(w, r, key) -> tuple:
    """(standard error of a weighted mean from residuals r clustered by key, number of clusters), with the G/(G-1) correction."""
    u, k = np.unique(key, return_inverse=True)
    G = len(u)
    return (math.sqrt(float((np.bincount(k, w * r) ** 2).sum()) * G / (G - 1)) / w.sum() if G > 1 else float("inf")), G


def summary(T: list, cfg: dict) -> dict:
    """Net cents per contract. Limits: the widest of resampled days, resampled windows (neither narrower than binomial), the binomial error and 5-day blocks with a t quantile."""
    days = sorted({f["day"] for f in T})
    if len(days) < 2:
        return dict(fills=len(T), days=len(days))
    w, v = arrays(T)
    W, a = w.sum(), cfg["alpha_each"]
    mean, loss, price = (float((w * x).sum() / W) for x in (v, np.array([f["lost"] for f in T]), np.array([f["price"] for f in T])))
    p = max(loss, price)
    floor = 100 * math.sqrt(p * (1 - p) * float((w ** 2).sum())) / W
    M, se = {"binomial": [mean - norm.ppf(1 - a) * floor, mean + norm.ppf(1 - a) * floor]}, {"binomial": floor}
    for name, key in (("days", "day"), ("windows", "block")):
        b = E.ratio_draws(T, key, cfg["draws"])
        s = max(1.0, floor / max(float(np.std(b)), 1e-12))
        M[name], se[name] = [float(mean + (np.quantile(b, u) - mean) * s) for u in (a, 1 - a)], float(np.std(b) * s)
    s, G = cluster(w, v - mean, day_blocks(T, cfg["block_days"]))
    h = s * float(student.ppf(1 - a, G - 1)) if G > 1 else float("inf")
    M["5-day blocks"], se["5-day blocks"] = [mean - h, mean + h], s
    s7, G7 = cluster(w, v - mean, np.array([str(f["day"].isocalendar()[:2]) for f in T]))
    h7 = s7 * float(student.ppf(1 - a, G7 - 1)) if G7 > 1 else float("inf")
    return dict(fills=len(T), contracts=float(W), days=len(days), windows=len({f["block"] for f in T}), blocks=G, mean=mean, lo=min(x[0] for x in M.values()), hi=max(x[1] for x in M.values()),
                limits=M, se=se, widest=min(M, key=lambda k: M[k][0]), weeks_t=[mean - h7, mean + h7], loss=loss, price=price, dollars_per_day=float((w * v).sum() / 100 / len(days)),
                smallest_edge=mean - min(x[0] for x in M.values()) + .8416 * max(se.values()))


def mean_of(T: list):
    w, v = arrays(T)
    return float((w * v).sum() / w.sum()) if len(T) else None


def halves(T: list, cfg: dict) -> tuple:
    return mean_of([f for f in T if f["day"] <= cfg["half_ends"]]), mean_of([f for f in T if f["day"] > cfg["half_ends"]])


def slope(T: list, cfg: dict) -> dict:
    """Contract-weighted straight line of net cents on the calendar date. Error: the larger of days and 5-day blocks as clusters; limits with a t quantile for the blocks."""
    w, v = arrays(T)
    d0, d1 = min(f["day"] for f in T), max(f["day"] for f in T)
    x = np.array([(f["day"] - d0).days for f in T], float)
    xb, mean = (w * x).sum() / w.sum(), (w * v).sum() / w.sum()
    S = (w * (x - xb) ** 2).sum()
    b = float((w * (x - xb) * v).sum() / S)
    r = (v - mean - b * (x - xb)) * (x - xb) * w.sum() / S
    sd, n = cluster(w, r, x)
    sb, G = cluster(w, r, day_blocks(T, cfg["block_days"]))
    q = float(student.ppf(1 - cfg["alpha_each"], G - 1))
    h = max(q * sb, float(student.ppf(1 - cfg["alpha_each"], n - 1)) * sd)
    return dict(per_day=b, se_days=sd, se_blocks=sb, z_days=b / sd, t_blocks=b / sb, lo=b - h, hi=b + h, p_falling_days=float(student.cdf(b / sd, n - 1)), p_falling_blocks=float(student.cdf(b / sb, G - 1)),
                first=str(d0), last=str(d1), line_at_first=float(mean - b * xb), line_at_last=float(mean + b * ((d1 - d0).days - xb)))


def verdict(s: dict, means: dict, half: tuple, cfg: dict) -> str:
    """The protocol's order. means: estimates at 2 s arrival, under hidden bad fills and with the taker fee on crossing orders."""
    if s["fills"] < cfg["min_fills"] or s["days"] < cfg["min_days"]:
        return "untestable"
    ok = [s["lo"] > 0, s["mean"] >= cfg["min_edge"], *((means.get(k) or 0) > 0 for k in ("arrival 2", "hidden bad fills", CROSS)), *((h or 0) > 0 for h in half)]
    if all(ok):
        return "repeated on the other half of the same days"
    return "not repeated: below 012's figure" if s["hi"] < cfg["below_012"] else "undecided"


def recency(T: list, cfg: dict) -> dict:
    a, b = cfg["recent"]
    return dict(slope=slope(T, cfg), november=summary([f for f in T if a <= f["day"] <= b], cfg))


def analyse(D: list, cov: dict, cfg: dict, D12: list | None = None, old: list | None = None) -> dict:
    """D decides. D12 (012's markets) and old (011's days) only enter figures labelled as description."""
    T, n = fills(D, cfg)
    s, half = summary(T, cfg), halves(T, cfg)
    S = {f"arrival {a}": dict(arrive=a) for a in cfg["arrival_s"]["stress"]}
    S.update({f"life {x}": dict(life=x) for x in cfg["life_s"]["stress"]})
    S.update({"hidden bad fills": dict(hidden=True), "front of the queue": dict(touch=True), "every order fills": dict(every=True)})
    S = {k: summary(fills(D, cfg, **kw)[0], cfg) for k, kw in S.items()}
    c = charge(T, cfg["taker_rate"], lambda f: f["cross"])
    S[CROSS] = dict(summary(c, cfg), crossing_fills=sum(f["cross"] for f in T))
    S["maker fee 0.0175 x P x (1-P)"] = summary(charge(T, cfg["maker_rate_described"]), cfg)
    b = cfg["burn_in_described"]
    early = {x: sorted({m["day"] for m in D if m["series"] == x})[:b["dates"]] for x in b["series"]}
    S["gold, oil and silver without their first five dates"] = summary([f for f in T if f["day"] not in early.get(f["series"], [])], cfg)
    out = dict(coverage=cov, primary=dict(s, orders=n.get("orders", 0), counts=n, fill_rate=len(T) / max(1, n.get("orders", 0)), quote_loss=E.base_rates(D, "C2", cfg)[0]), halves=half,
               verdict=verdict(s, {k: x.get("mean") for k, x in S.items()}, half, cfg), recency=recency(T, cfg), descriptive=S,
               block_offsets=[[round(float(x), 3) for x in (lambda z: (z[0], z[1], mean_of(T) - z[0] * student.ppf(1 - cfg["alpha_each"], z[1] - 1)))(
                   cluster(*(lambda w, v: (w, v - mean_of(T)))(*arrays(T)), day_blocks(T, cfg["block_days"], o)))] for o in range(cfg["block_days"])])
    for name, key in (("month", lambda f: f"{f['day']:%Y-%m}"), ("series", lambda f: f["series"]), ("tick", lambda f: f["tick"])):
        out[f"by_{name}"] = {g: summary([f for f in T if key(f) == g], cfg) for g in sorted({key(f) for f in T})}
    if D12 is not None:
        A = T + fills(D12, cfg)[0]
        cA = charge(A, cfg["taker_rate"], lambda f: f["cross"])
        out["all_markets"] = dict(note="012 and 013 together: description, no verdict", result=summary(A, cfg), halves=halves(A, cfg), recency=recency(A, cfg),
                                  with_taker_fee_on_crossing=summary(cA, cfg), by_month={g: summary([f for f in A if f"{f['day']:%Y-%m}" == g], cfg) for g in sorted({f"{f['day']:%Y-%m}" for f in A})})
        if old is not None:
            P = fills(old, cfg)[0]
            out["with_011"] = dict(note="includes the days that chose the rule: description", from_november=summary([f for f in A if f["day"] >= cfg["recent"][0]] + P, cfg),
                                   only_013_from_november=summary([f for f in T if f["day"] >= cfg["recent"][0]] + P, cfg), slope_all=slope(A + P, cfg), only_011=summary(P, cfg))
    return out


def primary() -> dict:
    """One look. Everything that could fail (reading the files) happens before the access is logged."""
    cfg, log, sha = config(), ExperimentAccessLog(LOG), X.sha(f"{EXP}/config.yaml")
    log.require_first_access("013-primary", sha)
    locked()
    s = json.load(open(f"{RAW}/started.json"))
    if s["config_sha"] != sha:
        raise Sealed("config changed since the download started")
    D, cov = dataset(cfg)
    if cov["fetched"] < cov["available"] and time.time() - s["time"] < cfg["fetch_seconds"]:
        raise Sealed("the download has not finished")
    D12, old = Z.dataset(Z.config())[0], E.dataset("explore", E.config())[0]
    log.record("013-primary", sha, "one look at the primary", "runmon.exp013")
    r = analyse(D, cov, cfg, D12, old)
    X.save(f"{RES}/primary.json", r)
    return r


# ---------------------------------------------------------------- 012 again, and power
def audit012() -> dict:
    """012's opened data under 013's wider errors. Also the rehearsal of analyse() before 013's own look. 012's verdict is not touched."""
    cfg = config()
    D, cov = Z.dataset(Z.config())
    r = analyse(D, cov, cfg, None, None)
    out = dict(note="Description, after 012's look. The verdict word of 012 stands as the rule fixed beforehand gave it.", **{k: r[k] for k in ("primary", "halves", "recency", "block_offsets")},
               **{k: r["descriptive"][k] for k in (CROSS, "maker fee 0.0175 x P x (1-P)", "gold, oil and silver without their first five dates")})
    X.save("experiments/012/results/audit.json", out)
    return out


def power(reps: int = 20000) -> dict:
    """Chance of each verdict if the true edge were mu, by resampling 012's 5-day blocks inside each half. 013 has 19,596 markets against 20,651: deviations are widened by the root of the ratio.
    Only 012's opened fills are used."""
    cfg = config()
    D = Z.dataset(Z.config())[0]
    V = {"main": fills(D, cfg)[0], "arrival 2": fills(D, cfg, arrive=2)[0], "hidden bad fills": fills(D, cfg, hidden=True)[0]}
    V[CROSS] = charge(V["main"], cfg["taker_rate"], lambda f: f["cross"])
    days = sorted({f["day"] for f in V["main"]})
    b = {d: i // cfg["block_days"] for i, d in enumerate(days)}
    G = max(b.values()) + 1
    first = np.array([max(d for d in days if b[d] == g) <= cfg["half_ends"] for g in range(G)])
    N, S = {}, {}
    for k, T in V.items():
        T = [f for f in T if f["day"] in b]
        w, v = arrays(T)
        g = np.array([b[f["day"]] for f in T])
        N[k], S[k] = np.bincount(g, w, G), np.bincount(g, w * v, G)
    m = {k: S[k].sum() / N[k].sum() for k in V}
    h = [S["main"][q].sum() / N["main"][q].sum() for q in (first, ~first)]
    s12 = summary(V["main"], dict(cfg, draws=20000))
    ratio = math.sqrt(cfg["skip"] / (len(json.load(open(f"{Z.RAW}/order.json"))) - cfg["skip"]))
    other = (s12["mean"] - min(s12["limits"][k][0] for k in ("binomial", "days", "windows"))) * ratio
    rng, tq = np.random.default_rng(13), float(student.ppf(.99, G - 1))
    i1, i2 = np.flatnonzero(first), np.flatnonzero(~first)
    out = []
    for shape in ("same in both halves", "falling as in 012"):
        for mu in (0, .3, .5, .74, 1.0, 1.25, 1.5):
            if shape != "same in both halves" and mu == 0:
                continue
            t1, t2 = (mu, mu) if shape == "same in both halves" else (mu * h[0] / m["main"], mu * h[1] / m["main"])
            sh = np.where(first, t1 - h[0], t2 - h[1])
            j1, j2 = rng.choice(i1, (reps, len(i1))), rng.choice(i2, (reps, len(i2)))
            j = np.concatenate([j1, j2], 1)

            def est(k, jj, centre):
                return centre + ((S[k] + N[k] * sh)[jj].sum(1) / N[k][jj].sum(1) - centre) * ratio
            e = est("main", j, mu)
            r = (S["main"] + N["main"] * sh)[j] - (e[:, None] - mu) / ratio * N["main"][j] - mu * N["main"][j]
            se = np.sqrt((r ** 2).sum(1) * G / (G - 1)) / N["main"][j].sum(1) * ratio
            half = np.maximum(tq * se, other)
            ok = (e - half > 0) & (e >= cfg["min_edge"]) & (est("main", j1, t1) > 0) & (est("main", j2, t2) > 0)
            for k in ("arrival 2", "hidden bad fills", CROSS):
                ok &= est(k, j, mu + m[k] - m["main"]) > 0
            no = ~ok & (e + half < cfg["below_012"])
            out.append(dict(true_edge=mu, shape=shape, repeated=float(ok.mean()), not_repeated=float(no.mean()), undecided=float((~ok & ~no).mean()), limit_above_zero=float((e - half > 0).mean()),
                            sd=float(e.std()), half_width=float(np.median(half))))
    se13 = s12["se"]["5-day blocks"] * ratio
    z12, crit = m["main"] / s12["se"]["5-day blocks"], max(tq * se13, other) / se13
    false = {str(rho): float(1 - norm.cdf((crit - rho * z12) / math.sqrt(1 - rho ** 2))) for rho in (0, .06, .14, .38)}
    r = dict(expected_error=se13, expected_half_width=max(tq * se13, other), smallest_edge_80=max(tq * se13, other) + .8416 * se13, blocks=G, table=out,
             chance_repeated_if_truth_zero_given_012_by_shared_noise=false)
    X.save(f"{RES}/power.json", r)
    return r


def line(s: dict) -> str:
    return f"{s['fills']} fills, {s['days']} days: too few" if s.get("mean") is None else f"{s['fills']} fills, {s['days']} days, {s['mean']:+.3f}c [{s['lo']:+.3f}, {s['hi']:+.3f}] ({s['widest']})"


def main(argv=None) -> None:
    a = argv or sys.argv[1:]
    if a == ["fetch"]:
        fetch(lambda s: print(s, flush=True))
    elif a == ["primary"]:
        r = primary()
        print(r["verdict"], "\n", line(r["primary"]))
    elif a in (["audit012"], ["power"]):
        print(json.dumps(globals()[a[0]](), indent=1))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
