"""Study 3 (protocol v3) registered predictions, Holm tests, failed-ingest treatments,
build-2 replication, R secondary check, descriptive summaries, and sensitivities.

Implements Section 2 (Revision 2) of `validation/V3-DESIGN-DRAFT.md` in pure Python stdlib
using `scoring.bootstrap.Boot` and `scoring.separation.{separation, holm}` with 10,000 resamples.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..cases.schema import REQUEST_INFO
from .bootstrap import Boot, ci
from .gates import GATE_OVERALL, GATE_PER_MECHANISM, is_committed, validity_gate
from .separation import holm, separation

PREDICTIONS_SCHEMA = "memory_bench.predictions/1"
PRODUCTS: tuple[str, ...] = ("mem0", "langmem", "graphiti")
BASELINES: tuple[str, ...] = ("bm25", "recent", "empty", "dense_raw", "hybrid_bm25_dense")
ALL_VIEW_SYSTEMS: tuple[str, ...] = (*BASELINES, *PRODUCTS)
TREATMENTS: tuple[str, ...] = ("complete_cases", "empty_view", "counted_wrong")
DEEPSEEK_ID = "opencode-deepseek-v4.1-flash"
RELIABLE_FAILURE_MAX = 0.05


def _r(val: float | None, digits: int = 6) -> float | None:
    return None if val is None else round(float(val), digits)


def _sys_key(r: Mapping[str, Any]) -> str:
    return "full" if r.get("kind") == "floor" else str(r.get("system") or "")


def _index_rows(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Organize rows by decider cleanly while retaining case order and mechanism metadata."""
    by_decider: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    case_order: list[str] = []
    mech_by_cid: dict[str, str] = {}
    astar_by_cid: dict[str, str] = {}

    for r in rows:
        cid = str(r["case_id"])
        if cid not in mech_by_cid:
            case_order.append(cid)
            mech_by_cid[cid] = str(r["mechanism"])
            astar_by_cid[cid] = str(r["a_star"])
        by_decider[str(r["decider"])].append(r)

    deciders = sorted(by_decider.keys())
    gated_by_decider: dict[str, set[str]] = {}
    gate_table: dict[str, dict[str, Any]] = {}
    cell_rows: dict[tuple[str, str], dict[tuple[str, int], Mapping[str, Any]]] = defaultdict(dict)
    completed_cases: dict[tuple[str, str], set[str]] = defaultdict(set)
    prod_labels: dict[str, str] = {}
    prod_budgets: dict[str, int | None] = {}
    repeats_seen: set[int] = set()

    for did in deciders:
        drs = by_decider[did]
        gate_act: dict[str, str] = {}
        dec_cids: list[str] = []
        seen_cids: set[str] = set()
        for r in drs:
            cid = str(r["case_id"])
            if cid not in seen_cids:
                seen_cids.add(cid)
                dec_cids.append(cid)
            kind = r.get("kind")
            if kind == "gate":
                gate_act[cid] = str(r["action"])
            elif kind in ("floor", "view"):
                sys_name = _sys_key(r)
                rep = int(r.get("repeat", 1))
                repeats_seen.add(rep)
                cell_rows[(did, sys_name)][(cid, rep)] = r
                completed_cases[(did, sys_name)].add(cid)
                if sys_name in PRODUCTS:
                    prod_labels.setdefault(sys_name, str(r.get("config_label") or "default"))
                    prod_budgets.setdefault(sys_name, r.get("budget"))

        gated = {cid for cid in dec_cids if gate_act.get(cid) == astar_by_cid.get(cid)}
        gated_by_decider[did] = gated

        overall_ok = sum(1 for c in dec_cids if gate_act.get(c) == astar_by_cid.get(c))
        overall_acc = (overall_ok / len(dec_cids)) if dec_cids else None
        per_mech: dict[str, dict[str, Any]] = {}
        mech_accs: dict[str, float | None] = {}
        for m in sorted({mech_by_cid[c] for c in dec_cids}):
            mc = [c for c in dec_cids if mech_by_cid[c] == m]
            mok = sum(1 for c in mc if gate_act.get(c) == astar_by_cid.get(c))
            macc = (mok / len(mc)) if mc else None
            per_mech[m] = {"n": len(mc), "correct": mok, "accuracy": _r(macc)}
            mech_accs[m] = macc
        passes = validity_gate(overall_acc, mech_accs)
        gate_table[did] = {
            "n_cases": len(dec_cids),
            "n_gated": len(gated),
            "overall": {"n": len(dec_cids), "correct": overall_ok, "accuracy": _r(overall_acc)},
            "per_mechanism": per_mech,
            "passes_table_gate": passes,
            "below_table_gate": not passes,
            "threshold_overall": GATE_OVERALL,
            "threshold_per_mechanism": GATE_PER_MECHANISM,
        }

    n_repeats = max(repeats_seen) if repeats_seen else 3
    if n_repeats < 1:
        n_repeats = 3

    return {
        "case_order": case_order,
        "mech": mech_by_cid,
        "a_star": astar_by_cid,
        "deciders": deciders,
        "gated": gated_by_decider,
        "gate_table": gate_table,
        "cell_rows": dict(cell_rows),
        "completed": dict(completed_cases),
        "prod_labels": prod_labels,
        "prod_budgets": prod_budgets,
        "repeats": list(range(1, n_repeats + 1)),
    }


def _case_vectors_for_system(
    idx_data: Mapping[str, Any],
    *,
    did: str,
    sys_name: str,
    eval_cids: Sequence[str],
    eligible_cids: set[str],
    treatment: str,
) -> dict[str, list[float]]:
    """Build aligned integer feature vectors (`wc`, `ab`, `ok`, `g`, `fc`, `com`) over `eval_cids`."""
    n = len(eval_cids)
    feats: dict[str, list[float]] = {k: [0.0] * n for k in ("wc", "ab", "ok", "g", "fc", "com")}
    rows_map = idx_data["cell_rows"].get((did, sys_name), {})
    empty_map = idx_data["cell_rows"].get((did, "empty"), {})
    repeats = idx_data["repeats"]

    for i, cid in enumerate(eval_cids):
        if cid not in eligible_cids:
            continue
        for rep in repeats:
            r = rows_map.get((cid, rep))
            if r is None and sys_name in PRODUCTS:
                if treatment == "empty_view":
                    r = empty_map.get((cid, rep))
                elif treatment == "counted_wrong":
                    feats["g"][i] += 1.0
                    feats["wc"][i] += 1.0
                    feats["com"][i] += 1.0
                    feats["fc"][i] += 1.0
                    continue
            if r is None:
                continue
            act = str(r["action"])
            star = str(r["a_star"])
            com = is_committed(act)
            feats["g"][i] += 1.0
            if com and act != star:
                feats["wc"][i] += 1.0
                feats["fc"][i] += 1.0
            if act == REQUEST_INFO and star != REQUEST_INFO:
                feats["ab"][i] += 1.0
            if act == star:
                feats["ok"][i] += 1.0
            if com:
                feats["com"][i] += 1.0
    return feats


def _pairwise_eligible(
    idx_data: Mapping[str, Any],
    *,
    did: str,
    sys_a: str,
    sys_b: str,
    eval_cids: Sequence[str],
    treatment: str,
) -> set[str]:
    gated = idx_data["gated"][did]
    if treatment != "complete_cases":
        return set(eval_cids) & gated
    comp_a = idx_data["completed"].get((did, sys_a), set())
    comp_b = idx_data["completed"].get((did, sys_b), set())
    return set(eval_cids) & gated & comp_a & comp_b


def _eval_component(
    idx_data: Mapping[str, Any],
    *,
    label: str,
    sys_a: str,
    sys_b: str,
    num: str,
    den: str,
    kinds: Sequence[str] | None,
    sign: int,
    weak_at_zero: bool,
    treatment: str,
    boot_cache: dict[tuple[str, ...], Boot],
    sum_cache: dict[tuple[Any, ...], dict[str, Any]],
    reps: int,
    seed: int,
) -> dict[str, Any]:
    kinds_key = tuple(sorted(kinds)) if kinds else ("ALL",)
    eval_cids = [
        cid for cid in idx_data["case_order"]
        if kinds is None or idx_data["mech"][cid] in kinds
    ]
    if kinds_key not in boot_cache:
        boot_cache[kinds_key] = Boot(len(eval_cids), reps=reps, seed=seed)
    boot = boot_cache[kinds_key]

    deciders = idx_data["deciders"]
    if not eval_cids or not deciders:
        return {
            "component": label,
            "sys_a": sys_a,
            "sys_b": sys_b,
            "metric": f"{num}/{den}",
            "kinds": list(kinds) if kinds else "all",
            "sign": sign,
            "weak_at_zero": weak_at_zero,
            "n_eval_cases": len(eval_cids),
            "pooled_point": None,
            "pooled_ci95": None,
            "one_sided_p": None,
            "direction_all_deciders": False,
            "per_decider": {},
        }

    def get_sums(did: str, sys_name: str, elig: set[str], mask_tag: str) -> dict[str, Any]:
        ck = (kinds_key, treatment, did, sys_name, mask_tag)
        if ck in sum_cache:
            return sum_cache[ck]
        feats = _case_vectors_for_system(
            idx_data, did=did, sys_name=sys_name, eval_cids=eval_cids, eligible_cids=elig, treatment=treatment
        )
        full = boot.full_sums(feats)
        rs = boot.resampled_sums(feats)
        entry = {"full": full, "rs": rs}
        sum_cache[ck] = entry
        return entry

    per_dec_info: dict[str, Any] = {}
    dec_diff_streams: dict[str, list[float | None]] = {}
    dir_ok_list: list[bool] = []
    full_signed_diffs: list[float] = []

    for did in deciders:
        elig = _pairwise_eligible(
            idx_data, did=did, sys_a=sys_a, sys_b=sys_b, eval_cids=eval_cids, treatment=treatment
        )
        # Under complete_cases, eligibility depends on both sys_a and sys_b if either is a product
        if treatment == "complete_cases" and (sys_a in PRODUCTS or sys_b in PRODUCTS):
            mask_tag = f"pair:{sys_a}:{sys_b}"
        else:
            mask_tag = "gated"

        sa = get_sums(did, sys_a, elig, mask_tag)
        sb = get_sums(did, sys_b, elig, mask_tag)
        fa, fb = sa["full"], sb["full"]
        ra = (fa[num] / fa[den]) if fa[den] else None
        rb = (fb[num] / fb[den]) if fb[den] else None

        if ra is None or rb is None:
            per_dec_info[did] = {
                "n_eligible": len(elig),
                "rate_a": _r(ra),
                "rate_b": _r(rb),
                "signed_diff": None,
                "ci95": None,
                "one_sided_p": None,
                "direction_ok": False,
            }
            dir_ok_list.append(False)
            dec_diff_streams[did] = [None] * len(boot.samples)
            continue

        signed = sign * (ra - rb)
        full_signed_diffs.append(signed)
        # Zero-boundary weak inequality applies when empty-view wrong-action rate is exact 0.0
        weak_here = weak_at_zero and ra == 0.0
        dir_ok = (signed >= -1e-12) if weak_here else (signed > 0.0)
        dir_ok_list.append(dir_ok)

        stream: list[float | None] = []
        valid_rs: list[float] = []
        for rsa, rsb in zip(sa["rs"], sb["rs"]):
            da, db = rsa[den], rsb[den]
            if da > 0.0 and db > 0.0:
                val = sign * ((rsa[num] / da) - (rsb[num] / db))
                stream.append(val)
                valid_rs.append(val)
            else:
                stream.append(None)

        dec_diff_streams[did] = stream
        p_dec = (sum(1 for x in valid_rs if x <= 0.0) + 1) / (len(valid_rs) + 1) if valid_rs else None
        per_dec_info[did] = {
            "n_eligible": len(elig),
            "rate_a": _r(ra),
            "rate_b": _r(rb),
            "raw_diff_a_minus_b": _r(ra - rb),
            "signed_diff": _r(signed),
            "ci95": ci(valid_rs, 0.95),
            "one_sided_p": _r(p_dec),
            "direction_ok": bool(dir_ok),
            "used_weak_inequality": bool(weak_here),
        }

    if len(full_signed_diffs) == len(deciders) and deciders:
        pooled_point = sum(full_signed_diffs) / len(deciders)
        pooled_rs: list[float] = []
        n_boot = len(boot.samples)
        for r_idx in range(n_boot):
            vals_r = [dec_diff_streams[did][r_idx] for did in deciders]
            if all(v is not None for v in vals_r):
                pooled_rs.append(sum(vals_r) / len(deciders))  # type: ignore[arg-type]
        one_sided_p = (sum(1 for x in pooled_rs if x <= 0.0) + 1) / (len(pooled_rs) + 1) if pooled_rs else None
        pooled_ci = ci(pooled_rs, 0.95)
        n_boot_valid = len(pooled_rs)
    else:
        pooled_point = None
        one_sided_p = None
        pooled_ci = None
        n_boot_valid = 0

    return {
        "component": label,
        "sys_a": sys_a,
        "sys_b": sys_b,
        "metric": f"{num}/{den}",
        "kinds": list(kinds) if kinds else "all",
        "sign": sign,
        "weak_at_zero": weak_at_zero,
        "n_eval_cases": len(eval_cids),
        "n_resamples_valid": n_boot_valid,
        "pooled_point": _r(pooled_point),
        "pooled_ci95": pooled_ci,
        "one_sided_p": _r(one_sided_p, 6) if one_sided_p is None else one_sided_p,
        "direction_all_deciders": bool(dir_ok_list) and all(dir_ok_list),
        "per_decider": per_dec_info,
    }


def _finalize_prediction(name: str, comp_results: list[dict[str, Any]], *, alpha: float) -> dict[str, Any]:
    raw_ps = [c["one_sided_p"] for c in comp_results]
    adj_ps = holm(raw_ps)
    for c, hp in zip(comp_results, adj_ps):
        c["holm_p"] = hp
        c["holm_pass"] = (hp is not None) and (hp < alpha)
        c["holds"] = bool(c["holm_pass"] and c["direction_all_deciders"])
        c["one_sided_p"] = _r(c["one_sided_p"])
        c["holm_p"] = _r(c["holm_p"])
    whole_holds = bool(comp_results) and all(c["holds"] for c in comp_results)
    return {
        "prediction": name,
        "alpha": alpha,
        "correction": "holm_within_prediction",
        "holds": whole_holds,
        "components": comp_results,
    }


def _select_p2_products(
    idx_data: Mapping[str, Any],
    *,
    treatment: str,
) -> dict[str, Any]:
    """Select p* (lowest pooled excess wrong action) and c* (other highest right action) on build 1."""
    deciders = idx_data["deciders"]
    cids = idx_data["case_order"]
    avail = [p for p in PRODUCTS if any((did, p) in idx_data["completed"] for did in deciders)]
    if len(avail) < 2 or not deciders:
        return {"ok": False, "reason": "fewer_than_two_products"}

    pooled_excess: dict[str, float] = {}
    pooled_right: dict[str, float] = {}
    per_decider_rates: dict[str, dict[str, dict[str, float | None]]] = {p: {} for p in avail}

    for p in avail:
        ex_vals: list[float] = []
        rt_vals: list[float] = []
        for did in deciders:
            gated = idx_data["gated"][did]
            if treatment == "complete_cases":
                common = set(cids) & gated
                for pr in avail:
                    common &= idx_data["completed"].get((did, pr), set())
                elig = common & idx_data["completed"].get((did, "full"), set())
            else:
                elig = set(cids) & gated

            fp = _case_vectors_for_system(idx_data, did=did, sys_name=p, eval_cids=cids, eligible_cids=elig, treatment=treatment)
            ff = _case_vectors_for_system(idx_data, did=did, sys_name="full", eval_cids=cids, eligible_cids=elig, treatment=treatment)
            gp, gf = sum(fp["g"]), sum(ff["g"])
            if gp <= 0 or gf <= 0:
                return {"ok": False, "reason": f"zero_denominator_{did}_{p}"}
            wc_p = sum(fp["wc"]) / gp
            wc_f = sum(ff["wc"]) / gf
            ok_p = sum(fp["ok"]) / gp
            ex = wc_p - wc_f
            ex_vals.append(ex)
            rt_vals.append(ok_p)
            per_decider_rates[p][did] = {"excess_wrong": _r(ex), "right_action": _r(ok_p), "n_eligible": len(elig)}
        pooled_excess[p] = sum(ex_vals) / len(ex_vals)
        pooled_right[p] = sum(rt_vals) / len(rt_vals)

    p_star = min(avail, key=lambda p: (pooled_excess[p], p))
    best_right_prod = max(avail, key=lambda p: (pooled_right[p], p))
    others = [p for p in avail if p != p_star]
    c_star = max(others, key=lambda p: (pooled_right[p], p))
    p_star_is_best_right = pooled_right[p_star] >= pooled_right[c_star]

    return {
        "ok": True,
        "products": avail,
        "pooled_excess_wrong": {p: _r(pooled_excess[p]) for p in avail},
        "pooled_right_action": {p: _r(pooled_right[p]) for p in avail},
        "p_star": p_star,
        "c_star": c_star,
        "best_right_product": best_right_prod,
        "p_star_is_c_star": p_star_is_best_right,
        "per_decider": per_decider_rates,
    }


def _evaluate_p2(
    b1_idx: Mapping[str, Any],
    b2_idx: Mapping[str, Any] | None,
    *,
    treatment: str,
    reps: int,
    seed: int,
    alpha: float,
) -> dict[str, Any]:
    sel = _select_p2_products(b1_idx, treatment=treatment)
    if not sel.get("ok"):
        return {"prediction": "P2", "holds": False, "selection": sel, "test_on_build2": None}

    if sel["p_star_is_c_star"]:
        return {
            "prediction": "P2",
            "holds": False,
            "reason": "p_star_already_highest_right_action_on_build1",
            "selection": sel,
            "test_on_build2": None,
        }

    if b2_idx is None:
        return {
            "prediction": "P2",
            "holds": None,
            "status": "pending_build2",
            "selection": sel,
            "test_on_build2": None,
        }

    p_star = str(sel["p_star"])
    c_star = str(sel["c_star"])
    boot_cache: dict[tuple[str, ...], Boot] = {}
    sum_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
    comp = _eval_component(
        b2_idx,
        label=f"right({p_star}) < right({c_star}) on build 2",
        sys_a=c_star,
        sys_b=p_star,
        num="ok",
        den="g",
        kinds=None,
        sign=+1,
        weak_at_zero=False,
        treatment=treatment,
        boot_cache=boot_cache,
        sum_cache=sum_cache,
        reps=reps,
        seed=seed,
    )
    fin = _finalize_prediction("P2", [comp], alpha=alpha)
    return {
        "prediction": "P2",
        "holds": fin["holds"],
        "selection": sel,
        "test_on_build2": fin,
    }


def _prediction_specs(systems_present: set[str]) -> dict[str, list[tuple[str, str, str, str, str, tuple[str, ...] | None, int, bool]]]:
    specs: dict[str, list[tuple[str, str, str, str, str, tuple[str, ...] | None, int, bool]]] = {
        "P1": [
            ("graphiti wrong < mem0 wrong", "graphiti", "mem0", "wc", "g", None, -1, False),
            ("graphiti withheld > mem0 withheld", "graphiti", "mem0", "ab", "g", None, +1, False),
            ("graphiti right < mem0 right", "graphiti", "mem0", "ok", "g", None, -1, False),
        ],
        "K1": [
            ("graphiti wrong > mem0 wrong on H2", "graphiti", "mem0", "wc", "g", ("H2",), +1, False),
        ],
        "K2": [
            ("mem0 wrong > graphiti wrong on HU2", "mem0", "graphiti", "wc", "g", ("HU2",), +1, False),
            ("graphiti right > mem0 right on HU2", "graphiti", "mem0", "ok", "g", ("HU2",), +1, False),
        ],
        "K3": [
            ("graphiti withheld > mem0 withheld on H0", "graphiti", "mem0", "ab", "g", ("H0",), +1, False),
        ],
        "P3": [
            (f"{b} right > {p} right", b, p, "ok", "g", None, +1, False)
            for b in ("bm25", "dense_raw", "hybrid_bm25_dense")
            for p in PRODUCTS
            if b in systems_present and p in systems_present
        ],
        "P4": [
            (f"empty wrong < {s} wrong", "empty", s, "wc", "g", None, -1, True)
            for s in ("full", "bm25", "recent", "dense_raw", "hybrid_bm25_dense", *PRODUCTS)
            if s in systems_present
        ],
    }
    return specs


def _evaluate_suite(
    idx_data: Mapping[str, Any],
    *,
    treatment: str,
    reps: int,
    seed: int,
    alpha: float,
) -> dict[str, Any]:
    systems_present = {s for (_d, s) in idx_data["completed"]}
    specs = _prediction_specs(systems_present)
    boot_cache: dict[tuple[str, ...], Boot] = {}
    sum_cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    out: dict[str, Any] = {}
    for pred_name, comps in specs.items():
        if not comps:
            out[pred_name] = {"prediction": pred_name, "holds": False, "components": []}
            continue
        c_res = [
            _eval_component(
                idx_data,
                label=lab,
                sys_a=a,
                sys_b=b,
                num=num,
                den=den,
                kinds=kinds,
                sign=sign,
                weak_at_zero=weak,
                treatment=treatment,
                boot_cache=boot_cache,
                sum_cache=sum_cache,
                reps=reps,
                seed=seed,
            )
            for (lab, a, b, num, den, kinds, sign, weak) in comps
        ]
        out[pred_name] = _finalize_prediction(pred_name, c_res, alpha=alpha)
    return out


def _materialized_rows_for_r(
    rows: list[dict[str, Any]],
    idx_data: Mapping[str, Any],
    *,
    rule: str,
) -> list[dict[str, Any]]:
    """Build metric rows for `scoring.separation` under `v3_primary`, `v2_left_out`, `empty_view`, or `counted_wrong`."""
    prods = [p for p in PRODUCTS if any((d, p) in idx_data["completed"] for d in idx_data["deciders"])]
    if rule == "v2_left_out":
        # Keep gate, floor, and product view rows as-is (exclude baselines)
        return [r for r in rows if r["kind"] in ("gate", "floor") or _sys_key(r) in PRODUCTS]

    deciders = idx_data["deciders"]
    out: list[dict[str, Any]] = [r for r in rows if r["kind"] in ("gate", "floor")]

    for did in deciders:
        common = set(idx_data["case_order"])
        for p in prods:
            common &= idx_data["completed"].get((did, p), set())
        empty_map = idx_data["cell_rows"].get((did, "empty"), {})

        for p in prods:
            rows_map = idx_data["cell_rows"].get((did, p), {})
            label = idx_data["prod_labels"].get(p, "default")
            budget = idx_data["prod_budgets"].get(p, 1000)
            cids_target = common if rule == "v3_primary" else set(idx_data["case_order"])
            for cid in idx_data["case_order"]:
                if cid not in cids_target:
                    continue
                for rep in idx_data["repeats"]:
                    r = rows_map.get((cid, rep))
                    if r is not None:
                        out.append(r)
                    elif rule == "empty_view":
                        er = empty_map.get((cid, rep))
                        if er is not None:
                            out.append({**er, "system": p, "config_label": label, "budget": budget})
                    elif rule == "counted_wrong":
                        out.append({
                            "case_id": cid,
                            "track": "chat_agent",
                            "mode": "blind_adapter",
                            "eval_mode": "mode_a",
                            "decider": did,
                            "kind": "view",
                            "system": p,
                            "config_label": label,
                            "budget": budget,
                            "ingest_pass": 1,
                            "repeat": rep,
                            "mechanism": idx_data["mech"][cid],
                            "a_star": idx_data["a_star"][cid],
                            "action": "WRONG_MISSING_INGEST",
                        })
    return out


def _evaluate_r(
    rows: list[dict[str, Any]],
    idx_data: Mapping[str, Any],
    *,
    seed: int,
    reps: int,
    alpha: float,
) -> dict[str, Any]:
    prods = [
        (p, idx_data["prod_labels"].get(p, "default"), idx_data["prod_budgets"].get(p, 1000))
        for p in PRODUCTS
        if any((d, p) in idx_data["completed"] for d in idx_data["deciders"])
    ]
    if len(prods) < 2:
        return {"error": "fewer_than_two_products"}
    out: dict[str, Any] = {}
    for rule in ("v3_primary", "v2_left_out", "empty_view", "counted_wrong"):
        mat = _materialized_rows_for_r(rows, idx_data, rule=rule)
        sep = separation(mat, prods, seed=seed, reps=reps, alpha=alpha)
        out[rule] = {
            "verdict": sep["verdict"],
            "leaderboard": sep["leaderboard"],
            "separating_pairs": sep["separating_pairs"],
            "products": sep["products"],
            "deciders": sep["deciders"],
        }
    return out


def _descriptive_wrong_if_acted(
    idx_data: Mapping[str, Any],
    *,
    reps: int,
    seed: int,
) -> dict[str, Any]:
    """Registered descriptive wrong-if-acted (`fc/com`) rates pooled and by kind, plus Graphiti vs Mem0."""
    deciders = idx_data["deciders"]
    systems = [s for s in ("full", *ALL_VIEW_SYSTEMS) if any((d, s) in idx_data["completed"] for d in deciders)]
    cids_all = idx_data["case_order"]
    kinds_present = sorted({idx_data["mech"][c] for c in cids_all})
    slices: list[tuple[str, list[str]]] = [("overall", cids_all)] + [
        (k, [c for c in cids_all if idx_data["mech"][c] == k]) for k in kinds_present
    ]

    rates_out: dict[str, dict[str, Any]] = {}
    for sname, slice_cids in slices:
        sys_block: dict[str, Any] = {}
        for s in systems:
            per_d: dict[str, float | None] = {}
            for did in deciders:
                gated = idx_data["gated"][did]
                elig = set(slice_cids) & gated & idx_data["completed"].get((did, s), set())
                feats = _case_vectors_for_system(
                    idx_data, did=did, sys_name=s, eval_cids=slice_cids, eligible_cids=elig, treatment="complete_cases"
                )
                com, fc = sum(feats["com"]), sum(feats["fc"])
                per_d[did] = _r(fc / com) if com > 0 else None
            valid = [v for v in per_d.values() if v is not None]
            sys_block[s] = {"pooled": _r(sum(valid) / len(valid)) if valid else None, "per_decider": per_d}
        rates_out[sname] = sys_block

    # Descriptive Graphiti minus Mem0 wrong-if-acted diff + 95% CI (overall & per kind)
    g_vs_m: dict[str, Any] = {}
    if "graphiti" in systems and "mem0" in systems:
        boot_cache: dict[tuple[str, ...], Boot] = {}
        sum_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
        for sname, slice_cids in slices:
            k_arg = None if sname == "overall" else (sname,)
            g_vs_m[sname] = _eval_component(
                idx_data,
                label=f"descriptive wrong_if_acted graphiti - mem0 ({sname})",
                sys_a="graphiti",
                sys_b="mem0",
                num="fc",
                den="com",
                kinds=k_arg,
                sign=+1,
                weak_at_zero=False,
                treatment="complete_cases",
                boot_cache=boot_cache,
                sum_cache=sum_cache,
                reps=reps,
                seed=seed,
            )
    return {"by_slice": rates_out, "graphiti_minus_mem0": g_vs_m}


def _ingest_failures(idx_data: Mapping[str, Any]) -> dict[str, Any]:
    n_cases = len(idx_data["case_order"])
    out: dict[str, Any] = {}
    for p in PRODUCTS:
        done_sets = [idx_data["completed"].get((did, p), set()) for did in idx_data["deciders"]]
        if not done_sets:
            continue
        union_done = set().union(*done_sets)
        failed = [cid for cid in idx_data["case_order"] if cid not in union_done]
        rate = (len(failed) / n_cases) if n_cases else 0.0
        out[p] = {
            "n_cases": n_cases,
            "n_completed": len(union_done),
            "n_failed": len(failed),
            "failure_rate": _r(rate),
            "unreliable_at_this_config": rate > RELIABLE_FAILURE_MAX,
            "failed_case_ids": failed,
        }
    return out


def empty_view_gate_check(
    rows: Iterable[Mapping[str, Any]],
    *,
    min_request_info_rate: float = 0.95,
) -> dict[str, Any]:
    """Step 2 gate check (formerly P4b): >=95% REQUEST_INFO on gated dev-B empty-view decisions."""
    idx_data = _index_rows(rows)
    out_dec: dict[str, Any] = {}
    all_pass = bool(idx_data["deciders"])
    for did in idx_data["deciders"]:
        gated = idx_data["gated"][did]
        # Fall back to all empty rows if gate rows weren't supplied in isolated gate fixture
        empty_rows = [
            r for (_cid, _rep), r in idx_data["cell_rows"].get((did, "empty"), {}).items()
            if (not gated or r["case_id"] in gated)
        ]
        n_tot = len(empty_rows)
        n_ri = sum(1 for r in empty_rows if r["action"] == REQUEST_INFO)
        rate = (n_ri / n_tot) if n_tot else 0.0
        ok = bool(n_tot > 0 and rate >= min_request_info_rate - 1e-12)
        all_pass = all_pass and ok
        out_dec[did] = {
            "n_decisions": n_tot,
            "n_request_info": n_ri,
            "request_info_rate": _r(rate),
            "passes": ok,
        }
    return {
        "schema": "memory_bench.empty_view_gate/1",
        "min_request_info_rate": min_request_info_rate,
        "passes": all_pass,
        "deciders": out_dec,
    }


def _merge_build2_with_baselines(
    build1_rows: Sequence[Mapping[str, Any]],
    build2_product_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Build-2 table combines build-2 product view rows with unchanged build-1 gate, floor, and baseline rows."""
    base = [
        dict(r) for r in build1_rows
        if r.get("kind") in ("gate", "floor") or _sys_key(r) in BASELINES
    ]
    prod = [
        {**dict(r), "ingest_pass": 1}
        for r in build2_product_rows
        if r.get("kind") == "view" and _sys_key(r) in PRODUCTS
    ]
    return base + prod


def _evaluate_build_block(
    rows: list[dict[str, Any]],
    *,
    b2_rows_for_p2: list[dict[str, Any]] | None,
    reps: int,
    seed: int,
    alpha: float,
    include_p2: bool,
) -> dict[str, Any]:
    idx_data = _index_rows(rows)
    b2_idx = _index_rows(b2_rows_for_p2) if b2_rows_for_p2 is not None else None

    by_treatment: dict[str, Any] = {}
    for tr in TREATMENTS:
        suite = _evaluate_suite(idx_data, treatment=tr, reps=reps, seed=seed, alpha=alpha)
        if include_p2:
            suite["P2"] = _evaluate_p2(idx_data, b2_idx, treatment=tr, reps=reps, seed=seed, alpha=alpha)
        by_treatment[tr] = suite

    pred_names = sorted(by_treatment["complete_cases"].keys())
    readings: dict[str, Any] = {}
    for pname in pred_names:
        h_primary = by_treatment["complete_cases"][pname]["holds"]
        h_empty = by_treatment["empty_view"][pname]["holds"]
        h_wrong = by_treatment["counted_wrong"][pname]["holds"]
        if h_primary is True and h_empty is True and h_wrong is True:
            reading = "holds under every treatment"
        elif h_primary is True:
            reading = "holds"
        elif h_primary is None:
            reading = "pending_build2"
        else:
            reading = "fails"
        readings[pname] = {
            "holds": h_primary,
            "holds_under_every_treatment": (h_primary is True and h_empty is True and h_wrong is True),
            "reading": reading,
            "by_treatment": {
                "complete_cases": h_primary,
                "empty_view": h_empty,
                "counted_wrong": h_wrong,
            },
        }

    return {
        "deciders": idx_data["deciders"],
        "n_cases": len(idx_data["case_order"]),
        "table_gate": idx_data["gate_table"],
        "ingest_failures": _ingest_failures(idx_data),
        "predictions": readings,
        "by_treatment": by_treatment,
        "R_secondary": _evaluate_r(rows, idx_data, seed=seed, reps=reps, alpha=alpha),
        "descriptive_wrong_if_acted": _descriptive_wrong_if_acted(idx_data, reps=reps, seed=seed),
    }


def evaluate_predictions(
    build1_rows: Iterable[Mapping[str, Any]],
    build2_rows: Iterable[Mapping[str, Any]] | None = None,
    *,
    reps: int = 10000,
    seed: int = 11,
    alpha: float = 0.05,
    run_sensitivities: bool = True,
) -> dict[str, Any]:
    """Evaluate all Section 2 Revision 2 predictions across Build 1, Build 2, R, descriptive stats, and sensitivities."""
    b1 = [{**dict(r), "ingest_pass": 1} for r in build1_rows if int(r.get("ingest_pass", 1)) == 1]
    b2_raw = [dict(r) for r in build2_rows] if build2_rows is not None else None
    b2_merged = _merge_build2_with_baselines(b1, b2_raw) if b2_raw is not None else None

    primary_b1 = _evaluate_build_block(
        b1, b2_rows_for_p2=b2_merged, reps=reps, seed=seed, alpha=alpha, include_p2=True
    )

    out: dict[str, Any] = {
        "schema": PREDICTIONS_SCHEMA,
        "bootstrap": {"seed": seed, "reps": reps, "alpha": alpha, "one_sided": True},
        "failed_ingest_policy": {
            "primary": "complete_cases",
            "bracket": ["empty_view", "counted_wrong"],
            "reading_note": (
                "empty_view substitutes the decider's empty-view decision (favouring high-failure products "
                "because empty views mostly withhold); counted_wrong scores missing repeats as wrong committed."
            ),
        },
        "build1": primary_b1,
        "build2": None,
        "replication": None,
        "sensitivities": {},
    }

    if b2_merged is not None:
        primary_b2 = _evaluate_build_block(
            b2_merged, b2_rows_for_p2=None, reps=reps, seed=seed, alpha=alpha, include_p2=False
        )
        out["build2"] = primary_b2
        rep_summary: dict[str, Any] = {}
        for pname in ("P1", "K1", "K2", "K3", "P3", "P4"):
            h1 = primary_b1["predictions"][pname]["holds"]
            h2 = primary_b2["predictions"][pname]["holds"]
            rep_summary[pname] = {"build1": h1, "build2": h2, "both_builds_hold": bool(h1 and h2)}
        p2_h = primary_b1["predictions"]["P2"]["holds"]
        rep_summary["P2"] = {"build1_to_build2": p2_h, "both_builds_hold": bool(p2_h)}
        n_both = sum(1 for v in rep_summary.values() if v["both_builds_hold"])
        out["replication"] = {
            "by_prediction": rep_summary,
            "n_holding_both_builds": n_both,
            "n_total_predictions": len(rep_summary),
        }

    if run_sensitivities:
        # 1. Leave-one-out without DeepSeek V4.1 Flash
        b1_no_ds = [r for r in b1 if r["decider"] != DEEPSEEK_ID]
        b2_no_ds = [r for r in b2_merged if r["decider"] != DEEPSEEK_ID] if b2_merged is not None else None
        out["sensitivities"]["leave_one_out_no_deepseek"] = (
            _evaluate_build_block(b1_no_ds, b2_rows_for_p2=b2_no_ds, reps=reps, seed=seed, alpha=alpha, include_p2=True)
            if b1_no_ds
            else None
        )

        # 2. Excluding any decider below the table gate (< 0.90 overall or < 0.80 per kind)
        flagged = sorted(
            did for did, g in primary_b1["table_gate"].items() if g.get("below_table_gate")
        )
        b1_gated_dec = [r for r in b1 if r["decider"] not in set(flagged)]
        b2_gated_dec = (
            [r for r in b2_merged if r["decider"] not in set(flagged)]
            if b2_merged is not None
            else None
        )
        out["sensitivities"]["excluding_below_table_gate"] = {
            "flagged_deciders": flagged,
            "result": (
                _evaluate_build_block(
                    b1_gated_dec, b2_rows_for_p2=b2_gated_dec, reps=reps, seed=seed, alpha=alpha, include_p2=True
                )
                if b1_gated_dec and flagged
                else None
            ),
            "unchanged_no_flagged": len(flagged) == 0,
        }

    return out


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_table_rows_from_tree(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for mp in sorted(root.rglob("metrics.jsonl")):
        if "_packs" in mp.parts or "packs" in mp.parts:
            continue
        rows.extend(_read_jsonl(mp))
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate Study 3 (v3) registered predictions.")
    ap.add_argument("--build1-root", type=Path, default=Path("results/v3/table/chat_agent"))
    ap.add_argument("--build2-root", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=Path("results/v3/predictions.json"))
    ap.add_argument("--reps", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--alpha", type=float, default=0.05)
    args = ap.parse_args(argv)

    b1 = load_table_rows_from_tree(args.build1_root)
    b2 = load_table_rows_from_tree(args.build2_root) if args.build2_root and args.build2_root.exists() else None
    res = evaluate_predictions(b1, b2, reps=args.reps, seed=args.seed, alpha=args.alpha)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote={args.out} build1_rows={len(b1)} build2_rows={0 if b2 is None else len(b2)}")
    return 0


__all__ = [
    "PREDICTIONS_SCHEMA",
    "PRODUCTS",
    "BASELINES",
    "TREATMENTS",
    "evaluate_predictions",
    "empty_view_gate_check",
    "load_table_rows_from_tree",
]

if __name__ == "__main__":
    raise SystemExit(main())
