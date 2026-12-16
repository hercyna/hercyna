"""Study 3 (protocol v3) isolated ledger enforcement and cache guard (A5).

Never touches frozen v1/v2 ledgers (`ledgers.py`, `ledger_v2.py`, `ledger_v3.py`).
Enforces:
- Single Study 3 ledger `v3`: `cap_usd = 106.0`, `stop_usd = 95.7`.
- Shared budget tracking across all Build 1, Build 2, Add-on, and QA pilot folders under `results/v3/`
  without double-counting prior spend against `spent_elsewhere` / `extra_spent`.
- Strict v3 cache isolation: cache SQLite files MUST live under `results/v3/` (or an explicit tmpdir
  in dry-run/unit tests) and MUST NEVER mount `results/cache/`, `results/v1/`, `results/v2/`, or
  dev-split caches into table/build runs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

V3_LEDGER = "v3"
V3_CAP_USD = 106.0
V3_STOP_USD = 95.7
V3_OUTPUT_SAFETY_CUSHION_USD = 0.15
V3_ADDON_DROP_ORDER: tuple[str, ...] = ("C2", "B", "A")
V3_ADDON_ESTIMATE_BASE_USD: dict[str, float] = {"A": 5.5, "B": 11.7, "C2": 3.5}
V3_ADDON_ESTIMATE_PROD_DECIDER_BASE_USD: float = 7.76
V3_BUILD1_DECIDERS: tuple[str, ...] = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)
V3_BUILD1_SYSTEMS: tuple[str, ...] = (
    "bm25",
    "recent",
    "empty",
    "dense_raw",
    "hybrid_bm25_dense",
    "mem0",
    "langmem",
    "graphiti",
)
V3_PRODUCT_SYSTEMS: tuple[str, ...] = ("mem0", "langmem", "graphiti")
CALL_LOG_NAMES = ("calls.jsonl", "memory_calls.jsonl")
SKIP_DIR_NAMES = frozenset({"dryrun-pack", "submissions", "private", "_packs", "packs", "cache"})


def v3_limits() -> tuple[float, float]:
    return V3_CAP_USD, V3_STOP_USD


def assert_v3_isolated_cache(cache_path: Path, *, allow_root: Path | None = None, repo_root: Path | None = None) -> Path:
    """Reject any cache inside v1/v2/shared or dev-split folders."""
    resolved = cache_path.resolve()
    if repo_root is not None:
        forbidden = [
            (repo_root / "results" / "cache").resolve(),
            (repo_root / "results" / "v1").resolve(),
            (repo_root / "results" / "v2").resolve(),
        ]
        for bad in forbidden:
            if resolved == bad or bad in resolved.parents:
                raise RuntimeError(f"v3 cache path must never reuse shared/v1/v2 directory: {resolved}")
    if allow_root is not None:
        ar = allow_root.resolve()
        if ar != resolved and ar not in resolved.parents:
            raise RuntimeError(f"v3 cache path {resolved} escapes isolated root {ar}")
    return resolved


def _log_paid_usd(path: Path) -> tuple[int, float, int, int]:
    """Return `(total_rows, paid_uncached_usd, live_paid_rows, cached_rows)` for a call log."""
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


def _is_pack_dir(run_dir: Path, root: Path) -> bool:
    rel_parts = run_dir.relative_to(root).parts
    if any(part in SKIP_DIR_NAMES for part in rel_parts):
        return True
    if (run_dir / "submission.json").is_file():
        return True
    return False


def stamp_v3_spend(
    spend: Mapping[str, Any],
    *,
    run_cap_usd: float | None = None,
) -> dict[str, Any]:
    out = dict(spend)
    out["ledger"] = V3_LEDGER
    out["cap_usd"] = V3_CAP_USD
    out["stop_usd"] = V3_STOP_USD
    if run_cap_usd is not None:
        out["run_cap_usd"] = round(float(run_cap_usd), 6)
    return out


def v3_spent_usd(results_v3_root: str | Path, *, exclude_dir: str | Path | None = None) -> float:
    """Sum spent USD across all run folders under `results_v3_root`, deduplicated per folder, excluding `exclude_dir`."""
    root = Path(results_v3_root)
    if not root.exists():
        return 0.0
    ex = Path(exclude_dir).resolve() if exclude_dir is not None else None
    run_dirs: set[Path] = set()
    for fname in ("spend.json", *CALL_LOG_NAMES):
        for p in root.rglob(fname):
            if not _is_pack_dir(p.parent, root):
                run_dirs.add(p.parent)

    by_run_id: dict[str, float] = {}
    unkeyed = 0.0
    for d in sorted(run_dirs):
        if ex is not None and d.resolve() == ex:
            continue
        sp_path = d / "spend.json"
        sp_usd = 0.0
        if sp_path.is_file():
            try:
                sp_obj = json.loads(sp_path.read_text(encoding="utf-8"))
                if isinstance(sp_obj, dict):
                    sp_usd = float(sp_obj.get("total_usd") or 0.0)
            except (OSError, ValueError):
                pass
        _, calls_usd, _, _ = _log_paid_usd(d / "calls.jsonl")
        _, mem_usd, _, _ = _log_paid_usd(d / "memory_calls.jsonl")
        folder_usd = round(max(sp_usd, calls_usd + mem_usd), 6)

        rid: str | None = None
        mp = d / "manifest.json"
        if mp.is_file():
            try:
                m_obj = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(m_obj, dict) and isinstance(m_obj.get("run_id"), str) and m_obj["run_id"].strip():
                    rid = m_obj["run_id"].strip()
            except (OSError, ValueError):
                pass
        if rid is not None:
            by_run_id[rid] = max(by_run_id.get(rid, 0.0), folder_usd)
        else:
            unkeyed += folder_usd

    return round(sum(by_run_id.values()) + unkeyed, 6)


def shared_v3_cap_usd(
    results_v3_root: str | Path,
    *,
    run_dir: Path,
    cap_override_usd: float | None = None,
    stop_line_usd: float = V3_STOP_USD,
    safety_cushion_usd: float = V3_OUTPUT_SAFETY_CUSHION_USD,
) -> tuple[float, float, float]:
    """Return `(total_cap, prior_spent, remaining)` enforcing both hard cap and stop line without double-counting."""
    if cap_override_usd is not None and float(cap_override_usd) <= 0.0:
        return 0.0, 0.0, 0.0
    guarded_stop = max(0.0, float(stop_line_usd) - float(safety_cushion_usd))
    effective_ceiling = guarded_stop if cap_override_usd is None else min(float(cap_override_usd), guarded_stop)
    effective_ceiling = round(max(0.0, effective_ceiling), 6)
    prior_spent = v3_spent_usd(results_v3_root, exclude_dir=run_dir)
    remaining = round(max(0.0, effective_ceiling - prior_spent), 6)
    return effective_ceiling, prior_spent, remaining


def project_v3_spend_plan(
    spent_so_far: float,
    build2_300_usd: float,
    addon_costs: Mapping[str, float],
    *,
    stop_usd: float = V3_STOP_USD,
    fallback_100_ratio: float = 1.0 / 3.0,
) -> dict[str, Any]:
    """Enforce Step 1 M2 spend order after Build 1: drop add-ons (C2, B, A) before falling back Build 2 to 100.

    Paid add-ons have priority order A > B > C2 (so dropped in reverse order C2, B, A).
    Build 2 on all 300 cases keeps priority over every paid add-on; `--fallback-100` is used ONLY if
    dropping all paid add-ons still projects above `stop_usd`.
    """
    keep_addons = ["A", "B", "C2"]
    dropped_addons: list[str] = []
    use_fallback_100 = False

    def _proj(addons: list[str], fb: bool) -> float:
        b2 = float(build2_300_usd) * (float(fallback_100_ratio) if fb else 1.0)
        ac = sum(float(addon_costs.get(k, 0.0)) for k in addons)
        return round(float(spent_so_far) + b2 + ac, 6)

    for drop_candidate in V3_ADDON_DROP_ORDER:
        if _proj(keep_addons, use_fallback_100) <= float(stop_usd) + 1e-9:
            break
        if drop_candidate in keep_addons:
            keep_addons.remove(drop_candidate)
            dropped_addons.append(drop_candidate)

    if not keep_addons and _proj(keep_addons, False) > float(stop_usd) + 1e-9:
        use_fallback_100 = True

    projected_total = _proj(keep_addons, use_fallback_100)
    return {
        "spent_so_far_usd": round(float(spent_so_far), 6),
        "build2_planned_usd": round(float(build2_300_usd) * (float(fallback_100_ratio) if use_fallback_100 else 1.0), 6),
        "keep_addons": keep_addons,
        "dropped_addons": dropped_addons,
        "use_fallback_100": use_fallback_100,
        "projected_total_usd": projected_total,
        "stop_usd": float(stop_usd),
        "within_stop_line": projected_total <= float(stop_usd) + 1e-9,
    }


class SpendPlanRefusal(RuntimeError):
    """Build 2 or a paid add-on is refused by the registered Step 1 M2/M3 spend plan."""


def _sum_subtree_spend(root: Path, rel_subpath: str) -> float:
    sub = root / rel_subpath
    if not sub.exists():
        return 0.0
    return v3_spent_usd(sub)


def _manifest_state_error(path: Path) -> str | None:
    if not path.is_file():
        return "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "invalid_json"
    if not isinstance(data, dict):
        return "invalid_manifest"
    state = data.get("state")
    return None if state == "complete" else f"state={state!r}"


def _resolve_build1_deciders(root: Path, deciders: Sequence[str] | None) -> tuple[str, ...]:
    if deciders is not None:
        return tuple(deciders)
    gates_path = root / "dev_b_gates.json"
    if gates_path.is_file():
        try:
            gates = json.loads(gates_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            gates = {}
        passing = gates.get("passing_deciders") if isinstance(gates, dict) else None
        if (
            isinstance(passing, list)
            and len(passing) >= 3
            and all(isinstance(d, str) and d in V3_BUILD1_DECIDERS for d in passing)
        ):
            return tuple(passing)
    return V3_BUILD1_DECIDERS


def _assert_build1_complete(
    root: Path,
    *,
    deciders: Sequence[str] | None = None,
    systems: Sequence[str] | None = None,
) -> Path:
    b1_table = root / "table" / "chat_agent"
    if not b1_table.is_dir():
        raise SpendPlanRefusal(f"Build 1 is incomplete: missing directory {b1_table}")

    req_deciders = _resolve_build1_deciders(root, deciders)
    req_systems = tuple(systems) if systems is not None else V3_BUILD1_SYSTEMS
    incomplete: list[str] = []
    seen: set[Path] = set()

    def _check(path: Path, label: str) -> None:
        resolved = path.resolve()
        seen.add(resolved)
        err = _manifest_state_error(path)
        if err is not None:
            incomplete.append(f"{label} ({err})")

    for did in req_deciders:
        for sys_slug in req_systems:
            _check(b1_table / did / sys_slug / "manifest.json", f"{did}/{sys_slug}")

    vb_root = b1_table / "_view_builds"
    if vb_root.exists():
        for prod in V3_PRODUCT_SYSTEMS:
            if prod in req_systems:
                _check(vb_root / prod / "manifest.json", f"_view_builds/{prod}")

    for m_file in sorted(b1_table.rglob("manifest.json")):
        if m_file.resolve() not in seen:
            rel = m_file.relative_to(b1_table).parent.as_posix()
            _check(m_file, rel)

    if incomplete:
        sample = ", ".join(incomplete[:5])
        raise SpendPlanRefusal(
            f"Build 1 is incomplete ({len(incomplete)} non-complete runs, e.g. {sample}); "
            "refusing Build 2 and paid add-ons until Build 1 finishes cleanly"
        )
    return b1_table


def evaluate_v3_spend_gate(
    results_v3_root: str | Path,
    *,
    stop_usd: float = V3_STOP_USD,
    deciders: Sequence[str] | None = None,
    systems: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Measure Build-1 spend and project remaining Build 2 + add-ons via `project_v3_spend_plan`."""
    root = Path(results_v3_root)
    b1_table = _assert_build1_complete(root, deciders=deciders, systems=systems)

    b1_mem = 0.0
    vb_root = b1_table / "_view_builds"
    if vb_root.exists():
        b1_mem = v3_spent_usd(vb_root)

    use_inline_mem_fallback = b1_mem <= 0.0
    b1_prod_dec = 0.0
    b1_inline_mem = 0.0
    for prod in V3_PRODUCT_SYSTEMS:
        for sp_file in sorted(b1_table.glob(f"*/{prod}/spend.json")):
            try:
                sp = json.loads(sp_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            b1_prod_dec += float(sp.get("decider_usd") or 0.0)
            if use_inline_mem_fallback:
                b1_inline_mem += float(sp.get("memory_side_usd") or 0.0)
    if use_inline_mem_fallback:
        b1_mem = b1_inline_mem

    b1_mem = round(b1_mem, 6)
    b1_prod_dec = round(b1_prod_dec, 6)
    b2_300_est = round(b1_mem + b1_prod_dec, 6)
    if b2_300_est <= 0.0:
        raise SpendPlanRefusal(
            "Build 1 spend must be recorded before running Build 2 or paid add-ons against the spend plan"
        )

    scale = (b1_prod_dec / V3_ADDON_ESTIMATE_PROD_DECIDER_BASE_USD) if b1_prod_dec > 0.0 else 1.0
    addon_est = {k: round(v * scale, 6) for k, v in V3_ADDON_ESTIMATE_BASE_USD.items()}

    b2_spent = _sum_subtree_spend(root, "build2")
    addon_spent = {
        "A": _sum_subtree_spend(root, "addons/addon_a"),
        "B": _sum_subtree_spend(root, "addons/addon_b"),
        "C2": _sum_subtree_spend(root, "addons/addon_c2"),
    }
    total_spent = v3_spent_usd(root)
    spent_before_b2_and_addons = round(max(0.0, total_spent - b2_spent - sum(addon_spent.values())), 6)
    b2_effective = round(max(b2_300_est, b2_spent), 6)
    addon_effective = {k: round(max(addon_est[k], addon_spent[k]), 6) for k in ("A", "B", "C2")}

    plan = project_v3_spend_plan(
        spent_before_b2_and_addons,
        b2_effective,
        addon_effective,
        stop_usd=stop_usd,
    )
    return {
        **plan,
        "measured_total_spent_usd": total_spent,
        "measured_build1_memory_usd": b1_mem,
        "measured_build1_product_decider_usd": b1_prod_dec,
        "estimated_addon_usd": addon_effective,
    }


def assert_build2_allowed(
    results_v3_root: str | Path,
    *,
    fallback_100: bool,
    stop_usd: float = V3_STOP_USD,
) -> dict[str, Any]:
    """Refuse Build 2 if called in the wrong mode (--fallback-100 vs 300) or if over stop line."""
    plan = evaluate_v3_spend_gate(results_v3_root, stop_usd=stop_usd)
    if fallback_100 and not plan["use_fallback_100"]:
        raise SpendPlanRefusal(
            "--fallback-100 refused: Build 2 on all 300 cases has priority and fits under stop line "
            f"(projected=${plan['projected_total_usd']:.2f} <= ${plan['stop_usd']:.2f})"
        )
    if not fallback_100 and plan["use_fallback_100"]:
        raise SpendPlanRefusal(
            "Build 2 on all 300 cases refused: spend plan dropped C2/B/A and requires --fallback-100 "
            f"to stay within ${plan['stop_usd']:.2f}"
        )
    if not plan["within_stop_line"]:
        raise SpendPlanRefusal(
            f"Build 2 refused: projected total ${plan['projected_total_usd']:.2f} exceeds stop ${plan['stop_usd']:.2f}"
        )
    return plan


def assert_addon_allowed(
    results_v3_root: str | Path,
    addon: str,
    *,
    pilot: bool = False,
    stop_usd: float = V3_STOP_USD,
) -> dict[str, Any] | None:
    """Refuse any paid add-on dropped by `project_v3_spend_plan`. QA pilot & C1 ($0) stay exempt."""
    if pilot or addon == "C1":
        return None
    plan = evaluate_v3_spend_gate(results_v3_root, stop_usd=stop_usd)
    if addon in plan["dropped_addons"] or addon not in plan["keep_addons"]:
        raise SpendPlanRefusal(
            f"Add-on {addon} refused by M2/M3 spend plan: dropped={plan['dropped_addons']} "
            f"keep={plan['keep_addons']} stop=${plan['stop_usd']:.2f}"
        )
    return plan


def sum_v3_ledger_spend(results_v3_root: str | Path = "results/v3") -> dict[str, Any]:
    spent = v3_spent_usd(results_v3_root)
    return {
        "ledger": V3_LEDGER,
        "cap_usd": V3_CAP_USD,
        "stop_usd": V3_STOP_USD,
        "effective_usd": spent,
        "remaining_to_stop_usd": round(max(0.0, V3_STOP_USD - spent), 6),
        "remaining_to_cap_usd": round(max(0.0, V3_CAP_USD - spent), 6),
        "at_or_past_stop": spent >= V3_STOP_USD - 1e-9,
    }


def audit_v3_call_logs_vs_spend(
    results_v3_root: str | Path = "results/v3",
    *,
    tolerance_usd: float = 0.005,
) -> dict[str, Any]:
    root = Path(results_v3_root)
    run_dirs: set[Path] = set()
    if root.exists():
        for fname in ("spend.json", *CALL_LOG_NAMES):
            for p in root.rglob(fname):
                if not _is_pack_dir(p.parent, root):
                    run_dirs.add(p.parent)

    checked: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    for d in sorted(run_dirs):
        sp_path = d / "spend.json"
        spend_usd = 0.0
        if sp_path.is_file():
            sp_data = json.loads(sp_path.read_text(encoding="utf-8"))
            if isinstance(sp_data, dict):
                spend_usd = round(float(sp_data.get("total_usd") or 0.0), 6)
        calls_n, calls_usd, _, _ = _log_paid_usd(d / "calls.jsonl")
        mem_n, mem_usd, _, _ = _log_paid_usd(d / "memory_calls.jsonl")
        paid_log_usd = round(calls_usd + mem_usd, 6)
        excess = round(paid_log_usd - spend_usd, 6)
        rec = {
            "run_dir": d.as_posix(),
            "spend_usd": spend_usd,
            "paid_calls_rows": calls_n,
            "paid_calls_usd": calls_usd,
            "paid_memory_calls_rows": mem_n,
            "paid_memory_calls_usd": mem_usd,
            "paid_call_logs_usd": paid_log_usd,
            "excess_usd": excess,
        }
        checked.append(rec)
        if excess > tolerance_usd + 1e-9:
            violations.append(rec)
    return {
        "results_root": root.as_posix(),
        "tolerance_usd": tolerance_usd,
        "dirs_checked": len(checked),
        "violations": violations,
        "ok": not violations,
        "runs": checked,
    }


__all__ = [
    "V3_LEDGER",
    "V3_CAP_USD",
    "V3_STOP_USD",
    "V3_OUTPUT_SAFETY_CUSHION_USD",
    "V3_ADDON_DROP_ORDER",
    "V3_ADDON_ESTIMATE_BASE_USD",
    "V3_ADDON_ESTIMATE_PROD_DECIDER_BASE_USD",
    "V3_BUILD1_DECIDERS",
    "V3_BUILD1_SYSTEMS",
    "V3_PRODUCT_SYSTEMS",
    "SpendPlanRefusal",
    "v3_limits",
    "assert_v3_isolated_cache",
    "stamp_v3_spend",
    "v3_spent_usd",
    "shared_v3_cap_usd",
    "project_v3_spend_plan",
    "evaluate_v3_spend_gate",
    "assert_build2_allowed",
    "assert_addon_allowed",
    "sum_v3_ledger_spend",
    "audit_v3_call_logs_vs_spend",
]
