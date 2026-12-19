"""Decision-level dataset from historical games: features as received, labels from outcomes.

Each row is one automatic decision instant (a newly confirmed possession end). Feature
columns come from `GameState.features` during a receipt-order pass, exactly as in replay.
Label columns (prefix y_) are computed afterwards from the adjudicated feed and from the
frozen execution rule applied as a forced probe on each side. Labels are never features.
"""
from __future__ import annotations

import math
import os
from multiprocessing import Pool

from .backfill import build_records, compute_priors, iter_event_dirs, load_raw_game, ticker_date
from .execution import ExecConfig, PaperBroker
from .fees import KalshiTakerFee
from .outcomes import adjudicated_possessions, basketball_outcome, basketball_outcome_fresh, begun_after, visible_overlap
from .state import GameState

NS = 1_000_000_000


def probe(tape, gid: str, side: str, cap: int, decision_ns: int, exec_cfg: ExecConfig, fee, result, settled_ns):
    """Forced round-trip attempt under the frozen execution rule. Returns (state, net_micro | None, attempt)."""
    b = PaperBroker(exec_cfg, fee, "probe")
    a = b.submit_entry(gid, "probe", side, cap, decision_ns, tier="prints")
    if a.state == "rejected":
        return a.state, None, a
    b.advance(gid, tape, 1 << 62)
    if b.busy(gid):
        b.settle(gid, result, settled_ns)
    return a.state, a.net_micro, a


def game_rows(args) -> list[dict]:
    event_dir, priors, opt = args
    raw = load_raw_game(event_dir)
    ev = os.path.basename(event_dir.rstrip("/"))
    pri = priors.get(ev, {})
    try:
        records = build_records(raw, pri, pbp_delay_ns=int(opt.get("pbp_delay_s", 0) * NS),
                                include_trades=opt.get("trades", True))
    except Exception as e:  # unmappable game
        return [{"game_id": ev, "error": f"{type(e).__name__}: {e}"}]
    st = GameState("prints", print_window_ns=int(opt.get("print_window_s", 3) * NS),
                   shot_values=opt.get("shot_values"), print_match=opt.get("print_match", "first_after"))
    rows = []
    seen: list[tuple[int, int]] = []      # score shown at each decision (label bookkeeping only)
    begun: list[int] = []                 # possessions after the trigger already under way at each decision
    for rec in records:
        trig = st.on_record(rec)
        if trig is None:
            continue
        f = st.features(rec.recv_ns)
        p = trig.possession
        row = {"game_id": ev, "date": ticker_date(ev), "record_n": rec.n, "recv_ns": rec.recv_ns,
               "end_play_id": p.end_play_id, "end_seq": p.end_seq, "poss_idx": trig.idx, "provider": st.meta.provider}
        row.update({k: v for k, v in f.items() if k != "feature_version"})
        for side in ("home", "away"):
            q = st.liq.quote(side, rec.recv_ns)
            row[f"q_{side}_ask"], row[f"q_{side}_bid"], row[f"q_{side}_valid"] = q.ask, q.bid, q.valid
        rows.append(row)
        seen.append(st.score())
        begun.append(begun_after(st.red.possessions, trig.idx))
    adj = adjudicated_possessions(records)
    last = records[-1].recv_ns
    st.tape.ended_ns = last
    has_tape = bool(st.tape.t["yes"]) and bool(st.tape.t["no"])
    exec_cfg = ExecConfig(lot_centi=int(opt.get("lot", 10)) * 100, outbound_ns=int(opt.get("outbound_ms", 250)) * 1_000_000)
    fee = KalshiTakerFee(grid_micro=int(opt.get("grid_micro", 100)))
    compute_ns = int(opt.get("compute_ms", 50)) * 1_000_000
    for row, (seen_h, seen_a), n_begun in zip(rows, seen, begun):
        lab = basketball_outcome(adj, row["end_play_id"], row["end_seq"])
        # label variant C (001r): window starts at the first possession not yet begun at the decision
        labc = basketball_outcome_fresh(adj, lab["after_idx"], n_begun)
        row["y_complete_c"] = labc["complete"]
        row["y_margin_c"] = labc["margin"]
        row["y_home6_c"] = labc["home_run6"]
        row["y_away6_c"] = labc["away_run6"]
        row["y_offset_c"] = labc["offset"]
        row["y_first_hit_c"] = labc["first_hit"]
        row["y_gave_back_c"] = labc["gave_back"]
        # points of the window already on the scoreboard at the decision (the confirming event was a score)
        ov = visible_overlap(adj, lab["after_idx"], seen_h, seen_a)
        row["y_seen_margin"], row["y_seen_points"] = ov["seen_margin"], ov["seen_points"]
        mu = lab["margin"] - ov["seen_margin"] if lab["complete"] else None
        row["y_margin_unseen"] = mu
        row["y_home6_unseen"] = (mu >= 6) if mu is not None else None
        row["y_away6_unseen"] = (mu <= -6) if mu is not None else None
        row["y_complete"] = lab["complete"]
        row["y_margin"] = lab["margin"]
        row["y_home6"] = lab["home_run6"]
        row["y_away6"] = lab["away_run6"]
        row["y_first_hit"] = lab["first_hit"]
        row["y_gave_back"] = lab["gave_back"]
        row["y_basis"] = lab["basis"]
        for side in ("home", "away"):
            row[f"y_net_{side}"] = math.nan
            row[f"y_state_{side}"] = None
        row["y_dmid_120"] = math.nan
        if not has_tape:
            continue
        t = row["recv_ns"]
        q0, q1 = st.tape.quote("home", t), st.tape.quote("home", t + 120 * NS)
        if q0.valid and q1.valid and t + 120 * NS < last:
            row["y_dmid_120"] = q1.mid - q0.mid
        for side in ("home", "away"):
            if not row[f"q_{side}_valid"] or row[f"q_{side}_ask"] is None:
                continue
            state, net, _ = probe(st.tape, ev, side, row[f"q_{side}_ask"], t + compute_ns, exec_cfg, fee, st.result, st.settled_ns or last)
            row[f"y_state_{side}"] = state
            if state == "no_fill":
                row[f"y_net_{side}"] = 0.0          # a known no-fill is zero cash flow
            elif net is not None:
                row[f"y_net_{side}"] = net / 1e6    # dollars per lot
            # unresolved entry or exit: stays NaN (unknown is not zero)
    return rows


def build_dataset(root: str, out_path: str, opt: dict | None = None, workers: int = 4, events: list[str] | None = None):
    import pandas as pd

    opt = opt or {}
    priors = compute_priors(root)
    dirs = [d for d in iter_event_dirs(root) if events is None or os.path.basename(d) in events]
    with Pool(workers) as pool:
        parts = pool.map(game_rows, [(d, priors, opt) for d in dirs], chunksize=4)
    rows = [r for part in parts for r in part if "error" not in r]
    errs = [r for part in parts for r in part if "error" in r]
    df = pd.DataFrame(rows)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    df.to_parquet(out_path, index=False)
    return df, errs


def fit_shot_values(root: str, before_date: str) -> dict:
    """League points per attempt by type from games strictly before `before_date` (training period only)."""
    from .adapters.kalshi_norm import normalize_game_stats
    from .possession import reduce_possessions

    a2 = m2 = a3 = m3 = fa = fm = 0
    for d in iter_event_dirs(root):
        ev = os.path.basename(d)
        if (ticker_date(ev) or "9999") >= before_date:
            continue
        raw = load_raw_game(d)
        if not raw.game_stats or not raw.home_id:
            continue
        for p in reduce_possessions(normalize_game_stats(raw.game_stats, raw.home_id, raw.away_id)).possessions:
            a2 += p.fg2a; m2 += p.fg2m; a3 += p.fg3a; m3 += p.fg3m; fa += p.fta; fm += p.ftm
    return {"fg2": round(2 * m2 / max(1, a2), 4), "fg3": round(3 * m3 / max(1, a3), 4), "ft": round(fm / max(1, fa), 4),
            "n_fg2a": a2, "n_fg3a": a3, "n_fta": fa}


if __name__ == "__main__":
    import argparse, json, time

    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="data/raw/kalshi")
    ap.add_argument("--out", default="data/derived/dataset_001.parquet")
    ap.add_argument("--pbp-delay-s", type=float, default=0.0)
    ap.add_argument("--train-end", default="2026-11-09")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    t0 = time.time()
    sv = fit_shot_values(a.root, a.train_end)
    print("shot values (fitted before", a.train_end, "):", sv, flush=True)
    df, errs = build_dataset(a.root, a.out, {"pbp_delay_s": a.pbp_delay_s, "shot_values": {k: sv[k] for k in ("fg2", "fg3", "ft")}},
                             workers=a.workers)
    with open(a.out + ".meta.json", "w") as f:
        from .state import FEATURE_VERSION
        json.dump({"shot_values": sv, "pbp_delay_s": a.pbp_delay_s, "feature_version": FEATURE_VERSION, "rows": len(df), "games": int(df.game_id.nunique()), "errors": errs}, f, indent=1)
    print(len(df), "rows", df.game_id.nunique(), "games", len(errs), "errors", round(time.time() - t0, 1), "s")
