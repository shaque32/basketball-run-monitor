import json
import math

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
from runmon import mkt006 as M
from runmon import wp006 as W
from runmon.eval.guards import ExperimentAccessLog, SealedTestReused

T0 = 1_800_000_000
TABLE = {"bucket_s": 30, "level": 0.002, "d": [9, 9, 10, 11, 12]}


def game(plays, prints, home_win=1, candles=None):
    """plays: (receipt offset s, period, s, home margin); prints: (offset s, yes price pips, contracts, yes taker)."""
    p = np.array(plays, float)
    z = [(int((T0 + o) * 1e9), px, int(q * 100), y) for o, px, q, y in prints]
    return M.Game("KXNBAGAME-26NOV20AAABBB", "2026-11-20", "BBB", "AAA", home_win, 0.0, (T0 + p[:, 0]).astype(np.int64), p[:, 1], p[:, 2], p[:, 3],
                  np.zeros(len(p)), np.array([x[0] for x in z], np.int64), np.array([x[1] for x in z], np.int64),
                  np.array([x[2] for x in z], np.int64), np.array([x[3] for x in z], bool),
                  candles if candles is not None else M.candle_frame([]), int((T0 + 1000) * 1e9), {"score_matches": True})


def test_lock_tables_are_monotone_in_time_and_level():
    t = json.load(open("experiments/006/lock_table.json"))["tables"]
    for k, v in t.items():
        assert v["d"] == sorted(v["d"]), k
        assert len(v["d"]) == len(v["edges"])
    for a, b in (("0.2", "0.5"), ("0.5", "1.0")):
        assert all(x >= y for x, y in zip(t[a]["d"], t[b]["d"]))
    assert W.d_star(t["0.2"], 721) == math.inf


def test_lock_table_uses_the_state_a_minute_earlier_and_the_harder_bucket_edge():
    n = 2000
    rows = [dict(s=float(s), lead=5, lost=int(s >= 90 and i < 50)) for s in range(0, 841, 30) for i in range(n)]
    rows += [dict(s=float(s), lead=4, lost=1) for s in range(0, 841, 30) for i in range(n)]
    t = W.lock_table(pd.DataFrame(rows), 0.002)
    assert t["d"][0] == 5 and t["d"][1] > 5          # at 30 s it reads s = 90, where leads of 5 lose
    assert W.d_star(t, 1) == t["d"][1]
    assert (W.d_star_vec(t, np.array([0, 1, 30, 31, 5000])) == [W.d_star(t, x) for x in (0, 1, 30, 31, 5000)]).all()


def test_cp_upper():
    assert W.cp_upper(0, 1497) < 0.0021 and W.cp_upper(0, 1400) > 0.002 and W.cp_upper(3, 3) == 1.0


def test_model_is_symmetric_and_monotone_in_the_lead():
    m = json.load(open("experiments/006/model.json"))
    lead = np.arange(-40, 41)
    for s in (3, 47, 300, 700, 1500, 2700):
        p = W.predict_home(m, np.full(81, s), lead, np.zeros(81), np.zeros(81))
        assert (np.diff(p) >= 0).all() and np.allclose(p + p[::-1], 1)


def test_trigger_needs_the_hold_and_ignores_later_plays():
    plays = [(0, 4, 100, 12), (10, 4, 95, 9), (15, 4, 90, 12), (30, 4, 80, 12), (60, 4, 60, 12), (70, 4, 55, 3)]
    g = game(plays, [(0, 9900, 1, True)])
    T, side, i = M.lock_trigger(g, TABLE)
    assert (T - T0, side, i) == (35, 1, 3)
    # any change to plays received after the trigger leaves it alone
    later = [p for p in plays if p[0] <= 35] + [(36, 4, 79, -20), (50, 4, 70, -30)]
    assert M.lock_trigger(game(later, [(0, 9900, 1, True)]), TABLE)[:2] == (T, side)
    assert M.lock_trigger(game([(0, 3, 725, 40), (30, 3, 721, 40)], [(0, 9900, 1, True)]), TABLE) is None


def test_trigger_resets_when_the_other_team_takes_the_lead():
    g = game([(0, 4, 20, 12), (10, 4, 10, -12), (50, 4, 5, -12)], [(0, 9900, 1, True)])
    T, side, _ = M.lock_trigger(g, TABLE)
    assert (T - T0, side) == (30, -1)


def test_lock_fills_start_after_the_delay_on_the_leaders_side_only():
    plays = [(0, 4, 60, 12), (100, 4, 20, 12)]
    prints = [(24, 9700, 500, True), (25, 9900, 500, True), (30, 9900, 700, False), (40, 9800, 3000, True)]
    r = M.lock_game(game(plays, prints), TABLE)
    assert r["avail"] == 3500 and r["prints"] == 2
    assert r["con_n"] == 200 and r["con_px"] == pytest.approx((50 * 99 + 150 * 98) / 200)
    fee = 0.07 * (50 * .99 * .01 + 150 * .98 * .02)
    assert r["con_net"] == pytest.approx(200 - 50 * .99 - 150 * .98 - fee, abs=2e-4)
    assert r["con_net_cent"] <= r["con_net"] + 1e-9 and r["con_net"] - r["con_net_cent"] <= 0.0101
    lost = M.lock_game(game(plays, prints, home_win=0), TABLE)
    assert lost["con_net"] == pytest.approx(r["con_net"] - 200)
    away = M.lock_game(game([(0, 4, 60, -12), (100, 4, 20, -12)], [(40, 100, 100, False), (41, 100, 900, True)], home_win=0), TABLE)
    assert away["avail"] == 100 and away["vwap"] == 99.0 and away["opt_n"] == 100


def test_both_fee_grids_round_against_the_buyer():
    a, fa = M.order_cost([9900], [100], 100)
    b, fb = M.order_cost([9900], [100], 10_000)
    assert a == 990_700 and fa == 700 and b == 1_000_000 and fb == 10_000


def test_passive_needs_prints_strictly_through_the_level():
    plays = [(0, 4, 60, 12), (100, 4, 20, 12)]
    r = M.passive_game(game(plays, [(40, 9900, 50, False), (41, 9800, 30, False), (42, 9700, 10, True)]), TABLE, 9900)
    assert r["n"] == 30 and r["at_level"] == 50


def _candles(rows):
    f = lambda x: {"close_dollars": str(x)}
    return M.candle_frame([dict(end_period_ts=T0 + e, yes_bid=dict(close_dollars=str(b), low_dollars=str(bl)),
                                yes_ask=dict(close_dollars=str(a), high_dollars=str(ah))) for e, b, bl, a, ah in rows])


def test_gap_entry_uses_the_known_state_and_the_worse_price():
    model = json.load(open("experiments/006/model.json"))
    c = _candles([(60, .90, .90, .91, .92), (120, .92, .91, .93, .95), (180, .97, .96, .98, .99)])
    g = game([(0, 4, 300, 15), (30, 4, 280, 18), (110, 4, 200, 20), (200, 4, 100, 25)], [(0, 9900, 1, True)], candles=c)
    r = M.minute_rows(g, model)
    assert list(r.m) == [18, 20, 20] and list(r.age) == [30, 10, 70]
    f = M.gap_trades(r, "q4", 1.0)
    assert len(f) == 1 and f.end.iloc[0] == T0 + 60 and f.entry.iloc[0] == 9500 and f.filled.iloc[0]
    assert f.net.iloc[0] == pytest.approx(25 * (.05 - .07 * .95 * .05), abs=2e-4)


def test_access_log_refuses_repeats_and_unplanned_looks(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "config_hash", lambda: "h")
    log = ExperimentAccessLog(tmp_path / "a.jsonl")
    cfg = {"accrual_looks": [{"look": 1, "min_days": 40, "min_games": 250}]}
    with pytest.raises(SystemExit):
        M.open_confirm(1, cfg, log, 50, 300)                 # not before the first run
    log.record(M.open_confirm(0, cfg, log, 10, 80), "h", "x")
    with pytest.raises(SealedTestReused):
        M.open_confirm(0, cfg, log, 10, 80)
    with pytest.raises(SystemExit):
        M.open_confirm(2, cfg, log, 50, 300)
    with pytest.raises(SystemExit):
        M.open_confirm(1, cfg, log, 20, 300)
    log.record(M.open_confirm(1, cfg, log, 40, 250), "h", "x")
    with pytest.raises(SealedTestReused):
        M.open_confirm(1, cfg, log, 60, 400)


def test_verdict_words():
    cfg = {"verdict": {"min_days": 8, "min_games": 40}}
    b = dict(mean=.4, lo=.1, hi=.6, days=9, games=60)
    assert M.verdict(b, .2, .25, cfg).startswith("holds")
    assert M.verdict(dict(b, days=7), .2, .25, cfg).startswith("inconclusive")
    assert M.verdict(b, -.1, .25, cfg).startswith("inconclusive")
    assert M.verdict(dict(b, mean=-.1, lo=-1), -.2, .25, cfg) == "fails"


def test_encompassing_recovers_a_model_that_only_repeats_the_price():
    rng = np.random.default_rng(1)
    n = 6000
    z = rng.normal(0, 1.5, n)
    y = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(int)
    px = np.round(1e4 / (1 + np.exp(-z)))
    pm = 1 / (1 + np.exp(-(z + rng.normal(0, .7, n))))
    r = pd.DataFrame(dict(ev=np.arange(n), day=np.arange(n) % 40, y=y, bid=px - 50, ask=px + 50, p=pm, per=4))
    e = M.encompass(r, 200)
    assert e["subsumed"] and e["coef_price"] == pytest.approx(1, abs=.2)
