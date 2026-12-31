"""Experiment 009: implied total, censoring count, no look-ahead, fees, model recovery. Offline, small fixtures."""
import copy

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
from runmon import exp009 as E  # noqa: E402
from runmon.fees import KalshiTakerFee, OrderFeeState  # noqa: E402

X = np.arange(220.5, 237, 2.0)                                       # nine strikes


def ladder(center, sd=14.0, half=0.01):
    from scipy.stats import norm
    p = np.clip(norm.sf((X - center) / sd), 0.02, 0.98)
    return p - half, p + half


def test_implied_total_interpolates():
    b, a = ladder(229.3)
    r = E.implied_total(X, b, a)
    assert r["status"] == "ok" and abs(r["total"] - 229.3) < 0.05 and abs(r["cpp"] - 2.85) < 0.05
    # by hand: 60c at 226.5, 40c at 228.5 crosses halfway
    r = E.implied_total([224.5, 226.5, 228.5], [.69, .59, .39], [.71, .61, .41])
    assert r["total"] == pytest.approx(227.5)
    # one strike out of order is smoothed, not followed
    b2, a2 = b.copy(), a.copy()
    b2[3], b2[4], a2[3], a2[4] = b[4], b[3], a[4], a[3]
    assert abs(E.implied_total(X, b2, a2)["total"] - 229.3) < 1.5


def test_implied_total_censoring_and_counts():
    st = [E.implied_total(X, *ladder(c))["status"] for c in (210, 229, 250, 232)]
    assert st == ["below", "ok", "above", "ok"]
    b, a = ladder(229)
    st.append(E.implied_total(X, b - 0.06, a + 0.06)["status"])
    st.append(E.implied_total(X, np.full(9, np.nan), np.full(9, np.nan))["status"])
    assert st[4:] == ["wide", "none"]
    # an empty side at the edge still says which way the total lies
    b, a = ladder(300)
    assert E.implied_total(X, b, np.full(9, np.nan))["status"] == "above"
    c = E.censored_share(st)
    assert (c["n"], c["above"], c["below"], c["ok"]) == (6, 1, 1, 2) and c["censored"] == pytest.approx(2 / 6)


def toy_model():
    n = len(E.KNOTS)
    share = [1 - k / 2880 for k in E.KNOTS]
    return {"knots": E.KNOTS, "exp": [[0.0, 100 * f] for f in share], "rem": [[0.0, 100 * (1 - f), 0.1, 0, 0] for f in share], "sd": [14.0] * n}


def toy_game(seed=0):
    rng = np.random.default_rng(seed)
    wall = np.arange(0, 7200, 15) + 100_000 * 60
    s = np.linspace(2880, 0, len(wall))
    per = np.minimum(4, 1 + ((2880 - s) // 720)).astype(int)
    pts = np.cumsum(rng.integers(0, 3, len(wall))).astype(float)
    mins = np.arange(wall[0] - 600, wall[-1] + 600, 60)
    c = 229 + np.cumsum(rng.normal(0, .4, len(mins)))
    q = [ladder(v) for v in c]
    b, a = np.array([x[0] for x in q]).T, np.array([x[1] for x in q]).T
    return E.Game("KXNBAGAME-26NOV01AAABBB", "2026-11-01", wall, per, s, rng.integers(-9, 9, len(wall)).astype(float), pts, mins, X,
                  {"bid": b, "ask": a, "bid_lo": b - .01, "ask_hi": a + .01}, [str(x) for x in X])


def test_no_look_ahead_canary():
    """Rewriting every play and quote after a minute leaves that minute's row untouched."""
    g, model = toy_game(), toy_model()
    rows = E.panel_rows(g, 228.0, model, 5.0)
    assert len(rows) > 50
    for r in rows[::17]:
        h = copy.deepcopy(g)
        late = h.wall > r["t"] - E.FEED_LAG
        h.pts[late] += 500
        h.m[late] = 99
        for k in h.q:
            h.q[k][:, r["i"] + 1:] = 0.01
        r2 = next(x for x in E.panel_rows(h, 228.0, model, 5.0) if x["i"] == r["i"])
        a, b = (E.add_model(pd.DataFrame([x]), model) for x in (r, r2))
        pd.testing.assert_frame_equal(a, b)
        # and the canary does sing when a visible play is changed
        h.pts[E.known(h, r["t"])] += 7
        assert next(x for x in E.panel_rows(h, 228.0, model, 5.0) if x["i"] == r["i"])["pts"] == r["pts"] + 7


def test_prior_uses_earlier_dates_only():
    g = pd.DataFrame(dict(date=["d1", "d1", "d2", "d3"], home=list("ACAB"), away=list("BDCD"), total=[200, 220, 240, 210.]))
    a, _ = E.prior_totals(g, 5, 30, 215.0)
    b, _ = E.prior_totals(g.assign(total=[200, 220, 999, 999.]), 5, 30, 215.0)
    assert a[0] == a[1] == 215 and a[2] == b[2] and a[3] != b[3]


def test_model_recovers_a_known_rule():
    rng = np.random.default_rng(1)
    n = 4000
    prior = rng.normal(220, 8, n)
    r = []
    for k in E.KNOTS:
        f = 1 - k / 2880
        sur = rng.normal(0, 10 * np.sqrt(f), n)
        pts = f * prior + sur
        r.append(pd.DataFrame(dict(s=k, m=rng.normal(0, 10, n), pts=pts, prior=prior, total=pts + (1 - f) * prior + 0.2 * (1 - f) * sur + rng.normal(0, 3, n))))
    m = E.fit_model(pd.concat(r))
    p = E.predict_total(m, [1440.0, 1440.0], 0, [110.0, 120.0], 220.0)
    assert p[0] == pytest.approx(220, abs=.5) and p[1] - p[0] == pytest.approx(11.0, abs=.4)


def test_fees_match_the_exchange_model():
    for px in (0.5, 0.37, 0.92, 0.01):
        r = KalshiTakerFee(grid_micro=100).fill(OrderFeeState(), "buy", round(px * 1e4), 1000, 0)
        assert float(E.fee_c(px)) == pytest.approx(r.net_fee / 1e6 / 10 * 100, abs=1e-6)


def test_trade_accounting():
    from runmon import exp009_explore as T
    g = toy_game()
    i, j = 60, 4
    b, a = g.q["bid"][j, i], g.q["ask"][j, i]
    ask = max(a, g.q["ask_hi"][j, i + 1])
    t = T.trade(g, i, j, +1, won=1.0, exit_after=None)
    assert t["entry"] == pytest.approx(ask) and t["net"] == pytest.approx(10 * (1 - ask) - E.fee_c(ask) / 10)
    under = 1 - min(b, g.q["bid_lo"][j, i + 1])
    t = T.trade(g, i, j, -1, won=1.0, exit_after=None)
    assert t["entry"] == pytest.approx(under) and t["net"] == pytest.approx(-10 * under - E.fee_c(under) / 10)
    t = T.trade(g, i, j, +1, won=1.0, exit_after=20)
    out = min(g.q["bid"][j, i + 20], g.q["bid_lo"][j, i + 21])
    assert t["net"] == pytest.approx(10 * (out - ask) - (E.fee_c(ask) + E.fee_c(out)) / 10)
