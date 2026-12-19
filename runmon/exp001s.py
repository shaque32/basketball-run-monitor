"""Experiments 001s / 001r-s: price scenario on historical trade prints. Scenario tier only.

Every number produced here is a conditional scenario under the fill and timing
assumptions in experiments/<id>/protocol.md. It can show that an idea fails. It
cannot show that a paper edge exists; that needs forward-recorded books (001b).

Paths and ids follow `runmon.exp001.use_experiment`. A config.yaml with an `accounting:` section (001r) also
gets: unresolved attempts bounded both ways and bootstrapped, the verdict rule "unsupported only if the
best-case upper bound is below the hurdle", fills counted in full-lot equivalents, and the stress print-match
rule(s) in `execution.stress_print_match` reported next to every headline number.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from multiprocessing import Pool

import numpy as np
import pandas as pd

from .backfill import build_records, compute_priors, load_raw_game
from .decision import Policy, PolicyConfig
from .eval import bootstrap as bs
from .eval.guards import ExperimentAccessLog, minimum_sample_ok, tier_allows_verdict
from .eval.scorecard import verdict_forecast, verdict_two_bounds
from . import exp001 as X
from .eval.guards import assert_empirical
from .execution import ExecConfig
from .exp001 import ROOT, load_cfg, load_rows, part_id, rows_a
from .fees import KalshiTakerFee
from .models import train as T
from .models.forecast import load_forecaster
from .models.value import load_value_model
from .replay import run_replay

NS = 1_000_000_000
FAMILIES = ("VB", "VC", "VD", "VP")


def exec_cfg_from(cfg: dict, lot: int | None = None) -> ExecConfig:
    e = cfg["execution"]
    return ExecConfig(lot_centi=(lot or cfg["market_target"]["lot_contracts"]) * 100,
                      hold_ns=cfg["market_target"]["hold_seconds"] * NS, human_reaction_ns=e["human_reaction_ms"] * 1_000_000,
                      outbound_ns=e["outbound_ms"] * 1_000_000, capital_micro=e["capital_dollars"] * 1_000_000,
                      max_open_positions=e["max_open_positions"])


def policy_cfg(cfg: dict, pid: str, buffer_dollars: float, never: bool = False) -> PolicyConfig:
    f = cfg["policy_filters"]
    return PolicyConfig(policy_id=pid, buffer_micro=int(round(buffer_dollars * 1e6)), max_spread_pips=f["max_spread_cents"] * 100,
                        min_price_pips=f["min_price_cents"] * 100, max_price_pips=f["max_price_cents"] * 100,
                        min_sec_rem=f["min_seconds_remaining"], compute_ns=cfg["execution"]["compute_ms"] * 1_000_000,
                        never_trade=never)


def _game(args) -> dict:
    ev, priors, cfg, fc_spec, pol_specs, opt = args
    raw = load_raw_game(os.path.join(ROOT, ev))
    delay = opt.get("pbp_delay_s", cfg["execution"].get("pbp_extra_delay_s", 0))
    records = build_records(raw, priors.get(ev, {}), pbp_delay_ns=int(delay * NS))
    assert_empirical({r.origin for r in records})
    ex = exec_cfg_from(cfg, opt.get("lot"))
    fee = KalshiTakerFee(grid_micro=opt.get("grid_micro", cfg["fees"]["grid_micro"]))
    fc = load_forecaster(fc_spec)
    pols = []
    for pid, vspec, buf in pol_specs:
        scale = ex.lot_centi / 1000
        pols.append(Policy(policy_cfg(cfg, pid, buf * scale, never=vspec.get("kind") == "zero"), fc, load_value_model(vspec), ex, fee))
    res = run_replay(records, pols, ex, fee, liquidity_mode="prints",
                     state_kwargs={"print_window_ns": cfg["execution"]["print_window_s"] * NS, "shot_values": opt.get("shot_values"),
                                   "print_match": opt.get("print_match", cfg["execution"].get("print_match", "first_after"))},
                     with_outcomes=bool(opt.get("outcomes")))
    out = {"game_id": ev, "day": ev.split("-")[1][:7], "policies": {}, "n_decisions": len(res.decisions) // max(1, len(pols))}
    for pid, b in res.brokers.items():
        s = b.summary()
        atts = [a for a in b.attempts if a.state != "rejected"]
        unres = [a for a in atts if a.state in ("entry_unresolved", "exit_unresolved")]
        filled = [a for a in atts if a.qty_bought > 0]
        out["policies"][pid] = {
            "net": s["net_micro"] / 1e6, "attempts": s["attempts"], "fills": s["fills"], "no_fill": s["no_fill"],
            "entry_unresolved": s["entry_unresolved"], "exit_unresolved": s["exit_unresolved"],
            "forced_settlement": s["forced_settlement"], "delayed_exits": s["delayed_exits"],
            "unres_worst": sum((a.bound_worst_micro or 0) for a in unres) / 1e6, "unres_best": sum((a.bound_best_micro or 0) for a in unres) / 1e6,
            "contracts": sum(a.qty_bought for a in filled) / 100,
            "fills_lot_equiv": sum(a.qty_bought for a in filled) / ex.lot_centi,
            "dust_fills": sum(1 for a in filled if a.qty_bought < ex.lot_centi), "capital": sum(a.cost_micro for a in filled) / 1e6,
            "exposure_s": sum(((a.exit_done_ns or a.fill_ns) - a.fill_ns) / 1e9 for a in filled if a.fill_ns),
            "turnover": sum(a.cost_micro + a.proceeds_micro for a in filled) / 1e6,
            "trades": [{"decision_id": a.decision_id, "side": a.side, "state": a.state, "reason": a.reason, "cap": a.cap_pips,
                        "entry": a.entry_fills[0][0] if a.entry_fills else None, "exit": a.exit_fills[0][0] if a.exit_fills else None,
                        "net": None if a.net_micro is None else a.net_micro / 1e6, "exit_class": a.exit_class,
                        "fill_ns": a.fill_ns, "decision_ns": a.decision_ns, "arrival_ns": a.arrival_ns,
                        "entry_fills": [list(x) for x in a.entry_fills], "exit_fills": [list(x) for x in a.exit_fills],
                        "qty_bought": a.qty_bought, "qty_sold": a.qty_sold, "qty_settled": a.qty_settled,
                        "cost": a.cost_micro / 1e6, "proceeds": a.proceeds_micro / 1e6, "settle": a.settle_micro / 1e6,
                        "fees": a.fees_micro / 1e6, "exit_start_ns": a.exit_start_ns, "exit_done_ns": a.exit_done_ns,
                        "bound_worst": None if a.bound_worst_micro is None else a.bound_worst_micro / 1e6,
                        "bound_best": None if a.bound_best_micro is None else a.bound_best_micro / 1e6} for a in atts]}
    if opt.get("outcomes"):
        by = {o["decision_id"]: o for o in res.outcomes}
        for pid in out["policies"]:
            for t in out["policies"][pid]["trades"]:
                o = by.get(t["decision_id"])
                t["window_margin"] = o["basketball"]["margin"] if o else None
        out["decisions_sample"] = {d.decision_id: {"text": d.reason_text, "forecast": d.forecast, "values": d.values, "quotes": d.quotes}
                                   for d in res.decisions if d.action == "ENTER"}
    return out


def run_games(events, priors, cfg, fc_spec, pol_specs, opt=None, workers=4) -> list[dict]:
    with Pool(workers) as pool:
        return pool.map(_game, [(ev, priors, cfg, fc_spec, pol_specs, opt or {}) for ev in events], chunksize=2)


def table(results: list[dict], pid: str, key: str = "net") -> pd.DataFrame:
    return pd.DataFrame([{"day": r["day"], "game_id": r["game_id"], "value": r["policies"][pid][key]} for r in results])


def totals(results: list[dict], pid: str) -> dict:
    keys = ("net", "attempts", "fills", "no_fill", "entry_unresolved", "exit_unresolved", "forced_settlement", "delayed_exits",
            "unres_worst", "unres_best", "contracts", "capital", "exposure_s", "turnover", "fills_lot_equiv", "dust_fills")
    t = {k: float(sum(r["policies"][pid].get(k, 0.0) for r in results)) for k in keys}
    n = len(results)
    unres = t["entry_unresolved"] + t["exit_unresolved"]
    t.update(games=n, days=len({r["day"] for r in results}), net_per_game=t["net"] / max(1, n),
             decisions=float(sum(r.get("n_decisions", 0) for r in results)),
             unresolved=unres, unknown_rate=unres / max(1.0, t["attempts"]),
             entry_unknown_rate=t["entry_unresolved"] / max(1.0, t["attempts"]),
             exit_unknown_rate=t["exit_unresolved"] / max(1.0, t["fills"]),
             net_worst=t["net"] + t["unres_worst"], net_best=t["net"] + t["unres_best"],
             net_per_attempt=t["net"] / max(1.0, t["attempts"]), net_per_contract=t["net"] / max(1.0, t["contracts"]),
             fill_rate=t["fills"] / max(1.0, t["attempts"]),
             net_per_game_worst=(t["net"] + t["unres_worst"]) / max(1, n), net_per_game_best=(t["net"] + t["unres_best"]) / max(1, n))
    day = pd.DataFrame([{"day": r["day"], "v": r["policies"][pid]["net"]} for r in results]).groupby("day").v.sum().sort_index()
    cum = day.cumsum()
    t["worst_day"] = float(day.min()) if len(day) else 0.0
    t["max_drawdown"] = float((cum - cum.cummax()).min()) if len(day) else 0.0
    return t


def fit_value_specs(d: pd.DataFrame) -> dict:
    m = d[d.eligible_market & (d.b_valid == 1.0)]
    specs = {k: T.fit_direct_value(m, k) for k in ("VB", "VC", "VD")}
    specs["VP"] = {"kind": "path", "model_id": "VP_path", "sigma": 13.0, "poss_per_hold": 3.0, "game_sec_per_hold": 42.0, "pass_through": 1.0}
    return specs


def _shot_values() -> dict:
    return {k: v for k, v in json.load(open(X.DATASET + ".meta.json"))["shot_values"].items() if k in ("fg2", "fg3", "ft")}


def _events(sch: pd.DataFrame, lo: str, hi: str) -> list[str]:
    s = sch[sch.eligible_market & (sch.game_date >= lo) & (sch.game_date <= hi)]
    return sorted(s.event_ticker)


def selection_path(cfg: dict, fit_end: str, val) -> str:
    """Where a buffer/benchmark selection is written. Only a run on the frozen fit and validation
    blocks may write the file the sealed run reads; anything else (smoke tests) goes to a side file."""
    sp = cfg["splits"]
    frozen = fit_end == sp["value_fit_end"] and list(val) == list(sp["validation"])
    ps = part_id(cfg, "s")
    return os.path.join(X.EXP_DIR, f"selection_{ps}.json" if frozen else f"selection_{ps}_smoke.json")


def require_frozen_selection(sel: dict, cfg: dict, h: str) -> None:
    """The sealed run may only use a selection made with this configuration on the frozen blocks."""
    sp = cfg["splits"]
    assert sel.get("config_hash") == h, "configuration changed after selection: start a new experiment id"
    assert sel.get("fit_end") == sp["value_fit_end"] and list(sel.get("validation") or []) == list(sp["validation"]), \
        "the selection file was not made on the frozen validation block: run dev-s with the protocol dates first"


def cap_scenario_verdict(v: dict) -> dict:
    """Protocol: 001s / 001r-s (historical prints) can say unsupported or inconclusive, never supported."""
    if v.get("verdict") != "supported":
        return v
    return dict(verdict="inconclusive", reasons=list(v.get("reasons", [])) + [
        "001s/001r-s is scenario evidence at print resolution: capped at inconclusive by the protocol"])


def verdict_best_case(hi_best: float, hurdle: float, point_known: float, lo_known: float) -> dict:
    """001r-s profitability rule: "unsupported" only if the one-sided 97.5% upper bound of mean net per eligible
    game, with every unresolved attempt at its BEST case, is below the hurdle. Otherwise "inconclusive".
    Never "supported" (scenario tier)."""
    r = [f"known-outcome mean {point_known:+.4g} $/game, lower bound {lo_known:+.4g}",
         f"best-case upper bound {hi_best:+.4g} vs hurdle {hurdle:+.4g}"]
    if hi_best < hurdle:
        return dict(verdict="unsupported", reasons=r + ["even with every unresolved attempt at its best case the upper bound is below the hurdle"])
    return dict(verdict="inconclusive", reasons=r + ["best-case upper bound reaches the hurdle; scenario tier is capped at inconclusive"])


def dev_s(fit_end=None, val=None) -> dict:
    cfg, h = load_cfg()
    ps = part_id(cfg, "s")
    df, sch = load_rows(cfg)
    sp = cfg["splits"]
    fit_end = fit_end or sp["value_fit_end"]
    v0, v1 = val or sp["validation"]
    d = df[df.day <= fit_end]
    specs = fit_value_specs(d)
    da = rows_a(d, cfg)
    fc_spec = T.fit_forecaster(da, "FD", T.fit_prior(da))
    grid = cfg["buffer_grid_dollars_per_lot"]
    pol = [("never_trade", {"kind": "zero"}, 0.0)] + [(f"{fam}@{b}", specs[fam], b) for fam in FAMILIES for b in grid]
    events = _events(sch, v0, v1)
    priors = compute_priors(ROOT)
    res = run_games(events, priors, cfg, fc_spec, pol, {"shot_values": _shot_values()})
    summ = {pid: totals(res, pid) for pid, _, _ in pol}
    chosen = {}
    for fam in FAMILIES:
        best = max(grid, key=lambda b: (round(summ[f"{fam}@{b}"]["net_per_game"], 9), b))
        chosen[fam] = best
    cands = {"never_trade": 0.0, "VB": summ[f"VB@{chosen['VB']}"]["net_per_game"], "VC": summ[f"VC@{chosen['VC']}"]["net_per_game"]}
    bench = max(cands, key=lambda k: (cands[k], k == "never_trade"))
    probe_stats = {s: {"n": int(d[f"y_net_{s}"].notna().sum()), "mean_forced_net": float(d[f"y_net_{s}"].mean()),
                       "no_fill_rate": float((d[f"y_state_{s}"] == "no_fill").mean()),
                       "unknown_rate": float(d[f"y_state_{s}"].isin(["entry_unresolved", "exit_unresolved"]).mean())} for s in ("home", "away")}
    out = {"experiment": ps, "stage": "validation", "tier": "prints", "config_hash": h, "fit_end": fit_end, "validation": [v0, v1],
           "validation_games": len(events), "summary": summ, "chosen_buffer": chosen, "benchmark": bench,
           "forced_probe_training_stats": probe_stats}
    frozen = selection_path(cfg, fit_end, (v0, v1)).endswith(f"selection_{ps}.json")
    os.makedirs(X.RES_DIR, exist_ok=True)
    json.dump(out, open(os.path.join(X.RES_DIR, f"{ps}_validation.json" if frozen else f"{ps}_validation_smoke.json"), "w"), indent=1)
    json.dump({"chosen_buffer": chosen, "benchmark": bench, "challenger": "VD", "config_hash": h, "fit_end": fit_end,
               "validation": [v0, v1]}, open(selection_path(cfg, fit_end, (v0, v1)), "w"), indent=1)
    print("validation games", len(events), "| forced probes:", probe_stats)
    for fam in FAMILIES:
        print(fam, {b: (round(summ[f'{fam}@{b}']['net_per_game'], 3), int(summ[f'{fam}@{b}']['attempts']),
                        int(summ[f'{fam}@{b}']['unresolved'])) for b in grid}, "->", chosen[fam])
    print("benchmark:", bench, cands)
    return out


def _paired(res, a: str, b: str | None, cfg, block_days=1) -> dict:
    ta = table(res, a)
    ta["a"] = ta["value"]
    ta["b"] = table(res, b)["value"].to_numpy() if b else 0.0
    r = bs.paired_day_block_bootstrap(ta, n_boot=cfg["bootstrap"]["n_boot"], seed=cfg["bootstrap"]["seed"], block_days=block_days)
    return {"policy": a, "versus": b or "zero", "block_days": block_days, "mean_net_per_game": r["a"]["point"],
            "lo975": r["a"]["lo_one_sided_975"], "hi975": r["a"]["hi_one_sided_975"], "incremental": r["diff"]["point"],
            "incremental_lo975": r["diff"]["lo_one_sided_975"], "incremental_hi975": r["diff"]["hi_one_sided_975"],
            "n_days": r["a"]["n_days"], "n_games": r["a"]["n_games"]}


def _boot_value(res, pid: str, fn, cfg, block_days=1) -> dict:
    """Day-block bootstrap of a per-game value fn(policy result) for one policy."""
    t = pd.DataFrame([{"day": r["day"], "game_id": r["game_id"], "value": fn(r["policies"][pid])} for r in res])
    b = bs.day_block_bootstrap(t, n_boot=cfg["bootstrap"]["n_boot"], seed=cfg["bootstrap"]["seed"], block_days=block_days)
    return {"point": b["point"], "lo975": b["lo_one_sided_975"], "hi975": b["hi_one_sided_975"], "n_days": b["n_days"], "n_games": b["n_games"]}


def headline(res, pol_ids, chal: str, bench: str, cfg) -> dict:
    """Every headline number of a run: per-policy totals, the challenger against zero and the benchmark (known
    outcomes, unresolved = 0), and the worst- and best-case resolutions of unresolved attempts."""
    summ = {pid: totals(res, pid) for pid in pol_ids}
    prim = _paired(res, chal, None if bench == "never_trade" else bench, cfg)
    vs_zero = _paired(res, chal, None, cfg)
    return {"summary": summ, "primary_vs_benchmark": prim, "primary_vs_zero": vs_zero,
            "worst_case": _boot_value(res, chal, lambda p: p["net"] + p["unres_worst"], cfg),
            "best_case": _boot_value(res, chal, lambda p: p["net"] + p["unres_best"], cfg),
            "others_vs_zero": {p: _paired(res, p, None, cfg) for p in pol_ids if p not in ("never_trade", chal)}}


def _brief_head(name: str, hd: dict, chal: str) -> None:
    s = hd["summary"][chal]
    z, w, b = hd["primary_vs_zero"], hd["worst_case"], hd["best_case"]
    print(f"[{name}] {chal}: net/game ${s['net_per_game']:+.3f} [{z['lo975']:+.3f}, {z['hi975']:+.3f}] worst ${w['point']:+.3f} "
          f"best ${b['point']:+.3f} (best hi {b['hi975']:+.3f}) attempts {int(s['attempts'])} fills {int(s['fills'])} "
          f"lot-eq {s['fills_lot_equiv']:.1f} unresolved {int(s['unresolved'])} ({s['unknown_rate']:.1%})", flush=True)


def sealed_s() -> dict:
    cfg, h = load_cfg()
    ps = part_id(cfg, "s")
    acc = cfg.get("accounting") or {}
    sel = json.load(open(os.path.join(X.EXP_DIR, f"selection_{ps}.json")))
    require_frozen_selection(sel, cfg, h)
    log = ExperimentAccessLog(os.path.join(X.EXP_DIR, "access_log.jsonl"))
    log.require_first_access(ps, h)
    log.record(ps, h, "sealed scenario evaluation")
    df, sch = load_rows(cfg)
    s0, s1 = cfg["splits"]["sealed"]
    d = df[df.day < s0]
    specs = fit_value_specs(d)
    da = rows_a(d, cfg)
    fc_spec = T.fit_forecaster(da, "FD", T.fit_prior(da))
    os.makedirs(X.MODEL_DIR, exist_ok=True)
    sv = _shot_values()
    for k, v in specs.items():
        json.dump(v, open(os.path.join(X.MODEL_DIR, f"{k}.json"), "w"), indent=1)
    if acc:
        # the live policies (runmon.policies) read the forecaster and shot values from the same folder
        json.dump(fc_spec, open(os.path.join(X.MODEL_DIR, "FD.json"), "w"), indent=1)
        json.dump(sv, open(os.path.join(X.MODEL_DIR, "shot_values.json"), "w"), indent=1)
    buf, bench = sel["chosen_buffer"], sel["benchmark"]
    pol = [("never_trade", {"kind": "zero"}, 0.0)] + [(fam, specs[fam], buf[fam]) for fam in FAMILIES]
    pids = [p for p, _, _ in pol]
    events = _events(sch, s0, s1)
    priors = compute_priors(ROOT)
    chal = sel["challenger"]
    print("sealed games", len(events), flush=True)
    res = run_games(events, priors, cfg, fc_spec, pol, {"shot_values": sv, "outcomes": True})
    base = headline(res, pids, chal, bench, cfg)
    _brief_head("base", base, chal)
    summ, prim, vs_zero = base["summary"], base["primary_vs_benchmark"], base["primary_vs_zero"]
    sens = {"three_day_blocks": _paired(res, chal, None, cfg, cfg["bootstrap"]["block_days_sensitivity"]),
            "leave_out": bs.leave_out_sensitivity(table(res, chal), seed=cfg["bootstrap"]["seed"])}
    if not acc:
        sens["other_policies_vs_zero"] = {p: _paired(res, p, None, cfg) for p in ("VB", "VC", "VP")}
    # print-match stress: the same policies and the same games, every headline number recomputed
    match_stress = {}
    for m in cfg["execution"].get("stress_print_match") or []:
        r2 = run_games(events, priors, cfg, fc_spec, pol, {"shot_values": sv, "print_match": m})
        match_stress[m] = headline(r2, pids, chal, bench, cfg)
        _brief_head(f"match={m}", match_stress[m], chal)
    stress = {}
    two = [("never_trade", {"kind": "zero"}, 0.0), (chal, specs[chal], buf[chal])]
    keys = ("net_per_game", "net_worst", "net_best", "attempts", "fills", "fills_lot_equiv", "fill_rate", "net_per_contract",
            "unresolved", "unknown_rate")
    for dly in cfg["execution"]["stress_pbp_extra_delay_s"]:
        r2 = run_games(events, priors, cfg, fc_spec, two, {"shot_values": sv, "pbp_delay_s": dly})
        t2 = totals(r2, chal)
        stress[f"pbp_delay_{dly}s"] = dict({k: t2[k] for k in keys}, vs_zero=_paired(r2, chal, None, cfg))
        print(f"[delay {dly}s] net/game {t2['net_per_game']:+.3f} attempts {int(t2['attempts'])} unresolved {int(t2['unresolved'])}", flush=True)
    r2 = run_games(events, priors, cfg, fc_spec, two, {"shot_values": sv, "grid_micro": cfg["fees"]["stress_grid_micro"]})
    stress["non_direct_fee_rounding"] = {k: totals(r2, chal)[k] for k in keys}
    r2 = run_games(events, priors, cfg, fc_spec, two, {"shot_values": sv, "lot": cfg["market_target"]["sensitivity_lot_contracts"]})
    stress["one_contract_lot"] = {k: totals(r2, chal)[k] for k in keys}
    t = summ[chal]
    allowed, max_v, why = tier_allows_verdict("prints", "backfill", "net_paper_profitability")
    fills_for_minimum = t["fills_lot_equiv"] if acc.get("fill_minimum") == "lot_equivalent" else t["fills"]
    ok, why_n = minimum_sample_ok(t["days"], t["games"], fills_for_minimum)
    eb, eb_msg = bs.enough_blocks(t["days"])
    hd = cfg["hurdles"]
    if acc.get("verdict_rule") == "best_case_upper_bound":
        verdict = verdict_best_case(base["best_case"]["hi975"], hd["net_dollars_per_eligible_game"], vs_zero["mean_net_per_game"], vs_zero["lo975"])
        verdict_stress = {m: verdict_best_case(v["best_case"]["hi975"], hd["net_dollars_per_eligible_game"],
                                               v["primary_vs_zero"]["mean_net_per_game"], v["primary_vs_zero"]["lo975"])
                          for m, v in match_stress.items()}
    else:
        verdict = verdict_two_bounds(vs_zero["lo975"], prim["incremental_lo975"], vs_zero["mean_net_per_game"], prim["incremental"],
                                     hd["net_dollars_per_eligible_game"], hd["incremental_dollars_per_eligible_game"], ok, eb, max_v,
                                     hi_profit=vs_zero["hi975"], hi_incremental=prim["incremental_hi975"])
        verdict_stress = {}
    verdict = cap_scenario_verdict(verdict)
    # incremental price prediction at print resolution: does context/structure add to the market's own features?
    m_tr = d[d.eligible_market & (d.b_valid == 1.0) & d.y_dmid_120.notna()]
    te = df[(df.day >= s0) & (df.day <= s1) & df.eligible_market & (df.b_valid == 1.0) & df.y_dmid_120.notna()]
    from sklearn.linear_model import Ridge
    pp = {}
    for fam in ("VB", "VC", "VD"):
        prep = T.make_prep(m_tr, T.FEATURE_SETS[fam])
        r = Ridge(alpha=T.RIDGE_ALPHA).fit(T.design(m_tr, prep), m_tr.y_dmid_120.to_numpy(float))
        pp[fam] = (te.y_dmid_120.to_numpy(float) - r.predict(T.design(te, prep))) ** 2
    pp["zero"] = te.y_dmid_120.to_numpy(float) ** 2
    def pair_pp(a, b):
        g = pd.DataFrame({"day": te.day.to_numpy(), "game_id": te.game_id.to_numpy(), "a": pp[a], "b": pp[b]}).groupby(["day", "game_id"], as_index=False).mean()
        r = bs.paired_day_block_bootstrap(g, n_boot=cfg["bootstrap"]["n_boot"], seed=cfg["bootstrap"]["seed"])
        return {"benchmark": a, "challenger": b, "mse_bench_pips2": r["a"]["point"], "mse_chal_pips2": r["b"]["point"], "improvement": r["diff"]["point"],
                "lo975": r["diff"]["lo_one_sided_975"], "hi975": r["diff"]["hi_one_sided_975"], "n_games": r["diff"]["n_games"], "n_days": r["diff"]["n_days"],
                "relative": r["diff"]["point"] / r["a"]["point"]}
    price = {"rows": int(len(te)), "VB_vs_VD": pair_pp("VB", "VD"), "VB_vs_VC": pair_pp("VB", "VC"), "zero_vs_VB": pair_pp("zero", "VB"),
             "note": "mid-price change over 120 s from the print quote; independent of the print-match fill rule"}
    pv = price["VB_vs_VD"]
    price["verdict"] = cap_scenario_verdict(verdict_forecast(pv["improvement"], pv["lo975"], pv["hi975"], pv["n_games"], pv["n_days"]))
    trades = [dict(t, game_id=r["game_id"]) for r in res for t in r["policies"][chal]["trades"]]
    texts = {k: v for r in res for k, v in r.get("decisions_sample", {}).items() if k.endswith(":" + chal)}
    out = {"experiment": ps, "stage": "sealed", "tier": "prints", "origin": "backfill", "label": "SCENARIO, not a result",
           "config_hash": h, "sealed_games": len(events), "scheduled_in_period": int(((sch.game_date >= s0) & (sch.game_date <= s1)).sum()),
           "pbp_extra_delay_s": cfg["execution"].get("pbp_extra_delay_s", 0),
           "print_match": cfg["execution"].get("print_match", "first_after"),
           "buffers": buf, "benchmark": bench, "challenger": chal, "summary": summ, "primary_vs_benchmark": prim, "primary_vs_zero": vs_zero,
           "worst_case": base["worst_case"], "best_case": base["best_case"], "others_vs_zero": base["others_vs_zero"],
           "print_match_stress": match_stress, "verdict_under_print_match_stress": verdict_stress,
           "sensitivity": sens, "stress": stress, "verdict": verdict, "tier_rule": why, "sample_rule": why_n,
           "fills_for_minimum": fills_for_minimum, "blocks": eb_msg,
           "price_prediction": price, "challenger_trades": trades, "challenger_decision_texts": texts}
    json.dump(out, open(os.path.join(X.RES_DIR, f"{ps}_sealed.json"), "w"), indent=1, default=str)
    for pid in summ:
        s = summ[pid]
        print(f"  {pid}: net/game ${s['net_per_game']:+.3f} attempts {int(s['attempts'])} fills {int(s['fills'])} nofill {int(s['no_fill'])} "
              f"unres {int(s['unresolved'])} net/contract ${s['net_per_contract']:+.4f}")
    print("vs zero", vs_zero); print("vs bench", prim); print("verdict", verdict); print("stress", stress); print("price", price)
    return out
