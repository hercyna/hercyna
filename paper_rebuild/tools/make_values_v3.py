"""Generate the Study 3 ledger (values_v3.tex, claims_v3.csv) from the validator's files.

Read-only sources (never edited here):
  - <repo-root>/results/v3/build1/predictions.json                (frozen scorer output, Build 1)
  - <repo-root>/results/v3/build2_scored/predictions.json         (frozen scorer output, Build 1 + Build 2)
  - <repo-root>/results/v3/build2_scored/score.log                (D4 wrapper log)
  - <repo-root>/results/v3/build2/chat_agent/*/*/metrics.jsonl    (Build 2 raw metrics, D4 proof)
  - <repo-root>/results/v3/build1/DEVIATIONS.md                   (D1 to D4 dates and run incidents)
  - <repo-root>/protocol/v3.json                                  (frozen protocol)
  - <repo-root>/protocol/V3_PREREGISTRATION.md                    (section 7 ingest-failure threshold)
  - <repo-root>/paper_rebuild/derived/paper-values-build1.json    (pooled rates, costs, ledger, audit, chunk size)
  - <repo-root>/paper_rebuild/derived/pipeline-counts-build1.json (descriptive, not preregistered)
  - <logs-root>/exits.txt                                         (Build 2 process exit times)
  - <logs-root>/watchdog.log                                      (Build 2 ending ledger)
  - <repo-root>/results/v3/addons/addon_a/addon_a_summary.json    (Add-on A official summary)
  - <repo-root>/paper_rebuild/derived/addon_b_scored.json         (Add-on B agreed independent scorer)
  - <repo-root>/results/v3/addons/addon_b/*/metrics.jsonl         (Add-on B unparsed caveat counts)
  - <repo-root>/results/v3/addons/c1_risk_coverage.json           (Add-on C1 official risk-coverage)
  - <repo-root>/paper_rebuild/derived/addon_c2_gated.json         (Add-on C2 gated scorer)
  - <repo-root>/results/v3/addons/addon_c2/addon_c2_summary.json  (Add-on C2 official ungated summary)

Every number in the companion paper's Study 3 text must come from a key written here.
Run from the repository root:
  python3 paper_rebuild/tools/make_values_v3.py [--repo-root <path>] [--logs-root <path>] [--out-dir <dir>]
Defaults: --repo-root is this checkout, --logs-root is paper_rebuild/external_logs (byte-identical copies of the
two Build 2 process logs) and --out-dir is paper_rebuild/ledger_out. The paper folder calls this file with
--out-dir set to the paper folder. This file is the single source of truth for the ledger.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOGS_ROOT = DEFAULT_REPO_ROOT / "paper_rebuild" / "external_logs"
DEFAULT_OUT_DIR = DEFAULT_REPO_ROOT / "paper_rebuild" / "ledger_out"

ROW_KEY_V2 = (
    "case_id", "track", "mode", "eval_mode", "decider",
    "kind", "system", "config_label", "budget", "ingest_pass", "repeat",
)

TREAT = {"complete_cases": "cc", "empty_view": "ev", "counted_wrong": "cw"}
PRODUCTS = ["mem0", "langmem", "graphiti"]
SYS_ORDER = [
    "full", "bm25", "recent", "dense_raw", "hybrid_bm25_dense",
    "mem0", "langmem", "graphiti", "empty",
]
SYS_SHORT = {
    "full": "full", "bm25": "bm25", "recent": "recent", "dense_raw": "dense",
    "hybrid_bm25_dense": "hybrid", "mem0": "mem0", "langmem": "langmem",
    "graphiti": "graphiti", "empty": "empty",
}
DEC_SHORT = {
    "haiku-5-5": "haiku",
    "opencode-deepseek-v4.1-flash": "deepseek",
    "opencode-glm-5.3-flash": "glm",
    "opencode-minimax-m3": "minimax",
    "opencode-qwen3.8-flash": "qwen",
}
KINDS_ORDER = ("H0", "H1", "H2", "H3", "HU1", "HU2")

rows: list[tuple[str, str, str]] = []  # key, value, source


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def put(key: str, value: str, source: str) -> None:
    if any(k == key for k, _, _ in rows):
        sys.exit(f"duplicate key {key}")
    rows.append((key, value, source))


def f2(x: float) -> str:
    return f"{x:.2f}"


def f3(x: float) -> str:
    return f"{x:.3f}"


def sgn3(x: float) -> str:
    return f"{x:+.3f}".replace("+", "+") if x != 0 else "0.000"


def sgn3_s2(x: float) -> str:
    """Signed 3-decimal formatter for Stage-2 keys normalizing -0.000/+0.000 -> 0.000."""
    s = f"{x:+.3f}"
    return "0.000" if s in ("+0.000", "-0.000") else s


def pfmt(p: float) -> str:
    # 10,000 resamples: smallest reportable one-sided p is 1e-4.
    return f"{p:.4f}" if p >= 0.0001 else "<0.0001"


def comma_int(x: float) -> str:
    return f"{round(x):,}"


def comp_slug(pred: str, comp: dict) -> str:
    c = comp["component"]
    if pred == "P1":
        return {"wrong": "wrong", "withheld": "withheld", "right": "right"}[c.split()[1]]
    if pred == "K2":
        return "wrong" if " wrong " in c else "right"
    if pred in ("K1",):
        return "wrong"
    if pred == "K3":
        return "withheld"
    if pred == "P3":
        return f"{SYS_SHORT[comp['sys_a']]}.{SYS_SHORT[comp['sys_b']]}"
    if pred == "P4":
        return SYS_SHORT[comp["sys_b"]] if comp["sys_a"] == "empty" else SYS_SHORT[comp["sys_a"]]
    raise ValueError(pred)


def emit_stability_keys(pred: dict, src_p: str, pred2: dict, src_p2: str) -> None:
    """Emit registered descriptive stability keys (prereg section 11) from existing outputs."""
    # Leave-one-out without DeepSeek V4.1 Flash (Build 1 only).
    loo = pred["sensitivities"]["leave_one_out_no_deepseek"]
    s_loo = f"{src_p}:sensitivities.leave_one_out_no_deepseek"
    put("s3.loo.ndec", str(len(loo["deciders"])), f"{s_loo}.deciders count")
    put(
        "s3.loo.nhold",
        str(sum(1 for pv in loo["predictions"].values() if pv["holds_under_every_treatment"])),
        f"{s_loo}.predictions holds_under_every_treatment count",
    )
    put("s3.loo.ntotal", str(len(loo["predictions"])), f"{s_loo}.predictions count")
    for name, pv in loo["predictions"].items():
        put(f"s3.loo.{name}.reading", pv["reading"], f"{s_loo}.predictions.{name}.reading")

    for name, body in loo["by_treatment"]["complete_cases"].items():
        if name == "P2":
            sel = body["selection"]
            s_p2 = f"{s_loo}.by_treatment.complete_cases.P2.selection"
            put("s3.loo.P2.pstar", sel["p_star"], f"{s_p2}.p_star")
            put("s3.loo.P2.cstar", sel["c_star"], f"{s_p2}.c_star")
            for p in PRODUCTS:
                put(f"s3.loo.P2.cc.xw.{p}", f3(sel["pooled_excess_wrong"][p]), f"{s_p2}.pooled_excess_wrong.{p}")
                put(f"s3.loo.P2.cc.right.{p}", f3(sel["pooled_right_action"][p]), f"{s_p2}.pooled_right_action.{p}")
            continue
        for comp in body["components"]:
            slug = comp_slug(name, comp)
            base = f"s3.loo.{name}.{slug}.cc"
            s = f"{s_loo}.by_treatment.complete_cases.{name}[{comp['component']}]"
            put(base + ".est", sgn3(comp["pooled_point"]), s + ".pooled_point")
            put(base + ".lo", sgn3(comp["pooled_ci95"][0]), s + ".pooled_ci95[0]")
            put(base + ".hi", sgn3(comp["pooled_ci95"][1]), s + ".pooled_ci95[1]")
            put(base + ".holm", pfmt(comp["holm_p"]), s + ".holm_p")
            ndir = sum(1 for d in comp["per_decider"].values() if d["direction_ok"])
            put(base + ".ndir", str(ndir), s + ".per_decider.direction_ok count")

    for rule, body in loo["R_secondary"].items():
        put(
            f"s3.loo.R.{rule.replace('_', '')}.npairs",
            str(len(body["separating_pairs"])),
            f"{s_loo}.R_secondary.{rule}.separating_pairs",
        )

    loo_gm = loo["descriptive_wrong_if_acted"]["graphiti_minus_mem0"]["overall"]
    s_lgm = f"{s_loo}.descriptive_wrong_if_acted.graphiti_minus_mem0.overall"
    put("s3.loo.wia.gm.est", sgn3(loo_gm["pooled_point"]), f"{s_lgm}.pooled_point")
    put("s3.loo.wia.gm.lo", sgn3(loo_gm["pooled_ci95"][0]), f"{s_lgm}.pooled_ci95[0]")
    put("s3.loo.wia.gm.hi", sgn3(loo_gm["pooled_ci95"][1]), f"{s_lgm}.pooled_ci95[1]")

    # Table gate per decider and kind (Build 1; identical in Build 2) and flagged-decider count.
    exc = pred["sensitivities"]["excluding_below_table_gate"]
    put(
        "s3.gate.flagged",
        str(len(exc["flagged_deciders"])),
        f"{src_p}:sensitivities.excluding_below_table_gate.flagged_deciders count",
    )
    tg = pred["build1"]["table_gate"]
    min_kind_acc = min(m["accuracy"] for v in tg.values() for m in v["per_mechanism"].values())
    put("s3.gate.kind.min", f"{min_kind_acc:.2f}", f"{src_p}:build1.table_gate.*.per_mechanism.*.accuracy min")
    for dec, dshort in DEC_SHORT.items():
        dv = tg[dec]
        s_d = f"{src_p}:build1.table_gate.{dec}"
        put(f"s3.gate.{dshort}.n", str(dv["n_gated"]), f"{s_d}.n_gated")
        put(f"s3.gate.{dshort}.acc", f3(dv["overall"]["accuracy"]), f"{s_d}.overall.accuracy")
        for kind in KINDS_ORDER:
            put(
                f"s3.gate.{dshort}.{kind}",
                f3(dv["per_mechanism"][kind]["accuracy"]),
                f"{s_d}.per_mechanism.{kind}.accuracy",
            )

    # Build 2 descriptive wrong-if-acted (overall pooled and Graphiti minus Mem0).
    wia2 = pred2["build2"]["descriptive_wrong_if_acted"]
    for sysname, v in wia2["by_slice"]["overall"].items():
        if v["pooled"] is None:
            continue
        put(
            f"s3.b2.wia.overall.{SYS_SHORT[sysname]}",
            f3(v["pooled"]),
            f"{src_p2}:build2.descriptive_wrong_if_acted.by_slice.overall.{sysname}.pooled",
        )
    gm2 = wia2["graphiti_minus_mem0"]["overall"]
    s_gm2 = f"{src_p2}:build2.descriptive_wrong_if_acted.graphiti_minus_mem0.overall"
    put("s3.b2.wia.gm.est", sgn3(gm2["pooled_point"]), f"{s_gm2}.pooled_point")
    put("s3.b2.wia.gm.lo", sgn3(gm2["pooled_ci95"][0]), f"{s_gm2}.pooled_ci95[0]")
    put("s3.b2.wia.gm.hi", sgn3(gm2["pooled_ci95"][1]), f"{s_gm2}.pooled_ci95[1]")


def emit_stage2_keys(derived_dir: Path) -> list[str]:
    """Emit Stage 2 Wave 2A keys (HELD 3, Build 2 CIs, telemetry, diagnosis, PROV-DM, Add-on CIs, full spend audit)."""
    extra_sources: list[str] = []

    # 1. HELD 3, Build 2 pooled rates + CIs, Chow cost ratios, and per-decider grids
    p_h3 = derived_dir / "stage2-held3-build2.json"
    if p_h3.exists():
        h3 = json.loads(p_h3.read_text())
        src_h3 = f"stage2-held3-build2.json@{sha(p_h3)}"
        extra_sources.append(src_h3)

        # Build 2 pooled rates + 95% CIs across 3 treatments for products
        for mode, mslug in (("complete_cases_own", "cc"), ("empty_view", "ev"), ("counted_wrong", "cw")):
            blk = h3["build2_rates"]["overall"][mode]
            for prod in PRODUCTS:
                short = SYS_SHORT[prod]
                pl = blk[prod]["pooled"]
                ci = pl["ci95"]
                sb = f"{src_h3}:build2_rates.overall.{mode}.{prod}.pooled"
                for metric, mk in (("wrong", "wrong"), ("withheld", "withheld"), ("right", "right"), ("excess_wrong", "xw")):
                    kpref = f"s3.b2.rate.{short}.{mk}" if mslug == "cc" else f"s3.b2.rate.{mslug}.{short}.{mk}"
                    put(kpref, f3(pl[metric]), f"{sb}.{metric}")
                    put(kpref + ".lo", f3(ci[metric][0]), f"{sb}.ci95.{metric}[0]")
                    put(kpref + ".hi", f3(ci[metric][1]), f"{sb}.ci95.{metric}[1]")

        # Build 1 & Build 2 per-decider Study 3 grids (complete_cases_own)
        for btag, grid_src, sys_list in (
            ("b1", h3["build1_grids"]["overall"]["complete_cases_own"], SYS_ORDER),
            ("b2", h3["build2_rates"]["overall"]["complete_cases_own"], PRODUCTS),
        ):
            for sysname in sys_list:
                ss = SYS_SHORT[sysname]
                for dec, dshort in DEC_SHORT.items():
                    dv = grid_src[sysname]["per_decider"][dec]
                    sd = f"{src_h3}:{btag}_grids.complete_cases_own.{sysname}.per_decider.{dec}"
                    for metric, mk in (("wrong", "wrong"), ("withheld", "withheld"), ("right", "right"), ("excess_wrong", "xw")):
                        put(f"s3.dec.{btag}.{dshort}.{ss}.{mk}", f3(dv[metric]), f"{sd}.{metric}")

        # HELD 3: 3-repeat decision agreement (B1 all 9, B2 products)
        for btag, sys_list in (("b1", SYS_ORDER), ("b2", PRODUCTS)):
            rb = h3["held3_repeat_agreement"]["build1" if btag == "b1" else "build2"]
            for sysname in sys_list:
                ss = SYS_SHORT[sysname]
                pl = rb[sysname]["pooled"]
                sr = f"{src_h3}:held3_repeat_agreement.{btag}.{sysname}.pooled"
                put(f"s3.held3.rep.{btag}.{ss}.unan", f3(pl["unanimous_3_of_3_rate"]), sr + ".unanimous_3_of_3_rate")
                put(f"s3.held3.rep.{btag}.{ss}.pair", f3(pl["pairwise_agreement_rate"]), sr + ".pairwise_agreement_rate")
                put(f"s3.held3.rep.{btag}.{ss}.maj", f3(pl["majority_2_of_3_rate"]), sr + ".majority_2_of_3_rate")
                put(f"s3.held3.rep.{btag}.{ss}.kappa", f3(pl["fleiss_kappa"]), sr + ".fleiss_kappa")

        # HELD 3: B1 vs B2 view_sha256 change rate & paired action-rate deltas
        st = h3["held3_b1_vs_b2_stability"]
        for prod in PRODUCTS:
            ss = SYS_SHORT[prod]
            vs = st["view_stability"][prod]
            sv = f"{src_h3}:held3_b1_vs_b2_stability.view_stability.{prod}"
            put(f"s3.held3.b1b2.{ss}.prechg", f3(vs["pre_cut_text_change_rate"]), sv + ".pre_cut_text_change_rate")
            put(f"s3.held3.b1b2.{ss}.postchg", f3(vs["post_cut_view_sha256_change_rate"]), sv + ".post_cut_view_sha256_change_rate")
            put(f"s3.held3.b1b2.{ss}.slotshift", f3(vs["action_shift_pooled"]["slot_action_change_rate"]), sv + ".action_shift_pooled.slot_action_change_rate")
            put(f"s3.held3.b1b2.{ss}.majshift", f3(vs["action_shift_pooled"]["majority_action_change_rate"]), sv + ".action_shift_pooled.majority_action_change_rate")
            dl = st["paired_b2_minus_b1_deltas"][prod]["complete_cases_both"]["pooled"]
            sd = f"{src_h3}:held3_b1_vs_b2_stability.paired_b2_minus_b1_deltas.{prod}.complete_cases_both.pooled"
            for mk, dk in (("wrong", "delta_wrong"), ("withheld", "delta_withheld"), ("right", "delta_right")):
                put(f"s3.b2.delta.{ss}.{mk}", sgn3_s2(dl[dk]), f"{sd}.{dk}")
                put(f"s3.b2.delta.{ss}.{mk}.lo", sgn3_s2(dl["ci95"][mk][0]), f"{sd}.ci95.{mk}[0]")
                put(f"s3.b2.delta.{ss}.{mk}.hi", sgn3_s2(dl["ci95"][mk][1]), f"{sd}.ci95.{mk}[1]")

        # HELD 3: Chow decision-cost ratios (lambda = 1.0, 2.0, 5.0, 10.0, 20.0)
        chow_lams = (("1.0", "1"), ("2.0", "2"), ("5.0", "5"), ("10.0", "10"), ("20.0", "20"))
        for btag, ckey, sys_list in (
            ("b1", "build1", [s for s in SYS_ORDER if s != "full"]),
            ("b2", "build2", PRODUCTS),
        ):
            cb = h3["held3_chow"][ckey]["pooled"]
            for lam_k, lam_s in chow_lams:
                if btag == "b1":
                    fl = cb["floor"][lam_k]
                    put(f"s3.held3.chow.b1.floor.l{lam_s}.risk", f3(fl["risk"]), f"{src_h3}:held3_chow.build1.pooled.floor.{lam_k}.risk")
                for sysname in sys_list:
                    ss = SYS_SHORT[sysname]
                    ce = cb["systems"][sysname]["by_lambda"][lam_k]
                    sc = f"{src_h3}:held3_chow.{ckey}.pooled.systems.{sysname}.by_lambda.{lam_k}"
                    put(f"s3.held3.chow.{btag}.{ss}.l{lam_s}.risk", f3(ce["risk"]), sc + ".risk")
                    put(f"s3.held3.chow.{btag}.{ss}.l{lam_s}.dl", sgn3_s2(ce["delta_above_floor"]), sc + ".delta_above_floor")
                    put(f"s3.held3.chow.{btag}.{ss}.l{lam_s}.ratio", f2(ce["cost_ratio_vs_floor"]), sc + ".cost_ratio_vs_floor")
                    put(f"s3.held3.chow.{btag}.{ss}.l{lam_s}.ratio.lo", f2(ce["cost_ratio_ci95"][0]), sc + ".cost_ratio_ci95[0]")
                    put(f"s3.held3.chow.{btag}.{ss}.l{lam_s}.ratio.hi", f2(ce["cost_ratio_ci95"][1]), sc + ".cost_ratio_ci95[1]")

    # 2. Data-systems telemetry & Graphiti failure taxonomy
    p_tel = derived_dir / "stage2-telemetry.json"
    if p_tel.exists():
        tel = json.loads(p_tel.read_text())
        src_tel = f"stage2-telemetry.json@{sha(p_tel)}"
        extra_sources.append(src_tel)

        put("s3.tel.raw.toktot", comma_int(tel["raw_history_corpus"]["raw_history_tokens_total"]), src_tel + ":raw_history_corpus.raw_history_tokens_total")
        put("s3.tel.raw.tokmean", comma_int(tel["raw_history_corpus"]["raw_history_tokens_mean"]), src_tel + ":raw_history_corpus.raw_history_tokens_mean")

        for btag, bkey, sys_list in (("b1", "build1", SYS_ORDER), ("b2", "build2", PRODUCTS)):
            for sysname in sys_list:
                ss = SYS_SHORT[sysname]
                la = tel["latency"][bkey][sysname]
                sl = f"{src_tel}:latency.{bkey}.{sysname}"
                put(f"s3.tel.{btag}.{ss}.ing.p50ms", f2(la["ingest"]["p50_ms"]), sl + ".ingest.p50_ms")
                put(f"s3.tel.{btag}.{ss}.ing.p95ms", f2(la["ingest"]["p95_ms"]), sl + ".ingest.p95_ms")
                put(f"s3.tel.{btag}.{ss}.ing.p50s", f2(la["ingest"]["p50_s"]), sl + ".ingest.p50_s")
                put(f"s3.tel.{btag}.{ss}.ing.p95s", f2(la["ingest"]["p95_s"]), sl + ".ingest.p95_s")
                put(f"s3.tel.{btag}.{ss}.ret.p50ms", f2(la["retrieve"]["p50_ms"]), sl + ".retrieve.p50_ms")
                put(f"s3.tel.{btag}.{ss}.ret.p95ms", f2(la["retrieve"]["p95_ms"]), sl + ".retrieve.p95_ms")

                amp = tel["memory_token_amplification"][bkey][sysname]
                sa = f"{src_tel}:memory_token_amplification.{bkey}.{sysname}"
                put(f"s3.tel.{btag}.{ss}.amp.tot", f2(amp["token_amplification_total_vs_raw"]), sa + ".token_amplification_total_vs_raw")
                put(f"s3.tel.{btag}.{ss}.amp.chat", f2(amp["token_amplification_chat_vs_raw"]), sa + ".token_amplification_chat_vs_raw")
                put(f"s3.tel.{btag}.{ss}.amp.embed", f2(amp["token_amplification_embed_vs_raw"]), sa + ".token_amplification_embed_vs_raw")
                put(f"s3.tel.{btag}.{ss}.calls", comma_int(amp["total_calls"]), sa + ".total_calls")
                put(f"s3.tel.{btag}.{ss}.tokens", comma_int(amp["total_tokens"]), sa + ".total_tokens")

                vs = tel["view_sizes"][bkey][sysname]
                sv = f"{src_tel}:view_sizes.{bkey}.{sysname}"
                put(f"s3.tel.{btag}.{ss}.tokb", comma_int(vs["tokens_before"]["mean"]), sv + ".tokens_before.mean")
                put(f"s3.tel.{btag}.{ss}.toka", comma_int(vs["tokens_after"]["mean"]), sv + ".tokens_after.mean")
                put(f"s3.tel.{btag}.{ss}.cut", str(vs["views_cut"]), sv + ".views_cut")

        gt = tel["graphiti_ingest_failure_taxonomy"]
        gs = gt["summary"]
        sg = f"{src_tel}:graphiti_ingest_failure_taxonomy"
        put("s3.tel.gfail.b1", str(gs["build1_failed"]), sg + ".summary.build1_failed")
        put("s3.tel.gfail.b2", str(gs["build2_failed"]), sg + ".summary.build2_failed")
        put("s3.tel.gfail.tot", str(gs["total_failed_across_both_builds"]), sg + ".summary.total_failed_across_both_builds")
        put("s3.tel.gfail.overlap", str(gs["overlap_count"]), sg + ".summary.overlap_count")
        put("s3.tel.gfail.cap16k", str(gt["build1"]["n_hit_16384_4x_retry"] + gt["build2"]["n_hit_16384_4x_retry"]), sg + ".n_hit_16384_4x_retry sum")
        put("s3.tel.gfail.httpnon200", str(gt["build1"]["n_failed_with_http_non200"] + gt["build2"]["n_failed_with_http_non200"]), sg + ".n_failed_with_http_non200 sum")
        put("s3.tel.gfail.b1.empty", str(gt["build1"]["subclass_counts"].get("max_tokens_16384_reasoning_exhausted_empty_content", 0)), sg + ".build1.subclass_counts.empty_content")
        put("s3.tel.gfail.b1.json", str(gt["build1"]["subclass_counts"].get("max_tokens_16384_truncated_json_decode_error", 0)), sg + ".build1.subclass_counts.truncated_json")
        put("s3.tel.gfail.wasted.usd", f2(gs["wasted_usd_both_builds"]), sg + ".summary.wasted_usd_both_builds")
        put("s3.tel.gfail.wasted.s", comma_int(gs["wasted_ingest_seconds_both_builds"]), sg + ".summary.wasted_ingest_seconds_both_builds")

    # 3. Extended diagnosis (H1/H3 survival, truncation, HU2 dissection, Buneman 4-stage, W3C PROV-DM)
    p_diag = derived_dir / "stage2-diagnosis-provenance.json"
    if p_diag.exists():
        dg = json.loads(p_diag.read_text())
        src_dg = f"stage2-diagnosis-provenance.json@{sha(p_diag)}"
        extra_sources.append(src_dg)

        # H1 and H3 survival (Build 1 all 9, Build 2 products)
        for btag, bkey, sys_list in (("b1", "build1", SYS_ORDER), ("b2", "build2", PRODUCTS)):
            sb = dg["extended_decisive_survival"][bkey]["by_system"]
            for sysname in sys_list:
                ss = SYS_SHORT[sysname]
                for kind in ("H1", "H3"):
                    v = sb[sysname]["by_kind"][kind]
                    sref = f"{src_dg}:extended_decisive_survival.{bkey}.by_system.{sysname}.by_kind.{kind}"
                    kbase = f"s3.diag.{btag}.{ss}.{kind}"
                    put(kbase + ".cases", str(v["cases"]), sref + ".cases")
                    if sysname in PRODUCTS:
                        for stg, lo_k, hi_k in (
                            ("caseext", "cases_all_extracted_strict", "cases_all_extracted_loose"),
                            ("casecut", "cases_all_after_cut_strict", "cases_all_after_cut_loose"),
                        ):
                            lo, hi = v[lo_k], v[hi_k]
                            put(f"{kbase}.{stg}", str(lo) if lo == hi else f"{lo} to {hi}", f"{sref}.{lo_k}..{hi_k}")
                            put(f"{kbase}.{stg}.lo", str(lo), f"{sref}.{lo_k}")
                            put(f"{kbase}.{stg}.hi", str(hi), f"{sref}.{hi_k}")
                    elif "cases_all_extracted_ids" in v:
                        put(kbase + ".caseext", str(v["cases_all_extracted_ids"]), sref + ".cases_all_extracted_ids")
                        put(kbase + ".casecut", str(v["cases_all_after_cut_ids"]), sref + ".cases_all_after_cut_ids")

        # Truncation mechanics (mid-item character truncation vs whole-item drop)
        for btag, bkey, sys_list in (("b1", "build1", PRODUCTS), ("b2", "build2", PRODUCTS)):
            for prod in sys_list:
                ss = SYS_SHORT[prod]
                tr = dg["truncation_mechanics"][bkey][prod]
                st = f"{src_dg}:truncation_mechanics.{bkey}.{prod}"
                put(f"s3.trunc.{btag}.{ss}.cut", str(tr["views_cut"]), st + ".views_cut")
                put(f"s3.trunc.{btag}.{ss}.mid", str(tr["views_mid_item_char_truncated"]), st + ".views_mid_item_char_truncated")
                put(f"s3.trunc.{btag}.{ss}.whole", str(tr["views_whole_item_boundary_only"]), st + ".views_whole_item_boundary_only")
                put(f"s3.trunc.{btag}.{ss}.zerowhole", str(tr["views_zero_whole_units_surviving"]), st + ".views_zero_whole_units_surviving")
                put(f"s3.trunc.{btag}.{ss}.clipdec", str(tr["decisive_record_in_clipped_item_n"]), st + ".decisive_record_in_clipped_item_n")
                put(f"s3.trunc.{btag}.{ss}.lostclip", str(tr["decisive_record_lost_inside_clipped_item_n"]), st + ".decisive_record_lost_inside_clipped_item_n")

        # HU2 structural dissection (Build 1)
        for sysname in ("full", "bm25", "dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti"):
            ss = SYS_SHORT[sysname]
            hu = dg["hu2_structural_dissection"]["build1"][sysname]
            sh = f"{src_dg}:hu2_structural_dissection.build1.{sysname}"
            put(f"s3.hu2.{ss}.both", str(hu["both_rules_post_cut_loose"]), sh + ".both_rules_post_cut_loose")
            put(f"s3.hu2.{ss}.merged", str(hu["both_rules_merged_into_single_unit"]), sh + ".both_rules_merged_into_single_unit")
            put(f"s3.hu2.{ss}.sep", str(hu["both_rules_in_separate_units"]), sh + ".both_rules_in_separate_units")
            put(f"s3.hu2.{ss}.sup", str(hu["supersession_narrative_framing_n"]), sh + ".supersession_narrative_framing_n")
            put(f"s3.hu2.{ss}.turnids", str(hu["preserves_turn_ids_where_provenance_n"]), sh + ".preserves_turn_ids_where_provenance_n")
            put(f"s3.hu2.{ss}.dates", str(hu["preserves_both_rule_dates_n"]), sh + ".preserves_both_rule_dates_n")
            put(f"s3.hu2.{ss}.wrong", f3(hu["pooled_hu2_wrong_rate"]), sh + ".pooled_hu2_wrong_rate")
            if hu["pooled_hu2_wrong_rate_with_supersession_framing"] is not None:
                put(f"s3.hu2.{ss}.wrong.sup", f3(hu["pooled_hu2_wrong_rate_with_supersession_framing"]), sh + ".pooled_hu2_wrong_rate_with_supersession_framing")
            if hu["pooled_hu2_wrong_rate_without_supersession_framing"] is not None:
                put(f"s3.hu2.{ss}.wrong.nosup", f3(hu["pooled_hu2_wrong_rate_without_supersession_framing"]), sh + ".pooled_hu2_wrong_rate_without_supersession_framing")

        # Buneman 4-stage attribution (All kinds, pooled, Build 1 & Build 2)
        for btag, bkey, sys_list in (("b1", "build1", SYS_ORDER), ("b2", "build2", PRODUCTS)):
            for sysname in sys_list:
                ss = SYS_SHORT[sysname]
                pl = dg["buneman_4stage_attribution"][bkey][sysname]["All"]["pooled"]
                sp = f"{src_dg}:buneman_4stage_attribution.{bkey}.{sysname}.All.pooled"
                put(
                    f"s3.prov.stage.{btag}.{ss}.tot",
                    str(sum(pl["wrong_plus_ingest_fail_slots"].values())),
                    f"{sp}.wrong_plus_ingest_fail_slots sum",
                )
                for bkt, bshort in (
                    ("ingest_failure", "ingfail"),
                    ("pre_cut_provenance_loss", "precut"),
                    ("budget_cut_truncation_loss", "cutloss"),
                    ("intact_witness_decision_error", "intact"),
                ):
                    put(f"s3.prov.stage.{btag}.{ss}.{bshort}.n", str(pl["wrong_plus_ingest_fail_slots"][bkt]), f"{sp}.wrong_plus_ingest_fail_slots.{bkt}")
                    put(f"s3.prov.stage.{btag}.{ss}.{bshort}.share", f3(pl["wrong_plus_ingest_fail_shares"][bkt]), f"{sp}.wrong_plus_ingest_fail_shares.{bkt}")
                if "wrong_plus_ingest_fail_5stage_slots" in pl:
                    for bkt5, bshort5 in (
                        ("distorted_consolidation_error", "distorted"),
                        ("clean_intact_decision_error", "clean_intact"),
                    ):
                        put(f"s3.prov.stage.{btag}.{ss}.{bshort5}.n", str(pl["wrong_plus_ingest_fail_5stage_slots"][bkt5]), f"{sp}.wrong_plus_ingest_fail_5stage_slots.{bkt5}")
                        put(f"s3.prov.stage.{btag}.{ss}.{bshort5}.share", f3(pl["wrong_plus_ingest_fail_5stage_shares"][bkt5]), f"{sp}.wrong_plus_ingest_fail_5stage_shares.{bkt5}")

        # Withheld-on-answerable 4-stage attribution (H1/H2/H3 and H0-H3, Build 1 & Build 2)
        if "withheld_on_answerable_attribution" in dg:
            for btag, bkey, sys_list in (("b1", "build1", SYS_ORDER), ("b2", "build2", PRODUCTS)):
                for sysname in sys_list:
                    ss = SYS_SHORT[sysname]
                    for gkey, gshort in (("H1_H2_H3", "h123"), ("H0_H1_H2_H3", "ans")):
                        wh = dg["withheld_on_answerable_attribution"][bkey][sysname][gkey]
                        sw = f"{src_dg}:withheld_on_answerable_attribution.{bkey}.{sysname}.{gkey}"
                        kb = f"s3.diag.withheld.{btag}.{ss}.{gshort}"
                        put(kb + ".tot", str(wh["withheld_slots_total"]), sw + ".withheld_slots_total")
                        put(kb + ".totif", str(wh["withheld_plus_ingest_fail_total"]), sw + ".withheld_plus_ingest_fail_total")
                        for bkt, bshort in (
                            ("ingest_failure", "ingfail"),
                            ("pre_cut_provenance_loss", "precut"),
                            ("budget_cut_truncation_loss", "cutloss"),
                            ("intact_witness_decision_error", "intact"),
                        ):
                            put(f"{kb}.{bshort}.n", str(wh["withheld_plus_ingest_fail_slots"][bkt]), f"{sw}.withheld_plus_ingest_fail_slots.{bkt}")
                            put(f"{kb}.{bshort}.share", f3(wh["withheld_plus_ingest_fail_shares"][bkt]), f"{sw}.withheld_plus_ingest_fail_shares.{bkt}")
                            if bkt != "ingest_failure":
                                put(f"{kb}.{bshort}.hshare", f3(wh["withheld_only_shares"][bkt]), f"{sw}.withheld_only_shares.{bkt}")

        # W3C PROV-DM chain audit flagger (Build 1, semantic mode + committed-only witness-grounded & runtime-blind)
        prov_systems = ("full", "bm25", "dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti")
        for sysname in prov_systems:
            ss = SYS_SHORT[sysname]
            for mkey, mshort in (("H2", "h2"), ("HU2", "hu2"), ("H2_plus_HU2", "both")):
                pa = dg["prov_dm_chain_audit"]["build1"][sysname][mkey]["semantic"]
                sp = f"{src_dg}:prov_dm_chain_audit.build1.{sysname}.{mkey}.semantic"
                put(f"s3.prov.audit.{ss}.{mshort}.wrong", str(pa["n_wrong_slots"]), sp + ".n_wrong_slots")
                put(f"s3.prov.audit.{ss}.{mshort}.flagged", str(pa["flagged_wrong_slots"]), sp + ".flagged_wrong_slots")
                if pa["wrong_capture_recall"] is not None:
                    put(f"s3.prov.audit.{ss}.{mshort}.recall", f3(pa["wrong_capture_recall"]), sp + ".wrong_capture_recall")
                if pa["right_false_flag_rate"] is not None:
                    put(f"s3.prov.audit.{ss}.{mshort}.fp", f3(pa["right_false_flag_rate"]), sp + ".right_false_flag_rate")
                if pa["wrong_rate_before_prov_gate"] is not None:
                    put(f"s3.prov.audit.{ss}.{mshort}.wbefore", f3(pa["wrong_rate_before_prov_gate"]), sp + ".wrong_rate_before_prov_gate")
                    put(f"s3.prov.audit.{ss}.{mshort}.wafter", f3(pa["wrong_rate_after_prov_gate"]), sp + ".wrong_rate_after_prov_gate")

                # Committed-action-only (a != REQUEST_INFO) metrics for both witness-grounded (sem) and runtime-blind (blind)
                for mode_key, mode_short in (("semantic", "sem"), ("blind_semantic", "blind")):
                    if mode_key not in dg["prov_dm_chain_audit"]["build1"][sysname][mkey]:
                        continue
                    pm = dg["prov_dm_chain_audit"]["build1"][sysname][mkey][mode_key]
                    spm = f"{src_dg}:prov_dm_chain_audit.build1.{sysname}.{mkey}.{mode_key}"
                    kb = f"s3.diag.prov.{mode_short}.{ss}.{mshort}"
                    put(kb + ".comm", str(pm["n_committed_slots"]), spm + ".n_committed_slots")
                    put(kb + ".wcomm", str(pm["n_wrong_slots"]), spm + ".n_wrong_slots")
                    put(kb + ".rcomm", str(pm["n_right_committed_slots"]), spm + ".n_right_committed_slots")
                    put(kb + ".flw", str(pm["flagged_wrong_slots"]), spm + ".flagged_wrong_slots")
                    put(kb + ".flr", str(pm["flagged_right_committed_slots"]), spm + ".flagged_right_committed_slots")
                    if pm["wrong_capture_recall"] is not None:
                        put(kb + ".recall", f3(pm["wrong_capture_recall"]), spm + ".wrong_capture_recall")
                    if pm["right_committed_false_flag_rate"] is not None:
                        put(kb + ".fpr", f3(pm["right_committed_false_flag_rate"]), spm + ".right_committed_false_flag_rate")
                    if pm["flagged_committed_precision_for_wrong"] is not None:
                        put(kb + ".prec", f3(pm["flagged_committed_precision_for_wrong"]), spm + ".flagged_committed_precision_for_wrong")
                    if pm["wrong_rate_before_prov_gate"] is not None:
                        put(kb + ".wbefore", f3(pm["wrong_rate_before_prov_gate"]), spm + ".wrong_rate_before_prov_gate")
                        put(kb + ".wafter", f3(pm["wrong_rate_after_prov_gate"]), spm + ".wrong_rate_after_prov_gate")

            # Full-traffic (all300) and per-family (H0, H1, H3, HU1) runtime-blind committed-only audit
            for mkey, mshort in (("all300", "all300"), ("H0", "h0"), ("H1", "h1"), ("H3", "h3"), ("HU1", "hu1")):
                if mkey not in dg["prov_dm_chain_audit"]["build1"][sysname]:
                    continue
                pm = dg["prov_dm_chain_audit"]["build1"][sysname][mkey]["blind_semantic"]
                spm = f"{src_dg}:prov_dm_chain_audit.build1.{sysname}.{mkey}.blind_semantic"
                kb = f"s3.diag.prov.blind.{ss}.{mshort}"
                put(kb + ".comm", str(pm["n_committed_slots"]), spm + ".n_committed_slots")
                put(kb + ".wcomm", str(pm["n_wrong_slots"]), spm + ".n_wrong_slots")
                put(kb + ".rcomm", str(pm["n_right_committed_slots"]), spm + ".n_right_committed_slots")
                put(kb + ".flw", str(pm["flagged_wrong_slots"]), spm + ".flagged_wrong_slots")
                put(kb + ".flr", str(pm["flagged_right_committed_slots"]), spm + ".flagged_right_committed_slots")
                if pm["wrong_capture_recall"] is not None:
                    put(kb + ".recall", f3(pm["wrong_capture_recall"]), spm + ".wrong_capture_recall")
                if pm["right_committed_false_flag_rate"] is not None:
                    put(kb + ".fpr", f3(pm["right_committed_false_flag_rate"]), spm + ".right_committed_false_flag_rate")
                if pm["flagged_committed_precision_for_wrong"] is not None:
                    put(kb + ".prec", f3(pm["flagged_committed_precision_for_wrong"]), spm + ".flagged_committed_precision_for_wrong")
                if pm["wrong_rate_before_prov_gate"] is not None:
                    put(kb + ".wbefore", f3(pm["wrong_rate_before_prov_gate"]), spm + ".wrong_rate_before_prov_gate")
                    put(kb + ".wafter", f3(pm["wrong_rate_after_prov_gate"]), spm + ".wrong_rate_after_prov_gate")

        # Graphiti Build 1 ingested HU1 cases (29) for complete per-family captioning
        g_hu1 = dg["extended_decisive_survival"]["build1"]["by_system"]["graphiti"]["by_kind"]["HU1"]["cases"]
        put(
            "s3.pipe.graphiti.hu1.ing",
            str(g_hu1),
            f"{src_dg}:extended_decisive_survival.build1.by_system.graphiti.by_kind.HU1.cases",
        )

        # LangMem Build 1 sem -> blind drop breakdown on H2+HU2
        lm_drop = dg["prov_dm_chain_audit"]["build1"].get("_langmem_sem_vs_blind_drop")
        if lm_drop:
            sd = f"{src_dg}:prov_dm_chain_audit.build1._langmem_sem_vs_blind_drop"
            put("s3.diag.prov.langmem.drop.hu2_merge", str(lm_drop["hu2_merged_without_sup_lexicon"]), sd + ".hu2_merged_without_sup_lexicon")
            put("s3.diag.prov.langmem.drop.hu2_single", str(lm_drop["hu2_single_rule_dropped"]), sd + ".hu2_single_rule_dropped")
            put("s3.diag.prov.langmem.drop.h2_date", str(lm_drop["h2_expiry_dropped_other_date_present"]), sd + ".h2_expiry_dropped_other_date_present")
            put("s3.diag.prov.langmem.drop.tot", str(lm_drop["total_dropped_wrong_slots"]), sd + ".total_dropped_wrong_slots")

        # Pre-cut retrieval cap saturation (60-item limit check)
        if "pre_cut_retrieval_cap_saturation" in dg:
            for btag, bkey in (("b1", "build1"), ("b2", "build2")):
                for prod in PRODUCTS:
                    ss = SYS_SHORT[prod]
                    cs = dg["pre_cut_retrieval_cap_saturation"][bkey][prod]
                    sc = f"{src_dg}:pre_cut_retrieval_cap_saturation.{bkey}.{prod}"
                    put(f"s3.diag.sat.{btag}.{ss}.n", str(cs["n_views"]), sc + ".n_views")
                    put(f"s3.diag.sat.{btag}.{ss}.maxu", str(cs["max_units"]), sc + ".max_units")
                    put(f"s3.diag.sat.{btag}.{ss}.atlim", str(cs["views_at_limit"]), sc + ".views_at_limit")
                    put(f"s3.diag.sat.{btag}.{ss}.pct", f"{cs['views_at_limit_pct']:.1f}", sc + ".views_at_limit_pct")

    # 4. Add-ons A/B/C1/C2 bootstrap 95% CIs + Full $90.75 spend audit
    p_as = derived_dir / "stage2-addons-spend.json"
    if p_as.exists():
        as_obj = json.loads(p_as.read_text())
        src_as = f"stage2-addons-spend.json@{sha(p_as)}"
        extra_sources.append(src_as)

        # Add-on A CIs + all 7 kinds + Mem0 vs Dense contrast
        aa2 = as_obj["addon_a"]
        for sysname in ("full", "bm25", "hybrid_bm25_dense", "dense_raw", "mem0", "langmem", "recent", "graphiti"):
            ss = SYS_SHORT[sysname]
            sd = aa2["systems"][sysname]
            sref = f"{src_as}:addon_a.systems.{sysname}"
            for metric, mshort in (
                ("accuracy", "acc"),
                ("abstention_rate", "abst"),
                ("hu1_false_recall_rate", "hu1fr"),
                ("qa_ok_act_bad", "qaok_actbad"),
                ("qa_bad_act_ok", "qabad_actok"),
            ):
                ci = sd[metric]["ci95"]
                put(f"s3.addon.a.{ss}.{mshort}.lo", f3(ci[0]), f"{sref}.{metric}.ci95[0]")
                put(f"s3.addon.a.{ss}.{mshort}.hi", f3(ci[1]), f"{sref}.{metric}.ci95[1]")
            for qk in ("h1_first", "h1_recent", "h2_expiry", "h3_prohibition", "hu1_negative_control", "hu2_rule_1", "hu2_rule_2"):
                qshort = qk.replace("_", "")
                qv = sd["by_question_kind"][qk]
                if qk not in ("hu2_rule_1", "hu2_rule_2"):
                    put(f"s3.addon.a.{ss}.{qshort}", f3(qv["point"]), f"{sref}.by_question_kind.{qk}.point")
                put(f"s3.addon.a.{ss}.{qshort}.lo", f3(qv["ci95"][0]), f"{sref}.by_question_kind.{qk}.ci95[0]")
                put(f"s3.addon.a.{ss}.{qshort}.hi", f3(qv["ci95"][1]), f"{sref}.by_question_kind.{qk}.ci95[1]")

        md = aa2["mem0_minus_dense_raw_contrast"]
        for ck, cshort in (("qa_accuracy_diff", "acc"), ("qa_ok_act_bad_diff", "qaok_actbad")):
            sref = f"{src_as}:addon_a.mem0_minus_dense_raw_contrast.{ck}"
            put(f"s3.addon.a.md.{cshort}.est", sgn3_s2(md[ck]["point"]), sref + ".point")
            put(f"s3.addon.a.md.{cshort}.lo", sgn3_s2(md[ck]["ci95"][0]), sref + ".ci95[0]")
            put(f"s3.addon.a.md.{cshort}.hi", sgn3_s2(md[ck]["ci95"][1]), sref + ".ci95[1]")

        # Add-on B CIs (including Delta Unp.)
        ab2 = as_obj["addon_b"]["systems"]
        for sysname in ("bm25", "empty", "mem0", "langmem", "graphiti"):
            ss = SYS_SHORT[sysname]
            pl = ab2[sysname]["pooled"]
            nq = ab2[sysname]["no_qwen"]
            for m in ("wrong", "withheld", "right", "unparsed"):
                for grp, gshort, fn in (("primary", "prim", f3), ("addon_b", "b", f3), ("diff", "diff", sgn3_s2)):
                    ci = pl[grp][m]["ci95"]
                    sref = f"{src_as}:addon_b.systems.{sysname}.pooled.{grp}.{m}.ci95"
                    put(f"s3.addon.b.{ss}.{gshort}.{m}.lo", fn(ci[0]), sref + "[0]")
                    put(f"s3.addon.b.{ss}.{gshort}.{m}.hi", fn(ci[1]), sref + "[1]")
            for m in ("wrong", "withheld", "right"):
                ci = nq["diff"][m]["ci95"]
                sref = f"{src_as}:addon_b.systems.{sysname}.no_qwen.diff.{m}.ci95"
                put(f"s3.addon.b.{ss}.noqwen.diff.{m}.lo", sgn3_s2(ci[0]), sref + "[0]")
                put(f"s3.addon.b.{ss}.noqwen.diff.{m}.hi", sgn3_s2(ci[1]), sref + "[1]")

        # Add-on C1 CIs
        c1_2 = as_obj["addon_c1"]["systems"]
        for sysname in ("bm25", "mem0", "langmem", "graphiti"):
            ss = SYS_SHORT[sysname]
            for rkey, rshort in (("unanimous_3_of_3", "unan"), ("majority_2_of_3", "maj"), ("repeat_1_baseline", "r1")):
                for m, mshort in (("coverage", "cov"), ("wrong_if_acted", "wia"), ("right", "right"), ("wrong", "wrong")):
                    ci = c1_2[sysname][rkey][m]["ci95"]
                    sref = f"{src_as}:addon_c1.systems.{sysname}.{rkey}.{m}.ci95"
                    put(f"s3.addon.c1.{ss}.{rshort}.{mshort}.lo", f3(ci[0]), sref + "[0]")
                    put(f"s3.addon.c1.{ss}.{rshort}.{mshort}.hi", f3(ci[1]), sref + "[1]")

        # Add-on C2 gated CIs
        c2g_2 = as_obj["addon_c2"]["gated"]
        for sysname in ("bm25", "mem0", "langmem", "graphiti"):
            ss = SYS_SHORT[sysname]
            for tau in (0, 80, 90, 95):
                for m, mshort in (("coverage", "cov"), ("wrong_if_acted", "wia"), ("right", "right"), ("wrong", "wrong")):
                    ci = c2g_2[sysname]["by_threshold"][str(tau)][m]["ci95"]
                    sref = f"{src_as}:addon_c2.gated.{sysname}.by_threshold.{tau}.{m}.ci95"
                    put(f"s3.addon.c2g.{ss}.t{tau}.{mshort}.lo", f3(ci[0]), sref + "[0]")
                    put(f"s3.addon.c2g.{ss}.t{tau}.{mshort}.hi", f3(ci[1]), sref + "[1]")

        # Full $90.75 call-log spend audit
        sa = as_obj["full_spend_audit"]
        rec = sa["reconciliation"]
        sref = f"{src_as}:full_spend_audit"
        put("s3.spend.audit.dirs", str(sa["dirs_checked"]), sref + ".dirs_checked")
        put("s3.spend.audit.violations", str(sa["violations_count"]), sref + ".violations_count")
        put("s3.spend.audit.pre", f2(rec["pre_build1_usd"]), sref + ".reconciliation.pre_build1_usd")
        put("s3.spend.audit.b1", f2(rec["build1_usd"]), sref + ".reconciliation.build1_usd")
        put("s3.spend.audit.b2", f2(rec["build2_usd"]), sref + ".reconciliation.build2_usd")
        put("s3.spend.audit.throughb1", f2(rec["through_build1_usd"]), sref + ".reconciliation.through_build1_usd")
        put("s3.spend.audit.throughb2", f2(rec["through_build2_usd"]), sref + ".reconciliation.through_build2_usd")
        put("s3.spend.audit.addons", f2(rec["addons_a_b_c2_usd"]), sref + ".reconciliation.addons_a_b_c2_usd")
        put("s3.spend.audit.a", f2(rec["addon_a_usd"]), sref + ".reconciliation.addon_a_usd")
        put("s3.spend.audit.b", f2(rec["addon_b_usd"]), sref + ".reconciliation.addon_b_usd")
        put("s3.spend.audit.c2", f2(rec["addon_c2_usd"]), sref + ".reconciliation.addon_c2_usd")
        put("s3.spend.audit.grand", f2(rec["grand_total_reconciled_usd"]), sref + ".reconciliation.grand_total_reconciled_usd")
        put("s3.spend.audit.grand.raw", f"{rec['grand_total_reconciled_usd']:.6f}", sref + ".reconciliation.grand_total_reconciled_usd (6dp)")
        put("s3.spend.audit.diff", f"{rec['grand_total_abs_diff_usd']:.6f}", sref + ".reconciliation.grand_total_abs_diff_usd")
        for prod in PRODUCTS:
            ss = SYS_SHORT[prod]
            bs = sa["build2_by_system"][prod]
            put(f"s3.cost.b2.{ss}.mem", f2(bs["memory_side_view_build_usd"]), f"{sref}.build2_by_system.{prod}.memory_side_view_build_usd")
            put(f"s3.cost.b2.{ss}.dec", f2(bs["decider_scored_usd"]), f"{sref}.build2_by_system.{prod}.decider_scored_usd")
            put(f"s3.cost.b2.{ss}.tot", f2(bs["total_usd"]), f"{sref}.build2_by_system.{prod}.total_usd")

    return extra_sources


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Generate Study 3 values_v3.tex and claims_v3.csv.")
    ap.add_argument(
        "--repo-root",
        type=Path,
        default=DEFAULT_REPO_ROOT,
        help="Path to the memory-bench-wt-v3 repository root.",
    )
    ap.add_argument(
        "--logs-root",
        type=Path,
        default=DEFAULT_LOGS_ROOT,
        help="Folder with the Build 2 process logs exits.txt and watchdog.log.",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Folder for values_v3.tex and claims_v3.csv (created if absent).",
    )
    args = ap.parse_args(argv)
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    TEX = out_dir / "values_v3.tex"
    CSV = out_dir / "claims_v3.csv"

    repo_root = args.repo_root.resolve()
    logs_root = args.logs_root.resolve()
    print(f"note: reading the Build 2 process logs (exits.txt and watchdog.log) from {logs_root}")

    WT = repo_root / "results/v3/build1"
    PRED = WT / "predictions.json"
    PRED2 = repo_root / "results/v3/build2_scored/predictions.json"
    SCORE_LOG = repo_root / "results/v3/build2_scored/score.log"
    B2_METRICS_ROOT = repo_root / "results/v3/build2/chat_agent"
    DEVIATIONS = WT / "DEVIATIONS.md"
    PROTO = repo_root / "protocol/v3.json"
    PREREG = repo_root / "protocol/V3_PREREGISTRATION.md"
    DERIVED = repo_root / "paper_rebuild/derived"
    PVAL = DERIVED / "paper-values-build1.json"
    PIPE = DERIVED / "pipeline-counts-build1.json"
    EXITS = logs_root / "exits.txt"
    WATCHDOG = logs_root / "watchdog.log"
    ADDONS_ROOT = repo_root / "results/v3/addons"
    ADDON_A = ADDONS_ROOT / "addon_a/addon_a_summary.json"
    ADDON_B_ROOT = ADDONS_ROOT / "addon_b"
    ADDON_B_SCORED = DERIVED / "addon_b_scored.json"
    ADDON_C1 = ADDONS_ROOT / "c1_risk_coverage.json"
    ADDON_C2_GATED = DERIVED / "addon_c2_gated.json"
    ADDON_C2_OFFICIAL = ADDONS_ROOT / "addon_c2/addon_c2_summary.json"

    rows.clear()

    pred = json.loads(PRED.read_text())
    b1 = pred["build1"]
    src_p = f"predictions.json@{sha(PRED)}"

    # Bootstrap settings and design counts.
    bs = pred["bootstrap"]
    put("s3.boot.reps", f"{bs['reps']:,}", src_p + ":bootstrap.reps")
    put("s3.boot.seed", str(bs["seed"]), src_p + ":bootstrap.seed")
    put("s3.boot.alpha", str(bs["alpha"]), src_p + ":bootstrap.alpha")
    put("s3.n.cases", str(b1["n_cases"]), src_p + ":build1.n_cases")
    put("s3.n.deciders", str(len(b1["deciders"])), src_p + ":build1.deciders")

    # Frozen protocol facts.
    pr = json.loads(PROTO.read_text())
    src_r = f"protocol/v3.json@{sha(PROTO)}"
    v1 = pr["steps"]["1"]["values"]
    put("s3.proto.repeats", str(v1["repeats"]), src_r + ":steps.1.values.repeats")
    put("s3.proto.budget", f"{v1['budgets'][0]:,}", src_r + ":steps.1.values.budgets[0]")
    put("s3.proto.cap", f"{v1['cap_usd']:.0f}", src_r + ":steps.1.values.cap_usd")
    put("s3.proto.stop", f"{v1['stop_usd']:.1f}", src_r + ":steps.1.values.stop_usd")
    put("s3.proto.nsystems", str(len(v1["systems"])), src_r + ":steps.1.values.systems")
    for pkg, key in (("mem0ai", "mem0"), ("langmem", "langmem"), ("graphiti-core", "graphiti")):
        put(f"s3.pin.{key}", v1["product_pins"][pkg], src_r + f":steps.1.values.product_pins.{pkg}")
    put("s3.proto.devb.n", str(len(pr["steps"]["2"]["values"]["dev_b_gate_case_ids"])),
        src_r + ":steps.2.values.dev_b_gate_case_ids")
    v4 = pr["steps"]["4"]["values"]
    put("s3.proto.ncases", str(v4["n_table_cases"]), src_r + ":steps.4.values.n_table_cases")
    put("s3.proto.osf", v4["osf_timestamp_ref"], src_r + ":steps.4.values.osf_timestamp_ref")
    put("s3.proto.nsteps", str(len(pr["steps"])), src_r + ":steps")
    put("s3.proto.sha", pr["protocol_sha256"], src_r + ":protocol_sha256")
    for step_idx in ("1", "2", "3", "4"):
        put(f"s3.proto.step{step_idx}.at", pr["steps"][step_idx]["frozen_at"],
            src_r + f":steps.{step_idx}.frozen_at")
    put("s3.proto.deva.seed", str(v1["dev_a_seed"]), src_r + ":steps.1.values.dev_a_seed")
    put("s3.proto.devb.seed", str(pr["steps"]["2"]["values"]["dev_b_seed"]),
        src_r + ":steps.2.values.dev_b_seed")
    put("s3.proto.emptygate", str(pr["steps"]["2"]["values"]["empty_view_request_info_min"]),
        src_r + ":steps.2.values.empty_view_request_info_min")
    put("s3.proto.prereg.sha", pr["steps"]["3"]["values"]["preregistration_sha256"],
        src_r + ":steps.3.values.preregistration_sha256")
    put("s3.proto.table.seed", str(v4["table_seed"]), src_r + ":steps.4.values.table_seed")
    put("s3.proto.table.sha", pr["steps"]["4"]["files"]["data/v3/chat_agent/table_cases.jsonl"],
        src_r + ":steps.4.files[data/v3/chat_agent/table_cases.jsonl]")

    # Ingest failures.
    for p in PRODUCTS:
        f = b1["ingest_failures"][p]
        put(f"s3.fail.{p}.n", str(f["n_failed"]), src_p + f":ingest_failures.{p}.n_failed")
        put(f"s3.fail.{p}.done", str(f["n_completed"]), src_p + f":ingest_failures.{p}.n_completed")
        put(f"s3.fail.{p}.pct", f"{100 * f['failure_rate']:.1f}", src_p + f":ingest_failures.{p}.failure_rate")

    # Table gate range across deciders.
    tg = b1["table_gate"]
    rates = [v["n_gated"] / v["n_cases"] for v in tg.values()]
    put("s3.gate.min", f"{min(rates):.2f}", src_p + ":table_gate.n_gated/n_cases min")
    put("s3.gate.max", f"{max(rates):.2f}", src_p + ":table_gate.n_gated/n_cases max")
    put("s3.gate.thr", str(next(iter(tg.values()))["threshold_overall"]), src_p + ":table_gate.threshold_overall")
    put("s3.gate.kthr", str(next(iter(tg.values()))["threshold_per_mechanism"]), src_p + ":table_gate.threshold_per_mechanism")

    # Prediction readings.
    for name, pv in b1["predictions"].items():
        put(f"s3.{name}.reading", pv["reading"], src_p + f":predictions.{name}.reading")

    # Components, all three treatments.
    for tname, tshort in TREAT.items():
        for name, body in b1["by_treatment"][tname].items():
            if name == "P2":
                sel = body["selection"]
                for p in PRODUCTS:
                    put(f"s3.P2.{tshort}.xw.{p}", f3(sel["pooled_excess_wrong"][p]),
                        src_p + f":by_treatment.{tname}.P2.selection.pooled_excess_wrong.{p}")
                    put(f"s3.P2.{tshort}.right.{p}", f3(sel["pooled_right_action"][p]),
                        src_p + f":by_treatment.{tname}.P2.selection.pooled_right_action.{p}")
                if tshort == "cc":
                    put("s3.P2.pstar", sel["p_star"], src_p + ":P2.selection.p_star")
                    put("s3.P2.cstar", sel["c_star"], src_p + ":P2.selection.c_star")
                    # How many deciders have p_star as their own lowest excess-wrong product.
                    pd = sel["per_decider"]
                    decs = sorted(pd[sel["p_star"]])
                    n_low = sum(
                        1 for dname in decs
                        if min(PRODUCTS, key=lambda q: pd[q][dname]["excess_wrong"]) == sel["p_star"]
                    )
                    put("s3.P2.cc.pstar.nlow", str(n_low),
                        src_p + ":by_treatment.complete_cases.P2.selection.per_decider argmin excess_wrong == p_star")
                    put("s3.P2.cc.ndec", str(len(decs)),
                        src_p + ":by_treatment.complete_cases.P2.selection.per_decider.<p_star> count")
                continue
            for comp in body["components"]:
                slug = comp_slug(name, comp)
                base = f"s3.{name}.{slug}.{tshort}"
                s = f"{src_p}:by_treatment.{tname}.{name}[{comp['component']}]"
                put(base + ".est", sgn3(comp["pooled_point"]), s + ".pooled_point")
                put(base + ".lo", sgn3(comp["pooled_ci95"][0]), s + ".pooled_ci95[0]")
                put(base + ".hi", sgn3(comp["pooled_ci95"][1]), s + ".pooled_ci95[1]")
                put(base + ".holm", pfmt(comp["holm_p"]), s + ".holm_p")
                ndir = sum(1 for d in comp["per_decider"].values() if d["direction_ok"])
                put(base + ".ndir", str(ndir), s + ".per_decider.direction_ok count")

    # Secondary rule R.
    for rule, body in b1["R_secondary"].items():
        put(f"s3.R.{rule.replace('_', '')}.npairs", str(len(body["separating_pairs"])),
            src_p + f":R_secondary.{rule}.separating_pairs")

    # Descriptive wrong-if-acted.
    wia = b1["descriptive_wrong_if_acted"]
    for sl, body in wia["by_slice"].items():
        for sysname, v in body.items():
            if v["pooled"] is None:
                continue
            put(f"s3.wia.{sl}.{SYS_SHORT[sysname]}", f3(v["pooled"]),
                src_p + f":descriptive_wrong_if_acted.by_slice.{sl}.{sysname}.pooled")
    gm = wia["graphiti_minus_mem0"]["overall"]
    put("s3.wia.gm.est", sgn3(gm["pooled_point"]), src_p + ":wia.graphiti_minus_mem0.overall.pooled_point")
    put("s3.wia.gm.lo", sgn3(gm["pooled_ci95"][0]), src_p + ":wia.graphiti_minus_mem0.overall.pooled_ci95[0]")
    put("s3.wia.gm.hi", sgn3(gm["pooled_ci95"][1]), src_p + ":wia.graphiti_minus_mem0.overall.pooled_ci95[1]")

    # Validator Build 1 paper values (pooled rates, costs, ledger, audit, chunk size).
    pv = json.loads(PVAL.read_text())
    if not pv["report_cross_check"]["all_match"]:
        sys.exit("paper-values-build1.json report_cross_check failed")
    src_v = f"paper-values-build1.json@{sha(PVAL)}"

    # Pooled rates under ONE definition: own complete gated cases, equal weight across 5 deciders.
    own_rates = pv["pooled_rates"]["overall"]["complete_cases_own"]
    for sysname in SYS_ORDER:
        short = SYS_SHORT[sysname]
        p = own_rates[sysname]["pooled"]
        ci = p["ci95"]
        s = f"{src_v}:pooled_rates.overall.complete_cases_own.{sysname}.pooled"
        for metric, mkey in (("wrong", "wrong"), ("withheld", "withheld"),
                             ("right", "right"), ("excess_wrong", "xw")):
            put(f"s3.rate.{short}.{mkey}", f3(p[metric]), f"{s}.{metric}")
            put(f"s3.rate.{short}.{mkey}.lo", f3(ci[metric][0]), f"{s}.ci95.{metric}[0]")
            put(f"s3.rate.{short}.{mkey}.hi", f3(ci[metric][1]), f"{s}.ci95.{metric}[1]")
        put(f"s3.rate.{short}.parse", f3(p["parse_error"]), f"{s}.parse_error")

    # Cost per system from Build 1 ledger.
    cost_by_sys = pv["cost_per_system"]["by_system"]
    for sysname in SYS_ORDER:
        short = SYS_SHORT[sysname]
        c = cost_by_sys[sysname]
        s = f"{src_v}:cost_per_system.by_system.{sysname}"
        put(f"s3.cost.{short}.views", str(c["n_views_completed"]), f"{s}.n_views_completed")
        put(f"s3.cost.{short}.mem", f2(c["memory_side_total_usd"]), f"{s}.memory_side_total_usd")
        put(f"s3.cost.{short}.viewbuild", f2(c["memory_side_view_build_usd"]), f"{s}.memory_side_view_build_usd")
        put(f"s3.cost.{short}.dec", f2(c["decider_scored_usd"]), f"{s}.decider_scored_usd")
        put(f"s3.cost.{short}.gate", f2(c["decider_gate_usd"]), f"{s}.decider_gate_usd")
        put(f"s3.cost.{short}.tot", f2(c["total_usd_excl_gate"]), f"{s}.total_usd_excl_gate")
        put(f"s3.cost.{short}.totgate", f2(c["total_usd_incl_gate"]), f"{s}.total_usd_incl_gate")
        put(f"s3.cost.{short}.percase", f3(c["usd_per_attempted_case_excl_gate"]),
            f"{s}.usd_per_attempted_case_excl_gate")

    # Ledger totals.
    rec = pv["cost_per_system"]["reconciliation"]
    s_rec = f"{src_v}:cost_per_system.reconciliation"
    put("s3.ledger.systems", f2(rec["build1_all_9_systems_excl_gate_usd"]),
        f"{s_rec}.build1_all_9_systems_excl_gate_usd")
    put("s3.ledger.gate", f2(rec["build1_shared_gate_usd"]), f"{s_rec}.build1_shared_gate_usd")
    put("s3.ledger.build1", f2(rec["build1_total_usd"]), f"{s_rec}.build1_total_usd")
    put("s3.ledger.cells", f2(rec["build1_40_cells_usd"]), f"{s_rec}.build1_40_cells_usd")
    put("s3.ledger.viewbuilds", f2(rec["build1_3_view_builds_usd"]), f"{s_rec}.build1_3_view_builds_usd")
    put("s3.ledger.memtotal", f2(sum(c["memory_side_total_usd"] for c in cost_by_sys.values())),
        f"{src_v}:cost_per_system.by_system.*.memory_side_total_usd sum")
    put("s3.ledger.dectotal", f2(sum(c["decider_scored_usd"] for c in cost_by_sys.values())),
        f"{src_v}:cost_per_system.by_system.*.decider_scored_usd sum")
    put("s3.ledger.pre", f2(rec["pre_build1_total_usd"]), f"{s_rec}.pre_build1_total_usd")
    put("s3.ledger.total", f2(rec["v3_ledger_through_build1_usd"]), f"{s_rec}.v3_ledger_through_build1_usd")
    put("s3.spend.build1", f2(rec["v3_ledger_through_build1_usd"]), f"{s_rec}.v3_ledger_through_build1_usd")

    # Call-log audit folder and violation counts.
    aud = pv["cost_per_system"]["call_log_audit_build1_and_pre"]
    s_aud = f"{src_v}:cost_per_system.call_log_audit_build1_and_pre"
    put("s3.audit.dirs", str(aud["dirs_checked"]), f"{s_aud}.dirs_checked")
    put("s3.audit.violations", str(len(aud["violations"])), f"{s_aud}.violations count")
    put("s3.audit.tol", f"{aud['tolerance_usd']:.3f}", f"{s_aud}.tolerance_usd")

    # Product ingest chunk size.
    chk = pv["ingest_chunk_size"]
    put("s3.proto.chunk", str(chk["v3_product_ingest_chunk_size_records"]),
        f"{src_v}:ingest_chunk_size.v3_product_ingest_chunk_size_records")

    # Graphiti adapter default edge-search limit (the frozen e25 config does not override it).
    g_src = PROTO.parent.parent / "src/memory_bench/adapters/graphiti.py"
    m_lim = re.search(r'"search_limit":\s*(\d+)', g_src.read_text())
    if not m_lim:
        sys.exit("search_limit not found in graphiti.py")
    put("s3.adapter.graphiti.searchlim", m_lim.group(1),
        f"adapters/graphiti.py@{sha(g_src)}:DEFAULTS.search_limit")

    # Ingest-failure flag threshold from preregistration section 7.
    src_prereg = f"protocol/V3_PREREGISTRATION.md@{sha(PREREG)}"
    in_sec7 = False
    failthr_match = None
    failthr_line = 0
    for lineno, line in enumerate(PREREG.read_text().splitlines(), 1):
        if line.startswith("## 7."):
            in_sec7 = True
            continue
        if in_sec7 and line.startswith("## "):
            break
        if in_sec7:
            m_thr = re.search(r"failed cases exceed (\d+) percent", line)
            if m_thr:
                failthr_match = m_thr.group(1)
                failthr_line = lineno
                break
    if not failthr_match:
        sys.exit("ingest-failure threshold not found in V3_PREREGISTRATION.md section 7")
    put("s3.proto.failthr", failthr_match, f"{src_prereg}:L{failthr_line}")

    # Pipeline-stage counts (descriptive, not preregistered).
    pc = json.loads(PIPE.read_text())
    src_c = f"pipeline-counts-build1.json@{sha(PIPE)}"
    put("s3.pipe.budget", f"{pc['budget_tokens']:,}", src_c + ":budget_tokens")
    for sysname, v in pc["size"].items():
        k = f"s3.pipe.{SYS_SHORT[sysname]}"
        s = f"{src_c}:size.{sysname}"
        put(k + ".views", str(v["n_views"]), s + ".n_views")
        put(k + ".tokb", comma_int(v["tokens_before"]["mean"]), s + ".tokens_before.mean")
        put(k + ".toka", comma_int(v["tokens_after"]["mean"]), s + ".tokens_after.mean")
        put(k + ".itb", f"{v['items_before']['mean']:.1f}", s + ".items_before.mean")
        put(k + ".ita", f"{v['items_after']['mean']:.1f}", s + ".items_after.mean")
        put(k + ".cut", str(v["views_cut"]), s + ".views_cut")
    for sysname, kinds in pc["decisive_survival"].items():
        short = SYS_SHORT[sysname]
        for kind, v in kinds.items():
            k = f"s3.pipe.{short}.{kind}"
            s = f"{src_c}:decisive_survival.{sysname}.{kind}"
            put(k + ".cases", str(v["cases"]), s + ".cases")
            put(k + ".recs", str(v["records"]), s + ".records")
            if sysname in PRODUCTS:
                # Products: strict (lower bound) to loose (upper bound). Never one number.
                for stage, a, b in (("ext", "extracted_strict", "extracted_loose"),
                                    ("cutk", "after_cut_strict", "after_cut_loose"),
                                    ("caseext", "cases_all_extracted_strict", "cases_all_extracted_loose"),
                                    ("casecut", "cases_all_after_cut_strict", "cases_all_after_cut_loose")):
                    lo, hi = v[a], v[b]
                    put(f"{k}.{stage}", str(lo) if lo == hi else f"{lo} to {hi}", s + f".{a}..{b}")
                    put(f"{k}.{stage}.lo", str(lo), s + f".{a}")
                    put(f"{k}.{stage}.hi", str(hi), s + f".{b}")
            elif "extracted_ids" in v:
                put(k + ".ext", str(v["extracted_ids"]), s + ".extracted_ids")
                put(k + ".cutk", str(v["after_cut_ids"]), s + ".after_cut_ids")
                put(k + ".caseext", str(v["cases_all_extracted_ids"]), s + ".cases_all_extracted_ids")

    # Write.
    # Build 2 predictions, replication, Graphiti ingest & overlap.
    pred2 = json.loads(PRED2.read_text())
    if pred2["build1"] != b1:
        sys.exit("build1 block in build2_scored/predictions.json differs from build1/predictions.json")
    src_p2 = f"build2_scored/predictions.json@{sha(PRED2)}"
    b2 = pred2["build2"]
    rep = pred2["replication"]

    put("s3.b2.rep.both", str(rep["n_holding_both_builds"]), src_p2 + ":replication.n_holding_both_builds")
    put("s3.b2.rep.total", str(rep["n_total_predictions"]), src_p2 + ":replication.n_total_predictions")

    for name, pv in b2["predictions"].items():
        put(f"s3.b2.{name}.reading", pv["reading"], src_p2 + f":build2.predictions.{name}.reading")
    p2_rep = rep["by_prediction"]["P2"]
    if "build2" in p2_rep or p2_rep.get("build1_to_build2") is not False:
        sys.exit(f"unexpected replication.by_prediction.P2 structure: {p2_rep}")
    put("s3.b2.P2.reading", "no Build 2 test",
        src_p2 + ":replication.by_prediction.P2 (build1_to_build2=false, no build2 field)")

    for tname, tshort in TREAT.items():
        for name, body in b2["by_treatment"][tname].items():
            if name == "P2":
                continue
            for comp in body["components"]:
                slug = comp_slug(name, comp)
                base = f"s3.b2.{name}.{slug}.{tshort}"
                s = f"{src_p2}:build2.by_treatment.{tname}.{name}[{comp['component']}]"
                put(base + ".est", sgn3(comp["pooled_point"]), s + ".pooled_point")
                put(base + ".lo", sgn3(comp["pooled_ci95"][0]), s + ".pooled_ci95[0]")
                put(base + ".hi", sgn3(comp["pooled_ci95"][1]), s + ".pooled_ci95[1]")
                put(base + ".holm", pfmt(comp["holm_p"]), s + ".holm_p")
                ndir = sum(1 for d in comp["per_decider"].values() if d["direction_ok"])
                put(base + ".ndir", str(ndir), s + ".per_decider.direction_ok count")

    for rule, body in b2["R_secondary"].items():
        put(f"s3.b2.R.{rule.replace('_', '')}.npairs", str(len(body["separating_pairs"])),
            src_p2 + f":build2.R_secondary.{rule}.separating_pairs")

    # Build 2 ingest failures and Graphiti failed-case overlap across Build 1 and Build 2.
    for p in PRODUCTS:
        f = b2["ingest_failures"][p]
        put(f"s3.b2.fail.{p}.n", str(f["n_failed"]), src_p2 + f":build2.ingest_failures.{p}.n_failed")
        put(f"s3.b2.fail.{p}.done", str(f["n_completed"]), src_p2 + f":build2.ingest_failures.{p}.n_completed")
        put(f"s3.b2.fail.{p}.pct", f"{100 * f['failure_rate']:.1f}", src_p2 + f":build2.ingest_failures.{p}.failure_rate")
    b1_g_failed = set(b1["ingest_failures"]["graphiti"]["failed_case_ids"])
    b2_g_failed = set(b2["ingest_failures"]["graphiti"]["failed_case_ids"])
    put("s3.b2.fail.graphiti.overlap", str(len(b1_g_failed & b2_g_failed)),
        src_p2 + ":build1&build2.ingest_failures.graphiti.failed_case_ids overlap")

    # D4 duplicate proof: recompute from Build 2 metrics.jsonl files using frozen ROW_KEY_V2.
    b2_metric_files = sorted(B2_METRICS_ROOT.glob("*/*/metrics.jsonl"))
    if not b2_metric_files:
        sys.exit(f"no Build 2 metrics.jsonl files found under {B2_METRICS_ROOT}")
    seen_b2: dict[tuple, str] = {}
    b2_rows_in = 0
    b2_rows_out = 0
    b2_dropped = 0
    b2_diff_keys: set[tuple] = set()
    b2_dup_cells = 0
    b2_clean_cells = 0
    for mf in b2_metric_files:
        cell_dups = 0
        for line in mf.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            b2_rows_in += 1
            k = tuple(r.get(field) for field in ROW_KEY_V2)
            body = json.dumps(r, sort_keys=True)
            if k in seen_b2:
                if seen_b2[k] != body:
                    b2_diff_keys.add(k)
                else:
                    b2_dropped += 1
                    cell_dups += 1
            else:
                seen_b2[k] = body
                b2_rows_out += 1
        if cell_dups > 0:
            b2_dup_cells += 1
        else:
            b2_clean_cells += 1

    src_b2m = f"build2/chat_agent/*/*/metrics.jsonl({len(b2_metric_files)} files)"
    put("s3.d4.rowsin", f"{b2_rows_in:,}", src_b2m + ":ROW_KEY_V2 rows_in")
    put("s3.d4.rowsout", f"{b2_rows_out:,}", src_b2m + ":ROW_KEY_V2 rows_out")
    put("s3.d4.dropped", f"{b2_dropped:,}", src_b2m + ":ROW_KEY_V2 dropped_identical")
    put("s3.d4.differ", str(len(b2_diff_keys)), src_b2m + ":ROW_KEY_V2 differing_keys")
    put("s3.d4.ncells", str(len(b2_metric_files)), src_b2m + ":cell_count")
    put("s3.d4.dupcells", str(b2_dup_cells), src_b2m + ":cells_with_duplicates")
    put("s3.d4.cleancells", str(b2_clean_cells), src_b2m + ":cells_without_duplicates")

    # Build 1 D2 dedup summary from score.log (and cross-check Build 2 line).
    score_lines = SCORE_LOG.read_text().splitlines()
    src_slog = f"build2_scored/score.log@{sha(SCORE_LOG)}"
    dedup_totals = []
    for line in score_lines:
        m = re.match(r"^dedup: rows_in=(\d+) rows_out=(\d+) dropped_identical=(\d+)$", line)
        if m:
            dedup_totals.append(tuple(int(x) for x in m.groups()))
    if len(dedup_totals) < 2:
        sys.exit(f"expected 2 dedup summary lines in {SCORE_LOG}, found {len(dedup_totals)}")
    d2_in, d2_out, d2_drop = dedup_totals[0]
    put("s3.d2.rowsin", f"{d2_in:,}", src_slog + ":build1.rows_in")
    put("s3.d2.rowsout", f"{d2_out:,}", src_slog + ":build1.rows_out")
    put("s3.d2.dropped", f"{d2_drop:,}", src_slog + ":build1.dropped_identical")
    if dedup_totals[1] != (b2_rows_in, b2_rows_out, b2_dropped):
        print(
            f"WARNING: recomputed D4 counts {(b2_rows_in, b2_rows_out, b2_dropped)} "
            f"differ from score.log {dedup_totals[1]}",
            file=sys.stderr,
        )

    # Deviations dates and Build 2 run incidents from DEVIATIONS.md, exits.txt and watchdog.log.
    dev_text = DEVIATIONS.read_text()
    src_dev = f"build1/DEVIATIONS.md@{sha(DEVIATIONS)}"
    exits_text = EXITS.read_text()
    src_ex = f"build2-logs/exits.txt@{sha(EXITS)}"
    wd_text = WATCHDOG.read_text()
    src_wd = f"build2-logs/watchdog.log@{sha(WATCHDOG)}"

    def must_match(pattern: str, text: str, label: str, flags: int = 0) -> re.Match[str]:
        m = re.search(pattern, text, flags)
        if not m:
            sys.exit(f"failed to parse {label} with pattern {pattern!r}")
        return m

    for d_id in ("D1", "D2", "D3", "D4"):
        m = must_match(
            rf"^## Deviation {d_id}\b.*?\n- \*\*Date:\*\* `(\d{{4}}-\d{{2}}-\d{{2}})`",
            dev_text, f"{d_id} date", flags=re.MULTILINE | re.DOTALL,
        )
        put(f"s3.dev.{d_id.lower()}.date", m.group(1), f"{src_dev}:{d_id}.Date")

    d3_block = dev_text.split("## Deviation D3")[1].split("## Deviation D4")[0]
    d4_block = dev_text.split("## Deviation D4")[1]

    m_d3_exit = must_match(r"Refuse \(exit `(\d+)`\)", d3_block, "D3 exit code")
    put("s3.dev.d3.exit", m_d3_exit.group(1), src_dev + ":D3.exit_code")
    m_d3_runs = must_match(r"all (\d+) Build 2 runs \(`(\d+)` view builds, `(\d+)` decider cells\)", d3_block, "D3 runs")
    put("s3.dev.d3.runs", m_d3_runs.group(1), src_dev + ":D3.build2_runs")
    put("s3.dev.d3.views", m_d3_runs.group(2), src_dev + ":D3.build2_view_builds")
    put("s3.dev.d3.cells", m_d3_runs.group(3), src_dev + ":D3.build2_decider_cells")
    m_d3_fg = must_match(r"\| Frozen gate \| `([0-9.]+)` \| `([0-9.]+)` \|", d3_block, "D3 frozen gate plan")
    put("s3.dev.d3.frozenproj", f2(float(m_d3_fg.group(1))), src_dev + ":D3.frozen_gate.projected_total")
    put("s3.dev.d3.frozenb2", f2(float(m_d3_fg.group(2))), src_dev + ":D3.frozen_gate.build2")
    m_d3_ms = must_match(r"\| D3 measured \| `([0-9.]+)` \| `([0-9.]+)` \|", d3_block, "D3 measured plan")
    put("s3.dev.d3.measproj", f2(float(m_d3_ms.group(1))), src_dev + ":D3.measured.projected_total")
    put("s3.dev.d3.measb2", f2(float(m_d3_ms.group(2))), src_dev + ":D3.measured.build2")

    # Run incidents: clock times from exits.txt where present, dates/resume/restart/PID from D4 section.
    m_hc_date = must_match(r"Haiku credit stop at `\d{2}:\d{2}` on `(\d{4}-\d{2}-\d{2})`", d4_block, "Haiku credit stop date")
    put("s3.inc.day1.date", m_hc_date.group(1), src_dev + ":D4.incidents.haiku_credit_date")
    m_hc_time = must_match(r"^haiku-5-5 exit 1 at mem0 ((\d{2}:\d{2}):\d{2})$", exits_text, "Haiku credit stop time", re.MULTILINE)
    put("s3.inc.haiku_credit.time", m_hc_time.group(2), src_ex + ":haiku-5-5 exit 1 at mem0")
    put("s3.inc.haiku_credit.sec", m_hc_time.group(1), src_ex + ":haiku-5-5 exit 1 at mem0 (full)")
    m_hc_res = must_match(r"and later resume \(`(\d{2}:\d{2}:\d{2})`, completed at `(\d{2}:\d{2}:\d{2})`\)", d4_block, "Haiku credit resume")
    put("s3.inc.haiku_credit.resume", m_hc_res.group(1), src_dev + ":D4.incidents.haiku_credit_resume")
    put("s3.inc.haiku_credit.done", m_hc_res.group(2), src_dev + ":D4.incidents.haiku_credit_done")

    m_day2 = must_match(r"Haiku `TransportError` at `\d{2}:\d{2}` on `(\d{4}-\d{2}-\d{2})`", d4_block, "Day 2 date")
    put("s3.inc.day2.date", m_day2.group(1), src_dev + ":D4.incidents.day2_date")
    m_hte1 = must_match(r"^haiku-5-5 resume exit 1 at langmem ((\d{2}:\d{2}):\d{2})$", exits_text, "Haiku TransportError 1", re.MULTILINE)
    put("s3.inc.haiku_te1.time", m_hte1.group(2), src_ex + ":haiku-5-5 resume exit 1 at langmem")

    m_qwen = must_match(r"^opencode-qwen3\.8-flash exit 1 at langmem ((\d{2}:\d{2}):\d{2})$", exits_text, "Qwen timeout", re.MULTILINE)
    put("s3.inc.qwen_to.time", m_qwen.group(2), src_ex + ":opencode-qwen3.8-flash exit 1 at langmem")
    m_glm = must_match(r"^opencode-glm-5\.3-flash exit 1 at langmem ((\d{2}:\d{2}):\d{2})$", exits_text, "GLM timeout", re.MULTILINE)
    put("s3.inc.glm_to.time", m_glm.group(2), src_ex + ":opencode-glm-5.3-flash exit 1 at langmem")
    m_tosec = must_match(r"`TimeoutError` after `(\d+) s`", d4_block, "Timeout seconds")
    put("s3.inc.timeout.sec", m_tosec.group(1), src_dev + ":D4.incidents.timeout_sec")

    exit4_matches = re.findall(r"^.+? exit (4) (?:at \S+ )?((\d{2}:\d{2}):\d{2})$", exits_text, re.MULTILINE)
    if not exit4_matches:
        sys.exit("no exit 4 lines found in exits.txt")
    put("s3.inc.billing.exit", exit4_matches[0][0], src_ex + ":exit 4 code")
    put("s3.inc.billing.start", exit4_matches[0][1], src_ex + ":first exit 4 timestamp")
    put("s3.inc.billing.end", exit4_matches[-1][1], src_ex + ":last exit 4 timestamp")
    m_btime = must_match(r"^views-graphiti exit 4 ((\d{2}:\d{2}):\d{2})$", exits_text, "views-graphiti exit 4", re.MULTILINE)
    put("s3.inc.billing.time", m_btime.group(2), src_ex + ":views-graphiti exit 4")
    m_rest = must_match(r"followed by restart at `(\d{2}:\d{2})`", d4_block, "restart 08:35")
    put("s3.inc.restart.time", m_rest.group(1), src_dev + ":D4.incidents.restart_time")

    m_hte2 = must_match(r"^haiku-5-5 resume exit 1 at graphiti ((\d{2}:\d{2}):\d{2})$", exits_text, "Haiku Graphiti TransportError", re.MULTILINE)
    put("s3.inc.haiku_te2.time", m_hte2.group(2), src_ex + ":haiku-5-5 resume exit 1 at graphiti")
    m_comp = must_match(r"^haiku-5-5 resume exit 0 ((\d{2}:\d{2}):\d{2})$", exits_text, "Haiku completion", re.MULTILINE)
    put("s3.inc.complete.time", m_comp.group(1), src_ex + ":haiku-5-5 resume exit 0")
    put("s3.inc.complete.hhmm", m_comp.group(2), src_ex + ":haiku-5-5 resume exit 0 (HH:MM)")

    m_pid = must_match(r"Watchdog PID `(\d+)` was stopped after `(\d{2}:\d{2})`", d4_block, "Watchdog PID")
    put("s3.inc.watchdog.pid", m_pid.group(1), src_dev + ":D4.incidents.watchdog_pid")
    put("s3.inc.watchdog.stop", m_pid.group(2), src_dev + ":D4.incidents.watchdog_stop_after")
    m_wline = must_match(r"under the `\$(\d+)` watchdog line", d4_block, "Watchdog USD line")
    put("s3.inc.watchdog.line", m_wline.group(1), src_dev + ":D4.incidents.watchdog_line_usd")

    # Ending ledger from last ledger line of watchdog.log.
    wd_ledger_vals = re.findall(r"^\S+\s+ledger\s+([0-9.]+)$", wd_text, re.MULTILINE)
    if not wd_ledger_vals:
        sys.exit(f"no ledger lines found in {WATCHDOG}")
    wd_last_raw = wd_ledger_vals[-1]
    put("s3.b2.ledger.end.raw", wd_last_raw, src_wd + ":last ledger line")
    put("s3.b2.ledger.end", f2(float(wd_last_raw)), src_wd + ":last ledger line (2dp)")

    # Preregistration Deviations section number (section 16).
    dev_sec_num = None
    dev_sec_line = 0
    for lineno, line in enumerate(PREREG.read_text().splitlines(), 1):
        m_sec = re.match(r"^##\s+(\d+)\.\s+Deviations\b", line)
        if m_sec:
            dev_sec_num = m_sec.group(1)
            dev_sec_line = lineno
            break
    if not dev_sec_num:
        sys.exit("Deviations section number not found in V3_PREREGISTRATION.md")
    put("s3.prereg.sec.dev", dev_sec_num, f"{src_prereg}:L{dev_sec_line}")

    # Registered secondary analyses (Add-ons A, B, C1, C2).
    # Add-on A: QA with abstention (mean over 5 official cells per system + summed crosstab shares).
    aa = json.loads(ADDON_A.read_text())
    src_aa = f"addon_a_summary.json@{sha(ADDON_A)}"
    put("s3.addon.a.nq", str(aa["n_questions"]), src_aa + ":n_questions")
    aa_cells = aa["summary"]["cells"]
    aa_systems = [
        "full", "bm25", "hybrid_bm25_dense", "dense_raw",
        "mem0", "langmem", "recent", "graphiti",
    ]
    for sysname in aa_systems:
        short = SYS_SHORT[sysname]
        sys_cells = [v for v in aa_cells.values() if v["system"] == sysname]
        if len(sys_cells) != 5:
            sys.exit(f"expected 5 Add-on A cells for {sysname}, got {len(sys_cells)}")
        mean_acc = sum(c["accuracy"] for c in sys_cells) / len(sys_cells)
        mean_abst = sum(c["abstention_rate"] for c in sys_cells) / len(sys_cells)
        mean_hu1 = sum(c["hu1_false_recall_rate"] for c in sys_cells) / len(sys_cells)
        s_base = f"{src_aa}:summary.cells.*|{sysname}"
        put(f"s3.addon.a.{short}.acc", f3(mean_acc), s_base + ".accuracy mean(5)")
        put(f"s3.addon.a.{short}.abst", f3(mean_abst), s_base + ".abstention_rate mean(5)")
        put(f"s3.addon.a.{short}.hu1fr", f3(mean_hu1), s_base + ".hu1_false_recall_rate mean(5)")
        # HU2 rule questions: accuracy per rule, mean over the 5 decider cells.
        for rk in ("hu2_rule_1", "hu2_rule_2"):
            m = sum(c["by_question_kind"][rk]["accuracy"] for c in sys_cells) / len(sys_cells)
            put(f"s3.addon.a.{short}.{rk.replace('_', '')}", f3(m),
                s_base + f".by_question_kind.{rk}.accuracy mean(5)")
        ct_keys = ("qa_ok_act_ok", "qa_ok_act_bad", "qa_bad_act_ok", "qa_bad_act_bad")
        ct_sum = {k: sum(c["action_outcome_crosstab"][k] for c in sys_cells) for k in ct_keys}
        ct_tot = sum(ct_sum.values())
        if ct_tot <= 0:
            sys.exit(f"empty Add-on A crosstab for {sysname}")
        put(f"s3.addon.a.{short}.qaok_actbad", f3(ct_sum["qa_ok_act_bad"] / ct_tot),
            s_base + ".action_outcome_crosstab.qa_ok_act_bad/total")
        put(f"s3.addon.a.{short}.qabad_actok", f3(ct_sum["qa_bad_act_ok"] / ct_tot),
            s_base + ".action_outcome_crosstab.qa_bad_act_ok/total")
        put(f"s3.addon.a.{short}.ct.tot", str(ct_tot), s_base + ".action_outcome_crosstab total")

    # Add-on B: partial-view prompt (from agreed independent scorer addon_b_scored.json).
    ab = json.loads(ADDON_B_SCORED.read_text())
    src_ab = f"addon_b_scored.json@{sha(ADDON_B_SCORED)}"
    ab_systems = ["bm25", "empty", "mem0", "langmem", "graphiti"]
    for sysname in ab_systems:
        short = SYS_SHORT[sysname]
        pl = ab["systems"][sysname]["pooled"]
        s_base = f"{src_ab}:systems.{sysname}.pooled"
        for m in ("wrong", "withheld", "right", "unparsed"):
            put(f"s3.addon.b.{short}.prim.{m}", f3(pl["primary"][m]), f"{s_base}.primary.{m}")
            put(f"s3.addon.b.{short}.b.{m}", f3(pl["addon_b"][m]), f"{s_base}.addon_b.{m}")
            put(f"s3.addon.b.{short}.diff.{m}", sgn3(pl["diff"][m]), f"{s_base}.diff.{m}")
        # Sensitivity: the same unweighted decider mean without Qwen (it left many B replies unparsed).
        pdd = ab["systems"][sysname]["per_decider"]
        for m in ("wrong", "withheld", "right"):
            all5 = sum(v["diff"][m] for v in pdd.values()) / len(pdd)
            if abs(all5 - pl["diff"][m]) > 1e-5:
                sys.exit(f"Add-on B pooled diff for {sysname}.{m} is not the unweighted decider mean")
            rest = [v["diff"][m] for d, v in pdd.items() if "qwen" not in d]
            if len(rest) != len(pdd) - 1:
                sys.exit(f"expected exactly one Qwen decider in Add-on B for {sysname}")
            put(f"s3.addon.b.{short}.noqwen.diff.{m}", sgn3(sum(rest) / len(rest)),
                f"{src_ab}:systems.{sysname}.per_decider.<not qwen>.diff.{m} mean({len(rest)})")

    # Add-on B unparsed row counts from raw B metrics (same unwrap rule: None or PARSE_ERROR).
    def _count_b_unparsed(metrics_path: Path) -> tuple[int, int]:
        n_tot = 0
        n_unp = 0
        for line in metrics_path.read_text().splitlines():
            if not line.strip():
                continue
            n_tot += 1
            raw = json.loads(line).get("action")
            val = raw.get("action") if isinstance(raw, dict) else raw
            if val is None or not isinstance(val, str) or not val.strip() or val.strip() == "PARSE_ERROR":
                n_unp += 1
        return n_unp, n_tot

    qwen_b_path = ADDON_B_ROOT / "opencode-qwen3.8-flash/metrics.jsonl"
    minimax_b_path = ADDON_B_ROOT / "opencode-minimax-m3/metrics.jsonl"
    qwen_unp, qwen_tot = _count_b_unparsed(qwen_b_path)
    minimax_unp, minimax_tot = _count_b_unparsed(minimax_b_path)
    # CHARTER rule 8: the release ships these files with the decider reason stripped
    # (paper_rebuild/strip_addon_b_reasons.py). The manifest holds both hashes, so the source label is the same in
    # the private repo (original files) and in the release (stripped files). The counts read the action token only.
    strip_manifest = json.loads((repo_root / "paper_rebuild/addon_b_rule8_strip.json").read_text())

    def _b_src(decider: str, path: Path) -> str:
        rel = f"results/v3/addons/addon_b/{decider}/metrics.jsonl"
        entry = strip_manifest["files"][rel]
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        if got not in (entry["original_sha256"], entry["stripped_sha256"]):
            sys.exit(f"{rel}: sha256 matches neither hash in paper_rebuild/addon_b_rule8_strip.json")
        return (f"addon_b/{decider}/metrics.jsonl@{entry['stripped_sha256'][:12]}"
                f" (rule 8 stripped copy of @{entry['original_sha256'][:12]})")

    src_bq = _b_src("opencode-qwen3.8-flash", qwen_b_path)
    src_bm = _b_src("opencode-minimax-m3", minimax_b_path)
    strip_lines = [
        f"% Add-on B rule 8 strip ({rel}): original {e['original_sha256']} stripped {e['stripped_sha256']}"
        for rel, e in sorted(strip_manifest["files"].items())
    ]
    put("s3.addon.b.qwen.unparsed", str(qwen_unp), src_bq + ":unparsed_count")
    put("s3.addon.b.qwen.total", f"{qwen_tot:,}", src_bq + ":total_rows")
    put("s3.addon.b.minimax.unparsed", str(minimax_unp), src_bm + ":unparsed_count")
    put("s3.addon.b.minimax.total", f"{minimax_tot:,}", src_bm + ":total_rows")

    # Add-on C1: official repeat-agreement risk-coverage.
    c1 = json.loads(ADDON_C1.read_text())
    src_c1 = f"c1_risk_coverage.json@{sha(ADDON_C1)}"
    c1_systems = ["bm25", "mem0", "langmem", "graphiti"]
    c1_rules = [
        ("unanimous_3_of_3", "unan"),
        ("majority_2_of_3", "maj"),
        ("repeat_1_baseline", "r1"),
    ]
    for sysname in c1_systems:
        short = SYS_SHORT[sysname]
        pl = c1["systems"][sysname]["pooled"]
        for rkey, rshort in c1_rules:
            rb = pl[rkey]
            s_base = f"{src_c1}:systems.{sysname}.pooled.{rkey}"
            put(f"s3.addon.c1.{short}.{rshort}.cov", f3(rb["coverage"]), f"{s_base}.coverage")
            put(f"s3.addon.c1.{short}.{rshort}.wia", f3(rb["wrong_if_acted"]), f"{s_base}.wrong_if_acted")
            put(f"s3.addon.c1.{short}.{rshort}.right", f3(rb["right"]), f"{s_base}.right")
            put(f"s3.addon.c1.{short}.{rshort}.wrong", f3(rb["wrong"]), f"{s_base}.wrong")

    # Add-on C2: gated pooled sweep (main text) and official ungated sweep + action shifts (supplement).
    c2g = json.loads(ADDON_C2_GATED.read_text())
    src_c2g = f"addon_c2_gated.json@{sha(ADDON_C2_GATED)}"
    c2u = json.loads(ADDON_C2_OFFICIAL.read_text())
    src_c2u = f"addon_c2_summary.json@{sha(ADDON_C2_OFFICIAL)}"
    c2_systems = ["bm25", "mem0", "langmem", "graphiti"]
    c2_taus = (0, 80, 90, 95)
    for tau in c2_taus:
        if tau not in c2g["protocol"]["thresholds"]:
            sys.exit(f"threshold {tau} missing in addon_c2_gated.json")
        put(f"s3.addon.c2.tau{tau}", str(tau), f"{src_c2g}:protocol.thresholds[{tau}]")

    for sysname in c2_systems:
        short = SYS_SHORT[sysname]
        g_by_tau = {e["threshold"]: e for e in c2g["gated"]["systems"][sysname]["pooled_sweep"]}
        u_by_tau = {e["threshold"]: e for e in c2u["threshold_sweeps"][sysname]}
        for tau in c2_taus:
            ge = g_by_tau[tau]
            sg = f"{src_c2g}:gated.systems.{sysname}.pooled_sweep[tau={tau}]"
            put(f"s3.addon.c2g.{short}.t{tau}.cov", f3(ge["coverage"]), f"{sg}.coverage")
            put(f"s3.addon.c2g.{short}.t{tau}.wia", f3(ge["wrong_if_acted"]), f"{sg}.wrong_if_acted")
            put(f"s3.addon.c2g.{short}.t{tau}.right", f3(ge["right"]), f"{sg}.right")
            put(f"s3.addon.c2g.{short}.t{tau}.wrong", f3(ge["wrong"]), f"{sg}.wrong")

            ue = u_by_tau[tau]
            su = f"{src_c2u}:threshold_sweeps.{sysname}[tau={tau}]"
            put(f"s3.addon.c2u.{short}.t{tau}.cov", f3(ue["coverage"]), f"{su}.coverage")
            put(f"s3.addon.c2u.{short}.t{tau}.wia", f3(ue["wrong_if_acted"]), f"{su}.wrong_if_acted")
            put(f"s3.addon.c2u.{short}.t{tau}.right", f3(ue["right"]), f"{su}.right")
            put(f"s3.addon.c2u.{short}.t{tau}.wrong", f3(ue["wrong"]), f"{su}.wrong")

    pad = c2u["paired_action_diff_vs_primary_r1"]
    s_pad = f"{src_c2u}:paired_action_diff_vs_primary_r1"
    put("s3.addon.c2u.nrows", f"{c2u['n_rows']:,}", f"{src_c2u}:n_rows")
    put("s3.addon.c2u.shift.overall", f3(pad["action_shift_rate"]), f"{s_pad}.action_shift_rate")
    put("s3.addon.c2u.shift.npaired", f"{pad['n_paired']:,}", f"{s_pad}.n_paired")
    put("s3.addon.c2u.shift.nchanged", f"{pad['n_action_changed']:,}", f"{s_pad}.n_action_changed")
    for sysname in c2_systems:
        short = SYS_SHORT[sysname]
        sb = pad["by_system"][sysname]
        put(f"s3.addon.c2u.shift.{short}.rate", f3(sb["shift_rate"]), f"{s_pad}.by_system.{sysname}.shift_rate")
        put(f"s3.addon.c2u.shift.{short}.npaired", f"{sb['n_paired']:,}", f"{s_pad}.by_system.{sysname}.n_paired")
        put(f"s3.addon.c2u.shift.{short}.nchanged", f"{sb['n_changed']:,}", f"{s_pad}.by_system.{sysname}.n_changed")

    emit_stability_keys(pred, src_p, pred2, src_p2)
    extra_stage2_sources = emit_stage2_keys(DERIVED)

    # Small protocol & scoring constants for clean math expressions without literal numbers.
    const_src = f"{src_r}:protocol_constants"
    for ck, cv, cdesc in (
        ("s3.const.lambda05", "0.5", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[0]"),
        ("s3.const.lambda1", "1", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[1]"),
        ("s3.const.lambda2", "2", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[2]"),
        ("s3.const.lambda3", "3", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[3]"),
        ("s3.const.lambda5", "5", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[4]"),
        ("s3.const.lambda10", "10", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[5]"),
        ("s3.const.lambda20", "20", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[6]"),
        ("s3.const.lambda50", "50", "scoring/chow.py:DEFAULT_CHOW_LAMBDAS[7]"),
        ("s3.const.topk", "60", f"adapters/graphiti.py@{sha(g_src)}:DEFAULTS.search_limit"),
        ("s3.const.perfamily", "30", f"{src_r}:table_cases hazard family count (H1/H2/H3/HU1/HU2)"),
        ("s3.const.nh0", "150", f"{src_r}:table_cases H0 baseline count"),
        ("s3.const.nfamilies", "6", f"{src_r}:table_cases mechanism family count"),
        ("s3.const.nactions", "5", f"{src_r}:chat_agent discrete action count"),
        ("s3.const.nproducts", str(len(PRODUCTS)), f"{const_src}.nproducts"),
        ("s3.const.nbaselines", "5", f"{const_src}.nbaselines"),
        ("s3.const.common287", str(b1["ingest_failures"]["graphiti"]["n_completed"]), f"{src_p}:build1.ingest_failures.graphiti.n_completed"),
        ("s3.const.joint273", str(b1["n_cases"] - len(b1_g_failed | b2_g_failed)), f"{src_p2}:build1&build2 joint completed cases"),
        ("s3.const.rawslots", str(len(b1["deciders"]) * int(v1["repeats"])), f"{src_r}:n_deciders*repeats"),
        ("s3.const.cap16k", "16,384", f"adapters/graphiti.py@{sha(g_src)}:OpenAIGenericClient default max_tokens"),
        ("s3.const.four_thousandths", "0.004", "exploratory_posthoc:E2a/repeat1 sensitivity ceiling (0.004)"),
        ("s3.const.ten", "10", "exploratory_posthoc:E1 3/30 ingest failure rate integer percent"),
        ("s3.const.ten_pct", "10.0", "exploratory_posthoc:E1 3/30 ingest failure rate percent"),
        ("s3.spend.stopline", f2(v1["stop_usd"]), f"{src_r}:steps.1.values.stop_usd (2dp)"),
    ):
        put(ck, cv, cdesc)

    # Combined spend & verified exploratory post-hoc E1+E2 call counts (when exploratory_posthoc/ is present).
    exp_spend_path = repo_root / "results/v3/exploratory_posthoc/spend.json"
    p_as_local = DERIVED / "stage2-addons-spend.json"
    if exp_spend_path.exists() and p_as_local.exists():
        exp_sp = json.loads(exp_spend_path.read_text(encoding="utf-8"))
        as_local = json.loads(p_as_local.read_text(encoding="utf-8"))
        frozen_grand = float(as_local["full_spend_audit"]["reconciliation"]["grand_total_reconciled_usd"])
        exp_tot_usd = float(exp_sp["total_usd"])
        src_esp = f"exploratory_posthoc/spend.json@{sha(exp_spend_path)}"
        extra_stage2_sources.append(src_esp)
        put("s3.spend.exp.tot", f2(exp_tot_usd), f"{src_esp}:total_usd")
        put("s3.spend.combined", f2(frozen_grand + exp_tot_usd), f"{src_esp}:total_usd + stage2-addons-spend.json:grand_total_reconciled_usd")
        put("s3.spend.exp.calls", f"{int(exp_sp['calls']):,}", f"{src_esp}:calls")
        put("s3.spend.exp.livecalls", f"{int(exp_sp['live_calls']):,}", f"{src_esp}:live_calls")
        put("s3.spend.exp.cachedcalls", f"{int(exp_sp['cached_calls']):,}", f"{src_esp}:cached_calls")
        put("s3.spend.exp.memcalls", f"{int(exp_sp['by_side']['memory']['calls']):,}", f"{src_esp}:by_side.memory.calls")
        put("s3.spend.exp.deccalls", f"{int(exp_sp['by_side']['decider']['calls']):,}", f"{src_esp}:by_side.decider.calls")
        dec_calls_path = repo_root / "results/v3/exploratory_posthoc/decider_gw_logs/calls.jsonl"
        if dec_calls_path.exists():
            src_edc = f"exploratory_posthoc/decider_gw_logs/calls.jsonl@{sha(dec_calls_path)}"
            n_rem = 0
            n_init = 0
            for raw_ln in dec_calls_path.read_text(encoding="utf-8").splitlines():
                if not raw_ln.strip():
                    continue
                if json.loads(raw_ln).get("reminder"):
                    n_rem += 1
                else:
                    n_init += 1
            put("s3.spend.exp.decslots", f"{n_init:,}", f"{src_edc}:reminder==False count")
            put("s3.spend.exp.reminders", f"{n_rem:,}", f"{src_edc}:reminder==True count")

    all_sources = [
        src_p, src_p2, src_r, src_prereg, src_v, src_c, src_slog, src_dev,
        src_ex, src_wd, src_aa, src_ab, src_bq, src_bm, src_c1, src_c2g, src_c2u,
        *extra_stage2_sources,
    ]
    lines = ["% Written by tools/make_values_v3.py. Do not edit.",
             f"% Sources: {'; '.join(all_sources)}",
             *strip_lines,
             "\\makeatletter"]
    for k, v, _ in rows:
        tex = v.replace("<", "$<$")
        lines.append(f"\\expandafter\\def\\csname hv@{k}\\endcsname{{{tex}}}")
    lines.append("\\makeatother")
    TEX.write_text("\n".join(lines) + "\n")
    with CSV.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "value", "source"])
        w.writerows(rows)
    print(f"wrote {len(rows)} keys to {TEX.name} and {CSV.name}")


if __name__ == "__main__":
    main()
