"""Stage 1: compact frames + play-by-play -> per-game tables of court states. No outcome is read here.

`game_tables` returns two dictionaries. `open` holds what the states need (possession geometry, line-ups, shot
geometry, ball-handling time) and no points. `sealed` holds points per possession, shot results and the final
score; only the label and context builders in `runmon.exp004` open it, and only for the block being analysed.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import geometry as G
from . import pbp as P

LIVE_GAP_MS = 120


def _period_len(period: int) -> float:
    return 720.0 if period <= 4 else 300.0


def orient(fr: dict, events: list[dict]) -> dict[int, tuple[bool, float]]:
    """Per period: (home attacks the hoop at x = 88.75, share of field-goal attempts that agree).

    At the play-by-play time of a field-goal attempt the ball is near the hoop being attacked."""
    out = {}
    q, gc, bx = fr["q"], fr["gc"], fr["ball"][:, 0]
    for per in np.unique(q):
        m = q == per
        g, b = gc[m], bx[m]
        votes = []
        for e in events:
            if e["period"] != per or e["mtype"] not in (1, 2) or e["team"] is None:
                continue
            w = (g <= e["clock_s"] + 2.0) & (g >= e["clock_s"] - 1.0)
            if w.sum() < 5:
                continue
            x = np.nanmedian(b[w])
            if np.isnan(x):
                continue
            votes.append((x > 47.0) == (e["team"] == "home"))
        if len(votes) < 5:
            continue
        s = float(np.mean(votes))
        out[int(per)] = (s >= 0.5, max(s, 1 - s))
    return out


def release_frame(q, gc, ball, pid, xy, period: int, clock_s: float, shooter: int, attack_right: bool) -> int:
    """Frame at which the shooter lets the ball go, or -1.

    The play-by-play clock of a field-goal attempt runs about 1.4 s behind the ball reaching the rim. Find the
    ball at the rim (within 2 ft of the hoop, above 7.5 ft) nearest to that expected time, then take the last
    earlier frame, at most 4 s back, with the ball within 3.5 ft of the shooter. If the ball never reaches the rim
    (blocks, air balls) use the last such frame in the 4 s before the logged time."""
    w = np.flatnonzero((q == period) & (gc <= clock_s + 8.0) & (gc >= clock_s - 3.0))
    if len(w) < 5:
        return -1
    has = (pid[w] == shooter).any(axis=1)
    col = np.argmax(pid[w] == shooter, axis=1)
    near = has & (np.linalg.norm(xy[w, col] - ball[w, :2], axis=1) <= 3.5) & (ball[w, 2] <= 11.0)
    hoop = np.array([88.75, 25.0]) if attack_right else np.array([5.25, 25.0])
    at = np.flatnonzero((np.linalg.norm(ball[w, :2] - hoop, axis=1) < 2.0) & (ball[w, 2] > 7.5))
    if len(at):
        k = at[np.argmin(np.abs(gc[w[at]] - (clock_s + 1.4)))]
        cand = np.flatnonzero(near[:k + 1] & (gc[w[:k + 1]] <= gc[w[k]] + 4.0))
        if len(cand):
            return int(w[cand[-1]])
    cand = np.flatnonzero(near & (gc[w] <= clock_s + 4.0) & (gc[w] >= clock_s - 1.0))
    return int(w[cand[-1]]) if len(cand) else -1


def game_tables(fr: dict, events: list[dict], cfg: dict | None = None) -> tuple[dict, dict]:
    cfg = cfg or {}
    hc_used = cfg.get("halfcourt_clock_used_s", 4.0)
    meta = json.loads(str(fr["meta"]))
    red = P.possessions(events)
    poss = red.possessions
    by_seq = {e["seq"]: e for e in events}
    q, gc, sc, t_ms = fr["q"], fr["gc"], fr["sc"], fr["t_ms"]
    ball, pid, xy = fr["ball"], fr["pid"], fr["xy"]
    n = len(q)
    live = np.zeros(n, bool)
    live[1:] = (gc[1:] < gc[:-1]) & (q[1:] == q[:-1])
    brk = np.ones(n, bool)
    brk[1:] = (t_ms[1:] - t_ms[:-1]) > LIVE_GAP_MS
    ori = orient(fr, events)
    ev_win = {int(i): (int(pq), float(hi), float(lo)) for i, pq, hi, lo in
              zip(fr["ev_id"], fr["ev_q"], fr["ev_gc_hi"], fr["ev_gc_lo"])}

    # ---- event-id check: play-by-play clock inside the tracking event's own window
    n_ev = n_ev_ok = 0
    for e in events:
        w = ev_win.get(e["eventnum"])
        if w is None or e["mtype"] in (8, 9, 12, 13, 18):
            continue
        n_ev += 1
        n_ev_ok += int(w[0] == e["period"] and w[2] - 3.0 <= e["clock_s"] <= w[1] + 3.0)

    hand_s: dict[int, float] = {}
    floor_s: dict[int, float] = {}
    u, c = np.unique(pid[live], return_counts=True)
    for p_, c_ in zip(u, c):
        floor_s[int(p_)] = c_ / G.HZ

    rows, shots, sealed_rows, corner_ex = [], [], [], []
    prev_end = {}
    for p in poss:
        last = by_seq.get(p.end_seq)
        end_c = p.end_clock_s if p.end_clock_s is not None else 0.0
        if p.end_reason in ("def_rebound",) and p.confirm_seq in by_seq and by_seq[p.confirm_seq]["period"] == p.period:
            hand_c = by_seq[p.confirm_seq]["clock_s"]      # the rebound, not the miss, hands the ball over
        else:
            hand_c = end_c
        if p.end_reason == "period_end" or "period_end" in p.flags or "game_end" in p.flags:
            hand_c = 0.0
        start_c = prev_end.get(p.period, _period_len(p.period))
        prev_end[p.period] = min(hand_c, start_c)
        dur = max(0.0, start_c - hand_c)
        o = ori.get(p.period)
        row = dict(idx=p.idx, team=p.team, period=p.period, start_clock=start_c, end_clock=hand_c, dur=dur,
                   end_reason=p.end_reason, flags=",".join(p.flags), n_live=0, coverage=np.nan, shot_side_ok=np.nan,
                   aligned=False, observed=False, misaligned=False, halfcourt=False, fc_s=0.0, run8_s=0.0, run6_s=0.0,
                   fga=p.fg2a + p.fg3a, fg3a=p.fg3a, fta=p.fta, tov=p.tov, orb=p.orb)
        sealed_rows.append(dict(idx=p.idx, pts_home=p.pts_home, pts_away=p.pts_away))
        lu_h = lu_a = None
        if o is not None:
            m = (q == p.period) & (gc <= start_c) & (gc > hand_c)
            ii = np.flatnonzero(m & live)
            row["n_live"] = len(ii)
            row["coverage"] = len(ii) / max(1.0, dur * G.HZ)
            attack_right = o[0] if p.team == "home" else (not o[0])
            # line-up on the floor when the possession ends (the decision instant)
            jj = np.flatnonzero((q == p.period) & (gc >= hand_c))
            if len(jj):
                j = jj[-1]
                if gc[j] - hand_c <= 5.0:
                    lu_h, lu_a = sorted(int(v) for v in pid[j, :5]), sorted(int(v) for v in pid[j, 5:])
            if last is not None and last["mtype"] in (1, 2):
                w = np.flatnonzero((q == p.period) & (gc <= last["clock_s"] + 2.0) & (gc >= last["clock_s"] - 1.0))
                if len(w) >= 5:
                    bx = np.nanmedian(ball[w, 0])
                    row["shot_side_ok"] = float((bx > 47.0) == attack_right) if not np.isnan(bx) else np.nan
            if len(ii):
                nxy = G.normalise(xy[ii], attack_right)
                nb = G.normalise(ball[ii, :2], attack_right)
                off = nxy[:, :5] if p.team == "home" else nxy[:, 5:]
                deff = nxy[:, 5:] if p.team == "home" else nxy[:, :5]
                fc = nb[:, 0] < G.COURT_X / 2
                used = np.where(np.isnan(sc[ii]), start_c - gc[ii], 24.0 - sc[ii])
                hc = fc & (used >= hc_used)
                row["fc_s"] = float(fc.sum() / G.HZ)
                row["halfcourt"] = bool(hc.sum() >= 13)
                inc, dd = G.weak_corner_open(off, deff, nb)
                b = brk[ii] | np.r_[True, np.diff(ii) > 1]
                for thr, key in ((8.0, "run8_s"), (6.0, "run6_s")):
                    best, where = 0, None
                    for k in range(5):
                        ln, st = G.longest_run(inc[:, k] & (dd[:, k] >= thr), b)
                        if ln > best:
                            best, where = ln, (k, st)
                    row[key] = best / G.HZ
                    if key == "run8_s" and where is not None and best >= 13:
                        k, st = where
                        mid = st + best // 2
                        corner_ex.append(dict(idx=p.idx, frame=int(ii[mid]), k=int(k), run_s=best / G.HZ,
                                              def_dist=float(dd[mid, k]), attack_right=bool(attack_right),
                                              team=p.team))
                # ball-handling time in the front court, credited to offence players only
                h = G.handler(xy[ii], ball[ii])
                off_lo = 0 if p.team == "home" else 5
                okh = fc & (h >= off_lo) & (h < off_lo + 5)
                if okh.any():
                    hp = pid[ii[okh], h[okh]]
                    uu, cc = np.unique(hp, return_counts=True)
                    for p_, c_ in zip(uu, cc):
                        hand_s[int(p_)] = hand_s.get(int(p_), 0.0) + c_ / G.HZ
            row["observed"] = bool(dur < 3.0 or row["coverage"] >= 0.7)
            row["misaligned"] = bool(row["observed"] and (row["shot_side_ok"] == 0.0 or o[1] < 0.75))
            row["aligned"] = bool(row["observed"] and not row["misaligned"])
        row["lu_home"] = json.dumps(lu_h) if lu_h else None
        row["lu_away"] = json.dumps(lu_a) if lu_a else None
        rows.append(row)

        # ---- field-goal attempts in this possession: release frame, shooter distance, nearest defender
        for e in events:
            if e["seq"] < p.start_seq or p.end_seq is None or e["seq"] > p.end_seq or e["mtype"] not in (1, 2):
                continue
            if e["team"] != p.team or e["period"] != p.period:
                continue
            s = dict(idx=p.idx, seq=e["seq"], team=e["team"], three=bool(e["three"]), pbp_dist=e["dist_ft"],
                     shooter=e["player"], trk_dist=np.nan, def_dist=np.nan, frame=-1, attack_right=None)
            sealed_s = dict(seq=e["seq"], made=bool(e["made"]))
            if o is not None and e["player"] is not None:
                attack_right = o[0] if p.team == "home" else (not o[0])
                j = release_frame(q, gc, ball, pid, xy, p.period, e["clock_s"], e["player"], attack_right)
                if j >= 0:
                    cj = int(np.argmax(pid[j] == e["player"]))
                    nx = G.normalise(xy[j], attack_right)
                    opp = nx[5:] if cj < 5 else nx[:5]
                    s.update(trk_dist=float(np.linalg.norm(nx[cj] - G.HOOP)),
                             def_dist=float(np.linalg.norm(opp - nx[cj], axis=1).min()), frame=int(j),
                             attack_right=bool(attack_right))
            shots.append(s)
            sealed_s["idx"] = p.idx
            sealed_rows[-1].setdefault("shots", []).append(sealed_s)

    pt = pd.DataFrame(rows)
    # two different failures: the source has no frames for the possession (a hole in the log), or frames exist and
    # contradict the play-by-play (a bad join). The 10% game rule is about the second.
    fail = float(1.0 - pt.aligned.mean()) if len(pt) else 1.0
    missing = float(1.0 - pt.observed.mean()) if len(pt) else 1.0
    misal = float(pt.misaligned.sum() / max(1, pt.observed.sum()))
    players = sorted(set(floor_s) | set(hand_s))
    team_of = {int(a): int(b) for a, b in zip(fr["roster_pid"], fr["roster_team"])}
    name_of = {int(a): str(b) for a, b in zip(fr["roster_pid"], fr["roster_name"])}
    pl = pd.DataFrame(dict(player=players, team_id=[team_of.get(p_, 0) for p_ in players],
                           name=[name_of.get(p_, "") for p_ in players],
                           floor_s=[floor_s.get(p_, 0.0) for p_ in players],
                           hand_s=[hand_s.get(p_, 0.0) for p_ in players]))
    qa = dict(gameid=meta["gameid"], date=meta["date"], home=meta["home"], away=meta["away"],
              home_id=meta["home_id"], away_id=meta["away_id"], n_poss=len(pt), fail_share=fail, missing_share=missing, misaligned_share=misal,
              n_frames=int(n), n_live=int(live.sum()), periods=sorted(int(v) for v in np.unique(q)),
              orient={int(k): [bool(v[0]), float(v[1])] for k, v in ori.items()},
              event_id_checked=n_ev, event_id_ok=n_ev_ok, reconciles=bool(red.reconciles()),
              warnings=len(red.warnings))
    shot_sealed = pd.DataFrame([dict(idx=r["idx"], **{k: v for k, v in s.items() if k != "idx"})
                                for r in sealed_rows for s in r.get("shots", [])],
                               columns=["idx", "seq", "made"])
    poss_sealed = pd.DataFrame([dict(idx=r["idx"], pts_home=r["pts_home"], pts_away=r["pts_away"]) for r in sealed_rows])
    open_ = dict(poss=pt, shots=pd.DataFrame(shots), players=pl, corner=pd.DataFrame(corner_ex), qa=qa)
    sealed = dict(poss=poss_sealed, shots=shot_sealed, final_home=red.final_home, final_away=red.final_away,
                  gameid=meta["gameid"], date=meta["date"])
    return open_, sealed
