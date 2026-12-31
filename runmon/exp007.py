"""Experiment 007: relative mispricing between Kalshi NBA markets and against Polymarket. Paper research only.

  python -m runmon.exp007 fetch pm                 Polymarket winner prints, explore block
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os

from runmon.xmkt import polymarket as pm

ROOT_K = "data/raw/kalshi"
ROOT_PM = "data/raw/polymarket"
EXP = "experiments/007"
EXPLORE = ("2026-10-20", "2026-12-18")
CONFIRM_FROM = "2026-12-19"
EXCLUDED = ("26DEC30HOUGSW", "26DEC30PHIPHX")


def iso_ts(s: str) -> int:
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def block_of(ev: str) -> str | None:
    """explore | confirm | None (excluded or outside). Decided on the date in the ticker."""
    p = pm.parse_event_ticker(ev)
    if p["suffix"] in EXCLUDED or p["date"] < EXPLORE[0]:
        return None
    return "explore" if p["date"] <= EXPLORE[1] else "confirm"


def schedule(block: str) -> list[dict]:
    """Games of a block from the season schedule: event ticker, date, scheduled start, team ids."""
    out = []
    for m in json.load(open(os.path.join(ROOT_K, "_schedule.json"))):
        d = m["details"]
        ev = d.get("main_game_event_ticker")
        if ev and block_of(ev) == block:
            out.append({"ev": ev, "start": iso_ts(m["start_date"]), "home_id": d["home_team_id"], "away_id": d["away_team_id"],
                        "status": d.get("status"), **pm.parse_event_ticker(ev)})
    return sorted(out, key=lambda g: (g["start"], g["ev"]))


def spread_order(games: list[dict]) -> list[dict]:
    """Every third game first, then the rest, so an interrupted download still covers all dates."""
    return [g for k in range(3) for g in games[k::3]]


def fetch_pm(block: str) -> None:
    c = pm.PolymarketPublic(per_second=2.0)
    os.makedirs(ROOT_PM, exist_ok=True)
    path = os.path.join(ROOT_PM, f"_status_{block}.json")
    st = json.load(open(path)) if os.path.exists(path) else {}
    for i, g in enumerate(spread_order(schedule(block))):
        if st.get(g["ev"]) == "ok":
            continue
        try:
            st[g["ev"]] = pm.fetch_game(c, g["ev"], g["start"], ROOT_PM).replace("cached", "ok")
        except Exception as e:
            st[g["ev"]] = f"error:{type(e).__name__}:{e}"
        json.dump(st, open(path, "w"), indent=0)
        if st[g["ev"]] != "ok" or i % 20 == 0:
            print(i, g["ev"], st[g["ev"]], f"req={c.n_requests} 429={c.n_429}", flush=True)
    print("done", len(st), sum(v == "ok" for v in st.values()), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(prog="runmon.exp007")
    ap.add_argument("cmd")
    ap.add_argument("what", nargs="?")
    a = ap.parse_args()
    if a.cmd == "fetch" and a.what == "pm":
        fetch_pm("explore")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
