"""Regression test for Patch 13: store_sha256 must be a 64-hex SHA-256 and decider.endpoint must be http(s)."""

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
    work = tmp_path_factory.mktemp("build_rel_13")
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


@pytest.mark.parametrize("bad_sha", [
    "not-a-valid-sha256-hash",
    "A" * 64,
    "0" * 63,
    None,
])
def test_malformed_store_sha256_refused(base_release_pack: Path, tmp_path: Path, bad_sha: str | None) -> None:
    p = tmp_path / "p_sha"
    shutil.copytree(base_release_pack, p)
    for fn in ("run.json", "result.json"):
        obj = json.loads((p / fn).read_text(encoding="utf-8"))
        if bad_sha is None:
            obj.pop("store_sha256", None)
        else:
            obj["store_sha256"] = bad_sha
        (p / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p)
    with pytest.raises(submit.Refused, match="plan: store_sha256"):
        submit.verify(p)


@pytest.mark.parametrize("bad_endpoint", [
    "javascript:alert(1)",
    "file:///etc/passwd",
    "http:///v1",
    "https://user:pass@localhost:8080/v1",
    "https://example.com/v1?key=secret",
    "https://example.com/<script>",
])
def test_non_http_or_malformed_decider_endpoint_refused(base_release_pack: Path, tmp_path: Path, bad_endpoint: str) -> None:
    p = tmp_path / "p_ep"
    shutil.copytree(base_release_pack, p)
    for fn in ("run.json", "result.json"):
        obj = json.loads((p / fn).read_text(encoding="utf-8"))
        obj["decider"]["endpoint"] = bad_endpoint
        (p / fn).write_text(json.dumps(obj), encoding="utf-8")
    _rehash(p)
    with pytest.raises(submit.Refused, match="plan: decider endpoint"):
        submit.verify(p)
