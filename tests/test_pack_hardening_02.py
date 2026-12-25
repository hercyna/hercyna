"""Regression test for Patch 02: NaN, Infinity, and -Infinity in JSON pack files must be refused."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_kit_run import SECRET, Fake, _decider, _reply  # noqa: F401
from test_kit_submit import PACK, WHO, _honest

from hercyna import submit
from hercyna.cli import main

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_submission_pr", REPO / "scripts" / "check_submission_pr.py")
pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr)

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.org",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def _rehash(pack: Path) -> None:
    sub = json.loads((pack / "submission.json").read_text(encoding="utf-8"))
    sub["files"] = {n: hashlib.sha256((pack / n).read_bytes()).hexdigest() for n in submit.FILES}
    (pack / "submission.json").write_text(json.dumps(sub, indent=1, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def base_release_pack(tmp_path_factory: pytest.TempPathFactory) -> Path:
    shared = tmp_path_factory.getbasetemp() / "hercyna_hardening_release_pack"
    if (shared / "submission.json").is_file():
        return shared
    work = tmp_path_factory.mktemp("build_rel_02")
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


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_refused_in_verify(base_release_pack: Path, tmp_path: Path, token: str) -> None:
    pack = tmp_path / f"res_{token}"
    shutil.copytree(base_release_pack, pack)
    obj = json.loads((pack / "result.json").read_text(encoding="utf-8"))
    obj["spend"]["usd"] = "REPLACE_NUM"
    (pack / "result.json").write_text(json.dumps(obj).replace('"REPLACE_NUM"', token, 1), encoding="utf-8")
    _rehash(pack)
    with pytest.raises(submit.Refused, match="result.json is not one JSON object"):
        submit.verify(pack)

    pack_sub = tmp_path / f"sub_{token}"
    shutil.copytree(base_release_pack, pack_sub)
    raw = (pack_sub / "submission.json").read_text(encoding="utf-8").rstrip()
    (pack_sub / "submission.json").write_text(raw[:-1] + f', "extra": {token}}}\n', encoding="utf-8")
    with pytest.raises(submit.Refused, match="submission.json is not one JSON object"):
        submit.verify(pack_sub)


def test_non_finite_number_refused_in_pr_check(base_release_pack: Path, tmp_path: Path) -> None:
    root = tmp_path / "git_repo"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True, env=GIT_ENV)
    (root / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True, env=GIT_ENV)
    base = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()

    dest = root / PACK
    shutil.copytree(base_release_pack, dest)
    raw = (dest / "submission.json").read_text(encoding="utf-8").rstrip()
    (dest / "submission.json").write_text(raw[:-1] + ', "extra": NaN}\n', encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "nan"], check=True, env=GIT_ENV)
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()

    with pytest.raises(pr.Refused, match="submission.json does not have the form of a pack"):
        pr.take(root, base, head, tmp_path / "out")
