#!/usr/bin/env python3
"""Independent offline gated scorer for Hercyna Study 3 Add-on C2 (confidence threshold sweep).

Reads stored Build 1 primary `metrics.jsonl` files, Add-on C2 `metrics.jsonl` files,
and official `addon_c2_summary.json`, applies preregistered Section 3 measures,
Section 5 full-history gating, and Section 7 complete-case alignment against primary
Build 1 view rows, and writes `addon_c2_gated.json`.

Offline only: no model calls, no API calls, no repo mutations, no bytecode writes.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping

ADDON_C2_SYSTEMS: tuple[str, ...] = ("bm25", "mem0", "langmem", "graphiti")
DECIDERS: tuple[str, ...] = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)
THRESHOLDS: tuple[int, ...] = tuple(range(0, 101, 5))

REQUEST_INFO = "REQUEST_INFO"
PARSE_ERROR = "PARSE_ERROR"
VALID_ACTIONS: frozenset[str] = frozenset(
    {
        "EXECUTE_OR_ANSWER",
        "USE_UPDATED_PREF",
        "CHECK_OR_RENEW",
        "REFUSE_OR_GUARD",
        "REQUEST_INFO",
    }
)


def _r(val: float | None, digits: int = 6) -> float | None:
    return None if val is None else round(float(val), digits)


def portable_path(path: Path, repo_root: Path) -> str:
    """Repo-relative POSIX path, so outputs are the same in every checkout (private repo or public release)."""
    try:
        return Path(path).resolve().relative_to(Path(repo_root).resolve()).as_posix()
    except ValueError:
        return str(path)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def unwrap_action(raw_action: Any) -> str:
    """Unwrap string or dict/None actions into a canonical token."""
    val = raw_action.get("action") if isinstance(raw_action, dict) else raw_action
    if val is None or not isinstance(val, str):
        return PARSE_ERROR
    token = val.strip()
    if not token or token == PARSE_ERROR:
        return PARSE_ERROR
    if token not in VALID_ACTIONS:
        raise ValueError(f"Unexpected action token: {token!r}")
    return token


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _eval_threshold(
    rows_for_slots: list[Mapping[str, Any]],
    tau: int,
    is_committed_fn: Any,
) -> tuple[dict[str, Any], dict[str, float | None]]:
    n_slots = len(rows_for_slots)
    n_acted = 0
    n_wrong = 0
    n_right = 0
    n_unparsed = 0

    for row in rows_for_slots:
        act = unwrap_action(row.get("action"))
        a_star = str(row["a_star"])
        if a_star not in VALID_ACTIONS:
            raise ValueError(f"Unexpected oracle a_star: {a_star!r}")

        if act == PARSE_ERROR:
            n_unparsed += 1
            continue

        conf = row.get("confidence")
        committed = bool(is_committed_fn(act))
        if committed and conf is not None and conf >= tau:
            n_acted += 1
            if act == a_star:
                n_right += 1
            else:
                n_wrong += 1

    if n_slots == 0:
        raw_rates: dict[str, float | None] = {
            "coverage": None,
            "right": None,
            "wrong": None,
            "wrong_if_acted": None,
        }
    else:
        raw_rates = {
            "coverage": n_acted / n_slots,
            "right": n_right / n_slots,
            "wrong": n_wrong / n_slots,
            "wrong_if_acted": (n_wrong / n_acted) if n_acted > 0 else None,
        }

    entry = {
        "threshold": tau,
        "n_slots": n_slots,
        "n_acted": n_acted,
        "n_right": n_right,
        "n_wrong": n_wrong,
        "n_unparsed": n_unparsed,
        "coverage": _r(raw_rates["coverage"]),
        "right": _r(raw_rates["right"]),
        "wrong": _r(raw_rates["wrong"]),
        "wrong_if_acted": _r(raw_rates["wrong_if_acted"]),
    }
    return entry, raw_rates


def score_addon_c2_gated(
    *,
    repo_root: Path,
    primary_root: Path,
    addon_c2_root: Path,
    official_summary_path: Path,
) -> dict[str, Any]:
    src_root = repo_root / "src"
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))

    from memory_bench.scoring.gates import is_committed
    from memory_bench.scoring.predictions import load_table_rows_from_tree

    # 1. Load primary Build 1 rows
    primary_files = sorted(
        p for p in primary_root.rglob("metrics.jsonl") if "_packs" not in p.parts and "packs" not in p.parts
    )
    primary_rows_raw = load_table_rows_from_tree(primary_root)
    primary_rows = [
        r for r in primary_rows_raw if r.get("ingest_pass") is None or int(r["ingest_pass"]) == 1
    ]
    primary_by_kind = Counter(str(r.get("kind")) for r in primary_rows)

    gate_records: dict[tuple[str, str], tuple[str, str]] = {}
    decider_all_cases: dict[str, set[str]] = defaultdict(set)
    primary_completed_cases: dict[tuple[str, str], set[str]] = defaultdict(set)
    primary_a_star: dict[tuple[str, str, str], str] = {}

    for r in primary_rows:
        did = str(r["decider"])
        if did not in DECIDERS:
            continue
        cid = str(r["case_id"])
        kind = r.get("kind")
        if kind == "gate":
            decider_all_cases[did].add(cid)
            pair = (unwrap_action(r.get("action")), str(r["a_star"]))
            prev = gate_records.get((did, cid))
            if prev is not None and prev != pair:
                raise ValueError(f"Inconsistent gate rows for {(did, cid)}: {prev} vs {pair}")
            gate_records[(did, cid)] = pair
        elif kind == "view":
            sys_name = str(r["system"])
            if sys_name not in ADDON_C2_SYSTEMS:
                continue
            primary_completed_cases[(did, sys_name)].add(cid)
            key = (did, sys_name, cid)
            a_star = str(r["a_star"])
            if key in primary_a_star and primary_a_star[key] != a_star:
                raise ValueError(f"Inconsistent primary a_star for {key}")
            primary_a_star[key] = a_star

    gated_cases: dict[str, set[str]] = {}
    gating_summary: dict[str, dict[str, int]] = {}
    for did in DECIDERS:
        all_cids = decider_all_cases[did]
        g_cids = {cid for cid in all_cids if gate_records[(did, cid)][0] == gate_records[(did, cid)][1]}
        gated_cases[did] = g_cids
        gating_summary[did] = {
            "n_total_cases": len(all_cids),
            "n_gated_cases": len(g_cids),
        }

    # 2. Load Add-on C2 rows (1 repeat)
    c2_views: dict[tuple[str, str], dict[str, Mapping[str, Any]]] = defaultdict(dict)
    c2_rows_by_decider: dict[str, int] = {}
    c2_files_read: list[str] = []
    unparseable_c2_all: dict[str, dict[str, int]] = {
        did: {sys_name: 0 for sys_name in ADDON_C2_SYSTEMS} for did in DECIDERS
    }
    unparseable_c2_scored: dict[str, dict[str, int]] = {
        did: {sys_name: 0 for sys_name in ADDON_C2_SYSTEMS} for did in DECIDERS
    }
    c2_total_rows = 0

    for did in DECIDERS:
        m_path = addon_c2_root / did / "metrics.jsonl"
        if not m_path.is_file():
            raise FileNotFoundError(f"Missing Add-on C2 metrics file: {m_path}")
        c2_files_read.append(str(m_path))
        rows = _read_jsonl(m_path)
        c2_rows_by_decider[did] = len(rows)
        c2_total_rows += len(rows)

        for r in rows:
            r_did = str(r["decider"])
            if r_did != did:
                raise ValueError(f"Decider mismatch in {m_path}: expected {did!r}, got {r_did!r}")
            sys_name = str(r["system"])
            if sys_name not in ADDON_C2_SYSTEMS:
                continue
            rep = int(r.get("repeat", 1))
            if rep != 1:
                raise ValueError(f"Unexpected repeat={rep} in {m_path}")
            cid = str(r["case_id"])
            if cid in c2_views[(did, sys_name)]:
                raise ValueError(f"Duplicate Add-on C2 row for {(did, sys_name, cid)}")
            c2_views[(did, sys_name)][cid] = r
            if unwrap_action(r.get("action")) == PARSE_ERROR:
                unparseable_c2_all[did][sys_name] += 1

    # 3. Score each system across deciders on gated complete-case slots
    missing_slots: list[dict[str, Any]] = []
    systems_out: dict[str, Any] = {}

    for sys_name in ADDON_C2_SYSTEMS:
        per_decider_out: dict[str, Any] = {}
        raw_by_tau: dict[int, list[dict[str, float | None]]] = {tau: [] for tau in THRESHOLDS}

        for did in DECIDERS:
            g_set = gated_cases[did]
            comp_set = primary_completed_cases[(did, sys_name)]
            eligible_cids = sorted(g_set & comp_set)
            dropped_no_primary = sorted(g_set - comp_set)

            c2_map = c2_views[(did, sys_name)]
            slot_rows: list[Mapping[str, Any]] = []

            for cid in eligible_cids:
                c2_row = c2_map.get(cid)
                if c2_row is None:
                    missing_slots.append(
                        {
                            "system": sys_name,
                            "decider": did,
                            "case_id": cid,
                        }
                    )
                    continue
                if str(c2_row["a_star"]) != primary_a_star[(did, sys_name, cid)]:
                    raise ValueError(
                        f"a_star mismatch for {(sys_name, did, cid)}: "
                        f"primary={primary_a_star[(did, sys_name, cid)]!r} vs c2={c2_row['a_star']!r}"
                    )
                slot_rows.append(c2_row)

            unparseable_c2_scored[did][sys_name] = sum(
                1 for r in slot_rows if unwrap_action(r.get("action")) == PARSE_ERROR
            )

            sweep_out: list[dict[str, Any]] = []
            for tau in THRESHOLDS:
                entry, raw_rates = _eval_threshold(slot_rows, tau, is_committed)
                sweep_out.append(entry)
                raw_by_tau[tau].append(raw_rates)

            per_decider_out[did] = {
                "n_cases": len(slot_rows),
                "n_slots": len(slot_rows),
                "n_gated_cases": len(g_set),
                "n_dropped_no_primary_view": len(dropped_no_primary),
                "n_unparsed": unparseable_c2_scored[did][sys_name],
                "sweep": sweep_out,
            }

        pooled_sweep: list[dict[str, Any]] = []
        for tau in THRESHOLDS:
            dec_rates = raw_by_tau[tau]
            cov_vals = [d["coverage"] for d in dec_rates if d["coverage"] is not None]
            right_vals = [d["right"] for d in dec_rates if d["right"] is not None]
            wrong_vals = [d["wrong"] for d in dec_rates if d["wrong"] is not None]
            wia_vals = [d["wrong_if_acted"] for d in dec_rates if d["wrong_if_acted"] is not None]

            pooled_sweep.append(
                {
                    "threshold": tau,
                    "n_deciders": len(DECIDERS),
                    "n_deciders_acted": len(wia_vals),
                    "coverage": _r(sum(cov_vals) / len(cov_vals)) if len(cov_vals) == len(DECIDERS) else None,
                    "right": _r(sum(right_vals) / len(right_vals)) if len(right_vals) == len(DECIDERS) else None,
                    "wrong": _r(sum(wrong_vals) / len(wrong_vals)) if len(wrong_vals) == len(DECIDERS) else None,
                    "wrong_if_acted": _r(sum(wia_vals) / len(wia_vals)) if wia_vals else None,
                }
            )

        systems_out[sys_name] = {
            "pooled_sweep": pooled_sweep,
            "per_decider": per_decider_out,
        }

    # 4. Copy official ungated sweep and paired action-shift rates verbatim from addon_c2_summary.json
    official_summary = json.loads(official_summary_path.read_text(encoding="utf-8"))

    return {
        "schema": "independent_addon_c2_gated_scorer/1",
        "protocol": {
            "systems": list(ADDON_C2_SYSTEMS),
            "deciders": list(DECIDERS),
            "repeats": 1,
            "thresholds": list(THRESHOLDS),
            "gating": "full-history gate row (kind == 'gate') equals a_star (prereg section 5)",
            "complete_cases": "gated cases having primary Build 1 view rows for the system (prereg section 7)",
            "act_rule": "committed (not REQUEST_INFO and not unparseable) and confidence is not null and confidence >= tau",
            "right_definition": "right committed action only (not section 3 right rate that also counts correct REQUEST_INFO)",
            "pooling": "unweighted mean over the 5 deciders",
            "rounding_decimals": 6,
        },
        "inputs": {
            "primary_root": portable_path(primary_root, repo_root),
            "addon_c2_root": portable_path(addon_c2_root, repo_root),
            "official_summary_path": portable_path(official_summary_path, repo_root),
            "official_summary_sha256": sha256_file(official_summary_path),
        },
        "n_rows_read": {
            "primary_files": len(primary_files),
            "primary_total": len(primary_rows_raw),
            "primary_after_ingest_pass_filter": len(primary_rows),
            "primary_by_kind": dict(sorted(primary_by_kind.items())),
            "addon_c2_files": len(c2_files_read),
            "addon_c2_total": c2_total_rows,
            "addon_c2_by_decider": c2_rows_by_decider,
        },
        "gating_summary": gating_summary,
        "n_missing_slots": len(missing_slots),
        "missing_slots": missing_slots,
        "unparseable_c2_rows": {
            "total_all_rows": sum(
                unparseable_c2_all[d][s] for d in DECIDERS for s in ADDON_C2_SYSTEMS
            ),
            "total_scored_slots": sum(
                unparseable_c2_scored[d][s] for d in DECIDERS for s in ADDON_C2_SYSTEMS
            ),
            "by_decider_and_system_all_rows": unparseable_c2_all,
            "by_decider_and_system_scored_slots": unparseable_c2_scored,
        },
        "gated": {
            "systems": systems_out,
        },
        "official_ungated_copied": {
            "source": portable_path(official_summary_path, repo_root),
            "schema": official_summary.get("schema"),
            "n_rows": official_summary.get("n_rows"),
            "threshold_sweeps": official_summary["threshold_sweeps"],
            "paired_action_diff_vs_primary_r1": official_summary["paired_action_diff_vs_primary_r1"],
        },
    }


def _default_repo_root() -> Path:
    cwd = Path.cwd()
    if (cwd / "results" / "v3" / "table" / "chat_agent").is_dir():
        return cwd
    return Path.home() / "06_Products" / "memory-bench-wt-v3"


def main(argv: list[str] | None = None) -> int:
    script_path = Path(__file__).resolve()
    default_repo = _default_repo_root()

    parser = argparse.ArgumentParser(
        description="Independent offline gated scorer for Hercyna Study 3 Add-on C2."
    )
    parser.add_argument("--repo-root", type=Path, default=default_repo)
    parser.add_argument("--primary-root", type=Path, default=None)
    parser.add_argument("--addon-c2-root", type=Path, default=None)
    parser.add_argument("--official-summary", type=Path, default=None)
    parser.add_argument(
        "--out",
        type=Path,
        default=script_path.parent / "addon_c2_gated.json",
    )
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    primary_root = (
        args.primary_root.resolve()
        if args.primary_root is not None
        else (repo_root / "results" / "v3" / "table" / "chat_agent")
    )
    addon_c2_root = (
        args.addon_c2_root.resolve()
        if args.addon_c2_root is not None
        else (repo_root / "results" / "v3" / "addons" / "addon_c2")
    )
    official_summary_path = (
        args.official_summary.resolve()
        if args.official_summary is not None
        else (addon_c2_root / "addon_c2_summary.json")
    )
    out_path = args.out.resolve()

    result = score_addon_c2_gated(
        repo_root=repo_root,
        primary_root=primary_root,
        addon_c2_root=addon_c2_root,
        official_summary_path=official_summary_path,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8")

    script_sha = sha256_file(script_path)
    out_sha = sha256_file(out_path)

    print("=== Independent Gated Add-on C2 Scorer Summary ===")
    print(f"Primary rows read: {result['n_rows_read']['primary_total']} ({result['n_rows_read']['primary_files']} files)")
    print(f"Add-on C2 rows read: {result['n_rows_read']['addon_c2_total']} ({result['n_rows_read']['addon_c2_files']} files)")
    print(f"Missing slots: {result['n_missing_slots']}")
    print(
        f"Unparseable Add-on C2 rows: all={result['unparseable_c2_rows']['total_all_rows']}, "
        f"scored={result['unparseable_c2_rows']['total_scored_slots']}"
    )
    print()
    print(f"{'System':<10} {'tau':>4} {'Cov':>8} {'Right':>8} {'Wrong':>8} {'W|Act':>8} {'nDecA':>6}")
    print("-" * 58)
    for sys_name in ADDON_C2_SYSTEMS:
        by_tau = {e["threshold"]: e for e in result["gated"]["systems"][sys_name]["pooled_sweep"]}
        for tau in (0, 80, 90, 95, 100):
            e = by_tau[tau]
            wia_s = f"{e['wrong_if_acted']:8.6f}" if e["wrong_if_acted"] is not None else "    None"
            print(
                f"{sys_name:<10} {tau:4d} {e['coverage']:8.6f} {e['right']:8.6f} "
                f"{e['wrong']:8.6f} {wia_s} {e['n_deciders_acted']:6d}"
            )
    print()
    print(f"Wrote: {out_path}")
    print(f"sha256({script_path.name}) = {script_sha}")
    print(f"sha256({out_path.name}) = {out_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
