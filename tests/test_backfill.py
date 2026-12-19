"""Tests for runmon.backfill using tiny hand-made raw game directories (no real data)."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os

import pytest

from runmon import backfill as bf
from runmon.core import NS, read_log
from runmon.state import GameState

START = "2026-12-19T00:00:00Z"
START_NS = bf.parse_rfc3339_ns(START)
START_S = START_NS // NS


def _iso(sec: int, frac: str = "") -> str:
    return dt.datetime.fromtimestamp(sec, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + frac + "Z"


def make_game(root, ticker="KXNBAGAME-26DEC19AWYHOM", start=START, home_pts=7, away_pts=7, result="yes",
              n_per_period=0, n_trades=None, trade_rows=None, candles=True, wall=None, hid="h1", aid="a1",
              settle=True, scored=True):
    """Write a raw game dir. Default: a dozen plays (one period), a dozen trades, 3 candles."""
    d = os.path.join(root, ticker)
    os.makedirs(d, exist_ok=True)
    away, home = ticker[-6:-3], ticker[-3:]
    st = bf.parse_rfc3339_ns(start) // NS
    ms = {"id": f"ms-{ticker}", "start_date": start, "end_date": _iso(st + 7200),
          "details": {"home_team_id": hid, "away_team_id": aid, "main_game_event_ticker": ticker,
                      "season_type": "REG", "status": "closed", "league": "NBA"}}
    json.dump(ms, open(os.path.join(d, "milestone.json"), "w"))
    mk = lambda code, tid, res: {"ticker": f"{ticker}-{code}", "custom_strike": {"basketball_team": tid},
                                 "result": res, "status": "finalized", "close_time": _iso(st + 3 * 3600),
                                 "yes_sub_title": code.title(),
                                 **({"settlement_ts": _iso(st + 3 * 3600 + 120, ".123456")} if settle else {})}
    other = None if result is None else ("no" if result == "yes" else "yes")
    json.dump({"event": {"event_ticker": ticker, "markets": [mk(away, aid, other), mk(home, hid, result)]}},
              open(os.path.join(d, "event.json"), "w"))
    json.dump({"live_data": {"details": {"home_points": home_pts, "away_points": away_pts, "status": "closed",
                                         "provider": "txodds"}, "milestone_id": ms["id"]}},
              open(os.path.join(d, "live_data.json"), "w"))
    # plays
    base = st + 600 if wall is None else wall
    evs, h, a, seq = [], 0, 0, 0
    spec = [("startperiod", None, 0), ("twopointmade", hid, 2), ("twopointmade", aid, 2), ("threepointmade", hid, 3),
            ("turnover", aid, 0), ("twopointmiss", hid, 0), ("rebound", aid, 0), ("threepointmade", aid, 3),
            ("turnover", hid, 0), ("twopointmade", aid, 2), ("twopointmade", hid, 2), ("endperiod", None, 0)]
    periods = []
    if n_per_period:
        for per in range(1, 5):
            es = []
            for i in range(n_per_period):
                seq += 1
                tid = hid if i % 2 == 0 else aid
                if tid == hid:
                    h += 2
                else:
                    a += 2
                es.append({"play_id": f"txodds:{seq}", "sequence": seq, "clock": "5:00", "event_type": "twopointmade",
                           "attribution": tid, "home_points": h, "away_points": a, "description": "x",
                           "wall_clock": base + seq * 3})
            periods.append({"period_number": per, "events": es})
        home_pts, away_pts = h, a
        json.dump({"live_data": {"details": {"home_points": h, "away_points": a, "status": "closed", "provider": "txodds"}}},
                  open(os.path.join(d, "live_data.json"), "w"))
    else:
        es = []
        for i, (et, tid, pts) in enumerate(spec):
            seq += 1
            if tid == hid:
                h += pts
            elif tid == aid:
                a += pts
            es.append({"play_id": f"txodds:{100 + i}", "sequence": 10 * (i + 1), "clock": f"{11 - i // 2}:{30 + i}",
                       "event_type": et, "attribution": tid or "", "home_points": h, "away_points": a,
                       "description": et, "wall_clock": base + 10 * i if i != 4 else base + 10 * 3})  # one repeated second
        periods.append({"period_number": 1, "events": es})
    json.dump({"pbp": {"periods": periods}}, open(os.path.join(d, "game_stats.json"), "w"))
    if candles:
        def cd(ts, b, a_):
            return {"end_period_ts": ts, "yes_bid": {"close_dollars": b}, "yes_ask": {"close_dollars": a_}}
        cs = [cd(st - 660, "0.4500", "0.4900"), cd(st - 600, "0.5000", "0.5400"), cd(st - 300, "0.9000", "0.9400")]
        for code in (away, home):
            json.dump({"candlesticks": cs}, open(os.path.join(d, f"candles_{ticker}-{code}.json"), "w"))
    # trades (home market only)
    if trade_rows is None:
        first_play = base
        trade_rows = [
            (first_play - 25 * 60, "0.5000", "1.00", "yes", 0),                    # before window
            (first_play - 19 * 60, "0.5100", "2.50", "no", 0),                      # inside
            (first_play + 0, "0.5200", "3.00", "yes", 0),                           # ties with first pbp
            (first_play + 5, "0.5100", "4.00", "no", 1),
            (first_play + 25, "0.5400", "5.00", "yes", 0),
            (first_play + 55, "0.5300", "6.00", "no", 0),
            (first_play + 65, "0.5600", "7.25", "yes", 0),
            (first_play + 75, "0.5500", "8.00", "no", 0),
            (first_play + 100, "0.5800", "9.00", "yes", 0),
            (first_play + 110, "0.5700", "10.00", "no", 0),
            (first_play + 120, "0.6000", "11.00", "yes", 0),
            (st + 3 * 3600 + 500, "0.9900", "12.00", "no", 0),                       # after settlement
        ]
    if n_trades is not None:
        trade_rows = [(base + i, "0.5000" if i % 2 else "0.5100", "1.00", "yes" if i % 2 else "no", 0) for i in range(n_trades)]
    if trade_rows:
        with open(os.path.join(d, f"trades_{ticker}-{home}.csv"), "w") as f:
            f.write("created_time,yes_price_dollars,count_fp,taker_outcome_side,is_block_trade\n")
            for ts, p, c, s, b in trade_rows:
                f.write(f"{_iso(ts) if isinstance(ts, int) else ts},{p},{c},{s},{b}\n")
    return d, ms


@pytest.fixture
def game(tmp_path):
    d, ms = make_game(str(tmp_path))
    return d, ms, load(d)


def load(d):
    return bf.load_raw_game(d)


PRI = {"pre_home_prob": 0.52, "home_net": 0.0, "away_net": 0.0, "home_games": 0, "away_games": 0}


# ------------------------------------------------------------------------------------------ parsing
def test_exact_parsing():
    assert bf.parse_rfc3339_ns("2026-10-20T18:30:06.35876Z") == bf.parse_rfc3339_ns("2026-10-20T18:30:06Z") + 358_760_000
    assert bf.parse_rfc3339_ns("2026-10-20T18:30:02.395441Z") % NS == 395_441_000
    assert bf.parse_rfc3339_ns("2026-10-20T18:30:02.123456789Z") % NS == 123_456_789
    assert bf.fast_pips("0.4700") == 4700 and bf.fast_pips("1") == 10_000 and bf.fast_pips("0.05") == 500
    assert bf.fast_centi("12.00") == 1200 and bf.fast_centi("1025.77") == 102_577 and bf.fast_centi("0.5") == 50
    for bad in ("0.47001", "-0.1", "", "abc"):
        with pytest.raises(ValueError):
            bf.fast_pips(bad)
    with pytest.raises(ValueError):
        bf.fast_centi("1.005")
    assert bf.ticker_date("KXNBAGAME-26DEC19PORCHA") == "2026-12-19"


def test_trade_payload_exact(game):
    d, ms, raw = game
    recs = bf.build_records(raw, PRI)
    tr = [r for r in recs if r.stream == "trade"]
    first = tr[0]
    assert first.payload == {"ticker": "KXNBAGAME-26DEC19AWYHOM-HOM", "yes_price": 5100, "count": 250,
                             "taker_side": "no", "block": False}
    assert first.src_ts_ns == first.recv_ns
    assert any(r.payload["block"] for r in tr)
    assert any(r.payload["count"] == 725 for r in tr)


# ------------------------------------------------------------------------------------------ meta
def test_meta(game):
    d, ms, raw = game
    m = bf.build_meta(raw, PRI)
    assert m.primary_ticker == "KXNBAGAME-26DEC19AWYHOM-HOM"
    assert (m.home.code, m.away.code) == ("HOM", "AWY")
    assert m.home.team_id == "h1" and m.away.market_ticker.endswith("-AWY")
    assert m.provider == "txodds" and m.tick_pips == 100
    assert m.scheduled_start_ns == START_NS
    assert m.mapping["source"] == "backfill" and m.mapping["priors"] == PRI and m.mapping["result_home_wins"] is True


# ------------------------------------------------------------------------------------------ records
def test_order_ties_and_status(game):
    d, ms, raw = game
    recs = bf.build_records(raw, PRI)
    assert [r.n for r in recs] == list(range(len(recs)))
    assert all(r.origin == "backfill" and r.prev == "" for r in recs)
    assert [r.recv_ns for r in recs] == sorted(r.recv_ns for r in recs)
    assert recs[0].stream == "meta"
    assert recs[0].recv_ns == START_NS - 30 * 60 * NS
    last = recs[-1]
    assert last.stream == "status" and last.payload == {"ticker": raw.primary_ticker, "status": "settled", "result": "yes"}
    assert last.recv_ns == bf.parse_rfc3339_ns(_iso(START_S + 3 * 3600 + 120, ".123456"))
    assert last.src_ts_ns == last.recv_ns and last.recv_ns >= max(r.recv_ns for r in recs[:-1])
    # tie: trade at the same instant as the first pbp comes before it
    first_pbp = next(i for i, r in enumerate(recs) if r.stream == "pbp")
    assert recs[first_pbp - 1].stream == "trade" and recs[first_pbp - 1].recv_ns == recs[first_pbp].recv_ns
    # repeated wall-clock second: pbp keep their (period, seq) order
    seqs = [r.payload["seq"] for r in recs if r.stream == "pbp"]
    assert seqs == sorted(seqs)
    assert len(seqs) == 12


def test_trade_window(game):
    d, ms, raw = game
    recs = bf.build_records(raw, PRI)
    prices = [r.payload["yes_price"] for r in recs if r.stream == "trade"]
    assert 5000 not in prices      # 25 minutes before the first play
    assert 9900 not in prices      # after settlement
    assert prices[0] == 5100 and len(prices) == 10
    assert not any(r.stream == "trade" for r in bf.build_records(raw, PRI, include_trades=False))


def test_delay_shifts_only_chosen_stream(game):
    d, ms, raw = game
    base = bf.build_records(raw, PRI)
    pd = bf.build_records(raw, PRI, pbp_delay_ns=2 * NS)
    td = bf.build_records(raw, PRI, trade_delay_ns=3 * NS)

    def by(recs, s):
        return [(r.src_ts_ns, r.recv_ns) for r in recs if r.stream == s]
    assert by(pd, "trade") == by(base, "trade")
    assert [b - a for (_, a), (_, b) in zip(by(base, "pbp"), by(pd, "pbp"))] == [2 * NS] * 12
    assert [s for s, _ in by(pd, "pbp")] == [s for s, _ in by(base, "pbp")]       # src time unchanged
    assert by(td, "pbp") == by(base, "pbp")
    assert [b - a for (_, a), (_, b) in zip(by(base, "trade"), by(td, "trade"))] == [3 * NS] * 10
    for recs in (pd, td):
        assert [r.recv_ns for r in recs] == sorted(r.recv_ns for r in recs)
        assert recs[-1].stream == "status"
    with pytest.raises(ValueError):
        bf.build_records(raw, PRI, pbp_delay_ns=-1)


def test_missing_wall_clock_uses_previous(tmp_path):
    d, ms = make_game(str(tmp_path))
    p = os.path.join(d, "game_stats.json")
    g = json.load(open(p))
    g["pbp"]["periods"][0]["events"][3]["wall_clock"] = 0
    g["pbp"]["periods"][0]["events"][4].pop("wall_clock")
    json.dump(g, open(p, "w"))
    recs = bf.build_records(load(d), PRI)
    pb = [r for r in recs if r.stream == "pbp"]
    assert pb[3].recv_ns == pb[2].recv_ns and pb[4].recv_ns == pb[2].recv_ns


def test_status_fallbacks_and_unknown_result(tmp_path):
    d, _ = make_game(str(tmp_path), settle=False)
    recs = bf.build_records(load(d), PRI)
    assert recs[-1].recv_ns == bf.parse_rfc3339_ns(_iso(START_S + 3 * 3600))      # close_time
    d2, _ = make_game(str(tmp_path), ticker="KXNBAGAME-26DEC19XXXYYY", result="no")
    r2 = bf.build_records(load(d2), PRI)
    assert r2[-1].payload["result"] == "no"
    assert bf.build_meta(load(d2), PRI).mapping["result_home_wins"] is False


# ------------------------------------------------------------------------------------------ log + state
def test_write_log_verifies(game, tmp_path):
    d, ms, raw = game
    recs = bf.build_records(raw, PRI)
    out = str(tmp_path / "logs" / "g.jsonl")
    digest = bf.write_log(recs, out)
    back = read_log(out, verify=True)
    assert len(back) == len(recs) and len(digest) == 64
    assert back[0].prev == "" and back[1].prev != ""
    assert [r.payload for r in back] == [r.payload for r in recs]
    with pytest.raises(FileExistsError):
        bf.write_log(recs, out)


def test_state_replay_reconciles_and_quotes(game):
    d, ms, raw = game
    recs = bf.build_records(raw, PRI)
    st = GameState(liquidity_mode="prints")
    for r in recs:
        st.on_record(r)
    assert st.score() == (7, 7)
    assert st.red.reconciles()
    assert st.result == "home" and st.meta.primary_ticker == raw.primary_ticker
    # a quote shortly after prints on both sides (yes-taker and no-taker)
    pb = [r for r in recs if r.stream == "pbp"]
    t = pb[-1].recv_ns
    q = st.liq.quote("home", t + 2 * NS)   # prints at +100 (yes) and +110 (no)
    assert q.valid and q.bid is not None and q.ask is not None and q.ask > q.bid


# ------------------------------------------------------------------------------------------ priors
def test_priors_use_only_earlier_dates(tmp_path):
    root = str(tmp_path)
    T = lambda day, a, h: f"KXNBAGAME-26DEC{day}{a}{h}"
    # day 17: HOM beats AWY 100-90
    make_game(root, T("17", "AWY", "HOM"), start="2026-12-17T00:00:00Z", home_pts=100, away_pts=90, n_per_period=0)
    # day 18: two games; HOM (home) vs OTH, and AWY (home) vs OTH is not needed: use ids
    make_game(root, T("18", "OTH", "HOM"), start="2026-12-18T00:00:00Z", home_pts=80, away_pts=90, hid="h1", aid="o1")
    make_game(root, T("18", "OTH", "AWY"), start="2026-12-18T01:00:00Z", home_pts=120, away_pts=100, hid="a1", aid="o2")
    # day 19: HOM vs AWY again
    make_game(root, T("19", "AWY", "HOM"), start="2026-12-19T00:00:00Z", home_pts=1, away_pts=2)
    # real scores for the first game live in live_data (the generated plays are irrelevant for priors)
    for t, hp, ap in (("KXNBAGAME-26DEC17AWYHOM", 100, 90),):
        p = os.path.join(root, t, "live_data.json")
        json.dump({"live_data": {"details": {"home_points": hp, "away_points": ap, "status": "closed"}}}, open(p, "w"))
    pri = bf.compute_priors(root)
    p17, p18a, p18b, p19 = (pri[T("17", "AWY", "HOM")], pri[T("18", "OTH", "HOM")], pri[T("18", "OTH", "AWY")],
                            pri[T("19", "AWY", "HOM")])
    assert p17["home_net"] == 0 and p17["home_games"] == 0 and p17["away_games"] == 0
    # day 18 sees only day 17: HOM +10, AWY -10 (shrunk by +5 games)
    assert p18a["home_net"] == pytest.approx(10 / 6) and p18a["home_games"] == 1 and p18a["away_net"] == 0
    assert p18b["home_net"] == pytest.approx(-10 / 6) and p18b["home_games"] == 1     # AWY, not informed by same-day game
    # day 19 sees day 17 and 18: HOM +10 -10 = 0 over 2 games; AWY -10 +20 = +10 over 2 games
    assert p19["home_net"] == pytest.approx(0 / 7) and p19["home_games"] == 2
    assert p19["away_net"] == pytest.approx(10 / 7) and p19["away_games"] == 2
    # pre_home_prob: candle at start-600 is the last allowed (mid of 0.50/0.54); the 0.90/0.94 one is later
    assert p19["pre_home_prob"] == pytest.approx(0.52)


def test_pre_home_prob_missing_or_one_sided(tmp_path):
    root = str(tmp_path)
    d, _ = make_game(root, candles=False)
    assert bf.compute_priors(root)["KXNBAGAME-26DEC19AWYHOM"]["pre_home_prob"] is None
    d, _ = make_game(root)
    ck = os.path.join(d, "candles_KXNBAGAME-26DEC19AWYHOM-HOM.json")
    c = json.load(open(ck))
    c["candlesticks"][1]["yes_ask"] = {}
    json.dump(c, open(ck, "w"))
    assert bf.compute_priors(root)["KXNBAGAME-26DEC19AWYHOM"]["pre_home_prob"] is None
    c["candlesticks"][1]["yes_bid"] = {"close_dollars": "0.0000"}
    c["candlesticks"][1]["yes_ask"] = {"close_dollars": "0.0100"}
    json.dump(c, open(ck, "w"))
    assert bf.compute_priors(root)["KXNBAGAME-26DEC19AWYHOM"]["pre_home_prob"] == 0.02     # clamped


# ------------------------------------------------------------------------------------------ schedule
def _write_schedule(root, mss):
    json.dump(mss, open(os.path.join(root, "_schedule.json"), "w"))


def test_schedule_eligibility(tmp_path):
    root = str(tmp_path)
    _, ms_ok = make_game(root, "KXNBAGAME-26DEC19AWYHOM", n_per_period=80, n_trades=1500)
    _, ms_few = make_game(root, "KXNBAGAME-26DEC20AWYHOM", start="2026-12-20T00:00:00Z", n_per_period=80, n_trades=10)
    _, ms_tiny = make_game(root, "KXNBAGAME-26DEC21AWYHOM", start="2026-12-21T00:00:00Z")
    _, ms_coarse = make_game(root, "KXNBAGAME-26DEC22AWYHOM", start="2026-12-22T00:00:00Z", n_per_period=80, n_trades=1500)
    p = os.path.join(root, "KXNBAGAME-26DEC22AWYHOM", "game_stats.json")
    g = json.load(open(p))
    for per in g["pbp"]["periods"]:
        for e in per["events"]:
            e["wall_clock"] = e["wall_clock"] // 100          # many plays share a second
    json.dump(g, open(p, "w"))
    _, ms_nq = make_game(root, "KXNBAGAME-26DEC23AWYHOM", start="2026-12-23T00:00:00Z", n_per_period=80, n_trades=1500,
                         candles=False)
    ms_gone = {"id": "x", "start_date": "2026-12-30T00:00:00Z",
               "details": {"main_game_event_ticker": "KXNBAGAME-26DEC30AWYHOM", "status": "scheduled",
                           "home_team_id": "h1", "away_team_id": "a1"}}
    _write_schedule(root, [ms_ok, ms_few, ms_tiny, ms_coarse, ms_nq, ms_gone])
    rows = {r["event_ticker"]: r for r in bf.build_schedule_table(root)}
    assert len(rows) == 6

    ok = rows["KXNBAGAME-26DEC19AWYHOM"]
    assert ok["eligible_basketball"] and ok["eligible_market"] and ok["exclusion_reason"] == ""
    assert ok["score_reconciles"] and ok["n_plays"] == 320 and ok["n_periods"] == 4 and ok["n_trades"] == 1500
    assert (ok["home"], ok["away"], ok["provider"]) == ("HOM", "AWY", "txodds") and ok["pre_home_prob"] == 0.52

    few = rows["KXNBAGAME-26DEC20AWYHOM"]
    assert few["eligible_basketball"] and not few["eligible_market"] and "trades<1000" in few["exclusion_reason"]

    tiny = rows["KXNBAGAME-26DEC21AWYHOM"]
    assert not tiny["eligible_basketball"] and "pbp_short" in tiny["exclusion_reason"]
    assert tiny["score_reconciles"] and tiny["n_plays"] == 12

    co = rows["KXNBAGAME-26DEC22AWYHOM"]
    assert co["eligible_basketball"] and not co["eligible_market"] and "coarse_wall_clock" in co["exclusion_reason"]
    assert co["wall_clock_distinct_frac"] < 0.8

    nq = rows["KXNBAGAME-26DEC23AWYHOM"]
    assert not nq["eligible_market"] and "no_pre_game_quote" in nq["exclusion_reason"] and not nq["candles_ok"]

    gone = rows["KXNBAGAME-26DEC30AWYHOM"]
    assert gone["exclusion_reason"] == "no_directory" and not gone["eligible_basketball"]
    assert gone["milestone_status"] == "scheduled" and gone["game_date"] == "2026-12-30"

    out = str(tmp_path / "derived" / "s.csv")
    bf.write_schedule_csv(list(rows.values()), out)
    assert len(list(csv.DictReader(open(out)))) == 6
    assert "eligible_market" in bf.summarize(list(rows.values()))


def test_cli_log(tmp_path, capsys):
    root = str(tmp_path / "raw")
    os.makedirs(root)
    _, ms = make_game(root)
    _write_schedule(root, [ms])
    out = str(tmp_path / "logs")
    assert bf.main(["log", "--event", "KXNBAGAME-26DEC19AWYHOM", "--root", root, "--out", out]) == 0
    assert "sha256=" in capsys.readouterr().out
    assert len(read_log(os.path.join(out, "KXNBAGAME-26DEC19AWYHOM.jsonl"), verify=True)) == 24
    assert bf.main(["log", "--event", "KXNBAGAME-26DEC19AWYHOM", "--root", root, "--out", out]) == 0   # rebuild is idempotent


def test_tolerant_load(tmp_path):
    d = tmp_path / "KXNBAGAME-26DEC19AWYHOM"
    d.mkdir()
    raw = bf.load_raw_game(str(d))
    assert "milestone" in raw.missing and not raw.mapped and raw.trades() == []
