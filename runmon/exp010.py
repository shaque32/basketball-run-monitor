"""Experiment 010: price-only rules held to settlement in markets that settle in bulk (paper research, historical quotes).

  python -m runmon.exp010 fetch-fav explore      lists and candles of families A and B (confirm: only after a committed freeze)
  python -m runmon.exp010 fetch-mention          markets and candles of mention events, in hash order; stops on time only
  python -m runmon.exp010 explore [fav]          every look: results/explore.json and exploration_log.md
  python -m runmon.exp010 freeze                 writes results/freeze.json if a primary met the rule, else says so
  python -m runmon.exp010 confirm                one logged run; refuses without a committed freeze
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import random
import sys
import time
from zoneinfo import ZoneInfo

import numpy as np
import yaml

from runmon.adapters.kalshi_rest import KalshiRest, RateLimiter
from runmon.eval.guards import ExperimentAccessLog
from runmon.eval.power import _z
from runmon.fees import KalshiTakerFee, OrderFeeState

EXP, RAW = "experiments/010", "data/raw/kalshi_010"
RES, LOG = f"{EXP}/results", f"{EXP}/access_log.jsonl"
ET = ZoneInfo("America/New_York")
CENTS = KalshiTakerFee(grid_micro=10_000)
END, BC, BL, AC, AH, VOL = range(6)


class Sealed(RuntimeError):
    """Confirm data asked for before a committed freeze."""


class TooLate(RuntimeError):
    """A candle that could already show the outcome was asked for."""


# ---------------------------------------------------------------- small helpers
def config() -> dict:
    return yaml.safe_load(open(f"{EXP}/config.yaml"))


def ts(s: str) -> int:
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def et_date(t: int) -> dt.date:
    return dt.datetime.fromtimestamp(t, ET).date()


def bounds(block) -> tuple:
    """(first second, first second after) of a pair of Eastern dates."""
    f = lambda d: int(dt.datetime.combine(d, dt.time(), ET).timestamp())
    return f(block[0]), f(block[1] + dt.timedelta(days=1))


def series_of(ticker: str) -> str:
    return ticker.split("-")[0]


def sha(path: str) -> str:
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]


def save(path: str, x) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(x, open(path + ".tmp", "w"))
    os.replace(path + ".tmp", path)


def fee_cents(price: float, n: int = 10) -> float:
    """Taker fee in cents per contract, one order of n contracts, cost rounded up to the cent. Prices may be tenths of a cent."""
    return CENTS.fill(OrderFeeState(), "buy", round(price * 10_000), n * 100, 0).net_fee / 1e4 / n


# ---------------------------------------------------------------- download
class Rest(KalshiRest):
    """Read-only client. On 429: waits 1, 2, then 4 s plus up to 1 s at random. The server states that its bucket refills within 3 s."""

    def __init__(self, per_second: float = 1.0):
        super().__init__(per_second=per_second, timeout=40)
        self.limiter = RateLimiter(per_second, burst=1.0)

    def get(self, path, retries: int = 80, **params):
        for i in range(retries):
            try:
                return super().get(path, retries=1, **params)
            except RuntimeError:
                if i == retries - 1:
                    raise
                time.sleep(min(3.0, 2.0 ** i - 1) + random.random())


def slim(c: dict) -> list:
    v = lambda s, n: (lambda x: None if x is None else float(x))((c.get(s) or {}).get(n + "_dollars", (c.get(s) or {}).get(n)))
    return [c["end_period_ts"], v("yes_bid", "close"), v("yes_bid", "low"), v("yes_ask", "close"), v("yes_ask", "high"),
            float(c.get("volume_fp", c.get("volume")) or 0)]


KEEP = ("ticker", "event_ticker", "open_time", "close_time", "expected_expiration_time", "result", "volume_fp", "price_level_structure")


def a_series(cfg: dict) -> list:
    s = json.load(open(f"{RAW}/meta/series.json"))["series"]
    return sorted(x["ticker"] for x in s if x["ticker"].endswith("15M") and x["ticker"] not in cfg["a_exclude"])


def guard_block(which: str) -> None:
    if which == "confirm":
        unlock()
    elif which != "explore":
        raise ValueError(which)


def fetch_fav(which: str, k=None, log=print) -> None:
    guard_block(which)
    cfg, k = config(), k or Rest()
    lo, hi = bounds(cfg["blocks"][f"fav_{which}"])
    root = f"{RAW}/fav_{which}"
    ExperimentAccessLog(LOG).record(f"010-{which}-download", sha(f"{EXP}/config.yaml"), f"H-FAV closes {lo} to {hi}", "runmon.exp010")
    M = {}
    for s in cfg["b_series"] + a_series(cfg):
        p = f"{root}/list/{s}.json"
        if not os.path.exists(p):
            save(p, [{f: m.get(f) for f in KEEP} for m in k.paginate("/markets", "markets", series_ticker=s, status="settled",
                                                                 min_close_ts=lo, max_close_ts=hi - 1, limit=1000)])     # the limit is inclusive
        M[s] = json.load(open(p))
        log(f"{s} {len(M[s])} requests {k.n_requests} refused {k.n_429}")
    b = [m for s in cfg["b_series"] for m in first_per_event(M[s])]
    b.sort(key=lambda m: m["expected_expiration_time"])
    batches = pack([(m, *b_window(m, cfg)) for m in b], 3600)
    a = sorted((m for s in a_series(cfg) for m in M[s]), key=lambda m: (m["open_time"], m["ticker"]))
    batches += pack([(m, ts(m["open_time"]), ts(m["open_time"]) + 900) for m in a], 60)
    for i, (tick, x, y, per) in enumerate(batches):
        p = f"{root}/candles/{hashlib.sha256(','.join(tick).encode()).hexdigest()[:20]}.json"
        if not os.path.exists(p):
            r = k.get("/markets/candlesticks", market_tickers=",".join(tick), start_ts=x, end_ts=y, period_interval=per // 60)
            save(p, {m.get("market_ticker") or m.get("ticker"): [slim(c) for c in m.get("candlesticks") or []] for m in r.get("markets") or []})
        if i % 25 == 0:
            log(f"candles {i}/{len(batches)} requests {k.n_requests} refused {k.n_429}")
    log("done")


def pack(items: list, period: int, max_t: int = 100, max_c: int = 9500) -> list:
    """(tickers, start, end, period) batches within the endpoint's limits. items: (market, start, end), roughly time-ordered."""
    out, cur, x, y = [], [], None, None
    for m, a, b in items:
        na, nb = (a, b) if not cur else (min(x, a), max(y, b))
        if cur and (len(cur) == max_t or (len(cur) + 1) * ((nb - na) // period + 1) > max_c):
            out.append((cur, x, y, period))
            cur, na, nb = [], a, b
        cur, x, y = cur + [m["ticker"]], na, nb
    return out + ([(cur, x, y, period)] if cur else [])


def first_per_event(ms: list) -> list:
    d = {}
    for m in ms:
        if m["event_ticker"] not in d or m["ticker"] < d[m["event_ticker"]]["ticker"]:
            d[m["event_ticker"]] = m
    return list(d.values())


def b_decision(m: dict, cfg: dict) -> int:
    return (ts(m["expected_expiration_time"]) - 3600 * cfg["b_hours_before_expected_expiration"]) // 3600 * 3600


def b_window(m: dict, cfg: dict) -> tuple:
    t = b_decision(m, cfg)
    return t - 24 * 3600, t + 2 * 3600


# ---------------------------------------------------------------- mentions
def mention_events(cfg: dict, which: str = "explore") -> tuple:
    """([(event, start)] with a start time proven to be set before the decision, number listed). No outcomes are involved."""
    lo, hi = bounds(cfg["blocks"][f"mention_{which}"])
    best, listed = {}, set()
    for m in json.load(open(f"{RAW}/meta/milestones.json")):
        s = ts(m["start_date"])
        if not lo <= s < hi:
            continue
        for e in m["primary_event_tickers"]:
            listed.add(e)
            if ts(m["last_updated_ts"]) <= s - cfg["mention_lead_s"]:
                best[e] = min(s, best.get(e, s))
    return sorted(best.items(), key=lambda x: hashlib.sha256(x[0].encode()).hexdigest()), len(listed)


def last_event_by_series() -> dict:
    """Latest scheduled start per series, future ones included: a quarterly earnings series is not stopped just because it is quiet."""
    d = {}
    for m in json.load(open(f"{RAW}/meta/milestones.json")):
        for e in m["primary_event_tickers"]:
            d[series_of(e)] = max(d.get(series_of(e), 0), ts(m["start_date"]))
    return d


def fetch_mention(hours: float, k=None, log=print) -> None:
    """Explore only. There is deliberately no confirm branch."""
    cfg, k, t0 = config(), k or Rest(), time.time()
    ev, n = mention_events(cfg)
    ExperimentAccessLog(LOG).record("010-mention-explore-download", sha(f"{EXP}/config.yaml"), f"{len(ev)} of {n} events, hash order",
                                    "runmon.exp010")
    for i, (e, s) in enumerate(ev):
        p = f"{RAW}/mention_explore/{e}.json"
        if os.path.exists(p):
            continue
        if time.time() - t0 > hours * 3600:
            log(f"time limit after {i} events")
            return
        ms = [m for m in k.paginate("/historical/markets", "markets", event_ticker=e, limit=1000) if (m.get("custom_strike") or {}).get("Word")]
        t, C = s - cfg["mention_lead_s"], {}
        for m in ms:
            if ts(m["open_time"]) < t and ts(m["close_time"]) > t + 60:
                r = k.get(f"/historical/markets/{m['ticker']}/candlesticks", start_ts=t - 3600, end_ts=t + 180, period_interval=1)
                C[m["ticker"]] = [slim(c) for c in r.get("candlesticks") or []]
        save(p, {"start": s, "markets": [{f: m.get(f) for f in KEEP} for m in ms], "candles": C})
        log(f"{i + 1}/{len(ev)} {e} {len(ms)} requests {k.n_requests} refused {k.n_429}")
    log("done")


# ---------------------------------------------------------------- quotes to trades
def quote(cs: dict, t: int, side: str, step: int, max_spread: float, latest: float = math.inf):
    """({'now','price','later','vol','mid'}, None) or (None, reason) for buying `side` on the candle ending at t. No candle ending after
    `latest` may be read; asking for one raises."""
    if t + step > latest:
        raise TooLate(f"candle ending {t + step} is after {latest}")
    a, b = cs.get(t), cs.get(t + step)
    if a is None or b is None:
        return None, "missing candle"
    if any(x is None for x in a[BC:AH + 1] + b[BC:AH + 1]) or a[BC] <= 0 or a[AC] >= 1:
        return None, "empty side"
    if a[AC] <= a[BC]:
        return None, "crossed"
    if a[AC] - a[BC] > max_spread + 1e-9:
        return None, "wide"
    if len({(x[BC], x[AC]) for e, x in cs.items() if e <= t + step}) == 1:
        return None, "never moved"
    close = (lambda c: c[AC]) if side == "yes" else (lambda c: 1 - c[BC])
    worst = (lambda c: max(c[AC], c[AH])) if side == "yes" else (lambda c: 1 - min(c[BC], c[BL]))
    if t + 2 * step > latest:
        late = close(b) + 0.01
    else:
        c = cs.get(t + 2 * step)
        late = None if c is None or c[BL] is None or c[AH] is None or c[BC] is None or c[AC] is None else max(close(b), worst(c))
    cap = lambda p: None if p is None else round(min(max(p, 0.0), 1.0), 4)
    return {"now": cap(close(a)), "price": cap(max(close(a), worst(b))), "later": cap(late), "next": cap(close(b)), "vol": b[VOL],
            "mid": round((a[AC] + a[BC]) / 2, 4)}, None


def net(win: int, price: float) -> float:
    return 100 * (win - price) - (fee_cents(price) if 0 < price < 1 else 0.0)


def rows_for(m: dict, cs: list, t: int, step: int, spread: float, latest: float, sides=("yes", "no"), **tag) -> tuple:
    """All quotes of one market at one time, before any price band. Returns (rows, reason counted once)."""
    C, out = {c[END]: c for c in cs}, []
    for side in sides:
        q, why = quote(C, t, side, step, spread, latest)
        if q is None:
            return [], why
        win = int((m["result"] == "yes") == (side == "yes"))
        r = dict(q, side=side, win=win, event=m["event_ticker"], series=series_of(m["ticker"]), **tag)
        r["value"], r["plus1"], r["ideal"] = net(win, q["price"]), net(win, min(q["price"] + .01, 1.0)), net(win, q["now"])
        r["late"] = None if q["later"] is None else net(win, q["later"])
        out.append(r)
    return out, "ok"


def load_candles(root: str) -> dict:
    C = {}
    for f in sorted(os.listdir(f"{root}/candles")):
        C.update(json.load(open(f"{root}/candles/{f}")))
    return C


def fav_rows(which: str, cfg: dict) -> tuple:
    """{offset or 'B': rows}, coverage. Rows carry both sides; the band is applied later."""
    root, C = f"{RAW}/fav_{which}", None
    C = load_candles(root)
    lo, hi = bounds(cfg["blocks"][f"fav_{which}"])
    dh = [ts(str(x) if isinstance(x, str) else x.isoformat()) for x in cfg["discovery_hour_utc"]]
    R, cov = {o: [] for o in cfg["a_offsets_s"] + ["B"]}, {}
    for s in a_series(cfg) + cfg["b_series"]:
        ms, isb = json.load(open(f"{root}/list/{s}.json")), s in cfg["b_series"]
        c = cov[s] = dict(markets=len(ms), used=0)
        n = lambda w: c.__setitem__(w, c.get(w, 0) + 1)
        for m in first_per_event(ms) if isb else ms:
            if m["result"] not in ("yes", "no"):
                n("no yes/no result")
                continue
            cs = C.get(m["ticker"])
            if not cs:
                n("no candles")
                continue
            if isb:
                t, x = b_decision(m, cfg), ts(m["expected_expiration_time"])
                if not lo <= x < hi:
                    n("outside block")
                    continue
                off = (ts(m["close_time"]) - x) / 3600
                if ts(m["close_time"]) < t + 3600:
                    n("closed before the fill")
                    continue
                if abs(off) > 2:
                    n("close over 2 h from expected")
                r, why = rows_for(m, cs, t, 3600, cfg["max_spread"]["fav"], math.inf, fam="B", day=et_date(x), block=m["event_ticker"],
                                  odd=abs(off) > 2)
                R["B"] += r
                n(f"B {why}")
                c["used"] += bool(r)
                continue
            close = ts(m["open_time"]) + 900
            if close % 900 or not lo <= close < hi or dh[0] <= close <= dh[1]:
                n("irregular open" if close % 900 else "outside block or discovery hour")
                continue
            if ts(m["close_time"]) != close:
                n("actual close differs")
            got = 0
            for o in cfg["a_offsets_s"]:
                r, why = rows_for(m, cs, close - o, 60, cfg["max_spread"]["fav"], close - 60, fam="A", day=et_date(close), block=close, odd=False)
                R[o] += r
                got |= bool(r)
                n(f"{o} {why}")
            c["used"] += got
    return R, cov


def carried(cs: list, lo: int, hi: int) -> list:
    """The archive writes no candle for a minute in which nothing changed. Fills those minutes with the last earlier closing quote, volume 0."""
    C, out, last = {c[END]: c for c in cs}, [], None
    for t in range(lo, hi + 1, 60):
        if t in C:
            last = C[t]
            out.append(last)
        elif last is not None:
            out.append([t, last[BC], last[BC], last[AC], last[AC], 0.0])
    return out


def mention_rows(cfg: dict, carry: bool = False) -> tuple:
    R, cov, last = [], {"events": 0, "words": 0}, last_event_by_series()
    stop = ts("2026-12-01T05:00:00Z")
    ev, listed = mention_events(cfg)
    for e, s in ev:
        p = f"{RAW}/mention_explore/{e}.json"
        if not os.path.exists(p):
            continue
        d = json.load(open(p))
        cov["events"] += 1
        for m in d["markets"]:
            cov["words"] += 1
            r, why = [], "no yes/no result" if m["result"] not in ("yes", "no") else "closed or not open"
            if m["result"] in ("yes", "no") and m["ticker"] in d["candles"]:
                cs = d["candles"][m["ticker"]]
                t = s - cfg["mention_lead_s"]
                r, why = rows_for(m, carried(cs, t - 3600, t + 120) if carry else cs, s - cfg["mention_lead_s"], 60, cfg["max_spread"]["mention"], s, ("no",), fam="M",
                                  day=et_date(s), block=e, odd=False, stopped=last.get(series_of(e), 0) < stop)
            R += r
            cov[why] = cov.get(why, 0) + 1
    return R, dict(cov, events_with_proven_start=len(ev), events_listed=listed)


# ---------------------------------------------------------------- inference
def block_means(T: list, key: str, field: str = "value", draws: int = 20_000, seed: int = 10) -> np.ndarray:
    ids = {b: i for i, b in enumerate(sorted({str(t[key]) for t in T}))}
    k = np.array([ids[str(t[key])] for t in T])
    n, v = np.bincount(k).astype(float), np.bincount(k, [t[field] for t in T])
    rng, out = np.random.default_rng(seed), []
    for i in range(0, draws, 1000):
        j = rng.integers(0, len(n), (min(1000, draws - i), len(n)))
        out.append(v[j].sum(1) / n[j].sum(1))
    return np.concatenate(out)


def summary(T: list, draws: int = 20_000, brief: bool = False) -> dict:
    """Net cents per contract. Bounds are the wider of whole days and windows/events: lo, hi at one-sided 97.5%; lo99, hi99 at 99%."""
    if len({t["day"] for t in T}) < 2:
        return {"trades": len(T)}
    B = [block_means(T, k, draws=draws) for k in ("day", "block")]
    q = lambda p: float((min if p < .5 else max)(np.quantile(b, p) for b in B))
    mean = lambda f, X=T: float(np.mean([t[f] for t in X if t[f] is not None])) if any(t[f] is not None for t in X) else None
    D = sorted({t["day"] for t in T})
    out = dict(trades=len(T), days=len(D), blocks=len({str(t["block"]) for t in T}), mean=mean("value"), lo=q(.025), hi=q(.975), lo99=q(.01), hi99=q(.99),
               se=float(max(np.std(b) for b in B)), win=mean("win"), price=mean("price"), ask=mean("now"))
    if brief:
        return out
    half = D[len(D) // 2]
    liquid = [t for t in T if t["vol"] >= 10]
    g = {}
    for t in T:
        g[t["series"]] = g.get(t["series"], 0.0) + t["value"]
    tot = sum(g.values())
    top = max(g, key=g.get)
    late = [dict(t, value=t["late"]) for t in T if t["late"] is not None]
    L = summary(late, draws, True) if late else {}
    out.update(plus1c=mean("plus1"), liquid=mean("value", liquid) if liquid else None, liquid_n=len(liquid), later=L.get("mean"), later_lo=L.get("lo"),
               later_n=len(late), favourable=mean("ideal"), at_one_dollar=sum(t["price"] >= 1 for t in T),
               first_half=mean("value", [t for t in T if t["day"] < half]), second_half=mean("value", [t for t in T if t["day"] >= half]),
               top_series=top, top_share=g[top] / tot if tot > 0 else None, series={s: round(v, 1) for s, v in sorted(g.items(), key=lambda x: -x[1])},
               volume_usd_day=float(sum(t["vol"] * t["price"] for t in T) / len(D)), trades_per_day=len(T) / len(D))
    return out


def smallest_edge(se: float, days: int, confirm_days: int, alpha: float = 0.01, power: float = 0.8) -> float:
    return _z(alpha, power) * se * math.sqrt(days / confirm_days)


def in_band(T: list, b, f: str = "now") -> list:
    return [t for t in T if b[0] - 1e-9 <= t[f] < b[1] - 1e-9]


def freezable(s: dict, edge: float) -> list:
    """Reasons a primary may not be frozen; empty when it may."""
    if s.get("lo") is None:
        return ["no trades"]
    r = [] if s["lo"] > 0 else ["lower bound not above zero"]
    if not (s["first_half"] > 0 and s["second_half"] > 0):
        r.append("a date half is not positive")
    if s["top_share"] is None or s["top_share"] > .5:
        r.append("one series gives over half the gain, or there is no gain")
    return r + ([] if edge <= 2 else ["confirm cannot detect 2c"])


def verdict_unfrozen(s: dict) -> str:
    return "closed (no opportunity)" if s.get("hi99") is not None and s["hi99"] < .5 else "inconclusive"


def verdict_confirm(s: dict) -> str:
    if s.get("lo99") is None:
        return "inconclusive"
    if s["lo99"] > 0 and s["mean"] >= .5 and (s["later"] or -1) > 0:
        return "passes confirm (paper scenario, no size)"
    return "fails confirm" if s["mean"] <= 0 or s["hi99"] < .5 else "inconclusive"


GROUPS = {"crypto": ("Crypto",), "commodities": ("Commodities",), "indices, rates, currencies": ("Financials",)}
EDGES = [0, .05, .10, .20, .40, .60, .80, .90, .95, 1.0001]


def grid(R: dict, M: list) -> dict:
    """Descriptive only: group x time x price band of the side bought. Shrinkage toward the pooled mean, Benjamini-Hochberg at 0.10."""
    cat = {x["ticker"]: x["category"] for x in json.load(open(f"{RAW}/meta/series.json"))["series"]}
    grp = lambda t: next((g for g, c in GROUPS.items() if cat.get(t["series"]) in c), t["series"]) if t["fam"] == "A" else (
        "mentions, NO" if t["fam"] == "M" else t["series"])
    cells = {}
    for o, T in list(R.items()) + [("M", M)]:
        for t in T:
            b = next(i for i in range(len(EDGES) - 1) if EDGES[i] <= t["now"] < EDGES[i + 1])
            cells.setdefault((grp(t), str(o), f"{100 * EDGES[b]:.0f}-{100 * min(1, EDGES[b + 1]):.0f}c"), []).append(t)
    out = []
    for k, T in sorted(cells.items()):
        s = summary(T, 2000, True)
        if len(T) >= 50 and s.get("se"):
            be = min(.999, s["price"] + fee_cents(min(s["price"], .999)) / 100)      # a cell without a loss has a resampled error near zero:
            floor = 100 * math.sqrt(be * (1 - be) / len(T))                          # never below the binomial error at break-even
            out.append(dict(cell=" | ".join(k), trades=len(T), won=s["win"], price=s["price"], mean=s["mean"], se=max(s["se"], floor)))
    v, e2 = np.array([c["mean"] for c in out]), np.array([c["se"] ** 2 for c in out])
    w = 1 / e2
    mu = float((v * w).sum() / w.sum())
    tau2 = max(0.0, float(((v - mu) ** 2 * w).sum() - (len(v) - 1)) / float(w.sum() - (w ** 2).sum() / w.sum()))
    p = np.array([.5 * math.erfc(c["mean"] / c["se"] / math.sqrt(2)) for c in out])
    o = np.argsort(p)
    ok = [i for i in range(len(p)) if p[o[i]] <= .10 * (i + 1) / len(p)]
    good = set(o[: max(ok) + 1].tolist()) if ok else set()
    for i, c in enumerate(out):
        c.update(shrunk=float(mu + (v[i] - mu) * tau2 / (tau2 + e2[i])), p=float(p[i]), flagged=i in good)
    return dict(pooled=mu, tau=math.sqrt(tau2), cells=out, flagged=[c["cell"] for c in out if c["flagged"]], positive=int((v > 0).sum()))


# ---------------------------------------------------------------- looks
class Looks:
    def __init__(self, cap: int):
        self.cap, self.rows, self.out = cap, [], {}

    def add(self, name: str, result, text: str) -> None:
        if len(self.rows) >= self.cap:
            raise RuntimeError("look budget spent")
        self.rows.append((name, text))
        self.out[name] = result

    def write(self) -> None:
        with open(f"{EXP}/exploration_log.md", "w") as f:
            f.write("# Experiment 010 exploration log\n\nNet cents per contract: 10 contracts, taker fee, held to settlement, paper scenario on "
                    "historical quotes. Brackets: one-sided 97.5% bounds, the wider of resampled days and resampled windows or events. "
                    f"{len(self.rows)} of {self.cap} looks used.\n\n| # | Look | Result |\n|---|---|---|\n")
            for i, (a, t) in enumerate(self.rows, 1):
                f.write(f"| {i} | {a} | {t} |\n")


def line(s: dict) -> str:
    if s.get("lo") is None:
        return f"{s.get('trades', 0)} trades, not enough days"
    f = lambda v: "n/a" if v is None else f"{v:+.2f}"
    t = (f"{s['trades']} trades, {s['days']} days, won {100 * s['win']:.1f}% at {100 * s['price']:.1f}c (ask {100 * s['ask']:.1f}c); net {f(s['mean'])}c "
         f"[{f(s['lo'])}, {f(s['hi'])}], 99% upper {f(s['hi99'])}")
    if "plus1c" in s:
        t += (f"; plus 1c {f(s['plus1c'])}, traded next candle {f(s['liquid'])} (n={s['liquid_n']}), one candle later {f(s['later'])}, at the "
              f"decision quote {f(s['favourable'])}; halves {f(s['first_half'])} / {f(s['second_half'])}")
    return t


def span(block) -> int:
    return (block[1] - block[0]).days + 1


def explore(cfg: dict, mentions: bool = True) -> dict:
    """mentions=False while their download still runs, so nobody sees them early; the full run repeats the same seeded H-FAV looks."""
    L, n = Looks(cfg["max_looks"]), cfg["draws"]
    R, cov = fav_rows("explore", cfg)
    out = {"coverage": cov, "looks": L.out, "primaries": {}}
    cells = []
    for o in cfg["a_offsets_s"]:
        for b in cfg["fav_bands"]:
            s = summary(in_band(R[o] + R["B"], b), n)
            cells.append((dict(offset=o, band=b), s))
            L.add(f"H-FAV: A {o} s before close with B, {100 * b[0]:.0f}-{100 * b[1]:.0f}c", s, line(s))
    pick, s = max(cells, key=lambda c: c[1].get("lo", -math.inf))
    ed, cd = span(cfg["blocks"]["fav_explore"]), span(cfg["blocks"]["fav_confirm"])
    edge = smallest_edge(s["se"], ed, cd)
    T = {f: in_band(R[pick["offset"]] if f == "A" else R["B"], pick["band"]) for f in "AB"}
    T["B, close within 2 h of expected"] = [t for t in T["B"] if not t["odd"]]
    fam = {f: summary(t, n) for f, t in T.items()}
    for f, x in fam.items():
        L.add(f"H-FAV chosen cell, family {f} alone (not a candidate)", x, line(x))
    why = freezable(s, edge)
    out["primaries"]["H-FAV"] = dict(chosen=pick, summary=s, families=fam, smallest_edge_confirm=edge, blocked_by=why,
                                     verdict="freeze" if why == [] else verdict_unfrozen(s), max_hi99=max(c[1].get("hi99", -9) for c in cells))
    gen = {}
    for o in cfg["a_offsets_s"]:
        for b in cfg["fav_bands"]:
            X = in_band(R[o] + R["B"], b)
            gen[f"{o} s, {100 * b[0]:.0f}-{100 * b[1]:.0f}c"] = {
                "decision quote": summary([dict(t, value=t["ideal"]) for t in X], n, True),
                "next close": summary([dict(t, value=net(t["win"], t["next"])) for t in X], n, True)}
    L.add("H-FAV at two generous prices (added after looks 1-12, not a candidate): the decision quote with no delay / the quote one candle later "
          "without the worst-quote rule", gen, "; ".join(f"{k}: " + " / ".join(f"{v['mean']:+.2f} [{v['lo']:+.2f}, {v['hi']:+.2f}] 99% upper "
          f"{v['hi99']:+.2f}" for v in g.values()) for k, g in gen.items()))
    if not mentions:
        save(f"{RES}/explore.json", out)
        L.write()
        return out
    every, mcov = mention_rows(cfg)
    out["mention_coverage"] = mcov
    M = [t for t in every if not t["stopped"]]
    cells = []
    for b in cfg["mention_bands"]:
        s = summary(in_band(M, b, "mid"), n)
        cells.append((dict(band=b), s))
        L.add(f"H-MENTION, series still listed: buy NO, YES mid {100 * b[0]:.0f}-{100 * b[1]:.0f}c", s, line(s))
    pick, s = max(cells, key=lambda c: c[1].get("lo", -math.inf))
    wide = in_band(every, [.20, .70], "mid")         # generous: stopped series count towards the gate
    share = len({t["event"] for t in wide}) / max(1, mcov["events"])
    avail, listed = mention_events(cfg, "confirm")
    proj = share * len(avail)
    for f, x in (("apparently stopped series only", [t for t in every if t["stopped"]]), ("all series", every)):
        q = summary(in_band(x, pick["band"], "mid"), n)
        L.add(f"H-MENTION chosen band, {f} (not a candidate)", q, line(q))
    kept, ccov = mention_rows(cfg, True)
    out["mention_coverage_carried"] = ccov
    r = {f"{100 * b[0]:.0f}-{100 * b[1]:.0f}c": summary(in_band(kept, b, "mid"), n) for b in cfg["mention_bands"]}
    share2 = len({t["event"] for t in in_band(kept, [.20, .70], "mid")}) / max(1, mcov["events"])
    out["mention_gate_carried"] = dict(share=share2, projected=share2 * len(avail), projected_if_every_listed_event_counted=share2 * listed)
    L.add("H-MENTION, all series, last quote carried over silent minutes (added after look 19, not a candidate)", r,
          "; ".join(f"YES mid {k}: {line(v)}" for k, v in r.items()))
    testable = max(proj, share2 * len(avail)) >= cfg["min_mention_confirm_events"]
    edge = s["se"] * _z(.01, .8) * math.sqrt(len({t["event"] for t in in_band(M, pick["band"], "mid")}) / max(1.0, proj)) if s.get("se") else None
    out["primaries"]["H-MENTION"] = dict(chosen=pick, summary=s, share_of_events_with_trade=share, confirm_listed=listed, confirm_proven_start=len(avail),
                                         confirm_projected=proj, smallest_edge_confirm=edge, blocked_by=(freezable(s, edge or 99) if testable else ["under 150 confirm events"]),
                                         verdict="untestable" if not testable else "freeze" if not freezable(s, edge or 99) else verdict_unfrozen(s))
    g = grid(R, every)
    L.add("Descriptive grid: group x time x price band", g, f"{len(g['cells'])} cells with 50 trades or more, {g['positive']} with a positive mean, pooled "
          f"{g['pooled']:+.2f}c, spread between cells {g['tau']:.2f}c; flagged at q 0.10: {', '.join(g['flagged']) or 'none'}")
    save(f"{RES}/explore.json", out)
    L.write()
    return out


# ---------------------------------------------------------------- freeze and confirm
def committed(paths) -> bool:
    import subprocess
    g = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout
    return not g("status", "--porcelain", "--", *paths).strip() and all(g("ls-files", "--", p).strip() for p in paths)


def unlock() -> dict:
    p = f"{RES}/freeze.json"
    if not os.path.exists(p):
        raise Sealed("no freeze: confirm stays closed")
    f = json.load(open(p))
    if f["config_sha"] != sha(f"{EXP}/config.yaml") or not f["candidates"]:
        raise Sealed("config changed since the freeze, or nothing was frozen")
    if not committed([f"{EXP}/protocol.md", f"{EXP}/config.yaml", p, "runmon/exp010.py"]):
        raise Sealed("protocol, config, freeze and code must be committed first")
    return f


def freeze() -> dict:
    P = json.load(open(f"{RES}/explore.json"))["primaries"]
    c = {k: v["chosen"] for k, v in P.items() if v["verdict"] == "freeze"}
    if c:
        save(f"{RES}/freeze.json", {"config_sha": sha(f"{EXP}/config.yaml"), "explore_sha": sha(f"{RES}/explore.json"), "candidates": c})
    return c


def confirm(cfg: dict) -> dict:
    f, log = unlock(), ExperimentAccessLog(LOG)
    if "H-FAV" not in f["candidates"]:
        raise Sealed("only H-FAV has a confirm run; mentions would need a new protocol")
    log.require_first_access("010-confirm", f["config_sha"])
    log.record("010-confirm", f["config_sha"], "one run of the frozen rule", "runmon.exp010")
    R, cov = fav_rows("confirm", cfg)
    c = f["candidates"]["H-FAV"]
    s = summary(in_band(R[c["offset"]] + R["B"], c["band"]), cfg["draws"])
    fam = {x: summary(in_band(R[c["offset"]] if x == "A" else R["B"], c["band"]), cfg["draws"]) for x in "AB"}
    out = dict(candidate=c, summary=s, families=fam, coverage=cov, verdict=verdict_confirm(s))
    save(f"{RES}/confirm.json", out)
    return out


def main(argv=None) -> None:
    a = argv or sys.argv[1:]
    say = lambda s: print(s, flush=True)
    if a[:1] == ["fetch-fav"]:
        fetch_fav(a[1], log=say)
    elif a[:1] == ["fetch-mention"]:
        fetch_mention(float(a[1]) if len(a) > 1 else 2.0, log=say)
    elif a in (["explore"], ["explore", "fav"]):
        r = explore(config(), len(a) == 1)
        print(json.dumps({k: {x: y for x, y in v.items() if x not in ("summary", "families")} for k, v in r["primaries"].items()}, indent=1))
    elif a == ["freeze"]:
        print(freeze() or "nothing met the rule; confirm stays closed")
    elif a == ["confirm"]:
        r = confirm(config())
        print(r["verdict"], line(r["summary"]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
