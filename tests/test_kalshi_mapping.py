import copy
import json
import os

import pytest

from runmon.adapters.kalshi_mapping import map_game, parse_event_ticker, rfc3339_to_ns

FX = os.path.join(os.path.dirname(__file__), "fixtures", "kalshi")


def load(n):
    with open(os.path.join(FX, n)) as f:
        return json.load(f)


@pytest.fixture
def ms():
    return load("milestone_atl_mia.json")


@pytest.fixture
def ev():
    return load("event_atl_mia.json")


def test_valid_game(ms, ev):
    r = map_game(ms, ev)
    assert r.ok, r.reasons
    m = r.meta
    assert m.game_id == "KXNBAGAME-26DEC01ATLMIA"
    assert (m.home.code, m.away.code) == ("MIA", "ATL")
    assert m.primary_ticker == "KXNBAGAME-26DEC01ATLMIA-MIA"
    assert m.home.team_id == ms["details"]["home_team_id"]
    assert m.tick_pips == 100
    assert m.scheduled_start_ns == rfc3339_to_ns("2026-12-02T00:30:00Z") == 1796171400 * 10**9
    assert m.series == "KXNBAGAME" and m.exchange == "kalshi"
    assert all(c["pass"] for c in r.checks.values())
    assert set(m.mapping["rules_primary"]) == {"home", "away"}
    json.dumps(m.to_payload())


def test_parse_ticker():
    assert parse_event_ticker("KXNBAGAME-26DEC19PORCHA")["teams"] == "PORCHA"
    assert parse_event_ticker("KXNBAGAME-26XXX19PORCHA") is None


def test_swapped_team_ids(ms, ev):
    ms["details"]["home_team_id"], ms["details"]["away_team_id"] = ms["details"]["away_team_id"], ms["details"]["home_team_id"]
    r = map_game(ms, ev)
    assert not r.ok
    # ids are still the same set, so the failure is the code/ticker order check
    assert any(x.startswith("ticker_codes") for x in r.reasons)


def test_unrelated_team_id(ms, ev):
    ev["event"]["markets"][0]["custom_strike"]["basketball_team"] = "zzz"
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("team_ids") for x in r.reasons)


def test_three_markets(ms, ev):
    ev["event"]["markets"].append(copy.deepcopy(ev["event"]["markets"][0]))
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("two_markets") for x in r.reasons)


def test_missing_custom_strike(ms, ev):
    del ev["event"]["markets"][1]["custom_strike"]
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("team_ids") for x in r.reasons)


def test_ticker_code_mismatch(ms, ev):
    ev["event"]["markets"][0]["ticker"] = "KXNBAGAME-26DEC01ATLMIA-XXX"
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("ticker_codes") for x in r.reasons)


def test_wrong_league(ms, ev):
    ms["details"]["league"] = "WNBA"
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("league") for x in r.reasons)
    ms["details"]["league"] = "NBA"
    ms["details"]["season_type"] = "PRE"
    assert not map_game(ms, ev).ok


def test_date_mismatch(ms, ev):
    ms["start_date"] = "2026-12-05T00:30:00Z"
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("date") for x in r.reasons)


def test_event_ticker_mismatch(ms, ev):
    ms["details"]["main_game_event_ticker"] = "KXNBAGAME-26DEC01INDCLE"
    assert any(x.startswith("event_ticker") for x in map_game(ms, ev).reasons)


def test_rules_wrong_team(ms, ev):
    ev["event"]["markets"][0]["rules_primary"] = ev["event"]["markets"][1]["rules_primary"]
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("rules_primary") for x in r.reasons)


def test_tick_parsed_and_bad(ms, ev):
    ev["event"]["markets"][0]["price_ranges"] = [{"start": "0", "end": "1", "step": "0.0010"}]
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("tick") for x in r.reasons)


def test_already_settled(ms, ev):
    for m in ev["event"]["markets"]:
        m["status"] = "finalized"
    ev["event"]["markets"][0]["result"] = "yes"
    ev["event"]["markets"][1]["result"] = "no"
    r = map_game(ms, ev)
    assert not r.ok and any(x.startswith("not_settled") for x in r.reasons)
    assert map_game(ms, ev, allow_settled=True).ok


def test_multiple_reasons_collected(ms, ev):
    ms["details"]["league"] = "NCAAB"
    ms["start_date"] = "2027-01-01T00:00:00Z"
    r = map_game(ms, ev)
    assert len(r.reasons) >= 2
