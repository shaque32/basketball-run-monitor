import collections
import datetime as dt
import io
import json
import urllib.error

import pytest

from runmon import exp010 as X
from runmon import exp011 as E
from runmon import exp012 as Z

CFG = Z.config()
U = dt.timezone.utc


def iso(t):
    return dt.datetime.fromtimestamp(t, U).strftime("%Y-%m-%dT%H:%M:%SZ")


def raw(ticker, close, result="yes", **k):
    return dict(ticker=ticker, event_ticker="e", open_time=iso(close - 900), close_time=iso(close), result=result, price_level_structure="linear_cent", **k)


class Fake(io.BytesIO):
    headers = {}


def serve(monkeypatch, f):
    monkeypatch.setattr(Z.urllib.request, "urlopen", lambda req, timeout=0: Fake(json.dumps(f(req.full_url)).encode()))
    monkeypatch.setattr(Z.RateLimiter, "acquire", lambda self: None)
    monkeypatch.setattr(Z.time, "sleep", lambda s: None)


# ---- seal
def test_rule_is_the_one_of_011():
    a = E.config()
    for k in ("longshot_ask", "seconds_left", "contracts", "maker_rate", "draws"):
        assert CFG[k] == a[k]
    assert CFG["arrival_s"]["primary"] == a["arrival_s"]["primary"] and CFG["life_s"]["primary"] == a["life_s"]["primary"]


def test_client_refuses_unlisted_late_and_other_paths(monkeypatch):
    serve(monkeypatch, lambda u: {"ok": 1})
    k = Z.Client(CFG)
    k.closes = {"GOOD": Z.SEAL - 900, "LATE": Z.SEAL}
    hist = lambda t: f"/historical/markets/{t}/candlesticks"
    for path, q in [(hist("LATE"), dict(end_ts=Z.SEAL - 1)), (hist("GOOD"), dict(end_ts=Z.SEAL)), (hist("UNKNOWN"), dict(end_ts=1)), (hist("GOOD"), {}),
                    ("/historical/trades", dict(ticker="LATE", max_ts=1)), ("/historical/trades", dict(ticker="GOOD", max_ts=Z.SEAL)), ("/historical/trades", dict(max_ts=1)),
                    ("/markets/trades", dict(ticker="KXGOLD15M-26DEC201015-15", max_ts=1)), ("/markets", {}), ("/markets", dict(max_close_ts=Z.SEAL)),
                    ("/historical/markets/LATE", {}), ("/events", {})]:
        with pytest.raises(Z.Sealed):
            k.get(path, **q)
    assert k.n_requests == 0
    assert k.get(hist("GOOD"), end_ts=Z.SEAL - 900) and k.get("/historical/trades", ticker="GOOD", max_ts=Z.SEAL - 1000)
    assert dt.datetime.fromtimestamp(Z.SEAL, U) == dt.datetime(2026, 11, 25, 5, tzinfo=U)


def test_lists_drop_everything_past_the_seal_and_stop_on_date(monkeypatch):
    lo = X.bounds(CFG["window"])[0]
    pages = {None: [raw("D", Z.SEAL + 900), raw("C", Z.SEAL)], "1": [raw("B", Z.SEAL - 900), raw("A", lo)], "2": [raw("Z", lo - 900)], "3": [raw("Y", lo - 1800)]}
    asked = []

    def f(u):
        q = dict(p.split("=") for p in u.split("?")[1].split("&"))
        if "/historical/" not in u:
            assert int(q["max_close_ts"]) < Z.SEAL
            return {"markets": [raw("B", Z.SEAL - 900), raw("B2", Z.SEAL - 1800)], "cursor": ""}
        c = q.get("cursor")
        asked.append(c)
        return {"markets": pages[c], "cursor": {None: "1", "1": "2", "2": "3", "3": ""}[c]}
    serve(monkeypatch, f)
    k = Z.Client(CFG)
    ms, before = Z.list_series(k, "KXGOLD15M", lo, Z.SEAL - 20000)
    assert sorted(m["ticker"] for m in ms) == ["A", "B", "B2"] and before and asked == [None, "1", "2"] and k.n_sealed == 2


# ---- burn-in, clock change
def test_burn_in_from_lists_only_and_counts():
    c0 = int(dt.datetime(2026, 9, 7, 15, tzinfo=U).timestamp())
    ms = [raw(f"T{d}-{i}", c0 + d * 86400 + i * 900) for d in range(7) for i in range(3)]
    ms[-1]["result"] = ""
    ms[-2]["close_time"] = iso(X.ts(ms[-2]["close_time"]) - 60)
    ms.append(raw("ODD", c0 + 6 * 86400 + 60))
    out, n = Z.eligible(ms, "S", False, CFG)
    assert n["burn_in_dates"] == 5 and n["burn_in"] == 15 and n["void"] == 1 and n["early_closed"] == 1 and n["odd_time"] == 1 and len(out) == 5
    assert {m["day"] for m in out} == {"2026-09-12", "2026-09-13"} and all(set(m) == {"ticker", "series", "close", "day"} for m in out)       # no outcome in the order
    assert len(Z.eligible(ms, "S", True, CFG)[0]) == 20


def test_close_is_utc_across_the_clock_change():
    # 2026-11-01: 01:30 happens twice in New York; the close from open_time is unique and days are labelled right
    a, b = raw("KXEURUSD15M-26NOV010130-30", X.ts("2026-11-01T05:30:00Z")), raw("KXEURUSD15M-26NOV010130-30", X.ts("2026-11-01T06:30:00Z"))
    assert Z.close_of(b) - Z.close_of(a) == 3600
    assert X.et_date(X.ts("2026-11-01T03:45:00Z")) == dt.date(2026, 10, 31) and X.et_date(X.ts("2026-11-02T04:45:00Z")) == dt.date(2026, 11, 1)
    lo, hi = X.bounds([dt.date(2026, 11, 1), dt.date(2026, 11, 1)])
    assert hi - lo == 25 * 3600
    for o, tick in (("2026-10-30T14:00:00Z", "KXGOLD15M-26OCT301015-15"), ("2026-11-02T15:00:00Z", "KXGOLD15M-26NOV021015-15")):
        assert Z.close_of(dict(open_time=o)) == E.ticker_close(tick)


# ---- order
def test_every_prefix_of_the_order_is_balanced():
    M = [dict(ticker=f"{s}{d}-{i}", series=s, close=0, day=d) for s, n in (("A", 90), ("B", 26), ("C", 60)) for d in ("2026-09-01", "2026-09-02", "2026-09-03") for i in range(n)]
    O = Z.balanced(M)
    assert O == Z.balanced(M[::-1]) and len(O) == len(M)
    n = collections.Counter((m["day"], m["series"]) for m in M)
    for cut in (10, 77, 200, 400):
        have = collections.Counter((m["day"], m["series"]) for m in O[:cut])
        share = [(have[c], n[c]) for c in n]
        f = cut / len(M)
        assert all(abs(h - f * k) <= 1.3 for h, k in share), cut
    first = [m["ticker"] for m in O if m["series"] == "A" and m["day"] == "2026-09-01"]
    import hashlib
    assert first == sorted(first, key=lambda t: hashlib.sha256(t.encode()).hexdigest())


# ---- parsing
HC = {"end_period_ts": 1795619160, "open_interest": "1.00", "price": {"close": "0.3100"}, "volume": "24610.14",
      "yes_ask": {"close": "0.0500", "high": "0.5500", "low": "0.0310", "open": "0.4500"}, "yes_bid": {"close": "0.0300", "high": "0.5400", "low": "0.0200", "open": "0.4400"}}


def test_historical_and_live_candles_parse_alike():
    d = lambda x: {k + "_dollars": v for k, v in x.items()}
    live = {"end_period_ts": 1795619160, "volume_fp": "24610.14", "yes_ask": d(HC["yes_ask"]), "yes_bid": d(HC["yes_bid"])}
    want = [[1795619160, .03, .02, .05, .55, 24610.14]]
    assert Z.candles({"candlesticks": [HC]}) == Z.candles({"candlesticks": [live]}) == want
    assert Z.candles({"candlesticks": []}) == Z.candles({}) == []
    assert Z.candles({"candlesticks": [dict(HC, yes_bid={"close": None})]})[0][1] is None
    with pytest.raises(ValueError):
        Z.candles({"candlesticks": [dict(HC, yes_ask={"close": 5})]})


def test_prints_need_a_taker_side():
    p = dict(created_time="2026-11-10T15:00:01.5Z", yes_price_dollars="0.0500", count_fp="2.00", taker_side="yes")
    assert Z.slim_print(p)[1:] == [.05, 2.0, 1] and Z.slim_print(p)[0] % 1 == .5
    with pytest.raises(ValueError):
        Z.slim_print(dict(p, taker_side=""))


# ---- refusals, resume
def test_wait_follows_the_header_and_doubles(monkeypatch):
    monkeypatch.setattr(Z.random, "uniform", lambda a, b: .2)
    assert Z.refusal_wait("50", "10", 0) == pytest.approx(.4) and Z.refusal_wait("50", "10", 2) == pytest.approx(1.6)
    assert Z.refusal_wait(None, None, 0) == pytest.approx(.45) and Z.refusal_wait("50", "0", 30) == 60


def test_refusals_are_retried(monkeypatch):
    serve(monkeypatch, lambda u: {})
    n = []

    def f(req, timeout=0):
        n.append(1)
        if len(n) < 4:
            raise urllib.error.HTTPError(req.full_url, 429, "x", {"x-ratelimit-cost": "50", "x-ratelimit-remaining": "3"}, None)
        return Fake(b'{"ok": 1}')
    monkeypatch.setattr(Z.urllib.request, "urlopen", f)
    k = Z.Client(CFG)
    assert k.get("/series/KXGOLD15M") == {"ok": 1} and k.n_429 == 3


def test_torn_last_line_is_cut_and_a_damaged_middle_is_not_hidden(tmp_path):
    p = tmp_path / "m.jsonl"
    p.write_text('{"ticker": "A"}\n{"ticker": "B"}\n{"tick')
    assert [r["ticker"] for r in Z.records(str(p))] == ["A", "B"] and p.read_text().endswith('{"tick')
    Z.records(str(p), repair=True)
    with open(p, "a") as f:
        f.write('{"ticker": "C"}\n')
    assert [r["ticker"] for r in Z.records(str(p))] == ["A", "B", "C"]
    p.write_text('{"ticker": "A"}\n{"ti\n{"ticker": "B"}\n')
    with pytest.raises(RuntimeError):
        Z.records(str(p))


def setup_run(tmp_path, monkeypatch, n=4):
    monkeypatch.setattr(Z, "RAW", str(tmp_path / "raw"))
    monkeypatch.setattr(Z, "RES", str(tmp_path / "res"))
    monkeypatch.setattr(Z, "LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(X, "committed", lambda p: True)
    c = X.ts("2026-10-06T15:00:00Z")
    O = [dict(ticker=f"T{i}", series="S", close=c + 900 * i, day="2026-10-06") for i in range(n)]
    import hashlib
    X.save(f"{Z.RAW}/order.json", O)
    X.save(f"{Z.RES}/order.json", dict(config_sha=X.sha(f"{Z.EXP}/config.yaml"), order_sha256=hashlib.sha256("\n".join(m["ticker"] for m in O).encode()).hexdigest()))
    return O


def test_resume_keeps_the_deadline_and_fetches_each_market_once(tmp_path, monkeypatch):
    O = setup_run(tmp_path, monkeypatch)
    seen = []

    def one(k, m, cfg):
        seen.append(m["ticker"])
        if len(seen) == 3:
            raise RuntimeError("crash")
        return dict(ticker=m["ticker"], candles=[], blocks=0, prints=[])
    monkeypatch.setattr(Z, "one_market", one)
    with pytest.raises(RuntimeError):
        Z.fetch(lambda s: None)
    t0 = json.load(open(f"{Z.RAW}/started.json"))
    open(f"{Z.RAW}/markets.jsonl", "a").write('{"ticker": "T2", "cand')
    Z.fetch(lambda s: None)
    assert seen == ["T0", "T1", "T2", "T2", "T3"] and [r["ticker"] for r in Z.records(f"{Z.RAW}/markets.jsonl")] == [m["ticker"] for m in O]
    assert json.load(open(f"{Z.RAW}/started.json")) == t0 and len(open(Z.LOG).readlines()) == 1


def test_nothing_is_fetched_after_the_deadline_or_with_another_order(tmp_path, monkeypatch):
    O = setup_run(tmp_path, monkeypatch)
    monkeypatch.setattr(Z, "one_market", lambda *a: pytest.fail("fetched"))
    X.save(f"{Z.RAW}/started.json", Z.time.time() - CFG["fetch_seconds"] - 1)
    Z.fetch(lambda s: None)
    X.save(f"{Z.RAW}/order.json", O[::-1])
    with pytest.raises(Z.Sealed):
        Z.fetch(lambda s: None)


def test_uncommitted_files_stop_everything(monkeypatch):
    monkeypatch.setattr(X, "committed", lambda p: False)
    with pytest.raises(Z.Sealed):
        Z.lists()


def test_one_market_asks_prints_only_for_qualifying_minutes(monkeypatch):
    c = X.ts("2026-10-06T15:00:00Z")
    calls = []

    def f(u):
        calls.append(u)
        if "candlesticks" in u:
            return {"candlesticks": [dict(HC, end_period_ts=t) for t in (c - 300, c - 240, c - 60)]}
        return {"trades": [dict(created_time=iso(c - 298), yes_price_dollars="0.06", count_fp="3", taker_outcome_side="yes", is_block_trade=b) for b in (False, True)], "cursor": ""}
    serve(monkeypatch, f)
    k = Z.Client(CFG)
    k.closes = {"T": c}
    r = Z.one_market(k, dict(ticker="T", close=c), CFG)
    assert len(r["candles"]) == 3 and len(r["prints"]) == 1 and r["blocks"] == 1 and len(calls) == 2
    assert f"min_ts={c - 300}&max_ts={c - 182}" in calls[1]


# ---- verdict
def test_verdict_order():
    s = dict(fills=5000, days=60, mean=1.5, lo=.1, hi=3.0, first_half=1, second_half=1)
    m = {"arrival 2": 1, "hidden bad fills": 1}
    v = lambda m=m, **k: Z.verdict(dict(s, **k), m, CFG)
    assert v().startswith("survives")
    assert v(fills=1999, hi=-1) == v(days=39) == "untestable"
    assert v(hi=.99).startswith("closed") and v(hi=1.0).startswith("survives")
    for k in (dict(lo=0), dict(mean=.29), dict(first_half=-1), dict(second_half=-1), dict(m={"arrival 2": -1, "hidden bad fills": 1}), dict(m={"arrival 2": 1, "hidden bad fills": None})):
        assert v(**k) == "not shown"


def test_analysis_runs_and_primary_is_one_look(tmp_path, monkeypatch):
    c0 = X.ts("2026-09-08T15:00:00Z")
    D = []
    for i in range(60):
        c = c0 + 86400 * (i % 30) + 900 * (i // 30)
        t = c - 300
        D.append(dict(ticker=f"T{i}", series="AB"[i % 2], close=c, day=X.et_date(c), quotes=[(t, 1, .05, .03)], prints=[[t + 2, .06, 20.0, 1]], yes=int(i % 20 == 0), tick="linear_cent"))
    r = Z.analyse(D, {}, dict(CFG, draws=500), D[:10])
    assert r["primary"]["fills"] == 60 and r["primary"]["mean"] == pytest.approx(0) and r["verdict"] == "untestable"
    assert r["descriptive"]["arrival 3"]["fills"] == 0 and set(r["by_month"]) == {"2026-09", "2026-10"} and r["pooled_with_011"]["fills"] == 70
    assert r["leave_one_day_out"]["lowest"][0] < 0 < r["leave_one_day_out"]["highest"][0]
    Z.ExperimentAccessLog(tmp_path / "l").record("012-primary", "x", "y")
    monkeypatch.setattr(Z, "LOG", str(tmp_path / "l"))
    with pytest.raises(Exception, match="already evaluated"):
        Z.primary()
