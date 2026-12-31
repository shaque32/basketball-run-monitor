"""Download historical Kalshi data for NBA regular-season games (read-only).

Per game it stores, under data/raw/kalshi/<event_ticker>/ :
  milestone.json, event.json, live_data.json, game_stats.json,
  candles_<market>.json, trades_<market>.csv (optional, --trades home|all)
Raw responses are stored unmodified. Data stays local (data/ is git-ignored):
it is exchange data for private research and is not redistributed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from runmon.adapters.kalshi_rest import KalshiRest  # noqa: E402


def ts(s: str) -> int:
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def dump(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def one_game(k: KalshiRest, m: dict, root: str, trades: str) -> str:
    ev = m["details"].get("main_game_event_ticker")
    if not ev:
        return "no_event"
    d = os.path.join(root, ev)
    os.makedirs(d, exist_ok=True)
    dump(os.path.join(d, "milestone.json"), m)
    p = os.path.join(d, "event.json")
    if not os.path.exists(p):
        dump(p, k.get(f"/events/{ev}", with_nested_markets="true"))
    event = json.load(open(p))
    p = os.path.join(d, "live_data.json")
    if not os.path.exists(p):
        dump(p, k.get(f"/live_data/milestone/{m['id']}"))
    p = os.path.join(d, "game_stats.json")
    if not os.path.exists(p):
        dump(p, k.get(f"/live_data/milestone/{m['id']}/game_stats"))
    start = ts(m["start_date"])
    end = ts(m["end_date"]) if m.get("end_date") else start + 4 * 3600
    lo, hi = start - 30 * 60, end + 15 * 60
    markets = (event.get("event") or {}).get("markets") or event.get("markets") or []
    if not markets:
        # Settled before the exchange's historical cutoff: the event comes back with an empty market list.
        markets = list(k.paginate("/historical/markets", "markets", event_ticker=ev, limit=1000))
        if not markets:
            return "no_markets"
        event["markets"] = markets
        dump(os.path.join(d, "event.json"), event)
    for mk in markets:
        t = mk["ticker"]
        p = os.path.join(d, f"candles_{t}.json")
        if not os.path.exists(p):
            try:
                c = k.get(f"/series/KXNBAGAME/markets/{t}/candlesticks", start_ts=lo, end_ts=hi, period_interval=1)
            except Exception:
                c = {}
            if not c.get("candlesticks"):
                try:
                    c = k.get(f"/historical/markets/{t}/candlesticks", start_ts=lo, end_ts=hi, period_interval=1)
                except Exception as e:  # keep going, record the failure
                    c = {"candlesticks": [], "error": str(e)}
            dump(p, c)
        is_home = (mk.get("custom_strike") or {}).get("basketball_team") == m["details"].get("home_team_id")
        if trades == "all" or (trades == "home" and is_home):
            p = os.path.join(d, f"trades_{t}.csv")
            if not os.path.exists(p):
                rows = list(k.paginate("/markets/trades", "trades", ticker=t, min_ts=lo, max_ts=hi, limit=1000))
                if not rows:
                    try:
                        rows = list(k.paginate("/historical/trades", "trades", ticker=t, min_ts=lo, max_ts=hi, limit=1000))
                    except Exception:
                        rows = []
                tmp = p + ".tmp"
                with open(tmp, "w") as f:
                    # compact, lossless for the fields we use; raw trade ids are not needed downstream
                    f.write("created_time,yes_price_dollars,count_fp,taker_outcome_side,is_block_trade\n")
                    for r in sorted(rows, key=lambda r: r["created_time"]):
                        f.write(f"{r['created_time']},{r['yes_price_dollars']},{r['count_fp']},{r.get('taker_outcome_side') or r.get('taker_side')},{int(bool(r.get('is_block_trade')))}\n")
                os.replace(tmp, p)
    return "ok"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="data/raw/kalshi")
    ap.add_argument("--since", default="2026-10-01T00:00:00Z")
    ap.add_argument("--until", default=None, help="only games starting before this RFC3339 time")
    ap.add_argument("--trades", choices=["none", "home", "all"], default="none",
                    help="home = only the home team market (its NO side is the away exposure)")
    ap.add_argument("--rate", type=float, default=4.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    k = KalshiRest(per_second=a.rate)
    os.makedirs(a.root, exist_ok=True)
    ms = [m for m in k.paginate("/milestones", "milestones", limit=500, type="basketball_game", minimum_start_date=a.since)
          if m.get("details", {}).get("league") == "NBA" and m["details"].get("season_type") == "REG"]
    if a.until:
        ms = [m for m in ms if m["start_date"] < a.until]
    ms.sort(key=lambda m: m["start_date"])
    dump(os.path.join(a.root, "_schedule.json"), ms)
    done = [m for m in ms if m["details"].get("status") == "closed"]
    if a.limit:
        done = done[: a.limit]
    print(f"{len(ms)} scheduled REG games, {len(done)} closed", flush=True)

    def run(m):
        try:
            return one_game(k, m, a.root, a.trades)
        except Exception as e:
            return f"error:{type(e).__name__}:{e}"

    n = 0
    with ThreadPoolExecutor(a.workers) as ex:
        for m, r in zip(done, ex.map(run, done)):
            n += 1
            if r != "ok" or n % 25 == 0:
                print(n, m["details"].get("main_game_event_ticker"), r, f"req={k.n_requests} 429={k.n_429}", flush=True)
    print("done", k.n_requests, k.n_429, flush=True)


if __name__ == "__main__":
    main()
