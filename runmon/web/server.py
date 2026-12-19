"""Local web server: static pages plus a thin JSON layer over a provider object.

The server only translates HTTP to provider calls and validates inputs. The provider stamps every
receipt time; nothing a browser sends is ever used to backdate a record.

Provider methods: games(), state(game_id, upto_n, reveal), timeline(...), decision(game_id, decision_id, upto_n,
reveal), session(body) (actions start / end / sync; a session has a mode, "test" by default, which hides score,
clock, plays and decisions), prompt(session_id), tap(body), tag(body).  A provider raises LookupError for "not found"
(HTTP 404) and ValueError for bad input (HTTP 400).

Binds to 127.0.0.1 by default. To open the tap screen from a phone on the same Wi-Fi run with
``--host 0.0.0.0`` (anyone on that network can then reach it; there is no authentication) and open
``http://<this-computer-ip>:8765/tap``.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

STATIC_DIR = Path(__file__).resolve().parent / "static"
PAGES = {"/": "index.html", "/index.html": "index.html", "/tap": "tap.html", "/dashboard": "dashboard.html",
         "/timeline": "timeline.html"}
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon"}
DIRECTIONS = ("home", "away", "none", "skipped")
KINDS = ("spontaneous", "prompted")
MAX_BODY = 64 * 1024


class BadRequest(Exception):
    pass


def _str(body, key, required=True, maxlen=200):
    v = body.get(key)
    if v is None or v == "":
        if required:
            raise BadRequest(f"{key} is required")
        return None
    if not isinstance(v, str) or len(v) > maxlen:
        raise BadRequest(f"{key} must be a string of at most {maxlen} characters")
    return v


def _bool(body, key):
    v = body.get(key, False)
    if not isinstance(v, bool):
        raise BadRequest(f"{key} must be true or false")
    return v


MODES = ("test", "practice")


def validate_session(body: dict) -> dict:
    action = body.get("action")
    if action == "start":
        mode = body.get("mode", "test")
        if mode not in MODES:
            raise BadRequest("mode must be 'test' or 'practice'")
        return {"action": "start", "game_id": _str(body, "game_id"), "viewer": _str(body, "viewer", False, 80) or "",
                "blinded": _bool(body, "blinded"), "market_visible_elsewhere": _bool(body, "market_visible_elsewhere"),
                "mode": mode}
    if action == "end":
        return {"action": "end", "session_id": _str(body, "session_id")}
    if action == "sync":
        # The viewer saw the first made basket of a quarter on his screen. Only the server's receipt time is used.
        return {"action": "sync", "session_id": _str(body, "session_id")}
    raise BadRequest("action must be 'start', 'end' or 'sync'")


def validate_tap(body: dict) -> dict:
    direction, kind = body.get("direction"), body.get("kind")
    if direction not in DIRECTIONS:
        raise BadRequest("direction must be one of " + "/".join(DIRECTIONS))
    if kind not in KINDS:
        raise BadRequest("kind must be spontaneous or prompted")
    displayed = body.get("displayed", {})
    if not isinstance(displayed, dict):
        raise BadRequest("displayed must be an object")
    if len(json.dumps(displayed)) > 8000:
        raise BadRequest("displayed too large")
    # client_ts_ms is kept for reference only; the provider stamps the receipt time.
    return {"game_id": _str(body, "game_id"), "session_id": _str(body, "session_id"), "direction": direction,
            "kind": kind, "prompt_id": _str(body, "prompt_id", False), "displayed": displayed}


def validate_tag(body: dict) -> dict:
    conf = body.get("confidence")
    if conf is not None and (isinstance(conf, bool) or not isinstance(conf, int) or not 1 <= conf <= 5):
        raise BadRequest("confidence must be an integer 1..5 or null")
    reasons = body.get("reasons", [])
    if not isinstance(reasons, list) or len(reasons) > 20 or not all(isinstance(r, str) and len(r) <= 80 for r in reasons):
        raise BadRequest("reasons must be a list of up to 20 short strings")
    note = body.get("note", "")
    if note is None:
        note = ""
    if not isinstance(note, str) or len(note) > 2000:
        raise BadRequest("note must be a string of at most 2000 characters")
    return {"game_id": _str(body, "game_id"), "tap_id": _str(body, "tap_id"), "confidence": conf,
            "reasons": reasons, "note": note}


def _upto(q) -> int | None:
    v = q.get("upto_n")
    if v is None or v == "":
        return None
    if not re.fullmatch(r"\d{1,9}", v):
        raise BadRequest("upto_n must be a non-negative integer")
    return int(v)


def _reveal(q) -> bool:
    v = (q.get("reveal") or "").lower()
    if v in ("", "0", "false"):
        return False
    if v in ("1", "true"):
        return True
    raise BadRequest("reveal must be true or false")


def make_server(provider, host: str = "127.0.0.1", port: int = 8765, quiet: bool = True) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "runmon-web"

        def log_message(self, fmt, *args):
            if not quiet:
                super().log_message(fmt, *args)

        # -- helpers
        def _send(self, code, payload, ctype="application/json; charset=utf-8"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _err(self, code, msg):
            self._send(code, {"error": msg})

        def _game(self, q):
            gid = (q.get("game_id") or "")
            if not gid:
                raise BadRequest("game_id is required")
            if gid not in {g["game_id"] for g in provider.games()}:
                raise LookupError(f"unknown game_id {gid!r}")
            return gid

        def _dispatch(self, fn):
            try:
                self._send(200, fn())
            except BadRequest as e:
                self._err(400, str(e))
            except ValueError as e:
                self._err(400, str(e))
            except LookupError as e:
                self._err(404, str(e.args[0] if e.args else "not found"))
            except Exception as e:  # noqa: BLE001 - keep serving
                self._err(500, f"{type(e).__name__}: {e}")

        # -- GET
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path
            if path in PAGES:
                return self._static(PAGES[path])
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/health":
                def h():
                    fn = getattr(provider, "health", None)
                    return fn() if fn else {"recorder_alive": None, "loop_ended": False, "last_poll_s": None,
                                            "games_recording": [], "note": "this provider has no recorder"}
                return self._dispatch(h)
            if path == "/api/games":
                return self._dispatch(provider.games)
            if path == "/api/state":
                return self._dispatch(lambda: provider.state(self._game(q), _upto(q), _reveal(q)))
            if path == "/api/timeline":
                return self._dispatch(lambda: provider.timeline(self._game(q), _upto(q), _reveal(q)))
            if path == "/api/decision":
                def f():
                    gid = self._game(q)
                    did = q.get("decision_id")
                    if not did:
                        raise BadRequest("decision_id is required")
                    return provider.decision(gid, did, _upto(q), _reveal(q))
                return self._dispatch(f)
            if path == "/api/prompt":
                def g():
                    sid = q.get("session_id")
                    if not sid:
                        raise BadRequest("session_id is required")
                    return provider.prompt(sid)
                return self._dispatch(g)
            self._err(404, "not found")

        def _static(self, rel):
            p = (STATIC_DIR / rel).resolve()
            try:
                p.relative_to(STATIC_DIR)
            except ValueError:
                return self._err(404, "not found")
            if not p.is_file():
                return self._err(404, "not found")
            self._send(200, p.read_bytes(), CONTENT_TYPES.get(p.suffix, "application/octet-stream"))

        # -- POST
        def do_POST(self):
            path = urlparse(self.path).path
            handlers = {"/api/session": (validate_session, provider.session), "/api/tap": (validate_tap, provider.tap),
                        "/api/tag": (validate_tag, provider.tag)}
            if path not in handlers:
                return self._err(404, "not found")
            validate, call = handlers[path]

            def f():
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    raise BadRequest("bad Content-Length")
                if n <= 0 or n > MAX_BODY:
                    raise BadRequest("body missing or too large")
                try:
                    body = json.loads(self.rfile.read(n))
                except (ValueError, UnicodeDecodeError):
                    raise BadRequest("body must be JSON")
                if not isinstance(body, dict):
                    raise BadRequest("body must be a JSON object")
                clean = validate(body)
                if path in ("/api/tap", "/api/tag"):
                    self._game(clean)
                return call(clean)
            self._dispatch(f)

    return ThreadingHTTPServer((host, port), Handler)


def serve(provider, host: str = "127.0.0.1", port: int = 8765) -> None:
    srv = make_server(provider, host, port, quiet=False)
    print(f"runmon web UI on http://{host}:{srv.server_address[1]}/   (Ctrl-C to stop)")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("WARNING: listening beyond this computer, with no authentication. Use only on a network you trust.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="runmon local web UI (default: synthetic mock provider)")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to reach it from a phone on the same Wi-Fi")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--prompt-mean-s", type=float, default=90.0)
    a = ap.parse_args(argv)
    from .mock_provider import MockProvider
    print("Using the SYNTHETIC mock provider: software test only.")
    serve(MockProvider(seed=a.seed, prompt_mean_s=a.prompt_mean_s), a.host, a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
