"""Deviation D4 loader wrapper (2026-12-03), update to D2. Read-only on raw results.

Each Build 1 cell's metrics.jsonl re-records the decider's gate and floor rows (system "full"),
and Build 2 restarts re-wrote already completed view rows into cell metrics.jsonl files.
The frozen scorer's R path (scoring.separation) rejects duplicate row keys.
This wrapper drops only rows that are exact JSON duplicates of an earlier row when kind is
gate, floor, or view, refuses if any duplicated key carries differing content or any other
kind, then calls the frozen predictions.main unchanged.

Run from the v3 worktree:
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/run_v3_predictions_d4.py --out <path>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import memory_bench.scoring.predictions as P  # noqa: E402
from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402

ALLOWED_DUP_KINDS = ("gate", "floor", "view")
_frozen_loader = P.load_table_rows_from_tree


def dedup_rows(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Drop byte-identical duplicate rows for kind in (gate, floor, view).

    Refuses with SystemExit on any duplicate ROW_KEY_V2 key whose JSON body
    differs in any field, or on any duplicate outside gate, floor, and view.
    """
    row_list = list(rows)
    seen: dict[tuple, str] = {}
    out: list[dict[str, Any]] = []
    dropped = 0
    per_decider: dict[str, dict[str, int]] = {}
    for r in row_list:
        k = tuple(r.get(f) for f in ROW_KEY_V2)
        body = json.dumps(r, sort_keys=True)
        if k in seen:
            if seen[k] != body:
                raise SystemExit(f"refuse: duplicate key with differing content {k}")
            kind = r.get("kind")
            if kind not in ALLOWED_DUP_KINDS:
                raise SystemExit(f"refuse: duplicate outside gate/floor/view {k}")
            dropped += 1
            c = per_decider.setdefault(
                str(r.get("decider")), {"gate": 0, "floor": 0, "view": 0}
            )
            c[str(kind)] += 1
            continue
        seen[k] = body
        out.append(r)  # type: ignore[arg-type]
    counts = {
        "rows_in": len(row_list),
        "rows_out": len(out),
        "dropped_identical": dropped,
        "per_decider": per_decider,
    }
    return out, counts


def dedup_loader(root: Path):
    rows = _frozen_loader(root)
    out, counts = dedup_rows(rows)
    print(
        f"dedup: rows_in={counts['rows_in']} rows_out={counts['rows_out']} "
        f"dropped_identical={counts['dropped_identical']}",
        file=sys.stderr,
    )
    per_decider = counts["per_decider"]
    for d in sorted(per_decider):
        c = per_decider[d]
        print(
            f"dedup: {d} dropped gate={c['gate']} floor={c['floor']} view={c['view']}",
            file=sys.stderr,
        )
    return out


if __name__ == "__main__":
    P.load_table_rows_from_tree = dedup_loader
    raise SystemExit(P.main())
