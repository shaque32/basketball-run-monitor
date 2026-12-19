"""`record` shuts down cleanly (loop and web server) on SIGTERM, SIGINT and the hours limit; /api/health shape.
No network: the subprocess uses tests/offline_client.py through RUNMON_TEST_CLIENT."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from runmon import cli
from runmon.live import LiveRunner
from runmon.web.providers import LiveProvider
from runmon.web.server import make_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _spawn(tmp_path, *extra):
    port = _port()
    env = dict(os.environ, RUNMON_TEST_CLIENT="offline_client:Client", PYTHONPATH=os.pathsep.join([ROOT, HERE]))
    p = subprocess.Popen([sys.executable, "-m", "runmon", "record", "--out", str(tmp_path / "live"), "--serve",
                          "--port", str(port), *extra], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return p, port


def _get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
        return json.loads(r.read())


def _wait_up(p, port):
    for _ in range(100):
        if p.poll() is not None:
            raise AssertionError("exited early: " + p.stdout.read().decode())
        try:
            return _get(port, "/api/health")
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    raise AssertionError("server never came up")


def _port_closed(port):
    s = socket.socket()
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", port)) != 0
    finally:
        s.close()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_stops_loop_and_server(tmp_path, sig):
    p, port = _spawn(tmp_path, "--hours", "0")
    try:
        h = _wait_up(p, port)
        assert h["recorder_alive"] is True and h["loop_ended"] is False
        t0 = time.time()
        p.send_signal(sig)
        assert p.wait(timeout=12) == 0
        assert time.time() - t0 < 10
        assert _port_closed(port)
    finally:
        if p.poll() is None:
            p.kill()


def test_hours_limit_ends_process(tmp_path):
    p, port = _spawn(tmp_path, "--hours", "0.0006")  # about 2 seconds
    try:
        _wait_up(p, port)
        assert p.wait(timeout=15) == 0
        assert _port_closed(port)
    finally:
        if p.poll() is None:
            p.kill()


def test_hours_zero_parses_and_keeps_looping(tmp_path):
    a = cli.build_parser().parse_args(["record", "--hours", "0"])
    assert a.hours == 0
    assert cli.build_parser().parse_args(["record"]).hours == 6.0
    p, port = _spawn(tmp_path, "--hours", "0")
    try:
        _wait_up(p, port)
        time.sleep(3)
        assert p.poll() is None
        h = _get(port, "/api/health")
        assert h["loop_ended"] is False and h["last_poll_s"] is not None  # discovery ran
        p.terminate()
        assert p.wait(timeout=12) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_health_shape_and_ended_state(tmp_path):
    from offline_client import Client

    runner = LiveRunner(str(tmp_path / "live"), cli._factory(), client=Client())
    srv = make_server(LiveProvider(runner), "127.0.0.1", 0)
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        h = _get(port, "/api/health")
        for k in ("recorder_alive", "loop_ended", "end_reason", "last_poll_s", "last_poll_age_s", "games_recording"):
            assert k in h
        assert h["recorder_alive"] is True and h["games_recording"] == []
        runner.run(hours=None, once=True)
        h = _get(port, "/api/health")
        assert h["loop_ended"] is True and h["recorder_alive"] is False and h["last_poll_s"] is not None
        banner = open(os.path.join(ROOT, "runmon", "web", "static", "common.js"), encoding="utf-8").read()
        assert "RECORDER STOPPED" in banner and "/api/health" in banner
    finally:
        srv.shutdown()
        srv.server_close()


def test_stop_wakes_idle_loop_quickly(tmp_path):
    from offline_client import Client
    import threading

    runner = LiveRunner(str(tmp_path / "live"), cli._factory(), client=Client())
    t = threading.Thread(target=runner.run, kwargs={"hours": None})
    t.start()
    time.sleep(0.5)
    runner.stop()
    t.join(timeout=3)
    assert not t.is_alive() and runner.ended and runner.end_reason == "stopped"
