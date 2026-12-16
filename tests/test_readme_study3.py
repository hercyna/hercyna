"""The README commands a first-time reader runs, and the README numbers that have a ledger key."""

from __future__ import annotations

import csv
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
README = (REPO / "README.md").read_text(encoding="utf-8")


def _ledger() -> dict[str, str]:
    with (REPO / "paper_rebuild" / "ledger_out" / "claims_v3.csv").open(encoding="utf-8", newline="") as f:
        return {row["key"]: row["value"] for row in csv.DictReader(f)}


def test_verify_is_never_pointed_at_a_study3_cell_folder():
    # Study 3 cells are not submission packs, so bench verify cannot pass on them.
    assert not re.search(r"bench verify results/v3", README)


def test_partial_run_steps_do_not_pass_the_full_case_file_to_verify():
    for line in README.splitlines():
        if line.startswith("uv run bench verify submissions/"):
            assert "--cases" not in line


def test_build2_scoring_command_names_the_build2_rows_and_an_output_file():
    lines = [ln for ln in README.splitlines() if ln.startswith("uv run python scripts/run_v3_predictions_")]
    assert len(lines) == 2
    assert all("--out /tmp/" in ln for ln in lines)
    assert "--build2-root results/v3/build2 " in next(ln for ln in lines if "_d4.py" in ln)


def test_conflicting_rules_rates_match_the_ledger():
    m = re.search(
        r"\(`HU2`\), where the wrong-action rate was `([\d.]+)` for `mem0`, `([\d.]+)` for `bm25` and `([\d.]+)` for `dense_raw`",
        README,
    )
    assert m
    led = _ledger()
    assert m.groups() == (led["s3.hu2.mem0.wrong"], led["s3.hu2.bm25.wrong"], led["s3.hu2.dense.wrong"])


def test_named_protocol_files_exist():
    for rel in re.findall(r"`(protocol/[\w.]+)`", README):
        assert (REPO / rel).exists(), rel
