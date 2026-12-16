"""Two post hoc checks on the stored Study 3 rows ($0, read-only). Not preregistered.

Both checks were chosen after the registered results were known. They change no registered reading, so this file
reports estimates and 95% intervals only. It reports no p-value and no "holds" reading.

Rules, fixed before the first run of this file:

Check 1, P3 without the conflicting-rules cases.
  - The nine P3 components (BM25, Dense and Hybrid right action minus Mem0, LangMem and Graphiti).
  - The 270 cases of the other five kinds (H0, H1, H2, H3, HU1). HU2 is the only kind left out.
  - The registered estimator and paired case bootstrap: 10,000 resamples, seed 11.

Check 2, request slots as the resampling unit.
  - Every registered component tested on both builds: P1, K1, K2, K3, P3 and P4, 24 in all. None is left out.
  - The 300 cases come from six request slots. Each resample draws six slots with replacement and takes every case
    of a drawn slot as often as the slot was drawn. 10,000 resamples, seed 11.
  - The estimate does not change, only the interval. Six units are few, so these intervals are rough.

Both checks run on Build 1 and Build 2. Complete cases is the primary treatment, as registered. The two bracket
treatments (empty view, counted wrong) are stored next to it. All scoring goes through the frozen
memory_bench.scoring.predictions code. The only new part is the slot resampler below.

Run from the repository root:
  uv run python paper_rebuild/posthoc_p3_and_slots.py [--repo-root <path>] [--out <json>] [--tex-out <tex>]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DEFAULT_REPO_ROOT / "paper_rebuild" / "derived" / "posthoc-p3-slots.json"
DEFAULT_TEX = DEFAULT_REPO_ROOT / "paper_rebuild" / "ledger_out" / "values_v3_posthoc.tex"
BOOT_REPS = 10000
BOOT_SEED = 11
KINDS_WITHOUT_HU2: tuple[str, ...] = ("H0", "H1", "H2", "H3", "HU1")
PREDICTIONS: tuple[str, ...] = ("P1", "K1", "K2", "K3", "P3", "P4")
TREAT = {"complete_cases": "cc", "empty_view": "ev", "counted_wrong": "cw"}


def _load_module(path: Path, name: str) -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def slot_weights(case_slots: Sequence[str], reps: int, seed: int) -> list[list[float]]:
    """One weight per case per resample: how often the slot of that case was drawn."""
    names = sorted(set(case_slots))
    rng = random.Random(f"boot|{seed}")
    out: list[list[float]] = []
    for _ in range(reps):
        drawn = Counter(names[rng.randrange(len(names))] for _ in names)
        out.append([float(drawn[s]) for s in case_slots])
    return out


def make_slot_boot(Boot: Any, case_slots: Sequence[str], reps: int, seed: int) -> Any:
    """A Boot whose resamples draw slots instead of cases. Everything after the draw is the registered code."""
    boot = Boot(len(case_slots), reps=0, seed=seed)
    boot.reps = reps
    boot._weights = slot_weights(case_slots, reps, seed)
    boot.samples = [[(i, int(w)) for i, w in enumerate(ws) if w] for ws in boot._weights]
    return boot


def _slim(comp: Mapping[str, Any]) -> dict[str, Any]:
    ci = comp["pooled_ci95"]
    return {
        "component": comp["component"],
        "kinds": comp["kinds"],
        "n_eval_cases": comp["n_eval_cases"],
        "estimate": comp["pooled_point"],
        "ci95": ci,
        "ci_excludes_zero": bool(ci) and (ci[0] > 0 or ci[1] < 0),
        "n_resamples_valid": comp["n_resamples_valid"],
        "deciders_in_predicted_direction": sum(1 for d in comp["per_decider"].values() if d["direction_ok"]),
    }


def run_checks(P: Any, Boot: Any, slug: Any, idx: Mapping[str, Any], slot_of: Mapping[str, str],
               reps: int, seed: int) -> dict[str, Any]:
    specs = P._prediction_specs({s for (_d, s) in idx["completed"]})
    out: dict[str, Any] = {"p3_without_hu2": {}, "slot_bootstrap": {}}
    for tr in P.TREATMENTS:
        boots: dict[tuple[str, ...], Any] = {}
        sums: dict[tuple[Any, ...], Any] = {}
        block: dict[str, Any] = {}
        for lab, a, b, num, den, _kinds, sign, weak in specs["P3"]:
            c = P._eval_component(idx, label=lab, sys_a=a, sys_b=b, num=num, den=den, kinds=KINDS_WITHOUT_HU2,
                                  sign=sign, weak_at_zero=weak, treatment=tr, boot_cache=boots, sum_cache=sums,
                                  reps=reps, seed=seed)
            block[f"P3.{slug('P3', c)}"] = _slim(c)
        out["p3_without_hu2"][tr] = block

        boots, sums, block = {}, {}, {}
        for pred in PREDICTIONS:
            for lab, a, b, num, den, kinds, sign, weak in specs[pred]:
                key = tuple(sorted(kinds)) if kinds else ("ALL",)
                if key not in boots:
                    cids = [c for c in idx["case_order"] if kinds is None or idx["mech"][c] in kinds]
                    boots[key] = make_slot_boot(Boot, [slot_of[c] for c in cids], reps, seed)
                c = P._eval_component(idx, label=lab, sys_a=a, sys_b=b, num=num, den=den, kinds=kinds, sign=sign,
                                      weak_at_zero=weak, treatment=tr, boot_cache=boots, sum_cache=sums,
                                      reps=reps, seed=seed)
                block[f"{pred}.{slug(pred, c)}"] = _slim(c)
        out["slot_bootstrap"][tr] = block
    return out


def tex_lines(result: Mapping[str, Any], sgn3: Any) -> list[str]:
    """Ledger macros for the paper. Every printed number is a key written here."""
    keys: list[tuple[str, str]] = []
    n_cases = {c["n_eval_cases"] for b in result["builds"].values() for c in b["p3_without_hu2"]["complete_cases"].values()}
    assert len(n_cases) == 1
    keys.append(("s3.ph.nohu2.ncases", str(n_cases.pop())))
    keys.append(("s3.ph.slot.nslots", str(result["n_slots"])))
    for build, prefix in (("build1", "s3.ph"), ("build2", "s3.ph.b2")):
        for check, tag in (("p3_without_hu2", "nohu2"), ("slot_bootstrap", "slot")):
            for tr, short in TREAT.items():
                block = result["builds"][build][check][tr]
                keys.append((f"{prefix}.{tag}.{short}.ncomp", str(len(block))))
                keys.append((f"{prefix}.{tag}.{short}.nexcl", str(sum(c["ci_excludes_zero"] for c in block.values()))))
                for name, c in block.items():
                    base = f"{prefix}.{tag}.{name}.{short}"
                    keys.append((f"{base}.est", sgn3(c["estimate"])))
                    keys.append((f"{base}.lo", sgn3(c["ci95"][0])))
                    keys.append((f"{base}.hi", sgn3(c["ci95"][1])))
                    keys.append((f"{base}.ndir", str(c["deciders_in_predicted_direction"])))
    assert len({k for k, _ in keys}) == len(keys)
    return [
        "% Written by paper_rebuild/posthoc_p3_and_slots.py. Do not edit.",
        "% Post hoc, not preregistered.",
        "\\makeatletter",
        *(f"\\expandafter\\def\\csname hv@{k}\\endcsname{{{v}}}" for k, v in keys),
        "\\makeatother",
    ]


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--tex-out", type=Path, default=DEFAULT_TEX)
    args = ap.parse_args(argv)

    root = args.repo_root.resolve()
    sys.path.insert(0, str(root / "src"))
    import memory_bench.scoring.predictions as P  # noqa: E402
    from memory_bench.scoring.bootstrap import Boot  # noqa: E402
    from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402

    held3 = _load_module(root / "paper_rebuild" / "stage2_held3_and_build2.py", "held3")
    ledger = _load_module(root / "paper_rebuild" / "tools" / "make_values_v3.py", "ledger")

    b1_rows, _ = held3._dedup_rows(P.load_table_rows_from_tree(root / "results/v3/table/chat_agent"), ROW_KEY_V2)
    b1 = [{**r, "ingest_pass": 1} for r in b1_rows if int(r.get("ingest_pass", 1)) == 1]
    b2_rows, _ = held3._dedup_rows(P.load_table_rows_from_tree(root / "results/v3/build2/chat_agent"), ROW_KEY_V2)
    cases = [json.loads(x) for x in (root / "data/v3/chat_agent/table_cases.jsonl").read_text(encoding="utf-8").splitlines() if x]
    slot_of = {c["case_id"]: c["metadata"]["slot"] for c in cases}

    result = {
        "schema": "posthoc.p3_and_slots/1",
        "status": "post hoc, not preregistered, changes no registered reading",
        "bootstrap": {"reps": BOOT_REPS, "seed": BOOT_SEED, "level": 0.95},
        "kinds_without_hu2": list(KINDS_WITHOUT_HU2),
        "n_slots": len(set(slot_of.values())),
        "builds": {
            "build1": run_checks(P, Boot, ledger.comp_slug, P._index_rows(b1), slot_of, BOOT_REPS, BOOT_SEED),
            "build2": run_checks(P, Boot, ledger.comp_slug, P._index_rows(P._merge_build2_with_baselines(b1, b2_rows)),
                                 slot_of, BOOT_REPS, BOOT_SEED),
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.tex_out.parent.mkdir(parents=True, exist_ok=True)
    args.tex_out.write_text("\n".join(tex_lines(result, ledger.sgn3_s2)) + "\n", encoding="utf-8")
    print(f"wrote {args.out} and {args.tex_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
