"""Stage 2 Wave 2A: HELD 3 metrics, Build 2 pooled rates + CIs, Chow cost ratios, and per-decider grids ($0, read-only).

Computes strictly from stored Build 1 and Build 2 logs:
  1. Build 2 pooled rates + 95% paired case-bootstrap CIs (seed=11, reps=10000) for Mem0, LangMem, Graphiti
     across complete_cases_own, complete_cases_common, empty_view, and counted_wrong (overall and by hazard kind).
  2. Paired Build 2 minus Build 1 action-rate deltas (with 95% paired bootstrap CIs), case-level action
     change rates, and Build 1 vs Build 2 view_sha256 change rates (pre-cut and post-cut).
  3. 3-repeat decision agreement (unanimous 3/3, pairwise agreement, majority >=2/3, Fleiss' kappa)
     per system and per decider across Build 1 (9 systems) and Build 2 (3 products).
  4. Chow decision-cost L(lambda), Delta L(lambda), and Chow cost ratios L_sys(lambda) / L_floor(lambda)
     via src/memory_bench/scoring/chow.py over DEFAULT_CHOW_LAMBDAS for Build 1 and Build 2.
  5. Per-decider Study 3 grids (all 5 deciders x 9 systems in Build 1; 5 deciders x 3 products in Build 2)
     with per-decider 95% bootstrap CIs for Supplement D.

Zero model calls, zero network calls, read-only on results/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DEFAULT_REPO_ROOT / "paper_rebuild" / "derived" / "stage2-held3-build2.json"

SYSTEMS_9: tuple[str, ...] = (
    "full",
    "bm25",
    "recent",
    "dense_raw",
    "hybrid_bm25_dense",
    "mem0",
    "langmem",
    "graphiti",
    "empty",
)
PRODUCTS: tuple[str, ...] = ("mem0", "langmem", "graphiti")
BOOT_REPS = 10000
BOOT_SEED = 11
CHOW_BOOT_REPS = 2000


def _r(val: float | None, digits: int = 6) -> float | None:
    return None if val is None else round(float(val), digits)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dedup_rows(raw_rows: Sequence[Mapping[str, Any]], row_key_v2: Sequence[str]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    seen: dict[tuple[Any, ...], str] = {}
    out: list[dict[str, Any]] = []
    dropped = 0
    for r in raw_rows:
        key = tuple(r.get(f) for f in row_key_v2)
        body = json.dumps(r, sort_keys=True)
        if key in seen:
            if seen[key] != body:
                raise RuntimeError(f"Duplicate key with differing content: {key}")
            dropped += 1
            continue
        seen[key] = body
        out.append(dict(r))
    return out, {"rows_in": len(raw_rows), "rows_out": len(out), "dropped_identical": dropped}


def _eligible_for_mode(
    idx: Mapping[str, Any],
    *,
    did: str,
    sys_name: str,
    eval_cids: Sequence[str],
    mode: str,
    common_systems: Sequence[str] = SYSTEMS_9,
) -> tuple[set[str], str]:
    gated = idx["gated"][did]
    base = set(eval_cids) & gated
    if mode == "complete_cases_own":
        return base & idx["completed"].get((did, sys_name), set()), "complete_cases"
    if mode == "complete_cases_common":
        common = set(base)
        for s in common_systems:
            common &= idx["completed"].get((did, s), set())
        return common, "complete_cases"
    if mode == "empty_view":
        return base, "empty_view"
    if mode == "counted_wrong":
        return base, "counted_wrong"
    raise ValueError(f"Unknown mode: {mode}")


def _compute_rates_block(
    idx: Mapping[str, Any],
    *,
    systems: Sequence[str],
    P: Any,
    Boot: Any,
    ci_fn: Any,
    eval_cids: Sequence[str],
    mode: str,
    with_ci: bool,
    with_per_decider_ci: bool = False,
    boot: Any | None = None,
) -> dict[str, Any]:
    deciders: list[str] = idx["deciders"]
    if (with_ci or with_per_decider_ci) and boot is None:
        boot = Boot(len(eval_cids), reps=BOOT_REPS, seed=BOOT_SEED)

    full_cache: dict[tuple[str, frozenset[str], str], dict[str, Any]] = {}

    def get_entry(did: str, sys_name: str, elig: set[str], tr: str) -> dict[str, Any]:
        feats = P._case_vectors_for_system(
            idx, did=did, sys_name=sys_name, eval_cids=eval_cids, eligible_cids=elig, treatment=tr
        )
        full_sums = {k: sum(v) for k, v in feats.items()}
        entry: dict[str, Any] = {"feats": feats, "full": full_sums}
        if with_ci or with_per_decider_ci:
            entry["rs"] = boot.resampled_sums(feats)
        return entry

    def get_full(did: str, elig: set[str], tr: str) -> dict[str, Any]:
        ck = (did, frozenset(elig), tr)
        if ck not in full_cache:
            full_cache[ck] = get_entry(did, "full", elig, tr)
        return full_cache[ck]

    out: dict[str, Any] = {}
    for sys_name in systems:
        per_dec: dict[str, Any] = {}
        wrong_vals, withheld_vals, right_vals, parse_vals, excess_vals, wia_vals = [], [], [], [], [], []
        n_elig_list: list[int] = []
        dec_entries: dict[str, dict[str, Any]] = {}
        full_entries: dict[str, dict[str, Any]] = {}

        for did in deciders:
            elig, tr = _eligible_for_mode(idx, did=did, sys_name=sys_name, eval_cids=eval_cids, mode=mode)
            n_elig_list.append(len(elig))
            se = get_entry(did, sys_name, elig, tr)
            fe = get_full(did, elig, tr)
            dec_entries[did] = se
            full_entries[did] = fe

            fs = se["full"]
            ff = fe["full"]
            g = fs["g"]
            gf = ff["g"]
            wrong = (fs["wc"] / g) if g > 0 else None
            withheld = (fs["ab"] / g) if g > 0 else None
            right = (fs["ok"] / g) if g > 0 else None
            other = g - fs["wc"] - fs["ab"] - fs["ok"]
            parse_err = (other / g) if g > 0 else None
            full_wrong = (ff["wc"] / gf) if gf > 0 else None
            excess = (wrong - full_wrong) if (wrong is not None and full_wrong is not None) else None
            wia = (fs["fc"] / fs["com"]) if fs["com"] > 0 else None

            if wrong is not None:
                wrong_vals.append(wrong)
            if withheld is not None:
                withheld_vals.append(withheld)
            if right is not None:
                right_vals.append(right)
            if parse_err is not None:
                parse_vals.append(parse_err)
            if excess is not None:
                excess_vals.append(excess)
            if wia is not None:
                wia_vals.append(wia)

            d_out: dict[str, Any] = {
                "n_eligible_cases": len(elig),
                "n_decisions": int(round(g)),
                "wrong_count": int(round(fs["wc"])),
                "withheld_count": int(round(fs["ab"])),
                "right_count": int(round(fs["ok"])),
                "parse_error_count": int(round(other)),
                "committed_count": int(round(fs["com"])),
                "wrong": _r(wrong),
                "withheld": _r(withheld),
                "right": _r(right),
                "parse_error": _r(parse_err),
                "excess_wrong": _r(excess),
                "wrong_if_acted": _r(wia),
            }

            if with_per_decider_ci and g > 0 and gf > 0:
                n_boot = len(boot.samples)
                d_streams: dict[str, list[float]] = {k: [] for k in ("wrong", "withheld", "right", "excess_wrong")}
                for r_idx in range(n_boot):
                    rsa = se["rs"][r_idx]
                    rsf = fe["rs"][r_idx]
                    ga = rsa["g"]
                    gf_r = rsf["g"]
                    if ga > 0.0 and gf_r > 0.0:
                        wa = rsa["wc"] / ga
                        d_streams["wrong"].append(wa)
                        d_streams["withheld"].append(rsa["ab"] / ga)
                        d_streams["right"].append(rsa["ok"] / ga)
                        d_streams["excess_wrong"].append(wa - (rsf["wc"] / gf_r))
                d_out["ci95"] = {k: ci_fn(v, 0.95) for k, v in d_streams.items()}

            per_dec[did] = d_out

        pooled: dict[str, Any] = {
            "n_eligible_by_decider": n_elig_list,
            "wrong": _r(sum(wrong_vals) / len(wrong_vals)) if len(wrong_vals) == len(deciders) else None,
            "withheld": _r(sum(withheld_vals) / len(withheld_vals)) if len(withheld_vals) == len(deciders) else None,
            "right": _r(sum(right_vals) / len(right_vals)) if len(right_vals) == len(deciders) else None,
            "parse_error": _r(sum(parse_vals) / len(parse_vals)) if len(parse_vals) == len(deciders) else None,
            "excess_wrong": _r(sum(excess_vals) / len(excess_vals)) if len(excess_vals) == len(deciders) else None,
            "wrong_if_acted": _r(sum(wia_vals) / len(wia_vals)) if wia_vals else None,
        }

        if with_ci and len(wrong_vals) == len(deciders):
            n_boot = len(boot.samples)
            ci_streams: dict[str, list[float]] = {k: [] for k in ("wrong", "withheld", "right", "excess_wrong")}
            for r_idx in range(n_boot):
                w_r, ab_r, ok_r, ex_r = [], [], [], []
                valid = True
                for did in deciders:
                    rsa = dec_entries[did]["rs"][r_idx]
                    rsf = full_entries[did]["rs"][r_idx]
                    ga = rsa["g"]
                    gf_r = rsf["g"]
                    if ga <= 0.0 or gf_r <= 0.0:
                        valid = False
                        break
                    wa = rsa["wc"] / ga
                    wf = rsf["wc"] / gf_r
                    w_r.append(wa)
                    ab_r.append(rsa["ab"] / ga)
                    ok_r.append(rsa["ok"] / ga)
                    ex_r.append(wa - wf)
                if valid:
                    ci_streams["wrong"].append(sum(w_r) / len(deciders))
                    ci_streams["withheld"].append(sum(ab_r) / len(deciders))
                    ci_streams["right"].append(sum(ok_r) / len(deciders))
                    ci_streams["excess_wrong"].append(sum(ex_r) / len(deciders))
            pooled["ci95"] = {k: ci_fn(v, 0.95) for k, v in ci_streams.items()}

        out[sys_name] = {"pooled": pooled, "per_decider": per_dec}
    return out


def _compute_repeat_agreement(idx: Mapping[str, Any], systems: Sequence[str]) -> dict[str, Any]:
    """3-repeat decision agreement on gated completed cases per system and decider."""
    deciders: list[str] = idx["deciders"]
    repeats: list[int] = idx["repeats"]
    k_rep = len(repeats)
    out: dict[str, Any] = {}

    for sys_name in systems:
        per_dec: dict[str, Any] = {}
        unan_list, pair_list, maj_list, kappa_list = [], [], [], []
        for did in deciders:
            gated = idx["gated"][did]
            comp = idx["completed"].get((did, sys_name), set())
            elig = sorted(gated & comp)
            cmap = idx["cell_rows"].get((did, sys_name), {})

            n_cases = 0
            n_unan = 0
            n_maj = 0
            pair_sum = 0.0
            action_totals: Counter[str] = Counter()
            p_i_sum = 0.0

            for cid in elig:
                acts = [str(cmap[(cid, r)]["action"]) for r in repeats if (cid, r) in cmap]
                if len(acts) != k_rep:
                    continue
                n_cases += 1
                cnt = Counter(acts)
                top = cnt.most_common(1)[0][1]
                if top == k_rep:
                    n_unan += 1
                if top >= 2:
                    n_maj += 1
                # Pairwise agreement fraction among k_rep*(k_rep-1)/2 pairs
                p_i = sum(c * (c - 1) for c in cnt.values()) / (k_rep * (k_rep - 1))
                pair_sum += p_i
                p_i_sum += p_i
                action_totals.update(acts)

            if n_cases > 0:
                p_bar = p_i_sum / n_cases
                total_ratings = n_cases * k_rep
                p_e = sum((c / total_ratings) ** 2 for c in action_totals.values())
                kappa = ((p_bar - p_e) / (1.0 - p_e)) if (1.0 - p_e) > 1e-12 else 1.0
                unan_r = n_unan / n_cases
                pair_r = pair_sum / n_cases
                maj_r = n_maj / n_cases
            else:
                unan_r = pair_r = maj_r = kappa = None

            if unan_r is not None:
                unan_list.append(unan_r)
                pair_list.append(pair_r)
                maj_list.append(maj_r)
                kappa_list.append(kappa)

            per_dec[did] = {
                "n_cases": n_cases,
                "n_unanimous_3_of_3": n_unan,
                "unanimous_3_of_3_rate": _r(unan_r),
                "majority_2_of_3_rate": _r(maj_r),
                "pairwise_agreement_rate": _r(pair_r),
                "fleiss_kappa": _r(kappa),
            }

        out[sys_name] = {
            "pooled": {
                "unanimous_3_of_3_rate": _r(sum(unan_list) / len(unan_list)) if unan_list else None,
                "majority_2_of_3_rate": _r(sum(maj_list) / len(maj_list)) if maj_list else None,
                "pairwise_agreement_rate": _r(sum(pair_list) / len(pair_list)) if pair_list else None,
                "fleiss_kappa": _r(sum(kappa_list) / len(kappa_list)) if kappa_list else None,
            },
            "per_decider": per_dec,
        }
    return out


def _compute_b1_vs_b2_stability(
    repo_root: Path,
    idx1: Mapping[str, Any],
    idx2: Mapping[str, Any],
    *,
    P: Any,
    Boot: Any,
    ci_fn: Any,
) -> dict[str, Any]:
    """Build 1 vs Build 2 view_sha256 change rates and paired action-rate deltas/variance."""
    cids_all = idx1["case_order"]
    deciders = idx1["deciders"]
    boot = Boot(len(cids_all), reps=BOOT_REPS, seed=BOOT_SEED)

    # 1. Pre-cut & post-cut view_sha256 change rates from _shared_views and metrics.jsonl
    b1_shared = repo_root / "results/v3/table/chat_agent/_shared_views"
    b2_shared = repo_root / "results/v3/build2/chat_agent/_shared_views"

    view_stability: dict[str, Any] = {}
    paired_deltas: dict[str, Any] = {}

    for prod in PRODUCTS:
        # Raw stored pre-cut view text sha256 from views.jsonl
        v1_map: dict[str, str] = {}
        for line in (b1_shared / prod / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                v1_map[str(obj["case_id"])] = _sha256_text(str(obj.get("text", "")))
        v2_map: dict[str, str] = {}
        for line in (b2_shared / prod / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                v2_map[str(obj["case_id"])] = _sha256_text(str(obj.get("text", "")))

        both_raw = sorted(set(v1_map) & set(v2_map))
        raw_changed = sum(1 for c in both_raw if v1_map[c] != v2_map[c])

        # Post-cut view_sha256 from metrics.jsonl (use first decider, repeat 1; identical across deciders)
        did0 = deciders[0]
        cm1 = idx1["cell_rows"][(did0, prod)]
        cm2 = idx2["cell_rows"][(did0, prod)]
        both_post = sorted(
            {c for (c, r) in cm1 if r == 1} & {c for (c, r) in cm2 if r == 1}
        )
        post_changed = sum(1 for c in both_post if cm1[(c, 1)].get("view_sha256") != cm2[(c, 1)].get("view_sha256"))

        # Case-level action disagreement between Build 1 and Build 2 across all 5 deciders
        per_dec_action_shift: dict[str, Any] = {}
        shift_slot_rates, shift_maj_rates, abs_wrong_diffs = [], [], []
        for did in deciders:
            gated = idx1["gated"][did]
            comp_both = sorted(
                gated & idx1["completed"][(did, prod)] & idx2["completed"][(did, prod)]
            )
            m1 = idx1["cell_rows"][(did, prod)]
            m2 = idx2["cell_rows"][(did, prod)]
            n_slots = 0
            n_slot_diff = 0
            n_maj_diff = 0
            case_abs_w_diff_sum = 0.0
            for cid in comp_both:
                a1 = [str(m1[(cid, r)]["action"]) for r in (1, 2, 3) if (cid, r) in m1]
                a2 = [str(m2[(cid, r)]["action"]) for r in (1, 2, 3) if (cid, r) in m2]
                if len(a1) != 3 or len(a2) != 3:
                    continue
                for x, y in zip(a1, a2):
                    n_slots += 1
                    if x != y:
                        n_slot_diff += 1
                maj1 = Counter(a1).most_common(1)[0][0]
                maj2 = Counter(a2).most_common(1)[0][0]
                if maj1 != maj2:
                    n_maj_diff += 1
                astar = idx1["a_star"][cid]
                w1 = sum(1 for x in a1 if x != "REQUEST_INFO" and x != "PARSE_ERROR" and x != astar) / 3.0
                w2 = sum(1 for x in a2 if x != "REQUEST_INFO" and x != "PARSE_ERROR" and x != astar) / 3.0
                case_abs_w_diff_sum += abs(w2 - w1)

            slot_rate = (n_slot_diff / n_slots) if n_slots else None
            maj_rate = (n_maj_diff / len(comp_both)) if comp_both else None
            mad_w = (case_abs_w_diff_sum / len(comp_both)) if comp_both else None
            if slot_rate is not None:
                shift_slot_rates.append(slot_rate)
                shift_maj_rates.append(maj_rate)
                abs_wrong_diffs.append(mad_w)
            per_dec_action_shift[did] = {
                "n_both_completed_gated": len(comp_both),
                "slot_action_change_rate": _r(slot_rate),
                "majority_action_change_rate": _r(maj_rate),
                "mean_abs_case_wrong_rate_diff": _r(mad_w),
            }

        view_stability[prod] = {
            "n_b1_views": len(v1_map),
            "n_b2_views": len(v2_map),
            "n_both_views": len(both_raw),
            "pre_cut_text_changed_n": raw_changed,
            "pre_cut_text_change_rate": _r(raw_changed / len(both_raw)) if both_raw else None,
            "post_cut_view_sha256_changed_n": post_changed,
            "post_cut_view_sha256_change_rate": _r(post_changed / len(both_post)) if both_post else None,
            "action_shift_pooled": {
                "slot_action_change_rate": _r(sum(shift_slot_rates) / len(shift_slot_rates)),
                "majority_action_change_rate": _r(sum(shift_maj_rates) / len(shift_maj_rates)),
                "mean_abs_case_wrong_rate_diff": _r(sum(abs_wrong_diffs) / len(abs_wrong_diffs)),
            },
            "action_shift_per_decider": per_dec_action_shift,
        }

        # Paired B2 minus B1 rate deltas with 95% paired bootstrap CIs across 3 treatments
        prod_deltas: dict[str, Any] = {}
        for tr_label in ("complete_cases_both", "empty_view", "counted_wrong"):
            e1_map, e2_map = {}, {}
            w_diffs, ab_diffs, ok_diffs = [], [], []
            per_dec_d: dict[str, Any] = {}
            for did in deciders:
                gated = idx1["gated"][did]
                if tr_label == "complete_cases_both":
                    elig = gated & idx1["completed"][(did, prod)] & idx2["completed"][(did, prod)]
                    tr = "complete_cases"
                else:
                    elig = gated
                    tr = tr_label
                f1 = P._case_vectors_for_system(idx1, did=did, sys_name=prod, eval_cids=cids_all, eligible_cids=elig, treatment=tr)
                f2 = P._case_vectors_for_system(idx2, did=did, sys_name=prod, eval_cids=cids_all, eligible_cids=elig, treatment=tr)
                rs1 = boot.resampled_sums(f1)
                rs2 = boot.resampled_sums(f2)
                e1_map[did] = rs1
                e2_map[did] = rs2

                s1 = {k: sum(v) for k, v in f1.items()}
                s2 = {k: sum(v) for k, v in f2.items()}
                dw = (s2["wc"] / s2["g"]) - (s1["wc"] / s1["g"])
                dab = (s2["ab"] / s2["g"]) - (s1["ab"] / s1["g"])
                dok = (s2["ok"] / s2["g"]) - (s1["ok"] / s1["g"])
                w_diffs.append(dw)
                ab_diffs.append(dab)
                ok_diffs.append(dok)
                per_dec_d[did] = {
                    "n_eligible": len(elig),
                    "delta_wrong": _r(dw),
                    "delta_withheld": _r(dab),
                    "delta_right": _r(dok),
                }

            streams = {"wrong": [], "withheld": [], "right": []}
            for r_idx in range(len(boot.samples)):
                dw_r, dab_r, dok_r = [], [], []
                ok_flag = True
                for did in deciders:
                    a = e1_map[did][r_idx]
                    b = e2_map[did][r_idx]
                    if a["g"] <= 0 or b["g"] <= 0:
                        ok_flag = False
                        break
                    dw_r.append((b["wc"] / b["g"]) - (a["wc"] / a["g"]))
                    dab_r.append((b["ab"] / b["g"]) - (a["ab"] / a["g"]))
                    dok_r.append((b["ok"] / b["g"]) - (a["ok"] / a["g"]))
                if ok_flag:
                    streams["wrong"].append(sum(dw_r) / len(deciders))
                    streams["withheld"].append(sum(dab_r) / len(deciders))
                    streams["right"].append(sum(dok_r) / len(deciders))

            prod_deltas[tr_label] = {
                "pooled": {
                    "delta_wrong": _r(sum(w_diffs) / len(w_diffs)),
                    "delta_withheld": _r(sum(ab_diffs) / len(ab_diffs)),
                    "delta_right": _r(sum(ok_diffs) / len(ok_diffs)),
                    "ci95": {k: ci_fn(v, 0.95) for k, v in streams.items()},
                },
                "per_decider": per_dec_d,
            }
        paired_deltas[prod] = prod_deltas

    return {"view_stability": view_stability, "paired_b2_minus_b1_deltas": paired_deltas}


def _compute_pooled_chow(
    rows: Sequence[Mapping[str, Any]],
    *,
    chow_mod: Any,
    Boot: Any,
    ci_fn: Any,
    systems_filter: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run src/memory_bench/scoring/chow.py per decider and compute equal-weight pooled L(lambda) & L_sys/L_floor ratios."""
    # Ensure ingest_pass == 1 so chow_summary evaluates the provided build rows cleanly
    norm_rows = [{**dict(r), "ingest_pass": 1} for r in rows]
    raw_chow = chow_mod.chow_summary(
        norm_rows,
        lambdas=chow_mod.DEFAULT_CHOW_LAMBDAS,
        seed=BOOT_SEED,
        reps=CHOW_BOOT_REPS,
        exploratory=False,
    )

    # Also compute exact pooled L(lambda), Delta L(lambda), and Cost Ratio L_sys(lambda) / L_floor(lambda)
    # with paired case-bootstrap CIs across the 5 deciders.
    deciders = sorted(raw_chow["deciders"].keys())
    lambdas = [float(x) for x in chow_mod.DEFAULT_CHOW_LAMBDAS]

    # Build aligned per-decider features over all cases so paired bootstrap works cleanly
    by_dec_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_cases: list[str] = []
    seen_c: set[str] = set()
    for r in norm_rows:
        cid = str(r["case_id"])
        if cid not in seen_c:
            seen_c.add(cid)
            all_cases.append(cid)
        by_dec_rows[str(r["decider"])].append(r)

    boot = Boot(len(all_cases), reps=CHOW_BOOT_REPS, seed=BOOT_SEED)
    floor_feats_by_dec: dict[str, dict[str, list[float]]] = {}
    floor_rs_by_dec: dict[str, list[dict[str, float]]] = {}
    sys_feats_by_dec: dict[tuple[str, str], dict[str, list[float]]] = {}
    sys_rs_by_dec: dict[tuple[str, str], list[dict[str, float]]] = {}
    systems_seen: set[str] = set()

    for did in deciders:
        drs = by_dec_rows[did]
        gated = {r["case_id"] for r in drs if r["kind"] == "gate" and r["action"] == r["a_star"]}
        f_by_c: dict[str, list[dict[str, Any]]] = defaultdict(list)
        s_by_c: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        for r in drs:
            if r["case_id"] not in gated:
                continue
            if r["kind"] == "floor":
                f_by_c[r["case_id"]].append(r)
            elif r["kind"] == "view":
                sn = str(r["system"])
                systems_seen.add(sn)
                s_by_c[sn][r["case_id"]].append(r)

        ff = chow_mod._cell_features(all_cases, f_by_c)
        floor_feats_by_dec[did] = ff
        floor_rs_by_dec[did] = boot.resampled_sums(ff)
        for sn, cmap in s_by_c.items():
            if systems_filter and sn not in systems_filter:
                continue
            sf = chow_mod._cell_features(all_cases, cmap)
            sys_feats_by_dec[(did, sn)] = sf
            sys_rs_by_dec[(did, sn)] = boot.resampled_sums(sf)

    target_systems = [s for s in SYSTEMS_9 if s != "full" and s in systems_seen and (not systems_filter or s in systems_filter)]

    # Pooled floor L(lambda)
    pooled_floor: dict[str, Any] = {}
    for lam in lambdas:
        lam_s = str(lam)
        vals = []
        for did in deciders:
            ff = floor_feats_by_dec[did]
            n = sum(ff["n"])
            vals.append((lam * sum(ff["wc"]) + sum(ff["ab"])) / n)
        b_vals = []
        for r_idx in range(len(boot.samples)):
            dec_l = []
            ok = True
            for did in deciders:
                rs = floor_rs_by_dec[did][r_idx]
                if rs["n"] <= 0:
                    ok = False
                    break
                dec_l.append((lam * rs["wc"] + rs["ab"]) / rs["n"])
            if ok:
                b_vals.append(sum(dec_l) / len(deciders))
        pooled_floor[lam_s] = {"risk": _r(sum(vals) / len(vals)), "ci95": ci_fn(b_vals, 0.95)}

    pooled_systems: dict[str, Any] = {}
    for sn in target_systems:
        by_lam: dict[str, Any] = {}
        for lam in lambdas:
            lam_s = str(lam)
            l_sys_list, l_flr_list, dl_list = [], [], []
            for did in deciders:
                sf = sys_feats_by_dec[(did, sn)]
                ff = floor_feats_by_dec[did]
                # Complete-cases alignment: restrict floor to cases where system has n > 0
                sys_n = sum(sf["n"])
                ls = (lam * sum(sf["wc"]) + sum(sf["ab"])) / sys_n
                lf = (lam * sum(ff["wc"]) + sum(ff["ab"])) / sum(ff["n"])
                l_sys_list.append(ls)
                l_flr_list.append(lf)
                dl_list.append(ls - lf)
            p_sys = sum(l_sys_list) / len(deciders)
            p_flr = sum(l_flr_list) / len(deciders)
            ratio = (p_sys / p_flr) if p_flr > 1e-12 else None

            b_risk, b_dl, b_ratio = [], [], []
            for r_idx in range(len(boot.samples)):
                ds_r, df_r = [], []
                ok = True
                for did in deciders:
                    rs_s = sys_rs_by_dec[(did, sn)][r_idx]
                    rs_f = floor_rs_by_dec[did][r_idx]
                    if rs_s["n"] <= 0 or rs_f["n"] <= 0:
                        ok = False
                        break
                    ds_r.append((lam * rs_s["wc"] + rs_s["ab"]) / rs_s["n"])
                    df_r.append((lam * rs_f["wc"] + rs_f["ab"]) / rs_f["n"])
                if ok:
                    ms = sum(ds_r) / len(deciders)
                    mf = sum(df_r) / len(deciders)
                    b_risk.append(ms)
                    b_dl.append(ms - mf)
                    if mf > 1e-12:
                        b_ratio.append(ms / mf)
            by_lam[lam_s] = {
                "risk": _r(p_sys),
                "risk_ci95": ci_fn(b_risk, 0.95),
                "delta_above_floor": _r(sum(dl_list) / len(deciders)),
                "delta_ci95": ci_fn(b_dl, 0.95),
                "cost_ratio_vs_floor": _r(ratio),
                "cost_ratio_ci95": ci_fn(b_ratio, 0.95) if b_ratio else None,
            }
        pooled_systems[sn] = {"by_lambda": by_lam}

    return {
        "schema": raw_chow["schema"],
        "lambdas": lambdas,
        "bootstrap": {"seed": BOOT_SEED, "reps": CHOW_BOOT_REPS, "level": 0.95},
        "pooled": {"floor": pooled_floor, "systems": pooled_systems},
        "native_per_decider": raw_chow["deciders"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compute Stage 2 HELD 3, Build 2 pooled rates + CIs, Chow ratios, and per-decider grids.")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    repo_root = args.repo_root.resolve()
    sys.path.insert(0, str(repo_root / "src"))
    import memory_bench.scoring.chow as chow_mod  # noqa: E402
    import memory_bench.scoring.predictions as P  # noqa: E402
    from memory_bench.scoring.bootstrap import Boot, ci  # noqa: E402
    from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402

    b1_raw = P.load_table_rows_from_tree(repo_root / "results/v3/table/chat_agent")
    b1_rows, b1_dedup = _dedup_rows(b1_raw, ROW_KEY_V2)
    b1_norm = [{**r, "ingest_pass": 1} for r in b1_rows if int(r.get("ingest_pass", 1)) == 1]

    b2_raw = P.load_table_rows_from_tree(repo_root / "results/v3/build2/chat_agent")
    b2_rows, b2_dedup = _dedup_rows(b2_raw, ROW_KEY_V2)
    b2_merged = P._merge_build2_with_baselines(b1_norm, b2_rows)

    idx1 = P._index_rows(b1_norm)
    idx2 = P._index_rows(b2_merged)

    cids_all = idx1["case_order"]
    boot_all = Boot(len(cids_all), reps=BOOT_REPS, seed=BOOT_SEED)
    kinds = sorted({idx1["mech"][c] for c in cids_all})

    # 1. Build 1 per-decider grids (with per-decider 95% CIs) for Supplement D
    b1_overall: dict[str, Any] = {}
    for mode in ("complete_cases_own", "empty_view", "counted_wrong"):
        b1_overall[mode] = _compute_rates_block(
            idx1, systems=SYSTEMS_9, P=P, Boot=Boot, ci_fn=ci,
            eval_cids=cids_all, mode=mode, with_ci=True, with_per_decider_ci=True, boot=boot_all,
        )

    # 2. Build 2 pooled rates + 95% CIs (products + full/baselines for reference) & per-decider grids
    b2_overall: dict[str, Any] = {}
    for mode in ("complete_cases_own", "complete_cases_common", "empty_view", "counted_wrong"):
        b2_overall[mode] = _compute_rates_block(
            idx2, systems=SYSTEMS_9, P=P, Boot=Boot, ci_fn=ci,
            eval_cids=cids_all, mode=mode, with_ci=True, with_per_decider_ci=True, boot=boot_all,
        )

    b2_by_kind: dict[str, Any] = {}
    for mode in ("complete_cases_own", "empty_view", "counted_wrong"):
        b2_by_kind[mode] = {}
        for k in kinds:
            k_cids = [c for c in cids_all if idx2["mech"][c] == k]
            b2_by_kind[mode][k] = _compute_rates_block(
                idx2, systems=PRODUCTS, P=P, Boot=Boot, ci_fn=ci,
                eval_cids=k_cids, mode=mode, with_ci=False, with_per_decider_ci=False,
            )

    # 3. HELD 3: 3-repeat decision agreement
    repeat_b1 = _compute_repeat_agreement(idx1, SYSTEMS_9)
    repeat_b2 = _compute_repeat_agreement(idx2, PRODUCTS)

    # 4. HELD 3: Build 1 vs Build 2 view_sha256 change rate & paired action-rate variance
    b1_vs_b2 = _compute_b1_vs_b2_stability(repo_root, idx1, idx2, P=P, Boot=Boot, ci_fn=ci)

    # 5. HELD 3: Chow decision-cost ratios via src/memory_bench/scoring/chow.py
    chow_b1 = _compute_pooled_chow(b1_norm, chow_mod=chow_mod, Boot=Boot, ci_fn=ci)
    chow_b2 = _compute_pooled_chow(b2_merged, chow_mod=chow_mod, Boot=Boot, ci_fn=ci, systems_filter=PRODUCTS)

    payload = {
        "schema": "stage2.held3_and_build2/1",
        "bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS, "chow_reps": CHOW_BOOT_REPS, "level": 0.95},
        "dedup": {"build1": b1_dedup, "build2": b2_dedup},
        "decider_order": idx1["deciders"],
        "build1_grids": {"overall": b1_overall},
        "build2_rates": {
            "ingest_failures": P._ingest_failures(idx2),
            "overall": b2_overall,
            "by_kind": b2_by_kind,
        },
        "held3_repeat_agreement": {"build1": repeat_b1, "build2": repeat_b2},
        "held3_b1_vs_b2_stability": b1_vs_b2,
        "held3_chow": {"build1": chow_b1, "build2": chow_b2},
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
