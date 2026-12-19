"""Possession state machine.

`reduce_possessions(events)` is a pure function from the currently known
play-by-play events (latest revision of each play, deleted plays removed,
sorted by provider sequence) to a list of possessions. Because it is pure, a
correction or a late event is handled by reducing again; nothing is patched in
place. The replay engine calls it after every play-by-play receipt and acts
only on possessions that are newly *confirmed*.

Definitions (frozen for experiment 001, see experiments/001/protocol.md):
  * A possession belongs to the team with control of the ball. It ends on a
    change of control or at the end of a period.
  * An offensive rebound continues the possession.
  * An and-one free throw belongs to the possession of the made basket.
  * Free throws after a shooting or bonus foul belong to the fouled team's
    possession. The possession ends on a made final free throw or on a
    defensive rebound of a missed one.
  * Technical free throws do not change control. Their points are added to
    the possession in progress and flagged `technical_ft`. Points always keep
    their team, so a window margin is correct even when the points sit in the
    other team's possession.
  * After a flagrant foul the fouled team shoots and keeps the ball: the free
    throws and the following play are one possession, flagged `flagrant`.
  * Points are taken from the running score in the feed, not from the event
    type, so possession points always reconcile with the final score. A
    disagreement between the two is flagged `unusual_points`; a score that
    goes down is flagged `score_correction`.
  * Period ends close the possession in progress. A possession with no shot,
    free throw or turnover (for example a rebound at the horn) is discarded.
  * An offensive foul is a turnover even when the feed sends no turnover event
    with it: the possession counts and ends there.
  * A rebound credited to the defence is overturned (flag `rebound_overturned`,
    the shooting team's possession continues with an offensive rebound) when the
    credited team does nothing and either the feed's own text called the rebound
    offensive and the shooting team plays next, or the shooting team is sent to
    the line (a loose-ball foul on the rebound: free throws are never awarded
    for an offensive foul). A decision already taken at that rebound keeps its
    record; its label is then found by sequence, not by play id.
  * Offsetting technical fouls (one on each team) carry no free throw.

End states:
  open         in progress
  provisional  a terminal-looking event was seen (made basket or made free
               throw) but an and-one or another free throw could still follow
  confirmed    a later event proves the change of control (turnover and
               defensive rebound confirm themselves)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .core import other

SHOT_MADE = {"made2": 2, "made3": 3}
SHOT_MISS = {"miss2", "miss3"}
LIVE_ACTIONS = {"made2", "made3", "miss2", "miss3", "turnover", "rebound"}
_FT_OF = re.compile(r"(\d)\s+of\s+(\d)")


@dataclass
class Possession:
    idx: int
    team: str                      # "home" | "away"
    period: int
    start_seq: int
    end_seq: int | None = None     # seq of the last event that belongs to this possession
    end_play_id: str | None = None
    end_reason: str = "open"       # made_fg | ft_made | turnover | def_rebound | period_end | implicit | open
    status: str = "open"           # open | provisional | confirmed
    confirm_seq: int | None = None  # seq of the event that proved the end
    pts_home: int = 0
    pts_away: int = 0
    fg2a: int = 0
    fg2m: int = 0
    fg3a: int = 0
    fg3m: int = 0
    fta: int = 0
    ftm: int = 0
    orb: int = 0
    tov: int = 0
    live_tov: int = 0
    start_clock_s: float | None = None
    end_clock_s: float | None = None
    flags: list[str] = field(default_factory=list)
    n_actions: int = 0

    def flag(self, f: str) -> None:
        if f not in self.flags:
            self.flags.append(f)

    @property
    def pts_off(self) -> int:
        return self.pts_home if self.team == "home" else self.pts_away

    @property
    def margin(self) -> int:
        """Home points minus away points scored during this possession."""
        return self.pts_home - self.pts_away

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


@dataclass
class Reduction:
    possessions: list[Possession]
    unassigned_home: int = 0
    unassigned_away: int = 0
    final_home: int = 0
    final_away: int = 0
    warnings: list[str] = field(default_factory=list)

    def confirmed(self) -> list[Possession]:
        return [p for p in self.possessions if p.status == "confirmed"]

    def reconciles(self) -> bool:
        h = sum(p.pts_home for p in self.possessions) + self.unassigned_home
        a = sum(p.pts_away for p in self.possessions) + self.unassigned_away
        return h == self.final_home and a == self.final_away


def effective_events(pbp_payloads: list[dict]) -> list[dict]:
    """Collapse a receipt-ordered list of pbp payloads to the latest revision of each play.

    Later payloads for the same play_id replace earlier ones; a payload with
    deleted=True removes the play. Result is sorted by (period, seq, play_id).
    """
    latest: dict[str, dict] = {}
    for p in pbp_payloads:
        if p.get("deleted"):
            latest.pop(p["play_id"], None)
        else:
            latest[p["play_id"]] = p
    return sorted(latest.values(), key=lambda p: (p["period"], p["seq"], p["play_id"]))


def reduce_possessions(events: list[dict]) -> Reduction:
    poss: list[Possession] = []
    red = Reduction(poss)
    cur: Possession | None = None
    awaiting: str | None = None          # team whose miss is waiting for a rebound
    awaiting_ft = False                  # the miss was a free throw
    held_reb: dict | None = None         # rebound after a missed FT, resolved by the next event
    tech: dict[str, int] = {"home": 0, "away": 0}
    flagrant_for: str | None = None
    period: int | None = None
    ph = pa = 0                          # previous running score
    # (possession closed by a defensive rebound, empty possession it opened, feed text said "offensive")
    undo: tuple[Possession, Possession, bool] | None = None

    def open_(team: str, e: dict) -> Possession:
        nonlocal cur
        cur = Possession(len(poss), team, e["period"], e["seq"], start_clock_s=e.get("clock_s"))
        poss.append(cur)
        return cur

    def close(reason: str, e: dict | None, status: str = "confirmed") -> None:
        nonlocal cur, awaiting, awaiting_ft
        if cur is None:
            return
        if cur.n_actions == 0 and cur.pts_home == 0 and cur.pts_away == 0:
            poss.pop()              # nothing happened (e.g. rebound at the horn)
            for i, p in enumerate(poss):
                p.idx = i
        else:
            cur.end_reason = reason
            cur.status = status
            cur.confirm_seq = e["seq"] if e is not None else None
        cur = None
        awaiting = None
        awaiting_ft = False

    def touch(e: dict) -> None:
        assert cur is not None
        cur.end_seq = e["seq"]
        cur.end_play_id = e["play_id"]
        cur.end_clock_s = e.get("clock_s")
        cur.n_actions += 1

    def overturn_rebound(team: str, e: dict, need_text: bool) -> bool:
        """Undo a defensive rebound whose team did nothing before `team` (the shooting team) acts again."""
        nonlocal cur, undo
        if undo is None or cur is None or undo[1] is not cur or cur.team == team:
            return False
        prev, _, text_offensive = undo
        if (cur.n_actions or cur.flags or cur.pts_home or cur.pts_away or prev.team != team
                or prev.period != e["period"] or (need_text and not text_offensive)):
            return False
        poss.pop()
        cur = prev
        cur.status = "open"
        cur.end_reason = "open"
        cur.confirm_seq = None
        cur.orb += 1
        cur.flag("rebound_overturned")
        undo = None
        return True

    def ensure_offense(team: str, e: dict) -> Possession:
        """Make `team` the offense for a live action, closing whatever preceded it."""
        nonlocal awaiting, awaiting_ft
        if cur is None:
            return open_(team, e)
        overturn_rebound(team, e, need_text=True)
        if cur.team == team:
            if cur.status == "provisional":
                close(cur.end_reason, e)
                p = open_(team, e)
                p.flag("consecutive_same_team")
                return p
            if awaiting == team:
                cur.orb += 1
                cur.flag("implicit_orb")
                awaiting = None
                awaiting_ft = False
            return cur
        reason = cur.end_reason if cur.status == "provisional" else "implicit"
        if reason == "implicit" and "offensive_foul" in cur.flags and cur.tov == 0:
            cur.tov += 1            # offensive foul with no turnover event in the feed
            reason = "turnover"
        if reason == "implicit":
            cur.flag("implicit_change")
        close(reason, e)
        return open_(team, e)

    def apply_rebound(e: dict) -> None:
        nonlocal awaiting, awaiting_ft, undo
        team = e.get("team")
        desc = (e.get("desc") or "").lower()
        if awaiting is None:
            if cur is not None:
                cur.flag("rebound_without_miss")
            return
        if team is None:
            if "offensive" in desc:
                team = awaiting
            elif "defensive" in desc:
                team = other(awaiting)
            else:
                if cur is not None:
                    cur.flag("ambiguous_rebound")
                team = other(awaiting)
        if team == awaiting:
            if cur is not None:
                cur.orb += 1
            awaiting = None
            awaiting_ft = False
            return
        # defensive rebound: change of control, self-confirming
        prev = cur
        if cur is not None:
            close("def_rebound", e)
        opened = open_(team, e)
        undo = (prev, opened, "offensive" in desc) if prev is not None and prev.status == "confirmed" else None

    for e in events:
        et = e["etype"]
        team = e.get("team")
        # --- resolve a held rebound (after a missed free throw) ---
        if held_reb is not None:
            hr, held_reb = held_reb, None
            if et in ("ft_made", "ft_miss") and cur is not None and team == cur.team:
                pass  # dead-ball rebound between free throws: ignore it
            else:
                apply_rebound(hr)
        # --- period handling ---
        if period is None:
            period = e["period"]
        elif e["period"] != period:
            if cur is not None:
                if cur.status != "provisional":
                    cur.flag("period_end")
                close(cur.end_reason if cur.status == "provisional" else "period_end", e)
            period = e["period"]
            tech = {"home": 0, "away": 0}
            flagrant_for = None
        # --- points from the running score ---
        dh = e["home_pts"] - ph
        da = e["away_pts"] - pa
        ph, pa = e["home_pts"], e["away_pts"]
        expected_h = expected_a = 0
        if et in SHOT_MADE and team:
            if team == "home":
                expected_h = SHOT_MADE[et]
            else:
                expected_a = SHOT_MADE[et]
        elif et == "ft_made" and team:
            if team == "home":
                expected_h = 1
            else:
                expected_a = 1

        if et in ("start_period", "end_period"):
            if et == "end_period" and cur is not None:
                if cur.status != "provisional":
                    cur.flag("period_end")
                close(cur.end_reason if cur.status == "provisional" else "period_end", e)
        elif et in SHOT_MADE or et in SHOT_MISS:
            if team is None:
                red.warnings.append(f"shot without team at seq {e['seq']}")
            else:
                tech = {"home": 0, "away": 0}
                if flagrant_for and flagrant_for != team:
                    flagrant_for = None
                p = ensure_offense(team, e)
                touch(e)
                flagrant_for = None
                three = et in ("made3", "miss3")
                if three:
                    p.fg3a += 1
                else:
                    p.fg2a += 1
                if et in SHOT_MADE:
                    if three:
                        p.fg3m += 1
                    else:
                        p.fg2m += 1
                    p.status = "provisional"
                    p.end_reason = "made_fg"
                    awaiting = None
                else:
                    awaiting = team
                    awaiting_ft = False
        elif et == "rebound":
            if awaiting is not None and awaiting_ft:
                held_reb = e
            else:
                apply_rebound(e)
        elif et == "turnover":
            if team is None:
                red.warnings.append(f"turnover without team at seq {e['seq']}")
            else:
                tech = {"home": 0, "away": 0}
                p = ensure_offense(team, e)
                touch(e)
                p.tov += 1
                d = (e.get("desc") or "").lower()
                if "stolen" in d or "steal" in d:
                    p.live_tov += 1
                close("turnover", e)
                flagrant_for = None
                open_(other(team), e)
        elif et in ("ft_made", "ft_miss"):
            if team is None:
                red.warnings.append(f"free throw without team at seq {e['seq']}")
            elif tech[team] > 0:
                tech[team] -= 1
                if cur is not None:
                    cur.flag("technical_ft")
            else:
                if cur is not None and cur.team != team:
                    overturn_rebound(team, e, need_text=False)
                if cur is None:
                    p = open_(team, e)
                elif cur.team == team:
                    p = cur
                    if p.status == "provisional":
                        if p.end_reason == "made_fg":
                            p.flag("and_one")
                        p.status = "open"
                        p.end_reason = "open"
                    awaiting = None
                    awaiting_ft = False
                else:
                    reason = cur.end_reason if cur.status == "provisional" else "implicit"
                    if reason == "implicit":
                        cur.flag("foul_change")
                    close(reason, e)
                    p = open_(team, e)
                touch(e)
                p.fta += 1
                retained = flagrant_for == team
                if retained:
                    p.flag("flagrant")
                if et == "ft_made":
                    p.ftm += 1
                    if not retained:
                        p.status = "provisional"
                        p.end_reason = "ft_made"
                else:
                    m = _FT_OF.search(e.get("desc") or "")
                    more = bool(m and int(m.group(1)) < int(m.group(2)))
                    if not retained and not more:
                        awaiting = team
                        awaiting_ft = True
        elif et == "foul_technical":
            if team is not None:
                if tech[team] > 0:
                    tech[team] -= 1         # offsetting technicals: no free throw for either side
                else:
                    tech[other(team)] += 1
        elif et == "foul_flagrant":
            if team is not None:
                flagrant_for = other(team)
                if cur is not None and cur.team == team and cur.status != "provisional":
                    # flagrant by the offense: their possession is over
                    cur.flag("flagrant_by_offense")
        elif et == "foul_offensive":
            if team is not None:
                p = ensure_offense(team, e)
                p.flag("offensive_foul")
                touch(e)                    # the foul is the action that ends the trip
        elif et in ("foul_shooting", "foul_personal"):
            # A foul by the scoring team's opponent right after a made basket may be an and-one:
            # leave the provisional end alone. A foul by the team that just scored proves the
            # other team has the ball.
            if cur is not None and cur.status == "provisional" and team == cur.team:
                reason = cur.end_reason
                t = cur.team
                close(reason, e)
                open_(other(t), e)
        else:
            # timeout, substitution, review, jump_ball, other: no change of control.
            # They do confirm a provisional end (nothing can be added to a dead ball
            # after play has moved on), except directly after a made basket where an
            # and-one free throw may still be reported next.
            if cur is not None and cur.status == "provisional" and et in ("timeout", "substitution") \
                    and cur.end_reason == "ft_made":
                pass

        # --- assign points ---
        if dh or da:
            target = cur if cur is not None else (poss[-1] if poss else None)
            if target is None:
                red.unassigned_home += dh
                red.unassigned_away += da
            else:
                target.pts_home += dh
                target.pts_away += da
                if cur is None:
                    target.flag("points_after_close")
                if dh < 0 or da < 0:
                    target.flag("score_correction")
                elif (dh, da) != (expected_h, expected_a):
                    target.flag("unusual_points")
        elif expected_h or expected_a:
            if cur is not None:
                cur.flag("unusual_points")

    if held_reb is not None:
        apply_rebound(held_reb)
    if cur is not None and cur.n_actions == 0 and cur.pts_home == 0 and cur.pts_away == 0:
        poss.pop()
    red.final_home, red.final_away = ph, pa
    return red


def close_final(red: Reduction) -> Reduction:
    """Mark the last possession of a finished game as confirmed (adjudicated labels only)."""
    if red.possessions and red.possessions[-1].status != "confirmed":
        p = red.possessions[-1]
        if p.status == "open":
            p.end_reason = "period_end"
            p.flag("game_end")
        p.status = "confirmed"
    return red


@dataclass
class WindowLabel:
    """Outcome of the next `n` completed possessions after possession `after_idx`."""
    after_idx: int
    n: int
    complete: bool
    n_observed: int
    margin: int | None            # home minus away over the full window (None if incomplete)
    margin_partial: int           # over the observed part
    home_run6: bool | None        # window margin >= +6
    away_run6: bool | None        # window margin <= -6
    first_hit: str | None         # side that first reached a 6-point swing inside the window
    first_hit_k: int | None       # possession count at which it was first reached
    gave_back: bool | None        # first_hit side did not hold >= 6 at the end of the window
    path: list[int]

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


def window_label(possessions: list[Possession], after_idx: int, n: int = 8, swing: int = 6) -> WindowLabel:
    win = possessions[after_idx + 1: after_idx + 1 + n]
    path: list[int] = []
    c = 0
    first_hit = None
    first_k = None
    for k, p in enumerate(win, 1):
        c += p.margin
        path.append(c)
        if first_hit is None and abs(c) >= swing:
            first_hit = "home" if c > 0 else "away"
            first_k = k
    complete = len(win) == n
    margin = c if complete else None
    gave_back = None
    if complete and first_hit is not None:
        held = (c >= swing) if first_hit == "home" else (c <= -swing)
        gave_back = not held
    return WindowLabel(after_idx, n, complete, len(win), margin, c,
                       (c >= swing) if complete else None, (c <= -swing) if complete else None,
                       first_hit, first_k, gave_back, path)
