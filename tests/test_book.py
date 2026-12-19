"""BOOK acceptance checks (runmon/book.py and runmon/adapters/kalshi_norm.py)."""
import pytest

from runmon.adapters.kalshi_norm import DoubleNormalization, normalize_book, normalize_trade
from runmon.book import BookLiquidity, BookState, PrintLiquidity
from runmon.core import NS

from helpers import T0, TICKER, delta, rec, snap

S = NS


def liq(mode="snapshot", max_age_s=10, **kw):
    return BookLiquidity(mode, max_age_s * S, **kw)


def push(lq, t_s, payload, stream="book"):
    lq.on_record(rec(stream, T0 + int(t_s * S), payload))


def T(t_s):
    return T0 + int(t_s * S)


# ---------------------------------------------------------------- normalisation
RAW = {"orderbook_fp": {"yes_dollars": [["0.4000", "10.00"], ["0.4200", "5.00"]],
                        "no_dollars": [["0.5000", "3.00"], ["0.5500", "7.00"]]}}   # ascending, best last


def test_normalize_book_yes_ask_is_one_minus_best_no_bid():
    n = normalize_book(RAW, TICKER)
    assert n["normalized"] is True and n["kind"] == "snapshot" and n["ticker"] == TICKER
    assert n["yes_bids"] == [[4200, 500], [4000, 1000]]            # best first
    assert n["yes_asks"] == [[4500, 700], [5000, 300]]             # 1 - best NO bid (0.55) = 0.45
    assert n["yes_asks"][0][0] == 10_000 - 5500


def test_normalize_book_accepts_flat_and_orderbook_wrappers_and_drops_empty_levels():
    flat = {"yes_dollars": [["0.30", "0.00"], ["0.31", "1.00"]], "no_dollars": []}
    n = normalize_book(flat, TICKER)
    assert n["yes_bids"] == [[3100, 100]] and n["yes_asks"] == []
    assert normalize_book({"orderbook": flat}, TICKER)["yes_bids"] == [[3100, 100]]


def test_home_and_away_views_of_the_same_book_are_mirror_images():
    n = normalize_book(RAW, TICKER)
    st = BookState(0, [tuple(x) for x in n["yes_bids"]], [tuple(x) for x in n["yes_asks"]])
    home_bid, home_ask = st.bids("home")[0][0], st.asks("home")[0][0]
    away_bid, away_ask = st.bids("away")[0][0], st.asks("away")[0][0]
    assert away_ask == 10_000 - home_bid == 5800
    assert away_bid == 10_000 - home_ask == 5500
    # the away bid is exactly the raw best NO bid, the away ask the complement of the raw best YES bid
    assert away_bid == 5500
    # round trip: mirroring twice returns the original levels and sizes
    assert [(10_000 - p, s) for p, s in st.asks("away")] == st.bids("home")
    assert [(10_000 - p, s) for p, s in st.bids("away")] == st.asks("home")
    assert [s for _, s in st.asks("away")] == [s for _, s in st.bids("home")]


def test_quote_both_sides_from_a_normalised_book():
    lq = liq()
    push(lq, 0, normalize_book(RAW, TICKER))
    qh, qa = lq.quote("home", T(1)), lq.quote("away", T(1))
    assert (qh.bid, qh.ask, qh.bid_size, qh.ask_size) == (4200, 4500, 500, 700)
    assert (qa.bid, qa.ask, qa.bid_size, qa.ask_size) == (5500, 5800, 700, 500)
    assert qh.valid and qa.valid and qh.age_ns == S


def test_double_normalization_raises():
    n = normalize_book(RAW, TICKER)
    with pytest.raises(DoubleNormalization):
        normalize_book(n, TICKER)
    with pytest.raises(DoubleNormalization):
        normalize_book({"normalized": True, "yes_bids": [], "yes_asks": []}, TICKER)


def test_normalize_trade_units():
    t = normalize_trade({"ticker": TICKER, "yes_price_dollars": "0.4500", "count_fp": "2.50",
                         "taker_outcome_side": "yes", "is_block_trade": False})
    assert t == {"ticker": TICKER, "yes_price": 4500, "count": 250, "taker_side": "yes", "block": False}


# ---------------------------------------------------------------- BookLiquidity: snapshot mode
def test_fill_needs_both_bracketing_snapshots_offer_gone_after():
    lq = liq()
    push(lq, 0, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 10, snap([(3100, 100)], [(3500, 100)]))        # 32c offer gone after arrival
    tk = lq.take("home", "buy", T(5), 100, 3200)
    assert tk.status == "none" and tk.reason == "offer_above_cap" and tk.fills == []


def test_fill_when_offer_present_before_and_after_uses_worse_price():
    lq = liq()
    push(lq, 0, snap([(3000, 100)], [(3100, 100)]))
    push(lq, 10, snap([(3000, 100)], [(3200, 100)]))
    tk = lq.take("home", "buy", T(5), 100, 3300)
    assert tk.status == "filled" and tk.fills == [(3200, 100)]
    # selling: the worse (lower) bid is used
    lq2 = liq()
    push(lq2, 0, snap([(3300, 100)], [(3900, 100)]))
    push(lq2, 10, snap([(3250, 100)], [(3900, 100)]))
    tk = lq2.take("home", "sell", T(5), 100, None)
    assert tk.status == "filled" and tk.fills == [(3250, 100)]


def test_smaller_size_in_either_snapshot_gives_partial_with_smaller_quantity():
    for a, b in ((100, 60), (60, 100)):
        lq = liq()
        push(lq, 0, snap([], [(3200, a)]))
        push(lq, 10, snap([], [(3200, b)]))
        tk = lq.take("home", "buy", T(5), 100, 3200)
        assert tk.status == "partial" and tk.qty == 60 and tk.fills == [(3200, 60)]


def test_partial_when_depth_is_exhausted_across_levels_in_both_snapshots():
    lq = liq()
    push(lq, 0, snap([], [(3200, 40), (3300, 40)]))
    push(lq, 10, snap([], [(3200, 40), (3300, 10)]))
    tk = lq.take("home", "buy", T(5), 100, 3300)
    assert tk.status == "partial" and tk.qty == 50
    assert tk.fills == [(3200, 40), (3300, 10)]


def test_stale_book_cannot_create_a_fill():
    lq = liq(max_age_s=10)
    push(lq, 0, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 30, snap([(3100, 100)], [(3200, 100)]))        # recording went quiet in between
    tk = lq.take("home", "buy", T(15), 100, 3200)           # 15 s after the last snapshot
    assert tk.status == "unknown" and tk.reason == "stale" and tk.fills == []
    q = lq.quote("home", T(15))
    assert q.valid is False and q.reason == "stale"
    # with nothing after it, a stale book is still never a fill: pending while live, unknown once the log ended
    lq2 = liq(max_age_s=10)
    push(lq2, 0, snap([(3100, 100)], [(3200, 100)]))
    assert lq2.take("home", "buy", T(15), 100, 3200).status == "pending"
    lq2.ended_ns = T(100)
    tk = lq2.take("home", "buy", T(15), 100, 3200)
    assert tk.status == "unknown" and tk.fills == []


def test_next_snapshot_too_far_away_is_unknown():
    lq = liq(max_age_s=10)
    push(lq, 0, snap([], [(3200, 100)]))
    push(lq, 25, snap([], [(3200, 100)]))
    tk = lq.take("home", "buy", T(8), 100, 3200)            # 17 s to the next snapshot
    assert tk.status == "unknown" and tk.reason == "stale"


def test_gap_record_invalidates_until_next_snapshot():
    lq = liq()
    push(lq, 0, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 5, {"ticker": TICKER, "reason": "ws_disconnect"}, stream="gap")
    push(lq, 10, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 20, snap([(3100, 100)], [(3200, 100)]))
    # arrival inside the outage: state is the gap marker
    tk = lq.take("home", "buy", T(7), 100, 3200)
    assert tk.status == "unknown" and tk.reason == "gap" and tk.fills == []
    q = lq.quote("home", T(7))
    assert q.valid is False and q.reason == "gap"
    # arrival before the gap, but the next evidence is the gap: also unknown, not a fill
    tk = lq.take("home", "buy", T(3), 100, 3200)
    assert tk.status == "unknown" and tk.reason == "gap"
    # after resync everything works again
    q = lq.quote("home", T(12))
    assert q.valid and q.ask == 3200
    tk = lq.take("home", "buy", T(12), 100, 3200)
    assert tk.status == "filled" and tk.fills == [(3200, 100)]
    assert lq.outage_between(T(0), T(8)) is True
    assert lq.outage_between(T(10), T(20)) is False


def test_sequence_gap_in_deltas_invalidates_until_snapshot():
    lq = liq("sequenced")
    push(lq, 0, snap([(3100, 100)], [(3200, 100)], seq=1))
    push(lq, 1, delta(2, "yes_ask", 3200, -30))
    push(lq, 2, delta(3, "yes_ask", 3100, 20))
    q = lq.quote("home", T(2.5))
    assert q.valid and (q.ask, q.ask_size) == (3100, 20)
    push(lq, 3, delta(5, "yes_ask", 3100, 10))               # seq 4 was lost
    q = lq.quote("home", T(3.5))
    assert q.valid is False and q.reason == "gap"
    tk = lq.take("home", "buy", T(3.5), 50, 4000)
    assert tk.status == "unknown" and tk.reason == "gap"
    push(lq, 4, delta(6, "yes_ask", 3100, 10))               # still no trusted base
    assert lq.quote("home", T(4.5)).valid is False
    push(lq, 5, snap([(3100, 100)], [(3300, 100)], seq=10))
    q = lq.quote("home", T(5.5))
    assert q.valid and q.ask == 3300


def test_deltas_apply_correctly_in_sequence():
    lq = liq("sequenced")
    push(lq, 0, snap([(3100, 100), (3000, 50)], [(3200, 100), (3300, 40)], seq=7))
    push(lq, 1, delta(8, "yes_ask", 3200, -30))              # shrink
    push(lq, 2, delta(9, "yes_ask", 3150, 25))               # new better level
    push(lq, 3, delta(10, "yes_bid", 3100, -100))            # level removed
    push(lq, 4, delta(11, "yes_bid", 3050, 10))
    st = lq.states[-1]
    assert st.valid
    assert st.yes_asks == [(3150, 25), (3200, 70), (3300, 40)]
    assert st.yes_bids == [(3050, 10), (3000, 50)]
    tk = lq.take("home", "buy", T(4.5), 100, 3300)           # sequenced: the book before arrival is the book
    assert tk.status == "filled" and tk.fills == [(3150, 25), (3200, 70), (3300, 5)]
    # earlier time sees the earlier state
    assert lq.take("home", "buy", T(1.5), 100, 3200).fills == [(3200, 70)]
    # a delta applied to the book does not mutate earlier states
    assert lq.states[0].yes_asks == [(3200, 100), (3300, 40)]


def test_delta_without_a_snapshot_is_invalid():
    lq = liq("sequenced")
    push(lq, 0, delta(1, "yes_ask", 3200, 10))
    assert lq.quote("home", T(1)).valid is False
    assert lq.take("home", "buy", T(1), 10, None).status == "unknown"


def test_halted_status_blocks_fills_and_quotes():
    lq = liq()
    push(lq, 0, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 5, {"ticker": TICKER, "status": "paused", "result": None}, stream="status")
    push(lq, 20, snap([(3100, 100)], [(3200, 100)]))        # snapshots while halted stay invalid
    tk = lq.take("home", "buy", T(7), 100, 3200)
    assert tk.status == "none" and tk.reason == "halted"
    q = lq.quote("home", T(7))
    assert q.valid is False and q.reason == "halted"
    # arrival just before the halt: the bracketing state after it is halted -> no fill
    tk = lq.take("home", "buy", T(2), 100, 3200)
    assert tk.status == "none" and tk.reason == "halted"
    assert lq.take("home", "sell", T(7), 100, None).reason == "halted"


def test_trading_resumes_with_active_status_and_a_fresh_snapshot():
    lq = liq()
    push(lq, 0, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 5, {"ticker": TICKER, "status": "paused"}, stream="status")
    push(lq, 6, {"ticker": TICKER, "status": "active"}, stream="status")
    push(lq, 8, snap([(3100, 100)], [(3200, 100)]))
    push(lq, 15, snap([(3100, 100)], [(3200, 100)]))
    assert lq.quote("home", T(9)).valid
    assert lq.take("home", "buy", T(9), 100, 3200).status == "filled"


def test_empty_book_gives_none_empty_book():
    lq = liq()
    push(lq, 0, snap([], []))
    push(lq, 10, snap([], []))
    tk = lq.take("home", "buy", T(5), 100, 3200)
    assert tk.status == "none" and tk.reason == "empty_book"
    tk = lq.take("home", "sell", T(5), 100, None)
    assert tk.status == "none" and tk.reason == "empty_book"
    q = lq.quote("home", T(5))
    assert q.bid is None and q.ask is None


def test_pending_until_next_snapshot_arrives_then_resolves():
    lq = liq()
    push(lq, 0, snap([(3100, 100)], [(3200, 100)]))
    assert lq.ended_ns is None
    tk = lq.take("home", "buy", T(5), 100, 3200)
    assert tk.status == "pending" and tk.reason == "await_next_snapshot" and tk.fills == []
    push(lq, 6, snap([(3100, 100)], [(3200, 100)]))
    tk = lq.take("home", "buy", T(5), 100, 3200)
    assert tk.status == "filled"
    # a log that has ended with no later snapshot is unknown, not pending
    lq2 = liq()
    push(lq2, 0, snap([(3100, 100)], [(3200, 100)]))
    lq2.ended_ns = T(100)
    tk = lq2.take("home", "buy", T(5), 100, 3200)
    assert tk.status == "unknown" and tk.reason == "no_bracketing_snapshot"


def test_take_before_any_snapshot_is_unknown():
    assert liq().take("home", "buy", T(0), 100, 3200).status == "unknown"
    assert liq().quote("home", T(0)).valid is False


def test_away_side_take_uses_no_prices_from_the_yes_bids():
    lq = liq()
    push(lq, 0, snap([(4200, 100)], [(4500, 100)]))
    push(lq, 10, snap([(4200, 100)], [(4500, 100)]))
    tk = lq.take("away", "buy", T(5), 100, 5800)            # NO ask = 1 - YES bid
    assert tk.status == "filled" and tk.fills == [(5800, 100)]
    assert lq.take("away", "buy", T(5), 100, 5700).reason == "offer_above_cap"
    tk = lq.take("away", "sell", T(5), 100, None)           # NO bid = 1 - YES ask
    assert tk.fills == [(5500, 100)]


def test_next_liquidity_and_outage_helpers():
    lq = liq()
    push(lq, 0, snap([], []))
    push(lq, 5, snap([(3300, 100)], []))
    assert lq.next_liquidity_ns("home", "sell", T(0)) == T(5)
    assert lq.next_liquidity_ns("home", "buy", T(0)) is None
    assert lq.last_time() == T(5)


# ---------------------------------------------------------------- PrintLiquidity
def trade(t_s, price, count, side, block=False):
    return rec("trade", T(t_s), {"ticker": TICKER, "yes_price": price, "count": count, "taker_side": side,
                                 "block": block})


def tape(*trades, ended=None, window_s=3):
    pl = PrintLiquidity(window_ns=window_s * S)
    for t in trades:
        pl.on_record(t)
    pl.ended_ns = None if ended is None else T(ended)
    return pl


def test_prints_taker_yes_is_evidence_to_buy_home_and_sell_away():
    pl = tape(trade(10, 4500, 100, "yes"), ended=100)
    tk = pl.take("home", "buy", T(9), 100, 4600)
    assert tk.status == "filled" and tk.fills == [(4500, 100)] and tk.t_ns == T(10)
    tk = pl.take("away", "sell", T(9), 100, None)
    assert tk.status == "filled" and tk.fills == [(10_000 - 4500, 100)]
    # no print of the other kind: no evidence
    assert pl.take("home", "sell", T(9), 100, None).status == "unknown"
    assert pl.take("away", "buy", T(9), 100, 9000).status == "unknown"


def test_prints_taker_no_is_evidence_to_sell_home_and_buy_away():
    pl = tape(trade(10, 4400, 100, "no"), ended=100)
    tk = pl.take("home", "sell", T(9), 100, None)
    assert tk.status == "filled" and tk.fills == [(4400, 100)]
    tk = pl.take("away", "buy", T(9), 100, 5700)
    assert tk.status == "filled" and tk.fills == [(5600, 100)]          # 10000 - 4400
    assert pl.take("home", "buy", T(9), 100, 9000).status == "unknown"


def test_print_fill_is_limited_to_print_size():
    pl = tape(trade(10, 4500, 40, "yes"), ended=100)
    tk = pl.take("home", "buy", T(9), 100, 4500)
    assert tk.status == "partial" and tk.fills == [(4500, 40)] and tk.qty == 40
    assert pl.take("home", "buy", T(9), 30, 4500).status == "filled"


def test_no_print_inside_window_is_unknown_never_a_fill():
    pl = tape(trade(20, 4500, 100, "yes"), ended=100)
    tk = pl.take("home", "buy", T(9), 100, 5000)            # the print is 11 s away, window is 3 s
    assert tk.status == "unknown" and tk.reason == "no_print_evidence" and tk.fills == []
    # prints before the arrival are not evidence either
    pl = tape(trade(5, 4500, 100, "yes"), ended=100)
    assert pl.take("home", "buy", T(9), 100, 5000).status == "unknown"
    # while the log is still being written and the window is not closed: pending
    pl = tape(trade(5, 4500, 100, "yes"))
    assert pl.take("home", "buy", T(9), 100, 5000).status == "pending"
    # a later print beyond the window closes it without ended_ns
    pl = tape(trade(5, 4500, 100, "yes"), trade(30, 4500, 100, "yes"))
    assert pl.take("home", "buy", T(9), 100, 5000).status == "unknown"


def test_print_above_cap_is_none():
    pl = tape(trade(10, 4500, 100, "yes"), ended=100)
    tk = pl.take("home", "buy", T(9), 100, 4400)
    assert tk.status == "none" and tk.reason == "offer_above_cap" and tk.fills == []
    # away: buying NO at 10000-4400=5600 against a cap of 5500
    pl = tape(trade(10, 4400, 100, "no"), ended=100)
    assert pl.take("away", "buy", T(9), 100, 5500).reason == "offer_above_cap"
    # selling into a print below the limit
    assert pl.take("home", "sell", T(9), 100, 4500).reason == "no_bid_at_limit"


def test_block_trades_are_ignored():
    pl = tape(trade(10, 4500, 1000, "yes", block=True), ended=100)
    assert pl.take("home", "buy", T(9), 100, 9000).status == "unknown"
    assert pl.quote("home", T(11)).valid is False
    # unknown taker side is ignored too
    pl = tape(trade(10, 4500, 10, "maybe"), ended=100)
    assert pl.take("home", "buy", T(9), 10, 9000).status == "unknown"


def test_print_quote_home_and_away():
    pl = tape(trade(10, 4500, 100, "yes"), trade(11, 4400, 50, "no"))
    q = pl.quote("home", T(12))
    assert q.valid and (q.ask, q.bid, q.ask_size, q.bid_size) == (4500, 4400, 100, 50) and q.tier == "prints"
    qa = pl.quote("away", T(12))
    assert (qa.ask, qa.bid) == (5600, 5500)
    assert pl.quote("home", T(5)).valid is False                      # nothing seen yet


def test_crossed_print_view_is_invalid_quote():
    pl = tape(trade(10, 4400, 100, "yes"), trade(11, 4600, 100, "no"))
    q = pl.quote("home", T(12))
    assert q.valid is False and q.reason == "crossed_print_view"
    assert pl.quote("away", T(12)).valid is False


def test_print_quote_goes_stale():
    pl = PrintLiquidity(window_ns=3 * S, max_quote_age_ns=15 * S)
    pl.on_record(trade(10, 4500, 100, "yes"))
    pl.on_record(trade(11, 4400, 50, "no"))
    assert pl.quote("home", T(20)).valid
    q = pl.quote("home", T(40))
    assert q.valid is False and q.reason == "stale"
