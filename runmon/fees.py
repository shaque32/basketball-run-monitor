"""Exchange fee models with exact integer arithmetic (micro-dollars).

Kalshi (docs/DATA_AUDIT.md, fee schedule effective 2026-07-07 and the "Fee
Rounding" page read 2026-12-19):
  model fee  = rate * multiplier * contracts * P * (1 - P), taker rate 0.07
  trade fee  = model fee rounded up to $0.000001
  the balance change (revenue - trade fee) is floored to the member's grid
  ($0.0001 direct member, $0.01 non-direct); the difference is a rounding fee
  that accumulates per order and is rebated in whole grid steps, never making
  a fill's net fee negative. There is no settlement fee.

All of these are inputs that the audit must keep current: the schedule is a
dated list, and a fill is charged with the entry in force at the fill time.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FeeResult:
    trade_fee: int        # micro-dollars
    rounding_fee: int
    rebate: int
    net_fee: int
    cash_change: int      # signed change of the cash balance for this fill, fees included


@dataclass
class OrderFeeState:
    """Per-order rounding accumulator."""
    acc: int = 0


class FeeModel:
    name = "base"

    def fill(self, order: OrderFeeState, action: str, price_pips: int, qty_centi: int, when_ns: int) -> FeeResult:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"name": self.name}


def _floor_grid(x: int, grid: int) -> int:
    return (x // grid) * grid  # floors toward minus infinity, which is what "floor" means for a debit


@dataclass
class KalshiFeeEntry:
    effective_ns: int
    taker_num: int = 7           # rate = num / den
    taker_den: int = 100
    multiplier_num: int = 1
    multiplier_den: int = 1


@dataclass
class KalshiTakerFee(FeeModel):
    """Taker fee with Kalshi's documented rounding. grid_micro: 100 = $0.0001 (direct member), 10_000 = $0.01."""
    schedule: list[KalshiFeeEntry] = field(default_factory=lambda: [KalshiFeeEntry(0)])
    grid_micro: int = 100
    name: str = "kalshi_taker"

    def entry_at(self, when_ns: int) -> KalshiFeeEntry:
        cur = None
        for e in sorted(self.schedule, key=lambda e: e.effective_ns):
            if e.effective_ns <= when_ns:
                cur = e
        if cur is None:
            raise ValueError("no fee schedule entry in force at the fill time")
        return cur

    def model_fee_micro(self, price_pips: int, qty_centi: int, when_ns: int) -> int:
        e = self.entry_at(when_ns)
        # dollars = rate * mult * (qty/100) * (P/1e4) * (1 - P/1e4); micro = that * 1e6, rounded up
        num = e.taker_num * e.multiplier_num * qty_centi * price_pips * (10_000 - price_pips)
        den = e.taker_den * e.multiplier_den * 10_000
        return -(-num // den)

    def fill(self, order: OrderFeeState, action: str, price_pips: int, qty_centi: int, when_ns: int) -> FeeResult:
        notional = price_pips * qty_centi
        revenue = -notional if action == "buy" else notional
        trade_fee = self.model_fee_micro(price_pips, qty_centi, when_ns)
        raw = revenue - trade_fee
        aligned = _floor_grid(raw, self.grid_micro)
        rounding_fee = raw - aligned
        order.acc += rounding_fee
        rebate = _floor_grid(order.acc, self.grid_micro)
        rebate = max(0, min(rebate, _floor_grid(trade_fee + rounding_fee, self.grid_micro)))
        order.acc -= rebate
        net = trade_fee + rounding_fee - rebate
        return FeeResult(trade_fee, rounding_fee, rebate, net, revenue - net)

    def describe(self) -> dict:
        return {"name": self.name, "grid_micro": self.grid_micro,
                "schedule": [vars(e) for e in self.schedule]}


@dataclass
class FlatPerContractFee(FeeModel):
    """Test-only model: a fixed charge per contract per leg (used by labelled fixtures)."""
    per_contract_micro: int = 0
    name: str = "flat_test_fee"

    def fill(self, order: OrderFeeState, action: str, price_pips: int, qty_centi: int, when_ns: int) -> FeeResult:
        notional = price_pips * qty_centi
        revenue = -notional if action == "buy" else notional
        fee = self.per_contract_micro * qty_centi // 100
        return FeeResult(fee, 0, 0, fee, revenue - fee)

    def describe(self) -> dict:
        return {"name": self.name, "per_contract_micro": self.per_contract_micro}


def fee_from_config(cfg: dict) -> FeeModel:
    kind = cfg.get("kind", "kalshi_taker")
    if kind == "kalshi_taker":
        sched = [KalshiFeeEntry(int(e.get("effective_ns", 0)), int(e.get("taker_num", 7)), int(e.get("taker_den", 100)),
                                int(e.get("multiplier_num", 1)), int(e.get("multiplier_den", 1)))
                 for e in cfg.get("schedule", [{}])]
        return KalshiTakerFee(sched, int(cfg.get("grid_micro", 100)))
    if kind == "flat":
        return FlatPerContractFee(int(cfg.get("per_contract_micro", 0)))
    raise ValueError(f"unknown fee kind {kind}")
