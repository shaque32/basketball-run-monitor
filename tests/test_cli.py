"""CLI smoke tests, scorecard assembly, and a scan of generated outputs for secret-looking strings."""
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from runmon import cli, demo, report
from runmon.core import read_log

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GID = demo.GAME_ID


@pytest.fixture(scope="module")
def demo_out(tmp_path_factory):
    d = tmp_path_factory.mktemp("clidemo")
    assert cli.main(["demo", "--no-tests", "--out", str(d)]) == 0
    return d


def test_demo_command_writes_outputs(demo_out):
    for f in ("demo_report.json", f"logs/{GID}.jsonl", "replay/decisions.jsonl", "replay/outcomes.jsonl", "replay/ledger.jsonl",
              "replay/summary.json"):
        assert (demo_out / f).exists(), f


def test_replay_command_writes_four_files(demo_out, tmp_path, capsys):
    out = tmp_path / "rp"
    rc = cli.main(["replay", "--log", str(demo_out / "logs" / f"{GID}.jsonl"), "--out", str(out)])
    assert rc == 0
    assert sorted(os.listdir(out)) == ["decisions.jsonl", "ledger.jsonl", "outcomes.jsonl", "summary.json"]
    text = capsys.readouterr().out
    assert "decisions" in text and "UNFITTED" in text or "FITTED" in text
    s = json.load(open(out / "summary.json"))
    assert s["game_id"] == GID and len(s["policies"]) == 4
    n_dec = sum(1 for _ in open(out / "decisions.jsonl"))
    assert n_dec == sum(1 for _ in open(out / "outcomes.jsonl")) > 100


def test_evaluate_writes_scorecard(tmp_path, capsys):
    sc = tmp_path / "SCORECARD.md"
    assert cli.main(["evaluate", "--scorecard", str(sc)]) == 0
    md = sc.read_text()
    assert "| Claim |" in md and "Net paper profitability" in md and "recording, 0 games evaluated" in md
    assert "001a_sealed.json" in capsys.readouterr().out


def test_evaluate_help_explains_sealed_stages(capsys):
    with pytest.raises(SystemExit):
        cli.main(["evaluate", "--help"])
    h = capsys.readouterr().out
    assert "sealed-a" in h and "sealed-s" in h and "new experiment id" in h.lower() and "--rerun-dev" in h


def test_lag_without_logs(tmp_path, capsys):
    assert cli.main(["lag", "--dir", str(tmp_path)]) == 1


def test_serve_command_answers_api(demo_out):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    p = subprocess.Popen([sys.executable, "-m", "runmon", "serve", "--demo", "--demo-dir", str(demo_out), "--port", str(port)],
                         cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        games = None
        for _ in range(100):
            try:
                games = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/games", timeout=2).read())
                break
            except OSError:
                time.sleep(0.2)
        assert games and games[0]["game_id"] == GID
        st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state?game_id={GID}&upto_n=500", timeout=5).read())
        assert st["cursor_n"] == 500
        for page in ("/tap", "/dashboard", "/timeline"):
            assert urllib.request.urlopen(f"http://127.0.0.1:{port}{page}", timeout=5).status == 200
    finally:
        p.terminate()
        p.wait(timeout=10)


def test_generated_outputs_contain_no_secrets(demo_out, tmp_path):
    pat = re.compile(r"KEY|SECRET|PRIVATE|Authorization", re.I)
    cli.main(["replay", "--log", str(demo_out / "logs" / f"{GID}.jsonl"), "--out", str(tmp_path / "rp")])
    sc = tmp_path / "S.md"
    cli.main(["evaluate", "--scorecard", str(sc)])
    files = [os.path.join(dp, f) for dp, _, fs in os.walk(demo_out) for f in fs] + \
            [os.path.join(dp, f) for dp, _, fs in os.walk(tmp_path / "rp") for f in fs] + [str(sc)]
    assert len(files) >= 8
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for i, line in enumerate(fh):
                assert not pat.search(line), f"{f}:{i + 1}: {pat.search(line).group(0)}"


# ----------------------------------------------------------------------------------------- report
def test_scorecard_from_results(tmp_path):
    rd = tmp_path / "res"
    rd.mkdir()
    (rd / "001a_sealed.json").write_text(json.dumps({
        "verdict": {"verdict": "unsupported", "reasons": []}, "sealed_games": 107, "sealed_days": 16,
        "relative_improvement": -0.001, "practically_relevant": False, "future_unknown_key": 1,
        "primary": {"benchmark": "FC", "challenger": "FD", "improvement_point": -5e-5, "improvement_lo975": -1e-4,
                    "improvement_hi975": 2e-5}}))
    (rd / "001s_sealed.json").write_text(json.dumps({
        "challenger": "VD", "benchmark": "never_trade", "verdict": {"verdict": "inconclusive", "reasons": []},
        "summary": {"VD": {"net_per_game": 0.42, "games": 90, "days": 14, "attempts": 51.0, "fills": 30.0, "delayed_exits": 3.0,
                           "forced_settlement": 2.0, "exit_unresolved": 4.0, "entry_unresolved": 1.0}},
        "primary_vs_zero": {"lo975": -0.1, "hi975": 0.9},
        "price_prediction": {"verdict": {"verdict": "unsupported", "reasons": []},
                             "VB_vs_VD": {"improvement": 0.5, "relative": 0.01, "lo975": -1.0, "hi975": 2.0, "n_games": 90, "n_days": 14}}}))
    md, rows = report.build_scorecard(str(rd), str(tmp_path / "nolive"))
    assert [r["claim"].split()[0] for r in rows] == ["Viewer", "Automatic", "Incremental", "Net", "Forward"]
    by = {r["claim"].split()[0]: r for r in rows}
    assert by["Viewer"]["verdict"] == "inconclusive" and by["Viewer"]["calls"] == 0
    assert by["Automatic"]["verdict"] == "unsupported" and by["Automatic"]["games"] == 107 and by["Automatic"]["days"] == 16
    assert by["Incremental"]["verdict"] == "unsupported" and by["Incremental"]["games"] == 90
    n = by["Net"]
    assert (n["verdict"], n["attempts"], n["fills"], n["missed_exits"], n["unresolved"], n["games"], n["days"]) == (
        "inconclusive", 51, 30, 9, 5, 90, 14)
    assert "SCENARIO" in n["tier"] and n["benchmark"] == "never_trade"
    assert by["Forward"]["verdict"] == "recording, 0 games evaluated"
    assert md.count("\n") >= 7


def test_regenerating_the_scorecard_keeps_hand_written_sections(tmp_path):
    live = str(tmp_path / "nolive")
    p = tmp_path / "S.md"
    report.write_scorecard(str(p), live_dir=live)
    first = p.read_text()
    assert "## Experiment 006" not in first and "never traded" in first and "includes zero" in first
    extra = ("\n## Experiment 006: x\n\n| a |\n|---|\n| 1 |\n\n### detail\n\ntext\n\n## Experiment 010: later\n\nb\n\n"
             "## Post-review notes (2026-12-31)\n\n1. c\n")
    p.write_text(first + extra)
    for _ in range(2):                                   # stable when repeated
        report.write_scorecard(str(p), live_dir=live)
        assert p.read_text() == first + extra
    # an old copy of a generated section is replaced, not kept twice
    p.write_text(p.read_text().replace("## Experiment 003: the owner's live read", "## Experiment 003: older wording"))
    report.write_scorecard(str(p), live_dir=live)
    assert p.read_text() == first + extra


def test_repository_scorecard_survives_regeneration(tmp_path):
    src = open("docs/SCORECARD.md", encoding="utf-8").read()
    p = tmp_path / "S.md"
    p.write_text(src)
    report.write_scorecard(str(p), live_dir=str(tmp_path / "nolive"))
    out = p.read_text()
    keep = [t.strip() for k, t in report._sections(src) if k not in report.OWNED]
    assert len(keep) >= 3 and all(t in out for t in keep)


def test_scorecard_tolerates_missing_and_garbage(tmp_path):
    rd = tmp_path / "res"
    rd.mkdir()
    (rd / "001a_sealed.json").write_text("{not json")
    (rd / "001s_sealed.json").write_text(json.dumps({"verdict": "inconclusive"}))
    md, rows = report.build_scorecard(str(rd), str(tmp_path / "x"))
    by = {r["claim"].split()[0]: r for r in rows}
    assert by["Automatic"]["verdict"] == "not yet run" and by["Incremental"]["verdict"] == "not yet run"
    assert by["Net"]["verdict"] == "inconclusive"
    md2, rows2 = report.build_scorecard(str(tmp_path / "missing"), str(tmp_path / "x"))
    assert [r["verdict"] for r in rows2][1:4] == ["not yet run"] * 3


def test_scorecard_counts_live_taps_and_outcomes(tmp_path):
    live = tmp_path / "live"
    (live / "logs").mkdir(parents=True)
    (live / "outcomes").mkdir()
    rows = [("session", {"session_id": "s", "action": "start"}), ("prompt", {"prompt_id": "s-p0", "session_id": "s"}),
            ("tap", {"tap_id": "t1", "direction": "home"}), ("tap", {"tap_id": "t2", "direction": "skipped"}),
            ("session", {"session_id": "s", "action": "end"})]
    with open(live / "logs" / "g.jsonl", "w") as f:
        for i, (s, p) in enumerate(rows):
            f.write(json.dumps({"n": i, "stream": s, "recv_ns": i, "origin": "live", "payload": p}, separators=(",", ":")) + "\n")
        f.write(json.dumps({"n": 9, "stream": "tap", "recv_ns": 9, "origin": "synthetic", "payload": {"direction": "home"}},
                           separators=(",", ":")) + "\n")
    with open(live / "outcomes" / "g.jsonl", "w") as f:
        f.write(json.dumps({"origin": "live", "policy_id": "VD", "attempt": {"state": "flat", "qty_bought": 1000}}) + "\n")
        f.write(json.dumps({"origin": "live", "policy_id": "VP", "attempt": {"state": "flat", "qty_bought": 1000}}) + "\n")
    md, r = report.build_scorecard(str(tmp_path / "res"), str(live))
    assert (r[0]["calls"], r[0]["games"]) == (1, 1) and "1 sessions" in r[0]["result"] and "1 prompts" in r[0]["result"]
    assert r[0]["verdict"] == "inconclusive"
    assert (r[4]["games"], r[4]["attempts"], r[4]["fills"]) == (1, 1, 1) and r[4]["verdict"] == "inconclusive"
