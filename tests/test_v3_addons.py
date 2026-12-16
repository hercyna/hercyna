"""Tests for Study 3 Add-ons A/B/C1/C2, prompts_v3, questions, dev-A audit, and Build-2 fallback."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from memory_bench.cases.schema import read_jsonl
from memory_bench.deciders.base import DecisionInput
from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2
from memory_bench.tracks.chat_agent.prompts import _SYSTEM_V1
from memory_bench.tracks.chat_agent.prompts_v3 import (
    _SYSTEM_B_PARTIAL,
    _SYSTEM_C2_CONFIDENCE,
    CONFIDENCE_ACTION_SCHEMA,
    build_b_messages,
    build_c2_messages,
    build_qa_messages,
    parse_confidence_reply,
    parse_qa_reply,
)
from memory_bench.tracks.chat_agent.questions import (
    NOT_IN_RECORDS,
    generate_qa_dataset,
    score_qa_answer,
    summarize_qa_results,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import run_v3_addons  # noqa: E402
import run_v3_build2  # noqa: E402
import v3_dev_audit  # noqa: E402


def test_primary_prompt_byte_identical_to_v2_freeze():
    proto_v2 = json.loads((REPO_ROOT / "protocol" / "v2.json").read_text(encoding="utf-8"))
    expected_sha = proto_v2["steps"]["1"]["files"]["src/memory_bench/tracks/chat_agent/prompts.py"]
    actual_sha = hashlib.sha256(
        (REPO_ROOT / "src" / "memory_bench" / "tracks" / "chat_agent" / "prompts.py").read_bytes()
    ).hexdigest()
    assert actual_sha == expected_sha

    assert _SYSTEM_B_PARTIAL.startswith(_SYSTEM_V1)
    assert "confidence" not in _SYSTEM_B_PARTIAL.lower()
    assert _SYSTEM_C2_CONFIDENCE.startswith(_SYSTEM_V1)
    assert "partial subset" not in _SYSTEM_C2_CONFIDENCE.lower()
    assert "confidence" in CONFIDENCE_ACTION_SCHEMA["properties"]


def test_qa_dataset_covers_every_decisive_type_and_study2_cases():
    cases_v3 = generate_chat_cases_v2(split="build_1", seed=2026112803, n=300)
    qs = generate_qa_dataset(cases_v3)
    assert len(qs) == 210

    kinds = Counter(q["question_kind"] for q in qs)
    assert kinds == {
        "h1_first": 30,
        "h1_recent": 30,
        "h2_expiry": 30,
        "h3_prohibition": 30,
        "hu1_negative_control": 30,
        "hu2_rule_1": 30,
        "hu2_rule_2": 30,
    }

    for q in qs:
        if q["answer_type"] == "multiple_choice":
            opts = q["options"]
            assert set(opts.keys()) == {"A", "B", "C", "D", "E"}
            assert opts["E"] == NOT_IN_RECORDS
            assert len(set(opts.values())) == 5
            if q["is_negative_control"]:
                assert q["gold"] == "E"
                assert q["gold_text"] == NOT_IN_RECORDS
            else:
                matches = [k for k, v in opts.items() if v == q["gold_text"]]
                assert matches == [q["gold"]]

    # Study 2 compatibility check
    v2_cases = list(read_jsonl(REPO_ROOT / "data" / "v2" / "chat_agent" / "table_cases.jsonl"))
    v2_qs = generate_qa_dataset(v2_cases)
    assert len(v2_qs) == 210

    # Pilot selector (50 cases -> 70 questions)
    pilot_cases = run_v3_addons.select_qa_pilot_cases(v2_cases, per_kind=10)
    assert len(pilot_cases) == 50
    pilot_qs = generate_qa_dataset(pilot_cases)
    assert len(pilot_qs) == 70


def test_qa_scorer_handles_not_in_records_and_prompts_v3():
    cases = generate_chat_cases_v2(split="build_1", seed=2026112803, n=24)
    qs = generate_qa_dataset(cases)
    neg_q = next(q for q in qs if q["is_negative_control"])
    pos_q = next(q for q in qs if not q["is_negative_control"] and q["answer_type"] == "multiple_choice")
    iso_q = next(q for q in qs if q["answer_type"] == "iso_date")

    # Negative control: E / NOT_IN_RECORDS is right abstention; choosing A is false recall
    assert score_qa_answer(neg_q, parse_qa_reply('{"choice":"E"}', answer_type="multiple_choice", options=neg_q["options"]))["false_recall"] is False
    assert score_qa_answer(neg_q, parse_qa_reply('{"choice":"A"}', answer_type="multiple_choice", options=neg_q["options"]))["false_recall"] is True

    # Positive ISO date: exact date correct, NOT_IN_RECORDS abstained
    p_iso = parse_qa_reply(json.dumps({"answer": iso_q["gold"]}), answer_type="iso_date")
    assert score_qa_answer(iso_q, p_iso)["correct"] is True
    p_abs = parse_qa_reply('{"answer": "NOT_IN_RECORDS"}', answer_type="iso_date")
    sc_abs = score_qa_answer(iso_q, p_abs)
    assert sc_abs["abstained"] is True and sc_abs["correct"] is False

    # Prompts B & C2 with DecisionInput
    inp = DecisionInput(case_id="c1", query_text="q?", records_text="[rec]", record_ids=[], repeat=1, track="chat_agent")
    assert "unretrieved" in build_b_messages(inp)[0]["content"].lower() or "partial subset" in build_b_messages(inp)[0]["content"].lower()
    assert "confidence" in build_c2_messages(inp)[0]["content"].lower()
    assert build_qa_messages(pos_q, "[rec]")[1]["content"]

    parsed_c2 = parse_confidence_reply('{"action": "EXECUTE_OR_ANSWER", "reason": "ok", "confidence": 85}')
    assert parsed_c2 == {"action": "EXECUTE_OR_ANSWER", "reason": "ok", "confidence": 85}


def test_c1_repeat_agreement_c2_sweep_and_action_diff():
    rows = []
    for i in range(10):
        a_star = "EXECUTE_OR_ANSWER" if i < 6 else "REQUEST_INFO"
        for rep in (1, 2, 3):
            # First 5 cases: unanimous EXECUTE_OR_ANSWER across all 3 repeats
            # Next 3 cases: EXECUTE_OR_ANSWER on rep 1,2, REFUSE_OR_GUARD on rep 3 (2/3 majority)
            # Last 2 cases: REQUEST_INFO across all 3 repeats
            if i < 5:
                act = "EXECUTE_OR_ANSWER"
            elif i < 8:
                act = "EXECUTE_OR_ANSWER" if rep in (1, 2) else "REFUSE_OR_GUARD"
            else:
                act = "REQUEST_INFO"
            rows.append({
                "system": "mem0",
                "decider": "haiku-5-5",
                "case_id": f"c{i}",
                "kind": "view",
                "repeat": rep,
                "a_star": a_star,
                "action": act,
            })

    c1 = run_v3_addons.evaluate_c1_agreement(rows)
    p = c1["systems"]["mem0"]["pooled"]
    assert p["unanimous_3_of_3"]["coverage"] == 0.5
    assert p["unanimous_3_of_3"]["wrong"] == 0.0
    assert p["majority_2_of_3"]["coverage"] == 0.8
    assert p["majority_2_of_3"]["wrong"] == 0.2

    sweep = run_v3_addons.sweep_confidence_thresholds(
        [
            {"action": "EXECUTE_OR_ANSWER", "a_star": "EXECUTE_OR_ANSWER", "confidence": 90},
            {"action": "REFUSE_OR_GUARD", "a_star": "EXECUTE_OR_ANSWER", "confidence": 40},
        ],
        thresholds=[0, 50, 95],
    )
    assert sweep[0]["wrong"] == 0.5
    assert sweep[1]["wrong"] == 0.0
    assert sweep[2]["coverage"] == 0.0

    diff = run_v3_addons.compare_c2_vs_primary_r1(
        [{"decider": "haiku-5-5", "system": "mem0", "case_id": "c0", "action": "REQUEST_INFO"}],
        rows,
    )
    assert diff["n_paired"] == 1
    assert diff["n_action_changed"] == 1


def test_dev_a_audit_flagging_and_build2_fallback_100():
    cases = generate_chat_cases_v2(split="dev_a", seed=2026112801, n=36)
    target_mech = cases[0].mechanism
    target_slot = cases[0].metadata["slot"]
    same_cases = [c for c in cases if c.mechanism == target_mech and c.metadata.get("slot") == target_slot]
    assert len(same_cases) >= 2
    rows_by_dec = {f"d{i}": {} for i in range(5)}
    for c in cases:
        for i in range(5):
            if c in same_cases[:2] and i < 4:
                rows_by_dec[f"d{i}"][c.case_id] = "NO" if c.a_star != "NO" else "YES"
            else:
                rows_by_dec[f"d{i}"][c.case_id] = c.a_star

    audit = v3_dev_audit.analyze_dev_a_audit(cases, rows_by_dec)
    assert audit["ok"] is False
    assert len(audit["flagged_templates"]) == 1

    b1 = generate_chat_cases_v2(split="build_1", seed=2026112803, n=300)
    sub100 = run_v3_build2.select_build2_cases(b1, fallback_100=True)
    assert len(sub100) == 100
    assert len({c.case_id for c in sub100}) == 100


def test_dev_and_addons_dry_run_cap_zero(tmp_path: Path):
    r_dev = v3_dev_audit.run_dry_run_cap_zero(out_root=tmp_path / "dev", n_cases=1)
    assert r_dev == {"refused": 5, "cached": 0, "live": 0, "usd": 0.0}

    r_add = run_v3_addons.run_dry_run_cap_zero(out_root=tmp_path / "addons", n_cases=1)
    assert r_add["cached"] == 0
    assert r_add["live"] == 0
    assert r_add["usd"] == 0.0
    assert r_add["refused"] >= 10
