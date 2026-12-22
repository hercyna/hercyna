"""`hercyna init NAME` and `hercyna check STORE`."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import time
import traceback
from importlib import resources
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .check import Rules, as_of, baseline_view, cut
from .contract import Record, StoreError, load_store, run_case
from .report import BAD_WHEN_HIGH, NOTE, ROWS, count, lost_hints, one_case, table
from .template import render

KINDS = ("H0", "H1", "H2", "H3", "HU2")
SCHEMA = "hercyna.check/1"


def _data(name: str) -> bytes:
    return resources.files("hercyna").joinpath("data", name).read_bytes()


def load_cases() -> tuple[list[dict[str, Any]], Rules, dict[str, str]]:
    packed, rules = _data("cases_v3.jsonl.gz"), _data("facts_v3.json")
    data = json.loads(rules)
    cases = [json.loads(line) for line in gzip.decompress(packed).decode("utf-8").splitlines()]
    return cases, Rules(data), {"cases_sha256": data["cases_sha256"], "rules_sha256": hashlib.sha256(rules).hexdigest()}


def _init(args: argparse.Namespace) -> int:
    stem = args.name[:-3] if args.name.endswith(".py") else args.name
    if not re.fullmatch(r"[a-z][a-z0-9_]*", stem):
        print(f"hercyna init: {args.name} is not a good file name. Use small letters, digits and _", file=sys.stderr)
        return 2
    path = Path(f"{stem}.py")
    if path.exists():
        print(f"hercyna init: {path} is already here. It was not changed", file=sys.stderr)
        return 2
    path.write_text(render(stem), encoding="utf-8")
    print(f"Wrote {path}. It works as it is.\nNext: hercyna check {path}")
    return 0


def _pick(cases: list[dict[str, Any]], args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.show:
        return [c for c in cases if c["id"] == args.show or c["id"].endswith(f"-{args.show}")]
    kinds = [k.strip().upper() for k in args.kind.split(",")] if args.kind else list(KINDS)
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        raise StoreError(f"unknown kind {', '.join(unknown)}. Use {', '.join(KINDS)}")
    left = {k: args.n if args.n is not None else len(cases) for k in kinds}
    out = []
    for c in cases:
        if left.get(c["kind"], 0) > 0:
            left[c["kind"]] -= 1
            out.append(c)
    return out


def _check(args: argparse.Namespace) -> int:
    if args.n is not None and args.n < 1:
        raise StoreError("--n needs a number above 0")
    before = _read_baseline(args.baseline) if args.baseline else None
    cases, rules, hashes = load_cases()
    chosen = _pick(cases, args)
    if not chosen:
        raise StoreError(f"no case ends in {args.show}")
    store, path, name = load_store(args.store)

    verdicts: dict[str, Any] = {}
    views: dict[str, str] = {}
    failed: dict[str, str] = {}
    first_error = ""
    started = time.perf_counter()
    for i, c in enumerate(chosen, 1):
        records = [Record(*r) for r in c["records"]]
        try:
            views[c["id"]] = run_case(store, records, c["query"], as_of(c["query"]))
        except Exception as exc:  # noqa: BLE001 - a failing case is counted, never dropped
            failed[c["id"]] = f"{type(exc).__name__}: {exc}"
            views[c["id"]] = ""
            first_error = first_error or traceback.format_exc(limit=-3)
        verdicts[c["id"]] = rules.check(c["id"], cut(views[c["id"]]))
        if sys.stderr.isatty() and not args.show:
            print(f"\r{i} of {len(chosen)} cases", end="" if i < len(chosen) else "\r" + " " * 30 + "\r", file=sys.stderr, flush=True)
    seconds = time.perf_counter() - started

    if args.show:
        c = chosen[0]
        whole = views[c["id"]]
        print(one_case(c, rules.cases[c["id"]]["facts"], verdicts[c["id"]], cut(whole), whole, failed.get(c["id"])))
        return 0
    if len(failed) == len(chosen):
        print(first_error, file=sys.stderr)
        raise StoreError("every case failed. The first error is above")

    kinds = {c["id"]: c["kind"] for c in chosen}
    counts = count(verdicts, kinds)
    bm25 = count({c["id"]: rules.check(c["id"], baseline_view([r[2] for r in c["records"]], c["query"], "bm25")) for c in chosen}, kinds)
    empty = count({c["id"]: rules.check(c["id"], "") for c in chosen}, kinds)

    print(f"hercyna {__version__}. {name} in {path}. {len(chosen)} cases in {seconds:.1f} s\n")
    print(table([("your store", counts), ("BM25", bm25), ("Empty", empty)]))
    print()
    if failed:
        ids = ", ".join(c[-4:] for c in list(failed)[:4])
        print(f"Failed: {len(failed)} of {len(chosen)} cases. They count as empty views. First: {ids}")
        print(f"  {next(iter(failed.values()))}\n")
    hints = lost_hints(counts, args.store)
    if hints:
        print(hints + "\n")
    print("30 more cases have no deciding fact, because the request leaves out a detail. They are not counted here.")
    print(NOTE)

    result = {"schema": SCHEMA, "hercyna": __version__, "store": name,
              "store_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), **hashes,
              "cases": sorted(c["id"] for c in chosen), "failed": sorted(failed),
              "counts": {k: {f: v[f] for f in ("kept", "likely", "of")} for k, v in counts.items()},
              "states": {cid: {"facts": [f["state"] for f in v["facts"]], "merged": v["merged"]} for cid, v in verdicts.items()}}
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"\nWrote {args.json}. It holds counts, states and hashes. It holds no record text.")
    return _compare(before, result, args.baseline) if before else 0


def _read_baseline(file: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StoreError(f"cannot read the baseline {file}: {type(exc).__name__}") from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise StoreError(f"{file} was not written by hercyna check --json")
    return data


def _compare(before: dict[str, Any], now: dict[str, Any], file: str) -> int:
    for key in ("cases_sha256", "rules_sha256", "cases"):
        if before.get(key) != now[key]:
            raise StoreError(f"{file} used other {'cases' if key.startswith('cases') else 'rules'}. Write a new baseline with --json")
    labels = {r[0]: r[1].strip() for r in ROWS}
    worse = []
    for key, c in now["counts"].items():
        old, new = (x["kept"] + x["likely"] for x in (before["counts"][key], c))
        if (new > old) if key in BAD_WHEN_HIGH else (new < old):
            worse.append(f"  {labels[key]}: {old} before, {new} now")
    if worse:
        print(f"\nWorse than {file}\n" + "\n".join(worse))
        return 1
    print(f"\nNo count is worse than {file}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hercyna", description="See which deciding facts reach the agent from your memory store. No key, no network, no model.")
    p.add_argument("--version", action="version", version=f"hercyna {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    i = sub.add_parser("init", help="write a working store file to start from")
    i.add_argument("name", help="for example my_store")
    i.set_defaults(func=_init)
    c = sub.add_parser("check", help="run a store on the Study 3 cases and count the facts it keeps")
    c.add_argument("store", help="my_store.py. Write my_store.py:MyStore when the file has more than one store")
    c.add_argument("--show", metavar="CASE", help="print one case: the request, the deciding records and your view")
    c.add_argument("--kind", help="only these kinds, for example H2,HU2. H0 ordinary, H1 changed preference, H2 expired approval, H3 prohibition, HU2 conflicting rules")
    c.add_argument("--n", type=int, help="only the first N cases of each kind, for a store that calls a model")
    c.add_argument("--json", metavar="FILE", help="write counts, states and hashes")
    c.add_argument("--baseline", metavar="FILE", help="compare with an earlier --json file. Exit 1 when a count is worse")
    c.set_defaults(func=_check)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except StoreError as exc:
        print(f"hercyna {args.command}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
