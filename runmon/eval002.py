"""Experiment 002: evaluation of the frozen candidates (experiments/002/config.yaml).

`check()` runs once on 2026-12-01..12-18 (access log; a second run refuses). `confirm()` downloads newly closed
games dated >= 2026-12-19 with scripts/backfill_kalshi.py (GET only, unauthenticated, <= 3 requests/s), rebuilds
the confirmation dataset from every such game on disk and evaluates the same frozen candidates. It gives no
verdict before the minimum sample in config.yaml, and it can never claim a live result: fills come from
historical trade prints (scenario tier).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys

import numpy as np
import pandas as pd

from . import exp002 as X
from . import explore002 as E
from .eval.guards import ExperimentAccessLog

RES_DIR = os.path.join(X.EXP_DIR, "results")


# ----------------------------------------------------------------------------------------------- candidates
def _boot(games: pd.DataFrame, n_boot: int, seed: int, level: float) -> dict:
    """Mean of `value` per eligible game, resampling whole game days. Bounds are one-sided at `level`."""
    days, inv = np.unique(games.day.to_numpy(), return_inverse=True)
    S = np.bincount(inv, weights=games.value.to_numpy(float), minlength=len(days))
    N = np.bincount(inv, minlength=len(days)).astype(float)
    point = float(S.sum() / N.sum()) if N.sum() else float("nan")
    if len(days) < 2:
        return {"point": point, "lo": None, "hi": None, "n_days": int(len(days))}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(days), size=(n_boot, len(days)))
    b = S[idx].sum(axis=1) / N[idx].sum(axis=1)
    lo, hi = np.percentile(b, [100 * (1 - level), 100 * level])
    return {"point": point, "lo": float(lo), "hi": float(hi), "n_days": int(len(days))}


def design_rows(df: pd.DataFrame, cid: str, cfg: dict) -> tuple[pd.DataFrame, np.ndarray]:
    """Qualifying decisions and the side to buy (+1 home, -1 away) for a design candidate."""
    c = cfg["candidates"][cid]
    if cid == "H1":
        m = E.market_rows(df)
        fav = np.where(m.m_mid >= 5000, 1.0, -1.0)
        favp = np.where(m.m_mid >= 5000, m.m_mid, 10_000 - m.m_mid)
        k = (favp >= c["favourite_min_pips"]) & (m.a_period >= c["min_period"]).to_numpy()
        return m[k], fav[k]
    if cid == "H2":
        m = E.burst_onsets(df)
        k = (m.dir * (m.m_mid - 5000) < -(5000 - c["underdog_max_pips"])).to_numpy()
        return m[k], -m.dir.to_numpy()[k]
    raise ValueError(cid)


def eval_design(df: pd.DataFrame, cid: str, cfg: dict, level: float) -> dict:
    b = cfg["bootstrap"]
    games = E.eligible_games(df)
    m, side = design_rows(df, cid, cfg)
    one = E.first_per_game(m.assign(dir=side))
    att = E.simulate(one, one.dir.to_numpy(), "settle")
    per = att.groupby("game_id").net.sum() if len(att) else pd.Series(dtype=float)
    g = games.assign(value=games.game_id.map(per).fillna(0.0))
    r = _boot(g, b["n_boot"], b["seed"], level)
    known = att[att.state == "settled"]
    best_day = g.groupby("day").value.sum().idxmax() if len(g) else None
    wo = _boot(g[g.day != best_day], b["n_boot"], b["seed"], level) if best_day is not None and g.day.nunique() > 2 else None
    return {"candidate": cid, "kind": "design", "metric": cfg["candidates"][cid]["metric"], "hurdle": cfg["candidates"][cid]["hurdle"],
            "point": r["point"], "lo": r["lo"], "hi": r["hi"], "level": level, "games": int(len(g)), "days": r["n_days"],
            "decisions": int(len(m)), "attempts": int(len(att)), "filled": int(len(known)),
            "full_lot_fills": float(round(known.lots.sum(), 2)) if len(known) else 0.0,
            "entry_unknown": int((att.state == "entry_unknown").sum()) if len(att) else 0, "unresolved": 0,
            "wins": int((known.net > 0).sum()) if len(known) else 0,
            "net_per_filled_attempt": float(known.net.mean()) if len(known) else None,
            "mean_entry_cents": float(known.px.mean() / 100) if len(known) else None,
            "total_net": float(g.value.sum()), "without_best_day": wo}


def eval_forecast(train: pd.DataFrame, test: pd.DataFrame, cfg: dict, level: float) -> dict:
    c = cfg["candidates"]["H3"]
    b = cfg["bootstrap"]
    y = c["target"]

    def rows(d):
        d = d[d.eligible_basketball & (d.a_n_poss >= cfg["decision"]["min_confirmed_possessions"])]
        return d[np.isfinite(d[y].to_numpy(float))]

    tr, te = rows(train), rows(test)
    if len(te) < 50:
        return {"candidate": "H3", "kind": "forecast", "metric": c["metric"], "hurdle": c["hurdle"], "point": None, "lo": None, "hi": None,
                "level": level, "games": int(te.game_id.nunique()), "days": int(te.day.nunique()), "decisions": int(len(te))}
    assert tr.day.max() < te.day.min() and not set(tr.game_id) & set(te.game_id)
    ytr, yte = tr[y].to_numpy(float), te[y].to_numpy(float)
    Xc, mu, sd = E._design(tr, c["context"])
    bc = E._ridge(Xc, ytr, c["ridge_alpha"])
    Xf, mu2, sd2 = E._design(tr, c["context"] + c["add"])
    bf = E._ridge(Xf, ytr, c["ridge_alpha"])
    e0 = (yte - E._design(te, c["context"], mu, sd)[0] @ bc) ** 2
    e1 = (yte - E._design(te, c["context"] + c["add"], mu2, sd2)[0] @ bf) ** 2
    days, inv = np.unique(te.day.to_numpy(), return_inverse=True)
    G = np.bincount(inv, weights=e0 - e1, minlength=len(days))
    B = np.bincount(inv, weights=e0, minlength=len(days))
    rng = np.random.default_rng(b["seed"])
    idx = rng.integers(0, len(days), size=(b["n_boot"], len(days)))
    boot = G[idx].sum(axis=1) / B[idx].sum(axis=1)
    lo, hi = np.percentile(boot, [100 * (1 - level), 100 * level])
    return {"candidate": "H3", "kind": "forecast", "metric": c["metric"], "hurdle": c["hurdle"], "point": float(G.sum() / B.sum()),
            "lo": float(lo), "hi": float(hi), "level": level, "games": int(te.game_id.nunique()), "days": int(len(days)),
            "decisions": int(len(te)), "train_rows": int(len(tr)), "train_games": int(tr.game_id.nunique()),
            "mse_context": float(e0.mean()), "mse_with_start_source": float(e1.mean()),
            "coefficients_per_sd": {k: float(v) for k, v in zip(c["add"], bf[-len(c["add"]):])}}


def evaluate(train: pd.DataFrame, test: pd.DataFrame, cfg: dict, level: float) -> list[dict]:
    return [eval_design(test, "H1", cfg, level), eval_design(test, "H2", cfg, level), eval_forecast(train, test, cfg, level)]


def check_word(r: dict) -> str:
    if r["point"] is None:
        return "fails check"
    ok = r["point"] >= r["hurdle"]
    if r["kind"] == "forecast":
        ok = ok and r["lo"] is not None and r["lo"] > 0
    return "survives check" if ok else "fails check"


def confirm_word(r: dict, n_days: int, n_games: int, mins: dict) -> tuple[str, list[str]]:
    short = []
    if n_days < mins["game_days"]:
        short.append(f"game days {n_days} < {mins['game_days']}")
    if n_games < mins["eligible_games"]:
        short.append(f"eligible games {n_games} < {mins['eligible_games']}")
    if r["kind"] == "design" and r.get("filled", 0) < mins["filled_attempts"]:
        short.append(f"filled attempts {r.get('filled', 0)} < {mins['filled_attempts']}")
    if short:
        return "no verdict yet (minimum sample not met)", short
    if r["point"] is None:
        return "inconclusive", ["no estimate"]
    if r["point"] >= r["hurdle"] and r["lo"] is not None and r["lo"] > 0:
        return "supported (print scenario, not a live or paper-book result)", []
    if r["point"] <= 0 or (r["hi"] is not None and r["hi"] < r["hurdle"]):
        return "unsupported", []
    return "inconclusive", []


def _print(rows: list[dict], words: list[str]) -> None:
    for r, w in zip(rows, words):
        if r["point"] is None:
            print(f"  {r['candidate']}: no estimate ({r.get('decisions', 0)} decisions) -> {w}")
            continue
        extra = (f" attempts={r['attempts']} filled={r['filled']} full-lot={r['full_lot_fills']} entry-unknown={r['entry_unknown']} "
                 f"wins={r['wins']} per-fill={r['net_per_filled_attempt']}") if r["kind"] == "design" else f" rows={r['decisions']}"
        lo = "n/a" if r["lo"] is None else f"{r['lo']:+.4f}"
        hi = "n/a" if r["hi"] is None else f"{r['hi']:+.4f}"
        print(f"  {r['candidate']}: {r['point']:+.4f} [{lo}, {hi}] hurdle {r['hurdle']} games={r['games']} days={r['days']}{extra} -> {w}")


# ----------------------------------------------------------------------------------------------- check
def _train_block() -> pd.DataFrame:
    p = X.dataset_path("explore")
    if not os.path.exists(p):
        X.build("explore")
    return E.load()


def check(workers: int = 4) -> dict:
    cfg, h = X.load_cfg()
    cid = cfg["ids"]["check"]
    log = ExperimentAccessLog(os.path.join(X.EXP_DIR, "access_log.jsonl"))
    log.require_first_access(cid, h)
    log.record(cid, h, "check block 2026-12-01..12-18, frozen candidates")
    df = X.build("check", workers=workers)
    lo, hi = cfg["blocks"]["check"]
    assert df.date.min() >= lo and df.date.max() <= hi
    test = E.derive(df)
    rows = evaluate(_train_block(), test, cfg, cfg["bootstrap"]["check_level"])
    words = [check_word(r) for r in rows]
    out = {"experiment": cid, "config_hash": h, "block": [lo, hi], "games": int(test.game_id.nunique()),
           "eligible_market_games": int(test[test.eligible_market].game_id.nunique()), "days": int(test.day.nunique()),
           "note": "This block was already used by 001a and 001r for other comparisons: a check, not a pristine test. Print-based scenario.",
           "results": [dict(r, verdict=w) for r, w in zip(rows, words)]}
    os.makedirs(RES_DIR, exist_ok=True)
    json.dump(out, open(os.path.join(RES_DIR, "check.json"), "w"), indent=1, default=float)
    print(f"002 check, {lo}..{hi}: {out['games']} games, {out['eligible_market_games']} market-eligible, {out['days']} days")
    _print(rows, words)
    return out


# ----------------------------------------------------------------------------------------------- confirm
def closed_confirmation_games(since: str, rate: float = 2.0) -> list[dict] | None:
    """Closed NBA regular-season games starting on or after `since` according to the exchange (one read-only
    paginated GET of /milestones). None when the exchange cannot be reached."""
    from .adapters.kalshi_rest import KalshiRest

    try:
        k = KalshiRest(per_second=rate)
        ms = [m for m in k.paginate("/milestones", "milestones", limit=500, type="basketball_game", minimum_start_date=since)
              if (m.get("details") or {}).get("league") == "NBA" and m["details"].get("season_type") == "REG"]
    except Exception as e:      # network refused, timeout, rate limit
        print("  could not reach the exchange:", type(e).__name__, str(e)[:120])
        return None
    from .backfill import ticker_date

    # a game is dated by its ticker (US Eastern game date): an evening game of the day before starts after 00:00 UTC
    day = since[:10]
    return [m for m in ms if m["details"].get("status") == "closed"
            and (ticker_date(m["details"].get("main_game_event_ticker") or "") or "") >= day]


def local_confirmation_dirs(root: str, start: str) -> list[str]:
    from .backfill import iter_event_dirs, ticker_date

    return [d for d in iter_event_dirs(root) if (ticker_date(os.path.basename(d)) or "") >= start]


def confirm(dry_run: bool = False, download: bool = True, workers: int = 4, root: str = X.ROOT,
            train: pd.DataFrame | None = None, out_path: str | None = None) -> dict:
    """`train` and `out_path` exist for tests (a temporary root); the command line never sets them."""
    cfg, h = X.load_cfg()
    start = cfg["blocks"]["confirm_from"]
    dl = cfg["download"]
    rate = float(dl["args"][dl["args"].index("--rate") + 1])
    assert rate <= 3.0, "total request rate must stay at or below 3 per second"
    cmd = [sys.executable, dl["script"], "--root", root] + list(dl["args"])
    print(f"002 confirm: games dated >= {start}. Read-only: GET requests only, no key, no order path.")
    closed = None
    if download or dry_run:
        closed = closed_confirmation_games(start + "T00:00:00Z", rate=min(rate, 2.0))
        if closed is not None:
            print(f"  exchange lists {len(closed)} closed regular-season game(s) dated {start} or later")
    if dry_run:
        print("  dry run: would run:", " ".join(cmd))
        print("  (the script skips files already on disk; with the default --since it re-lists the season and fetches only new games)")
    elif download and (closed is None or closed):
        subprocess.run(cmd, check=True)
    dirs = local_confirmation_dirs(root, start)
    mins = cfg["minimum_sample_confirm"]
    out = {"experiment": cfg["ids"]["confirm"], "config_hash": h, "time": dt.datetime.now(dt.timezone.utc).isoformat(), "from": start,
           "closed_on_exchange": None if closed is None else len(closed), "local_games": len(dirs), "dry_run": bool(dry_run),
           "minimum_sample": mins}
    if not dirs:
        print(f"  no confirmation game on disk yet. Nothing evaluated. Minimum sample before any verdict: {mins}")
        out.update(games=0, days=0, results=[], verdicts="no verdict yet (minimum sample not met)")
        if not dry_run:
            _log_confirm(out)
        return out
    df = X.build("confirm", root=root, workers=workers, out=out_path)
    if df is None or not len(df):
        print("  the games on disk produced no decision rows. Nothing evaluated.")
        out.update(games=0, days=0, results=[], verdicts="no verdict yet (minimum sample not met)")
        return out
    assert df.date.min() >= start, "a confirmation row is dated before the confirmation start"
    test = E.derive(df)
    level = cfg["bootstrap"]["confirm_level"]
    rows = evaluate(_train_block() if train is None else train, test, cfg, level)
    n_days = int(test[test.eligible_market].day.nunique())
    n_games = int(test[test.eligible_market].game_id.nunique())
    verdicts = [confirm_word(r, n_days, n_games, mins) for r in rows]
    log = ExperimentAccessLog(os.path.join(X.EXP_DIR, "access_log.jsonl"))
    met = all(not v[1] for v in verdicts)
    first_verdict_run = met and log.sealed_accesses(cfg["ids"]["confirm"]) == 0
    words = [v[0] if (first_verdict_run or v[1]) else v[0] + " [follow-up run: the verdict was taken at the first run that met the minimum sample]"
             for v in verdicts]
    if met and first_verdict_run and not dry_run:
        log.record(cfg["ids"]["confirm"], h, f"confirmation verdict run: {n_games} eligible games, {n_days} days")
    out.update(games=n_games, days=n_days, all_games=int(test.game_id.nunique()), first_date=str(test.date.min()), last_date=str(test.date.max()),
               results=[dict(r, verdict=w, shortfalls=v[1]) for r, w, v in zip(rows, words, verdicts)])
    print(f"  confirmation set: {n_games} market-eligible games on {n_days} game days ({test.date.min()}..{test.date.max()}); "
          f"bounds are one-sided at {level:.4f} (three candidates)")
    _print(rows, words)
    for r, v in zip(rows, verdicts):
        if v[1]:
            print(f"    {r['candidate']} still needs: " + "; ".join(v[1]))
    print("  Print-based scenario. Not a live result and not a paper-book result.")
    if not dry_run:
        os.makedirs(RES_DIR, exist_ok=True)
        json.dump(out, open(os.path.join(RES_DIR, "confirm_latest.json"), "w"), indent=1, default=float)
        _log_confirm(out)
    return out


def _log_confirm(out: dict) -> None:
    os.makedirs(RES_DIR, exist_ok=True)
    with open(os.path.join(RES_DIR, "confirm_runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(out, default=float, sort_keys=True) + "\n")
