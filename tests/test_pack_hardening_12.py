"""Regression test for Patch 12: required submission.json cases/hercyna fields and strict pack JSON key sets."""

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
    work = tmp_path_factory.mktemp("build_rel_12")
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


def test_submission_cases_missing_or_wrong_refused(base_release_pack: Path, tmp_path: Path) -> None:
    for idx, edit in enumerate([
        lambda s: s.pop("cases"),
        lambda s: s.update(cases=12345),
        lambda s: s.update(cases="private cases"),
    ]):
        p = tmp_path / f"cases_{idx}"
        shutil.copytree(base_release_pack, p)
        sub = json.loads((p / "submission.json").read_text(encoding="utf-8"))
        edit(sub)
        (p / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
        with pytest.raises(submit.Refused, match="submission: cases"):
            submit.verify(p)


def test_hercyna_version_missing_or_bad_refused(base_release_pack: Path, tmp_path: Path) -> None:
    # submission.json
    p1 = tmp_path / "sub_ver"
    shutil.copytree(base_release_pack, p1)
    sub = json.loads((p1 / "submission.json").read_text(encoding="utf-8"))
    sub["hercyna"] = 2
    (p1 / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match="submission: hercyna"):
        submit.verify(p1)

    # run.json + result.json
    p2 = tmp_path / "run_ver"
    shutil.copytree(base_release_pack, p2)
    for fn in ("run.json", "result.json"):
        obj = json.loads((p2 / fn).read_text(encoding="utf-8"))
        obj.pop("hercyna", None)
        (p2 / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p2)
    with pytest.raises(submit.Refused, match="plan: run.json hercyna"):
        submit.verify(p2)


def test_extra_keys_and_bad_key_from_refused(base_release_pack: Path, tmp_path: Path) -> None:
    # Extra key in submission.json
    p1 = tmp_path / "extra_sub"
    shutil.copytree(base_release_pack, p1)
    sub = json.loads((p1 / "submission.json").read_text(encoding="utf-8"))
    sub["injected"] = "value"
    (p1 / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match="submission:"):
        submit.verify(p1)

    # Bad key_from in run.json + result.json
    p2 = tmp_path / "bad_key_from"
    shutil.copytree(base_release_pack, p2)
    for fn in ("run.json", "result.json"):
        obj = json.loads((p2 / fn).read_text(encoding="utf-8"))
        obj["decider"]["key_from"] = "hardcoded"
        (p2 / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p2)
    with pytest.raises(submit.Refused, match="plan:"):
        submit.verify(p2)

    # Extra key in result.json
    p3 = tmp_path / "extra_res"
    shutil.copytree(base_release_pack, p3)
    obj = json.loads((p3 / "result.json").read_text(encoding="utf-8"))
    obj["gate"] = {"passes": True}
    (p3 / "result.json").write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p3)
    with pytest.raises(submit.Refused, match="counts:"):
        submit.verify(p3)
