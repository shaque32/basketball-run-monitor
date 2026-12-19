"""Regression tests from the independent market-execution review (2026-12-19).

Each test pins one way a simulated fill, fee or timing could be better than what a real order would have
received. All prices, sizes and times are TEST INPUTS of hand-built fixtures (origin "fixture"), not market facts.
"""
from runmon.book import BookLiquidity, PrintLiquidity
from runmon.core import NS
from runmon.execution import ExecConfig, PaperBroker
from runmon.fees import FlatPerContractFee, KalshiTakerFee, OrderFeeState

from helpers import T0, TICKER, rec, snap

S = NS
G = "FIX-1"
BIG = 100_000
DECISION = T0 + 100 * S


def T(t_s):
    return T0 + int(round(t_s * S))


def cfg(**kw):
    base = dict(lot_centi=100, hold_ns=120 * S, human_reaction_ns=0, outbound_ns=S // 4, confirm_ns=S // 4,
                capital_micro=1_000_000_000, max_open_positions=8, tick_pips=100)
    base.update(kw)
    return ExecConfig(**base)


def book(f, t_from=90, t_to=400, step=1.0, ended=True, **kw):
    lq = BookLiquidity("snapshot", 10 * S, **kw)
    t = t_from
    while t <= t_to:
        b, a = f(t)
        lq.on_record(rec("book", T(t), snap(b, a)))
        t += step
    if ended:
        lq.ended_ns = T(t_to)
    return lq


def trade(t_s, yes_price, count, taker):
    return rec("trade", T(t_s), {"ticker": TICKER, "yes_price": yes_price, "count": count, "taker_side": taker,
                                 "block": False}, src_ts_ns=T(t_s))


def tape(*trades, ended=None, **kw):
    pl = PrintLiquidity(**kw)
    for t in trades:
        pl.on_record(t)
    pl.ended_ns = None if ended is None else T(ended)
    return pl


# ------------------------------------------------------------------ book mode: a vanished offer must not fill
def test_status_record_is_not_a_second_witness_for_a_vanished_offer():
    """An `active` status record carries no book. It must not act as the poll "after" the order arrived.

    Polls: offer 32c at t=0, gone (39c) at t=2. A status record (still active) is logged at t=1. An order that
    arrives at t=0.5 is bracketed by the polls at 0 and 2, and the second no longer has the offer: no fill.
    """
    lq = BookLiquidity("snapshot", 10 * S)
    lq.on_record(rec("book", T(0), snap([(3100, BIG)], [(3200, BIG)])))
    lq.on_record(rec("status", T(1), {"ticker": TICKER, "status": "active", "result": None}))
    lq.on_record(rec("book", T(2), snap([(3100, BIG)], [(3900, BIG)])))
    lq.on_record(rec("book", T(4), snap([(3100, BIG)], [(3900, BIG)])))
    tk = lq.take("home", "buy", T(0.5), 100, 3200)
    assert tk.status == "none" and tk.reason == "offer_above_cap"
    assert tk.fills == []


def test_status_record_does_not_refresh_the_age_of_an_old_book():
    """A book last polled 12 s ago is stale even if a status record arrived in between."""
    lq = BookLiquidity("snapshot", 10 * S)
    lq.on_record(rec("book", T(0), snap([(3100, BIG)], [(3200, BIG)])))
    lq.on_record(rec("status", T(8), {"ticker": TICKER, "status": "active", "result": None}))
    q = lq.quote("home", T(12))
    assert q.valid is False and q.reason == "stale"
    lq.ended_ns = T(30)
    assert lq.take("home", "buy", T(12), 100, 3200).status == "unknown"


def test_offer_that_vanished_and_came_back_between_polls_fills_only_what_both_polls_show():
    """Documents the limit of 2-second polling: the rule cannot see inside the gap. What it must do is take the
    smaller size and the worse price of the two polls, never the better of either."""
    lq = BookLiquidity("snapshot", 10 * S)
    lq.on_record(rec("book", T(0), snap([(3100, BIG)], [(3200, 500), (3300, BIG)])))
    lq.on_record(rec("book", T(2), snap([(3100, BIG)], [(3200, 40), (3300, BIG)])))
    tk = lq.take("home", "buy", T(1), 100, 3200)
    assert tk.status == "partial" and tk.fills == [(3200, 40)]
    tk = lq.take("home", "buy", T(1), 100, 3300)
    assert tk.status == "filled" and tk.fills == [(3200, 40), (3300, 60)]       # the worse of the two walks


def test_inbound_bound_makes_the_after_poll_strictly_later_than_the_arrival():
    """REST books carry no exchange time. With `inbound_ns` set to the measured upper bound of staleness, a poll
    received 0.5 s after the arrival but possibly describing the book 1 s earlier is not accepted as "after"."""
    def feed(lq):
        lq.on_record(rec("book", T(0), snap([(3100, BIG)], [(3200, BIG)])))
        lq.on_record(rec("book", T(2), snap([(3100, BIG)], [(3200, BIG)])))    # may show the book as of t=1
        lq.on_record(rec("book", T(4), snap([(3100, BIG)], [(3900, BIG)])))    # the offer is gone
        lq.on_record(rec("book", T(6), snap([(3100, BIG)], [(3900, BIG)])))
    naive = BookLiquidity("snapshot", 10 * S, inbound_ns=0)
    feed(naive)
    assert naive.take("home", "buy", T(1.5), 100, 3200).status == "filled"      # the optimistic reading
    careful = BookLiquidity("snapshot", 10 * S, inbound_ns=1 * S)
    feed(careful)
    tk = careful.take("home", "buy", T(1.5), 100, 3200)
    assert tk.status == "none" and tk.reason == "offer_above_cap"


# ------------------------------------------------------------------ timing: confirmation delay
def flat_round_trip(confirm_ns=S // 4):
    def f(t):
        return ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([(3300, BIG)], [(3400, BIG)])
    b = PaperBroker(cfg(confirm_ns=confirm_ns), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)
    b.advance(G, book(f), T(10_000))
    assert a.state == "flat" and a.exit_done_ns == DECISION + S // 4 + 120 * S + S // 4
    return b, a


def test_game_is_not_free_until_the_flat_position_is_confirmed():
    """The exit fills at exchange time X. The trader learns it at X + confirm_ns, not at X."""
    b, a = flat_round_trip()
    x = a.exit_done_ns
    assert b.busy(G, x + S // 10) is True
    early = b.submit_entry(G, "d2", "home", 3400, x + S // 10)
    assert early.state == "rejected" and early.reason == "game_exposure_outstanding"
    assert b.busy(G, x + S // 4) is False
    ok = b.submit_entry(G, "d3", "home", 3400, x + S // 4)
    assert ok.state == "entry_pending"


def test_no_fill_is_also_known_only_after_the_confirmation_delay():
    def f(t):
        return [(3100, BIG)], [(3900, BIG)]                 # the offer is above the cap: a miss
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)
    b.advance(G, book(f), T(10_000))
    assert a.state == "no_fill"
    assert b.submit_entry(G, "d2", "home", 3200, a.arrival_ns + S // 10).state == "rejected"
    assert b.submit_entry(G, "d3", "home", 3200, a.arrival_ns + S // 4).state == "entry_pending"


def test_confirm_delay_of_zero_keeps_the_old_behaviour():
    b, a = flat_round_trip(confirm_ns=0)
    assert b.busy(G, a.exit_done_ns) is False and b.busy(G) is False


# ------------------------------------------------------------------ fees: one accumulator per order
def test_each_exit_retry_is_a_new_order_with_its_own_rounding_accumulator():
    """Non-direct member grid ($0.01). Two separate one-contract sales at 30c each pay $0.02 in fees.

    Model fee 0.07 * 0.30 * 0.70 = $0.0147, proceeds $0.2853 floored to $0.28: net fee $0.02 per order. If the
    two sales were (wrongly) treated as one order, the second would get a $0.01 rebate from the accumulator.
    """
    fee = KalshiTakerFee(grid_micro=10_000)
    one = fee.fill(OrderFeeState(), "sell", 3000, 100, 0)
    assert one.net_fee == 20_000

    def f(t):
        if t < 200:
            return [(2900, BIG)], [(3000, BIG)]
        if t < 300:
            return [(3000, 100)], [(3900, BIG)]             # only one contract on the bid at the exit
        return [(3000, BIG)], [(3900, BIG)]
    b = PaperBroker(cfg(lot_centi=200), fee)
    a = b.submit_entry(G, "d", "home", 3000, DECISION)
    b.advance(G, book(f), T(10_000))
    assert a.state == "flat" and a.exit_class == "delayed"
    sells = [e for e in b.ledger if e.kind == "sell"]
    assert [e.qty for e in sells] == [100, 100]
    assert [e.fee for e in sells] == [20_000, 20_000]
    b.reconcile()


def test_fee_is_charged_on_the_fill_price_not_on_the_cap():
    def f(t):
        return ([(3000, BIG)], [(3100, BIG)]) if t < 200 else ([(3300, BIG)], [(3400, BIG)])
    fee = KalshiTakerFee(grid_micro=100)
    b = PaperBroker(cfg(lot_centi=1000), fee)
    a = b.submit_entry(G, "d", "home", 5000, DECISION)        # cap 50c, the offer is 31c
    b.advance(G, book(f), T(10_000))
    buy = [e for e in b.ledger if e.kind == "buy"][0]
    assert buy.price == 3100
    assert buy.fee == fee.fill(OrderFeeState(), "buy", 3100, 1000, 0).net_fee
    assert buy.fee != fee.fill(OrderFeeState(), "buy", 5000, 1000, 0).net_fee
    assert all(isinstance(e.cash_change, int) and isinstance(e.cash_after, int) for e in b.ledger)
    assert isinstance(a.net_micro, int)


# ------------------------------------------------------------------ settlement with an entry still unjudged
def test_settlement_after_the_order_arrived_but_before_any_evidence_is_unresolved_not_a_known_miss():
    """The order reached the exchange (arrival < settlement) and no liquidity evidence ever came. Whether it
    bought is unknown. It must not be booked as a known no-fill worth exactly zero."""
    pl = tape(trade(50, 4500, 100, "yes"))                    # nothing near the arrival, log not ended
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 4500, DECISION)
    b.advance(G, pl, T(101))
    assert a.state == "entry_pending"
    b.settle(G, "home", T(130))
    assert a.state == "entry_unresolved" and a.net_micro is None
    assert a.bound_worst_micro == -4500 * 100 and a.bound_best_micro == 10_000 * 100
    assert b.ledger == [] and not b.busy(G)


def test_settlement_before_the_order_arrives_is_still_a_known_no_fill():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 4500, DECISION)
    b.settle(G, "home", a.arrival_ns - 1)
    assert a.state == "no_fill" and a.reason == "market_closed_before_arrival" and a.net_micro == 0


# ------------------------------------------------------------------ print tier: frozen rule and the stress rule
def test_frozen_print_rule_is_unchanged_first_print_after_arrival():
    pl = tape(trade(8, 4600, 100, "yes"), trade(10.5, 4500, 100, "yes"), ended=100)
    tk = pl.take("home", "buy", T(9), 100, 4600)
    assert tk.status == "filled" and tk.fills == [(4500, 100)] and tk.t_ns == T(10.5)


def test_two_sided_stress_rule_never_improves_on_the_evidence_before_arrival():
    """Stress option (not the frozen rule): the offer must be evidenced on both sides of the arrival, the fill
    takes the worse price and the smaller size. A cheaper print that appears only after the arrival does not
    prove the order would have paid that price."""
    pl = tape(trade(8, 4600, 100, "yes"), trade(10.5, 4500, 60, "yes"), ended=100, match="two_sided")
    tk = pl.take("home", "buy", T(9), 100, 4600)
    assert tk.status == "partial" and tk.fills == [(4600, 60)]
    # the worse of the two is above the cap: a miss
    tk = pl.take("home", "buy", T(9), 100, 4500)
    assert tk.status == "none" and tk.reason == "offer_above_cap"
    # selling: the lower of the two bids
    pl = tape(trade(8, 4400, 100, "no"), trade(10, 4300, 100, "no"), ended=100, match="two_sided")
    assert pl.take("home", "sell", T(9), 100, None).fills == [(4300, 100)]
    pl = tape(trade(8, 4300, 100, "no"), trade(10, 4400, 100, "no"), ended=100, match="two_sided")
    assert pl.take("home", "sell", T(9), 100, None).fills == [(4300, 100)]
    # away exposure: prices convert after the comparison on the same resting orders
    pl = tape(trade(8, 4400, 100, "no"), trade(10, 4300, 100, "no"), ended=100, match="two_sided")
    assert pl.take("away", "buy", T(9), 100, 5700).fills == [(5700, 100)]      # worse (dearer) NO offer: 1 - 0.43


def test_two_sided_stress_rule_without_evidence_before_arrival_is_unknown():
    pl = tape(trade(1, 4500, 100, "yes"), trade(10, 4500, 100, "yes"), ended=100, match="two_sided")
    tk = pl.take("home", "buy", T(9), 100, 4600)               # the earlier print is 8 s old: outside the window
    assert tk.status == "unknown" and tk.reason == "no_print_before_arrival"
    pl = tape(trade(10, 4500, 100, "yes"), match="two_sided")   # log still open, nothing after yet
    assert pl.take("home", "buy", T(11), 100, 4600).status == "pending"


def test_unknown_print_match_rule_is_refused():
    import pytest

    with pytest.raises(ValueError):
        PrintLiquidity(match="best_of_both")


def test_dust_print_gives_a_dust_partial_not_a_full_lot():
    """A 0.01-contract print proves 0.01 contract. The attempt must report that size (it is not a ten-lot fill)."""
    pl = tape(trade(100.5, 4500, 1, "yes"), trade(100.5, 4500, 5000, "yes"), trade(221, 4400, 5000, "no"), ended=400)
    b = PaperBroker(cfg(lot_centi=1000), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 4500, DECISION)
    b.advance(G, pl, T(10_000))
    assert a.qty_bought == 1 and a.reason == "partial_entry"
    assert a.state == "flat" and a.net_micro == (4400 - 4500) * 1


# ------------------------------------------------------------------ break-even arithmetic from the fee schedule
def test_break_even_move_for_a_ten_lot_taker_round_trip():
    """Direct-member grid. Buy ten at the offer, sell ten at the bid 120 s later. With a 1c spread the bid has
    to rise 4c at 20c/80c and 5c at 35c/50c/65c before the round trip stops losing; one more cent with a 2c spread."""
    fee = KalshiTakerFee(grid_micro=100)

    def net(ask_c, exit_c):
        b = fee.fill(OrderFeeState(), "buy", ask_c * 100, 1000, 0)
        s = fee.fill(OrderFeeState(), "sell", exit_c * 100, 1000, 0)
        return b.cash_change + s.cash_change

    def need(ask_c, spread_c):
        m = 0
        while net(ask_c, ask_c - spread_c + m) < 0:
            m += 1
        return m

    assert [need(p, 1) for p in (20, 35, 50, 65, 80)] == [4, 5, 5, 5, 4]
    assert [need(p, 2) for p in (20, 35, 50, 65, 80)] == [5, 6, 6, 6, 5]
    assert net(50, 49) == -450_000                           # no move at 50c with a 1c spread: -$0.45 per ten
    assert net(50, 54) > 0 > net(50, 53)


def test_stress_rule_reaches_the_probe_through_game_state_and_the_default_stays_frozen():
    from runmon.state import GameState

    assert GameState("prints").tape.match == "first_after"
    st = GameState("prints", print_match="two_sided")
    assert st.liq is st.tape and st.tape.match == "two_sided"
