"""Experiment 012: 011's resting longshot order (C2) on unopened older months; one confirmatory test (paper research, history only).

  python -m runmon.exp012 plumbing   historical against live fields on two markets that 011 had opened; fee types
  python -m runmon.exp012 lists      market lists of the window, burn-in, balanced order and its hash (refuses unless committed)
  python -m runmon.exp012 fetch      candles, then prints, market by market in that order; stops on time alone; safe to restart
  python -m runmon.exp012 primary    one logged look at the primary, then the descriptive table
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

from runmon import exp010 as X
from runmon import exp011 as E
from runmon.adapters.kalshi_rest import KalshiRest, RateLimiter
from runmon.eval.guards import ExperimentAccessLog

EXP, RAW = "experiments/012", "data/raw/kalshi_012"
RES, LOG = f"{EXP}/results", f"{EXP}/access_log.jsonl"
FILES = [f"{EXP}/protocol.md", f"{EXP}/config.yaml", "runmon/exp012.py", "runmon/exp011.py", "runmon/exp010.py", "tests/test_exp012.py"]
SEAL = int(dt.datetime(2026, 11, 25, tzinfo=X.ET).timestamp())
Sealed = X.Sealed


def config() -> dict:
    return yaml.safe_load(open(f"{EXP}/config.yaml"))


def close_of(m: dict) -> int:
    """Scheduled close in UTC seconds. Never from the ticker, whose Eastern hour is ambiguous when the clocks change."""
    return X.ts(m["open_time"]) + 900


# ---------------------------------------------------------------- sealed client
def refusal_wait(cost, remaining, tries: int) -> float:
    """Seconds to wait after a 429: time for the bucket (200 tokens/s) to hold the cost again, plus jitter, doubled on each repeat, at most 60."""
    short = max(0.0, float(cost or 50) - float(remaining or 0)) / 200
    return min(60.0, (short + random.uniform(.1, .5)) * 2 ** min(tries, 10))


class Client(KalshiRest):
    """GET only. Serves candles and prints only for tickers in `closes` (from a list, close before the seal) and the plumbing tickers;
    drops every listed market that closes at or after the seal before anyone sees it."""

    def __init__(self, cfg: dict):
        super().__init__(per_second=1, timeout=60, user_agent="research-client/0.1 (read-only)")
        self.pace = {True: RateLimiter(cfg["candles_per_second"], burst=1), False: RateLimiter(cfg["others_per_second"], burst=1)}
        self.closes, self.extra, self.n_sealed = {}, set(cfg["plumbing_tickers"]), 0

    def check(self, path: str, q: dict) -> None:
        if path.startswith("/series") or path in ("/historical/cutoff", "/historical/markets"):
            return                                                         # the historical list ignores time filters: filtered on arrival
        if path == "/markets":
            if q.get("max_close_ts") is None or int(q["max_close_ts"]) >= SEAL:
                raise Sealed("market list must end before the seal")
            return
        if path in ("/historical/trades", "/markets/trades"):
            t, last = q.get("ticker"), q.get("max_ts")
        elif path.startswith("/historical/markets/") and path.endswith("/candlesticks"):
            t, last = path.split("/")[3], q.get("end_ts")
        elif path == "/markets/candlesticks":
            t, last = q.get("market_tickers"), q.get("end_ts")
        else:
            raise Sealed(f"{path} is not used here")
        if t in self.extra:
            return
        if last is None or int(last) >= SEAL or self.closes.get(t, SEAL) >= SEAL:
            raise Sealed(f"{t} is not a listed market closing before the seal")

    def get(self, path, retries: int = 14, **params):
        self.check(path, params)
        self.check_path(path)
        q = {k: v for k, v in params.items() if v is not None}
        url = self.base + path + ("?" + urllib.parse.urlencode(q) if q else "")
        refused, failed = 0, 0
        while True:
            self.pace[path.endswith("/candlesticks")].acquire()
            self.n_requests += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": self.user_agent, "Accept": "application/json"}),
                                            timeout=self.timeout) as r:
                    return self.sift(path, json.load(r))
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    self.n_429 += 1
                    time.sleep(refusal_wait(e.headers.get("x-ratelimit-cost"), e.headers.get("x-ratelimit-remaining"), refused))
                    refused += 1
                    continue
                if e.code < 500:
                    raise
                err = e
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as e:
                err = e
            failed += 1
            if failed >= retries:
                raise RuntimeError(f"GET {path} failed {failed} times: {err}")
            time.sleep(min(60.0, 2.0 ** failed) * random.uniform(.5, 1))

    def sift(self, path: str, body: dict) -> dict:
        if path in ("/markets", "/historical/markets"):
            ms = body.get("markets") or []
            body["markets"] = [m for m in ms if close_of(m) < SEAL]
            body["page_size"] = len(ms)
            body["newest_close"] = max(map(close_of, ms)) if ms else None
            self.n_sealed += len(ms) - len(body["markets"])
        return body


# ---------------------------------------------------------------- lists, burn-in, order
def list_series(k: Client, s: str, lo: int, tail: int) -> tuple:
    """(markets closing in the window, whether the series was listed before it). The list comes newest first; stops at the first page entirely before lo.
    tail: markets that settled after this second may be missing from the historical list and are asked from the live one."""
    M, before = {}, False
    for path, q in (("/historical/markets", {}), ("/markets", dict(status="settled", min_close_ts=tail, max_close_ts=SEAL - 1))):
        cur = None
        while True:
            d = k.get(path, series_ticker=s, limit=1000, cursor=cur, **q)
            for m in d["markets"]:
                c = close_of(m)
                before |= c < lo
                if c >= lo:
                    M.setdefault(m["ticker"], {f: m.get(f) for f in X.KEEP})
            cur = d.get("cursor")
            if not cur or not d["page_size"] or d["newest_close"] < lo:
                break
    return list(M.values()), before


def eligible(ms: list, series: str, before: bool, cfg: dict) -> tuple:
    """(markets to fetch, counts). Nothing but lists goes in. Counts of void, early-closed and odd-time markets."""
    lo, hi = X.bounds(cfg["window"])
    ms = [m for m in ms if lo <= close_of(m) < min(hi, SEAL)]
    days = sorted({X.et_date(close_of(m)) for m in ms})
    burn = set() if before else set(days[:cfg["burn_in_dates"]])
    n = collections.Counter(listed=len(ms), dates=len(days), burn_in_dates=len(burn), burn_in=0, void=0, early_closed=0, closed_late=0, odd_time=0, eligible=0)
    out = []
    for m in ms:
        c = close_of(m)
        if X.et_date(c) in burn:
            n["burn_in"] += 1
        elif m["result"] not in ("yes", "no"):
            n["void"] += 1
        elif c % 900:
            n["odd_time"] += 1
        else:
            n["early_closed"] += X.ts(m["close_time"]) < c
            n["closed_late"] += X.ts(m["close_time"]) > c
            n["eligible"] += 1
            out.append(dict(ticker=m["ticker"], series=series, close=c, day=str(X.et_date(c))))
    return out, dict(n, first=str(days[0]) if days else None, last=str(days[-1]) if days else None, listed_before_window=before)


def unit(text: str) -> float:
    return int(hashlib.sha256(text.encode()).hexdigest()[:13], 16) / 16 ** 13


def balanced(M: list) -> list:
    """Every (date, series) cell is spread evenly over the whole order, so any prefix is a balanced random sample."""
    cells = collections.defaultdict(list)
    for m in M:
        cells[(m["day"], m["series"])].append(m)
    keyed = []
    for (d, s), ms in cells.items():
        u = unit(f"{d}|{s}")
        ms = sorted(ms, key=lambda m: hashlib.sha256(m["ticker"].encode()).hexdigest())
        keyed += [((i + u) / len(ms), m["ticker"], m) for i, m in enumerate(ms)]
    return [m for *_, m in sorted(keyed, key=lambda x: x[:2])]


def locked() -> None:
    if not X.committed(FILES):
        raise Sealed("protocol, config, code and tests must be committed first")


def lists(log=print) -> dict:
    locked()
    cfg = config()
    p = f"{RAW}/order.json"
    if os.path.exists(p):
        raise RuntimeError("the order is already fixed")
    k = Client(cfg)
    lo = X.bounds(cfg["window"])[0]
    cut = X.ts(k.get("/historical/cutoff")["market_settled_ts"])
    ExperimentAccessLog(LOG).record("012-lists", X.sha(f"{EXP}/config.yaml"), "market lists of the window, for burn-in and order", "runmon.exp012")
    M, cov = [], {}
    for s in cfg["series"]:
        ms, before = list_series(k, s, lo, min(cut, SEAL - 1) - 7200)
        X.save(f"{RAW}/list/{s}.json", ms)
        e, cov[s] = eligible(ms, s, before, cfg)
        cov[s]["tick_structure"] = dict(collections.Counter(m["price_level_structure"] for m in ms))
        M += e
        log(f"{s} {cov[s]}")
    O = balanced(M)
    X.save(p, O)
    r = dict(config_sha=X.sha(f"{EXP}/config.yaml"), markets=len(O), cells=len({(m['day'], m['series']) for m in O}), days=len({m["day"] for m in O}),
             order_sha256=hashlib.sha256("\n".join(m["ticker"] for m in O).encode()).hexdigest(), dropped_past_seal=k.n_sealed, series=cov)
    X.save(f"{RES}/order.json", r)
    return r


# ---------------------------------------------------------------- candles and prints
def candles(body: dict) -> list:
    """Slim candles of one market. The historical endpoint writes prices without `_dollars`; both are dollars, which is checked."""
    out = [X.slim(c) for c in body.get("candlesticks") or []]
    for c in out:
        if any(v is not None and not 0 <= v <= 1 for v in c[1:5]):
            raise ValueError("candle price outside 0 to 1 dollar: units changed")
    return out


def slim_print(p: dict) -> list:
    side = p.get("taker_outcome_side") or p.get("taker_side")
    if side not in ("yes", "no"):
        raise ValueError("print without a taker side")
    q = E.slim_print(dict(p, taker_outcome_side=side))
    if not 0 <= q[E.YP] <= 1:
        raise ValueError("print price outside 0 to 1 dollar: units changed")
    return q


def one_market(k: Client, m: dict, cfg: dict) -> dict:
    a = m["close"] - 900
    missing = False
    try:
        cs = candles(k.get(f"/historical/markets/{m['ticker']}/candlesticks", start_ts=a, end_ts=m["close"], period_interval=1))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        cs, missing = [], True
    T, blocks = [], 0
    for x, y in E.runs(E.quotes(cs, m["close"], cfg)):
        for p in k.paginate("/historical/trades", "trades", ticker=m["ticker"], min_ts=x, max_ts=y, limit=1000):
            if p.get("is_block_trade"):
                blocks += 1
            else:
                T.append(slim_print(p))
    return dict(ticker=m["ticker"], candles=cs, blocks=blocks, prints=sorted(T, key=lambda p: p[0]), **({"not_found": True} if missing else {}))


def records(path: str, repair: bool = False) -> list:
    """Every whole line. A torn last line (crash during a write) is ignored, and with repair=True cut off so that appending is safe."""
    if not os.path.exists(path):
        return []
    out, good = [], 0
    with open(path, "rb") as f:
        for x in f:
            try:
                if not x.endswith(b"\n"):
                    raise ValueError
                out.append(json.loads(x))
            except ValueError:
                if f.read(1):
                    raise RuntimeError("damaged line before the end of the file")
                break
            good += len(x)
    if repair and good < os.path.getsize(path):
        os.truncate(path, good)
    return out


def fetch(log=print) -> None:
    """Logs counts of requests and markets only: no outcome, no fill, no money."""
    cfg, plan = config(), json.load(open(f"{RES}/order.json"))
    O = json.load(open(f"{RAW}/order.json"))
    if plan["config_sha"] != X.sha(f"{EXP}/config.yaml") or plan["order_sha256"] != hashlib.sha256("\n".join(m["ticker"] for m in O).encode()).hexdigest():
        raise Sealed("config or order changed since the order was fixed")
    locked()
    if not X.committed([f"{RES}/order.json"]):
        raise Sealed("the hash of the order must be committed first")
    k, p, start = Client(cfg), f"{RAW}/markets.jsonl", f"{RAW}/started.json"
    k.closes = {m["ticker"]: m["close"] for m in O}
    done = {r["ticker"] for r in records(p, repair=True)}
    if not os.path.exists(start):
        ExperimentAccessLog(LOG).record("012-download", X.sha(f"{EXP}/config.yaml"), "candles and prints in the fixed order", "runmon.exp012")
        X.save(start, time.time())
    t0 = json.load(open(start))
    log(f"{len(O)} markets, already {len(done)}")
    with open(p, "a") as f:
        for i, m in enumerate(O):
            if m["ticker"] in done:
                continue
            if time.time() - t0 > cfg["fetch_seconds"]:
                log(f"time limit after {i} of {len(O)} markets, requests {k.n_requests} refused {k.n_429}")
                return
            f.write(json.dumps(one_market(k, m, cfg)) + "\n")
            f.flush()
            os.fsync(f.fileno())
            if i % 100 == 0:
                log(f"{i}/{len(O)} requests {k.n_requests} refused {k.n_429} {time.time() - t0:.0f}s")
    log(f"done: all {len(O)} markets, requests {k.n_requests} refused {k.n_429}")


# ---------------------------------------------------------------- analysis
def dataset(cfg: dict) -> tuple:
    O, R = json.load(open(f"{RAW}/order.json")), {r["ticker"]: r for r in records(f"{RAW}/markets.jsonl")}
    L = {m["ticker"]: m for s in cfg["series"] for m in json.load(open(f"{RAW}/list/{s}.json"))}
    got = [m for m in O if m["ticker"] in R]
    if [m["ticker"] for m in O[:len(got)]] != [m["ticker"] for m in got]:
        raise RuntimeError("the sample is not a prefix of the fixed order")
    D, n = [], collections.Counter(no_candles=0, not_found=0, with_quote=0, quote_minutes=0, prints=0, block_trades=0, early_closed=0)
    for m in got:
        r, x = R[m["ticker"]], L[m["ticker"]]
        q = E.quotes(r["candles"], m["close"], cfg)
        n.update(no_candles=not r["candles"], not_found=bool(r.get("not_found")), with_quote=bool(q), quote_minutes=len(q), prints=len(r["prints"]), block_trades=r["blocks"],
                 early_closed=X.ts(x["close_time"]) < m["close"])
        if q:
            D.append(dict(m, day=dt.date.fromisoformat(m["day"]), quotes=q, prints=r["prints"], yes=int(x["result"] == "yes"), tick=x["price_level_structure"]))
    cells = collections.Counter((m["day"], m["series"]) for m in O)
    have = collections.Counter((m["day"], m["series"]) for m in got)
    sh = [have[c] / cells[c] for c in cells]
    return D, dict(n, eligible=len(O), fetched=len(got), days=len({m["day"] for m in got}), cells=len(cells), cell_share=[min(sh), max(sh)],
                   by_series=dict(sorted(collections.Counter(m["series"] for m in got).items())))


def verdict(s: dict, means: dict, cfg: dict) -> str:
    """The protocol's order. means: estimates at 2 s arrival and under hidden bad fills."""
    if s["fills"] < cfg["min_fills"] or s["days"] < cfg["min_days"]:
        return "untestable"
    if s["hi"] < cfg["closed_below"]:
        return "closed: no edge of 1c or more"
    ok = [s["lo"] > 0, s["mean"] >= cfg["min_edge"], *((means[k] or 0) > 0 for k in ("arrival 2", "hidden bad fills")),
          (s["first_half"] or 0) > 0, (s["second_half"] or 0) > 0]
    return "survives as a paper scenario, needs a repeat on sealed December 16-30 before anyone acts" if all(ok) else "not shown"


def leave_one_day_out(T: list) -> dict:
    N, V = collections.Counter(), collections.Counter()
    for t in T:
        N[t["day"]] += t["n"]
        V[t["day"]] += t["n"] * t["value"]
    n, v = sum(N.values()), sum(V.values())
    r = sorted(((v - V[d]) / (n - N[d]), str(d)) for d in N)
    return dict(lowest=r[0], highest=r[-1])


def analyse(D: list, cov: dict, cfg: dict, old: list | None = None) -> dict:
    rate, base, nq = E.base_rates(D, "C2", cfg)

    def look(M, b=base, **kw):
        T, n = E.simulate("C2", M, cfg, **kw)
        s = E.summary(T, cfg, b) if T else dict(fills=0, days=0)
        return dict(s, orders=n["orders"], counts=n), T

    s, T = look(D)
    s.update(fill_rate=s["fills"] / max(1, s["orders"]), quote_loss=rate, quote_minutes=nq)
    if s.get("se"):
        s["smallest_edge"] = E.smallest_edge(s["se"], 1, cfg["alpha_each"])
    S = {f"arrival {a}": look(D, arrive=a)[0] for a in cfg["arrival_s"]["stress"]}
    S.update({f"life {x}": look(D, life=x)[0] for x in cfg["life_s"]["stress"]})
    S["hidden bad fills"] = look(D, hidden=True)[0]
    S["front of the queue"] = look(D, touch=True)[0]
    S["every order fills"] = look(D, every=True)[0]
    out = dict(coverage=cov, primary=s, verdict=verdict(s, {k: S[k].get("mean") for k in S}, cfg), descriptive=S, leave_one_day_out=leave_one_day_out(T) if s["days"] > 1 else None)
    for name, key in (("tick", lambda m: m["tick"]), ("series", lambda m: m["series"]), ("month", lambda m: f"{m['day']:%Y-%m}")):
        out[f"by_{name}"] = {g: look([m for m in D if key(m) == g])[0] for g in sorted({key(m) for m in D})}
    if old:
        out["pooled_with_011"] = dict(look(D + old, None)[0], note="includes the days that chose the rule")
    return out


def primary() -> dict:
    """One look. Everything that could fail (reading the files) happens before the access is logged."""
    cfg, log = config(), ExperimentAccessLog(LOG)
    sha = X.sha(f"{EXP}/config.yaml")
    log.require_first_access("012-primary", sha)
    if json.load(open(f"{RES}/order.json"))["config_sha"] != sha:
        raise Sealed("config changed since the order was fixed")
    locked()
    D, cov = dataset(cfg)
    if cov["fetched"] < cov["eligible"] and time.time() - json.load(open(f"{RAW}/started.json")) < cfg["fetch_seconds"]:
        raise Sealed("the download has not finished")
    old = E.dataset("explore", E.config())[0]
    log.record("012-primary", sha, "one look at the primary", "runmon.exp012")
    r = analyse(D, cov, cfg, old)
    X.save(f"{RES}/primary.json", r)
    return r


# ---------------------------------------------------------------- plumbing
def plumbing() -> dict:
    cfg = config()
    k, out = Client(cfg), dict(read=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), cutoff=None, markets={}, fees={})
    out["cutoff"] = k.get("/historical/cutoff")
    for t in cfg["plumbing_tickers"]:
        # both tickers carry an Eastern close outside the clock-change night, so reading it from the name is safe here
        c = E.ticker_close(t)
        q = dict(start_ts=c - 900, end_ts=c, period_interval=1)
        h = candles(k.get(f"/historical/markets/{t}/candlesticks", **q))
        v = candles(k.get("/markets/candlesticks", market_tickers=t, **q)["markets"][0])
        tr = lambda p: list(k.paginate(p, "trades", ticker=t, min_ts=c - 900, max_ts=c, limit=1000))
        a, b = tr("/historical/trades"), tr("/markets/trades")
        P = sorted(map(slim_print, a))
        out["markets"][t] = dict(candles=len(h), candles_equal_live=h == v, prints=len(a), prints_equal_live=P == sorted(map(slim_print, b)),
                                 taker_fields_agree=all(x["taker_outcome_side"] == x["taker_side"] for x in a), stamps_with_fraction=sum(p[0] % 1 > 1e-6 for p in P),
                                 candle_volume_equals_prints=sum(abs(sum(p[2] for p in P if x[0] - 60 <= p[0] < x[0]) - x[5]) < 1e-6 for x in h))
    for s in cfg["series"]:
        r = k.get(f"/series/{s}")["series"]
        out["fees"][s] = [r["fee_type"], r["fee_multiplier"]]
    ch = k.get("/series/fee_changes", show_historical="true")["series_fee_change_arr"]
    out["fee_changes_listed"], out["fee_changes_ours"] = len(ch), [c for c in ch if c["series_ticker"] in cfg["series"]]
    X.save(f"{RES}/plumbing.json", out)
    return out


def main(argv=None) -> None:
    a = argv or sys.argv[1:]
    say = lambda s: print(s, flush=True)
    if a == ["plumbing"]:
        print(json.dumps(plumbing(), indent=1))
    elif a == ["lists"]:
        print(json.dumps(lists(say), indent=1))
    elif a == ["fetch"]:
        fetch(say)
    elif a == ["primary"]:
        r = primary()
        print(r["verdict"], "\n", E.line(r["primary"]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
