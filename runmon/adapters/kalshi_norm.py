"""Normalise Kalshi payloads into canonical records (prices in pips, sizes in centi-contracts).

Kalshi convention (docs/DATA_AUDIT.md): the order book lists resting *bids*
for YES and for NO, each in its own outcome's dollars for a $1 payoff, best
bid last. The YES offer is therefore $1 minus the best NO bid. `normalize_book`
performs that conversion exactly once and marks its output `normalized: true`;
passing an already normalised book raises instead of converting twice.
"""
from __future__ import annotations

import re

from ..core import PIPS_PER_DOLLAR, count_to_centi, dollars_to_pips

ETYPE_MAP = {
    "startperiod": "start_period", "endperiod": "end_period", "opentip": "jump_ball", "jumpball": "jump_ball",
    "twopointmade": "made2", "threepointmade": "made3", "twopointmiss": "miss2", "threepointmiss": "miss3",
    "freethrowmade": "ft_made", "freethrowmiss": "ft_miss", "rebound": "rebound", "turnover": "turnover",
    "shootingfoul": "foul_shooting", "personalfoul": "foul_personal", "offensivefoul": "foul_offensive",
    "technicalfoul": "foul_technical", "flagrantone": "foul_flagrant", "flagranttwo": "foul_flagrant",
    "officialtimeout": "timeout", "teamtimeout": "timeout", "lineupchange": "substitution",
    "review": "review", "challenge": "review",
}


class DoubleNormalization(ValueError):
    pass


def clock_to_seconds(clock: str | None) -> float | None:
    if not clock:
        return None
    m = re.fullmatch(r"(\d+):(\d+(?:\.\d+)?)", clock.strip())
    if not m:
        try:
            return float(clock)
        except ValueError:
            return None
    return int(m.group(1)) * 60 + float(m.group(2))


def normalize_play(e: dict, period: int, home_id: str, away_id: str) -> dict:
    """One Kalshi game_stats event -> canonical pbp payload."""
    attr = e.get("attribution") or ""
    team = "home" if attr == home_id else "away" if attr == away_id else None
    raw = (e.get("event_type") or "").lower()
    return {
        "play_id": e["play_id"],
        "seq": int(e.get("sequence") or 0),
        "period": int(period),
        "clock_s": clock_to_seconds(e.get("clock")),
        "etype": ETYPE_MAP.get(raw, "other"),
        "raw_type": raw,
        "team": team,
        "home_pts": int(e.get("home_points") or 0),
        "away_pts": int(e.get("away_points") or 0),
        "desc": e.get("description") or "",
        "src_wall_s": e.get("wall_clock"),
        "deleted": False,
    }


def normalize_game_stats(gs: dict, home_id: str, away_id: str) -> list[dict]:
    """All plays of a game_stats response, sorted by (period, seq)."""
    out = []
    for p in (gs.get("pbp") or {}).get("periods") or []:
        for e in p.get("events") or []:
            out.append(normalize_play(e, p.get("period_number") or 0, home_id, away_id))
    out.sort(key=lambda x: (x["period"], x["seq"], x["play_id"]))
    return out


def normalize_book(raw: dict, ticker: str) -> dict:
    """Kalshi REST/WS snapshot -> canonical `book` snapshot payload.

    Output: yes_bids / yes_asks as [[price_pips, size_centi], ...], best first.
    """
    if raw.get("normalized"):
        raise DoubleNormalization("book is already normalised; refusing to convert twice")
    ob = raw.get("orderbook_fp") or raw.get("orderbook") or raw
    yes = ob.get("yes_dollars") or ob.get("yes_dollars_fp") or []
    no = ob.get("no_dollars") or ob.get("no_dollars_fp") or []
    yes_bids = sorted(((dollars_to_pips(p), count_to_centi(c)) for p, c in yes), reverse=True)
    yes_asks = sorted((PIPS_PER_DOLLAR - dollars_to_pips(p), count_to_centi(c)) for p, c in no)
    return {"ticker": ticker, "kind": "snapshot", "normalized": True,
            "yes_bids": [list(x) for x in yes_bids if x[1] > 0], "yes_asks": [list(x) for x in yes_asks if x[1] > 0]}


def normalize_trade(t: dict) -> dict:
    side = t.get("taker_outcome_side") or t.get("taker_side")
    return {"ticker": t["ticker"], "yes_price": dollars_to_pips(t["yes_price_dollars"]),
            "count": count_to_centi(t["count_fp"]), "taker_side": side, "block": bool(t.get("is_block_trade"))}
