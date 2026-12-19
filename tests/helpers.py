"""Hand-built fixtures for the runmon test-suite. Everything here has origin "fixture" and is software-test only."""
from __future__ import annotations

from runmon.core import CENTI, NS, GameMeta, Record, TeamSide, renumber

T0 = 1_800_000_000 * NS       # arbitrary fixed epoch for fixtures (no wall clock anywhere)
TICKER = "KXNBAGAME-FIX-HOM"
AWAY_TICKER = "KXNBAGAME-FIX-AWY"
PTS = {"made2": 2, "made3": 3, "ft_made": 1}


def sec(x: float) -> int:
    return int(round(x * NS))


# ---------------------------------------------------------------- pbp
def plays(spec: list, period: int = 1, seq0: int = 1, home: int = 0, away: int = 0, clock0: float = 720.0,
          prefix: str = "p", clock_step: float = 5.0) -> list[dict]:
    """Build pbp payloads with a running score.

    spec items: (etype, team) | (etype, team, desc) | (etype, team, desc, {overrides}).
    Points are added automatically for made2/made3/ft_made by the acting team unless the
    override dict carries `d=(dh, da)` (score delta) or `score=(h, a)` (absolute running score).
    """
    out = []
    h, a = home, away
    for i, item in enumerate(spec):
        et, team = item[0], item[1]
        desc = item[2] if len(item) > 2 and item[2] is not None else ""
        ov = item[3] if len(item) > 3 else {}
        if "score" in ov:
            h, a = ov["score"]
        elif "d" in ov:
            h += ov["d"][0]
            a += ov["d"][1]
        elif et in PTS and team:
            if team == "home":
                h += PTS[et]
            else:
                a += PTS[et]
        out.append({"play_id": ov.get("play_id", f"{prefix}{period}-{seq0 + i}"), "seq": ov.get("seq", seq0 + i),
                    "period": period, "clock_s": ov.get("clock_s", clock0 - clock_step * (i + 1)), "etype": et,
                    "raw_type": et, "team": team, "home_pts": h, "away_pts": a, "desc": desc,
                    "src_wall_s": None, "deleted": False})
    return out


def end_score(evs: list[dict]) -> tuple[int, int]:
    return evs[-1]["home_pts"], evs[-1]["away_pts"]


# ---------------------------------------------------------------- records
def build_records(items: list[tuple], origin: str = "fixture") -> list[Record]:
    """items: (stream, recv_ns, payload[, src_id]) in any order; sorted stably by recv_ns, revs assigned, renumbered."""
    revs: dict[tuple, int] = {}
    recs = []
    for i, it in enumerate(sorted(enumerate(items), key=lambda x: (x[1][1], x[0]))):
        _, item = it
        stream, recv, payload = item[0], item[1], item[2]
        src = item[3] if len(item) > 3 else None
        rev = 0
        if src is not None:
            rev = revs.get((stream, src), -1) + 1
            revs[(stream, src)] = rev
        recs.append(Record(0, stream, recv, payload, None, None, src, rev, origin, ""))
    return renumber(recs)


def meta_payload(game_id: str = "FIX-1", pre_home_prob: float | None = 0.5) -> dict:
    m = GameMeta(game_id, TeamSide("HOM", "Home", "h", TICKER), TeamSide("AWY", "Away", "a", AWAY_TICKER),
                 T0, primary_ticker=TICKER, mapping={"priors": {"pre_home_prob": pre_home_prob, "home_net": 1.0,
                                                                "away_net": -1.0}})
    return m.to_payload()


def snap(yes_bids: list, yes_asks: list, seq: int | None = None, ticker: str = TICKER) -> dict:
    return {"ticker": ticker, "kind": "snapshot", "normalized": True, "seq": seq,
            "yes_bids": [list(x) for x in yes_bids], "yes_asks": [list(x) for x in yes_asks]}


def delta(seq: int, side: str, price: int, d: int, ticker: str = TICKER) -> dict:
    return {"ticker": ticker, "kind": "delta", "seq": seq, "side": side, "price": price, "delta": d}


def rec(stream: str, t_ns: int, payload: dict, n: int = 0, src_ts_ns: int | None = None) -> Record:
    return Record(n, stream, t_ns, payload, None, src_ts_ns, None, 0, "fixture", "")


def snap_series(liq, t_from_ns: int, t_to_ns: int, bids, asks, step_ns: int = NS) -> None:
    """Feed identical snapshots every `step_ns` in [t_from, t_to] into a BookLiquidity."""
    t = t_from_ns
    while t <= t_to_ns:
        liq.on_record(rec("book", t, snap(bids, asks)))
        t += step_ns


def pips(cents: float) -> int:
    return int(round(cents * 100))


LOT = CENTI


# ---------------------------------------------------------------- a small fixture game
def game_plays(n_poss: int = 26, fillers: bool = True) -> list[dict]:
    """Alternating possessions, home first. Cycle by possession index k%4:
    0 made2, 1 turnover, 2 miss2 + defensive rebound by the other team, 3 made3.
    After each possession a `timeout` filler (no change of control, no points) is added."""
    spec = []
    for i in range(n_poss):
        team = "home" if i % 2 == 0 else "away"
        opp = "away" if team == "home" else "home"
        k = i % 4
        if k == 0:
            spec.append(("made2", team, f"{team} 2pt"))
        elif k == 1:
            spec.append(("turnover", team, "Bad pass, stolen"))
        elif k == 2:
            spec.append(("miss2", team, "miss"))
            spec.append(("rebound", opp, "Defensive rebound"))
        else:
            spec.append(("made3", team, f"{team} 3pt"))
        if fillers:
            spec.append(("timeout", opp, "timeout"))
    return plays(spec, clock0=700.0, clock_step=3.0)


def game_items(n_poss: int = 26, play_gap_s: float = 6.0, first_play_s: float = 10.0, book_end_s: float = 600.0,
               bid: int = 4900, ask: int = 5100, settle_at_s: float | None = None, result: str = "yes",
               game_id: str = "FIX-1", extra: list | None = None) -> list[tuple]:
    items: list[tuple] = [("meta", T0, meta_payload(game_id))]
    for j, pl in enumerate(game_plays(n_poss)):
        items.append(("pbp", T0 + sec(first_play_s + play_gap_s * j), pl, pl["play_id"]))
    t = 1.0
    while t <= book_end_s:
        items.append(("book", T0 + sec(t), snap([(bid, 100_000)], [(ask, 100_000)])))
        t += 1.0
    if settle_at_s is not None:
        items.append(("status", T0 + sec(settle_at_s), {"ticker": TICKER, "status": "settled", "result": result}))
    items.extend(extra or [])
    return items


def game_records(**kw) -> list[Record]:
    return build_records(game_items(**kw))


def tap_payload(tap_id: str = "tap-1", direction: str = "home", kind: str = "spontaneous") -> dict:
    return {"tap_id": tap_id, "session_id": "s1", "kind": kind, "prompt_id": None, "direction": direction,
            "blinded": False, "displayed": {}, "feed": {}, "book": {}}


def tag_payload(tap_id: str = "tap-1", confidence: int = 4) -> dict:
    return {"tap_id": tap_id, "confidence": confidence, "reasons": ["run"], "note": ""}
