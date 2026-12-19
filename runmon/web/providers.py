"""Dashboard providers over real logs: `ReplayProvider` (stored logs) and `LiveProvider` (games being recorded).

Both return exactly the shapes `MockProvider` returns (see docs/ARCHITECTURE.md, "Dashboard provider contract").
Paper trading only: nothing here can place an order.

`GameTrack` is the shared engine room. It wraps one `runmon.replay.Engine` and, while records are fed in receipt
order, keeps a light snapshot at every record where something visible changes (play-by-play, quotes, market
status, position, human records, decisions). A question about "record n" is then answered by lookup of the latest
snapshot with index <= n, so the answer is exactly what the system knew then and never contains the future.

Hiding rule (tested): with a cursor `upto_n`, nothing with record index > upto_n is returned unless `reveal` is
true. A decision outcome is returned only when BOTH its eight-possession window has closed (the record that
completed the window is at or before the cursor, or the window is incomplete and the finished log ended at the
cursor) AND its simulated attempt (if any) is resolved, with its exit time at or before the cursor time. Otherwise
`outcome` is null and `outcome_hidden_reason` is "horizon_open".

Errors: LookupError means not found (HTTP 404), ValueError means bad input (HTTP 400).
"""
from __future__ import annotations

import bisect
import copy
import random
import threading
import time

from ..core import NS, Record, read_log
from ..replay import Engine, build_outcomes

DIRECTIONS = ("home", "away", "none", "skipped")
KINDS = ("spontaneous", "prompted")
MODES = ("test", "practice")
# What the tap screen shows in each session mode. "test" hides the game state because the data feed runs ahead of
# the viewer's TV picture: showing it would leak the future into a read (experiment 003).
SHOWN = {"test": [], "practice": ["score", "clock", "last_play"]}
PRACTICE_LABEL = "replay practice, not recorded"
_SIDES = ("home", "away")


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


# ===================================================================================== GameTrack
class GameTrack:
    """One game: an Engine plus lookup structures for the dashboard. Feed records strictly in receipt order."""

    def __init__(self, engine: Engine, primary: str | None = None, ended: bool = False):
        self.engine = engine
        pids = [p.cfg.policy_id for p in engine.policies]
        self.primary = primary if primary is not None else (pids[0] if pids else None)
        self.ended = ended              # the log is complete (replay, or a finished game)
        self.recs: list[Record] = []
        self.decisions = []             # all DecisionRecords in feed order
        self.dec_n: dict[str, int] = {}
        self.dec_by_id = {}
        self._ddict: dict[str, dict] = {}
        self.dec_at_n: dict[int, list] = {}
        self.snaps_n: list[int] = []
        self.snaps: list[dict] = []
        self._last_key = None
        self._pb = None                 # pbp-derived part of the snapshot, shared between snapshots
        self._qd = None                 # quote dicts, shared while unchanged
        self.pbp_marks_n: list[int] = []
        self.pbp_marks: list[int] = []
        self.mkt_marks_n: list[int] = []
        self.mkt_marks: list[int] = []
        self._lp = None
        self._lm = None
        self.plays: list[dict] = []
        self.qline: list[tuple] = []    # (n, recv_ns, bid, ask) when the home quote changes
        self._last_q = None
        self.taps: list[dict] = []
        self.tags: list[dict] = []
        self.sessions: list[dict] = []
        self.seq_first_n: dict[int, int] = {}
        self.resolved_n: dict[str, int] = {}
        self._unresolved: list = []
        self._outcome_key = None
        self._outcome_rows: dict[str, dict] = {}
        self.last_feed_ns = 0           # wall time spent in Engine.feed for the latest record

    # ------------------------------------------------------------------ properties
    @property
    def state(self):
        return self.engine.state

    @property
    def n_records(self) -> int:
        return len(self.recs)

    @property
    def game_id(self) -> str:
        return self.engine.game_id

    # ------------------------------------------------------------------ feeding
    def feed(self, rec: Record) -> list:
        t0 = time.perf_counter_ns()
        decs = self.engine.feed(rec)
        self.last_feed_ns = time.perf_counter_ns() - t0
        self.recs.append(rec)
        n = rec.n
        st = self.engine.state
        s = rec.stream
        for d in decs:
            self.decisions.append(d)
            self.dec_n[d.decision_id] = n
            self.dec_by_id[d.decision_id] = d
            self.dec_at_n.setdefault(n, []).append(d)
            if d.attempt_id:
                b = self.engine.brokers[d.policy_id]
                a = b.attempts[-1]
                self._unresolved.append(a)
        if s == "pbp":
            p = rec.payload
            self.seq_first_n.setdefault(p.get("seq"), n)
            if rec.rev == 0 and not p.get("deleted"):
                self.plays.append({"n": n, "recv_ns": rec.recv_ns, "period": p.get("period"), "clock_s": p.get("clock_s"),
                                   "desc": p.get("desc"), "home_pts": p.get("home_pts"), "away_pts": p.get("away_pts"),
                                   "team": p.get("team")})
        elif s == "tap":
            p = rec.payload
            self.taps.append({"tap_id": p.get("tap_id"), "n": n, "recv_ns": rec.recv_ns,
                              "direction": p.get("direction"), "kind": p.get("kind"), "prompt_id": p.get("prompt_id"),
                              "session_id": p.get("session_id"), "blinded": bool(p.get("blinded")),
                              "displayed": p.get("displayed") or {}})
        elif s == "tag":
            p = rec.payload
            self.tags.append({"tap_id": p.get("tap_id"), "n": n, "recv_ns": rec.recv_ns, "confidence": p.get("confidence"),
                              "reasons": list(p.get("reasons") or []), "note": p.get("note") or ""})
        elif s == "session":
            self.sessions.append(dict(rec.payload, n=n, recv_ns=rec.recv_ns))
        # resolution times: the record at which the engine learned that an attempt was resolved
        if self._unresolved:
            still = []
            for a in self._unresolved:
                if a.resolved:
                    self.resolved_n[a.attempt_id] = n
                else:
                    still.append(a)
            self._unresolved = still
        if st.meta is not None:
            self._snapshot(rec, decs)
        return decs

    def finish(self, log_complete: bool = True) -> None:
        """End of the log: let the engine resolve what the data allows. Marks the track as ended."""
        self.engine.finish(log_complete)
        n = len(self.recs) - 1
        for a in self._unresolved:
            if a.resolved:
                self.resolved_n[a.attempt_id] = n
        self._unresolved = [a for a in self._unresolved if not a.resolved]
        self.ended = bool(log_complete)
        self._outcome_key = None

    # ------------------------------------------------------------------ snapshots
    def _pbp_part(self):
        st = self.state
        le = st.last_event()
        h, a = st.score()
        lp = None
        if le is not None:
            lp = {"desc": le.get("desc"), "play_id": le.get("play_id"), "recv_ns": st.pbp_recv.get(le.get("play_id"))}
        return {"score": {"home": h, "away": a}, "period": le.get("period") if le else None,
                "clock_s": le.get("clock_s") if le else None, "last_play": lp}

    def _position(self, quotes: dict) -> dict | None:
        if not self.primary:
            return None
        b = self.engine.brokers.get(self.primary)
        if b is None or not b.attempts:
            return None
        a = b.attempts[-1]
        if a.state not in ("open", "exit_pending") or a.qty_open <= 0:
            return None
        q = quotes.get(a.side) or {}
        return {"side": a.side, "qty_centi": a.qty_open, "entry_pips": a.entry_fills[0][0] if a.entry_fills else None,
                "attempt_id": a.attempt_id, "opened_ns": a.fill_ns, "mark_bid_pips": q.get("bid"), "paper": True,
                "state": a.state}

    def _snapshot(self, rec: Record, decs: list) -> None:
        st = self.state
        n = rec.n
        if st.last_pbp_recv_ns != self._lp:
            self._lp = st.last_pbp_recv_ns
            self.pbp_marks_n.append(n)
            self.pbp_marks.append(self._lp)
        if st.last_market_recv_ns != self._lm:
            self._lm = st.last_market_recv_ns
            self.mkt_marks_n.append(n)
            self.mkt_marks.append(self._lm)
        qs = {s: st.liq.quote(s, rec.recv_ns) for s in _SIDES}
        qkey = tuple((q.bid, q.ask, q.bid_size, q.ask_size, q.valid, q.reason) for q in qs.values())
        if qkey != self._last_q:
            self._last_q = qkey
            self._qd = {s: {"bid": q.bid, "ask": q.ask, "bid_size": q.bid_size, "ask_size": q.ask_size,
                            "valid": q.valid, "reason": q.reason} for s, q in qs.items()}
            h = qs["home"]
            self.qline.append((n, rec.recv_ns, h.bid, h.ask))
        if rec.stream == "pbp" or self._pb is None:
            self._pb = self._pbp_part()
        pos = self._position(self._qd)
        pkey = None if pos is None else (pos["attempt_id"], pos["state"], pos["qty_centi"], pos["mark_bid_pips"])
        key = (id(self._pb), qkey, st.market_status, pkey)
        if (key != self._last_key or decs or n == 0
                or rec.stream not in ("book", "trade", "heartbeat", "live")):
            self._last_key = key
            self.snaps_n.append(n)
            self.snaps.append({"n": n, "recv_ns": rec.recv_ns, "pb": self._pb, "quotes": self._qd,
                               "market_status": st.market_status, "position": pos})

    # ------------------------------------------------------------------ views
    def clamp(self, upto_n) -> int:
        last = len(self.recs) - 1
        if last < 0:
            raise LookupError("no records yet")
        return last if upto_n is None else _clamp(int(upto_n), 0, last)

    def _mark(self, ns_list, vals, c):
        i = bisect.bisect_right(ns_list, c) - 1
        return vals[i] if i >= 0 else None

    def ddict(self, d) -> dict:
        x = self._ddict.get(d.decision_id)
        if x is None:
            x = self._ddict[d.decision_id] = d.to_dict()
        return x

    def primary_decisions(self) -> list:
        return [d for d in self.decisions if d.policy_id == self.primary]

    def title(self) -> str:
        m = self.state.meta
        if m is None:
            return self.game_id
        t = f"{m.away.name} at {m.home.name}"
        if self.recs and self.recs[0].origin in ("synthetic", "fixture"):
            t = "SYNTHETIC: " + t + " (software test only)"
        return t

    def state_dict(self, c: int, live_at_ns: int | None = None) -> dict:
        """The state at record index c. With live_at_ns (live view of the newest record) quotes and feed ages are
        evaluated at that wall time, otherwise at the record's receipt time."""
        meta = self.state.meta
        rec = self.recs[c]
        i = bisect.bisect_right(self.snaps_n, c) - 1
        snap = self.snaps[i] if i >= 0 else None
        cur_ns = rec.recv_ns
        ref_ns = max(live_at_ns, cur_ns) if live_at_ns is not None else cur_ns
        pb = snap["pb"] if snap else {"score": {"home": 0, "away": 0}, "period": None, "clock_s": None, "last_play": None}
        quotes = snap["quotes"] if snap else None
        if live_at_ns is not None and c == len(self.recs) - 1 and meta is not None:
            quotes = {s: {k: v for k, v in zip(("bid", "ask", "bid_size", "ask_size", "valid", "reason"), (
                q.bid, q.ask, q.bid_size, q.ask_size, q.valid, q.reason))}
                for s, q in ((s, self.state.liq.quote(s, ref_ns)) for s in _SIDES)}
        lp = self._mark(self.pbp_marks_n, self.pbp_marks, c)
        lm = self._mark(self.mkt_marks_n, self.mkt_marks, c)
        dec = None
        for d in reversed(self.primary_decisions()):
            if self.dec_n[d.decision_id] <= c:
                dec = d
                break
        tags_by = {}
        for g in self.tags:
            if g["n"] <= c:
                tags_by.setdefault(g["tap_id"], []).append({k: g[k] for k in ("n", "recv_ns", "confidence", "reasons", "note")})
        taps = [dict(t, tags=tags_by.get(t["tap_id"], [])) for t in self.taps if t["n"] <= c]
        origin = self.recs[0].origin if self.recs else None
        return {
            "game_id": self.game_id, "title": self.title(),
            "home": {"code": meta.home.code, "name": meta.home.name} if meta else {"code": "?", "name": "?"},
            "away": {"code": meta.away.code, "name": meta.away.name} if meta else {"code": "?", "name": "?"},
            "origin": origin, "tier": self.state.liq.tier, "cursor_n": c, "cursor_ns": cur_ns, "n_records": len(self.recs),
            "score": dict(pb["score"]), "period": pb["period"], "clock_s": pb["clock_s"],
            "last_play": dict(pb["last_play"]) if pb["last_play"] else None,
            "feed": {"pbp_age_s": round((ref_ns - lp) / 1e9, 2) if lp is not None else None,
                     "market_age_s": round((ref_ns - lm) / 1e9, 2) if lm is not None else None,
                     "market_status": snap["market_status"] if snap else "unknown"},
            "quotes": copy.deepcopy(quotes) if quotes else None,
            "decision": self.ddict(dec) if dec is not None else None,
            "position": dict(snap["position"]) if snap and snap["position"] else None,
            "taps": taps, "blinded": False,
        }

    def timeline_dict(self, c: int, reveal: bool) -> dict:
        def upto(lst_n):
            return len(lst_n) if reveal else bisect.bisect_right(lst_n, c)
        cur_ns = self.recs[c].recv_ns
        pn = [p["n"] for p in self.plays]
        plays = [{k: p[k] for k in ("n", "recv_ns", "period", "clock_s", "desc", "home_pts", "away_pts", "team")}
                 for p in self.plays[:upto(pn)]]
        qn = [q[0] for q in self.qline]
        quotes = [{"recv_ns": q[1], "bid": q[2], "ask": q[3]} for q in self.qline[:upto(qn)]]
        decisions = []
        prim_n = {self.dec_n[d.decision_id] for d in self.primary_decisions()}
        for d in self.decisions:
            n = self.dec_n[d.decision_id]
            if not (reveal or n <= c):
                continue
            if d.policy_id != self.primary and n in prim_n:
                continue          # same instant as a primary decision: shown in its detail as other_policies
            decisions.append({"n": n, "decision_id": d.decision_id, "recv_ns": self.recs[n].recv_ns, "action": d.action,
                              "side": d.side, "reason_code": d.reason_code,
                              "headline": d.reason_text[0] if d.reason_text else "", "policy_id": d.policy_id})
        taps = [{"n": t["n"], "tap_id": t["tap_id"], "recv_ns": t["recv_ns"], "direction": t["direction"], "kind": t["kind"]}
                for t in self.taps if reveal or t["n"] <= c]
        arrivals = []
        b = self.engine.brokers.get(self.primary) if self.primary else None
        for a in (b.attempts if b else []):
            if a.state == "rejected":
                continue
            dn = self.dec_n.get(a.decision_id)
            if dn is None or not (reveal or dn <= c):
                continue
            if a.fill_ns is not None:
                te, st_e = a.fill_ns, "filled"
            else:
                te, st_e = a.arrival_ns, "no_fill" if a.state == "no_fill" else "unresolved"
            known = a.resolved and self.resolved_n.get(a.attempt_id, 10 ** 12) <= c
            if (a.fill_ns is not None or known) and (reveal or te <= cur_ns):
                arrivals.append({"t_ns": te, "kind": "entry", "attempt_id": a.attempt_id, "status": st_e})
            if a.exit_done_ns is not None and (reveal or (known and a.exit_done_ns <= cur_ns)):
                arrivals.append({"t_ns": a.exit_done_ns, "kind": "exit", "attempt_id": a.attempt_id,
                                 "status": a.exit_class or a.state})
        arrivals.sort(key=lambda x: x["t_ns"])
        return {"plays": plays, "quotes": quotes, "decisions": decisions, "taps": taps, "arrivals": arrivals,
                "n_records": len(self.recs), "hidden_after_n": None if reveal else c}

    # ------------------------------------------------------------------ outcomes
    def _outcomes(self) -> dict[str, dict]:
        key = (len(self.recs), len(self.decisions), self.ended)
        if key != self._outcome_key:
            rows, _ = build_outcomes(self.recs, self.decisions, self.engine.brokers)
            self._outcome_rows = {r["decision_id"]: r for r in rows}
            self._outcome_key = key
        return self._outcome_rows

    def _attempt_for(self, d):
        if not d.attempt_id:
            return None
        for a in self.engine.brokers[d.policy_id].attempts:
            if a.attempt_id == d.attempt_id:
                return a
        return None

    def outcome_state(self, d, c: int) -> tuple[bool, dict | None]:
        """(horizon_closed_at_cursor, outcome dict). The outcome dict is always built; the caller applies the rule."""
        row = self._outcomes()[d.decision_id]
        bo = row["basketball"]
        a = self._attempt_for(d)
        last = len(self.recs) - 1
        cur_ns = self.recs[c].recv_ns
        at_end = self.ended and c >= last
        closed_n = self.seq_first_n.get(bo.get("window_end_seq")) if bo.get("complete") else None
        if bo.get("complete"):
            window_closed = (closed_n is not None and closed_n <= c) or at_end
        else:
            window_closed = at_end
        attempt_ok, res_n = True, None
        if a is not None:
            res_n = self.resolved_n.get(a.attempt_id)
            if a.state in ("entry_unresolved", "exit_unresolved"):
                t_exit = self.recs[last].recv_ns if self.ended else None
            elif a.state in ("no_fill", "rejected"):
                t_exit = a.arrival_ns if a.state == "no_fill" else a.decision_ns
            else:
                t_exit = a.exit_done_ns
            attempt_ok = bool(a.resolved and res_n is not None and res_n <= c and t_exit is not None and t_exit <= cur_ns)
        hn = max([x for x in (closed_n if bo.get("complete") else None, res_n) if x is not None], default=None)
        if hn is None and at_end:
            hn = last
        out = {"horizon_close_n": hn, "horizon_close_ns": self.recs[hn].recv_ns if hn is not None else None,
               "eight_possession_margin_change": bo.get("margin") if bo.get("complete") else bo.get("margin_partial"),
               "window_complete": bool(bo.get("complete")), "basketball": bo,
               "attempt": a.to_dict() if a else None,
               "entry_fills": [list(x) for x in (a.entry_fills if a else [])],
               "exit_fills": [list(x) for x in (a.exit_fills if a else [])],
               "fees_micro": a.fees_micro if a else 0, "net_micro": (a.net_micro if a else 0),
               "net_bounds_micro": [a.bound_worst_micro, a.bound_best_micro] if a and a.net_micro is None else None,
               "hold": row.get("hold")}
        return window_closed and attempt_ok, out

    def decision_dict(self, decision_id: str, c: int, reveal: bool) -> dict:
        d = self.dec_by_id.get(decision_id)
        if d is None or (not reveal and self.dec_n[decision_id] > c):
            raise LookupError(f"unknown decision_id {decision_id!r}")
        n = self.dec_n[decision_id]
        closed, outcome = self.outcome_state(d, c)
        shown = reveal or closed
        others = [self.ddict(o) for o in self.dec_at_n.get(n, []) if o.decision_id != decision_id]
        return {"decision": self.ddict(d), "other_policies": others,
                "outcome": copy.deepcopy(outcome) if shown else None,
                "outcome_hidden_reason": None if shown else "horizon_open"}


# ===================================================================================== sessions
class _Practice:
    """Sessions, random prompts, taps and tags. Subclasses supply where the records go (`_sink`) and what the
    software knew at the tap instant (`_context`). The provider's clock stamps everything: a time sent by the
    browser is never used."""

    def __init__(self, clock=time.time, seed: int = 7, prompt_mean_s: float = 360.0, prompt_min_gap_s: float = 60.0):
        self._clock = clock
        self.seed = seed
        self.prompt_mean_s = prompt_mean_s
        self.prompt_min_gap_s = prompt_min_gap_s
        self._plock = threading.RLock()
        self.sessions: dict[str, dict] = {}
        self._n_sessions = 0
        self._n_taps = 0

    # hooks ---------------------------------------------------------------
    def _check_game(self, game_id) -> None:
        raise NotImplementedError

    def _sink(self, game_id: str, stream: str, payload, **kw) -> dict:
        """Persist one record; return {"recv_ns", "n"}. payload may be a callable(ctx_provider, recv_ns) -> dict."""
        raise NotImplementedError

    def _context(self, game_id: str, displayed: dict | None) -> tuple[dict, dict | None]:
        raise NotImplementedError

    # helpers -------------------------------------------------------------
    def _now_ns(self) -> int:
        return int(self._clock() * 1e9)

    def _schedule(self, sid: str) -> list[float]:
        rng = random.Random(f"{self.seed}:{sid}")
        mean_extra = max(1.0, self.prompt_mean_s - self.prompt_min_gap_s)
        out, t = [], 0.0
        while t < 12 * 3600:
            t += self.prompt_min_gap_s + rng.expovariate(1.0 / mean_extra)
            out.append(t)
        return out

    def prompt_schedule(self, session_id: str) -> list[float]:
        """Offsets in seconds from session start (inspection helper; never exposed over HTTP)."""
        return list(self.sessions[session_id]["schedule"])

    def _active_session(self, game_id=None):
        act = [s for s in self.sessions.values() if s["active"] and (game_id is None or s["game_id"] == game_id)]
        return act[-1] if act else None

    def blinded(self, game_id=None) -> bool:
        with self._plock:
            s = self._active_session(game_id)
            return bool(s and s["blinded"])

    def test_mode(self, game_id=None) -> bool:
        """True while any active session on the game is in test mode: score, clock, plays and decisions are hidden."""
        with self._plock:
            return any(s["active"] and s.get("mode") == "test" and (game_id is None or s["game_id"] == game_id)
                       for s in self.sessions.values())

    # provider API --------------------------------------------------------
    def session(self, body: dict) -> dict:
        with self._plock:
            action = body.get("action")
            if action == "start":
                gid = body.get("game_id")
                self._check_game(gid)
                mode = body.get("mode") or "test"
                if mode not in MODES:
                    raise ValueError("mode must be test or practice")
                self._n_sessions += 1
                sid = f"sess-{int(self._clock() * 1000):x}-{self._n_sessions}"
                rec = {"session_id": sid, "action": "start", "viewer": body.get("viewer") or "",
                       "blinded": bool(body.get("blinded")),
                       "market_visible_elsewhere": bool(body.get("market_visible_elsewhere")), "game_id": gid,
                       "mode": mode, "shown": list(SHOWN[mode])}
                r = self._sink(gid, "session", rec)
                self.sessions[sid] = {"session_id": sid, "game_id": gid, "viewer": rec["viewer"], "blinded": rec["blinded"],
                                      "market_visible_elsewhere": rec["market_visible_elsewhere"], "start_ns": r["recv_ns"],
                                      "start_s": self._clock(), "active": True, "schedule": self._schedule(sid),
                                      "answered": set(), "shown": set(), "n_taps": 0, "mode": mode, "n_syncs": 0}
                return {"session_id": sid, "mode": mode}
            if action == "sync":
                s = self.sessions.get(body.get("session_id"))
                if s is None or not s["active"]:
                    raise ValueError("unknown or ended session_id")
                s["n_syncs"] += 1
                rec = {"session_id": s["session_id"], "action": "sync", "sync_id": f"sync-{s['session_id']}-{s['n_syncs']}",
                       "viewer": s["viewer"], "blinded": s["blinded"], "mode": s["mode"],
                       "market_visible_elsewhere": s["market_visible_elsewhere"], "game_id": s["game_id"]}
                self._sink(s["game_id"], "session", rec)
                return {"ok": True}           # nothing about the measured delay is ever returned
            if action == "end":
                s = self.sessions.get(body.get("session_id"))
                if s is None:
                    raise ValueError("unknown session_id")
                if s["active"]:
                    s["active"] = False
                    rec = {"session_id": s["session_id"], "action": "end", "viewer": s["viewer"], "blinded": s["blinded"],
                           "market_visible_elsewhere": s["market_visible_elsewhere"], "game_id": s["game_id"],
                           "mode": s["mode"]}
                    try:
                        s["end_ns"] = self._sink(s["game_id"], "session", rec)["recv_ns"]
                    except (ValueError, LookupError):
                        s["end_ns"] = None      # the game's log can no longer be written; the start record stands
                return {"session_id": s["session_id"]}
            raise ValueError("action must be start, end or sync")

    def prompt(self, session_id) -> dict:
        with self._plock:
            s = self.sessions.get(session_id)
            if s is None or not s["active"]:
                raise ValueError("unknown or ended session_id")
            el = self._clock() - s["start_s"]
            for i, due in enumerate(s["schedule"]):
                pid = f"{session_id}-p{i}"
                if pid in s["answered"] or el > due + 30.0:
                    continue
                if el < due:
                    return {}
                if pid not in s["shown"]:
                    s["shown"].add(pid)
                    self._sink(s["game_id"], "prompt", {"prompt_id": pid, "session_id": session_id})
                return {"prompt_id": pid, "due_in_s": 0.0}
            return {}

    def tap(self, body: dict) -> dict:
        with self._plock:
            gid = body.get("game_id")
            self._check_game(gid)
            s = self.sessions.get(body.get("session_id"))
            if s is None or not s["active"]:
                raise ValueError("unknown or ended session_id")
            if s["game_id"] != gid:
                raise ValueError("session belongs to another game")
            direction, kind, pid = body.get("direction"), body.get("kind"), body.get("prompt_id")
            if direction not in DIRECTIONS or kind not in KINDS:
                raise ValueError("bad direction or kind")
            if direction == "skipped" and kind != "prompted":
                raise ValueError("skipped only applies to prompted taps")
            if kind == "prompted":
                if not pid or not str(pid).startswith(s["session_id"] + "-p"):
                    raise ValueError("prompted tap needs this session's prompt_id")
                if pid in s["answered"]:
                    raise ValueError("prompt already answered")
            elif pid:
                raise ValueError("spontaneous tap must not carry prompt_id")
            displayed = body.get("displayed")
            if not isinstance(displayed, dict):
                raise ValueError("displayed must be an object")
            if kind == "prompted":
                s["answered"].add(pid)
            self._n_taps += 1
            s["n_taps"] += 1
            tap_id = f"tap-{s['session_id']}-{s['n_taps']}"
            blinded = s["blinded"]
            displayed = dict(displayed)       # client_ts_ms, if present, is kept for reference only

            def build(ctx, recv_ns):
                feed, book = ctx(gid, displayed, recv_ns)
                return {"tap_id": tap_id, "session_id": s["session_id"], "kind": kind, "prompt_id": pid,
                        "direction": direction, "blinded": blinded, "label": "human_input", "displayed": displayed,
                        "mode": s["mode"], "shown": list(SHOWN[s["mode"]]),
                        "market_visible_elsewhere": s["market_visible_elsewhere"], "feed": feed, "book": book}
            r = self._sink(gid, "tap", build, displayed=displayed)
            return {"tap_id": tap_id, "recv_ns": r["recv_ns"]}

    def tag(self, body: dict) -> dict:
        with self._plock:
            gid = body.get("game_id")
            self._check_game(gid)
            if not self._has_tap(gid, body.get("tap_id")):
                raise ValueError("unknown tap_id")
            self._sink(gid, "tag", {"tap_id": body["tap_id"], "confidence": body.get("confidence"),
                                    "reasons": list(body.get("reasons") or []), "note": body.get("note") or ""})
            return {"ok": True}

    def _has_tap(self, game_id, tap_id) -> bool:
        raise NotImplementedError


def _ctx_from_state(st: dict) -> tuple[dict, dict | None]:
    """What the software had at the tap instant, from an (unblinded) internal state dict."""
    feed = {"score": dict(st["score"]), "period": st["period"], "clock_s": st["clock_s"],
            "last_play_id": st["last_play"]["play_id"] if st["last_play"] else None,
            "pbp_age_s": st["feed"]["pbp_age_s"]}
    q = st.get("quotes")
    book = {s: {"bid": q[s]["bid"], "ask": q[s]["ask"]} for s in _SIDES} if q else None
    return feed, book


def _blind(state: dict) -> dict:
    state = dict(state)
    state["quotes"] = None
    state["decision"] = None
    state["position"] = None
    state["blinded"] = True
    return state


def hide_game_state(state: dict) -> dict:
    """Test mode: remove everything that tells the viewer what the feed already knows (score, clock, last play,
    feed age, decisions). Team names stay so the buttons can be labelled."""
    state = dict(state)
    state["score"] = None
    state["period"] = None
    state["clock_s"] = None
    state["last_play"] = None
    state["decision"] = None
    state["position"] = None
    state["feed"] = dict(state.get("feed") or {}, pbp_age_s=None)
    state["taps"] = [{k: v for k, v in t.items() if k != "displayed"} for t in state.get("taps") or []]
    state["test_mode"] = True
    return state


def hide_game_timeline(tl: dict) -> dict:
    tl = dict(tl)
    tl["plays"], tl["decisions"], tl["arrivals"] = [], [], []
    tl["test_mode"] = True
    return tl


# ===================================================================================== ReplayProvider
class ReplayProvider(_Practice):
    """Stored logs, replayed once through the frozen policies. `state(game, n)` is "what the system knew at n".

    `policies_factory()` returns (policies, exec_cfg, fee); the first policy is the primary one shown. Sessions,
    taps, tags and prompts made here go to an in-memory list marked "replay practice, not recorded": logs are
    immutable and nothing is written to them.
    """

    def __init__(self, log_paths, policies_factory, liquidity_mode: str | None = None, clock=time.time, seed: int = 7,
                 prompt_mean_s: float = 360.0, prompt_min_gap_s: float = 60.0):
        super().__init__(clock, seed, prompt_mean_s, prompt_min_gap_s)
        if isinstance(log_paths, dict):
            log_paths = list(log_paths.values())
        elif isinstance(log_paths, (str, bytes)) or hasattr(log_paths, "__fspath__"):
            log_paths = [log_paths]
        self.tracks: dict[str, GameTrack] = {}
        self.paths: dict[str, str] = {}
        self.practice: list[dict] = []
        skw = getattr(policies_factory, "state_kwargs", None)
        for path in log_paths:
            path = str(path)
            recs = read_log(path, verify=True)
            if not recs or recs[0].stream != "meta":
                raise ValueError(f"{path}: first record must be meta")
            mode = liquidity_mode or ("prints" if recs[0].origin == "backfill" else "snapshot")
            pols, ex, fee = policies_factory()
            eng = Engine(pols, ex, fee, mode, state_kwargs=skw)
            tr = GameTrack(eng)
            for r in recs:
                tr.feed(r)
            tr.finish(True)
            tr._outcomes()
            gid = tr.game_id
            if gid in self.tracks:
                raise ValueError(f"duplicate game_id {gid!r} in {path}")
            self.tracks[gid] = tr
            self.paths[gid] = path

    # ------------------------------------------------------------------ hooks
    def _check_game(self, game_id) -> None:
        if game_id not in self.tracks:
            raise LookupError(f"unknown game_id {game_id!r}")

    def _track(self, game_id) -> GameTrack:
        self._check_game(game_id)
        return self.tracks[game_id]

    def _sink(self, game_id, stream, payload, displayed=None, **kw) -> dict:
        tr = self._track(game_id)
        c = tr.clamp(displayed.get("cursor_n") if isinstance(displayed, dict) and isinstance(displayed.get("cursor_n"), int)
                     and not isinstance(displayed.get("cursor_n"), bool) else None)
        recv_ns = self._now_ns()
        if callable(payload):
            payload = payload(lambda gid, disp, ns: _ctx_from_state(tr.state_dict(c)), recv_ns)
        self.practice.append({"label": PRACTICE_LABEL, "stream": stream, "game_id": game_id, "n": c, "recv_ns": recv_ns,
                              "payload": payload})
        return {"recv_ns": recv_ns, "n": c}

    def _has_tap(self, game_id, tap_id) -> bool:
        return any(p["stream"] == "tap" and p["game_id"] == game_id and p["payload"]["tap_id"] == tap_id
                   for p in self.practice)

    def _practice_taps(self, game_id: str, c: int | None, tags: bool = True) -> list[dict]:
        out = []
        for p in self.practice:
            if p["stream"] == "tap" and p["game_id"] == game_id and (c is None or p["n"] <= c):
                pl = p["payload"]
                t = {"tap_id": pl["tap_id"], "n": p["n"], "recv_ns": p["recv_ns"], "direction": pl["direction"],
                     "kind": pl["kind"], "prompt_id": pl["prompt_id"], "session_id": pl["session_id"],
                     "blinded": pl["blinded"], "displayed": pl["displayed"], "practice": True, "label": PRACTICE_LABEL}
                t["tags"] = [{"n": q["n"], "recv_ns": q["recv_ns"], "confidence": q["payload"]["confidence"],
                              "reasons": q["payload"]["reasons"], "note": q["payload"]["note"]}
                             for q in self.practice if q["stream"] == "tag" and q["game_id"] == game_id
                             and q["payload"]["tap_id"] == pl["tap_id"] and (c is None or q["n"] <= c)]
                out.append(t)
        return out

    # ------------------------------------------------------------------ provider API
    def games(self) -> list[dict]:
        out = []
        for gid in sorted(self.tracks):
            tr = self.tracks[gid]
            out.append({"game_id": gid, "title": tr.title(), "origin": tr.recs[0].origin, "tier": tr.state.liq.tier,
                        "status": "replay", "n_records": tr.n_records})
        return out

    def state(self, game_id, upto_n=None, reveal=False) -> dict:
        tr = self._track(game_id)
        with self._plock:
            c = tr.clamp(upto_n)
            st = tr.state_dict(c)
            extra = self._practice_taps(game_id, c)
            if extra:
                st["taps"] = st["taps"] + extra
            if self.blinded(game_id):
                st = _blind(st)
            if self.test_mode(game_id):
                st = hide_game_state(st)
            return st

    def timeline(self, game_id, upto_n=None, reveal=False) -> dict:
        tr = self._track(game_id)
        with self._plock:
            c = tr.clamp(upto_n)
            tl = tr.timeline_dict(c, bool(reveal))
            for t in self._practice_taps(game_id, None if reveal else c):
                tl["taps"].append({"n": t["n"], "tap_id": t["tap_id"], "recv_ns": t["recv_ns"], "direction": t["direction"],
                                   "kind": t["kind"]})
            if self.blinded(game_id):
                tl["quotes"], tl["decisions"], tl["arrivals"] = [], [], []
            if self.test_mode(game_id):
                tl = hide_game_timeline(tl)
            return tl

    def decision(self, game_id, decision_id, upto_n=None, reveal=False) -> dict:
        tr = self._track(game_id)
        if self.blinded(game_id) or self.test_mode(game_id):
            raise ValueError("blinded or test-mode session: decisions are hidden")
        return tr.decision_dict(decision_id, tr.clamp(upto_n), bool(reveal))


# ===================================================================================== LiveProvider
class LiveProvider(_Practice):
    """The same interface over games being recorded now (see runmon.live.LiveRunner).

    Sessions, prompts, taps and tags are appended to the game's real EventLog through the runner, stamped with
    the server's receipt time. A blinded session makes state() omit quotes, decisions and position."""

    def __init__(self, runner, clock=None, seed: int = 7, prompt_mean_s: float = 360.0, prompt_min_gap_s: float = 60.0):
        super().__init__(clock or runner.clock.time, seed, prompt_mean_s, prompt_min_gap_s)
        self.runner = runner

    def _check_game(self, game_id) -> None:
        with self.runner.lock:
            self.runner.track(game_id)

    def _sink(self, game_id, stream, payload, **kw) -> dict:
        def build(track, recv_ns):
            if callable(payload):
                return payload(lambda gid, disp, ns: _ctx_from_state(track.state_dict(track.clamp(None), live_at_ns=ns)),
                               recv_ns)
            return payload
        rec = self.runner.append_record(game_id, stream, build)
        return {"recv_ns": rec.recv_ns, "n": rec.n}

    def _has_tap(self, game_id, tap_id) -> bool:
        with self.runner.lock:
            return any(t["tap_id"] == tap_id for t in self.runner.track(game_id).taps)

    # ------------------------------------------------------------------ provider API
    def health(self) -> dict:
        return self.runner.health()

    def games(self) -> list[dict]:
        return self.runner.games_info()

    def state(self, game_id, upto_n=None, reveal=False) -> dict:
        with self.runner.lock:
            tr = self.runner.track(game_id)
            c = tr.clamp(upto_n)
            st = tr.state_dict(c, live_at_ns=self.runner.now_ns() if upto_n is None else None)
            st["status"] = self.runner.game_status(game_id)
            if self.blinded(game_id):
                st = _blind(st)
            if self.test_mode(game_id):
                st = hide_game_state(st)
            return st

    def timeline(self, game_id, upto_n=None, reveal=False) -> dict:
        with self.runner.lock:
            tr = self.runner.track(game_id)
            tl = tr.timeline_dict(tr.clamp(upto_n), bool(reveal))
            if self.blinded(game_id):
                tl["quotes"], tl["decisions"], tl["arrivals"] = [], [], []
            if self.test_mode(game_id):
                tl = hide_game_timeline(tl)
            return tl

    def decision(self, game_id, decision_id, upto_n=None, reveal=False) -> dict:
        with self.runner.lock:
            tr = self.runner.track(game_id)
            if self.blinded(game_id) or self.test_mode(game_id):
                raise ValueError("blinded or test-mode session: decisions are hidden")
            return tr.decision_dict(decision_id, tr.clamp(upto_n), bool(reveal))
