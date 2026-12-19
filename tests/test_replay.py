"""REPLAY / STATE / DECISION acceptance checks (runmon/replay.py, state.py, decision.py).

Fixture game: origin "fixture", 26 alternating possessions, a book snapshot every second (bid 49c / ask 51c).
Policy: PriorForecaster + PathValueModel with a NEGATIVE buffer_micro (-$1.00 per lot) so that the
(deliberately unprofitable, spread-paying) edge clears the buffer. This is a software fixture chosen so that
ENTER happens; it says nothing about profitability.
"""
import copy
import json
from dataclasses import replace

import pytest

from runmon.core import NS, Record, renumber
from runmon.decision import Policy, PolicyConfig
from runmon.execution import ExecConfig
from runmon.fees import KalshiTakerFee
from runmon.models.forecast import PriorForecaster
from runmon.models.value import PathValueModel
from runmon.replay import Engine, run_replay, write_result
from runmon.state import GameState

from helpers import T0, game_items, game_records, build_records, sec, tag_payload, tap_payload, TICKER

EXEC = ExecConfig(lot_centi=100, hold_ns=20 * NS, human_reaction_ns=0, outbound_ns=NS // 4)
FEE = KalshiTakerFee(grid_micro=100)


def make_policy(pid="pol", trigger="possession", buffer_micro=-1_000_000, **kw):
    return Policy(PolicyConfig(pid, buffer_micro=buffer_micro, trigger=trigger, **kw), PriorForecaster(),
                  PathValueModel(), EXEC, FEE)


def dump(decisions):
    return [json.dumps(d.to_dict(), sort_keys=True, default=str) for d in decisions]


def ledger(res):
    return {pid: [e.to_dict() for e in b.ledger] for pid, b in res.brokers.items()}


def feed_all(records, policies=None, **kw):
    eng = Engine(policies or [make_policy()], EXEC, FEE, **kw)
    for r in records:
        eng.feed(r)
    return eng


@pytest.fixture(scope="module")
def records():
    return game_records(settle_at_s=450)


@pytest.fixture(scope="module")
def base(records):
    return run_replay(records, [make_policy()], EXEC, FEE)


# ------------------------------------------------------------------ the fixture really exercises the system
def test_fixture_produces_enter_decisions_fills_and_round_trips(base):
    acts = {d.action for d in base.decisions}
    assert "ENTER" in acts and "ABSTAIN" in acts
    b = base.brokers["pol"]
    assert any(a.state == "flat" for a in b.attempts)
    assert base.state.origin == "fixture"
    b.reconcile()
    assert b.cash == b.cfg.capital_micro + sum(e.cash_change for e in b.ledger)
    assert all(d.origin == "fixture" and d.tier == "book" for d in base.decisions)


# ------------------------------------------------------------------ determinism
def test_replaying_the_same_records_twice_is_byte_identical(records, base):
    again = run_replay(records, [make_policy()], EXEC, FEE)
    assert dump(base.decisions) == dump(again.decisions)
    assert ledger(base) == ledger(again)
    assert json.dumps(base.outcomes, sort_keys=True) == json.dumps(again.outcomes, sort_keys=True)
    assert base.brokers["pol"].summary() == again.brokers["pol"].summary()


def test_write_result_files_are_identical_across_runs(records, tmp_path):
    p1 = write_result(run_replay(records, [make_policy()], EXEC, FEE), str(tmp_path / "a"))
    p2 = write_result(run_replay(records, [make_policy()], EXEC, FEE), str(tmp_path / "b"))
    for k in p1:
        assert open(p1[k]).read() == open(p2[k]).read()
    # decisions and outcomes are separate files linked by decision_id
    d_ids = [json.loads(x)["decision_id"] for x in open(p1["decisions"])]
    o_ids = [json.loads(x)["decision_id"] for x in open(p1["outcomes"])]
    assert d_ids == o_ids and len(d_ids) == len(set(d_ids))
    assert "basketball" not in open(p1["decisions"]).read()


# ------------------------------------------------------------------ no look-ahead
def _decisions_upto(decisions, k):
    return [d for d in decisions if d.watermarks["record_n"] <= k]


@pytest.mark.parametrize("frac", [0.25, 0.5, 0.75])
def test_later_records_never_change_earlier_decisions(records, frac):
    full = feed_all(records)
    k = int(len(records) * frac)
    ref = dump(_decisions_upto(full.decisions, k))
    assert ref, "the cut must leave some decisions to compare"
    # (a) a strict prefix: the decisions that exist at k are the same
    pre = feed_all(records[: k + 1])
    assert dump(pre.decisions) == ref
    # (b) extra later records appended
    extra = records + [Record(len(records) + i, "pbp", records[-1].recv_ns + (i + 1) * NS,
                              dict(next(x for x in records if x.stream == "pbp").payload, play_id=f"extra{i}", seq=900 + i), None, None, None, 0,
                              "fixture", "") for i in range(3)]
    assert dump(_decisions_upto(feed_all(extra).decisions, k)) == ref
    # (c) everything after k rewritten: other prices, other scores, other plays
    altered = []
    for r in records:
        if r.n > k:
            pl = copy.deepcopy(r.payload)
            if r.stream == "pbp":
                pl["home_pts"] += 7
                pl["etype"] = "turnover" if pl["etype"] == "made2" else pl["etype"]
            elif r.stream == "book":
                pl["yes_bids"], pl["yes_asks"] = [[2000, 5]], [[2600, 5]]
            r = replace(r, payload=pl)
        altered.append(r)
    assert dump(_decisions_upto(feed_all(altered).decisions, k)) == ref


def test_features_use_only_records_already_fed(records):
    full = Engine([make_policy()], EXEC, FEE)
    snaps = {}
    for r in records:
        full.feed(r)
        snaps[r.n] = full.state.features(r.recv_ns)
    for k in (30, 100, 200, 333, 500):
        part = GameState()
        for r in records[: k + 1]:
            part.on_record(r)
        assert part.features(records[k].recv_ns) == snaps[k], f"prefix {k} sees something the full run did not"
    # a decision's stored features are exactly the snapshot at its own record
    d = next(d for d in full.decisions if d.watermarks["record_n"] in snaps)
    assert d.features == snaps[d.watermarks["record_n"]]


def test_decisions_never_reference_records_after_their_own_index(base, records):
    by_n = {r.n: r for r in records}
    for d in base.decisions:
        wm = d.watermarks
        assert wm["recv_ns"] == d.feature_cutoff_ns == by_n[wm["record_n"]].recv_ns
        assert d.decision_ns > d.feature_cutoff_ns
        for key in ("last_pbp_recv_ns", "last_market_recv_ns"):
            assert wm[key] is None or wm[key] <= d.feature_cutoff_ns
        seen = {r.payload["play_id"] for r in records if r.stream == "pbp" and r.n <= wm["record_n"]}
        assert wm["n_plays"] == len(seen)


def test_moving_one_pbp_receipt_past_the_cutoff_removes_it_from_that_decisions_features(records, base):
    # find a decision triggered by a turnover that follows a made basket (with a timeout filler in between)
    pbp = [r for r in records if r.stream == "pbp"]
    target = None
    for i in range(2, len(pbp)):
        j, cur = pbp[i - 2], pbp[i]
        d = [x for x in base.decisions if x.watermarks["record_n"] == cur.n]
        if d and cur.payload["etype"] == "turnover" and j.payload["etype"] in ("made2", "made3") \
                and d[0].features["a_n_poss"] >= 8:
            target = (j, cur, d[0], pbp[i - 3] if i >= 3 else None)
            break
    assert target, "fixture should contain such a decision"
    j, m, d, before_j = target
    R = d.feature_cutoff_ns
    shifted = [replace(r, recv_ns=R + 1_000_000) if r.n == j.n else r for r in records]   # receipt after the cutoff
    shifted = renumber(sorted(shifted, key=lambda r: (r.recv_ns, r.n)))
    res = feed_all(shifted)
    d2 = [x for x in res.decisions if x.feature_cutoff_ns == R]
    assert len(d2) == 1
    d2 = d2[0]
    j_pts = (j.payload["home_pts"] + j.payload["away_pts"]) - (before_j.payload["home_pts"] + before_j.payload["away_pts"])
    assert j_pts in (2, 3)
    assert d2.watermarks["n_plays"] == d.watermarks["n_plays"] - 1
    # the score feature is the running score on the latest play, so it does not move; the possession
    # reduction does: the moved basket is not (yet) a possession of its own and its points land elsewhere
    assert d.features["a_total"] == d2.features["a_total"]
    assert any(e["end_play_id"] == j.payload["play_id"] and (e["pts_home"] + e["pts_away"]) == j_pts
               for e in d.evidence)
    assert not any(e["end_play_id"] == j.payload["play_id"] for e in d2.evidence)
    assert d2.evidence != d.evidence
    assert d2.watermarks["last_pbp_recv_ns"] == R
    # the decision sees the world as if that play had not arrived yet; it is back by the next decision
    later = [x for x in res.decisions if x.feature_cutoff_ns > R][0]
    assert later.watermarks["n_plays"] >= d2.watermarks["n_plays"] + 1


def test_a_late_move_of_a_filler_play_only_changes_play_count_not_score(records, base):
    pbp = [r for r in records if r.stream == "pbp"]
    d = next(x for x in base.decisions if x.features["a_n_poss"] >= 8)
    fillers = [r for r in pbp if r.payload["etype"] == "timeout" and r.recv_ns < d.feature_cutoff_ns]
    f = fillers[-1]
    R = d.feature_cutoff_ns
    shifted = renumber(sorted([replace(r, recv_ns=R + 1_000_000) if r.n == f.n else r for r in records],
                              key=lambda r: (r.recv_ns, r.n)))
    d2 = [x for x in feed_all(shifted).decisions if x.feature_cutoff_ns == R]
    assert d2 and d2[0].watermarks["n_plays"] == d.watermarks["n_plays"] - 1
    assert d2[0].features["a_total"] == d.features["a_total"]


# ------------------------------------------------------------------ duplicates and revisions
def test_duplicate_pbp_messages_do_not_create_duplicate_decisions(records, base):
    dup = []
    for r in records:
        dup.append(r)
        if r.stream == "pbp":
            dup.append(replace(r, recv_ns=r.recv_ns + 1_000_000, rev=r.rev + 1))
    dup = renumber(sorted(dup, key=lambda r: (r.recv_ns, r.n)))
    res = feed_all(dup)
    keys = [d.trigger["end_play_id"] for d in res.decisions]
    assert len(keys) == len(set(keys))
    assert len(res.decisions) == len(base.decisions)
    assert [d.trigger["end_play_id"] for d in res.decisions] == [d.trigger["end_play_id"] for d in base.decisions]
    assert res.state.pbp_revisions == len([r for r in records if r.stream == "pbp"])


def test_every_trigger_play_gets_at_most_one_decision_per_policy(base):
    ids = [d.trigger["end_play_id"] for d in base.decisions if d.trigger["kind"] == "possession_end"]
    assert len(ids) == len(set(ids))
    assert len({d.decision_id for d in base.decisions}) == len(base.decisions)


# ------------------------------------------------------------------ taps and tags
def _with_taps(extra):
    return build_records(game_items(extra=extra))


def test_tap_triggers_only_tap_and_both_policies():
    tap = ("tap", T0 + sec(150.5), tap_payload("tap-1", "home"))
    recs = _with_taps([tap])
    pols = [make_policy("P", "possession"), make_policy("T", "tap"), make_policy("B", "both")]
    eng = feed_all(recs, pols)
    tap_n = next(r.n for r in recs if r.stream == "tap")
    by_pol = {p: [d for d in eng.decisions if d.policy_id == p] for p in "PTB"}
    tap_decs = {p: [d for d in ds if d.trigger["kind"] == "tap"] for p, ds in by_pol.items()}
    assert tap_decs["P"] == []
    assert len(tap_decs["T"]) == 1 and len(tap_decs["B"]) == 1
    d = tap_decs["T"][0]
    assert d.watermarks["record_n"] == tap_n and d.feature_cutoff_ns == T0 + sec(150.5)
    assert d.trigger["direction"] == "home" and d.trigger["tap_id"] == "tap-1"
    assert d.features["e_tap_dir"] == 1.0 and d.features["e_tap_age_s"] == 0.0
    # the tap-only policy decides nowhere else; the possession policy never sees the tap as a trigger
    assert all(x.trigger["kind"] == "tap" for x in by_pol["T"])
    assert all(x.trigger["kind"] == "possession_end" for x in by_pol["P"])
    assert {x.trigger["kind"] for x in by_pol["B"]} == {"tap", "possession_end"}


def test_tap_without_direction_does_not_trigger():
    recs = _with_taps([("tap", T0 + sec(150.5), tap_payload("t1", "none")),
                       ("tap", T0 + sec(160.5), tap_payload("t2", "skipped"))])
    eng = feed_all(recs, [make_policy("T", "tap")])
    assert eng.decisions == []


def test_tag_added_later_does_not_change_the_tap_and_confidence_is_none_before_receipt():
    tap_t, tag_t = 150.5, 200.5
    with_tag = _with_taps([("tap", T0 + sec(tap_t), tap_payload()), ("tag", T0 + sec(tag_t), tag_payload(confidence=4))])
    no_tag = _with_taps([("tap", T0 + sec(tap_t), tap_payload())])
    pols = lambda: [make_policy("B", "both", max_tap_age_s=1000.0)]    # noqa: E731
    a = feed_all(with_tag, pols())
    b = feed_all(no_tag, pols())
    tag_n = next(r.n for r in with_tag if r.stream == "tag")
    tag_ns = T0 + sec(tag_t)
    before = [d for d in a.decisions if d.feature_cutoff_ns < tag_ns]
    after = [d for d in a.decisions if d.feature_cutoff_ns >= tag_ns]
    assert before and after
    assert all(d.features["e_tap_conf"] is None for d in before)
    assert all(d.features["e_tap_conf"] == 4 for d in after)
    # the tap itself is untouched: its time, direction and age are what they would be without the tag
    ref_before = [d for d in b.decisions if d.feature_cutoff_ns < tag_ns]
    assert dump(before) == dump(ref_before)
    assert a.state.taps[0].recv_ns == T0 + sec(tap_t) == b.state.taps[0].recv_ns
    assert a.state.taps[0].tag_recv_ns == tag_ns and a.state.taps[0].direction == "home"
    assert all(d.features["e_tap_dir"] == 1.0 for d in before if d.feature_cutoff_ns >= T0 + sec(tap_t))
    assert [d.features["e_tap_age_s"] for d in after][0] == (after[0].feature_cutoff_ns - (T0 + sec(tap_t))) / 1e9
    assert tag_n > next(r.n for r in with_tag if r.stream == "tap")


def test_tag_for_unknown_tap_is_ignored():
    recs = _with_taps([("tag", T0 + sec(200.5), tag_payload("nope", 5))])
    eng = feed_all(recs, [make_policy("B", "both")])
    assert all(d.features["e_tap_conf"] is None for d in eng.decisions)


# ------------------------------------------------------------------ decision contents
def test_decisions_carry_watermarks_versions_values_and_quotes(base):
    d = next(x for x in base.decisions if x.action == "ENTER")
    assert set(d.watermarks) >= {"record_n", "recv_ns", "last_pbp_recv_ns", "last_market_recv_ns", "n_plays",
                                 "n_confirmed_possessions"}
    assert d.versions["features"] == "f1" and d.versions["code"]
    ch = d.versions["config_hash"]
    assert isinstance(ch, str) and len(ch) == 16 and int(ch, 16) >= 0
    assert d.versions["forecaster"] == "prior_v1" and d.versions["value_model"] == "path_v1"
    assert set(d.values) == {"home", "away"} and set(d.quotes) == {"home", "away"}
    for s in ("home", "away"):
        assert d.values[s]["status"] == "ok" and d.values[s]["net_micro"] is not None
        q = d.quotes[s]
        assert q["valid"] and q["bid"] is not None and q["ask"] is not None and q["tier"] == "book"
    assert d.quotes["home"]["bid"] == 4900 and d.quotes["home"]["ask"] == 5100
    assert d.quotes["away"]["bid"] == 4900 and d.quotes["away"]["ask"] == 5100     # 10000 - 5100 / 10000 - 4900
    assert d.forecast["status"] == "ok" and d.lot_centi == 100
    assert d.side in ("home", "away") and d.cap_pips == 5100 and d.attempt_id
    assert d.reason_code == "edge_above_buffer"
    assert d.evidence and d.evidence[0]["source"] == "play_by_play"
    assert d.reason_text and isinstance(d.reason_text[0], str)
    assert d.market_ticker == TICKER and d.game_id == "FIX-1" and d.policy_id == "pol"
    assert d.decision_id == f"FIX-1:{d.watermarks['record_n']}:pol"


def test_config_hash_depends_on_configuration_only():
    a, b = make_policy("p", buffer_micro=-1), make_policy("p", buffer_micro=-1)
    c = make_policy("p", buffer_micro=-2)
    assert a.version["config_hash"] == b.version["config_hash"] != c.version["config_hash"]


def test_abstain_with_insufficient_data_before_min_possessions(base):
    early = [d for d in base.decisions if d.features["a_n_poss"] < 8]
    assert early
    for d in early:
        assert d.action == "ABSTAIN" and d.reason_code == "insufficient_data"
        assert d.forecast["status"] == "insufficient_data" and d.attempt_id is None and d.side is None
        assert any("Insufficient data" in t for t in d.reason_text)
    late = [d for d in base.decisions if d.features["a_n_poss"] >= 8]
    assert late and all(d.reason_code != "insufficient_data" for d in late)
    # nothing was traded before the minimum
    first_enter = min(d.watermarks["record_n"] for d in base.decisions if d.action == "ENTER")
    assert all(d.watermarks["record_n"] < first_enter for d in early)


def test_never_trade_policy_and_exposure_rule(records):
    res = run_replay(records, [make_policy("nt", never_trade=True)], EXEC, FEE)
    assert res.decisions and all(d.action in ("PASS", "ABSTAIN") for d in res.decisions)
    assert res.brokers["nt"].ledger == []
    # a second ENTER signal while an attempt is outstanding is a PASS, never a stacked order
    base = run_replay(records, [make_policy()], EXEC, FEE)
    assert any(d.reason_code == "exposure_outstanding" for d in base.decisions)
    assert max(abs(v) for v in base.brokers["pol"].inv.values()) <= 100


def test_wide_spread_blocks_entry():
    recs = build_records(game_items(bid=4000, ask=5100))
    res = run_replay(recs, [make_policy()], EXEC, FEE)
    assert not any(d.action == "ENTER" for d in res.decisions)
    assert any(d.reason_code == "spread_too_wide" for d in res.decisions)


# ------------------------------------------------------------------ settlement
def test_no_decision_after_settlement():
    # result known at 170 s (inside the game); plays keep arriving afterwards
    recs = build_records(game_items(settle_at_s=170.5))
    res = feed_all(recs)
    settle_ns = T0 + sec(170.5)
    assert res.decisions and all(d.feature_cutoff_ns < settle_ns for d in res.decisions)
    late_plays = [r for r in recs if r.stream == "pbp" and r.recv_ns > settle_ns]
    assert late_plays
    no_late = build_records([it for it in game_items(settle_at_s=170.5)
                             if not (it[0] == "pbp" and it[1] > settle_ns)])
    assert dump(feed_all(no_late).decisions) == dump(res.decisions)


def test_open_position_is_paid_at_settlement():
    ex = ExecConfig(lot_centi=100, hold_ns=400 * NS, human_reaction_ns=0, outbound_ns=NS // 4)
    pol = Policy(PolicyConfig("pol", buffer_micro=-1_000_000), PriorForecaster(), PathValueModel(), ex, FEE)
    recs = build_records(game_items(settle_at_s=170.5, result="yes"))
    res = run_replay(recs, [pol], ex, FEE, with_outcomes=False)
    b = res.brokers["pol"]
    a = b.attempts[0]
    assert a.state == "settled" and a.exit_class == "forced_settlement" and a.qty_settled == 100
    assert a.settle_micro == (10_000 * 100 if a.side == "home" else 0)
    b.reconcile()
    assert res.state.result == "home"
    assert all(x.resolved for x in b.attempts)


def test_finish_leaves_unknown_result_unresolved_not_scratched():
    ex = ExecConfig(lot_centi=100, hold_ns=400 * NS, human_reaction_ns=0, outbound_ns=NS // 4)
    pol = Policy(PolicyConfig("pol", buffer_micro=-1_000_000), PriorForecaster(), PathValueModel(), ex, FEE)
    recs = build_records(game_items(book_end_s=300.0))               # no settlement record, hold longer than the log
    res = run_replay(recs, [pol], ex, FEE, with_outcomes=False)
    b = res.brokers["pol"]
    a = b.attempts[0]
    assert a.state == "exit_unresolved" and a.net_micro is None
    assert b.summary()["exit_unresolved"] == 1 and b.summary()["forced_settlement"] == 0
    b.reconcile()


# ------------------------------------------------------------------ outcomes stay outside the decision path
def test_outcomes_link_by_decision_id_and_are_not_in_decisions(base):
    assert [o["decision_id"] for o in base.outcomes] == [d.decision_id for d in base.decisions]
    assert all("basketball" in o for o in base.outcomes)
    blob = json.dumps([d.to_dict() for d in base.decisions], default=str)
    assert "gave_back" not in blob and "first_hit" not in blob and "margin_partial" not in blob
    assert base.result["reconciles"] is True and base.result["final_home"] == 14 and base.result["final_away"] == 18


def test_replay_over_prints_tier_is_labelled_and_never_invents_fills():
    items = [it for it in game_items() if it[0] != "book"]
    recs = build_records(items)                                   # no trades at all
    res = run_replay(recs, [make_policy()], EXEC, FEE, liquidity_mode="prints")
    assert all(d.tier == "prints" for d in res.decisions)
    assert not any(d.action == "ENTER" for d in res.decisions)    # no two-sided print quote: nothing to trade
    assert res.brokers["pol"].ledger == []


def test_score_feature_follows_the_latest_fed_play(records):
    pbp = [r for r in records if r.stream == "pbp"]
    j = next(r for r in pbp if r.payload["etype"] == "made3")
    st_with, st_without = GameState(), GameState()
    for r in records:
        if r.n <= j.n:
            st_with.on_record(r)
            if r.n != j.n:
                st_without.on_record(r)        # j's receipt is later than this cutoff
    at = j.recv_ns
    fw, fo = st_with.features(at), st_without.features(at)
    assert fw["a_total"] - fo["a_total"] == 3
    assert fw["a_margin"] != fo["a_margin"]
    assert len(st_with.events) == len(st_without.events) + 1
