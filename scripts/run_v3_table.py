#!/usr/bin/env python3
"""Study 3 Build-1 table runner (Spec section 1 & Step 2/4, isolated ledger `v3`).

Executes Study 3 Build 1 on `protocol/v3.json` across the 8 memory systems:
- baselines: bm25, recent, empty (no proxy)
- dense embeddings: dense_raw, hybrid_bm25_dense (proxy)
- products: mem0 (.venv-mem0), langmem (.venv-langmem), graphiti (.venv-graphiti) (proxy)

All caches live strictly under `results/v3/cache/` (never results/v1, results/v2, or results/cache).
All spend shares ledger `v3` (`cap_usd = 106.0`, `stop_usd = 95.7`) via `ledger_v4`.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

PROTOCOL_PATH = "protocol/v3.json"
CASES_PATH = "data/v3/chat_agent/build1_cases.jsonl"
MEMORY_SIDE_PATH = "configs/v2/memory-side/opencode-deepseek-v4.1-flash-bge-m3.json"
RESULTS_V3_ROOT = "results/v3"
TABLE_ROOT = "results/v3/table/chat_agent"

TRACKED_PACKAGES = ("mem0ai", "langmem", "graphiti-core")

SYSTEM_SPECS: dict[str, dict[str, Any]] = {
    "bm25": {
        "adapter": "bm25",
        "adapter_file": None,
        "uses_proxy": False,
        "venv_name": "venv",
        "python": str(REPO_ROOT / ".venv" / "bin" / "python"),
        "proxy_cache": None,
    },
    "recent": {
        "adapter": "recent",
        "adapter_file": None,
        "uses_proxy": False,
        "venv_name": "venv",
        "python": str(REPO_ROOT / ".venv" / "bin" / "python"),
        "proxy_cache": None,
    },
    "empty": {
        "adapter": "empty",
        "adapter_file": None,
        "uses_proxy": False,
        "venv_name": "venv",
        "python": str(REPO_ROOT / ".venv" / "bin" / "python"),
        "proxy_cache": None,
    },
    "dense_raw": {
        "adapter": "dense_raw",
        "adapter_file": None,
        "uses_proxy": True,
        "venv_name": "venv",
        "python": str(REPO_ROOT / ".venv" / "bin" / "python"),
        "proxy_cache": "results/v3/cache/proxy_dense_b1.sqlite",
    },
    "hybrid_bm25_dense": {
        "adapter": "hybrid_bm25_dense",
        "adapter_file": None,
        "uses_proxy": True,
        "venv_name": "venv",
        "python": str(REPO_ROOT / ".venv" / "bin" / "python"),
        "proxy_cache": "results/v3/cache/proxy_dense_b1.sqlite",
    },
    "mem0": {
        "adapter": "configs/v2/adapters/mem0-k25.json",
        "adapter_file": ("mem0/k25", "configs/v2/adapters/mem0-k25.json"),
        "uses_proxy": True,
        "venv_name": "venv-mem0",
        "python": str(REPO_ROOT / ".venv-mem0" / "bin" / "python"),
        "proxy_cache": "results/v3/cache/proxy_mem0_b1.sqlite",
    },
    "langmem": {
        "adapter": "configs/v2/adapters/langmem-c25.json",
        "adapter_file": ("langmem/c25", "configs/v2/adapters/langmem-c25.json"),
        "uses_proxy": True,
        "venv_name": "venv-langmem",
        "python": str(REPO_ROOT / ".venv-langmem" / "bin" / "python"),
        "proxy_cache": "results/v3/cache/proxy_langmem_b1.sqlite",
    },
    "graphiti": {
        "adapter": "configs/v2/adapters/graphiti-e25.json",
        "adapter_file": ("graphiti/e25", "configs/v2/adapters/graphiti-e25.json"),
        "uses_proxy": True,
        "venv_name": "venv-graphiti",
        "python": str(REPO_ROOT / ".venv-graphiti" / "bin" / "python"),
        "proxy_cache": "results/v3/cache/proxy_graphiti_b1.sqlite",
    },
}

DEFAULT_SYSTEM_ORDER = (
    "bm25",
    "recent",
    "empty",
    "dense_raw",
    "hybrid_bm25_dense",
    "mem0",
    "langmem",
    "graphiti",
)

PROXY_SYSTEMS = ("dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti")
PRODUCT_SYSTEMS = ("mem0", "langmem", "graphiti")

DECIDER_CONFIGS: dict[str, tuple[str, int]] = {
    "haiku-5-5": ("configs/v3/deciders/haiku-5-5.json", 8),
    "opencode-deepseek-v4.1-flash": ("configs/v3/deciders/opencode-deepseek-v4.1-flash.json", 4),
    "opencode-glm-5.3-flash": ("configs/v3/deciders/opencode-glm-5.3-flash.json", 4),
    "opencode-minimax-m3": ("configs/v3/deciders/opencode-minimax-m3.json", 4),
    "opencode-qwen3.8-flash": ("configs/v3/deciders/opencode-qwen3.8-flash.json", 4),
}


def _repo_rel(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (REPO_ROOT / p)


def _installed_packages() -> dict[str, str]:
    out: dict[str, str] = {}
    for pkg in TRACKED_PACKAGES:
        try:
            out[pkg] = importlib_metadata.version(pkg)
        except importlib_metadata.PackageNotFoundError:
            out[pkg] = "not_installed"
    return out


def _environment_block(sys_slug: str, *, step: int = 2) -> dict[str, Any]:
    from memory_bench.engine import files as F

    spec = SYSTEM_SPECS[sys_slug]
    return {
        "python_version": platform.python_version(),
        "venv_name": str(spec["venv_name"]),
        "packages": _installed_packages(),
        "table_runner": "scripts/run_v3_table.py",
        "table_runner_sha256": F.sha256_file(Path(__file__).resolve()),
        "ledger_module": "ledger_v4",
        "ledger": "v3",
        "protocol_step": step,
    }


def _launch_in_venv(sys_slug: str, args: list[str]) -> int:
    py = Path(SYSTEM_SPECS[sys_slug]["python"])
    if not py.is_file():
        raise RuntimeError(f"missing isolated venv interpreter for {sys_slug}: {py}")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_ROOT)
    proc = subprocess.run([str(py), __file__, *args], cwd=str(REPO_ROOT), env=env)
    return int(proc.returncode)


def _log_paid_usd(path: Path) -> tuple[int, float, int, int]:
    if not path.is_file():
        return 0, 0.0, 0, 0
    total = live = cached = 0
    usd = 0.0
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
    """Record model_id, snapshot_date, and OpenCode binary version per Spec A5."""
    oc_ver = _detect_opencode_version()
    ms = ms_cfg if ms_cfg is not None else json.loads(_repo_rel(MEMORY_SIDE_PATH).read_text(encoding="utf-8"))
    dec_snaps: dict[str, Any] = {}
    for did in list(decider_ids or DECIDER_CONFIGS.keys()):
        cfg_rel, _ = DECIDER_CONFIGS[did]
        cfg = json.loads(_repo_rel(cfg_rel).read_text(encoding="utf-8"))
        dec_snaps[did] = {
            "model_id": cfg.get("model"),
            "snapshot_date": cfg.get("snapshot_date"),
            "transport": cfg.get("transport"),
            "opencode_version": oc_ver if cfg.get("transport") == "opencode_cli" else None,
        }
    return {
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "memory_side": {
            "id": ms.get("id"),
            "chat_model": (ms.get("chat") or {}).get("model"),
            "chat_snapshot_date": ((ms.get("chat") or {}).get("price") or {}).get("as_of"),
            "embeddings_model": (ms.get("embeddings") or {}).get("model"),
            "embeddings_snapshot_date": ((ms.get("embeddings") or {}).get("price") or {}).get("as_of"),
            "opencode_version": oc_ver,
        },
        "deciders": dec_snaps,
    }


def _stamp_v3_run_files(
    run_dir: Path,
    sys_slug: str,
    decider_id: str,
    *,
    run_cap_usd: float,
    step: int = 2,
) -> None:
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v4 import V3_CAP_USD, V3_LEDGER, V3_STOP_USD, stamp_v3_spend

    sp_path = run_dir / F.SPEND
    if sp_path.is_file():
        F.write_json(sp_path, stamp_v3_spend(F.read_json(sp_path), run_cap_usd=run_cap_usd))
    m_path = run_dir / F.MANIFEST
    if m_path.is_file():
        manifest = F.read_json(m_path)
        manifest["ledger"] = V3_LEDGER
        manifest["v3_cap_usd"] = V3_CAP_USD
        manifest["v3_stop_usd"] = V3_STOP_USD
        manifest["environment"] = _environment_block(sys_slug, step=step)
        manifest["snapshots"] = collect_snapshots(decider_ids=[decider_id])
        if isinstance(manifest.get("files"), dict) and sp_path.is_file():
            manifest["files"][F.SPEND] = F.sha256_file(sp_path)
        F.write_json(m_path, manifest)


def run_views_worker(
    sys_slug: str,
    *,
    cases_path: str | Path = CASES_PATH,
    table_root: str | Path = TABLE_ROOT,
    results_v3_root: str | Path = RESULTS_V3_ROOT,
    ingest_workers: int = 2,
    cap_usd: float | None = None,
) -> int:
    """Build canonical Build-1 shared product views cleanly into `_shared_views/<sys_slug>/views.jsonl`."""
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.engine import files as F
    from memory_bench.engine.audit import audit_views
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        stamp_v3_spend,
        sum_v3_ledger_spend,
    )
    from memory_bench.engine.opencode_meter import needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.proxy_v3 import BillingHalted, V3ProductProxy
    from memory_bench.engine.run import _Health, _adapter_entry, _build_adapters
    from memory_bench.engine.views import ViewStore, view_stage, views_path
    from memory_bench.gateway.proxy import load_memory_side, memory_side_spec

    spec = SYSTEM_SPECS[sys_slug]
    if sys_slug not in PRODUCT_SYSTEMS:
        raise ValueError(f"--views-only applies to {PRODUCT_SYSTEMS}, got {sys_slug!r}")

    v3_root = _repo_rel(results_v3_root)
    t_root = _repo_rel(table_root)
    l_state = sum_v3_ledger_spend(v3_root)
    if l_state["at_or_past_stop"]:
        print(f"[STOP] ledger 'v3' at/past stop line (${l_state['effective_usd']:.4f})", flush=True)
        return 3

    run_dir = t_root / "_view_builds" / sys_slug
    run_dir.mkdir(parents=True, exist_ok=True)
    eff_cap, _prior, remaining = shared_v3_cap_usd(v3_root, run_dir=run_dir, cap_override_usd=cap_usd)
    cases = list(read_jsonl(_repo_rel(cases_path)))
    adapter_spec = json.loads(_repo_rel(spec["adapter"]).read_text(encoding="utf-8"))
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    cache_path = _repo_rel(spec["proxy_cache"])
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    assert_v3_isolated_cache(cache_path, repo_root=REPO_ROOT)

    proxy_opts = {"opener": zen_urllib_opener} if needs_zen_opener(ms_cfg) else {}
    run_id = f"v3-b1-views-{sys_slug}"
    billing_error: str | None = None
    with V3ProductProxy(ms_cfg, run_dir=run_dir, cache_path=cache_path, cap_usd=remaining, **proxy_opts) as proxy:
        ad = _build_adapters([adapter_spec], proxy)[0]
        entry = _adapter_entry(ad)
        expect = {(ad.name, ad.config_label): (entry["config_sha256"], entry["product_version"])}
        store = ViewStore(views_path(run_dir), expect, str(ms_cfg["id"]))
        health = _Health([ad])
        F.write_json(run_dir / F.MANIFEST, {
            "run_id": run_id,
            "state": "running",
            "ledger": V3_LEDGER,
            "memory_side": memory_side_spec(ms_cfg),
            "environment": _environment_block(sys_slug),
        })

        def _prog() -> None:
            F.append_jsonl(run_dir / F.TIMINGS, health.take_timings())
            mem = proxy.spend()
            spent = round(float(proxy.spent_usd()), 6)
            total_mc, _, _, cached_mc = _log_paid_usd(run_dir / "memory_calls.jsonl")
            F.write_json(run_dir / F.SPEND, stamp_v3_spend({
                "schema": "memory_bench.spend/1",
                "total_usd": spent,
                "memory_side_usd": spent,
                "decider_usd": 0.0,
                "calls": total_mc,
                "cached_calls": cached_mc,
                "by_adapter": {ad.name: dict(mem.get(ad.name, {}))},
            }, run_cap_usd=remaining))
            F.write_json(run_dir / F.HEALTH, health.report(run_id, {}))

        try:
            view_stage(
                cases,
                [(adapter_spec, ad)],
                proxy,
                store,
                health,
                ingest_workers,
                budget=1000,
                make_adapter=lambda s: _build_adapters([s], proxy)[0],
                done=lambda cid, a: False,
                progress=_prog,
                expect=expect,
            )
        except BillingHalted as exc:
            billing_error = str(exc)
        _prog()

    mc_path = run_dir / "memory_calls.jsonl"
    if not mc_path.exists():
        mc_path.write_text("", encoding="utf-8")
    if billing_error is not None:
        F.write_json(run_dir / F.MANIFEST, {
            "run_id": run_id,
            "state": "halted_billing",
            "error": billing_error,
            "ledger": V3_LEDGER,
            "cap_usd": eff_cap,
            "snapshots": collect_snapshots(ms_cfg, decider_ids=[]),
            "environment": _environment_block(sys_slug),
        })
        print(f"[BILLING HALT] {sys_slug}: {billing_error}", flush=True)
        return 4
    audit_res = audit_views(run_dir, write=True, seal_manifest=False)
    n_bad = int(audit_res.get("views_with_failed_call", -1))
    n_checked = int(audit_res.get("views_checked", 0))
    F.write_json(run_dir / F.MANIFEST, {
        "run_id": run_id,
        "state": "complete" if n_bad == 0 else "failed",
        "ledger": V3_LEDGER,
        "cap_usd": eff_cap,
        "views_checked": n_checked,
        "views_flagged": n_bad,
        "snapshots": collect_snapshots(ms_cfg, decider_ids=[]),
        "environment": _environment_block(sys_slug),
    })
    if n_bad != 0:
        return 1
    shared_dir = t_root / "_shared_views" / sys_slug
    shared_dir.mkdir(parents=True, exist_ok=True)
    tmp = (shared_dir / "views.jsonl").with_suffix(".jsonl.tmp")
    shutil.copyfile(views_path(run_dir), tmp)
    tmp.replace(shared_dir / "views.jsonl")
    print(f"[V3 SHARED VIEWS] {sys_slug}: {n_checked}/{len(cases)} -> {shared_dir / 'views.jsonl'}", flush=True)
    return 0


def run_worker(
    decider_id: str,
    sys_slug: str,
    *,
    cases_path: str | Path = CASES_PATH,
    protocol_path: str | Path | None = PROTOCOL_PATH,
    table_root: str | Path = TABLE_ROOT,
    results_v3_root: str | Path = RESULTS_V3_ROOT,
    parallel: int | None = None,
    ingest_workers: int = 2,
    cap_usd: float | None = None,
) -> int:
    """Execute one `(decider_id, sys_slug)` cell for Study 3 Build 1 using frozen `engine.run` + `ledger_v4`."""
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.deciders.transports import urllib_opener
    from memory_bench.engine import RunConfig, files as F, run
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        sum_v3_ledger_spend,
    )
    from memory_bench.engine.opencode_meter import load_step5_decider, needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.proxy_v3 import is_billing_error_exception, make_billing_guard_opener
    from memory_bench.engine.views import views_path
    from memory_bench.gateway import Gateway
    from memory_bench.gateway.proxy import load_memory_side

    cfg_rel, def_par = DECIDER_CONFIGS[decider_id]
    use_parallel = min(parallel if parallel is not None else def_par, def_par)
    spec = SYSTEM_SPECS[sys_slug]
    v3_root = _repo_rel(results_v3_root)
    l_state = sum_v3_ledger_spend(v3_root)
    if l_state["at_or_past_stop"]:
        print(f"[STOP] ledger 'v3' at/past stop line (${l_state['effective_usd']:.4f})", flush=True)
        return 3

    run_dir = _repo_rel(table_root) / decider_id / sys_slug
    run_dir.mkdir(parents=True, exist_ok=True)
    eff_cap, _prior, remaining = shared_v3_cap_usd(v3_root, run_dir=run_dir, cap_override_usd=cap_usd)

    dec_cache = _repo_rel(f"results/v3/cache/decider_{decider_id}_b1.sqlite")
    dec_cache.parent.mkdir(parents=True, exist_ok=True)
    assert_v3_isolated_cache(dec_cache, repo_root=REPO_ROOT)

    proxy_cache = None
    if spec["proxy_cache"] is not None:
        proxy_cache = _repo_rel(spec["proxy_cache"])
        proxy_cache.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(proxy_cache, repo_root=REPO_ROOT)

    shared_vp = _repo_rel(table_root) / "_shared_views" / sys_slug / "views.jsonl"
    if sys_slug in PRODUCT_SYSTEMS and not views_path(run_dir).is_file() and shared_vp.is_file():
        views_path(run_dir).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(shared_vp, views_path(run_dir))

    cases = list(read_jsonl(_repo_rel(cases_path)))
    adapter_arg: Any = _repo_rel(spec["adapter"]) if spec["adapter_file"] else spec["adapter"]
    adapter_files = {spec["adapter_file"][0]: str(_repo_rel(spec["adapter_file"][1]))} if spec["adapter_file"] else {}
    ms_arg = str(_repo_rel(MEMORY_SIDE_PATH)) if spec["uses_proxy"] else None
    proto_arg = str(_repo_rel(protocol_path)) if protocol_path is not None else None
    proxy_options: dict[str, Any] = {}
    if spec["uses_proxy"]:
        ms_cfg_inline = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
        base_op = zen_urllib_opener if needs_zen_opener(ms_cfg_inline) else urllib_opener
        proxy_options["opener"] = make_billing_guard_opener(base_op)

    with Gateway(dec_cache, cap_usd=remaining, run_dir=run_dir) as gw:
        dec = load_step5_decider(_repo_rel(cfg_rel), gw)
        try:
            manifest = run(RunConfig(
                out_dir=run_dir,
                decider=dec,
                run_id=f"v3-b1-{decider_id}-{sys_slug}",
                cases_path=str(_repo_rel(cases_path)),
                adapters=[adapter_arg],
                budgets=[1000],
                repeats=3,
                grade="protocol" if proto_arg else "exploratory",
                cap_usd=remaining,
                boot_seed=11,
                boot_reps=10000,
                track="chat_agent",
                gateway=gw,
                parallel=use_parallel,
                memory_side=ms_arg,
                proxy_cache=proxy_cache,
                proxy_options=proxy_options,
                ingest_workers=ingest_workers,
                protocol=proto_arg,
                adapter_files=adapter_files,
                ledger=None,  # engine.ledgers rejects "v3"; ledger_v4 stamps spend.json & manifest.json immediately below
            ))
        except BaseException as exc:
            if is_billing_error_exception(exc):
                _stamp_v3_run_files(run_dir, sys_slug, decider_id, run_cap_usd=eff_cap, step=2)
                m_path = run_dir / F.MANIFEST
                m_obj = F.read_json(m_path) if m_path.is_file() else {"run_id": f"v3-b1-{decider_id}-{sys_slug}", "ledger": V3_LEDGER}
                m_obj["state"] = "halted_billing"
                m_obj["error"] = f"{type(exc).__name__}: {exc}"
                F.write_json(m_path, m_obj)
                print(f"[BILLING HALT] {decider_id}/{sys_slug}: {exc}", flush=True)
                return 4
            raise

    _stamp_v3_run_files(run_dir, sys_slug, decider_id, run_cap_usd=eff_cap, step=2)
    if spec["uses_proxy"] and views_path(run_dir).is_file() and not shared_vp.is_file():
        from memory_bench.engine.audit import audit_views

        ares = audit_views(run_dir, write=False, seal_manifest=False)
        if int(ares.get("views_with_failed_call", -1)) == 0:
            shared_vp.parent.mkdir(parents=True, exist_ok=True)
            tmp = shared_vp.with_suffix(".jsonl.tmp")
            shutil.copyfile(views_path(run_dir), tmp)
            tmp.replace(shared_vp)
    print(f"[V3 B1] {decider_id}/{sys_slug}: state={manifest.get('state')} cases={len(cases)}", flush=True)
    return 0 if manifest.get("state") == "complete" else 2


def run_dry_product_worker(sys_slug: str, *, out_root: Path, n_cases: int = 2) -> int:
    """In-venv worker for `--dry-run-cap-zero`: proves proxy adapter refuses at cap_usd=0.0."""
    from memory_bench.adapters.base import records_of
    from memory_bench.engine.ledger_v4 import assert_v3_isolated_cache
    from memory_bench.engine.opencode_meter import needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.proxy_v3 import V3ProductProxy
    from memory_bench.engine.run import _build_adapters
    from memory_bench.gateway.proxy import load_memory_side
    from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2

    spec = SYSTEM_SPECS[sys_slug]
    prod_dir = out_root / "_dry_run_views" / sys_slug
    prod_dir.mkdir(parents=True, exist_ok=True)
    cache_path = prod_dir / "cache" / f"dry0_{sys_slug}.sqlite"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    assert_v3_isolated_cache(cache_path, allow_root=out_root)

    cases = generate_chat_cases_v2(split="build_1", seed=2026112803, n=n_cases)
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    proxy_opts = {"opener": zen_urllib_opener} if needs_zen_opener(ms_cfg) else {}
    adapter_arg: Any = json.loads(_repo_rel(spec["adapter"]).read_text(encoding="utf-8")) if spec["adapter_file"] else spec["adapter"]

    per_case: list[dict[str, Any]] = []
    with V3ProductProxy(ms_cfg, run_dir=prod_dir, cache_path=cache_path, cap_usd=0.0, **proxy_opts) as proxy:
        ad = _build_adapters([adapter_arg], proxy)[0]
        try:
            for c in cases:
                proxy.cap_reached = False
                before_ref = proxy.refused_calls
                exc_cls: str | None = None
                ad.reset(c.case_id)
                try:
                    ad.ingest(records_of(c))
                    ad.retrieve(c.query_text, 1000)
                except Exception as exc:  # noqa: BLE001
                    exc_cls = type(exc).__name__
                delta_ref = proxy.refused_calls - before_ref
                if delta_ref < 1 and not proxy.cap_reached:
                    raise RuntimeError(f"product {sys_slug} did NOT refuse at cap_usd=0.0 for {c.case_id}")
                per_case.append({"case_id": c.case_id, "refused": delta_ref, "cap_reached": bool(proxy.cap_reached), "exception_class": exc_cls})
        finally:
            ad.close()
        cs = proxy.call_summary()
        spent = round(float(proxy.spent_usd()), 6)

    result = {
        "system": sys_slug,
        "venv": spec["venv_name"],
        "n_cases": len(cases),
        "refused": int(cs["refused"]),
        "cached": int(cs["cached"]),
        "live": int(cs["live"]),
        "usd": spent,
        "cases": per_case,
    }
    (prod_dir / "dry_run_result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[DRY-RUN-B1-MEM] {sys_slug}: refused={cs['refused']} cached={cs['cached']} live={cs['live']} usd=${spent:.6f}", flush=True)
    if int(cs["live"]) != 0 or int(cs["cached"]) != 0 or int(cs["refused"]) < len(cases):
        return 1
    return 0


def run_dry_run_cap_zero(*, out_root: Path, n_cases: int = 2) -> int:
    """Prove every Build-1 product memory-side and all 5 deciders refuse cleanly at cap_usd=0.0."""
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine.ledger_v4 import assert_v3_isolated_cache
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2

    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    cases = generate_chat_cases_v2(split="build_1", seed=2026112803, n=n_cases)

    mem_results: dict[str, Any] = {}
    for sys_slug in PRODUCT_SYSTEMS:
        rc = _launch_in_venv(
            sys_slug,
            ["--dry-run-product-worker", "--system", sys_slug, "--out-root", str(out_root), "--n-cases", str(n_cases)],
        )
        if rc != 0:
            raise RuntimeError(f"dry-run memory worker failed for {sys_slug} (exit {rc})")
        mem_results[sys_slug] = json.loads((out_root / "_dry_run_views" / sys_slug / "dry_run_result.json").read_text())

    dec_results: dict[str, Any] = {}
    for did, (cfg_rel, _) in DECIDER_CONFIGS.items():
        d_dir = out_root / "_dry_run_deciders" / did
        d_dir.mkdir(parents=True, exist_ok=True)
        d_cache = d_dir / "cache" / f"decider_{did}_dry0.sqlite"
        d_cache.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(d_cache, allow_root=out_root)
        refused = 0
        with Gateway(d_cache, cap_usd=0.0, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            for sys_slug in PRODUCT_SYSTEMS:
                for c in cases:
                    inp = DecisionInput(
                        case_id=c.case_id,
                        query_text=c.query_text,
                        records_text="[dry-run empty placeholder view]",
                        record_ids=[],
                        repeat=1,
                        track="chat_agent",
                    )
                    try:
                        dec.decide(inp, context={"kind": "view", "system": sys_slug, "budget": 1000, "track": "chat_agent"})
                    except CapReached:
                        refused += 1
                    else:
                        raise RuntimeError(f"decider {did} did NOT refuse at cap_usd=0.0")
            total_calls, dec_usd, live_calls, cached_calls = _log_paid_usd(d_dir / "calls.jsonl")
        dec_results[did] = {
            "attempted": len(PRODUCT_SYSTEMS) * len(cases),
            "refused": refused,
            "cached": cached_calls,
            "live": live_calls,
            "logged_calls": total_calls,
            "usd": dec_usd,
        }
        print(f"[DRY-RUN-B1-DEC] {did}: refused={refused} cached={cached_calls} live={live_calls} usd=${dec_usd:.6f}", flush=True)

    tot_refused = sum(v["refused"] for v in mem_results.values()) + sum(v["refused"] for v in dec_results.values())
    tot_cached = sum(v["cached"] for v in mem_results.values()) + sum(v["cached"] for v in dec_results.values())
    tot_live = sum(v["live"] for v in mem_results.values()) + sum(v["live"] for v in dec_results.values())
    tot_usd = round(sum(v["usd"] for v in mem_results.values()) + sum(v["usd"] for v in dec_results.values()), 6)
    summary = {
        "schema": "memory_bench.v3_build1_dryrun_cap0/1",
        "cap_usd": 0.0,
        "refused": tot_refused,
        "cached": tot_cached,
        "live": tot_live,
        "usd": tot_usd,
        "memory_side": mem_results,
        "deciders": dec_results,
    }
    (out_root / "dry_run_cap0_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[DRY-RUN-B1-CAP0] refused={tot_refused} cached={tot_cached} live={tot_live} usd=${tot_usd:.6f}", flush=True)
    return 0 if (tot_cached == 0 and tot_live == 0 and tot_usd == 0.0) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Study 3 Build-1 runner (ledger v3)")
    parser.add_argument("--dry-run-cap-zero", action="store_true")
    parser.add_argument("--dry-run-product-worker", action="store_true")
    parser.add_argument("--views-only", action="store_true")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--system", choices=sorted(SYSTEM_SPECS.keys()))
    parser.add_argument("--systems", default=",".join(DEFAULT_SYSTEM_ORDER))
    parser.add_argument("--decider", choices=sorted(DECIDER_CONFIGS.keys()))
    parser.add_argument("--cases", default=CASES_PATH)
    parser.add_argument("--protocol", default=PROTOCOL_PATH)
    parser.add_argument("--out-root", default="/tmp/r17a-dry-b1")
    parser.add_argument("--n-cases", type=int, default=2)
    parser.add_argument("--parallel", type=int, default=None)
    parser.add_argument("--ingest-workers", type=int, default=2)
    parser.add_argument("--cap-usd", type=float, default=None)
    args = parser.parse_args(argv)

    if args.dry_run_product_worker:
        return run_dry_product_worker(args.system, out_root=Path(args.out_root), n_cases=args.n_cases)
    if args.dry_run_cap_zero:
        return run_dry_run_cap_zero(out_root=Path(args.out_root), n_cases=args.n_cases)
    if args.views_only:
        if not args.system:
            parser.error("--views-only requires --system")
        cur_py = Path(sys.executable).resolve()
        want_py = Path(SYSTEM_SPECS[args.system]["python"]).resolve()
        if cur_py != want_py:
            return _launch_in_venv(
                args.system,
                ["--views-only", "--system", args.system, "--cases", args.cases, "--ingest-workers", str(args.ingest_workers)]
                + (["--cap-usd", str(args.cap_usd)] if args.cap_usd is not None else []),
            )
        return run_views_worker(args.system, cases_path=args.cases, ingest_workers=args.ingest_workers, cap_usd=args.cap_usd)
    if args.worker:
        return run_worker(
            args.decider,
            args.system,
            cases_path=args.cases,
            protocol_path=args.protocol if args.protocol else None,
            parallel=args.parallel,
            ingest_workers=args.ingest_workers,
            cap_usd=args.cap_usd,
        )
    if args.decider:
        for sys_slug in [s.strip() for s in args.systems.split(",") if s.strip()]:
            rc = _launch_in_venv(
                sys_slug,
                [
                    "--worker",
                    "--decider", args.decider,
                    "--system", sys_slug,
                    "--cases", args.cases,
                    "--protocol", args.protocol,
                    "--ingest-workers", str(args.ingest_workers),
                ]
                + (["--parallel", str(args.parallel)] if args.parallel is not None else [])
                + (["--cap-usd", str(args.cap_usd)] if args.cap_usd is not None else []),
            )
            if rc != 0:
                return rc
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
