"""Experiment 011: selling the longshot with a resting order in non-coin 15-minute markets; coin lag closing test (paper research, history only).

  python -m runmon.exp011 fetch explore     trade prints for minutes with a qualifying quote (confirm: only after a committed freeze)
  python -m runmon.exp011 coins-events      Binance tick archive, causal signals, 60 events per coin
  python -m runmon.exp011 coins-fetch       Kalshi prints around those events
  python -m runmon.exp011 explore [A]       every look: results/explore.json and exploration_log.md ("A": without Part B)
  python -m runmon.exp011 freeze            writes results/freeze.json if a candidate met the rule, else says so
  python -m runmon.exp011 confirm           one logged run; refuses without a committed freeze
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import os
import random
import re
import sys
import time
import urllib.request
import zipfile

import numpy as np
import yaml

from runmon import exp010 as X
from runmon.eval.guards import ExperimentAccessLog
from runmon.eval.power import _z

EXP, RAW, OLD = "experiments/011", "data/raw/kalshi_011", "data/raw/kalshi_010/fav_explore"
RES, LOG = f"{EXP}/results", f"{EXP}/access_log.jsonl"
SEAL = int(dt.datetime(2026, 12, 15, tzinfo=X.ET).timestamp())
END, BC, AC = X.END, X.BC, X.AC
T_, YP, N_, SIDE = range(4)              # a stored print: seconds, YES price, contracts, 1 if the taker took YES
MON = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
Sealed = X.Sealed


def config() -> dict:
    return yaml.safe_load(open(f"{EXP}/config.yaml"))


# ---------------------------------------------------------------- sealed client
def ticker_close(ticker: str) -> int:
    """Scheduled close from a 15-minute ticker such as KXGOLD15M-26DEC101015-15 (Eastern time)."""
    m = re.match(r"^[A-Z0-9]+15M-(\d\d)([A-Z]{3})(\d\d)(\d\d)(\d\d)-", ticker)
    if not m:
        raise Sealed(f"cannot tell when {ticker} closes")
    y, mo, d, h, mi = m.groups()
    return int(dt.datetime(2000 + int(y), MON[mo], int(d), int(h), int(mi), tzinfo=X.ET).timestamp())


class Client(X.Rest):
    """GET only. Unless `open_` (set by the freeze check), refuses anything about a market closing at or after the seal."""

    def __init__(self, per_second: float = 1.0, open_: bool = False):
        super().__init__(per_second)
        self.open_ = open_

    def check(self, path: str, params: dict) -> None:
        if self.open_ or path.startswith("/series"):
            return
        if path == "/markets":
            if params.get("max_close_ts") is None or int(params["max_close_ts"]) >= SEAL:       # the limit includes its last second
                raise Sealed("market list must end before the seal")
        elif path in ("/markets/candlesticks", "/markets/trades"):
            ticks = str(params.get("market_tickers") or params.get("ticker") or "").split(",")
            last = params.get("end_ts", params.get("max_ts"))
            if last is None or int(last) >= SEAL or any(ticker_close(t) >= SEAL for t in ticks):
                raise Sealed("market closes at or after the seal")
        else:
            raise Sealed(f"{path} is not used before the freeze")

    def get(self, path, retries: int = 12, **params):
        self.check(path, params)
        for i in range(retries):
            try:
                return super(X.Rest, self).get(path, retries=1, **params)
            except RuntimeError:
                if i == retries - 1:
                    raise
                time.sleep(min(60.0, 2.0 ** i) * (.5 + random.random() / 2))


# ---------------------------------------------------------------- quotes and orders
def longshot(c: list, cfg: dict):
    """(side sold, its ask, its bid) from one candle's closing quotes, or None. side 1 = YES is the longshot."""
    b, a = c[BC], c[AC]
    if b is None or a is None or a <= b:
        return None
    lo, hi = cfg["longshot_ask"]
    for side, ask, bid in ((1, a, b), (0, 1 - b, 1 - a)):
        if lo - 1e-9 <= ask <= hi + 1e-9:
            return side, round(ask, 4), round(max(bid, 0.0), 4)
    return None


def quotes(cs: list, close: int, cfg: dict) -> list:
    """[(t, side, ask, bid)] at every minute boundary in range. Each uses only the candle stamped t, which ended at t."""
    lo, hi = cfg["seconds_left"]
    out = []
    for c in sorted(cs):
        if lo <= close - c[END] <= hi and (q := longshot(c, cfg)):
            out.append((c[END], *q))
    return out


def order_price(cand: str, ask: float, bid: float, cfg: dict):
    if cand == "C2":
        return ask
    return round(ask - cfg["c1_improve"], 4) if ask - bid >= cfg["c1_min_spread"] - 1e-9 else None


def shot(p: list, side: int) -> tuple:
    """(longshot price, taker bought the longshot) of a print."""
    return (p[YP] if side else round(1 - p[YP], 4)), p[SIDE] == side


def work(cand: str, t: int, side: int, ask: float, price: float, prints: list, arrive: float, life: float, size: int = 10, hidden: bool = False,
         touch: bool = False) -> dict:
    """One resting sell order. prints must be in time order. hidden: also filled when a bid reached our price. touch: C2 at the front of the queue."""
    a, last, moved = t + arrive, None, False
    for p in prints:
        if t <= p[T_] < a:
            last = shot(p, side)
            moved |= last[1] and last[0] > ask + 1e-9
    if last and not last[1] and last[0] >= price - 1e-9:
        return {"placed": False, "filled": 0.0, "moved": moved, "avail": 0.0}
    got = 0.0
    for p in prints:
        if a <= p[T_] < a + life:
            q, buy = shot(p, side)
            if buy and (q > price + 1e-9 or (abs(q - price) <= 1e-9 and (cand == "C1" or touch))):
                got += p[N_]
            elif hidden and not buy and q >= price - 1e-9:
                got += max(0.0, size - got)
    return {"placed": True, "filled": min(float(size), got), "moved": moved, "avail": got}


def simulate(cand: str, D: list, cfg: dict, arrive=None, life=None, rate=None, hidden=False, every=False, touch=False,
             seen=False) -> tuple:
    """(filled orders, counts). D: market dicts with quotes, prints, result, close. every=True: each placed order fills completely.
    seen=True: no order when a purchase above the quoted ask was already visible before arrival."""
    arrive = cfg["arrival_s"]["primary"] if arrive is None else arrive
    life = cfg["life_s"]["primary"] if life is None else life
    rate = cfg["maker_rate"] if rate is None else rate
    out, n = [], dict(markets=0, orders=0, crossed=0, moved=0)
    for m in D:
        any_ = False
        for t, side, ask, bid in m["quotes"]:
            price = order_price(cand, ask, bid, cfg)
            if price is None:
                continue
            any_ = True
            r = work(cand, t, side, ask, price, m["prints"], arrive, life, cfg["contracts"], hidden, touch)
            if not r["placed"]:
                n["crossed"] += 1
                continue
            n["moved"] += r["moved"]
            if seen and r["moved"]:
                continue
            n["orders"] += 1
            k = cfg["contracts"] if every else r["filled"]
            if k > 0:
                lost = int(m["yes"] == side)
                fee = 100 * rate * price * (1 - price)
                out.append(dict(n=k, price=price, ask=ask, lost=lost, value=100 * (price - lost) - fee, day=m["day"], block=m["close"],
                                series=m["series"], moved=r["moved"], avail=r["avail"], left=m["close"] - t))
                break
        n["markets"] += any_
    return out, n


# ---------------------------------------------------------------- inference
def ratio_draws(T: list, key: str, draws: int, seed: int = 11) -> np.ndarray:
    ids = {b: i for i, b in enumerate(sorted({str(t[key]) for t in T}))}
    k = np.array([ids[str(t[key])] for t in T])
    w = np.array([t["n"] for t in T], float)
    n, v = np.bincount(k, w), np.bincount(k, w * np.array([t["value"] for t in T]))
    rng, out = np.random.default_rng(seed), []
    for i in range(0, draws, 500):
        j = rng.integers(0, len(n), (min(500, draws - i), len(n)))
        out.append(v[j].sum(1) / n[j].sum(1))
    return np.concatenate(out)


def summary(T: list, cfg: dict, base: dict | None = None) -> dict:
    """Net cents per contract filled; bounds at 0.5% and 2.5% one-sided. base: loss rate by whole-cent ask over all qualifying quotes."""
    days = sorted({t["day"] for t in T})
    if len(days) < 2:
        return dict(fills=len(T), days=len(days))
    w = np.array([t["n"] for t in T], float)
    avg = lambda f: float(sum(t["n"] * f(t) for t in T) / w.sum())
    mean, loss, price = avg(lambda t: t["value"]), avg(lambda t: t["lost"]), avg(lambda t: t["price"])
    p = max(loss, price)
    floor = 100 * math.sqrt(p * (1 - p) * float((w ** 2).sum())) / float(w.sum())
    B = [ratio_draws(T, k, cfg["draws"]) for k in ("day", "block")]
    q = lambda u: float((min if u < .5 else max)(mean + (np.quantile(b, u) - mean) * max(1.0, floor / max(np.std(b), 1e-12)) for b in B))
    a = cfg["alpha_each"]
    g = lambda S: float(sum(t["n"] * t["value"] for t in S) / sum(t["n"] for t in S)) if S else None
    half = days[len(days) // 2]
    s = dict(fills=len(T), contracts=float(w.sum()), days=len(days), windows=len({t["block"] for t in T}), mean=mean, lo=q(a), hi=q(1 - a), lo95=q(.025), hi95=q(.975),
             se=float(max(floor, *(np.std(b) for b in B))), loss=loss, price=price, loss_by_order=float(np.mean([t["lost"] for t in T])),
             first_half=g([t for t in T if t["day"] < half]), second_half=g([t for t in T if t["day"] >= half]), fills_per_day=len(T) / len(days),
             by_series={x: [len(S := [t for t in T if t["series"] == x]), round(g(S), 2)] for x in sorted({t["series"] for t in T})},
             dollars_per_day=float((w * [t["value"] for t in T]).sum() / 100 / len(days)))
    if base:
        s["charged"] = avg(lambda t: 100 * (t["price"] - base[cent(t["ask"])]))
    return s


cent = lambda p: str(int(round(100 * p + 1e-6)))


def base_rates(D: list, cand: str, cfg: dict) -> tuple:
    """Loss rate of every qualifying quote (each minute counts), overall and by whole-cent ask."""
    c = {}
    for m in D:
        for t, side, ask, bid in m["quotes"]:
            if order_price(cand, ask, bid, cfg) is not None:
                x = c.setdefault(cent(ask), [0, 0])
                x[0] += m["yes"] == side
                x[1] += 1
    n = sum(x[1] for x in c.values())
    return (sum(x[0] for x in c.values()) / n if n else None), {k: x[0] / x[1] for k, x in c.items()}, n


def smallest_edge(se: float, ratio: float, alpha: float) -> float:
    """80% power for an estimate with standard error se in a sample `ratio` times as large."""
    return _z(alpha, .8) * se / math.sqrt(ratio)


def decide(P: dict, S: dict, cfg: dict) -> dict:
    """P: primary summaries of C1 and C2. S: {candidate: {stress: mean}}. Follows the protocol's order."""
    small = {c: s["fills"] < cfg["min_fills"] or s["days"] < cfg["min_days"] for c, s in P.items()}
    v = {}
    for c, s in P.items():
        if small[c]:
            v[c] = "untestable"
        elif s["hi"] <= 0:
            v[c] = "closed (no opportunity)"
        else:
            bad = [] if s["lo"] > 0 else ["lower bound not above zero"]
            bad += [] if (s["first_half"] or 0) > 0 and (s["second_half"] or 0) > 0 else ["a date half is not positive"]
            bad += [f"{k} not positive" for k in ("life 30", "arrival 2", "hidden bad fills") if not (S[c].get(k) or 0) > 0]
            bad += [] if s["mean"] >= s["smallest_edge_confirm"] else ["confirm cannot detect the explore estimate"]
            v[c] = "freeze" if not bad else "not frozen: " + "; ".join(bad)
    if "freeze" in v.values():
        o = "freeze"
    elif all(x == "closed (no opportunity)" for x in v.values()):
        o = "closed (no opportunity)"
    elif all(small.values()):
        o = "untestable"
    elif P["C2"].get("mean", 0) < 0 and not P["C1"].get("lo", -1) > 0:
        o = "undetermined by public data"
    else:
        o = "not frozen"
    return {"each": v, "overall": o}


# ---------------------------------------------------------------- data
def market_list(which: str) -> list:
    root = OLD if which == "explore" else f"{RAW}/confirm"
    lo, hi = X.bounds(config()["blocks"][which])
    out = []
    for s in config()["series"]:
        for m in json.load(open(f"{root}/list/{s}.json")):
            close = X.ts(m["open_time"]) + 900
            if m["result"] in ("yes", "no") and lo <= close < hi and close % 900 == 0:
                out.append(dict(ticker=m["ticker"], series=s, close=close, day=X.et_date(close), yes=int(m["result"] == "yes")))
    return sorted(out, key=lambda m: hashlib.sha256(m["ticker"].encode()).hexdigest())


def with_quotes(which: str, cfg: dict) -> tuple:
    C, M = X.load_candles(OLD if which == "explore" else f"{RAW}/confirm"), market_list(which)
    cov = dict(markets=len(M), no_candles=0)
    for m in M:
        cs = C.get(m["ticker"])
        cov["no_candles"] += not cs
        m["quotes"] = quotes(cs or [], m["close"], cfg)
    M = [m for m in M if m["quotes"]]
    return M, dict(cov, with_quote=len(M), quote_minutes=sum(len(m["quotes"]) for m in M))


def runs(q: list) -> list:
    """Runs of consecutive qualifying minutes as (first second, last second) windows long enough for the 55 s and 2 s stresses."""
    out = []
    for t, *_ in q:
        if out and t - out[-1][1] == 60:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [(a, b + 58) for a, b in out]


def stamp(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def slim_print(p: dict) -> list:
    return [stamp(p["created_time"]), float(p["yes_price_dollars"]), float(p["count_fp"]), int(p["taker_outcome_side"] == "yes")]


def fetch(which: str, log=print) -> None:
    cfg = config()
    opened = which == "confirm"
    if opened:
        unlock()
    elif which != "explore":
        raise ValueError(which)
    k = Client(cfg["fetch_per_second"], opened)
    if opened:
        fetch_lists(k, cfg)
    ExperimentAccessLog(LOG).record(f"011-{which}-prints", X.sha(f"{EXP}/config.yaml"), "trade prints for qualifying minutes, hash order", "runmon.exp011")
    M, cov = with_quotes(which, cfg)
    p, start = f"{RAW}/{which}/prints.jsonl", f"{RAW}/{which}/started.json"
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if not os.path.exists(start):
        X.save(start, time.time())
    t0, done = json.load(open(start)), {json.loads(x)["ticker"] for x in open(p)} if os.path.exists(p) else set()
    log(f"{cov} already {len(done)}")
    with open(p, "a") as f:
        for i, m in enumerate(M):
            if m["ticker"] in done:
                continue
            if time.time() - t0 > cfg["fetch_seconds"]:
                log(f"time limit after {i} of {len(M)} markets")
                return
            T, blocks = [], 0
            for a, b in runs(m["quotes"]):
                for x in k.paginate("/markets/trades", "trades", ticker=m["ticker"], min_ts=a, max_ts=b, limit=1000):
                    if x.get("is_block_trade"):
                        blocks += 1
                    else:
                        T.append(slim_print(x))
            f.write(json.dumps(dict(ticker=m["ticker"], blocks=blocks, prints=sorted(T, key=lambda x: x[0]))) + "\n")
            f.flush()
            if i % 100 == 0:
                log(f"{i}/{len(M)} requests {k.n_requests} refused {k.n_429} {time.time() - t0:.0f}s")
    log(f"done requests {k.n_requests} refused {k.n_429}")


def fetch_lists(k: Client, cfg: dict) -> None:
    lo, hi = X.bounds(cfg["blocks"]["confirm"])
    root, M = f"{RAW}/confirm", []
    for s in cfg["series"]:
        ms = [{f: m.get(f) for f in X.KEEP} for m in k.paginate("/markets", "markets", series_ticker=s, status="settled", min_close_ts=lo,
                                                             max_close_ts=hi - 1, limit=1000)]
        X.save(f"{root}/list/{s}.json", ms)
        M += ms
    M.sort(key=lambda m: (m["open_time"], m["ticker"]))
    for i, (tick, a, b, per) in enumerate(X.pack([(m, X.ts(m["open_time"]), X.ts(m["open_time"]) + 900) for m in M], 60)):
        r = k.get("/markets/candlesticks", market_tickers=",".join(tick), start_ts=a, end_ts=b, period_interval=per // 60)
        X.save(f"{root}/candles/{i:05d}.json", {m.get("market_ticker") or m.get("ticker"): [X.slim(c) for c in m.get("candlesticks") or []]
                                             for m in r.get("markets") or []})


def dataset(which: str, cfg: dict) -> tuple:
    M, cov = with_quotes(which, cfg)
    P = {d["ticker"]: d for d in map(json.loads, open(f"{RAW}/{which}/prints.jsonl"))}
    D = [dict(m, prints=P[m["ticker"]]["prints"]) for m in M if m["ticker"] in P]
    return D, dict(cov, with_prints_fetched=len(D), minutes_fetched=sum(len(m["quotes"]) for m in D), prints=sum(len(m["prints"]) for m in D),
                   block_trades=sum(d["blocks"] for d in P.values()), days=len({m["day"] for m in D}))


# ---------------------------------------------------------------- Part B
def spot_day(pair: str, day: dt.date) -> tuple:
    """(seconds, price) of every Binance aggregate trade of one UTC day."""
    p = f"{RAW}/binance/{pair}/{day}.zip"
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        u = f"https://data.binance.vision/data/spot/daily/aggTrades/{pair}/{pair}-aggTrades-{day}.zip"
        with urllib.request.urlopen(u, timeout=120) as r:
            open(p + ".tmp", "wb").write(r.read())
        os.replace(p + ".tmp", p)
    z = zipfile.ZipFile(p)
    d = np.loadtxt(io.BytesIO(z.read(z.namelist()[0])), delimiter=",", usecols=(1, 5))
    t = d[:, 1] / (1e6 if d[0, 1] > 1e14 else 1e3)
    o = np.argsort(t, kind="stable")
    return t[o], d[o, 0]


def signals(t: np.ndarray, p: np.ndarray, multiple: float, cfg: dict) -> list:
    """[(second, direction)]. A signal at trade i uses trades up to i only."""
    w, h, sw = cfg["move_s"], cfg["min_move_bp"] / 1e4, cfg["sd_window_s"]
    s0 = int(t[0])
    g = np.arange(s0, int(t[-1]) + 1)
    lp = np.log(p)
    G = lp[np.maximum(np.searchsorted(t, g, "right") - 1, 0)]          # last price at each whole second
    r = np.zeros(len(g))
    r[w:] = G[w:] - G[:-w]
    c1, c2 = np.concatenate([[0], np.cumsum(r)]), np.concatenate([[0], np.cumsum(r * r)])
    j = np.searchsorted(t, t - w, "right") - 1
    mv = np.where(j >= 0, lp - lp[np.maximum(j, 0)], 0.0)
    e = np.floor(t).astype(np.int64) - s0 - w + 1                      # grid returns ending at or before floor(t) - w
    ok = e >= sw
    a = np.maximum(e - sw, 0)
    e = np.maximum(e, 0)
    sd = np.sqrt(np.maximum((c2[e] - c2[a]) / sw - ((c1[e] - c1[a]) / sw) ** 2, 0))
    out, last = [], -1e18
    for i in np.flatnonzero(ok & (np.abs(mv) >= np.maximum(h, multiple * sd))):
        if t[i] - last >= cfg["cooldown_s"]:
            out.append((float(t[i]), int(np.sign(mv[i]))))
            last = t[i]
    return out


def coins_events(log=print) -> None:
    cfg = config()["coins"]
    a, b = cfg["utc_days"]
    out = {}
    C = X.load_candles(OLD)
    for s, pair in cfg["pairs"].items():
        M = {X.ts(m["open_time"]) + 900: m["ticker"] for m in json.load(open(f"{OLD}/list/{s}.json"))}
        days = [spot_day(pair, a + dt.timedelta(days=i)) for i in range((b - a).days + 1)]
        log(f"{pair} {sum(len(d[0]) for d in days)} trades")
        for mult in range(cfg["min_multiple"], 60):
            E = []
            for t, p in days:
                for u, d in signals(t, p, mult, cfg):
                    close = (int(u) // 900 + 1) * 900
                    k = M.get(close)
                    if not k or close >= SEAL or not cfg["seconds_left"][0] <= close - u <= cfg["seconds_left"][1]:
                        continue
                    q = [c for c in C.get(k, []) if u - 120 <= c[END] <= u and c[BC] is not None and c[AC] is not None and c[AC] > c[BC]]
                    if q and cfg["mid"][0] <= (max(q)[BC] + max(q)[AC]) / 2 <= cfg["mid"][1]:
                        E.append(dict(ticker=k, u=u, dir=d, close=close))
            if len(E) <= cfg["max_events_for_multiple"]:
                break
        E.sort(key=lambda e: hashlib.sha256(f"{e['ticker']}|{int(e['u'] * 1000)}".encode()).hexdigest())
        out[s] = dict(multiple=mult, eligible=len(E), events=E[:cfg["events"]])
        log(f"{s} multiple {mult} eligible {len(E)}")
    X.save(f"{RAW}/coins/events.json", out)


def coins_fetch(log=print) -> None:
    E, k = json.load(open(f"{RAW}/coins/events.json")), Client(config()["fetch_per_second"])
    ExperimentAccessLog(LOG).record("011-explore-coins", X.sha(f"{EXP}/config.yaml"), "prints around 60 events a coin", "runmon.exp011")
    for s, d in E.items():
        for i, e in enumerate(d["events"]):
            p = f"{RAW}/coins/{s}_{i:02d}.json"
            if not os.path.exists(p):
                T = [slim_print(x) for x in k.paginate("/markets/trades", "trades", ticker=e["ticker"], min_ts=int(e["u"]) - 60, max_ts=int(e["u"]) + 32, limit=1000)
                     if not x.get("is_block_trade")]
                X.save(p, sorted(T, key=lambda x: x[0]))
        log(f"{s} requests {k.n_requests} refused {k.n_429}")
    log("done")


def lag_and_trade(e: dict, P: list, cfg: dict) -> dict:
    """One event. lag in seconds from the signal; net[delay] in cents per contract, None without a same-side print."""
    u, d = e["u"], e["dir"]
    a, b = cfg["mark_s"]
    pre = [p[YP] for p in P if p[T_] <= u - cfg["move_s"]]
    post = [p[YP] for p in P if u + a <= p[T_] <= u + b]
    out = dict(lag=None, move=None, net={}, day=dt.datetime.fromtimestamp(u, dt.timezone.utc).date(), block=e["close"], prints=len(P))
    if not post:
        return out
    mark = float(np.median(post))
    if pre:
        out["move"] = 100 * d * (mark - pre[-1])
        if out["move"] >= 2 - 1e-9:
            half = pre[-1] + (mark - pre[-1]) / 2
            out["lag"] = next((p[T_] - u for p in P if p[T_] > u - cfg["move_s"] and d * (p[YP] - half) >= -1e-9), None)
    for w in cfg["delays_s"]:
        side = [p[YP] if d > 0 else 1 - p[YP] for p in P if u + w <= p[T_] < u + w + cfg["fill_window_s"] and p[SIDE] == (d > 0)]
        if side:
            q = max(side)
            out["net"][str(w)] = 100 * ((mark if d > 0 else 1 - mark) - q) - X.fee_cents(round(q, 4))
    return out


def coins(cfg: dict) -> dict:
    E, c, out = json.load(open(f"{RAW}/coins/events.json")), cfg["coins"], {}
    for s, d in E.items():
        R = [lag_and_trade(e, json.load(open(f"{RAW}/coins/{s}_{i:02d}.json")), c) for i, e in enumerate(d["events"])]
        L = sorted(r["lag"] for r in R if r["lag"] is not None)
        o = out[s] = dict(multiple=d["multiple"], eligible=d["eligible"], events=len(R), lag_n=len(L), median_lag=float(np.median(L)) if L else None,
                          lag_quartiles=[float(x) for x in np.quantile(L, [.25, .75])] if L else None, over_1s=float(np.mean(np.array(L) > 1)) if L else None,
                          median_move=float(np.median([r["move"] for r in R if r["move"] is not None])), net={})
        for w in map(str, c["delays_s"]):
            T = [dict(value=r["net"][w], n=1.0, day=r["day"], block=r["block"]) for r in R if w in r["net"]]
            B = [ratio_draws(T, k, cfg["draws"]) for k in ("day", "block")] if len(T) > 5 else None
            o["net"][w] = dict(trades=len(T), mean=float(np.mean([t["value"] for t in T])) if T else None,
                               lo=float(min(np.quantile(b, .025) for b in B)) if B else None, hi=float(max(np.quantile(b, .975) for b in B)) if B else None)
        o["verdict"] = ("deserves its own experiment" if (o["median_lag"] or 0) > 1 and (o["net"]["1"]["lo"] or -1) > 0 else "closed for a slow taker")
    return out


# ---------------------------------------------------------------- looks
F = lambda v: "n/a" if v is None else f"{v:+.2f}"


def line(s: dict) -> str:
    if s.get("mean") is None:
        return f"{s['fills']} fills on {s['days']} days: too few"
    return (f"{s['fills']} fills ({s['contracts']:.0f} contracts), {s['days']} days, price {100 * s['price']:.1f}c, lost {100 * s['loss']:.1f}%; net {F(s['mean'])}c "
            f"[{F(s['lo'])}, {F(s['hi'])}] at 0.5%, [{F(s['lo95'])}, {F(s['hi95'])}] at 2.5%; halves {F(s['first_half'])} / {F(s['second_half'])}")


def explore(cfg: dict, with_coins: bool = True) -> dict:
    L = X.Looks(cfg["max_looks"])
    D, cov = dataset("explore", cfg)
    ex, cf = (len({m["day"] for m in D}), trading_days(cfg["blocks"]["confirm"]))
    P, S, out = {}, {"C1": {}, "C2": {}}, dict(coverage=cov, looks=L.out)
    for c in ("C1", "C2"):
        rate, base, nq = base_rates(D, c, cfg)
        T, n = simulate(c, D, cfg)
        s = P[c] = summary(T, cfg, base)
        s.update(counts=n, fill_rate=len(T) / max(1, n["orders"]), quote_loss=rate, quote_minutes=nq)
        if s.get("se"):
            s.update(smallest_edge_explore=smallest_edge(s["se"], 1, cfg["alpha_each"]), smallest_edge_confirm=smallest_edge(s["se"], cf / ex, cfg["alpha_each"]),
                     taker_contracts_per_day=sum(t["avail"] for t in T) / s["days"])
        L.add(f"{c}, 1 s arrival, 10 s life (primary)", s, f"{line(s)}; {n['orders']} orders in {n['markets']} markets, {100 * s['fill_rate']:.1f}% filled, {n['crossed']} "
              f"not placed (would cross), {n['moved']} with the quote already gone; all qualifying quotes lose {100 * (rate or 0):.1f}%; losses charged at that rate {F(s.get('charged'))}c")
    more = [("every order fills (upper bound)", dict(every=True)), ("life 30", dict(life=30)), ("life 55", dict(life=55)), ("arrival 2", dict(arrive=2)),
            ("hidden bad fills", dict(hidden=True)), ("maker fee 0.0175 x P x (1-P)", dict(rate=cfg["maker_rate_stress"]))]
    for name, kw in more:
        for c in ("C1", "C2"):
            T, n = simulate(c, D, cfg, **kw)
            s = summary(T, cfg, base_rates(D, c, cfg)[1])
            s["counts"] = n
            S[c][name] = s.get("mean")
            L.add(f"{c}, {name}", s, line(s) + f"; {n['orders']} orders")
    T, n = simulate("C2", D, cfg, touch=True)
    s = summary(T, cfg, base_rates(D, "C2", cfg)[1])
    L.add("C2 at the front of the queue: any purchase at the ask or higher fills us (description only)", s, line(s) + f"; losses charged at the quotes' rate {F(s.get('charged'))}c")
    for c in ("C1", "C2"):
        T, n = simulate(c, D, cfg, seen=True)
        s = summary(T, cfg)
        L.add(f"{c}, without orders whose quote was already gone before arrival (announced in the protocol, coded after looks 1-19)", s, line(s) + f"; {n['orders']} orders")
    out.update(primaries=P, decision=decide(P, S, cfg), trading_days=dict(explore=ex, confirm=cf))
    if with_coins:
        r = out["coins"] = coins(cfg)
        for s, o in r.items():
            L.add(f"Part B {s}", o, f"{o['events']} of {o['eligible']} events (multiple {o['multiple']}), median lag {F(o['median_lag'])} s (n={o['lag_n']}); " + "; ".join(
                f"{w} s: {F(v['mean'])}c [{F(v['lo'])}, {F(v['hi'])}] n={v['trades']}" for w, v in o["net"].items()) + f"; {o['verdict']}")
    X.save(f"{RES}/explore.json", out)
    write_log(L)
    return out


def write_log(L) -> None:
    with open(f"{EXP}/exploration_log.md", "w") as f:
        f.write("# Experiment 011 exploration log\n\nNet cents per contract filled, 10 contracts an order, held to settlement (Part B: marked 20 to 30 s later). Paper scenario on historical "
                f"quotes and prints. Brackets are one-sided bounds, the wider of resampled days and 15-minute windows. {len(L.rows)} of {L.cap} looks used.\n\n"
                "| # | Look | Result |\n|---|---|---|\n")
        f.writelines(f"| {i} | {a} | {t} |\n" for i, (a, t) in enumerate(L.rows, 1))


def trading_days(block) -> int:
    """Weekdays of a block without December 25: a rough count of days with these markets."""
    d = [block[0] + dt.timedelta(days=i) for i in range((block[1] - block[0]).days + 1)]
    return sum(x.weekday() < 5 and (x.month, x.day) != (12, 25) for x in d)


# ---------------------------------------------------------------- freeze and confirm
def unlock() -> dict:
    p = f"{RES}/freeze.json"
    if not os.path.exists(p):
        raise Sealed("no freeze: confirm stays closed")
    f = json.load(open(p))
    if f["config_sha"] != X.sha(f"{EXP}/config.yaml") or not f["candidates"]:
        raise Sealed("config changed since the freeze, or nothing was frozen")
    if not X.committed([f"{EXP}/protocol.md", f"{EXP}/config.yaml", p, "runmon/exp011.py"]):
        raise Sealed("protocol, config, freeze and code must be committed first")
    return f


def freeze() -> list:
    r = json.load(open(f"{RES}/explore.json"))
    c = [k for k, v in r["decision"]["each"].items() if v == "freeze"]
    if c:
        X.save(f"{RES}/freeze.json", dict(config_sha=X.sha(f"{EXP}/config.yaml"), explore_sha=X.sha(f"{RES}/explore.json"), candidates=c))
    return c


def confirm(cfg: dict) -> dict:
    f, log = unlock(), ExperimentAccessLog(LOG)
    log.require_first_access("011-confirm", f["config_sha"])
    log.record("011-confirm", f["config_sha"], "one run of the frozen rule", "runmon.exp011")
    D, cov = dataset("confirm", cfg)
    out = dict(coverage=cov, candidates={})
    for c in f["candidates"]:
        s = summary(simulate(c, D, cfg)[0], cfg)
        s["verdict"] = "survives confirm as a scenario" if s.get("lo", -1) > 0 and s["mean"] >= cfg["min_confirm_edge"] else "fails confirm"
        out["candidates"][c] = s
    X.save(f"{RES}/confirm.json", out)
    return out


def main(argv=None) -> None:
    a = argv or sys.argv[1:]
    say = lambda s: print(s, flush=True)
    if a[:1] == ["fetch"] and len(a) == 2:
        fetch(a[1], say)
    elif a == ["coins-events"]:
        coins_events(say)
    elif a == ["coins-fetch"]:
        coins_fetch(say)
    elif a in (["explore"], ["explore", "A"]):
        r = explore(config(), len(a) == 1)
        print(json.dumps(dict(coverage=r["coverage"], decision=r["decision"]), indent=1))
    elif a == ["freeze"]:
        print(freeze() or "nothing met the rule; confirm stays closed")
    elif a == ["confirm"]:
        print(json.dumps(confirm(config()), indent=1))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
