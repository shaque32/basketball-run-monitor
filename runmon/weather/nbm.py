"""National Blend of Models text bulletins from the public NOAA archive.

Availability is the S3 LastModified time of the file, never the nominal issue time. A file is streamed once, only the
wanted stations are kept (data/raw/weather/nbm/<date>_<HH>_<product>.json) and the rest is thrown away.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import re
import time
import urllib.error
import urllib.request

BASE = "https://noaa-nbm-grib2-pds.s3.amazonaws.com"
ROOT = "data/raw/weather/nbm"
UTC = dt.timezone.utc
STATIONS = ("KNYC", "KLGA", "KJFK", "KMDW", "KORD", "KMIA", "KAUS", "KATT", "KDEN", "KLAX", "KCQT", "KPHL")
_HEAD = re.compile(r"^\s*(\S+)\s+NBM V(\S+) (NB[A-Z]) GUIDANCE\s+(\d+)/(\d+)/(\d{4})\s+(\d{2})(\d{2}) UTC")
PCT = {"TXNP1": 10, "TXNP2": 25, "TXNP5": 50, "TXNP7": 75, "TXNP9": 90, "TXNMN": "mean", "TXNSD": "sd"}


def blocks(text: str, stations=None) -> dict:
    """{station: [lines]} of a bulletin, header line included."""
    out, cur = {}, None
    for ln in text.splitlines():
        if " NBM V" in ln:
            m = _HEAD.match(ln)
            cur = m.group(1) if m else None
            if cur is not None and (stations is None or cur in stations):
                out[cur] = [ln]
            else:
                cur = None
        elif cur is not None and ln.strip():
            out[cur].append(ln.rstrip("\n"))
    return out


def issue_time(head: str) -> dt.datetime:
    m = _HEAD.match(head)
    mo, d, y, hh, mm = (int(m.group(i)) for i in (4, 5, 6, 7, 8))
    return dt.datetime(y, mo, d, hh, mm, tzinfo=UTC)


def parse_nbp(lines: list) -> dict:
    """{valid time (UTC): {10,25,50,75,90,'mean','sd'}} for every 12-hour maximum or minimum in the bulletin.
    Values ending at 00 UTC are daytime maxima (US), at 12 UTC overnight minima. Valid times come from the FHR row, and are
    checked against the UTC row."""
    t0 = issue_time(lines[0])
    row = {ln[:6].strip(): [int(x) for x in re.findall(r"-?\d+", ln[6:].replace("|", " "))] for ln in lines[1:] if ln[:6].strip()}
    fhr, utc = row["FHR"], row["UTC"]
    out = {}
    for i, (h, u) in enumerate(zip(fhr, utc)):
        v = t0 + dt.timedelta(hours=h)
        if v.hour != u:
            raise ValueError(f"FHR and UTC rows disagree in {lines[0].strip()}")
        d = {}
        for k, name in PCT.items():
            if k not in row or len(row[k]) != len(fhr):
                raise ValueError(f"row {k} incomplete in {lines[0].strip()}")
            d[name] = row[k][i]
        out[v] = d
    return out


def parse_hourly(lines: list, name: str = "TMP") -> dict:
    """{valid time: value} of one row of an hourly bulletin. Columns are 3 wide and may touch (e.g. '101101')."""
    t0 = issue_time(lines[0])
    get = lambda k: next(ln for ln in lines[1:] if ln[:5].strip() == k)
    f = lambda ln: [ln[i:i + 3].strip() for i in range(5, len(ln), 3) if ln[i:i + 3].strip()]
    utc, val = f(get("UTC")), f(get(name))
    if len(utc) != len(val):
        raise ValueError(f"{name} and UTC lengths differ in {lines[0].strip()}")
    out, t = {}, t0
    for u, x in zip(utc, val):
        t += dt.timedelta(hours=1)
        if t.hour != int(u):
            raise ValueError(f"hourly times not consecutive in {lines[0].strip()}")
        out[t] = int(x)
    return out


def day_max(nbp: dict, day: dt.date) -> dict | None:
    """Percentiles of the maximum of local calendar date `day` (the period ending 00 UTC the next day)."""
    return nbp.get(dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), UTC))


def url(day: dt.date, hh: int, product: str) -> str:
    return f"{BASE}/blend.{day:%Y%m%d}/{hh:02d}/text/blend_{product}.t{hh:02d}z"


def fetch(day: dt.date, hh: int, product: str, root: str = ROOT, stations=STATIONS) -> dict:
    """Cached {'available': iso, 'blocks': {station: lines}}; 'missing': True when the archive has no such file."""
    p = os.path.join(root, f"{day:%Y%m%d}_{hh:02d}_{product}.json")
    if os.path.exists(p):
        return json.load(open(p))
    os.makedirs(root, exist_ok=True)
    for attempt in range(6):
        try:
            with urllib.request.urlopen(url(day, hh, product), timeout=120) as r:
                lm = email.utils.parsedate_to_datetime(r.headers["Last-Modified"])
                n, want = 0, int(r.headers["Content-Length"])
                parts = []
                while chunk := r.read(1 << 20):
                    n += len(chunk)
                    parts.append(chunk)
            if n != want:
                raise ConnectionError(f"short read {n} of {want}")
            rec = {"available": lm.isoformat(), "bytes": n, "blocks": blocks(b"".join(parts).decode("latin-1"), stations)}
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                rec = {"missing": True}
                break
            time.sleep(2 ** attempt)
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(2 ** attempt)
    else:
        raise RuntimeError(f"cannot fetch {url(day, hh, product)}")
    json.dump(rec, open(p + ".tmp", "w"))
    os.replace(p + ".tmp", p)
    return rec


class NotYetPublished(RuntimeError):
    """The file was not public at the decision time."""


def usable(rec: dict, decision: dt.datetime) -> dict:
    """The station blocks, only if the file was public strictly before the decision."""
    if rec.get("missing"):
        raise NotYetPublished("file missing from the archive")
    if dt.datetime.fromisoformat(rec["available"]) >= decision:
        raise NotYetPublished(f"file public at {rec['available']}, decision {decision.isoformat()}")
    return rec["blocks"]
