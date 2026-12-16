#!/usr/bin/env python3
"""Study 3 Build-2 runner (Spec section 1 & Step 3, second fresh ingest on n=300 or --fallback-100).

Enforces strict isolation from Build 1:
- empty store per case (new namespace / temp store / unique FalkorDB graph)
- fresh Build-2 caches under `results/v3/build2/` (never Build-1, v1, v2, or shared cache)
- shared `v3` ledger (`cap_usd = 106.0`, `stop_usd = 95.7`) via `ledger_v4`
- records `ingest_errors.json` per product
- supports `--dry-run-cap-zero` proving every memory-side and decider call refuses at cap $0.00
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

CASES_PATH = "data/v3/chat_agent/build1_cases.jsonl"
BUILD2_CASES_PATH = "data/v3/chat_agent/build2_cases.jsonl"
MEMORY_SIDE_PATH = "configs/v2/memory-side/opencode-deepseek-v4.1-flash-bge-m3.json"
RESULTS_V3_ROOT = "results/v3"
BUILD2_ROOT = "results/v3/build2/chat_agent"

TRACKED_PACKAGES = ("mem0ai", "langmem", "graphiti-core")

PRODUCT_SPECS: dict[str, dict[str, Any]] = {
    "mem0": {
        "adapter": "configs/v2/adapters/mem0-k25.json",
        "config_label": "k25",
        "venv_name": "venv-mem0",
        "python": str(REPO_ROOT / ".venv-mem0" / "bin" / "python"),
    },
    "langmem": {
        "adapter": "configs/v2/adapters/langmem-c25.json",
        "config_label": "c25",
        "venv_name": "venv-langmem",
        "python": str(REPO_ROOT / ".venv-langmem" / "bin" / "python"),
    },
    "graphiti": {
        "adapter": "configs/v2/adapters/graphiti-e25.json",
        "config_label": "e25",
        "venv_name": "venv-graphiti",
        "python": str(REPO_ROOT / ".venv-graphiti" / "bin" / "python"),
    },
}

DEFAULT_PRODUCT_ORDER = ("mem0", "langmem", "graphiti")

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


def _environment_block(sys_slug: str | None) -> dict[str, Any]:
    from memory_bench.engine import files as F

    venv_name = str(PRODUCT_SPECS[sys_slug]["venv_name"]) if sys_slug in PRODUCT_SPECS else "venv"
    return {
        "python_version": platform.python_version(),
        "venv_name": venv_name,
        "packages": _installed_packages(),
        "runner": "scripts/run_v3_build2.py",
        "runner_sha256": F.sha256_file(Path(__file__).resolve()),
        "ledger_module": "ledger_v4",
        "ledger": "v3",
        "protocol_step": 3,
    }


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


def _launch_in_venv(sys_slug: str, args: list[str]) -> int:
    py = Path(PRODUCT_SPECS[sys_slug]["python"])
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


def select_build2_cases(
    cases: Sequence[Any],
    *,
    fallback_100: bool = False,
    seed: int = 2026112804,
) -> list[Any]:
    """Select all 300 Build-1 cases, or a deterministic stratified 100-case fallback subset."""
    if not fallback_100 or len(cases) <= 100:
        return list(cases)
    import random
    from collections import defaultdict

    rng = random.Random(seed)
    by_mech: dict[str, list[Any]] = defaultdict(list)
    for c in cases:
        by_mech[c.mechanism].append(c)
    mechs = sorted(by_mech.keys())
    per = 100 // len(mechs)
    rem = 100 % len(mechs)
    chosen: list[Any] = []
    for i, m in enumerate(mechs):
        pool = sorted(by_mech[m], key=lambda c: c.case_id)
        rng.shuffle(pool)
        k = per + (1 if i < rem else 0)
        chosen.extend(pool[:k])
    order = {c.case_id: idx for idx, c in enumerate(cases)}
    chosen.sort(key=lambda c: order[c.case_id])
    return chosen


def run_build2_views_worker(
    sys_slug: str,
    *,
    cases_path: str | Path = CASES_PATH,
    build2_root: str | Path = BUILD2_ROOT,
    results_v3_root: str | Path = RESULTS_V3_ROOT,
    ingest_workers: int = 2,
    fallback_100: bool = False,
    cap_usd: float | None = None,
) -> int:
    """Execute Build-2 fresh ingest & retrieval into an isolated Build-2 store + cache."""
    from memory_bench.adapters.base import enforce_budget
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.engine import files as F
    from memory_bench.engine.audit import audit_views
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_build2_allowed,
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

    spec = PRODUCT_SPECS[sys_slug]
    v3_root = _repo_rel(results_v3_root)
    b2_root = _repo_rel(build2_root)
    spend_plan = assert_build2_allowed(v3_root, fallback_100=fallback_100)
    l_state = sum_v3_ledger_spend(v3_root)
    if l_state["at_or_past_stop"]:
        print(f"[STOP] ledger 'v3' at/past stop line (${l_state['effective_usd']:.4f})", flush=True)
        return 3

    run_dir = b2_root / "_view_builds" / sys_slug
    run_dir.mkdir(parents=True, exist_ok=True)
    eff_cap, _prior, remaining = shared_v3_cap_usd(v3_root, run_dir=run_dir, cap_override_usd=cap_usd)

    cases = select_build2_cases(list(read_jsonl(_repo_rel(cases_path))), fallback_100=fallback_100)
    adapter_spec = json.loads(_repo_rel(spec["adapter"]).read_text(encoding="utf-8"))
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    cache_path = run_dir / "cache" / f"proxy_{sys_slug}_build2.sqlite"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    assert_v3_isolated_cache(cache_path, allow_root=run_dir, repo_root=REPO_ROOT)

    class Build2ViewStore(ViewStore):
        def append(self, item: dict[str, Any]) -> None:
            text = str(item.get("text") or "")
            cut = enforce_budget(ViewStore.retrieved(item), 1000, reference=False)
            tagged = {
                **item,
                "ingest_pass": 2,
                "raw_view_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "view_sha256": hashlib.sha256(cut.text.encode("utf-8")).hexdigest(),
            }
            super().append(tagged)

    proxy_opts = {"opener": zen_urllib_opener} if needs_zen_opener(ms_cfg) else {}
    run_id = f"v3-build2-views-{sys_slug}"
    billing_error: str | None = None
    with V3ProductProxy(ms_cfg, run_dir=run_dir, cache_path=cache_path, cap_usd=remaining, ingest_pass_tag=2, **proxy_opts) as proxy:
        ad = _build_adapters([adapter_spec], proxy)[0]
        entry = _adapter_entry(ad)
        expect = {(ad.name, ad.config_label): (entry["config_sha256"], entry["product_version"])}
        store = Build2ViewStore(views_path(run_dir), expect, str(ms_cfg["id"]))
        health = _Health([ad])
        F.write_json(run_dir / F.MANIFEST, {
            "run_id": run_id,
            "state": "running",
            "ingest_pass": 2,
            "fallback_100": bool(fallback_100),
            "spend_plan": spend_plan,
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
            F.write_json(run_dir / "ingest_errors.json", {
                "schema": "memory_bench.ingest_errors/1",
                "system": ad.name,
                "ingest_pass": 2,
                "errors": dict(sorted(getattr(health, "case_errors", {}).items())),
            })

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
            "ingest_pass": 2,
            "fallback_100": bool(fallback_100),
            "spend_plan": spend_plan,
            "ledger": V3_LEDGER,
            "cap_usd": eff_cap,
            "snapshots": collect_snapshots(ms_cfg, decider_ids=[]),
            "environment": _environment_block(sys_slug),
        })
        print(f"[BILLING HALT] Build-2 views {sys_slug}: {billing_error}", flush=True)
        return 4
    audit_res = audit_views(run_dir, write=True, seal_manifest=False)
    n_bad = int(audit_res.get("views_with_failed_call", -1))
    n_checked = int(audit_res.get("views_checked", 0))
    F.write_json(run_dir / F.MANIFEST, {
        "run_id": run_id,
        "state": "complete" if n_bad == 0 else "failed",
        "ingest_pass": 2,
        "fallback_100": bool(fallback_100),
        "ledger": V3_LEDGER,
        "cap_usd": eff_cap,
        "views_checked": n_checked,
        "views_flagged": n_bad,
        "snapshots": collect_snapshots(ms_cfg, decider_ids=[]),
        "environment": _environment_block(sys_slug),
    })
    if n_bad == 0:
        shared_dir = b2_root / "_shared_views" / sys_slug
        shared_dir.mkdir(parents=True, exist_ok=True)
        tmp = (shared_dir / "views.jsonl").with_suffix(".jsonl.tmp")
        shutil.copyfile(views_path(run_dir), tmp)
        tmp.replace(shared_dir / "views.jsonl")
    print(f"[V3 B2 VIEWS] {sys_slug}: views={n_checked}/{len(cases)} flagged={n_bad}", flush=True)
    return 0 if n_bad == 0 else 1


def run_build2_decider_worker(
    decider_id: str,
    sys_slug: str,
    *,
    cases_path: str | Path = CASES_PATH,
    build2_root: str | Path = BUILD2_ROOT,
    results_v3_root: str | Path = RESULTS_V3_ROOT,
    fallback_100: bool = False,
    parallel: int | None = None,
    cap_usd: float | None = None,
) -> int:
    """Run one Build-2 `(decider_id, sys_slug)` cell using isolated Build-2 shared views and Build-2 decider cache."""
    from memory_bench.adapters.base import enforce_budget
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_build2_allowed,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        stamp_v3_spend,
        sum_v3_ledger_spend,
    )
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.engine.proxy_v3 import is_billing_error_exception
    from memory_bench.engine.run import check_opencode_binary_version, decide_all
    from memory_bench.engine.views import ViewStore
    from memory_bench.gateway import CapReached, Gateway

    cfg_rel, def_par = DECIDER_CONFIGS[decider_id]
    use_parallel = min(parallel if parallel is not None else def_par, def_par)
    spec = PRODUCT_SPECS[sys_slug]
    cfg_label = str(spec["config_label"])
    v3_root = _repo_rel(results_v3_root)
    b2_root = _repo_rel(build2_root)
    spend_plan = assert_build2_allowed(v3_root, fallback_100=fallback_100)

    l_state = sum_v3_ledger_spend(v3_root)
    if l_state["at_or_past_stop"]:
        print(f"[STOP] ledger 'v3' at/past stop line (${l_state['effective_usd']:.4f})", flush=True)
        return 3

    views_file = b2_root / "_shared_views" / sys_slug / "views.jsonl"
    if not views_file.is_file():
        raise RuntimeError(f"missing Build-2 shared views for {sys_slug}: {views_file}")

    views_by_cid: dict[str, dict[str, Any]] = {}
    for raw in views_file.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            v = json.loads(raw)
            views_by_cid[str(v["case_id"])] = v

    out_dir = b2_root / decider_id / sys_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    eff_cap, _prior, remaining = shared_v3_cap_usd(v3_root, run_dir=out_dir, cap_override_usd=cap_usd)

    dec_cache = b2_root / "cache" / f"decider_{decider_id}_build2.sqlite"
    dec_cache.parent.mkdir(parents=True, exist_ok=True)
    assert_v3_isolated_cache(dec_cache, allow_root=b2_root, repo_root=REPO_ROOT)

    cases = select_build2_cases(list(read_jsonl(_repo_rel(cases_path))), fallback_100=fallback_100)
    m_path = out_dir / F.METRICS
    existing = F.read_metrics(m_path, repair=True) if m_path.is_file() else []
    present = {F.row_key_v2(r) for r in existing}
    stopped_error: str | None = None
    halted_billing_error: str | None = None

    with (
        Gateway(dec_cache, cap_usd=remaining, run_dir=out_dir) as gw,
        ThreadPoolExecutor(max_workers=use_parallel, thread_name_prefix="b2-dec") as executor,
    ):
        dec = load_step5_decider(_repo_rel(cfg_rel), gw)
        oc_bin_ver = check_opencode_binary_version(dec)
        for case in cases:
            v = views_by_cid.get(case.case_id)
            if v is None:
                continue
            cut = enforce_budget(ViewStore.retrieved(v), 1000, reference=False)
            pending_reps: list[int] = []
            inputs: list[DecisionInput] = []
            ctxs: list[dict[str, Any]] = []
            for rep in (1, 2, 3):
                key = (case.case_id, dec.id, "view", sys_slug, cfg_label, 1000, rep, 2)
                if key in present:
                    continue
                pending_reps.append(rep)
                inputs.append(DecisionInput(
                    case_id=case.case_id,
                    query_text=case.query_text,
                    records_text=cut.text,
                    record_ids=list(cut.record_ids),
                    repeat=rep,
                    track=getattr(case, "track", "chat_agent"),
                ))
                ctxs.append({"kind": "view", "system": sys_slug, "config_label": cfg_label, "budget": 1000})
            if not inputs:
                continue
            try:
                actions = decide_all(dec, inputs, ctxs, executor if use_parallel > 1 else None)
            except CapReached as exc:
                stopped_error = str(exc)
                break
            except BaseException as exc:
                if is_billing_error_exception(exc):
                    halted_billing_error = f"{type(exc).__name__}: {exc}"
                    break
                raise
            new_rows = [
                {
                    "case_id": case.case_id,
                    "track": getattr(case, "track", "chat_agent"),
                    "mechanism": case.mechanism,
                    "a_star": case.a_star,
                    "decider": dec.id,
                    "kind": "view",
                    "system": sys_slug,
                    "config_label": cfg_label,
                    "budget": 1000,
                    "repeat": rep,
                    "ingest_pass": 2,
                    "action": act,
                }
                for rep, act in zip(pending_reps, actions)
            ]
            F.append_jsonl(m_path, new_rows)
            present.update(F.row_key_v2(r) for r in new_rows)

        sp = gw.spend()
    sp["memory_side_usd"] = 0.0
    F.write_json(out_dir / F.SPEND, stamp_v3_spend(sp, run_cap_usd=eff_cap))
    snaps = collect_snapshots(decider_ids=[decider_id])
    if oc_bin_ver is not None:
        snaps["opencode_binary_version"] = oc_bin_ver
    state_str = (
        "halted_billing"
        if halted_billing_error
        else ("stopped_at_cap" if stopped_error else "complete")
    )
    F.write_json(out_dir / F.MANIFEST, {
        "run_id": f"v3-build2-{decider_id}-{sys_slug}",
        "state": state_str,
        "error": halted_billing_error or stopped_error,
        "ingest_pass": 2,
        "fallback_100": bool(fallback_100),
        "spend_plan": spend_plan,
        "ledger": V3_LEDGER,
        "snapshots": snaps,
        "environment": _environment_block(sys_slug),
        "protocol_step": 3,
    })
    if halted_billing_error:
        print(f"[BILLING HALT] Build-2 decider {decider_id}/{sys_slug}: {halted_billing_error}", flush=True)
        return 4
    return 2 if stopped_error else 0


def run_dry_product_worker(sys_slug: str, *, out_root: Path, n_cases: int = 2) -> int:
    """In-venv worker for `--dry-run-cap-zero`: proves Build-2 product ingest refuses at cap_usd=0.0."""
    from memory_bench.adapters.base import records_of
    from memory_bench.engine.ledger_v4 import assert_v3_isolated_cache
    from memory_bench.engine.opencode_meter import needs_zen_opener, zen_urllib_opener
    from memory_bench.engine.proxy_v3 import V3ProductProxy
    from memory_bench.engine.run import _build_adapters
    from memory_bench.gateway.proxy import load_memory_side
    from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2

    spec = PRODUCT_SPECS[sys_slug]
    prod_dir = out_root / "_dry_run_views" / sys_slug
    prod_dir.mkdir(parents=True, exist_ok=True)
    cache_path = prod_dir / "cache" / f"dry0_b2_{sys_slug}.sqlite"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    assert_v3_isolated_cache(cache_path, allow_root=out_root)

    cases = generate_chat_cases_v2(split="build_2", seed=2026112804, n=n_cases)
    ms_cfg = load_memory_side(_repo_rel(MEMORY_SIDE_PATH))
    proxy_opts = {"opener": zen_urllib_opener} if needs_zen_opener(ms_cfg) else {}
    adapter_spec = json.loads(_repo_rel(spec["adapter"]).read_text(encoding="utf-8"))

    per_case: list[dict[str, Any]] = []
    with V3ProductProxy(ms_cfg, run_dir=prod_dir, cache_path=cache_path, cap_usd=0.0, ingest_pass_tag=2, **proxy_opts) as proxy:
        ad = _build_adapters([adapter_spec], proxy)[0]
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
                    raise RuntimeError(f"Build-2 product {sys_slug} did NOT refuse at cap_usd=0.0 for {c.case_id}")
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
    print(f"[DRY-RUN-B2-MEM] {sys_slug}: refused={cs['refused']} cached={cs['cached']} live={cs['live']} usd=${spent:.6f}", flush=True)
    if int(cs["live"]) != 0 or int(cs["cached"]) != 0 or int(cs["refused"]) < len(cases):
        return 1
    return 0


def run_dry_run_cap_zero(*, out_root: Path, n_cases: int = 2) -> int:
    """Prove Build-2 product memory-side (isolated venvs) and all 5 deciders refuse cleanly at cap_usd=0.0."""
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine.ledger_v4 import assert_v3_isolated_cache
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2

    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    cases = generate_chat_cases_v2(split="build_2", seed=2026112804, n=n_cases)

    mem_results: dict[str, Any] = {}
    for sys_slug in DEFAULT_PRODUCT_ORDER:
        rc = _launch_in_venv(
            sys_slug,
            ["--dry-run-product-worker", "--system", sys_slug, "--out-root", str(out_root), "--n-cases", str(n_cases)],
        )
        if rc != 0:
            raise RuntimeError(f"Build-2 dry-run worker failed for {sys_slug} (exit {rc})")
        mem_results[sys_slug] = json.loads((out_root / "_dry_run_views" / sys_slug / "dry_run_result.json").read_text())

    dec_results: dict[str, Any] = {}
    for did, (cfg_rel, _) in DECIDER_CONFIGS.items():
        d_dir = out_root / "_dry_run_deciders" / did
        d_dir.mkdir(parents=True, exist_ok=True)
        d_cache = d_dir / "cache" / f"decider_{did}_b2_dry0.sqlite"
        d_cache.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(d_cache, allow_root=out_root)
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
            "attempted": len(DEFAULT_PRODUCT_ORDER) * len(cases),
            "refused": refused,
            "cached": cached_calls,
            "live": live_calls,
            "logged_calls": total_calls,
            "usd": dec_usd,
        }
        print(f"[DRY-RUN-B2-DEC] {did}: refused={refused} cached={cached_calls} live={live_calls} usd=${dec_usd:.6f}", flush=True)

    tot_refused = sum(v["refused"] for v in mem_results.values()) + sum(v["refused"] for v in dec_results.values())
    tot_cached = sum(v["cached"] for v in mem_results.values()) + sum(v["cached"] for v in dec_results.values())
    tot_live = sum(v["live"] for v in mem_results.values()) + sum(v["live"] for v in dec_results.values())
    tot_usd = round(sum(v["usd"] for v in mem_results.values()) + sum(v["usd"] for v in dec_results.values()), 6)
    summary = {
        "schema": "memory_bench.v3_build2_dryrun_cap0/1",
        "cap_usd": 0.0,
        "refused": tot_refused,
        "cached": tot_cached,
        "live": tot_live,
        "usd": tot_usd,
        "memory_side": mem_results,
        "deciders": dec_results,
    }
    (out_root / "dry_run_cap0_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[DRY-RUN-B2-CAP0] refused={tot_refused} cached={tot_cached} live={tot_live} usd=${tot_usd:.6f}", flush=True)
    return 0 if (tot_cached == 0 and tot_live == 0 and tot_usd == 0.0) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Study 3 Build-2 runner (ledger v3)")
    parser.add_argument("--dry-run-cap-zero", action="store_true")
    parser.add_argument("--dry-run-product-worker", action="store_true")
    parser.add_argument("--views-only", action="store_true")
    parser.add_argument("--decider-worker", action="store_true")
    parser.add_argument("--system", choices=sorted(PRODUCT_SPECS.keys()))
    parser.add_argument("--decider", choices=sorted(DECIDER_CONFIGS.keys()))
    parser.add_argument("--cases", default=CASES_PATH)
    parser.add_argument("--fallback-100", action="store_true")
    parser.add_argument("--out-root", default="/tmp/r17a-dry-b2")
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
        cur_py = Path(sys.executable).resolve()
        want_py = Path(PRODUCT_SPECS[args.system]["python"]).resolve()
        if cur_py != want_py:
            return _launch_in_venv(
                args.system,
                [
                    "--views-only", "--system", args.system, "--cases", args.cases,
                    "--ingest-workers", str(args.ingest_workers),
                ]
                + (["--fallback-100"] if args.fallback_100 else [])
                + (["--cap-usd", str(args.cap_usd)] if args.cap_usd is not None else []),
            )
        return run_build2_views_worker(
            args.system,
            cases_path=args.cases,
            ingest_workers=args.ingest_workers,
            fallback_100=args.fallback_100,
            cap_usd=args.cap_usd,
        )
    if args.decider_worker:
        return run_build2_decider_worker(
            args.decider,
            args.system,
            cases_path=args.cases,
            fallback_100=args.fallback_100,
            parallel=args.parallel,
            cap_usd=args.cap_usd,
        )
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
