#!/usr/bin/env python3
"""Narrowed protocol v3 freeze check, for the public release.

The release leaves out scripts/v3_power.py. That frozen file holds a workstation path and cannot be edited without
changing its frozen hash. A plain `bench freeze --check --protocol protocol/v3.json` therefore reports it missing.
This check runs the same freeze code and forgives exactly one thing: a listed file that is absent. A present but
altered copy still fails. Every other frozen v3 file, every step_sha256 and protocol_sha256 are checked as usual.
(Narrowing accepted by the project owner, 2026-12-07 3:41 PM PT.)

Run from the repository root: uv run python scripts/check_v3_freeze.py
Exit 0 when all match, 4 otherwise.
"""
from __future__ import annotations

import sys

from memory_bench.engine.freeze import check_protocol

V3_EXPORT_OMITTED = ("scripts/v3_power.py",)


def narrowed_mismatches(protocol: str = "protocol/v3.json") -> list:
    omit = set(V3_EXPORT_OMITTED)
    return [m for m in check_protocol(protocol) if not (m.path in omit and m.actual == "missing")]


def main() -> int:
    bad = narrowed_mismatches()
    for m in bad:
        print(m.line())
    print(f"{len(bad)} mismatch(es) against protocol/v3.json, omitted by design: {sorted(V3_EXPORT_OMITTED)}")
    return 4 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
