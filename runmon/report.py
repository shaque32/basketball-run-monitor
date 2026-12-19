"""Scorecard assembly from the stored experiment results. Stdlib only.

`build_scorecard()` reads the JSON files defensively (a missing file or an unknown key never raises) and returns
(markdown, rows) using `runmon.eval.scorecard.render_scorecard`. Rows:

  1 viewer                       "inconclusive, 0 calls" unless human tap data exists under data/live
  2 automatic basketball forecasts   <id>a_sealed.json (001a_sealed.json or 001r-a_sealed.json)
  3 incremental price prediction     <id>s_sealed.json["price_prediction"], else "not yet run"
  4 net paper profitability          <id>s_sealed.json (scenario tier, historical prints), else "not yet run"
  5 forward paper trial 001b         "recording, 0 games evaluated" until live outcomes exist

`write_scorecard()` renders the current experiment (001r) first and experiment 001 below it as the historical
record (001 used a label window that overlapped points already visible at the decision and a dataset that no
longer matches the code; see experiments/001r/protocol.md).

Nothing here is a claim of live profit: row 4 is a scenario on historical prints and cannot say "supported".
"""
from __future__ import annotations

import glob
import json
import os

from .eval.scorecard import render_scorecard

RESULTS_DIR = "experiments/001/results"
CURRENT_RESULTS_DIR = "experiments/001r/results"
LIVE_DIR = "data/live"


def _find(results_dir: str, part: str) -> str:
    """The sealed result of part "a" or "s" in a results folder (001a_sealed.json, 001r-a_sealed.json, ...)."""
    hits = sorted(glob.glob(os.path.join(results_dir, f"*{part}_sealed.json")))
    return hits[0] if hits else os.path.join(results_dir, f"001{part}_sealed.json")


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
    a = _load(_find(results_dir, "a"))
    s = _load(_find(results_dir, "s"))
    rows: list[dict] = []

    # 1. viewer
    t = live_tap_counts(live_dir)
    rows.append({"claim": "Viewer calls add information", "verdict": "inconclusive",
                 "result": f"{t['calls']} taps (calls), {t['sessions']} sessions, {t['prompts']} prompts ({t['skipped']} skipped)",
                 "benchmark": "no-call baseline", "games": t["games"], "days": None, "calls": t["calls"],
                 "tier": "human taps, live",
                 "notes": "No viewer analysis is run until calls exist" if t["calls"] == 0 else
                 "Calls recorded. Far below any sample that could support a claim; not yet analysed"})

    # 2. basketball forecasts
    if a:
        p = a.get("primary") or {}
        rel = a.get("relative_improvement")
        lab = a.get("label") or "001"
        note = f"Hurdle: relative gain >= 0.2 percent. Practically relevant: {a.get('practically_relevant')}"
        if lab == "C":
            note += (". Label C (window starts at the first possession not begun at the decision). Corrected re-run, not a "
                     f"pristine test: the sealed period was already evaluated once in 001a; with {a.get('sealed_days')} day blocks "
                     "(< 20) 'supported' was impossible (best positive verdict: inconclusive); 'unsupported' does not depend on that rule")
        elif a.get("experiment") == "001a":
            note += ". Superseded: the 001 label window overlapped points already visible at the decision"
        rows.append({"claim": "Automatic basketball forecasts beat ordinary context", "verdict": _verdict(a.get("verdict")),
                     "result": (f"{p.get('challenger', 'FD')} vs {p.get('benchmark', '?')}: Brier gain "
                                f"{_num(p.get('improvement_point'), '+.2e')} (relative {_num(rel, '+.2%')}), one-sided 97.5% "
                                f"bounds [{_num(p.get('improvement_lo975'), '+.2e')}, {_num(p.get('improvement_hi975'), '+.2e')}]"),
                     "benchmark": p.get("benchmark"), "games": a.get("sealed_games"), "days": a.get("sealed_days"),
                     "decisions": _g(a, "metrics", p.get("challenger", "FD"), "n_rows"),
                     "tier": "backfill, play-by-play (sealed period)", "notes": note})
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
                     "decisions": pp.get("rows"),
                     "tier": "prints, print resolution (scenario)",
                     "notes": "Context and structure added to the market's own features. A positive result is capped at inconclusive at print resolution"})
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
        notes = "Conditional on stated fill and timing assumptions. Cannot say supported. Not a live result"
        wc, bc = s.get("worst_case"), s.get("best_case")
        if isinstance(wc, dict) and isinstance(bc, dict):
            res += (f"; unresolved attempts at worst case {_num(wc.get('point'), '+.3f')} [{_num(wc.get('lo975'), '+.3f')}, "
                    f"{_num(wc.get('hi975'), '+.3f')}], at best case {_num(bc.get('point'), '+.3f')} [{_num(bc.get('lo975'), '+.3f')}, "
                    f"{_num(bc.get('hi975'), '+.3f')}]; {_num(sm.get('fills_lot_equiv'), '.1f')} full-lot equivalent fills; "
                    f"unknown rate {_num(sm.get('unknown_rate'), '.1%')}")
            for m, st in (s.get("print_match_stress") or {}).items():
                ssm = _g(st, "summary", chal, default={}) or {}
                z = st.get("primary_vs_zero") or {}
                res += (f"; {m} print-match stress: {_num(ssm.get('net_per_game'), '+.3f')} [{_num(z.get('lo975'), '+.3f')}, "
                        f"{_num(z.get('hi975'), '+.3f')}], best-case upper {_num(_g(st, 'best_case', 'hi975'), '+.3f')}")
            notes += (". Play receipt +1 s base. Unsupported only if the best-case upper bound (every unresolved attempt at "
                      "its best outcome) is below the hurdle")
            if (_int(sm.get("attempts")) or 0) == 0:
                notes += (f". The frozen {chal} policy, at the buffer chosen on the validation block "
                          f"(${_num(_g(s, 'buffers', chal), '.2f')} per lot), made no attempt in any sealed game: the value models "
                          "saw no edge above the buffer, so the result is $0 and cannot reach the hurdle")
        rows.append({"claim": "Net paper profitability (scenario)", "verdict": _verdict(s.get("verdict")), "result": res,
                     "benchmark": s.get("benchmark") or "never_trade", "games": _int(sm.get("games")) or s.get("sealed_games"),
                     "days": _int(sm.get("days")), "decisions": _int(sm.get("decisions")), "attempts": _int(sm.get("attempts")),
                     "fills": _int(sm.get("fills")),
                     "missed_exits": missed, "unresolved": unres, "tier": "SCENARIO: historical prints, no depth",
                     "notes": notes})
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

Generated by `python -m runmon evaluate` from `experiments/001r/results/` (current) and `experiments/001/results/`
(historical), and `data/live` when present. Read-only market data and local paper trading only. Nothing here is a
claim of live profit. Rule of the road: the scenario row is conditional on stated fill and timing assumptions and can
never say "supported"; only the forward trial (001b), after its minimum sample, can. Synthetic and fixture data never
enter these results.

"""

HISTORICAL_NOTE = """
## Historical: experiment 001 (superseded by 001r)

Kept as the record. The 001 label window overlapped points already visible at the decision in about 17% of rows
and started inside a possession already under way in about 21% more; the stored dataset predates the possession and
bonus-flag fixes. The 001s scenario was never run on the sealed period. See `experiments/001r/protocol.md`.

"""


def write_scorecard(path: str = "docs/SCORECARD.md", results_dir: str | None = None, live_dir: str = LIVE_DIR) -> str:
    """With results_dir None: the current experiment (001r) when its results exist, then 001 as history."""
    if results_dir is not None:
        md, _ = build_scorecard(results_dir, live_dir)
        body = md
    elif glob.glob(os.path.join(CURRENT_RESULTS_DIR, "*_sealed.json")):
        cur, _ = build_scorecard(CURRENT_RESULTS_DIR, live_dir)
        _, hrows = build_scorecard(RESULTS_DIR, live_dir)
        hist = render_scorecard([r for r in hrows if r["claim"].split()[0] in ("Automatic", "Incremental", "Net")])
        md = body = "## Current: experiment 001r\n\n" + cur + HISTORICAL_NOTE + hist
    else:
        md, _ = build_scorecard(RESULTS_DIR, live_dir)
        body = md
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(SCORECARD_HEADER + body)
    return md
