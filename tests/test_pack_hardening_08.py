"""Regression test for Patch 08: extra keys in views.jsonl (e.g. 'error' with secrets) must be refused."""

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
    work = tmp_path_factory.mktemp("build_rel_08")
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


def test_extra_error_field_in_views_jsonl_refused(base_release_pack: Path, tmp_path: Path) -> None:
    p = tmp_path / "p"
    shutil.copytree(base_release_pack, p)
    rows = [json.loads(x) for x in (p / "views.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    secret_val = "sk-" + "a" * 30
    rows[0]["error"] = f"failed with {secret_val}"
    (p / "views.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    _rehash(p)
    with pytest.raises(submit.Refused, match="views: a line of views.jsonl holds a field") as info:
        submit.verify(p)
    assert secret_val not in str(info.value)
