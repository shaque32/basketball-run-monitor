"""Live game state and the single feature builder used by replay and forward paper mode.

`GameState.on_record` consumes log records strictly in receipt order. Everything a
model may use is derived here from records already consumed, so a feature can
never see a record whose receipt time is after the cutoff. Outcomes are computed
elsewhere (runmon.outcomes) from the adjudicated feed and are not importable from
this module.

Feature groups (prefix = which model family may use it):
  a_  ordinary game context: score, time, possession, period, fouls/bonus, pre-game prior
  b_  market only: price, spread, quote age, recent quote changes, trading activity
  c_  recent scoring and streaks
  d_  possession structure and shot-type mix (play-by-play proxies only). "xpts" is league points
      per attempt by shot TYPE (two, three, free throw). It is not shot quality: this feed has no
      shot location, defender distance or passing data, so it cannot tell an open look from a
      contested one. "luck" is points scored minus that shot-type expectation.
  e_  viewer taps and tags (human input, always labelled as human)
A value of None means "not available at this time" and is never imputed here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .book import BookLiquidity, PrintLiquidity
from .core import GameMeta, Record, other
from .possession import Possession, Reduction, effective_events, reduce_possessions

REG_PERIOD_S = 720.0
OT_PERIOD_S = 300.0
FEATURE_VERSION = "f2"   # f2: bonus flag excludes offensive fouls, a_pending_margin added

# league-average points per attempt by shot type, used only to split points into a shot-type-mix
# part and a residual ("luck"). The residual also contains everything a shot-type model cannot see
# (how open the shot was, who took it).
# They are overwritten by values fitted on training data (see runmon.models.train).
DEFAULT_SHOT_VALUES = {"fg2": 1.09, "fg3": 1.08, "ft": 0.78}


def seconds_remaining(period: int, clock_s: float | None) -> float | None:
    if clock_s is None:
        return None
    if period <= 4:
        return (4 - period) * REG_PERIOD_S + clock_s
    return clock_s


@dataclass
class Trigger:
    """A newly confirmed possession end: the automatic decision instant."""
    possession: Possession
    idx: int
    n_new: int
    record_n: int
    recv_ns: int


@dataclass
class TapState:
    tap_id: str
    recv_ns: int
    direction: str
    kind: str
    session_id: str | None
    blinded: bool
    confidence: int | None = None
    reasons: list[str] = field(default_factory=list)
    tag_recv_ns: int | None = None


class GameState:
    def __init__(self, liquidity_mode: str = "snapshot", max_book_age_ns: int = 10_000_000_000,
                 inbound_ns: int = 0, print_window_ns: int = 3_000_000_000,
                 shot_values: dict | None = None, print_match: str = "first_after"):
        self.meta: GameMeta | None = None
        self.mode = liquidity_mode
        self.tape = PrintLiquidity(window_ns=print_window_ns, match=print_match)   # "two_sided" = stress only
        self.liq = self.tape if liquidity_mode == "prints" else BookLiquidity(
            "sequenced" if liquidity_mode == "sequenced" else "snapshot", max_book_age_ns, inbound_ns)
        self.pbp_payloads: list[dict] = []
        self.pbp_recv: dict[str, int] = {}          # play_id -> first receipt time
        self.events: list[dict] = []
        self.red: Reduction = Reduction([])
        self._emitted: set[str] = set()
        self.last_pbp_recv_ns: int | None = None
        self.last_market_recv_ns: int | None = None
        self.market_status = "active"
        self.result: str | None = None              # "home" | "away" once the market settles
        self.settled_ns: int | None = None
        self.taps: list[TapState] = []
        self.sessions: dict[str, dict] = {}
        self.n_records = 0
        self.last_recv_ns: int | None = None
        self.origin: str | None = None
        self.shot_values = dict(shot_values or DEFAULT_SHOT_VALUES)
        self.pbp_revisions = 0
        self.pbp_lag_ns: list[int] = []             # receipt minus source wall clock, when known

    # ------------------------------------------------------------------
    def on_record(self, rec: Record) -> Trigger | None:
        self.n_records += 1
        self.last_recv_ns = rec.recv_ns
        if self.origin is None:
            self.origin = rec.origin
        elif rec.origin != self.origin:
            self.origin = "mixed"
        s = rec.stream
        if s == "meta":
            self.meta = GameMeta.from_payload(rec.payload)
            return None
        if s == "pbp":
            return self._on_pbp(rec)
        if s in ("book", "gap"):
            if s == "book" and rec.payload.get("ticker") not in (None, self.meta.primary_ticker if self.meta else None):
                return None     # the away team's equivalent market is recorded but not traded
            self.last_market_recv_ns = rec.recv_ns
            if isinstance(self.liq, BookLiquidity):
                self.liq.on_record(rec)
            return None
        if s == "trade":
            if rec.payload.get("ticker") not in (None, self.meta.primary_ticker if self.meta else None):
                return None
            self.last_market_recv_ns = rec.recv_ns
            self.tape.on_record(rec)
            return None
        if s == "status":
            if rec.payload.get("ticker") not in (None, self.meta.primary_ticker if self.meta else None):
                return None
            self.market_status = rec.payload.get("status", "active")
            if isinstance(self.liq, BookLiquidity):
                self.liq.on_record(rec)
            res = rec.payload.get("result")
            if res in ("yes", "no") and self.result is None:
                self.result = "home" if res == "yes" else "away"
                self.settled_ns = rec.src_ts_ns or rec.recv_ns
            return None
        if s == "tap":
            p = rec.payload
            self.taps.append(TapState(p["tap_id"], rec.recv_ns, p.get("direction", "none"), p.get("kind", "spontaneous"),
                                      p.get("session_id"), bool(p.get("blinded"))))
            return None
        if s == "tag":
            p = rec.payload
            for t in self.taps:
                if t.tap_id == p.get("tap_id"):
                    # a tag is a later addition with its own availability time; the tap itself is never altered
                    t.confidence = p.get("confidence")
                    t.reasons = list(p.get("reasons") or [])
                    t.tag_recv_ns = rec.recv_ns
            return None
        if s == "session":
            p = rec.payload
            self.sessions.setdefault(p.get("session_id", "?"), {}).update(p)
            return None
        return None

    def _on_pbp(self, rec: Record) -> Trigger | None:
        p = rec.payload
        self.last_pbp_recv_ns = rec.recv_ns
        if p["play_id"] in self.pbp_recv:
            self.pbp_revisions += 1
        else:
            self.pbp_recv[p["play_id"]] = rec.recv_ns
            if rec.src_ts_ns is not None:
                self.pbp_lag_ns.append(rec.recv_ns - rec.src_ts_ns)
        self.pbp_payloads.append(p)
        self.events = effective_events(self.pbp_payloads)
        self.red = reduce_possessions(self.events)
        new = [q for q in self.red.possessions if q.status == "confirmed" and q.end_play_id
               and q.end_play_id not in self._emitted]
        if not new:
            return None
        for q in new:
            self._emitted.add(q.end_play_id)  # type: ignore[arg-type]
        last = new[-1]
        return Trigger(last, last.idx, len(new), rec.n, rec.recv_ns)

    # ------------------------------------------------------------------
    def score(self) -> tuple[int, int]:
        if not self.events:
            return 0, 0
        e = max(self.events, key=lambda x: (x["period"], x["seq"]))
        return e["home_pts"], e["away_pts"]

    def last_event(self) -> dict | None:
        return self.events[-1] if self.events else None

    def features(self, at_ns: int) -> dict:
        """Feature snapshot from everything consumed so far. `at_ns` is the feature cutoff."""
        f: dict = {"feature_version": FEATURE_VERSION}
        meta = self.meta
        conf = self.red.confirmed()
        le = self.last_event()
        hs, as_ = self.score()
        period = le["period"] if le else None
        clock = le.get("clock_s") if le else None
        # ---- a_: ordinary context ----
        f["a_n_poss"] = len(conf)
        f["a_period"] = period
        f["a_clock_s"] = clock
        f["a_sec_rem"] = seconds_remaining(period, clock) if period else None
        f["a_margin"] = hs - as_
        f["a_total"] = hs + as_
        cur = self.red.possessions[-1] if self.red.possessions else None
        nxt = None
        if cur is not None:
            if cur.status == "confirmed":
                nxt = other(cur.team) if cur.end_reason != "period_end" else None
            elif cur.status == "provisional":
                nxt = other(cur.team)
            else:
                nxt = cur.team
        f["a_next_off_home"] = None if nxt is None else (1.0 if nxt == "home" else 0.0)
        # Home-minus-away points already scored in possessions that are not confirmed yet. They are on
        # the scoreboard (a_margin) AND inside the next-eight-possession label, because a made basket is
        # often confirmed by the opponent's own made shot. Not in any experiment-001 model feature set.
        f["a_pending_margin"] = float(sum(p.margin for p in self.red.possessions if p.status != "confirmed"))
        fh = fa = 0
        if period:
            for e in self.events:
                if e["period"] == period and e["etype"] in ("foul_shooting", "foul_personal", "foul_flagrant", "foul_offensive"):
                    if e.get("team") == "home":
                        fh += 1
                    elif e.get("team") == "away":
                        fa += 1
        f["a_fouls_home"] = fh
        f["a_fouls_away"] = fa
        # Bonus: the next common foul sends the other team to the line once a team has four team fouls
        # in the period. Offensive fouls are not team fouls. (Last-two-minutes rule not modelled.)
        oh = sum(1 for e in self.events if period and e["period"] == period and e["etype"] == "foul_offensive"
                 and e.get("team") == "home")
        oa = sum(1 for e in self.events if period and e["period"] == period and e["etype"] == "foul_offensive"
                 and e.get("team") == "away")
        f["a_home_in_bonus"] = 1.0 if fa - oa >= 4 else 0.0
        f["a_away_in_bonus"] = 1.0 if fh - oh >= 4 else 0.0
        pri = (meta.mapping.get("priors") if meta else None) or {}
        f["a_pre_home_prob"] = pri.get("pre_home_prob")
        f["a_home_net"] = pri.get("home_net")
        f["a_away_net"] = pri.get("away_net")
        pp = pri.get("pre_home_prob")
        f["a_pre_logit"] = math.log(pp / (1.0 - pp)) if (pp is not None and 0.0 < pp < 1.0) else None
        f["a_abs_margin"] = abs(hs - as_)
        f["a_timeouts_home"] = None        # not in the feed
        f["a_timeouts_away"] = None
        f["a_lineup_home"] = None          # lineup strength: not available in real time from this feed
        f["a_lineup_away"] = None
        # ---- c_: recent scoring and streaks ----
        for k in (4, 8, 12):
            w = conf[-k:]
            f[f"c_margin_last{k}"] = float(sum(p.margin for p in w)) if len(w) == k else None
        run_team, run_pts = None, 0
        for p in reversed(conf):
            if p.pts_home == 0 and p.pts_away == 0:
                continue
            t = "home" if p.pts_home > p.pts_away else "away"
            if run_team is None:
                run_team = t
            if t != run_team or (p.pts_home > 0 and p.pts_away > 0):
                break
            run_pts += p.pts_home + p.pts_away
        f["c_run_home"] = float(run_pts if run_team == "home" else -run_pts if run_team == "away" else 0)
        # ---- d_: possession structure, shot-type mix vs residual "luck" (last 10 possessions per team) ----
        sv = self.shot_values
        for side in ("home", "away"):
            w = [p for p in conf if p.team == side][-10:]
            n = len(w)
            if n < 5:
                for nm in ("xpts", "luck", "tov", "orb", "fta", "fg3a_rate", "live_tov"):
                    f[f"d_{nm}_{side}"] = None
                continue
            fg2a = sum(p.fg2a for p in w)
            fg3a = sum(p.fg3a for p in w)
            fta = sum(p.fta for p in w)
            pts = sum(p.pts_off for p in w)
            xpts = fg2a * sv["fg2"] + fg3a * sv["fg3"] + fta * sv["ft"]
            f[f"d_xpts_{side}"] = xpts / n
            f[f"d_luck_{side}"] = (pts - xpts) / n
            f[f"d_tov_{side}"] = sum(p.tov for p in w) / n
            f[f"d_live_tov_{side}"] = sum(p.live_tov for p in w) / n
            f[f"d_orb_{side}"] = sum(p.orb for p in w) / n
            f[f"d_fta_{side}"] = fta / n
            f[f"d_fg3a_rate_{side}"] = fg3a / max(1, fg2a + fg3a)
        if f.get("d_xpts_home") is not None and f.get("d_xpts_away") is not None:
            f["d_xpts_diff"] = f["d_xpts_home"] - f["d_xpts_away"]
            f["d_luck_diff"] = f["d_luck_home"] - f["d_luck_away"]
            f["d_tov_diff"] = f["d_tov_home"] - f["d_tov_away"]
        else:
            f["d_xpts_diff"] = f["d_luck_diff"] = f["d_tov_diff"] = None
        # ---- b_: market only ----
        q = self.liq.quote("home", at_ns)
        f["b_valid"] = 1.0 if q.valid else 0.0
        f["b_bid"] = q.bid
        f["b_ask"] = q.ask
        f["b_mid"] = q.mid
        f["b_spread"] = (q.ask - q.bid) if (q.bid is not None and q.ask is not None) else None
        f["b_age_s"] = q.age_ns / 1e9 if q.age_ns is not None else None
        f["b_bid_size"] = q.bid_size if q.tier == "book" else None
        f["b_ask_size"] = q.ask_size if q.tier == "book" else None
        for lb in (10, 30, 60, 120):
            q0 = self.liq.quote("home", at_ns - lb * 1_000_000_000)
            f[f"b_dmid_{lb}"] = (q.mid - q0.mid) if (q.mid is not None and q0.mid is not None) else None
        n_yes, n_no, v_yes, v_no = self._tape_activity(at_ns, 30_000_000_000)
        has_tape = bool(self.tape.t["yes"] or self.tape.t["no"])
        f["b_trades_30"] = float(n_yes + n_no) if has_tape else None
        f["b_signed_vol_30"] = float(v_yes - v_no) / 100.0 if has_tape else None
        # ---- e_: viewer (human) ----
        f["e_tap_dir"] = None
        f["e_tap_age_s"] = None
        f["e_tap_conf"] = None
        for t in reversed(self.taps):
            if t.direction in ("home", "away") and t.recv_ns <= at_ns:
                f["e_tap_dir"] = 1.0 if t.direction == "home" else -1.0
                f["e_tap_age_s"] = (at_ns - t.recv_ns) / 1e9
                if t.tag_recv_ns is not None and t.tag_recv_ns <= at_ns:
                    f["e_tap_conf"] = t.confidence
                break
        # ---- data quality ----
        f["q_pbp_age_s"] = (at_ns - self.last_pbp_recv_ns) / 1e9 if self.last_pbp_recv_ns else None
        f["q_market_age_s"] = (at_ns - self.last_market_recv_ns) / 1e9 if self.last_market_recv_ns else None
        f["q_reconciles"] = 1.0 if self.red.reconciles() else 0.0
        f["q_revisions"] = self.pbp_revisions
        return f

    def _tape_activity(self, at_ns: int, lookback_ns: int) -> tuple[int, int, int, int]:
        import bisect

        out = []
        for k in ("yes", "no"):
            ts = self.tape.t[k]
            i0 = bisect.bisect_left(ts, at_ns - lookback_ns)
            i1 = bisect.bisect_right(ts, at_ns)
            out.append((i1 - i0, sum(self.tape.q[k][i0:i1])))
        return out[0][0], out[1][0], out[0][1], out[1][1]
