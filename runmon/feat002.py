"""Experiment 002 features and labels (pure functions, no I/O).

Everything a decision may use is computed from the plays RECEIVED up to that decision (`iter_decisions`
replays the feed in receipt order and reduces the prefix each time). Labels are computed afterwards from
the adjudicated feed and never enter a feature. tests/test_exp002.py holds the no-leak canary: features at
a decision do not change when later plays are altered.

Feature prefix x_ (all home minus away, or signed toward home, unless a side suffix says otherwise):
  shot value by time and source (H-B), possession-start state, stop chains, run state, creator silence
  (H-A, a NAME-EVENT proxy: the feed has no substitutions for most games), foul trouble, timeouts.
Label prefix y2_: margins over the next 1, 2, 4, 8, 16 fresh possessions, rest of quarter and rest of game,
with the label C rule of 001r (the window starts at the first possession not begun at the decision).
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from .core import other
from .possession import Possession, Reduction, close_final, effective_events, reduce_possessions

NS = 1_000_000_000
FGA = {"made2": (2, 0), "made3": (3, 1), "miss2": (0, 0), "miss3": (0, 1)}
HORIZONS = (1, 2, 4, 8, 16)
SOURCES = ("steal", "deadtov", "dreb", "score", "other")
TBINS = ((7, "t00_07"), (15, "t08_15"), (20, "t16_20"), (1e9, "t21p"))
DEFAULT_FT = 0.777
SHRINK_N = 50.0

# ----------------------------------------------------------------------------------------------- names
_TEAMCODE = re.compile(r"^[A-Z]{2,4}$")
_INITIAL = re.compile(r"^[A-Z]\.\S")


def canon_name(name: str) -> str | None:
    """'Cooper Flagg' and 'C.Flagg' -> 'C.Flagg'. Team names and codes -> None."""
    n = (name or "").strip().rstrip(",")
    if not n or _TEAMCODE.match(n):
        return None
    if _INITIAL.match(n):
        return n
    if " " in n:
        first, rest = n.split(" ", 1)
        if first[:1].isupper() and rest[:1].isupper():
            return f"{first[0]}.{rest}"
    return None


_PAT = [
    ("actor", re.compile(r"^(.+?) (?:makes|misses) ")),
    ("ast", re.compile(r"\((.+?) assists\)")),
    ("ast", re.compile(r"\. (.+?) with the assist")),
    ("stl", re.compile(r"stolen by (.+?)\.?$")),
    ("blk", re.compile(r"blocked by (.+?)\)")),
    ("reb", re.compile(r"rebound by (.+?)\.?$")),
    ("reb", re.compile(r"^(.+?) with an? (?:defensive|offensive) rebound")),
    ("foul", re.compile(r"foul on (.+?)\.?$")),
    ("foul", re.compile(r"foul committed by (.+?)\.?$")),
    ("tov", re.compile(r"^(.+?) turnover")),
    ("tov", re.compile(r"^(.+?) (?:with a|is charged with a) turnover")),
]
_SUB = re.compile(r"^Substitution: (.+?) in for (.+?)\.?$")


def _strip_dot(s: str) -> str:
    # "K.Oubre Jr.." -> "K.Oubre Jr." ; "D.Sharpe." -> "D.Sharpe"
    s = s.strip()
    if s.endswith(".."):
        return s[:-1]
    if s.endswith(".") and not s.endswith("Jr.") and not s.endswith("Sr."):
        return s[:-1]
    return s


def players_in_event(e: dict) -> list[tuple[str, str, str]]:
    """(role, team side, canonical name) for every player named in a play. Roles: fgm, ftm, miss, ast, stl,
    blk, reb, foul, tov. Unnamed plays (most txodds misses) return nothing."""
    desc = e.get("desc") or ""
    team = e.get("team")
    et = e.get("etype")
    if not desc or team not in ("home", "away"):
        return []
    out = []
    for role, pat in _PAT:
        m = pat.search(desc)
        if not m:
            continue
        nm = canon_name(_strip_dot(m.group(1)))
        if nm is None:
            continue
        side = team
        if role == "actor":
            if et in ("made2", "made3"):
                role = "fgm"
            elif et == "ft_made":
                role = "ftm"
            elif et in ("miss2", "miss3", "ft_miss"):
                role = "miss"
            else:
                continue
        elif role in ("stl", "blk"):
            side = other(team)
        elif role == "tov" and et != "turnover":
            continue
        elif role == "reb" and et != "rebound":
            continue
        elif role == "foul" and not str(et).startswith("foul"):
            continue
        out.append((role, side, nm))
    return out


def substitution(e: dict) -> tuple[str, str, str] | None:
    """(team side, player in, player out) for a statsperform line-up change."""
    if e.get("etype") != "substitution" or e.get("team") not in ("home", "away"):
        return None
    m = _SUB.match(e.get("desc") or "")
    if not m:
        return None
    a, b = canon_name(_strip_dot(m.group(1))), canon_name(_strip_dot(m.group(2)))
    return (e["team"], a, b) if a and b else None


def game_player_totals(events: list[dict]) -> dict[str, dict[str, Counter]]:
    """Per side: 'create' = assists + made field goals + turnovers, 'pts' = points, per named player."""
    out = {s: {"create": Counter(), "pts": Counter()} for s in ("home", "away")}
    for e in events:
        for role, side, nm in players_in_event(e):
            if role in ("fgm", "ast", "tov"):
                out[side]["create"][nm] += 1
            if role == "fgm":
                out[side]["pts"][nm] += 3 if e["etype"] == "made3" else 2
            elif role == "ftm":
                out[side]["pts"][nm] += 1
    return out


def roles_from_prior(create: Counter, pts: Counter, n_games: int, min_games: int = 3) -> dict | None:
    """Creator (rank 1 by create), placebo (rank 5) and the two leading scorers, from EARLIER games only."""
    if n_games < min_games or len(create) < 5 or len(pts) < 2:
        return None
    rc = [n for n, _ in sorted(create.items(), key=lambda kv: (-kv[1], kv[0]))]
    rp = [n for n, _ in sorted(pts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {"creator": rc[0], "placebo": rc[4], "scorers": rp[:2]}


# ----------------------------------------------------------------------------------------------- time
def game_elapsed(period: int | None, clock_s: float | None) -> float | None:
    if period is None or clock_s is None:
        return None
    if period <= 4:
        return (period - 1) * 720.0 + (720.0 - clock_s)
    return 2880.0 + (period - 5) * 300.0 + (300.0 - clock_s)


def seconds_remaining(period: int | None, clock_s: float | None) -> float | None:
    if period is None or clock_s is None:
        return None
    return (4 - period) * 720.0 + clock_s if period <= 4 else clock_s


# ----------------------------------------------------------------------------------------------- possessions
def possession_source(prev: Possession | None, p: Possession) -> str:
    """How possession p started, read from how the previous one ended."""
    if prev is None or prev.period != p.period:
        return "other"
    r = prev.end_reason
    if r == "turnover":
        return "steal" if prev.live_tov > 0 else "deadtov"
    if r == "def_rebound":
        return "dreb"
    if r in ("made_fg", "ft_made"):
        return "score"
    return "other"


def _tbin(dt: float | None) -> str:
    if dt is None or dt < 0:
        return "tna"
    for hi, name in TBINS:
        if dt <= hi:
            return name
    return "t21p"


def annotate(possessions: list[Possession], events: list[dict]) -> list[dict]:
    """One dict per possession: source, seconds to first action, field-goal attempts with their bucket key,
    whether a timeout preceded the first action. `events` are sorted by (period, seq). An event belongs to
    possession i when it lies after possession i-1's last action and not after possession i's last action
    (the last, unfinished possession takes everything that remains)."""
    out = []
    ei = 0
    n_ev = len(events)
    prev: Possession | None = None
    for i, p in enumerate(possessions):
        last = i == len(possessions) - 1
        hi = (p.period, p.end_seq if p.end_seq is not None else 1 << 60)
        if last and p.status != "confirmed":
            hi = (1 << 30, 1 << 60)
        mine = []
        while ei < n_ev and (events[ei]["period"], events[ei]["seq"]) <= hi:
            mine.append(events[ei])
            ei += 1
        src = possession_source(prev, p)
        ref = None
        if prev is not None and prev.period == p.period:
            ref = p.start_clock_s if src in ("steal", "deadtov", "dreb") else prev.end_clock_s
        shots, first_dt, timeout_before, orb_clock, n_fga, blocked = [], None, False, None, 0, 0
        acted = False
        for e in mine:
            et = e["etype"]
            if e["period"] != p.period:
                continue
            if et == "timeout" and not acted:
                timeout_before = True
            if et == "rebound" and e.get("team") == p.team and acted:
                orb_clock = e.get("clock_s")
            is_action = (et in FGA or et in ("ft_made", "ft_miss", "turnover", "foul_offensive")) and e.get("team") == p.team
            if is_action and not acted:
                acted = True
                c = e.get("clock_s")
                if ref is not None and c is not None:
                    first_dt = ref - c
            if et in FGA and e.get("team") == p.team:
                pts, three = FGA[et]
                c = e.get("clock_s")
                if n_fga == 0:
                    key = f"{src}|{_tbin(first_dt)}|{'3' if three else '2'}"
                elif (not three) and orb_clock is not None and c is not None and 0 <= orb_clock - c <= 4:
                    key = "putback|2"
                else:
                    key = f"second|{'3' if three else '2'}"
                n_fga += 1
                if "blocked" in (e.get("desc") or "").lower():
                    blocked += 1
                shots.append((key, pts))
        out.append({"idx": p.idx, "team": p.team, "period": p.period, "status": p.status, "source": src,
                    "first_dt": first_dt, "shots": shots, "fta": p.fta, "pts_off": p.pts_off, "margin": p.margin,
                    "timeout_before": timeout_before, "n_fga": n_fga, "blocked": blocked, "tov": p.tov,
                    "end_reason": p.end_reason, "live_tov": p.live_tov})
        prev = p
    return out


def fit_tables(games_events: list[list[dict]]) -> dict:
    """Shot-bucket values and possession-start values from TRAINING games (adjudicated possessions).

    shot[key] = points per attempt, shrunk toward its shot-type mean with SHRINK_N pseudo-attempts.
    start[source] = points per possession by how the possession started; start_mean = overall."""
    s_pts, s_n = defaultdict(float), defaultdict(float)
    t_pts, t_n = defaultdict(float), defaultdict(float)
    st_pts, st_n = defaultdict(float), defaultdict(float)
    ftm = fta = 0
    for ev in games_events:
        red = close_final(reduce_possessions(ev))
        for a, p in zip(annotate(red.possessions, ev), red.possessions):
            for key, pts in a["shots"]:
                s_pts[key] += pts
                s_n[key] += 1
                t = key.rsplit("|", 1)[1]
                t_pts[t] += pts
                t_n[t] += 1
            st_pts[a["source"]] += p.pts_off
            st_n[a["source"]] += 1
            ftm += p.ftm
            fta += p.fta
    type_mean = {t: t_pts[t] / max(1.0, t_n[t]) for t in ("2", "3")}
    shot = {}
    for k in s_n:
        t = k.rsplit("|", 1)[1]
        shot[k] = round((s_pts[k] + SHRINK_N * type_mean[t]) / (s_n[k] + SHRINK_N), 4)
    n_all = sum(st_n.values())
    return {"shot": shot, "shot_n": {k: int(v) for k, v in s_n.items()},
            "type_mean": {k: round(v, 4) for k, v in type_mean.items()},
            "ft": round(ftm / max(1, fta), 4),
            "start": {k: round(st_pts[k] / max(1.0, st_n[k]), 4) for k in st_n},
            "start_n": {k: int(v) for k, v in st_n.items()},
            "start_mean": round(sum(st_pts.values()) / max(1.0, n_all), 4), "n_games": len(games_events)}


def poss_xpts(a: dict, tables: dict) -> float:
    tm = tables["type_mean"]
    x = sum(tables["shot"].get(k, tm[k.rsplit("|", 1)[1]]) for k, _ in a["shots"])
    return x + a["fta"] * tables.get("ft", DEFAULT_FT)


# ----------------------------------------------------------------------------------------------- features
def _diff(f: dict, name: str) -> None:
    h, a = f.get(f"{name}_home"), f.get(f"{name}_away")
    f[f"{name}_diff"] = (h - a) if (h is not None and a is not None) else None


def decision_features(events: list[dict], red: Reduction, trig_idx: int, tables: dict, roles: dict | None = None) -> dict:
    """Features at one decision from the received plays only. `roles` = {side: roles_from_prior(...) | None}."""
    f: dict = {}
    poss = red.possessions
    ann = annotate(poss, events)
    conf = [a for a in ann if a["status"] == "confirmed"]
    le = events[-1] if events else None
    period = le["period"] if le else None
    clock = le.get("clock_s") if le else None
    hs, as_ = (le["home_pts"], le["away_pts"]) if le else (0, 0)
    f["a_n_poss"] = len(conf)
    f["a_period"] = period
    f["a_sec_rem"] = seconds_remaining(period, clock)
    f["a_margin"] = hs - as_
    f["a_total"] = hs + as_
    cur = poss[-1] if poss else None
    nxt = None
    if cur is not None:
        if cur.status == "confirmed":
            nxt = other(cur.team) if cur.end_reason != "period_end" else None
        elif cur.status == "provisional":
            nxt = other(cur.team)
        else:
            nxt = cur.team
    s = 0.0 if nxt is None else (1.0 if nxt == "home" else -1.0)
    f["a_next_off"] = s
    n_begun = max(0, len(poss) - 1 - trig_idx)
    f["a_n_begun"] = n_begun
    # Who has the first FRESH possession (the first one in every 002 label window): the opponent of the team
    # whose possession is the latest one received, whether that one is finished or still under way.
    fresh = other(cur.team) if cur is not None and not (cur.status == "confirmed" and cur.end_reason == "period_end") else None
    f["a_fresh_off"] = 0.0 if fresh is None else (1.0 if fresh == "home" else -1.0)
    # team fouls this period (offensive fouls are not team fouls) -> bonus
    tf = {"home": 0, "away": 0}
    for e in events:
        if e["period"] == period and e["etype"] in ("foul_shooting", "foul_personal", "foul_flagrant") and e.get("team") in tf:
            tf[e["team"]] += 1
    f["a_bonus_diff"] = (1.0 if tf["away"] >= 4 else 0.0) - (1.0 if tf["home"] >= 4 else 0.0)   # + = home shoots
    f["a_teamfouls_diff"] = float(tf["away"] - tf["home"])

    # ---- possession-start state of the first fresh possession (known only if nothing has begun) ----
    src = None
    if n_begun == 0 and 0 <= trig_idx < len(poss) and nxt is not None:
        t = poss[trig_idx]
        r = t.end_reason
        src = ("steal" if t.live_tov > 0 else "deadtov") if r == "turnover" else "dreb" if r == "def_rebound" \
            else "score" if r in ("made_fg", "ft_made") else "other"
    for k in ("steal", "deadtov", "dreb", "score"):
        f[f"x_src_{k}"] = s if src == k else 0.0
    f["x_start_val"] = s * (tables["start"].get(src, tables["start_mean"]) - tables["start_mean"]) if src else 0.0
    last_end = (poss[trig_idx].period, poss[trig_idx].end_seq) if 0 <= trig_idx < len(poss) else (0, 0)
    f["x_ato"] = s if any(e["etype"] == "timeout" and (e["period"], e["seq"]) > last_end for e in events[-6:]) else 0.0

    # ---- run state ----
    mar = [a["margin"] for a in conf]
    for k in (4, 8, 12):
        f[f"x_m{k}"] = float(sum(mar[-k:])) if len(mar) >= k else None
    run_team, run_pts, run_poss = None, 0, 0
    for a in reversed(conf):
        m = a["margin"]
        if m == 0:
            run_poss += 1 if run_team else 0
            continue
        t = "home" if m > 0 else "away"
        if run_team is None:
            run_team = t
        if t != run_team:
            break
        run_pts += abs(m)
        run_poss += 1
    f["x_run"] = float(run_pts if run_team == "home" else -run_pts if run_team == "away" else 0)

    # ---- per team: shot value by time and source, stops, chains ----
    for side in ("home", "away"):
        mine = [a for a in conf if a["team"] == side]
        opp = [a for a in conf if a["team"] != side]
        w = mine[-10:]
        if len(w) < 5:
            for nm in ("xq", "luck2", "early", "late", "fsdt", "blk"):
                f[f"x_{nm}_{side}"] = None
        else:
            xq = sum(poss_xpts(a, tables) for a in w) / len(w)
            f[f"x_xq_{side}"] = xq
            f[f"x_luck2_{side}"] = sum(a["pts_off"] for a in w) / len(w) - xq
            dts = [a["first_dt"] for a in w if a["first_dt"] is not None and a["first_dt"] >= 0]
            f[f"x_early_{side}"] = (sum(1 for d in dts if d <= 7) / len(dts)) if len(dts) >= 3 else None
            f[f"x_late_{side}"] = (sum(1 for d in dts if d >= 21) / len(dts)) if len(dts) >= 3 else None
            f[f"x_fsdt_{side}"] = (sum(dts) / len(dts)) if len(dts) >= 3 else None
            nf = sum(a["n_fga"] for a in w)
            f[f"x_blk_{side}"] = (sum(a["blocked"] for a in w) / nf) if nf else None
        streak = 0
        for a in reversed(opp):
            if a["pts_off"] > 0:
                break
            streak += 1
        f[f"x_stopstreak_{side}"] = float(streak)
        f[f"x_stops5_{side}"] = float(sum(1 for a in opp[-5:] if a["pts_off"] == 0)) if len(opp) >= 5 else None
        f[f"x_chain_{side}"] = float(sum(1 for a in mine[-6:] if a["pts_off"] > 0 and a["source"] in ("steal", "deadtov", "dreb"))) \
            if len(mine) >= 6 else None
    for nm in ("xq", "luck2", "early", "late", "fsdt", "blk", "stopstreak", "stops5", "chain"):
        _diff(f, f"x_{nm}")

    # ---- named players: creator silence (H-A), leading scorers silent, foul trouble ----
    now_g = game_elapsed(period, clock)
    last_seen: dict[tuple[str, str], tuple[float | None, tuple[int, int]]] = {}
    fouls: Counter = Counter()
    for e in events:
        for role, side, nm in players_in_event(e):
            last_seen[(side, nm)] = (game_elapsed(e["period"], e.get("clock_s")), (e["period"], e["seq"]))
            if role == "foul" and e["etype"] != "foul_technical":
                fouls[(side, nm)] += 1
    limit = min(5, (period or 1) + 1)
    for side in ("home", "away"):
        r = (roles or {}).get(side)
        mine = [a for a in conf if a["team"] == side]
        if r is None or len(mine) < 9 or now_g is None:
            for nm in ("creator_silent", "placebo_silent", "stars_silent", "creator_inv", "foultrouble"):
                f[f"x_{nm}_{side}"] = None
            continue
        # threshold: the last action of the possession before this team's 8th most recent possession
        first8 = mine[-8]["idx"]
        thr = (poss[first8 - 1].period, poss[first8 - 1].end_seq or 0) if first8 > 0 else (0, 0)

        def silent(nm: str) -> float:
            ls = last_seen.get((side, nm))
            if ls is None:
                return 1.0
            recent_time = ls[0] is not None and now_g - ls[0] <= 300
            return 0.0 if (recent_time or ls[1] > thr) else 1.0

        f[f"x_creator_silent_{side}"] = silent(r["creator"])
        f[f"x_placebo_silent_{side}"] = silent(r["placebo"])
        f[f"x_stars_silent_{side}"] = 1.0 if all(silent(n) for n in r["scorers"]) else 0.0
        ls = last_seen.get((side, r["creator"]))
        f[f"x_creator_inv_{side}"] = 0.0 if ls is None or ls[0] is None else max(0.0, 1.0 - (now_g - ls[0]) / 600.0)
        key = {r["creator"], *r["scorers"]}
        f[f"x_foultrouble_{side}"] = float(sum(1 for n in key if fouls[(side, n)] >= limit))
    for nm in ("creator_silent", "placebo_silent", "stars_silent", "creator_inv", "foultrouble"):
        _diff(f, f"x_{nm}")
    return f


# ----------------------------------------------------------------------------------------------- replay
def iter_decisions(plays_with_wall: list[tuple[dict, int]], delay_s: float = 1.0):
    """Replay plays in receipt order (wall second, then feed order). Yields, at every newly confirmed possession
    end, (recv_ns, trigger_idx, events_prefix, live_reduction). Same rule as runmon.state.GameState._on_pbp."""
    order = sorted(range(len(plays_with_wall)), key=lambda i: (plays_with_wall[i][1], i))
    payloads: list[dict] = []
    emitted: set[str] = set()
    for i in order:
        p, w = plays_with_wall[i]
        payloads.append(p)
        events = effective_events(payloads)
        red = reduce_possessions(events)
        new = [q for q in red.possessions if q.status == "confirmed" and q.end_play_id and q.end_play_id not in emitted]
        if not new:
            continue
        for q in new:
            emitted.add(q.end_play_id)
        yield int(round((w + delay_s) * NS)), new[-1].idx, events, red


# ----------------------------------------------------------------------------------------------- labels
def find_after_idx(adj: Reduction, end_play_id: str | None, end_seq: int | None) -> int:
    for p in adj.possessions:
        if p.end_play_id == end_play_id:
            return p.idx
    idx = -1
    for p in adj.possessions:
        if end_seq is not None and p.end_seq is not None and p.end_seq <= end_seq:
            idx = p.idx
    return idx


def fresh_labels(adj: Reduction, after_idx: int, n_begun: int, period: int | None) -> dict:
    """Label C at several horizons. The window starts at possession after_idx + 1 + n_begun of the adjudicated
    feed: every possession that had begun at the decision (so every point then on the scoreboard and every
    received action) is before it."""
    ps = adj.possessions
    start = after_idx + 1 + max(0, n_begun)
    lab: dict = {"y2_start_idx": start}
    for n in HORIZONS:
        w = ps[start:start + n]
        lab[f"y2_m{n}"] = float(sum(p.margin for p in w)) if len(w) == n else None
    q = [p for p in ps[start:] if p.period == period]
    lab["y2_mq"] = float(sum(p.margin for p in q)) if q else None
    lab["y2_nq"] = len(q)
    rest = ps[start:]
    lab["y2_mfinal"] = float(sum(p.margin for p in rest)) if rest else None
    lab["y2_nfinal"] = len(rest)
    lab["y2_home_win"] = (1.0 if adj.final_home > adj.final_away else 0.0) if adj.final_home != adj.final_away else None
    return lab
