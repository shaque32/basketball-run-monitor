"""Historical ("backfill") log builder for Kalshi NBA game-winner data downloaded by scripts/backfill_kalshi.py.

Everything is deterministic and integer-valued. Records carry origin "backfill": scenario analysis only
(evidence tier "prints"), never forward evidence.

Honest limits of this reconstruction:
  * The historical play-by-play feed holds only the FINAL version of every play. Revisions, deletions and
    late corrections that a live recorder would have seen cannot be reproduced (every pbp record has rev 0).
  * Receipt time of a play is its provider wall clock (unix seconds) plus an assumed delay. Providers with
    coarse wall clocks (many plays sharing one second) fail the per-second receipt rule in the schedule table.
  * Trade prints exist only for the home (primary) market and carry no depth.

CLI:
  python -m runmon.backfill schedule --root data/raw/kalshi --out data/derived/schedule.csv
  python -m runmon.backfill log --event KXNBAGAME-... --root data/raw/kalshi --out data/logs/backfill
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field

from .adapters.kalshi_norm import normalize_game_stats
from .core import NS, GameMeta, Record, TeamSide, line_hash, log_digest
from .possession import reduce_possessions

MIN_TRADES_MARKET = 1000
MIN_WALL_DISTINCT = 0.8
MIN_PLAYS = 300
MIN_PERIODS = 4
SHRINK_GAMES = 5
PRIOR_LEAD_S = 600           # pre-game quote must be at least 10 minutes before the scheduled start
TRADE_PRE_WINDOW_NS = 20 * 60 * NS
STREAM_PRIORITY = {"meta": 0, "trade": 1, "pbp": 2, "status": 3}

_MONTHS = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_TICKER_RE = re.compile(r"^[A-Z0-9]+-(\d\d)([A-Z]{3})(\d\d)([A-Z0-9]+)$")
_PRICE_RE = re.compile(r"^(\d+)(?:\.(\d{1,4}))?$")
_COUNT_RE = re.compile(r"^(\d+)(?:\.(\d{1,2}))?$")
_TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|\+00:00)$")

_sec_cache: dict[str, int] = {}


# ----------------------------------------------------------------------------------------------- parsing
def parse_rfc3339_ns(s: str) -> int:
    """Exact integer-nanosecond parse of an RFC3339 UTC time, any 0-9 fractional digits."""
    m = _TS_RE.match(s.strip())
    if not m:
        raise ValueError(f"bad timestamp {s!r}")
    base, frac, _ = m.groups()
    sec = _sec_cache.get(base)
    if sec is None:
        sec = int(dt.datetime.fromisoformat(base).replace(tzinfo=dt.timezone.utc).timestamp())
        _sec_cache[base] = sec
    return sec * NS + (int(frac.ljust(9, "0")) if frac else 0)


def fast_pips(s: str) -> int:
    """'0.4700' -> 4700. Exact; at most 4 decimals (1 pip)."""
    m = _PRICE_RE.match(s)
    if not m:
        raise ValueError(f"bad price {s!r}")
    return int(m.group(1)) * 10_000 + (int(m.group(2).ljust(4, "0")) if m.group(2) else 0)


def fast_centi(s: str) -> int:
    """'12.00' -> 1200. Exact; at most 2 decimals."""
    m = _COUNT_RE.match(s)
    if not m:
        raise ValueError(f"bad count {s!r}")
    return int(m.group(1)) * 100 + (int(m.group(2).ljust(2, "0")) if m.group(2) else 0)


def ticker_date(event_ticker: str) -> str | None:
    """KXNBAGAME-26DEC19PORCHA -> '2026-12-19' (US game date)."""
    m = _TICKER_RE.match(event_ticker)
    if not m or m.group(2) not in _MONTHS:
        return None
    return f"20{m.group(1)}-{_MONTHS[m.group(2)]:02d}-{m.group(3)}"


def _load_json(path: str):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ----------------------------------------------------------------------------------------------- raw game
@dataclass
class RawGame:
    event_dir: str
    event_ticker: str
    milestone: dict | None = None
    event: dict | None = None          # the inner "event" object
    live_data: dict | None = None      # live_data.details
    game_stats: dict | None = None
    candles: dict[str, list] = field(default_factory=dict)   # market ticker -> candlesticks
    trades_files: dict[str, str] = field(default_factory=dict)  # market ticker -> csv path
    missing: list[str] = field(default_factory=list)
    _trade_cache: dict[str, list] = field(default_factory=dict, repr=False)

    @property
    def details(self) -> dict:
        return (self.milestone or {}).get("details") or {}

    @property
    def home_id(self) -> str | None:
        return self.details.get("home_team_id")

    @property
    def away_id(self) -> str | None:
        return self.details.get("away_team_id")

    @property
    def markets(self) -> list[dict]:
        return list((self.event or {}).get("markets") or [])

    def market_for(self, team_id: str | None) -> dict | None:
        """The unique market whose custom_strike team is team_id (None if absent or ambiguous)."""
        if team_id is None:
            return None
        ms = [m for m in self.markets if (m.get("custom_strike") or {}).get("basketball_team") == team_id]
        return ms[0] if len(ms) == 1 else None

    @property
    def home_market(self) -> dict | None:
        return self.market_for(self.home_id)

    @property
    def away_market(self) -> dict | None:
        return self.market_for(self.away_id)

    @property
    def mapped(self) -> bool:
        ms = self.markets
        h, a = self.home_market, self.away_market
        return (len(ms) == 2 and h is not None and a is not None and h is not a and self.home_id != self.away_id)

    @property
    def primary_ticker(self) -> str | None:
        h = self.home_market
        return h["ticker"] if h else None

    def provider(self) -> str | None:
        gs = self.game_stats or {}
        for p in (gs.get("pbp") or {}).get("periods") or []:
            for e in p.get("events") or []:
                pid = str(e.get("play_id") or "")
                if ":" in pid:
                    return pid.split(":", 1)[0]
                break
        return (self.live_data or {}).get("provider")

    def final_score(self) -> tuple[int, int] | None:
        ld = self.live_data or {}
        h, a = ld.get("home_points"), ld.get("away_points")
        if isinstance(h, int) and isinstance(a, int):
            return h, a
        return None

    def trades(self) -> list[tuple[int, int, int, str, bool]]:
        """Home-market prints as (src_ts_ns, yes_price_pips, count_centi, taker_side, block), time-sorted (stable)."""
        t = self.primary_ticker
        path = self.trades_files.get(t) if t else None
        if not path:
            return []
        if path not in self._trade_cache:
            self._trade_cache[path] = read_trades(path)
        return self._trade_cache[path]

    def n_trade_lines(self) -> int | None:
        t = self.primary_ticker
        path = self.trades_files.get(t) if t else None
        if not path:
            return None
        with open(path, "rb") as f:
            return max(0, sum(1 for _ in f) - 1)


def read_trades(path: str) -> list[tuple[int, int, int, str, bool]]:
    out = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().strip()
        if header != "created_time,yes_price_dollars,count_fp,taker_outcome_side,is_block_trade":
            raise ValueError(f"{path}: unexpected header {header!r}")
        for ln, line in enumerate(f, 2):
            line = line.strip()
            if not line:
                continue
            parts = line.split(",")
            if len(parts) != 5:
                raise ValueError(f"{path}:{ln}: bad row")
            ts, price, cnt, side, blk = parts
            if side not in ("yes", "no"):
                raise ValueError(f"{path}:{ln}: bad taker side {side!r}")
            if blk not in ("0", "1", "True", "False", "true", "false"):
                raise ValueError(f"{path}:{ln}: bad block flag {blk!r}")
            out.append((parse_rfc3339_ns(ts), fast_pips(price), fast_centi(cnt), side, blk in ("1", "True", "true")))
    out.sort(key=lambda r: r[0])   # stable: equal times keep file order
    return out


def iter_event_dirs(root: str) -> list[str]:
    """Sorted full paths of per-game directories under root."""
    if not os.path.isdir(root):
        return []
    return [os.path.join(root, n) for n in sorted(os.listdir(root))
            if n.startswith("KX") and os.path.isdir(os.path.join(root, n))]


def load_raw_game(event_dir: str) -> RawGame:
    """Parse whatever is on disk for one game; absent or unreadable files are listed in `missing`."""
    event_dir = event_dir.rstrip("/")
    rg = RawGame(event_dir, os.path.basename(event_dir))
    rg.milestone = _load_json(os.path.join(event_dir, "milestone.json"))
    ev = _load_json(os.path.join(event_dir, "event.json"))
    if isinstance(ev, dict):
        rg.event = ev.get("event") if isinstance(ev.get("event"), dict) else ev
    ld = _load_json(os.path.join(event_dir, "live_data.json"))
    if isinstance(ld, dict):
        inner = ld.get("live_data") if isinstance(ld.get("live_data"), dict) else ld
        rg.live_data = inner.get("details") if isinstance(inner.get("details"), dict) else None
    rg.game_stats = _load_json(os.path.join(event_dir, "game_stats.json"))
    for name, attr in (("milestone", rg.milestone), ("event", rg.event), ("live_data", rg.live_data),
                       ("game_stats", rg.game_stats)):
        if not attr:
            rg.missing.append(name)
    try:
        names = sorted(os.listdir(event_dir))
    except OSError:
        names = []
    for n in names:
        if n.startswith("candles_") and n.endswith(".json"):
            c = _load_json(os.path.join(event_dir, n))
            if isinstance(c, dict):
                rg.candles[n[len("candles_"):-len(".json")]] = c.get("candlesticks") or []
        elif n.startswith("trades_") and n.endswith(".csv"):
            rg.trades_files[n[len("trades_"):-len(".csv")]] = os.path.join(event_dir, n)
    if rg.primary_ticker and rg.primary_ticker not in rg.candles:
        rg.missing.append("candles_home")
    if rg.primary_ticker and rg.primary_ticker not in rg.trades_files:
        rg.missing.append("trades_home")
    return rg


# ----------------------------------------------------------------------------------------------- meta
def _start_ns(raw: RawGame) -> int | None:
    sd = (raw.milestone or {}).get("start_date")
    try:
        return parse_rfc3339_ns(sd) if sd else None
    except ValueError:
        return None


def build_meta(raw: RawGame, priors: dict) -> GameMeta:
    h, a = raw.home_market, raw.away_market
    if h is None or a is None:
        raise ValueError(f"{raw.event_ticker}: cannot map home/away markets")
    home = TeamSide(code=h["ticker"].rsplit("-", 1)[-1], name=h.get("yes_sub_title") or "", team_id=raw.home_id,
                    market_ticker=h["ticker"])
    away = TeamSide(code=a["ticker"].rsplit("-", 1)[-1], name=a.get("yes_sub_title") or "", team_id=raw.away_id,
                    market_ticker=a["ticker"])
    res = h.get("result")
    mapping = {"source": "backfill", "milestone_id": (raw.milestone or {}).get("id"), "priors": dict(priors or {}),
               "result_home_wins": True if res == "yes" else False if res == "no" else None}
    try:  # optional worker-owned verifier; never required
        from .adapters import kalshi_mapping  # type: ignore

        chk = kalshi_mapping.map_game(raw.milestone, {"event": raw.event}, allow_settled=True)
        chk = json.loads(json.dumps(chk, default=lambda o: getattr(o, "__dict__", str(o))))
        mapping["checks"] = chk
    except Exception:
        pass
    return GameMeta(game_id=raw.event_ticker, home=home, away=away, scheduled_start_ns=_start_ns(raw),
                    event_ticker=raw.event_ticker, provider=raw.provider(), mapping=mapping,
                    primary_ticker=h["ticker"], tick_pips=100)


# ----------------------------------------------------------------------------------------------- records
def _pbp_with_wall(raw: RawGame) -> list[tuple[dict, int]]:
    """Normalised plays with a receipt wall-clock second each (missing/0 -> previous play's time)."""
    plays = normalize_game_stats(raw.game_stats or {}, raw.home_id or "", raw.away_id or "")
    out: list[tuple[dict, int]] = []
    prev = 0
    for p in plays:
        w = p.get("src_wall_s")
        if not isinstance(w, (int, float)) or w <= 0:
            w = prev
        w = int(w)
        prev = w
        out.append((p, w))
    # leading plays without any time borrow the first known time (nothing earlier exists)
    first = next((w for _, w in out if w > 0), 0)
    out = [(p, w if w > 0 else first) for p, w in out]
    return [(p, w) for p, w in out if w > 0]


def _status_base_ns(raw: RawGame) -> int | None:
    h = raw.home_market or {}
    for k in ("settlement_ts", "close_time"):
        v = h.get(k)
        if v:
            try:
                return parse_rfc3339_ns(v)
            except ValueError:
                pass
    return None


def build_records(raw: RawGame, priors: dict, pbp_delay_ns: int = 0, trade_delay_ns: int = 0,
                  include_trades: bool = True) -> list[Record]:
    """Receipt-ordered canonical records (origin "backfill"), n contiguous, prev "" (not hash-chained here).

    The historical feed has only the final version of each play; revisions cannot be reproduced.
    Ties at equal recv_ns: meta < trade < pbp < status, then original order (the market print is assumed
    to have been seen first, which is the conservative choice for a pbp-triggered strategy).
    """
    if pbp_delay_ns < 0 or trade_delay_ns < 0:
        raise ValueError("delays must be >= 0 (a negative delay would backdate information)")
    meta = build_meta(raw, priors)
    ticker = meta.primary_ticker
    plays = _pbp_with_wall(raw)
    trades = raw.trades() if include_trades else []

    # (recv_ns, priority, idx, stream, payload, src_ts_ns, src_id)
    items: list[tuple] = []
    for i, (p, w) in enumerate(plays):
        items.append((w * NS + pbp_delay_ns, 2, i, "pbp", p, w * NS, p["play_id"]))

    first_pbp_ns = min((w for _, w in plays), default=None)
    first_pbp_ns = first_pbp_ns * NS if first_pbp_ns is not None else None

    base = _status_base_ns(raw)
    last_src = max([w * NS for _, w in plays] + ([trades[-1][0]] if trades else []), default=None)
    if base is None:
        base = (last_src + 60 * NS) if last_src is not None else None

    if trades:
        lo = (first_pbp_ns - TRADE_PRE_WINDOW_NS) if first_pbp_ns is not None else None
        for i, (ts, pr, cnt, side, blk) in enumerate(trades):
            if lo is not None and ts < lo:
                continue
            if base is not None and ts > base:
                continue
            items.append((ts + trade_delay_ns, 1, i, "trade",
                          {"ticker": ticker, "yes_price": pr, "count": cnt, "taker_side": side, "block": blk}, ts, None))
    items.sort(key=lambda x: (x[0], x[1], x[2]))

    start = meta.scheduled_start_ns
    earliest = items[0][0] if items else (start if start is not None else 0)
    meta_ns = earliest - NS
    if start is not None:
        meta_ns = min(meta_ns, start - 30 * 60 * NS)
    out: list[Record] = [Record(0, "meta", meta_ns, meta.to_payload(), None, None, None, 0, "backfill", "")]
    for it in items:
        out.append(Record(len(out), it[3], it[0], it[4], None, it[5], it[6], 0, "backfill", ""))

    res = (raw.home_market or {}).get("result")
    if base is None:
        base = out[-1].recv_ns + 60 * NS
    status_ns = max(base, out[-1].recv_ns)
    out.append(Record(len(out), "status", status_ns,
                      {"ticker": ticker, "status": "settled" if res in ("yes", "no") else "closed",
                       "result": res if res in ("yes", "no") else None},
                      None, base, None, 0, "backfill", ""))
    return out


def write_log(records: list[Record], path: str) -> str:
    """Write a real hash-chained log file (fresh; refuses to append to an existing file). Returns its sha256."""
    if os.path.exists(path):
        raise FileExistsError(path)
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    prev = ""
    last = -1
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for i, r in enumerate(records):
            if r.recv_ns < last:
                raise ValueError(f"records not in receipt order at {i}")
            last = r.recv_ns
            r2 = Record(i, r.stream, r.recv_ns, r.payload, r.mono_ns, r.src_ts_ns, r.src_id, r.rev, r.origin, prev)
            line = r2.to_json()
            f.write(line + "\n")
            prev = line_hash(line)
    os.replace(tmp, path)
    return log_digest(path)


# ----------------------------------------------------------------------------------------------- priors
def _schedule(root: str) -> list[dict]:
    s = _load_json(os.path.join(root, "_schedule.json"))
    return s if isinstance(s, list) else []


def _candle_mid(candles: list, cutoff_s: int) -> float | None:
    best = None
    for c in candles:
        t = c.get("end_period_ts")
        if isinstance(t, int) and t <= cutoff_s and (best is None or t > best["end_period_ts"]):
            best = c
    if best is None:
        return None
    try:
        b = (best.get("yes_bid") or {}).get("close_dollars")
        a = (best.get("yes_ask") or {}).get("close_dollars")
        if b in (None, "") or a in (None, ""):
            return None
        mid = (fast_pips(b) + fast_pips(a)) / 2 / 10_000
    except ValueError:
        return None
    return round(min(0.98, max(0.02, mid)), 4)


def _game_index(root: str) -> list[dict]:
    """One row per known game (schedule plus directories): ticker, date, ids, start, dir."""
    rows: dict[str, dict] = {}
    for m in _schedule(root):
        t = (m.get("details") or {}).get("main_game_event_ticker")
        if t:
            rows[t] = {"ticker": t, "milestone": m}
    for d in iter_event_dirs(root):
        t = os.path.basename(d)
        ms = _load_json(os.path.join(d, "milestone.json"))
        if isinstance(ms, dict) and t not in rows:
            rows[t] = {"ticker": t, "milestone": ms}
    out = []
    for t, r in rows.items():
        m = r["milestone"]
        det = m.get("details") or {}
        out.append({"ticker": t, "date": ticker_date(t) or (m.get("start_date") or "")[:10], "home_id": det.get("home_team_id"),
                    "away_id": det.get("away_team_id"), "start": m.get("start_date"), "dir": os.path.join(root, t)})
    out.sort(key=lambda r: (r["date"], r["ticker"]))
    return out


def compute_priors(root: str) -> dict[str, dict]:
    """Pre-tip information only. For each game:
      pre_home_prob  mid of the home market's last 1-minute candle (yes_bid.close, yes_ask.close) ending at
                     least 10 minutes before the scheduled start; None if unavailable; clamped to [0.02, 0.98].
      home_net/away_net  shrunk season-to-date mean point differential per game, sum(margin)/(games+5), from
                     games on STRICTLY EARLIER US game dates (same-day games never inform each other).
      home_games/away_games  games behind each average.
    """
    idx = _game_index(root)
    sums: dict[str, int] = {}
    games: dict[str, int] = {}
    out: dict[str, dict] = {}
    i = 0
    while i < len(idx):
        j = i
        while j < len(idx) and idx[j]["date"] == idx[i]["date"]:
            j += 1
        day = idx[i:j]
        finals = []
        for g in day:
            hid, aid = g["home_id"], g["away_id"]
            hn = sums.get(hid, 0) / (games.get(hid, 0) + SHRINK_GAMES) if hid else None
            an = sums.get(aid, 0) / (games.get(aid, 0) + SHRINK_GAMES) if aid else None
            pre = None
            rg = load_raw_game(g["dir"]) if os.path.isdir(g["dir"]) else None
            if rg is not None:
                hm = rg.home_market
                st = _start_ns(rg)
                if hm and st is not None and hm["ticker"] in rg.candles:
                    pre = _candle_mid(rg.candles[hm["ticker"]], st // NS - PRIOR_LEAD_S)
                fs = rg.final_score() if (rg.live_data or {}).get("status") in (None, "closed", "finished") else None
                if fs is not None and hid and aid:
                    finals.append((hid, aid, fs[0] - fs[1]))
            out[g["ticker"]] = {"pre_home_prob": pre, "home_net": hn, "away_net": an,
                                "home_games": games.get(hid, 0) if hid else 0, "away_games": games.get(aid, 0) if aid else 0}
        for hid, aid, mg in finals:      # update only after the whole day is priced
            sums[hid] = sums.get(hid, 0) + mg
            sums[aid] = sums.get(aid, 0) - mg
            games[hid] = games.get(hid, 0) + 1
            games[aid] = games.get(aid, 0) + 1
        i = j
    return out


# ----------------------------------------------------------------------------------------------- schedule table
SCHEDULE_FIELDS = ["event_ticker", "game_date", "start_utc", "milestone_status", "home", "away", "provider", "n_plays",
                   "n_periods", "final_home", "final_away", "score_reconciles", "wall_clock_distinct_frac", "pbp_ok",
                   "n_trades", "trades_ok", "candles_ok", "pre_home_prob", "eligible_basketball", "eligible_market",
                   "exclusion_reason"]


def _row_for(m: dict, root: str, priors: dict) -> dict:
    det = m.get("details") or {}
    t = det.get("main_game_event_ticker") or ""
    row = {k: None for k in SCHEDULE_FIELDS}
    row.update(event_ticker=t, game_date=ticker_date(t), start_utc=m.get("start_date"), milestone_status=det.get("status"),
               n_plays=0, n_periods=0, score_reconciles=False, wall_clock_distinct_frac=0.0, pbp_ok=False,
               n_trades=0, trades_ok=False, candles_ok=False, eligible_basketball=False, eligible_market=False)
    reasons: list[str] = []
    d = os.path.join(root, t) if t else ""
    if not t or not os.path.isdir(d):
        row["exclusion_reason"] = "no_directory" if t else "no_event_ticker"
        row["_reasons"] = [row["exclusion_reason"]]
        return row
    rg = load_raw_game(d)
    if not rg.mapped:
        reasons.append("not_mapped")
    else:
        row["home"] = rg.home_market["ticker"].rsplit("-", 1)[-1]
        row["away"] = rg.away_market["ticker"].rsplit("-", 1)[-1]
    row["provider"] = rg.provider()
    fs = rg.final_score()
    if fs:
        row["final_home"], row["final_away"] = fs
    else:
        reasons.append("no_final_score")
    plays = normalize_game_stats(rg.game_stats or {}, rg.home_id or "", rg.away_id or "") if rg.game_stats else []
    periods = (((rg.game_stats or {}).get("pbp") or {}).get("periods")) or []
    row["n_plays"], row["n_periods"] = len(plays), len(periods)
    if plays:
        walls = [p.get("src_wall_s") for p in plays]
        row["wall_clock_distinct_frac"] = round(len({w for w in walls if w}) / len(plays), 4)
        red = reduce_possessions(plays)
        row["score_reconciles"] = bool(red.reconciles() and fs is not None and (red.final_home, red.final_away) == fs)
    row["pbp_ok"] = len(periods) >= MIN_PERIODS and len(plays) >= MIN_PLAYS
    if not rg.game_stats:
        reasons.append("no_game_stats")
    elif not row["pbp_ok"]:
        reasons.append(f"pbp_short(periods={len(periods)},plays={len(plays)})")
    if plays and not row["score_reconciles"]:
        reasons.append("score_not_reconciled")
    hm = rg.home_market
    row["candles_ok"] = bool(hm and rg.candles.get(hm["ticker"]))
    n_tr = rg.n_trade_lines()
    row["n_trades"] = n_tr if n_tr is not None else 0
    row["trades_ok"] = n_tr is not None and n_tr >= MIN_TRADES_MARKET
    pr = priors.get(t) or {}
    row["pre_home_prob"] = pr.get("pre_home_prob")
    row["eligible_basketball"] = rg.mapped and row["pbp_ok"] and row["score_reconciles"]
    market_reasons = []
    if n_tr is None:
        market_reasons.append("no_trades_file")
    elif n_tr < MIN_TRADES_MARKET:
        market_reasons.append(f"trades<{MIN_TRADES_MARKET}")
    if row["wall_clock_distinct_frac"] < MIN_WALL_DISTINCT:
        market_reasons.append(f"coarse_wall_clock(<{MIN_WALL_DISTINCT})")
    if row["pre_home_prob"] is None:
        market_reasons.append("no_pre_game_quote")
    row["eligible_market"] = bool(row["eligible_basketball"] and not market_reasons)
    allr = reasons + market_reasons
    row["_reasons"] = allr
    row["exclusion_reason"] = ";".join(allr) if not row["eligible_market"] else ""
    return row


def build_schedule_table(root: str) -> list[dict]:
    """One row per scheduled game in _schedule.json (including games with no directory). Eligibility never
    uses the game outcome or total volume: eligible_market's trade count is a data-availability rule."""
    priors = compute_priors(root)
    rows = []
    for m in _schedule(root):
        r = _row_for(m, root, priors)
        r.pop("_reasons", None)
        rows.append(r)
    return rows


def summarize(rows: list[dict]) -> str:
    lines = [f"games scheduled: {len(rows)}",
             f"with directory: {sum(1 for r in rows if r['exclusion_reason'] not in ('no_directory', 'no_event_ticker'))}",
             f"eligible_basketball: {sum(1 for r in rows if r['eligible_basketball'])}",
             f"eligible_market: {sum(1 for r in rows if r['eligible_market'])}"]
    c: Counter = Counter()
    for r in rows:
        for x in (r["exclusion_reason"] or "").split(";"):
            if x:
                c[re.sub(r"\(.*", "", x)] += 1
    lines.append("exclusion reasons (a game may have several):")
    lines += [f"  {k}: {v}" for k, v in sorted(c.items())]
    for title, key in (("by month (total/elig_basketball/elig_market)", lambda r: (r["game_date"] or "")[:7]),
                       ("by provider (total/elig_basketball/elig_market)", lambda r: r["provider"] or "none")):
        lines.append(title + ":")
        agg: dict = {}
        for r in rows:
            a = agg.setdefault(key(r), [0, 0, 0])
            a[0] += 1
            a[1] += bool(r["eligible_basketball"])
            a[2] += bool(r["eligible_market"])
        lines += [f"  {k or '?'}: {a[0]}/{a[1]}/{a[2]}" for k, a in sorted(agg.items())]
    return "\n".join(lines)


def write_schedule_csv(rows: list[dict], out: str) -> None:
    d = os.path.dirname(out)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SCHEDULE_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r[k] is None else r[k]) for k in SCHEDULE_FIELDS})


# ----------------------------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m runmon.backfill")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("schedule")
    a.add_argument("--root", default="data/raw/kalshi")
    a.add_argument("--out", default="data/derived/schedule.csv")
    b = sub.add_parser("log")
    b.add_argument("--event", required=True)
    b.add_argument("--root", default="data/raw/kalshi")
    b.add_argument("--out", default="data/logs/backfill")
    b.add_argument("--pbp-delay-s", type=float, default=0.0)
    b.add_argument("--trade-delay-s", type=float, default=0.0)
    args = ap.parse_args(argv)
    if args.cmd == "schedule":
        rows = build_schedule_table(args.root)
        write_schedule_csv(rows, args.out)
        print(summarize(rows))
        print(f"wrote {args.out}")
        return 0
    priors = compute_priors(args.root)
    raw = load_raw_game(os.path.join(args.root, args.event))
    recs = build_records(raw, priors.get(args.event, {}), int(args.pbp_delay_s * NS), int(args.trade_delay_s * NS))
    path = os.path.join(args.out, f"{args.event}.jsonl")
    if os.path.exists(path):
        os.remove(path)     # derived file: rebuilt deterministically
    digest = write_log(recs, path)
    print(f"{path} records={len(recs)} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
