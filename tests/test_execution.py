"""EXECUTION acceptance checks (runmon/execution.py).

All prices, sizes and delays below are TEST INPUTS of hand-built fixtures (origin "fixture"), not market facts.
"""
import pytest

from runmon.book import BookLiquidity
from runmon.core import NS
from runmon.execution import ExecConfig, PaperBroker, ReconcileError, round_cap_to_tick
from runmon.fees import FlatPerContractFee, KalshiTakerFee, OrderFeeState

from helpers import T0, TICKER, rec, snap

S = NS
G = "FIX-1"
BIG = 100_000                      # a deep level (1000 contracts) so size never limits unless a test says so
DECISION = T0 + 100 * S


def T(t_s):
    return T0 + int(round(t_s * S))


def cfg(**kw):
    base = dict(lot_centi=100, hold_ns=120 * S, human_reaction_ns=0, outbound_ns=S // 4, capital_micro=1_000_000_000,
                max_open_positions=8, tick_pips=100)
    base.update(kw)
    return ExecConfig(**base)


def timeline(lq, t_from, t_to, f, step=1):
    """Snapshots every `step` seconds; f(t) -> (yes_bids, yes_asks)."""
    t = t_from
    while t <= t_to:
        b, a = f(t)
        lq.on_record(rec("book", T(t), snap(b, a)))
        t += step


def liq_with(f, t_from=90, t_to=400, ended=True, max_age_s=10):
    lq = BookLiquidity("snapshot", max_age_s * S)
    timeline(lq, t_from, t_to, f)
    if ended:
        lq.ended_ns = T(t_to)
    return lq


def required_book(t):
    """REQUIRED FIXTURE (test inputs): offer 32c until the exit, then bid 33c / ask 39c (displayed mid 36c)."""
    if t < 200:
        return [(3100, BIG)], [(3200, BIG)]
    return [(3300, BIG)], [(3900, BIG)]


def run_to_end(b, lq, game=G):
    b.advance(game, lq, T(10_000))
    b.reconcile()


def one_contract_round_trip(fee, **cfgkw):
    b = PaperBroker(cfg(**cfgkw), fee)
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)         # buy ONE contract (100 centi), cap 32c
    assert a.state == "entry_pending"
    run_to_end(b, liq_with(required_book))
    return b, a


# ------------------------------------------------------------------ the required fixture
def test_required_fixture_zero_fee_gross_profit_is_exactly_one_cent_at_the_bid_not_the_mid():
    b, a = one_contract_round_trip(FlatPerContractFee(0))
    assert a.state == "flat" and a.exit_class == "ordinary"
    assert a.entry_fills == [(3200, 100, a.arrival_ns)]
    assert [(p, q) for p, q, _ in a.exit_fills] == [(3300, 100)]    # sold at the 33c bid
    assert all(p != 3600 for p, _, _ in a.exit_fills)               # never the 36c displayed midpoint
    assert a.cost_micro == 320_000 and a.proceeds_micro == 330_000
    assert a.net_micro == 10_000                                    # exactly 1 cent
    assert b.cash == b.cfg.capital_micro + 10_000


def test_required_fixture_with_two_cent_total_charge_is_a_one_cent_loss():
    # synthetic charge: FlatPerContractFee 1 cent per contract per leg = 2 cents round trip
    b, a = one_contract_round_trip(FlatPerContractFee(10_000))
    assert a.state == "flat"
    assert a.fees_micro == 20_000
    assert a.net_micro == -10_000
    assert b.cash == b.cfg.capital_micro - 10_000
    assert [e.fee for e in b.ledger] == [10_000, 10_000]


def test_required_fixture_second_branch_offer_vanishes_and_cap_forbids_the_next_one():
    # 32c offer is gone before arrival, best offer is 35c, cap is 32c
    def f(t):
        return [(3100, BIG)], [(3500, BIG)]
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)
    run_to_end(b, liq_with(f))
    assert a.state == "no_fill" and a.reason == "offer_above_cap"
    assert a.qty_bought == 0 and a.entry_fills == [] and a.net_micro == 0
    assert b.cash == b.cfg.capital_micro and b.ledger == []
    assert b.busy(G) is False


def test_offer_present_before_arrival_but_gone_after_is_not_filled():
    def f(t):
        return [(3100, BIG)], [(3200, BIG)] if t <= 100 else [(3500, BIG)]
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)         # arrival at 100.25, between the snapshots
    run_to_end(b, liq_with(f))
    assert a.state == "no_fill" and a.reason == "offer_above_cap" and b.ledger == []


def test_kalshi_fee_applied_on_both_legs_and_settlement_carries_none():
    fee = KalshiTakerFee(grid_micro=100)
    b, a = one_contract_round_trip(fee)
    # one contract: trade fee 0.07*P*(1-P) = 15_232 at 32c and 15_477 at 33c; on the $0.0001 grid the
    # balance change floors to 68 and 23 micro of rounding fee, so the net fees are 15_300 and 15_500
    r_buy = fee.fill(OrderFeeState(), "buy", 3200, 100, DECISION)
    r_sell = fee.fill(OrderFeeState(), "sell", 3300, 100, DECISION)
    assert (r_buy.trade_fee, r_buy.net_fee, r_sell.trade_fee, r_sell.net_fee) == (15_232, 15_300, 15_477, 15_500)
    buy_fee, sell_fee = 15_300, 15_500
    assert [e.kind for e in b.ledger] == ["buy", "sell"]
    assert [e.fee for e in b.ledger] == [buy_fee, sell_fee]
    assert a.fees_micro == buy_fee + sell_fee and a.net_micro == 10_000 - buy_fee - sell_fee
    assert b.ledger[0].cash_change == -320_000 - buy_fee
    assert b.ledger[1].cash_change == 330_000 - sell_fee
    # a unit held to settlement pays $1 / $0 with no fee at all
    for winner, pay in (("home", 1_000_000), ("away", 0)):
        b2 = PaperBroker(cfg(), fee)
        a2 = b2.submit_entry(G, "d", "home", 3200, DECISION)
        lq = liq_with(lambda t: ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([], [(3900, BIG)]))
        b2.advance(G, lq, T(10_000))
        assert a2.state == "exit_pending"
        b2.settle(G, winner, T(500))
        b2.reconcile()
        s = b2.ledger[-1]
        assert s.kind == "settle" and s.fee == 0 and s.cash_change == pay and s.price == (10_000 if pay else 0)
        assert a2.fees_micro == buy_fee            # only the entry leg was charged
        assert a2.net_micro == pay - 320_000 - buy_fee


# ------------------------------------------------------------------ delays
def test_delays_are_applied_exactly_once():
    class Spy:
        def __init__(self, inner):
            self.inner, self.calls = inner, []

        def take(self, side, action, at_ns, qty, limit):
            self.calls.append((action, at_ns))
            return self.inner.take(side, action, at_ns, qty, limit)

        def __getattr__(self, k):
            return getattr(self.inner, k)

    c = cfg(human_reaction_ns=2 * S, outbound_ns=S // 4, hold_ns=120 * S)
    b = PaperBroker(c, FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)
    assert a.arrival_ns == DECISION + 2 * S + S // 4 == a.decision_ns + c.human_reaction_ns + c.outbound_ns
    spy = Spy(liq_with(required_book))
    b.advance(G, spy, T(10_000))
    buys = [t for act, t in spy.calls if act == "buy"]
    sells = [t for act, t in spy.calls if act == "sell"]
    assert buys == [a.arrival_ns]
    assert a.fill_ns == a.arrival_ns                                 # fill time = time of the evidence used
    assert a.exit_start_ns == a.fill_ns + c.hold_ns
    assert sells == [a.fill_ns + c.hold_ns + c.outbound_ns]          # human reaction is not applied again on exit
    assert a.state == "flat"


def test_advance_never_looks_at_evidence_after_now():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)
    lq = liq_with(required_book)
    b.advance(G, lq, a.arrival_ns - 1)
    assert a.state == "entry_pending" and b.ledger == []
    b.advance(G, lq, a.arrival_ns)
    assert a.state == "open" and len(b.ledger) == 1                  # entry fills, exit not yet due
    b.advance(G, lq, a.exit_next_ns - 1)
    assert a.state == "open" and len(b.ledger) == 1
    b.advance(G, lq, a.exit_next_ns)
    assert a.state == "flat"


def test_incremental_feeding_pends_until_next_snapshot_then_resolves():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3200, DECISION)
    lq = BookLiquidity("snapshot", 10 * S)
    states = []
    for t in range(95, 260):
        bids, asks = required_book(t)
        lq.on_record(rec("book", T(t), snap(bids, asks)))
        b.advance(G, lq, T(t))
        b.reconcile()
        states.append(a.state)
    assert states[0] == "entry_pending"
    assert states[-1] == "flat" and a.net_micro == 10_000


# ------------------------------------------------------------------ caps and exposure
def test_cap_rounds_down_to_tick():
    assert round_cap_to_tick(3299, 100) == 3200
    assert round_cap_to_tick(3200, 100) == 3200
    assert round_cap_to_tick(3201, 100) == 3200
    assert round_cap_to_tick(99, 100) == 0
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d1", "home", 3299, DECISION)
    assert a.cap_pips == 3200
    # the rounded cap is what the book is held to: a 3250 offer is above the cap
    run_to_end(b, liq_with(lambda t: ([(3100, BIG)], [(3250, BIG)])))
    assert a.state == "no_fill" and a.reason == "offer_above_cap"
    assert PaperBroker(cfg(), FlatPerContractFee(0)).submit_entry(G, "d", "home", 50, DECISION).reason == "bad_cap"


def test_bad_inputs_are_rejected():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    assert b.submit_entry(G, "d", "sideways", 3200, DECISION).reason == "bad_side"
    assert b.submit_entry(G, "d", "home", 10_000, DECISION).reason == "bad_cap"
    assert b.busy(G) is False and b.ledger == []


def test_one_outstanding_attempt_per_game_no_stacking_no_reversing():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a1 = b.submit_entry(G, "d1", "home", 3200, DECISION)
    a2 = b.submit_entry(G, "d2", "home", 3200, DECISION + S)         # stacking
    a3 = b.submit_entry(G, "d3", "away", 6800, DECISION + 2 * S)     # reversing before flat
    assert a1.state == "entry_pending"
    for a in (a2, a3):
        assert a.state == "rejected" and a.reason == "game_exposure_outstanding" and a.net_micro is None
    assert b.open_count() == 1
    run_to_end(b, liq_with(required_book))
    assert a1.state == "flat"
    assert sum(e.qty for e in b.ledger if e.kind == "buy") == 100     # only one lot was ever bought
    # once flat the game is free again
    a4 = b.submit_entry(G, "d4", "away", 6800, T(300))
    assert a4.state == "entry_pending"


def test_exposure_is_also_blocked_while_holding_a_position():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    b.submit_entry(G, "d1", "home", 3200, DECISION)
    lq = liq_with(required_book)
    b.advance(G, lq, T(150))
    assert b.busy(G) and b.inv[(G, "home")] == 100
    again = b.submit_entry(G, "d2", "home", 3200, T(150))
    assert again.reason == "game_exposure_outstanding"
    assert b.inv[(G, "home")] == 100


def test_portfolio_cap():
    b = PaperBroker(cfg(max_open_positions=2), FlatPerContractFee(0))
    assert b.submit_entry("g1", "d", "home", 3200, DECISION).state == "entry_pending"
    assert b.submit_entry("g2", "d", "home", 3200, DECISION).state == "entry_pending"
    a3 = b.submit_entry("g3", "d", "home", 3200, DECISION)
    assert a3.state == "rejected" and a3.reason == "portfolio_cap"
    assert b.open_count() == 2
    # a resolved game frees a slot
    b.advance("g1", liq_with(required_book), T(10_000))
    assert b.open_count() == 1
    assert b.submit_entry("g3", "d", "home", 3200, T(300)).state == "entry_pending"


def test_insufficient_capital_is_rejected():
    # cap*lot*1.1 = 3200*100*1.1 = 352_000 micro is needed
    b = PaperBroker(cfg(capital_micro=351_999), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    assert a.state == "rejected" and a.reason == "insufficient_capital"
    assert b.busy(G) is False
    ok = PaperBroker(cfg(capital_micro=352_000), FlatPerContractFee(0)).submit_entry(G, "d", "home", 3200, DECISION)
    assert ok.state == "entry_pending"


# ------------------------------------------------------------------ partial and multi-level exits
def test_partial_entry_then_exit_sells_only_what_was_bought():
    def f(t):
        if t < 200:
            return [(3100, BIG)], [(3200, 60)]            # only 0.60 contract offered
        return [(3300, BIG)], [(3900, BIG)]
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, liq_with(f))
    assert a.qty_bought == 60 and a.state == "flat"
    assert a.qty_sold == 60 and a.qty_open == 0
    assert [(e.kind, e.qty) for e in b.ledger] == [("buy", 60), ("sell", 60)]
    assert b.inv[(G, "home")] == 0
    assert a.net_micro == 60 * 3300 - 60 * 3200 == 6_000


def test_exit_walks_depth_across_two_bid_levels():
    def f(t):
        if t < 200:
            return [(3100, BIG)], [(3200, BIG)]
        return [(3300, 60), (3250, 100)], [(3900, BIG)]
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, liq_with(f))
    assert a.state == "flat" and a.exit_class == "ordinary"
    assert [(p, q) for p, q, _ in a.exit_fills] == [(3300, 60), (3250, 40)]
    assert a.proceeds_micro == 60 * 3300 + 40 * 3250
    assert a.net_micro == 60 * 3300 + 40 * 3250 - 3200 * 100


def test_exit_partial_then_retry_at_next_liquidity_is_delayed():
    def f(t):
        if t < 200:
            return [(3100, BIG)], [(3200, BIG)]
        if t < 300:
            return [(3300, 30)], [(3900, BIG)]            # only 0.30 contract on the bid
        return [(3000, BIG)], [(3900, BIG)]
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, liq_with(f))
    assert a.state == "flat" and a.exit_class == "delayed" and a.n_exit_tries >= 2
    assert sum(q for _, q, _ in a.exit_fills) == 100 and a.qty_sold == 100
    assert a.exit_fills[0][:2] == (3300, 30)
    assert [q for _, q, _ in a.exit_fills] == [30, 30, 30, 10]  # each retry takes what the visible bid supports
    times = [t for _, _, t in a.exit_fills]
    assert times == sorted(times) and times[1] > times[0]


def test_exit_with_no_bids_retries_at_next_snapshot_with_bids_and_is_delayed():
    def f(t):
        if t < 200:
            return [(3100, BIG)], [(3200, BIG)]
        if t < 300:
            return [], [(3900, BIG)]                            # nobody bids during the hold's end
        return [(2800, BIG)], [(3900, BIG)]
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, liq_with(f))
    assert a.state == "flat" and a.exit_class == "delayed"
    assert a.exit_fills[0][0] == 2800 and a.exit_fills[0][2] >= T(300)
    assert a.exit_fills[0][2] == T(300) + S // 4                # first bid snapshot + outbound latency again
    assert a.net_micro == 2800 * 100 - 3200 * 100
    assert b.summary()["delayed_exits"] == 1


def test_stranded_until_settlement_pays_one_dollar_or_zero():
    def f(t):
        return ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([], [(3900, BIG)])
    for winner, pay, net in (("home", 10_000, 10_000 * 100 - 320_000), ("away", 0, -320_000)):
        b = PaperBroker(cfg(), FlatPerContractFee(0))
        a = b.submit_entry(G, "d", "home", 3200, DECISION)
        lq = liq_with(f)
        b.advance(G, lq, T(10_000))
        assert a.state == "exit_pending" and a.qty_open == 100 and b.busy(G)
        res = b.settle(G, winner, T(500))
        b.reconcile()
        assert res is a and a.state == "settled" and a.exit_class == "forced_settlement"
        assert a.qty_settled == 100 and a.qty_open == 0 and a.net_micro == net
        assert b.ledger[-1].kind == "settle" and b.ledger[-1].price == pay and b.inv[(G, "home")] == 0
        assert b.summary()["forced_settlement"] == 1 and b.busy(G) is False


def test_settlement_of_away_exposure_pays_when_away_wins():
    def f(t):
        return ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([(3100, BIG)], [])
    # away exposure: buy NO at 1 - yes_bid = 6900 cap; held to settlement with no yes asks
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "away", 6900, DECISION)
    lq = liq_with(lambda t: ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([(3100, BIG)], []))
    b.advance(G, lq, T(10_000))
    assert a.qty_bought == 100 and a.entry_fills[0][0] == 6900
    b.settle(G, "away", T(500))
    b.reconcile()
    assert a.state == "settled" and a.settle_micro == 10_000 * 100 and a.net_micro == 1_000_000 - 690_000


def test_settlement_with_unknown_result_is_unresolved_not_a_scratch():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    b.advance(G, liq_with(lambda t: ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([], [])), T(10_000))
    b.settle(G, None, T(500))
    b.reconcile()
    assert a.state == "exit_unresolved" and a.net_micro is None and a.qty_unresolved == 100


def test_settle_before_entry_arrival_is_a_no_fill_and_settle_without_attempt_is_none():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    assert b.settle(G, "home", T(1)) is None
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    b.settle(G, "home", T(100.1))      # before the order's arrival at T(100.25); later is unresolved (test_regress_exec)
    assert a.state == "no_fill" and a.reason == "market_closed_before_arrival" and b.ledger == []


# ------------------------------------------------------------------ outages and unknowns
def gap_at(lq, t_s):
    lq.on_record(rec("gap", T(t_s), {"ticker": TICKER, "reason": "ws_disconnect"}))


def test_recording_outage_across_the_exit_is_unresolved_with_bounds_not_a_scratch():
    lq = BookLiquidity("snapshot", 10 * S)
    timeline(lq, 90, 210, required_book)
    gap_at(lq, 215)                                           # exit arrival is 220.5, inside the outage
    timeline(lq, 230, 400, required_book)
    lq.ended_ns = T(400)
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, lq)
    assert a.state == "exit_unresolved" and a.reason == "gap" and a.exit_class == "unresolved"
    assert a.net_micro is None
    assert a.bound_worst_micro == -320_000                     # the lot paid nothing
    assert a.bound_best_micro == -320_000 + 100 * 10_000       # the lot paid out in full
    assert a.bound_worst_micro < a.bound_best_micro
    assert a.qty_bought == 100 and a.qty_sold == 0 and a.qty_unresolved == 100 and a.qty_open == 0
    assert a.resolved and b.busy(G) is False
    s = b.summary()
    assert s["exit_unresolved"] == 1
    assert s["no_fill"] == 0 and s["forced_settlement"] == 0 and s["delayed_exits"] == 0
    assert s["net_micro"] == 0                                 # not counted as a scratch (or any result)
    assert b.inv[(G, "home")] == 0


def test_silence_across_the_exit_is_also_unresolved():
    lq = BookLiquidity("snapshot", 10 * S)
    timeline(lq, 90, 205, required_book)
    timeline(lq, 240, 400, required_book)                     # 35 s of silence over the exit
    lq.ended_ns = T(400)
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, lq)
    assert a.state == "exit_unresolved" and a.net_micro is None and a.reason == "stale"


def test_outage_with_fee_bounds_include_entry_fee():
    fee = FlatPerContractFee(10_000)
    lq = BookLiquidity("snapshot", 10 * S)
    timeline(lq, 90, 210, required_book)
    gap_at(lq, 215)
    timeline(lq, 230, 300, required_book)
    lq.ended_ns = T(300)
    b = PaperBroker(cfg(), fee)
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, lq)
    assert a.bound_worst_micro == -320_000 - 10_000
    assert a.bound_best_micro == -320_000 - 10_000 + 1_000_000


def test_unknown_entry_is_entry_unresolved_not_no_fill():
    lq = BookLiquidity("snapshot", 10 * S)
    timeline(lq, 90, 99, required_book)
    gap_at(lq, 100)                                           # arrival 100.25 falls in the outage
    timeline(lq, 110, 300, required_book)
    lq.ended_ns = T(300)
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, lq)
    assert a.state == "entry_unresolved" and a.reason == "gap"
    assert a.net_micro is None and a.qty_bought == 0 and b.ledger == []
    assert a.bound_worst_micro == -320_000 and a.bound_best_micro == 1_000_000
    assert b.cash == b.cfg.capital_micro
    s = b.summary()
    assert s["entry_unresolved"] == 1 and s["no_fill"] == 0 and b.busy(G) is False


def test_halted_market_at_arrival_is_a_no_fill():
    lq = BookLiquidity("snapshot", 10 * S)
    timeline(lq, 90, 99, required_book)
    lq.on_record(rec("status", T(100), {"ticker": TICKER, "status": "paused", "result": None}))
    timeline(lq, 101, 300, required_book)
    lq.ended_ns = T(300)
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, lq)
    assert a.state == "no_fill" and a.reason == "halted" and b.ledger == []
    assert b.summary()["no_fill"] == 1


def test_empty_book_at_arrival_is_a_no_fill():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, liq_with(lambda t: ([], [])))
    assert a.state == "no_fill" and a.reason == "empty_book"


def test_log_ending_without_bracketing_snapshot_is_unresolved_never_filled():
    lq = BookLiquidity("snapshot", 10 * S)
    timeline(lq, 90, 100, required_book)                      # nothing after the arrival at 100.25
    lq.ended_ns = T(100)
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    a = b.submit_entry(G, "d", "home", 3200, DECISION)
    run_to_end(b, lq)
    assert a.state == "entry_unresolved" and a.reason == "no_bracketing_snapshot" and b.ledger == []


# ------------------------------------------------------------------ ledger invariants
def _check_invariants(b):
    b.reconcile()
    assert b.cash == b.cfg.capital_micro + sum(e.cash_change for e in b.ledger)
    for e, nxt in zip(b.ledger, b.ledger[1:]):
        assert nxt.cash_after == e.cash_after + nxt.cash_change
    for a in b.attempts:
        assert a.qty_bought == a.qty_sold + a.qty_settled + a.qty_unresolved + a.qty_open
        led = [e for e in b.ledger if e.attempt_id == a.attempt_id]
        assert sum(e.qty for e in led if e.kind == "buy") == a.qty_bought
        assert sum(e.qty for e in led if e.kind == "sell") == a.qty_sold
        assert sum(e.qty for e in led if e.kind == "settle") == a.qty_settled
        if a.resolved:
            assert a.qty_open == 0                                    # every unit sold, settled or unresolved
        if a.state in ("flat", "settled"):
            assert a.qty_unresolved == 0 and a.net_micro is not None


def test_ledger_reconciles_after_every_action_and_cash_equals_capital_plus_changes():
    fee = KalshiTakerFee(grid_micro=10_000)
    b = PaperBroker(cfg(), fee)
    lq = liq_with(required_book, t_to=1000)
    b.submit_entry("g1", "d1", "home", 3200, DECISION)
    b.submit_entry("g2", "d2", "away", 6900, DECISION)
    b.submit_entry("g1", "d3", "home", 3200, DECISION)                # rejected
    for g in ("g1", "g2"):
        for now in (T(100), T(101), T(150), T(221), T(300)):
            b.advance(g, lq, now)
            _check_invariants(b)
    _check_invariants(b)
    assert b.ledger and all(a.resolved for a in b.attempts)
    assert b.cash == b.cfg.capital_micro + sum(e.cash_change for e in b.ledger)
    assert {a.state for a in b.attempts} <= {"flat", "rejected"}
    assert [a.state for a in b.attempts].count("flat") == 2


def test_reconcile_detects_a_tampered_cash_balance():
    b, a = one_contract_round_trip(FlatPerContractFee(0))
    b.cash += 1
    with pytest.raises(ReconcileError):
        b.reconcile()


def test_reconcile_detects_inventory_mismatch():
    b, a = one_contract_round_trip(FlatPerContractFee(0))
    b.inv[(G, "home")] += 1
    with pytest.raises(ReconcileError):
        b.reconcile()


def test_every_unit_is_sold_settled_or_unresolved_across_mixed_outcomes():
    b = PaperBroker(cfg(), FlatPerContractFee(0))
    # game 1: normal round trip
    b.submit_entry("g1", "d", "home", 3200, DECISION)
    b.advance("g1", liq_with(required_book), T(10_000))
    # game 2: stranded then settled
    b.submit_entry("g2", "d", "home", 3200, DECISION)
    lq2 = liq_with(lambda t: ([(3100, BIG)], [(3200, BIG)]) if t < 200 else ([], [(3900, BIG)]))
    b.advance("g2", lq2, T(10_000))
    b.settle("g2", "home", T(500))
    # game 3: outage across exit
    lq3 = BookLiquidity("snapshot", 10 * S)
    timeline(lq3, 90, 210, required_book)
    gap_at(lq3, 215)
    timeline(lq3, 230, 300, required_book)
    lq3.ended_ns = T(300)
    b.submit_entry("g3", "d", "home", 3200, DECISION)
    b.advance("g3", lq3, T(10_000))
    _check_invariants(b)
    assert [a.state for a in b.attempts] == ["flat", "settled", "exit_unresolved"]
    assert sum(a.qty_bought for a in b.attempts) == 300
    s = b.summary()
    assert s["fills"] == 3 and s["open"] == 0
    assert s["net_micro"] == b.attempts[0].net_micro + b.attempts[1].net_micro   # unresolved is excluded
