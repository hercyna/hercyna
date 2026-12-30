"""A Windows-style checkout keeps the bytes of the five protected trees. The kit works from that checkout.

The checkout is an export with core.autocrlf=true. It uses its own index and object folder outside the repository.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
TREES = ("kit/src/hercyna/data", "data", "protocol", "submissions", "reproductions")
PACK = "submissions/re-call/2026-12-29-openrouter-deepseek-v41-flash"
RECORD = "reproductions/re-call/2026-12-29-openrouter-deepseek-v41-flash.json"
PACK_FILES = [f"{PACK}/{name}" for name in
              ("metrics.jsonl", "result.json", "run.json", "submission.json", "views.jsonl")]
# No rule covers these two, so they show that the export did change line endings.
CONTROLS = ("README.md", "kit/src/hercyna/cli.py")


def _env(home: Path, **extra: str) -> dict[str, str]:
    """The environment without any Git setting of the caller. A user attributes file would hide a missing rule."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return {**clean, "HOME": str(home), "XDG_CONFIG_HOME": str(home), "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0", **extra}


def _git(env: dict[str, str], *args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], input=stdin, capture_output=True, env=env, check=True).stdout


def _protected(path: str) -> bool:
    return path.startswith(tuple(f"{tree}/" for tree in TREES))


def _blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@pytest.fixture(scope="module")
def git_env(tmp_path_factory) -> dict[str, str]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    env = _env(tmp_path_factory.mktemp("home"))
    top = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"], capture_output=True, text=True, env=env)
    # A source archive can sit inside some other repository, so the top folder must be this one.
    if top.returncode or Path(top.stdout.strip()).resolve() != ROOT:
        pytest.skip("this tree is not a git checkout, so there are no blobs to compare with")
    return env


@pytest.fixture(scope="module")
def windows(git_env, tmp_path_factory) -> SimpleNamespace:
    """The export, the blob id of each tracked file at HEAD and the project index before and after."""
    scratch = tmp_path_factory.mktemp("windows")
    export, objects = scratch / "export", scratch / "objects"
    export.mkdir()
    objects.mkdir()
    real = (ROOT / _git(git_env, "rev-parse", "--git-path", "objects").decode().strip()).resolve()
    env = {**git_env, "GIT_INDEX_FILE": str(scratch / "index"), "GIT_OBJECT_DIRECTORY": str(objects),
           "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(real)}
    before = _git(git_env, "ls-files", "--stage", "-z")
    _git(env, "read-tree", "HEAD")
    _git(env, "add", ".gitattributes")
    _git(env, "-c", "core.autocrlf=true", "checkout-index", "--all", f"--prefix={export.as_posix()}/")
    after = _git(git_env, "ls-files", "--stage", "-z")
    blobs = {}
    for entry in _git(git_env, "ls-tree", "-r", "-z", "HEAD").decode().split("\0")[:-1]:
        meta, path = entry.split("\t", 1)
        blobs[path] = meta.split()[2]
    return SimpleNamespace(root=export, blobs=blobs, index_before=before, index_after=after)


def _hercyna(windows: SimpleNamespace, *args: str) -> str:
    env = {**os.environ, "PYTHONPATH": str(windows.root / "kit" / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    out = subprocess.run([sys.executable, *args], cwd=windows.root, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout


def test_the_attributes_file_holds_the_five_rules():
    lines = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert lines == [f"{tree}/** -text" for tree in TREES]


def test_git_treats_the_protected_files_as_bytes(git_env):
    samples = ["kit/src/hercyna/data/floor_v3.json", "data/v3/chat_agent/table_cases.jsonl", "protocol/v3.json",
               *PACK_FILES, RECORD]
    assert all((ROOT / path).is_file() for path in samples)
    out = _git(git_env, "check-attr", "-z", "--stdin", "text", stdin="\0".join(samples).encode() + b"\0")
    fields = out.decode().split("\0")[:-1]
    assert dict(zip(fields[::3], fields[2::3])) == dict.fromkeys(samples, "unset")


@pytest.mark.parametrize("path", CONTROLS)
def test_the_export_has_windows_line_endings(windows, path):
    data = (windows.root / path).read_bytes()
    unix = data.replace(b"\r\n", b"\n")
    assert b"\r\n" in data
    assert _blob_id(data) != windows.blobs[path]
    assert _blob_id(unix) == windows.blobs[path]


def test_the_protected_files_equal_their_blobs(windows):
    paths = [p for p in windows.blobs if _protected(p)]
    assert {*PACK_FILES, RECORD} <= set(paths)
    assert all(any(p.startswith(f"{tree}/") for p in paths) for tree in TREES)
    changed = [p for p in paths if _blob_id((windows.root / p).read_bytes()) != windows.blobs[p]]
    assert changed == []


def test_verify_works_from_the_export(windows):
    where = _hercyna(windows, "-c", "import hercyna; print(hercyna.__file__)").strip()
    assert Path(where).resolve().is_relative_to(windows.root.resolve())
    assert "Label: Views checked." in _hercyna(windows, "-m", "hercyna", "verify", PACK)


def test_the_index_works_from_the_export(windows, tmp_path):
    out = tmp_path / "community.json"
    _hercyna(windows, "-m", "hercyna", "maintain", "index", "submissions", "--out", str(out))
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    labels = {f"submissions/{row['pack']}": row["label"] for row in rows}
    assert labels[PACK] == "Maintainer-reproduced"


def test_the_export_leaves_the_project_index_alone(windows):
    assert windows.index_before == windows.index_after
