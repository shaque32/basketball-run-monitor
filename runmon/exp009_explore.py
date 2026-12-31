"""Experiment 009, stage 2: explore looks. Settlement results are read here and nowhere else."""
from __future__ import annotations

import json
import math
import os

import numpy as np
import pandas as pd
import yaml

from . import exp009 as E
from . import wp006 as W

LOG = f"{E.EXP}/exploration_log.md"


class Looks:
    def __init__(self, path: str = LOG, cap: int = E.LOOK_CAP):
        if os.path.exists(path):
            raise SystemExit("exploration already run; looks are not repeated")
        self.path, self.cap, self.n = path, cap, 0
        with open(path, "w") as f:
            f.write("# Experiment 009 exploration log\n\nKalshi totals, explore games 2026-10-20 to 2026-12-18. At most 25 looks. Minute quotes without size: a scenario, never a live "
                    "result. Intervals are 95% unless stated; whole game days resampled.\n\n| # | Look | Result |\n|---|---|---|\n")

    def add(self, name: str, text: str) -> None:
        self.n += 1
        if self.n > self.cap:
            raise RuntimeError("look cap reached")
        with open(self.path, "a") as f:
            f.write(f"| {self.n} | {name} | {text} |\n")
        print(self.n, name, "|", text, flush=True)


def results_of(ev: str) -> dict:
    """{strike: 1.0 yes, 0.0 no} for every listed total strike."""
    ms = json.load(open(f"{E.ROOT_X}/{ev}/markets.json"))["markets"]["total"]
    return {float(m["floor_strike"]): float(m["result"] == "yes") for m in ms if m.get("result") in ("yes", "no")}


def overtime_check(games: list[E.Game]) -> dict:
    """Do the contracts settle on the score with overtime? Strikes between the regulation and the final total decide."""
    out = dict(games=len(games), strikes=0, match_final=0, overtime_games=0, deciding_strikes=0, deciding_yes=0, mismatched_games=[])
    for g in games:
        r, fin = results_of(g.ev), g.pts[-1]
        reg = g.pts[g.per <= 4][-1]
        bad = sum((x < fin) != bool(y) for x, y in r.items())
        out["strikes"] += len(r)
        out["match_final"] += len(r) - bad
        if bad:
            out["mismatched_games"].append([g.ev, float(fin), bad])
        if g.per.max() > 4:
            out["overtime_games"] += 1
            z = [y for x, y in r.items() if reg < x < fin]
            out["deciding_strikes"] += len(z)
            out["deciding_yes"] += int(sum(z))
    return out


def extended_total(g: E.Game, i: int, sd: float) -> float:
    im = E.implied_at(g, i)
    if im["status"] == "ok":
        return im["total"]
    if im["status"] not in ("above", "below"):
        return math.nan
    j = E.nearest_half(g, i)
    if j is None:
        return math.nan
    mid = (g.q["bid"][j, i] + g.q["ask"][j, i]) / 2
    if not 0.05 <= mid <= 0.95:
        return math.nan
    from scipy.stats import norm
    return float(g.x[j] + sd * norm.ppf(mid))


def trade(g: E.Game, i: int, j: int, side: int, won: float, exit_after: int | None) -> dict | None:
    """Ten contracts of over (+1) or under (-1) on strike j decided at minute close i. None if no quote is left to buy.
    Buy at the worse of close i and the worst quote of minute i+1; sell on the same terms, or settle."""
    if i + 1 >= len(g.minutes):
        return None
    q = g.q
    if side > 0:
        px = max(q["ask"][j, i], q["ask_hi"][j, i + 1]) if not math.isnan(q["ask_hi"][j, i + 1]) else math.nan
    else:
        px = 1 - min(q["bid"][j, i], q["bid_lo"][j, i + 1]) if not math.isnan(q["bid_lo"][j, i + 1]) else math.nan
    if math.isnan(px) or not 0 < px < 1:
        return None
    pay, fee2, how = (won if side > 0 else 1 - won), 0.0, "settled"
    if exit_after is not None and i + exit_after + 1 < len(g.minutes) and g.minutes[i + exit_after + 1] <= g.wall[-1]:
        k = i + exit_after
        if side > 0:
            v = min(q["bid"][j, k], q["bid_lo"][j, k + 1])
        else:
            v = 1 - max(q["ask"][j, k], q["ask_hi"][j, k + 1])
        pay = 0.0 if math.isnan(v) else float(v)           # nobody bidding: worth nothing
        fee2, how = float(E.fee_c(pay)) / 100, "sold"
    fee = float(E.fee_c(px)) / 100
    return dict(entry=float(px), out=float(pay), how=how, net=E.LOT * (pay - px - fee - fee2), won=pay if how == "settled" else None)


def slope_shift(model: dict, games: list[E.Game], T0: dict) -> dict:
    """Removes from the surprise coefficient what the market's better prior already knows (see protocol)."""
    rows = []
    for d in sorted(os.listdir(E.ROOT_K)):
        if d.startswith("KX") and E.EXPLORE[0] <= E.day_of(d) <= E.EXPLORE[1]:
            try:
                ld = json.load(open(f"{E.ROOT_K}/{d}/live_data.json"))["live_data"]["details"]
            except (OSError, KeyError, ValueError):
                continue
            if isinstance(ld.get("home_points"), int) and isinstance(ld.get("away_points"), int):
                rows.append(dict(ev=d, date=E.day_of(d), home=d[-3:], away=d[-6:-3], total=ld["home_points"] + ld["away_points"]))
    k = pd.DataFrame(rows)
    last = pd.read_parquet(f"{E.DER}/2026_games.parquet")
    p, _ = E.prior_totals(k, model["prior"]["k_team"], model["prior"]["k_league"], float(last[last.ok].total.mean()))
    diff = np.array([T0[e] - v for e, v in zip(k.ev, p) if e in T0])
    V = float(diff.var())
    H = json.load(open(f"{E.RES}/model_holdout.json"))["checkpoints"]
    fs = [0.0] + [1 - s / 2880 for s in E.CHECKPOINTS.values()] + [1.0]
    v = [H[c]["sd_surprise"] ** 2 for c in E.CHECKPOINTS]
    vs = [0.0] + v + [v[-1]]

    def f(s):
        s = np.asarray(s, float)
        x = np.maximum(1 - s / 2880, 0.05)
        b, vv = E._interp(model, "rem", s)[:, 2], np.interp(x, fs, vs)
        return (b * vv - x * (1 - x) * V) / np.maximum(vv - x * x * V, 1.0) - b
    return dict(f=f, games=len(diff), var=V, mean_diff=float(diff.mean()), at={c: float(f([s])[0]) for c, s in E.CHECKPOINTS.items()})


def cell(p: pd.DataFrame, th: float, h: int) -> dict:
    q = p[(p.gap.abs() >= th) & p[f"move{h}"].notna()]
    b = E.boot_mean(np.sign(q.gap) * q[f"move{h}"], q.day)
    return dict(b, minutes=len(q), games=int(q.ev.nunique()), mean_gap=float(q.gap.abs().mean()), cost_c=float(q.cost.mean()), round_trip_c=float((q.cost + q[f"exit{h}"]).mean()))


def _c(b: dict) -> str:
    return (f"{b['mean']:+.2f}c [{b['lo0.025']:+.2f}, {b['hi0.025']:+.2f}] toward the model; cost to buy {b['cost_c']:.2f}c, round trip {b['round_trip_c']:.2f}c; "
            f"{b['minutes']} minutes, {b['games']} games, {b['days']} days")


def rule(p: pd.DataFrame, gd: dict, res: dict, th: float, exit_after: int | None) -> dict:
    """First panel minute per game with |gap| at or above th. Games without a trade count as zero."""
    f = p[(p.status == "ok") & (p.j >= 0) & (p.gap.abs() >= th)].sort_values(["ev", "i"]).drop_duplicates("ev")
    T, miss = [], 0
    for r in f.itertuples():
        side = 1 if r.gap > 0 else -1
        t = trade(gd[r.ev], r.i, r.j, side, res[r.ev][float(gd[r.ev].x[r.j])], exit_after)
        if t is None:
            miss += 1
            continue
        T.append(dict(t, ev=r.ev, day=r.day, side=side, gap=float(r.gap), s=float(r.s)))
    T = pd.DataFrame(T)
    net = dict(zip(T.ev, T.net))
    evs = sorted(gd)
    b = E.boot_mean([net.get(e, 0.0) for e in evs], [gd[e].day for e in evs])
    per = E.boot_mean(10 * T.net, T.day)                 # cents per contract on a lot of ten
    return dict(per_game=b, per_contract_c=per, signals=len(f), no_quote=miss, trades=len(T), trade_days=int(T.day.nunique()), overs=int((T.side > 0).sum()), wins=int((T.net > 0).sum()),
                mean_entry_c=float(100 * T.entry.mean()), sold=int((T.how == "sold").sum()), mean_gap=float(T.gap.abs().mean()))


def explore() -> None:
    model = json.load(open(f"{E.EXP}/model.json"))
    gate = json.load(open(f"{E.RES}/power_gate.json"))
    L = Looks()
    games, bad = E.explore_games()
    T0 = {g.ev: p["total"] for g in games for p in [E.pretip(g)] if p["status"] == "ok"}
    gd = {g.ev: g for g in games if g.ev in T0}
    lag = gate["clock_lag_s"]
    out: dict = dict(model_sha256=W.sha(f"{E.EXP}/model.json"), games=len(gd), days=len({g.day for g in gd.values()}), overtime=overtime_check(games))
    print(out["overtime"])
    res = {e: results_of(e) for e in gd}

    # (a) description only: every checkpoint failed the censoring gate
    out["reaction"] = {}
    for name, s in E.CHECKPOINTS.items():
        sd, r = float(E._interp(model, "sd", [s])[0]), []
        for g in gd.values():
            i = E.checkpoint_minute(g, name)
            if i is None:
                continue
            x = extended_total(g, i, sd)
            k = E.known(g, g.minutes[i])
            r.append((g.day, float(g.pts[k] - E.expected_so_far(model, [s], [T0[g.ev]])[0]), g.pts[-1] - x, float(E.implied_at(g, i)["status"] == "ok")))
        d = pd.DataFrame(r, columns=["day", "sur", "err", "inside"])
        k = d.err.notna()
        b = E.boot_slope(d.sur[k], d.err[k], d.day[k])
        out["reaction"][name] = dict(b, inside=int(d.inside.sum()), dropped=int((~k).sum()), mean_error=float(d.err[k].mean()), sd_error=float(d.err[k].std()), sd_surprise=float(d.sur[k].std()))
        L.add(f"Reaction at {name} (description, extended implied total)",
              f"final minus implied total on surprise: {b['slope']:+.3f} [{b['lo']:+.3f}, {b['hi']:+.3f}] points per point; {b['n']} games ({int(d.inside.sum())} inside the strikes, {int((~k).sum())} dropped); mean error {d.err[k].mean():+.2f}")

    # (b) convergence
    raw = pd.DataFrame([r for g in gd.values() for r in E.panel_rows(g, T0[g.ev], model, lag)])
    p = E.add_model(E.add_future(raw, gd), model)
    ok = p[(p.status == "ok") & (p.j >= 0)]
    out["convergence"] = dict(slopes={}, cells={})
    out["gap"] = dict(mean=float(ok.gap.mean()), sd=float(ok.gap.std()), corr_with_surprise=float(np.corrcoef(ok.gap, ok.surprise)[0, 1]), share={str(t): float((ok.gap.abs() >= t).mean()) for t in (2, 3, 4)})
    for v in ("surprise", "gap"):
        for h in (10, 20):
            b = E.boot_slope(ok[v], ok[f"move{h}"], ok.day)
            out["convergence"]["slopes"][f"{v}_{h}min"] = b
            L.add(f"Convergence: {h}-minute price change on {v}", f"{b['slope']:+.3f} [{b['lo']:+.3f}, {b['hi']:+.3f}] cents per point; {b['n']} minutes, {ok.ev.nunique()} games, {b['days']} days")
    for th in (2, 3, 4):
        for h in (10, 20):
            out["convergence"]["cells"][f"gap{th}_{h}min"] = b = cell(ok, th, h)
            L.add(f"Gap of at least {th} points, next {h} minutes", _c(b))

    # (c) rule
    out["rule"] = {}
    for th in (2, 3, 4):
        for ex in (None, 20):
            r = rule(p, gd, res, th, ex)
            out["rule"][f"gap{th}_{'hold' if ex is None else 'exit20'}"] = r
            g, c = r["per_game"], r["per_contract_c"]
            L.add(f"Rule, gap of at least {th}, {'hold to settlement' if ex is None else 'sell after 20 minutes'}",
                  f"${g['mean']:+.3f} per game, 98% bounds [{g['lo0.01']:+.3f}, {g['hi0.01']:+.3f}]; {c['mean']:+.2f}c a contract [{c['lo0.025']:+.2f}, {c['hi0.025']:+.2f}]; {r['trades']} trades on {r['trade_days']} days "
                  f"({r['overs']} overs, {r['wins']} made money), {r['no_quote']} without a quote")

    # sensitivities
    sh = slope_shift(model, list(gd.values()), T0)
    out["prior_correction"] = {k: v for k, v in sh.items() if k != "f"}
    z = E.add_model(ok, model, sh["f"](ok.s))
    b = E.boot_slope(z.gap, z.move20, z.day)
    c = cell(z, 3, 20)
    out["sensitivity"] = dict(corrected_slope_gap_20min=b, corrected_gap3_20min=c)
    L.add("Corrected prior: 20-minute price change on gap", f"{b['slope']:+.3f} [{b['lo']:+.3f}, {b['hi']:+.3f}] cents per point; variance removed {sh['var']:.0f}")
    L.add("Corrected prior: gap of at least 3 points, next 20 minutes", _c(c))
    e = p[p.j >= 0].copy()
    e["implied"] = [extended_total(gd[r.ev], r.i, float(E._interp(model, "sd", [r.s])[0])) for r in e.itertuples()]
    e = e[e.implied.notna()]
    e["gap"] = e.model - e.implied
    out["sensitivity"]["extended_gap3_20min"] = c = cell(e, 3, 20)
    L.add("Extended implied total (fast and slow starts included): gap of at least 3 points, next 20 minutes", _c(c))
    lag0 = E.clock_lag(list(gd.values()), 0)
    r0 = pd.DataFrame([r for g in gd.values() for r in E.panel_rows(g, T0[g.ev], model, lag0, 0)])
    r0 = E.add_model(E.add_future(r0, gd), model)
    out["sensitivity"]["no_feed_lag_gap3_20min"] = c = cell(r0[(r0.status == "ok") & (r0.j >= 0)], 3, 20)
    L.add("No feed lag: gap of at least 3 points, next 20 minutes", _c(c))
    out["looks"] = L.n

    cells = out["convergence"]["cells"].values()
    out["bounded_below_cost"] = bool(all(c["hi0.025"] < c["cost_c"] for c in cells))
    sup = {v: [b for k, b in out["convergence"]["slopes"].items() if k.startswith(v)] for v in ("gap", "surprise")}
    supported = any(b["lo"] > 0 for b in sup["gap"]) or any(b["lo"] > 0 or b["hi"] < 0 for b in sup["surprise"])
    cfg = yaml.safe_load(open(f"{E.EXP}/config.yaml"))["freeze"]
    out["slope_support"] = supported
    out["qualifying_rules"] = [k for k, r in out["rule"].items() if supported and r["trade_days"] >= cfg["min_game_days"] and r["per_game"]["mean"] > 0 and r["per_game"]["lo0.01"] > 0]
    W.dump(out, f"{E.RES}/explore.json")
    print(json.dumps({k: out[k] for k in ("bounded_below_cost", "slope_support", "qualifying_rules", "overtime", "gap", "prior_correction")}, indent=1, default=float))


def spare_look() -> None:
    """Look 25, chosen after looks 3 and 4 hinted at over-reaction: is that hint made by the extended implied total itself?

    Beyond the last strike the extension used the model's error spread, but the market's own prices are steeper than that (4.4c
    a point at the end of Q3, against 3.8c), so the extension went too far out. Here it uses the market's own steepness."""
    path = f"{E.RES}/explore_extra.json"
    if os.path.exists(path):
        raise SystemExit("look 25 already run")
    model, gate = json.load(open(f"{E.EXP}/model.json")), json.load(open(f"{E.RES}/power_gate.json"))
    games, _ = E.explore_games()
    T0 = {g.ev: p["total"] for g in games for p in [E.pretip(g)] if p["status"] == "ok"}
    out, pooled = dict(market_keeps={}), []
    for name, s in E.CHECKPOINTS.items():
        sd, sdm, r = float(E._interp(model, "sd", [s])[0]), 39.894 / gate["checkpoints"][name]["cents_per_point"], []
        for g in games:
            i = E.checkpoint_minute(g, name) if g.ev in T0 else None
            if i is None:
                continue
            k, T = E.known(g, g.minutes[i]), T0[g.ev]
            r.append((g.day, float(g.pts[k] - E.expected_so_far(model, [s], [T])[0]), extended_total(g, i, sd) - T, extended_total(g, i, sdm) - T,
                      float(E.predict_total(model, [s], g.m[k], g.pts[k], T)[0]) - T, g.pts[-1] - T))
        d = pd.DataFrame(r, columns=["day", "sur", "ext", "ext_mkt", "model", "final"])
        d = d[d.ext.notna()]
        out["market_keeps"][name] = dict(games=len(d), market_sd=sdm, **{c: E.boot_slope(d.sur, d[c], d.day) for c in ("ext", "ext_mkt", "model")})
        if name in ("end Q3", "6:00 left"):
            pooled.append(d)
    z = pd.concat(pooled)
    out["look25"] = b = E.boot_slope(z.sur, z.final - z.ext_mkt, z.day)
    W.dump(out, path)
    with open(LOG, "a") as f:
        f.write(f"| 25 | Reaction at end Q3 and 6:00 left together, implied total extended with the market's own steepness (description; chosen after looks 3 and 4) | "
                f"final minus implied total on surprise: {b['slope']:+.3f} [{b['lo']:+.3f}, {b['hi']:+.3f}] points per point; {b['n']} game-checkpoints |\n")
    print(json.dumps(out, indent=1))
