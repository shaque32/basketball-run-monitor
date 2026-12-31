"""National Weather Service daily climate reports (observed highs), via the Iowa Environmental Mesonet, one date per request."""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import urllib.request

ROOT = "data/raw/weather/cli"
URL = "https://mesonet.agron.iastate.edu/geojson/cli.py?dt={}"
_last = [0.0]


def fetch(day: dt.date, stations, sealed_from: dt.date, root: str = ROOT) -> dict:
    """{station: {'high', 'product'}} for one climate day, cached. Refuses any date from `sealed_from` on."""
    if day >= sealed_from:
        raise PermissionError(f"{day} is sealed (from {sealed_from})")
    p = os.path.join(root, f"{day}.json")
    if os.path.exists(p):
        return json.load(open(p))
    os.makedirs(root, exist_ok=True)
    for attempt in range(6):
        time.sleep(max(0.0, _last[0] + 1.0 - time.monotonic()))
        _last[0] = time.monotonic()
        try:
            with urllib.request.urlopen(URL.format(day), timeout=60) as r:
                d = json.load(r)
            break
        except (OSError, json.JSONDecodeError):
            time.sleep(2 ** attempt)
    else:
        raise RuntimeError(f"no climate reports for {day}")
    out = {}
    for f in d["features"]:
        q = f["properties"]
        if q.get("station") in stations and q.get("valid") == str(day) and isinstance(q.get("high"), (int, float)):
            out[q["station"]] = {"high": int(q["high"]), "product": q.get("product"), "high_time": q.get("high_time")}
    json.dump(out, open(p, "w"))
    return out
