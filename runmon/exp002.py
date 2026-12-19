"""Experiment 002 runner. See experiments/002/protocol.md.

  python -m runmon.exp002 build --block explore     dataset for 2026-10-20..11-30 (exploration only)
  python -m runmon.exp002 explore                    hypothesis battery on the exploration block (runmon.explore002)
  python -m runmon.exp002 check                      frozen candidates, once, on 2026-12-01..12-18 (access log)
  python -m runmon.exp002 confirm [--dry-run] [--no-download]
                                                     download newly closed games dated >= 2026-12-19 (GET only,
                                                     <= 3 requests/s), rebuild the confirmation dataset and
                                                     evaluate the frozen candidates

Blocks are built separately so that exploration code never holds a December row. Every price number here comes
from historical trade prints and is a scenario under the stated fill and timing assumptions: never a live result.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import subprocess
import sys
from collections import Counter
from multiprocessing import Pool

import numpy as np

from . import feat002 as F
from .backfill import _game_index, _pbp_with_wall, compute_priors, iter_event_dirs, load_raw_game, ticker_date
from .fees import KalshiTakerFee, OrderFeeState
from .possession import close_final, effective_events, reduce_possessions

NS = 1_000_000_000
EXP_DIR = "experiments/002"
ROOT = "data/raw/kalshi"
DERIVED = "data/derived"
BLOCKS = {"explore": ("2026-10-20", "2026-11-30"), "check": ("2026-12-01", "2026-12-18"), "confirm": ("2026-12-19", "2099-12-31")}
TABLE_FIT = ("2026-10-20", "2026-11-08")       # shot-bucket and start-value tables are fitted here only
HOLDS = (300, 600)
ARRIVE_NS = 300_000_000                        # compute 50 ms + outbound 250 ms after the play receipt (+1 s)
PRINT_WINDOW_NS = 3 * NS
DECISION_MAX_AGE_NS = 15 * NS
LABEL_MAX_AGE_NS = 60 * NS
LOT_CENTI = 1000


def dataset_path(block: str) -> str:
    return os.path.join(DERIVED, f"dataset_002_{block}.parquet")


# ----------------------------------------------------------------------------------------------- market helpers
class Tape:
    """Home-market prints split by taker side. A yes-taker print proves a resting YES offer (the ask); a no-taker
    print proves a resting YES bid."""

    def __init__(self, trades: list[tuple]):
        y = [(t, p, q) for t, p, q, s, blk in trades if s == "yes" and not blk]
        n = [(t, p, q) for t, p, q, s, blk in trades if s == "no" and not blk]
        self.k = {}
        for name, rows in (("yes", y), ("no", n)):
            a = np.array(rows, dtype=np.int64).reshape(-1, 3)
            self.k[name] = (a[:, 0], a[:, 1], a[:, 2])

    def view(self, at_ns: int, max_age_ns: int) -> tuple[float, float, float] | None:
        """(mid, ask - bid, age seconds) from the last print on each side at or before at_ns, or None when either
        side is older than max_age. A crossed view (ask <= bid) is returned as is: the caller decides."""
        out = []
        for name in ("yes", "no"):
            t, p, _ = self.k[name]
            i = int(np.searchsorted(t, at_ns, "right")) - 1
            if i < 0 or at_ns - t[i] > max_age_ns:
                return None
            out.append((int(t[i]), int(p[i])))
        (ta, ask), (tb, bid) = out
        return (ask + bid) / 2.0, float(ask - bid), (at_ns - min(ta, tb)) / 1e9

    def two_sided(self, side: str, action: str, at_ns: int) -> tuple[int, int] | None:
        """Conservative print match: the needed kind of print must exist both in [t - 3 s, t) and in [t, t + 3 s];
        the fill is at the WORSE of the two prices for the SMALLER of the two sizes. None = no evidence."""
        kind = "yes" if (side == "home") == (action == "buy") else "no"
        t, p, q = self.k[kind]
        i = int(np.searchsorted(t, at_ns, "left"))
        j = i - 1
        if j < 0 or i >= len(t) or t[j] < at_ns - PRINT_WINDOW_NS or t[i] > at_ns + PRINT_WINDOW_NS:
            return None
        lo, hi = int(min(p[i], p[j])), int(max(p[i], p[j]))
        if side == "home":
            px = hi if action == "buy" else lo
        else:
            px = 10_000 - lo if action == "buy" else 10_000 - hi
        return px, int(min(q[i], q[j]))


def candle_mids(candles: list) -> tuple[np.ndarray, np.ndarray]:
    ts, mids = [], []
    for c in candles or []:
        try:
            b = float((c.get("yes_bid") or {}).get("close_dollars"))
            a = float((c.get("yes_ask") or {}).get("close_dollars"))
        except (TypeError, ValueError):
            continue
        if a <= 0 or b < 0 or a < b:
            continue
        ts.append(int(c["end_period_ts"]))
        mids.append((a + b) / 2 * 10_000)
    o = np.argsort(ts)
    return np.array(ts, dtype=np.int64)[o], np.array(mids)[o]


def candle_at_or_after(ct: np.ndarray, cm: np.ndarray, t_s: float, max_wait_s: int = 120) -> float:
    i = int(np.searchsorted(ct, t_s, "left"))
    if i >= len(ct) or ct[i] - t_s > max_wait_s:
        return math.nan
    return float(cm[i])


# ----------------------------------------------------------------------------------------------- per game
def game_rows(args) -> list[dict]:
    event_dir, pri, tables, roles, opt = args
    raw = load_raw_game(event_dir)
    ev = os.path.basename(event_dir.rstrip("/"))
    if not raw.game_stats or not raw.mapped:
        return []
    plays = _pbp_with_wall(raw)
    rows = []
    pp = pri.get("pre_home_prob")
    pre_logit = math.log(pp / (1 - pp)) if pp is not None and 0 < pp < 1 else None
    for recv_ns, tidx, events, red in F.iter_decisions(plays, opt.get("pbp_delay_s", 1.0)):
        p = red.possessions[tidx]
        row = {"game_id": ev, "date": ticker_date(ev), "recv_ns": recv_ns, "end_play_id": p.end_play_id,
               "end_seq": p.end_seq, "poss_idx": tidx, "a_pre_logit": pre_logit, "x_b2b_diff": pri.get("b2b_diff")}
        row.update(F.decision_features(events, red, tidx, tables, roles))
        rows.append(row)
    if not rows:
        return []
    # ---------------- labels (adjudicated feed; never read by a feature) ----------------
    all_events = effective_events([p for p, _ in plays])
    adj = close_final(reduce_possessions(all_events))
    period_end_wall: dict[int, int] = {}
    for p, w in plays:
        period_end_wall[p["period"]] = max(period_end_wall.get(p["period"], 0), w)
    game_end_ns = max(w for _, w in plays) * NS
    for row in rows:
        after = F.find_after_idx(adj, row["end_play_id"], row["end_seq"])
        row.update(F.fresh_labels(adj, after, row["a_n_begun"], row["a_period"]))
    # ---------------- market (home market prints; scenario tier) ----------------
    res = (raw.home_market or {}).get("result")
    settle = 10_000.0 if res == "yes" else 0.0 if res == "no" else math.nan
    trades = raw.trades()
    tape = Tape(trades) if trades else None
    ct, cm = candle_mids(raw.candles.get(raw.primary_ticker or "", []))
    fee = KalshiTakerFee(grid_micro=int(opt.get("grid_micro", 100)))
    for row in rows:
        t = row["recv_ns"]
        row["yp_result_home"] = settle / 10_000 if not math.isnan(settle) else None
        for k in ("m_mid", "m_spread", "m_age_s", "m_cmid0"):
            row[k] = math.nan
        for h in (30, 60, 120, 300):
            row[f"m_dmid_{h}"] = math.nan
        for h in (120, 300, 600):
            row[f"yp_d{h}"] = math.nan
        row["yp_dq"] = row["yp_settle"] = math.nan
        for h in HOLDS:
            row[f"yc_d{h}"] = math.nan
        row["yc_settle"] = math.nan
        for side in ("home", "away"):
            row[f"e_{side}_px"] = row[f"e_{side}_sz"] = math.nan
            for h in HOLDS:
                row[f"x{h}_{side}_px"] = row[f"x{h}_{side}_sz"] = math.nan
        # candle quotes: first minute close at or after the decision (so never before it)
        c0 = candle_at_or_after(ct, cm, t / NS) if len(ct) else math.nan
        row["m_cmid0"] = c0
        if not math.isnan(c0):
            for h in HOLDS:
                if t + h * NS < game_end_ns:
                    c1 = candle_at_or_after(ct, cm, t / NS + h)
                    row[f"yc_d{h}"] = c1 - c0
            row["yc_settle"] = settle - c0
        if tape is None:
            continue
        v = tape.view(t, DECISION_MAX_AGE_NS)
        if v is not None:
            mid = v[0]
            row["m_mid"], row["m_spread"], row["m_age_s"] = v
            for h in (30, 60, 120, 300):
                v0 = tape.view(t - h * NS, LABEL_MAX_AGE_NS)
                if v0 is not None:
                    row[f"m_dmid_{h}"] = mid - v0[0]
            for h in (120, 300, 600):
                if t + h * NS < game_end_ns:
                    v1 = tape.view(t + h * NS, LABEL_MAX_AGE_NS)
                    if v1 is not None:
                        row[f"yp_d{h}"] = v1[0] - mid
            per = row["a_period"]
            if per is not None and per <= 3 and per in period_end_wall:
                v1 = tape.view((period_end_wall[per] + 2) * NS, LABEL_MAX_AGE_NS)
                if v1 is not None:
                    row["yp_dq"] = v1[0] - mid
            row["yp_settle"] = settle - mid
        ta = t + ARRIVE_NS
        for side in ("home", "away"):
            m = tape.two_sided(side, "buy", ta)
            if m is not None:
                row[f"e_{side}_px"], row[f"e_{side}_sz"] = m
            for h in HOLDS:
                if ta + h * NS < game_end_ns:
                    m = tape.two_sided(side, "sell", ta + h * NS)
                    if m is not None:
                        row[f"x{h}_{side}_px"], row[f"x{h}_{side}_sz"] = m
    return rows


# ----------------------------------------------------------------------------------------------- context across games
def events_of(event_dir: str) -> list[dict]:
    raw = load_raw_game(event_dir)
    if not raw.game_stats or not raw.home_id:
        return []
    return effective_events([p for p, _ in _pbp_with_wall(raw)])


def _totals(d: str):
    raw = load_raw_game(d)
    if not raw.game_stats or not raw.home_id:
        return None
    ev = effective_events([p for p, _ in _pbp_with_wall(raw)])
    return os.path.basename(d), raw.home_id, raw.away_id, F.game_player_totals(ev)


def build_roles(root: str, before_or_on: str, workers: int = 4) -> dict[str, dict]:
    """For every game dated <= before_or_on: each side's creator, placebo and leading scorers from that team's
    games on STRICTLY EARLIER dates. Also the back-to-back difference (home played yesterday minus away)."""
    idx = [g for g in _game_index(root) if g["date"] and g["date"] <= before_or_on and os.path.isdir(g["dir"])]
    with Pool(workers) as pool:
        tot = {r[0]: r for r in pool.map(_totals, [g["dir"] for g in idx], chunksize=8) if r}
    create: dict[str, Counter] = {}
    pts: dict[str, Counter] = {}
    games: Counter = Counter()
    last_played: dict[str, str] = {}
    out: dict[str, dict] = {}
    i = 0
    while i < len(idx):
        j = i
        while j < len(idx) and idx[j]["date"] == idx[i]["date"]:
            j += 1
        day = idx[i:j]
        d0 = dt.date.fromisoformat(day[0]["date"])
        yest = (d0 - dt.timedelta(days=1)).isoformat()
        for g in day:
            r = {}
            for side, tid in (("home", g["home_id"]), ("away", g["away_id"])):
                r[side] = F.roles_from_prior(create.get(tid, Counter()), pts.get(tid, Counter()), games[tid]) if tid else None
            b2b = (1.0 if last_played.get(g["home_id"]) == yest else 0.0) - (1.0 if last_played.get(g["away_id"]) == yest else 0.0)
            out[g["ticker"]] = {"roles": r, "b2b_diff": b2b}
        for g in day:
            t = tot.get(g["ticker"])
            if not t:
                continue
            for side, tid in (("home", t[1]), ("away", t[2])):
                create.setdefault(tid, Counter()).update(t[3][side]["create"])
                pts.setdefault(tid, Counter()).update(t[3][side]["pts"])
                games[tid] += 1
                last_played[tid] = g["date"]
        i = j
    return out


def load_tables(root: str = ROOT, workers: int = 4) -> dict:
    """Frozen bucket tables (experiments/002/tables.json). Fitted once on TABLE_FIT games and then only read."""
    path = os.path.join(EXP_DIR, "tables.json")
    if os.path.exists(path):
        return json.load(open(path))
    dirs = [d for d in iter_event_dirs(root) if TABLE_FIT[0] <= (ticker_date(os.path.basename(d)) or "") <= TABLE_FIT[1]]
    with Pool(workers) as pool:
        evs = [e for e in pool.map(events_of, dirs, chunksize=8) if len(e) >= 300]
    tables = F.fit_tables(evs)
    tables["fitted_on"] = list(TABLE_FIT)
    os.makedirs(EXP_DIR, exist_ok=True)
    json.dump(tables, open(path, "w"), indent=1, sort_keys=True)
    return tables


def build(block: str, root: str = ROOT, workers: int = 4, out: str | None = None):
    import pandas as pd
    from .backfill import build_schedule_table

    lo, hi = BLOCKS[block]
    tables = load_tables(root, workers)
    dirs = [d for d in iter_event_dirs(root) if lo <= (ticker_date(os.path.basename(d)) or "") <= hi]
    if not dirs:
        return None
    last = max(ticker_date(os.path.basename(d)) for d in dirs)
    priors = compute_priors(root)
    ctx = build_roles(root, last, workers)
    jobs = []
    for d in dirs:
        ev = os.path.basename(d)
        pri = dict(priors.get(ev) or {})
        pri["b2b_diff"] = (ctx.get(ev) or {}).get("b2b_diff")
        jobs.append((d, pri, tables, (ctx.get(ev) or {}).get("roles"), {}))
    with Pool(workers) as pool:
        parts = pool.map(game_rows, jobs, chunksize=2)
    df = pd.DataFrame([r for part in parts for r in part])
    cols = ["event_ticker", "eligible_basketball", "eligible_market", "provider"]
    sch = pd.DataFrame(build_schedule_table(root), columns=None)
    sch = sch[cols] if len(sch) else pd.DataFrame(columns=cols)      # a game missing from _schedule.json is not eligible
    df = df.merge(sch, left_on="game_id", right_on="event_ticker", how="left").drop(columns=["event_ticker"])
    df["eligible_basketball"] = df["eligible_basketball"].fillna(False).astype(bool)
    df["eligible_market"] = df["eligible_market"].fillna(False).astype(bool)
    assert df.date.min() >= lo and df.date.max() <= hi
    out = out or dataset_path(block)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    df.to_parquet(out, index=False)
    return df


# ----------------------------------------------------------------------------------------------- trade accounting
_FEE = KalshiTakerFee(grid_micro=100)


def settle_net(px: float, sz: float, win: bool, lot: int = LOT_CENTI) -> tuple[float, float]:
    """(net dollars, filled lots) of buying up to `lot` centi-contracts at px pips and holding to settlement.
    One taker fee leg; no exit spread; the payoff is $1 per contract when the side wins."""
    q = int(min(lot, sz))
    if q <= 0:
        return 0.0, 0.0
    r = _FEE.fill(OrderFeeState(), "buy", int(px), q, 0)
    return (r.cash_change + (10_000 * q if win else 0)) / 1e6, q / lot


def roundtrip_net(px: float, sz: float, xpx: float, xsz: float, lot: int = LOT_CENTI) -> tuple[float | None, float]:
    """(net dollars or None when the exit is unresolved, filled lots). The exit needs print evidence for the whole
    filled quantity; otherwise the attempt is unresolved (never assumed)."""
    q = int(min(lot, sz))
    if q <= 0:
        return 0.0, 0.0
    if xpx is None or math.isnan(xpx) or xsz < q:
        return None, q / lot
    a = _FEE.fill(OrderFeeState(), "buy", int(px), q, 0)
    b = _FEE.fill(OrderFeeState(), "sell", int(xpx), q, 0)
    return (a.cash_change + b.cash_change) / 1e6, q / lot


def fee_cents(price_cents: float) -> float:
    """Taker fee per contract in cents at a price, 10-contract lot, direct-member grid."""
    return _FEE.fill(OrderFeeState(), "buy", int(round(price_cents * 100)), LOT_CENTI, 0).net_fee / 1e6 / 10 * 100


# ----------------------------------------------------------------------------------------------- frozen candidates
def load_cfg() -> tuple[dict, str]:
    import yaml

    raw = open(os.path.join(EXP_DIR, "config.yaml"), "rb").read()
    return yaml.safe_load(raw), hashlib.sha256(raw).hexdigest()[:16]


def main(argv: list[str]) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m runmon.exp002")
    ap.add_argument("cmd", choices=["build", "explore", "check", "confirm"])
    ap.add_argument("--block", default="explore", choices=list(BLOCKS))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-download", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        if a.block != "explore":
            raise SystemExit("only the exploration block is built by hand; `check` and `confirm` build their own")
        df = build("explore", workers=a.workers)
        print(len(df), "rows", df.game_id.nunique(), "games", df.date.min(), df.date.max())
    elif a.cmd == "explore":
        from . import explore002

        explore002.main()
    elif a.cmd == "check":
        from . import eval002

        eval002.check(workers=a.workers)
    else:
        from . import eval002

        eval002.confirm(dry_run=a.dry_run, download=not a.no_download, workers=a.workers)


if __name__ == "__main__":
    main(sys.argv[1:])
