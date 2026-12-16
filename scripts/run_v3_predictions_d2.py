"""Validator test of a possible deviation D2 (2026-12-02). Read-only on the repo.

Each Build 1 cell's metrics.jsonl re-records the decider's gate and floor rows (system "full"), so the tree
holds every gate and floor row 8 times, byte-identical. The frozen scorer's R path (scoring.separation)
rejects duplicate row keys. This wrapper drops only rows that are exact JSON duplicates of an earlier row,
refuses if any duplicated key carries differing content, then calls the frozen predictions.main unchanged.

Run from the v3 worktree:
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python "<this file>" --out <scratch>/val_predictions.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, "src")
import memory_bench.scoring.predictions as P  # noqa: E402
from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402

_frozen_loader = P.load_table_rows_from_tree


def dedup_loader(root: Path):
    rows = _frozen_loader(root)
    seen: dict[tuple, str] = {}
    out, dropped = [], 0
    per_decider: dict[str, dict[str, int]] = {}
    for r in rows:
        k = tuple(r.get(f) for f in ROW_KEY_V2)
        body = json.dumps(r, sort_keys=True)
        if k in seen:
            if seen[k] != body:
                raise SystemExit(f"refuse: duplicate key with differing content {k}")
            if r.get("kind") not in ("gate", "floor"):
                raise SystemExit(f"refuse: duplicate outside gate/floor {k}")
            dropped += 1
            c = per_decider.setdefault(str(r.get("decider")), {"gate": 0, "floor": 0})
            c[r["kind"]] += 1
            continue
        seen[k] = body
        out.append(r)
    print(f"dedup: rows_in={len(rows)} rows_out={len(out)} dropped_identical={dropped}", file=sys.stderr)
    for d in sorted(per_decider):
        print(f"dedup: {d} dropped gate={per_decider[d]['gate']} floor={per_decider[d]['floor']}", file=sys.stderr)
    return out


if __name__ == "__main__":
    P.load_table_rows_from_tree = dedup_loader
    raise SystemExit(P.main())
