"""LOG acceptance checks (runmon/core.py)."""
import json

import pytest

from runmon.core import (EventLog, LogError, Record, count_to_centi, dollars_to_pips, read_log, renumber,
                         shift_stream)

from helpers import T0, build_records


def _write(path, n=5):
    with EventLog(path, origin="fixture") as lg:
        for i in range(n):
            lg.append("heartbeat", {"i": i}, recv_ns=T0 + i * 1000)
    return path


def test_append_builds_hash_chain_and_read_log_verifies(log_path):
    _write(log_path, 6)
    recs = read_log(log_path)
    assert [r.n for r in recs] == list(range(6))
    assert recs[0].prev == ""
    assert all(r.prev != "" for r in recs[1:])
    assert all(r.origin == "fixture" for r in recs)
    assert len({r.prev for r in recs}) == 6


def test_tampering_with_middle_line_is_detected(log_path):
    _write(log_path, 6)
    with open(log_path) as f:
        lines = f.read().splitlines()
    d = json.loads(lines[2])
    d["payload"]["i"] = 999
    lines[2] = json.dumps(d, sort_keys=True, separators=(",", ":"))
    with open(log_path, "w") as f:
        f.write("\n".join(lines) + "\n")
    with pytest.raises(LogError, match="hash chain"):
        read_log(log_path)
    assert len(read_log(log_path, verify=False)) == 6   # still readable when not verifying


def test_deleting_a_middle_line_is_detected(log_path):
    _write(log_path, 5)
    with open(log_path) as f:
        lines = f.read().splitlines()
    del lines[2]
    with open(log_path, "w") as f:
        f.write("\n".join(lines) + "\n")
    with pytest.raises(LogError):
        read_log(log_path)


def test_recv_ns_going_backwards_is_refused_on_append(log_path):
    with EventLog(log_path, origin="fixture") as lg:
        lg.append("heartbeat", {}, recv_ns=T0 + 10)
        with pytest.raises(LogError, match="backwards"):
            lg.append("heartbeat", {}, recv_ns=T0 + 9)
        lg.append("heartbeat", {}, recv_ns=T0 + 10)   # equal is allowed
    assert len(read_log(log_path)) == 2   # the refused record was not written


def test_read_log_rejects_non_monotone_recv_even_with_valid_chain(log_path):
    recs = [Record(0, "heartbeat", T0 + 5, {}, origin="fixture"), Record(0, "heartbeat", T0 + 1, {}, origin="fixture")]
    recs = renumber(recs)   # valid index and chain, but time goes backwards
    with open(log_path, "w") as f:
        for r in recs:
            f.write(r.to_json() + "\n")
    with pytest.raises(LogError, match="monotone"):
        read_log(log_path)


def test_read_log_rejects_bad_index(log_path):
    _write(log_path, 3)
    with open(log_path) as f:
        lines = f.read().splitlines()
    d = json.loads(lines[1])
    d["n"] = 7
    lines[1] = json.dumps(d, sort_keys=True, separators=(",", ":"))
    with open(log_path, "w") as f:
        f.write("\n".join(lines) + "\n")
    with pytest.raises(LogError, match="index"):
        read_log(log_path)


def test_unknown_stream_and_origin_refused(log_path):
    with pytest.raises(LogError):
        EventLog(log_path, origin="bogus")
    with EventLog(log_path, origin="fixture") as lg:
        with pytest.raises(LogError):
            lg.append("nonsense", {}, recv_ns=T0)


def test_same_src_id_gets_rev_0_1_2_and_distinct_ids_independent(log_path):
    with EventLog(log_path, origin="fixture") as lg:
        a = [lg.append("pbp", {"x": i}, recv_ns=T0 + i, src_id="play-1") for i in range(3)]
        b = lg.append("pbp", {"x": 0}, recv_ns=T0 + 10, src_id="play-2")
        c = lg.append("trade", {"x": 0}, recv_ns=T0 + 11, src_id="play-1")   # other stream: own counter
    assert [r.rev for r in a] == [0, 1, 2]
    assert b.rev == 0 and c.rev == 0


def test_reopening_continues_n_prev_and_rev(log_path):
    with EventLog(log_path, origin="fixture") as lg:
        lg.append("pbp", {}, recv_ns=T0 + 1, src_id="p1")
        lg.append("pbp", {}, recv_ns=T0 + 2, src_id="p1")
    with EventLog(log_path, origin="fixture") as lg:
        r = lg.append("pbp", {}, recv_ns=T0 + 3, src_id="p1")
        assert r.n == 2 and r.rev == 2
        with pytest.raises(LogError):          # last recv_ns is remembered across reopen
            lg.append("pbp", {}, recv_ns=T0 + 1)
        lg.append("heartbeat", {}, recv_ns=T0 + 4)
    recs = read_log(log_path)                  # chain intact across the reopen
    assert [x.n for x in recs] == [0, 1, 2, 3]
    assert [x.rev for x in recs[:3]] == [0, 1, 2]


def test_shift_stream_refuses_negative_delay():
    recs = build_records([("pbp", T0, {}), ("book", T0 + 5, {})])
    with pytest.raises(LogError):
        shift_stream(recs, ("pbp",), -1)


def test_shift_stream_delays_and_resorts_stably():
    recs = build_records([("pbp", T0 + 1, {"k": "a"}), ("book", T0 + 2, {"k": "b"}), ("pbp", T0 + 3, {"k": "c"}),
                          ("book", T0 + 3, {"k": "d"})])
    out = shift_stream(recs, ("pbp",), 10)
    assert [r.payload["k"] for r in out] == ["b", "d", "a", "c"]
    assert [r.recv_ns for r in out] == [T0 + 2, T0 + 3, T0 + 11, T0 + 13]
    assert [r.n for r in out] == [0, 1, 2, 3]
    # chain is rebuilt and recv is monotone, so the shifted list is a valid log
    prev = ""
    for r in out:
        assert r.prev == prev
        from runmon.core import line_hash
        prev = line_hash(r.to_json())
    # zero delay is the identity on order
    assert [r.payload["k"] for r in shift_stream(recs, ("pbp",), 0)] == ["a", "b", "c", "d"]


def test_dollars_to_pips_exact():
    assert dollars_to_pips("0.4200") == 4200
    assert dollars_to_pips("1.0000") == 10_000
    assert dollars_to_pips("0.0001") == 1
    assert dollars_to_pips(0.42) == 4200
    assert dollars_to_pips("0.055") == 550


def test_dollars_to_pips_rejects_too_fine():
    with pytest.raises(ValueError):
        dollars_to_pips("0.00005")
    with pytest.raises(ValueError):
        dollars_to_pips("0.42001")


def test_count_to_centi_exact_and_rejects_too_fine():
    assert count_to_centi("1.00") == 100
    assert count_to_centi("12.34") == 1234
    assert count_to_centi(3) == 300
    assert count_to_centi("0.01") == 1
    with pytest.raises(ValueError):
        count_to_centi("0.001")
    with pytest.raises(ValueError):
        count_to_centi("1.005")
