"""Receipt-order replay. The same loop drives offline replay and forward paper mode.

`Engine.feed(record)` is the only entry point. Offline, `run_replay` feeds a stored
log; live, the recorder feeds each record as it is written. Decisions depend only
on records already fed.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from .core import Record
from .decision import DecisionRecord, Policy
from .execution import ExecConfig, PaperBroker
from .fees import FeeModel
from .outcomes import adjudicated_possessions, basketball_outcome, game_result
from .state import GameState


@dataclass
class ReplayResult:
    game_id: str
    decisions: list[DecisionRecord]
    brokers: dict[str, PaperBroker]
    state: GameState
    outcomes: list[dict] = field(default_factory=list)
    result: dict = field(default_factory=dict)


class Engine:
    def __init__(self, policies: list[Policy], exec_cfg: ExecConfig, fee: FeeModel, liquidity_mode: str = "snapshot",
                 state_kwargs: dict | None = None, brokers: dict[str, PaperBroker] | None = None):
        self.policies = policies
        self.exec_cfg = exec_cfg
        self.state = GameState(liquidity_mode, **(state_kwargs or {}))
        # a broker may be shared across games (portfolio caps); by default one per policy per engine
        self.brokers = brokers or {p.cfg.policy_id: PaperBroker(exec_cfg, fee, p.cfg.policy_id) for p in policies}
        self.decisions: list[DecisionRecord] = []
        self._settled = False

    @property
    def game_id(self) -> str:
        return self.state.meta.game_id if self.state.meta else "?"

    def feed(self, rec: Record) -> list[DecisionRecord]:
        st = self.state
        trig = st.on_record(rec)
        out: list[DecisionRecord] = []
        if st.meta is None:
            return out
        gid = st.meta.game_id
        for b in self.brokers.values():
            b.advance(gid, st.liq, rec.recv_ns)
        if st.result is not None and not self._settled:
            self._settled = True
            for b in self.brokers.values():
                b.settle(gid, st.result, st.settled_ns or rec.recv_ns)
        trigger = None
        if trig is not None:
            p = trig.possession
            trigger = {"kind": "possession_end", "possession_idx": trig.idx, "end_play_id": p.end_play_id,
                       "end_seq": p.end_seq, "end_reason": p.end_reason, "team": p.team, "n_newly_confirmed": trig.n_new,
                       "flags": list(p.flags), "confirm_seq": p.confirm_seq}
        elif rec.stream == "tap" and rec.payload.get("direction") in ("home", "away"):
            last = st.red.confirmed()[-1] if st.red.confirmed() else None
            trigger = {"kind": "tap", "tap_id": rec.payload.get("tap_id"), "direction": rec.payload["direction"],
                       "possession_idx": last.idx if last else None, "end_play_id": last.end_play_id if last else None,
                       "end_seq": last.end_seq if last else None, "flags": []}
        if trigger is not None and not self._settled:
            feat = None
            for pol in self.policies:
                want = pol.cfg.trigger
                if not (want == "both" or (want == "possession" and trigger["kind"] == "possession_end")
                        or (want == "tap" and trigger["kind"] == "tap")):
                    continue
                if feat is None:
                    feat = st.features(rec.recv_ns)
                d = pol.decide(st, trigger, rec.n, rec.recv_ns, self.brokers[pol.cfg.policy_id], feat)
                out.append(d)
        self.decisions.extend(out)
        return out

    def finish(self, log_complete: bool = True) -> None:
        """End of the log. Resolve what the recorded data allows; the rest stays unresolved."""
        st = self.state
        if st.meta is None:
            return
        gid = st.meta.game_id
        last = st.last_recv_ns or 0
        if log_complete:
            st.liq.ended_ns = last
            st.tape.ended_ns = last
        for b in self.brokers.values():
            b.advance(gid, st.liq, last + 10 ** 15)
            if b.busy(gid):
                # market result known: pay out; otherwise the units are unresolved, never a scratch
                b.settle(gid, st.result, st.settled_ns or last)


def build_outcomes(records: list[Record], decisions: list[DecisionRecord], brokers: dict[str, PaperBroker],
                   n: int = 8, swing: int = 6) -> tuple[list[dict], dict]:
    adj = adjudicated_possessions(records)
    att = {a.attempt_id: a for b in brokers.values() for a in b.attempts}
    recv = {}
    for r in records:
        if r.stream == "pbp":
            recv.setdefault(r.payload["play_id"], r.recv_ns)
    seq_recv = {}
    for r in records:
        if r.stream == "pbp":
            seq_recv.setdefault(r.payload["seq"], r.recv_ns)
    out = []
    for d in decisions:
        bo = basketball_outcome(adj, d.trigger.get("end_play_id"), d.trigger.get("end_seq"), n, swing)
        # when the eighth possession's last play was received: the horizon after which the result may be shown
        bo["window_closed_recv_ns"] = seq_recv.get(bo.get("window_end_seq")) if bo.get("complete") else None
        a = att.get(d.attempt_id) if d.attempt_id else None
        row = {"decision_id": d.decision_id, "game_id": d.game_id, "policy_id": d.policy_id, "basketball": bo,
               "attempt": a.to_dict() if a else None}
        if a is not None and a.fill_ns is not None:
            end = a.exit_start_ns or a.fill_ns
            poss_in_hold = sum(1 for p in adj.possessions if p.end_play_id in recv and a.fill_ns < recv[p.end_play_id] <= end)
            row["hold"] = {"possessions_during_hold": poss_in_hold,
                           "wall_s_to_window_end": ((bo["window_closed_recv_ns"] - d.decision_ns) / 1e9)
                           if bo.get("window_closed_recv_ns") else None}
        out.append(row)
    return out, game_result(adj)


def run_replay(records: list[Record], policies: list[Policy], exec_cfg: ExecConfig, fee: FeeModel,
               liquidity_mode: str = "snapshot", state_kwargs: dict | None = None, log_complete: bool = True,
               with_outcomes: bool = True) -> ReplayResult:
    eng = Engine(policies, exec_cfg, fee, liquidity_mode, state_kwargs)
    for rec in records:
        eng.feed(rec)
    eng.finish(log_complete)
    res = ReplayResult(eng.game_id, eng.decisions, eng.brokers, eng.state)
    if with_outcomes:
        res.outcomes, res.result = build_outcomes(records, eng.decisions, eng.brokers)
    return res


def write_result(res: ReplayResult, out_dir: str) -> dict:
    """decisions.jsonl and outcomes.jsonl are separate files linked by decision_id."""
    os.makedirs(out_dir, exist_ok=True)
    paths = {"decisions": os.path.join(out_dir, "decisions.jsonl"), "outcomes": os.path.join(out_dir, "outcomes.jsonl"),
             "ledger": os.path.join(out_dir, "ledger.jsonl"), "summary": os.path.join(out_dir, "summary.json")}
    with open(paths["decisions"], "w") as f:
        for d in res.decisions:
            f.write(json.dumps(d.to_dict(), sort_keys=True) + "\n")
    with open(paths["outcomes"], "w") as f:
        for o in res.outcomes:
            f.write(json.dumps(dict(o, origin=res.state.origin), sort_keys=True) + "\n")
    with open(paths["ledger"], "w") as f:
        for pid, b in res.brokers.items():
            for e in b.ledger:
                f.write(json.dumps(dict(e.to_dict(), policy_id=pid, origin=res.state.origin), sort_keys=True) + "\n")
    with open(paths["summary"], "w") as f:
        json.dump({"game_id": res.game_id, "result": res.result, "origin": res.state.origin,
                   "tier": res.state.liq.tier, "policies": {pid: b.summary() for pid, b in res.brokers.items()}},
                  f, indent=1, sort_keys=True)
    return paths
