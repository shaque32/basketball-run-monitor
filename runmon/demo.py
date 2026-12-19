"""Deterministic synthetic demo.  SOFTWARE TEST ONLY.  NOT EVIDENCE ABOUT REAL GAMES.

Everything here is generated: one invented game, an invented market that prices it from the
score, an invented viewer, and a hand-written forecaster.  The numbers it prints say that the
engine's plumbing (possessions, features, decisions, simulated orders, fees, ledger) behaves as
documented in the scripted situations below.  They say nothing about whether any real read of a
real game is worth anything.  Every record and output carries origin "synthetic".

Usage:  python -m runmon.demo --out out/demo        (or run_demo(out_dir) -> dict)

What it does
  1. Writes a canonical append-only log, <out>/logs/SYNTH-DEMO-AWYHOM.jsonl, with explicit
     receipt times from a fixed epoch: meta, play-by-play (four 12-minute quarters, one late
     correction, one duplicated message), once-per-second primary-market book snapshots, a
     viewer session with prompted/spontaneous taps and a later tag, and the settlement.
  2. Replays it through runmon.replay.run_replay with three policies that share the same
     decision instants: demo_read, never_trade and human_assisted.
  3. Finds, in the engine's own decisions and simulated attempts, the four scripted scenarios
     and writes <out>/replay/*, <out>/demo_report.json and a short text report.

No network, no secrets, no wall clock, no unseeded randomness: two runs are byte-identical.

The market
  The market "knows" the score when the scoring play happens.  Our play-by-play record of
  that play arrives 1.0 to 1.6 seconds later, so the quote moves BEFORE the feed does.  Fair
  value is runmon.models.value.win_prob(margin, seconds_remaining, 0.5) at the market-known
  score; the quote is a 1-cent spread (2 cents in about a quarter of the snapshots) on whole
  cents with three or four levels of 30-80 contracts per side.  Scripted market events
  (marked below) are the only departures from that rule.

Scripted game (possession indices count possessions in generation order, about 100 per team)
  Neutral play: every possession follows one fixed 10-possession cycle of shot mixes that is the
  SAME for both teams (so opportunity quality is equal and only shooting luck differs), and the
  trailing team's make probabilities are raised in proportion to the deficit so the game stays
  close.  Five "regimes" interrupt it.  In a regime's build phase one team makes high-value
  attempts (threes, free-throw trips, offensive rebounds) but misses, with few turnovers, while
  the other takes low-value shots and turns it over, so the opportunity features move while the
  score barely does.  In the pay phase (the possessions after the scripted decision) the
  high-value team's shots fall and the other team's do not.

    B  profitable round trip   home high-value  build 51-64, decision at possession 64
    E  unresolved exit         away high-value  build 77-90, decision at 90, forced turnover; the
                               recorder drops out (gap record, no snapshots for 8 s) 120.3 s after
                               the decision record, just before the exit order arrives
    A  correct read, losing    away high-value  build 97-110, decision at 110, forced turnover
                               then a 130-second stoppage (timeout and TV break) so no possession
                               finishes during the 120-second hold
    C  missed entry            away high-value  build 137-150, decision at 150, forced turnover;
                               the market lifts the offer 3 cents 0.12 s after the decision
                               record (15 s), before the 0.3 s order delay has elapsed
    D  stranded exit           home high-value  build 172-185, decision at 185, forced turnover;
                               market makers pull every bid 60 s after the decision and never
                               return before settlement

  The scripted possessions were found by a sweep (choose the decision possession and forced ending
  that make the engine produce the intended situation); they are test inputs, not results.  The
  demo then looks for the scenarios in what the engine did, by definition, and prefers the
  scripted decision when several match.  The engine also takes other trades; they are in the
  files.

TUNED SYNTHETIC TEST INPUTS (all invented; none fitted to any data)
  Seed string                              "runmon-demo-1" (per-possession streams seeded from it)
  Epoch (jump ball)                        1_797_480_000 s UTC
  Feed lag (play-by-play behind market)    1.0 s + 0 to 0.6 s per play
  Quote                                    fair = win_prob(margin, sec_rem, 0.5); spread 1 c, 2 c in 25% of snapshots
  Depth                                    3 or 4 levels, 30 to 80 contracts each, snapshots every 1 s
  Forecaster model_id                      demo_read_v0_handwritten (HAND-WRITTEN, not fitted)
    features / scale [mean, sd]            d_xpts_diff [0, 0.25], d_tov_diff [0, 0.12], d_luck_diff [0, 0.35], a_n_poss [100, 60]
    mean coef                              +1.5 d_xpts_diff, -0.8 d_tov_diff, 0.0 d_luck_diff, 0.0 a_n_poss, intercept 0
    p_home6 / p_away6                      intercept -1.8; coef +/-0.8 xpts, -/+0.45 tov (explanatory only)
    sd, min_poss                           4.6, 24 possessions
  PathValueModel                           sigma 13, poss_per_hold 3, game_sec_per_hold 42, pass_through 1.0
  PolicyConfig                             buffer_micro 20_000, all other fields default (min_sec_rem 150 s)
  Exec                                     lot 10 contracts, hold 120 s, outbound 250 ms, human reaction 0
  Fee                                      KalshiTakerFee(grid_micro=100)
  Profiles                                 see _PARAM_TABLE (written to demo_report.json "synthetic_parameters")
  Scenario inputs                          stoppage 130 s; offer lift 3 c for 15 s; bids pulled 60 s after decision;
                                           gap 8 s starting 120.3 s after the decision record
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import random
import sys
from dataclasses import dataclass

from .core import EventLog, GameMeta, TeamSide, NS, log_digest, other, read_log, ETYPES
from .decision import Policy, PolicyConfig
from .execution import ExecConfig
from .fees import KalshiTakerFee
from .models.forecast import LinearForecaster
from .models.value import PathValueModel, win_prob
from .possession import effective_events, reduce_possessions
from .replay import run_replay, write_result
from .state import seconds_remaining

ORIGIN = "synthetic"
GAME_ID = "SYNTH-DEMO-AWYHOM"
TICKER = "SYNTH-HOM"
SEED = "runmon-demo-1"
T0_S = 1_797_480_000                    # fixed epoch: the jump ball happens at this instant
BANNER = "SYNTHETIC DEMO — software test only. These numbers are not evidence about real games."

# ---------------------------------------------------------------------------------------------
# Synthetic test inputs.  Every number the script tunes is listed here and in the docstring.
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Prof:
    """Possession profile of one team: how it plays one possession (synthetic inputs)."""
    p_tov: float = 0.13       # first action is a turnover
    p_trip: float = 0.10      # first action is a shooting-foul free-throw trip
    p_three: float = 0.36     # share of shots that are threes
    mk2: float = 0.50         # make probability, two
    mk3: float = 0.36         # make probability, three
    mk_ft: float = 0.77       # make probability, free throw
    p_orb: float = 0.24       # offensive rebound after a miss
    p_and1: float = 0.04      # and-one after a made shot
    p_steal: float = 0.5      # share of turnovers that are steals
    p_ft_orb: float = 0.12    # offensive rebound after a missed last free throw
    ctrl: bool = True         # neutral play: keep the game close (trailing team shoots a bit better)
    cyc: bool = False         # shot mix follows the fixed NEUTRAL_CYCLE (same opportunity for both teams)


# Neutral possession mix: the SAME 10-possession cycle for both teams, so in neutral play both
# teams' opportunity quality (expected points from shot mix, turnovers) is identical and only
# shooting luck differs.  S2/S3 one two/three, S2O a two that misses, is rebounded, then another
# two; TRIP two free throws after a shooting foul; TOV a turnover.
NEUTRAL_CYCLE = ["S2", "S3", "S2", "TRIP", "S3", "S2O", "S2", "TOV", "S3", "S2"]
NEUTRAL = Prof(cyc=True, ctrl=True, p_and1=0.0, p_ft_orb=0.0)
PAY_HI = Prof(cyc=True, ctrl=False, mk2=0.85, mk3=0.70, mk_ft=0.92, p_and1=0.0, p_ft_orb=0.0)
PAY_LO = Prof(cyc=True, ctrl=False, mk2=0.30, mk3=0.15, mk_ft=0.70, p_and1=0.0, p_ft_orb=0.0)
HI_COLD = Prof(p_tov=0.05, p_trip=0.30, p_three=0.55, mk2=0.30, mk3=0.20, mk_ft=0.55, p_orb=0.40, ctrl=False)
LO = Prof(p_tov=0.28, p_trip=0.03, p_three=0.15, mk2=0.50, mk3=0.30, mk_ft=0.75, p_orb=0.12, ctrl=False)

# (name, high-value team, first possession of the build phase, the possession whose end is the
#  scripted decision, how that possession is forced to end, number of pay-phase possessions)
REGIMES = [
    {"name": "B", "hi": "home", "start": 51, "kdec": 64, "force": None, "n_pay": 9},
    {"name": "E", "hi": "away", "start": 77, "kdec": 90, "force": "tov", "n_pay": 9},
    {"name": "A", "hi": "away", "start": 97, "kdec": 110, "force": "tov", "n_pay": 9},
    {"name": "C", "hi": "away", "start": 137, "kdec": 150, "force": "tov", "n_pay": 9},
    {"name": "D", "hi": "home", "start": 172, "kdec": 185, "force": "tov", "n_pay": 9},
]

# per-possession scripted directives (possession index -> directive), regime directives are added by
# _directives():
#   force "tov"/"dreb": the possession ends on a self-confirming play (turnover / defensive rebound)
#   and1: forced and-one; tech: technical foul + free throw after it; long_stop: ms of dead time
#   market: scripted market event anchored on the possession's last play
DIRECTIVES: dict[int, dict] = {
    21: {"and1": True},
    33: {"and1": True},
    38: {"tech": True},
}

STOP_MS = 130_000          # scenario A: timeout + TV break right after the decision (> hold + latency)
SHIFT_CENTS = 3            # scenario C: the offer is lifted by this many cents
SHIFT_MS = 15_000
PULL_AFTER_MS = 60_000     # scenario D: bids vanish this long after the decision record
GAP_AFTER_MS = 120_300     # scenario E: the recorder drops out just before the exit order arrives (+120.55 s)
GAP_MS = 8_000


def _directives() -> dict[int, dict]:
    out = {k: dict(v) for k, v in DIRECTIVES.items()}
    for r in REGIMES:
        d = out.setdefault(r["kdec"], {})
        if r.get("force"):
            d["force"] = r["force"]
        if r["name"] == "A":
            d["long_stop"] = STOP_MS
        elif r["name"] == "C":
            d["market"] = {"kind": "shift", "start_dt_ms": 120, "dur_ms": SHIFT_MS,
                           "cents": SHIFT_CENTS if r["hi"] == "home" else -SHIFT_CENTS}
        elif r["name"] == "D":
            d["market"] = {"kind": "pull_bids", "start_dt_ms": PULL_AFTER_MS}
        elif r["name"] == "E":
            d["market"] = {"kind": "gap", "start_dt_ms": GAP_AFTER_MS, "dur_ms": GAP_MS}
    return out


def _taps() -> dict:
    """Viewer taps: the home tap lands just before scenario B's decision, the away tap before A's."""
    k = {r["name"]: r["kdec"] for r in REGIMES}
    return {
        "prompted": {"after_poss": 14, "dt_ms": 6_000, "direction": "none"},
        "away": {"after_poss": k["A"] - 2, "dt_ms": 4_000, "direction": "away"},
        "home": {"after_poss": k["B"] - 2, "dt_ms": 4_000, "direction": "home"},
    }


HAND_SPEC = {
    "kind": "linear",
    "model_id": "demo_read_v0_handwritten",
    "note": "HAND-WRITTEN by the demo author. Not fitted to any data. Software test only.",
    "features": ["d_xpts_diff", "d_tov_diff", "d_luck_diff", "a_n_poss"],
    "required": ["d_xpts_diff", "d_tov_diff"],
    "impute": {"d_xpts_diff": 0.0, "d_tov_diff": 0.0, "d_luck_diff": 0.0, "a_n_poss": 100.0},
    "scale": {"d_xpts_diff": [0.0, 0.25], "d_tov_diff": [0.0, 0.12], "d_luck_diff": [0.0, 0.35],
              "a_n_poss": [100.0, 60.0]},
    # opportunity quality (shot-mix expected points, turnovers) moves the mean; shooting luck does not
    "mean": {"intercept": 0.0, "coef": [1.5, -0.8, 0.0, 0.0]},
    "p_home6": {"intercept": -1.8, "coef": [0.8, -0.45, 0.0, 0.0]},
    "p_away6": {"intercept": -1.8, "coef": [-0.8, 0.45, 0.0, 0.0]},
    "sd": 4.6,
    "min_poss": 24,
    "baseline": {"sd": 4.6, "edge_per_logit": 0.55, "min_poss": 8},
}
VALUE_PARAMS = {"sigma": 13.0, "poss_per_hold": 3.0, "game_sec_per_hold": 42.0, "pass_through": 1.0}
BUFFER_MICRO = 20_000
EXEC = dict(lot_centi=1000, hold_ns=120 * NS, outbound_ns=250_000_000)
PRICE_RULE = {"spread_cents": [1, 2], "p_spread2": 0.25, "levels": [3, 4], "size_contracts": [30, 80],
              "snapshot_period_s": 1, "feed_lag_s": [1.0, 1.6]}

_PARAM_TABLE = {
    "profiles": {"NEUTRAL": vars(NEUTRAL), "HI_COLD": vars(HI_COLD), "PAY_HI": vars(PAY_HI), "PAY_LO": vars(PAY_LO),
                 "LO": vars(LO), "NEUTRAL_CYCLE": NEUTRAL_CYCLE},
    "regimes": REGIMES, "directives": {str(k): v for k, v in DIRECTIVES.items()}, "taps": _taps(),
    "stop_ms": STOP_MS, "shift_cents": SHIFT_CENTS, "shift_ms": SHIFT_MS, "pull_after_ms": PULL_AFTER_MS,
    "gap_after_ms": GAP_AFTER_MS, "gap_ms": GAP_MS,
    "forecaster_spec": HAND_SPEC, "value_model": VALUE_PARAMS, "buffer_micro": BUFFER_MICRO, "exec": EXEC,
    "price_rule": PRICE_RULE, "seed": SEED,
}

HOME_PLAYERS = ["R. Alden", "T. Brook", "M. Castle", "J. Dunn", "K. Ember", "L. Frost", "P. Grove", "S. Hale"]
AWAY_PLAYERS = ["A. Isle", "B. Jarvis", "C. Knox", "D. Lowe", "E. Marsh", "F. Nolan", "G. Oakes", "H. Pike"]
TEAM_NAME = {"home": "Synthetic Home", "away": "Synthetic Away"}
RAW = {"made2": "MADE_SHOT", "made3": "MADE_SHOT", "miss2": "MISSED_SHOT", "miss3": "MISSED_SHOT",
       "ft_made": "FREE_THROW", "ft_miss": "FREE_THROW", "rebound": "REBOUND", "turnover": "TURNOVER",
       "foul_shooting": "FOUL", "foul_personal": "FOUL", "foul_technical": "FOUL", "timeout": "TIMEOUT",
       "substitution": "SUBSTITUTION", "start_period": "PERIOD", "end_period": "PERIOD", "jump_ball": "JUMP_BALL"}


# ---------------------------------------------------------------------------------------------
# The synthetic game
# ---------------------------------------------------------------------------------------------

class _Builder:
    def __init__(self, seed: str):
        self.seed = seed
        self.dirs = _directives()
        self.events: list[dict] = []          # true events, in feed order, with wall_ms
        self.seq = 0
        self.wall_ms = 0
        self.period = 1
        self.clock_ds = 7200                  # tenths of a second
        self.h = 0
        self.a = 0
        self.nposs = 0
        self.poss_last_seq: dict[int, int] = {}
        self.poss_first_seq: dict[int, int] = {}
        self.poss_team: dict[int, str] = {}
        self.market: list[dict] = []          # scripted market events anchored on a play
        self.tcount = {"home": 0, "away": 0}
        self.n_and1 = 0
        self.n_tech_ft = 0

    # -- low level ---------------------------------------------------------------------------
    def margin(self, team: str) -> int:
        return (self.h - self.a) if team == "home" else (self.a - self.h)

    def players(self, team: str) -> list[str]:
        return HOME_PLAYERS if team == "home" else AWAY_PLAYERS

    def emit(self, etype: str, team: str | None, desc: str, dt_ds: int = 0, extra_ms: int = 0) -> dict:
        assert etype in ETYPES
        dt_ds = max(0, min(dt_ds, self.clock_ds))
        self.clock_ds -= dt_ds
        self.wall_ms += dt_ds * 100 + extra_ms
        pts = {"made2": 2, "made3": 3, "ft_made": 1}.get(etype, 0)
        if pts and team == "home":
            self.h += pts
        elif pts and team == "away":
            self.a += pts
        self.seq += 1
        ev = {"play_id": f"SYN-{self.seq:04d}", "seq": self.seq, "period": self.period,
              "clock_s": round(self.clock_ds / 10, 1), "etype": etype, "raw_type": RAW.get(etype, "OTHER"),
              "team": team, "home_pts": self.h, "away_pts": self.a, "desc": desc,
              "src_wall_s": round(T0_S + self.wall_ms / 1000, 3), "deleted": False, "wall_ms": self.wall_ms}
        self.events.append(ev)
        return ev

    # -- possessions -------------------------------------------------------------------------
    def prof_for(self, idx: int, team: str) -> Prof:
        for r in REGIMES:
            if r["start"] <= idx <= r["kdec"]:
                hi, lo = HI_COLD, LO
            elif r["kdec"] < idx <= r["kdec"] + r["n_pay"]:
                hi, lo = PAY_HI, PAY_LO
            else:
                continue
            return hi if team == r["hi"] else lo
        return NEUTRAL

    def ft_trip(self, team: str, n: int, rng: random.Random, prof: Prof) -> str:
        pl = rng.choice(self.players(team))
        for i in range(1, n + 1):
            made = rng.random() < prof.mk_ft
            self.emit("ft_made" if made else "ft_miss", team,
                      f"{pl} {'makes' if made else 'misses'} free throw {i} of {n}", 0, 4500)
            if i == n and not made:
                if rng.random() < 0.12:
                    self.emit("rebound", team, f"{rng.choice(self.players(team))} offensive rebound", 10)
                    return "orb"
                self.emit("rebound", other(team), f"{rng.choice(self.players(other(team)))} defensive rebound", 10)
                return "def"
        return "made"

    def possession(self, team: str, idx: int) -> None:
        prof = self.prof_for(idx, team)
        d = self.dirs.get(idx, {})
        rng = random.Random(f"{self.seed}:p:{idx}")
        opp = other(team)
        D = min(80 + int(rng.random() * 168), self.clock_ds)
        force = d.get("force")
        m = self.margin(team)
        adj = max(-0.5, min(0.5, -0.2 * m)) if prof.ctrl else 0.0
        n_own = self.tcount[team]
        self.tcount[team] += 1
        typ = NEUTRAL_CYCLE[(n_own + (3 if team == "away" else 0)) % len(NEUTRAL_CYCLE)] if prof.cyc else None
        first = True
        lead_extra = 1500 + int(rng.random() * 2500)
        self.poss_team[idx] = team
        while True:
            dt = int(D * 0.85) if first else max(5, int(D * 0.08))
            ex = lead_extra if first else 0
            pt = prof.p_tov if first else prof.p_tov * 0.3
            forced_miss = False
            if first and force == "tov":
                act = "tov"
            elif first and force == "dreb":
                act = "miss_dreb"
            elif first and d.get("and1"):
                act = "and1"
            elif typ is not None:
                if not first:
                    act = "shot"
                else:
                    act = {"TOV": "tov", "TRIP": "trip"}.get(typ, "shot")
                    forced_miss = typ == "S2O"
            else:
                r = rng.random()
                act = "tov" if r < pt else ("trip" if r < pt + prof.p_trip else "shot")
            if act == "tov":
                pl = rng.choice(self.players(team))
                if rng.random() < prof.p_steal:
                    desc = f"{pl} bad pass; stolen by {rng.choice(self.players(opp))}"
                else:
                    desc = f"{pl} traveling turnover"
                ev = self.emit("turnover", team, desc, dt, ex)
                break
            if act == "trip":
                self.emit("foul_shooting", opp, f"{rng.choice(self.players(opp))} shooting foul", dt, ex + 9000)
                n = 2 if typ is not None else (3 if rng.random() < 0.2 else 2)
                if self.ft_trip(team, n, rng, prof) == "orb":
                    first = False
                    continue
                ev = self.events[-1]
                break
            three = (typ == "S3") if (typ is not None and first) else (False if typ is not None else rng.random() < prof.p_three)
            mk = (prof.mk3 if three else prof.mk2) + adj
            made = act == "and1" or (act != "miss_dreb" and not forced_miss and rng.random() < mk)
            pl = rng.choice(self.players(team))
            if made:
                if three:
                    self.emit("made3", team, f"{pl} makes 26-foot three point jumper", dt, ex)
                else:
                    self.emit("made2", team, f"{pl} makes 11-foot two point jumper", dt, ex)
                if act == "and1" or rng.random() < prof.p_and1:
                    self.emit("foul_shooting", opp, f"{rng.choice(self.players(opp))} shooting foul", 0, 3000)
                    ft_ok = act == "and1" or rng.random() < prof.mk_ft
                    self.emit("ft_made" if ft_ok else "ft_miss", team,
                              f"{pl} {'makes' if ft_ok else 'misses'} free throw 1 of 1", 0, 4500)
                    self.n_and1 += 1
                    if not ft_ok:
                        if rng.random() < prof.p_ft_orb:
                            self.emit("rebound", team, f"{rng.choice(self.players(team))} offensive rebound", 10)
                            first = False
                            continue
                        self.emit("rebound", opp, f"{rng.choice(self.players(opp))} defensive rebound", 10)
                ev = self.events[-1]
                break
            self.emit("miss3" if three else "miss2", team,
                      f"{pl} misses {'26-foot three point' if three else '11-foot two point'} jumper", dt, ex)
            orb = (forced_miss if typ is not None else (act != "miss_dreb" and rng.random() < prof.p_orb))
            if orb:
                self.emit("rebound", team, f"{rng.choice(self.players(team))} offensive rebound", 10)
                first = False
                continue
            ev = self.emit("rebound", opp, f"{rng.choice(self.players(opp))} defensive rebound", 10)
            break
        self.poss_last_seq[idx] = ev["seq"]
        if d.get("market"):
            self.market.append(dict(d["market"], anchor_seq=ev["seq"], poss=idx))
        if self.clock_ds <= 0:
            return
        self.after(team, idx, rng)

    def after(self, team: str, idx: int, rng: random.Random) -> None:
        d = self.dirs.get(idx, {})
        opp = other(team)
        last = self.events[-1]
        if d.get("tech"):
            # technical on the away team: the home team shoots one free throw; control does not change
            self.emit("foul_technical", "away", f"{rng.choice(AWAY_PLAYERS)} technical foul", 0, 6000)
            ok = rng.random() < 0.8
            self.emit("ft_made" if ok else "ft_miss", "home",
                      f"{rng.choice(HOME_PLAYERS)} {'makes' if ok else 'misses'} technical free throw", 0, 4000)
            self.n_tech_ft += 1
        stop = d.get("long_stop")
        if stop:
            self.emit("timeout", team, f"{TEAM_NAME[team]} full timeout", 0, 1500)
            self.emit("substitution", team, f"{rng.choice(self.players(team))} enters the game", 0, stop)
            return
        if self.prof_for(idx + 1, opp).ctrl and self.prof_for(idx, team).ctrl:
            r = rng.random()
            if r < 0.06:
                t = team if last["etype"] == "turnover" else opp
                self.emit("timeout", t, f"{TEAM_NAME[t]} timeout", 0, 1500)
                self.emit("substitution", t, f"{rng.choice(self.players(t))} enters the game", 0, 70_000)
            elif r < 0.16:
                self.emit("substitution", opp, f"{rng.choice(self.players(opp))} enters the game", 0, 2000)

    def build(self) -> None:
        team = "home"
        self.emit("jump_ball", None, "Jump ball: Synthetic Home wins the tip", 0, 0)
        for period in (1, 2, 3, 4):
            self.period = period
            self.clock_ds = 7200
            if period > 1:
                self.wall_ms += 420_000 if period == 3 else 150_000
            self.emit("start_period", None, f"Start of Q{period}", 0, 0)
            team = {1: "home", 2: "away", 3: "away", 4: "home"}[period]
            while self.clock_ds > 0:
                self.possession(team, self.nposs)
                self.nposs += 1
                team = other(team)
            self.emit("end_period", None, f"End of Q{period}", 0, 0)


@dataclass
class Game:
    events: list[dict]
    meta: GameMeta
    market: list[dict]
    poss_last_seq: dict[int, int]
    final_home: int
    final_away: int
    n_possessions: int
    n_and1: int
    n_tech_ft: int


def build_game() -> Game:
    b = _Builder(SEED)
    b.build()
    meta = GameMeta(
        game_id=GAME_ID,
        home=TeamSide("HOM", TEAM_NAME["home"], "SYN-H", TICKER),
        away=TeamSide("AWY", TEAM_NAME["away"], "SYN-A", "SYNTH-AWY"),
        scheduled_start_ns=T0_S * NS, exchange="synthetic", event_ticker="SYNTH-DEMO", provider="synthetic-generator",
        mapping={"priors": {"pre_home_prob": 0.5, "home_net": 0.0, "away_net": 0.0}, "synthetic": True},
        primary_ticker=TICKER, tick_pips=100, series="SYNTH",
        notes="SYNTHETIC game for a software test. Not a real game, not real prices.")
    return Game(b.events, meta, b.market, b.poss_last_seq, b.h, b.a, b.nposs, b.n_and1, b.n_tech_ft)


# ---------------------------------------------------------------------------------------------
# Records: feed, market, viewer
# ---------------------------------------------------------------------------------------------

def _ns(ms: int) -> int:
    return (T0_S * 1000 + ms) * 1_000_000


def _lag_ms(seq: int) -> int:
    return 1000 + int(random.Random(f"{SEED}:lag:{seq}").random() * 600)


def _pbp_payload(ev: dict) -> dict:
    return {k: v for k, v in ev.items() if k != "wall_ms"}


class _Market:
    """Quote generator: fair value from the market-known score, plus scripted departures."""

    def __init__(self, game: Game, recv_of_seq: dict[int, int]):
        self.walls = [e["wall_ms"] for e in game.events]
        self.events = game.events
        self.shifts: list[tuple[int, int, float]] = []     # (t0_ms, t1_ms, cents)
        self.pulls: list[int] = []                           # bids vanish from this time on
        self.gaps: list[tuple[int, int]] = []                # recording outage (t0, t1)
        self.extra_times: set[int] = set()
        for m in game.market:
            t0 = recv_of_seq[m["anchor_seq"]] + m["start_dt_ms"]
            if m["kind"] == "shift":
                self.shifts.append((t0, t0 + m["dur_ms"], m["cents"]))
                self.extra_times.update({t0, t0 + m["dur_ms"]})
            elif m["kind"] == "pull_bids":
                self.pulls.append(t0)
                self.extra_times.add(t0)
            elif m["kind"] == "gap":
                self.gaps.append((t0, t0 + m["dur_ms"]))

    def fair(self, t_ms: int) -> float:
        i = bisect.bisect_right(self.walls, t_ms) - 1
        if i < 0:
            return win_prob(0, 2880.0, 0.5)
        e = self.events[i]
        return win_prob(e["home_pts"] - e["away_pts"], seconds_remaining(e["period"], e["clock_s"]) or 0.0, 0.5)

    def snapshot(self, t_ms: int) -> dict:
        c = self.fair(t_ms) * 100.0
        for t0, t1, cents in self.shifts:
            if t0 <= t_ms < t1:
                c += cents
        c = min(98.5, max(1.5, c))
        rng = random.Random(f"{SEED}:book:{t_ms}")
        if rng.random() < PRICE_RULE["p_spread2"]:
            r = int(round(c))
            bid, ask = r - 1, r + 1
        else:
            bid = int(c // 1)
            ask = bid + 1
        bid, ask = max(1, bid), min(99, max(ask, 2))
        bids, asks = [], []
        for i in range(rng.choice(PRICE_RULE["levels"])):
            if bid - i >= 1:
                bids.append([(bid - i) * 100, (30 + int(rng.random() * 51)) * 100])
            if ask + i <= 99:
                asks.append([(ask + i) * 100, (30 + int(rng.random() * 51)) * 100])
        if any(t_ms >= t0 for t0 in self.pulls):
            bids = []
        return {"ticker": TICKER, "kind": "snapshot", "normalized": True, "seq": None, "yes_bids": bids,
                "yes_asks": asks}


def build_records(game: Game) -> list[tuple]:
    """All log records as (recv_ms, rank, stream, payload, src_id, src_ts_ns), sorted for appending."""
    recs: list[tuple] = []
    order = 0

    def add(recv_ms: int, rank: int, stream: str, payload: dict, src_id: str | None = None,
            src_ts_ns: int | None = None) -> None:
        nonlocal order
        order += 1
        recs.append((int(recv_ms), rank, order, stream, payload, src_id, src_ts_ns))

    # --- feed: receipt = event time + 1.0 to 1.6 s, never out of order ---------------------
    recv_of_seq: dict[int, int] = {}
    last = -10 ** 9
    for e in game.events:
        r = max(e["wall_ms"] + _lag_ms(e["seq"]), last)
        recv_of_seq[e["seq"]] = last = r
    corr_seq = next(e["seq"] for e in game.events if e["etype"] == "made3" and e["seq"] >= 40)
    dup_seq = next(e["seq"] for e in game.events if e["etype"] == "rebound" and e["seq"] >= 70)
    pbp_sent: list[tuple[int, dict]] = []
    for e in game.events:
        payload = _pbp_payload(e)
        r = recv_of_seq[e["seq"]]
        if e["seq"] == corr_seq:
            # first sent as a two (running score one short); corrected 40 s later with the true record
            wrong = dict(payload, etype="made2", desc=payload["desc"].replace("26-foot three", "11-foot two"))
            if e["team"] == "home":
                wrong["home_pts"] -= 1
            else:
                wrong["away_pts"] -= 1
            add(r, 4, "pbp", wrong, e["play_id"], _ns(e["wall_ms"]))
            pbp_sent.append((r, wrong))
            add(r + 40_000, 4, "pbp", payload, e["play_id"], _ns(e["wall_ms"]))
            pbp_sent.append((r + 40_000, payload))
            continue
        add(r, 4, "pbp", payload, e["play_id"], _ns(e["wall_ms"]))
        pbp_sent.append((r, payload))
        if e["seq"] == dup_seq:
            add(r + 700, 4, "pbp", payload, e["play_id"], _ns(e["wall_ms"]))
            pbp_sent.append((r + 700, payload))
    pbp_sent.sort(key=lambda x: x[0])
    pbp_times = [x[0] for x in pbp_sent]

    # --- market -----------------------------------------------------------------------------
    mk = _Market(game, recv_of_seq)
    end_ms = game.events[-1]["wall_ms"]
    times = set(range(-60_000, end_ms + 31_000, 1000)) | mk.extra_times
    for g0, g1 in mk.gaps:
        times = {t for t in times if not g0 < t < g1} | {g1}
        add(g0, 3, "gap", {"ticker": TICKER, "reason": "synthetic recording outage"})
    snaps: list[tuple[int, dict]] = []
    for t in sorted(times):
        p = mk.snapshot(t)
        snaps.append((t, p))
        add(t, 3, "book", p)
    snap_times = [t for t, _ in snaps]
    result = "yes" if game.final_home > game.final_away else "no"

    # --- bookkeeping records ------------------------------------------------------------------
    add(-120_000, 0, "meta", game.meta.to_payload())
    sid = "SESSION-DEMO-1"
    add(-100_000, 1, "session", {"session_id": sid, "action": "start", "viewer": "synthetic_viewer", "blinded": False,
                                 "market_visible_elsewhere": False, "game_id": GAME_ID, "label": "human_input"})
    add(-90_000, 2, "status", {"ticker": TICKER, "status": "active", "result": None})

    def tap_payload(tap_id: str, kind: str, direction: str, t_ms: int, prompt_id: str | None) -> dict:
        i = bisect.bisect_right(pbp_times, t_ms) - 1
        j = bisect.bisect_right(snap_times, t_ms) - 1
        lastp = pbp_sent[i][1] if i >= 0 else None
        bk = snaps[j][1] if j >= 0 else None
        quote = {"yes_bid": bk["yes_bids"][0][0] if bk and bk["yes_bids"] else None,
                 "yes_ask": bk["yes_asks"][0][0] if bk and bk["yes_asks"] else None}
        disp = {"score_home": lastp["home_pts"] if lastp else 0, "score_away": lastp["away_pts"] if lastp else 0,
                "period": lastp["period"] if lastp else 1, "clock": lastp["clock_s"] if lastp else 720.0,
                "last_play": lastp["desc"] if lastp else None}
        return {"tap_id": tap_id, "session_id": sid, "kind": kind, "prompt_id": prompt_id, "direction": direction,
                "blinded": False, "label": "human_input", "displayed": disp,
                "feed": {"last_play_id": lastp["play_id"] if lastp else None, "age_ms": t_ms - pbp_times[i] if i >= 0 else None},
                "book": quote}

    tap_times = {}
    for name, spec in _taps().items():
        tap_times[name] = recv_of_seq[game.poss_last_seq[spec["after_poss"]]] + spec["dt_ms"]
    pr = _taps()["prompted"]
    add(tap_times["prompted"] - 4000, 5, "prompt", {"prompt_id": "PROMPT-1", "session_id": sid})
    add(tap_times["prompted"], 6, "tap", tap_payload("TAP-1", "prompted", pr["direction"], tap_times["prompted"], "PROMPT-1"))
    add(tap_times["away"], 6, "tap", tap_payload("TAP-2", "spontaneous", "away", tap_times["away"], None))
    add(tap_times["home"], 6, "tap", tap_payload("TAP-3", "spontaneous", "home", tap_times["home"], None))
    add(tap_times["home"] + 150_000, 7, "tag", {"tap_id": "TAP-3", "confidence": 3,
                                                   "reasons": ["shot_quality", "turnovers"],
                                                   "note": "synthetic viewer note: home looks like it is about to run"})
    add(end_ms + 31_000, 2, "status", {"ticker": TICKER, "status": "settled", "result": result})
    add(end_ms + 35_000, 1, "session", {"session_id": sid, "action": "end", "viewer": "synthetic_viewer", "blinded": False,
                                        "market_visible_elsewhere": False, "game_id": GAME_ID, "label": "human_input"})
    recs.sort(key=lambda r: (r[0], r[1], r[2]))
    return recs


def write_log(game: Game, path: str) -> str:
    if os.path.exists(path):
        os.remove(path)
    with EventLog(path, origin=ORIGIN) as log:
        for recv_ms, _rank, _o, stream, payload, src_id, src_ts in build_records(game):
            log.append(stream, payload, recv_ns=_ns(recv_ms), src_id=src_id, src_ts_ns=src_ts)
    return path


# ---------------------------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------------------------

def make_policies() -> tuple[list[Policy], ExecConfig, KalshiTakerFee]:
    fee = KalshiTakerFee(grid_micro=100)
    ecfg = ExecConfig(**EXEC)
    fc = LinearForecaster(HAND_SPEC)
    vm = PathValueModel(model_id="demo_path_v0_synthetic", **VALUE_PARAMS)
    pols = [
        Policy(PolicyConfig(policy_id="demo_read", buffer_micro=BUFFER_MICRO), fc, vm, ecfg, fee),
        Policy(PolicyConfig(policy_id="never_trade", buffer_micro=BUFFER_MICRO, never_trade=True), fc, vm, ecfg, fee),
        Policy(PolicyConfig(policy_id="human_assisted", buffer_micro=BUFFER_MICRO, trigger="both",
                            require_tap_agreement=True), fc, vm, ecfg, fee),
    ]
    return pols, ecfg, fee


# ---------------------------------------------------------------------------------------------
# Finding the scenarios in what the engine actually did
# ---------------------------------------------------------------------------------------------

SCENARIO_TITLES = {
    "A": "correct read, losing trade",
    "B": "profitable round trip",
    "C": "missed entry",
    "D": "stranded exit",
    "E": "unresolved exit (recording outage)",
}


def _c(pips: float | None) -> str:
    return "n/a" if pips is None else f"{pips / 100:.0f}c" if abs(pips / 100 - round(pips / 100)) < 1e-9 else f"{pips / 100:.1f}c"


def _avg_pips(fills: list) -> float | None:
    q = sum(f[1] for f in fills)
    return sum(f[0] * f[1] for f in fills) / q if q else None


def _scenario_row(kind: str, d, a, bo: dict, hold: dict | None) -> dict:
    m = bo.get("margin")
    entry = _avg_pips(a.entry_fills)
    exits = [round(f[0] / 100, 2) for f in a.exit_fills]
    side = a.side
    S = side.capitalize()
    net = None if a.net_micro is None else round(a.net_micro / 1e6, 6)
    n_hold = None if not hold else hold.get("possessions_during_hold")
    if kind == "A":
        why = (f"The read was right ({S} won the next eight possessions by {abs(m)}), but "
               + ("no possession finished" if n_hold == 0 else f"only {n_hold} possession(s) finished")
               + f" during the 120-second hold, so we sold near where we bought and the spread and fees cost ${-net:.2f}.")
    elif kind == "B":
        why = (f"Bought {S} at {_c(entry)} and sold at the fixed horizon at {', '.join(f'{x:.0f}c' for x in exits)}; "
               f"the move beat the spread and both fees for ${net:+.2f}.")
    elif kind == "C":
        why = (f"The decision wanted {S} with a cap of {_c(a.cap_pips)}, but the offer was above the cap when the order "
               f"arrived 0.3 s later, so nothing filled and cash did not change.")
    elif kind == "D":
        px = (a.settle_micro / a.qty_settled) if a.qty_settled else None
        why = (f"Bought {S} at {_c(entry)}; at the 120-second horizon there were no bids and none came back, so the units "
               f"were carried to settlement and paid {_c(px)} each (net ${net:+.2f}).")
    else:
        why = (f"Bought {S} at {_c(entry)}; the recording gap covered the exit, so the result is bounded between "
               f"${a.bound_worst_micro / 1e6:+.2f} and ${a.bound_best_micro / 1e6:+.2f}, not guessed.")
    return {"scenario": kind, "title": SCENARIO_TITLES[kind], "origin": ORIGIN, "decision_id": d.decision_id,
            "policy_id": d.policy_id, "attempt_id": a.attempt_id, "side": side, "attempt_state": a.state,
            "attempt_reason": a.reason, "exit_class": a.exit_class,
            "entry_price_cents": None if entry is None else round(entry / 100, 4),
            "cap_cents": a.cap_pips / 100, "exit_prices_cents": exits,
            "settlement_price_cents": (a.settle_micro / a.qty_settled / 100) if a.qty_settled else None,
            "net_dollars": net,
            "net_bounds_dollars": [a.bound_worst_micro / 1e6, a.bound_best_micro / 1e6]
            if a.net_micro is None and a.bound_worst_micro is not None else None,
            "window_margin": m, "window_complete": bool(bo.get("complete")),
            "possessions_during_hold": n_hold, "what_happened": why}


def scripted_plays(game: Game) -> dict[str, set[str]]:
    """Play ids of the possession whose end is the scripted decision of each regime (a preference only)."""
    out: dict[str, set[str]] = {}
    for r in REGIMES:
        k = r["kdec"]
        lo = game.poss_last_seq.get(k - 1, 0) + 1
        out[r["name"]] = {f"SYN-{q:04d}" for q in range(lo, game.poss_last_seq[k] + 1)}
    return out


def find_scenarios(res, policy_id: str = "demo_read", prefer: dict[str, set[str]] | None = None) -> dict[str, dict]:
    """Decision of `policy_id` matching each scenario definition, found in the engine's own results.

    The definition is tested on the engine's attempts and outcomes only.  When several decisions match,
    the one at the scripted possession is preferred, otherwise the first in receipt order.
    """
    att = {a.attempt_id: a for a in res.brokers[policy_id].attempts}
    outs = {o["decision_id"]: o for o in res.outcomes}
    found: dict[str, dict] = {}
    for d in res.decisions:
        if d.policy_id != policy_id or not d.attempt_id or d.attempt_id not in att:
            continue
        a = att[d.attempt_id]
        o = outs[d.decision_id]
        bo = o["basketball"]
        m = bo.get("margin")
        kind = None
        if a.state == "no_fill" and a.reason == "offer_above_cap" and a.qty_bought == 0:
            kind = "C"
        elif a.state == "settled" and a.exit_class == "forced_settlement" and a.qty_bought > 0 and a.qty_sold == 0:
            kind = "D"
        elif a.state == "exit_unresolved":
            kind = "E"
        elif a.state == "flat" and a.exit_class == "ordinary" and a.net_micro is not None and a.qty_bought > 0:
            if a.net_micro > 0:
                kind = "B"
            elif a.net_micro < 0 and m is not None and ((a.side == "home" and m >= 6) or (a.side == "away" and m <= -6)):
                kind = "A"
        if kind and (kind not in found or (not found[kind]["scripted"] and d.trigger.get("end_play_id") in (prefer or {}).get(kind, ()))):
            row = _scenario_row(kind, d, a, bo, o.get("hold"))
            row["scripted"] = d.trigger.get("end_play_id") in (prefer or {}).get(kind, ())
            found[kind] = row
    return found


# ---------------------------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------------------------

def _label_origin(path: str) -> None:
    """Add origin "synthetic" to each row of a jsonl file written by replay.write_result."""
    with open(path) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    with open(path, "w") as f:
        for r in rows:
            r["origin"] = ORIGIN
            f.write(json.dumps(r, sort_keys=True) + "\n")


def _policy_block(pid: str, broker, decisions: list) -> dict:
    reconcile_ok = True
    try:
        broker.reconcile()
    except AssertionError:
        reconcile_ok = False
    cash_ok = broker.cash == broker.cfg.capital_micro + sum(e.cash_change for e in broker.ledger)
    units_ok = all(a.qty_open == 0 and a.qty_bought == a.qty_sold + a.qty_settled + a.qty_unresolved
                   for a in broker.attempts)
    by_action: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    for d in decisions:
        if d.policy_id == pid:
            by_action[d.action] = by_action.get(d.action, 0) + 1
            k = f"{d.action}:{d.reason_code}"
            by_reason[k] = by_reason.get(k, 0) + 1
    return {"origin": ORIGIN, "n_decisions": sum(by_action.values()), "decisions_by_action": dict(sorted(by_action.items())),
            "decisions_by_reason": dict(sorted(by_reason.items())), "start_cash_micro": broker.cfg.capital_micro,
            "final_cash_micro": broker.cash, "change_micro": broker.cash - broker.cfg.capital_micro,
            "n_attempts": len([a for a in broker.attempts if a.state != "rejected"]),
            "n_ledger_entries": len(broker.ledger), "reconcile_ok": reconcile_ok, "cash_equals_ledger": cash_ok,
            "all_units_sold_settled_or_unresolved": units_ok, "summary": broker.summary()}


def run_demo(out_dir: str) -> dict:
    """Generate the log, replay it, write all outputs under out_dir and return the report dict."""
    out_dir = os.fspath(out_dir)
    log_path = os.path.join(out_dir, "logs", f"{GAME_ID}.jsonl")
    game = build_game()
    write_log(game, log_path)
    records = read_log(log_path, verify=True)
    pols, ecfg, fee = make_policies()
    res = run_replay(records, pols, ecfg, fee, liquidity_mode="snapshot")
    paths = write_result(res, os.path.join(out_dir, "replay"))
    for k in ("outcomes", "ledger"):
        _label_origin(paths[k])

    red = reduce_possessions(effective_events([r.payload for r in records if r.stream == "pbp"]))
    n_home = sum(1 for p in red.possessions if p.team == "home")
    n_away = sum(1 for p in red.possessions if p.team == "away")
    result = res.state.result
    scen = find_scenarios(res, prefer=scripted_plays(game))
    pass_ex = max((d for d in res.decisions if d.policy_id == "demo_read" and d.reason_code == "read_favors_but_price_moved"),
                  key=lambda d: (abs(d.forecast.get("mean") or 0.0), d.decision_id), default=None)
    report = {
        "origin": ORIGIN, "banner": BANNER, "game_id": GAME_ID,
        "log": {"path": f"logs/{GAME_ID}.jsonl", "sha256": log_digest(log_path), "n_records": len(records),
                "origin": ORIGIN, "hash_chain_verified": True,
                "final_score": {"home": game.final_home, "away": game.final_away}, "winner": result,
                "possessions": {"home": n_home, "away": n_away, "total": len(red.possessions)},
                "score_reconciles": red.reconciles(), "and_ones": game.n_and1, "technical_free_throws": game.n_tech_ft,
                "late_correction": True, "duplicated_message": True,
                "streams": {s: sum(1 for r in records if r.stream == s) for s in sorted({r.stream for r in records})}},
        "policies": {pid: _policy_block(pid, b, res.decisions) for pid, b in res.brokers.items()},
        "scenarios": [scen[k] for k in sorted(scen)],
        "pass_example": None if pass_ex is None else {
            "decision_id": pass_ex.decision_id, "origin": ORIGIN, "reason_code": pass_ex.reason_code,
            "text": pass_ex.reason_text},
        "reconciliation": {"all_policies_ok": all(
            b["reconcile_ok"] and b["cash_equals_ledger"] and b["all_units_sold_settled_or_unresolved"]
            for b in (_policy_block(pid, br, res.decisions) for pid, br in res.brokers.items())),
            "score_reconciles": red.reconciles()},
        "files": {"log": f"logs/{GAME_ID}.jsonl", "decisions": "replay/decisions.jsonl", "outcomes": "replay/outcomes.jsonl",
                  "ledger": "replay/ledger.jsonl", "summary": "replay/summary.json", "report": "demo_report.json"},
        "synthetic_parameters": _PARAM_TABLE,
    }
    with open(os.path.join(out_dir, "demo_report.json"), "w") as f:
        json.dump(report, f, indent=1, sort_keys=True)
        f.write("\n")
    out = dict(report)
    out["out_dir"] = out_dir
    return out


def format_report(rep: dict) -> str:
    lg = rep["log"]
    lines = [BANNER, ""]
    lines.append(f"Game {rep['game_id']} (invented): Home {lg['final_score']['home']}, Away {lg['final_score']['away']}"
                 f", market settled {'YES' if lg['winner'] == 'home' else 'NO'}. {lg['possessions']['total']} possessions "
                 f"(home {lg['possessions']['home']}, away {lg['possessions']['away']}). Score reconciles: {lg['score_reconciles']}.")
    lines.append(f"Log: {lg['n_records']} records, origin {lg['origin']}, sha256 {lg['sha256'][:16]}...")
    for pid, b in rep["policies"].items():
        acts = ", ".join(f"{k} {v}" for k, v in b["decisions_by_action"].items())
        lines.append(f"Policy {pid}: {b['n_decisions']} decisions ({acts}); attempts {b['n_attempts']}; "
                     f"cash ${b['final_cash_micro'] / 1e6:,.2f} ({b['change_micro'] / 1e6:+.2f}); "
                     f"ledger reconciles: {b['reconcile_ok'] and b['cash_equals_ledger'] and b['all_units_sold_settled_or_unresolved']}")
    if rep.get("pass_example"):
        pe = rep["pass_example"]
        lines.append(f"Example PASS ({pe['decision_id']}):")
        lines.extend("    " + t for t in pe["text"])
    lines.append("")
    lines.append("Scenarios found in the engine's own decisions (policy demo_read):")
    for s in rep["scenarios"]:
        if s["scenario"] == "C":
            px = f"cap {s['cap_cents']:.0f}c, no fill"
        else:
            ex = (f"exit {'/'.join(f'{x:.0f}c' for x in s['exit_prices_cents'])}" if s["exit_prices_cents"] else
                  f"settled at {s['settlement_price_cents']:.0f}c" if s["settlement_price_cents"] is not None
                  else "exit unresolved")
            px = f"entry {s['entry_price_cents']:.1f}c {ex}"
        net = (f"net between ${s['net_bounds_dollars'][0]:+.2f} and ${s['net_bounds_dollars'][1]:+.2f}"
               if s["net_dollars"] is None else f"net ${s['net_dollars']:+.2f}")
        w = "n/a" if s["window_margin"] is None else f"{s['window_margin']:+d}"
        lines.append(f"{s['scenario']} {s['title']}: {s['decision_id']} {s['side']} {px} {net} window {w}. {s['what_happened']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m runmon.demo", description="Deterministic synthetic demo (software test only).")
    ap.add_argument("--out", default="out/demo", help="output directory")
    args = ap.parse_args(argv)
    rep = run_demo(args.out)
    print(format_report(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
