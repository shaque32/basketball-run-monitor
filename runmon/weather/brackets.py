"""Kalshi daily-high brackets: bounds in whole degrees, station from the rules text, exclusivity checks."""
from __future__ import annotations

import datetime as dt
import math
import re

SERIES = {"NY": "KXHIGHNY", "CHI": "KXHIGHCHI", "MIA": "KXHIGHMIA", "AUS": "KXHIGHAUS", "DEN": "KXHIGHDEN",
          "LAX": "KXHIGHLAX", "PHIL": "KXHIGHPHIL"}


def event_ticker(city: str, day: dt.date) -> str:
    return f"{SERIES[city]}-{day.strftime('%y%b%d').upper()}"


def bounds(m: dict) -> tuple:
    """(lowest, highest) whole-degree maximum that settles YES, both inclusive; None is open-ended.
    'greater' than 84 means 85 or more, 'less' than 77 means 76 or less, 'between' 83 and 84 includes both ends."""
    k, lo, hi = m["strike_type"], m.get("floor_strike"), m.get("cap_strike")
    if k == "greater":
        return math.floor(float(lo)) + 1, None
    if k == "less":
        return None, math.ceil(float(hi)) - 1
    if k == "between":
        return math.ceil(float(lo)), math.floor(float(hi))
    raise ValueError(f"unknown strike type {k!r}")


def settles_yes(b: tuple, high: int) -> bool:
    return (b[0] is None or high >= b[0]) and (b[1] is None or high <= b[1])


def is_partition(bs: list) -> bool:
    """True when the brackets cover every whole degree exactly once."""
    s = sorted(bs, key=lambda b: -math.inf if b[0] is None else b[0])
    if not s or s[0][0] is not None or s[-1][1] is not None:
        return False
    return all(a[1] is not None and b[0] == a[1] + 1 for a, b in zip(s, s[1:]))


def source(rules: str) -> str:
    t = rules.lower()
    twc, nws = "weather company" in t or "weather.com" in t, "national weather service" in t or "climatological report" in t
    return "both" if twc and nws else "TWC" if twc else "NWS" if nws else "unknown"
