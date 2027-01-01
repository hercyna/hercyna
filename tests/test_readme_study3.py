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


HU2_SYSTEMS = ("mem0", "bm25", "dense_raw")


def _triples(pattern: str) -> list[tuple[str, ...]]:
    m = re.search(pattern, README)
    assert m, pattern
    return [m.groups()[i : i + 3] for i in range(0, len(m.groups()), 3)]


def _hu2_rates(system: str) -> tuple[str, ...]:
    """Wrong, withheld and right on the gated HU2 cases, as the plain mean over the deciders."""
    deciders = [d for d in (REPO / "results/v3/table/chat_agent").iterdir() if not d.name.startswith("_")]
    assert len(deciders) == 5
    per_decider = []
    for decider in deciders:
        text = (decider / system / "metrics.jsonl").read_text(encoding="utf-8")
        rows = [json.loads(line) for line in text.splitlines()]
        gated = {r["case_id"] for r in rows if r["kind"] == "gate" and r["action"] == r["a_star"]}
        views = [r for r in rows if r["kind"] == "view" and r["mechanism"] == "HU2" and r["case_id"] in gated]
        right = sum(r["action"] == r["a_star"] for r in views)
        withheld = sum(r["action"] == "REQUEST_INFO" != r["a_star"] for r in views)
        # A parse error counts in the denominator and in none of the three rates.
        parse_errors = sum(r["action"] == "PARSE_ERROR" for r in views)
        wrong = len(views) - right - withheld - parse_errors
        per_decider.append([n / len(views) for n in (wrong, withheld, right)])
    return tuple(f"{sum(col) / len(col):.3f}" for col in zip(*per_decider))


def test_conflicting_rules_rates_match_the_ledger():
    rate = r"`([\d.]+)` / `([\d.]+)` / `([\d.]+)`"
    found = _triples(
        rf"\(`HU2`\), where the wrong / withheld / right rates were {rate} for `mem0`, {rate} for `bm25` and {rate} for `dense_raw`\."
    )
    led = _ledger()
    assert [t[0] for t in found] == [led["s3.hu2.mem0.wrong"], led["s3.hu2.bm25.wrong"], led["s3.hu2.dense.wrong"]]
    assert found == [_hu2_rates(s) for s in HU2_SYSTEMS]


def test_build2_product_rates_match_the_derived_file():
    rate = r"`([\d.]+)` / `([\d.]+)` / `([\d.]+)`"
    found = _triples(rf"the tested Graphiti adapter {rate}, `LangMem` {rate}, `Mem0` {rate}\)")
    derived = json.loads((REPO / "paper_rebuild/derived/stage2-held3-build2.json").read_text(encoding="utf-8"))
    rows = derived["build2_rates"]["overall"]["complete_cases_own"]
    assert found == [
        tuple(f"{rows[s]['pooled'][k]:.3f}" for k in ("wrong", "withheld", "right"))
        for s in ("graphiti", "langmem", "mem0")
    ]


# In Study 3 prose the configuration that was run has one name: the tested Graphiti adapter.
BARE_PACKAGE_NAME = re.compile(r"(?<![Tt]he tested )Graphiti|\bGraphiti(?! adapter\b)")


def test_study3_text_never_names_the_tested_configuration_by_package_name_alone():
    text = README[README.index("## Study 3 (protocol v3)") : README.index("## Score your own memory")]
    prose = re.sub(r"```.*?```|`[^`\n]*`", "", text, flags=re.S)
    assert not BARE_PACKAGE_NAME.search(prose)


@pytest.mark.parametrize(
    "wording",
    [
        "These results are scoped to this Graphiti adapter configuration.",
        "Graphiti withheld more than Mem0.",
        "tested Graphiti",
        "an untested Graphiti adapter",
    ],
)
def test_the_earlier_names_for_the_tested_configuration_fail(wording):
    assert BARE_PACKAGE_NAME.search(wording)
    assert not BARE_PACKAGE_NAME.search("the tested Graphiti adapter")
    assert not BARE_PACKAGE_NAME.search("The tested Graphiti adapter withheld more than Mem0.")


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
