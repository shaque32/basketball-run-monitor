import datetime as dt
import math

import pytest

from runmon import exp010 as X

C = 1_800_000_000 // 900 * 900      # a scheduled close


def candles(bid=.90, ask=.92, n=15, step=60, end=C, move=True):
    rows = [[end - step * i, bid, bid - .01, ask, ask + .01, 50.0] for i in range(n, -1, -1)]
    if move:
        rows[0][X.BC] -= .02
    return rows


def as_dict(rows):
    return {r[0]: r for r in rows}


def test_no_candle_ending_within_a_minute_of_the_close_is_read():
    class Spy(dict):
        seen = []

        def get(self, k, d=None):
            self.seen.append(k)
            return super().get(k, d)
    for o in (600, 300, 120):
        q, why = X.quote(Spy(as_dict(candles())), C - o, "yes", 60, .10, C - 60)
        assert why is None and q["later"] is not None
    assert max(Spy.seen) <= C - 60
    with pytest.raises(X.TooLate):
        X.quote(as_dict(candles()), C - 60, "yes", 60, .10, C - 60)


def test_outcome_candle_does_not_change_any_row():
    m = {"ticker": "KXBTC15M-X-00", "event_ticker": "KXBTC15M-X", "result": "yes"}
    a, b = candles(), candles()
    b[-1] = [C, 1.0, 0.0, 1.0, 1.0, 9e9]
    f = lambda cs: X.rows_for(m, cs, C - 120, 60, .10, C - 60, fam="A", day=dt.date(2026, 12, 1), block=C, odd=False)
    assert f(a) == f(b)


def test_price_is_the_worse_quote_and_120s_stress_adds_a_cent():
    q, _ = X.quote(as_dict(candles()), C - 300, "yes", 60, .10, C - 60)
    assert (q["now"], q["price"], q["later"]) == (.92, .93, .93)
    q, _ = X.quote(as_dict(candles()), C - 300, "no", 60, .10, C - 60)
    assert (q["now"], q["price"]) == (.10, .11)
    q, _ = X.quote(as_dict(candles()), C - 120, "yes", 60, .10, C - 60)
    assert q["later"] == .93


@pytest.mark.parametrize("change,why", [
    (dict(bid=.93, ask=.92), "crossed"), (dict(bid=.92, ask=.92), "crossed"), (dict(bid=.80, ask=.92), "wide"),
    (dict(bid=0.0, ask=.05), "empty side"), (dict(bid=.95, ask=1.0), "empty side"), (dict(move=False), "never moved")])
def test_quote_filters(change, why):
    assert X.quote(as_dict(candles(**change)), C - 300, "yes", 60, .10, C - 60) == (None, why)


def test_missing_next_candle_is_rejected():
    d = as_dict(candles())
    del d[C - 240]
    assert X.quote(d, C - 300, "yes", 60, .10, C - 60)[1] == "missing candle"


def test_fee_is_rounded_up_to_the_cent_and_takes_tenths():
    assert X.fee_cents(.90) == pytest.approx(.7)        # 6.3 cents on ten contracts, charged 7
    assert X.fee_cents(.50) == pytest.approx(1.8)       # 17.5 cents, charged 18
    assert X.fee_cents(.925) == pytest.approx(.5)       # 4.86 cents, charged 5
    assert X.net(1, 1.0) == 0 and X.net(0, 1.0) == -100


def test_resampling_moves_whole_events():
    d = dt.date(2026, 10, 1)
    T = [dict(value=v, block=e, day=d) for e, v in (("a", 10.0), ("b", -10.0)) for _ in range(50)]
    b = X.block_means(T, "block", draws=4000)
    assert set(b.round(6)) == {-10.0, 0.0, 10.0}        # 100 rows behave as two draws


def test_one_market_per_event_and_decision_at_least_five_hours_before():
    ms = [dict(ticker="K-E-B", event_ticker="K-E"), dict(ticker="K-E-A", event_ticker="K-E")]
    assert [m["ticker"] for m in X.first_per_event(ms)] == ["K-E-A"]
    cfg = X.config()
    t = X.b_decision(dict(expected_expiration_time="2026-12-13T20:30:00Z"), cfg)
    assert t == X.ts("2026-12-13T15:00:00Z")


def test_batches_respect_the_endpoint_limits():
    it = [({"ticker": f"T{i}"}, C + 900 * (i // 13), C + 900 * (i // 13) + 900) for i in range(1000)]
    P = X.pack(it, 60)
    assert sum(len(p[0]) for p in P) == 1000
    assert all(len(p[0]) <= 100 and len(p[0]) * ((p[2] - p[1]) // 60 + 1) <= 9500 for p in P)


def test_confirm_is_refused_before_a_freeze(tmp_path, monkeypatch):
    monkeypatch.setattr(X, "RES", str(tmp_path))

    class NoNet:
        def __getattr__(self, n):
            raise AssertionError("network used")
    for f in (lambda: X.fetch_fav("confirm", NoNet()), lambda: X.confirm(X.config()), X.unlock):
        with pytest.raises(X.Sealed):
            f()


def test_freeze_rule_and_verdicts():
    s = dict(lo=.1, first_half=1, second_half=1, top_share=.3, hi99=1.0, lo99=.05, mean=.6, later=.2)
    assert X.freezable(s, 1.5) == [] and X.freezable(s, 2.5) == ["confirm cannot detect 2c"]
    assert X.freezable(dict(s, top_share=.6), 1.5) and X.freezable(dict(s, lo=-.1), 1.5) and X.freezable(dict(s, second_half=-1), 1.5)
    assert X.verdict_unfrozen(dict(hi99=.4)) == "closed (no opportunity)" and X.verdict_unfrozen(dict(hi99=.6)) == "inconclusive"
    assert X.verdict_confirm(s).startswith("passes confirm (paper scenario")
    assert X.verdict_confirm(dict(s, later=-.1)) == "inconclusive" and X.verdict_confirm(dict(s, mean=-.1, lo99=-1)) == "fails confirm"
    assert math.isclose(X.smallest_edge(1, 16, 16), 3.168, abs_tol=.01)


def test_silent_minutes_carry_the_last_quote_and_never_look_ahead():
    r = X.carried([[60, .4, .3, .5, .6, 9.0], [240, .7, .7, .8, .8, 1.0]], 0, 300)
    assert [c[0] for c in r] == [60, 120, 180, 240, 300]
    assert r[2] == [180, .4, .4, .5, .5, 0.0] and r[3][1] == .7
