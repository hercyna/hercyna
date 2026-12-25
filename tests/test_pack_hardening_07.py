"""Regression test for Patch 07: ASCII calendar dates, Unicode form normalization, and case-insensitive base collisions."""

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
from test_kit_submit import KIND, PACK, RIGHT, WHO, _honest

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
    work = tmp_path_factory.mktemp("build_rel_07")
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
    work = tmp_path_factory.mktemp("build_own_07")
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


def test_unicode_digits_and_invalid_calendar_date_refused(base_release_pack: Path, tmp_path: Path) -> None:
    for idx, bad_date in enumerate(["\u0662\u0660\u0662\u0666-\u0661\u0662-\u0662\u0661", "2026-02-31"]):
        p = tmp_path / f"date_{idx}"
        shutil.copytree(base_release_pack, p)
        sub = json.loads((p / "submission.json").read_text(encoding="utf-8"))
        sub["packed"] = bad_date
        (p / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
        with pytest.raises(submit.Refused, match="submission: packed"):
            submit.verify(p)


def test_nfd_product_and_fullwidth_mock_refused(base_release_pack: Path, base_own_pack: Path, tmp_path: Path) -> None:
    # NFD decomposed combining mark refused
    p_nfd = tmp_path / "nfd"
    shutil.copytree(base_release_pack, p_nfd)
    sub = json.loads((p_nfd / "submission.json").read_text(encoding="utf-8"))
    sub["product"] = "cafe\u0301"
    (p_nfd / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    with pytest.raises(submit.Refused, match="submission: product"):
        submit.verify(p_nfd)

    # Fullwidth compatibility letters cannot smuggle 'mock'
    p_fw = tmp_path / "fullwidth"
    shutil.copytree(base_own_pack, p_fw)
    for fn in ("submission.json", "run.json", "result.json"):
        obj = json.loads((p_fw / fn).read_text(encoding="utf-8"))
        obj["decider"]["model"] = "\uff4d\uff4f\uff43\uff4b-1"
        (p_fw / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p_fw)
    with pytest.raises(submit.Refused, match="plan: decider id or model"):
        submit.verify(p_fw)


def _disk_keeps_letter_case(folder: Path) -> bool:
    """False on a disk where `Acme-Memory` and `acme-memory` are one folder (the macOS and Windows defaults)."""
    probe = folder / "CaseProbe"
    probe.mkdir()
    try:
        return not (folder / "caseprobe").exists()
    finally:
        probe.rmdir()


def _repo_with_base_pack(base_release_pack: Path, tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "git_repo"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True, env=GIT_ENV)
    (root / "README.md").write_text("base\n", encoding="utf-8")
    shutil.copytree(base_release_pack, root / "submissions" / "Acme-Memory" / "2026-12-21-haiku-5-5")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], check=True, env=GIT_ENV)
    base = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()
    return root, base


def test_pr_case_collision_refused(base_release_pack: Path, tmp_path: Path) -> None:
    # The pack folder differs from a base folder by letter case alone. Only a disk that keeps letter case can hold both.
    if not _disk_keeps_letter_case(tmp_path):
        pytest.skip("this disk folds letter case, so the two folders cannot both exist here")
    root, base = _repo_with_base_pack(base_release_pack, tmp_path)
    shutil.copytree(base_release_pack, root / PACK)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "case collide"], check=True, env=GIT_ENV)
    head_case = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()
    with pytest.raises(pr.Refused, match="already in the base branch"):
        pr.take(root, base, head_case, tmp_path / "out_case")


def test_pr_unicode_date_refused(base_release_pack: Path, tmp_path: Path) -> None:
    # Arabic-Indic Unicode digits in the date of the pack folder
    root, base = _repo_with_base_pack(base_release_pack, tmp_path)
    subprocess.run(["git", "-C", str(root), "checkout", "-q", "-B", "pr-udate", base], check=True, env=GIT_ENV)
    udate = "\u0662\u0660\u0662\u0666-\u0661\u0662-\u0662\u0661"
    dest = root / "submissions" / "acme-memory" / f"{udate}-haiku-5-5"
    shutil.copytree(base_release_pack, dest)
    sub = json.loads((dest / "submission.json").read_text(encoding="utf-8"))
    sub["packed"] = udate
    (dest / "submission.json").write_text(json.dumps(sub), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=GIT_ENV)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "unicode digits"], check=True, env=GIT_ENV)
    head_udate = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()
    with pytest.raises(pr.Refused, match="does more than add one pack"):
        pr.take(root, base, head_udate, tmp_path / "out_udate")
