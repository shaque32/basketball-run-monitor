from runmon.eval import scorecard as sc

base = dict(lo_profit=1.0, lo_incremental=0.5, point_profit=2.0, point_incremental=1.0, hurdle_profit=0.5,
            hurdle_incremental=0.2, sample_ok=True, enough_blocks=True, max_verdict="supported")


def v(**kw):
    a = {**base, **kw}
    return sc.verdict_two_bounds(a.pop("lo_profit"), a.pop("lo_incremental"), a.pop("point_profit"),
                                 a.pop("point_incremental"), a.pop("hurdle_profit"), a.pop("hurdle_incremental"),
                                 a.pop("sample_ok"), a.pop("enough_blocks"), a.pop("max_verdict"), **a)


def test_supported():
    assert v()["verdict"] == "supported"


def test_each_condition_blocks_support():
    for kw in (dict(lo_profit=0.0), dict(lo_incremental=-0.1), dict(point_profit=0.4), dict(point_incremental=0.1),
               dict(sample_ok=False), dict(enough_blocks=False), dict(max_verdict="inconclusive"),
               dict(lo_profit=float("nan"))):
        r = v(**kw)
        assert r["verdict"] != "supported" and r["reasons"], kw


def test_unsupported_rules():
    assert v(lo_profit=-2, hi_profit=0.1)["verdict"] == "unsupported"
    assert v(lo_profit=-2, point_profit=-1, hi_profit=3)["verdict"] == "unsupported"
    assert v(lo_profit=-2, point_profit=-1, hi_profit=3, sample_ok=False)["verdict"] == "inconclusive"
    assert v(lo_profit=-2, point_profit=1, hi_profit=3)["verdict"] == "inconclusive"


def test_forecast():
    assert sc.verdict_forecast(0.1, 0.02, 0.2, 500, 60)["verdict"] == "supported"
    assert sc.verdict_forecast(-0.1, -0.2, -0.01, 50, 5)["verdict"] == "unsupported"
    assert sc.verdict_forecast(-0.01, -0.1, 0.1, 500, 60)["verdict"] == "unsupported"
    assert sc.verdict_forecast(-0.01, -0.1, 0.1, 50, 5)["verdict"] == "inconclusive"
    assert sc.verdict_forecast(0.05, -0.1, 0.2, 500, 60)["verdict"] == "inconclusive"


def test_render_all_four_claims():
    rows = [
        dict(claim="Viewer", verdict="inconclusive", result="n/a", benchmark="n/a", games=0, days=0, calls=0, tier="taps"),
        dict(claim="Automated basketball forecasts", verdict="supported", result="dMAE +0.12 [0.03, 0.2]",
             benchmark="Pre-game prior", games=420, days=70, notes="a|b"),
        dict(claim="Incremental price prediction", verdict="inconclusive", result="+0.4c", benchmark="Mid price",
             games=300, days=60, attempts=900, tier="prints (at print resolution)"),
        dict(claim="Net paper profitability", verdict="unsupported", result="-$1.2/game", benchmark="No trade",
             games=300, days=60, calls=0, attempts=120, fills=80, missed_exits=3, unresolved=0, tier="book"),
    ]
    out = sc.render_scorecard(rows)
    lines = out.strip().splitlines()
    assert len(lines) == 6 and lines[0].count("|") == 15
    assert lines[0].startswith("| Claim | Verdict | Result | Strongest benchmark | Games | Independent days | Decisions |")
    assert "n/a" in lines[3] and "a\\|b" in lines[3]
    assert "| 0 |" in lines[2]
    assert all(l.count("|") - l.count("\\|") == 15 for l in lines)
