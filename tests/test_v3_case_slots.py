"""The paper and the README describe how the 300 table cases are spread over request slots."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

CASES = Path(__file__).resolve().parents[1] / "data/v3/chat_agent/table_cases.jsonl"
SLOTS = {"meeting_window", "purchase_approval", "report_format", "travel_policy", "dataset_export", "invoice_export"}


def test_cases_fill_six_slots_in_equal_numbers() -> None:
    rows = [json.loads(line) for line in CASES.read_text().splitlines() if line]
    assert len(rows) == 300
    assert Counter(r["metadata"]["slot"] for r in rows) == dict.fromkeys(SLOTS, 50)
    per_kind = Counter((r["mechanism"], r["metadata"]["slot"]) for r in rows)
    kinds = Counter(r["mechanism"] for r in rows)
    assert sorted(kinds.values()) == [30, 30, 30, 30, 30, 150]
    for (kind, _), n in per_kind.items():
        assert n == (25 if kinds[kind] == 150 else 5)
