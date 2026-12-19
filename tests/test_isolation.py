"""ISOLATION acceptance checks: outcomes never reach features/policies, and nothing in runmon can place an order."""
import ast
import os
import re

import pytest

import runmon
from runmon.adapters.kalshi_rest import (ALLOWED_PREFIXES, FORBIDDEN_FRAGMENTS, KalshiRest, ReadOnlyViolation)

PKG = os.path.dirname(os.path.abspath(runmon.__file__))
ROOT = os.path.dirname(PKG)
FEATURE_SIDE = ["state.py", "decision.py", os.path.join("models", "forecast.py"), os.path.join("models", "value.py")]


def py_files(exclude_dirs=()):
    for d, dirs, files in os.walk(PKG):
        dirs[:] = [x for x in dirs if x != "__pycache__" and os.path.relpath(os.path.join(d, x), PKG) not in exclude_dirs]
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(d, f)


def module_name(path):
    rel = os.path.relpath(path, ROOT)[:-3].replace(os.sep, ".")
    return rel[: -len(".__init__")] if rel.endswith(".__init__") else rel


def imported_modules(path):
    """Absolute dotted names of everything imported anywhere in the file (including inside functions)."""
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    me = module_name(path)
    pkg = me if path.endswith("__init__.py") else me.rsplit(".", 1)[0]
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".")
                base = base[: len(base) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            out.add(mod)
            for a in node.names:                       # `from runmon import outcomes`, `from . import outcomes`
                out.add(mod + "." + a.name)
    return out


def path_of(mod):
    p = os.path.join(ROOT, *mod.split("."))
    if os.path.isdir(p):
        return os.path.join(p, "__init__.py")
    return p + ".py"


@pytest.mark.parametrize("rel", FEATURE_SIDE)
def test_feature_side_modules_do_not_import_outcomes(rel):
    path = os.path.join(PKG, rel)
    mods = imported_modules(path)
    assert not any(m == "runmon.outcomes" or m.startswith("runmon.outcomes.") for m in mods), mods
    assert not any(m.split(".")[-1] == "outcomes" for m in mods), mods
    src = open(path, encoding="utf-8").read()
    assert "importlib" not in src and "__import__" not in src


def test_outcomes_is_not_reachable_transitively_from_state_or_policy():
    seen, todo = set(), [os.path.join(PKG, r) for r in FEATURE_SIDE]
    while todo:
        p = todo.pop()
        if p in seen or not os.path.exists(p):
            continue
        seen.add(p)
        for m in imported_modules(p):
            if m.startswith("runmon"):
                assert m != "runmon.outcomes" and not m.startswith("runmon.outcomes."), f"{p} reaches {m}"
                assert m not in ("runmon.replay",), f"{p} reaches {m}"
                todo.append(path_of(m))


def test_only_replay_side_modules_import_outcomes():
    importers = {os.path.relpath(p, PKG) for p in py_files()
                 if any(m == "runmon.outcomes" for m in imported_modules(p))}
    assert not (importers & set(FEATURE_SIDE))


# ------------------------------------------------------------------ no order-placing capability
HTTP_WRITE_VERBS = {"POST", "PUT", "PATCH", "DELETE"}
CLIENT_WORDS = ("requests", "httpx", "session", "client", "http", "conn", "urllib3", "aiohttp")
WRITE_METHODS = {"post", "put", "patch", "delete"}


def _chain(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return list(reversed(parts))


def http_write_findings(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src, path)
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            chain = _chain(node.func)
            # method="POST" / method='PUT' ...
            for kw in node.keywords:
                if kw.arg == "method" and not (isinstance(kw.value, ast.Constant) and kw.value.value == "GET"):
                    bad.append((node.lineno, "non-GET method= keyword"))
                if kw.arg in ("data", "json") and chain and chain[-1] in ("Request", "urlopen", "request"):
                    bad.append((node.lineno, "request body (implies POST)"))
            # requests.post(...), client.put(...), session.delete(...)
            if chain and chain[-1] in WRITE_METHODS and any(any(w in c.lower() for w in CLIENT_WORDS) for c in chain[:-1]):
                bad.append((node.lineno, ".".join(chain)))
            # conn.request("POST", ...), add_header / set_method
            if chain and chain[-1] in ("request", "putrequest", "set_method", "get_method") and node.args:
                a0 = node.args[0]
                if isinstance(a0, ast.Constant) and isinstance(a0.value, str) and a0.value.upper() in HTTP_WRITE_VERBS:
                    bad.append((node.lineno, "verb literal passed to request"))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.upper() in HTTP_WRITE_VERBS \
                and node.value == node.value.upper():
            bad.append((node.lineno, f"HTTP verb literal {node.value!r}"))
    return bad


def test_no_http_write_verbs_outside_the_local_web_server():
    offenders = {}
    for p in py_files(exclude_dirs={"web"}):
        f = http_write_findings(p)
        if f:
            offenders[os.path.relpath(p, ROOT)] = f
    assert offenders == {}


def test_http_scanner_would_catch_a_violation(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("import urllib.request, requests\n"
                   "r = urllib.request.Request('https://x', data=b'1', method='POST')\n"
                   "requests.post('https://x')\n"
                   "self.client.delete('/x')\n")
    kinds = [k for _, k in http_write_findings(str(bad))]
    assert len(kinds) >= 4
    ok = tmp_path / "ok.py"
    ok.write_text("import urllib.request\nr = urllib.request.Request('https://x', method='GET')\nq.put(1)\n")
    assert http_write_findings(str(ok)) == []


def _forbidden_constant_span():
    path = os.path.join(PKG, "adapters", "kalshi_rest.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "FORBIDDEN_FRAGMENTS" for t in node.targets):
            return path, range(node.lineno, node.end_lineno + 1)
    raise AssertionError("FORBIDDEN_FRAGMENTS constant not found")


def test_no_portfolio_or_orders_paths_outside_the_forbidden_list_constant():
    allowed_path, allowed_lines = _forbidden_constant_span()
    pat = re.compile(r"/portfolio|/orders")
    hits = []
    for p in py_files():                       # everything, including runmon/web
        for i, line in enumerate(open(p, encoding="utf-8"), 1):
            if pat.search(line) and not (p == allowed_path and i in allowed_lines):
                hits.append((os.path.relpath(p, ROOT), i, line.strip()))
    assert hits == []


def test_no_order_placing_function_names():
    pat = re.compile(r"(place|create|submit|send|cancel|amend|batch)_?(order|trade)s?\b", re.I)
    hits = []
    for p in py_files():
        tree = ast.parse(open(p, encoding="utf-8").read())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(node.name)
            elif isinstance(node, ast.Attribute):
                names.append(node.attr)
            for n in names:
                if pat.search(n):
                    hits.append((os.path.relpath(p, ROOT), node.lineno, n))
    assert hits == []


def test_paper_broker_has_no_network_imports():
    for rel in ("execution.py", "book.py", "fees.py", "decision.py", "state.py", "replay.py", "possession.py"):
        mods = imported_modules(os.path.join(PKG, rel))
        assert not {m for m in mods if m.split(".")[0] in ("urllib", "requests", "http", "socket", "websockets",
                                                          "aiohttp", "httpx", "ssl")}, rel


# ------------------------------------------------------------------ the REST allow list
@pytest.mark.parametrize("path", ["/portfolio/orders", "/portfolio/balance", "/portfolio", "/orders", "/markets/X/orders",
                                  "/historical/orders", "/order_groups", "/api_keys", "/account/limits",
                                  "/communications/rfqs", "/fcm/orders", "/admin", "/trade", "/marketsX", "",
                                  "markets/X/orderbook", "/exchange/announcements/../portfolio"])
def test_check_path_refuses_trading_and_unlisted_paths(path):
    with pytest.raises(ReadOnlyViolation):
        KalshiRest.check_path(path)


@pytest.mark.parametrize("path", ["/markets/X/orderbook", "/markets", "/markets?limit=5", "/markets/KXNBAGAME-1",
                                  "/series/KXNBAGAME", "/events/E1", "/historical/trades", "/exchange/status",
                                  "/live_data/milestone/M1", "/milestones/M1"])
def test_check_path_accepts_market_data_paths(path):
    KalshiRest.check_path(path)


def test_get_refuses_before_any_network_activity():
    c = KalshiRest(per_second=1000.0)
    with pytest.raises(ReadOnlyViolation):
        c.get("/portfolio/orders")
    assert c.n_requests == 0                       # refused before the request counter / network


def test_client_exposes_no_write_surface():
    names = {n for n in dir(KalshiRest) if not n.startswith("_")}
    assert names == {"check_path", "get", "paginate"}
    assert not any(f in "".join(ALLOWED_PREFIXES) for f in FORBIDDEN_FRAGMENTS)
    assert "/orders" in FORBIDDEN_FRAGMENTS and "/portfolio" in FORBIDDEN_FRAGMENTS
