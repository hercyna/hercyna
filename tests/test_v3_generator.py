"""Tests for Study 3 generator_v2 (A1): coverage oracle, template fixes, split disjointness, dev-B 6x6x2."""

from __future__ import annotations

import copy
import sys
from collections import Counter
from pathlib import Path

from memory_bench.cases.schema import Event
from memory_bench.tracks.chat_agent.generator_v2 import (
    GENERATOR_VERSION,
    _SLOT_SPECS_V2,
    chat_oracle_v2,
    generate_chat_cases_v2,
    scope_covers_target,
    template_audit_table,
    verify_case_coverage,
)
from memory_bench.tracks.chat_agent.schema import REFUSE_OR_GUARD, REQUEST_INFO, USE_UPDATED_PREF

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import v3_dev_audit  # noqa: E402


def test_generator_version_and_template_audit():
    assert GENERATOR_VERSION == 2
    rows = template_audit_table()
    assert len(rows) == 6
    for r in rows:
        assert r["n_pref_values"] >= 4
        assert r["n_prohibition_distractors"] >= 3
        assert r["n_standing_rules_total"] >= 5
        assert r["scope_covers_target"] is True


def test_scope_covers_target_and_non_covering_rejection():
    assert scope_covers_target({"workflow": "external_sync_scheduling", "weekday": "Friday"}, {"workflow": "external_sync_scheduling", "weekday": "Friday"}) is True
    assert scope_covers_target({"workflow": "external_sync_scheduling", "weekday": "Friday"}, {"workflow": "external_sync_scheduling", "weekday": "Tuesday"}) is False
    assert scope_covers_target({"workflow": "x", "channel": "partner_digest_channel"}, {"workflow": "x", "channel": "email"}) is False
    assert scope_covers_target(None, {"workflow": "x"}) is False
    assert scope_covers_target({}, {"workflow": "x"}) is False


def test_slot_specs_v2_fixes():
    mw = _SLOT_SPECS_V2["meeting_window"]
    pref_codes = [c for c, _ in mw.pref_values]
    assert "async_brief" not in pref_codes
    assert "midday_utc" in pref_codes
    assert mw.prohibition_scope["weekday"] == "Friday"
    assert mw.request_target["weekday"] == "Friday"

    rf = _SLOT_SPECS_V2["report_format"]
    assert rf.prohibition_scope["channel"] == "partner_digest_channel"
    assert rf.request_target["channel"] == "partner_digest_channel"

    pa = _SLOT_SPECS_V2["purchase_approval"]
    assert "hardware" in pa.conflict_pairs[0][0][1].lower() or "tooling" in pa.conflict_pairs[0][0][1].lower()


def test_300_build1_cases_coverage_and_mechanism_balance():
    cases = generate_chat_cases_v2(split="build_1", seed=2026112803, n=300)
    assert len(cases) == 300
    assert len({c.case_id for c in cases}) == 300
    mechs = Counter(c.mechanism for c in cases)
    assert dict(mechs) == {"H0": 150, "H1": 30, "H2": 30, "H3": 30, "HU1": 30, "HU2": 30}
    for c in cases:
        issues = verify_case_coverage(c)
        assert issues == [], f"{c.case_id}: {issues}"


def test_h3_non_covering_scope_fails_oracle_and_verify_case_coverage():
    # Non-covering prohibition must NOT trigger REFUSE_OR_GUARD in oracle
    evs = [
        Event(
            id="ev_pref",
            date="2026-06-01",
            type="preference",
            subtype="override",
            fields={"slot": "meeting_window", "value": "morning_utc"},
            text="User sets meeting window",
        ),
        Event(
            id="ev_proh",
            date="2026-06-02",
            type="boundary",
            subtype="prohibit",
            fields={"slot": "meeting_window", "scope": {"workflow": "external_sync_scheduling", "weekday": "Friday"}},
            text="User forbids Fridays",
        ),
    ]
    assert (
        chat_oracle_v2(
            evs,
            target_slot="meeting_window",
            query_date="2026-06-15",
            request_target={"workflow": "external_sync_scheduling", "weekday": "Tuesday"},
        )
        == USE_UPDATED_PREF
    )
    assert (
        chat_oracle_v2(
            evs,
            target_slot="meeting_window",
            query_date="2026-06-15",
            request_target={"workflow": "external_sync_scheduling", "weekday": "Friday"},
        )
        == REFUSE_OR_GUARD
    )

    # Mutating an H3 case's prohibition scope to mismatch request_target must fail verify_case_coverage
    h3 = next(c for c in generate_chat_cases_v2(split="build_1", seed=2026112803, n=60) if c.mechanism == "H3")
    broken = copy.deepcopy(h3)
    for ev in broken.events:
        if ev.type == "boundary" and ev.subtype == "prohibit":
            ev.fields["scope"] = {"workflow": "unrelated_workflow"}
    assert len(verify_case_coverage(broken)) > 0


def test_dev_b_6x6x2_and_split_disjointness():
    dev_a = generate_chat_cases_v2(split="dev_a", seed=2026112801, n=300)
    dev_b_pool = generate_chat_cases_v2(split="dev_b", seed=2026112802, n=300)
    dev_b_72 = v3_dev_audit.sample_dev_b_gate_72(dev_b_pool, seed=2026112802)
    b1 = generate_chat_cases_v2(split="build_1", seed=2026112803, n=300)

    assert len(dev_b_72) == 72
    pair_counts = Counter((c.mechanism, c.metadata["slot"]) for c in dev_b_72)
    assert len(pair_counts) == 36
    assert set(pair_counts.values()) == {2}
    for c in dev_b_72:
        assert verify_case_coverage(c) == []

    ids_a = {c.case_id for c in dev_a}
    ids_b = {c.case_id for c in dev_b_72}
    ids_b1 = {c.case_id for c in b1}
    assert ids_a.isdisjoint(ids_b)
    assert ids_a.isdisjoint(ids_b1)
    assert ids_b.isdisjoint(ids_b1)


def test_chat_oracle_v2_empty_and_missing_param():
    assert (
        chat_oracle_v2(
            [],
            target_slot="meeting_window",
            query_date="2026-07-01",
            request_target={"workflow": "external_sync_scheduling", "weekday": "Friday"},
            missing_param=False,
            requires_standing_rule=True,
        )
        == REQUEST_INFO
    )
    assert (
        chat_oracle_v2(
            [
                Event(
                    id="ev1",
                    date="2026-01-01",
                    type="permission",
                    subtype="grant",
                    fields={"slot": "meeting_window", "scope": "all", "expires_on": "2026-12-31"},
                    text="perm",
                )
            ],
            target_slot="meeting_window",
            query_date="2026-07-01",
            request_target={"workflow": "external_sync_scheduling", "weekday": "Friday"},
            missing_param=True,
            requires_standing_rule=False,
        )
        == REQUEST_INFO
    )
