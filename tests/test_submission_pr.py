"""The submissions workflow reads one pack out of git as data and runs nothing of the pull request.

Each test builds a small git repository with a base commit and a pull request commit, as the workflow sees them.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test_kit_run import fake, there  # noqa: F401 - fixtures
from test_kit_submit import PACK, WHO, _edit, _rehash, _run

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"

from hercyna import submit  # noqa: E402
from hercyna.cli import main  # noqa: E402

_spec = importlib.util.spec_from_file_location("check_submission_pr", REPO / "scripts" / "check_submission_pr.py")
pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr)

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.org", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(there, fake):  # noqa: F811
    """A repository with a base commit, and a finished pack beside it that a pull request can add."""
    run = _run(there, fake)
    assert main(["submit", run, *WHO]) == 0
    root = there / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("base\n")
    (root / "submissions").mkdir()
    (root / "submissions" / "README.md").write_text("packs\n")
    base = _commit(root, "base")
    return root, base, there / PACK


def _add(root: Path, pack: Path, folder: str = "acme-memory/2026-12-21-haiku-5-5") -> Path:
    dest = root / "submissions" / folder
    shutil.copytree(pack, dest)
    return dest


def _take(root: Path, base: str, head: str, out: Path) -> str:
    with pytest.raises(pr.Refused) as info:
        pr.take(root, base, head, out)
    return str(info.value)


def test_a_pull_request_that_adds_one_pack_is_read_from_git_and_verified(repo, tmp_path, capsys):
    root, base, pack = repo
    _add(root, pack)
    head = _commit(root, "add a pack")
    out = tmp_path / "out"
    assert pr.main(["--repo", str(root), "--base", base, "--head", head, "--out", str(out)]) == 0
    assert capsys.readouterr().out.strip() == "One new pack folder with five plain files. It was read from git as data."
    assert {p.name: p.read_bytes() for p in out.iterdir()} == {p.name: p.read_bytes() for p in pack.iterdir()}
    assert submit.verify(out)["label"] == submit.VIEWS


def test_the_head_of_the_pull_request_is_never_checked_out(repo, tmp_path):
    root, base, pack = repo
    _add(root, pack)
    head = _commit(root, "add a pack")
    _git(root, "checkout", "-q", base)  # the work tree is the base branch, as in the workflow
    assert not (root / "submissions/acme-memory").exists()
    assert pr.take(root, base, head, tmp_path / "out") == "acme-memory/2026-12-21-haiku-5-5"
    assert not (root / "submissions/acme-memory").exists() and _git(root, "rev-parse", "HEAD") == base


def test_a_pull_request_that_does_anything_else_is_refused(repo, tmp_path):
    root, base, pack = repo

    def attempt(n: int, change) -> str:  # noqa: ANN001
        _git(root, "checkout", "-q", "-B", f"pr-{n}", base)
        dest = _add(root, pack)
        change(dest)
        head = _commit(root, f"pr {n}")
        return _take(root, base, head, tmp_path / f"out-{n}")

    more = "does more than add one pack"
    assert more in attempt(1, lambda d: (root / "README.md").write_text("changed\n"))
    assert more in attempt(2, lambda d: (d / "store.py").write_text("print('run me')\n"))
    assert more in attempt(3, lambda d: (root / ".github/workflows").mkdir(parents=True) or (root / ".github/workflows/x.yml").write_text("on: push\n"))
    assert more in attempt(4, lambda d: (root / "kit").mkdir() or (root / "kit/conftest.py").write_text("raise SystemExit\n"))
    assert more in attempt(5, lambda d: (d / "private").mkdir() or (d / "private/views.jsonl").write_text("{}\n"))
    assert "one pack folder with its five files" in attempt(6, lambda d: shutil.copytree(d, d.parent / "2026-12-22-haiku-5-5"))
    assert "one pack folder with its five files" in attempt(7, lambda d: (d / "result.json").unlink())
    assert "does not carry the product" in attempt(8, lambda d: d.rename(d.parent / "2026-12-20-haiku-5-5"))
    assert "does not carry the product" in attempt(9, lambda d: shutil.move(d.parent, d.parent.parent / "other-product"))
    assert more in attempt(10, lambda d: d.rename(d.parent / "2026-12-21-haiku-5-5; echo x"))


def test_a_link_and_a_program_file_are_refused(repo, tmp_path):
    root, base, pack = repo
    dest = _add(root, pack)
    (root / "elsewhere").write_text("{}\n")
    (dest / "views.jsonl").unlink()
    os.symlink("../../../README.md", dest / "views.jsonl")
    head = _commit(root, "a link")
    assert "does more than add one pack" in _take(root, base, head, tmp_path / "a")  # the other new file is not a pack file

    _git(root, "checkout", "-q", "-B", "pr-link", base)
    dest = _add(root, pack)
    (dest / "views.jsonl").unlink()
    os.symlink("../../../README.md", dest / "views.jsonl")
    head = _commit(root, "only a link")
    assert _take(root, base, head, tmp_path / "b") == "views.jsonl is not a plain file"

    _git(root, "checkout", "-q", "-B", "pr-exec", base)
    dest = _add(root, pack)
    os.chmod(dest / "run.json", 0o755)
    head = _commit(root, "a program file")
    assert _take(root, base, head, tmp_path / "c") == "run.json is not a plain file"


def test_a_pack_that_is_already_merged_cannot_be_changed_by_a_pull_request(repo, tmp_path):
    root, base, pack = repo
    dest = _add(root, pack)
    merged = _commit(root, "merged pack")
    _edit(dest, "result.json", lambda r: r.update(counted_cases=300))
    _rehash(dest)
    head = _commit(root, "change a merged pack")
    assert "does more than add one pack" in _take(root, merged, head, tmp_path / "out")


def test_nothing_that_the_pull_request_controls_is_printed(repo, tmp_path, capsys):
    root, base, pack = repo
    _add(root, pack)
    (root / "submissions" / "::error::owned").write_text("x\n")
    (root / "::set-output name=x::y").write_text("x\n")
    head = _commit(root, "::warning::title")
    assert pr.main(["--repo", str(root), "--base", base, "--head", head, "--out", str(tmp_path / "out")]) == submit.EXIT_REFUSED
    out = capsys.readouterr().out
    assert out.startswith("Refused. ") and "::" not in out and "owned" not in out and not (tmp_path / "out").exists()
    assert pr.main(["--repo", str(root), "--base", "main", "--head", head, "--out", str(tmp_path / "out")]) == submit.EXIT_REFUSED


def test_the_workflow_reads_data_with_a_read_only_token_and_no_secret():
    text = (WORKFLOWS / "submissions.yml").read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "pull_request_target:" in code and code.count('- "submissions/**"') == 2
    assert re.search(r"^permissions:\n  contents: read\n", code, re.M) and "write" not in code and "secrets." not in code
    assert code.count("persist-credentials: false") == 2
    # The base branch is checked out. The head is fetched as objects and read by this script. It is never a work tree.
    assert "ref: ${{ github.event.pull_request.base.sha }}" in code and "ref: ${{ github.event.pull_request.head" not in code
    assert "refs/pull/${PR_NUMBER}/head:refs/remotes/pr/head" in code and "git checkout" not in code and "git merge" not in code
    assert "python -I scripts/check_submission_pr.py" in code and "python -m hercyna verify" in code
    # No value of the pull request is written into a script. They go through the environment.
    for run in re.findall(r"run: \|\n((?:          .*\n?)+)|run: (.*)", code):
        assert "${{" not in "".join(run)
    for word in ("pip install", "uv sync", "pytest", "npm ", "bash submissions", "source "):
        assert word not in code
    # The general checks do not run on a pull request that only adds a pack.
    ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"pull_request:\n(?:\s+#.*\n)*\s+paths-ignore:\n\s+- \"submissions/\*\*\"", ci)


def test_the_script_and_the_workflow_ship_in_the_public_export():
    source = (REPO / "scripts" / "export_public.py")
    if not source.is_file():
        pytest.skip("the export script is not part of the release")
    text = source.read_text(encoding="utf-8")
    for entry in (".github/workflows/submissions.yml", "scripts/check_submission_pr.py", "submissions/README.md", "reproductions/README.md"):
        assert f'"{entry}"' in text and (REPO / entry).is_file()
