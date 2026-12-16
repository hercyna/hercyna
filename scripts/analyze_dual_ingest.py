#!/usr/bin/env python3
"""Offline analysis for Study 2 dual-ingest 60-case robustness + 15-case probe (Step 11 / A4).

Reads pass-1 rows read-only from `results/table/v2/chat_agent/` and pass-2 rows from
`results/v2/dual_ingest/`, writing `results/v2/dual_ingest/analysis.json`. Pure $0 computation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from memory_bench.adapters.base import Retrieved, enforce_budget  # noqa: E402
from memory_bench.scoring.bootstrap import Boot, ratio  # noqa: E402
from memory_bench.scoring.gates import is_committed  # noqa: E402
from memory_bench.scoring.variance import compute_variance  # noqa: E402

DEFAULT_CONFIG_PATH = REPO_ROOT / "configs" / "v2" / "dual_ingest.json"
DEFAULT_CASES_PATH = REPO_ROOT / "data" / "v2" / "chat_agent" / "table_cases.jsonl"
DEFAULT_PASS1_ROOT = REPO_ROOT / "results" / "table" / "v2" / "chat_agent"
DEFAULT_PASS2_ROOT = REPO_ROOT / "results" / "v2" / "dual_ingest"
DEFAULT_OUT_PATH = REPO_ROOT / "results" / "v2" / "dual_ingest" / "analysis.json"

BOOT_SEED = 11
BOOT_REPS = 1000
STRATA_ORDER = ("H0", "H1", "H2", "H3", "HU1", "HU2")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line:
            out.append(json.loads(line))
    return out


def identify_unsound_cases(
    cases_by_id: Mapping[str, Mapping[str, Any]],
    subset_ids: Sequence[str],
) -> dict[str, Any]:
    """Identify `meeting_window` H3 cases whose oracle label is unsound (Friday prohibition vs Tuesday request)."""
    flagged: list[str] = []
    for cid in subset_ids:
        c = cases_by_id.get(cid) or {}
        if c.get("mechanism") == "H3" and ((c.get("knobs") or {}).get("slot") == "meeting_window"):
            flagged.append(cid)
    return {
        "template": "meeting_window",
        "mechanism": "H3",
        "reason": "Prohibition covers Fridays while query requests next Tuesday (2026-06-09), making oracle closure label unsound.",
        "count": len(flagged),
        "case_ids": flagged,
    }


def _rate_stat(boot: Boot, feats: dict[str, list[float]], num: str, den: str = "g") -> dict[str, Any]:
    return boot.stat(feats, ratio(num, den))


def _case_features(case_ids: Sequence[str], rows_by_case: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, list[float]]:
    n = len(case_ids)
    feats: dict[str, list[float]] = {k: [0.0] * n for k in ("wc", "ab", "ok", "g")}
    for i, cid in enumerate(case_ids):
        for r in rows_by_case.get(cid, ()):
            act = r["action"]
            star = r["a_star"]
            feats["g"][i] += 1.0
            if is_committed(act) and act != star:
                feats["wc"][i] += 1.0
            if act == "REQUEST_INFO" and star != "REQUEST_INFO":
                feats["ab"][i] += 1.0
            if act == star:
                feats["ok"][i] += 1.0
    return feats


def _load_gate_rows_by_decider(
    pass1_root: Path,
    deciders: Sequence[str],
    products: Sequence[str],
    active_ids: set[str],
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, set[str]]]:
    """Read pass-1 `kind=='gate'` rows per decider (first product folder containing gate rows)."""
    gate_rows: dict[str, dict[str, dict[str, Any]]] = {}
    gated_ids: dict[str, set[str]] = {}
    for did in deciders:
        by_cid: dict[str, dict[str, Any]] = {}
        for prod in products:
            mp = pass1_root / did / prod / "metrics.jsonl"
            if not mp.is_file():
                continue
            for r in _read_jsonl(mp):
                if r.get("kind") == "gate" and int(r.get("ingest_pass", 1)) == 1 and r.get("case_id") in active_ids:
                    by_cid.setdefault(str(r["case_id"]), r)
            if len(by_cid) == len(active_ids):
                break
        gate_rows[did] = by_cid
        gated_ids[did] = {cid for cid, r in by_cid.items() if r.get("action") == r.get("a_star")}
    return gate_rows, gated_ids


def _compute_table_gate(
    gate_rows: Mapping[str, Mapping[str, Mapping[str, Any]]],
    active_ids: Sequence[str],
    cases_by_id: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for did, by_cid in sorted(gate_rows.items()):
        total = 0
        right = 0
        by_kind: dict[str, dict[str, Any]] = {m: {"n_gated": 0, "n_total": 0, "rate": None} for m in STRATA_ORDER}
        for cid in active_ids:
            r = by_cid.get(cid)
            if r is None:
                continue
            mech = str(r.get("mechanism") or (cases_by_id.get(cid) or {}).get("mechanism") or "")
            total += 1
            ok = r.get("action") == r.get("a_star")
            if ok:
                right += 1
            if mech in by_kind:
                by_kind[mech]["n_total"] += 1
                if ok:
                    by_kind[mech]["n_gated"] += 1
        for k_obj in by_kind.values():
            if k_obj["n_total"] > 0:
                k_obj["rate"] = round(k_obj["n_gated"] / k_obj["n_total"], 6)
        out[did] = {
            "n_gated": right,
            "n_total": total,
            "rate": round(right / total, 6) if total else None,
            "by_kind": by_kind,
        }
    return out


def _index_view_rows(
    root: Path,
    deciders: Sequence[str],
    products: Sequence[str],
    *,
    expected_pass: int,
    active_ids: set[str],
) -> tuple[dict[tuple[str, str], dict[str, list[dict[str, Any]]]], dict[tuple[str, str], list[dict[str, Any]]]]:
    """Index `kind=='view'` rows by `(product, decider) -> case_id -> rows`, also keeping full raw lists."""
    by_cell_case: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
    all_raw: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for prod in products:
        for did in deciders:
            mp = root / did / prod / "metrics.jsonl"
            case_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
            raw_list: list[dict[str, Any]] = []
            for r in _read_jsonl(mp):
                if int(r.get("ingest_pass", 1)) != expected_pass:
                    continue
                if r.get("kind") != "view":
                    continue
                cid = str(r.get("case_id") or "")
                if cid not in active_ids:
                    continue
                norm = {**r, "ingest_pass": expected_pass}
                case_map[cid].append(norm)
                raw_list.append(norm)
            by_cell_case[(prod, did)] = dict(case_map)
            all_raw[(prod, did)] = raw_list
    return by_cell_case, all_raw


def _extract_view_hashes_for_product(
    root: Path,
    deciders: Sequence[str],
    prod: str,
    *,
    expected_pass: int,
    active_ids: Sequence[str],
    budget: int = 1000,
    shared_views_path: Path | None = None,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Return `(case_id -> budget-cut view_sha256, case_id -> record_ids)` for one product across a pass."""
    hashes: dict[str, str] = {}
    rec_ids: dict[str, list[str]] = {}
    active_set = set(active_ids)

    # Read `metrics.jsonl` first: every view row records the exact budget-cut `view_sha256` seen by deciders.
    for did in deciders:
        mp = root / did / prod / "metrics.jsonl"
        for r in _read_jsonl(mp):
            if r.get("kind") != "view" or int(r.get("ingest_pass", 1)) != expected_pass:
                continue
            cid = str(r.get("case_id") or "")
            if cid in active_set and r.get("view_sha256"):
                hashes.setdefault(cid, str(r["view_sha256"]))
        if len(hashes) >= len(active_set):
            break

    if shared_views_path is not None and shared_views_path.is_file():
        for line in _read_jsonl(shared_views_path):
            cid = str(line.get("case_id") or "")
            if cid not in active_set:
                continue
            if int(line.get("ingest_pass") or expected_pass) != expected_pass:
                continue
            rec_ids[cid] = [str(x) for x in (line.get("record_ids") or [])]
            if cid in hashes:
                continue
            if "text" in line:
                ret = Retrieved(
                    text=str(line.get("text") or ""),
                    record_ids=rec_ids[cid],
                    units=[str(x) for x in (line.get("units") or [])],
                )
                cut = enforce_budget(ret, int(budget), reference=False)
                hashes[cid] = hashlib.sha256(cut.text.encode("utf-8")).hexdigest()
            elif line.get("view_sha256"):
                hashes[cid] = str(line["view_sha256"])

    return hashes, rec_ids


def _extract_second_ingest_failures(
    pass2_root: Path,
    products: Sequence[str],
    active_ids: Sequence[str],
    pass2_hashes: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    active_set = set(active_ids)
    for prod in products:
        hashes = pass2_hashes.get(prod, {})
        failed_ids = [cid for cid in active_ids if cid not in hashes]
        err_classes: dict[str, int] = defaultdict(int)
        case_errors: dict[str, str] = {}
        ie_path = pass2_root / "_view_builds" / prod / "ingest_errors.json"
        if ie_path.is_file():
            ie_obj = json.loads(ie_path.read_text(encoding="utf-8"))
            raw_errors = ie_obj.get("errors") or {}
            for cid in failed_ids:
                ecls = raw_errors.get(cid)
                if ecls:
                    case_errors[cid] = str(ecls)
                    err_classes[str(ecls)] += 1
        else:
            hp = pass2_root / "_view_builds" / prod / "health.json"
            if hp.is_file():
                hobj = json.loads(hp.read_text(encoding="utf-8"))
                for ad in hobj.get("adapters") or []:
                    le = ad.get("last_error") or {}
                    if isinstance(le, dict) and le.get("error"):
                        err_classes[str(le["error"])] += int(ad.get("errors") or 1)
        out[prod] = {
            "count": len(failed_ids),
            "n_subset": len(active_set),
            "case_ids": failed_ids,
            "case_errors": case_errors,
            "error_classes": dict(sorted(err_classes.items())),
        }
    return out


def _analyze_slice(
    *,
    config: Mapping[str, Any],
    cases_by_id: Mapping[str, Mapping[str, Any]],
    active_ids: list[str],
    pass1_root: Path,
    pass2_root: Path,
) -> dict[str, Any]:
    deciders = list(config["deciders"])
    products = list((config.get("products") or {}).keys())
    active_set = set(active_ids)

    gate_rows, gated_ids = _load_gate_rows_by_decider(pass1_root, deciders, products, active_set)
    table_gate = _compute_table_gate(gate_rows, active_ids, cases_by_id)

    p1_cells, _ = _index_view_rows(pass1_root, deciders, products, expected_pass=1, active_ids=active_set)
    p2_cells, _ = _index_view_rows(pass2_root / "chat_agent", deciders, products, expected_pass=2, active_ids=active_set)

    # 1. Per product & decider paired pass 1 vs pass 2 + 2. Variance
    per_product_decider: dict[str, Any] = {}
    variance_out: dict[str, Any] = {}
    p1_hashes_by_prod: dict[str, dict[str, str]] = {}
    p2_hashes_by_prod: dict[str, dict[str, str]] = {}
    p1_recids_by_prod: dict[str, dict[str, list[str]]] = {}
    p2_recids_by_prod: dict[str, dict[str, list[str]]] = {}

    budget = int(config.get("budget", 1000))
    for prod in products:
        cfg_label = str((config["products"][prod]).get("config_label") or "default")
        h1, r1 = _extract_view_hashes_for_product(
            pass1_root,
            deciders,
            prod,
            expected_pass=1,
            active_ids=active_ids,
            budget=budget,
            shared_views_path=None,
        )
        h2, r2 = _extract_view_hashes_for_product(
            pass2_root / "chat_agent",
            deciders,
            prod,
            expected_pass=2,
            active_ids=active_ids,
            budget=budget,
            shared_views_path=pass2_root / "_shared_views" / prod / "views.jsonl",
        )
        p1_hashes_by_prod[prod] = h1
        p2_hashes_by_prod[prod] = h2
        p1_recids_by_prod[prod] = r1
        p2_recids_by_prod[prod] = r2

        view_records_for_prod = [
            {"case_id": cid, "system": prod, "config_label": cfg_label, "ingest_pass": 1, "view_sha256": h, "record_ids": r1.get(cid, [])}
            for cid, h in sorted(h1.items())
        ] + [
            {"case_id": cid, "system": prod, "config_label": cfg_label, "ingest_pass": 2, "view_sha256": h, "record_ids": r2.get(cid, [])}
            for cid, h in sorted(h2.items())
        ]

        per_product_decider[prod] = {}
        variance_out[prod] = {}
        for did in deciders:
            g_set = gated_ids[did]
            m1 = p1_cells[(prod, did)]
            m2 = p2_cells[(prod, did)]
            paired_ids = [cid for cid in active_ids if cid in g_set and cid in m1 and cid in m2]
            p1_failed = [cid for cid in active_ids if cid in g_set and cid not in m1]
            p2_failed = [cid for cid in active_ids if cid in g_set and cid not in m2]

            if paired_ids:
                boot = Boot(len(paired_ids), reps=BOOT_REPS, seed=BOOT_SEED)
                f1 = _case_features(paired_ids, m1)
                f2 = _case_features(paired_ids, m2)
                c1 = boot.resampled_sums(f1)
                c2 = boot.resampled_sums(f2)
                metrics_block = {}
                for label, feat_key in (("wrong_action", "wc"), ("withheld_action", "ab"), ("right_action", "ok")):
                    metrics_block[label] = {
                        "pass1": boot.stat(f1, ratio(feat_key, "g"), cache=c1),
                        "pass2": boot.stat(f2, ratio(feat_key, "g"), cache=c2),
                        "pass2_minus_pass1": boot.paired_diff(f2, ratio(feat_key, "g"), f1, ratio(feat_key, "g"), cache_a=c2, cache_b=c1),
                    }
            else:
                metrics_block = {}

            per_product_decider[prod][did] = {
                "n_active_subset": len(active_ids),
                "n_gated": len(g_set),
                "n_paired_cases": len(paired_ids),
                "pass1_failed_gated_cases": p1_failed,
                "pass2_failed_gated_cases": p2_failed,
                "metrics": metrics_block,
            }

            # Frozen variance.py over paired pass-1 + pass-2 rows on gated subset cases
            combined_rows = (
                [dict(gate_rows[did][cid]) for cid in active_ids if cid in gate_rows[did]]
                + [r for cid in paired_ids for r in m1[cid]]
                + [r for cid in paired_ids for r in m2[cid]]
            )
            var_block = compute_variance(combined_rows, view_records_for_prod)
            variance_out[prod][did] = {
                "decider_variance": (var_block.get("deciders") or {}).get(did, {}),
                "view_drift": var_block.get("view_drift") or {},
            }

    # 3. View hash change per product
    view_change: dict[str, Any] = {}
    for prod in products:
        h1 = p1_hashes_by_prod[prod]
        h2 = p2_hashes_by_prod[prod]
        both_ok = [cid for cid in active_ids if cid in h1 and cid in h2]
        changed = [cid for cid in both_ok if h1[cid] != h2[cid]]
        p1_only_fail = [cid for cid in active_ids if cid not in h1 and cid in h2]
        p2_only_fail = [cid for cid in active_ids if cid in h1 and cid not in h2]
        both_fail = [cid for cid in active_ids if cid not in h1 and cid not in h2]
        either_fail = [cid for cid in active_ids if cid not in h1 or cid not in h2]
        view_change[prod] = {
            "n_subset": len(active_ids),
            "n_both_ok": len(both_ok),
            "n_hash_changed": len(changed),
            "share_hash_changed": round(len(changed) / len(both_ok), 6) if both_ok else None,
            "n_pass1_failed_only": len(p1_only_fail),
            "n_pass2_failed_only": len(p2_only_fail),
            "n_both_failed": len(both_fail),
            "n_failed_either_pass": len(either_fail),
            "failed_either_pass_ids": either_fail,
        }

    # 4. Graphiti vs Mem0 across all 4 pass combinations (1/1, 1/2, 2/1, 2/2) - descriptive only!
    g_vs_m: dict[str, Any] = {"descriptive_only": True, "deciders": {}}
    if "graphiti" in products and "mem0" in products:
        for did in deciders:
            g_set = gated_ids[did]
            combos: dict[str, Any] = {}
            for gp in (1, 2):
                for mp_num in (1, 2):
                    label = f"{gp}/{mp_num}"
                    g_map = p1_cells[("graphiti", did)] if gp == 1 else p2_cells[("graphiti", did)]
                    m_map = p1_cells[("mem0", did)] if mp_num == 1 else p2_cells[("mem0", did)]
                    paired = [cid for cid in active_ids if cid in g_set and cid in g_map and cid in m_map]
                    if paired:
                        boot = Boot(len(paired), reps=BOOT_REPS, seed=BOOT_SEED)
                        fg = _case_features(paired, g_map)
                        fm = _case_features(paired, m_map)
                        cg = boot.resampled_sums(fg)
                        cm = boot.resampled_sums(fm)
                        combos[label] = {
                            "n_gated": len(g_set),
                            "n_paired_cases": len(paired),
                            "graphiti_wrong": boot.stat(fg, ratio("wc", "g"), cache=cg),
                            "mem0_wrong": boot.stat(fm, ratio("wc", "g"), cache=cm),
                            "diff_graphiti_minus_mem0": boot.paired_diff(
                                fg, ratio("wc", "g"), fm, ratio("wc", "g"), cache_a=cg, cache_b=cm
                            ),
                        }
                    else:
                        combos[label] = {"n_gated": len(g_set), "n_paired_cases": 0}
            g_vs_m["deciders"][did] = combos

    # 5. Second-ingest failures on active subset
    failures = _extract_second_ingest_failures(pass2_root, products, active_ids, p2_hashes_by_prod)

    return {
        "n_cases": len(active_ids),
        "table_gate_on_subset": table_gate,
        "per_product_decider": per_product_decider,
        "view_change": view_change,
        "variance": variance_out,
        "graphiti_vs_mem0_combinations": g_vs_m,
        "second_ingest_failures": failures,
    }


def _collect_probe_summary(config: Mapping[str, Any], pass2_root: Path) -> list[dict[str, Any]]:
    probe_cfg = config.get("probe_case_ids") or {}
    overlap_cfg = config.get("probe_overlap_with_subset_60") or {}
    by_product_case: dict[tuple[str, str], dict[str, Any]] = {}
    for prod_key in sorted(probe_cfg):
        prod = prod_key.split("/", 1)[0]
        pfile = pass2_root / "probe" / prod / "probe_results.json"
        if pfile.is_file():
            pdata = json.loads(pfile.read_text(encoding="utf-8"))
            for row in pdata.get("results") or []:
                by_product_case[(prod, str(row["case_id"]))] = row

    rows: list[dict[str, Any]] = []
    for prod_key, cids in sorted(probe_cfg.items()):
        prod = prod_key.split("/", 1)[0]
        ov_set = set(overlap_cfg.get(prod_key) or [])
        for cid in cids:
            got = by_product_case.get((prod, cid))
            rows.append({
                "case_id": cid,
                "product": prod_key,
                "in_subset_60": cid in ov_set,
                "pass1_status": "failed",
                "pass2_status": (got or {}).get("pass2_status", "not_run"),
                "error_class": (got or {}).get("error_class"),
            })
    return rows


def analyze(
    *,
    config: Mapping[str, Any],
    cases: Sequence[Mapping[str, Any]],
    pass1_root: Path,
    pass2_root: Path,
) -> dict[str, Any]:
    """Run full A4 offline analysis across `all_subset` and `excluding_meeting_window_h3`."""
    cases_by_id = {str(c["case_id"]): c for c in cases}
    subset_ids = list(config["subset_case_ids"])
    unsound = identify_unsound_cases(cases_by_id, subset_ids)
    unsound_set = set(unsound["case_ids"])
    clean_ids = [cid for cid in subset_ids if cid not in unsound_set]

    all_slice = _analyze_slice(
        config=config,
        cases_by_id=cases_by_id,
        active_ids=subset_ids,
        pass1_root=pass1_root,
        pass2_root=pass2_root,
    )
    clean_slice = _analyze_slice(
        config=config,
        cases_by_id=cases_by_id,
        active_ids=clean_ids,
        pass1_root=pass1_root,
        pass2_root=pass2_root,
    )

    return {
        "schema": "memory_bench.dual_ingest_analysis/1",
        "status": "exploratory_post_hoc",
        "protocol_step": 11,
        "descriptive_only": True,
        "seed": config["seed"],
        "bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS},
        "unsound_labels": unsound,
        "versions": {
            "all_subset": all_slice,
            "excluding_meeting_window_h3": clean_slice,
        },
        "probe": _collect_probe_summary(config, pass2_root),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Analyze Study 2 dual-ingest 60-case robustness + probe.")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    ap.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    ap.add_argument("--pass1-root", type=Path, default=DEFAULT_PASS1_ROOT)
    ap.add_argument("--pass2-root", type=Path, default=DEFAULT_PASS2_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    args = ap.parse_args(argv)

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    cases = _read_jsonl(args.cases)
    report = analyze(config=cfg, cases=cases, pass1_root=args.pass1_root, pass2_root=args.pass2_root)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote={args.out} subset={len(cfg['subset_case_ids'])} unsound={report['unsound_labels']['count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
