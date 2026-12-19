"""Experiment 005 on small synthetic fixtures: ESPN adapter details, line-up rebuild (period starts, split
substitutions, a missing substitution repaired), rankings from earlier games only, a no-leak canary on a synthetic
season, sealed confirm points and the one-run access log."""
import json
import os

import numpy as np
import pandas as pd
import pytest
import yaml

from runmon import exp005 as X
from runmon.eval.guards import SealedTestReused
from runmon.lineups import espn
from runmon.lineups.rankings import flags_matrix, player_ratings, team_rankings
from runmon.lineups.rebuild import lineup_before_clock, minutes_check, rebuild, rebuild_repaired

H = [11, 12, 13, 14, 15, 16, 17]          # home roster
A = [21, 22, 23, 24, 25, 26, 27]          # away roster


# ------------------------------------------------------------------------------------------------ adapter
def test_split_substitution_and_clock_order():
    assert espn.sub_players("A enters the game for B", 1, 2) == (1, 2)
    assert espn.sub_players("A enters the game for ", 1, None) == (1, None)
    assert espn.sub_players(" enters the game for B", 2, None) == (None, 2)        # athlete 1 is the LEAVING player
    g = pd.DataFrame(dict(period_number=[1, 1, 1, 2], clock_display_value=["5:00", "7:00", "0:30.5", "12:00"],
                          sequence_number=[3, 9, 1, 2]))
    o = espn.order_plays(g)
    assert o.clock_display_value.tolist() == ["7:00", "5:00", "0:30.5", "12:00"]
    assert espn.clock_seconds("0:6.9") == pytest.approx(6.9) and espn.clock_seconds("11:29") == 689


# ------------------------------------------------------------------------------------------------ rebuild
def _ev(i, period, clock, etype, a1=None, a2=None, team=None, **kw):
    e = dict(play_id=str(i), seq=i, period=period, clock_s=float(clock), etype=etype, a1=a1, a2=a2, a3=None,
             team=team, desc=kw.pop("desc", etype), home_pts=0, away_pts=0)
    if etype == "substitution":
        e["sub_in"], e["sub_out"] = kw.pop("sub", (a1, a2))
    e.update(kw)
    return e


def _team_of():
    return {**{a: "home" for a in H}, **{a: "away" for a in A}}


def _game(missing_sub=False):
    ev = [_ev(0, 1, 700, "miss2", 11, team="home"), _ev(1, 1, 690, "rebound", 21, team="away"),
          _ev(2, 1, 600, "substitution", 16, 11, team="home"),                     # 16 in for 11 at 10:00
          _ev(3, 1, 500, "miss2", 16, team="home"),
          _ev(4, 1, 400, "substitution", 26, None, team="away", sub=(26, None)),   # split substitution: 26 in ...
          _ev(5, 1, 400, "substitution", 21, None, team="away", sub=(None, 21)),   # ... 21 out (athlete 1 = leaver)
          _ev(6, 1, 300, "turnover", 26, team="away")]
    if not missing_sub:
        ev.append(_ev(7, 1, 200, "substitution", 11, 16, team="home"))             # 11 back for 16 at 3:20
    ev += [_ev(8, 1, 100, "miss2", 11, team="home"),
           # period 2: home starts with 17 for 15 (unrecorded between periods); 17 acts first
           _ev(9, 2, 700, "miss2", 17, team="home"), _ev(10, 2, 650, "rebound", 12, team="home"),
           _ev(11, 2, 600, "miss3", 22, team="away")]
    return ev


def test_rebuild_minutes_period_start_and_split_substitution():
    st = {"home": H[:5], "away": A[:5]}
    bm = {a: 30.0 for a in H + A}
    bm[15] = 1.0
    rb = rebuild(_game(), _team_of(), st, bm)
    assert rb.lineups[3][0] == (12, 13, 14, 15, 16)
    assert rb.lineups[6][1] == (22, 23, 24, 25, 26)
    s = rb.seconds
    assert s[11] == pytest.approx(120 + 200 + 720)          # 12:00-10:00 and 3:20-0:00 in period 1, all of period 2
    assert s[16] == pytest.approx(400)
    assert s[21] == pytest.approx(320) and s[26] == pytest.approx(400 + 720)   # away five unchanged into period 2
    assert rb.period_start[2][0] == (11, 12, 13, 14, 17)     # 17 acted first; fill by box minutes drops 15
    box = {a: v / 60 for a, v in s.items()}
    assert minutes_check(rb, box)["max_err"] == pytest.approx(0.0)


def test_missing_substitution_is_repaired_without_box_minutes():
    st = {"home": H[:5], "away": A[:5]}
    ev = _game(missing_sub=True)
    rb0 = rebuild(ev, _team_of(), st, {})
    assert 11 not in rb0.lineups[8][0]                       # 11 acts while the record has him on the bench
    rb, lev, n = rebuild_repaired(ev, _team_of(), st, {})
    assert n == 1
    i = next(k for k, e in enumerate(lev) if e["play_id"] == "8")
    assert 11 in rb.lineups[i][0] and len(rb.lineups[i][0]) == 5


def test_lineup_at_a_decision_leaves_out_same_clock_substitutions():
    st = {"home": H[:5], "away": A[:5]}
    ev = [_ev(0, 1, 700, "miss2", 11, team="home"), _ev(1, 1, 650, "turnover", 21, team="away"),
          _ev(2, 1, 650, "substitution", 26, 21, team="away"), _ev(3, 1, 600, "miss2", 26, team="away")]
    rb = rebuild(ev, _team_of(), st, {})
    assert 26 in rb.lineups[2][1]
    assert 21 in lineup_before_clock(ev, rb, 1)[1]           # the turnover decision sees the five before the dead ball


# ------------------------------------------------------------------------------------------------ rankings
def _season(n_games=8, seed=0):
    """Two teams playing each other on consecutive days, alternating home."""
    rng = np.random.default_rng(seed)
    games, players = [], []
    for k in range(n_games):
        gid = 1000 + k
        home, away = (1, 2) if k % 2 == 0 else (2, 1)
        games.append(dict(game_id=gid, date=f"2020-01-{k + 1:02d}", home_id=home, away_id=away))
        for tid, roster in ((1, H), (2, A)):
            for j, a in enumerate(roster):
                players.append(dict(game_id=gid, team_id=tid, athlete_id=a, minutes=float(40 - 4 * j),
                                    assists=float(8 if j == 4 else 1), turnovers=1.0, unassisted_fgm=float(rng.integers(0, 3)),
                                    on_poss=100 - 5 * j))
    return pd.DataFrame(games), pd.DataFrame(players)


def test_rankings_use_earlier_games_only():
    g, p = _season()
    rk = team_rankings(g, p)
    assert rk[(1000, 1)] is None and rk[(1004, 1)] is None   # fewer than five earlier games
    r = rk[(1005, 1)]
    assert r["stars"] == [11, 12] and r["creators"][0] == 15
    # changing the ranked game itself, a same-date game or any later game changes nothing
    p2 = p.copy()
    p2.loc[p2.game_id >= 1005, "minutes"] = 99.0
    p2.loc[(p2.game_id >= 1005) & (p2.athlete_id == 17), "assists"] = 50.0
    assert team_rankings(g, p2)[(1005, 1)] == r
    # an earlier game does change it
    p3 = p.copy()
    p3.loc[(p3.game_id < 1005) & (p3.athlete_id == 14), "minutes"] = 48.0
    assert team_rankings(g, p3)[(1005, 1)]["stars"][0] == 14


def test_ratings_use_earlier_games_only_and_flags():
    g, p = _season()
    om = p[["game_id", "athlete_id"]].assign(on_margin=1.0)
    r = player_ratings(g, p, om)
    om2 = om.copy()
    om2.loc[om2.game_id >= 1005, "on_margin"] = 1e6
    assert player_ratings(g, p, om2)[(1005, 1)] == r[(1005, 1)]
    rk = dict(stars=[11, 12], creators=[15, 12], placebo=[13, 14])
    M = np.array([[13, 14, 15, 16, 17], [11, 13, 14, 16, 17], [13, 14, 16, 17, -1], [12, 13, 14, 16, 17]])
    f = flags_matrix(M, rk)
    assert f["S"][:2].tolist() == [1.0, 0.0] and f["C"][:2].tolist() == [0.0, 1.0]
    assert f["C_pure"][1] == 1.0 and f["S_only"][0] == 1.0 and np.isnan(f["S"][2])
    assert f["C"][3] == 0.0 and f["S"][3] == 0.0             # 12 is both a star and a creator


# ------------------------------------------------------------------------------------------------ synthetic season on disk
def _cfg(frozen=False):
    return dict(experiment_id="005", frozen_flag=frozen,
                seasons=dict(explore=[2001], confirm=[2002], excluded=[], market=2003),
                gate=dict(max_minutes_err=1.5, max_drop_rate=0.05),
                flags=dict(min_team_games=5, min_player_games=3, min_mpg=15.0, top_n=2), q=dict(prior_poss=1000.0),
                decisions=dict(ends=["def_rebound", "turnover"], garbage_margin=20, garbage_from_period=4),
                context=dict(elo_k=20, elo_home_adv=100, ridge_alpha=10.0),
                hurdles=dict(min_slope=0.10, alpha_one_sided=0.005, min_seasons_correct_sign=4),
                frozen=dict(carried_flag="S", q_sd=1.0))


def _write_season(derived, season, seed=0, n_poss=60):
    rng = np.random.default_rng(seed)
    g, p = _season(seed=seed)
    os.makedirs(os.path.join(derived, "open"), exist_ok=True)
    os.makedirs(os.path.join(derived, "sealed"), exist_ok=True)
    games = g.assign(season=season, status="ok", mc_max_err=0.2, n_periods=4, spread=np.nan, home_abbr="AAA", away_abbr="BBB")
    games.to_parquet(os.path.join(derived, "open", f"{season}_games.parquet"))
    p.to_parquet(os.path.join(derived, "open", f"{season}_players.parquet"))
    poss, pts, fin = [], [], []
    for r in g.itertuples():
        hr, ar = (H, A) if r.home_id == 1 else (A, H)
        th = ta = 0
        for i in range(n_poss):
            per = 1 + i * 4 // n_poss
            h5 = sorted(rng.choice(hr, 5, replace=False)); a5 = sorted(rng.choice(ar, 5, replace=False))
            poss.append(dict(game_id=r.game_id, idx=i, team_home=i % 2 == 0, period=per, start_clock=700.0,
                             end_clock=float(700 - (i % (n_poss // 4)) * 40), end_reason=["def_rebound", "made_fg", "turnover"][i % 3],
                             end_seq=i, n_home_on=5, n_away_on=5, **{f"h{k + 1}": int(h5[k]) for k in range(5)},
                             **{f"a{k + 1}": int(a5[k]) for k in range(5)}))
            ph, pa = (int(rng.integers(0, 4)), 0) if i % 2 == 0 else (0, int(rng.integers(0, 4)))
            th += ph; ta += pa
            pts.append(dict(game_id=r.game_id, idx=i, pts_home=ph, pts_away=pa))
        fin.append(dict(game_id=r.game_id, final_home_box=float(th), final_away_box=float(ta), final_home_pbp=th,
                        final_away_pbp=ta, reconciles=True))
    pd.DataFrame(poss).to_parquet(os.path.join(derived, "open", f"{season}_poss.parquet"))
    pd.DataFrame(pts).to_parquet(os.path.join(derived, "sealed", f"{season}_poss.parquet"))
    pd.DataFrame(fin).to_parquet(os.path.join(derived, "sealed", f"{season}_games.parquet"))
    p[["game_id", "athlete_id"]].assign(on_margin=rng.normal(0, 5, len(p))).to_parquet(
        os.path.join(derived, "sealed", f"{season}_players.parquet"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    derived = str(tmp_path / "derived")
    exp = tmp_path / "exp"
    (exp / "results").mkdir(parents=True)
    _write_season(derived, 2001, seed=1)
    _write_season(derived, 2002, seed=2)
    monkeypatch.setattr(X, "DERIVED", derived)
    monkeypatch.setattr(X, "EXP_DIR", str(exp))
    return dict(derived=derived, exp=exp)


def test_no_leak_canary(world):
    cfg = _cfg()
    t, _ = X.season_table(2001, cfg)
    gid, cut = 1006, 30
    path = os.path.join(world["derived"], "sealed", "2001_poss.parquet")
    pts = pd.read_parquet(path)
    later = (pts.game_id > gid) | ((pts.game_id == gid) & (pts.idx > cut))
    pts.loc[later, ["pts_home", "pts_away"]] = [[9, 0]] * int(later.sum())
    pts.to_parquet(path)
    spl = os.path.join(world["derived"], "sealed", "2001_players.parquet")
    om = pd.read_parquet(spl)
    om.loc[om.game_id >= gid, "on_margin"] = 1e4                     # the game itself and later games
    om.to_parquet(spl)
    t2, _ = X.season_table(2001, cfg)
    feats = [c for c in t.columns if not c.startswith("y") and c != "garbage"]
    keep = (t.game_id < gid) | ((t.game_id == gid) & (t.idx <= cut))
    a, b = t.loc[keep, feats].reset_index(drop=True), t2.loc[keep.to_numpy(), feats].reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)
    lab = (t.game_id == gid) & (t.idx == cut - 3)
    assert not np.allclose(t.loc[lab, "y8"].to_numpy(), t2.loc[lab.to_numpy(), "y8"].to_numpy())   # the label does see them


def test_confirm_points_are_sealed_and_the_run_is_once_only(world):
    cfg = _cfg()
    with pytest.raises(X.ConfirmSealed):
        X.season_table(2002, cfg)
    t, _ = X.season_table(2002, cfg, with_points=False)               # label-free tables are allowed
    assert "y8" not in t.columns and "S" in t.columns
    with open(world["exp"] / "config.yaml", "w") as f:
        yaml.safe_dump(_cfg(frozen=True), f)
    with open(world["exp"] / "access_log.jsonl", "w") as f:
        f.write(json.dumps(dict(time="x", experiment_id=X.EXPERIMENT_ID, config_hash="old", purpose="p", who="auto")) + "\n")
    with pytest.raises(SealedTestReused):
        X.confirm(X.load_config())
    assert len(open(world["exp"] / "access_log.jsonl").read().splitlines()) == 1    # refused before recording


def test_ols_boot_recovers_a_planted_effect():
    rng = np.random.default_rng(3)
    n = 20000
    d = pd.DataFrame(dict(day=rng.integers(0, 200, n).astype(str), game_id=rng.integers(0, 2000, n),
                          c=rng.normal(size=n), f=rng.choice([-1.0, 0.0, 1.0], n, p=[0.2, 0.6, 0.2])))
    d["y"] = 0.5 * d.c + 0.3 * d.f + rng.normal(0, 3, n)
    r = X.ols_boot(d, "y", ["c"], ["f"], n_boot=500)["tests"]["f"]
    assert abs(r["slope"] - 0.3) < 3 * r["boot_sd"] and 0.02 < r["boot_sd"] < 0.05


def test_verdict_and_decomposition_words():
    h = dict(min_slope=0.10, min_seasons_correct_sign=4)
    ok = dict(rel_gain=0.001, lo=0.0001)
    assert X.verdict(0.2, 0.05, 0.3, ok, 5, h) == "supported"
    assert X.verdict(0.2, 0.05, 0.3, ok, 3, h) == "inconclusive"
    assert X.verdict(0.2, 0.05, 0.3, dict(rel_gain=0.001, lo=-0.001), 5, h) == "inconclusive"
    assert X.verdict(-0.01, -0.1, 0.2, ok, 5, h) == "unsupported"
    assert X.verdict(0.05, -0.02, 0.09, ok, 5, h) == "unsupported"
    w = lambda c, s: X.decomposition_word(dict(C_pure=dict(lo95=c), S_only=dict(lo95=s)))
    assert w(0.1, 0.1) == "creator" and w(-0.1, 0.1) == "stars-only" and w(-0.1, -0.1) == "neither"
