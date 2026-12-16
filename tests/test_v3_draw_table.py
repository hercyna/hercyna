"""$0 tests for scripts/v3_draw_table.py (fresh table seed draw, 300 natural mix, coverage & ID overlap guards)."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import v3_dev_audit  # noqa: E402
import v3_draw_table  # noqa: E402
from memory_bench.cases.schema import read_jsonl  # noqa: E402
from memory_bench.tracks.chat_agent.generator_v2 import verify_case_coverage  # noqa: E402


def _write_dummy_ids(path: Path, ids: list[str]) -> None:
    path.write_text("".join(json.dumps({"case_id": cid}) + "\n" for cid in ids), encoding="utf-8")


def test_v3_draw_table_fixed_seed_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixed_seed = 77777777
    monkeypatch.setattr(v3_dev_audit.secrets, "randbits", lambda _bits: fixed_seed)

    dev_a = tmp_path / "dev_a_cases.jsonl"
    dev_b = tmp_path / "dev_b_cases.jsonl"
    _write_dummy_ids(dev_a, ["cv3dev_526591139-0001", "cv3dev_526591139-0002"])
    _write_dummy_ids(dev_b, ["cv3dev_320661217-0001", "cv3dev_320661217-0002"])

    out_jsonl = tmp_path / "table_cases.jsonl"
    seed_log = tmp_path / "seed_draws.jsonl"
    rc = v3_draw_table.main(
        [
            "--out",
            str(out_jsonl),
            "--dev-a",
            str(dev_a),
            "--dev-b",
            str(dev_b),
            "--seed-log",
            str(seed_log),
            "--n",
            "300",
        ]
    )
    assert rc == 0

    log_lines = [line for line in seed_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(log_lines) == 1
    row = json.loads(log_lines[0])
    assert row["split"] == "table"
    assert row["seed"] == fixed_seed
    assert isinstance(row["drawn_at_utc"], str) and "T" in row["drawn_at_utc"]
    assert isinstance(row["git_head"], str) and len(row["git_head"]) > 0

    cases = list(read_jsonl(out_jsonl))
    assert len(cases) == 300
    assert len({c.case_id for c in cases}) == 300
    counts = dict(sorted(Counter(c.mechanism for c in cases).items()))
    assert counts == {"H0": 150, "H1": 30, "H2": 30, "H3": 30, "HU1": 30, "HU2": 30}
    for c in cases:
        assert verify_case_coverage(c) == []

    # Determinism check with the same seed
    out_jsonl_2 = tmp_path / "table_cases_2.jsonl"
    res2 = v3_draw_table.build_and_write_table_cases(
        seed=fixed_seed,
        table_path=out_jsonl_2,
        dev_a_path=dev_a,
        dev_b_path=dev_b,
        n=300,
    )
    assert res2["sha256"] == hashlib.sha256(out_jsonl.read_bytes()).hexdigest()


def test_v3_draw_table_refuses_to_write_on_coverage_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dev_a = tmp_path / "dev_a_cases.jsonl"
    dev_b = tmp_path / "dev_b_cases.jsonl"
    _write_dummy_ids(dev_a, ["cv3dev_526591139-0001"])
    _write_dummy_ids(dev_b, ["cv3dev_320661217-0001"])
    out_jsonl = tmp_path / "should_not_exist.jsonl"

    monkeypatch.setattr(v3_draw_table, "verify_case_coverage", lambda _c: ["synthetic coverage failure"])

    with pytest.raises(RuntimeError, match="table coverage validation failed"):
        v3_draw_table.build_and_write_table_cases(
            seed=24681357,
            table_path=out_jsonl,
            dev_a_path=dev_a,
            dev_b_path=dev_b,
            n=300,
        )

    assert not out_jsonl.exists()


def test_v3_draw_table_refuses_to_write_on_id_overlap(tmp_path: Path) -> None:
    seed = 24681357
    dev_a = tmp_path / "dev_a_cases.jsonl"
    dev_b = tmp_path / "dev_b_cases.jsonl"
    _write_dummy_ids(dev_a, [f"cv3tabl{seed}-0001"])
    _write_dummy_ids(dev_b, ["cv3dev_320661217-0001"])
    out_jsonl = tmp_path / "should_not_exist_overlap.jsonl"

    with pytest.raises(RuntimeError, match="table case_id overlap detected"):
        v3_draw_table.build_and_write_table_cases(
            seed=seed,
            table_path=out_jsonl,
            dev_a_path=dev_a,
            dev_b_path=dev_b,
            n=300,
        )

    assert not out_jsonl.exists()
