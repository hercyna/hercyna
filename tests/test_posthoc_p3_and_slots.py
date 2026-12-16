"""The two post hoc checks: estimates tie to the registered scorer, and the README numbers equal the stored file."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = json.loads((REPO / "paper_rebuild/derived/posthoc-p3-slots.json").read_text(encoding="utf-8"))
PREDICTIONS = {
    "build1": json.loads((REPO / "results/v3/build1/predictions.json").read_text(encoding="utf-8"))["build1"],
    "build2": json.loads((REPO / "results/v3/build2_scored/predictions.json").read_text(encoding="utf-8"))["build2"],
}


def _module():
    spec = importlib.util.spec_from_file_location("posthoc", REPO / "paper_rebuild/posthoc_p3_and_slots.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_slot_resampling_keeps_every_registered_estimate():
    for build, pred in PREDICTIONS.items():
        for treatment, block in DATA["builds"][build]["slot_bootstrap"].items():
            registered = {
                (name, c["component"]): c["pooled_point"]
                for name in ("P1", "K1", "K2", "K3", "P3", "P4")
                for c in pred["by_treatment"][treatment][name]["components"]
            }
            stored = {(key.split(".")[0], c["component"]): c["estimate"] for key, c in block.items()}
            assert stored == registered


def test_p3_check_drops_only_the_conflicting_rules_cases():
    for build in DATA["builds"].values():
        for block in build["p3_without_hu2"].values():
            assert len(block) == 9
            for c in block.values():
                assert c["kinds"] == ["H0", "H1", "H2", "H3", "HU1"]
                assert c["n_eval_cases"] == 270


def test_slot_weights_move_whole_slots():
    slots = ["a", "a", "b", "c", "c", "c"]
    for w in _module().slot_weights(slots, reps=50, seed=11):
        assert w[0] == w[1] and w[3] == w[4] == w[5]
        assert w[0] + w[2] + w[3] == 3


def test_readme_numbers_match_the_stored_file():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    m = re.search(
        r"Without the `HU2` cases the Build 1 differences over `mem0` were `([+-][\d.]+)` for `bm25`, "
        r"`([+-][\d.]+)` for `dense_raw` and `([+-][\d.]+)` for `hybrid_bm25_dense`",
        readme,
    )
    assert m
    block = DATA["builds"]["build1"]["p3_without_hu2"]["complete_cases"]
    assert list(m.groups()) == [f"{block[f'P3.{b}.mem0']['estimate']:+.3f}" for b in ("bm25", "dense", "hybrid")]
