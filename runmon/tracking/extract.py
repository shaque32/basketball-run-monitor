"""Stage 0: one raw SportVU game archive -> one compact npz of de-duplicated moments.

The archives are untrusted community copies. Each is extracted into its own fresh directory, the single JSON
member is parsed with the json module only, and the directory is deleted. Nothing in an archive is executed.

  python -I -m runmon.tracking.extract --src DIR_WITH_7Z --out data/derived/exp004/frames --workers 3

Output arrays per game (frames sorted by period then wall time, one row per unique (period, wall ms)):
  q int8, t_ms int64, gc float32 (game clock, s left in period), sc float32 (shot clock, nan if absent),
  ball float32 [N,3] (x, y, z in feet; nan if the frame has no ball), pid int32 [N,10] (home five first),
  xy float32 [N,10,2]; ev_id, ev_q, ev_gc_hi, ev_gc_lo, ev_n (one row per tracking event with moments);
  roster_pid, roster_team, roster_name; meta json string (gameid, date, home/away ids and abbreviations).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from multiprocessing import Pool

import numpy as np


def _safe_member(names: list[str]) -> str:
    js = [n for n in names if n.endswith(".json")]
    if len(names) != 1 or len(js) != 1:
        raise ValueError(f"unexpected archive members: {names[:5]}")
    n = js[0]
    if os.path.basename(n) != n or n.startswith(".") or "\\" in n:
        raise ValueError(f"unsafe member name: {n!r}")
    return n


def compact_game(d: dict) -> dict:
    """Parsed game JSON -> dict of arrays (see module docstring). Pure function, used by tests."""
    events = d["events"]
    if not events:
        raise ValueError("no events")
    home, vis = events[0]["home"], events[0]["visitor"]
    hid, vid = int(home["teamid"]), int(vis["teamid"])
    roster = {}
    for e in events:
        for side, tid in ((e["home"], hid), (e["visitor"], vid)):
            for p in side["players"]:
                roster[int(p["playerid"])] = (tid, f"{p['firstname']} {p['lastname']}".strip())
    seen = set()
    q, t, gc, sc, ball, rows = [], [], [], [], [], []
    ev = []
    for e in events:
        ms = e["moments"]
        if not ms:
            continue
        gcs = [m[2] for m in ms if m[2] is not None]
        if gcs:
            ev.append((int(e["eventId"]), int(ms[0][0]), max(gcs), min(gcs), len(ms)))
        for m in ms:
            key = (m[0], m[1])
            if key in seen:
                continue
            seen.add(key)
            pl = m[5]
            if m[2] is None or len(pl) < 10:
                continue
            if pl[0][0] == -1:
                b = pl[0][2:5]
                pp = pl[1:]
            else:
                b = (np.nan, np.nan, np.nan)
                pp = pl
            if len(pp) != 10:
                continue
            hp = [p for p in pp if p[0] == hid]
            vp = [p for p in pp if p[0] == vid]
            if len(hp) != 5 or len(vp) != 5:
                continue
            q.append(m[0]); t.append(m[1]); gc.append(m[2]); sc.append(np.nan if m[3] is None else m[3])
            ball.append(b)
            rows.append([(p[1], p[2], p[3]) for p in hp + vp])
    if not rows:
        raise ValueError("no usable moments")
    q = np.asarray(q, np.int8); t = np.asarray(t, np.int64)
    order = np.lexsort((t, q))
    R = np.asarray(rows, np.float64)[order]
    pids = sorted(roster)
    meta = dict(gameid=str(d["gameid"]), date=str(d["gamedate"]), home_id=hid, away_id=vid,
                home=home["abbreviation"], away=vis["abbreviation"])
    eva = np.asarray(ev, np.float64).reshape(-1, 5)
    return dict(q=q[order], t_ms=t[order], gc=np.asarray(gc, np.float32)[order], sc=np.asarray(sc, np.float32)[order],
                ball=np.asarray(ball, np.float32)[order], pid=R[:, :, 0].astype(np.int32),
                xy=R[:, :, 1:3].astype(np.float32),
                ev_id=eva[:, 0].astype(np.int32), ev_q=eva[:, 1].astype(np.int8), ev_gc_hi=eva[:, 2].astype(np.float32),
                ev_gc_lo=eva[:, 3].astype(np.float32), ev_n=eva[:, 4].astype(np.int32),
                roster_pid=np.asarray(pids, np.int32), roster_team=np.asarray([roster[p][0] for p in pids], np.int64),
                roster_name=np.asarray([roster[p][1] for p in pids]), meta=np.asarray(json.dumps(meta)))


def extract_one(args) -> tuple[str, str]:
    src, out_dir = args
    import py7zr
    tmp = tempfile.mkdtemp(prefix="sportvu_")
    try:
        with py7zr.SevenZipFile(src) as z:
            name = _safe_member(z.getnames())
            z.extract(path=tmp, targets=[name])
        with open(os.path.join(tmp, name), encoding="utf-8") as f:
            d = json.load(f)
        g = compact_game(d)
        gid = json.loads(str(g["meta"]))["gameid"]
        if not gid.isdigit():
            raise ValueError("bad game id")
        np.savez_compressed(os.path.join(out_dir, gid + ".npz"), **g)
        return os.path.basename(src), "ok " + gid
    except Exception as ex:  # one bad archive must not stop the run
        return os.path.basename(src), f"error {type(ex).__name__}: {ex}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    log = os.path.join(a.out, "_extract_log.jsonl")
    done = set()
    if os.path.exists(log):
        with open(log) as f:
            done = {json.loads(line)["src"] for line in f if line.strip()}
    files = sorted(f for f in os.listdir(a.src) if f.endswith(".7z") and f not in done)
    if a.limit:
        files = files[:a.limit]
    with Pool(a.workers) as pool, open(log, "a") as lf:
        for src, status in pool.imap_unordered(extract_one, [(os.path.join(a.src, f), a.out) for f in files]):
            lf.write(json.dumps({"src": src, "status": status}) + "\n"); lf.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
