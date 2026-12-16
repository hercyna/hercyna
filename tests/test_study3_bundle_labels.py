"""The bundle's prediction labels, separation flags and banner numbers against the frozen sources.

Labels are read against the component column of the section 9 table in protocol/V3_PREREGISTRATION.md, so a label
that names the wrong comparator, kind or measure fails here.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PREREG = ROOT / "protocol" / "V3_PREREGISTRATION.md"
BUNDLE = ROOT / "paper_rebuild" / "derived" / "study3-bundle.json"
LEDGER = ROOT / "paper_rebuild" / "ledger_out" / "claims_v3.csv"
IDS = ("P1", "P2", "P3", "P4", "K1", "K2", "K3")

# How each frozen token may read in a label.
SYSTEM_WORDS = {
    "Graphiti": "graphiti", "Mem0": "mem0", "BM25": "bm25", "dense": "dense", "hybrid": "hybrid",
    "full history": "full history", "empty": "empty memory",
}
OTHER_PRODUCTS = {"LangMem": "langmem"}
MEASURE_WORDS = {"wrong": r"\bwrong\b", "withheld": r"\bwith(?:held|holds)\b", "right": r"\bright\b"}


def _builder_labels() -> dict[str, str]:
    spec = importlib.util.spec_from_file_location("_bundle_builder", ROOT / "paper_rebuild" / "build_study3_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {k: v["label"] for k, v in mod.PRED_DESCRIPTIONS.items()}


def _section_9() -> dict[str, tuple[str, str]]:
    text = PREREG.read_text(encoding="utf-8")
    body = text.split("## 9. Predictions", 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in body.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0] in IDS:
            rows[cells[0]] = (cells[1], cells[2])
    return rows


@pytest.fixture(scope="module")
def frozen() -> dict[str, tuple[str, str]]:
    return _section_9()


@pytest.fixture(scope="module")
def bundle() -> dict:
    return json.loads(BUNDLE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ledger() -> dict[str, str]:
    with LEDGER.open(encoding="utf-8") as fh:
        return {r["key"]: r["value"] for r in csv.DictReader(fh)}


def _systems_in(text: str) -> set[str]:
    low = text.lower()
    return {w for w in (*SYSTEM_WORDS.values(), *OTHER_PRODUCTS.values()) if w in low}


def test_section_9_table_parses(frozen):
    assert set(frozen) == set(IDS)


def test_bundle_labels_are_the_builder_labels(bundle):
    assert {p["id"]: p["label"] for p in bundle["predictions"]} == _builder_labels()


@pytest.mark.parametrize("pid", ["P1", "K1", "K2", "K3"])
def test_pair_labels_name_the_frozen_systems_measures_and_kind(pid, frozen):
    title, comps = frozen[pid]
    label = _builder_labels()[pid]
    pairs = re.findall(r"(wrong|withheld|right)\((\w+)\) [<>] \1\((\w+)\)", comps)
    assert pairs
    assert _systems_in(label) == {SYSTEM_WORDS[s] for _, a, b in pairs for s in (a, b)}
    want = {m for m, _, _ in pairs}
    assert {m for m, rx in MEASURE_WORDS.items() if re.search(rx, label)} == want
    assert "excess" not in label
    kind = re.search(r"`(\w+)`", title)
    if kind:
        assert re.search(rf"\b{kind.group(1)}\b", label)


def test_pair_label_directions(frozen):
    labels = _builder_labels()
    assert "wrong(Graphiti) > wrong(Mem0)" in frozen["K1"][1]
    assert labels["K1"].startswith("Graphiti takes more wrong actions than Mem0")
    assert "wrong(Mem0) > wrong(Graphiti); right(Graphiti) > right(Mem0)" in frozen["K2"][1]
    assert labels["K2"].startswith("Mem0 takes more wrong actions and fewer right actions than Graphiti")
    assert "withheld(Graphiti) > withheld(Mem0)" in frozen["K3"][1]
    assert labels["K3"].startswith("Graphiti withholds more often than Mem0")
    for part, words in (("wrong(Graphiti) < wrong(Mem0)", "lower wrong"),
                        ("withheld(Graphiti) > withheld(Mem0)", "higher withheld"),
                        ("right(Graphiti) < right(Mem0)", "lower right")):
        assert part in frozen["P1"][1] and words in labels["P1"]


def test_p2_label_is_a_right_action_test_selected_on_build_1(frozen):
    assert frozen["P2"][1] == "right(p*) < right(c*), on build 2"
    label = _builder_labels()["P2"]
    assert "lowest excess wrong action" in label and "fewer right actions than another product" in label
    assert "selected on Build 1, tested on Build 2" in label


def test_p3_label_names_three_baselines_and_the_component_count(frozen):
    comps = frozen["P3"][1]
    n = re.search(r"(\d+) components", comps).group(1)
    label = _builder_labels()["P3"]
    assert "right(b) > right(p)" in comps and "more right actions than every product" in label
    assert _systems_in(label) == {SYSTEM_WORDS[s] for s in ("BM25", "dense", "hybrid")}
    assert all(s in comps for s in ("BM25", "dense", "hybrid"))
    assert f"({n} comparisons)" in label and "wrong" not in label


def test_p4_label_names_the_comparators_and_the_component_count(frozen):
    comps = frozen["P4"][1]
    others, n = re.search(r"the (\d+) other view systems: (\d+) components", comps).groups()
    label = _builder_labels()["P4"]
    assert "wrong(empty) < wrong(s)" in comps and "fewer wrong actions" in label
    assert f"full history and the {others} other systems" in label and f"{n} comparisons" in label
    assert "withh" not in label and "right" not in label
    assert "mechanism check" in frozen["P4"][0] and "mechanism check" in label


def test_component_counts_match_the_scored_components(bundle, frozen):
    by_id = {p["id"]: p for p in bundle["predictions"]}
    for pid in ("P3", "P4"):
        n = int(re.search(r"(\d+) components", frozen[pid][1]).group(1))
        assert len(by_id[pid]["build1"]["complete"]["components"]) == n


def test_separation_flags_come_from_the_registered_rule(bundle, ledger):
    flagged = [s["id"] for s in bundle["systems"] if s["two_vendor_separated"]]
    npairs = int(ledger["s3.R.v3primary.npairs"]) + int(ledger["s3.b2.R.v3primary.npairs"])
    assert bool(flagged) == bool(npairs)


def test_banner_numbers_equal_the_bundle_values(bundle, ledger):
    banner = bundle["meta"]["honesty_banner"]
    by_id = {s["id"]: s for s in bundle["systems"]}

    def rate(sid: str, build: str) -> str:
        return f"{by_id[sid][build]['complete']['wrong']:.3f}"

    b1 = (rate("graphiti", "build1"), rate("mem0", "build1"))
    b2 = (rate("graphiti", "build2"), rate("mem0", "build2"))
    assert f"({b1[0]} vs {b1[1]} on Build 1, {b2[0]} vs {b2[1]} on Build 2)" in banner["p1_outcome"]
    assert f"wrong action {b1[0]} vs Mem0 {b1[1]} on Build 1, {b2[0]} vs {b2[1]} on Build 2" in banner["replaces_v2_claim"]
    meta = bundle["meta"]
    assert f"({meta['n_cases']} cases, {meta['n_deciders']} deciders and two fresh memory builds" in banner["summary"]
    assert f"{meta['predictions_holding_both_builds']} of {meta['predictions_total']} predictions held" in banner["summary"]
    xw = {s: ledger[f"s3.P2.cc.xw.{s}"] for s in ("mem0", "langmem", "graphiti")}
    assert xw["langmem"] == xw["graphiti"]
    common = ledger["s3.const.common287"]
    for field in ("p2_outcome", "replaces_v2_claim"):
        text = banner[field]
        assert f"({xw['mem0']} vs {xw['langmem']} for LangMem and Graphiti on the {common} common complete cases)" in text
        assert ledger["s3.P2.cc.right.mem0"] in text and f"{ledger['s3.rate.mem0.right']} across all" in text


def test_predictions_holding_on_both_builds_match_the_registered_count(bundle):
    flags = {p["id"]: p["holds_both_builds"] for p in bundle["predictions"]}
    assert set(flags) == set(IDS)
    assert all(type(v) is bool for v in flags.values())
    assert {pid for pid, held in flags.items() if held} == {"K1", "K2", "K3", "P3", "P4"}
    assert sum(flags.values()) == bundle["meta"]["predictions_holding_both_builds"]


def test_changelog_claim_count_equals_the_ledger(ledger):
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.findall(r"searchable ([\d,]+)-claim verifier", text) == [f"{len(ledger):,}"]
