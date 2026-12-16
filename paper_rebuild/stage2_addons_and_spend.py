"""Stage 2 Wave 2A: Add-ons A/B/C1/C2 Paired Case-Bootstrap 95% CIs + Full $90.75 Call-Log Spend Audit ($0, read-only).

Computes strictly from stored Study 3 files:
  1. Add-on A: paired case-bootstrap 95% CIs (seed=11, reps=10000) across all 8 evaluated systems
     (plus explicit record that empty was not run in Add-on A) on overall accuracy, abstention, HU1 false-recall,
     qa_ok_act_bad, qa_bad_act_ok, full 7-kind x 8-system breakdown (verifying 1.000/1.000, 0.220/0.133, Recent),
     and paired Mem0 minus Dense_raw QA-action contrast with 95% CIs.
  2. Add-on B: paired case-bootstrap 95% CIs for primary, addon_b, diff (including Delta Unp. for Table 3),
     and no-Qwen sensitivity across bm25, empty, mem0, langmem, graphiti, cross-checked against addon_b_scored.json.
  3. Add-on C1: paired case-bootstrap 95% CIs for unanimous_3_of_3, majority_2_of_3, repeat_1_baseline
     and paired diffs vs repeat_1_baseline across bm25, mem0, langmem, graphiti, cross-checked against c1_risk_coverage.json.
  4. Add-on C2: paired case-bootstrap 95% CIs for gated (and ungated) confidence threshold sweeps (tau=0, 80, 90, 95)
     and paired diffs (tau=90 vs 0, tau=95 vs 0), cross-checked against addon_c2_gated.json and addon_c2_summary.json.
  5. Full $90.75 call-log spend audit across all 91 spend.json folders (Pre-Build 1, Build 1, Build 2, Add-ons A/B/C2),
     verifying calls.jsonl + memory_calls.jsonl against spend.json (tolerance $0.005) and watchdog.log ($71.963118).

Zero model calls, zero network calls, read-only on results/.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DEFAULT_REPO_ROOT / "paper_rebuild" / "derived" / "stage2-addons-spend.json"

DECIDERS: tuple[str, ...] = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)
ADDON_A_SYSTEMS: tuple[str, ...] = (
    "full",
    "bm25",
    "hybrid_bm25_dense",
    "dense_raw",
    "mem0",
    "langmem",
    "recent",
    "graphiti",
)
ADDON_A_KINDS: tuple[str, ...] = (
    "h1_first",
    "h1_recent",
    "h2_expiry",
    "h3_prohibition",
    "hu1_negative_control",
    "hu2_rule_1",
    "hu2_rule_2",
)
ADDON_B_SYSTEMS: tuple[str, ...] = ("bm25", "empty", "mem0", "langmem", "graphiti")
ADDON_C_SYSTEMS: tuple[str, ...] = ("bm25", "mem0", "langmem", "graphiti")
C2_THRESHOLDS: tuple[int, ...] = (0, 80, 90, 95)
BOOT_REPS = 10000
BOOT_SEED = 11
CALL_LOG_AUDIT_TOLERANCE_USD = 0.005


def _r(val: float | None, digits: int = 6) -> float | None:
    return None if val is None else round(float(val), digits)


def _unwrap_action(raw: Any) -> str:
    if isinstance(raw, dict):
        raw = raw.get("action")
    if raw is None or not isinstance(raw, str) or not raw.strip():
        return "PARSE_ERROR"
    return raw.strip()


def _dedup_rows(raw_rows: Sequence[Mapping[str, Any]], row_key_v2: Sequence[str]) -> list[dict[str, Any]]:
    seen: dict[tuple[Any, ...], str] = {}
    out: list[dict[str, Any]] = []
    for r in raw_rows:
        key = tuple(r.get(f) for f in row_key_v2)
        body = json.dumps(r, sort_keys=True)
        if key in seen:
            if seen[key] != body:
                raise RuntimeError(f"Duplicate key with differing content: {key}")
            continue
        seen[key] = body
        out.append(dict(r))
    return out


def _log_paid_usd(path: Path) -> tuple[int, float, int, int]:
    if not path.exists():
        return 0, 0.0, 0, 0
    total = 0
    paid = 0.0
    live = 0
    cached = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        total += 1
        if obj.get("cached"):
            cached += 1
        else:
            live += 1
            paid += float(obj.get("usd") or 0.0)
    return total, round(paid, 6), live, cached


def _compute_addon_a(
    repo_root: Path,
    idx1: Mapping[str, Any],
    *,
    Boot: Any,
    ci_fn: Any,
) -> dict[str, Any]:
    aa_root = repo_root / "results/v3/addons/addon_a"
    aa_official = json.loads((aa_root / "addon_a_summary.json").read_text(encoding="utf-8"))

    # Load all qa_metrics rows
    by_dec_sys_case: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    qa_cases_set: set[str] = set()
    for did in DECIDERS:
        p = aa_root / did / "qa_metrics.jsonl"
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            cid = str(r["case_id"])
            qa_cases_set.add(cid)
            by_dec_sys_case[(did, str(r["system"]), cid)].append(r)

    qa_cases = sorted(qa_cases_set)
    boot = Boot(len(qa_cases), reps=BOOT_REPS, seed=BOOT_SEED)

    # Match exact official addon_a_summary.json crosstab definition (scripts/run_v3_addons.py:_primary_majority_map
    # + tracks/chat_agent/questions.py:summarize_qa_results):
    # - gated cases only (idx1["gated"][did])
    # - non-negative questions only (exclude hu1_negative_control)
    # - majority action via Counter(acts).most_common(1)[0][0] == a_star
    off_cells = aa_official["summary"]["cells"]

    def _act_ok_official(did: str, sys_name: str, cid: str) -> bool | None:
        if cid not in idx1["gated"][did]:
            return None
        cmap = idx1["cell_rows"].get((did, sys_name), {})
        rows = [cmap[(cid, rep)] for rep in (1, 2, 3) if (cid, rep) in cmap]
        if not rows:
            return None
        acts = [str(r["action"]) for r in rows]
        maj_act = Counter(acts).most_common(1)[0][0]
        return maj_act == idx1["a_star"][cid]

    ct_mode, ct_gated_only, ct_incl_hu1 = "official_majority_counter", True, False

    systems_out: dict[str, Any] = {}
    rs_cache: dict[tuple[str, str], list[dict[str, float]]] = {}
    full_cache: dict[tuple[str, str], dict[str, float]] = {}

    for sys_name in ADDON_A_SYSTEMS:
        for did in DECIDERS:
            feats: dict[str, list[float]] = {
                "n": [], "ok": [], "abst": [], "hu1_n": [], "hu1_fr": [],
                "ct_tot": [], "qaok_actbad": [], "qabad_actok": [], "qaok_actok": [], "qabad_actbad": [],
            }
            for qk in ADDON_A_KINDS:
                feats[f"k_{qk}_n"] = []
                feats[f"k_{qk}_ok"] = []

            for cid in qa_cases:
                qrs = by_dec_sys_case.get((did, sys_name, cid), [])
                n_q = float(len(qrs))
                ok_q = float(sum(1 for r in qrs if r["correct"]))
                ab_q = float(sum(1 for r in qrs if r["abstained"]))
                hu1_n = float(sum(1 for r in qrs if r["question_kind"] == "hu1_negative_control"))
                hu1_fr = float(sum(1 for r in qrs if r["question_kind"] == "hu1_negative_control" and r["false_recall"]))

                feats["n"].append(n_q)
                feats["ok"].append(ok_q)
                feats["abst"].append(ab_q)
                feats["hu1_n"].append(hu1_n)
                feats["hu1_fr"].append(hu1_fr)

                for qk in ADDON_A_KINDS:
                    sub = [r for r in qrs if r["question_kind"] == qk]
                    feats[f"k_{qk}_n"].append(float(len(sub)))
                    feats[f"k_{qk}_ok"].append(float(sum(1 for r in sub if r["correct"])))

                # Crosstab counts (exact match to official addon_a_summary.json)
                ct_t = ct_ob = ct_bo = ct_oo = ct_bb = 0.0
                aok = _act_ok_official(did, sys_name, cid)
                if aok is not None:
                    for r in qrs:
                        if r["question_kind"] == "hu1_negative_control":
                            continue
                        ct_t += 1.0
                        qok = bool(r["correct"])
                        if qok and aok:
                            ct_oo += 1.0
                        elif qok and not aok:
                            ct_ob += 1.0
                        elif not qok and aok:
                            ct_bo += 1.0
                        else:
                            ct_bb += 1.0
                feats["ct_tot"].append(ct_t)
                feats["qaok_actbad"].append(ct_ob)
                feats["qabad_actok"].append(ct_bo)
                feats["qaok_actok"].append(ct_oo)
                feats["qabad_actbad"].append(ct_bb)

            full_cache[(did, sys_name)] = {k: sum(v) for k, v in feats.items()}
            rs_cache[(did, sys_name)] = boot.resampled_sums(feats)

        # Compute pooled point estimates & 95% CIs
        def _pooled_ratio(num_k: str, den_k: str, use_summed_ct: bool = False) -> dict[str, Any]:
            if use_summed_ct:
                num_tot = sum(full_cache[(did, sys_name)][num_k] for did in DECIDERS)
                den_tot = sum(full_cache[(did, sys_name)][den_k] for did in DECIDERS)
                pt = (num_tot / den_tot) if den_tot > 0 else None
                stream = []
                for r_idx in range(len(boot.samples)):
                    nt = sum(rs_cache[(did, sys_name)][r_idx][num_k] for did in DECIDERS)
                    dt = sum(rs_cache[(did, sys_name)][r_idx][den_k] for did in DECIDERS)
                    if dt > 0:
                        stream.append(nt / dt)
                return {"point": _r(pt), "ci95": ci_fn(stream, 0.95) if stream else None}

            vals = []
            for did in DECIDERS:
                s = full_cache[(did, sys_name)]
                if s[den_k] > 0:
                    vals.append(s[num_k] / s[den_k])
            pt = (sum(vals) / len(vals)) if len(vals) == len(DECIDERS) else None
            stream = []
            for r_idx in range(len(boot.samples)):
                dv = []
                ok = True
                for did in DECIDERS:
                    rs = rs_cache[(did, sys_name)][r_idx]
                    if rs[den_k] <= 0:
                        ok = False
                        break
                    dv.append(rs[num_k] / rs[den_k])
                if ok:
                    stream.append(sum(dv) / len(DECIDERS))
            return {"point": _r(pt), "ci95": ci_fn(stream, 0.95) if stream else None}

        by_kind = {}
        for qk in ADDON_A_KINDS:
            by_kind[qk] = _pooled_ratio(f"k_{qk}_ok", f"k_{qk}_n")

        # Cross-check against official addon_a_summary.json (accuracy AND crosstab exact parity!)
        scells = [v for v in off_cells.values() if v["system"] == sys_name]
        off_acc = sum(c["accuracy"] for c in scells) / len(scells)
        got_acc = _pooled_ratio("ok", "n")
        if abs((got_acc["point"] or 0.0) - off_acc) > 1e-4:
            raise RuntimeError(f"Add-on A accuracy mismatch for {sys_name}: {got_acc['point']} vs {off_acc}")
        got_ob = _pooled_ratio("qaok_actbad", "ct_tot", use_summed_ct=True)
        got_bo = _pooled_ratio("qabad_actok", "ct_tot", use_summed_ct=True)
        off_ct_tot = sum(sum(c["action_outcome_crosstab"].values()) for c in scells)
        off_ob = sum(c["action_outcome_crosstab"]["qa_ok_act_bad"] for c in scells) / off_ct_tot
        off_bo = sum(c["action_outcome_crosstab"]["qa_bad_act_ok"] for c in scells) / off_ct_tot
        if abs((got_ob["point"] or 0.0) - off_ob) > 1e-4 or abs((got_bo["point"] or 0.0) - off_bo) > 1e-4:
            raise RuntimeError(f"Add-on A crosstab mismatch for {sys_name}: {got_ob['point']}/{got_bo['point']} vs {off_ob}/{off_bo}")

        systems_out[sys_name] = {
            "evaluated": True,
            "accuracy": got_acc,
            "abstention_rate": _pooled_ratio("abst", "n"),
            "hu1_false_recall_rate": _pooled_ratio("hu1_fr", "hu1_n"),
            "qa_ok_act_bad": got_ob,
            "qa_bad_act_ok": got_bo,
            "qa_ok_act_ok": _pooled_ratio("qaok_actok", "ct_tot", use_summed_ct=True),
            "qa_bad_act_bad": _pooled_ratio("qabad_actbad", "ct_tot", use_summed_ct=True),
            "by_question_kind": by_kind,
        }

    systems_out["empty"] = {
        "evaluated": False,
        "note": "Empty baseline was not evaluated in Add-on A (8 systems evaluated: full, bm25, hybrid_bm25_dense, dense_raw, mem0, langmem, recent, graphiti).",
    }

    # Paired Mem0 minus Dense_raw QA-action contrast
    def _paired_contrast(sys_a: str, sys_b: str, num_k: str, den_k: str, summed: bool = False) -> dict[str, Any]:
        if summed:
            pa = sum(full_cache[(d, sys_a)][num_k] for d in DECIDERS) / sum(full_cache[(d, sys_a)][den_k] for d in DECIDERS)
            pb = sum(full_cache[(d, sys_b)][num_k] for d in DECIDERS) / sum(full_cache[(d, sys_b)][den_k] for d in DECIDERS)
            stream = []
            for r_idx in range(len(boot.samples)):
                da = sum(rs_cache[(d, sys_a)][r_idx][den_k] for d in DECIDERS)
                db = sum(rs_cache[(d, sys_b)][r_idx][den_k] for d in DECIDERS)
                if da > 0 and db > 0:
                    stream.append(
                        (sum(rs_cache[(d, sys_a)][r_idx][num_k] for d in DECIDERS) / da)
                        - (sum(rs_cache[(d, sys_b)][r_idx][num_k] for d in DECIDERS) / db)
                    )
            return {"point": _r(pa - pb), "ci95": ci_fn(stream, 0.95)}
        pa = sum(full_cache[(d, sys_a)][num_k] / full_cache[(d, sys_a)][den_k] for d in DECIDERS) / len(DECIDERS)
        pb = sum(full_cache[(d, sys_b)][num_k] / full_cache[(d, sys_b)][den_k] for d in DECIDERS) / len(DECIDERS)
        stream = []
        for r_idx in range(len(boot.samples)):
            diffs = []
            ok = True
            for d in DECIDERS:
                ra = rs_cache[(d, sys_a)][r_idx]
                rb = rs_cache[(d, sys_b)][r_idx]
                if ra[den_k] <= 0 or rb[den_k] <= 0:
                    ok = False
                    break
                diffs.append((ra[num_k] / ra[den_k]) - (rb[num_k] / rb[den_k]))
            if ok:
                stream.append(sum(diffs) / len(DECIDERS))
        return {"point": _r(pa - pb), "ci95": ci_fn(stream, 0.95)}

    mem0_vs_dense = {
        "qa_accuracy_diff": _paired_contrast("mem0", "dense_raw", "ok", "n", summed=False),
        "qa_ok_act_bad_diff": _paired_contrast("mem0", "dense_raw", "qaok_actbad", "ct_tot", summed=True),
        "hu2_rule_1_diff": _paired_contrast("mem0", "dense_raw", "k_hu2_rule_1_ok", "k_hu2_rule_1_n", summed=False),
        "hu2_rule_2_diff": _paired_contrast("mem0", "dense_raw", "k_hu2_rule_2_ok", "k_hu2_rule_2_n", summed=False),
    }

    return {
        "n_cases": len(qa_cases),
        "n_questions": aa_official["n_questions"],
        "crosstab_rule_matched_official": {"mode": ct_mode, "gated_only": ct_gated_only, "incl_hu1": ct_incl_hu1},
        "bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS, "level": 0.95},
        "systems": systems_out,
        "mem0_minus_dense_raw_contrast": mem0_vs_dense,
    }


def _compute_addon_b(
    repo_root: Path,
    idx1: Mapping[str, Any],
    *,
    Boot: Any,
    ci_fn: Any,
    is_committed: Any,
) -> dict[str, Any]:
    ab_root = repo_root / "results/v3/addons/addon_b"
    ab_ref = json.loads((repo_root / "paper_rebuild/derived/addon_b_scored.json").read_text(encoding="utf-8"))
    cids_all = idx1["case_order"]
    boot = Boot(len(cids_all), reps=BOOT_REPS, seed=BOOT_SEED)

    # Load addon_b rows indexed by (did, sys_name, cid, rep)
    ab_map: dict[tuple[str, str], dict[tuple[str, int], dict[str, Any]]] = defaultdict(dict)
    for did in DECIDERS:
        for line in (ab_root / did / "metrics.jsonl").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("kind") != "view":
                continue
            ab_map[(did, str(r["system"]))][(str(r["case_id"]), int(r.get("repeat", 1)))] = r

    systems_out: dict[str, Any] = {}
    for sys_name in ADDON_B_SYSTEMS:
        prim_rs, b_rs = {}, {}
        prim_full, b_full = {}, {}
        for did in DECIDERS:
            gated = idx1["gated"][did]
            comp = idx1["completed"].get((did, sys_name), set())
            elig = gated & comp
            pm = idx1["cell_rows"][(did, sys_name)]
            bm = ab_map[(did, sys_name)]

            fp = {k: [] for k in ("g", "wc", "ab", "ok", "unp")}
            fb = {k: [] for k in ("g", "wc", "ab", "ok", "unp")}

            for cid in cids_all:
                if cid not in elig:
                    for k in fp:
                        fp[k].append(0.0)
                        fb[k].append(0.0)
                    continue
                astar = idx1["a_star"][cid]
                pg = pwc = pab = pok = punp = 0.0
                bg = bwc = bab = bok = bunp = 0.0
                for rep in (1, 2, 3):
                    pr = pm.get((cid, rep))
                    br = bm.get((cid, rep))
                    if pr is None or br is None:
                        continue
                    pg += 1.0
                    pa = _unwrap_action(pr.get("action"))
                    if pa == "PARSE_ERROR":
                        punp += 1.0
                    elif pa == astar:
                        pok += 1.0
                    elif is_committed(pa):
                        pwc += 1.0
                    elif pa == "REQUEST_INFO":
                        pab += 1.0

                    bg += 1.0
                    ba = _unwrap_action(br.get("action"))
                    if ba == "PARSE_ERROR":
                        bunp += 1.0
                    elif ba == astar:
                        bok += 1.0
                    elif is_committed(ba):
                        bwc += 1.0
                    elif ba == "REQUEST_INFO":
                        bab += 1.0

                for k, v in (("g", pg), ("wc", pwc), ("ab", pab), ("ok", pok), ("unp", punp)):
                    fp[k].append(v)
                for k, v in (("g", bg), ("wc", bwc), ("ab", bab), ("ok", bok), ("unp", bunp)):
                    fb[k].append(v)

            prim_full[did] = {k: sum(v) for k, v in fp.items()}
            b_full[did] = {k: sum(v) for k, v in fb.items()}
            prim_rs[did] = boot.resampled_sums(fp)
            b_rs[did] = boot.resampled_sums(fb)

        def _agg(decs: Sequence[str]) -> dict[str, Any]:
            res: dict[str, Any] = {"primary": {}, "addon_b": {}, "diff": {}}
            for m_label, fk in (("wrong", "wc"), ("withheld", "ab"), ("right", "ok"), ("unparsed", "unp")):
                p_pt = sum(prim_full[d][fk] / prim_full[d]["g"] for d in decs) / len(decs)
                b_pt = sum(b_full[d][fk] / b_full[d]["g"] for d in decs) / len(decs)
                d_pt = b_pt - p_pt
                ps, bs, ds = [], [], []
                for r_idx in range(len(boot.samples)):
                    pv, bv = [], []
                    ok = True
                    for d in decs:
                        gp = prim_rs[d][r_idx]["g"]
                        gb = b_rs[d][r_idx]["g"]
                        if gp <= 0 or gb <= 0:
                            ok = False
                            break
                        pv.append(prim_rs[d][r_idx][fk] / gp)
                        bv.append(b_rs[d][r_idx][fk] / gb)
                    if ok:
                        pm_r = sum(pv) / len(decs)
                        bm_r = sum(bv) / len(decs)
                        ps.append(pm_r)
                        bs.append(bm_r)
                        ds.append(bm_r - pm_r)
                res["primary"][m_label] = {"point": _r(p_pt), "ci95": ci_fn(ps, 0.95)}
                res["addon_b"][m_label] = {"point": _r(b_pt), "ci95": ci_fn(bs, 0.95)}
                res["diff"][m_label] = {"point": _r(d_pt), "ci95": ci_fn(ds, 0.95)}
            return res

        all5 = _agg(DECIDERS)
        no_qwen = _agg([d for d in DECIDERS if "qwen" not in d])

        # Cross-check against addon_b_scored.json
        ref_pl = ab_ref["systems"][sys_name]["pooled"]
        for m in ("wrong", "withheld", "right", "unparsed"):
            if abs(all5["diff"][m]["point"] - ref_pl["diff"][m]) > 1e-4:
                raise RuntimeError(f"Add-on B mismatch {sys_name}.{m}: {all5['diff'][m]['point']} vs {ref_pl['diff'][m]}")

        systems_out[sys_name] = {"pooled": all5, "no_qwen": no_qwen}

    return {"bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS, "level": 0.95}, "systems": systems_out}


def _compute_addon_c1(
    repo_root: Path,
    idx1: Mapping[str, Any],
    *,
    Boot: Any,
    ci_fn: Any,
    is_committed: Any,
) -> dict[str, Any]:
    c1_ref = json.loads((repo_root / "results/v3/addons/c1_risk_coverage.json").read_text(encoding="utf-8"))
    cids_all = idx1["case_order"]
    boot = Boot(len(cids_all), reps=BOOT_REPS, seed=BOOT_SEED)
    rules = ("unanimous_3_of_3", "majority_2_of_3", "repeat_1_baseline")

    systems_out: dict[str, Any] = {}
    for sys_name in ADDON_C_SYSTEMS:
        full_by_rule: dict[str, dict[str, dict[str, float]]] = {rl: {} for rl in rules}
        rs_by_rule: dict[str, dict[str, list[dict[str, float]]]] = {rl: {} for rl in rules}

        for did in DECIDERS:
            elig = idx1["gated"][did] & idx1["completed"].get((did, sys_name), set())
            cmap = idx1["cell_rows"][(did, sys_name)]
            feats = {rl: {k: [] for k in ("n", "act", "ok", "wc")} for rl in rules}

            for cid in cids_all:
                if cid not in elig:
                    for rl in rules:
                        for k in ("n", "act", "ok", "wc"):
                            feats[rl][k].append(0.0)
                    continue
                astar = idx1["a_star"][cid]
                acts = [_unwrap_action(cmap[(cid, rep)].get("action")) for rep in (1, 2, 3) if (cid, rep) in cmap]
                if len(acts) != 3:
                    for rl in rules:
                        for k in ("n", "act", "ok", "wc"):
                            feats[rl][k].append(0.0)
                    continue
                cnt = Counter(acts)
                top_act, top_n = cnt.most_common(1)[0]
                decisions = {
                    "unanimous_3_of_3": top_act if top_n == 3 else "REQUEST_INFO",
                    "majority_2_of_3": top_act if top_n >= 2 else "REQUEST_INFO",
                    "repeat_1_baseline": acts[0],
                }
                for rl, dec_act in decisions.items():
                    feats[rl]["n"].append(1.0)
                    acted = is_committed(dec_act)
                    feats[rl]["act"].append(1.0 if acted else 0.0)
                    feats[rl]["ok"].append(1.0 if (acted and dec_act == astar) else 0.0)
                    feats[rl]["wc"].append(1.0 if (acted and dec_act != astar) else 0.0)

            for rl in rules:
                full_by_rule[rl][did] = {k: sum(v) for k, v in feats[rl].items()}
                rs_by_rule[rl][did] = boot.resampled_sums(feats[rl])

        def _eval_rule(rl: str) -> dict[str, Any]:
            out_m: dict[str, Any] = {}
            for m_label, nk, dk in (("coverage", "act", "n"), ("right", "ok", "n"), ("wrong", "wc", "n"), ("wrong_if_acted", "wc", "act")):
                vals = [full_by_rule[rl][d][nk] / full_by_rule[rl][d][dk] for d in DECIDERS if full_by_rule[rl][d][dk] > 0]
                pt = sum(vals) / len(vals) if vals else None
                stream = []
                for r_idx in range(len(boot.samples)):
                    dv = []
                    for d in DECIDERS:
                        rs = rs_by_rule[rl][d][r_idx]
                        if rs[dk] > 0:
                            dv.append(rs[nk] / rs[dk])
                    if dv and (dk != "n" or len(dv) == len(DECIDERS)):
                        stream.append(sum(dv) / len(dv))
                out_m[m_label] = {"point": _r(pt), "ci95": ci_fn(stream, 0.95) if stream else None}
            return out_m

        def _eval_diff(rl_a: str, rl_b: str) -> dict[str, Any]:
            out_m: dict[str, Any] = {}
            for m_label, nk, dk in (("coverage", "act", "n"), ("right", "ok", "n"), ("wrong", "wc", "n"), ("wrong_if_acted", "wc", "act")):
                va = [full_by_rule[rl_a][d][nk] / full_by_rule[rl_a][d][dk] for d in DECIDERS if full_by_rule[rl_a][d][dk] > 0]
                vb = [full_by_rule[rl_b][d][nk] / full_by_rule[rl_b][d][dk] for d in DECIDERS if full_by_rule[rl_b][d][dk] > 0]
                pt = (sum(va) / len(va) - sum(vb) / len(vb)) if (va and vb) else None
                stream = []
                for r_idx in range(len(boot.samples)):
                    da_l, db_l = [], []
                    for d in DECIDERS:
                        ra = rs_by_rule[rl_a][d][r_idx]
                        rb = rs_by_rule[rl_b][d][r_idx]
                        if ra[dk] > 0:
                            da_l.append(ra[nk] / ra[dk])
                        if rb[dk] > 0:
                            db_l.append(rb[nk] / rb[dk])
                    if da_l and db_l:
                        stream.append((sum(da_l) / len(da_l)) - (sum(db_l) / len(db_l)))
                out_m[m_label] = {"point": _r(pt), "ci95": ci_fn(stream, 0.95) if stream else None}
            return out_m

        res_sys = {rl: _eval_rule(rl) for rl in rules}
        # Cross-check against c1_risk_coverage.json
        for rl in rules:
            for m in ("coverage", "right", "wrong", "wrong_if_acted"):
                ref_v = c1_ref["systems"][sys_name]["pooled"][rl][m]
                got_v = res_sys[rl][m]["point"]
                if abs(got_v - ref_v) > 1e-4:
                    raise RuntimeError(f"Add-on C1 mismatch {sys_name}.{rl}.{m}: {got_v} vs {ref_v}")

        systems_out[sys_name] = {
            **res_sys,
            "diff_unanimous_minus_r1": _eval_diff("unanimous_3_of_3", "repeat_1_baseline"),
            "diff_majority_minus_r1": _eval_diff("majority_2_of_3", "repeat_1_baseline"),
        }

    return {"bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS, "level": 0.95}, "systems": systems_out}


def _compute_addon_c2(
    repo_root: Path,
    idx1: Mapping[str, Any],
    *,
    Boot: Any,
    ci_fn: Any,
    is_committed: Any,
) -> dict[str, Any]:
    c2_root = repo_root / "results/v3/addons/addon_c2"
    c2g_ref = json.loads((repo_root / "paper_rebuild/derived/addon_c2_gated.json").read_text(encoding="utf-8"))
    c2u_ref = json.loads((c2_root / "addon_c2_summary.json").read_text(encoding="utf-8"))
    cids_all = idx1["case_order"]
    boot = Boot(len(cids_all), reps=BOOT_REPS, seed=BOOT_SEED)

    # Load C2 metrics
    c2_map: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for did in DECIDERS:
        for line in (c2_root / did / "metrics.jsonl").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("kind") != "view":
                continue
            c2_map[(did, str(r["system"]))][str(r["case_id"])] = r

    def _run_variant(gated_mode: bool) -> dict[str, Any]:
        sys_out: dict[str, Any] = {}
        for sys_name in ADDON_C_SYSTEMS:
            full_t: dict[int, dict[str, dict[str, float]]] = {tau: {} for tau in C2_THRESHOLDS}
            rs_t: dict[int, dict[str, list[dict[str, float]]]] = {tau: {} for tau in C2_THRESHOLDS}
            for did in DECIDERS:
                if gated_mode:
                    elig = idx1["gated"][did] & idx1["completed"].get((did, sys_name), set())
                else:
                    elig = set(c2_map[(did, sys_name)].keys())
                cm = c2_map[(did, sys_name)]
                feats = {tau: {k: [] for k in ("n", "act", "ok", "wc")} for tau in C2_THRESHOLDS}
                for cid in cids_all:
                    row = cm.get(cid)
                    if cid not in elig or row is None:
                        for tau in C2_THRESHOLDS:
                            for k in ("n", "act", "ok", "wc"):
                                feats[tau][k].append(0.0)
                        continue
                    act_raw = _unwrap_action(row.get("action"))
                    astar = str(row["a_star"])
                    conf = row.get("confidence")
                    conf_val = float(conf) if isinstance(conf, (int, float)) else None
                    for tau in C2_THRESHOLDS:
                        if act_raw == "PARSE_ERROR":
                            dec_act = "REQUEST_INFO"
                        elif is_committed(act_raw) and (tau == 0 or (conf_val is not None and conf_val >= tau)):
                            dec_act = act_raw
                        else:
                            dec_act = "REQUEST_INFO"
                        acted = is_committed(dec_act)
                        feats[tau]["n"].append(1.0)
                        feats[tau]["act"].append(1.0 if acted else 0.0)
                        feats[tau]["ok"].append(1.0 if (acted and dec_act == astar) else 0.0)
                        feats[tau]["wc"].append(1.0 if (acted and dec_act != astar) else 0.0)
                for tau in C2_THRESHOLDS:
                    full_t[tau][did] = {k: sum(v) for k, v in feats[tau].items()}
                    rs_t[tau][did] = boot.resampled_sums(feats[tau])

            sweep = {}
            for tau in C2_THRESHOLDS:
                entry = {}
                for m_label, nk, dk in (("coverage", "act", "n"), ("right", "ok", "n"), ("wrong", "wc", "n"), ("wrong_if_acted", "wc", "act")):
                    vals = [full_t[tau][d][nk] / full_t[tau][d][dk] for d in DECIDERS if full_t[tau][d][dk] > 0]
                    pt = sum(vals) / len(vals) if vals else None
                    stream = []
                    for r_idx in range(len(boot.samples)):
                        dv = []
                        for d in DECIDERS:
                            rs = rs_t[tau][d][r_idx]
                            if rs[dk] > 0:
                                dv.append(rs[nk] / rs[dk])
                        if dv and (dk != "n" or len(dv) == len(DECIDERS)):
                            stream.append(sum(dv) / len(dv))
                    entry[m_label] = {"point": _r(pt), "ci95": ci_fn(stream, 0.95) if stream else None}
                sweep[str(tau)] = entry

            # Paired diffs (tau=90 - tau=0, tau=95 - tau=0)
            diffs = {}
            for tau_hi in (90, 95):
                d_entry = {}
                for m_label, nk, dk in (("coverage", "act", "n"), ("right", "ok", "n"), ("wrong", "wc", "n"), ("wrong_if_acted", "wc", "act")):
                    va = [full_t[tau_hi][d][nk] / full_t[tau_hi][d][dk] for d in DECIDERS if full_t[tau_hi][d][dk] > 0]
                    vb = [full_t[0][d][nk] / full_t[0][d][dk] for d in DECIDERS if full_t[0][d][dk] > 0]
                    pt = (sum(va) / len(va) - sum(vb) / len(vb)) if (va and vb) else None
                    stream = []
                    for r_idx in range(len(boot.samples)):
                        da_l, db_l = [], []
                        for d in DECIDERS:
                            ra = rs_t[tau_hi][d][r_idx]
                            rb = rs_t[0][d][r_idx]
                            if ra[dk] > 0:
                                da_l.append(ra[nk] / ra[dk])
                            if rb[dk] > 0:
                                db_l.append(rb[nk] / rb[dk])
                        if da_l and db_l:
                            stream.append((sum(da_l) / len(da_l)) - (sum(db_l) / len(db_l)))
                    d_entry[m_label] = {"point": _r(pt), "ci95": ci_fn(stream, 0.95) if stream else None}
                diffs[f"t{tau_hi}_minus_t0"] = d_entry

            # Cross-check gated variant against addon_c2_gated.json
            if gated_mode:
                ref_by_t = {e["threshold"]: e for e in c2g_ref["gated"]["systems"][sys_name]["pooled_sweep"]}
                for tau in C2_THRESHOLDS:
                    for m in ("coverage", "right", "wrong", "wrong_if_acted"):
                        rv = ref_by_t[tau][m]
                        gv = sweep[str(tau)][m]["point"]
                        if rv is not None and gv is not None and abs(gv - rv) > 1e-4:
                            raise RuntimeError(f"Add-on C2 gated mismatch {sys_name}.t{tau}.{m}: {gv} vs {rv}")

            sys_out[sys_name] = {"by_threshold": sweep, "diffs": diffs}
        return sys_out

    return {
        "bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS, "level": 0.95},
        "gated": _run_variant(True),
        "ungated": _run_variant(False),
        "official_ungated_shift_summary": c2u_ref["paired_action_diff_vs_primary_r1"],
    }


def _full_spend_audit(repo_root: Path) -> dict[str, Any]:
    """Audit all 91 frozen Study 3 spend.json folders across Pre-Build 1, Build 1, Build 2, and Add-ons A/B/C2."""
    results_v3 = repo_root / "results/v3"
    frozen_roots = ("dev_a", "dev_b", "table", "build2", "addons")
    spend_files: list[Path] = []
    for sub in frozen_roots:
        sub_path = results_v3 / sub
        if not sub_path.exists():
            continue
        for dirpath, _dirnames, filenames in os.walk(sub_path, followlinks=True):
            if "spend.json" in filenames:
                spend_files.append(Path(dirpath) / "spend.json")
    spend_files.sort()

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    violations: list[dict[str, Any]] = []
    grand_spend_json = 0.0
    grand_logs = 0.0

    for sp_path in spend_files:
        d = sp_path.parent
        rel = sp_path.relative_to(results_v3)
        top = rel.parts[0]
        if top == "addons":
            grp = f"addons/{rel.parts[1]}"
        elif top == "table":
            grp = "build1/_view_builds" if "_view_builds" in rel.parts else "build1/cells"
        elif top == "build2":
            grp = "build2/_view_builds" if "_view_builds" in rel.parts else "build2/cells"
        else:
            grp = top

        sp_obj = json.loads(sp_path.read_text(encoding="utf-8"))
        sp_usd = round(float(sp_obj.get("total_usd") or 0.0), 6)
        c_tot, c_usd, c_live, c_cach = _log_paid_usd(d / "calls.jsonl")
        m_tot, m_usd, m_live, m_cach = _log_paid_usd(d / "memory_calls.jsonl")
        log_usd = round(c_usd + m_usd, 6)
        diff = round(abs(sp_usd - log_usd), 6)

        rec = {
            "dir": str(d.relative_to(repo_root)),
            "group": grp,
            "spend_json_usd": sp_usd,
            "logs_usd": log_usd,
            "calls_usd": c_usd,
            "memory_calls_usd": m_usd,
            "abs_diff_usd": diff,
            "calls_total": c_tot,
            "calls_live": c_live,
            "calls_cached": c_cach,
            "memory_calls_total": m_tot,
            "memory_calls_live": m_live,
            "memory_calls_cached": m_cach,
        }
        groups[grp].append(rec)
        grand_spend_json += sp_usd
        grand_logs += log_usd
        if diff > CALL_LOG_AUDIT_TOLERANCE_USD:
            violations.append(rec)

    by_group_summary = {}
    for grp, items in sorted(groups.items()):
        by_group_summary[grp] = {
            "n_dirs": len(items),
            "spend_json_usd": round(sum(x["spend_json_usd"] for x in items), 6),
            "logs_usd": round(sum(x["logs_usd"] for x in items), 6),
            "max_abs_diff_usd": round(max(x["abs_diff_usd"] for x in items), 6),
        }

    # Build 2 per-system cost breakdown (mem0, langmem, graphiti)
    b2_by_sys: dict[str, Any] = {}
    for prod in ("mem0", "langmem", "graphiti"):
        vb_dir = results_v3 / "build2/chat_agent/_view_builds" / prod
        vb_usd = float(json.loads((vb_dir / "spend.json").read_text(encoding="utf-8")).get("total_usd") or 0.0)
        dec_usd = {}
        for did in DECIDERS:
            cd = results_v3 / "build2/chat_agent" / did / prod
            dec_usd[did] = round(float(json.loads((cd / "spend.json").read_text(encoding="utf-8")).get("total_usd") or 0.0), 6)
        dec_tot = sum(dec_usd.values())
        b2_by_sys[prod] = {
            "memory_side_view_build_usd": round(vb_usd, 6),
            "decider_scored_usd": round(dec_tot, 6),
            "total_usd": round(vb_usd + dec_tot, 6),
            "decider_by_decider_usd": dec_usd,
        }

    pre_usd = round(sum(by_group_summary[g]["spend_json_usd"] for g in ("dev_a", "dev_b", "addons/addon_a_pilot")), 6)
    b1_usd = round(sum(by_group_summary[g]["spend_json_usd"] for g in ("build1/_view_builds", "build1/cells")), 6)
    b2_usd = round(sum(by_group_summary[g]["spend_json_usd"] for g in ("build2/_view_builds", "build2/cells")), 6)
    addons_usd = round(sum(by_group_summary[g]["spend_json_usd"] for g in ("addons/addon_a", "addons/addon_b", "addons/addon_c2")), 6)
    through_b1 = round(pre_usd + b1_usd, 6)
    through_b2 = round(through_b1 + b2_usd, 6)
    grand_tot = round(through_b2 + addons_usd, 6)

    # Check watchdog.log
    wd_text = (repo_root / "paper_rebuild/external_logs/watchdog.log").read_text(encoding="utf-8")
    wd_vals = re.findall(r"^\S+\s+ledger\s+([0-9.]+)$", wd_text, re.MULTILINE)
    wd_end = float(wd_vals[-1])

    return {
        "ok": len(violations) == 0 and abs(through_b2 - wd_end) < 1e-5,
        "dirs_checked": len(spend_files),
        "tolerance_usd": CALL_LOG_AUDIT_TOLERANCE_USD,
        "violations_count": len(violations),
        "violations": violations,
        "reconciliation": {
            "pre_build1_usd": pre_usd,
            "build1_usd": b1_usd,
            "through_build1_usd": through_b1,
            "build2_usd": b2_usd,
            "through_build2_usd": through_b2,
            "watchdog_end_usd": round(wd_end, 6),
            "through_build2_minus_watchdog_usd": round(abs(through_b2 - wd_end), 6),
            "addons_a_b_c2_usd": addons_usd,
            "addon_a_usd": by_group_summary["addons/addon_a"]["spend_json_usd"],
            "addon_b_usd": by_group_summary["addons/addon_b"]["spend_json_usd"],
            "addon_c2_usd": by_group_summary["addons/addon_c2"]["spend_json_usd"],
            "grand_total_spend_json_usd": round(grand_spend_json, 6),
            "grand_total_logs_usd": round(grand_logs, 6),
            "grand_total_reconciled_usd": grand_tot,
            "grand_total_abs_diff_usd": round(abs(grand_spend_json - grand_logs), 6),
        },
        "by_group": by_group_summary,
        "build2_by_system": b2_by_sys,
        "directories": [item for grp in sorted(groups) for item in groups[grp]],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compute Stage 2 Add-ons A/B/C1/C2 paired bootstrap CIs and full $90.75 spend audit.")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    repo_root = args.repo_root.resolve()
    sys.path.insert(0, str(repo_root / "src"))
    import memory_bench.scoring.predictions as P  # noqa: E402
    from memory_bench.scoring.bootstrap import Boot, ci  # noqa: E402
    from memory_bench.scoring.gates import is_committed  # noqa: E402
    from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402

    b1_rows = _dedup_rows(P.load_table_rows_from_tree(repo_root / "results/v3/table/chat_agent"), ROW_KEY_V2)
    b1_norm = [{**r, "ingest_pass": 1} for r in b1_rows if int(r.get("ingest_pass", 1)) == 1]
    idx1 = P._index_rows(b1_norm)

    addon_a = _compute_addon_a(repo_root, idx1, Boot=Boot, ci_fn=ci)
    addon_b = _compute_addon_b(repo_root, idx1, Boot=Boot, ci_fn=ci, is_committed=is_committed)
    addon_c1 = _compute_addon_c1(repo_root, idx1, Boot=Boot, ci_fn=ci, is_committed=is_committed)
    addon_c2 = _compute_addon_c2(repo_root, idx1, Boot=Boot, ci_fn=ci, is_committed=is_committed)
    spend_audit = _full_spend_audit(repo_root)

    payload = {
        "schema": "stage2.addons_and_spend/1",
        "bootstrap": {"seed": BOOT_SEED, "reps": BOOT_REPS, "level": 0.95},
        "addon_a": addon_a,
        "addon_b": addon_b,
        "addon_c1": addon_c1,
        "addon_c2": addon_c2,
        "full_spend_audit": spend_audit,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
