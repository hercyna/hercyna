#!/usr/bin/env python3
"""Draw a fresh cryptographic dev-B seed, sample the 72-case gate split (6x6x2), verify coverage, and write JSONL.

Never uses the frozen hardcoded DEV_B_SEED constant from scripts/v3_dev_audit.py.
Uses the frozen `draw_seed("dev_b")` and `sample_dev_b_gate_72` helpers from scripts/v3_dev_audit.py.
"""

from __future__ import annotations

import argparse
import json
import sys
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

DEFAULT_DEV_B_CASES_PATH = "data/v3/chat_agent/dev_b_cases.jsonl"
DEFAULT_SEED_LOG_PATH = "results/v3/seed_draws.jsonl"
DEFAULT_POOL_N = 300


def _repo_rel(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (REPO_ROOT / p)


def build_and_write_dev_b_gate(
    *,
    seed: int,
    dev_b_path: str | Path = DEFAULT_DEV_B_CASES_PATH,
    pool_n: int = DEFAULT_POOL_N,
) -> dict[str, Any]:
    """Generate the dev-B pool, sample 72 balanced gate cases (6x6x2), verify coverage, and write JSONL."""
    pool = generate_chat_cases_v2(split="dev_b", seed=seed, n=pool_n)
    cases_72 = v3_dev_audit.sample_dev_b_gate_72(pool, seed=seed)
    if len(cases_72) != 72:
        raise RuntimeError(f"expected 72 dev-B gate cases, got {len(cases_72)}")

    issues = [(c.case_id, verify_case_coverage(c)) for c in cases_72]
    bad = [(cid, iss) for cid, iss in issues if iss]
    if bad:
        raise RuntimeError(f"dev-B coverage validation failed on {len(bad)} cases: {bad[:3]}")

    out_path = _repo_rel(dev_b_path)
    write_jsonl(out_path, cases_72)
    return {
        "split": "dev_b",
        "seed": seed,
        "pool_n": len(pool),
        "n_cases": len(cases_72),
        "bad_coverage": 0,
        "case_ids": [c.case_id for c in cases_72],
        "path": out_path.as_posix(),
    }


def draw_and_generate_dev_b(
    *,
    dev_b_path: str | Path = DEFAULT_DEV_B_CASES_PATH,
    seed_log_path: str | Path = DEFAULT_SEED_LOG_PATH,
    pool_n: int = DEFAULT_POOL_N,
) -> dict[str, Any]:
    """Draw a fresh `dev_b` seed via frozen `draw_seed('dev_b')`, sample 72 cases, verify coverage, and write."""
    seed = v3_dev_audit.draw_seed("dev_b", log_path=seed_log_path)
    res = build_and_write_dev_b_gate(seed=seed, dev_b_path=dev_b_path, pool_n=pool_n)
    res["seed_log_path"] = _repo_rel(seed_log_path).as_posix()
    return res


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Draw a cryptographic dev-B seed and generate the 72-case Study 3 dev-B gate split."
    )
    parser.add_argument("--out", default=DEFAULT_DEV_B_CASES_PATH, help="Output JSONL path for 72 dev-B cases")
    parser.add_argument("--seed-log", default=DEFAULT_SEED_LOG_PATH, help="Append-only seed draw log path")
    parser.add_argument("--pool-n", type=int, default=DEFAULT_POOL_N, help="Pool size before 6x6x2 sampling")
    args = parser.parse_args(argv)

    res = draw_and_generate_dev_b(
        dev_b_path=args.out,
        seed_log_path=args.seed_log,
        pool_n=args.pool_n,
    )
    print(json.dumps(res, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
