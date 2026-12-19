"""Rebuild who is on the floor from box-score starters and substitution events.

Rules (experiment 005 protocol):
  * Period 1 starts with the box-score starters (five per team); if a team does not list exactly five, period 1 is
    inferred like any later period.
  * A later period's five are the players who act, or are substituted out, before being substituted in during that
    period. If fewer than five are found, the rest come from the previous period's final five (players who were
    not substituted in during the period), highest box minutes first. Technical fouls and ejections do not count as
    acting (a bench player or coach can be named).
  * A substitution play names the entering player first and the leaving player second (ESPN: "A enters the game
    for B").
  * Seconds on the floor accumulate between consecutive plays by game clock; the gate compares them with the box
    minutes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

_NOT_ACTING = ("Technical", "Ejection")


def period_length(period: int) -> float:
    return 720.0 if period <= 4 else 300.0


@dataclass
class Rebuild:
    lineups: list[tuple[tuple, tuple]]          # per event (home five sorted, away five sorted) after the event
    seconds: dict[int, float]                     # rebuilt seconds on the floor per athlete
    ambiguous_starts: int = 0                     # period-team starts that needed a guess or found more than five
    bad_subs: int = 0                             # substitutions whose leaving player was not on the floor
    notes: list[str] = field(default_factory=list)
    period_start: dict = field(default_factory=dict)   # period -> (home five, away five) at the period's start


def _acts(e: dict) -> bool:
    desc = e.get("desc") or ""
    tt = desc.split(" | ", 1)[0]
    if any(k in tt for k in _NOT_ACTING) and "3-Seconds" not in tt:
        return False
    return e.get("etype") not in ("substitution", "timeout", "start_period", "end_period") and not str(e.get("play_id", "")).endswith("t")


def rebuild(events: list[dict], team_of: dict[int, str], starters: dict[str, list[int]],
            box_minutes: dict[int, float]) -> Rebuild:
    """`team_of`: athlete id -> 'home'|'away' for every player in the box. `starters`: side -> starter ids."""
    by_period: dict[int, list[int]] = {}
    for i, e in enumerate(events):
        by_period.setdefault(e["period"], []).append(i)
    lineups: list = [None] * len(events)
    secs: dict[int, float] = {}
    amb = bad = 0
    pstart: dict = {}
    prev = {s: list(starters.get(s, [])) for s in ("home", "away")}
    for pn in sorted(by_period):
        idx = by_period[pn]
        seen_in: set[int] = set()
        start = {"home": [], "away": []}
        for i in idx:
            e = events[i]
            if e["etype"] == "substitution":
                a_in, a_out = e.get("sub_in", e.get("a1")), e.get("sub_out", e.get("a2"))
                if a_out is not None and a_out not in seen_in and a_out in team_of and a_out not in start[team_of[a_out]]:
                    start[team_of[a_out]].append(a_out)
                if a_in is not None:
                    seen_in.add(a_in)
            elif _acts(e):
                for k in ("a1", "a2", "a3"):
                    a = e.get(k)
                    if a is not None and a not in seen_in and a in team_of and a not in start[team_of[a]]:
                        start[team_of[a]].append(a)
        for s in ("home", "away"):
            if pn == 1 and len(starters.get(s, [])) == 5:
                start[s] = list(starters[s])
                continue
            if len(start[s]) < 5:
                fill = [a for a in prev[s] if a not in start[s] and a not in seen_in]
                need = 5 - len(start[s])
                if len(fill) != need:
                    amb += 1
                fill.sort(key=lambda a: -box_minutes.get(a, 0.0))
                start[s] = start[s] + fill[:need]
            elif len(start[s]) > 5:
                amb += 1
        cur = {s: set(start[s]) for s in ("home", "away")}
        pstart[pn] = (tuple(sorted(cur["home"])), tuple(sorted(cur["away"])))
        last = period_length(pn)
        for i in idx:
            e = events[i]
            c = e["clock_s"]
            if c == c:                                  # NaN clock: no time passes
                c = min(max(c, 0.0), period_length(pn))
                dt_ = max(0.0, last - c)
                for s in ("home", "away"):
                    for a in cur[s]:
                        secs[a] = secs.get(a, 0.0) + dt_
                last = min(last, c)
            if e["etype"] == "substitution":
                a_in, a_out = e.get("sub_in", e.get("a1")), e.get("sub_out", e.get("a2"))
                s = team_of.get(a_out) or team_of.get(a_in)
                if s is not None:
                    if a_out is not None:
                        if a_out in cur[s]:
                            cur[s].discard(a_out)
                        else:
                            bad += 1
                    if a_in is not None:
                        cur[s].add(a_in)
            lineups[i] = (tuple(sorted(cur["home"])), tuple(sorted(cur["away"])))
        for s in ("home", "away"):
            for a in cur[s]:
                secs[a] = secs.get(a, 0.0) + last
        prev = {s: list(cur[s]) for s in ("home", "away")}
    return Rebuild(lineups, secs, amb, bad, period_start=pstart)


def lineup_before_clock(events: list[dict], rb: Rebuild, i: int) -> tuple[tuple, tuple]:
    """The fives in force at play i, leaving out every substitution recorded at play i's own clock reading (those
    happen at the same dead ball and may come after the play): the fives after the last play of the period whose
    clock is strictly earlier in game time, or the period's starting fives."""
    c, per = events[i]["clock_s"], events[i]["period"]
    for k in range(i, -1, -1):
        e = events[k]
        if e["period"] != per:
            break
        if e["clock_s"] == e["clock_s"] and c == c and e["clock_s"] > c:
            return rb.lineups[k]
    return rb.period_start.get(per, ((), ()))


def minutes_check(rb: Rebuild, box_minutes: dict[int, float]) -> dict:
    """Largest and mean absolute difference (minutes) between rebuilt and box minutes over every player who has
    either. Box minutes are whole numbers in most seasons, so up to 0.5 of the difference is rounding."""
    ids = set(a for a, m in box_minutes.items() if m and m > 0) | set(a for a, s in rb.seconds.items() if s > 0)
    err = np.array([abs(rb.seconds.get(a, 0.0) / 60.0 - (box_minutes.get(a) or 0.0)) for a in ids]) if ids else np.zeros(0)
    return dict(n_players=int(len(err)), max_err=float(err.max()) if len(err) else float("nan"),
                mean_err=float(err.mean()) if len(err) else float("nan"),
                within_1=int((err <= 1.0).sum()), ambiguous_starts=rb.ambiguous_starts, bad_subs=rb.bad_subs)


def off_floor_actions(events: list[dict], rb: Rebuild, team_of: dict[int, str]) -> list[tuple[int, int, str]]:
    """(event index, athlete, side) for every play in which a player acts while not in the rebuilt five."""
    out = []
    for i, e in enumerate(events):
        if not _acts(e) or rb.lineups[i] is None:
            continue
        for k in ("a1", "a2", "a3"):
            a = e.get(k)
            s = team_of.get(a)
            if s is not None and a not in rb.lineups[i][0 if s == "home" else 1]:
                out.append((i, a, s))
    return out


def _evidence(events: list[dict], start: int, a: int, period: int) -> str:
    """What the record says next about player `a` after event `start` in the same period: 'in' (substituted in,
    so he was off), 'on' (acts or is substituted out, so he was on) or 'none'."""
    for e in events[start + 1:]:
        if e["period"] != period:
            break
        if e["etype"] == "substitution":
            if e.get("sub_in") == a:
                return "in"
            if e.get("sub_out") == a:
                return "on"
        elif _acts(e) and a in (e.get("a1"), e.get("a2"), e.get("a3")):
            return "on"
    return "none"


def _late_entry(events: list[dict], i: int, a: int) -> bool:
    """True when player `a` is substituted in or out at the same game-clock reading as play i: the record has the
    substitution and the play in the wrong order within one dead ball, not a missing substitution."""
    c, per = events[i]["clock_s"], events[i]["period"]
    for k in (range(i + 1, len(events)), range(i - 1, -1, -1)):
        for j in k:
            e = events[j]
            if e["period"] != per or e["clock_s"] != c:
                break
            if e["etype"] == "substitution" and a in (e.get("sub_in"), e.get("sub_out")):
                return True
    return False


def _pick_leaver(ev: list[dict], i: int, five, per: int, exclude=()) -> int | None:
    """The teammate most likely to have left unrecorded: next mentioned being substituted IN, else never mentioned
    again in the period, else the one whose next mention is latest."""
    rank = []
    for y in five:
        if y in exclude:
            continue
        ev_y = _evidence(ev, i, y, per)
        dist = 0
        if ev_y == "on":
            for k in range(i + 1, len(ev)):
                if ev[k]["period"] != per:
                    break
                if y in (ev[k].get("a1"), ev[k].get("a2"), ev[k].get("a3"), ev[k].get("sub_out")):
                    dist = k - i
                    break
        rank.append(({"in": 0, "none": 1, "on": 2}[ev_y], -dist, y))
    return sorted(rank)[0][2] if rank else None


def _problems(ev: list[dict], rb: Rebuild, team_of: dict[int, str]) -> list[tuple]:
    """Earliest-first list of ('act', index, athlete, side) and ('over', index, None, side) problems."""
    out = [("act", i, a, s) for i, a, s in off_floor_actions(ev, rb, team_of) if not _late_entry(ev, i, a)]
    for k, lu in enumerate(rb.lineups):
        if lu is None or ev[k]["etype"] != "substitution" or ev[k].get("sub_in") is None or ev[k].get("sub_out") is None:
            continue
        for si, s in enumerate(("home", "away")):
            if len(lu[si]) > 5:
                out.append(("over", k, None, s))
    return sorted(out, key=lambda x: x[1])


def _candidate(ev: list[dict], rb: Rebuild, team_of: dict[int, str], prob: tuple, tag: str) -> list[dict]:
    kind, i, a, s = prob
    per = ev[i]["period"]
    if kind == "over":
        five = rb.lineups[i][0 if s == "home" else 1]
        y = _pick_leaver(ev, i, five, per, exclude=(ev[i].get("sub_in"),))
        new = list(ev)
        new.insert(i + 1, dict(ev[i], play_id=f"{ev[i]['play_id']}{tag}", etype="substitution", sub_in=None,
                               sub_out=y, a1=None, a2=y, a3=None, desc="Substitution | repaired", pts=0))
        return new
    j = None
    for k in range(i - 1, -1, -1):
        if ev[k]["period"] != per:
            break
        e = ev[k]
        if e["etype"] == "substitution" and (team_of.get(e.get("sub_in")) == s or team_of.get(e.get("sub_out")) == s):
            j = k
            break
    first = next(k for k in range(len(ev)) if ev[k]["period"] == per)
    pos = j if j is not None else first
    five = rb.lineups[i][0 if s == "home" else 1]
    y = _pick_leaver(ev, i, five, per) if len(five) >= 5 else None
    syn = dict(ev[pos], play_id=f"{ev[pos]['play_id']}{tag}", etype="substitution", sub_in=a, sub_out=y,
               a1=a, a2=y, a3=None, desc="Substitution | repaired", pts=0)
    new = list(ev)
    if j is None:
        syn["clock_s"] = period_length(per)
        new.insert(first, syn)
    else:
        new.insert(j + 1, syn)
    return new


def rebuild_repaired(events: list[dict], team_of: dict[int, str], starters: dict[str, list[int]],
                     box_minutes: dict[int, float], max_tries: int = 12) -> tuple[Rebuild, list[dict], int]:
    """Rebuild, then repair missing substitutions greedily, earliest problem first. Box minutes are NOT used to
    choose a repair (they are the gate).

    Problems: (1) a player acts while not in the rebuilt five (and is not substituted in or out at that same clock
    reading): an unrecorded substitution brought him in. Candidate repair: insert it at his team's latest recorded
    substitution before the play in the same period (the period start if none); nobody leaves if the team has
    fewer than five on the floor, otherwise the teammate chosen by `_pick_leaver`. (2) A team has more than five on
    the floor after a substitution that names both players and whose leaving player was not on the floor: the
    teammate chosen by `_pick_leaver` (never the entering player) leaves there. A candidate is kept only if it
    lowers the number of problems in the whole game; otherwise that problem is left and the next one is tried. At
    most `max_tries` candidates. Returns the rebuild on the repaired play list, the list (synthetic plays have play
    ids containing 's') and the number of repairs kept."""
    ev = list(events)
    rb = rebuild(ev, team_of, starters, box_minutes)
    probs = _problems(ev, rb, team_of)
    kept = tries = 0
    skip: set = set()
    while probs and tries < max_tries:
        todo = [p for p in probs if (p[0], ev[p[1]]["play_id"], p[2], p[3]) not in skip]
        if not todo:
            break
        p = todo[0]
        tries += 1
        new = _candidate(ev, rb, team_of, p, f"s{tries}")
        rb2 = rebuild(new, team_of, starters, box_minutes)
        probs2 = _problems(new, rb2, team_of)
        if len(probs2) < len(probs):
            ev, rb, probs = new, rb2, probs2
            kept += 1
        else:
            skip.add((p[0], ev[p[1]]["play_id"], p[2], p[3]))
    return rb, ev, kept
