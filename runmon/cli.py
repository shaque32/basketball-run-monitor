"""`python -m runmon <command>`. Read-only market data and local paper trading only: no command places an order.

  demo        offline synthetic demo, then the test suite
  record      forward recorder with the paper engine attached (optionally serving the viewer and dashboard)
  replay      replay one stored game with the frozen paper policies
  evaluate    print the stored results and re-render the scorecard
  serve       viewer, paper dashboard and synchronized timeline
  backfill    pass-through to scripts/backfill_kalshi.py
  dataset     pass-through to python -m runmon.dataset
  lag         measured play-by-play lag of recorded games

Runtime commands use the standard library only. `evaluate --rerun-dev` needs the research extras
(`pip install -e .[research]`).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import signal
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL_EPILOG = """\
Sealed stages are never re-run by this command. They are protected by the access log
(experiments/<id>/access_log.jsonl): a sealed period may be evaluated once per experiment id. To run one, call it
yourself, once:
    python -m runmon.exp001 --exp experiments/001r sealed-a     (001r-a basketball forecast, label C)
    python -m runmon.exp001 --exp experiments/001r sealed-s     (001r-s price scenario on historical prints)
(experiment 001: 001a was run once; 001 is the historical record.)
A second run refuses and needs a NEW experiment id: copy experiments/001 to experiments/002, change experiment_id
and the frozen dates, and freeze it before looking at any result.
"""


# ----------------------------------------------------------------------------- helpers
def _factory():
    from .policies import make_factory

    f = make_factory()
    print(f"[policies] {f.info['label']} (config {f.info['config_hash']}, primary {f.info['primary']})", flush=True)
    for w in f.info["warnings"]:
        print(f"[policies] WARNING: {w}", flush=True)
    return f


def _game_id_of(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return json.loads(f.readline())["payload"]["game_id"]


def _serve(provider, host: str, port: int) -> None:
    from .web.server import serve

    serve(provider, host, port)


# ----------------------------------------------------------------------------- demo
def cmd_demo(a) -> int:
    from . import demo

    rep = demo.run_demo(a.out)
    print(demo.format_report(rep))
    print(f"\nfiles under {a.out}: log, replay/*, demo_report.json")
    ok = bool(rep["reconciliation"]["all_policies_ok"])
    print(f"ledger reconciliation: {'OK' if ok else 'FAILED'}")
    rc = 0 if ok else 1
    if not a.no_tests:
        print("\n== python -m pytest -q ==", flush=True)
        r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT)
        print(f"tests: {'passed' if r.returncode == 0 else 'FAILED'} (exit {r.returncode})")
        rc = rc or r.returncode
    return rc


# ----------------------------------------------------------------------------- record
def _test_client():
    """Offline injection point for tests: RUNMON_TEST_CLIENT=module:callable makes `record` use that client instead of
    the Kalshi one, so no network is touched. Unset in normal use."""
    spec = os.environ.get("RUNMON_TEST_CLIENT")
    if not spec:
        return None
    import importlib

    mod, _, attr = spec.partition(":")
    return getattr(importlib.import_module(mod), attr)()


def cmd_record(a) -> int:
    from .live import LiveRunner
    from .web.providers import LiveProvider

    fac = _factory()
    runner = LiveRunner(a.out, fac, client=_test_client(), paper=not a.no_paper, rate=a.rate,
                        recorder_kwargs={"book_interval": a.book_interval, "pbp_interval": a.pbp_interval,
                                         "lead_min": a.lead_min})
    hours = None if a.hours <= 0 else a.hours
    print(f"[record] out={a.out} hours={'until stopped' if hours is None else hours} "
          f"paper={'on' if not a.no_paper else 'off'} pid={os.getpid()} (stop with: kill {os.getpid()})", flush=True)

    done = threading.Event()  # set by a signal, or when the recording loop ends for any reason
    n_signals = [0]

    def stop(signum, frame):  # noqa: ARG001
        n_signals[0] += 1
        if n_signals[0] > 1:
            print("[record] second signal: forcing exit now", flush=True)
            os._exit(1)
        print("[record] stopping: finishing the current write, closing logs", flush=True)
        runner.stop()
        done.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

    def loop():
        try:
            runner.run(hours=hours, once=a.once)
        finally:
            done.set()

    t = threading.Thread(target=loop, name="recorder", daemon=True)
    t.start()
    srv = None
    if a.serve:
        from .web.server import make_server

        prov = LiveProvider(runner, prompt_mean_s=a.prompt_mean_min * 60.0)
        srv = make_server(prov, a.host, a.port, quiet=False)
        print(f"runmon web UI on http://{a.host}:{srv.server_address[1]}/", flush=True)
        if a.host not in ("127.0.0.1", "localhost", "::1"):
            print("WARNING: listening beyond this computer, with no authentication. Use only on a network you trust.")
        threading.Thread(target=srv.serve_forever, name="web", daemon=True).start()
    try:
        while not done.wait(0.5):
            pass
    finally:
        runner.stop()
        t.join(timeout=8)  # the loop finishes its current write, then closes and finalizes games
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        print(f"[record] stopped ({runner.end_reason or 'unknown'}); exiting", flush=True)
    return 0


# ----------------------------------------------------------------------------- replay
def cmd_replay(a) -> int:
    from .core import read_log
    from .replay import run_replay, write_result

    path = a.log
    if not path:
        ev = a.event
        path = os.path.join(a.logs_dir, f"{ev}.jsonl")
        if not os.path.exists(path):
            from . import backfill

            print(f"[replay] building the backfill log for {ev} from {a.root}", flush=True)
            rc = backfill.main(["log", "--event", ev, "--root", a.root, "--out", a.logs_dir])
            if rc:
                return rc
    recs = read_log(path, verify=True)
    gid = recs[0].payload["game_id"]
    fac = _factory()
    mode = "prints" if recs[0].origin == "backfill" else "snapshot"
    pols, ex, fee = fac()
    res = run_replay(recs, pols, ex, fee, liquidity_mode=mode, state_kwargs=getattr(fac, "state_kwargs", None))
    out = a.out or os.path.join("out", "replay", gid)
    paths = write_result(res, out)
    print(f"game {gid}: {len(recs)} records, origin {recs[0].origin}, liquidity {mode}, "
          f"final score {res.result.get('final_home')}-{res.result.get('final_away')}, reconciles {res.result.get('reconciles')}")
    for pid, b in res.brokers.items():
        s = b.summary()
        ds = [d for d in res.decisions if d.policy_id == pid]
        acts = {k: sum(1 for d in ds if d.action == k) for k in ("ENTER", "PASS", "ABSTAIN")}
        print(f"  {pid}: {len(ds)} decisions {acts}; attempts {s['attempts']} fills {s['fills']} no_fill {s['no_fill']} "
              f"unresolved {s['entry_unresolved'] + s['exit_unresolved']}; paper net ${s['net_micro'] / 1e6:+.2f}")
    print("files: " + ", ".join(paths.values()))
    if not fac.info["fitted"]:
        print("NOTE: the fitted models are not present, so these are UNFITTED placeholder policies, not the frozen ones.")
    if mode == "prints":
        print("NOTE: historical trade prints, scenario tier: no profitability verdict can come from this.")
    if a.serve:
        from .web.providers import ReplayProvider

        _serve(ReplayProvider([path], fac), a.host, a.port)
    return 0


# ----------------------------------------------------------------------------- evaluate
def cmd_evaluate(a) -> int:
    from . import report

    rd = a.results
    dirs = [rd] if rd else [d for d in ("experiments/001/results", "experiments/001r/results") if os.path.isdir(d)]
    for p in sorted(p for d in dirs for p in glob.glob(os.path.join(d, "*.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            print(f"{os.path.basename(p)}: unreadable")
            continue
        v = d.get("verdict")
        v = v.get("verdict") if isinstance(v, dict) else v
        extra = f", benchmark {d.get('selected_benchmark') or d.get('benchmark')}" if (d.get("selected_benchmark") or d.get("benchmark")) else ""
        print(f"{os.path.basename(p)}: experiment {d.get('experiment')} stage {d.get('stage')}"
              f"{', verdict ' + str(v) if v else ''}{extra}, config {d.get('config_hash')}")
    if a.rerun_dev:
        for stage in ("dev-a", "dev-s"):
            from .policies import current_experiment_dir
            exp = current_experiment_dir()
            print(f"\n== python -m runmon.exp001 --exp {exp} {stage} (development stage, re-run) ==", flush=True)
            r = subprocess.run([sys.executable, "-m", "runmon.exp001", "--exp", exp, stage], cwd=ROOT)
            if r.returncode:
                print(f"{stage} failed (exit {r.returncode}); the research extras and data/ are required")
                return r.returncode
    md = report.write_scorecard(a.scorecard, rd)
    print("\n" + md)
    print(f"wrote {a.scorecard}")
    return 0


# ----------------------------------------------------------------------------- serve
def cmd_serve(a) -> int:
    from . import demo
    from .web.providers import ReplayProvider

    if a.log:
        prov = ReplayProvider(a.log, _factory())
    elif a.live_dir:
        logs = sorted(glob.glob(os.path.join(a.live_dir, "logs", "*.jsonl")))
        if not logs:
            print(f"no logs under {a.live_dir}/logs; record first (python -m runmon record --out {a.live_dir})")
            return 2
        prov = ReplayProvider(logs, _factory())
        print("[serve] recorded logs are shown read-only; taps made here are replay practice and are not recorded. "
              "Use `record --serve` to tap into a game being recorded.")
    else:
        p = os.path.join(a.demo_dir, "logs", f"{demo.GAME_ID}.jsonl")
        if not os.path.exists(p):
            print(f"[serve] generating the synthetic demo log under {a.demo_dir}", flush=True)
            demo.run_demo(a.demo_dir)
        prov = ReplayProvider([p], demo.make_policies)
        print("[serve] SYNTHETIC demo game: software test only.")
    _serve(prov, a.host, a.port)
    return 0


# ----------------------------------------------------------------------------- pass-throughs
def cmd_backfill(a) -> int:
    return subprocess.call([sys.executable, os.path.join(ROOT, "scripts", "backfill_kalshi.py")] + _rest(a), cwd=ROOT)


def cmd_dataset(a) -> int:
    return subprocess.call([sys.executable, "-m", "runmon.dataset"] + _rest(a), cwd=ROOT)


def _rest(a) -> list[str]:
    r = list(a.args)
    return r[1:] if r[:1] == ["--"] else r


# ----------------------------------------------------------------------------- lag
def cmd_lag(a) -> int:
    from .recorder import pbp_lag_stats

    logs = sorted(glob.glob(os.path.join(a.dir, "logs", "*.jsonl")))
    if not logs:
        print(f"no logs under {a.dir}/logs")
        return 1
    print(f"{'game':34} {'n':>6} {'median_s':>9} {'p90_s':>8} {'p99_s':>8} {'max_s':>8} {'excl':>5}")
    f = lambda x: "n/a" if x is None else f"{x:.2f}"  # noqa: E731
    for p in logs:
        s = pbp_lag_stats(p)
        print(f"{os.path.basename(p)[:-6]:34} {s['n']:>6} {f(s['median_s']):>9} {f(s['p90_s']):>8} {f(s['p99_s']):>8} "
              f"{f(s['max_s']):>8} {s['excluded_catchup']:>5}")
    return 0


# ----------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m runmon", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", help="offline synthetic demo, then the test suite (no network, no secrets)")
    d.add_argument("--out", default="out/demo")
    d.add_argument("--no-tests", action="store_true", help="skip the pytest run")
    d.set_defaults(fn=cmd_demo)

    r = sub.add_parser("record", help="forward recorder with the paper engine (read-only market data)")
    r.add_argument("--out", default="data/live")
    r.add_argument("--hours", type=float, default=6.0,
                   help="stop after this many hours; 0 means run until stopped (kill <pid>)")
    r.add_argument("--no-paper", action="store_true", help="record only; no paper engine, no decisions")
    r.add_argument("--serve", action="store_true", help="serve the viewer and dashboard in this process")
    r.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to reach the tap screen from a phone on the same Wi-Fi")
    r.add_argument("--port", type=int, default=8765)
    r.add_argument("--rate", type=float, default=2.5, help="request budget per second")
    r.add_argument("--book-interval", type=float, default=2.0)
    r.add_argument("--pbp-interval", type=float, default=3.0)
    r.add_argument("--lead-min", type=float, default=30.0)
    r.add_argument("--once", action="store_true", help="one discovery and one pass over due tasks, then exit (smoke test)")
    r.add_argument("--prompt-mean-min", type=float, default=6.0, help="mean minutes between random prompts")
    r.set_defaults(fn=cmd_record)

    p = sub.add_parser("replay", help="replay one stored game with the frozen paper policies")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--log", help="path to a game log (.jsonl)")
    g.add_argument("--event", help="event ticker, e.g. KXNBAGAME-26DEC01ATLMIA (builds the backfill log if needed)")
    p.add_argument("--out", help="output directory (default out/replay/<game_id>)")
    p.add_argument("--root", default="data/raw/kalshi")
    p.add_argument("--logs-dir", default="data/logs/backfill")
    p.add_argument("--serve", action="store_true", help="then open the timeline for this game")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(fn=cmd_replay)

    e = sub.add_parser("evaluate", help="print stored results and re-render the scorecard", epilog=EVAL_EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    e.add_argument("--rerun-dev", action="store_true", help="re-run the development stages (dev-a, dev-s); needs [research]")
    e.add_argument("--results", default=None, help="one results folder (default: 001r current and 001 historical)")
    e.add_argument("--scorecard", default="docs/SCORECARD.md")
    e.set_defaults(fn=cmd_evaluate)

    s = sub.add_parser("serve", help="viewer, paper dashboard and timeline (demo log by default)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--demo", action="store_true", help="the synthetic demo game (default)")
    g.add_argument("--log", nargs="+", help="one or more game logs")
    g.add_argument("--live-dir", help="a recorder output directory, e.g. data/live (logs shown read-only)")
    s.add_argument("--demo-dir", default="out/demo")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)

    b = sub.add_parser("backfill", help="pass-through to scripts/backfill_kalshi.py (use -- before its options)")
    b.add_argument("args", nargs=argparse.REMAINDER)
    b.set_defaults(fn=cmd_backfill)
    ds = sub.add_parser("dataset", help="pass-through to python -m runmon.dataset (needs [research])")
    ds.add_argument("args", nargs=argparse.REMAINDER)
    ds.set_defaults(fn=cmd_dataset)

    lg = sub.add_parser("lag", help="measured play-by-play lag for recorded games")
    lg.add_argument("--dir", default="data/live")
    lg.set_defaults(fn=cmd_lag)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return int(a.fn(a) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
