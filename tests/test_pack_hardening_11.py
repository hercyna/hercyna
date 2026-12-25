"""Regression test for Patch 11: full NFC normalization, Unicode Cf/blank rejection, and NFKC mock check."""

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
from test_kit_submit import KIND, RIGHT, WHO, _honest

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
    work = tmp_path_factory.mktemp("build_rel_11")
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
    work = tmp_path_factory.mktemp("build_own_11")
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
    ("product", "\u200b"),
    ("submitter", "\u200b"),
    ("product", "Acme\u200cMemory"),
    ("product", "Acme\u200dMemory"),
    ("product", "\u2060"),
    ("product", "\ufeffAcme"),
    ("product", "\u2800"),
    ("submitter", "\u3164"),
])
def test_invisible_unicode_format_and_filler_chars_refused(base_release_pack: Path, tmp_path: Path, field: str, val: str) -> None:
    p = tmp_path / "p"
    shutil.copytree(base_release_pack, p)
    sub = json.loads((p / "submission.json").read_text(encoding="utf-8"))
    sub[field] = val
    (p / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match=f"submission: {field}"):
        submit.verify(p)


def test_pr_end_to_end_invisible_zwsp_pack_refused(base_release_pack: Path, tmp_path: Path) -> None:
    root = tmp_path / "git_repo"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True, env=GIT_ENV)
    (root / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True, env=GIT_ENV)
    base = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()

    dest = root / "submissions" / "pack" / "2026-12-21-haiku-5-5"
    shutil.copytree(base_release_pack, dest)
    sub = json.loads((dest / "submission.json").read_text(encoding="utf-8"))
    sub["product"] = "\u200b"
    sub["submitter"] = "\u200b"
    (dest / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "zwsp"], check=True, env=GIT_ENV)
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()

    with pytest.raises(pr.Refused, match="submission.json does not have the form of a pack"):
        pr.take(root, base, head, tmp_path / "out")


@pytest.mark.parametrize("field,val", [
    ("product", "\u30ab\u3099"),
    ("submitter", "\u1100\u1161"),
])
def test_non_latin_nfd_combining_marks_refused(base_release_pack: Path, tmp_path: Path, field: str, val: str) -> None:
    p = tmp_path / "p_nfd"
    shutil.copytree(base_release_pack, p)
    sub = json.loads((p / "submission.json").read_text(encoding="utf-8"))
    sub[field] = val
    (p / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match=f"submission: {field}"):
        submit.verify(p)


@pytest.mark.parametrize("key,val", [
    ("model", "\U0001d426\U0001d428\U0001d41c\U0001d424-1"),
    ("id", "\U0001d426\U0001d428\U0001d41c\U0001d424-1"),
    ("model", "\u24dc\u24de\u24d2\u24da-1"),
])
def test_compatibility_unicode_mock_decider_refused(base_own_pack: Path, tmp_path: Path, key: str, val: str) -> None:
    p = tmp_path / "p_mock"
    shutil.copytree(base_own_pack, p)
    for fn in ("submission.json", "run.json", "result.json"):
        obj = json.loads((p / fn).read_text(encoding="utf-8"))
        obj["decider"][key] = val
        (p / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p)
    with pytest.raises(submit.Refused, match="mock:"):
        submit.verify(p)
