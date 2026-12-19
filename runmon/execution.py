"""Paper broker: simulated round trips with an exact, reconciled ledger.

There is no network code and no order type in this module. It only reads the
recorded liquidity evidence handed to it. It cannot place a real order.

Timeline of one attempt (each delay is applied exactly once):
  decision_ns   local time the decision is complete (feature cutoff + compute)
  entry arrival = decision_ns + human_reaction_ns + outbound_ns     (exchange time)
  fill time     = time of the liquidity evidence used at arrival
  exit start    = fill time + hold_ns                               (fixed horizon)
  exit arrival  = exit start + outbound_ns
  retries       = if units remain: the first later liquidity evidence, + outbound_ns again
                  (each retry is a new order with its own fee rounding accumulator)
  confirmation  = the trader learns an outcome (fill, miss, flat) confirm_ns after the exchange time of
                  the evidence. Until then the game still counts as exposed and a new entry is rejected
  settlement    = whatever is still held when the market settles is paid at the result

Entry: buy only against visible offers at or below the cap, cancel the rest. A
vanished offer is a miss. Exit: sell into visible bids with no price limit.
A recording outage is not an empty book: when the data needed to evaluate an
entry or an exit is missing, the attempt is marked unresolved and carries
worst/best cash bounds instead of an invented fill.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .core import CENTI, PIPS_PER_DOLLAR
from .fees import FeeModel, OrderFeeState

PAYOUT_PIPS = PIPS_PER_DOLLAR


@dataclass
class ExecConfig:
    lot_centi: int = 10 * CENTI
    hold_ns: int = 120_000_000_000
    human_reaction_ns: int = 0
    outbound_ns: int = 250_000_000
    confirm_ns: int = 250_000_000
    capital_micro: int = 1_000_000_000          # $1,000 simulated
    max_open_positions: int = 8                 # portfolio cap across games
    max_exit_retries: int = 500
    tick_pips: int = 100

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


@dataclass
class LedgerEntry:
    seq: int
    t_ns: int
    kind: str            # buy | sell | settle | fee_only
    game_id: str
    side: str
    qty: int
    price: int
    fee: int
    cash_change: int
    cash_after: int
    inv_after: int
    attempt_id: str

    def to_dict(self) -> dict:
        from dataclasses import asdict

        return asdict(self)


@dataclass
class Attempt:
    attempt_id: str
    decision_id: str
    game_id: str
    side: str
    cap_pips: int
    lot_centi: int
    decision_ns: int
    arrival_ns: int
    state: str = "entry_pending"   # entry_pending | no_fill | entry_unresolved | open | exit_pending |
    #                                flat | settled | exit_unresolved | rejected
    reason: str = ""
    tier: str = "book"
    entry_fills: list = field(default_factory=list)      # [(price, qty, t_ns)]
    exit_fills: list = field(default_factory=list)
    fill_ns: int | None = None
    exit_start_ns: int | None = None
    exit_next_ns: int | None = None
    exit_done_ns: int | None = None
    exit_class: str = ""           # ordinary | delayed | forced_settlement | unresolved | ""
    n_exit_tries: int = 0
    exit_waiting: bool = False
    exit_last_try_ns: int = 0
    qty_bought: int = 0
    qty_sold: int = 0
    qty_settled: int = 0
    qty_unresolved: int = 0
    cost_micro: int = 0            # purchase notional
    proceeds_micro: int = 0        # sale notional
    settle_micro: int = 0
    fees_micro: int = 0
    net_micro: int | None = None   # final when resolved
    bound_worst_micro: int | None = None
    bound_best_micro: int | None = None
    entry_fee_state: OrderFeeState = field(default_factory=OrderFeeState)
    exit_fee_state: OrderFeeState = field(default_factory=OrderFeeState)

    @property
    def qty_open(self) -> int:
        return self.qty_bought - self.qty_sold - self.qty_settled - self.qty_unresolved

    @property
    def resolved(self) -> bool:
        return self.state in ("no_fill", "entry_unresolved", "flat", "settled", "exit_unresolved", "rejected")

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("entry_fee_state", "exit_fee_state")}
        d["entry_fills"] = [list(x) for x in self.entry_fills]
        d["exit_fills"] = [list(x) for x in self.exit_fills]
        d["qty_open"] = self.qty_open
        return d


class ReconcileError(AssertionError):
    pass


def round_cap_to_tick(cap_pips: int, tick_pips: int) -> int:
    """Round a buy cap down to a valid tick (never pay more than intended)."""
    return (cap_pips // tick_pips) * tick_pips


class PaperBroker:
    def __init__(self, cfg: ExecConfig, fee: FeeModel, policy_id: str = "policy"):
        self.cfg = cfg
        self.fee = fee
        self.policy_id = policy_id
        self.cash = cfg.capital_micro
        self.inv: dict[tuple[str, str], int] = {}
        self.ledger: list[LedgerEntry] = []
        self.attempts: list[Attempt] = []
        self._active: dict[str, Attempt] = {}    # game_id -> unresolved attempt
        self._free_at: dict[str, int] = {}       # game_id -> local time the last outcome is known to the trader

    # ---- queries ---------------------------------------------------
    def busy(self, game_id: str, now_ns: int | None = None) -> bool:
        """True while an attempt is outstanding, and (when `now_ns` is given) until its outcome is confirmed."""
        if game_id in self._active:
            return True
        return now_ns is not None and now_ns < self._free_at.get(game_id, 0)

    def open_count(self) -> int:
        return len(self._active)

    # ---- actions ---------------------------------------------------
    def submit_entry(self, game_id: str, decision_id: str, side: str, cap_pips: int, decision_ns: int,
                     tier: str = "book") -> Attempt:
        """Register an entry attempt. Returns the attempt (state `rejected` if a risk rule blocks it)."""
        cap = round_cap_to_tick(cap_pips, self.cfg.tick_pips)
        arrival = decision_ns + self.cfg.human_reaction_ns + self.cfg.outbound_ns
        a = Attempt(f"{self.policy_id}:{game_id}:{len(self.attempts)}", decision_id, game_id, side, cap,
                    self.cfg.lot_centi, decision_ns, arrival, tier=tier)
        self.attempts.append(a)
        if side not in ("home", "away"):
            a.state, a.reason = "rejected", "bad_side"
        elif game_id in self._active or decision_ns < self._free_at.get(game_id, 0):
            # outstanding, or resolved at the exchange but not yet confirmed back to the trader
            a.state, a.reason = "rejected", "game_exposure_outstanding"
        elif len(self._active) >= self.cfg.max_open_positions:
            a.state, a.reason = "rejected", "portfolio_cap"
        elif cap <= 0 or cap >= PAYOUT_PIPS:
            a.state, a.reason = "rejected", "bad_cap"
        elif cap * self.cfg.lot_centi * 11 // 10 > self.cash:
            a.state, a.reason = "rejected", "insufficient_capital"
        else:
            self._active[game_id] = a
        return a

    def _post(self, a: Attempt, kind: str, t_ns: int, qty: int, price: int, state: OrderFeeState | None) -> None:
        if kind == "settle":
            fee, change = 0, price * qty
        else:
            r = self.fee.fill(state, kind, price, qty, t_ns)  # type: ignore[arg-type]
            fee, change = r.net_fee, r.cash_change
        self.cash += change
        key = (a.game_id, a.side)
        self.inv[key] = self.inv.get(key, 0) + (qty if kind == "buy" else -qty)
        self.ledger.append(LedgerEntry(len(self.ledger), t_ns, kind, a.game_id, a.side, qty, price, fee, change,
                                       self.cash, self.inv[key], a.attempt_id))
        a.fees_micro += fee
        if kind == "buy":
            a.qty_bought += qty
            a.cost_micro += price * qty
            a.entry_fills.append((price, qty, t_ns))
        elif kind == "sell":
            a.qty_sold += qty
            a.proceeds_micro += price * qty
            a.exit_fills.append((price, qty, t_ns))
        else:
            a.qty_settled += qty
            a.settle_micro += price * qty
        self.reconcile()

    def _finish(self, a: Attempt, state: str, reason: str = "", t_ns: int | None = None) -> None:
        """t_ns: exchange time of the evidence that resolved the attempt (confirmation is added to it)."""
        a.state = state
        if reason:
            a.reason = reason
        if state in ("flat", "settled", "no_fill", "rejected"):
            a.net_micro = a.proceeds_micro + a.settle_micro - a.cost_micro - a.fees_micro
            a.bound_worst_micro = a.bound_best_micro = a.net_micro
        if self._active.pop(a.game_id, None) is not None:
            known = max(t_ns or 0, a.arrival_ns, a.exit_done_ns or 0, a.exit_last_try_ns or 0)
            self._free_at[a.game_id] = max(self._free_at.get(a.game_id, 0), known + self.cfg.confirm_ns)

    def _unresolve_entry(self, a: Attempt, reason: str) -> None:
        # lost data: we cannot know whether we bought. Bounds: bought the lot at the cap and
        # it went to zero (worst) versus bought and paid out in full (best).
        a.qty_unresolved = 0
        a.bound_worst_micro = -(a.cap_pips * a.lot_centi) - self._fee_bound(a.cap_pips, a.lot_centi, a.arrival_ns)
        a.bound_best_micro = (PAYOUT_PIPS - 0) * a.lot_centi
        self._finish(a, "entry_unresolved", reason)

    def advance(self, game_id: str, liq, now_ns: int) -> list[Attempt]:
        """Resolve as much of this game's outstanding attempt as data up to `now_ns` allows.

        `now_ns` is exchange-time knowledge: evidence later than it is never consulted.
        """
        a = self._active.get(game_id)
        changed: list[Attempt] = []
        if a is None:
            return changed
        guard = 0
        while guard < 10_000:
            guard += 1
            if a.state == "entry_pending":
                if a.arrival_ns > now_ns:
                    break
                tk = liq.take(a.side, "buy", a.arrival_ns, a.lot_centi, a.cap_pips)
                if tk.status == "pending":
                    break
                if tk.status == "unknown":
                    self._unresolve_entry(a, tk.reason)
                    changed.append(a)
                    break
                if tk.status == "none":
                    self._finish(a, "no_fill", tk.reason, tk.t_ns)
                    changed.append(a)
                    break
                for price, qty in tk.fills:
                    self._post(a, "buy", tk.t_ns or a.arrival_ns, qty, price, a.entry_fee_state)
                a.fill_ns = tk.t_ns or a.arrival_ns
                a.exit_start_ns = a.fill_ns + self.cfg.hold_ns
                a.exit_next_ns = a.exit_start_ns + self.cfg.outbound_ns
                a.state = "open"
                a.reason = "partial_entry" if tk.status == "partial" else ""
                changed.append(a)
                continue
            if a.state in ("open", "exit_pending"):
                assert a.exit_next_ns is not None
                if a.exit_waiting:
                    # no liquidity was visible at the last try: wait for the first later evidence
                    nxt = liq.next_liquidity_ns(a.side, "sell", a.exit_last_try_ns)
                    if nxt is None or nxt > now_ns:
                        break
                    if liq.outage_between(a.exit_last_try_ns, nxt):
                        self._unresolve_exit(a, "outage_before_exit")
                        changed.append(a)
                        break
                    a.exit_next_ns = nxt + self.cfg.outbound_ns
                    a.exit_waiting = False
                if a.exit_next_ns > now_ns:
                    break
                if a.n_exit_tries >= self.cfg.max_exit_retries:
                    self._unresolve_exit(a, "retry_limit")
                    changed.append(a)
                    break
                tk = liq.take(a.side, "sell", a.exit_next_ns, a.qty_open, None)
                if tk.status == "pending":
                    break
                a.n_exit_tries += 1
                if a.n_exit_tries > 1:
                    # a retry is a new order: Kalshi's rounding accumulator is per order, never carried over
                    a.exit_fee_state = OrderFeeState()
                if tk.status == "unknown":
                    self._unresolve_exit(a, tk.reason)
                    changed.append(a)
                    break
                if tk.status in ("filled", "partial"):
                    for price, qty in tk.fills:
                        self._post(a, "sell", tk.t_ns or a.exit_next_ns, qty, price, a.exit_fee_state)
                if a.qty_open == 0:
                    a.exit_done_ns = tk.t_ns or a.exit_next_ns
                    a.exit_class = "ordinary" if a.n_exit_tries == 1 else "delayed"
                    self._finish(a, "flat")
                    changed.append(a)
                    break
                # units remain: retry on the first later liquidity evidence, paying outbound delay again
                a.state = "exit_pending"
                a.exit_last_try_ns = max(tk.t_ns or 0, a.exit_next_ns)
                a.exit_waiting = True
                changed.append(a)
                continue
            break
        return changed

    def _fee_bound(self, price: int, qty: int, t_ns: int) -> int:
        st = OrderFeeState()
        return self.fee.fill(st, "buy", price, qty, t_ns).net_fee

    def _unresolve_exit(self, a: Attempt, reason: str) -> None:
        q = a.qty_open
        a.qty_unresolved += q
        key = (a.game_id, a.side)
        self.inv[key] = self.inv.get(key, 0) - q   # leaves the tradable inventory, tracked as unresolved
        known = a.proceeds_micro + a.settle_micro - a.cost_micro - a.fees_micro
        a.bound_worst_micro = known                        # the units were worth nothing
        a.bound_best_micro = known + PAYOUT_PIPS * q       # the units paid out in full
        a.net_micro = None
        a.exit_class = "unresolved"
        self._finish(a, "exit_unresolved", reason)
        self.reconcile()

    def settle(self, game_id: str, winner: str | None, t_ns: int) -> Attempt | None:
        """Market settled: pay out whatever is still held. winner None = result unknown."""
        a = self._active.get(game_id)
        if a is None:
            return None
        if a.state == "entry_pending":
            if a.arrival_ns > t_ns:
                self._finish(a, "no_fill", "market_closed_before_arrival")
            else:
                # the order reached the exchange before settlement and the evidence to judge it never came:
                # unknown is not a known miss
                self._unresolve_entry(a, "settled_before_evidence")
            return a
        if a.qty_open > 0:
            if winner is None:
                self._unresolve_exit(a, "settlement_unknown")
                return a
            price = PAYOUT_PIPS if winner == a.side else 0
            self._post(a, "settle", t_ns, a.qty_open, price, None)
        a.exit_class = "forced_settlement"
        a.exit_done_ns = t_ns
        self._finish(a, "settled", t_ns=t_ns)
        return a

    # ---- invariants ------------------------------------------------
    def reconcile(self) -> None:
        cash = self.cfg.capital_micro + sum(e.cash_change for e in self.ledger)
        if cash != self.cash:
            raise ReconcileError(f"cash {self.cash} != ledger {cash}")
        inv: dict[tuple[str, str], int] = {}
        for e in self.ledger:
            k = (e.game_id, e.side)
            inv[k] = inv.get(k, 0) + (e.qty if e.kind == "buy" else -e.qty)
        for a in self.attempts:
            if a.qty_unresolved:
                k = (a.game_id, a.side)
                inv[k] = inv.get(k, 0) - a.qty_unresolved
            if a.qty_bought != a.qty_sold + a.qty_settled + a.qty_unresolved + a.qty_open:
                raise ReconcileError(f"units do not add up for {a.attempt_id}")
            if a.qty_open < 0:
                raise ReconcileError(f"negative open quantity for {a.attempt_id}")
        for k in set(inv) | set(self.inv):
            if inv.get(k, 0) != self.inv.get(k, 0):
                raise ReconcileError(f"inventory mismatch for {k}")
            if inv.get(k, 0) < 0:
                raise ReconcileError(f"negative inventory for {k}")

    def summary(self) -> dict:
        res = [a for a in self.attempts if a.net_micro is not None and a.state in ("flat", "settled")]
        return {
            "attempts": len([a for a in self.attempts if a.state != "rejected"]),
            "rejected": len([a for a in self.attempts if a.state == "rejected"]),
            "fills": len([a for a in self.attempts if a.qty_bought > 0]),
            "no_fill": len([a for a in self.attempts if a.state == "no_fill"]),
            "entry_unresolved": len([a for a in self.attempts if a.state == "entry_unresolved"]),
            "exit_unresolved": len([a for a in self.attempts if a.state == "exit_unresolved"]),
            "forced_settlement": len([a for a in self.attempts if a.exit_class == "forced_settlement"]),
            "delayed_exits": len([a for a in self.attempts if a.exit_class == "delayed"]),
            "net_micro": sum(a.net_micro for a in res),
            "cash_micro": self.cash,
            "open": len(self._active),
        }
