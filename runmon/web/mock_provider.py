"""In-memory provider with one SYNTHETIC game, for exercising every page and the server tests.

Everything here is made up. It is a software test only and never evidence of anything.

Hiding rule: with a cursor ``upto_n`` nothing whose record index is greater is returned unless
``reveal`` is true, and a decision outcome is returned only when its horizon closed at or before the
cursor (or ``reveal``).  Without ``upto_n`` the cursor is the "live" record, which advances with the
provider clock (one record every ``step_s`` seconds), so the game plays out in real time.

Errors: ``LookupError`` means "not found" (HTTP 404), ``ValueError`` means "bad input" (HTTP 400).
"""
from __future__ import annotations

import bisect
import copy
import math
import random
import threading
import time
from statistics import NormalDist

_N = NormalDist()
DIRECTIONS = ("home", "away", "none", "skipped")
KINDS = ("spontaneous", "prompted")
MODES = ("test", "practice")
SHOWN = {"test": [], "practice": ["score", "clock", "last_play"]}
GAME_ID = "SYNTH-DEMO-0001"
LOT_CENTI = 500
BUFFER_MICRO = 150_000
HORIZON_RECORDS = 24
PROMPT_WINDOW_S = 30.0       # a prompt unanswered this long after it was due is treated as missed


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


class MockProvider:
    def __init__(self, seed: int = 7, n_records: int = 300, step_s: float = 2.0, live_start: int = 40,
                 prompt_mean_s: float = 90.0, prompt_min_gap_s: float = 20.0, clock=time.time):
        self.seed, self.n_records, self.step_s = seed, n_records, step_s
        self.prompt_mean_s, self.prompt_min_gap_s = prompt_mean_s, prompt_min_gap_s
        self._clock = clock
        self._lock = threading.RLock()
        self.sessions: dict[str, dict] = {}
        self.taps: list[dict] = []
        self.tags: list[dict] = []
        self.prompts_shown: list[dict] = []
        self.syncs: list[dict] = []
        self._last_recv_ns = 0
        self._n_sessions = 0
        self.home = {"code": "HOM", "name": "Home Hawks"}
        self.away = {"code": "AWY", "name": "Away Bears"}
        self.title = "SYNTHETIC: Home Hawks vs Away Bears (software test only)"
        self._build(live_start)

    # ------------------------------------------------------------------ generation
    def _build(self, live_start: int) -> None:
        rng = random.Random(self.seed)
        n_total = self.n_records
        rel, t = [], 0
        for _ in range(n_total):
            rel.append(t)
            t += int(self.step_s * 1e9 * rng.uniform(0.7, 1.3))
        live_start = _clamp(live_start, 0, n_total - 1)
        self.origin_ns = int(self._clock() * 1e9) - rel[live_start]
        self.recv = [self.origin_ns + r for r in rel]
        recs: list[dict] = []
        home = away = 0
        cyc = 0
        noise = 0.0
        last_q = {"bid": 5000, "ask": 5300, "bid_size": 1200, "ask_size": 900, "valid": True, "reason": ""}
        plays: list[dict] = []
        game_sec = 2880.0 / 128
        while len(recs) < n_total:
            gsec = cyc * game_sec
            period = min(4, 1 + int(gsec // 720))
            clock_s = max(0.0, 720 - (gsec - (period - 1) * 720))
            team = "home" if (cyc % 2 == 0) == (rng.random() < 0.8) else "away"
            scored = rng.random() < 0.55
            pts = rng.choices([2, 3, 1], [0.6, 0.25, 0.15])[0] if scored else 0
            if team == "home":
                home += pts
            else:
                away += pts
            kind = {2: "makes a 2-pt shot", 3: "makes a 3-pt shot", 1: "makes a free throw", 0: rng.choice(
                ["misses a jumper", "turnover", "misses a 3-pt shot", "defensive rebound"])}[pts]
            n = len(recs)
            play = {"kind": "play", "n": n, "recv_ns": self.recv[n], "period": period, "clock_s": round(clock_s),
                    "desc": f"{(self.home if team == 'home' else self.away)['code']} {kind}",
                    "play_id": f"p{cyc:04d}", "home_pts": home, "away_pts": away, "team": team, "scored": pts}
            recs.append(play)
            plays.append(play)
            if len(recs) < n_total:
                t_rem = max(1.0, 2880.0 - gsec)
                p = _N.cdf((home - away) / (13.0 * math.sqrt(t_rem / 2880.0)))
                noise = 0.7 * noise + rng.gauss(0, 0.012)
                mid = _clamp(10000 * (p + noise), 400, 9600)
                half = rng.uniform(120, 260)
                valid = rng.random() > 0.04
                last_q = {"bid": int(mid - half), "ask": int(mid + half), "bid_size": rng.randrange(300, 2500, 50),
                          "ask_size": rng.randrange(300, 2500, 50), "valid": valid, "reason": "" if valid else "stale_book"}
                n = len(recs)
                recs.append({"kind": "quote", "n": n, "recv_ns": self.recv[n], **last_q})
            if cyc % 3 == 2 and len(recs) < n_total:
                n = len(recs)
                recs.append({"kind": "decision", "n": n, "recv_ns": self.recv[n],
                             "decision": self._make_decision(rng, n, plays, last_q, period, clock_s, home - away)})
            cyc += 1
        self.records = recs
        self.quote_ns = [r["recv_ns"] for r in recs if r["kind"] == "quote"]
        self.quote_recs = [r for r in recs if r["kind"] == "quote"]
        self.decisions = [r for r in recs if r["kind"] == "decision"]
        self.by_decision_id = {r["decision"]["decision_id"]: r for r in self.decisions}
        # final score after each record (for outcomes)
        self._margin_at = []
        m = 0
        for r in recs:
            if r["kind"] == "play":
                m = r["home_pts"] - r["away_pts"]
            self._margin_at.append(m)
        self._finish_outcomes()

    def _quote_at(self, n: int) -> dict:
        i = bisect.bisect_right([q["n"] for q in self.quote_recs], n) - 1 if hasattr(self, "quote_recs") else -1
        return self.quote_recs[i] if i >= 0 else {"bid": None, "ask": None, "bid_size": 0, "ask_size": 0,
                                                  "valid": False, "reason": "no_quote_yet"}

    def _make_decision(self, rng, n, plays, q, period, clock_s, margin):
        recent = plays[-6:]
        run = sum((p["scored"] if p["team"] == "home" else -p["scored"]) for p in recent)
        mean = 0.6 * run + rng.gauss(0, 2.5)
        sd = 6.0
        lo, hi = mean - 1.28 * sd, mean + 1.28 * sd
        fc = {"status": "ok", "model_id": "synthetic-mock", "mean": round(mean, 2), "sd": sd, "lo": round(lo, 2),
              "hi": round(hi, 2), "p_home6": 1 - _N.cdf((6 - mean) / sd), "p_away6": _N.cdf((-6 - mean) / sd),
              "base_p_home6": 1 - _N.cdf(6 / sd), "base_p_away6": _N.cdf(-6 / sd), "base_mean": 0.0, "why": ""}
        quotes = {}
        if q["bid"] is None:
            quotes = {s: {"bid": None, "ask": None, "bid_size": 0, "ask_size": 0, "age_ns": None, "valid": False,
                          "reason": "no_quote_yet", "tier": "book"} for s in ("home", "away")}
        else:
            quotes["home"] = {"bid": q["bid"], "ask": q["ask"], "bid_size": q["bid_size"], "ask_size": q["ask_size"],
                              "age_ns": 0, "valid": q["valid"], "reason": q["reason"], "tier": "book"}
            quotes["away"] = {"bid": 10000 - q["ask"], "ask": 10000 - q["bid"], "bid_size": q["ask_size"],
                              "ask_size": q["bid_size"], "age_ns": 0, "valid": q["valid"], "reason": q["reason"],
                              "tier": "book"}
        contracts = LOT_CENTI / 100
        values = {}
        for side, sgn in (("home", 1), ("away", -1)):
            qq = quotes[side]
            if not q["valid"] or qq["ask"] is None:
                values[side] = {"side": side, "status": "insufficient_data", "net_micro": None, "entry_pips": None,
                                "exp_exit_pips": None, "fees_micro": None, "breakeven_entry_pips": None,
                                "detail": {}, "why": "no usable two-sided price"}
                continue
            edge = sgn * mean * 320.0
            pm = qq["ask"] / 10000
            fees_pips = 2 * 0.0175 * 4 * pm * (1 - pm) * 10000 * 0.5
            exit_ = qq["bid"] + edge
            net_pips = exit_ - qq["ask"] - fees_pips
            values[side] = {"side": side, "status": "ok", "net_micro": int(net_pips * 100 * contracts),
                            "entry_pips": qq["ask"], "exp_exit_pips": round(exit_, 1),
                            "fees_micro": int(fees_pips * 100 * contracts),
                            "breakeven_entry_pips": round(qq["ask"] + net_pips, 1), "detail": {"edge_pips": round(edge, 1)},
                            "why": ""}
        ok = [v for v in values.values() if v["status"] == "ok"]
        best = max(ok, key=lambda v: v["net_micro"]) if ok else None
        qlabel = f"Q{period}"
        cl = f"{int(clock_s // 60)}:{int(clock_s % 60):02d}"
        sc = "Tied" if margin == 0 else (f"Home up {margin}" if margin > 0 else f"Home down {-margin}")
        text: list[str] = []
        action, side, code, cap = "PASS", None, "", None

        def cents(p):
            return "n/a" if p is None else f"{p / 100:.0f}c"
        if best is None:
            action, code = "ABSTAIN", "no_value_estimate"
            text.append("Insufficient data: no two-sided price to value a trade.")
        else:
            qs = quotes[best["side"]]
            if qs["ask"] - qs["bid"] > 520:
                code = "spread_too_wide"
                text.append(f"No entry: bid {cents(qs['bid'])} / offer {cents(qs['ask'])} is too wide.")
            elif best["net_micro"] <= BUFFER_MICRO:
                code = "edge_below_buffer"
                text.append(f"Best side is {best['side'].capitalize()} at {cents(qs['ask'])}; expected net "
                            f"${best['net_micro'] / 1e6:+.2f} per lot does not clear the buffer. "
                            f"Break-even entry {cents(best['breakeven_entry_pips'])}.")
            else:
                action, side, code = "ENTER", best["side"], "edge_above_buffer"
                cap = (qs["ask"] // 100) * 100
                text.append(f"Offer {cents(qs['ask'])}. Break-even entry {cents(best['breakeven_entry_pips'])}. "
                            f"Expected net ${best['net_micro'] / 1e6:+.2f} per {int(contracts)} contracts after fees. "
                            f"Buy {side.capitalize()} with a cap of {cents(cap)}.")
        fav = "Home" if mean >= 0 else "Away"
        text.insert(0, f"{fav} has a projected {abs(mean):.1f}-point edge over the next eight possessions "
                       f"(80% range {lo:+.1f} to {hi:+.1f}). Chance Home gains six or more: {fc['p_home6']:.0%} "
                       f"versus {fc['base_p_home6']:.0%} baseline. Chance Away gains six or more: {fc['p_away6']:.0%} "
                       f"versus {fc['base_p_away6']:.0%} baseline.")
        act = action if action != "ENTER" else f"BUY {side.upper()}"
        text.insert(0, f"{qlabel} · {cl} · {sc} · {act}")
        evidence = [{"idx": p["n"], "team": p["team"], "period": p["period"], "end_play_id": p["play_id"],
                     "end_reason": p["desc"], "pts_home": p["scored"] if p["team"] == "home" else 0,
                     "pts_away": p["scored"] if p["team"] == "away" else 0, "source": "play_by_play"}
                    for p in plays[-6:]]
        recv = self.recv[n]
        return {
            "decision_id": f"{GAME_ID}:{n}:mock", "game_id": GAME_ID, "market_ticker": "SYNTH-HOME-YES",
            "policy_id": "mock-policy", "trigger": {"kind": "possession_end", "flags": []},
            "watermarks": {"record_n": n, "recv_ns": recv, "last_pbp_recv_ns": plays[-1]["recv_ns"],
                           "last_market_recv_ns": recv - 1, "n_plays": len(plays), "n_confirmed_possessions": len(plays)},
            "versions": {"code": "mock", "features": "mock-1", "forecaster": "synthetic-mock", "value_model": "synthetic-mock",
                         "config_hash": "0000000000000000"},
            "feature_cutoff_ns": recv, "decision_ns": recv + 250_000_000,
            "features": {"a_period": period, "a_clock_s": clock_s, "a_margin": margin, "recent_run_6": run},
            "quality": {"pbp_age_s": round((recv - plays[-1]["recv_ns"]) / 1e9, 2), "market_age_s": 0.0,
                        "score_reconciles": True, "pbp_revisions": 0, "market_status": "active",
                        "quote_valid": {s: quotes[s]["valid"] for s in quotes},
                        "quote_reason": {s: quotes[s]["reason"] for s in quotes}, "possession_flags": []},
            "forecast": fc, "values": values, "quotes": quotes, "lot_centi": LOT_CENTI, "cap_pips": cap,
            "action": action, "side": side, "reason_code": code, "reason_text": text, "evidence": evidence,
            "attempt_id": f"att-{n}" if action == "ENTER" else None, "origin": "synthetic", "tier": "book",
        }

    def _finish_outcomes(self) -> None:
        last = self.n_records - 1
        for r in self.decisions:
            d, n = r["decision"], r["n"]
            close_n = min(n + HORIZON_RECORDS, last)
            plays_after = [x for x in self.records[n + 1:] if x["kind"] == "play"][:8]
            m0 = self._margin_at[n]
            m8 = (plays_after[-1]["home_pts"] - plays_after[-1]["away_pts"]) if plays_after else m0
            r["close_n"], r["close_ns"] = close_n, self.recv[close_n]
            out = {"horizon_close_n": close_n, "horizon_close_ns": self.recv[close_n],
                   "eight_possession_margin_change": m8 - m0, "attempt": None, "entry_fills": [], "exit_fills": [],
                   "fees_micro": 0, "net_micro": 0}
            if d["action"] == "ENTER":
                side = d["side"]
                v = d["values"][side]
                qx = self._quote_at(close_n)
                bid_h = qx["bid"] if qx["bid"] is not None else 5000
                ask_h = qx["ask"] if qx["ask"] is not None else 5000
                exit_px = bid_h if side == "home" else 10000 - ask_h
                entry_px = d["quotes"][side]["ask"]
                qty = LOT_CENTI
                gross = int((exit_px - entry_px) * 100 * qty / 100)
                net = gross - v["fees_micro"]
                r["entry_ns"] = d["decision_ns"] + 1_500_000_000
                out.update(attempt={"attempt_id": d["attempt_id"], "decision_id": d["decision_id"], "game_id": GAME_ID,
                                    "side": side, "cap_pips": d["cap_pips"], "lot_centi": LOT_CENTI, "state": "flat",
                                    "tier": "book", "fill_ns": r["entry_ns"], "exit_done_ns": r["close_ns"],
                                    "exit_class": "ordinary", "qty_bought": qty, "qty_sold": qty, "qty_open": 0},
                           entry_fills=[[entry_px, qty, r["entry_ns"]]], exit_fills=[[exit_px, qty, r["close_ns"]]],
                           fees_micro=v["fees_micro"], net_micro=net)
            r["outcome"] = out

    # ------------------------------------------------------------------ time and cursor
    def _now_ns(self) -> int:
        return int(self._clock() * 1e9)

    def _stamp(self) -> int:
        with self._lock:
            ns = max(self._now_ns(), self._last_recv_ns + 1)
            self._last_recv_ns = ns
            return ns

    def _live_cursor(self) -> int:
        return max(0, min(self.n_records - 1, bisect.bisect_right(self.recv, self._now_ns()) - 1))

    def _cursor(self, upto_n) -> int:
        live = self._live_cursor()
        if upto_n is None:
            return live
        return _clamp(int(upto_n), 0, self.n_records - 1)

    def _check_game(self, game_id) -> None:
        if game_id != GAME_ID:
            raise LookupError(f"unknown game_id {game_id!r}")

    def _active_session(self):
        act = [s for s in self.sessions.values() if s["active"]]
        return act[-1] if act else None

    def blinded(self) -> bool:
        with self._lock:
            s = self._active_session()
            return bool(s and s["blinded"])

    def test_mode(self) -> bool:
        with self._lock:
            return any(s["active"] and s["mode"] == "test" for s in self.sessions.values())

    # ------------------------------------------------------------------ provider API
    def games(self) -> list[dict]:
        return [{"game_id": GAME_ID, "title": self.title, "origin": "synthetic", "tier": "book", "status": "live-replay",
                 "n_records": self.n_records}]

    def prompt_schedule(self, session_id: str) -> list[float]:
        """Offsets in seconds from session start (test/inspection helper; never exposed over HTTP)."""
        return list(self.sessions[session_id]["schedule"])

    def state(self, game_id, upto_n=None, reveal=False) -> dict:
        self._check_game(game_id)
        with self._lock:
            c = self._cursor(upto_n)
            cur_ns = self.recv[c]
            live = upto_n is None
            ref_ns = max(self._now_ns(), cur_ns) if live else cur_ns
            blinded = self.blinded()
            last_play = next((r for r in reversed(self.records[:c + 1]) if r["kind"] == "play"), None)
            qrec = self._quote_at(c)
            qrec_real = qrec if qrec.get("n") is not None else None
            dec = None
            for r in reversed(self.decisions):
                if r["n"] <= c:
                    dec = r
                    break
            score = {"home": last_play["home_pts"] if last_play else 0, "away": last_play["away_pts"] if last_play else 0}
            state = {
                "game_id": GAME_ID, "title": self.title, "home": dict(self.home), "away": dict(self.away),
                "origin": "synthetic", "tier": "book", "cursor_n": c, "cursor_ns": cur_ns, "n_records": self.n_records,
                "score": score, "period": last_play["period"] if last_play else 1,
                "clock_s": last_play["clock_s"] if last_play else 720,
                "last_play": ({"desc": last_play["desc"], "play_id": last_play["play_id"], "recv_ns": last_play["recv_ns"]}
                              if last_play else None),
                "feed": {"pbp_age_s": round((ref_ns - last_play["recv_ns"]) / 1e9, 2) if last_play else None,
                         "market_age_s": round((ref_ns - qrec_real["recv_ns"]) / 1e9, 2) if qrec_real else None,
                         "market_status": "active"},
                "quotes": None, "decision": None, "position": None, "blinded": blinded,
                "taps": [self._tap_public(t) for t in self.taps if t["n"] <= c],
            }
            if not blinded:
                if qrec_real:
                    state["quotes"] = {
                        "home": {k: qrec_real[k] for k in ("bid", "ask", "bid_size", "ask_size", "valid", "reason")},
                        "away": {"bid": 10000 - qrec_real["ask"], "ask": 10000 - qrec_real["bid"],
                                 "bid_size": qrec_real["ask_size"], "ask_size": qrec_real["bid_size"],
                                 "valid": qrec_real["valid"], "reason": qrec_real["reason"]}}
                if dec:
                    state["decision"] = self._decision_with_taps(dec)
                    for r in self.decisions:
                        if r["decision"]["action"] == "ENTER" and r["n"] <= c and r["entry_ns"] <= cur_ns < r["close_ns"]:
                            side = r["decision"]["side"]
                            mark = None
                            if qrec_real:
                                mark = qrec_real["bid"] if side == "home" else 10000 - qrec_real["ask"]
                            state["position"] = {"side": side, "qty_centi": LOT_CENTI,
                                                 "entry_pips": r["decision"]["quotes"][side]["ask"],
                                                 "attempt_id": r["decision"]["attempt_id"], "opened_ns": r["entry_ns"],
                                                 "mark_bid_pips": mark, "paper": True}
            if self.test_mode():
                from .providers import hide_game_state
                state = hide_game_state(state)
            return state

    def _tap_public(self, t: dict) -> dict:
        out = {k: t[k] for k in ("tap_id", "n", "recv_ns", "direction", "kind", "prompt_id", "session_id", "blinded",
                                 "displayed")}
        out["tags"] = [dict(g) for g in self.tags if g["tap_id"] == t["tap_id"]]
        return out

    def _decision_with_taps(self, rec: dict) -> dict:
        d = copy.deepcopy(rec["decision"])
        n = rec["n"]
        for t in self.taps:
            if t["n"] < n and t["direction"] in ("home", "away"):
                age = (rec["recv_ns"] - t["recv_ns"]) / 1e9
                if 0 <= age <= 120:
                    d["evidence"].append({"source": "human tag", "tap_id": t["tap_id"], "direction": t["direction"],
                                          "kind": t["kind"], "age_s": round(age, 1), "recv_ns": t["recv_ns"]})
                    d["reason_text"].append(f"Human tag: viewer called {t['direction'].capitalize()} {age:.0f}s ago.")
        return d

    def timeline(self, game_id, upto_n=None, reveal=False) -> dict:
        self._check_game(game_id)
        with self._lock:
            c = self._cursor(upto_n)
            cur_ns = self.recv[c]

            def vis(n):
                return reveal or n <= c
            plays, quotes, decisions, arrivals = [], [], [], []
            prev = (0, 0)
            for r in self.records:
                if r["kind"] == "play" and vis(r["n"]):
                    plays.append({k: r[k] for k in ("n", "recv_ns", "period", "clock_s", "desc", "home_pts", "away_pts", "team")})
                elif r["kind"] == "quote" and vis(r["n"]):
                    quotes.append({"recv_ns": r["recv_ns"], "bid": r["bid"], "ask": r["ask"]})
                elif r["kind"] == "decision" and vis(r["n"]):
                    d = r["decision"]
                    decisions.append({"n": r["n"], "decision_id": d["decision_id"], "recv_ns": r["recv_ns"],
                                      "action": d["action"], "side": d["side"], "reason_code": d["reason_code"],
                                      "headline": d["reason_text"][0]})
            for r in self.decisions:
                if r["decision"]["action"] != "ENTER":
                    continue
                d = r["decision"]
                if vis(r["n"]) and (reveal or r["entry_ns"] <= cur_ns):
                    arrivals.append({"t_ns": r["entry_ns"], "kind": "entry", "attempt_id": d["attempt_id"], "status": "filled"})
                if vis(r["n"]) and (reveal or r["close_ns"] <= cur_ns):
                    arrivals.append({"t_ns": r["close_ns"], "kind": "exit", "attempt_id": d["attempt_id"], "status": "flat"})
            taps = [{"n": t["n"], "tap_id": t["tap_id"], "recv_ns": t["recv_ns"], "direction": t["direction"],
                     "kind": t["kind"]} for t in self.taps if vis(t["n"])]
            tl = {"plays": plays, "quotes": quotes, "decisions": decisions, "taps": taps, "arrivals": arrivals,
                  "n_records": self.n_records, "hidden_after_n": None if reveal else c}
            if self.blinded():
                tl["quotes"], tl["decisions"], tl["arrivals"] = [], [], []
            if self.test_mode():
                from .providers import hide_game_timeline
                tl = hide_game_timeline(tl)
            return tl

    def decision(self, game_id, decision_id, upto_n=None, reveal=False) -> dict:
        self._check_game(game_id)
        if self.blinded() or self.test_mode():
            raise ValueError("blinded or test-mode session: decisions are hidden")
        with self._lock:
            c = self._cursor(upto_n)
            rec = self.by_decision_id.get(decision_id)
            if rec is None or (not reveal and rec["n"] > c):
                raise LookupError(f"unknown decision_id {decision_id!r}")
            out = {"decision": self._decision_with_taps(rec), "outcome": None, "outcome_hidden_reason": "horizon_open"}
            if reveal or rec["close_n"] <= c:
                out["outcome"] = copy.deepcopy(rec["outcome"])
                out["outcome_hidden_reason"] = None
            return out

    def session(self, body: dict) -> dict:
        with self._lock:
            action = body.get("action")
            if action == "start":
                self._check_game(body.get("game_id"))
                mode = body.get("mode") or "test"
                if mode not in MODES:
                    raise ValueError("mode must be test or practice")
                self._n_sessions += 1
                sid = f"sess-{self._n_sessions:04d}"
                rng = random.Random(f"{self.seed}:{sid}")
                sched, t = [], 0.0
                for _ in range(80):
                    t += self.prompt_min_gap_s + rng.expovariate(1.0 / self.prompt_mean_s)
                    sched.append(t)
                self.sessions[sid] = {"session_id": sid, "game_id": body["game_id"], "viewer": body.get("viewer") or "",
                                      "blinded": bool(body.get("blinded")),
                                      "market_visible_elsewhere": bool(body.get("market_visible_elsewhere")),
                                      "start_ns": self._stamp(), "start_s": self._clock(), "active": True,
                                      "schedule": sched, "answered": set(), "shown": set(), "mode": mode}
                return {"session_id": sid, "mode": mode}
            if action == "sync":
                s = self.sessions.get(body.get("session_id"))
                if s is None or not s["active"]:
                    raise ValueError("unknown or ended session_id")
                self.syncs.append({"session_id": s["session_id"], "action": "sync", "mode": s["mode"],
                                   "recv_ns": self._stamp()})
                return {"ok": True}
            if action == "end":
                s = self.sessions.get(body.get("session_id"))
                if s is None:
                    raise ValueError("unknown session_id")
                s["active"] = False
                s["end_ns"] = self._stamp()
                return {"session_id": s["session_id"]}
            raise ValueError("action must be start, end or sync")

    def prompt(self, session_id) -> dict:
        with self._lock:
            s = self.sessions.get(session_id)
            if s is None or not s["active"]:
                raise ValueError("unknown or ended session_id")
            el = self._clock() - s["start_s"]
            for i, due in enumerate(s["schedule"]):
                pid = f"{session_id}-p{i}"
                if pid in s["answered"] or el > due + PROMPT_WINDOW_S:
                    continue
                if el < due:
                    return {}
                if pid not in s["shown"]:
                    s["shown"].add(pid)
                    self.prompts_shown.append({"prompt_id": pid, "session_id": session_id, "recv_ns": self._stamp()})
                return {"prompt_id": pid, "due_in_s": 0.0}
            return {}

    def tap(self, body: dict) -> dict:
        with self._lock:
            self._check_game(body.get("game_id"))
            s = self.sessions.get(body.get("session_id"))
            if s is None or not s["active"]:
                raise ValueError("unknown or ended session_id")
            if s["game_id"] != body["game_id"]:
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
                s["answered"].add(pid)
            elif pid:
                raise ValueError("spontaneous tap must not carry prompt_id")
            displayed = body.get("displayed")
            if not isinstance(displayed, dict):
                raise ValueError("displayed must be an object")
            recv_ns = self._stamp()           # server receipt time; never taken from the client
            c = self._live_cursor()
            tap_id = f"tap-{len(self.taps) + 1:04d}"
            rec = {"tap_id": tap_id, "session_id": s["session_id"], "game_id": GAME_ID, "n": c, "recv_ns": recv_ns,
                   "direction": direction, "kind": kind, "prompt_id": pid, "blinded": s["blinded"],
                   "mode": s["mode"], "shown": list(SHOWN[s["mode"]]),
                   "displayed": copy.deepcopy(displayed), "book": self._quote_at(c).copy()}
            self.taps.append(rec)
            return {"tap_id": tap_id, "recv_ns": recv_ns}

    def tag(self, body: dict) -> dict:
        with self._lock:
            self._check_game(body.get("game_id"))
            if not any(t["tap_id"] == body.get("tap_id") for t in self.taps):
                raise ValueError("unknown tap_id")
            self.tags.append({"tap_id": body["tap_id"], "recv_ns": self._stamp(), "confidence": body.get("confidence"),
                              "reasons": list(body.get("reasons") or []), "note": body.get("note") or ""})
            return {"ok": True}
