import datetime as dt
import hashlib
import json
import math

import numpy as np
import pytest
from scipy.stats import t as student

from runmon import exp010 as X
from runmon import exp011 as E
from runmon import exp012 as Z
from runmon import exp013 as Y
from tests.test_exp012 import HC, iso, serve

CFG = Y.config()
FAST = dict(CFG, draws=500)
GOOD = {"arrival 2": 1, "hidden bad fills": 1, Y.CROSS: 1}


def fake_fills(n=400, days=60, win=.5, seed=1):
    rng, d0 = np.random.default_rng(seed), dt.date(2026, 8, 31)
    out = []
    for i in range(n):
        d = d0 + dt.timedelta(days=i % days)
        lost = int(rng.random() < .05)
        out.append(dict(n=10.0, price=.06, lost=lost, value=100 * (.06 - lost) + win, day=d, block=i, series="S", tick="a", cross=i % 4 == 0))
    return out


# ---- the rule and the order
def test_rule_is_the_one_of_011_and_012():
    a, b = E.config(), Z.config()
    for k in ("longshot_ask", "seconds_left", "contracts", "maker_rate", "series"):
        assert CFG[k] == a[k] == b[k]
    for k in ("arrival_s", "life_s", "fetch_seconds", "candles_per_second", "others_per_second"):
        assert CFG[k] == b[k]
    assert CFG["order_sha256"] == json.load(open("experiments/012/results/order.json"))["order_sha256"] and CFG["draws"] >= 100000


def setup_run(tmp_path, monkeypatch, n=6, skip=2):
    for M in (Y, Z):
        for k in ("RAW", "RES"):
            monkeypatch.setattr(M, k, str(tmp_path / f"{M.__name__}{k}"))
    monkeypatch.setattr(Y, "LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(X, "committed", lambda p: True)
    c = X.ts("2026-10-06T15:00:00Z")
    O = [dict(ticker=f"T{i}", series="S", close=c + 900 * i, day="2026-10-06") for i in range(n)]
    h = hashlib.sha256("\n".join(m["ticker"] for m in O).encode()).hexdigest()
    X.save(f"{Z.RAW}/order.json", O)
    X.save(f"{Z.RES}/order.json", dict(order_sha256=h))
    with open(f"{Z.RAW}/markets.jsonl", "w") as f:
        f.writelines(json.dumps(dict(ticker=m["ticker"])) + "\n" for m in O[:skip])
    cfg = dict(CFG, order_sha256=h, skip=skip)
    monkeypatch.setattr(Y, "config", lambda: cfg)
    return O, cfg


def test_only_the_rest_of_the_saved_order(tmp_path, monkeypatch):
    O, cfg = setup_run(tmp_path, monkeypatch)
    assert Y.rest_of_order(cfg) == O[2:]
    for bad in (dict(cfg, skip=3), dict(cfg, order_sha256="x")):
        with pytest.raises(Y.Sealed):
            Y.rest_of_order(bad)
    X.save(f"{Z.RAW}/order.json", O[::-1])
    with pytest.raises(Y.Sealed):
        Y.fetch(lambda s: None)


def test_resume_keeps_the_deadline_and_order(tmp_path, monkeypatch):
    setup_run(tmp_path, monkeypatch)
    seen = []

    def one(k, m, cfg):
        assert set(k.closes) == {"T2", "T3", "T4", "T5"} and not k.extra
        seen.append(m["ticker"])
        if len(seen) == 2:
            raise RuntimeError("crash")
        return dict(ticker=m["ticker"])
    monkeypatch.setattr(Y, "one_market", one)
    with pytest.raises(RuntimeError):
        Y.fetch(lambda s: None)
    s = json.load(open(f"{Y.RAW}/started.json"))
    Y.fetch(lambda s: None)
    assert seen == ["T2", "T3", "T3", "T4", "T5"] and json.load(open(f"{Y.RAW}/started.json")) == s and len(open(Y.LOG).readlines()) == 1


def test_deadline_and_uncommitted_files_stop_it(tmp_path, monkeypatch):
    setup_run(tmp_path, monkeypatch)
    monkeypatch.setattr(Y, "one_market", lambda *a: pytest.fail("fetched"))
    X.save(f"{Y.RAW}/started.json", dict(time=Z.time.time() - CFG["fetch_seconds"] - 1, config_sha=X.sha(f"{Y.EXP}/config.yaml")))
    Y.fetch(lambda s: None)
    monkeypatch.setattr(X, "committed", lambda p: False)
    with pytest.raises(Y.Sealed):
        Y.fetch(lambda s: None)


def test_client_serves_no_plumbing_ticker_and_nothing_past_the_seal():
    k = Z.Client(CFG)
    k.closes = {"LATE": Z.SEAL}
    for t in ("KXGOLD15M-26NOV251015-15", "LATE", "T0"):
        with pytest.raises(Y.Sealed):
            k.get("/historical/trades", ticker=t, max_ts=1)
    assert k.n_requests == 0


def test_trade_ids_are_stored_and_repeats_dropped(monkeypatch):
    c = X.ts("2026-10-06T15:00:00Z")
    p = dict(created_time=iso(c - 298), yes_price_dollars="0.06", count_fp="3", taker_outcome_side="yes")
    serve(monkeypatch, lambda u: {"candlesticks": [dict(HC, end_period_ts=c - 300)]} if "candlesticks" in u else
          {"trades": [dict(p, trade_id="a"), dict(p, trade_id="b"), dict(p, trade_id="a")], "cursor": ""})
    k = Z.Client(CFG)
    k.closes = {"T": c}
    r = Y.one_market(k, dict(ticker="T", close=c), CFG)
    assert [x[4] for x in r["prints"]] == ["a", "b"] and r["repeated"] == 1


# ---- crossing orders
def test_crossing_needs_a_sale_at_our_price_between_arrival_and_first_fill():
    c = lambda P, side=1: Y.crossing(100, side, .05, P, 1, 10)
    fill, sale = [104, .06, 5.0, 1], lambda t, p=.05: [t, p, 5.0, 0]
    assert c([sale(102), fill]) and c([sale(104), fill]) and c([fill, sale(104)]) and c([sale(102, .07), fill])
    assert not c([sale(100.5), fill]) and not c([fill, sale(105)]) and not c([sale(102, .04), fill]) and not c([fill]) and not c([[102, .05, 1.0, 1], fill])
    assert c([[102, .95, 5.0, 1], [104, .94, 5.0, 0]], side=0)          # the NO side: a YES buyer at 95c sells NO at 5c


def test_taker_fee_hits_only_crossing_fills():
    T = [dict(price=.05, value=5.0, n=1.0, cross=True), dict(price=.05, value=5.0, n=1.0, cross=False)]
    a, b = (f["value"] for f in Y.charge(T, .07, lambda f: f["cross"]))
    assert a == pytest.approx(5 - 100 * .07 * .05 * .95) and b == 5 and T[0]["value"] == 5


def market(i, c, lost):
    return dict(ticker=f"T{i}", series="S", close=c, day=X.et_date(c), quotes=[(c - 300, 1, .05, .03)], prints=[[c - 298.5, .05, 4.0, 0, "x"], [c - 298, .06, 20.0, 1, "y"]],
                yes=lost, tick="linear_cent")


def test_fills_equal_011s_simulation():
    c0 = X.ts("2026-09-08T15:00:00Z")
    D = [market(i, c0 + 900 * i, i % 7 == 0) for i in range(30)]
    a, n = E.simulate("C2", D, CFG)
    b, m = Y.fills(D, CFG)
    assert [{k: f[k] for k in a[0]} for f in b] == a and n == m and all(f["cross"] and f["side"] == 1 for f in b)


# ---- inference
def test_limits_are_the_widest_and_blocks_use_a_t_quantile():
    T = fake_fills()
    s = Y.summary(T, FAST)
    assert s["lo"] == min(x[0] for x in s["limits"].values()) and s["hi"] == max(x[1] for x in s["limits"].values()) and len(s["limits"]) == 4 and s["blocks"] == 12
    # by hand
    days = sorted({f["day"] for f in T})
    tot = {}
    for f in T:
        g = days.index(f["day"]) // 5
        tot[g] = tot.get(g, 0) + f["n"] * (f["value"] - s["mean"])
    se = math.sqrt(sum(x * x for x in tot.values()) * 12 / 11) / sum(f["n"] for f in T)
    assert s["limits"]["5-day blocks"][0] == pytest.approx(s["mean"] - student.ppf(.99, 11) * se)


def test_seed_noise_is_small_at_the_configured_draws():
    T = fake_fills(300)
    a, b = (np.quantile(E.ratio_draws(T, "day", CFG["draws"], seed=s), .01) for s in (1, 2))
    assert abs(a - b) < .05


def test_halves_split_at_the_fixed_date():
    T = [dict(day=d, n=1.0, value=v) for d, v in ((dt.date(2026, 10, 6), 1.0), (dt.date(2026, 10, 7), -1.0), (dt.date(2026, 10, 8), -3.0))]
    assert Y.halves(T, CFG) == (1.0, -2.0) and Y.halves(T[:1], CFG) == (1.0, None)


def test_slope_recovers_a_line():
    T = [dict(f, value=2 - .03 * (f["day"] - dt.date(2026, 8, 31)).days + (-1) ** i * .01) for i, f in enumerate(fake_fills())]
    s = Y.slope(T, CFG)
    assert s["per_day"] == pytest.approx(-.03, abs=1e-3) and s["hi"] < 0 and s["line_at_first"] == pytest.approx(2, abs=.02) and s["lo"] < s["per_day"] < s["hi"]


# ---- verdict
def test_verdict_order():
    s = dict(fills=5000, days=60, mean=1.0, lo=.1, hi=2.0)
    v = lambda m=GOOD, h=(1, 1), **k: Y.verdict(dict(s, **k), m, h, CFG)
    assert v() == v(hi=.5) == "repeated on the other half of the same days"
    assert v(fills=1999) == v(days=39) == "untestable"
    assert v(lo=-.1, hi=.739) == "not repeated: below 012's figure" and v(lo=-.1, hi=.74) == "undecided"
    for k in (dict(lo=0), dict(mean=.29), dict(h=(-1, 1)), dict(h=(1, None)), *(dict(m=dict(GOOD, **{x: y})) for x in GOOD for y in (-1, None))):
        assert v(**k) == "undecided"


def test_analysis_runs_and_primary_is_one_look(tmp_path, monkeypatch):
    c0 = X.ts("2026-09-08T15:00:00Z")
    D = [market(i, c0 + 86400 * (i % 75) + 900 * (i // 75), int(i % 20 == 0)) for i in range(150)]
    r = Y.analyse(D[:80], {}, FAST, D[80:], D[:30])
    assert r["primary"]["fills"] == 80 and r["verdict"] == "untestable" and r["all_markets"]["result"]["fills"] == 150 and r["descriptive"][Y.CROSS]["crossing_fills"] == 80
    assert r["recency"]["november"]["fills"] == sum(dt.date(2026, 11, 1) <= m["day"] <= dt.date(2026, 11, 24) for m in D[:80])
    json.dumps(r)
    Y.ExperimentAccessLog(tmp_path / "l").record("013-primary", "x", "y")
    monkeypatch.setattr(Y, "LOG", str(tmp_path / "l"))
    with pytest.raises(Exception, match="already evaluated"):
        Y.primary()
