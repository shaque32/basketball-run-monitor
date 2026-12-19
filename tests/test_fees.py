"""FEES acceptance checks (runmon/fees.py)."""
import pytest

from runmon.fees import (FlatPerContractFee, KalshiFeeEntry, KalshiTakerFee, OrderFeeState, fee_from_config)

from helpers import T0


def test_kalshi_documented_example_one_contract_at_5_5_cents():
    # Test inputs: 1 contract (qty_centi=100) bought at $0.055 (550 pips), non-direct member grid $0.01.
    m = KalshiTakerFee(grid_micro=10_000)
    r = m.fill(OrderFeeState(), "buy", 550, 100, T0)
    assert r.trade_fee == 3639          # ceil(0.07 * 0.055 * 0.945 * 1e6) = ceil(3638.25)
    assert r.rounding_fee == 1361       # balance change -58639 floors to -60000
    assert r.rebate == 0
    assert r.net_fee == 5000
    assert r.cash_change == -60000      # -55000 notional - 5000 net fee


def test_rounding_accumulator_rebates_in_whole_grid_steps():
    # Test inputs: 5 contracts at 20c, $0.01 grid. Each fill: trade fee 56000, rounding fee 4000.
    m = KalshiTakerFee(grid_micro=10_000)
    st = OrderFeeState()
    r1 = m.fill(st, "buy", 2000, 500, T0)
    r2 = m.fill(st, "buy", 2000, 500, T0)
    assert (r1.trade_fee, r1.rounding_fee, r1.rebate, r1.net_fee) == (56_000, 4_000, 0, 60_000)
    assert (r2.rounding_fee, r2.rebate, r2.net_fee) == (4_000, 0, 60_000)
    assert st.acc == 8_000
    r3 = m.fill(st, "buy", 2000, 500, T0)
    assert r3.rounding_fee == 4_000
    assert r3.rebate == 10_000          # accumulated 12_000 -> one whole grid step back
    assert r3.net_fee == 50_000
    assert r3.cash_change == -1_000_000 - 50_000
    assert st.acc == 2_000
    # the rebated fill's cash change is itself on the grid
    assert r3.cash_change % 10_000 == 0


def test_rebate_never_makes_net_fee_negative_and_totals_are_conserved():
    m = KalshiTakerFee(grid_micro=10_000)
    st = OrderFeeState()
    tot_net = tot_trade = 0
    for price, qty in [(2000, 500), (100, 100), (9900, 100), (9900, 100), (50, 100), (5000, 100), (550, 100),
                       (550, 100), (3333, 7), (2500, 1), (7777, 13)] * 3:
        for action in ("buy", "sell"):
            r = m.fill(st, action, price, qty, T0)
            assert r.net_fee >= 0
            assert r.rebate >= 0 and r.rebate % 10_000 == 0
            assert r.rebate <= r.trade_fee + r.rounding_fee
            assert r.cash_change % 10_000 == 0
            tot_net += r.net_fee
            tot_trade += r.trade_fee
    assert st.acc >= 0   # may exceed one grid step: the rebate is capped by each fill's own fee
    assert tot_net == tot_trade + st.acc   # whatever was not rebated is still owed in the accumulator


def test_rebate_is_capped_by_the_fill_fee():
    # Tiny trade fee (1 centi-contract at 1 cent) cannot absorb a large accumulated rounding balance.
    m = KalshiTakerFee(grid_micro=10_000)
    st = OrderFeeState(acc=95_000)
    r = m.fill(st, "buy", 100, 1, T0)
    assert r.net_fee >= 0
    assert r.rebate <= r.trade_fee + r.rounding_fee


def test_direct_member_grid_ten_contracts_at_50_cents():
    m = KalshiTakerFee(grid_micro=100)
    r = m.fill(OrderFeeState(), "buy", 5000, 1000, T0)
    assert r.trade_fee == 175_000       # 0.07 * 10 * 0.5 * 0.5 = $0.175
    assert r.rounding_fee == 0 and r.rebate == 0 and r.net_fee == 175_000
    assert r.cash_change == -5_000_000 - 175_000


def test_buy_and_sell_fee_symmetric_at_same_price():
    for grid in (100, 10_000):
        m = KalshiTakerFee(grid_micro=grid)
        for price in (500, 2500, 5000, 7300, 9900):
            b = m.fill(OrderFeeState(), "buy", price, 1000, T0)
            s = m.fill(OrderFeeState(), "sell", price, 1000, T0)
            assert b.trade_fee == s.trade_fee
    m = KalshiTakerFee(grid_micro=100)
    b = m.fill(OrderFeeState(), "buy", 5000, 1000, T0)
    s = m.fill(OrderFeeState(), "sell", 5000, 1000, T0)
    assert b.net_fee == s.net_fee == 175_000
    assert b.cash_change == -(5_000_000 + 175_000) and s.cash_change == 5_000_000 - 175_000


def test_fee_is_symmetric_in_p_and_one_minus_p():
    m = KalshiTakerFee(grid_micro=100)
    for p in (100, 1234, 3200, 4999):
        assert m.model_fee_micro(p, 700, T0) == m.model_fee_micro(10_000 - p, 700, T0)


def test_fee_rounds_up_never_down():
    m = KalshiTakerFee(grid_micro=100)
    assert m.model_fee_micro(550, 100, T0) == 3639      # 3638.25 rounds up
    assert m.model_fee_micro(5000, 100, T0) == 17_500   # exact value is unchanged
    assert m.model_fee_micro(1, 1, T0) == 1             # any positive fee costs at least one micro


def test_fee_schedule_picks_entry_in_force_at_fill_time():
    t1 = T0 + 1_000
    m = KalshiTakerFee(schedule=[KalshiFeeEntry(T0, 7, 100), KalshiFeeEntry(t1, 3, 100)], grid_micro=100)
    assert m.model_fee_micro(5000, 1000, T0) == 175_000
    assert m.model_fee_micro(5000, 1000, t1 - 1) == 175_000
    assert m.model_fee_micro(5000, 1000, t1) == 75_000          # 0.03 * 10 * 0.25
    assert m.model_fee_micro(5000, 1000, t1 + 10 ** 12) == 75_000
    # order of the list does not matter
    m2 = KalshiTakerFee(schedule=[KalshiFeeEntry(t1, 3, 100), KalshiFeeEntry(T0, 7, 100)], grid_micro=100)
    assert m2.model_fee_micro(5000, 1000, T0 + 5) == 175_000
    assert m2.fill(OrderFeeState(), "buy", 5000, 1000, t1).net_fee == 75_000


def test_fee_schedule_multiplier_applies():
    m = KalshiTakerFee(schedule=[KalshiFeeEntry(0, 7, 100, 1, 2)], grid_micro=100)
    assert m.model_fee_micro(5000, 1000, T0) == 87_500


def test_fee_schedule_raises_before_first_entry():
    m = KalshiTakerFee(schedule=[KalshiFeeEntry(T0 + 100), KalshiFeeEntry(T0 + 200, 3, 100)])
    with pytest.raises(ValueError):
        m.fill(OrderFeeState(), "buy", 5000, 100, T0 + 99)
    with pytest.raises(ValueError):
        m.entry_at(T0)
    assert m.entry_at(T0 + 100).taker_num == 7


def test_flat_per_contract_fee():
    f = FlatPerContractFee(10_000)       # 1 cent per contract per leg
    b = f.fill(OrderFeeState(), "buy", 3200, 100, T0)
    s = f.fill(OrderFeeState(), "sell", 3300, 100, T0)
    assert (b.net_fee, b.cash_change) == (10_000, -320_000 - 10_000)
    assert (s.net_fee, s.cash_change) == (10_000, 330_000 - 10_000)
    assert f.fill(OrderFeeState(), "buy", 3200, 250, T0).net_fee == 25_000
    assert f.fill(OrderFeeState(), "buy", 3200, 50, T0).net_fee == 5_000
    z = FlatPerContractFee(0).fill(OrderFeeState(), "buy", 3200, 100, T0)
    assert z.net_fee == 0 and z.cash_change == -320_000


def test_fee_from_config():
    k = fee_from_config({"kind": "kalshi_taker", "grid_micro": 10_000,
                         "schedule": [{"effective_ns": 5, "taker_num": 7, "taker_den": 100}]})
    assert isinstance(k, KalshiTakerFee) and k.grid_micro == 10_000 and k.schedule[0].effective_ns == 5
    f = fee_from_config({"kind": "flat", "per_contract_micro": 10_000})
    assert isinstance(f, FlatPerContractFee) and f.per_contract_micro == 10_000
    with pytest.raises(ValueError):
        fee_from_config({"kind": "nope"})
    assert k.describe()["grid_micro"] == 10_000
