"""Regression test for Patch 09: LEAK_RULES['email'] must not suffer quadratic ReDoS backtracking."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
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
    work = tmp_path_factory.mktemp("build_rel_09")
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


def test_email_leak_regex_linear_time() -> None:
    assert "email" in submit.leak_hits("Ask pat.doe@example.org for the file.")
    assert "email" in submit.leak_hits("a+b@sub.example.co.uk")
    assert "email" not in submit.leak_hits("foo@localhost")

    # Quadratic regex takes >3s on 30k 'a's; linear regex takes <0.01s.
    t0 = time.perf_counter()
    assert submit.leak_hits("a" * 30_000) == []
    assert time.perf_counter() - t0 < 0.5

    # Full near-MAX_BYTES payload (7.5 MB) completes well under 5s.
    t1 = time.perf_counter()
    assert submit.leak_hits("a" * 7_500_000) == []
    assert time.perf_counter() - t1 < 5.0


def test_large_alphanumeric_pack_file_does_not_hang_verify(base_release_pack: Path, tmp_path: Path) -> None:
    p = tmp_path / "p"
    shutil.copytree(base_release_pack, p)
    (p / "result.json").write_text('{"a": "' + ("a" * 40_000) + '"}', encoding="utf-8")
    _rehash(p)
    t0 = time.perf_counter()
    with pytest.raises(submit.Refused):
        submit.verify(p)
    assert time.perf_counter() - t0 < 2.0
