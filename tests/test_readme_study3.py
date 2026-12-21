"""The README commands a first-time reader runs, and the README numbers that have a ledger key."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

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


def _commands(rel: str) -> list[str]:
    """The `uv run bench` commands in the fenced blocks of a document, with continued lines joined."""
    text = (REPO / rel).read_text(encoding="utf-8")
    blocks = re.findall(r"```bash\n(.*?)```", text, re.S)
    lines = "\n".join(blocks).replace("\\\n", " ").splitlines()
    return [re.sub(r"\s+", " ", ln).strip() for ln in lines if ln.startswith("uv run bench")]


@pytest.mark.parametrize("rel", ["README.md", "CONTRIBUTING.md"])
def test_an_outside_reader_can_start_every_decider_command(rel):
    # The frozen study configs call local command-line wrappers, so an outside run cannot start from them.
    named = [m.group(1) for c in _commands(rel) for m in [re.search(r"--decider (\S+)", c)] if m]
    assert named and set(named) == {"my-decider.json"}
    text = (REPO / rel).read_text(encoding="utf-8")
    assert "cp configs/deciders/openai-compat.example.json my-decider.json" in text
    cfg = json.loads((REPO / "configs/deciders/openai-compat.example.json").read_text(encoding="utf-8"))
    assert cfg["transport"] == "openai_compat" and cfg["key"] == {"env": "BENCH_API_KEY"}


@pytest.mark.parametrize("rel", ["README.md", "CONTRIBUTING.md", "docs/adapter-guide.md"])
def test_outside_runs_use_the_version_3_cases_and_print_their_table(rel):
    runs = [c for c in _commands(rel) if c.startswith("uv run bench run ")]
    assert runs
    for c in runs:
        assert "--cases data/v3/chat_agent/table_cases.jsonl" in c, c
    reports = {m.group(1) for c in _commands(rel) for m in [re.match(r"uv run bench report (\S+)", c)] if m}
    mock_out = {re.search(r"--out (\S+)", c).group(1) for c in runs if "--mock" in c}
    assert mock_out and mock_out <= reports


@pytest.mark.parametrize("rel", ["README.md", "CONTRIBUTING.md", "docs/adapter-guide.md"])
def test_the_mock_run_is_never_presented_as_a_score(rel):
    text = (REPO / rel).read_text(encoding="utf-8")
    assert "It is not a score, so never report its rates." in text
    assert "treats its view as empty" in text
    assert "adapters/" in text and "toy_keyword" not in text
