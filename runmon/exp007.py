"""Experiment 007: relative mispricing between Kalshi NBA markets and against Polymarket. Paper research only.

  python -m runmon.exp007 fetch pm          Polymarket winner prints, explore block
  python -m runmon.exp007 fetch kalshi      Kalshi ladders (and winner prints the shared download lacks), explore block
  python -m runmon.exp007 explore [f1|f2|f3]   the looks of exploration_log.md, results/*.json
  python -m runmon.exp007 freeze            checks that protocol and config are committed; prints the config hash
  python -m runmon.exp007 confirm           one run of the frozen candidates on games from 2026-12-19 (access log)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import hashlib
import json
import math
import os
import subprocess

import numpy as np

from runmon.eval.bootstrap import day_block_bootstrap
from runmon.eval.guards import ExperimentAccessLog
from runmon.xmkt import detect as D
from runmon.xmkt import ladders as LD
from runmon.xmkt import leadlag as L
from runmon.xmkt import polymarket as pm

ROOT_K = "data/raw/kalshi"
ROOT_X = "data/raw/kalshi_x"
ROOT_PM = "data/raw/polymarket"
EXP = "experiments/007"
EXPLORE = ("2026-10-20", "2026-12-18")
CONFIRM_FROM = "2026-12-19"
EXCLUDED = ("26DEC30HOUGSW", "26DEC30PHIPHX")
LAGS = list(range(-10, 11))


def iso_ts(s: str) -> int:
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def iso_tsf(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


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
            out.append({"ev": ev, "start": iso_ts(m["start_date"]), "start_iso": m["start_date"], "home_id": d["home_team_id"], "away_id": d["away_team_id"],
                        "status": d.get("status"), **pm.parse_event_ticker(ev)})
    return sorted(out, key=lambda g: (g["start"], g["ev"]))


def spread_order(games: list[dict]) -> list[dict]:
    """Every third game first, then the rest, so an interrupted download still covers all dates."""
    return [g for k in range(3) for g in games[k::3]]


# ------------------------------------------------------------------------------------------------ fetch
CUTOFF = "2026-11-25"     # Kalshi's historical cutoff on 2026-12-31 (/historical/cutoff): older games cost 4x the requests


def ladder_sample(games: list[dict]) -> list[dict]:
    """Every game after the cutoff, then every third older game by start time, then the other older games if time allows."""
    new, old = [g for g in games if g["date"] >= CUTOFF], [g for g in games if g["date"] < CUTOFF]
    return spread_order(new) + spread_order(old)


def _fetch(block: str, root: str, one, counters, order=spread_order) -> None:
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, f"_status_{block}.json")
    st = json.load(open(path)) if os.path.exists(path) else {}
    for i, g in enumerate(order([g for g in schedule(block) if g["status"] == "closed"])):
        if st.get(g["ev"]) == "ok":
            continue
        try:
            st[g["ev"]] = one(g).replace("cached", "ok")
        except Exception as e:
            st[g["ev"]] = f"error:{type(e).__name__}:{e}"
        json.dump(st, open(path, "w"), indent=0)
        if st[g["ev"]] != "ok" or i % 10 == 0:
            print(i, g["ev"], st[g["ev"]], counters(), flush=True)
    print("done", len(st), sum(v == "ok" for v in st.values()), counters(), flush=True)


def fetch_pm(block: str) -> None:
    c = pm.PolymarketPublic(per_second=2.0)
    _fetch(block, ROOT_PM, lambda g: pm.fetch_game(c, g["ev"], g["start"], ROOT_PM), lambda: f"req={c.n_requests} 429={c.n_429}")


def backfill_running() -> bool:
    return subprocess.run(["pgrep", "-f", "scripts/backfill_kalshi"], capture_output=True).returncode == 0


def fetch_kalshi(block: str) -> None:
    if backfill_running():
        raise SystemExit("the shared Kalshi download is still running: it needs the whole request allowance")
    k = LD.PatientRest(per_second=1.8)

    def one(g):
        p = load_pm(g["ev"])
        q = p and L.side_mid(p[0], np.array([float(g["start"])]))[0]
        return LD.fetch_game(k, g, 0.5 if q is None or not np.isfinite(q) else float(q), ROOT_X, ROOT_K)
    _fetch(block, ROOT_X, one, lambda: f"req={k.n_requests} 429={k.n_429}", ladder_sample)


# ------------------------------------------------------------------------------------------------ load
def load_pm(ev: str):
    """(home-team prints, event record) or None. outcome_index 1 is the home team (away is listed first on both venues)."""
    p = os.path.join(ROOT_PM, ev, "pm_trades.csv")
    if not os.path.exists(p):
        return None
    a = np.array([(float(t), 1.0 if s == "BUY" else -1.0, float(o), float(x), float(z)) for t, s, o, x, z in list(csv.reader(open(p)))[1:]])
    if not len(a):
        return None
    home = a[:, 2] == 1
    return L.Prints(a[:, 0], np.where(home, a[:, 3], 1 - a[:, 3]), np.where(home, a[:, 1], -a[:, 1]), a[:, 4]), \
        json.load(open(os.path.join(ROOT_PM, ev, "pm_event.json")))


def load_trades(ev: str):
    """Kalshi home-market prints, sorted; side +1 = the taker bought YES (home)."""
    for root in (ROOT_K, ROOT_X):
        for p in glob.glob(os.path.join(root, ev, "trades_*.csv")):
            r = [(iso_tsf(t), float(y), 1.0 if s == "yes" else -1.0, float(q)) for t, y, q, s, _ in list(csv.reader(open(p)))[1:]]
            if r:
                a = np.array(r)
                a = a[np.argsort(a[:, 0], kind="stable")]
                return L.Prints(a[:, 0], a[:, 1], a[:, 2], a[:, 3])
    return None


def play_window(ev: str) -> tuple[float, float] | None:
    """Wall clock of the first and last play."""
    p = os.path.join(ROOT_K, ev, "game_stats.json")
    if not os.path.exists(p):
        return None
    w = [e["wall_clock"] for x in (json.load(open(p)).get("pbp") or {}).get("periods") or [] for e in x.get("events") or []
         if e.get("wall_clock") and e.get("event_type")]
    return (float(min(w)), float(max(w))) if len(w) > 50 else None


def home_won(g: dict) -> float:
    """1/0 from the settled home market (own market list first, shared event file second); nan if unknown."""
    ms = []
    p = os.path.join(ROOT_X, g["ev"], "markets.json")
    if os.path.exists(p):
        ms = json.load(open(p))["markets"]["winner"]
    if not ms:
        e = json.load(open(os.path.join(ROOT_K, g["ev"], "event.json")))
        ms = (e.get("event") or {}).get("markets") or e.get("markets") or []
    for m in ms:
        if (m.get("custom_strike") or {}).get("basketball_team") == g["home_id"] and m.get("result") in ("yes", "no"):
            return float(m["result"] == "yes")
    return math.nan


def load_game(g: dict) -> D.Game | None:
    d = os.path.join(ROOT_X, g["ev"])
    w = play_window(g["ev"])
    if not os.path.exists(os.path.join(d, "candles.json")) or w is None:
        return None
    mk, cd = json.load(open(os.path.join(d, "markets.json"))), json.load(open(os.path.join(d, "candles.json")))
    lo, hi = mk["window"]
    lo = lo // 60 * 60 + 60
    out = D.Game(g["ev"], g["date"], np.arange(lo, hi + 1, 60), w[0])
    for kind, ms in mk["markets"].items():
        for m in ms:
            if not cd.get(m["ticker"]):
                continue
            q = D.quote_arrays(cd[m["ticker"]], out.minutes, last_ts=iso_ts(m["close_time"]))
            team = "" if kind == "total" else "home" if (m.get("custom_strike") or {}).get("basketball_team") == g["home_id"] else "away"
            won = {"yes": 1.0, "no": 0.0}.get(m.get("result"), math.nan)
            out.contracts.append(D.to_axis(m["ticker"], kind, team, 0.0 if kind == "winner" else float(m["floor_strike"]), q, won))
    return out


# ------------------------------------------------------------------------------------------------ explore
def boot(vals: dict, days: dict, n_boot: int = 10000) -> dict:
    """Mean dollars per game with day-block bounds; vals {ev: dollars}, every eligible game included (0 if no trade)."""
    evs = sorted(vals)
    r = day_block_bootstrap({"day": [days[e] for e in evs], "game_id": evs, "value": [vals[e] for e in evs]}, n_boot=n_boot, seed=7)
    return {"mean_per_game": r["point"], "lo975": r["lo_one_sided_975"], "hi975": r["hi_one_sided_975"], "games": r["n_games"], "days": r["n_days"]}


def save(name: str, obj) -> None:
    os.makedirs(f"{EXP}/results", exist_ok=True)
    json.dump(obj, open(f"{EXP}/results/{name}.json", "w"), indent=1, default=float)


def run_f1(block="explore") -> dict:
    rows, near, games, ladders, mins = [], [], [], set(), 0
    for g in schedule(block):
        x = load_game(g)
        if x is None:
            continue
        games.append(g)
        mins += int(sum(np.isfinite(c.bid) | np.isfinite(c.ask) for c in x.contracts).astype(bool).sum())
        ladders |= {(g["ev"], c.kind) for c in x.contracts if c.kind != "winner"}
        rows += D.hard_arbs(x, before_fees=True)
    days = {g["ev"]: g["date"] for g in games}
    ep_close = D.episodes(rows, field_="net_close")
    ep = D.episodes(rows)
    ep_gross = D.episodes(rows, field_="gross")
    out = {"games": len(games), "game_days": len(set(days.values())), "game_ladders": len(ladders), "minutes": mins, "rules": {}}
    rules = ["a_spread", "a_total", "b", "c", "d"]
    for r in rules + ["all"]:
        e = [z for z in ep if r in ("all", z["rule"])]
        c = [z for z in ep_close if r in ("all", z["rule"])]
        v = {k: 0.0 for k in days}
        for z in e:
            v[z["ev"]] += 10 * z["net_exec"]
        out["rules"][r] = {"episodes_at_one_close": len(c), "persistent_episodes": len(e),
                           "net_cents_at_that_close": np.percentile([100 * z["net_close"] for z in c], [10, 50, 90, 100]).tolist() if c else None,
                           "dollars_per_game_10ct_if_filled_at_that_close": 10 * sum(z["net_close"] for z in c) / max(1, len(days)),
                           "episodes_crossed_before_fees": sum(r in ("all", z["rule"]) for z in ep_gross), "persistent_pregame": sum(not z["ingame"] for z in e),
                           "persistent_ingame": sum(z["ingame"] for z in e),
                           "games_with_persistent": len({z["ev"] for z in e}), "share_of_games": len({z["ev"] for z in e}) / max(1, len(days)),
                           "net_cents": np.percentile([100 * z["net_exec"] for z in e], [10, 50, 90, 100]).tolist() if e else None,
                           "minutes_persisting": np.percentile([z["minutes"] for z in e], [10, 50, 90, 100]).tolist() if e else None,
                           "pool_dollars_per_game_10ct": sum(v.values()) / max(1, len(v)), "pool_dollars_per_game_day_10ct": sum(v.values()) / max(1, len(set(days.values()))),
                           **({"boot": boot(v, days)} if v else {})}
    lad = {(z["ev"], "total" if z["rule"] == "a_total" else "spread") for z in ep if z["rule"] != "d"}
    best = {k: max((z["net_exec"] for z in rows if z["ev"] == k and np.isfinite(z["net_exec"])), default=None) for k in days}
    out["games_with_any_pair_crossed_before_fees"] = sum(v is not None for v in best.values())
    out["best_net_cents_any_game"] = 100 * max((v for v in best.values() if v is not None), default=float("nan"))
    out["share_of_game_ladders"] = len(lad) / max(1, len(ladders))
    save(f"f1_{block}", out)
    save(f"f1_{block}_episodes", {"at_one_close": ep_close, "persistent": ep})
    return out


def f2_games(block: str):
    for g in schedule(block):
        p, w = load_pm(g["ev"]), play_window(g["ev"])
        k = load_trades(g["ev"]) if p and w else None
        hw = home_won(g) if k is not None else math.nan
        if k is None or not np.isfinite(hw):
            continue
        yield g, k, p[0], w, hw


def follow(cfg: dict, games, shift: float = 0.0) -> dict:
    vals, days, tr = {}, {}, []
    for g, k, p, w, hw in games:
        t0, t1 = (w[0], w[1]) if cfg["phase"] == "ingame" else (g["start"] - 1800.0, w[0])
        r = L.follow_trades(k, p.shifted(-shift) if shift else p, cfg["gap"], cfg["delay"], t0, t1, hw)
        key = "net_hold" if cfg["exit"] == "120s" else "net_settle"
        f = [z for z in r if z["n_bracket"]]
        vals[g["ev"]], days[g["ev"]] = 10 * sum(z[key] for z in f), g["date"]
        tr += [{**z, "ev": g["ev"], "v": z[key]} for z in r]
    f = [z for z in tr if z["n_bracket"]]
    return {**cfg, "pm_shift_s": shift, "signals": len(tr), "filled": len(f), "unknown": len(tr) - len(f),
            "both_sides_bracketed": sum(z["n_bracket"] == 2 for z in f), "games_with_fill": len({z["ev"] for z in f}),
            "mean_net_cents_per_contract": 100 * float(np.mean([z["v"] for z in f])) if f else None,
            "median_gap_cents": 100 * float(np.median([z["gap"] for z in tr])) if tr else None, "per_game_10ct": boot(vals, days)}


def run_f2(block="explore") -> dict:
    games = list(f2_games(block))
    out = {"games": len(games), "game_days": len({g["date"] for g, *_ in games}), "prints_kalshi": sum(len(k.ts) for _, k, *_ in games),
           "prints_polymarket": sum(len(p.ts) for _, _, p, *_ in games), "xcorr": {}, "gaps": {}, "follow": []}
    for name, fn, phase in (("ingame_last_print", L.last_at, "in"), ("pregame_last_print", L.last_at, "pre"), ("ingame_side_mid", L.side_mid, "in")):
        S = 0
        for g, k, p, w, hw in games:
            t = np.arange(math.ceil(w[0]), math.floor(w[1]) + 1.0) if phase == "in" else np.arange(g["start"] - 1800.0, math.floor(w[0]))
            if len(t) < 60:
                continue
            S = S + L.xcorr_sums(np.diff(fn(p, t)), np.diff(fn(k, t)), LAGS)
        c = L.corr_from_sums(S)
        out["xcorr"][name] = {"corr_by_lag": dict(zip(map(str, LAGS), c.tolist())), "peak_lag_s": LAGS[int(np.nanargmax(c))], "peak_corr": float(np.nanmax(c))}
    for phase in ("ingame", "pregame"):
        for gap in (.02, .03, .04):
            n = m = 0
            for g, k, p, w, hw in games:
                t0, t1 = (w[0], w[1]) if phase == "ingame" else (g["start"] - 1800.0, w[0])
                n += len({int((t - t0) // 60) for t, _, _ in L.signals(k, p, gap, t0, t1)})
                m += max(1, math.ceil((t1 - t0) / 60))
            out["gaps"][f"{phase}_{int(gap * 100)}c"] = {"minutes_with_gap": n, "minutes": m, "share": n / max(1, m)}
    for gap in (.02, .03, .04):
        for delay in (1.0, 2.0):
            for ex in ("120s", "settle"):
                out["follow"].append(follow(dict(phase="ingame", gap=gap, delay=delay, exit=ex), games))
    for gap in (.02, .03, .04):
        out["follow"].append(follow(dict(phase="pregame", gap=gap, delay=1.0, exit="settle"), games))
    for shift in (2.0, 3.0, 4.0):           # looks 29-34: what if Polymarket matched this much before its block time?
        for ex in ("120s", "settle"):
            out["follow"].append(follow(dict(phase="ingame", gap=.03, delay=1.0, exit=ex), games, shift))
    out["cross_venue_locks"] = [locks(games, s) for s in (0.0, 2.0)]        # looks 35-36
    out["same_second_pool"] = same_second_pool(games)
    save(f"f2_{block}", out)
    return out


def locks(games, shift: float) -> dict:
    vals, days, tr = {}, {}, []
    for g, k, p, w, hw in games:
        rate = float((json.load(open(os.path.join(ROOT_PM, g["ev"], "pm_event.json"))).get("fee_schedule") or {}).get("rate") or 0.0)
        r = L.cross_venue_locks(k, p.shifted(-shift), 1.0, w[0], w[1], rate)
        f = [z["net"] for z in r if np.isfinite(z["net"])]
        vals[g["ev"]], days[g["ev"]] = 10 * sum(f), g["date"]
        tr += r
    f = [z["net"] for z in tr if np.isfinite(z["net"])]
    return {"pm_shift_s": shift, "seen": len(tr), "both_legs_known": len(f), "still_positive_after_1s": sum(x > 0 for x in f),
            "median_seen_cents": 100 * float(np.median([z["seen"] for z in tr])) if tr else None,
            "mean_net_cents": 100 * float(np.mean(f)) if f else None, "per_game_10ct": boot(vals, days)}


def same_second_pool(games, worse: float = 0.03) -> dict:
    """Descriptive: Kalshi taker prints at least 3c worse than a same-side Polymarket print stamped in the same second."""
    n = c = usd = tot = matched = 0
    for g, k, p, w, hw in games:
        for s in (1, -1):
            ks, ps = k.of(s), p.of(s)
            m = (ks.ts >= w[0]) & (ks.ts <= w[1])
            t, px, q = np.floor(ks.ts[m]), ks.px[m], ks.qty[m]
            i = np.searchsorted(ps.ts, t, side="right") - 1
            ok = (i >= 0) & (ps.ts[np.maximum(i, 0)] == t) if len(ps.ts) else np.zeros(len(t), bool)
            tot += len(t)
            matched += int(ok.sum())
            d = np.where(ok, s * (px - ps.px[np.maximum(i, 0)]), 0) if len(ps.ts) else np.zeros(len(t))
            h = d >= worse - 1e-9
            n, c, usd = n + int(h.sum()), c + float(q[h].sum()), usd + float((q[h] * d[h]).sum())
    return {"kalshi_prints_in_play": tot, "with_same_second_polymarket_print": matched, "worse_by_3c": n, "contracts": c, "gross_dollars": usd,
            "gross_dollars_per_game": usd / max(1, len(games))}


def f3_trades(block: str, margin=0.01, max_ref_spread=0.03, min_refs=3) -> tuple[list, dict]:
    rows, days = [], {}
    for g in schedule(block):
        x = load_game(g)
        if x is None:
            continue
        days[g["ev"]] = g["date"]
        for kind in ("spread", "total"):
            rows += D.stale_quotes(x, kind, margin, max_ref_spread, min_refs)
    return rows, days


def first_per_ladder(rows: list) -> list:
    """First signal with a persisting quote per game, ladder and phase: one position each."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r["ev"], r["i"])):
        k = (r["ev"], r["kind"], r["ingame"])
        if k not in seen and np.isfinite(r["net"]):
            seen.add(k)
            out.append(r)
    return out


def run_f3(block="explore") -> dict:
    rows, days = f3_trades(block)
    one = first_per_ladder(rows)
    out = {"games": len(days), "game_days": len(set(days.values())), "signals_minutes": len(rows), "looks": []}
    for kind in ("spread", "total"):
        for ing in (False, True):
            r = [z for z in one if z["kind"] == kind and z["ingame"] == ing]
            v = {k: 0.0 for k in days}
            for z in r:
                v[z["ev"]] += 10 * z["net"]
            out["looks"].append({"kind": kind, "phase": "ingame" if ing else "pregame", "signal_minutes": sum(z["kind"] == kind and z["ingame"] == ing for z in rows),
                                 "trades": len(r), "mean_net_cents": 100 * float(np.mean([z["net"] for z in r])) if r else None,
                                 "mean_edge_vs_fit_cents": 100 * float(np.mean([z["side"] * (z["fit"] - z["fill"]) for z in r])) if r else None,
                                 "per_game_10ct": boot(v, days)})
    save(f"f3_{block}", out)
    return out


# ------------------------------------------------------------------------------------------------ freeze / confirm
def config_hash() -> str:
    return hashlib.sha256(b"".join(open(f"{EXP}/{f}", "rb").read() for f in ("config.yaml", "protocol.md"))).hexdigest()[:16]


def frozen_config() -> dict:
    """The committed config. Refuses if protocol.md or config.yaml is missing, untracked or changed since the commit."""
    import yaml
    fs = [f"{EXP}/protocol.md", f"{EXP}/config.yaml"]
    if not all(os.path.exists(f) for f in fs) or subprocess.run(["git", "ls-files", "--error-unmatch", *fs], capture_output=True).returncode \
            or subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *fs]).returncode:
        raise SystemExit("protocol.md and config.yaml must be committed before the confirm block is touched")
    return yaml.safe_load(open(fs[1]))


def confirm() -> str:
    """One run, only for frozen candidates, only after the commit check, only once (access log)."""
    cands = frozen_config().get("candidates") or []
    if len(cands) > 2:
        raise SystemExit("at most two frozen candidates")
    if not cands:
        msg = "nothing was frozen: there is no confirmation to run, and the confirm block stays unopened"
        print(msg)
        return msg
    h, log = config_hash(), ExperimentAccessLog(f"{EXP}/access_log.jsonl")
    log.require_first_access("007-confirm", h)
    # Exploration closed all three families, so no evaluator was needed. Adding one means a new experiment id.
    raise SystemExit("experiment 007 froze no candidate; a new candidate needs a new experiment id and its own evaluator")


def main() -> None:
    ap = argparse.ArgumentParser(prog="runmon.exp007", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["fetch", "explore", "freeze", "confirm"])
    ap.add_argument("what", nargs="?")
    a = ap.parse_args()
    if a.cmd == "fetch":
        {"pm": fetch_pm, "kalshi": fetch_kalshi}[a.what or "pm"]("explore")
    elif a.cmd == "explore":
        for n, f in (("f1", run_f1), ("f2", run_f2), ("f3", run_f3)):
            if a.what in (None, n):
                print(n, json.dumps(f(), indent=1, default=float))
    elif a.cmd == "freeze":
        c = frozen_config()
        print("frozen", config_hash(), [x["id"] for x in c.get("candidates") or []])
    else:
        confirm()


if __name__ == "__main__":
    main()
