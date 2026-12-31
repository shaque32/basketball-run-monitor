"""Experiment 008: bulletin parser, publication-time guard, brackets, entry price, fee, sealed blocks, access log."""
import datetime as dt
import json
import os

import numpy as np
import pytest

from runmon import exp008 as X
from runmon.weather import brackets as B, cli_reports, kalshi_wx as K, model as M, nbm

FX = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "weather", "nbm_knyc.json")))
JUL1, JUL2 = dt.date(2026, 7, 1), dt.date(2026, 7, 2)


def fake_fetch(day, hh, product):
    return FX.get(f"{day:%Y%m%d}_{hh:02d}_{product}", {"missing": True})


def test_percentile_bulletin_maximum_and_minimum():
    p = nbm.parse_nbp(FX["20260701_07_nbptx"]["blocks"]["KNYC"])
    assert nbm.day_max(p, JUL1) == {10: 91, 25: 91, 50: 93, 75: 94, 90: 95, "mean": 93, "sd": 2}
    assert nbm.day_max(p, JUL2)[90] == 101                                    # three digits touching the separator
    assert p[dt.datetime(2026, 7, 2, 12, tzinfo=nbm.UTC)][50] == 79           # overnight minimum, never used as a maximum
    # the 13Z bulletin starts with tomorrow: today's maximum is gone
    q = nbm.parse_nbp(FX["20260701_13_nbptx"]["blocks"]["KNYC"])
    assert nbm.day_max(q, JUL1) is None and nbm.day_max(q, JUL2)[50] == 99
    # older layout (V4.3)
    assert nbm.day_max(nbm.parse_nbp(FX["20260301_13_nbptx"]["blocks"]["KNYC"]), dt.date(2026, 3, 2)) is not None


def test_hourly_bulletin_with_touching_columns():
    h = nbm.parse_hourly(FX["20260701_13_nbhtx"]["blocks"]["KNYC"])
    assert h[dt.datetime(2026, 7, 1, 14, tzinfo=nbm.UTC)] == 84 and max(h.values()) == 94 and len(h) == 25
    lines = [" KNYC   NBM V5.0 NBH GUIDANCE    7/01/2026  1300 UTC", " UTC  14 15 16", " TMP  99101102"]
    assert list(nbm.parse_hourly(lines).values()) == [99, 101, 102]


def test_no_lookahead_canary_on_publication_time():
    f = M.features(JUL2, "KNYC", "D1", fake_fetch)
    assert f["med"] == 99
    late = json.loads(json.dumps(FX["20260701_13_nbptx"]))
    late["available"] = "2026-07-01T19:00:00+00:00"                           # public exactly at the decision: too late
    with pytest.raises(nbm.NotYetPublished):
        M.features(JUL2, "KNYC", "D1", lambda *a: late)
    late["available"] = "2026-07-01T18:59:59+00:00"
    assert M.features(JUL2, "KNYC", "D1", lambda *a: late) == f
    with pytest.raises(nbm.NotYetPublished):
        nbm.usable({"missing": True}, M.decision_time(JUL2, "D1"))
    assert M.decision_time(JUL2, "D1") == dt.datetime(2026, 7, 1, 19, tzinfo=dt.timezone.utc)
    assert M.decision_time(JUL2, "D2") == dt.datetime(2026, 7, 2, 15, tzinfo=dt.timezone.utc)


def test_walk_forward_ignores_later_outcomes():
    rng = np.random.default_rng(0)
    d0 = dt.date(2026, 3, 1)
    rows = [dict(day=d0 + dt.timedelta(i), city=c, med=60.0 + i % 9, spread=2.0, upd=0.0, y=int(60 + i % 9 + rng.normal(0, 2)))
            for i in range(50) for c in ("A", "B")]
    day = d0 + dt.timedelta(45)
    a = M.walk_forward(rows, ["A", "B"], day, 4)[day]
    for r in rows:
        if r["day"] > day - dt.timedelta(2):
            r["y"] = 999
    assert np.array_equal(a, M.walk_forward(rows, ["A", "B"], day, 4)[day])


def mk(k, lo=None, hi=None):
    return {"strike_type": k, "floor_strike": lo, "cap_strike": hi}


def test_bracket_bounds_and_partition():
    ms = [mk("less", hi=77), mk("between", 77, 78), mk("between", 79, 80), mk("between", 81, 82), mk("between", 83, 84), mk("greater", 84)]
    b = [B.bounds(m) for m in ms]
    assert b[0] == (None, 76) and b[1] == (77, 78) and b[-1] == (85, None) and B.is_partition(b[::-1])
    for t in range(60, 100):
        assert sum(B.settles_yes(x, t) for x in b) == 1
    assert not B.is_partition(b[1:]) and not B.is_partition(b[:2] + b[3:])
    assert B.event_ticker("PHIL", dt.date(2026, 5, 1)) == "KXHIGHPHIL-26MAY01"


def test_bracket_probabilities_round_and_sum_to_one():
    th = np.array([0.0, 0.0, 0.0, 0.0, 1.0])                                  # no bias, scale = spread
    f = {"med": 80.0, "spread": 2.0, "upd": 0.0}
    b = [(None, 76), (77, 78), (79, 80), (81, 82), (83, 84), (85, None)]
    p = [M.interval_prob(th, f, 0, 1, *x) for x in b]
    assert sum(p) == pytest.approx(1)
    from scipy.stats import norm
    assert p[2] == pytest.approx(norm.cdf(0.25) - norm.cdf(-0.75))            # 78.5 to 80.5
    assert p[0] == pytest.approx(norm.cdf(-1.75)) and p[5] == pytest.approx(1 - norm.cdf(2.25))


def candle(t, bo, bl, bc, ao, ah, ac):
    return [t, bo, bo, bl, bc, ao, ah, ao, ac, 0.0, 0.0, None, None]


def test_entry_is_the_worse_quote():
    cs = {0: candle(0, .30, .30, .30, .34, .34, .34), 3600: candle(3600, .28, .20, .31, .35, .50, .33)}
    assert X.entry(cs, 0, "yes")[0] == (.34, .35, .50)
    assert X.entry(cs, 0, "no")[0] == (.70, .72, .80)
    assert X.entry(cs, 3600, "yes") == (None, "no candle")
    cs[0] = candle(0, .30, .30, .30, .36, .36, .36)
    assert X.entry(cs, 0, "yes") == (None, "wide")
    cs[0] = candle(0, .99, .99, .99, .10, .10, .10)                           # frozen ask: never a bargain
    assert X.entry(cs, 0, "yes") == (None, "crossed")
    cs[0] = candle(0, 0.0, 0.0, 0.0, .02, .02, .02)
    assert X.entry(cs, 0, "yes") == (None, "empty side")


def test_fee_and_trade_value():
    assert X.fee_cents(0.50) == pytest.approx(1.8)                            # $0.175 rounds up to $0.18 on ten contracts
    assert X.fee_cents(0.50, model=X.MILLS) == pytest.approx(1.75)
    J = [dict(day=JUL1, city="NY", i=0, y=1, p=.6, yes=((.50, .50, .55), None), no=((.52, .52, .53), None))]
    T = X.trade_rows(J, lambda r, side, now, e: side == "yes")
    assert T[0]["value"] == pytest.approx(48.2) and T[0]["stress"] < T[0]["value"]
    assert X.trade_rows(J, lambda r, side, now, e: side == "no")[0]["value"] == pytest.approx(-52 - X.fee_cents(.52))


def test_sum_arb_signs():
    def q(bid, ask):
        c = [{t: candle(t, bid, bid, bid, ask, ask, ask) for t in (0, 3600)} for _ in range(6)]
        return {(JUL1, "NY"): {"c": c, "y": [1, 0, 0, 0, 0, 0], "b": [], "close": 7200}}
    r = X.sum_arb(q(.10, .14))
    assert r["asks_under"] == 2 and r["asks_persist"] == 1 and r["bids_over"] == 0     # six asks cost 84c
    r = X.sum_arb(q(.20, .24))
    assert r["bids_over"] == 2 and r["asks_under"] == 0                               # six bids pay 120c
    assert X.sum_arb(q(.16, .17))["best_cents"] < 0                                   # 96 and 102: inside the fees


def test_sealed_blocks_and_freeze(tmp_path, monkeypatch):
    for d in (dt.date(2026, 11, 1), dt.date(2026, 12, 30)):
        with pytest.raises(K.Sealed):
            K.check_open(d)
        K.check_open(d, True)
    with pytest.raises(K.Sealed):
        K.check_open(dt.date(2026, 12, 31), True)                             # the forward block never opens
    with pytest.raises(PermissionError):
        cli_reports.fetch(dt.date(2026, 11, 1), (), dt.date(2026, 11, 1), str(tmp_path))
    monkeypatch.setattr(X, "RES", str(tmp_path))
    with pytest.raises(K.Sealed):
        X.freeze_ok()


def test_confirm_runs_once(tmp_path):
    from runmon.eval.guards import ExperimentAccessLog, SealedTestReused
    log = ExperimentAccessLog(tmp_path / "a.jsonl")
    log.require_first_access("008-confirm", "x")
    log.record("008-confirm", "x", "test")
    with pytest.raises(SealedTestReused):
        log.require_first_access("008-confirm", "y")


def test_freeze_rule_needs_everything():
    ok = dict(trades=150, days=60, lo=.1, first_half=1.0, second_half=1.0, stress=.1)
    assert X.qualifies(ok)
    for k, v in dict(trades=149, days=59, lo=0.0, first_half=-.1, second_half=None, stress=-.1).items():
        assert not X.qualifies({**ok, k: v})
    assert not X.qualifies({"trades": 0})


def test_verdict_words():
    rule = dict(min_trades=150, min_days=40, min_mean_cents=2.0)
    s = dict(trades=200, days=60, mean=5.0, lo=.1, hi=9.0)
    assert X.verdict(s, rule).startswith("survives confirm (scenario")
    assert X.verdict({**s, "mean": 1.9}, rule) == "inconclusive"
    assert X.verdict({**s, "lo": -.1}, rule) == "inconclusive"
    assert X.verdict({**s, "lo": -9, "mean": -.1}, rule) == "fails confirm"
    assert X.verdict({**s, "lo": -9, "mean": 1.0, "hi": 1.9}, rule) == "fails confirm"
    assert X.verdict({**s, "trades": 149}, rule) == "inconclusive"
