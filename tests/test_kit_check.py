"""The `hercyna` kit: golden verdicts, the command line, and its ties to the released analysis."""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import re
import socket
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
KIT = REPO / "kit"
sys.path.insert(0, str(KIT / "src"))

from hercyna import __version__  # noqa: E402
from hercyna.check import KEPT, LIKELY, LOST, Rules, as_of, baseline_view, cut  # noqa: E402
from hercyna.cli import load_cases, main  # noqa: E402
from hercyna.report import NOTE  # noqa: E402

CASES, RULES, HASHES = load_cases()
BY_ID = {c["id"]: c for c in CASES}
GOLDEN = [json.loads(x) for x in gzip.decompress((KIT / "golden/verdicts_v3.jsonl.gz").read_bytes()).decode().splitlines()]


def _view_file(source: str) -> Path:
    build, system = source.split("/")
    return REPO / "results/v3" / ("build2" if build == "build2" else "table") / "chat_agent/_shared_views" / system / "views.jsonl"


HAS_VIEWS = _view_file("build1/mem0").is_file()


def _same(g: dict, view: str) -> None:
    assert hashlib.sha256(view.encode()).hexdigest() == g["view_sha256"], (g["source"], g["case"])
    v = RULES.check(g["case"], view)
    assert ([f["state"] for f in v["facts"]], v["merged"]) == (g["states"], g["merged"]), (g["source"], g["case"])


def _stored(source: str) -> dict[str, str]:
    rows = (json.loads(x) for x in _view_file(source).read_text(encoding="utf-8").splitlines())
    return {r["case_id"]: cut(r["text"]) for r in rows if isinstance(r.get("text"), str)}


# -- the shared rules ---------------------------------------------------------------------------------

def test_golden_verdicts_on_baseline_views():
    mine = [g for g in GOLDEN if not g["source"].startswith("build")]
    assert len(mine) == 2400
    for g in mine:
        how, budget = g["source"].split("/")
        c = BY_ID[g["case"]]
        _same(g, baseline_view([r[2] for r in c["records"]], c["query"], how, int(budget)))


@pytest.mark.skipif(not HAS_VIEWS, reason="the stored views are not in this checkout")
def test_golden_verdicts_on_stored_views():
    mine = [g for g in GOLDEN if g["source"].startswith("build")]
    assert len(mine) == 2373
    views = {s: _stored(s) for s in {g["source"] for g in mine}}
    for g in mine:
        _same(g, views[g["source"]][g["case"]])


def test_edge_cases():
    for e in json.loads((KIT / "golden/edge_cases.json").read_text(encoding="utf-8")):
        v = RULES.check(e["case"], cut(e["view"]))
        assert ([f["state"] for f in v["facts"]], v["merged"]) == (e["states"], e["merged"]), e["name"]


def test_baseline_views_are_the_views_the_study_3_deciders_read():
    for system in ("bm25", "recent"):
        released = {}
        for line in (REPO / f"results/v3/table/chat_agent/haiku-5-5/{system}/metrics.jsonl").read_text().splitlines():
            r = json.loads(line)
            if r["kind"] == "view":
                released[r["case_id"]] = r["view_sha256"]
        assert len(released) == 300
        for c in CASES:
            view = baseline_view([r[2] for r in c["records"]], c["query"], system)
            assert hashlib.sha256(view.encode()).hexdigest() == released[c["id"]], (system, c["id"])


@pytest.mark.skipif(not HAS_VIEWS, reason="the stored views are not in this checkout")
def test_the_13_merged_mem0_cases_of_build_1_are_found():
    merged = [c for c, v in _stored("build1/mem0").items() if RULES.check(c, v)["merged"]]
    assert len(merged) == 13
    assert "cv3tabl1296280266-0025" in merged


@pytest.mark.skipif(not HAS_VIEWS, reason="the stored views are not in this checkout")
def test_found_means_what_the_released_analysis_calls_a_loose_match():
    # Conflicting rules (HU2) use a stricter rule here on purpose: one line speaks for one rule.
    sys.path.insert(0, str(REPO / "paper_rebuild"))
    import stage2_diagnosis_provenance as released
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.tracks.chat_agent import questions

    cases = {c.case_id: c for c in read_jsonl(REPO / "data/v3/chat_agent/table_cases.jsonl")}
    checked = 0
    for system in ("mem0", "langmem", "graphiti"):
        for cid, view in _stored(f"build1/{system}").items():
            if cases[cid].mechanism in ("HU1", "HU2"):
                continue
            lines = released._lines_of_text(view)
            want = [released._unit_hits(lines, d)[1] for d in released._decisive_records(cases[cid], questions)]
            assert [f["state"] != LOST for f in RULES.check(cid, view)["facts"]] == want, (system, cid)
            checked += 1
    assert checked > 700


def test_the_shipped_data_is_what_the_builder_makes_from_the_frozen_cases():
    assert HASHES["cases_sha256"] == hashlib.sha256((REPO / "data/v3/chat_agent/table_cases.jsonl").read_bytes()).hexdigest()
    if HAS_VIEWS:
        spec = importlib.util.spec_from_file_location("kit_build_data", KIT / "tools/build_data.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        for path, new in builder.build().items():
            assert builder._same(path, new), f"{path.name} is stale. Run: uv run python kit/tools/build_data.py"


def test_every_request_gives_its_date():
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of(c["query"])) for c in CASES)


def test_the_shipped_files_hold_no_expected_action():
    packed = gzip.decompress((KIT / "src/hercyna/data/cases_v3.jsonl.gz").read_bytes()).decode()
    rules = (KIT / "src/hercyna/data/facts_v3.json").read_text(encoding="utf-8")
    for word in ("a_star", "oracle", "CHECK_OR_RENEW", "REQUEST_INFO", "USE_UPDATED_PREF"):
        assert word not in packed and word not in rules


# -- the command line ---------------------------------------------------------------------------------

@pytest.fixture
def there(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))

    def no_network(*a, **k):
        raise AssertionError("the check opened a socket")

    monkeypatch.setattr(socket, "socket", no_network)
    return tmp_path


STORES = '''
import re

class Verbatim:
    def __init__(self): self.r = []
    def add(self, records): self.r += [x.text for x in records]
    def search(self, query, as_of):
        words = {w.strip(".,()").lower() for w in query.split() if len(w) > 3}
        best = sorted(self.r, key=lambda t: -sum(w in t.lower() for w in words))[:20]
        return best

class Rewriter(Verbatim):
    """The same store with its own wording around every record and no record ids."""
    def search(self, query, as_of): return ["Note to self. " + t.split(" ", 2)[2] for t in super().search(query, as_of)]

class NoClock(Verbatim):
    def search(self, query, as_of): return [re.sub(r"\\d{4}-\\d\\d-\\d\\d", "", t) for t in super().search(query, as_of)]

class Nothing:
    def add(self, records): pass
    def search(self, query, as_of): return ""

class Flaky(Verbatim):
    made = 0
    def add(self, records):
        Flaky.made += 1
        if Flaky.made % 10 == 0: raise RuntimeError("store is down")
        super().add(records)

class Broken:
    def add(self, records): raise ValueError("no such table")
    def search(self, query, as_of): return ""

class Wrong(Verbatim):
    def search(self, query, as_of): return {"text": "x"}
'''


def _run(there: Path, name: str, *extra: str) -> tuple[int, dict]:
    (there / "stores.py").write_text(STORES, encoding="utf-8")
    code = main(["check", f"stores.py:{name}", "--json", f"{name}.json", *extra])
    file = there / f"{name}.json"
    return code, json.loads(file.read_text()) if file.is_file() else {}


def test_init_writes_a_store_that_runs_as_it_is(there, capsys):
    assert main(["init", "my_store"]) == 0
    assert main(["check", "my_store.py"]) == 0
    out = capsys.readouterr().out
    assert NOTE in out and "BM25" in out and "Empty" in out
    assert main(["init", "my_store"]) == 2, "it never overwrites a file"
    assert main(["init", "My-Store"]) == 2


def test_a_rewriting_store_gets_the_same_counts_as_its_verbatim_twin(there):
    _, a = _run(there, "Verbatim")
    _, b = _run(there, "Rewriter")
    assert a["counts"] == b["counts"]
    assert a["counts"]["expired_approval"]["kept"] == 30


def test_an_empty_store_keeps_nothing(there):
    _, r = _run(there, "Nothing")
    assert all(c["kept"] == c["likely"] == 0 for c in r["counts"].values())
    assert sum(c["of"] for k, c in r["counts"].items() if k not in ("old_value", "merged_rules")) == 270


def test_a_store_without_dates_loses_every_expired_approval(there, capsys):
    _, r = _run(there, "NoClock")
    assert r["counts"]["expired_approval"]["kept"] + r["counts"]["expired_approval"]["likely"] == 0
    assert "--show" in capsys.readouterr().out


def test_failed_cases_are_counted_and_shown(there, capsys):
    code, r = _run(there, "Flaky")
    assert code == 0 and len(r["failed"]) == 27
    assert "Failed: 27 of 270 cases. They count as empty views." in capsys.readouterr().out


def test_a_store_that_always_fails_ends_with_its_own_error(there, capsys):
    code, r = _run(there, "Broken")
    assert code == 2 and r == {}
    assert "no such table" in capsys.readouterr().err
    code, _ = _run(there, "Wrong")
    assert code == 2 and "Return a string or a list of strings" in capsys.readouterr().err


def test_the_json_holds_no_record_text(there):
    _run(there, "Verbatim")
    text = (there / "Verbatim.json").read_text()
    assert "User:" not in text and "Assistant:" not in text and "turn_" not in text


def test_the_baseline_mode_fails_only_when_a_count_is_worse(there, capsys):
    _run(there, "Verbatim")
    assert _run(there, "Rewriter", "--baseline", "Verbatim.json")[0] == 0
    assert _run(there, "NoClock", "--baseline", "Verbatim.json")[0] == 1
    assert "Expired approval, with its date: 30 before, 0 now" in capsys.readouterr().out
    assert _run(there, "Verbatim", "--baseline", "NoClock.json")[0] == 0
    assert _run(there, "Verbatim", "--baseline", "NoClock.json", "--kind", "H2")[0] == 2, "other cases, no comparison"
    assert _run(there, "Verbatim", "--baseline", "missing.json")[0] == 2


def test_subsets_and_one_case(there, capsys):
    _, r = _run(there, "Verbatim", "--kind", "H2,HU2", "--n", "5")
    assert len(r["cases"]) == 10
    capsys.readouterr()
    assert main(["check", "stores.py:NoClock", "--show", "0045"]) == 0
    out = capsys.readouterr().out
    assert "The approval, with its expiry date: Not found" in out and "2026-05-12" in out
    assert main(["check", "stores.py:Verbatim", "--show", "9999"]) == 2
    assert main(["check", "stores.py:Verbatim", "--kind", "H9"]) == 2


def test_a_file_with_more_than_one_store_asks_for_a_name(there, capsys):
    (there / "stores.py").write_text(STORES, encoding="utf-8")
    assert main(["check", "stores.py"]) == 2
    assert "more than one store" in capsys.readouterr().err
    assert main(["check", "absent.py"]) == 2


# -- the package and its words ------------------------------------------------------------------------

def test_the_package_has_no_dependency_and_leaves_the_frozen_root_file_alone():
    text = (KIT / "pyproject.toml").read_text(encoding="utf-8")
    assert "\ndependencies = []\n" in text and f'version = "{__version__}"' in text
    assert "kit" not in (REPO / "pyproject.toml").read_text(encoding="utf-8")
    for name in ("check", "cli", "contract", "report", "template"):
        assert "memory_bench" not in (KIT / f"src/hercyna/{name}.py").read_text(encoding="utf-8")


def test_the_words_a_reader_sees(there, capsys):
    main(["init", "my_store"])
    main(["check", "my_store.py"])
    main(["check", "my_store.py", "--show", "0001"])
    _run(there, "NoClock")
    for command in ([], ["init"], ["check"]):
        with pytest.raises(SystemExit):
            main([*command, "--help"])
    readme = re.sub(r"```.*?```|`[^`]*`|\]\([^)]*\)", " ", (KIT / "README.md").read_text(encoding="utf-8"), flags=re.S)
    seen = capsys.readouterr()
    shown = [x for x in (seen.out + seen.err).splitlines() if not x.startswith("    ")]  # indented lines quote a case
    for text in ("\n".join(shown), readme, (there / "my_store.py").read_text().split('"""')[1]):
        assert not re.search("[–—;!]", text), re.search(".{0,30}[–—;!].{0,30}", text)
        assert not re.search(r"\b\w+(?:n't|'re|'ll|'ve)\b|\b(?:it|that|there|here|what)'s\b", text, re.I)
        assert not re.search(r", (?:and|or) ", text), re.search(".{0,40}, (?:and|or) .{0,20}", text)
    assert not re.search(r"\b(?:wrong|withheld|right) (?:rate|action)\b|\d of \d+ (?:wrong|right)", "\n".join(shown))
