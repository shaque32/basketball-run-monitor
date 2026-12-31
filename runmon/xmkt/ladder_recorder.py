"""Forward recorder mode for simultaneous cross-market quotes (specified and tested, NOT deployed).

One cycle = one nested events call per Kalshi series (winner, spread, total: three calls cover every open game, with
best bid/ask and their sizes) plus one Polymarket gamma call per game in the window. Cycles run every 60 s before the
first tip-off and every 10 s while a watched game is in play. Every response is stored with wall-clock send and
receipt times, so a gap can later be tested against quotes that really coexisted.

Request budget with G games in the window: in play 0.3 Kalshi requests/s on average, sent back to back (cap 2) and G/10 Polymarket requests/s (cap 2;
if G > 20 the cycle is lengthened). The standing recorder on the same machine uses about 1.4 Kalshi requests/s per game,
so this mode adds little. A 429 is tried again after 1 and 2 s, then recorded as an error. GET only, no key, no order path.

  python -m runmon.xmkt.ladder_recorder --out data/live_xmkt --hours 8
"""
from __future__ import annotations

import argparse
import json
import os
import time

from .ladders import PatientRest
from .polymarket import GAMMA, PolymarketPublic, parse_event_ticker, slug_for

SERIES = ("KXNBAGAME", "KXNBASPREAD", "KXNBATOTAL")
PREGAME_S, INGAME_S = 60.0, 10.0
WINDOW_BEFORE_S, WINDOW_AFTER_S = 6 * 3600, 5 * 3600
PM_MAX_RPS = 2.0
K_FIELDS = ("ticker", "floor_strike", "status", "yes_bid_dollars", "yes_bid_size_fp", "yes_ask_dollars", "yes_ask_size_fp",
            "last_price_dollars", "volume_fp", "updated_time")
P_FIELDS = ("slug", "sportsMarketType", "conditionId", "outcomes", "bestBid", "bestAsk", "lastTradePrice", "spread",
            "acceptingOrders", "updatedAt")


def watched(schedule: dict[str, float], now: float) -> dict[str, float]:
    """{event ticker: scheduled start} of games from 6 h before to 5 h after their scheduled start."""
    return {e: s for e, s in schedule.items() if s - WINDOW_BEFORE_S <= now <= s + WINDOW_AFTER_S}


def period_s(games: dict[str, float], now: float) -> float | None:
    """Seconds between cycles; None = nothing to watch. Lengthened if the Polymarket calls would pass 2 per second."""
    if not games:
        return None
    base = INGAME_S if any(now >= s for s in games.values()) else PREGAME_S
    return max(base, len(games) / PM_MAX_RPS)


def slim_kalshi(resp: dict, suffixes: set[str]) -> dict:
    return {e["event_ticker"]: [{f: m.get(f) for f in K_FIELDS} for m in e.get("markets") or []]
            for e in resp.get("events") or [] if e["event_ticker"].split("-", 1)[1] in suffixes}


def slim_pm(resp: list) -> list:
    return [{f: m.get(f) for f in P_FIELDS} for ev in resp or [] for m in ev.get("markets") or []
            if m.get("sportsMarketType") in ("moneyline", "spreads", "totals")]


def cycle(kalshi, pm, games: dict[str, float], write, wall_ns=time.time_ns) -> int:
    """One poll of everything. A failed request is written as an error record and the cycle goes on. Returns records written."""
    suffixes = {parse_event_ticker(e)["suffix"] for e in games}
    n = 0

    def one(client, venue, key, call, slim):
        nonlocal n
        send = wall_ns()
        try:
            body, err = slim(call()), None
        except Exception as e:
            body, err = None, f"{type(e).__name__}: {e}"
        recv, tm = wall_ns(), getattr(client, "last_timing", None)
        if err is None and tm:            # the request itself, without rate-limiter waits and retries
            send, recv = tm["send_wall_ns"], tm["recv_wall_ns"]
        write({"venue": venue, "key": key, "send_ns": send, "recv_ns": recv, "error": err, "data": body})
        n += 1

    for s in SERIES:
        one(kalshi, "kalshi", s, lambda: kalshi.get("/events", retries=3, series_ticker=s, status="open",
                                            with_nested_markets="true", limit=200), lambda r: slim_kalshi(r, suffixes))
    for e in sorted(games):
        one(pm, "polymarket", e, lambda: pm.get(GAMMA, "/events", retries=1, slug=slug_for(e)), slim_pm)
    return n


def load_schedule(kalshi, now: float) -> dict[str, float]:
    import datetime as dt
    lo = dt.datetime.fromtimestamp(now - 86400, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {}
    # every page: the list covers all basketball leagues, so NBA games are not all on the first one
    for m in kalshi.paginate("/milestones", "milestones", type="basketball_game", minimum_start_date=lo, limit=500):
        d = m.get("details") or {}
        if d.get("league") == "NBA" and d.get("main_game_event_ticker"):
            out[d["main_game_event_ticker"]] = dt.datetime.fromisoformat(m["start_date"].replace("Z", "+00:00")).timestamp()
    return out


def run(out: str, hours: float, kalshi=None, pm=None, clock=time.time, sleep=time.sleep) -> int:
    kalshi, pm = kalshi or PatientRest(per_second=2.0), pm or PolymarketPublic(per_second=PM_MAX_RPS)
    os.makedirs(out, exist_ok=True)
    end, sched, sched_at, cycles = clock() + hours * 3600, {}, -1e18, 0
    while clock() < end:
        t = clock()
        if t - sched_at > 1800:
            try:
                sched, sched_at = load_schedule(kalshi, t), t
            except Exception as e:
                print("schedule lookup failed", e, flush=True)
        g = watched(sched, t)
        p = period_s(g, t)
        if p is None:
            sleep(min(600.0, max(0.0, end - t)) or 0.01)
            continue
        with open(os.path.join(out, time.strftime("%Y-%m-%d", time.gmtime(t)) + ".jsonl"), "a", encoding="utf-8") as f:
            cycle(kalshi, pm, g, lambda r: f.write(json.dumps(r, separators=(",", ":")) + "\n"))
        cycles += 1
        sleep(max(0.0, p - (clock() - t)))
    return cycles


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/live_xmkt")
    ap.add_argument("--hours", type=float, default=8.0)
    a = ap.parse_args()
    run(a.out, a.hours)
