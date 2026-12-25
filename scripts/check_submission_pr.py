"""Take the one pack of a submission pull request out of git, as data.

The submissions workflow runs this file from the base branch. The pull request is never checked out. Each file of
the pack is read from the git object store as a blob and written to a fresh folder. `hercyna verify` then reads
that folder. No file of the pull request is loaded, run or sourced at any step.

A pull request is refused here when it does anything else than add one new pack folder:

    submissions/<product>/<date>-<decider>/  with submission.json, run.json, metrics.jsonl, views.jsonl, result.json

Nothing that the pull request controls is printed: no path, no name and no text. The log of a workflow reads
some lines as commands, so only counts and fixed words go out.

    python scripts/check_submission_pr.py --base <sha> --head <sha> --out <new folder>

Exit 0 when the pack is written to --out. Exit 5 when the pull request is refused.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "kit" / "src"))

from hercyna.submit import EXIT_REFUSED, FILES, MAX_BYTES, _check_depth, _is_name, _no_const, _no_dups, _slug  # noqa: E402

NAMES = ("submission.json", *FILES)
PACK = re.compile(r"submissions/([a-z0-9][a-z0-9-]{0,63})/([0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9][a-z0-9-]{0,63})/([a-z]+\.jsonl?)")
SHA = re.compile(r"[0-9a-f]{40,64}")
PLAIN_FILE = "100644"


class Refused(Exception):
    pass


def git(repo: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)  # noqa: S603, S607
    if done.returncode != 0:
        raise Refused("git could not read the pull request")
    return done.stdout


def take(repo: Path, base: str, head: str, out: Path) -> str:
    """Write the pack of the pull request to `out`. Returns its folder under submissions/."""
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise Refused("the base and the head must be full commit ids")
    start = git(repo, "merge-base", base, head).decode().strip()
    listed = git(repo, "diff-tree", "-r", "-z", "--no-renames", "--name-status", start, head).decode("utf-8", "replace").split("\0")
    changes = list(zip(listed[0::2], listed[1::2]))
    if not changes:
        raise Refused("the pull request changes no file")
    folders, names = set(), set()
    for status, path in changes:
        found = PACK.fullmatch(path)
        if status != "A" or not found or found.group(3) not in NAMES:
            raise Refused(f"the pull request does more than add one pack. It changes {len(changes)} "
                          f"file{'' if len(changes) == 1 else 's'} and at least one is not a new file of a pack")
        folders.add(f"{found.group(1)}/{found.group(2)}")
        names.add(found.group(3))
    if len(folders) != 1 or names != set(NAMES):
        raise Refused("the pull request must add one pack folder with its five files")
    folder = next(iter(folders))
    norm_folder = unicodedata.normalize("NFC", folder).lower()
    existing = git(repo, "ls-tree", "-r", "--name-only", "-z", base, "--", "submissions").decode("utf-8", "replace").split("\0")
    if git(repo, "ls-tree", base, "--", f"submissions/{folder}").strip() or any(
            len(parts := p.split("/")) >= 3 and unicodedata.normalize("NFC", f"{parts[1]}/{parts[2]}").lower() == norm_folder
            for p in existing):
        raise Refused("the pack folder is already in the base branch")

    out.mkdir(parents=True, exist_ok=False)
    for name in NAMES:
        entry = git(repo, "ls-tree", "-z", head, "--", f"submissions/{folder}/{name}").decode("utf-8", "replace")
        mode, kind, blob = entry.split("\t", 1)[0].split(" ")
        if mode != PLAIN_FILE or kind != "blob":
            raise Refused(f"{name} is not a plain file")  # a link, a program file or a folder
        if int(git(repo, "cat-file", "-s", blob).decode().strip()) > MAX_BYTES:
            raise Refused(f"{name} is larger than {MAX_BYTES // 1_000_000} MB")
        (out / name).write_bytes(git(repo, "cat-file", "blob", blob))

    # The folder says what the pack says, so two packs of one product sit side by side.
    try:
        sub = json.loads((out / "submission.json").read_text(encoding="utf-8"),
                         object_pairs_hook=_no_dups, parse_constant=_no_const)
        _check_depth(sub)
        if not isinstance(sub, dict) or not _is_name(sub.get("product")) or not _is_name(sub["decider"].get("id")):
            raise ValueError("bad name")
        named = f"{_slug(sub['product'])}/{sub['packed']}-{_slug(sub['decider']['id'])}"
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Refused("submission.json does not have the form of a pack") from None
    if named != folder:
        raise Refused("the folder does not carry the product, the date and the decider of its submission.json")
    return folder


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args(argv)
    try:
        take(Path(a.repo), a.base, a.head, Path(a.out))
    except Refused as exc:
        print(f"Refused. {exc}.")
        return EXIT_REFUSED
    print("One new pack folder with five plain files. It was read from git as data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
