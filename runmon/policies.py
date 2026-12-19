"""Frozen paper policies for live and replay use.

`load_policies()` builds the four frozen paper policies from the artifacts of the current experiment: experiments/001r
when its fitted models and frozen selection exist, otherwise experiments/001 (see `current_experiment_dir`):

  VD       primary. Forecaster FD, direct value model VD, frozen entry buffer from the selection file
  VP       secondary. Forecaster FD, path value model, its frozen buffer
  never_trade   the do-nothing benchmark
  E_tap    human-assisted: trigger "both", enters only in the direction of a recent viewer tap, VP value model

If the fitted model files or the selection file are missing, a clearly labelled UNFITTED set is returned
(PriorForecaster + PathValueModel defaults, ids suffixed "_unfitted", info["fitted"] False). Those are not the
frozen policies and must never be reported as such; the dashboard shows info["label"].

Runtime is stdlib only. PyYAML is used for config.yaml when it is installed; otherwise a tiny built-in
parser reads the subset of YAML that config.yaml uses (nested maps, inline lists, scalars, comments).

Nothing here can place an order: policies only produce `DecisionRecord`s for the local paper broker.
"""
from __future__ import annotations

import hashlib
import json
import os

from .decision import Policy, PolicyConfig
from .execution import ExecConfig
from .fees import KalshiTakerFee
from .models.forecast import PriorForecaster, load_forecaster
from .models.value import PathValueModel, load_value_model

NS = 1_000_000_000
EXP_DIRS = ("experiments/001r", "experiments/001")      # preferred first
EXP_DIR = "experiments/001"
DEFAULT_MODELS = f"{EXP_DIR}/models"
DEFAULT_SELECTION = f"{EXP_DIR}/selection_001s.json"
DEFAULT_CONFIG = f"{EXP_DIR}/config.yaml"


def experiment_paths(exp_dir: str) -> dict:
    """models dir, frozen scenario selection file, config and dataset of one experiment directory."""
    cfg_path = os.path.join(exp_dir, "config.yaml")
    sid = "001s"
    dataset = "data/derived/dataset_001.parquet"
    if os.path.exists(cfg_path):
        cfg, _ = load_config(cfg_path)
        sid = (cfg.get("ids") or {}).get("s") or f"{cfg.get('experiment_id', '001')}s"
        dataset = cfg.get("dataset") or dataset
    return {"exp_dir": exp_dir, "models": os.path.join(exp_dir, "models"), "config": cfg_path,
            "selection": os.path.join(exp_dir, f"selection_{sid}.json"), "dataset": dataset}


def current_experiment_dir() -> str:
    """experiments/001r once its fitted FD and VD models and its frozen selection exist, else experiments/001."""
    for d in EXP_DIRS:
        p = experiment_paths(d)
        if all(os.path.exists(x) for x in (os.path.join(p["models"], "FD.json"), os.path.join(p["models"], "VD.json"),
                                           p["selection"], p["config"])):
            return d
    return EXP_DIRS[-1]
UNFITTED_BUFFER_DOLLARS = 0.50     # placeholder for the unfitted set only (middle of the frozen grid)
PATH_DEFAULT = {"kind": "path", "model_id": "VP_path", "sigma": 13.0, "poss_per_hold": 3.0,
                "game_sec_per_hold": 42.0, "pass_through": 1.0}


# ----------------------------------------------------------------------------- config parsing
def _scalar(s: str):
    s = s.strip()
    if s == "":
        return None
    if s[0] in "\"'" and s[-1] == s[0] and len(s) >= 2:
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        parts, depth, cur, q = [], 0, "", None
        for ch in inner:
            if q:
                cur += ch
                if ch == q:
                    q = None
            elif ch in "\"'":
                q = ch
                cur += ch
            elif ch == "[":
                depth += 1
                cur += ch
            elif ch == "]":
                depth -= 1
                cur += ch
            elif ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        return [_scalar(p) for p in parts]
    low = s.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "~"):
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _strip_comment(line: str) -> str:
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def mini_yaml(text: str) -> dict:
    """Parse the small YAML subset used by experiments/*/config.yaml (maps, inline lists, scalars)."""
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for raw in text.splitlines():
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, _, rest = line.strip().partition(":")
        key = key.strip().strip("\"'")
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if rest.strip() == "":
            child: dict = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _scalar(rest)
    return root


def load_config(path: str | None = None) -> tuple[dict, str]:
    """(config dict, config hash). The hash is the first 16 hex of the sha256 of the file bytes, as in exp001.
    Default: the current experiment's config.yaml."""
    if path is None:
        path = experiment_paths(current_experiment_dir())["config"]
    with open(path, "rb") as f:
        raw = f.read()
    try:
        import yaml  # type: ignore

        cfg = yaml.safe_load(raw)
    except ImportError:
        cfg = mini_yaml(raw.decode("utf-8"))
    return cfg, hashlib.sha256(raw).hexdigest()[:16]


# ----------------------------------------------------------------------------- builders
def exec_cfg_from(cfg: dict, lot: int | None = None) -> ExecConfig:
    e = cfg["execution"]
    return ExecConfig(lot_centi=(lot or cfg["market_target"]["lot_contracts"]) * 100,
                      hold_ns=cfg["market_target"]["hold_seconds"] * NS,
                      human_reaction_ns=e["human_reaction_ms"] * 1_000_000, outbound_ns=e["outbound_ms"] * 1_000_000,
                      capital_micro=e["capital_dollars"] * 1_000_000, max_open_positions=e["max_open_positions"])


def policy_cfg(cfg: dict, pid: str, buffer_dollars: float, never: bool = False, **kw) -> PolicyConfig:
    f = cfg["policy_filters"]
    return PolicyConfig(policy_id=pid, buffer_micro=int(round(buffer_dollars * 1e6)),
                        max_spread_pips=f["max_spread_cents"] * 100, min_price_pips=f["min_price_cents"] * 100,
                        max_price_pips=f["max_price_cents"] * 100, min_sec_rem=f["min_seconds_remaining"],
                        compute_ns=cfg["execution"]["compute_ms"] * 1_000_000, never_trade=never, **kw)


def load_shot_values(models_dir: str | None = None, dataset: str | None = None) -> dict | None:
    """League shot values the frozen models were fitted with (feature builder input). Looked up in
    <models_dir>/shot_values.json, then in the dataset metadata. None if neither exists (defaults then apply)."""
    p = experiment_paths(current_experiment_dir())
    models_dir = models_dir or p["models"]
    dataset = dataset or p["dataset"]
    for path, key in ((os.path.join(models_dir, "shot_values.json"), None),
                      (dataset + ".meta.json", "shot_values")):
        if os.path.exists(path):
            d = _read_json(path)
            d = d.get(key) if key else d
            if d and all(k in d for k in ("fg2", "fg3", "ft")):
                return {k: float(d[k]) for k in ("fg2", "fg3", "ft")}
    return None


def _read_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_policies(models_dir: str | None = None, selection_path: str | None = None,
                  config_path: str | None = None):
    """Return (policies, exec_cfg, fee, info). See the module docstring. Paths default to the current experiment."""
    cur = experiment_paths(current_experiment_dir())
    models_dir = models_dir or cur["models"]
    selection_path = selection_path or cur["selection"]
    config_path = config_path or cur["config"]
    cfg, chash = load_config(config_path)
    ex = exec_cfg_from(cfg)
    fee = KalshiTakerFee(grid_micro=cfg["fees"]["grid_micro"])
    fd, vd, vp = (os.path.join(models_dir, f"{k}.json") for k in ("FD", "VD", "VP"))
    fitted = os.path.exists(fd) and os.path.exists(vd) and os.path.exists(selection_path)
    warnings: list[str] = []
    if fitted:
        sel = _read_json(selection_path)
        if sel.get("config_hash") != chash:
            warnings.append(f"selection file was made with config hash {sel.get('config_hash')}, "
                            f"config.yaml hashes to {chash}")
        fc = load_forecaster(_read_json(fd))
        vd_model = load_value_model(_read_json(vd))
        vp_model = load_value_model(_read_json(vp)) if os.path.exists(vp) else PathValueModel(
            **{k: v for k, v in PATH_DEFAULT.items() if k != "kind"})
        buf = sel["chosen_buffer"]
        b_vd, b_vp = float(buf["VD"]), float(buf["VP"])
        suffix = ""
        label = f"FITTED: frozen paper policies of experiment {cfg.get('experiment_id', '001')}"
    else:
        fc = PriorForecaster()
        vd_model = vp_model = PathValueModel()
        b_vd = b_vp = UNFITTED_BUFFER_DOLLARS
        suffix = "_unfitted"
        label = ("UNFITTED: placeholder policies (prior forecaster + default path model). "
                 f"These are NOT the frozen experiment {cfg.get('experiment_id', '001')} policies")
    sv = load_shot_values(models_dir, cfg.get("dataset") or "data/derived/dataset_001.parquet") if fitted else None
    if fitted and sv is None:
        warnings.append("shot values used to fit the models were not found; features use library defaults")
    ids = {k: k + suffix for k in ("VD", "VP", "never_trade", "E_tap")}
    pols = [
        Policy(policy_cfg(cfg, ids["VD"], b_vd), fc, vd_model, ex, fee),
        Policy(policy_cfg(cfg, ids["VP"], b_vp), fc, vp_model, ex, fee),
        Policy(policy_cfg(cfg, ids["never_trade"], 0.0, never=True), fc, vp_model, ex, fee),
        Policy(policy_cfg(cfg, ids["E_tap"], b_vp, trigger="both", require_tap_agreement=True), fc, vp_model, ex, fee),
    ]
    info = {
        "fitted": fitted, "label": label, "experiment_id": cfg.get("experiment_id"), "config_hash": chash,
        "primary": ids["VD"], "policy_ids": [p.cfg.policy_id for p in pols],
        "forecaster_id": getattr(fc, "model_id", "?"),
        "value_models": {p.cfg.policy_id: getattr(p.value_model, "model_id", "?") for p in pols},
        "buffers_dollars": {ids["VD"]: b_vd, ids["VP"]: b_vp, ids["E_tap"]: b_vp},
        "policy_hashes": {p.cfg.policy_id: p.version["config_hash"] for p in pols},
        "models_dir": models_dir, "shot_values": sv, "warnings": warnings,
    }
    return pols, ex, fee, info


def make_factory(**kw):
    """A zero-argument factory returning (policies, exec_cfg, fee). Policies hold no per-game state, so the
    same objects may serve every game; brokers (the state) are created per Engine."""
    pols, ex, fee, info = load_policies(**kw)

    def factory():
        return pols, ex, fee

    factory.info = info  # type: ignore[attr-defined]
    factory.state_kwargs = {"shot_values": info["shot_values"]} if info.get("shot_values") else None  # type: ignore[attr-defined]
    return factory
