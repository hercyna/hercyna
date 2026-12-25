"""Regression test for Patch 06: Unicode control/line-break/BiDi chars, decider fields, and store agreement."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from test_kit_run import SECRET, Fake, _decider, _reply  # noqa: F401
from test_kit_submit import KIND, RIGHT, WHO, _honest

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
    work = tmp_path_factory.mktemp("build_rel_06")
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


@pytest.fixture(scope="module")
def base_own_pack(tmp_path_factory: pytest.TempPathFactory) -> Path:
    shared = tmp_path_factory.getbasetemp() / "hercyna_hardening_own_pack"
    if (shared / "submission.json").is_file():
        return shared
    work = tmp_path_factory.mktemp("build_own_06")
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
            fake.full = lambda cid: RIGHT[KIND[cid]]
            assert main(["run", "stores.py:Verbatim", "--decider", _decider(work, fake, "my-model"),
                         "--own-floor", "--parallel", "8", "--cap", "500", "--out", "run"]) == 0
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


@pytest.mark.parametrize("field,val", [
    ("product", "Acme\u2028Memory"),
    ("product", "Acme\u0085Memory"),
    ("submitter", "A.\u202eTester"),
])
def test_unicode_control_and_bidi_chars_refused(base_release_pack: Path, tmp_path: Path, field: str, val: str) -> None:
    p = tmp_path / "p"
    shutil.copytree(base_release_pack, p)
    sub = json.loads((p / "submission.json").read_text(encoding="utf-8"))
    sub[field] = val
    (p / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match=f"submission: {field}"):
        submit.verify(p)


@pytest.mark.parametrize("key,val", [
    ("model", "M" * 500),
    ("id", "d" * 500),
    ("model", "good\n<script>alert(1)</script>"),
])
def test_decider_id_and_model_length_and_chars_refused(base_own_pack: Path, tmp_path: Path, key: str, val: str) -> None:
    p = tmp_path / "p"
    shutil.copytree(base_own_pack, p)
    for fn in ("submission.json", "run.json", "result.json"):
        obj = json.loads((p / fn).read_text(encoding="utf-8"))
        obj["decider"][key] = val
        (p / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p)
    with pytest.raises(submit.Refused, match="plan: decider id or model"):
        submit.verify(p)


def test_store_mismatch_between_submission_and_run_refused(base_release_pack: Path, tmp_path: Path) -> None:
    p = tmp_path / "p"
    shutil.copytree(base_release_pack, p)
    sub = json.loads((p / "submission.json").read_text(encoding="utf-8"))
    sub["store"] = "DifferentStore"
    (p / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match="submission: the store differs from run.json"):
        submit.verify(p)
