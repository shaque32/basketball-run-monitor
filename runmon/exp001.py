"""Experiment 001 / 001r runner. See experiments/<id>/protocol.md.

  python -m runmon.exp001 [--exp experiments/001r] dev-a      development folds, selects the forecast benchmark
  python -m runmon.exp001 [--exp experiments/001r] sealed-a   one sealed evaluation of the forecast (refuses twice)
  python -m runmon.exp001 [--exp experiments/001r] dev-s      fit value models, choose buffers and benchmark
  python -m runmon.exp001 [--exp experiments/001r] sealed-s   one sealed scenario evaluation (refuses twice)

`--exp` names the experiment directory (default experiments/001). Each directory has its own config.yaml,
protocol.md, access_log.jsonl, models/, results/ and selection files; config.yaml may name its dataset
(`dataset:`), its part ids (`ids: {a: ..., s: ...}`) and its forecast label (`basketball_target.label`).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys

import numpy as np
import pandas as pd
import yaml

from .eval import bootstrap as bs
from .eval import metrics as M
from .eval.guards import ExperimentAccessLog, assert_empirical
from .eval.scorecard import verdict_forecast
from .models import train as T

EXP_DIR = "experiments/001"
RES_DIR = os.path.join(EXP_DIR, "results")
MODEL_DIR = os.path.join(EXP_DIR, "models")
DATASET = "data/derived/dataset_001.parquet"
ROOT = "data/raw/kalshi"


def use_experiment(exp_dir: str) -> None:
    """Point every path of this module (and of exp001s) at one experiment directory."""
    global EXP_DIR, RES_DIR, MODEL_DIR, DATASET
    EXP_DIR = exp_dir.rstrip("/")
    RES_DIR = os.path.join(EXP_DIR, "results")
    MODEL_DIR = os.path.join(EXP_DIR, "models")
    cfg = yaml.safe_load(open(os.path.join(EXP_DIR, "config.yaml"), "rb").read())
    DATASET = cfg.get("dataset") or "data/derived/dataset_001.parquet"


def load_cfg() -> tuple[dict, str]:
    raw = open(os.path.join(EXP_DIR, "config.yaml"), "rb").read()
    return yaml.safe_load(raw), hashlib.sha256(raw).hexdigest()[:16]


def part_id(cfg: dict, part: str) -> str:
    """Experiment part id: "001a"/"001s" for experiment 001, or what config.yaml names under `ids`."""
    ids = cfg.get("ids") or {}
    return ids.get(part) or f"{cfg.get('experiment_id', '001')}{part}"


LABELS = {"C": {"y_margin": "y_margin_c", "y_home6": "y_home6_c", "y_away6": "y_away6_c", "y_complete": "y_complete_c",
                "y_first_hit": "y_first_hit_c", "y_gave_back": "y_gave_back_c"}}


def schedule() -> pd.DataFrame:
    from .backfill import build_schedule_table

    return pd.DataFrame(build_schedule_table(ROOT))


def load_rows(cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_parquet(DATASET)
    sch = schedule()
    u = cfg["universe"]
    sch = sch[(sch.game_date >= u["first_game_date"]) & (sch.game_date <= u["last_game_date"])]
    df = df.merge(sch[["event_ticker", "eligible_basketball", "eligible_market"]], left_on="game_id", right_on="event_ticker", how="inner")
    df["day"] = df["date"]
    return df, sch


def rows_a(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    lab = (cfg.get("basketball_target") or {}).get("label")
    if lab:                                   # e.g. "C": the forecast target columns are the variant's
        df = df.copy()
        for k, v in LABELS[lab].items():
            df[k] = df[v]
    d = df[df.eligible_basketball & (df.a_n_poss >= cfg["decision"]["min_confirmed_possessions"]) & (df.y_complete == True)].copy()  # noqa: E712
    d["y_home6"] = d["y_home6"].astype(bool)
    d["y_away6"] = d["y_away6"].astype(bool)
    d["y_margin"] = d["y_margin"].astype(float)
    return d


def fit_all_a(train: pd.DataFrame) -> dict:
    prior = T.fit_prior(train)
    specs = {"F0": prior}
    for s in ("FA", "FC", "FD"):
        specs[s] = T.fit_forecaster(train, s, prior)
    specs["FG"] = T.fit_gbt(train, "FD")
    return specs


def predict_all_a(test: pd.DataFrame, specs: dict) -> dict:
    return {k: (T.predict_gbt(test, v) if k == "FG" else T.np_predict_forecaster(test, v)) for k, v in specs.items()}


def row_losses(test: pd.DataFrame, pred: dict) -> pd.DataFrame:
    yh, ya, y = test.y_home6.to_numpy(float), test.y_away6.to_numpy(float), test.y_margin.to_numpy(float)
    return pd.DataFrame({"game_id": test.game_id.to_numpy(), "day": test.day.to_numpy(),
                         "brier2": 0.5 * ((pred["p_home6"] - yh) ** 2 + (pred["p_away6"] - ya) ** 2),
                         "se": (pred["mean"] - y) ** 2, "ae": np.abs(pred["mean"] - y)})


def metrics_a(test: pd.DataFrame, pred: dict) -> dict:
    yh, ya, y = test.y_home6.to_numpy(float), test.y_away6.to_numpy(float), test.y_margin.to_numpy(float)
    cov = M.interval_coverage(y, pred["lo"], pred["hi"])
    return {"n_rows": int(len(test)), "n_games": int(test.game_id.nunique()), "n_days": int(test.day.nunique()),
            "brier_home6": M.brier(yh, pred["p_home6"]), "brier_away6": M.brier(ya, pred["p_away6"]),
            "brier2": 0.5 * (M.brier(yh, pred["p_home6"]) + M.brier(ya, pred["p_away6"])),
            "rmse": M.rmse(y, pred["mean"]), "mae": M.mae(y, pred["mean"]), "bias": M.bias(y, pred["mean"]),
            "crps": float(np.mean([M.crps_normal(a, b, c) for a, b, c in zip(y[:20000], pred["mean"][:20000], pred["sd"][:20000])])),
            "coverage80": cov, "ece_home6": M.expected_calibration_error(yh, pred["p_home6"]),
            "ece_away6": M.expected_calibration_error(ya, pred["p_away6"]),
            "base_rate_home6": float(yh.mean()), "base_rate_away6": float(ya.mean())}


def paired(test, preds, bench: str, chal: str, cfg: dict, metric: str = "brier2", block_days: int = 1) -> dict:
    a, b = row_losses(test, preds[bench]), row_losses(test, preds[chal])
    g = pd.DataFrame({"game_id": a.game_id, "day": a.day, "a": a[metric], "b": b[metric]}).groupby(["day", "game_id"], as_index=False).mean()
    r = bs.paired_day_block_bootstrap(g, n_boot=cfg["bootstrap"]["n_boot"], seed=cfg["bootstrap"]["seed"], block_days=block_days)
    return {"benchmark": bench, "challenger": chal, "metric": metric, "block_days": block_days,
            "improvement_point": r["diff"]["point"], "improvement_lo975": r["diff"]["lo_one_sided_975"],
            "improvement_hi975": r["diff"]["hi_one_sided_975"], "bench_loss": r["a"]["point"], "chal_loss": r["b"]["point"],
            "n_days": r["diff"]["n_days"], "n_games": r["diff"]["n_games"]}


def dev_a() -> dict:
    cfg, h = load_cfg()
    df, sch = load_rows(cfg)
    d = rows_a(df, cfg)
    assert_empirical(["backfill"])
    sp = cfg["splits"]
    bounds = sp["dev_fold_starts"] + [(dt.date.fromisoformat(sp["dev_end"]) + dt.timedelta(days=1)).isoformat()]
    oof_test, oof_pred = [], {}
    for lo, hi in zip(bounds[:-1], bounds[1:]):
        tr, te = d[d.day < lo], d[(d.day >= lo) & (d.day < hi)]
        assert tr.day.max() < te.day.min() and not set(tr.game_id) & set(te.game_id)
        specs = fit_all_a(tr)
        pr = predict_all_a(te, specs)
        oof_test.append(te)
        for k, v in pr.items():
            for kk, vv in v.items():
                oof_pred.setdefault(k, {}).setdefault(kk, []).append(vv)
    te = pd.concat(oof_test)
    preds = {k: {kk: np.concatenate(vv) for kk, vv in v.items()} for k, v in oof_pred.items()}
    met = {k: metrics_a(te, v) for k, v in preds.items()}
    cands = cfg["forecast_models"]["benchmark_candidates"]
    bench = min(cands, key=lambda k: met[k]["brier2"])
    out = {"experiment": part_id(cfg, "a"), "stage": "development_oof", "label": (cfg.get("basketball_target") or {}).get("label", "001"), "config_hash": h, "metrics": met, "selected_benchmark": bench,
           "primary_challenger": cfg["forecast_models"]["primary_challenger"],
           "dev_paired": [paired(te, preds, bench, c, cfg) for c in ("FD", "FG", "FC", "FA") if c != bench],
           "eligible_games_total": int(sch.eligible_basketball.sum()), "scheduled_games": int(len(sch))}
    os.makedirs(RES_DIR, exist_ok=True)
    pa = part_id(cfg, "a")
    json.dump(out, open(os.path.join(RES_DIR, f"{pa}_dev.json"), "w"), indent=1)
    json.dump({"benchmark": bench, "challenger": out["primary_challenger"], "config_hash": h},
              open(os.path.join(EXP_DIR, f"selection_{pa}.json"), "w"), indent=1)
    return out


def sealed_a() -> dict:
    cfg, h = load_cfg()
    pa = part_id(cfg, "a")
    sel = json.load(open(os.path.join(EXP_DIR, f"selection_{pa}.json")))
    assert sel["config_hash"] == h, "configuration changed after selection: start a new experiment id"
    log = ExperimentAccessLog(os.path.join(EXP_DIR, "access_log.jsonl"))
    log.require_first_access(pa, h)
    log.record(pa, h, "sealed evaluation")
    df, sch = load_rows(cfg)
    d = rows_a(df, cfg)
    s0, s1 = cfg["splits"]["sealed"]
    tr, te = d[d.day < s0], d[(d.day >= s0) & (d.day <= s1)]
    assert tr.day.max() < te.day.min() and not set(tr.game_id) & set(te.game_id)
    specs = fit_all_a(tr)
    os.makedirs(MODEL_DIR, exist_ok=True)
    for k in ("F0", "FA", "FC", "FD"):
        json.dump(specs[k], open(os.path.join(MODEL_DIR, f"{k}.json"), "w"), indent=1)
    preds = predict_all_a(te, specs)
    met = {k: metrics_a(te, v) for k, v in preds.items()}
    bench, chal = sel["benchmark"], sel["challenger"]
    prim = paired(te, preds, bench, chal, cfg)
    rel = prim["improvement_point"] / prim["bench_loss"]
    v = verdict_forecast(prim["improvement_point"], prim["improvement_lo975"], prim["improvement_hi975"], prim["n_games"], prim["n_days"])
    out = {"experiment": pa, "stage": "sealed", "label": (cfg.get("basketball_target") or {}).get("label", "001"), "config_hash": h, "train_rows": int(len(tr)), "train_games": int(tr.game_id.nunique()),
           "metrics": met, "primary": prim, "relative_improvement": rel,
           "practically_relevant": bool(rel >= cfg["hurdles"]["forecast_relative_brier_improvement"]), "verdict": v,
           "secondary": [paired(te, preds, bench, chal, cfg, metric="se"), paired(te, preds, bench, chal, cfg, block_days=cfg["bootstrap"]["block_days_sensitivity"]),
                         paired(te, preds, "F0", chal, cfg), paired(te, preds, "FA", chal, cfg), paired(te, preds, bench, "FG", cfg), paired(te, preds, "F0", "FA", cfg)],
           "calibration_home6": M.calibration_table(te.y_home6.to_numpy(float), preds[chal]["p_home6"]),
           "gave_back": {"first_hit_rows": int(te.y_first_hit.notna().sum()), "gave_back_rate": float(te.y_gave_back.dropna().astype(float).mean())},
           "sealed_games": int(te.game_id.nunique()), "sealed_days": int(te.day.nunique())}
    json.dump(out, open(os.path.join(RES_DIR, f"{pa}_sealed.json"), "w"), indent=1, default=str)
    return out


def _brief(o: dict) -> None:
    for k, m in o["metrics"].items():
        print(f"  {k}: brier2={m['brier2']:.5f} rmse={m['rmse']:.4f} mae={m['mae']:.4f} cov80={m['coverage80']} rows={m['n_rows']} games={m['n_games']} days={m['n_days']}")


def main(argv: list[str]) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m runmon.exp001")
    ap.add_argument("--exp", default="experiments/001", help="experiment directory (default experiments/001)")
    ap.add_argument("cmd", choices=["dev-a", "sealed-a", "dev-s", "sealed-s"])
    a = ap.parse_args(argv)
    from runmon import exp001 as M      # the importable module, shared with exp001s (not __main__)

    M.use_experiment(a.exp)
    if a.cmd == "dev-a":
        o = M.dev_a(); _brief(o); print("benchmark:", o["selected_benchmark"]); [print(" ", p) for p in o["dev_paired"]]
    elif a.cmd == "sealed-a":
        o = M.sealed_a(); _brief(o); print("PRIMARY", o["primary"]); print("relative", o["relative_improvement"], o["verdict"])
        [print(" ", p) for p in o["secondary"]]
    else:
        from runmon import exp001s
        getattr(exp001s, a.cmd.replace("-", "_"))()


if __name__ == "__main__":
    main(sys.argv[1:])
