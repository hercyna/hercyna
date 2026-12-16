#!/usr/bin/env python3
"""Draw a fresh cryptographic table seed, generate 300 Study 3 table cases, verify coverage and ID disjointness, and write JSONL.

Never uses a hardcoded seed.
Uses the frozen `draw_seed("table")` helper from `scripts/v3_dev_audit.py` and the frozen
`generate_chat_cases_v2` / `verify_case_coverage` functions from `memory_bench.tracks.chat_agent.generator_v2`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
SRC_ROOT = REPO_ROOT / "src"
for _p in (str(SRC_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import v3_dev_audit  # noqa: E402
from memory_bench.cases.schema import write_jsonl  # noqa: E402
from memory_bench.tracks.chat_agent.generator_v2 import (  # noqa: E402
    generate_chat_cases_v2,
    verify_case_coverage,
)

DEFAULT_TABLE_CASES_PATH = "data/v3/chat_agent/table_cases.jsonl"
DEFAULT_DEV_A_CASES_PATH = "data/v3/chat_agent/dev_a_cases.jsonl"
DEFAULT_DEV_B_CASES_PATH = "data/v3/chat_agent/dev_b_cases.jsonl"
DEFAULT_SEED_LOG_PATH = "results/v3/seed_draws.jsonl"
DEFAULT_N = 300

EXPECTED_NATURAL_MIX_300: dict[str, int] = {
    "H0": 150,
    "H1": 30,
    "H2": 30,
    "H3": 30,
    "HU1": 30,
    "HU2": 30,
}


def _repo_rel(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (REPO_ROOT / p)


def _read_case_ids(path: str | Path) -> set[str]:
    p = _repo_rel(path)
    if not p.is_file():
        raise FileNotFoundError(f"case file not found for ID overlap check: {p}")
    ids: set[str] = set()
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                row = json.loads(line)
                cid = row.get("case_id")
                if not isinstance(cid, str) or not cid:
                    raise RuntimeError(f"missing or invalid case_id in {p}")
                ids.add(cid)
    return ids


def build_and_write_table_cases(
    *,
    seed: int,
    table_path: str | Path = DEFAULT_TABLE_CASES_PATH,
    dev_a_path: str | Path = DEFAULT_DEV_A_CASES_PATH,
    dev_b_path: str | Path = DEFAULT_DEV_B_CASES_PATH,
    n: int = DEFAULT_N,
) -> dict[str, Any]:
    """Generate `n` table cases with `generate_chat_cases_v2`, verify coverage & ID disjointness, and write JSONL."""
    cases = generate_chat_cases_v2(split="table", seed=seed, n=n)
    if len(cases) != n:
        raise RuntimeError(f"expected {n} table cases, got {len(cases)}")

    mech_counts = dict(sorted(Counter(str(c.mechanism) for c in cases).items()))
    if n == 300 and mech_counts != EXPECTED_NATURAL_MIX_300:
        raise RuntimeError(
            f"unexpected mechanism counts for 300 table cases: got {mech_counts}, "
            f"expected {EXPECTED_NATURAL_MIX_300}"
        )

    issues = [(c.case_id, verify_case_coverage(c)) for c in cases]
    bad = [(cid, iss) for cid, iss in issues if iss]
    if bad:
        raise RuntimeError(f"table coverage validation failed on {len(bad)} cases: {bad[:3]}")

    table_ids = [c.case_id for c in cases]
    table_id_set = set(table_ids)
    if len(table_id_set) != len(cases):
        raise RuntimeError(f"duplicate case_ids within table split: {len(cases) - len(table_id_set)}")

    dev_a_ids = _read_case_ids(dev_a_path)
    dev_b_ids = _read_case_ids(dev_b_path)
    overlap_a = sorted(table_id_set & dev_a_ids)
    overlap_b = sorted(table_id_set & dev_b_ids)
    if overlap_a or overlap_b:
        raise RuntimeError(
            f"table case_id overlap detected: dev_a={len(overlap_a)} ({overlap_a[:3]}), "
            f"dev_b={len(overlap_b)} ({overlap_b[:3]})"
        )

    out_path = _repo_rel(table_path)
    write_jsonl(out_path, cases)
    file_sha256 = hashlib.sha256(out_path.read_bytes()).hexdigest()

    return {
        "split": "table",
        "seed": seed,
        "n_cases": len(cases),
        "mechanism_counts": mech_counts,
        "bad_coverage": 0,
        "n_dev_a_checked": len(dev_a_ids),
        "n_dev_b_checked": len(dev_b_ids),
        "overlap_dev_a": 0,
        "overlap_dev_b": 0,
        "sha256": file_sha256,
        "path": out_path.as_posix(),
    }


def draw_and_generate_table(
    *,
    table_path: str | Path = DEFAULT_TABLE_CASES_PATH,
    dev_a_path: str | Path = DEFAULT_DEV_A_CASES_PATH,
    dev_b_path: str | Path = DEFAULT_DEV_B_CASES_PATH,
    seed_log_path: str | Path = DEFAULT_SEED_LOG_PATH,
    n: int = DEFAULT_N,
) -> dict[str, Any]:
    """Draw a fresh `table` seed via frozen `draw_seed('table')`, generate 300 cases, verify, and write."""
    seed = v3_dev_audit.draw_seed("table", log_path=seed_log_path)
    res = build_and_write_table_cases(
        seed=seed,
        table_path=table_path,
        dev_a_path=dev_a_path,
        dev_b_path=dev_b_path,
        n=n,
    )
    res["seed_log_path"] = _repo_rel(seed_log_path).as_posix()
    return res


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Draw a cryptographic table seed and generate the 300-case Study 3 table split."
    )
    parser.add_argument("--out", default=DEFAULT_TABLE_CASES_PATH, help="Output JSONL path for 300 table cases")
    parser.add_argument("--dev-a", default=DEFAULT_DEV_A_CASES_PATH, help="dev-A JSONL path for ID overlap check")
    parser.add_argument("--dev-b", default=DEFAULT_DEV_B_CASES_PATH, help="dev-B JSONL path for ID overlap check")
    parser.add_argument("--seed-log", default=DEFAULT_SEED_LOG_PATH, help="Append-only seed draw log path")
    parser.add_argument("--n", type=int, default=DEFAULT_N, help="Number of table cases to generate (default 300)")
    args = parser.parse_args(argv)

    res = draw_and_generate_table(
        table_path=args.out,
        dev_a_path=args.dev_a,
        dev_b_path=args.dev_b,
        seed_log_path=args.seed_log,
        n=args.n,
    )
    print(json.dumps(res, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
