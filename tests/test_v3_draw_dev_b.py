"""$0 tests for scripts/v3_draw_dev_b.py (fresh dev-B seed draw, 6x6x2 gate sampling, coverage guard)."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import v3_dev_audit  # noqa: E402
import v3_draw_dev_b  # noqa: E402
from memory_bench.cases.schema import read_jsonl  # noqa: E402
from memory_bench.tracks.chat_agent.generator_v2 import verify_case_coverage  # noqa: E402


def test_v3_draw_dev_b_fixed_seed_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixed_seed = 42424242
    assert fixed_seed != v3_dev_audit.DEV_B_SEED

    monkeypatch.setattr(v3_dev_audit.secrets, "randbits", lambda _bits: fixed_seed)

    out_jsonl = tmp_path / "dev_b_cases.jsonl"
    seed_log = tmp_path / "seed_draws.jsonl"
    rc = v3_draw_dev_b.main(["--out", str(out_jsonl), "--seed-log", str(seed_log), "--pool-n", "300"])
    assert rc == 0

    # Verify seed_draws.jsonl row
    log_lines = [line for line in seed_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(log_lines) == 1
    row = json.loads(log_lines[0])
    assert row["split"] == "dev_b"
    assert row["seed"] == fixed_seed
    assert isinstance(row["drawn_at_utc"], str) and "T" in row["drawn_at_utc"]
    assert isinstance(row["git_head"], str) and len(row["git_head"]) > 0

    # Verify 72 balanced (6 kinds x 6 slots x 2) cases with clean coverage
    cases = list(read_jsonl(out_jsonl))
    assert len(cases) == 72
    assert len({c.case_id for c in cases}) == 72
    pair_counts = Counter((c.mechanism, str((c.metadata or {}).get("slot") or "")) for c in cases)
    assert len(pair_counts) == 36
    assert set(pair_counts.values()) == {2}
    for c in cases:
        assert verify_case_coverage(c) == []

    # Determinism check with the same fixed seed
    out_jsonl_2 = tmp_path / "dev_b_cases_2.jsonl"
    res2 = v3_draw_dev_b.build_and_write_dev_b_gate(seed=fixed_seed, dev_b_path=out_jsonl_2, pool_n=300)
    assert res2["case_ids"] == [c.case_id for c in cases]


def test_v3_draw_dev_b_refuses_to_write_on_coverage_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out_jsonl = tmp_path / "should_not_exist.jsonl"
    monkeypatch.setattr(v3_draw_dev_b, "verify_case_coverage", lambda _c: ["synthetic coverage failure"])

    with pytest.raises(RuntimeError, match="dev-B coverage validation failed"):
        v3_draw_dev_b.build_and_write_dev_b_gate(seed=13579246, dev_b_path=out_jsonl, pool_n=300)

    assert not out_jsonl.exists()
