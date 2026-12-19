"""Decision policy and the decision record.

The same `Policy.decide` runs in offline replay and in forward paper mode. It
reads only the feature snapshot, the decision-time quotes and the broker's
exposure state. It has no access to outcomes.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from . import __version__
from .book import Quote
from .core import other
from .execution import ExecConfig, PaperBroker, round_cap_to_tick
from .fees import FeeModel
from .models.forecast import Forecast
from .models.value import ValueEstimate
from .state import FEATURE_VERSION, GameState


@dataclass
class PolicyConfig:
    policy_id: str
    buffer_micro: int = 50_000           # required expected net per lot (frozen before testing)
    max_spread_pips: int = 300
    min_price_pips: int = 500
    max_price_pips: int = 9_500
    min_sec_rem: float = 150.0           # the fixed hold must fit inside the game
    min_ask_size_centi: int = 0          # 0 = do not require (print tier has no depth)
    price_moved_pips: int = 200          # "the price already moved" if the offer rose this much in 60 s
    compute_ns: int = 50_000_000
    trigger: str = "possession"          # possession | tap | both
    require_tap_agreement: bool = False  # human-assisted variant: only enter in the tapped direction
    max_tap_age_s: float = 60.0
    never_trade: bool = False

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


@dataclass
class DecisionRecord:
    decision_id: str
    game_id: str
    market_ticker: str | None
    policy_id: str
    trigger: dict
    watermarks: dict
    versions: dict
    feature_cutoff_ns: int
    decision_ns: int
    features: dict
    quality: dict
    forecast: dict
    values: dict
    quotes: dict
    lot_centi: int
    cap_pips: int | None
    action: str                 # ENTER | PASS | ABSTAIN
    side: str | None
    reason_code: str
    reason_text: list[str] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)   # plays that support the read
    attempt_id: str | None = None
    origin: str | None = None
    tier: str = "book"

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


def config_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _cents(p) -> str:
    return "n/a" if p is None else f"{p / 100:.0f}¢"


def _headline(state: GameState, feat: dict, action: str, side: str | None) -> str:
    per, clock, m = feat.get("a_period"), feat.get("a_clock_s"), feat.get("a_margin") or 0
    q = f"Q{per}" if per and per <= 4 else (f"OT{per - 4}" if per else "?")
    c = f"{int(clock // 60)}:{int(clock % 60):02d}" if clock is not None else "?"
    sc = "Tied" if m == 0 else (f"Home up {m}" if m > 0 else f"Home down {-m}")
    act = action if action != "ENTER" else f"BUY {side.upper()}"
    return f"{q} · {c} · {sc} · {act}"


class Policy:
    def __init__(self, cfg: PolicyConfig, forecaster, value_model, exec_cfg: ExecConfig, fee: FeeModel):
        self.cfg, self.forecaster, self.value_model, self.exec_cfg, self.fee = cfg, forecaster, value_model, exec_cfg, fee
        self.version = {
            "code": __version__, "features": FEATURE_VERSION,
            "forecaster": getattr(forecaster, "model_id", "?"), "value_model": getattr(value_model, "model_id", "?"),
            "config_hash": config_hash({"policy": cfg.to_dict(), "exec": exec_cfg.to_dict(), "fee": fee.describe(),
                                        "forecaster": forecaster.spec(), "value": value_model.spec()}),
        }

    def decide(self, state: GameState, trigger: dict, record_n: int, cutoff_ns: int, broker: PaperBroker,
               feat: dict | None = None) -> DecisionRecord:
        cfg = self.cfg
        meta = state.meta
        gid = meta.game_id if meta else "?"
        feat = feat if feat is not None else state.features(cutoff_ns)
        decision_ns = cutoff_ns + cfg.compute_ns
        quotes: dict[str, Quote] = {s: state.liq.quote(s, cutoff_ns) for s in ("home", "away")}
        fc: Forecast = self.forecaster.predict(feat)
        vals: dict[str, ValueEstimate] = self.value_model.estimate(feat, fc, quotes, self.exec_cfg.lot_centi, self.fee, cutoff_ns)
        quality = {
            "pbp_age_s": feat.get("q_pbp_age_s"), "market_age_s": feat.get("q_market_age_s"),
            "score_reconciles": bool(feat.get("q_reconciles")), "pbp_revisions": feat.get("q_revisions"),
            "market_status": state.market_status, "quote_valid": {s: quotes[s].valid for s in quotes},
            "quote_reason": {s: quotes[s].reason for s in quotes}, "possession_flags": trigger.get("flags", []),
        }
        action, side, code, cap = "PASS", None, "", None
        text: list[str] = []
        ok = [v for v in vals.values() if v.status == "ok" and v.net_micro is not None]
        best = max(ok, key=lambda v: v.net_micro) if ok else None
        tap_dir = None
        tap_age = feat.get("e_tap_age_s")
        if feat.get("e_tap_dir") is not None and tap_age is not None and tap_age <= cfg.max_tap_age_s:
            tap_dir = "home" if feat["e_tap_dir"] > 0 else "away"
        if cfg.never_trade:
            action, code = "PASS", "benchmark_never_trades"
        elif fc.status != "ok":
            action, code = "ABSTAIN", "insufficient_data"
            text.append(f"Insufficient data: {fc.why}.")
        elif best is None:
            action, code = "ABSTAIN", "no_value_estimate"
            text.append("Insufficient data: no two-sided price to value a trade.")
        else:
            if cfg.require_tap_agreement:
                if tap_dir is None:
                    best = None
                    action, code = "PASS", "no_viewer_call"
                else:
                    best = vals[tap_dir] if vals[tap_dir].status == "ok" else None
                    if best is None:
                        action, code = "ABSTAIN", "no_value_estimate"
            if best is not None:
                side = best.side
                q = quotes[side]
                ask60 = state.liq.quote(side, cutoff_ns - 60_000_000_000).ask
                moved = (q.ask - ask60) if (q.ask is not None and ask60 is not None) else None
                read_side = None
                if fc.mean is not None and fc.base_mean is not None:
                    d = fc.mean - fc.base_mean
                    read_side = "home" if d > 0.25 else "away" if d < -0.25 else None
                if state.market_status != "active":
                    code = "market_" + state.market_status
                elif not q.valid:
                    code = "market_invalid:" + (q.reason or "unknown")
                elif (q.ask - q.bid) > cfg.max_spread_pips:
                    code = "spread_too_wide"
                elif q.ask < cfg.min_price_pips or q.ask > cfg.max_price_pips:
                    code = "price_out_of_range"
                elif (feat.get("a_sec_rem") or 0) < cfg.min_sec_rem:
                    code = "late_game"
                elif cfg.min_ask_size_centi and q.ask_size < cfg.min_ask_size_centi:
                    code = "thin_offer"
                elif best.net_micro <= cfg.buffer_micro:
                    if read_side == side and moved is not None and moved >= cfg.price_moved_pips:
                        code = "read_favors_but_price_moved"
                    else:
                        code = "edge_below_buffer"
                elif broker.busy(gid):
                    code = "exposure_outstanding"
                elif broker.open_count() >= self.exec_cfg.max_open_positions:
                    code = "portfolio_cap"
                else:
                    action, code = "ENTER", "edge_above_buffer"
                    # never pay more than the decision-time offer, nor more than the forecast justifies
                    # after costs and the buffer
                    max_just = q.ask + (best.net_micro - cfg.buffer_micro) // self.exec_cfg.lot_centi
                    cap = round_cap_to_tick(min(q.ask, max_just), self.exec_cfg.tick_pips)
                if action != "ENTER":
                    side_for_text = side
                    side = None
                    self._explain_pass(text, code, side_for_text, quotes, best, moved, read_side)
        if fc.status == "ok":
            fav = "Home" if (fc.mean or 0) >= 0 else "Away"
            text.insert(0, f"{fav} has a projected {abs(fc.mean):.1f}-point edge over the next eight possessions "
                           f"(80% range {fc.lo:+.1f} to {fc.hi:+.1f}). Chance Home gains six or more: {fc.p_home6:.0%} "
                           f"versus {fc.base_p_home6:.0%} baseline. Chance Away gains six or more: {fc.p_away6:.0%} "
                           f"versus {fc.base_p_away6:.0%} baseline.")
        if action == "ENTER":
            v = vals[side]
            text.append(f"Offer {_cents(v.entry_pips)}. Break-even entry {_cents(v.breakeven_entry_pips)}. "
                        f"Expected net ${v.net_micro / 1e6:+.2f} per {self.exec_cfg.lot_centi // 100} contracts after fees. "
                        f"Buy {side.capitalize()} with a cap of {_cents(cap)}.")
        if tap_dir is not None:
            text.append(f"Human tag: viewer called {tap_dir.capitalize()} {feat.get('e_tap_age_s'):.0f}s ago.")
        text.insert(0, _headline(state, feat, action, side))
        rec = DecisionRecord(
            decision_id=f"{gid}:{record_n}:{cfg.policy_id}", game_id=gid,
            market_ticker=meta.primary_ticker if meta else None, policy_id=cfg.policy_id, trigger=trigger,
            watermarks={"record_n": record_n, "recv_ns": cutoff_ns, "last_pbp_recv_ns": state.last_pbp_recv_ns,
                        "last_market_recv_ns": state.last_market_recv_ns, "n_plays": len(state.events),
                        "n_confirmed_possessions": feat.get("a_n_poss")},
            versions=self.version, feature_cutoff_ns=cutoff_ns, decision_ns=decision_ns, features=feat,
            quality=quality, forecast=fc.to_dict(), values={s: v.to_dict() for s, v in vals.items()},
            quotes={s: q.to_dict() for s, q in quotes.items()}, lot_centi=self.exec_cfg.lot_centi, cap_pips=cap,
            action=action, side=side, reason_code=code, reason_text=text, evidence=_evidence(state),
            origin=state.origin, tier=state.liq.tier)
        if action == "ENTER":
            att = broker.submit_entry(gid, rec.decision_id, side, cap, decision_ns, tier=state.liq.tier)
            rec.attempt_id = att.attempt_id
            if att.state == "rejected":
                rec.action, rec.reason_code, rec.side = "PASS", "rejected:" + att.reason, None
        return rec

    @staticmethod
    def _explain_pass(text, code, side, quotes, best, moved, read_side):
        S = side.capitalize() if side else "?"
        q = quotes[side]
        if code == "read_favors_but_price_moved":
            text.append(f"The offer moved from {_cents(q.ask - moved)} to {_cents(q.ask)} in the last minute. "
                        f"Our maximum entry is {_cents(best.breakeven_entry_pips)}. The read still favors {S}, but the price is too high.")
        elif code == "edge_below_buffer":
            text.append(f"Best side is {S} at {_cents(q.ask)}; expected net ${best.net_micro / 1e6:+.2f} per lot does not clear the buffer. "
                        f"Break-even entry {_cents(best.breakeven_entry_pips)}.")
        elif code.startswith("market_invalid"):
            text.append(f"No entry: the market data is not usable ({code.split(':', 1)[1]}).")
        elif code == "spread_too_wide":
            text.append(f"No entry: bid {_cents(q.bid)} / offer {_cents(q.ask)} is too wide.")
        elif code == "exposure_outstanding":
            text.append("No entry: there is already an open attempt or position in this game.")
        elif code == "late_game":
            text.append("No entry: too little game time left for the two-minute hold.")
        else:
            text.append(f"No entry: {code.replace('_', ' ')}.")


def _evidence(state: GameState, k: int = 6) -> list[dict]:
    """Last few confirmed possessions with the play that ended each (links a reason to observed plays)."""
    out = []
    for p in state.red.confirmed()[-k:]:
        out.append({"idx": p.idx, "team": p.team, "period": p.period, "end_play_id": p.end_play_id,
                    "end_reason": p.end_reason, "pts_home": p.pts_home, "pts_away": p.pts_away,
                    "fg2a": p.fg2a, "fg3a": p.fg3a, "fta": p.fta, "tov": p.tov, "orb": p.orb, "flags": p.flags,
                    "source": "play_by_play"})
    return out
