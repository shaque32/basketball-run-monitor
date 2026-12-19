"""Visible order book reconstruction and the two liquidity sources used by the paper broker.

A book is always stored for the *primary* market (the home team's contract):
  yes_bids / yes_asks: [(price_pips, size_centi)], best first.
Exposure to HOME is long YES. Exposure to AWAY is long NO on the same market:
  NO ask = $1 - YES bid,  NO bid = $1 - YES ask   (same resting orders, other view)
The away team's own market is an economically equivalent contract and is never
treated as a second, independent opportunity.

Two liquidity sources implement the same interface:
  BookLiquidity   recorded snapshots (REST polling) or sequenced deltas (WebSocket).
                  Evidence tier "book". Used by fixtures, the synthetic demo and
                  forward paper trading.
  PrintLiquidity  historical trade prints with taker side. A print proves that a
                  resting order of that size existed at that price at that time.
                  It carries no depth and no information between prints.
                  Evidence tier "prints": scenario analysis only.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from .core import PIPS_PER_DOLLAR, Record

Level = tuple[int, int]


@dataclass
class BookState:
    t_ns: int                       # estimated exchange time of this state
    yes_bids: list[Level] = field(default_factory=list)
    yes_asks: list[Level] = field(default_factory=list)
    valid: bool = True
    reason: str = ""                # why invalid: gap | halted | closed | no_snapshot
    status: str = "active"

    def asks(self, side: str) -> list[Level]:
        if side == "home":
            return self.yes_asks
        return [(PIPS_PER_DOLLAR - p, s) for p, s in self.yes_bids]

    def bids(self, side: str) -> list[Level]:
        if side == "home":
            return self.yes_bids
        return [(PIPS_PER_DOLLAR - p, s) for p, s in self.yes_asks]


@dataclass
class Quote:
    """Decision-time view of one exposure."""
    bid: int | None
    ask: int | None
    bid_size: int
    ask_size: int
    age_ns: int | None
    valid: bool
    reason: str = ""
    tier: str = "book"

    @property
    def mid(self) -> float | None:
        if self.bid is None or self.ask is None:
            return None
        return (self.bid + self.ask) / 2

    def to_dict(self) -> dict:
        return {"bid": self.bid, "ask": self.ask, "bid_size": self.bid_size, "ask_size": self.ask_size,
                "age_ns": self.age_ns, "valid": self.valid, "reason": self.reason, "tier": self.tier}


@dataclass
class Take:
    status: str                      # filled | partial | none | pending | unknown
    fills: list[Level] = field(default_factory=list)
    reason: str = ""
    t_ns: int | None = None          # exchange time of the evidence used

    @property
    def qty(self) -> int:
        return sum(q for _, q in self.fills)

    @property
    def notional(self) -> int:
        return sum(p * q for p, q in self.fills)


def walk(levels: list[Level], qty: int, limit: int | None, buy: bool) -> list[Level]:
    """Take up to qty from best-first levels, respecting a limit price."""
    out: list[Level] = []
    left = qty
    for p, s in levels:
        if left <= 0:
            break
        if limit is not None and ((buy and p > limit) or (not buy and p < limit)):
            break
        q = min(left, s)
        if q > 0:
            out.append((p, q))
            left -= q
    return out


def _worse(a: list[Level], b: list[Level], buy: bool) -> list[Level]:
    """Conservative combination of two fill walks: the smaller quantity at the worse prices."""
    qa, qb = sum(q for _, q in a), sum(q for _, q in b)
    q = min(qa, qb)
    if q <= 0:
        return []

    def trunc(f: list[Level]) -> list[Level]:
        out, left = [], q
        for p, s in f:
            if left <= 0:
                break
            t = min(s, left)
            out.append((p, t))
            left -= t
        return out

    ta, tb = trunc(a), trunc(b)
    ca, cb = sum(p * s for p, s in ta), sum(p * s for p, s in tb)
    if buy:
        return ta if ca >= cb else tb
    return ta if ca <= cb else tb


class BookLiquidity:
    """Book timeline for one market built from `book`, `status` and `gap` records.

    mode "snapshot": states are point-in-time polls. What happened between two polls is
      unknown, so a simulated order arriving between them is filled only to the extent
      that BOTH the poll before and the poll after support it, at the worse price.
    mode "sequenced": snapshot plus ordered deltas with verified sequence continuity; the
      state before arrival is the book.
    """
    tier = "book"

    def __init__(self, mode: str = "snapshot", max_age_ns: int = 10_000_000_000, inbound_ns: int = 0):
        self.mode = mode
        self.max_age_ns = max_age_ns
        self.inbound_ns = inbound_ns
        self.states: list[BookState] = []
        self._times: list[int] = []
        self._seq: int | None = None
        self._status = "active"
        self.ended_ns: int | None = None    # set when the log is known to be complete

    # ---- ingestion -------------------------------------------------
    def _push(self, st: BookState) -> None:
        if self._times and st.t_ns < self._times[-1]:
            st.t_ns = self._times[-1]
        self.states.append(st)
        self._times.append(st.t_ns)

    def on_record(self, rec: Record) -> None:
        t = rec.src_ts_ns if rec.src_ts_ns is not None else rec.recv_ns - self.inbound_ns
        p = rec.payload
        if rec.stream == "gap":
            self._seq = None
            self._push(BookState(t, valid=False, reason="gap", status=self._status))
        elif rec.stream == "status":
            self._status = p.get("status", "active")
            last = self.states[-1] if self.states else None
            ok = self._status == "active" and last is not None and last.valid
            if ok:
                # an "active" status on a valid book changes nothing. It carries no book, so it must not
                # become a state of its own: a copy would refresh the age of an old poll and would serve as
                # the poll "after" an arrival, letting an offer fill that the next real poll shows gone.
                return
            self._push(BookState(t, list(last.yes_bids) if last else [], list(last.yes_asks) if last else [],
                                 valid=ok, reason="" if ok else ("halted" if self._status != "active" else last.reason if last else "no_snapshot"),
                                 status=self._status))
        elif rec.stream == "book":
            if p.get("kind") == "snapshot":
                self._seq = p.get("seq")
                ok = self._status == "active"
                self._push(BookState(t, [tuple(x) for x in p["yes_bids"]], [tuple(x) for x in p["yes_asks"]],
                                     valid=ok, reason="" if ok else "halted", status=self._status))
            elif p.get("kind") == "delta":
                last = self.states[-1] if self.states else None
                seq = p.get("seq")
                if last is None or not last.valid and last.reason in ("gap", "no_snapshot") or \
                        (self._seq is not None and seq is not None and seq != self._seq + 1):
                    # delta without a trusted base, or a sequence gap: invalidate until the next snapshot
                    self._seq = None
                    self._push(BookState(t, valid=False, reason="gap", status=self._status))
                    return
                self._seq = seq
                bids, asks = dict(last.yes_bids), dict(last.yes_asks)
                book = bids if p["side"] == "yes_bid" else asks
                book[p["price"]] = book.get(p["price"], 0) + p["delta"]
                if book[p["price"]] <= 0:
                    del book[p["price"]]
                self._push(BookState(t, sorted(bids.items(), reverse=True), sorted(asks.items()),
                                     valid=last.valid, reason=last.reason, status=self._status))

    # ---- queries ---------------------------------------------------
    def _prev(self, t_ns: int) -> BookState | None:
        i = bisect.bisect_right(self._times, t_ns) - 1
        return self.states[i] if i >= 0 else None

    def _next(self, t_ns: int) -> BookState | None:
        i = bisect.bisect_right(self._times, t_ns)
        return self.states[i] if i < len(self.states) else None

    def quote(self, side: str, at_ns: int) -> Quote:
        st = self._prev(at_ns)
        if st is None:
            return Quote(None, None, 0, 0, None, False, "no_snapshot", self.tier)
        age = at_ns - st.t_ns
        bids, asks = st.bids(side), st.asks(side)
        valid, reason = st.valid, st.reason
        if valid and age > self.max_age_ns:
            valid, reason = False, "stale"
        return Quote(bids[0][0] if bids else None, asks[0][0] if asks else None, bids[0][1] if bids else 0,
                     asks[0][1] if asks else 0, age, valid, reason, self.tier)

    def take(self, side: str, action: str, at_ns: int, qty: int, limit: int | None) -> Take:
        buy = action == "buy"
        st = self._prev(at_ns)
        if st is None:
            return Take("unknown", reason="no_snapshot", t_ns=at_ns)
        if not st.valid:
            if st.reason == "halted":
                return Take("none", reason="halted", t_ns=at_ns)
            return Take("unknown", reason=st.reason or "invalid", t_ns=at_ns)
        if at_ns - st.t_ns > self.max_age_ns:
            # nothing received for too long: a recording outage, not an empty book
            nxt = self._next(at_ns)
            if nxt is None and self.ended_ns is None:
                return Take("pending", reason="await_data", t_ns=at_ns)
            return Take("unknown", reason="stale", t_ns=at_ns)
        levels = st.asks(side) if buy else st.bids(side)
        f = walk(levels, qty, limit, buy)
        if self.mode == "snapshot":
            nxt = self._next(at_ns)
            if nxt is None:
                if self.ended_ns is None:
                    return Take("pending", reason="await_next_snapshot", t_ns=at_ns)
                return Take("unknown", reason="no_bracketing_snapshot", t_ns=at_ns)
            if not nxt.valid:
                if nxt.reason == "halted":
                    return Take("none", reason="halted", t_ns=at_ns)
                return Take("unknown", reason=nxt.reason or "invalid", t_ns=at_ns)
            if nxt.t_ns - at_ns > self.max_age_ns:
                return Take("unknown", reason="stale", t_ns=at_ns)
            f2 = walk(nxt.asks(side) if buy else nxt.bids(side), qty, limit, buy)
            f = _worse(f, f2, buy)
        got = sum(q for _, q in f)
        if got <= 0:
            if not levels:
                return Take("none", reason="empty_book", t_ns=at_ns)
            return Take("none", reason="offer_above_cap" if buy else "no_bid_at_limit", t_ns=at_ns)
        return Take("filled" if got >= qty else "partial", f, "", at_ns)

    def next_liquidity_ns(self, side: str, action: str, after_ns: int) -> int | None:
        """Exchange time of the first valid state after `after_ns` that has any liquidity for a sell/buy."""
        i = bisect.bisect_right(self._times, after_ns)
        while i < len(self.states):
            st = self.states[i]
            if st.valid and (st.bids(side) if action == "sell" else st.asks(side)):
                return st.t_ns
            i += 1
        return None

    def outage_between(self, a_ns: int, b_ns: int) -> bool:
        """True when recording was invalid (gap) or silent for longer than max_age inside (a, b]."""
        i = max(bisect.bisect_right(self._times, a_ns) - 1, 0)
        prev_t = None
        while i < len(self.states) and self._times[i] <= b_ns:
            st = self.states[i]
            if not st.valid and st.reason != "halted" and st.t_ns >= a_ns:
                return True
            if prev_t is not None and st.t_ns - prev_t > self.max_age_ns and st.t_ns > a_ns:
                return True
            prev_t = st.t_ns
            i += 1
        if prev_t is not None and b_ns - prev_t > self.max_age_ns and i >= len(self.states):
            return self.ended_ns is not None
        return False

    def last_time(self) -> int | None:
        return self._times[-1] if self._times else None


class PrintLiquidity:
    """Liquidity evidence from historical trade prints of the primary market.

    A print with taker side "yes" (a taker bought YES at yes_price) proves a resting YES offer
    at that price: evidence for buying HOME and, as the same resting order seen from the other
    side, for selling AWAY at $1 - yes_price. A print with taker side "no" proves a resting YES
    bid: evidence for selling HOME and for buying AWAY at $1 - yes_price.

    A simulated order arriving at time t is matched against the first print of the needed kind in
    [t, t + window]. The fill is limited to that print's size. No print in the window means there
    is no evidence either way: the result is "unknown", never an assumed fill.
    """
    tier = "prints"

    MATCH_RULES = ("first_after", "two_sided")

    def __init__(self, window_ns: int = 3_000_000_000, max_quote_age_ns: int = 15_000_000_000,
                 match: str = "first_after", back_ns: int | None = None):
        """match "first_after" is the frozen rule of experiment 001 (protocol.md). match "two_sided" is a STRESS
        option, never the headline: it also needs a print of the same kind in [t - back, t), then fills at the
        worse of the two prices for the smaller of the two sizes. It removes the price improvement the frozen
        rule grants when a better-priced print appears only after the simulated order arrived."""
        if match not in self.MATCH_RULES:
            raise ValueError(f"unknown print match rule {match!r}")
        self.window_ns = window_ns
        self.max_quote_age_ns = max_quote_age_ns
        self.match = match
        self.back_ns = window_ns if back_ns is None else back_ns
        self.t: dict[str, list[int]] = {"yes": [], "no": []}
        self.p: dict[str, list[int]] = {"yes": [], "no": []}
        self.q: dict[str, list[int]] = {"yes": [], "no": []}
        self.ended_ns: int | None = None
        self._last = -1

    def on_record(self, rec: Record) -> None:
        if rec.stream != "trade":
            return
        pl = rec.payload
        if pl.get("block"):
            return
        s = pl.get("taker_side")
        if s not in ("yes", "no"):
            return
        t = rec.src_ts_ns if rec.src_ts_ns is not None else rec.recv_ns
        if self.t[s] and t < self.t[s][-1]:
            t = self.t[s][-1]
        self.t[s].append(t)
        self.p[s].append(int(pl["yes_price"]))
        self.q[s].append(int(pl["count"]))
        self._last = max(self._last, t)

    @staticmethod
    def _kind(side: str, action: str) -> str:
        # buy home / sell away consume a YES offer; sell home / buy away consume a YES bid
        return "yes" if (side == "home") == (action == "buy") else "no"

    def _price(self, side: str, yes_price: int) -> int:
        return yes_price if side == "home" else PIPS_PER_DOLLAR - yes_price

    def _last_before(self, kind: str, at_ns: int) -> tuple[int, int, int] | None:
        i = bisect.bisect_right(self.t[kind], at_ns) - 1
        if i < 0:
            return None
        return self.t[kind][i], self.p[kind][i], self.q[kind][i]

    def quote(self, side: str, at_ns: int) -> Quote:
        a = self._last_before(self._kind(side, "buy"), at_ns)
        b = self._last_before(self._kind(side, "sell"), at_ns)
        if a is None or b is None:
            return Quote(None, None, 0, 0, None, False, "no_print_yet", self.tier)
        age = at_ns - min(a[0], b[0])
        ask, bid = self._price(side, a[1]), self._price(side, b[1])
        valid, reason = True, ""
        if at_ns - a[0] > self.max_quote_age_ns or at_ns - b[0] > self.max_quote_age_ns:
            valid, reason = False, "stale"
        elif ask <= bid:
            # prints at different instants can cross; a crossed view is not a quote
            valid, reason = False, "crossed_print_view"
        return Quote(bid, ask, b[2], a[2], age, valid, reason, self.tier)

    def take(self, side: str, action: str, at_ns: int, qty: int, limit: int | None) -> Take:
        kind = self._kind(side, action)
        buy = action == "buy"
        ts = self.t[kind]
        i = bisect.bisect_left(ts, at_ns)
        if i >= len(ts) or ts[i] > at_ns + self.window_ns:
            if self._last < at_ns + self.window_ns and self.ended_ns is None:
                return Take("pending", reason="await_data", t_ns=at_ns)
            return Take("unknown", reason="no_print_evidence", t_ns=at_ns)
        price = self._price(side, self.p[kind][i])
        size = self.q[kind][i]
        if self.match == "two_sided":
            j = bisect.bisect_left(ts, at_ns) - 1
            if j < 0 or ts[j] < at_ns - self.back_ns:
                return Take("unknown", reason="no_print_before_arrival", t_ns=at_ns)
            before = self._price(side, self.p[kind][j])
            price = max(price, before) if buy else min(price, before)
            size = min(size, self.q[kind][j])
        if limit is not None and ((buy and price > limit) or (not buy and price < limit)):
            return Take("none", reason="offer_above_cap" if buy else "no_bid_at_limit", t_ns=ts[i])
        got = min(qty, size)
        if got <= 0:
            return Take("none", reason="empty_book", t_ns=ts[i])
        return Take("filled" if got >= qty else "partial", [(price, got)], "", ts[i])

    def next_liquidity_ns(self, side: str, action: str, after_ns: int) -> int | None:
        kind = self._kind(side, action)
        i = bisect.bisect_right(self.t[kind], after_ns)
        return self.t[kind][i] if i < len(self.t[kind]) else None

    def outage_between(self, a_ns: int, b_ns: int) -> bool:
        return False

    def last_time(self) -> int | None:
        return self._last if self._last >= 0 else None
