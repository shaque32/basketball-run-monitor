"""Experiment 007: violation detection, fee netting, lead-lag sign, print fills, access log, blocks, recorder cycle."""
import numpy as np
import pytest

from runmon import exp007
from runmon.adapters.kalshi_rest import ReadOnlyViolation
from runmon.fees import KalshiTakerFee, OrderFeeState
from runmon.xmkt import detect as D
from runmon.xmkt import ladder_recorder as R
from runmon.xmkt import leadlag as L
from runmon.xmkt import polymarket as P

MIN = np.arange(600, 600 + 60 * 5, 60)


def q(bid, ask, lo=None, hi=None):
    b, a = np.array(bid, float), np.array(ask, float)
    return {"bid": b, "ask": a, "bid_lo": np.array(lo, float) if lo is not None else b, "ask_hi": np.array(hi, float) if hi is not None else a}


def game(*cs):
    return D.Game("E", "2026-11-01", MIN, 700.0, list(cs))


def test_fee_matches_ledger_model():
    f = KalshiTakerFee()
    for c in range(1, 100):
        exact = f.fill(OrderFeeState(), "buy", c * 100, 1000, 0).net_fee / 1e6
        assert abs(float(D.taker_fee(c / 100)) * 10 - exact) < 1e-9


def test_monotonicity_violation_and_persistence():
    lo = D.to_axis("H4", "spread", "home", 3.5, q([.50] * 5, [.52] * 5))
    hi = D.to_axis("H7", "spread", "home", 6.5, q([.40, .60, .60, .40, .40], [.62] * 5, lo=[.40, .40, .60, .40, .40]))
    rows = D.hard_arbs(game(lo, hi))
    assert {r["rule"] for r in rows} == {"a_spread"} and [r["i"] for r in rows] == [1, 2]
    exp = .60 - .52 - float(D.taker_fee(.60)) - float(D.taker_fee(.52))
    assert rows[0]["net_close"] == pytest.approx(exp) and rows[0]["net_exec"] == pytest.approx(exp)
    assert rows[1]["net_exec"] < 0          # gone in the next minute
    ep = D.episodes(rows)
    assert len(ep) == 1 and ep[0]["minutes"] == 1


def test_gross_violation_smaller_than_fees_is_not_reported():
    lo = D.to_axis("H4", "spread", "home", 3.5, q([.50] * 5, [.52] * 5))
    hi = D.to_axis("H7", "spread", "home", 6.5, q([.54] * 5, [.56] * 5))
    assert D.hard_arbs(game(lo, hi)) == []


def test_away_markets_pairs_and_complement_on_one_axis():
    # away by over 3.5 bid 60 while away wins ask 50: rule b
    aw = D.to_axis("AW", "winner", "away", 0, q([.48] * 5, [.50] * 5))
    a4 = D.to_axis("A4", "spread", "away", 3.5, q([.60] * 5, [.62] * 5))
    r = D.hard_arbs(game(aw, a4))
    assert {x["rule"] for x in r} == {"b"} and r[0]["gross"] == pytest.approx(.10)
    # home by over 3.5 bid 60 + away wins bid 48 > 1: rule c
    h4 = D.to_axis("H4", "spread", "home", 3.5, q([.60] * 5, [.62] * 5))
    r = D.hard_arbs(game(aw, h4))
    assert {x["rule"] for x in r} == {"c"} and r[0]["gross"] == pytest.approx(.08)
    # ask home 44 + ask away 50 < 1: rule d
    hw = D.to_axis("HW", "winner", "home", 0, q([.42] * 5, [.44] * 5))
    r = D.hard_arbs(game(aw, hw))
    assert {x["rule"] for x in r} == {"d"} and r[0]["gross"] == pytest.approx(.06)


def test_locked_payoff_never_below_one():
    for m in (-9, -1, 1, 5, 9):
        for x1, x2 in ((-3.5, 0), (0, 3.5), (3.5, 6.5)):
            assert (m > x1) + (not m > x2) >= 1


def test_quote_arrays_carry_forward_empty_sides_and_both_formats():
    c = [{"end_period_ts": 660, "yes_bid": {"close": "0.40", "low": "0.35"}, "yes_ask": {"close": "0.45", "high": "0.50"}},
         {"end_period_ts": 780, "yes_bid": {"close_dollars": "0.0000", "low_dollars": "0.0000"}, "yes_ask": {"close_dollars": "0.4500", "high_dollars": "0.4600"}}]
    o = D.quote_arrays(c, MIN, last_ts=780)
    assert np.isnan(o["bid"][0]) and o["bid"][1] == .40 and o["bid_lo"][1] == .35 and o["bid"][2] == .40 and o["bid_lo"][2] == .40
    assert np.isnan(o["bid"][3]) and o["ask"][3] == .45 and np.isnan(o["ask"][4])


def test_isotonic_fit_matches_brute_force():
    rng = np.random.default_rng(1)
    y, use = rng.random((6, 40)), rng.random((6, 40)) < .8
    f = D.isotonic_nonincreasing(y, use)
    for t in range(40):
        v = list(y[use[:, t], t]); bl = []
        for z in v:                                  # pool adjacent violators
            bl.append([z, 1])
            while len(bl) > 1 and bl[-2][0] < bl[-1][0]:
                b, a = bl.pop(), bl.pop()
                bl.append([(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1]])
        want = [z for z, n in bl for _ in range(n)]
        assert np.allclose(f[use[:, t], t], want) and np.isnan(f[~use[:, t], t]).all()


def test_stale_quote_found_and_settled():
    cs = [D.to_axis(f"T{x}", "total", "", x, q([p - .01] * 5, [p + .01] * 5), 1.0) for x, p in ((200, .7), (204, .6), (212, .4), (216, .3))]
    cs.append(D.to_axis("T208", "total", "", 208, q([.38] * 5, [.42] * 5), 1.0))
    r = D.stale_quotes(game(*cs), "total")
    assert r and all(x["side"] == 1 and x["ticker"] == "T208" and x["fit"] == pytest.approx(.5) for x in r)
    assert r[0]["net"] == pytest.approx(1 - .42 - float(D.taker_fee(.42)))


def pr(rows):
    a = np.array(rows, float)
    return L.Prints(a[:, 0], a[:, 1], a[:, 2], np.ones(len(a)))


def test_lead_lag_sign_convention():
    rng = np.random.default_rng(0)
    d = rng.normal(size=3000)
    lags = list(range(-10, 11))
    c = L.corr_from_sums(L.xcorr_sums(d, np.concatenate([np.zeros(3), d[:-3]]), lags))   # Kalshi repeats Polymarket 3 s later
    assert lags[int(np.argmax(c))] == 3 and c.max() > .95
    c = L.corr_from_sums(L.xcorr_sums(np.concatenate([np.zeros(2), d[:-2]]), d, lags))   # Kalshi first by 2 s
    assert lags[int(np.argmax(c))] == -2


def test_worst_bracket_and_unknown():
    p = pr([(10, .50, 1), (10, .52, 1), (13, .51, 1), (30, .60, 1)])
    assert L.worst_bracket(p, 12, 1) == (.52, 2) and L.worst_bracket(p, 12, -1) == (.50, 2)
    assert L.worst_bracket(p, 20, 1)[1] == 0


def test_follow_trade_up_and_down():
    k = pr([(1, .50, 1), (1.5, .48, -1), (12, .51, 1), (131, .60, -1), (135, .62, 1)])
    t = L.follow_trades(k, pr([(10, .55, 1)]), .03, 1.0, 0, 200, 1.0)
    assert len(t) == 1 and t[0]["dir"] == 1 and t[0]["entry"] == .51
    assert t[0]["net_settle"] == pytest.approx(1 - .51 - float(D.taker_fee(.51)))
    assert t[0]["net_hold"] == pytest.approx(.60 - .51 - float(D.taker_fee(.51)) - float(D.taker_fee(.60)))
    k2 = pr([(1, .50, 1), (9.5, .48, -1), (12, .47, -1)])
    t = L.follow_trades(k2, pr([(10, .44, -1)]), .03, 1.0, 0, 200, 0.0)
    assert t[0]["dir"] == -1 and t[0]["entry"] == .47 and t[0]["net_settle"] == pytest.approx(1 - .53 - float(D.taker_fee(.47)))


def test_cross_venue_lock_nets_both_fees():
    k, p = pr([(10, .50, 1), (12, .51, 1)]), pr([(10, .60, -1), (12, .58, -1)])
    r = L.cross_venue_locks(k, p, 1.0, 0, 20, .05)
    assert len(r) == 1 and r[0]["seen"] == pytest.approx(.10 - float(D.taker_fee(.50)) - .05 * .6 * .4)
    assert r[0]["net"] == pytest.approx(.58 - .51 - float(D.taker_fee(.51)) - .05 * .58 * .42)
    assert L.cross_venue_locks(k, pr([(10, .52, -1)]), 1.0, 0, 20, .05) == []


def test_polymarket_client_is_read_only_and_slugs():
    with pytest.raises(ReadOnlyViolation):
        P.PolymarketPublic.check("https://clob.polymarket.com", "/order")
    with pytest.raises(ValueError):
        P.PolymarketPublic(per_second=5)
    assert P.slug_for("KXNBAGAME-26NOV06BOSCHA") == "nba-bos-cha-2026-11-06"


def test_blocks():
    assert exp007.block_of("KXNBAGAME-26DEC18SACNOP") == "explore" and exp007.block_of("KXNBAGAME-26DEC19BOSCHA") == "confirm"
    assert exp007.block_of("KXNBAGAME-26DEC30HOUGSW") is None


def test_recorder_cycle_times_errors_and_budget():
    class K:
        def get(self, path, **kw):
            assert path == "/events"
            s = kw["series_ticker"]
            if s == "KXNBATOTAL":
                raise RuntimeError("429")
            return {"events": [{"event_ticker": f"{s}-26DEC31SASCHA", "markets": [{"ticker": "t", "yes_bid_dollars": "0.4", "rules_primary": "x"}]},
                               {"event_ticker": f"{s}-27JAN05AAABBB", "markets": []}]}

    class M:
        def get(self, host, path, **kw):
            return [{"markets": [{"slug": kw["slug"], "sportsMarketType": "moneyline", "bestBid": .2}, {"sportsMarketType": "prop"}]}]
    t = iter(range(1000))
    rec = []
    assert R.cycle(K(), M(), {"KXNBAGAME-26DEC31SASCHA": 0.0}, rec.append, wall_ns=lambda: next(t)) == 4
    assert all(r["recv_ns"] > r["send_ns"] for r in rec) and rec[2]["error"] and rec[2]["data"] is None
    assert list(rec[0]["data"]) == ["KXNBAGAME-26DEC31SASCHA"] and "rules_primary" not in rec[0]["data"]["KXNBAGAME-26DEC31SASCHA"][0]
    assert len(rec[3]["data"]) == 1
    K.last_timing = {"send_wall_ns": 5, "recv_wall_ns": 9}
    rec.clear()
    R.cycle(K(), M(), {"KXNBAGAME-26DEC31SASCHA": 0.0}, rec.append, wall_ns=lambda: next(t))
    assert (rec[0]["send_ns"], rec[0]["recv_ns"]) == (5, 9) and rec[2]["send_ns"] > 9     # failed call: outer clock
    assert R.period_s({}, 0) is None and R.period_s({"a": 100}, 0) == 60 and R.period_s({"a": 100}, 100) == 10
    assert R.period_s({str(i): 0 for i in range(30)}, 1) == 15


def test_strike_choice_uses_only_strikes_listed_before_the_tip():
    from runmon.xmkt import ladders as LD
    sp = [{"ticker": f"{t}{k}", "floor_strike": k + .5, "custom_strike": {"basketball_team": t}, "created_time": "2026-11-01T10"} for t in "HA" for k in range(1, 30)]
    to = [{"ticker": str(x), "floor_strike": x + .5, "created_time": "2026-11-01T10"} for x in range(200, 241, 2)]
    late = [{"ticker": f"L{x}", "floor_strike": x + .5, "created_time": "2026-11-02T01"} for x in range(242, 400, 2)]
    c = LD.choose({"winner": [], "spread": sp, "total": to + late}, "H", .5 + .5 * .6826894921, "2026-11-02T00")   # 1 sd: line 12.5
    assert sorted(LD.signed_x(m, "H") for m in c["spread"]) == [8.5 + i for i in range(9)]
    assert sorted(int(m["ticker"]) for m in c["total"]) == list(range(212, 230, 2))


def test_confirm_gate_and_access_log(tmp_path, monkeypatch):
    from runmon.eval.guards import SealedTestReused
    monkeypatch.setattr(exp007, "EXP", str(tmp_path))
    with pytest.raises(SystemExit):                      # no committed protocol and config: refused
        exp007.confirm()
    monkeypatch.setattr(exp007, "frozen_config", lambda: {"candidates": []})
    assert "nothing was frozen" in exp007.confirm() and not (tmp_path / "access_log.jsonl").exists()
    for f in ("config.yaml", "protocol.md"):
        (tmp_path / f).write_text("x")
    monkeypatch.setattr(exp007, "frozen_config", lambda: {"candidates": [{"id": "X"}]})
    exp007.ExperimentAccessLog(f"{tmp_path}/access_log.jsonl").record("007-confirm", "h", "first run")
    with pytest.raises(SealedTestReused):
        exp007.confirm()
    monkeypatch.setattr(exp007, "frozen_config", lambda: {"candidates": [{}, {}, {}]})
    with pytest.raises(SystemExit):
        exp007.confirm()


def test_recorder_schedule_reads_every_page_and_only_nba():
    class K:
        def paginate(self, path, key, **kw):
            assert path == "/milestones"
            yield {"start_date": "2026-12-31T18:00:00Z", "details": {"league": "China CBA (W)", "main_game_event_ticker": "X"}}
            yield {"start_date": "2026-12-31T18:00:00Z", "details": {"league": "NBA", "main_game_event_ticker": "KXNBAGAME-26DEC31SASCHA"}}
    assert R.load_schedule(K(), 1798700000.0) == {"KXNBAGAME-26DEC31SASCHA": 1798740000.0}


def test_slow_client_does_not_wait_forever():
    from runmon.xmkt.ladders import PatientRest
    assert PatientRest(per_second=0.5).limiter.capacity >= 1.0
