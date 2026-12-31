"""Kalshi winner, spread and total markets of one game: market lists, strike choice and one-minute candles.

Stored under data/raw/kalshi_x/<KXNBAGAME event>/ so the shared data/raw/kalshi tree is never modified:
  markets.json (three market lists), candles.json {ticker: [candles]}, trades_<home ticker>.csv only where the shared
  tree has none (games settled before Kalshi's historical cutoff).
"""
from __future__ import annotations

import json
import os
import time
from statistics import NormalDist

from runmon.adapters.kalshi_rest import KalshiRest, RateLimiter

N_STRIKES = 9
MARGIN_SD = 12.5          # points; only used to turn a winner price into a central spread line for choosing strikes
SERIES = {"winner": "KXNBAGAME", "spread": "KXNBASPREAD", "total": "KXNBATOTAL"}
KEEP = ("ticker", "event_ticker", "floor_strike", "strike_type", "custom_strike", "created_time", "open_time", "close_time",
        "settlement_ts", "result", "status", "volume_fp", "volume", "price_level_structure", "title")


def signed_x(m: dict, home_id: str) -> float:
    k = float(m["floor_strike"])
    return k if (m.get("custom_strike") or {}).get("basketball_team") == home_id else -k


def choose(markets: dict, home_id: str, home_prob: float, before: str | None = None, n: int = N_STRIKES) -> dict:
    """Only strikes created before `before` (RFC3339 scheduled start): Kalshi adds strikes during play around the running
    score, and choosing among those would use the result. Of the rest, the n strikes nearest the main line, chosen from what was known before the tip: the spread line implied by the
    pregame home win price (normal, sd 12.5) and, for totals, the middle of the listed ladder (Kalshi lists it
    symmetrically around its opening line)."""
    if before:
        markets = {k: [m for m in v if k == "winner" or m["created_time"] < before] for k, v in markets.items()}
    line = MARGIN_SD * NormalDist().inv_cdf(min(max(home_prob, 0.02), 0.98))
    sp = sorted(markets["spread"], key=lambda m: (abs(signed_x(m, home_id) - line), signed_x(m, home_id)))[:n]
    tot = sorted(markets["total"], key=lambda m: float(m["floor_strike"]))
    mid = float(tot[len(tot) // 2]["floor_strike"]) if tot else 0.0
    to = sorted(tot, key=lambda m: (abs(float(m["floor_strike"]) - mid), float(m["floor_strike"])))[:n]
    return {"winner": list(markets["winner"]), "spread": sp, "total": to}


class PatientRest(KalshiRest):
    """Same read-only client and request cap; exponential backoff on 429 of 1, 2, 4, 8 s and then every 8 s. The public
    bucket (600 tokens, about 200 a second, shared by everyone behind one address) refills within 3 s, so waiting a
    minute gains nothing. Costs seen on 2026-12-31: /markets and /historical/markets 100, candles 50, trades 50
    (historical 10), /events with nested markets too low to be reported."""

    def __init__(self, per_second: float = 1.8, **kw):
        super().__init__(per_second=per_second, **kw)
        # the base class uses burst = rate: below 1 request a second its bucket never holds a whole token and waits forever
        self.limiter = RateLimiter(per_second, burst=max(1.0, per_second))

    def get(self, path, retries: int = 25, **params):
        for i in range(retries):
            try:
                return super().get(path, retries=1, **params)
            except RuntimeError as e:
                if i == retries - 1:
                    raise
                time.sleep(min(8.0, 2.0 ** i) if "429" in str(e) else 0.0)


def list_markets(k, event_ticker: str) -> tuple[list, str]:
    """(markets, 'live' or 'historical'). The nested list is empty for markets settled before the historical cutoff."""
    r = k.get(f"/events/{event_ticker}", with_nested_markets="true")
    ms = (r.get("event") or {}).get("markets") or r.get("markets") or []
    if ms:
        return ms, "live"
    return list(k.paginate("/historical/markets", "markets", event_ticker=event_ticker, limit=1000)), "historical"


def candles(k, ms: list, src: str, lo: int, hi: int) -> dict:
    out = {}
    if src == "live":
        n = max(1, 9900 // max(1, (hi - lo) // 60))
        for i in range(0, len(ms), n):
            part = [m["ticker"] for m in ms[i: i + n]]
            r = k.get("/markets/candlesticks", market_tickers=",".join(part), start_ts=lo, end_ts=hi, period_interval=1)
            for x in r.get("markets") or []:
                out[x.get("market_ticker") or x.get("ticker")] = x.get("candlesticks") or []
        return out
    for m in ms:
        out[m["ticker"]] = k.get(f"/historical/markets/{m['ticker']}/candlesticks", start_ts=lo, end_ts=hi,
                                 period_interval=1).get("candlesticks") or []
    return out


def slim(c: dict) -> dict:
    """Quote closes and extremes only."""
    f = lambda s: {n: (s or {}).get(n + "_dollars", (s or {}).get(n)) for n in ("open", "high", "low", "close")}
    return {"end_period_ts": c["end_period_ts"], "yes_bid": f(c.get("yes_bid")), "yes_ask": f(c.get("yes_ask")),
            "volume": c.get("volume_fp", c.get("volume"))}


def fetch_game(k, g: dict, home_prob: float, root: str, shared: str, hours_before: float = 6.0) -> str:
    d = os.path.join(root, g["ev"])
    done = os.path.join(d, "candles.json")
    if os.path.exists(done):
        return "ok"
    os.makedirs(d, exist_ok=True)
    mk, src = {}, {}
    for kind, s in SERIES.items():
        ms, src[kind] = list_markets(k, f"{s}-{g['suffix']}")
        mk[kind] = [{f: m.get(f) for f in KEEP} for m in ms]
    if not mk["winner"]:
        return "no_winner_markets"
    pick = choose(mk, g["home_id"], home_prob, g["start_iso"])
    from runmon.exp007 import iso_ts
    lo = int(g["start"] - hours_before * 3600)
    hi = max(iso_ts(m["close_time"]) for ms in pick.values() for m in ms) // 60 * 60 + 60
    hi = min(hi, g["start"] + 6 * 3600)
    cd = {}
    for s in ("live", "historical"):
        ms = [m for kind in pick for m in pick[kind] if src[kind] == s]
        if ms:
            cd.update({t: [slim(c) for c in v] for t, v in candles(k, ms, s, lo, hi).items()})
    home = next(m for m in mk["winner"] if (m.get("custom_strike") or {}).get("basketball_team") == g["home_id"])
    if not os.path.exists(os.path.join(shared, g["ev"], f"trades_{home['ticker']}.csv")):
        rows = list(k.paginate("/historical/trades" if src["winner"] == "historical" else "/markets/trades", "trades",
                               ticker=home["ticker"], min_ts=g["start"] - 1800, max_ts=hi, limit=1000))
        with open(os.path.join(d, f"trades_{home['ticker']}.csv"), "w") as f:
            f.write("created_time,yes_price_dollars,count_fp,taker_outcome_side,is_block_trade\n")
            for r in sorted(rows, key=lambda r: r["created_time"]):
                f.write(f"{r['created_time']},{r['yes_price_dollars']},{r['count_fp']},{r.get('taker_outcome_side') or r.get('taker_side')},{int(bool(r.get('is_block_trade')))}\n")
    json.dump({"src": src, "markets": mk, "window": [lo, hi], "home_prob": home_prob}, open(os.path.join(d, "markets.json"), "w"))
    json.dump(cd, open(done + ".tmp", "w"))
    os.replace(done + ".tmp", done)
    return "ok"
