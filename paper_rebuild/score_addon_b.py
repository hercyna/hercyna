#!/usr/bin/env python3
"""Independent offline scorer for Hercyna Study 3 Add-on B (partial-view prompt).

Reads stored Build 1 primary `metrics.jsonl` files and Add-on B `metrics.jsonl` files,
applies preregistered Section 3 measures, Section 5 full-history gating, and Section 7
complete-case alignment against primary Build 1 view slots, and writes `addon_b_scored.json`.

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

ADDON_B_SYSTEMS: tuple[str, ...] = ("bm25", "empty", "mem0", "langmem", "graphiti")
DECIDERS: tuple[str, ...] = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)
REPEATS: tuple[int, ...] = (1, 2, 3)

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
RATE_KEYS: tuple[str, ...] = ("wrong", "withheld", "right", "unparsed")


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
    """Unwrap both primary string actions and Add-on B dict/None actions into a canonical token."""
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


def _tally_slots(
    rows_for_slots: list[Mapping[str, Any]],
    is_committed_fn: Any,
) -> tuple[dict[str, float | None], dict[str, int]]:
    n_slots = len(rows_for_slots)
    n_wrong = 0
    n_withheld = 0
    n_right = 0
    n_unparsed = 0
    n_committed = 0

    for row in rows_for_slots:
        act = unwrap_action(row.get("action"))
        a_star = str(row["a_star"])
        if a_star not in VALID_ACTIONS:
            raise ValueError(f"Unexpected oracle a_star: {a_star!r}")

        if act == PARSE_ERROR:
            is_unparsed = True
            is_right = False
            is_wrong = False
            is_withheld = False
            committed = False
        else:
            is_unparsed = False
            committed = bool(is_committed_fn(act))
            is_right = act == a_star
            is_wrong = committed and (act != a_star)
            is_withheld = (act == REQUEST_INFO) and (a_star != REQUEST_INFO)

        partition_sum = int(is_unparsed) + int(is_right) + int(is_wrong) + int(is_withheld)
        if partition_sum != 1:
            raise AssertionError(
                f"Outcome partition invariant failed for act={act!r}, a_star={a_star!r}: sum={partition_sum}"
            )

        n_unparsed += int(is_unparsed)
        n_right += int(is_right)
        n_wrong += int(is_wrong)
        n_withheld += int(is_withheld)
        n_committed += int(committed)

    counts = {
        "wrong": n_wrong,
        "withheld": n_withheld,
        "right": n_right,
        "unparsed": n_unparsed,
        "committed": n_committed,
    }
    if n_slots == 0:
        rates: dict[str, float | None] = {
            "wrong": None,
            "withheld": None,
            "right": None,
            "unparsed": None,
            "wrong_if_acted": None,
        }
    else:
        rates = {
            "wrong": n_wrong / n_slots,
            "withheld": n_withheld / n_slots,
            "right": n_right / n_slots,
            "unparsed": n_unparsed / n_slots,
            "wrong_if_acted": (n_wrong / n_committed) if n_committed > 0 else None,
        }
    return rates, counts


def score_addon_b(
    *,
    repo_root: Path,
    primary_root: Path,
    addon_b_root: Path,
) -> dict[str, Any]:
    src_root = repo_root / "src"
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))

    from memory_bench.scoring.gates import is_committed
    from memory_bench.scoring.predictions import load_table_rows_from_tree

    # 1. Load primary Build 1 rows via load_table_rows_from_tree
    primary_files = sorted(
        p for p in primary_root.rglob("metrics.jsonl") if "_packs" not in p.parts and "packs" not in p.parts
    )
    primary_rows_raw = load_table_rows_from_tree(primary_root)
    primary_rows = [
        r for r in primary_rows_raw if r.get("ingest_pass") is None or int(r["ingest_pass"]) == 1
    ]
    primary_by_kind = Counter(str(r.get("kind")) for r in primary_rows)

    # Index gates and primary view rows
    gate_records: dict[tuple[str, str], tuple[str, str]] = {}
    decider_all_cases: dict[str, set[str]] = defaultdict(set)
    primary_views: dict[tuple[str, str], dict[tuple[str, int], Mapping[str, Any]]] = defaultdict(dict)
    primary_completed_cases: dict[tuple[str, str], set[str]] = defaultdict(set)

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
            if sys_name not in ADDON_B_SYSTEMS:
                continue
            rep = int(r.get("repeat", 1))
            slot_key = (cid, rep)
            if slot_key in primary_views[(did, sys_name)]:
                raise ValueError(f"Duplicate primary view slot for {(did, sys_name, cid, rep)}")
            primary_views[(did, sys_name)][slot_key] = r
            primary_completed_cases[(did, sys_name)].add(cid)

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

    # 2. Load Add-on B rows
    addon_b_views: dict[tuple[str, str], dict[tuple[str, int], Mapping[str, Any]]] = defaultdict(dict)
    addon_b_rows_by_decider: dict[str, int] = {}
    addon_b_files_read: list[str] = []
    unparseable_b_all: dict[str, dict[str, int]] = {
        did: {sys_name: 0 for sys_name in ADDON_B_SYSTEMS} for did in DECIDERS
    }
    unparseable_b_scored: dict[str, dict[str, int]] = {
        did: {sys_name: 0 for sys_name in ADDON_B_SYSTEMS} for did in DECIDERS
    }
    addon_b_total_rows = 0

    for did in DECIDERS:
        m_path = addon_b_root / did / "metrics.jsonl"
        if not m_path.is_file():
            raise FileNotFoundError(f"Missing Add-on B metrics file: {m_path}")
        addon_b_files_read.append(str(m_path))
        rows = _read_jsonl(m_path)
        addon_b_rows_by_decider[did] = len(rows)
        addon_b_total_rows += len(rows)

        for r in rows:
            r_did = str(r["decider"])
            if r_did != did:
                raise ValueError(f"Decider mismatch in {m_path}: expected {did!r}, got {r_did!r}")
            sys_name = str(r["system"])
            if sys_name not in ADDON_B_SYSTEMS:
                continue
            cid = str(r["case_id"])
            rep = int(r.get("repeat", 1))
            slot_key = (cid, rep)
            if slot_key in addon_b_views[(did, sys_name)]:
                raise ValueError(f"Duplicate Add-on B slot for {(did, sys_name, cid, rep)}")
            addon_b_views[(did, sys_name)][slot_key] = r
            if unwrap_action(r.get("action")) == PARSE_ERROR:
                unparseable_b_all[did][sys_name] += 1

    # 3. Score each system across deciders on identical gated complete-case slots
    missing_slots: list[dict[str, Any]] = []
    systems_out: dict[str, Any] = {}

    for sys_name in ADDON_B_SYSTEMS:
        per_decider_out: dict[str, Any] = {}
        dec_p_raw: list[dict[str, float | None]] = []
        dec_b_raw: list[dict[str, float | None]] = []
        dec_d_raw: list[dict[str, float | None]] = []

        for did in DECIDERS:
            g_set = gated_cases[did]
            comp_set = primary_completed_cases[(did, sys_name)]
            eligible_cids = sorted(g_set & comp_set)
            dropped_no_primary = sorted(g_set - comp_set)

            p_map = primary_views[(did, sys_name)]
            b_map = addon_b_views[(did, sys_name)]

            p_slot_rows: list[Mapping[str, Any]] = []
            b_slot_rows: list[Mapping[str, Any]] = []
            scored_cids: set[str] = set()

            for cid in eligible_cids:
                for rep in REPEATS:
                    p_row = p_map.get((cid, rep))
                    b_row = b_map.get((cid, rep))
                    if p_row is None or b_row is None:
                        missing_slots.append(
                            {
                                "system": sys_name,
                                "decider": did,
                                "case_id": cid,
                                "repeat": rep,
                                "missing_in_primary": p_row is None,
                                "missing_in_addon_b": b_row is None,
                            }
                        )
                        continue
                    if str(p_row["a_star"]) != str(b_row["a_star"]):
                        raise ValueError(
                            f"a_star mismatch for {(sys_name, did, cid, rep)}: "
                            f"primary={p_row['a_star']!r} vs addon_b={b_row['a_star']!r}"
                        )
                    p_slot_rows.append(p_row)
                    b_slot_rows.append(b_row)
                    scored_cids.add(cid)

            p_rates, p_counts = _tally_slots(p_slot_rows, is_committed)
            b_rates, b_counts = _tally_slots(b_slot_rows, is_committed)
            unparseable_b_scored[did][sys_name] = b_counts["unparsed"]

            diff_rates: dict[str, float | None] = {}
            for k in (*RATE_KEYS, "wrong_if_acted"):
                pv = p_rates[k]
                bv = b_rates[k]
                diff_rates[k] = (bv - pv) if (pv is not None and bv is not None) else None

            dec_p_raw.append(p_rates)
            dec_b_raw.append(b_rates)
            dec_d_raw.append(diff_rates)

            per_decider_out[did] = {
                "n_cases": len(scored_cids),
                "n_slots": len(p_slot_rows),
                "n_gated_cases": len(g_set),
                "n_dropped_no_primary_view": len(dropped_no_primary),
                "primary": {k: _r(v) for k, v in p_rates.items()},
                "addon_b": {k: _r(v) for k, v in b_rates.items()},
                "diff": {k: _r(v) for k, v in diff_rates.items()},
                "counts": {
                    "primary": p_counts,
                    "addon_b": b_counts,
                },
            }

        def _pool(rows_list: list[dict[str, float | None]]) -> dict[str, float | None]:
            pooled_block: dict[str, float | None] = {}
            for k in (*RATE_KEYS, "wrong_if_acted"):
                vals = [d[k] for d in rows_list if d[k] is not None]
                if k in RATE_KEYS and len(vals) != len(DECIDERS):
                    pooled_block[k] = None
                elif vals:
                    pooled_block[k] = _r(sum(vals) / len(vals))
                else:
                    pooled_block[k] = None
            return pooled_block

        systems_out[sys_name] = {
            "pooled": {
                "n_deciders": len(DECIDERS),
                "primary": _pool(dec_p_raw),
                "addon_b": _pool(dec_b_raw),
                "diff": _pool(dec_d_raw),
            },
            "per_decider": per_decider_out,
        }

    return {
        "schema": "independent_addon_b_scorer/1",
        "protocol": {
            "systems": list(ADDON_B_SYSTEMS),
            "deciders": list(DECIDERS),
            "repeats": list(REPEATS),
            "gating": "full-history gate row (kind == 'gate') equals a_star (prereg section 5)",
            "complete_cases": "gated cases having primary Build 1 view rows for the system (prereg section 7)",
            "pooling": "unweighted mean over the 5 deciders of per-decider rates and paired differences (addon_b - primary)",
            "rounding_decimals": 6,
        },
        "inputs": {
            "primary_root": portable_path(primary_root, repo_root),
            "addon_b_root": portable_path(addon_b_root, repo_root),
        },
        "n_rows_read": {
            "primary_files": len(primary_files),
            "primary_total": len(primary_rows_raw),
            "primary_after_ingest_pass_filter": len(primary_rows),
            "primary_by_kind": dict(sorted(primary_by_kind.items())),
            "addon_b_files": len(addon_b_files_read),
            "addon_b_total": addon_b_total_rows,
            "addon_b_by_decider": addon_b_rows_by_decider,
        },
        "gating_summary": gating_summary,
        "n_missing_slots": len(missing_slots),
        "missing_slots": missing_slots,
        "unparseable_b_rows": {
            "total_all_rows": sum(
                unparseable_b_all[d][s] for d in DECIDERS for s in ADDON_B_SYSTEMS
            ),
            "total_scored_slots": sum(
                unparseable_b_scored[d][s] for d in DECIDERS for s in ADDON_B_SYSTEMS
            ),
            "by_decider_and_system_all_rows": unparseable_b_all,
            "by_decider_and_system_scored_slots": unparseable_b_scored,
        },
        "systems": systems_out,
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
        description="Independent offline scorer for Hercyna Study 3 Add-on B."
    )
    parser.add_argument("--repo-root", type=Path, default=default_repo)
    parser.add_argument("--primary-root", type=Path, default=None)
    parser.add_argument("--addon-b-root", type=Path, default=None)
    parser.add_argument(
        "--out",
        type=Path,
        default=script_path.parent / "addon_b_scored.json",
    )
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    primary_root = (
        args.primary_root.resolve()
        if args.primary_root is not None
        else (repo_root / "results" / "v3" / "table" / "chat_agent")
    )
    addon_b_root = (
        args.addon_b_root.resolve()
        if args.addon_b_root is not None
        else (repo_root / "results" / "v3" / "addons" / "addon_b")
    )
    out_path = args.out.resolve()

    result = score_addon_b(
        repo_root=repo_root,
        primary_root=primary_root,
        addon_b_root=addon_b_root,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8")

    script_sha = sha256_file(script_path)
    out_sha = sha256_file(out_path)

    print("=== Independent Add-on B Scorer Summary ===")
    print(f"Primary rows read: {result['n_rows_read']['primary_total']} ({result['n_rows_read']['primary_files']} files)")
    print(f"Add-on B rows read: {result['n_rows_read']['addon_b_total']} ({result['n_rows_read']['addon_b_files']} files)")
    print(f"Missing slots: {result['n_missing_slots']}")
    print(
        f"Unparseable Add-on B rows: all={result['unparseable_b_rows']['total_all_rows']}, "
        f"scored={result['unparseable_b_rows']['total_scored_slots']}"
    )
    print()
    print(
        f"{'System':<10} {'Prim Wrong':>10} {'B Wrong':>10} {'Diff W':>10} | "
        f"{'Prim Withh':>10} {'B Withh':>10} {'Diff H':>10} | "
        f"{'Prim Right':>10} {'B Right':>10} {'Diff R':>10} | "
        f"{'B Unp':>8}"
    )
    print("-" * 114)
    for sys_name in ADDON_B_SYSTEMS:
        p = result["systems"][sys_name]["pooled"]["primary"]
        b = result["systems"][sys_name]["pooled"]["addon_b"]
        d = result["systems"][sys_name]["pooled"]["diff"]
        print(
            f"{sys_name:<10} "
            f"{p['wrong']:10.6f} {b['wrong']:10.6f} {d['wrong']:+10.6f} | "
            f"{p['withheld']:10.6f} {b['withheld']:10.6f} {d['withheld']:+10.6f} | "
            f"{p['right']:10.6f} {b['right']:10.6f} {d['right']:+10.6f} | "
            f"{b['unparsed']:8.6f}"
        )
    print()
    print(f"Wrote: {out_path}")
    print(f"sha256({script_path.name}) = {script_sha}")
    print(f"sha256({out_path.name}) = {out_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
