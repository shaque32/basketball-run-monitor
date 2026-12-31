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
                          "saw no edge above the buffer, so the result is $0 and cannot reach the hurdle. "
                          "Not tested in effect; the policy never traded")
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

Generated by `python -m runmon evaluate` from `experiments/001r/results/` (current), `experiments/002/results/`,
`experiments/003/results/` and `experiments/001/results/` (historical), and `data/live` when present. Read-only market data and local paper trading only. Nothing here is a
claim of live profit. Rule of the road: the scenario row is conditional on stated fill and timing assumptions and can
never say "supported"; only the forward trial (001b), after its minimum sample, can. Synthetic and fixture data never
enter these results. Experiments 006 and later and the review notes are written by hand; `evaluate` keeps them as they are.

"""

HISTORICAL_NOTE = """
## Historical: experiment 001 (superseded by 001r)

Kept as the record. The 001 label window overlapped points already visible at the decision in about 17% of rows
and started inside a possession already under way in about 21% more; the stored dataset predates the possession and
bonus-flag fixes. The 001s scenario was never run on the sealed period. See `experiments/001r/protocol.md`.

"""


def _zero_note(chk: dict) -> str:
    """Names the failed designs whose interval still includes zero: they missed the hurdle, a loss is not shown."""
    z = [r.get("candidate") for r in chk.get("results") or [] if r.get("kind") == "design" and str(r.get("verdict")).startswith("fails")
         and None not in (r.get("lo"), r.get("hi")) and r["lo"] <= 0 <= r["hi"]]
    if not z:
        return ""
    return (f" (the interval of {' and '.join(z)} includes zero: the estimate missed the hurdle, which is what the rule asks, but a loss "
            "is not shown)")


def section_002(exp_dir: str = "experiments/002") -> str:
    """Experiment 002 block for the scorecard: exploration counts, the one-run check and the confirmation state.
    Empty string when 002 has no check result. Verdict words follow experiments/002/protocol.md."""
    chk = _load(os.path.join(exp_dir, "results", "check.json"))
    if not chk:
        return ""
    exp = _load(os.path.join(exp_dir, "results", "explore.json")) or {}
    con = _load(os.path.join(exp_dir, "results", "confirm_latest.json")) or {}
    looks = exp.get("log") or []
    names = {"H1": "Favourite priced 90c or more in the second half is under-priced (buy, hold to settlement)",
             "H2": "The market over-rates a burst by the underdog (buy the other team, hold to settlement)",
             "H3": "How the next possession starts forecasts the next two possessions beyond context"}
    bench = {"H1": "never trade", "H2": "never trade", "H3": "ridge on context"}
    cres = {r.get("candidate"): r for r in con.get("results") or []}
    L = ["", "## Experiment 002: wider search, explore / check / confirm", "",
         f"Exploration (2026-10-20 to 2026-11-30): {len(looks)} recorded looks, {sum(1 for r in looks if r.get('flag'))} flagged "
         f"(about {0.025 * len(looks):.0f} expected from noise). Ledger: `experiments/002/exploration_log.md`. Three candidates were frozen, then "
         f"run once on the check block {chk.get('block', ['?', '?'])[0]} to {chk.get('block', ['?', '?'])[1]} ({chk.get('eligible_market_games')} "
         f"market-eligible games, {chk.get('days')} game days). That block was already used by 001a and 001r, so it is a check, not a pristine "
         "test. Price rows are print-based scenarios (two-sided print fills, taker fee, hold to settlement): never a live or paper-book result.", "",
         "| Candidate | Check | Check result | Benchmark | Games | Days | Decisions | Attempts | Filled | Full-lot fills | Entry unknown | Unresolved | Confirmation (games dated 2026-12-19 onward) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in chk.get("results") or []:
        c = r.get("candidate")
        if r.get("kind") == "design":
            res = (f"{_num(r.get('point'), '+.3f')} $ per eligible game, bounds [{_num(r.get('lo'), '+.3f')}, {_num(r.get('hi'), '+.3f')}], "
                   f"hurdle {_num(r.get('hurdle'), '+.2f')}; {r.get('wins')} wins in {r.get('filled')} fills at a mean entry of "
                   f"{_num(r.get('mean_entry_cents'), '.1f')}c")
        else:
            res = (f"relative squared-error gain {_num(100 * r['point'] if r.get('point') is not None else None, '+.2f')}%, bounds "
                   f"[{_num(100 * r['lo'] if r.get('lo') is not None else None, '+.2f')}%, {_num(100 * r['hi'] if r.get('hi') is not None else None, '+.2f')}%], hurdle 0.10%")
        cr = cres.get(c)
        if cr:
            conf = f"{cr.get('verdict')}: {con.get('games')} eligible games, {con.get('days')} days"
        else:
            conf = "0 games so far. No verdict before 40 game days and 300 eligible games" + (
                " and 100 filled attempts" if r.get("kind") == "design" else "")
        L.append(f"| {c}. {names.get(c, '')} | {r.get('verdict')} | {res} | {bench.get(c, 'n/a')} | {r.get('games')} | {r.get('days')} | {r.get('decisions')} | "
                 f"{r.get('attempts', 'n/a')} | {r.get('filled', 'n/a')} | {r.get('full_lot_fills', 'n/a')} | {r.get('entry_unknown', 'n/a')} | "
                 f"{r.get('unresolved', 'n/a')} | {conf} |")
    L += ["", "No proxy for the three reads (shot value by time and source, creator silence, stop chains) showed an out-of-fold effect at any "
          "horizon from 2 possessions to the rest of the game. No run-based or signal-based trade design had a positive lower bound on "
          "exploration except H1 and H2, and both failed the check" + _zero_note(chk) + ". H3 is a forecast of one or two possessions; the price has already moved "
          "by the time an order could arrive. Run `python -m runmon.exp002 confirm` to add closed games dated 2026-12-19 or later.", ""]
    return "\n".join(L)


def section_003(exp_dir: str = "experiments/003") -> str:
    """Experiment 003 block: the owner's live read. Counts from results/status.json (no outcome is read to make it),
    verdicts only from results/look<k>.json. Empty string when 003 is not frozen."""
    cfg_path = os.path.join(exp_dir, "config.yaml")
    if not os.path.exists(cfg_path):
        return ""
    st = _load(os.path.join(exp_dir, "results", "status.json")) or {}
    looks = [x for x in (_load(os.path.join(exp_dir, "results", f"look{k}.json")) for k in (1, 2, 3)) if x]
    hz = _load(os.path.join(exp_dir, "hurdles.json")) or {}
    mid = {c["quarter"]: c["required_read_points"] for c in hz.get("cells", []) if c.get("band") == "35-65"}
    if looks:
        last = looks[-1]
        w = last.get("W1") or {}
        verdict = last.get("verdict")
        res = (f"look {last.get('look')} on the first {last.get('n')} counted taps: mean s {_num(w.get('point'), '+.2f')} points, "
               f"97.5% bounds [{_num(w.get('lo'), '+.2f')}, {_num(w.get('hi'), '+.2f')}], z {_num((last.get('W1_test') or {}).get('z'), '.2f')} "
               f"against {_num((last.get('W1_test') or {}).get('boundary'), '.4f')}; leak control "
               f"{'FIRED' if (last.get('controls') or {}).get('N2_leak_flag') else 'quiet'}")
    else:
        verdict = "not yet looked"
        res = (f"{st.get('counted', 0)} counted taps ({st.get('confirm_taps', 0)} CONFIRM taps, {st.get('taps', 0)} taps in all); "
               "first look at 100")
    L = ["", "## Experiment 003: the owner's live read (taps in test mode)", "",
         "Does a tap made while watching forecast the next eight possessions beyond a frozen context forecast? Score "
         "s = direction x (m8 - c). Group-sequential looks at 100, 200 and 400 counted taps (Lan-DeMets O'Brien-Fleming, "
         "one-sided alpha 0.02, z boundaries 4.51, 3.09, 2.06); supported needs the boundary and an estimate of at least "
         "0.5 points. W1 (the read is real) is the only claim tested here; W2 (the market did not already know) is gated "
         "behind it; W3 (net paper profit) belongs to forward trial 001b. Protocol: `experiments/003/protocol.md`.", "",
         "| Claim | Verdict | Result | Benchmark | Looks run | Required read for a taker at 35-65c (Q1, Q2, Q3, Q4) | Evidence tier |",
         "|---|---|---|---|---|---|---|",
         f"| W1. The owner's read forecasts the next eight possessions beyond context | {verdict} | {res} | frozen ridge on "
         f"context, run state and start source | {len(looks)} of 3 | {', '.join(_num(mid.get(q), '.2f') for q in (1, 2, 3, 4))} "
         "points of next-eight margin | human taps, live, prospective |", "",
         "`python -m runmon.exp003 status` refreshes the counts; `python -m runmon.exp003 look` runs the next look once.", ""]
    return "\n".join(L)


OWNED = ("Current", "Historical", "Experiment 002", "Experiment 003")   # sections this module writes itself


def _sections(text: str) -> list[tuple[str, str]]:
    """[(key, text)] of the `## ` sections; the key is the heading up to its first colon."""
    out: list[list[str]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("## "):
            out.append([line])
        elif out:
            out[-1].append(line)
    return [(x[0][3:].split(":")[0].strip(), "".join(x)) for x in out]


def hand_written_sections(path: str) -> str:
    """Every section of an existing scorecard that this module does not generate (experiments 006 and later, reviewers'
    notes), unchanged and in order, so that regenerating the file never drops them."""
    try:
        with open(path, encoding="utf-8") as f:
            return "\n".join(t.rstrip("\n") + "\n" for k, t in _sections(f.read()) if k not in OWNED)
    except OSError:
        return ""


def write_scorecard(path: str = "docs/SCORECARD.md", results_dir: str | None = None, live_dir: str = LIVE_DIR) -> str:
    """With results_dir None: the current experiment (001r) when its results exist, then 001 as history. Sections
    written by hand in the file being replaced are kept below."""
    kept = hand_written_sections(path)
    if results_dir is not None:
        md, _ = build_scorecard(results_dir, live_dir)
        body = md
    elif glob.glob(os.path.join(CURRENT_RESULTS_DIR, "*_sealed.json")):
        cur, _ = build_scorecard(CURRENT_RESULTS_DIR, live_dir)
        _, hrows = build_scorecard(RESULTS_DIR, live_dir)
        hist = render_scorecard([r for r in hrows if r["claim"].split()[0] in ("Automatic", "Incremental", "Net")])
        md = body = "## Current: experiment 001r\n\n" + cur + section_002() + section_003() + HISTORICAL_NOTE + hist
    else:
        md, _ = build_scorecard(RESULTS_DIR, live_dir)
        body = md
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(SCORECARD_HEADER + body.rstrip("\n") + "\n" + ("\n" + kept if kept else ""))
    return md
