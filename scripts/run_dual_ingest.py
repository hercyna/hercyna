#!/usr/bin/env python3
"""Study 2 second-ingest runner (`dual_ingest_subset_n=60`, Step 11).

Runs pass-2 ingest and view-only decisions for the 60-case stratified subset plus the
15-case failure-repeat probe under strict isolation from pass 1:
- empty store per case (new namespace / temp store / unique FalkorDB graph)
- empty memory-side proxy cache under the pass-2 run directory
- empty decider gateway cache under the pass-2 run directory
- shared hard $8.00 cap on ledger `main` across proxy and all 5 deciders
- frozen Step 1 to 8 pins, configs, budget 1000, 3 repeats, isolated v2 venvs
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

PROTOCOL_PATH = "protocol/v2.json"
DUAL_CONFIG_PATH = "configs/v2/dual_ingest.json"
CASES_PATH = "data/v2/chat_agent/table_cases.jsonl"
MEMORY_SIDE_PATH = "configs/v2/memory-side/opencode-deepseek-v4.1-flash-bge-m3.json"
RESULTS_ROOT = "results/v2"
STUDY_ROOT = "results/v2/dual_ingest"

TRACKED_PACKAGES = ("mem0ai", "langmem", "graphiti-core")

PRODUCT_SPECS: dict[str, dict[str, Any]] = {
    "mem0": {
        "adapter": "configs/v2/adapters/mem0-k25.json",
        "config_label": "k25",
        "venv_name": "venv-mem0",
        "python": REPO_ROOT / ".venv-mem0" / "bin" / "python",
    },
    "langmem": {
        "adapter": "configs/v2/adapters/langmem-c25.json",
        "config_label": "c25",
        "venv_name": "venv-langmem",
        "python": REPO_ROOT / ".venv-langmem" / "bin" / "python",
    },
    "graphiti": {
        "adapter": "configs/v2/adapters/graphiti-e25.json",
        "config_label": "e25",
        "venv_name": "venv-graphiti",
        "python": REPO_ROOT / ".venv-graphiti" / "bin" / "python",
    },
}

DEFAULT_PRODUCT_ORDER = ("mem0", "langmem", "graphiti")

DECIDER_CONFIGS: dict[str, tuple[str, int]] = {
    "haiku-5-5": ("configs/v2/deciders/haiku-5-5.json", 8),
    "opencode-deepseek-v4.1-flash": ("configs/v2/deciders/opencode-deepseek-v4.1-flash.json", 4),
    "opencode-glm-5.3-flash": ("configs/v2/deciders/opencode-glm-5.3-flash.json", 4),
    "opencode-minimax-m3": ("configs/v2/deciders/opencode-minimax-m3.json", 4),
    "opencode-qwen3.8-flash": ("configs/v2/deciders/opencode-qwen3.8-flash.json", 4),
}


def _repo_rel(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (REPO_ROOT / p)


def load_dual_config(path: str | Path = DUAL_CONFIG_PATH) -> dict[str, Any]:
    return json.loads(_repo_rel(path).read_text(encoding="utf-8"))


def _installed_packages() -> dict[str, str]:
    out: dict[str, str] = {}
    for pkg in TRACKED_PACKAGES:
        try:
            out[pkg] = importlib_metadata.version(pkg)
        except importlib_metadata.PackageNotFoundError:
            out[pkg] = "not_installed"
    return out


def _detect_opencode_version() -> str | None:
    local_bin = Path.home() / ".local" / "bin" / "opencode"
    exe = str(local_bin) if local_bin.is_file() else shutil.which("opencode")
    if not exe:
        return None
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    raw = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0 or not raw:
        return None
    return raw.splitlines()[0].strip()


def collect_snapshots(
    ms_cfg: dict[str, Any] | None = None,
    decider_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Record model_id, snapshot_date, and OpenCode CLI version per Step 1 snapshot_policy."""
    oc_ver = _detect_opencode_version()
    ms = ms_cfg if ms_cfg is not None else json.loads(_repo_rel(MEMORY_SIDE_PATH).read_text(encoding="utf-8"))
    dec_ids = list(decider_ids or DECIDER_CONFIGS.keys())
    dec_snaps: dict[str, Any] = {}
    for did in dec_ids:
        cfg_rel, _ = DECIDER_CONFIGS[did]
        cfg = json.loads(_repo_rel(cfg_rel).read_text(encoding="utf-8"))
        dec_snaps[did] = {
            "model_id": cfg.get("model"),
            "snapshot_date": cfg.get("snapshot_date"),
            "transport": cfg.get("transport"),
            "opencode_version": oc_ver if cfg.get("transport") == "opencode_cli" else None,
        }
    return {
        "memory_side": {
            "id": ms.get("id"),
            "model_id": (ms.get("chat") or {}).get("model"),
            "snapshot_date": ((ms.get("chat") or {}).get("price") or {}).get("as_of"),
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "chat_model": (ms.get("chat") or {}).get("model"),
            "chat_snapshot_date": ((ms.get("chat") or {}).get("price") or {}).get("as_of"),
            "embeddings_model": (ms.get("embeddings") or {}).get("model"),
            "embeddings_snapshot_date": ((ms.get("embeddings") or {}).get("price") or {}).get("as_of"),
            "opencode_version": oc_ver,
        },
        "deciders": dec_snaps,
    }


def _environment_block(sys_slug: str | None) -> dict[str, Any]:
    from memory_bench.engine import files as F

    runner_path = Path(__file__).resolve()
    venv_name = str(PRODUCT_SPECS[sys_slug]["venv_name"]) if sys_slug in PRODUCT_SPECS else "venv"
    return {
        "python_version": platform.python_version(),
        "venv_name": venv_name,
        "packages": _installed_packages(),
        "runner": "scripts/run_dual_ingest.py",
        "runner_sha256": F.sha256_file(runner_path),
        "ledger_module": "ledger_v3",
        "protocol_step": 11,
    }


def _log_paid_usd(path: Path) -> tuple[int, float, int, int]:
    """Return `(total_rows, paid_uncached_usd, live_paid_rows, cached_rows)` for a JSONL call log."""
    if not path.is_file():
        return 0, 0.0, 0, 0
    total = 0
    usd = 0.0
    live = 0
    cached = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        row = json.loads(line)
        total += 1
        if row.get("cached"):
            cached += 1
        else:
            u = float(row.get("usd") or 0.0)
            if u > 0.0:
                live += 1
                usd += u
    return total, round(usd, 6), live, cached


def study_spent_usd(study_root: str | Path = STUDY_ROOT, *, exclude_dir: str | Path | None = None) -> float:
    """Sum spent USD across every pass-2 and probe run folder under `study_root`, excluding `exclude_dir`."""
    root = Path(study_root)
    if not root.exists():
        return 0.0
    ex = Path(exclude_dir).resolve() if exclude_dir is not None else None
    run_dirs: set[Path] = set()
    for fname in ("spend.json", "calls.jsonl", "memory_calls.jsonl"):
        for p in root.rglob(fname):
            if "cache" in p.relative_to(root).parts:
                continue
            run_dirs.add(p.parent)
    total = 0.0
    for d in sorted(run_dirs):
        if ex is not None and d.resolve() == ex:
            continue
        sp = d / "spend.json"
        sp_usd = 0.0
        if sp.is_file():
            sp_obj = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(sp_obj, dict):
                sp_usd = float(sp_obj.get("total_usd") or 0.0)
        _, calls_usd, _, _ = _log_paid_usd(d / "calls.jsonl")
        _, mem_usd, _, _ = _log_paid_usd(d / "memory_calls.jsonl")
        total += max(sp_usd, calls_usd + mem_usd)
    return round(total, 6)


def shared_cap_usd(
    study_root: str | Path,
    results_root: str | Path,
    *,
    study_cap_usd: float,
    run_dir: Path,
) -> tuple[float, float, float]:
    """Return `(total_cap, prior_spent, remaining)` under the `$8.00` study cap and ledger `main` stop line.

    `CountingProductProxy` and `Gateway` both receive `cap_usd=total_cap` alongside
    `spent_elsewhere`/`extra_spent=prior_spent`. Passing `total_cap` (rather than `remaining`)
    prevents double-subtracting `prior_spent`.
    """
    if float(study_cap_usd) <= 0.0:
        return 0.0, 0.0, 0.0
    from memory_bench.engine.ledger_v3 import run_headroom_usd

    prior_spent = study_spent_usd(study_root, exclude_dir=run_dir)
    ledger_left = run_headroom_usd(results_root, "main", run_dir=run_dir)
    s_res = Path(study_root).resolve()
    r_res = Path(results_root).resolve()
    if s_res == r_res or r_res in s_res.parents:
        ledger_total_for_study = ledger_left + prior_spent
    else:
        ledger_total_for_study = ledger_left
    total_cap = round(max(0.0, min(float(study_cap_usd), ledger_total_for_study)), 6)
    remaining = round(max(0.0, total_cap - prior_spent), 6)
    return total_cap, round(prior_spent, 6), remaining


def effective_cap_usd(
    study_root: str | Path,
    results_root: str | Path,
    *,
    study_cap_usd: float,
    run_dir: Path,
) -> float:
    """Remaining budget below both the study's `$8.00` ceiling and ledger `main` stop line."""
    _total_cap, _prior_spent, remaining = shared_cap_usd(
        study_root,
        results_root,
        study_cap_usd=study_cap_usd,
        run_dir=run_dir,
    )
    return remaining


def _assert_isolated_cache(cache_path: Path) -> None:
    shared_v1 = (REPO_ROOT / "results" / "v2" / "cache").resolve()
    resolved = cache_path.resolve()
    if resolved == shared_v1 or shared_v1 in resolved.parents:
        raise RuntimeError(f"pass-2 cache path must never reuse pass-1 cache directory: {resolved}")


def _setup_classes() -> tuple[Any, Any]:
    from memory_bench.engine.views import ViewStore
    from memory_bench.gateway.proxy import ProductProxy

    class CountingProductProxy(ProductProxy):
        """ProductProxy that stamps `ingest_pass=2` on memory_calls.jsonl and counts cap refusals."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.ingest_pass_tag = int(kwargs.pop("ingest_pass_tag", 2))
            super().__init__(*args, **kwargs)
            self.refused_calls = 0

        def _forward(self, scope: Any, route: str, raw: bytes) -> tuple[int, bytes]:
            status, reply = super()._forward(scope, route, raw)
            if status == 400 and b"bench_cap_reached" in reply:
                with self.lock:
                    self.refused_calls += 1
            return status, reply

        def _log(self, line: dict[str, Any]) -> None:
            line = {**line, "ingest_pass": self.ingest_pass_tag}
            super()._log(line)

        def call_summary(self) -> dict[str, int]:
            with self.lock:
                live = sum(1 for x in self.lines if not x.get("cached") and int(x.get("status", 0)) in range(200, 300))
                cached = sum(1 for x in self.lines if x.get("cached"))
                total = len(self.lines)
                return {
                    "live": live,
                    "cached": cached,
                    "logged_total": total,
                    "refused": int(self.refused_calls),
                }

    class Pass2ViewStore(ViewStore):
        """ViewStore that stamps `ingest_pass: 2`, `raw_view_sha256`, and budget-cut `view_sha256`."""

        def __init__(self, *args: Any, budget: int = 1000, **kwargs: Any) -> None:
            self.budget = int(budget)
            super().__init__(*args, **kwargs)

        def append(self, line: dict[str, Any]) -> None:
            from memory_bench.adapters.base import Retrieved, enforce_budget

            text = str(line.get("text") or "")
            ret = Retrieved(
                text=text,
                record_ids=[str(x) for x in (line.get("record_ids") or [])],
                units=[str(x) for x in (line.get("units") or [])],
            )
            cut = enforce_budget(ret, self.budget, reference=False)
            tagged = {
                **line,
                "ingest_pass": 2,
                "raw_view_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "view_sha256": hashlib.sha256(cut.text.encode("utf-8")).hexdigest(),
            }
            super().append(tagged)

    return CountingProductProxy, Pass2ViewStore


def _select_subset_cases(cases_path: Path, case_ids: Sequence[str]) -> list[Any]:
    from memory_bench.cases.schema import read_jsonl

    by_id = {c.case_id: c for c in read_jsonl(cases_path)}
    out: list[Any] = []
    for cid in case_ids:
        if cid not in by_id:
            raise KeyError(f"subset case_id {cid!r} not found in {cases_path}")
        out.append(by_id[cid])
    return out


def _write_spend_and_health(
    *,
    run_dir: Path,
    run_id: str,
    adapter_name: str,
    proxy: Any,
    health: Any,
    cap_usd: float,
    ledger: str = "main",
) -> dict[str, Any]:
    from memory_bench.engine import files as F
    from memory_bench.engine.health import sanitize_health_errors
    from memory_bench.engine.ledger_v3 import stamp_spend

    F.append_jsonl(run_dir / F.TIMINGS, health.take_timings())
    spent = round(float(proxy.spent_usd()), 6)
    total_mc, _, _, cached_mc = _log_paid_usd(run_dir / "memory_calls.jsonl")
    spend_obj = stamp_spend(
        {
            "schema": "memory_bench.spend/1",
            "total_usd": spent,
            "memory_side_usd": spent,
            "decider_usd": 0.0,
            "calls": total_mc,
            "cached_calls": cached_mc,
            "by_adapter": {adapter_name: {"memory_side": spent}},
        },
        ledger,
        run_cap_usd=cap_usd,
    )
    F.write_json(run_dir / F.SPEND, spend_obj)
    h_obj = health.report(run_id, {})
    sanitize_health_errors(h_obj)
    F.write_json(run_dir / F.HEALTH, h_obj)
    F.write_json(
        run_dir / "ingest_errors.json",
        {
            "schema": "memory_bench.ingest_errors/1",
            "system": adapter_name,
            "errors": dict(sorted(getattr(health, "case_errors", {}).items())),
        },
    )
    return spend_obj


def run_views_only_worker(
    sys_slug: str,
    *,
    config_path: Path,
    cases_path: Path,
    study_root: Path,
    results_root: Path,
    ingest_workers: int,
    cap_usd: float,
    limit_cases: int | None = None,
) -> int:
    """Build pass-2 product views with fresh store + fresh memory-side cache."""
    from memory_bench.engine import files as F
    from memory_bench.engine.audit import audit_views
    from memory_bench.engine.ledger_v3 import sum_ledger_spend
    from memory_bench.engine.opencode_meter import needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.run import _Health, _adapter_entry, _build_adapters
    from memory_bench.engine.views import view_stage, views_path
    from memory_bench.gateway.meter import CapReached
    from memory_bench.gateway.proxy import load_memory_side, memory_side_spec

    dual_cfg = load_dual_config(config_path)
    spec = PRODUCT_SPECS[sys_slug]
    study_cap = float(cap_usd if cap_usd is not None else dual_cfg.get("cap_usd", 8.0))
    l_state = sum_ledger_spend(results_root, "main")
    if l_state["at_or_past_stop"]:
        print(f"[STOP] ledger 'main' at/past stop line (${l_state['effective_usd']:.4f})", flush=True)
        return 3

    run_dir = study_root / "_view_builds" / sys_slug
    run_dir.mkdir(parents=True, exist_ok=True)
    total_cap, _prior_spent, remaining = shared_cap_usd(
        study_root,
        results_root,
        study_cap_usd=study_cap,
        run_dir=run_dir,
    )
    if remaining <= 0.0:
        print(f"[STOP] cap_usd={total_cap:.4f} remaining={remaining:.4f} prevents live view build for {sys_slug}", flush=True)
        return 3

    subset_ids = list(dual_cfg["subset_case_ids"])
    if limit_cases is not None:
        subset_ids = subset_ids[: int(limit_cases)]
    cases = _select_subset_cases(cases_path, subset_ids)
    adapter_spec = json.loads(_repo_rel(spec["adapter"]).read_text(encoding="utf-8"))
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    proxy_opts: dict[str, Any] = {}
    if needs_zen_opener(ms_cfg):
        proxy_opts["opener"] = zen_urllib_opener

    cache_path = run_dir / "cache" / f"proxy_{sys_slug}_pass2.sqlite"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    _assert_isolated_cache(cache_path)

    class _RecordingHealth(_Health):
        def __init__(self, ad_list: list[Any]) -> None:
            super().__init__(ad_list)
            self.case_errors: dict[str, str] = {}

        def error(self, adapter: Any, case_id: str, exc: BaseException) -> None:
            self.case_errors[str(case_id)] = type(exc).__name__
            super().error(adapter, case_id, exc)

    budget = int(dual_cfg.get("budget", 1000))
    CountingProductProxy, Pass2ViewStore = _setup_classes()
    run_id = f"v2-step11-dual-views-{sys_slug}"
    t0 = time.monotonic()
    with CountingProductProxy(
        ms_cfg,
        run_dir=run_dir,
        cache_path=cache_path,
        cap_usd=total_cap,
        spent_elsewhere=lambda: study_spent_usd(study_root, exclude_dir=run_dir),
        **proxy_opts,
    ) as proxy:
        adapters = _build_adapters([adapter_spec], proxy)
        ad = adapters[0]
        ad_entry = _adapter_entry(ad)
        expect = {(ad.name, ad.config_label): (ad_entry["config_sha256"], ad_entry["product_version"])}
        store = Pass2ViewStore(views_path(run_dir), expect, proxy.cfg["id"], budget=budget)
        health = _RecordingHealth([ad])

        def _progress() -> dict[str, Any]:
            return _write_spend_and_health(
                run_dir=run_dir,
                run_id=run_id,
                adapter_name=ad.name,
                proxy=proxy,
                health=health,
                cap_usd=total_cap,
            )

        F.write_json(
            run_dir / F.MANIFEST,
            {
                "run_id": run_id,
                "state": "running",
                "status": "exploratory_post_hoc",
                "ingest_pass": 2,
                "ledger": "main",
                "protocol_step": 11,
                "cases": {"path": CAS_REL(cases_path), "sha256": dual_cfg["cases_sha256"], "n": len(cases)},
                "memory_side": memory_side_spec(proxy.cfg),
                "snapshots": collect_snapshots(ms_cfg, ()),
                "environment": _environment_block(sys_slug),
            },
        )
        stopped = False
        try:
            view_stage(
                cases,
                [(adapter_spec, ad)],
                proxy,
                store,
                health,
                ingest_workers,
                budget=budget,
                make_adapter=lambda s: _build_adapters([s], proxy)[0],
                done=lambda _cid, _a: False,
                progress=_progress,
                expect=expect,
            )
        except CapReached as exc:
            stopped = True
            print(f"[CAP STOP] {sys_slug} view build stopped at cap: {exc}", flush=True)
        sp_obj = _progress()

    mc_path = run_dir / "memory_calls.jsonl"
    if not mc_path.exists():
        mc_path.write_text("", encoding="utf-8")
    vp = views_path(run_dir)
    if not vp.exists():
        vp.parent.mkdir(parents=True, exist_ok=True)
        vp.write_text("", encoding="utf-8")

    audit_res = audit_views(run_dir, write=True, seal_manifest=False)
    n_checked = int(audit_res.get("views_checked", 0))
    n_bad = int(audit_res.get("views_with_failed_call", -1))
    F.write_json(
        run_dir / F.MANIFEST,
        {
            "run_id": run_id,
            "state": "stopped_at_cap" if stopped else "complete",
            "status": "exploratory_post_hoc",
            "ingest_pass": 2,
            "ledger": "main",
            "protocol_step": 11,
            "cache_rule": dual_cfg["cache_rule"],
            "cases": {"path": CAS_REL(cases_path), "sha256": dual_cfg["cases_sha256"], "n": len(cases)},
            "adapters": [ad_entry],
            "memory_side": memory_side_spec(ms_cfg),
            "snapshots": collect_snapshots(ms_cfg, ()),
            "views_checked": n_checked,
            "views_flagged": n_bad,
            "wall_seconds": round(time.monotonic() - t0, 2),
            "environment": _environment_block(sys_slug),
        },
    )
    if not stopped and n_bad == 0:
        shared_dir = study_root / "_shared_views" / sys_slug
        shared_dir.mkdir(parents=True, exist_ok=True)
        tmp = (shared_dir / "views.jsonl").with_suffix(".jsonl.tmp")
        shutil.copyfile(vp, tmp)
        tmp.replace(shared_dir / "views.jsonl")
        print(f"[SHARED VIEWS P2] {sys_slug}: {n_checked}/{len(cases)} -> {shared_dir / 'views.jsonl'} usd=${sp_obj['total_usd']:.6f}", flush=True)
    return 3 if stopped else (1 if n_bad != 0 else 0)


def CAS_REL(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def build_pass2_view_row(
    *,
    case: Any,
    decider_id: str,
    adapter_name: str,
    config_label: str,
    budget: int,
    repeat: int,
    action: str,
    retrieved: Any,
) -> dict[str, Any]:
    """Build a single pass-2 view-only row (`kind='view'`, `ingest_pass=2`)."""
    from memory_bench.adapters.base import count_tokens

    units = list(getattr(retrieved, "units", []) or [])
    text = str(getattr(retrieved, "text", "") or "")
    v_tokens = count_tokens(units) if units else count_tokens([text])
    return {
        "case_id": case.case_id,
        "track": getattr(case, "track", "chat_agent"),
        "mode": "blind_adapter",
        "eval_mode": "mode_a",
        "decider": decider_id,
        "kind": "view",
        "system": adapter_name,
        "config_label": config_label,
        "budget": int(budget),
        "ingest_pass": 2,
        "repeat": int(repeat),
        "mechanism": case.mechanism,
        "a_star": case.a_star,
        "action": action,
        "view_tokens": int(v_tokens),
        "view_units": len(units),
        "view_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def run_pass2_decider_on_views(
    *,
    cases: Sequence[Any],
    stored_views: dict[str, dict[str, Any]],
    decider: Any,
    adapter_entry: dict[str, Any],
    gateway: Any,
    out_dir: Path,
    budget: int = 1000,
    repeats: int = 3,
    parallel: int = 1,
    study_cap_usd: float = 8.0,
    dual_cfg: dict[str, Any] | None = None,
    snapshots: dict[str, Any] | None = None,
    shared_view_build: str | None = None,
) -> dict[str, Any]:
    """Execute view-only pass-2 decisions for one `(decider, product)` using fresh cache and `ingest_pass=2`."""
    from concurrent.futures import ThreadPoolExecutor

    from memory_bench.adapters.base import Retrieved, enforce_budget
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.deciders.model import decider_spec
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v3 import stamp_spend
    from memory_bench.engine.run import decide_all
    from memory_bench.gateway.meter import CapReached

    out_dir.mkdir(parents=True, exist_ok=True)
    gateway.open_run(out_dir)

    m_path = out_dir / F.METRICS
    existing_rows = F.read_metrics(m_path) if m_path.is_file() else []
    present = {F.row_key_v2(r) for r in existing_rows}

    ad_name = str(adapter_entry["name"])
    cfg_label = str(adapter_entry["config_label"])
    rows_out: list[dict[str, Any]] = list(existing_rows)
    missing_views: list[str] = []
    stopped_error: str | None = None

    with ThreadPoolExecutor(max_workers=max(1, int(parallel))) as pool:
        executor = pool if int(parallel) > 1 else None
        for case in cases:
            cid = case.case_id
            vline = stored_views.get(cid)
            if vline is None:
                missing_views.append(cid)
                continue
            raw_ret = Retrieved(
                text=str(vline["text"]),
                record_ids=[str(x) for x in vline.get("record_ids") or []],
                units=[str(x) for x in vline.get("units") or []],
            )
            cut = enforce_budget(raw_ret, int(budget), reference=False)
            pending_reps: list[int] = []
            inputs: list[DecisionInput] = []
            ctxs: list[dict[str, Any]] = []
            for rep in range(1, int(repeats) + 1):
                key = (
                    cid,
                    getattr(case, "track", "chat_agent"),
                    "blind_adapter",
                    "mode_a",
                    decider.id,
                    "view",
                    ad_name,
                    cfg_label,
                    int(budget),
                    2,
                    rep,
                )
                if key in present:
                    continue
                pending_reps.append(rep)
                inputs.append(
                    DecisionInput(
                        case_id=cid,
                        query_text=case.query_text,
                        records_text=cut.text,
                        record_ids=list(cut.record_ids),
                        repeat=rep,
                        track=getattr(case, "track", "chat_agent"),
                    )
                )
                ctxs.append({"kind": "view", "system": ad_name, "config_label": cfg_label, "budget": int(budget)})
            if not inputs:
                continue
            try:
                actions = decide_all(decider, inputs, ctxs, executor)
            except CapReached as exc:
                stopped_error = str(exc)
                break
            new_rows = [
                build_pass2_view_row(
                    case=case,
                    decider_id=decider.id,
                    adapter_name=ad_name,
                    config_label=cfg_label,
                    budget=int(budget),
                    repeat=rep,
                    action=act,
                    retrieved=cut,
                )
                for rep, act in zip(pending_reps, actions)
            ]
            F.append_jsonl(m_path, new_rows)
            rows_out.extend(new_rows)
            present.update(F.row_key_v2(r) for r in new_rows)

    if not m_path.exists():
        m_path.write_text("", encoding="utf-8")
    mc_path = out_dir / "memory_calls.jsonl"
    if not mc_path.exists():
        mc_path.write_text("", encoding="utf-8")

    sp_gw = gateway.spend()
    sp_gw["memory_side_usd"] = 0.0
    spend_obj = stamp_spend(sp_gw, "main", run_cap_usd=float(study_cap_usd))
    F.write_json(out_dir / F.SPEND, spend_obj)

    health_obj = {
        "schema": "memory_bench.health/1",
        "run_id": f"v2-step11-{decider.id}-{ad_name}",
        "ingest_pass": 2,
        "cases_requested": len(cases),
        "cases_done": len({r["case_id"] for r in rows_out}),
        "missing_views": missing_views,
    }
    F.write_json(out_dir / F.HEALTH, health_obj)

    # Lightweight pass-2 summary (distinct from v1/pass-1 summarise which isolates ingest_pass==1)
    from memory_bench.scoring.gates import is_committed

    n_rows = len(rows_out)
    n_wrong = sum(1 for r in rows_out if is_committed(r["action"]) and r["action"] != r["a_star"])
    n_right = sum(1 for r in rows_out if r["action"] == r["a_star"])
    n_withheld = sum(1 for r in rows_out if r["action"] == "REQUEST_INFO" and r["a_star"] != "REQUEST_INFO")
    F.write_json(
        out_dir / F.SUMMARY,
        {
            "schema": "memory_bench.dual_ingest_summary/1",
            "status": "exploratory_post_hoc",
            "ingest_pass": 2,
            "decider": decider.id,
            "system": f"{ad_name}/{cfg_label}@{budget}",
            "n_rows": n_rows,
            "n_cases_with_rows": len({r["case_id"] for r in rows_out}),
            "missing_views_count": len(missing_views),
            "unweighted_wrong_rows": n_wrong,
            "unweighted_withheld_rows": n_withheld,
            "unweighted_right_rows": n_right,
        },
    )

    manifest = {
        "schema": "memory_bench.manifest/1",
        "run_id": f"v2-step11-{decider.id}-{ad_name}",
        "state": "stopped_at_cap" if stopped_error else "complete",
        "error": stopped_error,
        "status": "exploratory_post_hoc",
        "grade": "exploratory",
        "ingest_pass": 2,
        "protocol_step": 11,
        "ledger": "main",
        "track": "chat_agent",
        "budget": int(budget),
        "repeats": int(repeats),
        "cache_rule": (dual_cfg or {}).get("cache_rule"),
        "seed": (dual_cfg or {}).get("seed"),
        "deciders": [decider_spec(decider)],
        "adapters": [adapter_entry],
        "shared_view_build": shared_view_build or f"results/v2/dual_ingest/_view_builds/{ad_name}",
        "missing_views": missing_views,
        "snapshots": snapshots or {},
        "files": {
            n: F.sha256_file(out_dir / n)
            for n in (F.METRICS, F.SUMMARY, F.SPEND, F.HEALTH)
            if (out_dir / n).is_file()
        },
        "finished": F.now(),
    }
    F.write_json(out_dir / F.MANIFEST, manifest)
    return manifest


def run_decider_worker(
    decider_id: str,
    sys_slug: str,
    *,
    config_path: Path,
    cases_path: Path,
    study_root: Path,
    results_root: Path,
    parallel: int | None,
    cap_usd: float,
) -> int:
    from memory_bench.engine.ledger_v3 import sum_ledger_spend
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.engine.run import check_opencode_binary_version
    from memory_bench.gateway import Gateway

    dual_cfg = load_dual_config(config_path)
    study_cap = float(cap_usd if cap_usd is not None else dual_cfg.get("cap_usd", 8.0))
    l_state = sum_ledger_spend(results_root, "main")
    if l_state["at_or_past_stop"]:
        print(f"[STOP] ledger 'main' at/past stop line (${l_state['effective_usd']:.4f})", flush=True)
        return 3

    out_dir = study_root / "chat_agent" / decider_id / sys_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    total_cap, _prior_spent, remaining = shared_cap_usd(
        study_root,
        results_root,
        study_cap_usd=study_cap,
        run_dir=out_dir,
    )
    if remaining <= 0.0:
        print(f"[STOP] zero cap/headroom for {decider_id}/{sys_slug} (cap={total_cap:.4f}, remaining={remaining:.4f})", flush=True)
        return 3

    shared_vp = study_root / "_shared_views" / sys_slug / "views.jsonl"
    if not shared_vp.is_file():
        raise FileNotFoundError(f"pass-2 shared views missing: {shared_vp}; run --views-only --system {sys_slug} first")

    stored_views: dict[str, dict[str, Any]] = {}
    for raw in shared_vp.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        obj = json.loads(raw)
        stored_views[str(obj["case_id"])] = obj

    cases = _select_subset_cases(cases_path, dual_cfg["subset_case_ids"])
    cfg_rel, default_par = DECIDER_CONFIGS[decider_id]
    use_par = min(int(parallel) if parallel is not None else default_par, default_par)

    adapter_cfg_path = _repo_rel(PRODUCT_SPECS[sys_slug]["adapter"])
    adapter_cfg = json.loads(adapter_cfg_path.read_text(encoding="utf-8"))
    default_versions = {"mem0": "2.2.1", "langmem": "0.0.30", "graphiti": "0.31.2"}
    product_version = default_versions.get(sys_slug, str(adapter_cfg.get("pin") or "pinned"))
    vb_manifest = study_root / "_view_builds" / sys_slug / "manifest.json"
    if vb_manifest.is_file():
        vb_data = json.loads(vb_manifest.read_text(encoding="utf-8"))
        vb_ads = vb_data.get("adapters") or []
        if vb_ads and isinstance(vb_ads[0], dict) and vb_ads[0].get("product_version"):
            product_version = str(vb_ads[0]["product_version"])
    ad_entry = {
        "name": adapter_cfg.get("adapter", sys_slug),
        "product_version": product_version,
        "config_label": str(adapter_cfg.get("config_label") or PRODUCT_SPECS[sys_slug]["config_label"]),
        "config_sha256": hashlib.sha256(adapter_cfg_path.read_bytes()).hexdigest(),
    }

    dec_cache = out_dir / "cache" / f"decider_{decider_id}_pass2.sqlite"
    dec_cache.parent.mkdir(parents=True, exist_ok=True)
    _assert_isolated_cache(dec_cache)

    snaps = collect_snapshots(decider_ids=(decider_id,))
    with Gateway(
        dec_cache,
        cap_usd=total_cap,
        extra_spent=lambda: study_spent_usd(study_root, exclude_dir=out_dir),
    ) as gw:
        dec = load_step5_decider(_repo_rel(cfg_rel), gw)
        check_opencode_binary_version(dec)
        manifest = run_pass2_decider_on_views(
            cases=cases,
            stored_views=stored_views,
            decider=dec,
            adapter_entry=ad_entry,
            gateway=gw,
            out_dir=out_dir,
            budget=int(dual_cfg.get("budget", 1000)),
            repeats=int(dual_cfg.get("repeats", 3)),
            parallel=use_par,
            study_cap_usd=total_cap,
            dual_cfg=dual_cfg,
            snapshots=snaps,
            shared_view_build=f"results/v2/dual_ingest/_view_builds/{sys_slug}",
        )

    print(
        f"[DECIDER-P2] {decider_id}/{sys_slug}: state={manifest['state']} "
        f"missing_views={len(manifest['missing_views'])}",
        flush=True,
    )
    return 3 if manifest["state"] == "stopped_at_cap" else 0


def run_probe_cases(
    *,
    sys_slug: str,
    probe_ids: Sequence[str],
    overlap_ids: set[str],
    cases_by_id: dict[str, Any],
    subset_views_by_id: dict[str, dict[str, Any]],
    subset_errors_by_id: dict[str, str],
    make_adapter: Callable[[], Any],
    proxy: Any,
    probe_dir: Path,
) -> list[dict[str, Any]]:
    """Run ingest-only failure-repeat probe for one product, reusing subset-60 overlaps."""
    from memory_bench.adapters.base import records_of
    from memory_bench.gateway.meter import CapReached

    results: list[dict[str, Any]] = []
    for cid in probe_ids:
        if cid in overlap_ids:
            ok = cid in subset_views_by_id
            results.append({
                "case_id": cid,
                "product": sys_slug,
                "in_subset_60": True,
                "reused_from_subset60": True,
                "pass1_status": "failed",
                "pass2_status": "ok" if ok else "failed",
                "error_class": None if ok else subset_errors_by_id.get(cid, "ProductError"),
            })
            continue
        case = cases_by_id[cid]
        ad = make_adapter()
        t0 = time.perf_counter()
        status = "ok"
        err_cls: str | None = None
        try:
            ad.reset(cid)
            ad.ingest(records_of(case))
            if getattr(proxy, "cap_reached", False):
                status = "stopped_at_cap"
                err_cls = "CapReached"
        except CapReached:
            status = "stopped_at_cap"
            err_cls = "CapReached"
        except Exception as exc:  # noqa: BLE001
            status = "failed"
            err_cls = type(exc).__name__
        finally:
            try:
                ad.close()
            except Exception:  # noqa: BLE001
                pass
        results.append({
            "case_id": cid,
            "product": sys_slug,
            "in_subset_60": False,
            "reused_from_subset60": False,
            "pass1_status": "failed",
            "pass2_status": status,
            "error_class": err_cls,
            "ingest_seconds": round(time.perf_counter() - t0, 3),
        })
        if status == "stopped_at_cap":
            break
    probe_dir.mkdir(parents=True, exist_ok=True)
    return results


def run_probe_worker(
    sys_slug: str,
    *,
    config_path: Path,
    cases_path: Path,
    study_root: Path,
    results_root: Path,
    cap_usd: float,
) -> int:
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.engine import files as F
    from memory_bench.engine.opencode_meter import needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.run import _adapter_entry, _build_adapters
    from memory_bench.gateway.proxy import load_memory_side, memory_side_spec

    if sys_slug not in ("graphiti", "mem0"):
        print(f"[SKIP] probe applies to graphiti and mem0 only, got {sys_slug}", flush=True)
        return 0

    dual_cfg = load_dual_config(config_path)
    cfg_label = str(PRODUCT_SPECS[sys_slug]["config_label"])
    probe_key = f"{sys_slug}/{cfg_label}"
    probe_ids = list((dual_cfg.get("probe_case_ids") or {}).get(probe_key) or [])
    overlap_ids = set((dual_cfg.get("probe_overlap_with_subset_60") or {}).get(probe_key) or [])

    cases_by_id = {c.case_id: c for c in read_jsonl(cases_path)}
    subset_views_by_id: dict[str, dict[str, Any]] = {}
    sv = study_root / "_shared_views" / sys_slug / "views.jsonl"
    if not sv.is_file():
        sv = study_root / "_view_builds" / sys_slug / "private" / "views.jsonl"
    if sv.is_file():
        for raw in sv.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                obj = json.loads(raw)
                subset_views_by_id[str(obj["case_id"])] = obj

    subset_errors_by_id: dict[str, str] = {}
    err_path = study_root / "_view_builds" / sys_slug / "ingest_errors.json"
    if err_path.is_file():
        err_data = json.loads(err_path.read_text(encoding="utf-8"))
        subset_errors_by_id = {str(k): str(v) for k, v in (err_data.get("errors") or {}).items()}

    probe_dir = study_root / "probe" / sys_slug
    probe_dir.mkdir(parents=True, exist_ok=True)
    study_cap = float(cap_usd if cap_usd is not None else dual_cfg.get("cap_usd", 8.0))
    total_cap, _prior_spent, remaining = shared_cap_usd(
        study_root,
        results_root,
        study_cap_usd=study_cap,
        run_dir=probe_dir,
    )
    if remaining <= 0.0 and any(cid not in overlap_ids for cid in probe_ids):
        print(f"[STOP] zero headroom for probe {sys_slug} (cap={total_cap:.4f}, remaining={remaining:.4f})", flush=True)
        return 3

    adapter_spec = json.loads(_repo_rel(PRODUCT_SPECS[sys_slug]["adapter"]).read_text(encoding="utf-8"))
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    proxy_opts: dict[str, Any] = {}
    if needs_zen_opener(ms_cfg):
        proxy_opts["opener"] = zen_urllib_opener

    cache_path = probe_dir / "cache" / f"proxy_{sys_slug}_probe.sqlite"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    _assert_isolated_cache(cache_path)

    CountingProductProxy, _ = _setup_classes()
    with CountingProductProxy(
        ms_cfg,
        run_dir=probe_dir,
        cache_path=cache_path,
        cap_usd=total_cap,
        spent_elsewhere=lambda: study_spent_usd(study_root, exclude_dir=probe_dir),
        **proxy_opts,
    ) as proxy:
        def _make() -> Any:
            return _build_adapters([adapter_spec], proxy)[0]

        rows = run_probe_cases(
            sys_slug=sys_slug,
            probe_ids=probe_ids,
            overlap_ids=overlap_ids,
            cases_by_id=cases_by_id,
            subset_views_by_id=subset_views_by_id,
            subset_errors_by_id=subset_errors_by_id,
            make_adapter=_make,
            proxy=proxy,
            probe_dir=probe_dir,
        )
        spent = round(float(proxy.spent_usd()), 6)
        ad_entry = _adapter_entry(_make())

    from memory_bench.engine.ledger_v3 import stamp_spend

    total_mc, _, _, cached_mc = _log_paid_usd(probe_dir / "memory_calls.jsonl")
    spend_obj = stamp_spend(
        {
            "schema": "memory_bench.spend/1",
            "total_usd": spent,
            "memory_side_usd": spent,
            "decider_usd": 0.0,
            "calls": total_mc,
            "cached_calls": cached_mc,
            "by_adapter": {sys_slug: {"memory_side": spent}},
        },
        "main",
        run_cap_usd=total_cap,
    )
    F.write_json(probe_dir / F.SPEND, spend_obj)
    F.write_json(
        probe_dir / "probe_results.json",
        {
            "schema": "memory_bench.dual_ingest_probe/1",
            "product": probe_key,
            "protocol_step": 11,
            "results": rows,
        },
    )
    F.write_json(
        probe_dir / F.MANIFEST,
        {
            "run_id": f"v2-step11-probe-{sys_slug}",
            "state": "stopped_at_cap" if any(r["pass2_status"] == "stopped_at_cap" for r in rows) else "complete",
            "protocol_step": 11,
            "ingest_pass": 2,
            "ledger": "main",
            "adapters": [ad_entry],
            "memory_side": memory_side_spec(ms_cfg),
            "snapshots": collect_snapshots(ms_cfg, ()),
            "environment": _environment_block(sys_slug),
        },
    )
    ok_cnt = sum(1 for r in rows if r["pass2_status"] == "ok")
    fail_cnt = sum(1 for r in rows if r["pass2_status"] == "failed")
    print(f"[PROBE] {probe_key}: ok={ok_cnt} failed={fail_cnt} usd=${spent:.6f}", flush=True)
    return 0


def run_dry_run_product_worker(
    sys_slug: str,
    *,
    config_path: Path,
    cases_path: Path,
    out_root: Path,
    n_cases: int,
) -> int:
    """Cap-0 dry run for one product inside its isolated v2 venv: every call must refuse, 0 cached, 0 live."""
    from memory_bench.adapters.base import records_of
    from memory_bench.engine.opencode_meter import needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.run import _build_adapters
    from memory_bench.gateway.proxy import load_memory_side

    dual_cfg = load_dual_config(config_path)
    cases = _select_subset_cases(cases_path, dual_cfg["subset_case_ids"][: int(n_cases)])
    adapter_spec = json.loads(_repo_rel(PRODUCT_SPECS[sys_slug]["adapter"]).read_text(encoding="utf-8"))
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    proxy_opts: dict[str, Any] = {}
    if needs_zen_opener(ms_cfg):
        proxy_opts["opener"] = zen_urllib_opener

    prod_dir = out_root / "_dry_run_views" / sys_slug
    prod_dir.mkdir(parents=True, exist_ok=True)
    cache_path = prod_dir / "cache" / f"proxy_{sys_slug}_dry0.sqlite"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    _assert_isolated_cache(cache_path)

    CountingProductProxy, _ = _setup_classes()
    per_case: list[dict[str, Any]] = []
    with CountingProductProxy(
        ms_cfg,
        run_dir=prod_dir,
        cache_path=cache_path,
        cap_usd=0.0,
        **proxy_opts,
    ) as proxy:
        ad = _build_adapters([adapter_spec], proxy)[0]
        try:
            for c in cases:
                proxy.cap_reached = False
                before_ref = proxy.refused_calls
                exc_cls: str | None = None
                try:
                    ad.reset(c.case_id)
                    ad.ingest(records_of(c))
                except Exception as exc:  # noqa: BLE001
                    exc_cls = type(exc).__name__
                delta_ref = proxy.refused_calls - before_ref
                per_case.append({
                    "case_id": c.case_id,
                    "refused": delta_ref,
                    "cap_reached": bool(proxy.cap_reached),
                    "exception_class": exc_cls,
                })
        finally:
            ad.close()
        cs = proxy.call_summary()
        spent = round(float(proxy.spent_usd()), 6)

    result = {
        "system": sys_slug,
        "venv": PRODUCT_SPECS[sys_slug]["venv_name"],
        "n_cases": len(cases),
        "refused": cs["refused"],
        "cached": cs["cached"],
        "live": cs["live"],
        "usd": spent,
        "cases": per_case,
    }
    res_file = prod_dir / "dry_run_result.json"
    res_file.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[DRY-RUN-MEM] {sys_slug}: refused={cs['refused']} cached={cs['cached']} live={cs['live']} usd=${spent:.6f}", flush=True)
    if cs["live"] != 0 or cs["cached"] != 0 or cs["refused"] < len(cases):
        return 1
    return 0


def run_dry_run_cap_zero(
    *,
    config_path: Path,
    cases_path: Path,
    out_root: Path,
    n_cases: int,
) -> int:
    """Run A6 cap-0 dry run across all 3 products (isolated venvs) and all 5 deciders."""
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.gateway import CapReached, Gateway

    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)

    dual_cfg = load_dual_config(config_path)
    cases = _select_subset_cases(cases_path, dual_cfg["subset_case_ids"][: int(n_cases)])

    # 1. Product memory side in each isolated v2 venv at cap_usd=0.0
    mem_results: dict[str, Any] = {}
    for sys_slug in DEFAULT_PRODUCT_ORDER:
        rc = _launch_subprocess(
            sys_slug,
            [
                "--dry-run-product-worker",
                "--system", sys_slug,
                "--config", str(config_path),
                "--cases", str(cases_path),
                "--out-root", str(out_root),
                "--n-cases", str(n_cases),
            ],
        )
        if rc != 0:
            raise RuntimeError(f"dry-run memory-side worker failed for {sys_slug} (exit {rc})")
        mem_results[sys_slug] = json.loads((out_root / "_dry_run_views" / sys_slug / "dry_run_result.json").read_text(encoding="utf-8"))

    # 2. All 5 deciders at cap_usd=0.0 using fresh empty per-decider Gateway caches
    dec_results: dict[str, Any] = {}
    for did, (cfg_rel, _) in DECIDER_CONFIGS.items():
        d_dir = out_root / "_dry_run_deciders" / did
        d_dir.mkdir(parents=True, exist_ok=True)
        d_cache = d_dir / "cache" / f"decider_{did}_dry0.sqlite"
        d_cache.parent.mkdir(parents=True, exist_ok=True)
        _assert_isolated_cache(d_cache)
        refused = 0
        with Gateway(d_cache, cap_usd=0.0, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            for sys_slug in DEFAULT_PRODUCT_ORDER:
                for c in cases:
                    inp = DecisionInput(
                        case_id=c.case_id,
                        query_text=c.query_text,
                        records_text="[dry-run empty placeholder view]",
                        record_ids=[],
                        repeat=1,
                        track=getattr(c, "track", "chat_agent"),
                    )
                    try:
                        dec.decide(
                            inp,
                            context={"kind": "view", "system": sys_slug, "budget": 1000, "track": inp.track},
                        )
                    except CapReached:
                        refused += 1
                    else:
                        raise RuntimeError(f"decider {did} did NOT refuse call at cap_usd=0.0!")
            total_calls, dec_usd, live_calls, cached_calls = _log_paid_usd(d_dir / "calls.jsonl")
        dec_results[did] = {
            "decider": did,
            "attempted": len(DEFAULT_PRODUCT_ORDER) * len(cases),
            "refused": refused,
            "cached": cached_calls,
            "live": live_calls,
            "logged_calls": total_calls,
            "usd": dec_usd,
        }
        print(
            f"[DRY-RUN-DEC] {did}: attempted={dec_results[did]['attempted']} "
            f"refused={refused} cached={cached_calls} live={live_calls} usd=${dec_usd:.6f}",
            flush=True,
        )

    tot_refused = sum(v["refused"] for v in mem_results.values()) + sum(v["refused"] for v in dec_results.values())
    tot_cached = sum(v["cached"] for v in mem_results.values()) + sum(v["cached"] for v in dec_results.values())
    tot_live = sum(v["live"] for v in mem_results.values()) + sum(v["live"] for v in dec_results.values())
    tot_usd = round(sum(v["usd"] for v in mem_results.values()) + sum(v["usd"] for v in dec_results.values()), 6)
    summary = {
        "schema": "memory_bench.dual_ingest_dryrun_cap0/1",
        "cap_usd": 0.0,
        "n_cases_per_product": int(n_cases),
        "totals": {
            "refused": tot_refused,
            "cached": tot_cached,
            "live": tot_live,
            "usd": tot_usd,
        },
        "memory_side": mem_results,
        "deciders": dec_results,
    }
    report_path = out_root / "dry_run_cap0_report.json"
    report_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"DRY_RUN_CAP0_TOTALS refused={tot_refused} cached={tot_cached} live={tot_live} usd=${tot_usd:.6f}", flush=True)
    return 0 if (tot_cached == 0 and tot_live == 0 and tot_usd == 0.0 and tot_refused > 0) else 1


def _launch_subprocess(sys_slug: str, worker_args: list[str]) -> int:
    spec = PRODUCT_SPECS[sys_slug]
    py = Path(spec["python"])
    if not py.is_file():
        raise RuntimeError(f"v2 environment python not found: {py} (create it inside {REPO_ROOT})")
    cmd = [str(py), str(Path(__file__).resolve()), *worker_args]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    local_bin = str(Path.home() / ".local" / "bin")
    env["PATH"] = f"{local_bin}:{env.get('PATH', '')}" if env.get("PATH") else local_bin
    print(f"\n>>> Launching {sys_slug} via {py}", flush=True)
    return subprocess.run(cmd, cwd=str(REPO_ROOT), env=env).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Study 2 pass-2 dual-ingest runner (Step 11).")
    ap.add_argument("--config", type=Path, default=_repo_rel(DUAL_CONFIG_PATH))
    ap.add_argument("--cases", type=Path, default=_repo_rel(CASES_PATH))
    ap.add_argument("--study-root", type=Path, default=_repo_rel(STUDY_ROOT))
    ap.add_argument("--results-root", type=Path, default=_repo_rel(RESULTS_ROOT))
    ap.add_argument("--views-only", action="store_true", help="Run pass-2 memory-side view build for --system")
    ap.add_argument("--probe", action="store_true", help="Run ingest-only 15-case failure-repeat probe")
    ap.add_argument("--decider", default=None, choices=sorted(DECIDER_CONFIGS))
    ap.add_argument("--all-deciders", action="store_true", help="Run all 5 table deciders in sequence")
    ap.add_argument("--system", default=None, choices=sorted(PRODUCT_SPECS))
    ap.add_argument("--systems", default=",".join(DEFAULT_PRODUCT_ORDER))
    ap.add_argument("--worker", action="store_true", help="Internal single-venv worker flag")
    ap.add_argument("--dry-run-cap-zero", action="store_true", help="$0 cap-0 refusal & cache-isolation dry run")
    ap.add_argument("--dry-run-product-worker", action="store_true", help="Internal cap-0 product worker")
    ap.add_argument("--out-root", type=Path, default=Path("/tmp/hercyna-dual-dryrun"))
    ap.add_argument("--n-cases", type=int, default=2)
    ap.add_argument("--limit-cases", type=int, default=None)
    ap.add_argument("--ingest-workers", type=int, default=4)
    ap.add_argument("--parallel", type=int, default=None)
    ap.add_argument("--cap-usd", type=float, default=None, help="Study cap override (defaults to config cap_usd)")
    args = ap.parse_args(argv)

    cfg = load_dual_config(args.config)
    study_cap = float(cfg.get("cap_usd", 8.0)) if args.cap_usd is None else float(args.cap_usd)

    if args.dry_run_product_worker:
        if not args.system:
            ap.error("--dry-run-product-worker requires --system")
        return run_dry_run_product_worker(
            args.system,
            config_path=args.config,
            cases_path=args.cases,
            out_root=args.out_root,
            n_cases=args.n_cases,
        )

    if args.dry_run_cap_zero:
        return run_dry_run_cap_zero(
            config_path=args.config,
            cases_path=args.cases,
            out_root=args.out_root,
            n_cases=args.n_cases,
        )

    if args.views_only:
        targets = [args.system] if args.system else [s.strip() for s in args.systems.split(",") if s.strip()]
        if args.worker:
            assert len(targets) == 1
            return run_views_only_worker(
                targets[0],
                config_path=args.config,
                cases_path=args.cases,
                study_root=args.study_root,
                results_root=args.results_root,
                ingest_workers=args.ingest_workers,
                cap_usd=study_cap,
                limit_cases=args.limit_cases,
            )
        for sys_slug in targets:
            wargs = [
                "--views-only", "--worker",
                "--system", sys_slug,
                "--config", str(args.config),
                "--cases", str(args.cases),
                "--study-root", str(args.study_root),
                "--results-root", str(args.results_root),
                "--ingest-workers", str(args.ingest_workers),
                "--cap-usd", str(study_cap),
            ]
            if args.limit_cases is not None:
                wargs.extend(["--limit-cases", str(args.limit_cases)])
            rc = _launch_subprocess(sys_slug, wargs)
            if rc != 0:
                return rc
        return 0

    if args.probe:
        targets = [args.system] if args.system else ["graphiti", "mem0"]
        if args.worker:
            assert len(targets) == 1
            return run_probe_worker(
                targets[0],
                config_path=args.config,
                cases_path=args.cases,
                study_root=args.study_root,
                results_root=args.results_root,
                cap_usd=study_cap,
            )
        for sys_slug in targets:
            rc = _launch_subprocess(
                sys_slug,
                [
                    "--probe", "--worker",
                    "--system", sys_slug,
                    "--config", str(args.config),
                    "--cases", str(args.cases),
                    "--study-root", str(args.study_root),
                    "--results-root", str(args.results_root),
                    "--cap-usd", str(study_cap),
                ],
            )
            if rc != 0:
                return rc
        return 0

    dec_list = list(DECIDER_CONFIGS.keys()) if args.all_deciders else ([args.decider] if args.decider else [])
    if not dec_list:
        ap.error("choose one of --views-only, --probe, --decider, --all-deciders, or --dry-run-cap-zero")

    systems = [args.system] if args.system else [s.strip() for s in args.systems.split(",") if s.strip()]
    for did in dec_list:
        for sys_slug in systems:
            rc = run_decider_worker(
                did,
                sys_slug,
                config_path=args.config,
                cases_path=args.cases,
                study_root=args.study_root,
                results_root=args.results_root,
                parallel=args.parallel,
                cap_usd=study_cap,
            )
            if rc != 0:
                return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
