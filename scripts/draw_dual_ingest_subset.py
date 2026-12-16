#!/usr/bin/env python3
"""Draw the Study 2 dual-ingest 60-case stratified subset (Step 11 / A1).

Reads only `case_id` and `mechanism` from `data/v2/chat_agent/table_cases.jsonl` (never inspects
case text or pass-1 outputs), draws a seed with `secrets.randbelow(2**31)`, logs the draw to
`results/v2/seed_draws.jsonl`, and writes `configs/v2/dual_ingest.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import secrets
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES_PATH = REPO_ROOT / "data" / "v2" / "chat_agent" / "table_cases.jsonl"
DEFAULT_EXCUSED_PATH = REPO_ROOT / "configs" / "v2" / "excused_ingest_errors.json"
DEFAULT_SEED_DRAWS_PATH = REPO_ROOT / "results" / "v2" / "seed_draws.jsonl"
DEFAULT_OUT_PATH = REPO_ROOT / "configs" / "v2" / "dual_ingest.json"

STRATA_COUNTS: dict[str, int] = {
    "H0": 30,
    "H1": 6,
    "H2": 6,
    "H3": 6,
    "HU1": 6,
    "HU2": 6,
}

STRATA_ORDER: tuple[str, ...] = ("H0", "H1", "H2", "H3", "HU1", "HU2")

TABLE_DECIDERS: tuple[str, ...] = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)

CACHE_RULE = "fresh store, fresh memory-side cache, fresh decider cache, same pins, same memory-side model"


def load_case_strata(cases_path: Path) -> list[tuple[int, str, str]]:
    """Read `(table_index, case_id, mechanism)` from JSONL without accessing case text or actions."""
    rows: list[tuple[int, str, str]] = []
    with cases_path.open("r", encoding="utf-8") as fh:
        for idx, raw in enumerate(fh):
            line = raw.strip()
            if not line:
                continue
            obj = json.loads(line)
            rows.append((idx, str(obj["case_id"]), str(obj["mechanism"])))
    return rows


def cases_file_sha256(cases_path: Path) -> str:
    """Compute canonical `F.cases_sha256` without importing optional dependencies."""
    h = hashlib.sha256()
    with cases_path.open("r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            obj = json.loads(line)
            h.update(str(obj["case_id"]).encode("utf-8"))
            h.update(b"\n")
    return h.hexdigest()


def draw_subset(
    cases_meta: list[tuple[int, str, str]],
    seed: int,
    strata_counts: dict[str, int] | None = None,
) -> tuple[list[str], dict[str, list[str]]]:
    """Deterministically sample stratified case IDs and return `(table_order_ids, by_stratum)`."""
    counts = dict(strata_counts or STRATA_COUNTS)
    rng = random.Random(int(seed))
    index_by_id: dict[str, int] = {cid: idx for idx, cid, _mech in cases_meta}
    by_stratum_pool: dict[str, list[str]] = {m: [] for m in STRATA_ORDER}
    for _idx, cid, mech in cases_meta:
        if mech in by_stratum_pool:
            by_stratum_pool[mech].append(cid)

    picked_by_stratum: dict[str, list[str]] = {}
    selected_all: list[str] = []
    for mech in STRATA_ORDER:
        k = int(counts[mech])
        pool = by_stratum_pool[mech]
        if len(pool) < k:
            raise ValueError(f"stratum {mech} has only {len(pool)} cases, need {k}")
        chosen = rng.sample(pool, k)
        chosen.sort(key=lambda cid: index_by_id[cid])
        picked_by_stratum[mech] = chosen
        selected_all.extend(chosen)

    selected_all.sort(key=lambda cid: index_by_id[cid])
    return selected_all, picked_by_stratum


def _git_head(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return proc.stdout.strip()


def build_dual_ingest_config(
    *,
    seed: int,
    cases_path: Path,
    excused_path: Path,
    seed_draws_rel: str = "results/v2/seed_draws.jsonl",
) -> dict[str, Any]:
    """Assemble `configs/v2/dual_ingest.json` deterministically from a drawn seed."""
    cases_meta = load_case_strata(cases_path)
    ordered_ids, by_stratum = draw_subset(cases_meta, seed, STRATA_COUNTS)
    subset_set = set(ordered_ids)

    excused = json.loads(excused_path.read_text(encoding="utf-8"))
    exc_sys = excused.get("systems") or {}
    probe_case_ids = {
        "graphiti/e25": list(exc_sys.get("graphiti/e25") or []),
        "mem0/k25": list(exc_sys.get("mem0/k25") or []),
    }
    probe_overlap = {
        k: [cid for cid in ids if cid in subset_set]
        for k, ids in probe_case_ids.items()
    }

    return {
        "schema": "memory_bench.dual_ingest_config/1",
        "status": "exploratory_post_hoc",
        "protocol_step": 11,
        "seed": int(seed),
        "seed_source": "secrets.randbelow(2**31)",
        "seed_draws_file": seed_draws_rel,
        "cases_path": "data/v2/chat_agent/table_cases.jsonl",
        "cases_sha256": cases_file_sha256(cases_path),
        "subset_size": len(ordered_ids),
        "strata_counts": dict(STRATA_COUNTS),
        "subset_case_ids": ordered_ids,
        "subset_by_stratum": by_stratum,
        "probe_excused_source": "configs/v2/excused_ingest_errors.json",
        "probe_case_ids": probe_case_ids,
        "probe_overlap_with_subset_60": probe_overlap,
        "cache_rule": CACHE_RULE,
        "products": {
            "mem0": {
                "adapter_config": "configs/v2/adapters/mem0-k25.json",
                "config_label": "k25",
                "venv": ".venv-mem0",
            },
            "langmem": {
                "adapter_config": "configs/v2/adapters/langmem-c25.json",
                "config_label": "c25",
                "venv": ".venv-langmem",
            },
            "graphiti": {
                "adapter_config": "configs/v2/adapters/graphiti-e25.json",
                "config_label": "e25",
                "venv": ".venv-graphiti",
            },
        },
        "memory_side_config": "configs/v2/memory-side/opencode-deepseek-v4.1-flash-bge-m3.json",
        "deciders": list(TABLE_DECIDERS),
        "budget": 1000,
        "repeats": 3,
        "ingest_pass": 2,
        "cap_usd": 8.0,
        "ledger": "main",
    }


def append_seed_draw(
    seed_draws_path: Path,
    *,
    seed: int,
    git_head: str,
    cases_sha256: str,
) -> dict[str, Any]:
    row = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bits": 31,
        "git_head": git_head,
        "meta": {
            "n_cases": sum(STRATA_COUNTS.values()),
            "strata": dict(STRATA_COUNTS),
            "table_cases_sha256": cases_sha256,
        },
        "purpose": "dual_ingest_subset",
        "seed": int(seed),
        "source": "secrets.randbelow",
    }
    seed_draws_path.parent.mkdir(parents=True, exist_ok=True)
    with seed_draws_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n")
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Draw Study 2 dual-ingest 60-case stratified subset.")
    ap.add_argument("--seed", type=int, default=None, help="Optional fixed 31-bit seed (defaults to secrets.randbelow)")
    ap.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    ap.add_argument("--excused", type=Path, default=DEFAULT_EXCUSED_PATH)
    ap.add_argument("--seed-draws", type=Path, default=DEFAULT_SEED_DRAWS_PATH)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    ap.add_argument("--no-append-seed", action="store_true", help="Do not append to seed_draws.jsonl")
    args = ap.parse_args(argv)

    seed = int(args.seed) if args.seed is not None else int(secrets.randbelow(2**31))
    cfg = build_dual_ingest_config(seed=seed, cases_path=args.cases, excused_path=args.excused)

    if not args.no_append_seed:
        row = append_seed_draw(
            args.seed_draws,
            seed=seed,
            git_head=_git_head(REPO_ROOT),
            cases_sha256=cfg["cases_sha256"],
        )
        print(f"seed_draw={json.dumps(row, sort_keys=True)}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote={args.out} subset_size={cfg['subset_size']} seed={seed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
