"""Core contracts: units, the append-only event log and canonical record shapes.

Units (all integers, no floats in accounting):
  price  -> "pips": 1 pip = $0.0001, so 100 pips = 1 cent and 10_000 pips = $1
  qty    -> centi-contracts: 100 = one contract (Kalshi supports fractional size)
  money  -> micro-dollars: 1_000_000 = $1.  cost_micro = price_pips * qty_centi
  time   -> integer nanoseconds since the Unix epoch (UTC)

Log record (one JSON object per line, append-only, receipt order):
  n        line index, contiguous from 0
  stream   one of STREAMS
  recv_ns  local receipt time (UTC ns); non-decreasing within a file
  mono_ns  local monotonic clock at receipt, or null when unknown
  src_ts_ns  source timestamp when the source gives one, else null
  src_id   source identifier (play id, trade id, ...) or null
  rev      revision counter for the same src_id (0 = first sight)
  origin   live | backfill | synthetic | fixture
  payload  stream-specific object (see docs/ARCHITECTURE.md)
  prev     sha256 of the previous line (hex), "" for the first line

Only `origin == "live"` records can ever count as empirical forward evidence.
`synthetic` and `fixture` test software only and are rejected by every
empirical report (see runmon.eval.guards).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

PIPS_PER_DOLLAR = 10_000
PIPS_PER_CENT = 100
CENTI = 100  # centi-contracts per contract
MICRO = 1_000_000
NS = 1_000_000_000

STREAMS = ("meta", "pbp", "book", "trade", "status", "live", "tap", "tag", "prompt", "session", "heartbeat", "gap")
ORIGINS = ("live", "backfill", "synthetic", "fixture")
EMPIRICAL_ORIGINS = ("live", "backfill")

# canonical play-by-play event types
ETYPES = (
    "start_period", "end_period", "jump_ball", "made2", "made3", "miss2", "miss3", "ft_made", "ft_miss",
    "rebound", "turnover", "foul_shooting", "foul_personal", "foul_offensive", "foul_technical",
    "foul_flagrant", "timeout", "substitution", "review", "other",
)


def dollars_to_pips(s: str | float | int) -> int:
    """Exact conversion of a decimal dollar string like '0.4200' to pips."""
    from decimal import Decimal

    d = Decimal(str(s)) * PIPS_PER_DOLLAR
    if d != d.to_integral_value():
        raise ValueError(f"price {s!r} is finer than 1 pip")
    return int(d)


def count_to_centi(s: str | float | int) -> int:
    from decimal import Decimal

    d = Decimal(str(s)) * CENTI
    if d != d.to_integral_value():
        raise ValueError(f"count {s!r} is finer than 0.01 contract")
    return int(d)


def micro_to_dollars_str(m: int) -> str:
    sign = "-" if m < 0 else ""
    m = abs(int(m))
    return f"{sign}{m // MICRO}.{m % MICRO:06d}"


def other(side: str) -> str:
    return "away" if side == "home" else "home"


@dataclass
class Record:
    n: int
    stream: str
    recv_ns: int
    payload: dict
    mono_ns: int | None = None
    src_ts_ns: int | None = None
    src_id: str | None = None
    rev: int = 0
    origin: str = "live"
    prev: str = ""

    def to_json(self) -> str:
        return json.dumps(
            {"n": self.n, "stream": self.stream, "recv_ns": self.recv_ns, "mono_ns": self.mono_ns,
             "src_ts_ns": self.src_ts_ns, "src_id": self.src_id, "rev": self.rev, "origin": self.origin,
             "payload": self.payload, "prev": self.prev},
            sort_keys=True, separators=(",", ":"))

    @staticmethod
    def from_json(line: str) -> "Record":
        d = json.loads(line)
        return Record(d["n"], d["stream"], d["recv_ns"], d["payload"], d.get("mono_ns"), d.get("src_ts_ns"),
                      d.get("src_id"), d.get("rev", 0), d.get("origin", "live"), d.get("prev", ""))


def line_hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class LogError(RuntimeError):
    pass


class EventLog:
    """Append-only JSONL log with a hash chain. One file per game.

    The writer never rewrites or truncates. Corrections arrive as new records
    with a higher `rev`. `recv_ns` must be non-decreasing; a record that would
    go backwards in time is refused (never backdate anything).
    """

    def __init__(self, path: str, origin: str = "live"):
        if origin not in ORIGINS:
            raise LogError(f"bad origin {origin}")
        self.path = path
        self.origin = origin
        self._n = 0
        self._prev = ""
        self._last_recv = -1
        self._revs: dict[tuple[str, str], int] = {}
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        if os.path.exists(path):
            for rec, line in _iter_lines(path):
                self._n = rec.n + 1
                self._prev = line_hash(line)
                self._last_recv = rec.recv_ns
                if rec.src_id is not None:
                    self._revs[(rec.stream, rec.src_id)] = rec.rev
        self._f = open(path, "a", encoding="utf-8")

    def append(self, stream: str, payload: dict, recv_ns: int | None = None, mono_ns: int | None = None,
               src_ts_ns: int | None = None, src_id: str | None = None) -> Record:
        if stream not in STREAMS:
            raise LogError(f"unknown stream {stream}")
        if recv_ns is None:
            recv_ns = time.time_ns()
            mono_ns = time.monotonic_ns() if mono_ns is None else mono_ns
        if recv_ns < self._last_recv:
            raise LogError(f"recv_ns went backwards ({recv_ns} < {self._last_recv}); records are never backdated")
        rev = 0
        if src_id is not None:
            key = (stream, src_id)
            rev = self._revs[key] + 1 if key in self._revs else 0
            self._revs[key] = rev
        rec = Record(self._n, stream, int(recv_ns), payload, mono_ns, src_ts_ns, src_id, rev, self.origin, self._prev)
        line = rec.to_json()
        self._f.write(line + "\n")
        self._f.flush()
        self._n += 1
        self._prev = line_hash(line)
        self._last_recv = rec.recv_ns
        return rec

    def close(self) -> None:
        if self._f.closed:
            return
        try:
            self._f.flush()
            os.fsync(self._f.fileno())
        except OSError:
            pass
        self._f.close()

    def __enter__(self) -> "EventLog":
        return self

    def __exit__(self, *a: Any) -> None:
        self.close()


def _iter_lines(path: str) -> Iterator[tuple[Record, str]]:
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line:
                yield Record.from_json(line), line


def read_log(path: str, verify: bool = True) -> list[Record]:
    """Read a log in receipt (file) order. With verify, check index, time order and hash chain."""
    out: list[Record] = []
    prev = ""
    last = -1
    for rec, line in _iter_lines(path):
        if verify:
            if rec.n != len(out):
                raise LogError(f"{path}: line index {rec.n} != {len(out)}")
            if rec.prev != prev:
                raise LogError(f"{path}: hash chain broken at n={rec.n}")
            if rec.recv_ns < last:
                raise LogError(f"{path}: recv_ns not monotone at n={rec.n}")
        prev = line_hash(line)
        last = rec.recv_ns
        out.append(rec)
    return out


def log_digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def renumber(records: Iterable[Record]) -> list[Record]:
    """Rebuild n/prev for an in-memory list (used by tests and stress transforms). Does not touch a file."""
    out: list[Record] = []
    prev = ""
    for i, r in enumerate(records):
        r2 = Record(i, r.stream, r.recv_ns, r.payload, r.mono_ns, r.src_ts_ns, r.src_id, r.rev, r.origin, prev)
        prev = line_hash(r2.to_json())
        out.append(r2)
    return out


def shift_stream(records: list[Record], streams: tuple[str, ...], delay_ns: int) -> list[Record]:
    """Stress transform: delay the local receipt of some streams by `delay_ns` >= 0 and re-sort.

    Used for feed-delay sensitivity. Only delays are allowed; a negative shift
    would backdate information and is refused. Stable for equal times.
    """
    if delay_ns < 0:
        raise LogError("negative shift would backdate records")
    shifted = [Record(r.n, r.stream, r.recv_ns + (delay_ns if r.stream in streams else 0), r.payload, r.mono_ns,
                      r.src_ts_ns, r.src_id, r.rev, r.origin, "") for r in records]
    shifted.sort(key=lambda r: (r.recv_ns, r.n))
    return renumber(shifted)


@dataclass
class TeamSide:
    code: str
    name: str
    team_id: str | None
    market_ticker: str | None


@dataclass
class GameMeta:
    """Payload of the `meta` record that opens every game log."""
    game_id: str
    home: TeamSide
    away: TeamSide
    scheduled_start_ns: int | None
    exchange: str = "kalshi"
    event_ticker: str | None = None
    provider: str | None = None
    mapping: dict = field(default_factory=dict)
    # which contract the simulator trades: YES/NO on `primary_ticker` (the home team's market).
    # exposure to HOME = buy YES on primary; exposure to AWAY = buy NO on primary.
    primary_ticker: str | None = None
    tick_pips: int = 100
    series: str = "KXNBAGAME"
    notes: str = ""

    def to_payload(self) -> dict:
        from dataclasses import asdict

        return asdict(self)

    @staticmethod
    def from_payload(p: dict) -> "GameMeta":
        p = dict(p)
        p["home"] = TeamSide(**p["home"])
        p["away"] = TeamSide(**p["away"])
        return GameMeta(**p)
