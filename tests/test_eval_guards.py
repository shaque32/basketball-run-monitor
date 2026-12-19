import json

import pytest

from runmon.eval import guards as g


def test_assert_empirical():
    g.assert_empirical(["live", "backfill", "live"])
    for bad in ("synthetic", "fixture", "weird"):
        with pytest.raises(g.FixtureLeak):
            g.assert_empirical(["live", bad])


def test_tier_profitability():
    assert g.tier_allows_verdict("book", "live", "net_paper_profitability", prospective=True)[:2] == (True, "supported")
    assert g.tier_allows_verdict("book", "live", "net_paper_profitability")[1] == "inconclusive"
    assert g.tier_allows_verdict("prints", "backfill", "net_paper_profitability", prospective=True)[1] == "inconclusive"
    assert g.tier_allows_verdict("book", "backfill", "net_paper_profitability", prospective=True)[1] == "inconclusive"
    for o in ("synthetic", "fixture"):
        assert g.tier_allows_verdict("book", o, "net_paper_profitability", prospective=True)[:2] == (False, "none")


def test_tier_other_claims():
    for o in ("live", "backfill"):
        assert g.tier_allows_verdict("games", o, "basketball_forecast")[0]
    ok, mx, why = g.tier_allows_verdict("prints", "backfill", "incremental_price_prediction")
    assert ok and "at print resolution" in why
    assert g.tier_allows_verdict("games", "live", "viewer")[0] is False
    assert g.tier_allows_verdict("taps", "live", "viewer")[0] is False  # no calls
    assert g.tier_allows_verdict("taps", "live", "viewer", n_calls=5)[1] == "inconclusive"
    assert g.tier_allows_verdict("taps", "live", "viewer", n_calls=50)[1] == "supported"
    with pytest.raises(ValueError):
        g.tier_allows_verdict("book", "live", "nope")


def test_minimum_sample():
    assert g.minimum_sample_ok(60, 300, 200) == (True, [])
    ok, why = g.minimum_sample_ok(10, 300, 5)
    assert not ok and len(why) == 2


def test_access_log(tmp_path):
    p = tmp_path / "sub" / "log.jsonl"
    log = g.ExperimentAccessLog(p)
    assert log.sealed_accesses("e1") == 0
    log.require_first_access("e1", "h1")
    log.record("e1", "h1", "sealed eval")
    rec = json.loads(p.read_text().splitlines()[0])
    assert set(rec) >= {"time", "experiment_id", "config_hash", "purpose"}
    assert log.sealed_accesses("e1") == 1
    for h in ("h1", "h2"):
        with pytest.raises(g.SealedTestReused):
            g.ExperimentAccessLog(p).require_first_access("e1", h)
    log.require_first_access("e2", "h1")
    log.record("e2", "h1", "x")
    assert len(p.read_text().splitlines()) == 2
