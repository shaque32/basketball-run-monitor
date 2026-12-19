"""Leakage and selection guards: origin checks, evidence-tier verdict caps, sample minima, access log."""
from __future__ import annotations

import datetime as dt
import json
import os

EMPIRICAL_ORIGINS = ("live", "backfill")


class FixtureLeak(Exception):
    """Synthetic/fixture/unknown-origin data reached an empirical computation."""


class SealedTestReused(Exception):
    """The sealed test set for this experiment id was already evaluated."""


def assert_empirical(origins) -> None:
    """Raise FixtureLeak unless every origin is in EMPIRICAL_ORIGINS (live/backfill; mixing those two is fine)."""
    bad = sorted({str(o) for o in origins if o not in EMPIRICAL_ORIGINS})
    if bad:
        raise FixtureLeak(f"non-empirical origins present: {bad}")


def tier_allows_verdict(tier: str, origin: str, claim: str, prospective: bool = False,
                        n_calls: int | None = None, min_calls: int = 30):
    """Return (allowed, max_verdict, why). max_verdict in {"supported","inconclusive","none"}; the
    scorecard may still conclude "unsupported" (or "inconclusive") below the cap.

    - any claim with origin not in (live, backfill): (False, "none").
    - net_paper_profitability: "supported" only for tier "book", origin "live", prospective=True (config
      frozen before the data). Otherwise capped at "inconclusive" (scenario evidence): tier "prints" or
      origin "backfill" or not prospective.
    - basketball_forecast: live or backfill allowed, cap "supported".
    - incremental_price_prediction: tier prints/book, live/backfill; allowed, cap "supported"; for tier
      "prints" the why says "at print resolution".
    - viewer: needs human tap data (tier "taps", origin live) and n_calls >= 1; n_calls < min_calls
      caps at "inconclusive".
    """
    if origin not in EMPIRICAL_ORIGINS:
        return False, "none", f"origin {origin!r} is not empirical (synthetic/fixture/unknown)"
    if claim == "net_paper_profitability":
        if tier == "book" and origin == "live" and prospective:
            return True, "supported", "recorded books, live origin, prospectively frozen"
        why = "scenario evidence only: needs tier=book, origin=live and a prospective (frozen-before) run"
        return True, "inconclusive", why
    if claim == "basketball_forecast":
        return True, "supported", "game outcome data; live or backfill"
    if claim == "incremental_price_prediction":
        if tier not in ("prints", "book"):
            return False, "none", f"tier {tier!r} cannot support price prediction"
        return True, "supported", "at print resolution" if tier == "prints" else "recorded book resolution"
    if claim == "viewer":
        if tier != "taps" or origin != "live":
            return False, "none", "viewer claim requires live human tap data"
        if not n_calls or n_calls < 1:
            return False, "none", "no viewer calls recorded"
        if n_calls < min_calls:
            return True, "inconclusive", f"only {n_calls} calls (< {min_calls})"
        return True, "supported", f"{n_calls} human calls"
    raise ValueError(f"unknown claim {claim!r}")


def minimum_sample_ok(n_days, n_games, n_fills, min_days=60, min_games=300, min_fills=200):
    """(ok, reasons) where reasons lists each shortfall."""
    r = []
    if n_days < min_days:
        r.append(f"days {n_days} < {min_days}")
    if n_games < min_games:
        r.append(f"games {n_games} < {min_games}")
    if n_fills < min_fills:
        r.append(f"fills {n_fills} < {min_fills}")
    return (not r), r


class ExperimentAccessLog:
    """Append-only JSONL registry of sealed-test accesses."""

    def __init__(self, path):
        self.path = str(path)

    def record(self, experiment_id: str, config_hash: str, purpose: str, who: str = "auto") -> dict:
        rec = dict(time=dt.datetime.now(dt.timezone.utc).isoformat(), experiment_id=experiment_id,
                   config_hash=config_hash, purpose=purpose, who=who)
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return rec

    def _read(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def sealed_accesses(self, experiment_id: str) -> int:
        """Number of logged accesses for this experiment id (any config hash)."""
        return sum(1 for r in self._read() if r["experiment_id"] == experiment_id)

    def require_first_access(self, experiment_id: str, config_hash: str) -> None:
        """Raise SealedTestReused if experiment_id was already evaluated with ANY config hash.
        Check only: call record() right after the evaluation starts. A re-evaluation needs a new id."""
        prior = [r for r in self._read() if r["experiment_id"] == experiment_id]
        if prior:
            hashes = sorted({r["config_hash"] for r in prior})
            raise SealedTestReused(f"sealed test for {experiment_id!r} already evaluated "
                                   f"({len(prior)} time(s), configs {hashes}); use a new experiment id")
