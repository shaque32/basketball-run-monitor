"""Playwright (preinstalled Node package and Chromium) check of the tap page in test mode: score, clock and last play
are not in the page, and SYNC writes a record. Skipped when Node or Playwright is not available."""
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from runmon.web.mock_provider import MockProvider
from runmon.web.server import make_server

SCRIPT = Path(__file__).parent / "browser" / "tap_test_mode.js"


def _node_env():
    node = shutil.which("node")
    if not node:
        return None, None
    root = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip() if shutil.which("npm") else ""
    env = dict(os.environ)
    env["NODE_PATH"] = os.pathsep.join(x for x in (env.get("NODE_PATH", ""), root) if x)
    ok = subprocess.run([node, "-e", "require('playwright')"], env=env, capture_output=True).returncode == 0
    return (node, env) if ok else (None, None)


def test_tap_page_test_mode_hides_game_state_and_sync_logs():
    node, env = _node_env()
    if node is None:
        pytest.skip("node + playwright not available")
    prov = MockProvider(seed=7, prompt_mean_s=3600.0, live_start=400)
    srv = make_server(prov, "127.0.0.1", 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        st = prov.state(prov.games()[0]["game_id"])
        assert st["score"]["home"] + st["score"]["away"] > 0 and st["last_play"]       # there is something to leak
        r = subprocess.run([node, str(SCRIPT), base], env=env, capture_output=True, text=True, timeout=120)
        if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
            pytest.skip("playwright chromium not installed")
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        srv.shutdown()
        srv.server_close()
    assert out["test_default"] is True
    assert not out["before_has_scorebar"] and not out["test_has_scorebar"]
    lp = st["last_play"]["desc"]
    for key in ("before_text", "test_text", "after_sync_text"):
        txt = out[key]
        assert lp not in txt, key
        assert f"{st['home']['code']} {st['score']['home']}" not in txt and f"{st['score']['away']} {st['away']['code']}" not in txt
        assert not any(q in txt for q in ("Q1 ", "Q2 ", "Q3 ", "Q4 ")), key                       # no period/clock
    assert lp not in out["test_html"]
    assert "Sync logged" in out["after_sync_text"]
    assert len(prov.syncs) == 1 and prov.syncs[0]["mode"] == "test"
    assert prov.taps[0]["mode"] == "test" and prov.taps[0]["shown"] == [] and "score_home" not in prov.taps[0]["displayed"]
    assert out["chips"] == ["weak-side corner open", "no creator on floor", "better looks than the score", "other"]
    assert "Q" not in out["locked"].replace("Locked", "")
    assert out["practice_has_scorebar"] and str(st["home"]["code"]) in out["practice_score"]
    assert prov.taps and len(prov.sessions) == 2
