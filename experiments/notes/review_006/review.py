"""Post-review checks on experiment 006, explore games only (2026-10-20 to 2026-12-18). Descriptive; no verdict is changed.

  python experiments/notes/review_006/review.py        (from the repository root; writes results.json beside this file)

1. Does model minus price predict the next change in the Kalshi mid? Compared with what a taker pays.
2. LOCK bought after the trigger even when the lead had since fallen below the table. How often, and what buying only
   while the lead is still at or above the table gives.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())
from runmon import mkt006 as M  # noqa: E402
from runmon import wp006 as W  # noqa: E402

NB = 4000


def day_boot(num, den, day, seed=1):
    d, inv = np.unique(day, return_inverse=True)
    a, b = np.bincount(inv, weights=num, minlength=len(d)), np.bincount(inv, weights=den, minlength=len(d))
    i = np.random.default_rng(seed).integers(0, len(d), (NB, len(d)))
    x = a[i].sum(1) / np.maximum(b[i].sum(1), 1e-12)
    return [float(a.sum() / b.sum()), *map(float, np.percentile(x, [2.5, 97.5]))]


def convergence(rows):
    r = rows[(rows.bid > 0) & (rows.ask < 10_000) & (rows.ask >= rows.bid)].copy()
    r["mid"], r["spr"] = (r.bid + r.ask) / 200, (r.ask - r.bid) / 100
    r["gap"] = 100 * r.p - r.mid
    r["fee"] = 7 * r.mid / 100 * (1 - r.mid / 100)
    out = {"minutes": len(r), "games": int(r.ev.nunique()), "days": int(r.day.nunique())}
    for h in (5, 10, 20):
        # the mid h minutes later by the clock, not h rows later
        fut = r[["ev", "end", "mid", "spr"]].assign(end=r.end - 60 * h).rename(columns={"mid": "mid2", "spr": "spr2"})
        q = r.merge(fut, on=["ev", "end"])
        q = q[(q.age <= 30) & q.mid.between(10, 90)]
        dy = q.mid2 - q.mid
        o = {"minutes": len(q), "slope_c_per_c": day_boot(q.gap * dy, q.gap ** 2, q.day)}
        for th in (3, 5):
            k = q.gap.abs() >= th
            z = q[k]
            o[f"gap_{th}c"] = {"minutes": int(k.sum()), "games": int(z.ev.nunique()),
                               "move_toward_model_c": day_boot(np.sign(z.gap) * dy[k], np.ones(len(z)), z.day),
                               "entry_half_spread_plus_fee_c": float((z.spr / 2 + z.fee).mean()),
                               "round_trip_c": float((z.spr / 2 + z.fee + z.spr2 / 2 + 7 * z.mid2 / 100 * (1 - z.mid2 / 100)).mean())}
        out[f"{h}min"] = o
    return out


def lock(games, table):
    rows, lkd, info = [], [], []
    for g in games:
        base = M.lock_game(g, table)
        rows.append(base)
        row = dict(ev=g.ev, day=g.day, trig=base["trig"])
        lkd.append(row)
        if not base["trig"]:
            continue
        T, side, _ = M.lock_trigger(g, table)
        t, p, q = M.leader_prints(g, side, int((T + 5) * M.NS))
        j = np.clip(np.searchsorted(g.recv, t / M.NS, side="right") - 1, 0, len(g.recv) - 1)
        ok = (g.per[j] >= 4) & (np.sign(g.m[j]) == side) & (np.abs(g.m[j]) >= W.d_star_vec(table, g.s[j]))
        x = M.take(p, q, 0.1, M.CAP_CONTRACTS)
        if x.sum():
            info.append(dict(unlocked=float(x[~ok].sum() / x.sum()), n=x.sum() / 100, px=float((p * x).sum() / x.sum() / 100)))
        y = M.take(p[ok], q[ok], 0.1, M.CAP_CONTRACTS)
        z = y > 0
        cash = M.order_cost(p[ok][z], y[z], 100)[0] if z.any() else 0
        n = y.sum() / 100
        row.update(win=base["win"], con_n=float(n), con_net=((1e6 * n if base["win"] else 0) - cash) / 1e6,
                   px=float((p[ok] * y).sum() / y.sum() / 100) if n else None)
    i = pd.DataFrame(info)
    f = [r for r in lkd if r.get("con_n")]
    b = lambda rr: M.boot({r["ev"]: r.get("con_net", 0.0) for r in rr if r["trig"]}, games, 0.02)
    rep, bound = table["replay"]["fit_and_holdout"], table["stress_loss_bound"]
    keep = ("mean", "lo", "hi", "stressed_mean", "history_loss_rate", "expected_losses")
    return {"games": len(games), "triggers": sum(r["trig"] for r in rows), "fills": len(i),
            "fills_with_any_contract_bought_below_the_table": int((i.unlocked > 0).sum()),
            "fills_bought_entirely_below_the_table": int((i.unlocked >= .999).sum()),
            "contract_share_below_the_table": float((i.unlocked * i.n).sum() / i.n.sum()),
            "as_run": b(rows), "still_locked_only": b(lkd), "still_locked_fills": len(f), "still_locked_contracts": sum(r["con_n"] for r in f),
            "still_locked_lost": sum(not r["win"] for r in f), "still_locked_mean_price_c": sum(r["px"] * r["con_n"] for r in f) / sum(r["con_n"] for r in f),
            "still_locked_with_history_losses": {k: v for k, v in M.history_view(lkd, games, rep, bound, 0.02).items() if k in keep}}


if __name__ == "__main__":
    games, _, model = M.load_block(*M.EXPLORE)
    # exactly the 205 games experiment 006 explored; games downloaded after it finished are left out
    orig = set(pd.read_csv("data/derived/exp006/lock_explore.csv").ev)
    games = [g for g in games if g.ev in orig]
    tabs = json.load(open("experiments/006/lock_table.json"))["tables"]
    rows = pd.concat([M.minute_rows(g, model) for g in games], ignore_index=True)
    out = {"games": len(games), "days": len({g.day for g in games}), "convergence": convergence(rows), "lock": {"L1 (1.0% table)": lock(games, tabs["1.0"]), "L2 (0.5% table)": lock(games, tabs["0.5"])}}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.json"), "w"), indent=1, sort_keys=True, default=float)
    print(json.dumps(out, indent=1, default=float))
