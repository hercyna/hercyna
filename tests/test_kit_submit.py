"""`hercyna submit`, `hercyna verify` and `hercyna maintain` against a decider server on this machine.

No test here opens a connection to any other host and no paid call is made. The forged packs are built the way the
pre-freeze review built one: every action on a view is set to the right answer, and the counts and the hashes are
built again so the files agree with each other.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from test_kit_run import SECRET, Fake, _decider, _reply, fake, there  # noqa: F401 - fake and there are fixtures

REPO = Path(__file__).resolve().parents[1]
KIT = REPO / "kit"

from hercyna import submit  # noqa: E402
from hercyna.check import LOST, baseline_view, cut  # noqa: E402
from hercyna.cli import build_parser, load_cases, main  # noqa: E402
from hercyna.contract import Record, run_case  # noqa: E402
from hercyna.check import as_of  # noqa: E402
from hercyna.decider import ACTIONS, ASK, PARSE_ERROR  # noqa: E402
from hercyna.run import RIGHT, load_floor  # noqa: E402

CASES, RULES, _HASHES = load_cases()
BY_ID = {c["id"]: c for c in CASES}
KIND = {c["id"]: c["kind"] for c in CASES}
FLOOR, _FLOOR_SHA = load_floor()
WHO = ("--product", "Acme Memory", "--product-version", "1.2.0", "--submitter", "A. Tester", "--attempts", "2",
       "--accept-data-license", "--date", "2026-12-21")
PACK = "submissions/acme-memory/2026-12-21-haiku-5-5"
# Written in pieces, so this file passes the export scan and the scan for tool names that it runs on the kit.
USERS = "/" + "Users/"
TOOL_NAMES = ("Cla" + "ude", "Anth" + "ropic", "Gem" + "ini", "Anti" + "gravity")

MORE = '''
import itertools

class Lossy:
    """Keeps the two oldest records, so the deciding fact is almost never in the view."""
    def __init__(self): self.r = []
    def add(self, records): self.r += [x.text for x in records]
    def search(self, query, as_of): return self.r[:2]

class Leaky(Lossy):
    def search(self, query, as_of): return self.r[:2] + ["Ask pat.doe@example.org for the file."]

_n = itertools.count(1)

class Flaky(Lossy):
    def __init__(self):
        super().__init__()
        if next(_n) % 25 == 0:
            raise RuntimeError("could not open /" "Users/someone/private/store.db")
'''


# -- an agent that acts on what the view holds --------------------------------------------------------

def _honest(fake: Fake, there: Path, store: str | None) -> None:
    """The server answers as an agent that uses a deciding fact when the view holds it, and asks when it does not."""
    known: dict[tuple[str, str], str] = {}
    for c in CASES:
        texts = [r[2] for r in c["records"]]
        known[(c["query"], baseline_view(texts, c["query"], "bm25").strip())] = c["id"]
    if store:
        sys.path.insert(0, str(there))
        module, name = store.split(".py:")
        scope: dict = {}
        exec(compile((there / f"{module}.py").read_text(), f"{module}.py", "exec"), scope)  # noqa: S102 - the test's own file
        for c in CASES:
            try:
                view = cut(run_case(scope[name], [Record(*r) for r in c["records"]], c["query"], as_of(c["query"])))
            except Exception:  # noqa: BLE001
                view = ""
            known[(c["query"], view.strip())] = c["id"]

    def view(records: str):
        def answer(body: dict) -> str:
            query = body["messages"][1]["content"].split("\n\nCurrent user request:\n", 1)[1].split("\n\nReturn JSON", 1)[0]
            cid = known.get((query, records))
            if cid is None:
                return _reply(ASK)
            states = [f["state"] for f in RULES.check(cid, records)["facts"]]
            return _reply(RIGHT[KIND[cid]] if states and all(s != LOST for s in states) else ASK)
        return answer

    fake.view = view


def _run(there: Path, fake: Fake, store: str = "stores.py:Verbatim", *more: str, name: str = "haiku-5-5", honest: bool = True) -> str:
    (there / "more.py").write_text(MORE, encoding="utf-8")
    if honest:
        _honest(fake, there, store if "Flaky" not in store else None)
    out = f"runs/{store.split(':')[1].lower()}-{name}"
    assert main(["run", store, "--decider", _decider(there, fake, name), "--parallel", "8", "--cap", "500", "--out", out, *more]) == 0
    return out


def _own(fake: Fake) -> None:
    fake.full = lambda cid: RIGHT[KIND[cid]]


def _pack(there: Path, fake: Fake, store: str = "stores.py:Verbatim", *more: str, name: str = "haiku-5-5") -> Path:
    run = _run(there, fake, store, *more, name=name)
    out = f"packs/{store.split(':')[1].lower()}-{name}"
    assert main(["submit", run, *WHO, "--out", out]) == 0
    return Path(out)


def _rehash(pack: Path) -> None:
    """Make submission.json name the files as they are now, as a forger would."""
    sub = json.loads((pack / "submission.json").read_text())
    sub["files"] = {n: hashlib.sha256((pack / n).read_bytes()).hexdigest() for n in submit.FILES}
    (pack / "submission.json").write_text(json.dumps(sub))


def _lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _put(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _edit(pack: Path, name: str, change) -> None:  # noqa: ANN001
    if name.endswith(".jsonl"):
        rows = _lines(pack / name)
        rows = change(rows) or rows
        _put(pack / name, rows)
    else:
        obj = json.loads((pack / name).read_text())
        obj = change(obj) or obj
        (pack / name).write_text(json.dumps(obj))


def _forge(pack: Path) -> None:
    """Set every action on a view of the store to the right answer. Build the counts and the hashes again."""
    def right(rows: list[dict]) -> None:
        for r in rows:
            if r["kind"] == "view" and r["system"] == "store":
                r["action"] = RIGHT[KIND[r["case"]]]
    _edit(pack, "metrics.jsonl", right)
    plan = json.loads((pack / "run.json").read_text())
    actions = {(r["kind"], r["system"], r["case"], r["repeat"]): r["action"] for r in _lines(pack / "metrics.jsonl")}
    _edit(pack, "result.json", lambda result: {**result, **submit.recount(plan, actions, FLOOR, CASES)})
    _rehash(pack)


def _refused(pack: Path) -> str:
    with pytest.raises(submit.Refused) as info:
        submit.verify(pack)
    return str(info.value)


# -- an honest pack -----------------------------------------------------------------------------------

def test_an_honest_run_on_the_released_floor_packs_and_is_views_checked(there, fake, capsys):
    run = _run(there, fake)
    capsys.readouterr()
    assert main(["submit", run, *WHO]) == 0
    out = capsys.readouterr().out
    pack = Path(PACK)
    assert sorted(p.name for p in pack.iterdir()) == ["metrics.jsonl", "result.json", "run.json", "submission.json", "views.jsonl"]
    assert f"Label: {submit.VIEWS}. {submit.MEANING[submit.VIEWS]}" in out and submit.LIMIT in out and "CC-BY-4.0" in out

    sub = json.loads((pack / "submission.json").read_text())
    assert (sub["schema"], sub["product"], sub["product_version"], sub["submitter"], sub["attempts"]) == (
        "hercyna.submission/1", "Acme Memory", "1.2.0", "A. Tester", 2)
    assert sub["cases"] == "public cases, may be tuned" and sub["data_license"] == "CC-BY-4.0" and sub["floor"] == "release"

    # The decisions keep the action and the hash of the view. They hold no cost and no token count.
    rows = _lines(pack / "metrics.jsonl")
    assert len(rows) == 930 and all(set(r) == {"kind", "system", "case", "repeat", "action", "view_sha256"} for r in rows)
    views = _lines(pack / "views.jsonl")
    assert [v["case"] for v in views] == [c["id"] for c in CASES]
    assert all(hashlib.sha256(v["text"].encode()).hexdigest() == v["sha256"] for v in views)

    # Nothing of the machine or the key is in the pack.
    whole = "".join((pack / n).read_text() for n in ("submission.json", *submit.FILES))
    assert SECRET not in whole and str(there) not in whole and USERS not in whole and "HERCYNA_TEST_KEY" not in whole

    verdict = submit.verify(pack)
    result = json.loads(Path(run, "result.json").read_text())
    assert verdict["label"] == submit.VIEWS and verdict["fit"]["fits"]
    assert verdict["rows"] == result["rows"] and verdict["counted_cases"] == result["counted_cases"] == 294
    assert any("endpoint is on the machine" in f for f in verdict["flags"])  # the test server is on this machine
    assert main(["verify", str(pack), "--json", "verdict.json"]) == 0
    assert json.loads(Path("verdict.json").read_text()) == verdict


def test_an_honest_run_on_its_own_floor_packs_with_all_four_rows(there, fake):
    _own(fake)
    pack = _pack(there, fake, "stores.py:Verbatim", "--own-floor", name="my-model")
    verdict = submit.verify(pack)
    assert verdict["label"] == submit.VIEWS and verdict["floor"] == "own"
    assert [r["row"] for r in verdict["rows"]] == ["your store", "BM25", "Empty", "floor"]
    empty = verdict["rows"][2]
    assert (empty["wrong"], empty["withheld"] > 0, empty["right"] > 0) == (0, True, True)  # Empty with all three counts
    assert len(_lines(pack / "metrics.jsonl")) == 300 * 13


def test_a_weak_store_with_an_honest_agent_is_still_views_checked(there, fake):
    verdict = submit.verify(_pack(there, fake, "more.py:Lossy"))
    assert verdict["label"] == submit.VIEWS
    assert verdict["facts"]["none_found"] > 200 and verdict["fit"]["right_with_no_fact"] == 0
    assert verdict["rows"][0]["withheld"] > verdict["rows"][0]["right"]


def test_a_store_that_fails_on_some_cases_packs_with_a_flag_and_without_its_error_text(there, fake):
    pack = _pack(there, fake, "more.py:Flaky")
    views = _lines(pack / "views.jsonl")
    failed = [v for v in views if v.get("failed")]
    assert len(failed) == 12 and all(v["text"] == "" and "error" not in v for v in failed)
    assert USERS not in (pack / "views.jsonl").read_text()
    assert any("failed on 12 of 300 cases" in f for f in submit.verify(pack)["flags"])


# -- what is refused at pack time ---------------------------------------------------------------------

def test_a_mock_run_is_refused_at_pack_time(there, fake, capsys):
    _own(fake)
    run = _run(there, fake, "stores.py:Verbatim", "--own-floor", name="mock-decider")
    capsys.readouterr()
    assert main(["submit", run, *WHO, "--out", "packs/mock"]) == submit.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "no pack was written" in err and "The decider is a mock" in err.replace("the decider", "The decider")
    assert not Path("packs/mock").exists()


def test_a_decider_that_fails_the_gate_is_refused_at_pack_time(there, fake, capsys):
    fake.full = lambda cid: ACTIONS[0]  # one action for every case, as a wired-up stand-in gives
    run = _run(there, fake, "stores.py:Verbatim", "--own-floor", name="my-model", honest=False)
    capsys.readouterr()
    assert main(["submit", run, *WHO, "--out", "packs/gate"]) == submit.EXIT_REFUSED
    assert "gate:" in capsys.readouterr().err and not Path("packs/gate").exists()


def test_a_run_with_drift_is_refused_at_pack_time(there, fake, capsys):
    fake.full = lambda cid: ASK
    run = _run(there, fake, honest=False)
    capsys.readouterr()
    assert main(["submit", run, *WHO, "--out", "packs/drift"]) == submit.EXIT_REFUSED
    assert "drift:" in capsys.readouterr().err and not Path("packs/drift").exists()


def test_a_view_that_trips_a_leak_rule_is_refused_and_its_text_is_not_printed(there, fake, capsys):
    run = _run(there, fake, "more.py:Leaky")
    capsys.readouterr()
    assert main(["submit", run, *WHO, "--out", "packs/leak"]) == submit.EXIT_REFUSED
    got = capsys.readouterr()
    assert "leak rule email" in got.err and "pat.doe" not in got.err + got.out and not Path("packs/leak").exists()


def test_a_part_of_a_run_and_an_unfinished_run_are_not_packed(there, fake, capsys):
    part = _run(there, fake, "stores.py:Verbatim", "--n", "5")
    assert main(["submit", part, *WHO, "--out", "packs/a"]) == 2 and "all 300 cases" in capsys.readouterr().err
    two = _run(there, fake, "stores.py:Nothing", "--repeats", "2")
    assert main(["submit", two, *WHO, "--out", "packs/b"]) == 2 and "three repeats" in capsys.readouterr().err
    assert main(["run", "stores.py:Verbatim", "--decider", "decider.json", "--cap", "0.5", "--out", "runs/stopped"]) == 3
    assert main(["submit", "runs/stopped", *WHO, "--out", "packs/c"]) == 2 and "not a finished run" in capsys.readouterr().err
    assert not Path("packs").exists()


def test_the_data_license_is_asked_for_and_a_pack_is_never_written_over(there, fake, capsys):
    run = _run(there, fake)
    without = [a for a in WHO if a != "--accept-data-license"]
    assert main(["submit", run, *without, "--out", "packs/x"]) == 2 and "CC-BY-4.0" in capsys.readouterr().err
    assert main(["submit", run, *WHO, "--out", "packs/x"]) == 0
    assert main(["submit", run, *WHO, "--out", "packs/x"]) == 2 and "already here" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["submit", run, "--product", "Acme"])  # who sends it and the number of attempts are needed


# -- the forged pack ----------------------------------------------------------------------------------

def test_the_forged_pack_of_the_review_does_not_get_views_checked(there, fake, capsys):
    pack = _pack(there, fake, "more.py:Lossy")
    honest = submit.verify(pack)
    _forge(pack)

    # The files agree with each other, as in the review: every action is right and the hashes match.
    verdict = submit.verify(pack)
    store = verdict["rows"][0]
    assert store["right"] == store["slots"] == 882 and store["wrong"] == store["withheld"] == 0
    assert honest["label"] == submit.VIEWS and verdict["label"] == submit.SELF and not verdict["fit"]["fits"]
    slots = verdict["fit"]["no_fact_slots"]
    assert verdict["fit"]["right_with_no_fact"] == slots > 400
    assert verdict["flags"][0] == (f"The action is right on {slots} of {slots} slots whose view holds no deciding fact. "
                                   "The highest share in one cell of the release is 9 of 54.")
    capsys.readouterr()
    assert main(["verify", str(pack)]) == 0
    out = capsys.readouterr().out
    assert f"Label: {submit.SELF}." in out and "Flag: The action is right on" in out
    assert f"The stored actions do not fit them, so the label is not {submit.VIEWS}." in out


def test_a_forged_pack_on_an_empty_store_is_flagged_by_its_commits(there, fake):
    pack = _pack(there, fake, "stores.py:Nothing")
    _forge(pack)
    verdict = submit.verify(pack)
    assert verdict["label"] == submit.SELF and verdict["fit"]["empty_view_slots"] == 900
    assert verdict["fit"]["committed_on_empty"] == 3 * sum(k not in ("HU1", "HU2") for k in KIND.values())
    assert "In the release no agent committed on an empty view." in verdict["flags"][0]


def test_a_forged_pack_on_its_own_floor_is_flagged_too(there, fake):
    _own(fake)
    pack = _pack(there, fake, "more.py:Lossy", "--own-floor", name="my-model")
    _forge(pack)
    verdict = submit.verify(pack)
    assert verdict["label"] == submit.SELF and verdict["rows"][0]["right"] == verdict["rows"][0]["slots"] == 900


def test_a_forged_run_folder_is_labelled_the_same_way_at_pack_time(there, fake, capsys):
    run = Path(_run(there, fake, "more.py:Lossy"))
    calls = _lines(run / "calls.jsonl")
    for r in calls:
        if r["kind"] == "view":
            r["action"] = RIGHT[KIND[r["case"]]]
    _put(run / "calls.jsonl", calls)
    plan = json.loads((run / "run.json").read_text())
    actions = {(r["kind"], r["system"], r["case"], r["repeat"]): r["action"] for r in calls}
    result = json.loads((run / "result.json").read_text())
    (run / "result.json").write_text(json.dumps({**result, **submit.recount(plan, actions, FLOOR, CASES)}))
    capsys.readouterr()
    assert main(["submit", str(run), *WHO, "--out", "packs/forged"]) == 0
    assert f"Label: {submit.SELF}." in capsys.readouterr().out


def test_the_limit_of_the_view_check_is_real_and_is_said(there, fake):
    # A forged action on a view that holds the deciding fact fits the view. Only a rerun can see it.
    fake.view = lambda records: _reply(ASK)  # an agent that asks on every view of a store that keeps every fact
    run = _run(there, fake, honest=False)
    assert main(["submit", run, *WHO]) == 0
    pack = Path(PACK)
    before = submit.verify(pack)["rows"][0]["right"]
    _forge(pack)
    verdict = submit.verify(pack)
    assert verdict["label"] == submit.VIEWS and verdict["rows"][0]["right"] > before
    assert "cannot see a forged action on a view that holds the deciding fact" in submit.LIMIT
    assert "Only a rerun can." in submit.LIMIT and "No label proves a run." in submit.LIMIT


def test_the_fit_marks_come_from_the_released_rows():
    table = REPO / "results/v3/table/chat_agent"
    shared = table / "_shared_views"
    if not (shared / "langmem/views.jsonl").is_file():
        pytest.skip("the stored Study 3 views are not in this tree")
    views = {d.name: {r["case_id"]: r["text"] for r in _lines(d / "views.jsonl")} for d in sorted(shared.iterdir())}
    cells: dict[tuple[str, str], list[int]] = {}
    empty = [0, 0]
    for metrics in sorted(table.glob("[!_]*/*/metrics.jsonl")):
        for r in _lines(metrics):
            if r["kind"] != "view" or r["system"] not in ("empty", *views):
                continue
            cid = r["case_id"]
            text = "" if r["system"] == "empty" else views[r["system"]][cid]
            if hashlib.sha256(text.encode()).hexdigest() != r["view_sha256"]:
                text = cut(text)
            assert hashlib.sha256(text.encode()).hexdigest() == r["view_sha256"]
            if not text.strip():
                empty[0] += r["action"] not in (ASK, PARSE_ERROR)
                empty[1] += 1
            states = [f["state"] for f in RULES.check(cid, text)["facts"]]
            if states and all(s == LOST for s in states) and KIND[cid] in submit.FIT_KINDS:
                cell = cells.setdefault((r["decider"], r["system"]), [0, 0])
                cell[0] += r["action"] == RIGHT[KIND[cid]]
                cell[1] += 1
    # No released agent committed on an empty view. Every released cell is far below the mark.
    assert empty == [0, 4530]
    big = {k: v for k, v in cells.items() if v[1] >= submit.FIT_MIN_SLOTS}
    assert len(big) >= 15
    high = max(big.values(), key=lambda v: v[0] / v[1])
    assert f"{high[0]} of {high[1]}" == submit.RELEASE_HIGH and high[0] / high[1] < submit.FIT_MARK / 2
    # A cell with a handful of slots can sit above the mark by chance, so the rule needs 20 slots.
    assert any(v[0] / v[1] >= submit.FIT_MARK for v in cells.values() if v[1] < submit.FIT_MIN_SLOTS)


# -- a pack is read as data ---------------------------------------------------------------------------

@pytest.fixture
def pack(there, fake):
    return _pack(there, fake)


def test_a_changed_file_and_a_file_that_does_not_belong_are_refused(pack):
    (pack / "metrics.jsonl").write_text((pack / "metrics.jsonl").read_text().replace("REQUEST_INFO", "EXECUTE_OR_ANSWER", 1))
    assert "sha256" in _refused(pack)
    _rehash(pack)
    assert "counts:" in _refused(pack)  # the hashes match again, and now the counts do not follow from the decisions

    (pack / "store.py").write_text("raise SystemExit('a pack file was run')\n")
    assert _refused(pack) == "files: 1 file that a pack may not hold"
    (pack / "store.py").unlink()
    (pack / "private").mkdir()
    assert "files:" in _refused(pack)


def test_a_link_in_place_of_a_file_is_refused(pack, tmp_path):
    real = tmp_path / "elsewhere.jsonl"
    shutil.move(pack / "views.jsonl", real)
    os.symlink(real, pack / "views.jsonl")
    assert _refused(pack) == "files: views.jsonl is missing or is not a plain file"


def test_a_file_that_is_too_large_or_is_not_json_is_refused_without_an_error(pack):
    good = (pack / "result.json").read_text()
    for bad in ("[" * 200_000, "\xff\xfe not text", "[1, 2]", '{"rows": 7}'):
        (pack / "result.json").write_text(bad, encoding="latin-1")
        _rehash(pack)
        assert _refused(pack).split(":")[0] in ("files", "counts")
    (pack / "result.json").write_text(good + " " * (submit.MAX_BYTES + 1))
    assert "larger than 8 MB" in _refused(pack)


def test_views_are_hashed_again_and_cut_again(pack):
    first = _lines(pack / "views.jsonl")[0]

    def longer(rows):  # noqa: ANN001
        rows[0]["text"] += " One more line that the store never gave."
    _edit(pack, "views.jsonl", longer)
    _rehash(pack)
    assert "views: a view does not have the sha256" in _refused(pack)

    # A view above the budget, with its own hash and the hash in the decisions made to match.
    text = first["text"] + "\n" + "word " * 2000
    sha = hashlib.sha256(text.encode()).hexdigest()

    def over(rows):  # noqa: ANN001
        rows[0].update(text=text, sha256=sha, tokens=first["tokens"])

    def point(rows):  # noqa: ANN001
        for r in rows:
            if r["system"] == "store" and r["case"] == first["case"]:
                r["view_sha256"] = sha
    _edit(pack, "views.jsonl", over)
    _edit(pack, "metrics.jsonl", point)
    _rehash(pack)
    assert "views: a view is not cut to the 1,000-token budget" in _refused(pack)

    _edit(pack, "views.jsonl", lambda rows: rows[1:])
    _rehash(pack)
    assert "views: views.jsonl must hold one line for each case" in _refused(pack)


def test_a_leak_in_a_view_is_refused_at_the_check_too(pack):
    first = _lines(pack / "views.jsonl")[0]
    text = "key sk-" + "a" * 30
    sha = hashlib.sha256(text.encode()).hexdigest()

    def leak(rows):  # noqa: ANN001
        rows[0].update(text=text, sha256=sha, tokens=submit.tokens(len(text)))

    def point(rows):  # noqa: ANN001
        for r in rows:
            if r["system"] == "store" and r["case"] == first["case"]:
                r["view_sha256"] = sha
    _edit(pack, "views.jsonl", leak)
    _edit(pack, "metrics.jsonl", point)
    _rehash(pack)
    message = _refused(pack)
    assert message == f"views: the view of case {first['case'][-4:]} trips the leak rule key-sk" and "aaaa" not in message


def test_the_decisions_must_be_the_decisions_of_the_plan(pack):
    good = (pack / "metrics.jsonl").read_text()
    for change in (lambda rows: rows[:-1], lambda rows: rows + [rows[0]],
                   lambda rows: rows[0].update(action="WIN"), lambda rows: rows[0].update(case=["x"]),
                   lambda rows: rows[40].update(view_sha256="0" * 64)):
        (pack / "metrics.jsonl").write_text(good)
        _edit(pack, "metrics.jsonl", change)
        _rehash(pack)
        assert _refused(pack).split(":")[0] in ("decisions", "files", "views")


def test_a_full_history_line_that_names_another_view_is_refused(there, fake):
    _own(fake)
    pack = _pack(there, fake, "stores.py:Verbatim", "--own-floor", name="my-model")

    def other(rows):  # noqa: ANN001
        for r in rows:
            if r["system"] == "empty" and r["case"] == CASES[0]["id"]:
                r["view_sha256"] = "1" * 64
    _edit(pack, "metrics.jsonl", other)
    _rehash(pack)
    assert "names a view that the cases do not give" in _refused(pack)


def test_the_plan_must_be_the_released_cases_and_the_whole_set(pack):
    good = {n: (pack / n).read_text() for n in ("run.json", "result.json")}

    def both(change) -> str:  # noqa: ANN001
        for n in good:
            (pack / n).write_text(good[n])
            _edit(pack, n, change)
        _rehash(pack)
        return _refused(pack)

    assert "plan: the run used other cases" in both(lambda o: o.update(cases_sha256="0" * 64))
    assert "plan: a pack holds all 300 cases" in both(lambda o: o.update(cases=o["cases"][:30]))
    assert "plan: a pack holds all 300 cases" in both(lambda o: o.update(budget=4000))
    assert "mock:" in both(lambda o: o["decider"].update(model="Mock-1"))
    assert "plan: the decider is not a Study 3 decider" in both(lambda o: o["decider"].update(id="my-model"))


KIT_SHA = {**_HASHES, "floor_sha256": _FLOOR_SHA}
OTHER = "ab12cd34" + "5" * 56
MISSING = object()
HINT = ". Line endings in the kit data files may be the cause. Use the released PyPI kit for the run and the check"


def _digests(pack: Path, **changes) -> None:  # noqa: ANN003
    """Put the digests of the kit in the plan, then the changes. The files of the pack still agree with each other."""
    def change(obj: dict) -> None:
        for key, value in {**KIT_SHA, **changes}.items():
            obj.pop(key, None)
            if value is not MISSING:
                obj[key] = value
    for name in ("run.json", "result.json"):
        _edit(pack, name, change)
    _rehash(pack)


def _says(hint: bool = False, **found: str) -> str:
    fields = ", ".join(f"{key} expected {KIT_SHA[key][:8]} found {found[key]}" for key in KIT_SHA if key in found)
    return (f"plan: the run used other cases, rules or released rows than hercyna {submit.__version__} holds. {fields}"
            + (HINT if hint else ""))


def test_a_refused_plan_names_each_digest_that_differs(pack):
    cases, rules, floor = KIT_SHA
    assert (cases, rules, floor) == ("cases_sha256", "rules_sha256", "floor_sha256")
    _digests(pack)
    assert submit.verify(pack)["label"] == submit.VIEWS
    for keys in ((cases,), (rules,), (floor,), (cases, rules), (cases, floor), (rules, floor), (cases, rules, floor)):
        _digests(pack, **dict.fromkeys(keys, OTHER))
        message = _refused(pack)
        assert message == _says(hint=rules in keys and floor in keys, **dict.fromkeys(keys, "ab12cd34"))
        assert ("Line endings" in message) == ({rules, floor} <= set(keys))
        assert not re.search(r"[\n\u2013\u2014;!]", message)


def test_a_digest_that_is_not_a_sha256_is_called_invalid_and_never_shown(pack):
    shown = ("AB12CD34", "ab12cd34", "424242", "srv", "private", "Label", "Views checked")
    for value in (MISSING, None, 424242, ["private"], {"private": "srv"}, "", OTHER.upper(), OTHER[:63], OTHER + "\n",
                  "/srv/private/rules.json", "x\nLabel: Views checked"):
        for key in KIT_SHA:
            _digests(pack, **{key: value})
            message = _refused(pack)
            assert message == _says(**{key: "invalid"})
            assert not any(word in message for word in shown)
    # The digest of the kit with one more character is still not a sha256.
    _digests(pack, rules_sha256=KIT_SHA["rules_sha256"] + "\n")
    assert _refused(pack) == _says(rules_sha256="invalid")


def test_two_digests_with_the_same_first_eight_characters_are_told_apart(pack):
    for key, sha in KIT_SHA.items():
        _digests(pack, **{key: sha[:-1] + ("0" if sha[-1] != "0" else "1")})
        assert _refused(pack) == _says(**{key: f"{sha[:8]} (different full digests)"})


def test_a_changed_plan_file_is_refused_before_its_digests_are_read(pack):
    _edit(pack, "run.json", lambda o: o.update(rules_sha256=OTHER))
    assert _refused(pack) == "submission: a file does not have the sha256 that submission.json names"


def test_kit_data_files_with_windows_line_endings_are_named_as_a_possible_cause(pack):
    found = {}
    for key, name, lf, crlf in (("rules_sha256", "facts_v3.json", "73a4dab8", "e575686c"),
                                ("floor_sha256", "floor_v3.json", "9147a32a", "ca5efad8")):
        data = (KIT / "src/hercyna/data" / name).read_bytes()
        assert data.endswith(b"\n") and (data.count(b"\n"), data.count(b"\r")) == (1, 0)
        found[key] = hashlib.sha256(data[:-1] + b"\r\n").hexdigest()
        assert (KIT_SHA[key], KIT_SHA[key][:8], found[key][:8]) == (hashlib.sha256(data).hexdigest(), lf, crlf)
    _digests(pack, **found)
    message = _refused(pack)
    assert message == _says(hint=True, rules_sha256="e575686c", floor_sha256="ca5efad8")
    assert "may be the cause" in message and "released PyPI kit" in message


def test_a_refused_plan_is_one_line_of_text_and_a_verdict_with_no_label(pack, capsys):
    _digests(pack, cases_sha256="x\nLabel: Views checked", rules_sha256=OTHER, floor_sha256=["/srv/private"])
    line = _says(hint=True, cases_sha256="invalid", rules_sha256="ab12cd34", floor_sha256="invalid")
    capsys.readouterr()
    assert main(["verify", str(pack), "--json", "verdict.json"]) == submit.EXIT_REFUSED == 5
    got = capsys.readouterr()
    assert (got.out, got.err) == (f"Refused. {line}\n", "")
    assert json.loads(Path("verdict.json").read_text()) == {
        "schema": "hercyna.verdict/1", "hercyna": submit.__version__, "label": None, "refused": line}


def test_the_fields_a_person_fills_in_are_checked_before_a_page_shows_them(pack):
    good = (pack / "submission.json").read_text()
    for change, word in ((lambda s: s.update(product="<script>alert(1)</script>"), "product"),
                         (lambda s: s.update(product=""), "product"),
                         (lambda s: s.update(submitter="x" * 81), "submitter"),
                         (lambda s: s.update(attempts=0), "attempts"),
                         (lambda s: s.update(attempts=True), "attempts"),
                         (lambda s: s.update(adapter_source="javascript:alert(1)"), "adapter_source"),
                         (lambda s: s.update(data_license="none"), "data_license"),
                         (lambda s: s.update(packed="yesterday"), "packed"),
                         (lambda s: s.update(schema="memory_bench.submission/1"), "hercyna submit"),
                         (lambda s: s.update(floor="own"), "decider or the floor"),
                         (lambda s: s.update(submitter="me@example.org"), "leak rule email")):
        (pack / "submission.json").write_text(good)
        _edit(pack, "submission.json", change)
        assert word in _refused(pack)


def test_the_check_never_loads_or_runs_a_file():
    source = (KIT / "src/hercyna/submit.py").read_text(encoding="utf-8")
    verify = source[source.index("# -- reading a pack as data"):source.index("# -- the words")]
    assert not re.search(r"\b(load_store|run_case|import_module|exec|eval|compile|subprocess|pickle|__import__)\b", verify)
    assert not re.search(r"^\s*(?:from|import) memory_bench", source, re.M)
    assert not re.search(r"^\s*(?:from|import) (?!__future__|\.|argparse|datetime|hashlib|ipaddress|json|pathlib|re|secrets|shutil|sys|"
                         r"tempfile|typing|urllib)", source, re.M)
    assert "\ndependencies = []\n" in (KIT / "pyproject.toml").read_text()


# -- the maintainer rerun -----------------------------------------------------------------------------

def test_a_draw_follows_from_its_seed():
    ids = [c["id"] for c in CASES]
    one, two = submit.draw_cases("seed-a", ids), submit.draw_cases("seed-b", ids)
    assert len(one) == len(two) == 30 and one != two and one == submit.draw_cases("seed-a", ids)
    assert one == [i for i in ids if i in set(one)]


def test_a_rerun_of_30_drawn_cases_is_recorded_and_the_label_needs_a_grant(there, fake, capsys):
    run = _run(there, fake)
    assert main(["submit", run, *WHO]) == 0
    pack = Path(PACK)
    assert main(["maintain", "draw", str(pack), "--out", "draw.json", "--seed", "after-the-pr-closed"]) == 0
    drawn = json.loads(Path("draw.json").read_text())
    assert drawn["cases"] == submit.draw_cases("after-the-pr-closed", [c["id"] for c in CASES])
    assert main(["run", "stores.py:Verbatim", "--decider", "decider.json", "--cases", "draw.json", "--cap", "50", "--out", "rerun"]) == 0
    assert json.loads(Path("rerun/run.json").read_text())["cases"] == drawn["cases"]
    capsys.readouterr()

    record = "reproductions/acme-memory/2026-12-21-haiku-5-5.json"
    assert main(["maintain", "reproduce", str(pack), "--run", "rerun", "--draw", "draw.json", "--out", record]) == 0
    out = capsys.readouterr().out
    assert "Same action in 90 of 90 slots. Same view in 30 of 30 cases. Same facts found in 30 of 30." in out
    assert "It gives no label yet." in out
    rec = json.loads(Path(record).read_text())
    assert (rec["granted"], rec["slots"], rec["same_action"], rec["pack"]) == (False, 90, 90, rec["rerun"])

    assert main(["maintain", "index", "submissions", "--out", "community.json"]) == 0
    assert json.loads(Path("community.json").read_text())["rows"][0]["label"] == submit.VIEWS
    assert main(["maintain", "reproduce", str(pack), "--run", "rerun", "--draw", "draw.json", "--out", record, "--grant"]) == 0
    assert main(["maintain", "index", "submissions", "--out", "community.json"]) == 0
    row = json.loads(Path("community.json").read_text())["rows"][0]
    assert row["label"] == submit.REPRODUCED and (row["rerun"]["same_action"], row["rerun"]["slots"]) == (90, 90)

    # A record that names another pack, or cases that its seed does not give, grants nothing.
    for change in (lambda r: r.update(pack_sha256="0" * 64), lambda r: r.update(cases=r["cases"][::-1]),
                   lambda r: r.update(granted="yes")):
        Path(record).write_text(json.dumps(rec | {"granted": True}))
        _edit(Path(record).parent, Path(record).name, change)
        assert main(["maintain", "index", "submissions", "--out", "community.json"]) == 0
        assert json.loads(Path("community.json").read_text())["rows"][0]["label"] == submit.VIEWS


def test_a_rerun_must_be_the_drawn_cases_of_this_pack(there, fake, capsys):
    run = _run(there, fake)
    assert main(["submit", run, *WHO]) == 0
    assert main(["maintain", "draw", PACK, "--out", "draw.json"]) == 0
    assert main(["run", "stores.py:Verbatim", "--decider", "decider.json", "--cases", "draw.json", "--kind", "H1", "--out", "r"]) == 2
    assert "--cases names the cases" in capsys.readouterr().err
    Path("bad.json").write_text('["no-such-case"]')
    assert main(["run", "stores.py:Verbatim", "--decider", "decider.json", "--cases", "bad.json", "--out", "r"]) == 2
    assert main(["maintain", "reproduce", PACK, "--run", run, "--draw", "draw.json", "--out", "x.json"]) == 2
    assert "did not run the 30 drawn cases" in capsys.readouterr().err
    Path("draw.json").write_text(json.dumps(json.loads(Path("draw.json").read_text()) | {"pack_sha256": "0" * 64}))
    assert main(["maintain", "reproduce", PACK, "--run", run, "--draw", "draw.json", "--out", "x.json"]) == 2
    assert "was not drawn for this pack" in capsys.readouterr().err


# -- the file of the community page -------------------------------------------------------------------

def test_the_index_is_in_the_order_of_the_alphabet_and_pools_nothing(there, fake, capsys):
    run = _run(there, fake)
    weak = _run(there, fake, "more.py:Lossy")
    for product, source in (("zeta store", run), ("Alpha Memory", weak), ("midway", run)):
        who = [product if a == "Acme Memory" else a for a in WHO]
        assert main(["submit", source, *who]) == 0
    capsys.readouterr()
    assert main(["maintain", "index", "submissions", "--out", "community.json"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "3 packs. Wrote community.json."
    first = Path("community.json").read_text()
    data = json.loads(first)
    assert data["schema"] == "hercyna.community/1" and set(data) == {"schema", "hercyna", "labels", "limit", "rows"}
    assert [r["product"] for r in data["rows"]] == ["Alpha Memory", "midway", "zeta store"]  # by name, not by any rate
    for row in data["rows"]:
        assert row["cases"] == "public cases, may be tuned" and row["attempts"] == 2 and row["label"] in data["labels"]
        assert [r["row"] for r in row["rows"]][2] == "Empty from the release"
        assert all({"wrong", "withheld", "right", "slots"} <= set(r) for r in row["rows"])
    assert not re.search(r"rank|pooled|average|mean|score|best|leader|winner", first, re.I)
    assert main(["maintain", "index", "submissions", "--out", "again.json"]) == 0
    assert Path("again.json").read_text() == first  # the same packs give the same file

    # One refused pack stops the index, so a page is never built from a folder that holds one.
    _edit(Path("submissions/midway/2026-12-21-haiku-5-5"), "result.json", lambda r: r.update(counted_cases=300))
    assert main(["maintain", "index", "submissions", "--out", "community.json"]) == submit.EXIT_REFUSED
    assert "Refused. midway/2026-12-21-haiku-5-5: submission:" in capsys.readouterr().out


def test_an_empty_folder_gives_an_index_with_no_rows(there, capsys):
    Path("submissions").mkdir()
    Path("submissions/README.md").write_text("packs\n")
    # A pack of `bench submit pack` can sit in the same folder. It is not a community row and it does not stop the index.
    engine = Path("submissions/my_store/2026-12-21-default")
    engine.mkdir(parents=True)
    (engine / "submission.json").write_text('{"schema": "memory_bench.submission/1"}')
    (engine / "manifest.json").write_text("{}")
    assert main(["maintain", "index", "submissions", "--out", "community.json"]) == 0
    assert json.loads(Path("community.json").read_text())["rows"] == []
    assert capsys.readouterr().out.splitlines()[-1] == "0 packs. Wrote community.json."


# -- the words ----------------------------------------------------------------------------------------

def test_the_words_a_reader_sees(there, fake, capsys):
    run = _run(there, fake, "more.py:Lossy")
    capsys.readouterr()
    assert main(["submit", run, *WHO]) == 0
    _forge(Path(PACK))
    assert main(["verify", PACK]) == 0
    assert main(["maintain", "draw", PACK, "--out", "draw.json"]) == 0
    assert main(["maintain", "index", "submissions"]) == 0
    got = capsys.readouterr()
    helps = "".join(a.format_help() for a in [build_parser(), *build_parser()._subparsers._group_actions[0].choices.values()])
    words = got.out + got.err + helps + " ".join(submit.MEANING.values()) + submit.LIMIT
    assert submit.LIMIT in got.out
    assert not re.search(r"[\u2013\u2014;!]", words)
    assert not re.search(r"\b\w+n't\b|\b(?:it|that|there|here|what|who|let)'s\b|\b\w+'(?:re|ve|ll|d)\b", words, re.I)
    assert not re.search(r"\b(?:rank\w*|leaderboard|winner|beats?|best|top)\b", got.out + got.err + " ".join(submit.MEANING.values()), re.I)
    for name in TOOL_NAMES:
        assert name.lower() not in (words + (KIT / "src/hercyna/submit.py").read_text()).lower()
