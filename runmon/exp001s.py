"""Experiment 001s: price scenario on historical trade prints. Scenario tier only.

Every number produced here is a conditional scenario under the fill and timing
assumptions in experiments/001/protocol.md. It can show that an idea fails. It
cannot show that a paper edge exists; that needs forward-recorded books (001b).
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
from .execution import ExecConfig
from .exp001 import EXP_DIR, MODEL_DIR, RES_DIR, ROOT, load_cfg, load_rows, rows_a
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
    records = build_records(raw, priors.get(ev, {}), pbp_delay_ns=int(opt.get("pbp_delay_s", 0) * NS))
    ex = exec_cfg_from(cfg, opt.get("lot"))
    fee = KalshiTakerFee(grid_micro=opt.get("grid_micro", cfg["fees"]["grid_micro"]))
    fc = load_forecaster(fc_spec)
    pols = []
    for pid, vspec, buf in pol_specs:
        scale = ex.lot_centi / 1000
        pols.append(Policy(policy_cfg(cfg, pid, buf * scale, never=vspec.get("kind") == "zero"), fc, load_value_model(vspec), ex, fee))
    res = run_replay(records, pols, ex, fee, liquidity_mode="prints",
                     state_kwargs={"print_window_ns": cfg["execution"]["print_window_s"] * NS, "shot_values": opt.get("shot_values")},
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
            "contracts": sum(a.qty_bought for a in filled) / 100, "capital": sum(a.cost_micro for a in filled) / 1e6,
            "exposure_s": sum(((a.exit_done_ns or a.fill_ns) - a.fill_ns) / 1e9 for a in filled if a.fill_ns),
            "turnover": sum(a.cost_micro + a.proceeds_micro for a in filled) / 1e6,
            "trades": [{"decision_id": a.decision_id, "side": a.side, "state": a.state, "reason": a.reason, "cap": a.cap_pips,
                        "entry": a.entry_fills[0][0] if a.entry_fills else None, "exit": a.exit_fills[0][0] if a.exit_fills else None,
                        "net": None if a.net_micro is None else a.net_micro / 1e6, "exit_class": a.exit_class,
                        "fill_ns": a.fill_ns} for a in atts]}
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
            "unres_worst", "unres_best", "contracts", "capital", "exposure_s", "turnover")
    t = {k: float(sum(r["policies"][pid][k] for r in results)) for k in keys}
    n = len(results)
    t.update(games=n, days=len({r["day"] for r in results}), net_per_game=t["net"] / max(1, n),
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
    return {k: v for k, v in json.load(open("data/derived/dataset_001.parquet.meta.json"))["shot_values"].items() if k in ("fg2", "fg3", "ft")}


def _events(sch: pd.DataFrame, lo: str, hi: str) -> list[str]:
    s = sch[sch.eligible_market & (sch.game_date >= lo) & (sch.game_date <= hi)]
    return sorted(s.event_ticker)


def selection_path(cfg: dict, fit_end: str, val) -> str:
    """Where a buffer/benchmark selection is written. Only a run on the frozen fit and validation
    blocks may write the file the sealed run reads; anything else (smoke tests) goes to a side file."""
    sp = cfg["splits"]
    frozen = fit_end == sp["value_fit_end"] and list(val) == list(sp["validation"])
    return os.path.join(EXP_DIR, "selection_001s.json" if frozen else "selection_001s_smoke.json")


def require_frozen_selection(sel: dict, cfg: dict, h: str) -> None:
    """The sealed run may only use a selection made with this configuration on the frozen blocks."""
    sp = cfg["splits"]
    assert sel.get("config_hash") == h, "configuration changed after selection: start a new experiment id"
    assert sel.get("fit_end") == sp["value_fit_end"] and list(sel.get("validation") or []) == list(sp["validation"]), \
        "selection_001s.json was not made on the frozen validation block: run dev-s with the protocol dates first"


def cap_scenario_verdict(v: dict) -> dict:
    """Protocol: 001s (historical prints) can say unsupported or inconclusive, never supported."""
    if v.get("verdict") != "supported":
        return v
    return dict(verdict="inconclusive", reasons=list(v.get("reasons", [])) + [
        "001s is scenario evidence at print resolution: capped at inconclusive by the protocol"])


def dev_s(fit_end=None, val=None) -> dict:
    cfg, h = load_cfg()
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
    out = {"experiment": "001s", "stage": "validation", "tier": "prints", "config_hash": h, "fit_end": fit_end, "validation": [v0, v1],
           "validation_games": len(events), "summary": summ, "chosen_buffer": chosen, "benchmark": bench,
           "forced_probe_training_stats": probe_stats}
    os.makedirs(RES_DIR, exist_ok=True)
    frozen = selection_path(cfg, fit_end, (v0, v1)).endswith("selection_001s.json")
    json.dump(out, open(os.path.join(RES_DIR, "001s_validation.json" if frozen else "001s_validation_smoke.json"), "w"), indent=1)
    json.dump({"chosen_buffer": chosen, "benchmark": bench, "challenger": "VD", "config_hash": h, "fit_end": fit_end,
               "validation": [v0, v1]}, open(selection_path(cfg, fit_end, (v0, v1)), "w"), indent=1)
    print("validation games", len(events), "| forced probes:", probe_stats)
    for fam in FAMILIES:
        print(fam, {b: (round(summ[f'{fam}@{b}']['net_per_game'], 3), int(summ[f'{fam}@{b}']['attempts'])) for b in grid}, "->", chosen[fam])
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


def sealed_s() -> dict:
    cfg, h = load_cfg()
    sel = json.load(open(os.path.join(EXP_DIR, "selection_001s.json")))
    require_frozen_selection(sel, cfg, h)
    log = ExperimentAccessLog(os.path.join(EXP_DIR, "access_log.jsonl"))
    log.require_first_access("001s", h)
    log.record("001s", h, "sealed scenario evaluation")
    df, sch = load_rows(cfg)
    s0, s1 = cfg["splits"]["sealed"]
    d = df[df.day < s0]
    specs = fit_value_specs(d)
    da = rows_a(d, cfg)
    fc_spec = T.fit_forecaster(da, "FD", T.fit_prior(da))
    os.makedirs(MODEL_DIR, exist_ok=True)
    for k, v in specs.items():
        json.dump(v, open(os.path.join(MODEL_DIR, f"{k}.json"), "w"), indent=1)
    buf, bench = sel["chosen_buffer"], sel["benchmark"]
    pol = [("never_trade", {"kind": "zero"}, 0.0)] + [(fam, specs[fam], buf[fam]) for fam in FAMILIES]
    events = _events(sch, s0, s1)
    priors = compute_priors(ROOT)
    sv = _shot_values()
    res = run_games(events, priors, cfg, fc_spec, pol, {"shot_values": sv, "outcomes": True})
    summ = {pid: totals(res, pid) for pid, _, _ in pol}
    chal = sel["challenger"]
    prim = _paired(res, chal, None if bench == "never_trade" else bench, cfg)
    vs_zero = _paired(res, chal, None, cfg)
    sens = {"three_day_blocks": _paired(res, chal, None, cfg, cfg["bootstrap"]["block_days_sensitivity"]),
            "leave_out": bs.leave_out_sensitivity(table(res, chal), seed=cfg["bootstrap"]["seed"]),
            "other_policies_vs_zero": {p: _paired(res, p, None, cfg) for p in ("VB", "VC", "VP")}}
    stress = {}
    two = [("never_trade", {"kind": "zero"}, 0.0), (chal, specs[chal], buf[chal])]
    for dly in cfg["execution"]["stress_pbp_extra_delay_s"]:
        r2 = run_games(events, priors, cfg, fc_spec, two, {"shot_values": sv, "pbp_delay_s": dly})
        stress[f"pbp_delay_{dly}s"] = {k: totals(r2, chal)[k] for k in ("net_per_game", "attempts", "fills", "fill_rate", "net_per_contract")}
    r2 = run_games(events, priors, cfg, fc_spec, two, {"shot_values": sv, "grid_micro": cfg["fees"]["stress_grid_micro"]})
    stress["non_direct_fee_rounding"] = {k: totals(r2, chal)[k] for k in ("net_per_game", "attempts", "fills", "net_per_contract")}
    r2 = run_games(events, priors, cfg, fc_spec, two, {"shot_values": sv, "lot": cfg["market_target"]["sensitivity_lot_contracts"]})
    stress["one_contract_lot"] = {k: totals(r2, chal)[k] for k in ("net_per_game", "attempts", "fills", "net_per_contract")}
    t = summ[chal]
    allowed, max_v, why = tier_allows_verdict("prints", "backfill", "net_paper_profitability")
    ok, why_n = minimum_sample_ok(t["days"], t["games"], t["fills"])
    eb, eb_msg = bs.enough_blocks(t["days"])
    hd = cfg["hurdles"]
    verdict = verdict_two_bounds(vs_zero["lo975"], prim["incremental_lo975"], vs_zero["mean_net_per_game"], prim["incremental"],
                                 hd["net_dollars_per_eligible_game"], hd["incremental_dollars_per_eligible_game"], ok, eb, max_v,
                                 hi_profit=vs_zero["hi975"], hi_incremental=prim["incremental_hi975"])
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
    price = {"rows": int(len(te)), "VB_vs_VD": pair_pp("VB", "VD"), "VB_vs_VC": pair_pp("VB", "VC"), "zero_vs_VB": pair_pp("zero", "VB")}
    pv = price["VB_vs_VD"]
    price["verdict"] = cap_scenario_verdict(verdict_forecast(pv["improvement"], pv["lo975"], pv["hi975"], pv["n_games"], pv["n_days"]))
    trades = [dict(t, game_id=r["game_id"]) for r in res for t in r["policies"][chal]["trades"]]
    texts = {k: v for r in res for k, v in r.get("decisions_sample", {}).items() if k.endswith(":" + chal)}
    out = {"experiment": "001s", "stage": "sealed", "tier": "prints", "origin": "backfill", "label": "SCENARIO, not a result",
           "config_hash": h, "sealed_games": len(events), "scheduled_in_period": int(((sch.game_date >= s0) & (sch.game_date <= s1)).sum()),
           "buffers": buf, "benchmark": bench, "challenger": chal, "summary": summ, "primary_vs_benchmark": prim, "primary_vs_zero": vs_zero,
           "sensitivity": sens, "stress": stress, "verdict": verdict, "tier_rule": why, "sample_rule": why_n, "blocks": eb_msg,
           "price_prediction": price, "challenger_trades": trades, "challenger_decision_texts": texts}
    json.dump(out, open(os.path.join(RES_DIR, "001s_sealed.json"), "w"), indent=1, default=str)
    print("sealed games", len(events))
    for pid in summ:
        s = summ[pid]
        print(f"  {pid}: net/game ${s['net_per_game']:+.3f} attempts {int(s['attempts'])} fills {int(s['fills'])} nofill {int(s['no_fill'])} "
              f"unres {int(s['entry_unresolved'] + s['exit_unresolved'])} net/contract ${s['net_per_contract']:+.4f}")
    print("vs zero", vs_zero); print("vs bench", prim); print("verdict", verdict); print("stress", stress); print("price", price)
    return out
