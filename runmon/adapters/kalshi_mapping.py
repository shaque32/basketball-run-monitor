"""Map one Kalshi NBA game (milestone + event) to a verified game-winner contract.

Every check is recorded; anything ambiguous rejects the game. Nothing here
touches the network: callers pass the milestone dict and the event dict
(`GET /events/{t}?with_nested_markets=true` -> its "event" object, or the whole
response, both accepted).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from ..core import NS, GameMeta, TeamSide, dollars_to_pips

SERIES = "KXNBAGAME"
_MONTHS = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_TICKER_RE = re.compile(r"^(?P<series>[A-Z0-9]+)-(?P<yy>\d{2})(?P<mon>[A-Z]{3})(?P<dd>\d{2})(?P<teams>[A-Z0-9]+)$")
SETTLED_STATUSES = ("settled", "finalized", "determined")


@dataclass
class MappingResult:
    ok: bool
    meta: GameMeta | None
    reasons: list[str] = field(default_factory=list)
    checks: dict = field(default_factory=dict)


def parse_rfc3339(s: str) -> datetime:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # trim fractional seconds beyond microseconds
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def rfc3339_to_ns(s: str) -> int:
    dt = parse_rfc3339(s)
    return int((dt - datetime(1970, 1, 1, tzinfo=timezone.utc)) / timedelta(microseconds=1)) * 1000


def parse_event_ticker(t: str) -> dict | None:
    """KXNBAGAME-26DEC19PORCHA -> {series, date, teams}. teams is AWAY+HOME codes (6 letters for the NBA)."""
    m = _TICKER_RE.match(t or "")
    if not m or m["mon"] not in _MONTHS:
        return None
    try:
        from datetime import date

        d = date(2000 + int(m["yy"]), _MONTHS[m["mon"]], int(m["dd"]))
    except ValueError:
        return None
    return {"series": m["series"], "date": d, "teams": m["teams"]}


def _check(checks: dict, reasons: list[str], name: str, passed: bool, why: str, detail=None) -> bool:
    checks[name] = {"pass": bool(passed), **({"detail": detail} if detail is not None else {})}
    if not passed:
        reasons.append(f"{name}: {why}")
    return bool(passed)


def map_game(milestone: dict, event: dict, allow_settled: bool = False) -> MappingResult:
    ev = event.get("event", event) if isinstance(event, dict) else {}
    details = (milestone or {}).get("details") or {}
    checks: dict = {}
    reasons: list[str] = []
    ck = lambda name, passed, why, detail=None: _check(checks, reasons, name, passed, why, detail)  # noqa: E731

    ck("league", details.get("league") == "NBA" and details.get("season_type") == "REG",
       f"league={details.get('league')!r} season_type={details.get('season_type')!r}, need NBA/REG")
    main = details.get("main_game_event_ticker")
    et = ev.get("event_ticker")
    ck("event_ticker", bool(et) and et == main, f"event {et!r} != milestone main_game_event_ticker {main!r}")

    markets = ev.get("markets") or []
    ck("two_markets", len(markets) == 2, f"expected exactly 2 markets, got {len(markets)}")
    ck("binary_structured", len(markets) > 0 and all(m.get("market_type") == "binary" and m.get("strike_type") == "structured"
                                                    for m in markets), "markets must be binary with structured strike")

    home_id, away_id = details.get("home_team_id"), details.get("away_team_id")
    targets = [((m.get("custom_strike") or {}).get("basketball_team")) for m in markets]
    ck("team_ids", bool(home_id) and bool(away_id) and home_id != away_id and len(targets) == 2
       and sorted(map(str, targets)) == sorted([str(home_id), str(away_id)]),
       f"custom_strike team ids {targets} are not exactly {{home {home_id}, away {away_id}}}")

    by_side: dict[str, dict] = {}
    if len(markets) == 2:
        for m in markets:
            t = (m.get("custom_strike") or {}).get("basketball_team")
            if t is not None and t == home_id:
                by_side["home"] = m
            elif t is not None and t == away_id:
                by_side["away"] = m
    sides_ok = set(by_side) == {"home", "away"}

    # ticker / code structure
    parsed = parse_event_ticker(et or "")
    codes: dict[str, str | None] = {"home": None, "away": None}
    ok_codes = False
    if sides_ok and parsed:
        ok_codes = True
        for s, m in by_side.items():
            tk = m.get("ticker") or ""
            prefix = (et or "") + "-"
            if tk.startswith(prefix) and len(tk) > len(prefix):
                codes[s] = tk[len(prefix):]
            else:
                ok_codes = False
        if ok_codes:
            ok_codes = (codes["away"] + codes["home"] == parsed["teams"]) and codes["home"] != codes["away"]
    ck("ticker_codes", ok_codes and parsed is not None and parsed["series"] == SERIES,
       f"market tickers/codes {codes} do not match event ticker {et!r} (series {SERIES}, AWAY+HOME tail)"
       if sides_ok else "cannot verify codes without a clean home/away market pair", detail=codes)

    # rules text: each market resolves Yes when its own team wins
    rules: dict[str, str] = {}
    rules_ok = sides_ok
    if sides_ok:
        for s, m in by_side.items():
            rp = m.get("rules_primary") or ""
            rules[s] = rp
            sub = (m.get("yes_sub_title") or "").strip()
            low = rp.lower()
            wi = low.find(" wins")
            good = bool(sub) and wi > 0 and sub.lower() in low[:wi] and "resolves to yes" in low
            if not good:
                rules_ok = False
    ck("rules_primary", rules_ok, "rules_primary must say '<own team> wins ... resolves to Yes' for each market", detail=rules)

    # date vs milestone start
    start_s = (milestone or {}).get("start_date")
    start_ns = None
    date_ok = False
    if start_s and parsed:
        try:
            start_dt = parse_rfc3339(start_s)
            start_ns = rfc3339_to_ns(start_s)
            gap = abs((start_dt.date() - parsed["date"]).days)
            date_ok = gap <= 1
        except ValueError:
            pass
    ck("date", date_ok, f"ticker date {parsed['date'] if parsed else None} not within 1 day of milestone start {start_s!r}")

    # tick
    tick = None
    tick_ok = False
    if len(markets) == 2:
        ticks = set()
        for m in markets:
            pr = m.get("price_ranges") or []
            try:
                steps = {dollars_to_pips(r["step"]) for r in pr}
                ticks |= steps if len(steps) == 1 else {-1}
            except (KeyError, ValueError, ArithmeticError):
                ticks.add(-1)
        if len(ticks) == 1 and -1 not in ticks and min(ticks) > 0:
            tick, tick_ok = ticks.pop(), True
    ck("tick", tick_ok, "price_ranges step missing, inconsistent or not a whole number of pips", detail=tick)

    # settlement
    settled = [m.get("ticker") for m in markets if (m.get("status") in SETTLED_STATUSES) or (m.get("result") in ("yes", "no"))]
    ck("not_settled", allow_settled or not settled, f"already settled: {settled}", detail=settled)

    if reasons or not (sides_ok and parsed):
        if not reasons:
            reasons.append("incomplete structure")
        return MappingResult(False, None, reasons, checks)

    def side(s: str) -> TeamSide:
        m = by_side[s]
        return TeamSide(code=codes[s], name=(m.get("yes_sub_title") or "").strip(), team_id=m.get("custom_strike", {}).get("basketball_team"),
                        market_ticker=m["ticker"])

    home, away = side("home"), side("away")
    meta = GameMeta(
        game_id=et, home=home, away=away, scheduled_start_ns=start_ns, exchange="kalshi", event_ticker=et, provider=None,
        mapping={"checks": checks, "milestone_id": milestone.get("id"),
                 "rules_primary": {"home": rules["home"], "away": rules["away"]},
                 "rules_secondary": by_side["home"].get("rules_secondary"), "priors": {}},
        primary_ticker=home.market_ticker, tick_pips=tick, series=SERIES)
    return MappingResult(True, meta, [], checks)
