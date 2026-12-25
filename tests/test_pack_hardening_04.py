"""Regression test for Patch 04: strict JSON types (no bool/float/int confusion) and failed view shape."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from test_kit_run import SECRET, Fake, _decider, _reply  # noqa: F401
from test_kit_submit import WHO, _honest

from hercyna import submit
from hercyna.cli import main


def _rehash(pack: Path) -> None:
    sub = json.loads((pack / "submission.json").read_text(encoding="utf-8"))
    sub["files"] = {n: hashlib.sha256((pack / n).read_bytes()).hexdigest() for n in submit.FILES}
    (pack / "submission.json").write_text(json.dumps(sub, indent=1, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def base_release_pack(tmp_path_factory: pytest.TempPathFactory) -> Path:
    shared = tmp_path_factory.getbasetemp() / "hercyna_hardening_release_pack"
    if (shared / "submission.json").is_file():
        return shared
    work = tmp_path_factory.mktemp("build_rel_04")
    old_cwd = Path.cwd()
    old_env = os.environ.get("HERCYNA_TEST_KEY")
    os.environ["HERCYNA_TEST_KEY"] = SECRET
    os.chdir(work)
    try:
        (work / "stores.py").write_text(
            "class Verbatim:\n"
            "    def __init__(self): self.r = []\n"
            "    def add(self, records): self.r += [x.text for x in records]\n"
            "    def search(self, query, as_of): return list(self.r)\n",
            encoding="utf-8",
        )
        fake = Fake()
        try:
            _honest(fake, work, "stores.py:Verbatim")
            assert main(["run", "stores.py:Verbatim", "--decider", _decider(work, fake, "haiku-5-5"),
                         "--parallel", "8", "--cap", "500", "--out", "run"]) == 0
            assert main(["submit", "run", *WHO, "--out", str(shared)]) == 0
        finally:
            fake.close()
    finally:
        os.chdir(old_cwd)
        if old_env is None:
            os.environ.pop("HERCYNA_TEST_KEY", None)
        else:
            os.environ["HERCYNA_TEST_KEY"] = old_env
    return shared


def test_wrong_numeric_and_bool_types_refused(base_release_pack: Path, tmp_path: Path) -> None:
    # 1. float budget in run.json + result.json
    p1 = tmp_path / "p1"
    shutil.copytree(base_release_pack, p1)
    for fn in ("run.json", "result.json"):
        obj = json.loads((p1 / fn).read_text(encoding="utf-8"))
        obj["budget"] = 1000.0
        (p1 / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p1)
    with pytest.raises(submit.Refused, match="plan:"):
        submit.verify(p1)

    # 2. float counted_cases, bool wrong, float slots, int drift in result.json
    for idx, edit in enumerate([
        lambda o: o.update(counted_cases=float(o["counted_cases"])),
        lambda o: o["rows"][0].update(wrong=False, slots=float(o["rows"][0]["slots"])),
        lambda o: o["floor_check"].update(drift=0),
    ]):
        p = tmp_path / f"res_{idx}"
        shutil.copytree(base_release_pack, p)
        obj = json.loads((p / "result.json").read_text(encoding="utf-8"))
        edit(obj)
        (p / "result.json").write_text(json.dumps(obj), encoding="utf-8")
        _rehash(p)
        with pytest.raises(submit.Refused, match="counts:"):
            submit.verify(p)

    # 3. bool and float repeat in metrics.jsonl
    for idx, bad_repeat in enumerate([True, 1.0]):
        p = tmp_path / f"met_{idx}"
        shutil.copytree(base_release_pack, p)
        rows = [json.loads(x) for x in (p / "metrics.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        rows[0]["repeat"] = bad_repeat
        (p / "metrics.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        _rehash(p)
        with pytest.raises(submit.Refused, match="decisions:"):
            submit.verify(p)

    # 4. float tokens in views.jsonl
    p4 = tmp_path / "views_tok"
    shutil.copytree(base_release_pack, p4)
    rows = [json.loads(x) for x in (p4 / "views.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rows[0]["tokens"] = float(rows[0]["tokens"])
    (p4 / "views.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    _rehash(p4)
    with pytest.raises(submit.Refused, match="views:"):
        submit.verify(p4)


def test_failed_view_requires_bool_and_empty_text(base_release_pack: Path, tmp_path: Path) -> None:
    for idx, bad_failed in enumerate(["yes", True]):
        p = tmp_path / f"fail_{idx}"
        shutil.copytree(base_release_pack, p)
        rows = [json.loads(x) for x in (p / "views.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        assert rows[0]["text"] != ""
        rows[0]["failed"] = bad_failed
        (p / "views.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        obj = json.loads((p / "result.json").read_text(encoding="utf-8"))
        obj["store_failed"] = [rows[0]["case"]]
        (p / "result.json").write_text(json.dumps(obj), encoding="utf-8")
        _rehash(p)
        with pytest.raises(submit.Refused, match="views: a failed view"):
            submit.verify(p)
