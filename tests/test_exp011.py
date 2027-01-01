import datetime as dt

import numpy as np
import pytest

from runmon import exp010 as X
from runmon import exp011 as Z

CFG = Z.config()
C = 1_796_000_400 // 900 * 900
T = C - 300


def buy(s, longshot, n=10.0, side=1):
    return [T + s, longshot if side else 1 - longshot, n, side]


def sell(s, longshot, n=10.0, side=1):
    return [T + s, longshot if side else 1 - longshot, n, 1 - side]


@pytest.mark.parametrize("side", [1, 0])
def test_c1_fills_at_or_above_its_price_up_to_trade_size(side):
    w = lambda *p, **k: Z.work("C1", T, side, .06, .05, list(p), 1, 10, **k)
    assert w(buy(3, .05, 4, side))["filled"] == 4
    assert w(buy(3, .05, 4, side), buy(4, .06, 20, side))["filled"] == 10
    assert w(buy(3, .04, 4, side))["filled"] == 0
    assert w(sell(3, .04, 4, side))["filled"] == 0
    assert w(buy(.5, .06, 4, side))["filled"] == 0           # before arrival
    assert w(buy(11, .06, 4, side))["filled"] == 0           # after the order's life


def test_c2_needs_a_trade_strictly_through():
    w = lambda *p, **k: Z.work("C2", T, 1, .06, .06, list(p), 1, 10, **k)
    assert w(buy(3, .06))["filled"] == 0
    assert w(buy(3, .06), touch=True)["filled"] == 10
    assert w(buy(3, .061, 3))["filled"] == 3


def test_order_that_would_cross_is_not_placed():
    w = lambda *p: Z.work("C1", T, 1, .06, .05, list(p), 1, 10)
    assert not w(sell(.5, .05), buy(3, .06))["placed"]
    r = w(sell(.2, .05), buy(.5, .07), buy(3, .06))           # last print is a purchase: placed, but the quote had gone
    assert r["placed"] and r["moved"] and r["filled"] == 10


def test_hidden_fill_only_in_the_stress():
    p = [sell(3, .05, 1)]
    assert Z.work("C1", T, 1, .06, .05, p, 1, 10)["filled"] == 0
    assert Z.work("C1", T, 1, .06, .05, p, 1, 10, hidden=True)["filled"] == 10


def candle(t, bid, ask):
    return [t, bid, bid, ask, ask, 5.0]


def test_quotes_use_only_the_candle_that_just_ended():
    cs = [candle(T - 60, .30, .31), candle(T, .03, .05), candle(T + 60, .50, .52)]
    assert Z.quotes(cs, C, CFG) == [(T, 1, .05, .03)]
    later = cs[:2] + [candle(T + 60, .92, .99)]
    assert Z.quotes(later, C, CFG)[0] == (T, 1, .05, .03)
    assert Z.quotes([candle(C - 120, .03, .05), candle(C - 840, .03, .05)], C, CFG) == []
    assert Z.quotes([candle(T, .95, .97)], C, CFG) == [(T, 0, .05, .03)]
    assert Z.quotes([candle(T, .05, .05)], C, CFG) == []


def market(quotes, prints, yes):
    return dict(quotes=quotes, prints=prints, yes=yes, close=C, day=dt.date(2026, 12, 1), series="KXGOLD15M")


def test_one_position_per_market_and_money():
    q = [(T, 1, .06, .03), (T + 60, 1, .06, .03)]
    f, n = Z.simulate("C1", [market(q, [buy(3, .05, 4), buy(63, .05, 9)], 0)], CFG)
    assert len(f) == 1 and f[0]["n"] == 4 and f[0]["value"] == pytest.approx(5.0) and n["orders"] == 1
    f, _ = Z.simulate("C1", [market(q, [buy(63, .05, 9)], 1)], CFG)
    assert f[0]["value"] == pytest.approx(-95.0)
    f, _ = Z.simulate("C1", [market(q, [buy(3, .05)], 0)], CFG, rate=.0175)
    assert f[0]["value"] == pytest.approx(5 - 1.75 * .05 * .95)
    assert Z.simulate("C1", [market([(T, 1, .06, .05)], [buy(3, .06)], 0)], CFG) == ([], dict(markets=0, orders=0, crossed=0, moved=0))


def test_order_is_skipped_when_the_quote_was_seen_to_go():
    m = market([(T, 1, .06, .03)], [buy(.5, .08), buy(3, .05)], 0)
    assert len(Z.simulate("C1", [m], CFG)[0]) == 1
    f, n = Z.simulate("C1", [m], CFG, seen=True)
    assert f == [] and n["orders"] == 0 and n["moved"] == 1


def test_maker_fee_is_zero_for_quadratic_series():
    assert CFG["maker_rate"] == 0 and CFG["maker_rate_stress"] == .0175


def test_client_refuses_anything_at_or_after_the_seal(monkeypatch):
    k = Z.Client()
    monkeypatch.setattr(X.KalshiRest, "get", lambda self, path, retries=1, **p: {"ok": 1})
    late, good = "KXGOLD15M-26DEC150000-00", "KXGOLD15M-26DEC142345-45"
    assert Z.ticker_close(late) == Z.SEAL
    for path, p in [("/markets", {}), ("/markets", dict(max_close_ts=Z.SEAL)), ("/markets/trades", dict(ticker=late, max_ts=Z.SEAL - 600)),
                    ("/markets/trades", dict(ticker=good, max_ts=Z.SEAL)), ("/markets/trades", dict(ticker=good)),
                    ("/markets/candlesticks", dict(market_tickers=f"{good},{late}", end_ts=Z.SEAL - 1)), ("/markets/" + late, {}), ("/events", {}),
                    ("/markets/trades", dict(ticker="KXNBAGAME-26DEC20SASNOP-SAS", max_ts=1))]:
        with pytest.raises(Z.Sealed):
            k.get(path, **p)
    assert k.get("/markets", max_close_ts=Z.SEAL - 1) and k.get("/markets/trades", ticker=good, max_ts=Z.SEAL - 1)


def test_confirm_is_closed_without_a_freeze(tmp_path, monkeypatch):
    monkeypatch.setattr(Z, "RES", str(tmp_path))
    for f in (lambda: Z.fetch("confirm"), lambda: Z.confirm(CFG)):
        with pytest.raises(Z.Sealed):
            f()


def test_interval_never_narrower_than_the_binomial_error():
    F = [dict(n=10.0, price=.05, ask=.06, lost=0, value=5.0, day=dt.date(2026, 12, 1 + i % 5), block=i, series="A") for i in range(100)]
    s = Z.summary(F, CFG)
    assert s["mean"] == pytest.approx(5) and s["se"] == pytest.approx(100 * (.05 * .95 / 100) ** .5)


def test_decision_order():
    ok = dict(fills=2000, days=17, mean=1.0, lo=.1, hi=2.0, first_half=1, second_half=1, smallest_edge_confirm=.9)
    st = {c: {"life 30": 1, "arrival 2": 1, "hidden bad fills": 1} for c in ("C1", "C2")}
    neg = dict(ok, mean=-2, lo=-3, hi=-1)
    assert Z.decide(dict(C1=ok, C2=neg), st, CFG)["overall"] == "freeze"
    assert Z.decide(dict(C1=neg, C2=neg), st, CFG)["overall"] == "closed (no opportunity)"
    assert Z.decide(dict(C1=dict(ok, lo=-.1), C2=neg), st, CFG)["overall"] == "undetermined by public data"
    assert Z.decide(dict(C1=dict(ok, fills=900), C2=dict(neg, fills=900)), st, CFG)["overall"] == "untestable"
    st["C1"]["hidden bad fills"] = -1
    assert Z.decide(dict(C1=ok, C2=neg), st, CFG)["overall"] != "freeze"


def test_signal_is_causal_and_lag_is_measured_from_it():
    c = CFG["coins"]
    rng = np.random.default_rng(0)
    t = np.arange(0, 4000, .5) + 1e6
    p = 100 * np.exp(np.cumsum(rng.normal(0, 1e-6, len(t))))
    p[6000:] *= 1.002
    s = Z.signals(t, p, 6, c)
    assert s[0] == (t[6000], 1)
    assert Z.signals(t[:6001], p[:6001], 6, c) == s[:1]        # nothing after the signal matters
    e = dict(u=1000.0, dir=1, close=1800)
    P = [[990, .50, 1, 1], [1000.3, .52, 1, 1], [1000.6, .56, 1, 1], [1000.7, .55, 1, 0], [1025, .60, 1, 1]]
    r = Z.lag_and_trade(e, P, c)
    assert r["lag"] == pytest.approx(.6) and r["net"] == {"0.5": pytest.approx(4 - X.fee_cents(.56))}
