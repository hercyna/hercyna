#!/usr/bin/env python3
"""Strip the decider's free-text reason from the Add-on B metrics files, for the public release only.

CHARTER section 5 rule 8: released metric files hold action names, flags, counts, timings and hashes. No view,
note or prompt text. The Add-on B metrics.jsonl rows store the decider reply as {"action": <token>, "reason": <text>}.
The reason paraphrases view content, so the release ships a stripped copy: the reason key is dropped and the action
token is kept. Every other field is kept as is. Scores and unparsed counts read only the action token, so they do not
change (decision by the project owner, 2026-12-07, approval log q133, option A).

The private repo keeps the original files. The export applies this script to its own copy. The manifest
paper_rebuild/addon_b_rule8_strip.json records the original and the stripped sha256 of each of the 5 files, so both
checkouts can show which form they hold.

Usage, from the repository root:
  python3 paper_rebuild/strip_addon_b_reasons.py --write-manifest   (private repo: hash originals and stripped forms)
  python3 paper_rebuild/strip_addon_b_reasons.py --check            (any checkout: every file matches the manifest)
  python3 paper_rebuild/strip_addon_b_reasons.py --apply <root>     (rewrite the files under <root> in place)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ADDON_B_REL = "results/v3/addons/addon_b"
MANIFEST_REL = "paper_rebuild/addon_b_rule8_strip.json"
DECIDERS = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)
RULE = ("CHARTER section 5 rule 8: released metric files hold action names, flags, counts, timings and hashes. "
        "No view, note or prompt text.")


def metrics_rel(decider: str) -> str:
    return f"{ADDON_B_REL}/{decider}/metrics.jsonl"


def strip_row(row: dict) -> dict:
    """Drop every key of the action object except the action token. Other fields are kept."""
    out = dict(row)
    act = row.get("action")
    if isinstance(act, dict):
        out["action"] = {"action": act.get("action")}
    return out


def strip_text(text: str) -> str:
    """Deterministic: one JSON object per line, sorted keys, compact separators, ASCII escapes, as in the originals."""
    lines = []
    for line in text.splitlines():
        if not line.strip():
            continue
        lines.append(json.dumps(strip_row(json.loads(line)), sort_keys=True, separators=(",", ":")))
    return "".join(l + "\n" for l in lines)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest(root: Path) -> dict:
    return json.loads((root / MANIFEST_REL).read_text(encoding="utf-8"))


def file_form(root: Path, decider: str, manifest: dict | None = None) -> tuple[str, dict]:
    """Return ('original' or 'stripped', manifest entry) for one file. Raise if it matches neither hash."""
    manifest = manifest or load_manifest(root)
    rel = metrics_rel(decider)
    entry = manifest["files"][rel]
    got = sha256_file(root / rel)
    if got == entry["original_sha256"]:
        return "original", entry
    if got == entry["stripped_sha256"]:
        return "stripped", entry
    raise SystemExit(f"{rel}: sha256 {got} matches neither the original nor the stripped hash in {MANIFEST_REL}")


def write_manifest(root: Path) -> dict:
    files = {}
    for d in DECIDERS:
        rel = metrics_rel(d)
        text = (root / rel).read_text(encoding="utf-8")
        stripped = strip_text(text)
        rows = [json.loads(l) for l in text.splitlines() if l.strip()]
        files[rel] = {
            "original_sha256": sha256_text(text),
            "stripped_sha256": sha256_text(stripped),
            "rows": len(rows),
            "rows_with_reason": sum(1 for r in rows if isinstance(r.get("action"), dict) and "reason" in r["action"]),
        }
        if strip_text(stripped) != stripped:
            raise SystemExit(f"{rel}: stripping is not idempotent")
    manifest = {
        "schema": "addon_b_rule8_strip/1",
        "rule": RULE,
        "decision": "project owner, 2026-12-07, approval log q133, option A",
        "transform": "action object reduced to its action token; reason dropped; other fields kept; "
                     "json.dumps(sort_keys=True, separators=(',', ':')), one row per line",
        "script": "paper_rebuild/strip_addon_b_reasons.py",
        "files": files,
    }
    (root / MANIFEST_REL).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def apply(root: Path) -> list[str]:
    """Rewrite each Add-on B metrics file under root in its stripped form. Already stripped files are left alone."""
    present = [d for d in DECIDERS if (root / metrics_rel(d)).exists()]
    if not present:
        return []
    manifest = load_manifest(root)
    done = []
    for d in present:
        rel = metrics_rel(d)
        path = root / rel
        form, entry = file_form(root, d, manifest)
        if form == "stripped":
            continue
        new = strip_text(path.read_text(encoding="utf-8"))
        if sha256_text(new) != entry["stripped_sha256"]:
            raise SystemExit(f"{rel}: stripped sha256 differs from {MANIFEST_REL}")
        path.write_text(new, encoding="utf-8")
        done.append(rel)
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write-manifest", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--apply", type=Path, metavar="ROOT")
    ap.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    a = ap.parse_args(argv)
    root = a.repo_root.resolve()
    if a.write_manifest:
        m = write_manifest(root)
        for rel, e in m["files"].items():
            print(f"{rel}  original {e['original_sha256']}  stripped {e['stripped_sha256']}  "
                  f"rows {e['rows']}  with reason {e['rows_with_reason']}")
        return 0
    if a.check:
        manifest = load_manifest(root)
        for d in DECIDERS:
            form, _ = file_form(root, d, manifest)
            print(f"{metrics_rel(d)}  {form}")
        return 0
    done = apply(a.apply.resolve())
    print(f"stripped {len(done)} file(s): {', '.join(done) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
