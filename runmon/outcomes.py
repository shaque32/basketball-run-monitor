"""Outcomes: adjudicated basketball results and paper fills, linked to decisions by id.

Kept apart from runmon.state on purpose. Nothing here is imported by the feature
builder or by a policy; a test (tests/test_isolation.py) enforces that.
"""
from __future__ import annotations

from .core import Record
from .possession import close_final, effective_events, reduce_possessions, window_label


def adjudicated_possessions(records: list[Record]):
    """Possessions from the final state of the feed (all revisions applied)."""
    ev = effective_events([r.payload for r in records if r.stream == "pbp"])
    return close_final(reduce_possessions(ev))


def basketball_outcome(adj, end_play_id: str | None, end_seq: int | None, n: int = 8, swing: int = 6) -> dict:
    """Window label for a decision taken after the possession ending with `end_play_id`.

    If a later correction removed or moved that play, the window starts at the first adjudicated
    possession that begins after the decision's last known sequence and the label is flagged.
    """
    idx, basis = None, "play_id"
    for p in adj.possessions:
        if p.end_play_id == end_play_id:
            idx = p.idx
            break
    if idx is None:
        basis = "sequence_fallback"
        idx = -1
        for p in adj.possessions:
            if end_seq is not None and p.end_seq is not None and p.end_seq <= end_seq:
                idx = p.idx
    lab = window_label(adj.possessions, idx, n, swing).to_dict()
    lab["basis"] = basis
    lab["window_end_seq"] = adj.possessions[idx + n].end_seq if lab["complete"] else None
    return lab


def visible_overlap(adj, after_idx: int, seen_home: int, seen_away: int) -> dict:
    """Points inside the label window that were already on the scoreboard at the decision instant.

    A made basket is only confirmed by the next possession's first event. When that event is itself a
    score, its points are visible to the features (running score) and also belong to the first window
    possession. `seen_*` is the score shown at the decision; the overlap is that score minus the
    adjudicated score at the end of possession `after_idx`. Subtract it from the window margin to get
    a target made only of points scored after the decision.
    """
    done = adj.possessions[:after_idx + 1] if after_idx >= 0 else []
    base_h = adj.unassigned_home + sum(p.pts_home for p in done)
    base_a = adj.unassigned_away + sum(p.pts_away for p in done)
    h, a = seen_home - base_h, seen_away - base_a
    return {"seen_home": h, "seen_away": a, "seen_margin": h - a, "seen_points": h + a}


def game_result(adj) -> dict:
    return {"final_home": adj.final_home, "final_away": adj.final_away, "reconciles": adj.reconciles(),
            "n_possessions": len(adj.possessions)}
