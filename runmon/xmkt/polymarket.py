"""Read-only Polymarket client (public gamma and data APIs) and per-game trade download.

GET only, two hosts, an allow-list of paths. No account, order, key or wallet lookup. The trade feed carries wallet
addresses and profile names: they are dropped before anything is written.

`timestamp` in the trade feed is the time of the blockchain block that settled the trade (`block_timestamp` in the
API's own description), not the time the order matched. It is therefore LATER than the match by an unmeasured delay.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from runmon.adapters.kalshi_rest import RateLimiter, ReadOnlyViolation

GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com"
ALLOWED = {GAMMA: ("/events",), DATA: ("/v2/trades",)}


class PolymarketPublic:
    def __init__(self, per_second: float = 2.0, timeout: float = 30.0, user_agent: str = "market-research/0.1 (read-only)"):
        if per_second > 2.0:
            raise ValueError("this project caps Polymarket at 2 requests per second")
        self.limiter = RateLimiter(per_second, burst=1)
        self.timeout, self.user_agent = timeout, user_agent
        self.n_requests = self.n_429 = 0
        self.last_timing: dict | None = None

    @staticmethod
    def check(host: str, path: str) -> None:
        if path not in ALLOWED.get(host, ()):
            raise ReadOnlyViolation(f"not on the read-only allow list: {host}{path}")

    def get(self, host: str, path: str, retries: int = 7, **params):
        self.check(host, path)
        url = host + path + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        last = None
        for attempt in range(retries):
            self.limiter.acquire()
            self.n_requests += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.user_agent, "Accept": "application/json"}, method="GET")
                send = time.time_ns()
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    body = json.load(r)
                self.last_timing = {"send_wall_ns": send, "recv_wall_ns": time.time_ns()}
                return body
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 429:
                    self.n_429 += 1
                elif e.code < 500:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
                last = e
            time.sleep(min(60.0, 2.0 ** attempt))
        raise RuntimeError(f"GET {path} failed after {retries} attempts: {last}")


def parse_event_ticker(ev: str) -> dict:
    """KXNBAGAME-26NOV06BOSCHA -> away BOS, home CHA, 2026-11-06 (US Eastern date, on both venues)."""
    tail = ev.split("-", 1)[1]
    d = dt.datetime.strptime(tail[:7].title(), "%y%b%d").date()
    return {"suffix": tail, "date": d.isoformat(), "away": tail[7:10], "home": tail[10:13]}


def slug_for(ev: str) -> str:
    p = parse_event_ticker(ev)
    return f"nba-{p['away'].lower()}-{p['home'].lower()}-{p['date']}"


def pick_moneyline(events: list) -> dict | None:
    """The single full-game winner market of a gamma event response, with the outcome order (away first is checked by the caller)."""
    if not events:
        return None
    ms = [m for m in events[0].get("markets") or [] if m.get("sportsMarketType") == "moneyline"]
    if len(ms) != 1:
        return None
    m = ms[0]
    return {"slug": events[0]["slug"], "title": events[0].get("title"), "condition_id": m["conditionId"],
            "outcomes": json.loads(m["outcomes"]), "token_ids": json.loads(m["clobTokenIds"]),
            "game_start": m.get("gameStartTime"), "created_at": m.get("createdAt"), "tick": m.get("orderPriceMinTickSize"),
            "seconds_delay": m.get("secondsDelay"), "fees_enabled": m.get("feesEnabled"), "fee_type": m.get("feeType"),
            "fee_schedule": m.get("feeSchedule"), "volume": m.get("volume"), "n_event_markets": len(events[0]["markets"]),
            "market_types": sorted({str(x.get("sportsMarketType")) for x in events[0]["markets"]})}


def fetch_game(c: PolymarketPublic, ev: str, start_ts: int, root: str, hours_before: float = 6.0) -> str:
    """Stores pm_event.json and pm_trades.csv (oldest first). Returns ok | cached | no_event | no_moneyline."""
    d = os.path.join(root, ev)
    out = os.path.join(d, "pm_trades.csv")
    if os.path.exists(out):
        return "cached"
    os.makedirs(d, exist_ok=True)
    evs = c.get(GAMMA, "/events", slug=slug_for(ev))
    if not evs:
        return "no_event"
    m = pick_moneyline(evs)
    if m is None:
        return "no_moneyline"
    lo, rows, cur, pages = start_ts - int(hours_before * 3600), [], None, 0
    while True:
        r = c.get(DATA, "/v2/trades", condition=m["condition_id"], limit=1000, cursor=cur)
        pages += 1
        for t in r["data"]:
            rows.append((int(t["timestamp"]), t["side"], int(t["outcome_index"]), t["price"], t["size"]))
        cur = r["pagination"].get("next_cursor")
        if not cur or (r["data"] and r["data"][-1]["timestamp"] < lo):
            break
    rows = [x for x in rows if x[0] >= lo][::-1]   # feed is newest first; keep its order inside a block
    m.update(pages=pages, n_trades=len(rows), window_start_ts=lo, scheduled_start_ts=start_ts)
    with open(os.path.join(d, "pm_event.json"), "w") as f:
        json.dump(m, f)
    with open(out + ".tmp", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["block_ts", "side", "outcome_index", "price", "size"])
        w.writerows(rows)
    os.replace(out + ".tmp", out)
    return "ok"
