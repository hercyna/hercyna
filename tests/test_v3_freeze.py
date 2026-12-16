"""Tests for Study 3 ledger_v4 isolation & freeze.py Step 4 post-table-call guard (A5/A6)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from memory_bench.engine.freeze import (
    _FORBIDDEN_LEDGER_CORRECTION_PREFIXES,
    FreezeError,
    _table_calls_exist,
    freeze_step,
)
from memory_bench.engine.ledger_v4 import (
    V3_CAP_USD,
    V3_LEDGER,
    V3_STOP_USD,
    assert_v3_isolated_cache,
    audit_v3_call_logs_vs_spend,
    project_v3_spend_plan,
    shared_v3_cap_usd,
    stamp_v3_spend,
    v3_spent_usd,
)


def test_ledger_v4_constants_and_cache_isolation(tmp_path: Path):
    assert V3_LEDGER == "v3"
    assert V3_CAP_USD == 106.0
    assert V3_STOP_USD == 95.7

    repo = tmp_path / "repo"
    (repo / "results" / "cache").mkdir(parents=True)
    (repo / "results" / "v1").mkdir(parents=True)
    (repo / "results" / "v2").mkdir(parents=True)
    (repo / "results" / "v3" / "cache").mkdir(parents=True)

    for bad in (
        repo / "results" / "cache" / "dec.sqlite",
        repo / "results" / "v1" / "cache.sqlite",
        repo / "results" / "v2" / "table" / "dec.sqlite",
    ):
        with pytest.raises(RuntimeError):
            assert_v3_isolated_cache(bad, repo_root=repo)

    ok = repo / "results" / "v3" / "cache" / "decider_b1.sqlite"
    assert assert_v3_isolated_cache(ok, repo_root=repo) == ok.resolve()


def test_shared_v3_cap_deduplication_and_audit(tmp_path: Path):
    root = tmp_path / "results" / "v3"
    r1 = root / "table" / "chat_agent" / "haiku-5-5" / "mem0"
    r1.mkdir(parents=True)
    (r1 / "manifest.json").write_text(json.dumps({"run_id": "v3-b1-haiku-mem0"}), encoding="utf-8")
    (r1 / "spend.json").write_text(json.dumps({"total_usd": 12.5}), encoding="utf-8")
    (r1 / "calls.jsonl").write_text(json.dumps({"cached": False, "usd": 12.5}) + "\n", encoding="utf-8")

    # Pack mirror should be skipped and NOT double counted
    pack_r1 = root / "table" / "chat_agent" / "_packs" / "haiku-5-5" / "mem0"
    pack_r1.mkdir(parents=True)
    (pack_r1 / "spend.json").write_text(json.dumps({"total_usd": 12.5}), encoding="utf-8")

    assert v3_spent_usd(root) == pytest.approx(12.5)
    eff, prior, rem = shared_v3_cap_usd(root, run_dir=root / "build2" / "mem0")
    assert eff == pytest.approx(V3_STOP_USD - 0.15)
    assert prior == pytest.approx(12.5)
    assert rem == pytest.approx(eff - 12.5)

    stamped = stamp_v3_spend({"total_usd": 1.0}, run_cap_usd=rem)
    assert stamped["ledger"] == "v3"
    assert stamped["cap_usd"] == 106.0
    assert stamped["stop_usd"] == 95.7

    audit = audit_v3_call_logs_vs_spend(root)
    assert audit["ok"] is True


def test_post_table_call_freeze_refusal_and_ledger_correction_guard(tmp_path: Path):
    assert "src/memory_bench/scoring/" in _FORBIDDEN_LEDGER_CORRECTION_PREFIXES

    repo = tmp_path / "repo"
    (repo / "protocol").mkdir(parents=True)
    (repo / "src" / "memory_bench" / "engine").mkdir(parents=True)
    (repo / "src" / "memory_bench" / "scoring").mkdir(parents=True)

    f_eng = repo / "src" / "memory_bench" / "engine" / "ledger_v4.py"
    f_eng.write_text("# ledger v4\n", encoding="utf-8")
    f_score = repo / "src" / "memory_bench" / "scoring" / "dummy.py"
    f_score.write_text("# scoring\n", encoding="utf-8")

    spec = {
        "schema": "memory_bench.protocol_spec/1",
        "version": "v3",
        "steps": {
            "1": {"title": "s1", "files": ["src/memory_bench/engine/ledger_v4.py"], "values": {"track": "chat_agent"}},
            "2": {"title": "s2_bad", "files": ["src/memory_bench/scoring/dummy.py"], "values": {"budget": 1000}},
            "3": {
                "title": "s3_bad_lc",
                "ledger_correction": True,
                "files": ["src/memory_bench/scoring/dummy.py"],
                "values": {"ledger_correction": True},
            },
        },
    }
    spec_path = repo / "protocol" / "v3.spec.json"
    proto_path = repo / "protocol" / "v3.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    # Step 1 freezes cleanly before any table calls
    freeze_step(1, spec_path=spec_path, out_path=proto_path)
    assert _table_calls_exist(repo, "v3") is False

    # First table call appears
    call_log = repo / "results" / "v3" / "table" / "chat_agent" / "haiku-5-5" / "bm25" / "calls.jsonl"
    call_log.parent.mkdir(parents=True)
    call_log.write_text('{"usd": 0.01}\n', encoding="utf-8")
    assert _table_calls_exist(repo, "v3") is True

    # Non-ledger-correction step 2 is refused after table calls exist
    with pytest.raises(FreezeError, match="post-table|already exist|ledger_correction"):
        freeze_step(2, spec_path=spec_path, out_path=proto_path)

    # Swap step 2 to ledger_correction touching scoring -> refused
    spec["steps"]["2"] = {
        "title": "s2_bad_lc",
        "ledger_correction": True,
        "files": ["src/memory_bench/scoring/dummy.py"],
        "values": {"ledger_correction": True},
    }
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    with pytest.raises(FreezeError, match="must touch no scoring"):
        freeze_step(2, spec_path=spec_path, out_path=proto_path)

    # Swap step 2 to ledger_correction touching only engine/ledger_v4.py -> succeeds
    spec["steps"]["2"] = {
        "title": "s2_valid_lc",
        "ledger_correction": True,
        "files": ["src/memory_bench/engine/ledger_v4.py"],
        "values": {"ledger_correction": True, "cap_usd": 106.0},
    }
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    out = freeze_step(2, spec_path=spec_path, out_path=proto_path)
    assert "2" in out["steps"]


def test_project_v3_spend_plan_m2_drop_order():
    addons = {"A": 5.5, "B": 11.7, "C2": 3.5}

    # (a) Fits everything under stop
    p_all = project_v3_spend_plan(46.0, 24.5, addons)
    assert p_all["keep_addons"] == ["A", "B", "C2"]
    assert p_all["dropped_addons"] == []
    assert p_all["use_fallback_100"] is False
    assert p_all["within_stop_line"] is True

    # (b) Slightly over -> drop C2 only, keep Build 2 on 300
    p_drop_c2 = project_v3_spend_plan(52.0, 25.0, addons)
    assert p_drop_c2["dropped_addons"] == ["C2"]
    assert p_drop_c2["keep_addons"] == ["A", "B"]
    assert p_drop_c2["use_fallback_100"] is False

    # (c) Higher -> drop C2 then B, keep A + Build 2 on 300
    p_drop_c2_b = project_v3_spend_plan(60.0, 25.0, addons)
    assert p_drop_c2_b["dropped_addons"] == ["C2", "B"]
    assert p_drop_c2_b["keep_addons"] == ["A"]
    assert p_drop_c2_b["use_fallback_100"] is False

    # (d) Still over -> drop C2, B, A, still keep Build 2 on 300
    p_drop_all_keep_300 = project_v3_spend_plan(68.0, 25.0, addons)
    assert p_drop_all_keep_300["dropped_addons"] == ["C2", "B", "A"]
    assert p_drop_all_keep_300["keep_addons"] == []
    assert p_drop_all_keep_300["use_fallback_100"] is False

    # (e) Even Build 2 on 300 alone crosses stop -> only then trigger fallback_100
    p_fb = project_v3_spend_plan(75.0, 25.0, addons)
    assert p_fb["dropped_addons"] == ["C2", "B", "A"]
    assert p_fb["keep_addons"] == []
    assert p_fb["use_fallback_100"] is True
    assert p_fb["within_stop_line"] is True

