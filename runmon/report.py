"""Scorecard assembly from the stored experiment results. Stdlib only.

`build_scorecard()` reads the JSON files defensively (a missing file or an unknown key never raises) and returns
(markdown, rows) using `runmon.eval.scorecard.render_scorecard`. Rows:

  1 viewer                       "inconclusive, 0 calls" unless human tap data exists under data/live
  2 automatic basketball forecasts   001a_sealed.json
  3 incremental price prediction     001s_sealed.json["price_prediction"], else "not yet run"
  4 net paper profitability          001s_sealed.json (scenario tier, historical prints), else "not yet run"
  5 forward paper trial 001b         "recording, 0 games evaluated" until live outcomes exist

Nothing here is a claim of live profit: row 4 is a scenario on historical prints and cannot say "supported".
"""
from __future__ import annotations

import glob
import json
import os

from .eval.scorecard import render_scorecard

RESULTS_DIR = "experiments/001/results"
LIVE_DIR = "data/live"


def _load(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _g(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and k in d:
            d = d[k]
        else:
            return default
    return d


def _verdict(v) -> str:
    if isinstance(v, dict):
        v = v.get("verdict")
    return str(v) if v else "n/a"


def _num(x, fmt: str, default: str = "n/a") -> str:
    try:
        return format(float(x), fmt)
    except (TypeError, ValueError):
        return default


def _int(x):
    try:
        return int(round(float(x)))
    except (TypeError, ValueError):
        return None


def live_tap_counts(live_dir: str = LIVE_DIR) -> dict:
    """Sessions, calls and prompts from live-origin logs. Synthetic/fixture records never count."""
    out = {"sessions": 0, "calls": 0, "skipped": 0, "prompts": 0, "games": 0}
    for p in sorted(glob.glob(os.path.join(live_dir, "logs", "*.jsonl"))):
        seen = False
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    if '"stream":"tap"' not in line and '"stream":"session"' not in line and '"stream":"prompt"' not in line:
                        continue
                    r = json.loads(line)
                    if r.get("origin") != "live":
                        continue
                    pl = r.get("payload") or {}
                    if r["stream"] == "session" and pl.get("action") == "start":
                        out["sessions"] += 1
                        seen = True
                    elif r["stream"] == "prompt":
                        out["prompts"] += 1
                    elif r["stream"] == "tap":
                        if pl.get("direction") == "skipped":
                            out["skipped"] += 1
                        else:
                            out["calls"] += 1
                        seen = True
        except (OSError, ValueError):
            continue
        out["games"] += int(seen)
    return out


def live_outcome_counts(live_dir: str = LIVE_DIR) -> dict:
    """Forward trial 001b: games with outcomes, and attempts and fills of the primary (VD) policy."""
    out = {"games": 0, "attempts": 0, "fills": 0}
    for p in sorted(glob.glob(os.path.join(live_dir, "outcomes", "*.jsonl"))):
        n = 0
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    if r.get("origin") != "live":
                        continue
                    n += 1
                    a = r.get("attempt")
                    if a and str(r.get("policy_id", "")).startswith("VD") and a.get("state") != "rejected":
                        out["attempts"] += 1
                        out["fills"] += int((a.get("qty_bought") or 0) > 0)
        except (OSError, ValueError):
            continue
        if n:
            out["games"] += 1
    return out


def build_scorecard(results_dir: str = RESULTS_DIR, live_dir: str = LIVE_DIR) -> tuple[str, list[dict]]:
    a = _load(os.path.join(results_dir, "001a_sealed.json"))
    s = _load(os.path.join(results_dir, "001s_sealed.json"))
    rows: list[dict] = []

    # 1. viewer
    t = live_tap_counts(live_dir)
    rows.append({"claim": "Viewer calls add information", "verdict": "inconclusive",
                 "result": f"{t['calls']} calls, {t['sessions']} sessions, {t['prompts']} prompts ({t['skipped']} skipped)",
                 "benchmark": "no-call baseline", "games": t["games"], "days": None, "calls": t["calls"],
                 "tier": "human taps, live",
                 "notes": "No viewer analysis is run until calls exist" if t["calls"] == 0 else
                 "Calls recorded. Far below any sample that could support a claim; not yet analysed"})

    # 2. basketball forecasts
    if a:
        p = a.get("primary") or {}
        rel = a.get("relative_improvement")
        rows.append({"claim": "Automatic basketball forecasts beat ordinary context", "verdict": _verdict(a.get("verdict")),
                     "result": (f"{p.get('challenger', 'FD')} vs {p.get('benchmark', '?')}: Brier gain "
                                f"{_num(p.get('improvement_point'), '+.2e')} (relative {_num(rel, '+.2%')}), one-sided 97.5% "
                                f"bounds [{_num(p.get('improvement_lo975'), '+.2e')}, {_num(p.get('improvement_hi975'), '+.2e')}]"),
                     "benchmark": p.get("benchmark"), "games": a.get("sealed_games"), "days": a.get("sealed_days"),
                     "tier": "backfill, play-by-play (sealed period)",
                     "notes": f"Hurdle: relative gain >= 0.2 percent. Practically relevant: {a.get('practically_relevant')}"})
    else:
        rows.append({"claim": "Automatic basketball forecasts beat ordinary context", "verdict": "not yet run",
                     "tier": "backfill, play-by-play (sealed period)", "notes": "001a_sealed.json not found"})

    # 3. incremental price prediction
    pp = _g(s, "price_prediction")
    if isinstance(pp, dict) and pp:
        c = pp.get("VB_vs_VD") or {}
        rows.append({"claim": "Incremental price prediction (120 s)", "verdict": _verdict(pp.get("verdict")),
                     "result": (f"VD vs VB: MSE gain {_num(c.get('improvement'), '+.3g')} pips^2 (relative "
                                f"{_num(c.get('relative'), '+.2%')}), bounds [{_num(c.get('lo975'), '+.3g')}, {_num(c.get('hi975'), '+.3g')}]"),
                     "benchmark": "VB (market features alone)", "games": c.get("n_games"), "days": c.get("n_days"),
                     "tier": "prints, print resolution (scenario)", "notes": "Context and structure added to the market's own features"})
    else:
        rows.append({"claim": "Incremental price prediction (120 s)", "verdict": "not yet run",
                     "tier": "prints, print resolution (scenario)", "notes": "001s_sealed.json not found or without price_prediction"})

    # 4. net paper profitability
    if isinstance(s, dict) and s:
        chal = s.get("challenger") or "VD"
        sm = _g(s, "summary", chal, default={}) or {}
        v0 = s.get("primary_vs_zero") or {}
        res = (f"{chal}: mean net {_num(sm.get('net_per_game'), '+.3f')} $ per eligible game (10 contracts), "
               f"one-sided 97.5% bounds [{_num(v0.get('lo975'), '+.3f')}, {_num(v0.get('hi975'), '+.3f')}]; hurdle +$0.50")
        missed = sum(_int(sm.get(k)) or 0 for k in ("delayed_exits", "forced_settlement", "exit_unresolved"))
        unres = sum(_int(sm.get(k)) or 0 for k in ("entry_unresolved", "exit_unresolved"))
        rows.append({"claim": "Net paper profitability (scenario)", "verdict": _verdict(s.get("verdict")), "result": res,
                     "benchmark": s.get("benchmark") or "never_trade", "games": _int(sm.get("games")) or s.get("sealed_games"),
                     "days": _int(sm.get("days")), "attempts": _int(sm.get("attempts")), "fills": _int(sm.get("fills")),
                     "missed_exits": missed, "unresolved": unres, "tier": "SCENARIO: historical prints, no depth",
                     "notes": "Conditional on stated fill and timing assumptions. Cannot say supported. Not a live result"})
    else:
        rows.append({"claim": "Net paper profitability (scenario)", "verdict": "not yet run",
                     "tier": "SCENARIO: historical prints, no depth", "notes": "001s_sealed.json not found"})

    # 5. forward trial
    f = live_outcome_counts(live_dir)
    if f["games"] == 0:
        rows.append({"claim": "Forward paper trial 001b (frozen policy)", "verdict": "recording, 0 games evaluated",
                     "benchmark": "never_trade", "games": 0, "days": 0, "attempts": 0, "fills": 0,
                     "tier": "book, live (prospective)",
                     "notes": "Needs 60 game days, 300 eligible games and 200 fills before any verdict beyond inconclusive"})
    else:
        rows.append({"claim": "Forward paper trial 001b (frozen policy)", "verdict": "inconclusive",
                     "result": f"{f['games']} games with outcomes; not evaluated against the stopping rule",
                     "benchmark": "never_trade", "games": f["games"], "attempts": f["attempts"], "fills": f["fills"],
                     "tier": "book, live (prospective)",
                     "notes": "Below the minimum sample (60 game days, 300 eligible games, 200 fills)"})
    return render_scorecard(rows), rows


SCORECARD_HEADER = """# Scorecard

Generated by `python -m runmon evaluate` from `experiments/001/results/` (and `data/live` when present).
Read-only market data and local paper trading only. Nothing here is a claim of live profit. Rule of the road:
the scenario row is conditional on stated fill and timing assumptions and can never say "supported"; only the
forward trial (001b), after its minimum sample, can.

"""


def write_scorecard(path: str = "docs/SCORECARD.md", results_dir: str = RESULTS_DIR, live_dir: str = LIVE_DIR) -> str:
    md, _ = build_scorecard(results_dir, live_dir)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(SCORECARD_HEADER + md)
    return md
