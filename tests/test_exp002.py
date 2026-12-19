"""Experiment 002 feature and label logic. Everything here is synthetic (fixture) and offline.

The canary: a feature at a decision must not change when plays received AFTER that decision are altered.
The label rule: no point on the scoreboard at the decision may be inside any 002 label window.
"""
from __future__ import annotations

import copy
import math

from runmon import exp002 as X
from runmon import feat002 as F
from runmon.possession import close_final, reduce_possessions

from helpers import plays

TABLES = {"shot": {"dreb|t00_07|2": 1.3, "score|t08_15|3": 1.0, "putback|2": 1.3}, "type_mean": {"2": 1.1, "3": 1.04},
          "ft": 0.78, "start": {"steal": 1.3, "dreb": 1.18, "score": 1.1, "deadtov": 1.12, "other": 0.95}, "start_mean": 1.14}
ROLES = {"home": {"creator": "A.One", "placebo": "E.Five", "scorers": ["A.One", "B.Two"]},
         "away": {"creator": "V.Uno", "placebo": "Z.Cinco", "scorers": ["V.Uno", "W.Dos"]}}


def _spec(n: int = 60) -> list[tuple]:
    spec = []
    for i in range(n):
        team, opp = ("home", "away") if i % 2 == 0 else ("away", "home")
        star = "A.One" if team == "home" else "V.Uno"
        k = i % 7
        if k == 0:
            spec.append(("made2", team, f"{star} makes a two-point shot (B.Two assists)."))
        elif k == 1:
            spec.append(("made3", team, "W.Dos makes a three-point shot."))
        elif k == 2:
            spec += [("miss2", team, "HOM misses a two-point shot."), ("rebound", opp, "Defensive rebound by W.Dos.")]
        elif k == 3:
            spec.append(("turnover", team, f"{star} turnover, stolen by X.Thief."))
        elif k == 4:
            spec += [("miss3", team, ""), ("rebound", team, "Offensive rebound by B.Two."), ("made2", team, "B.Two makes a two-point shot.")]
        elif k == 5:
            spec += [("foul_shooting", opp, "Shooting foul on W.Dos."), ("ft_made", team, "A.One makes free throw."),
                     ("ft_made", team, "A.One makes free throw.")]
        else:
            spec.append(("made2", team, "E.Five makes a two-point shot."))
    return spec


def _with_wall(evs):
    return [(e, 1_800_000_000 + 7 * i) for i, e in enumerate(evs)]


def _decisions(evs):
    out = []
    for recv, tidx, events, red in F.iter_decisions(_with_wall(evs)):
        f = F.decision_features(events, red, tidx, TABLES, ROLES)
        p = red.possessions[tidx]
        out.append((recv, tidx, p.end_play_id, p.end_seq, f, (events[-1]["home_pts"], events[-1]["away_pts"]), len(events)))
    return out


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


def test_canary_features_do_not_change_when_later_plays_are_altered():
    evs = plays(_spec())
    base = _decisions(evs)
    assert len(base) > 40
    checked = 0
    for k in (5, 17, 31, len(base) - 3):
        n_seen = base[k][6]                       # plays received at decision k
        alt = copy.deepcopy(evs)
        for e in alt[n_seen:]:                    # everything after decision k becomes a different game
            e["home_pts"] += 40
            e["desc"] = "Z.Cinco makes a three-point shot (E.Five assists)."
            e["etype"] = "made3" if e["etype"] in ("miss2", "miss3", "turnover") else e["etype"]
            e["clock_s"] = max(0.0, (e["clock_s"] or 0) - 100)
        new = _decisions(alt)
        for i in range(k + 1):
            assert new[i][0] == base[i][0] and new[i][2] == base[i][2]
            for name, v in base[i][4].items():
                assert _same(v, new[i][4][name]), (i, name, v, new[i][4][name])
                checked += 1
        # power: the alteration really changes what a later decision sees
        assert any(not _same(base[j][4]["a_margin"], new[j][4]["a_margin"]) for j in range(k + 1, min(len(base), len(new))))
    assert checked > 1000


def test_no_visible_point_is_inside_any_002_label_window():
    evs = plays(_spec())
    adj = close_final(reduce_possessions(evs))
    n = 0
    for recv, tidx, end_id, end_seq, f, (hs, as_), _ in _decisions(evs):
        after = F.find_after_idx(adj, end_id, end_seq)
        lab = F.fresh_labels(adj, after, f["a_n_begun"], f["a_period"])
        start = lab["y2_start_idx"]
        done = adj.possessions[:start]
        base_h = adj.unassigned_home + sum(p.pts_home for p in done)
        base_a = adj.unassigned_away + sum(p.pts_away for p in done)
        assert base_h >= hs and base_a >= as_     # every point seen at the decision is before the window
        # horizons are nested sums of the same fresh possessions
        if lab["y2_m2"] is not None:
            assert lab["y2_m2"] == sum(p.margin for p in adj.possessions[start:start + 2])
        if lab["y2_mfinal"] is not None:
            assert lab["y2_mfinal"] == (adj.final_home - adj.final_away) - (base_h - base_a)
        n += 1
    assert n > 40


def test_some_decisions_have_a_possession_under_way_and_the_window_skips_it():
    evs = plays(_spec())
    d = _decisions(evs)
    assert any(x[4]["a_n_begun"] > 0 for x in d) and any(x[4]["a_n_begun"] == 0 for x in d)
    for x in d:                                    # the start-state cue is only set when nothing has begun
        if x[4]["a_n_begun"] > 0:
            assert x[4]["x_start_val"] == 0.0 and x[4]["x_src_steal"] == 0.0


def test_names_are_canonical_across_providers():
    assert F.canon_name("Cooper Flagg") == "C.Flagg" and F.canon_name("C.Flagg") == "C.Flagg"
    assert F.canon_name("IND") is None and F.canon_name("Mavericks") is None
    e = {"etype": "made2", "team": "home", "desc": "D.Sharpe makes a two-point shot (M.Porter Jr. assists)."}
    assert F.players_in_event(e) == [("fgm", "home", "D.Sharpe"), ("ast", "home", "M.Porter Jr.")]
    e = {"etype": "turnover", "team": "away", "desc": "M.Porter Jr. turnover, stolen by A.Nesmith."}
    assert set(F.players_in_event(e)) == {("tov", "away", "M.Porter Jr."), ("stl", "home", "A.Nesmith")}
    e = {"etype": "foul_shooting", "team": "home", "desc": "Shooting foul on K.Oubre Jr.."}
    assert F.players_in_event(e) == [("foul", "home", "K.Oubre Jr.")]
    e = {"etype": "miss2", "team": "home", "desc": "IND misses a two-point shot."}
    assert F.players_in_event(e) == []
    e = {"etype": "made3", "team": "home", "desc": "Cameron Johnson makes a 3-point jump shot from 26 feet out. Christian Braun with the assist."}
    assert F.players_in_event(e) == [("fgm", "home", "C.Johnson"), ("ast", "home", "C.Braun")]
    e = {"etype": "substitution", "team": "away", "desc": "Substitution: PJ Washington in for Cooper Flagg."}
    assert F.substitution(e) == ("away", "P.Washington", "C.Flagg")


def test_creator_silence_turns_on_only_after_a_long_gap():
    spec = [("made2", "home", "A.One makes a two-point shot."), ("made2", "away", "V.Uno makes a two-point shot.")] * 6
    spec += [("made2", "home", "B.Two makes a two-point shot."), ("made2", "away", "V.Uno makes a two-point shot.")] * 12
    evs = plays(spec, clock_step=14.0)
    d = _decisions(evs)
    early = [x for x in d if x[4]["x_creator_silent_home"] is not None][0][4]
    late = d[-1][4]
    assert early["x_creator_silent_home"] == 0.0
    assert late["x_creator_silent_home"] == 1.0 and late["x_creator_silent_away"] == 0.0
    assert late["x_creator_silent_diff"] == 1.0


def test_shot_buckets_putback_and_time_source():
    spec = [("made2", "away"), ("miss3", "home"), ("rebound", "home", "Offensive rebound"), ("made2", "home"),
            ("miss2", "away"), ("rebound", "home", "Defensive rebound"), ("made2", "home"), ("made3", "away")]
    evs = plays(spec, clock_step=3.0)
    red = close_final(reduce_possessions(evs))
    ann = F.annotate(red.possessions, evs)
    keys = [k for a in ann for k, _ in a["shots"]]
    assert "putback|2" in keys
    assert "dreb|t00_07|2" in keys                      # shot 3 s after a defensive rebound
    assert any(k.startswith("score|") for k in keys)    # first shot after a made basket
    assert sum(pts for a in ann for _, pts in a["shots"]) == sum(p.pts_off for p in red.possessions)


def test_two_sided_print_match_takes_the_worse_price_and_smaller_size():
    s = X.NS
    trades = [(10 * s, 5000, 500, "yes", False), (11 * s, 5200, 300, "yes", False),
              (10 * s, 4800, 900, "no", False), (12 * s, 4700, 100, "no", False), (40 * s, 4700, 100, "no", False)]
    t = X.Tape(trades)
    assert t.two_sided("home", "buy", 10 * s + 500_000_000) == (5200, 300)        # worse (higher) offer, smaller size
    assert t.two_sided("away", "buy", 11 * s) == (10_000 - 4700, 100)            # away buys against the YES bid
    assert t.two_sided("home", "sell", 11 * s) == (4700, 100)
    assert t.two_sided("home", "buy", 20 * s) is None                            # no print after arrival
    assert t.two_sided("home", "buy", 10 * s) is None                            # no print strictly before arrival
    assert t.view(12 * s, 15 * s)[0] == (5200 + 4700) / 2
    assert t.view(40 * s, 15 * s) is None                                        # ask side is stale


def test_settlement_and_round_trip_accounting_use_the_fee_schedule():
    net_win, lots = X.settle_net(5000, 5000, True)
    net_lose, _ = X.settle_net(5000, 5000, False)
    assert lots == 1.0
    assert abs(net_win - (10 * 0.50 - 0.175)) < 1e-9 and abs(net_lose - (-10 * 0.50 - 0.175)) < 1e-9
    net, lots = X.settle_net(9000, 400, True)                                    # partial fill: 4 contracts
    assert lots == 0.4 and abs(net - (4 * 0.10 - 0.0252)) < 1e-4
    net, lots = X.roundtrip_net(5000, 1000, 5000, 1000)
    assert abs(net - (-0.35)) < 1e-9
    assert X.roundtrip_net(5000, 1000, float("nan"), float("nan"))[0] is None    # exit unknown is never assumed
    assert X.roundtrip_net(5000, 1000, 5200, 500)[0] is None                     # exit evidence smaller than the position
    assert abs(X.fee_cents(50) - 1.75) < 1e-9 and X.fee_cents(90) < 0.64


def test_exploration_block_never_overlaps_check_or_confirm():
    b = X.BLOCKS
    assert b["explore"][1] < b["check"][0] <= b["check"][1] < b["confirm"][0]
    assert X.TABLE_FIT[1] <= b["explore"][1]


# ---------------------------------------------------------------- frozen candidates and verdict rules
def _cfg():
    return X.load_cfg()[0]


def _frame(rows):
    import pandas as pd

    base = {"eligible_market": True, "eligible_basketball": True, "a_n_poss": 40, "a_sec_rem": 900.0, "a_period": 3, "m_mid": 5000.0,
            "x_m8": 0.0, "x_run": 0.0, "e_home_px": 5000.0, "e_home_sz": 5000.0, "e_away_px": 5000.0, "e_away_sz": 5000.0,
            "yp_result_home": 1.0}
    out = []
    for i, r in enumerate(rows):
        d = dict(base, game_id=r.get("game_id", "G1"), day=r.get("day", "2099-01-01"), date=r.get("day", "2099-01-01"), recv_ns=i)
        d.update(r)
        out.append(d)
    return pd.DataFrame(out)


def test_h1_buys_the_favourite_once_per_game_and_only_in_the_second_half():
    from runmon import eval002 as V

    df = _frame([{"a_period": 2, "m_mid": 9200.0},                                   # first half: not eligible
                 {"a_period": 3, "m_mid": 800.0, "e_away_px": 9300.0},               # away is the 92c favourite
                 {"a_period": 4, "m_mid": 700.0, "e_away_px": 9400.0},               # same game: no second attempt
                 {"game_id": "G2", "a_period": 3, "m_mid": 8900.0}])                 # below 90c
    m, side = V.design_rows(df, "H1", _cfg())
    assert list(side) == [-1.0, -1.0] and list(m.recv_ns) == [1, 2]
    r = V.eval_design(df.assign(yp_result_home=0.0), "H1", _cfg(), 0.975)
    assert r["attempts"] == 1 and r["filled"] == 1 and r["games"] == 2 and r["wins"] == 1
    assert abs(r["total_net"] - (10 * 0.07 - 0.0456)) < 1e-3                        # away wins: +7c x 10 minus one fee leg
    lose = V.eval_design(df.assign(yp_result_home=1.0), "H1", _cfg(), 0.975)
    assert lose["total_net"] < -9.3


def test_h2_buys_the_other_side_after_an_underdog_burst_only():
    from runmon import eval002 as V

    df = _frame([{"x_m8": 9.0, "m_mid": 3000.0, "e_away_px": 7100.0},                # home (30c) bursts: buy away
                 {"x_m8": 9.0, "m_mid": 3000.0},                                     # same spell: not an onset
                 {"game_id": "G2", "x_run": -8.0, "m_mid": 7600.0, "e_home_px": 7700.0},   # away (24c) bursts: buy home
                 {"game_id": "G3", "x_m8": 9.0, "m_mid": 6000.0}])                   # the burst is by the favourite: no trade
    m, side = V.design_rows(df, "H2", _cfg())
    assert list(side) == [-1.0, 1.0] and list(m.game_id) == ["G1", "G2"]


def test_verdict_words_and_minimum_sample():
    from runmon import eval002 as V

    mins = _cfg()["minimum_sample_confirm"]
    assert mins["game_days"] >= 20
    d = {"kind": "design", "point": 0.2, "lo": 0.05, "hi": 0.4, "hurdle": 0.03, "filled": 500}
    assert V.check_word(d) == "survives check" and V.check_word(dict(d, point=0.01)) == "fails check"
    f = {"kind": "forecast", "point": 0.002, "lo": -0.0001, "hi": 0.004, "hurdle": 0.001}
    assert V.check_word(f) == "fails check" and V.check_word(dict(f, lo=0.0002)) == "survives check"
    w, short = V.confirm_word(d, mins["game_days"] - 1, 10_000, mins)
    assert w.startswith("no verdict") and short                                    # a strong estimate is still refused early
    assert V.confirm_word(dict(d, filled=mins["filled_attempts"] - 1), 999, 9999, mins)[0].startswith("no verdict")
    assert V.confirm_word(d, 999, 9999, mins)[0].startswith("supported (print scenario")
    assert V.confirm_word(dict(d, lo=-0.01), 999, 9999, mins)[0] == "inconclusive"
    assert V.confirm_word(dict(d, point=-0.01, lo=-0.1), 999, 9999, mins)[0] == "unsupported"
    assert V.confirm_word(dict(d, point=0.01, lo=-0.1, hi=0.02), 999, 9999, mins)[0] == "unsupported"


def test_confirm_without_games_evaluates_nothing_and_gives_no_verdict(tmp_path, monkeypatch):
    from runmon import eval002 as V

    monkeypatch.setattr(V, "RES_DIR", str(tmp_path / "res"))
    out = V.confirm(dry_run=False, download=False, root=str(tmp_path / "empty"))
    assert out["local_games"] == 0 and out["results"] == [] and out["verdicts"].startswith("no verdict")
    assert (tmp_path / "res" / "confirm_runs.jsonl").exists()


def test_download_command_is_rate_limited_and_read_only():
    cfg = _cfg()
    a = cfg["download"]["args"]
    assert float(a[a.index("--rate") + 1]) <= 3.0 and cfg["download"]["script"] == "scripts/backfill_kalshi.py"
    src = open("runmon/eval002.py").read() + open("runmon/exp002.py").read() + open("runmon/explore002.py").read()
    for bad in ("/portfolio", "/orders", "API_KEY", "private_key", "urlopen(", "requests.post"):
        assert bad not in src


# ---------------------------------------------------------------- builder end to end on a synthetic raw game
def _rows002(d):
    import os

    pri = {"pre_home_prob": 0.55, "b2b_diff": 0.0}
    return X.game_rows((d, pri, TABLES, None, {}))


def test_builder_canary_market_and_basketball_features_ignore_the_future(tmp_path):
    from test_regress_stat import write_raw_game

    d0, evs = write_raw_game(str(tmp_path / "a"), n_poss=40)
    cut = 30
    d1, _ = write_raw_game(str(tmp_path / "b"), n_poss=40, mutate_after=cut)
    a, b = _rows002(d0), _rows002(d1)
    assert len(a) > 20
    cutoff_ns = (min(r["recv_ns"] for r in a) // X.NS + 7 * (cut - 8)) * X.NS      # well before the first rewritten play
    early = [r for r in a if r["recv_ns"] <= cutoff_ns]
    assert len(early) >= 5
    feats = [k for k in a[0] if k.startswith(("a_", "x_", "m_"))]
    assert "m_mid" in feats and "x_run" in feats
    for r in early:
        twin = next(q for q in b if q["recv_ns"] == r["recv_ns"] and q["end_play_id"] == r["end_play_id"])
        for k in feats:
            assert _same(r[k], twin[k]) or (r[k] != r[k] and twin[k] != twin[k]), (k, r[k], twin[k])
    # power: labels of those early decisions DO change (the future was rewritten), so the canary can fail
    assert any(not _same(r["y2_mfinal"], next(q for q in b if q["recv_ns"] == r["recv_ns"])["y2_mfinal"]) for r in early)
    assert any(r["m_mid"] == r["m_mid"] for r in a)       # the print view is live in the fixture


def test_confirm_runs_end_to_end_on_a_temporary_root_and_refuses_a_verdict(tmp_path, monkeypatch):
    import pandas as pd
    from runmon import eval002 as V
    from runmon import explore002 as E
    from test_regress_stat import write_raw_game

    root = str(tmp_path / "raw")
    d, _ = write_raw_game(root, ticker="KXNBAGAME-99JAN05AWYHOM", n_poss=40)
    monkeypatch.setattr(V, "RES_DIR", str(tmp_path / "res"))
    monkeypatch.setattr(X, "load_tables", lambda *a, **k: TABLES)
    train = E.derive(pd.DataFrame(_rows002(d)).assign(date="2026-11-01", eligible_basketball=True, eligible_market=True))
    out = V.confirm(dry_run=False, download=False, workers=1, root=root, train=train, out_path=str(tmp_path / "confirm.parquet"))
    assert out["local_games"] == 1 and len(out["results"]) == 3
    assert all(r["verdict"].startswith("no verdict") for r in out["results"])       # one synthetic game is never a verdict
    assert not (tmp_path / "res" / "confirm_latest.json").read_text().count("supported (")
