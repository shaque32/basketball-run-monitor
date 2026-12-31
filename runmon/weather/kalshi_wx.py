"""Download of weather events and hourly candles (public GET endpoints only), one JSON file per event."""
from __future__ import annotations

import datetime as dt
import json
import os
from concurrent.futures import ThreadPoolExecutor

from runmon.xmkt.ladders import PatientRest, list_markets

from .brackets import SERIES, event_ticker

ROOT = "data/raw/weather/kalshi"
CONFIRM_FROM = dt.date(2026, 11, 1)
FORWARD_FROM = dt.date(2026, 12, 31)
ARCHIVED_BEFORE = dt.date(2026, 11, 20)      # well inside the exchange's historical cutoff of 2026-11-25


class Sealed(PermissionError):
    pass


def check_open(day: dt.date, confirm_unlocked: bool = False) -> None:
    if day >= FORWARD_FROM:
        raise Sealed(f"{day} is in the forward block")
    if day >= CONFIRM_FROM and not confirm_unlocked:
        raise Sealed(f"{day} is in the confirm block")


def _ts(s: str) -> int:
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def _slim(c: dict) -> list:
    """[end, bid open, high, low, close, ask open, high, low, close, volume, open interest,
    trade low, trade high] in dollars; trade prices are None in hours without a trade."""
    f = lambda s, n: (s or {}).get(n + "_dollars", (s or {}).get(n))
    g = lambda x: None if x is None else float(x)
    return ([c["end_period_ts"]] + [g(f(c.get(s), n)) for s in ("yes_bid", "yes_ask") for n in ("open", "high", "low", "close")]
            + [g(c.get("volume_fp", c.get("volume"))), g(c.get("open_interest_fp", c.get("open_interest")))]
            + [g(f(c.get("price"), n)) for n in ("low", "high")])


def fetch_event(k, city: str, day: dt.date, root: str = ROOT, confirm_unlocked: bool = False) -> dict:
    check_open(day, confirm_unlocked)
    ev = event_ticker(city, day)
    p = os.path.join(root, ev + ".json")
    if os.path.exists(p):
        return json.load(open(p))
    os.makedirs(root, exist_ok=True)
    if day < ARCHIVED_BEFORE:       # skips a call that is known to return an empty list
        ms, src = list(k.paginate("/historical/markets", "markets", event_ticker=ev, limit=1000)), "historical"
    else:
        ms, src = list_markets(k, ev)
    rec = {"event": ev, "src": src, "markets": ms, "candles": {}}
    if ms:
        lo, hi = min(_ts(m["open_time"]) for m in ms), max(_ts(m["close_time"]) for m in ms) + 3600
        if src == "live":
            r = k.get("/markets/candlesticks", market_tickers=",".join(m["ticker"] for m in ms), start_ts=lo, end_ts=hi,
                      period_interval=60)
            for x in r.get("markets") or []:
                rec["candles"][x.get("market_ticker") or x.get("ticker")] = [_slim(c) for c in x.get("candlesticks") or []]
        else:
            for m in ms:
                r = k.get(f"/historical/markets/{m['ticker']}/candlesticks", start_ts=lo, end_ts=hi, period_interval=60)
                rec["candles"][m["ticker"]] = [_slim(c) for c in r.get("candlesticks") or []]
    json.dump(rec, open(p + ".tmp", "w"))
    os.replace(p + ".tmp", p)
    return rec


def download(days, cities=tuple(SERIES), per_second: float = 1.9, log=print, confirm_unlocked: bool = False,
             workers: int = 3, skip=()) -> None:
    """All events of the given days; the workers share one request cap."""
    for d in days:
        check_open(d, confirm_unlocked)
    k = PatientRest(per_second=per_second)
    with ThreadPoolExecutor(workers) as ex:
        for d in days:
            n = list(ex.map(lambda c: len(fetch_event(k, c, d, confirm_unlocked=confirm_unlocked)["markets"]),
                            [c for c in cities if (c, d) not in skip]))
            log(f"{d} {n} req={k.n_requests} 429={k.n_429}")
