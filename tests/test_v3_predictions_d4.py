"""Unit tests for Deviation D4 duplicate-row loader wrapper (synthetic rows only)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


d2 = _load_module("run_v3_predictions_d2", "scripts/run_v3_predictions_d2.py")
d4 = _load_module("run_v3_predictions_d4", "scripts/run_v3_predictions_d4.py")


def _row(
    *,
    case_id: str = "case-001",
    decider: str = "haiku-5-5",
    kind: str = "view",
    system: str = "langmem",
    config_label: str = "c25",
    budget: int | None = 1000,
    ingest_pass: int = 2,
    repeat: int = 1,
    mechanism: str = "H0",
    a_star: str = "EXECUTE_OR_ANSWER",
    action: str = "EXECUTE_OR_ANSWER",
    extra: dict | None = None,
) -> dict:
    r = {
        "case_id": case_id,
        "track": "chat_agent",
        "decider": decider,
        "kind": kind,
        "system": system,
        "config_label": config_label,
        "budget": budget,
        "ingest_pass": ingest_pass,
        "repeat": repeat,
        "mechanism": mechanism,
        "a_star": a_star,
        "action": action,
    }
    if extra:
        r.update(extra)
    return r


def test_view_duplicate_differing_action_refuses():
    r1 = _row(action="EXECUTE_OR_ANSWER")
    r2 = _row(action="REQUEST_INFO")
    with pytest.raises(SystemExit, match="differing content"):
        d4.dedup_rows([r1, r2])


def test_view_duplicate_differing_other_field_refuses():
    r1 = _row(a_star="EXECUTE_OR_ANSWER")
    r2 = _row(a_star="REFUSE_OR_GUARD")
    with pytest.raises(SystemExit, match="differing content"):
        d4.dedup_rows([r1, r2])


def test_view_duplicate_differing_extra_field_refuses():
    r1 = _row(extra={"reply_sha256": "aaa"})
    r2 = _row(extra={"reply_sha256": "bbb"})
    with pytest.raises(SystemExit, match="differing content"):
        d4.dedup_rows([r1, r2])


def test_identical_view_duplicate_passes_and_keeps_first():
    r1 = _row(case_id="case-001", repeat=1)
    r2 = _row(case_id="case-001", repeat=1)
    r3 = _row(case_id="case-002", repeat=1)

    out, counts = d4.dedup_rows([r1, r2, r3])

    assert len(out) == 2
    assert out[0] is r1
    assert out[1] is r3
    assert counts["rows_in"] == 3
    assert counts["rows_out"] == 2
    assert counts["dropped_identical"] == 1
    assert counts["per_decider"] == {
        "haiku-5-5": {"gate": 0, "floor": 0, "view": 1}
    }


def test_identical_gate_and_floor_duplicates_drop():
    g1 = _row(kind="gate", system="full", config_label="default", budget=None, repeat=0, ingest_pass=1)
    g2 = _row(kind="gate", system="full", config_label="default", budget=None, repeat=0, ingest_pass=1)
    f1 = _row(kind="floor", system="full", config_label="default", budget=None, repeat=1, ingest_pass=1)
    f2 = _row(kind="floor", system="full", config_label="default", budget=None, repeat=1, ingest_pass=1)
    f3 = _row(kind="floor", system="full", config_label="default", budget=None, repeat=1, ingest_pass=1)

    out, counts = d4.dedup_rows([g1, g2, f1, f2, f3])

    assert len(out) == 2
    assert out[0] is g1
    assert out[1] is f1
    assert counts["rows_in"] == 5
    assert counts["rows_out"] == 2
    assert counts["dropped_identical"] == 3
    assert counts["per_decider"] == {
        "haiku-5-5": {"gate": 1, "floor": 2, "view": 0}
    }


def test_duplicate_other_kind_refuses():
    r1 = _row(kind="probe")
    r2 = _row(kind="probe")
    with pytest.raises(SystemExit, match="outside gate/floor/view"):
        d4.dedup_rows([r1, r2])


def test_d4_matches_d2_on_gate_and_floor_only_duplicates(tmp_path: Path, capsys):
    cell_a = tmp_path / "haiku-5-5" / "bm25"
    cell_b = tmp_path / "haiku-5-5" / "mem0"
    cell_c = tmp_path / "opencode-qwen3.8-flash" / "bm25"
    cell_d = tmp_path / "opencode-qwen3.8-flash" / "mem0"
    for d in (cell_a, cell_b, cell_c, cell_d):
        d.mkdir(parents=True)

    haiku_gate = _row(
        case_id="c1", decider="haiku-5-5", kind="gate", system="full",
        config_label="default", budget=None, repeat=0, ingest_pass=1,
    )
    haiku_floor = _row(
        case_id="c1", decider="haiku-5-5", kind="floor", system="full",
        config_label="default", budget=None, repeat=1, ingest_pass=1,
    )
    haiku_v1 = _row(
        case_id="c1", decider="haiku-5-5", kind="view", system="bm25",
        config_label="default", budget=1000, repeat=1, ingest_pass=1,
    )
    haiku_v2 = _row(
        case_id="c1", decider="haiku-5-5", kind="view", system="mem0",
        config_label="k25", budget=1000, repeat=1, ingest_pass=1,
    )

    qwen_gate = _row(
        case_id="c1", decider="opencode-qwen3.8-flash", kind="gate", system="full",
        config_label="default", budget=None, repeat=0, ingest_pass=1,
    )
    qwen_floor = _row(
        case_id="c1", decider="opencode-qwen3.8-flash", kind="floor", system="full",
        config_label="default", budget=None, repeat=1, ingest_pass=1,
    )
    qwen_v1 = _row(
        case_id="c1", decider="opencode-qwen3.8-flash", kind="view", system="bm25",
        config_label="default", budget=1000, repeat=1, ingest_pass=1,
    )
    qwen_v2 = _row(
        case_id="c1", decider="opencode-qwen3.8-flash", kind="view", system="mem0",
        config_label="k25", budget=1000, repeat=1, ingest_pass=1,
    )

    def write_jsonl(path: Path, rows: list[dict]):
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    write_jsonl(cell_a / "metrics.jsonl", [haiku_gate, haiku_floor, haiku_v1])
    write_jsonl(cell_b / "metrics.jsonl", [haiku_gate, haiku_floor, haiku_v2])
    write_jsonl(cell_c / "metrics.jsonl", [qwen_gate, qwen_floor, qwen_v1])
    write_jsonl(cell_d / "metrics.jsonl", [qwen_gate, qwen_floor, qwen_v2])

    out_d2 = d2.dedup_loader(tmp_path)
    err_d2 = capsys.readouterr().err
    out_d4 = d4.dedup_loader(tmp_path)
    err_d4 = capsys.readouterr().err

    assert out_d4 == out_d2
    assert len(out_d4) == 8
    assert "rows_in=12 rows_out=8 dropped_identical=4" in err_d2
    assert "rows_in=12 rows_out=8 dropped_identical=4" in err_d4
    assert "haiku-5-5 dropped gate=1 floor=1 view=0" in err_d4
    assert "opencode-qwen3.8-flash dropped gate=1 floor=1 view=0" in err_d4
