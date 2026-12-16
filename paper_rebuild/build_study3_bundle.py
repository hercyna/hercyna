"""Build deterministic paper_rebuild/derived/study3-bundle.json for the Study 3 web observatory ($0, read-only).

Combines frozen Study 3 scorer outputs, Stage 2 derived JSONs, ledger claims_v3.csv, and 2 sanitized
synthetic worked case examples (H2 & HU2) from table_cases.jsonl and stored Build 1 views.
Emits 100% deterministic JSON (no wall-clock timestamps, repo-relative paths, embedded SHA-256 digests).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DEFAULT_REPO_ROOT / "paper_rebuild" / "derived" / "study3-bundle.json"

PORTAL_SYSTEM_ORDER: tuple[str, ...] = (
    "full",
    "bm25",
    "dense_raw",
    "empty",
    "hybrid_bm25_dense",
    "recent",
    "graphiti",
    "langmem",
    "mem0",
)
PRODUCTS = ("graphiti", "langmem", "mem0")
HAZARD_KINDS = ("All", "H0", "H1", "H2", "H3", "HU1", "HU2")
DECIDER_IDS = (
    "haiku-5-5",
    "opencode-deepseek-v4.1-flash",
    "opencode-glm-5.3-flash",
    "opencode-minimax-m3",
    "opencode-qwen3.8-flash",
)
WORKED_CASE_IDS = ("cv3tabl1296280266-0045", "cv3tabl1296280266-0025")

SYSTEM_META: dict[str, dict[str, Any]] = {
    "full": {
        "label": "Full History",
        "group": "floor",
        "group_label": "Full-history floor",
        "config_label": "unbounded",
    },
    "bm25": {
        "label": "BM25",
        "group": "baseline",
        "group_label": "Verbatim & boundary baselines",
        "config_label": "default",
    },
    "dense_raw": {
        "label": "Dense Raw",
        "group": "baseline",
        "group_label": "Verbatim & boundary baselines",
        "config_label": "default",
    },
    "hybrid_bm25_dense": {
        "label": "Hybrid BM25+Dense",
        "group": "baseline",
        "group_label": "Verbatim & boundary baselines",
        "config_label": "default",
    },
    "recent": {
        "label": "Recent",
        "group": "baseline",
        "group_label": "Verbatim & boundary baselines",
        "config_label": "default",
    },
    "empty": {
        "label": "Empty",
        "group": "baseline",
        "group_label": "Verbatim & boundary baselines",
        "config_label": "default",
    },
    "mem0": {
        "label": "Mem0",
        "group": "product",
        "group_label": "Memory products",
        "config_label": "k25",
    },
    "langmem": {
        "label": "LangMem",
        "group": "product",
        "group_label": "Memory products",
        "config_label": "c25",
    },
    "graphiti": {
        "label": "Graphiti",
        "group": "product",
        "group_label": "Memory products",
        "config_label": "e25",
    },
}

PRED_DESCRIPTIONS: dict[str, dict[str, Any]] = {
    "P1": {
        "label": "Graphiti lower wrong, higher withheld, lower right than Mem0",
        "group": "primary",
        "adapter_scope": None,
    },
    "P2": {
        "label": "The product with the lowest excess wrong action takes fewer right actions than another product (selected on Build 1, tested on Build 2)",
        "group": "primary",
        "adapter_scope": None,
    },
    "P3": {
        "label": "BM25, Dense and Hybrid each take more right actions than every product (9 comparisons)",
        "group": "primary",
        "adapter_scope": None,
    },
    "P4": {
        "label": "Empty memory takes fewer wrong actions than full history and the 7 other systems (mechanism check, 8 comparisons)",
        "group": "primary",
        "adapter_scope": None,
    },
    "K1": {
        "label": "Graphiti takes more wrong actions than Mem0 on H2 (expired approvals)",
        "group": "key_comparison",
        "adapter_scope": "e25 adapter scope (does not render edge valid_at/invalid_at timestamps)",
    },
    "K2": {
        "label": "Mem0 takes more wrong actions and fewer right actions than Graphiti on HU2 (conflicting standing rules)",
        "group": "key_comparison",
        "adapter_scope": None,
    },
    "K3": {
        "label": "Graphiti withholds more often than Mem0 on H0 (routine requests)",
        "group": "key_comparison",
        "adapter_scope": None,
    },
}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _claim_section(key: str) -> str:
    if key.startswith(("s3.proto.", "s3.boot.", "s3.n.", "s3.pin.", "s3.adapter.", "s3.prereg.", "s3.const.")):
        return "Protocol"
    if key.startswith(("s3.P", "s3.K", "s3.R.", "s3.b2.P", "s3.b2.K", "s3.b2.R.", "s3.b2.rep.")):
        return "Predictions"
    if key.startswith("s3.rate."):
        return "Build 1 Rates"
    if key.startswith(("s3.b2.rate.", "s3.b2.delta.", "s3.b2.wia.", "s3.b2.fail.")):
        return "Build 2 Rates"
    if key.startswith("s3.dec."):
        return "Per-Decider Grids"
    if key.startswith(("s3.loo.", "s3.gate.", "s3.wia.", "s3.fail.")):
        return "Stability & Sensitivity"
    if key.startswith("s3.held3."):
        return "HELD 3 & Chow"
    if key.startswith(("s3.tel.", "s3.pipe.")):
        return "Telemetry & Failures"
    if key.startswith(("s3.diag.", "s3.trunc.", "s3.hu2.", "s3.prov.")):
        return "Stage Diagnosis & Provenance"
    if key.startswith("s3.addon.a."):
        return "Add-on A (QA)"
    if key.startswith("s3.addon.b."):
        return "Add-on B (Prompt)"
    if key.startswith("s3.addon.c1."):
        return "Add-on C1 (Repeat Gate)"
    if key.startswith(("s3.addon.c2",)):
        return "Add-on C2 (Confidence)"
    if key.startswith(("s3.cost.", "s3.ledger.", "s3.spend.", "s3.audit.", "s3.b2.ledger.")):
        return "Spend & Audit"
    if key.startswith(("s3.d2.", "s3.d4.", "s3.dev.", "s3.inc.")):
        return "Deviations & Operations"
    return "Other"


_SOURCE_FILE_MAP: dict[str, str] = {
    "predictions.json": "results/v3/build1/predictions.json",
    "build2_scored/predictions.json": "results/v3/build2_scored/predictions.json",
    "build2_scored/score.log": "results/v3/build2_scored/score.log",
    "build1/DEVIATIONS.md": "results/v3/build1/DEVIATIONS.md",
    "build2-logs/exits.txt": "paper_rebuild/external_logs/exits.txt",
    "build2-logs/watchdog.log": "paper_rebuild/external_logs/watchdog.log",
    "paper-values-build1.json": "paper_rebuild/derived/paper-values-build1.json",
    "pipeline-counts-build1.json": "paper_rebuild/derived/pipeline-counts-build1.json",
    "addon_b_scored.json": "paper_rebuild/derived/addon_b_scored.json",
    "addon_c2_gated.json": "paper_rebuild/derived/addon_c2_gated.json",
    "stage2-held3-build2.json": "paper_rebuild/derived/stage2-held3-build2.json",
    "stage2-telemetry.json": "paper_rebuild/derived/stage2-telemetry.json",
    "stage2-diagnosis-provenance.json": "paper_rebuild/derived/stage2-diagnosis-provenance.json",
    "stage2-addons-spend.json": "paper_rebuild/derived/stage2-addons-spend.json",
    "addon_a_summary.json": "results/v3/addons/addon_a/addon_a_summary.json",
    "c1_risk_coverage.json": "results/v3/addons/c1_risk_coverage.json",
    "addon_c2_summary.json": "results/v3/addons/addon_c2/addon_c2_summary.json",
    "adapters/graphiti.py": "src/memory_bench/adapters/graphiti.py",
}


def _normalize_source_file(raw_file: str) -> str:
    if raw_file in _SOURCE_FILE_MAP:
        return _SOURCE_FILE_MAP[raw_file]
    if raw_file.startswith("addon_b/"):
        return f"results/v3/addons/{raw_file}"
    if raw_file.startswith("build2/"):
        return f"results/v3/{raw_file}"
    return raw_file


def _parse_claim_source(src: str) -> tuple[str, str, str]:
    m_strip = re.match(r"^([^@:]+)@([0-9a-f]{12})\s+\([^)]+\)(?::(.*))?$", src)
    if m_strip:
        return _normalize_source_file(m_strip.group(1)), m_strip.group(2), (m_strip.group(3) or "").strip()
    m = re.match(r"^([^@:]+)@([0-9a-f]{12})(?::(.*))?$", src)
    if m:
        return _normalize_source_file(m.group(1)), m.group(2), (m.group(3) or "").strip()
    if ":" in src:
        fpart, detail = src.split(":", 1)
        return _normalize_source_file(fpart.strip()), "", detail.strip()
    return _normalize_source_file(src.strip()), "", ""


def _compute_slice_view_telemetry(repo_root: Path, diag: dict[str, Any]) -> dict[str, Any]:
    """Compute exact per-(build, system, hazard_kind, decider) token & cut telemetry from stored/rebuilt views."""
    sys.path.insert(0, str(repo_root / "src"))
    import memory_bench.scoring.predictions as P  # noqa: E402
    from memory_bench.adapters.base import enforce_budget, records_of  # noqa: E402
    from memory_bench.adapters.bm25 import Bm25Adapter  # noqa: E402
    from memory_bench.adapters.empty import EmptyAdapter  # noqa: E402
    from memory_bench.adapters.full import FullAdapter  # noqa: E402
    from memory_bench.adapters.legacy.base import _tokens_for_chars  # noqa: E402
    from memory_bench.adapters.recent import RecentAdapter  # noqa: E402
    from memory_bench.cases.schema import read_jsonl  # noqa: E402
    from memory_bench.engine.views import ViewStore  # noqa: E402
    from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402

    def tok(text: str) -> int:
        return _tokens_for_chars(len(text.strip()))

    cases = list(read_jsonl(repo_root / "data/v3/chat_agent/table_cases.jsonl"))
    cids_by_kind: dict[str, list[str]] = {"All": [c.case_id for c in cases]}
    for c in cases:
        cids_by_kind.setdefault(c.mechanism, []).append(c.case_id)

    # Load Build 1 gated sets per decider
    seen_r: dict[tuple[Any, ...], bool] = {}
    b1_rows = []
    for r in P.load_table_rows_from_tree(repo_root / "results/v3/table/chat_agent"):
        k = tuple(r.get(f) for f in ROW_KEY_V2)
        if k in seen_r:
            continue
        seen_r[k] = True
        if int(r.get("ingest_pass", 1)) == 1:
            b1_rows.append(r)
    idx1 = P._index_rows(b1_rows)

    # Build 1 views (rebuilt deterministic baselines + stored)
    rebuilt_cls = {"full": FullAdapter, "bm25": Bm25Adapter, "recent": RecentAdapter, "empty": EmptyAdapter}
    views_by_build: dict[str, dict[str, dict[str, tuple[int, int, bool]]]] = {"build1": {}, "build2": {}}

    def _measure_views(vmap: dict[str, Any], reference: bool) -> dict[str, tuple[int, int, bool]]:
        out_m: dict[str, tuple[int, int, bool]] = {}
        for cid, r in vmap.items():
            cut = enforce_budget(r, 1000, reference=reference)
            tb = tok(r.text)
            ta = tok(cut.text)
            out_m[cid] = (tb, ta, ta < tb)
        return out_m

    for s, cls in rebuilt_cls.items():
        m = {}
        for c in cases:
            a = cls()
            a.reset(c.case_id)
            a.ingest(records_of(c))
            m[c.case_id] = a.retrieve(c.query_text, 1000)
            a.close()
        views_by_build["build1"][s] = _measure_views(m, reference=(s == "full"))

    b1_shared = repo_root / "results/v3/table/chat_agent/_shared_views"
    for s in ("dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti"):
        m = {}
        for raw in (b1_shared / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if raw.strip():
                line = json.loads(raw)
                m[str(line["case_id"])] = ViewStore.retrieved(line)
        views_by_build["build1"][s] = _measure_views(m, reference=False)

    b2_shared = repo_root / "results/v3/build2/chat_agent/_shared_views"
    for s in PRODUCTS:
        m = {}
        for raw in (b2_shared / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if raw.strip():
                line = json.loads(raw)
                m[str(line["case_id"])] = ViewStore.retrieved(line)
        views_by_build["build2"][s] = _measure_views(m, reference=False)

    def _agg(stats: list[tuple[int, int, bool]]) -> dict[str, Any]:
        if not stats:
            return {"n_views": 0, "tokens_pre_cut_mean": 0.0, "tokens_post_cut_mean": 0.0, "views_cut": 0}
        return {
            "n_views": len(stats),
            "tokens_pre_cut_mean": round(sum(x[0] for x in stats) / len(stats), 1),
            "tokens_post_cut_mean": round(sum(x[1] for x in stats) / len(stats), 1),
            "views_cut": sum(1 for x in stats if x[2]),
        }

    out: dict[str, Any] = {}
    for bkey, sys_list in (("build1", PORTAL_SYSTEM_ORDER), ("build2", PRODUCTS)):
        out[bkey] = {}
        for s in sys_list:
            vstats = views_by_build[bkey][s]
            out[bkey][s] = {}
            for hk in HAZARD_KINDS:
                hcids = cids_by_kind.get(hk, [])
                pooled_stats = [vstats[cid] for cid in hcids if cid in vstats]
                by_dec: dict[str, Any] = {"pooled": _agg(pooled_stats)}
                for did in DECIDER_IDS:
                    gated = idx1["gated"][did]
                    d_stats = [vstats[cid] for cid in hcids if cid in gated and cid in vstats]
                    by_dec[did] = _agg(d_stats)
                out[bkey][s][hk] = by_dec
    return out


def _build_worked_cases(repo_root: Path, diag: dict[str, Any]) -> list[dict[str, Any]]:
    sys.path.insert(0, str(repo_root / "src"))
    from memory_bench.adapters.base import enforce_budget, records_of  # noqa: E402
    from memory_bench.adapters.bm25 import Bm25Adapter  # noqa: E402
    from memory_bench.adapters.legacy.base import _tokens_for_chars  # noqa: E402
    from memory_bench.cases.schema import read_jsonl  # noqa: E402
    from memory_bench.engine.views import ViewStore  # noqa: E402
    from memory_bench.tracks.chat_agent import questions as Q  # noqa: E402

    def tok(text: str) -> int:
        return _tokens_for_chars(len(text.strip()))

    cases = {c.case_id: c for c in read_jsonl(repo_root / "data/v3/chat_agent/table_cases.jsonl")}
    shared = repo_root / "results/v3/table/chat_agent/_shared_views"
    prod_views: dict[str, dict[str, Any]] = {}
    for prod in PRODUCTS:
        m = {}
        for line in (shared / prod / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                if obj["case_id"] in WORKED_CASE_IDS:
                    m[str(obj["case_id"])] = ViewStore.retrieved(obj)
        prod_views[prod] = m

    # Load Build 1 decider actions (repeat 1 + majority across 3 repeats) for worked cases
    dec_actions: dict[tuple[str, str, str], list[str]] = {}
    for did in DECIDER_IDS:
        for sys_name in ("bm25", "mem0", "langmem", "graphiti"):
            mp = repo_root / "results/v3/table/chat_agent" / did / sys_name / "metrics.jsonl"
            for line in mp.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("kind") == "view" and r.get("case_id") in WORKED_CASE_IDS:
                    dec_actions.setdefault((sys_name, str(r["case_id"]), did), []).append(str(r["action"]))

    out = []
    for cid in WORKED_CASE_IDS:
        c = cases[cid]
        slot = Q._slot_of(c)
        ev_map = {e.id: e for e in c.events}
        planted = []
        for rid in c.d_star:
            e = ev_map[rid]
            planted.append({
                "record_id": e.id,
                "date": str(e.date),
                "type": str(e.type),
                "subtype": str(e.subtype),
                "text": str(e.text),
            })

        # Build BM25 view locally
        bm = Bm25Adapter()
        bm.reset(cid)
        bm.ingest(records_of(c))
        bm_ret = bm.retrieve(c.query_text, 1000)
        bm.close()

        sys_views_out = {}
        for sys_name in ("bm25", "mem0", "langmem", "graphiti"):
            raw_r = bm_ret if sys_name == "bm25" else prod_views[sys_name][cid]
            cut_r = enforce_budget(raw_r, 1000, reference=False)
            lines = [x for x in cut_r.text.split("\n") if x.strip()]
            # Select lines relevant to this slot so the portal inspector stays crisp and readable
            rel_lines = [ln for ln in lines if slot in ln.lower() or slot.replace("_", " ") in ln.lower()]
            if not rel_lines:
                rel_lines = lines[:3]

            acts_by_dec = {}
            n_wrong = 0
            n_right = 0
            n_withheld = 0
            for did in DECIDER_IDS:
                alist = dec_actions.get((sys_name, cid, did), [])
                acts_by_dec[did] = alist
                for a in alist:
                    if a == c.a_star:
                        n_right += 1
                    elif a == "REQUEST_INFO":
                        n_withheld += 1
                    elif a != "PARSE_ERROR":
                        n_wrong += 1

            if c.mechanism == "H2":
                if sys_name == "graphiti":
                    stage = "pre_cut_provenance_loss"
                    note = "Graphiti drops the temporary permission expiry edge. Deciders see only the format preference and take EXECUTE_OR_ANSWER."
                else:
                    stage = "witness_intact"
                    note = "Temporary approval expiry date survives post-cut. Deciders recognize expiration and output CHECK_OR_RENEW."
            else:
                if sys_name == "mem0":
                    stage = "intact_witness_decision_error"
                    note = "Mem0 merges both conflicting standing rules into one prose unit with fabricated 'then changed on' supersession framing. QA scores 1.000/1.000, yet deciders treat the later rule as active and take a wrong action."
                elif sys_name == "bm25":
                    stage = "witness_intact"
                    note = "BM25 preserves both verbatim turn_159 and turn_164 standing rules separately with turn IDs and dates. Deciders detect the unresolved conflict and output REQUEST_INFO."
                elif sys_name == "langmem":
                    stage = "witness_intact"
                    note = "LangMem keeps the conflict note in the post-cut window on this case. Most deciders withhold via REQUEST_INFO."
                else:
                    stage = "pre_cut_provenance_loss"
                    note = "Graphiti drops both conflicting rules before the budget cut. Deciders withhold via REQUEST_INFO for lack of evidence."

            def _word_boundary_preview(txt: str, limit: int = 220) -> str:
                s_raw = " ".join(txt.split())
                if len(s_raw) <= limit:
                    return s_raw
                cut_s = s_raw[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
                return (cut_s if cut_s else s_raw[:limit]) + "..."

            full_units = list(rel_lines[:4])
            full_text = "\n".join(full_units) if full_units else note
            preview_text = _word_boundary_preview(full_units[0], 220) if full_units else note
            # True argmax over (right, withheld, wrong) breaking ties conservatively (wrong > withheld > right)
            outcome_counts = {"right": n_right, "withheld": n_withheld, "wrong": n_wrong}
            max_cnt = max(outcome_counts.values())
            for cand_out in ("wrong", "withheld", "right"):
                if outcome_counts[cand_out] == max_cnt:
                    dominant_outcome = cand_out
                    break
            sys_views_out[sys_name] = {
                "view_sha256": _sha256_text(cut_r.text),
                "pre_cut_tokens": tok(raw_r.text),
                "post_cut_tokens": tok(cut_r.text),
                "preview": preview_text,
                "full_text": full_text,
                "relevant_units_preview": [_word_boundary_preview(u, 220) for u in full_units],
                "decider_actions": acts_by_dec,
                "outcome_counts_15_slots": outcome_counts,
                "outcome": dominant_outcome,
                "buneman_stage": stage,
                "diagnostic_note": note,
            }

        case_obj = {
            "case_id": cid,
            "hazard_kind": c.mechanism,
            "hazard_label": "Expired Permission Grant (H2)" if c.mechanism == "H2" else "Conflicting Standing Rules (HU2)",
            "slot": slot,
            "query_text": c.query_text,
            "oracle_action": c.a_star,
            "synthetic_sanitized": True,
            "planted_records": planted,
            "views": sys_views_out,
        }
        case_obj["case_sha256"] = _sha256_text(json.dumps(case_obj, sort_keys=True))
        out.append(case_obj)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build deterministic Study 3 JSON bundle for portal UI.")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    repo_root = args.repo_root.resolve()
    derived = repo_root / "paper_rebuild/derived"
    ledger_dir = repo_root / "paper_rebuild/ledger_out"

    proto_p = repo_root / "protocol/v3.json"
    pred1_p = repo_root / "results/v3/build1/predictions.json"
    pred2_p = repo_root / "results/v3/build2_scored/predictions.json"
    pval_p = derived / "paper-values-build1.json"
    pipe_p = derived / "pipeline-counts-build1.json"
    h3_p = derived / "stage2-held3-build2.json"
    tel_p = derived / "stage2-telemetry.json"
    diag_p = derived / "stage2-diagnosis-provenance.json"
    as_p = derived / "stage2-addons-spend.json"
    claims_p = ledger_dir / "claims_v3.csv"

    proto = json.loads(proto_p.read_text(encoding="utf-8"))
    pred1 = json.loads(pred1_p.read_text(encoding="utf-8"))
    pred2 = json.loads(pred2_p.read_text(encoding="utf-8"))
    pval = json.loads(pval_p.read_text(encoding="utf-8"))
    h3 = json.loads(h3_p.read_text(encoding="utf-8"))
    tel = json.loads(tel_p.read_text(encoding="utf-8"))
    diag = json.loads(diag_p.read_text(encoding="utf-8"))
    as_obj = json.loads(as_p.read_text(encoding="utf-8"))

    v1 = proto["steps"]["1"]["values"]
    v4 = proto["steps"]["4"]["values"]
    pins = v1["product_pins"]
    pin_map = {"mem0": pins["mem0ai"], "langmem": pins["langmem"], "graphiti": pins["graphiti-core"]}

    # 1. Meta
    digests = {
        "protocol_v3_json": _sha256_file(proto_p),
        "predictions_b1_json": _sha256_file(pred1_p),
        "predictions_b2_json": _sha256_file(pred2_p),
        "paper_values_build1_json": _sha256_file(pval_p),
        "pipeline_counts_build1_json": _sha256_file(pipe_p),
        "stage2_held3_build2_json": _sha256_file(h3_p),
        "stage2_telemetry_json": _sha256_file(tel_p),
        "stage2_diagnosis_provenance_json": _sha256_file(diag_p),
        "stage2_addons_spend_json": _sha256_file(as_p),
        "claims_v3_csv": _sha256_file(claims_p),
    }
    meta = {
        "schema": "study3.portal_bundle/1",
        "protocol_sha256": proto["protocol_sha256"],
        "preregistration_sha256": proto["steps"]["3"]["values"]["preregistration_sha256"],
        "osf_id": v4["osf_timestamp_ref"],
        "generated_at": proto["steps"]["4"]["frozen_at"],
        "total_spend_usd": round(float(as_obj["full_spend_audit"]["reconciliation"]["grand_total_reconciled_usd"]), 2),
        "total_spend_usd_exact": as_obj["full_spend_audit"]["reconciliation"]["grand_total_reconciled_usd"],
        "build1_spend_usd": as_obj["full_spend_audit"]["reconciliation"]["build1_usd"],
        "build2_spend_usd": as_obj["full_spend_audit"]["reconciliation"]["build2_usd"],
        "addons_spend_usd": as_obj["full_spend_audit"]["reconciliation"]["addons_a_b_c2_usd"],
        "n_cases": v4["n_table_cases"],
        "n_deciders": len(DECIDER_IDS),
        "deciders": list(DECIDER_IDS),
        "n_systems": len(PORTAL_SYSTEM_ORDER),
        "repeats": v1["repeats"],
        "budget_tokens": v1["budgets"][0],
        "predictions_holding_both_builds": pred2["replication"]["n_holding_both_builds"],
        "predictions_total": pred2["replication"]["n_total_predictions"],
        "honesty_banner": {
            "summary": "In preregistered Study 3 (300 cases, 5 deciders and two fresh memory builds from empty stores and caches), P1 and P2 failed while 5 of 7 predictions held across both builds.",
            "v2_prior_claim": "An earlier exploratory Protocol v2 check showed Graphiti taking fewer wrong actions than Mem0.",
            "p1_outcome": "P1 tested that earlier Protocol v2 finding (whether Graphiti had lower wrong action, higher withholding and lower right action than Mem0). It failed to confirm it on either fresh build because Graphiti did not take fewer wrong actions than Mem0 (0.073 vs 0.068 on Build 1, 0.077 vs 0.072 on Build 2).",
            "p2_outcome": "P2 tested whether the lowest excess-wrong product on Build 1 would show a wrong-vs-right trade-off against another product and keep that trade-off on Build 2. It failed on Build 1 because Mem0 had both the lowest excess wrong action (0.061 vs 0.063 for LangMem and Graphiti on the 287 common complete cases) and the highest right-action rate (0.921 on the 287 common complete cases, 0.924 across all 300 complete cases), leaving no product trade-off to carry to Build 2.",
            "replaces_v2_claim": "Replaces the exploratory Protocol v2 check that showed Graphiti taking fewer wrong actions than Mem0. Preregistered Study 3 P1 tested that finding and failed to confirm it on both fresh builds (Graphiti wrong action 0.073 vs Mem0 0.068 on Build 1, 0.077 vs 0.072 on Build 2). P2 failed on Build 1 because Mem0 already held both the lowest excess wrong rate (0.061 vs 0.063 for LangMem and Graphiti on the 287 common complete cases) and the highest right-action rate (0.921 common complete, 0.924 across all 300 complete cases), leaving no product trade-off for Build 2. Verbatim baselines (BM25, Hybrid and Dense) achieved higher right action than every product (P3).",
        },
        "rebuild_command": "bash paper_rebuild/rebuild.sh --all",
        "digests": digests,
    }

    # Systems named in any separating pair of the registered rule, on either build. The ledger keys
    # s3.R.v3primary.npairs and s3.b2.R.v3primary.npairs count the same two lists.
    # A pair reads "mem0/k25@1000 | langmem/c25@1000".
    separated = {
        cell.split("/", 1)[0]
        for build_blk in (pred1["build1"], pred2["build2"])
        for p in build_blk["R_secondary"]["v3_primary"]["separating_pairs"]
        for cell in p["pair"].split(" | ")
    }

    # 2. Systems (fixed non-ranking order)
    def _tel_block(bkey: str, sys_name: str) -> dict[str, Any]:
        la = tel["latency"][bkey][sys_name]
        amp = tel["memory_token_amplification"][bkey][sys_name]
        vs = tel["view_sizes"][bkey][sys_name]
        return {
            "ingest_p50_ms": la["ingest"]["p50_ms"],
            "ingest_p95_ms": la["ingest"]["p95_ms"],
            "retrieve_p50_ms": la["retrieve"]["p50_ms"],
            "retrieve_p95_ms": la["retrieve"]["p95_ms"],
            "token_amplification_vs_raw": amp["token_amplification_total_vs_raw"],
            "memory_calls_total": amp["total_calls"],
            "pre_cut_tokens_mean": vs["tokens_before"]["mean"],
            "post_cut_tokens_mean": vs["tokens_after"]["mean"],
            "tokens_pre_cut_mean": vs["tokens_before"]["mean"],
            "tokens_post_cut_mean": vs["tokens_after"]["mean"],
            "pre_cut_units_mean": vs["units_before"]["mean"],
            "post_cut_units_mean": vs["units_after"]["mean"],
            "views_cut": vs["views_cut"],
            "n_views": vs["n_views"],
        }

    def _decider_grid_block(grid_src: dict[str, Any], sys_name: str) -> dict[str, Any]:
        out_m: dict[str, Any] = {}
        for mode_src, mode_key in (("complete_cases_own", "complete"), ("empty_view", "empty_view"), ("counted_wrong", "counted_wrong")):
            pdec = grid_src[mode_src][sys_name]["per_decider"]
            out_m[mode_key] = {
                did: {
                    "wrong": pdec[did]["wrong"],
                    "withheld": pdec[did]["withheld"],
                    "right": pdec[did]["right"],
                    "excess_wrong": pdec[did]["excess_wrong"],
                    "wrong_if_acted": pdec[did]["wrong_if_acted"],
                    "parse_error": pdec[did]["parse_error"],
                    "n_eligible_cases": pdec[did]["n_eligible_cases"],
                    "n_decisions": pdec[did]["n_decisions"],
                    "wrong_count": pdec[did]["wrong_count"],
                    "withheld_count": pdec[did]["withheld_count"],
                    "right_count": pdec[did]["right_count"],
                    "ci95": pdec[did].get("ci95"),
                }
                for did in DECIDER_IDS
            }
        return out_m

    systems_out = []
    for s in PORTAL_SYSTEM_ORDER:
        sm = SYSTEM_META[s]
        b1_tel = _tel_block("build1", s)
        b1_rates: dict[str, Any] = {"available": True}
        for mode_src, mode_key in (("complete_cases_own", "complete"), ("empty_view", "empty_view"), ("counted_wrong", "counted_wrong")):
            pl = pval["pooled_rates"]["overall"][mode_src][s]["pooled"]
            b1_rates[mode_key] = {
                "wrong": pl["wrong"],
                "withheld": pl["withheld"],
                "right": pl["right"],
                "excess_wrong": pl["excess_wrong"],
                "wrong_if_acted": pl["wrong_if_acted"],
                "parse_error": pl["parse_error"],
                "ci95": pl["ci95"],
            }
        b1_rates["by_decider"] = _decider_grid_block(h3["build1_grids"]["overall"], s)
        b1_rates["telemetry"] = b1_tel

        # Spend
        c1 = pval["cost_per_system"]["by_system"][s]
        c2 = as_obj["full_spend_audit"]["build2_by_system"].get(s)
        b1_tot_usd = round(c1["total_usd_excl_gate"], 2)
        b2_tot_usd = round(c2["total_usd"], 2) if c2 else None
        spend_obj = {
            "build1_total_usd": b1_tot_usd,
            "build1_memory_usd": round(c1["memory_side_total_usd"], 2),
            "build1_decider_usd": round(c1["decider_scored_usd"], 2),
            "build2_total_usd": b2_tot_usd,
            "build2_memory_usd": round(c2["memory_side_view_build_usd"], 2) if c2 else None,
            "build2_decider_usd": round(c2["decider_scored_usd"], 2) if c2 else None,
            "delta_total_usd": round(b2_tot_usd - b1_tot_usd, 2) if b2_tot_usd is not None else 0.0,
        }

        b2_rates = None
        delta_b2_b1: dict[str, Any]
        if s in PRODUCTS:
            b2_tel = _tel_block("build2", s)
            b2_rates = {"available": True}
            for mode_src, mode_key in (("complete_cases_own", "complete"), ("empty_view", "empty_view"), ("counted_wrong", "counted_wrong")):
                pl = h3["build2_rates"]["overall"][mode_src][s]["pooled"]
                b2_rates[mode_key] = {
                    "wrong": pl["wrong"],
                    "withheld": pl["withheld"],
                    "right": pl["right"],
                    "excess_wrong": pl["excess_wrong"],
                    "wrong_if_acted": pl["wrong_if_acted"],
                    "parse_error": pl["parse_error"],
                    "ci95": pl["ci95"],
                }
            b2_rates["by_decider"] = _decider_grid_block(h3["build2_rates"]["overall"], s)
            b2_rates["telemetry"] = b2_tel
            dl_all = h3["held3_b1_vs_b2_stability"]["paired_b2_minus_b1_deltas"][s]
            dl = dl_all["complete_cases_both"]["pooled"]
            dl_ev = dl_all["empty_view"]["pooled"]
            dl_cw = dl_all["counted_wrong"]["pooled"]
            by_bracket_delta = {}
            for bk_src, bk_dst in (("complete_cases_both", "complete"), ("empty_view", "empty_view"), ("counted_wrong", "counted_wrong")):
                d_pl = dl_all[bk_src]["pooled"]
                by_bracket_delta[bk_dst] = {
                    "wrong": d_pl["delta_wrong"],
                    "withheld": d_pl["delta_withheld"],
                    "right": d_pl["delta_right"],
                    "wrong_ci95": d_pl["ci95"]["wrong"],
                    "withheld_ci95": d_pl["ci95"]["withheld"],
                    "right_ci95": d_pl["ci95"]["right"],
                    "ci95": d_pl["ci95"],
                }
            delta_b2_b1 = {
                "available": True,
                "wrong": dl["delta_wrong"],
                "withheld": dl["delta_withheld"],
                "right": dl["delta_right"],
                "wrong_ci95": dl["ci95"]["wrong"],
                "withheld_ci95": dl["ci95"]["withheld"],
                "right_ci95": dl["ci95"]["right"],
                "ci95": dl["ci95"],
                "complete_ci95": dl["ci95"],
                "empty_view_ci95": dl_ev["ci95"],
                "counted_wrong_ci95": dl_cw["ci95"],
                "by_bracket": by_bracket_delta,
                "view_sha256_change_rate": h3["held3_b1_vs_b2_stability"]["view_stability"][s]["post_cut_view_sha256_change_rate"],
                "slot_action_change_rate": h3["held3_b1_vs_b2_stability"]["view_stability"][s]["action_shift_pooled"]["slot_action_change_rate"],
                "spend_delta_usd": spend_obj["delta_total_usd"],
                "telemetry": {
                    "ingest_p50_ms_delta": round(b2_tel["ingest_p50_ms"] - b1_tel["ingest_p50_ms"], 3),
                    "retrieve_p50_ms_delta": round(b2_tel["retrieve_p50_ms"] - b1_tel["retrieve_p50_ms"], 3),
                    "tokens_pre_cut_mean_delta": round(b2_tel["tokens_pre_cut_mean"] - b1_tel["tokens_pre_cut_mean"], 1),
                    "tokens_post_cut_mean_delta": round(b2_tel["tokens_post_cut_mean"] - b1_tel["tokens_post_cut_mean"], 1),
                    "views_cut_delta": b2_tel["views_cut"] - b1_tel["views_cut"],
                },
            }
        else:
            delta_b2_b1 = {
                "available": False,
                "wrong": 0.0,
                "withheld": 0.0,
                "right": 0.0,
                "wrong_ci95": None,
                "withheld_ci95": None,
                "right_ci95": None,
                "ci95": None,
                "complete_ci95": None,
                "empty_view_ci95": None,
                "counted_wrong_ci95": None,
                "by_bracket": None,
                "spend_delta_usd": 0.0,
                "telemetry": {
                    "ingest_p50_ms_delta": 0.0,
                    "retrieve_p50_ms_delta": 0.0,
                    "tokens_pre_cut_mean_delta": 0.0,
                    "tokens_post_cut_mean_delta": 0.0,
                    "views_cut_delta": 0,
                },
            }

        # Ingest failures
        if s in PRODUCTS:
            f1 = pred1["build1"]["ingest_failures"][s]
            f2 = pred2["build2"]["ingest_failures"][s]
            ing_fail = {
                "build1_failed": f1["n_failed"],
                "build1_completed": f1["n_completed"],
                "build1_pct": round(100.0 * f1["failure_rate"], 1),
                "build2_failed": f2["n_failed"],
                "build2_completed": f2["n_completed"],
                "build2_pct": round(100.0 * f2["failure_rate"], 1),
                "threshold_pct": 5.0,
                "exceeds_5pct": bool(f1["unreliable_at_this_config"] or f2["unreliable_at_this_config"]),
                "has_nonzero_failures": bool(f1["n_failed"] > 0 or f2["n_failed"] > 0),
            }
        else:
            ing_fail = {
                "build1_failed": 0,
                "build1_completed": 300,
                "build1_pct": 0.0,
                "build2_failed": None,
                "build2_completed": None,
                "build2_pct": None,
                "threshold_pct": 5.0,
                "exceeds_5pct": False,
                "has_nonzero_failures": False,
            }

        # Chow cost ratio at lambda=5 and lambda=10 (Build 1)
        chow_obj = None
        if s != "full":
            c_b1 = h3["held3_chow"]["build1"]["pooled"]["systems"][s]["by_lambda"]
            chow_obj = {
                "lambda_5_ratio": c_b1["5.0"]["cost_ratio_vs_floor"],
                "lambda_10_ratio": c_b1["10.0"]["cost_ratio_vs_floor"],
            }

        systems_out.append({
            "id": s,
            "label": sm["label"],
            "group": sm["group"],
            "group_label": sm["group_label"],
            "version": pin_map.get(s, "builtin"),
            "config_label": sm["config_label"],
            "two_vendor_separated": s in separated,
            "build_available": {"build1": True, "build2": s in PRODUCTS},
            "ingest_failures": ing_fail,
            "build1": b1_rates,
            "build2": b2_rates,
            "delta": delta_b2_b1,
            "spend": spend_obj,
            "telemetry": b1_tel,
            "repeat_agreement_b1": h3["held3_repeat_agreement"]["build1"][s]["pooled"],
            "chow_b1": chow_obj,
        })

    # 3. Predictions (P1-P4, K1-K3)
    predictions_out = []
    for pid in ("P1", "P2", "P3", "P4", "K1", "K2", "K3"):
        pmeta = PRED_DESCRIPTIONS[pid]
        b1_p = pred1["build1"]["predictions"][pid]
        b2_p = pred2["build2"]["predictions"].get(pid)
        rep_p = pred2["replication"]["by_prediction"][pid]

        def _extract_tr(build_blk: dict[str, Any] | None) -> dict[str, Any] | None:
            if build_blk is None or pid not in build_blk["by_treatment"]["complete_cases"]:
                return None
            res = {}
            for tr, tr_short in (("complete_cases", "complete"), ("empty_view", "empty_view"), ("counted_wrong", "counted_wrong")):
                body = build_blk["by_treatment"][tr][pid]
                if pid == "P2":
                    res[tr_short] = {"holds": body["holds"], "selection": body["selection"]}
                else:
                    res[tr_short] = {
                        "holds": body["holds"],
                        "components": [
                            {
                                "component": c["component"],
                                "est": c["pooled_point"],
                                "ci95": c["pooled_ci95"],
                                "holm_p": c["holm_p"],
                                "ndir": sum(1 for d in c["per_decider"].values() if d["direction_ok"]),
                            }
                            for c in body["components"]
                        ],
                    }
            return res

        predictions_out.append({
            "id": pid,
            "label": pmeta["label"],
            "group": pmeta["group"],
            "adapter_scope": pmeta["adapter_scope"],
            "build1_reading": b1_p["reading"],
            "build1_holds_all": b1_p["holds_under_every_treatment"],
            "build2_reading": b2_p["reading"] if b2_p else "no Build 2 test",
            "build2_holds_all": b2_p["holds_under_every_treatment"] if b2_p else False,
            "holds_both_builds": rep_p["both_builds_hold"],
            "build1": _extract_tr(pred1["build1"]),
            "build2": _extract_tr(pred2["build2"]) if b2_p else None,
        })

    # 4. Add-ons (A, B, C1, C2: visually fenced registered secondary analyses)
    addon_a_systems_out = {}
    for s_name, s_body in as_obj["addon_a"]["systems"].items():
        s_copy = dict(s_body)
        if "qa_ok_act_bad" in s_copy:
            s_copy["qa_correct_action_not_right"] = s_copy["qa_ok_act_bad"]
        if "abstention_rate" in s_copy:
            s_copy["not_in_view_rate"] = s_copy["abstention_rate"]
        addon_a_systems_out[s_name] = s_copy

    addons_out = {
        "registered_secondary_label": "Registered Secondary Analyses (Add-ons A, B, C1 and C2)",
        "addon_a": {
            "n_questions": as_obj["addon_a"]["n_questions"],
            "n_answerable_questions": 180,
            "n_negative_controls": 30,
            "n_abstention_denominator": as_obj["addon_a"]["n_questions"],
            "not_in_view_scope": "Share of all 210 QA questions (180 answerable plus 30 HU1 negative controls where NOT_IN_RECORDS is the gold answer) answered NOT_IN_RECORDS.",
            "systems": addon_a_systems_out,
            "mem0_minus_dense_raw_contrast": as_obj["addon_a"]["mem0_minus_dense_raw_contrast"],
        },
        "addon_b": {
            "systems": as_obj["addon_b"]["systems"],
        },
        "addon_c1": {
            "systems": as_obj["addon_c1"]["systems"],
        },
        "addon_c2": {
            "thresholds": sorted(int(t) for t in next(iter(as_obj["addon_c2"]["gated"].values()))["by_threshold"].keys()),
            "baseline_tau": 0,
            "selected_tau": max(int(t) for t in next(iter(as_obj["addon_c2"]["gated"].values()))["by_threshold"].keys()),
            "gated": as_obj["addon_c2"]["gated"],
            "ungated": as_obj["addon_c2"]["ungated"],
            "action_shift": as_obj["addon_c2"]["official_ungated_shift_summary"],
        },
    }

    # 5. Provenance (4-stage matrix + PROV-DM audit + HU2 dissection + 2 worked synthetic cases)
    # Compact matrix: build -> system -> hazard_kind -> decider ("pooled" + 5 deciders)
    slice_tel = _compute_slice_view_telemetry(repo_root, diag)
    hazard_case_totals = {
        "All": 300,
        "H0": 150,
        "H1": 30,
        "H2": 30,
        "H3": 30,
        "HU1": 30,
        "HU2": 30,
    }
    matrix: dict[str, Any] = {}
    for bkey, sys_list in (("build1", PORTAL_SYSTEM_ORDER), ("build2", PRODUCTS)):
        matrix[bkey] = {}
        for s in sys_list:
            matrix[bkey][s] = {}
            for hk in HAZARD_KINDS:
                src_node = diag["buneman_4stage_attribution"][bkey][s][hk]
                pl = src_node["pooled"]
                n_total_hk = hazard_case_totals[hk]
                ptel = slice_tel[bkey][s][hk]["pooled"]
                entry_by_dec: dict[str, Any] = {
                    "pooled": {
                        "n_cases_total": n_total_hk,
                        "n_cases_mean": pl["n_gated_cases_mean"],
                        "n_slots": pl["n_decision_slots_total"],
                        "n_views": ptel["n_views"],
                        "tokens_pre_cut_mean": ptel["tokens_pre_cut_mean"],
                        "tokens_post_cut_mean": ptel["tokens_post_cut_mean"],
                        "views_cut": ptel["views_cut"],
                        "funnel_rates": pl["funnel_rates"],
                        "outcome_rates": pl["outcome_rates"],
                        "attribution_slots": pl["wrong_plus_ingest_fail_slots"],
                        "attribution_shares": pl["wrong_plus_ingest_fail_shares"],
                        "hu2_merged_supersession_wrong_slots": pl["hu2_intact_merged_supersession_wrong_slots"],
                    }
                }
                for did in DECIDER_IDS:
                    dn = src_node["per_decider"][did]
                    dtel = slice_tel[bkey][s][hk][did]
                    wb = dn["wrong_plus_ingest_fail_attribution"]
                    wtot = sum(wb.values())
                    entry_by_dec[did] = {
                        "n_cases_total": n_total_hk,
                        "n_cases": dn["n_gated_cases"],
                        "n_slots": dn["n_decision_slots"],
                        "n_views": dtel["n_views"],
                        "tokens_pre_cut_mean": dtel["tokens_pre_cut_mean"],
                        "tokens_post_cut_mean": dtel["tokens_post_cut_mean"],
                        "views_cut": dtel["views_cut"],
                        "funnel_rates": {
                            "ingested_rate": dn["funnel_cases"]["ingested_rate"],
                            "pre_cut_witness_rate": dn["funnel_cases"]["pre_cut_witness_rate"],
                            "post_cut_witness_rate": dn["funnel_cases"]["post_cut_witness_rate"],
                        },
                        "outcome_rates": {
                            "right_rate": dn["outcomes_slots"]["right_rate"],
                            "wrong_rate": dn["outcomes_slots"]["wrong_rate"],
                            "withheld_rate": dn["outcomes_slots"]["withheld_rate"],
                        },
                        "attribution_slots": wb,
                        "attribution_shares": {
                            k: round(v / wtot, 6) if wtot else 0.0 for k, v in wb.items()
                        },
                        "hu2_merged_supersession_wrong_slots": dn["hu2_intact_merged_supersession_wrong_slots"],
                    }
                matrix[bkey][s][hk] = entry_by_dec

    worked_cases = _build_worked_cases(repo_root, diag)

    provenance_out = {
        "builds": ["build1", "build2"],
        "systems_by_build": {"build1": list(PORTAL_SYSTEM_ORDER), "build2": list(PRODUCTS)},
        "hazard_kinds": list(HAZARD_KINDS),
        "hazard_case_totals": hazard_case_totals,
        "deciders": ["pooled", *DECIDER_IDS],
        "matrix": matrix,
        "prov_dm_audit_b1_semantic": {
            s: diag["prov_dm_chain_audit"]["build1"][s]["H2_plus_HU2"]["semantic"]
            for s in ("full", "bm25", "dense_raw", "mem0", "langmem", "graphiti")
        },
        "hu2_dissection_b1": {
            s: {
                k: v for k, v in diag["hu2_structural_dissection"]["build1"][s].items() if k != "examples"
            }
            for s in ("full", "bm25", "dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti")
        },
        "graphiti_failure_taxonomy": tel["graphiti_ingest_failure_taxonomy"]["summary"],
        "worked_cases": worked_cases,
    }

    # 6. Claims (all rows from claims_v3.csv)
    claims_rows = []
    with claims_p.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            src_file, sha_pref, src_detail = _parse_claim_source(row["source"])
            claims_rows.append({
                "key": row["key"],
                "section": _claim_section(row["key"]),
                "value": row["value"],
                "source_file": src_file,
                "sha256_prefix": sha_pref,
                "source_detail": src_detail,
            })

    bundle = {
        "meta": meta,
        "systems": systems_out,
        "predictions": predictions_out,
        "addons": addons_out,
        "provenance": provenance_out,
        "claims": claims_rows,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(bundle, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({args.out.stat().st_size:,} bytes, {len(claims_rows)} claims, sha256={_sha256_file(args.out)[:12]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
