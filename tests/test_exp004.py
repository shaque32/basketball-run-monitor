"""Experiment 004 on a small synthetic tracking fixture: corner geometry, the tracking-to-state pipeline, creator
ranking from earlier games only, a no-leak canary, sealed confirm labels and the one-run access log."""
import csv
import json
import os
import pickle

import numpy as np
import pandas as pd
import pytest
import yaml

from runmon import exp004 as X
from runmon.eval.guards import SealedTestReused
from runmon.tracking import extract, features, pbp
from runmon.tracking import geometry as G

HOME, AWAY = 100, 200
COLS = ["GAME_ID", "EVENTNUM", "EVENTMSGTYPE", "EVENTMSGACTIONTYPE", "PERIOD", "PCTIMESTRING", "HOMEDESCRIPTION",
        "NEUTRALDESCRIPTION", "VISITORDESCRIPTION", "SCORE", "PLAYER1_ID", "PLAYER1_TEAM_ID"]


# ------------------------------------------------------------------------------------------------ geometry
def _scene(corner=(3.0, 2.0), defender=(12.0, 6.0), ball=(25.0, 35.0), n=50):
    off = np.tile(np.array([[25.0, 35.0], list(corner), [18.0, 25.0], [22.0, 40.0], [30.0, 20.0]]), (n, 1, 1))
    de = np.tile(np.array([[27.0, 34.0], list(defender), [13.0, 25.0], [20.0, 38.0], [28.0, 22.0]]), (n, 1, 1))
    return off, de, np.tile(np.array(ball), (n, 1))


def test_weak_corner_geometry():
    inc, d = G.weak_corner_open(*_scene())
    assert inc[:, 1].all() and not inc[:, [0, 2, 3, 4]].any()
    assert d[0, 1] == pytest.approx(np.hypot(9, 4))                   # 9.85 ft: open at 8 ft and at 6 ft
    assert not G.weak_corner_open(*_scene(corner=(3.0, 48.0)))[0].any()        # ball-side corner is not weak side
    assert not G.weak_corner_open(*_scene(ball=(25.0, 30.0)))[0].any()         # ball within 6 ft of the mid-line
    assert not G.weak_corner_open(*_scene(corner=(15.0, 2.0)))[0].any()        # more than 14 ft from the baseline
    assert not G.weak_corner_open(*_scene(corner=(3.0, 5.0)))[0].any()         # less than 21 ft to the side of the hoop
    assert not G.weak_corner_open(*_scene(ball=(60.0, 35.0)))[0].any()         # ball still in the back court
    assert not G.weak_corner_open(*_scene(corner=(3.0, -1.0)))[0].any()        # out of bounds
    inc, d = G.weak_corner_open(*_scene(defender=(6.0, 6.0)))
    assert inc[:, 1].all() and d[0, 1] == pytest.approx(5.0)          # in the corner but guarded (5 ft)


def test_longest_run_and_breaks():
    f = np.array([1, 1, 1, 0, 1, 1, 1, 1, 0], bool)
    assert G.longest_run(f, np.zeros(9, bool)) == (4, 4)
    br = np.zeros(9, bool); br[6] = True                              # a time gap splits the second run
    assert G.longest_run(f, br) == (3, 0)
    assert G.longest_run(np.zeros(4, bool), np.zeros(4, bool)) == (0, -1)


def test_normalise_flips_both_axes():
    xy = np.array([[90.0, 48.0]])
    assert G.normalise(xy, True).tolist() == [[4.0, 2.0]] and G.normalise(xy, False) is xy


def test_handler_needs_low_ball_within_three_feet():
    pl = np.zeros((3, 10, 2)); pl[:, :, 0] = np.arange(10) * 10.0
    ball = np.array([[20.5, 0.0, 4.0], [20.5, 0.0, 9.0], [25.0, 0.0, 4.0]])
    assert G.handler(pl, ball).tolist() == [2, -1, -1]


# ------------------------------------------------------------------------------------------------ synthetic game
def make_game(gid="0029900001", date="2015-11-01", n_poss=12, open_from=5.0, open_to=15.0, defender=(12.0, 6.0),
              points=None):
    """One period of alternating 20-second possessions, each ending in a missed two and a defensive rebound.
    Home attacks x = 5.25. In every possession offence player 1 stands in the weak-side corner between
    `open_from` and `open_to` seconds after the start with his defender at `defender` (normalised)."""
    points = points or {}
    moments, rows = [], []
    t_ms = 1_000_000
    hp = ap = 0
    rows.append([gid, 0, 12, 0, 1, "12:00", "", "", "", "", 0, ""])
    for i in range(n_poss):
        home = i % 2 == 0
        start = 720.0 - 20.0 * i
        for f in range(500):
            el = f / 25.0
            gc = start - el
            if el > 20.0:
                break
            corner = (3.0, 2.0) if open_from <= el < open_to else (20.0, 10.0)
            off = [[25.0, 35.0], list(corner), [18.0, 25.0], [22.0, 40.0], [30.0, 20.0]]
            de = [[27.0, 34.0], list(defender), [13.0, 25.0], [20.0, 38.0], [28.0, 22.0]]
            if el < 17.0:
                ball = [25.0, 35.5, 4.0]
            elif el < 19.4:
                ball = [18.0, 25.5, 6.0]
            else:
                ball = [5.25, 25.0, 12.0]
            def raw(p):
                return p if home else [94.0 - p[0], 50.0 - p[1]]
            hxy = [raw(p) for p in (off if home else de)]
            axy = [raw(p) for p in (de if home else off)]
            b = raw(ball[:2]) + [ball[2]]
            pl = [[-1, -1] + b] + [[HOME, 1 + k] + hxy[k] + [0.0] for k in range(5)] + \
                 [[AWAY, 11 + k] + axy[k] + [0.0] for k in range(5)]
            moments.append([1, t_ms, round(gc, 2), round(24.0 - el, 2) if el <= 24 else None, None, pl])
            t_ms += 40
        end = int(start - 20)
        clock = f"{end // 60}:{end % 60:02d}"
        shooter, tid = (3, HOME) if home else (13, AWAY)
        made = points.get(i, 0)
        if made:
            hp, ap = (hp + made, ap) if home else (hp, ap + made)
            d = "Shooter 13' Jump Shot (2 PTS)"
            rows.append([gid, 10 * i + 1, 1, 1, 1, clock, d if home else "", "", "" if home else d, f"{ap} - {hp}", shooter, tid])
        else:
            d = "MISS Shooter 13' Jump Shot"
            rows.append([gid, 10 * i + 1, 2, 1, 1, clock, d if home else "", "", "" if home else d, "", shooter, tid])
            rb, rt = (11, AWAY) if home else (1, HOME)
            d = "Rebounder REBOUND (Off:0 Def:1)"
            rows.append([gid, 10 * i + 2, 4, 0, 1, clock, "" if home else d, "", d if home else "", "", rb, rt])
    rows.append([gid, 999, 13, 0, 1, "0:00", "", "", "", "", 0, ""])
    side = lambda tid, base: dict(teamid=tid, abbreviation="HOM" if tid == HOME else "AWY", players=[
        dict(playerid=base + k, firstname="P", lastname=str(base + k), jersey="0", position="G") for k in range(5)])
    raw = dict(gameid=gid, gamedate=date, events=[
        dict(eventId=1, home=side(HOME, 1), visitor=side(AWAY, 11), moments=moments),
        dict(eventId=2, home=side(HOME, 1), visitor=side(AWAY, 11), moments=moments[100:400])])   # overlap on purpose
    return raw, rows


def tables(tmp_path, **kw):
    raw, rows = make_game(**kw)
    fr = extract.compact_game(raw)
    p = tmp_path / "pbp.csv"
    with open(p, "w", newline="") as f:
        w = csv.writer(f); w.writerow(COLS); w.writerows(rows)
    ev = pbp.load_events(str(p), HOME, AWAY)
    return fr, ev, features.game_tables(fr, ev)


def test_compact_game_deduplicates_and_orders_home_first():
    raw, _ = make_game()
    fr = extract.compact_game(raw)
    assert len(fr["q"]) == len(raw["events"][0]["moments"])           # the overlapping event adds nothing
    assert (fr["pid"][:, :5] <= 5).all() and (fr["pid"][:, 5:] >= 11).all()
    assert (np.diff(fr["t_ms"]) > 0).all()


def test_pipeline_measures_the_designed_states(tmp_path):
    fr, ev, (o, s) = tables(tmp_path)
    p = o["poss"]
    assert len(p) == 12 and p.aligned.all() and p.halfcourt.all() and o["qa"]["misaligned_share"] == 0
    assert o["qa"]["orient"][1][0] is False                           # home attacks the hoop at x = 5.25
    assert np.allclose(p.run8_s, 10.0, atol=0.2) and np.allclose(p.run6_s, 10.0, atol=0.2)
    sh = o["shots"]
    assert len(sh) == 12 and np.allclose(sh.trk_dist, 12.75, atol=0.1) and np.allclose(sh.def_dist, 5.0, atol=0.1)
    pl = o["players"].set_index("player")
    assert pl.hand_s[1] > 30 and pl.hand_s[3] > 5 and pl.hand_s.get(2, 0.0) == 0      # handler, then the shooter
    assert (p.end_reason == "def_rebound").all() and "made" in s["shots"] and "pts_home" in s["poss"]
    assert "pts_home" not in p.columns and "made" not in sh.columns   # the open tables hold no outcome


def test_guarded_or_brief_corner_is_not_an_event(tmp_path):
    _, _, (o, _) = tables(tmp_path, defender=(6.0, 6.0))              # 5 ft away: closed at 6 and at 8 ft
    assert (o["poss"].run8_s == 0).all() and (o["poss"].run6_s == 0).all()
    _, _, (o, _) = tables(tmp_path, defender=(9.0, 6.0))              # 7.2 ft: open at 6 ft, closed at 8 ft
    assert (o["poss"].run8_s == 0).all() and np.allclose(o["poss"].run6_s, 10.0, atol=0.2)
    _, _, (o, _) = tables(tmp_path, open_from=5.0, open_to=5.7)       # 0.7 s: passes 0.5 s, fails 1.0 s
    assert ((o["poss"].run8_s >= 0.5) & (o["poss"].run8_s < 1.0)).all()


# ------------------------------------------------------------------------------------------------ experiment plumbing
CFG = dict(blocks=dict(explore=["2015-10-27", "2015-12-13"], confirm=["2015-12-14", "2016-01-23"]),
           table_fit_before="2015-11-20",
           gate=dict(max_misaligned_share=0.10, max_missing_share=0.40, min_possessions=5, min_periods=1),
           states=dict(min_available=2, stale_factor=3),
           r2=dict(min_earlier_games=5, top_n=2, min_floor_min=1),
           r3=dict(trail=5, top_quantile=0.8, min_shots=1, shrink_n=5),
           context=dict(elo_k=20, elo_home_adv=100, rest_cap=4, ridge_alpha=10.0,
                        bench=dict(late_first_third_s=180, early_second_fourth_s=480)),
           hurdles=dict(min_slope=0.10, min_rel_gain=0.002, alpha_one_sided=0.025, n_primary=3),
           frozen_flag=True,
           frozen=dict(r1=dict(defender_ft=8, seconds=1.0, lookback=10, scale_sd=0.2),
                       r3=dict(lookback=10, thresholds={10: 0.05, 5: 0.05})))


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """Eight synthetic games (five in EXPLORE, three in CONFIRM) written the way stage 1 writes them."""
    derived, exp = tmp_path / "derived", tmp_path / "exp"
    for d in (derived / "open", derived / "sealed", exp / "results"):
        os.makedirs(d)
    monkeypatch.setattr(X, "DERIVED", str(derived)); monkeypatch.setattr(X, "EXP_DIR", str(exp))
    dates = ["2015-11-01", "2015-11-03", "2015-11-05", "2015-11-25", "2015-12-01", "2015-12-20", "2015-12-22", "2016-01-05"]
    for k, date in enumerate(dates):
        gid = f"00299000{k:02d}"
        raw, rows = make_game(gid=gid, date=date, points={1: 2, 4: 2, 6: 2, 7: 2, 9: 2} if k % 2 else {0: 2, 2: 2, 5: 2})
        fr = extract.compact_game(raw)
        p = tmp_path / "pbp.csv"
        with open(p, "w", newline="") as f:
            w = csv.writer(f); w.writerow(COLS); w.writerows(rows)
        o, s = features.game_tables(fr, pbp.load_events(str(p), HOME, AWAY))
        pickle.dump(o, open(derived / "open" / f"{gid}.pkl", "wb")); pickle.dump(s, open(derived / "sealed" / f"{gid}.pkl", "wb"))
    with open(exp / "config.yaml", "w") as f:
        yaml.safe_dump(CFG, f)
    cfg = X.load_config()
    X.gate(cfg)
    table = X.fit_xp_table(pd.read_csv(derived / "games.csv", dtype={"gameid": str}), cfg)
    json.dump(table, open(exp / "tables.json", "w"))
    return cfg, derived, exp


def test_gate_and_blocks(world):
    cfg, derived, _ = world
    g = pd.read_csv(derived / "games.csv", dtype={"gameid": str})
    assert g.usable.all() and (g.block == "explore").sum() == 5 and (g.block == "confirm").sum() == 3


def test_creator_ranking_uses_earlier_games_only(monkeypatch):
    days = [f"2015-11-{d:02d}" for d in range(1, 9)]
    games = pd.DataFrame(dict(gameid=[f"g{k}" for k in range(8)], date=days, home_id=HOME, away_id=AWAY))

    def fake(gid):
        k = int(gid[1:])
        # players 1 and 2 handle the ball in every game; player 9 does nothing until game 5, then dominates
        rows = [(1, HOME, 600.0, 100.0), (2, HOME, 600.0, 80.0), (3, HOME, 600.0, 10.0),
                (9, HOME, 600.0, 0.0 if k < 5 else 5000.0), (11, AWAY, 600.0, 50.0), (12, AWAY, 600.0, 40.0)]
        return dict(players=pd.DataFrame(rows, columns=["player", "team_id", "floor_s", "hand_s"]))

    monkeypatch.setattr(X, "load_open", fake)
    c = X.creators(games, CFG)
    assert all(c[(f"g{k}", HOME)] is None for k in range(5))          # available from the sixth game
    assert c[("g5", HOME)] == [1, 2]                                  # game 5's own numbers play no part
    assert c[("g6", HOME)] == [9, 1]                                  # they count once game 5 is in the past
    assert c[("g5", AWAY)] == [11, 12]


def test_no_leak_canary(world):
    cfg, derived, exp = world
    gid = "0029900000"
    table = json.load(open(exp / "tables.json"))
    base = X.add_labels(X.game_states(gid, cfg, {}, table, True), gid)
    i = 5
    sealed = pickle.load(open(derived / "sealed" / f"{gid}.pkl", "rb"))
    sealed["poss"].loc[sealed["poss"].idx > i, "pts_home"] += 7      # change only the future
    pickle.dump(sealed, open(derived / "sealed" / f"{gid}.pkl", "wb"))
    o = pickle.load(open(derived / "open" / f"{gid}.pkl", "rb"))
    o["poss"].loc[o["poss"].idx > i, ["run8_s", "run6_s"]] = 0.0
    pickle.dump(o, open(derived / "open" / f"{gid}.pkl", "wb"))
    new = X.add_labels(X.game_states(gid, cfg, {}, table, True), gid)
    feat = [c for c in base.columns if not c.startswith("y")]
    pd.testing.assert_frame_equal(base.loc[base.idx <= i, feat], new.loc[new.idx <= i, feat])
    assert (new.loc[new.idx <= i, "yq"] != base.loc[base.idx <= i, "yq"]).all()       # the labels did move
    assert new.loc[0, "y2"] == base.loc[0, "y2"] and new.loc[i, "y2"] != base.loc[i, "y2"]
    assert not base.loc[base.idx <= i, "r1_8_10_10"].isna().all()


def test_label_is_the_next_fresh_possessions(world):
    cfg, derived, exp = world
    gid = "0029900001"                                               # home scores 2 in possessions 4 and 6, away in 1, 7, 9
    d = X.add_labels(X.game_states(gid, cfg, {}, None, True), gid)
    assert d.loc[3, "y2"] == 2 and d.loc[5, "y2"] == 0 and d.loc[5, "y4"] == -2 and np.isnan(d.loc[11, "y2"])
    assert d.loc[3, "margin"] == -2 and d.is_decision.sum() == 7      # the score at the decision, not after it


def test_confirm_labels_are_sealed_and_the_run_is_once_only(world):
    cfg, derived, exp = world
    with pytest.raises(X.ConfirmSealed):
        X.decisions(cfg, "confirm", with_labels=True)
    with pytest.raises(X.ConfirmSealed):
        X.decisions(cfg, "confirm", with_labels=True, _confirm_token="not-the-hash")
    d = X.decisions(cfg, "confirm")                                   # states alone are allowed: no score, no label
    assert "margin" not in d.columns and not any(c.startswith("y") for c in d.columns)
    out = X.confirm(cfg, n_boot=50)
    assert out["games"] == 3 and set(out["tests"]) == {"R1", "R2", "R3"} and os.path.exists(exp / "results" / "confirm.json")
    with pytest.raises(SealedTestReused):
        X.confirm(cfg, n_boot=50)
    assert len(open(exp / "access_log.jsonl").read().splitlines()) == 1


def test_verdict_rule():
    h = CFG["hurdles"]
    assert X.verdict(0.15, 0.02, 0.30, 0.003, h) == "supported"
    assert X.verdict(0.15, 0.02, 0.30, 0.001, h) == "inconclusive"   # gain below 0.2%
    assert X.verdict(0.15, -0.02, 0.30, 0.003, h) == "inconclusive"  # lower bound not above zero
    assert X.verdict(-0.01, -0.1, 0.2, 0.0, h) == "unsupported" and X.verdict(0.04, 0.0, 0.09, 0.0, h) == "unsupported"


def test_adjusted_slope_recovers_a_planted_effect():
    rng = np.random.default_rng(0)
    n = 6000
    df = pd.DataFrame({c: rng.normal(size=n) for c in X.context_cols()})
    df["day"] = rng.integers(0, 30, n).astype(str); df["gameid"] = df.day
    df["x"] = rng.normal(size=n) + 0.5 * df.margin
    df["y8"] = 0.3 * df.x + 1.0 * df.margin + rng.normal(size=n) * 3
    s = X.adjusted_slope(df, "y8", "x", n_boot=500)
    assert s["lo95"] < 0.3 < s["hi95"] and abs(s["slope"] - 0.3) < 0.15 and s["lo95"] > 0
