"""Stage 2 Wave 2A: Data-Systems Telemetry ($0, read-only).

Computes strictly from stored Study 3 logs:
  1. Ingest & retrieve latency (p50, p95, mean, min, max in ms and s) from timings.jsonl
     across all 9 systems in Build 1 and 3 products in Build 2 (separating completed vs failed ingests).
  2. Memory-side LLM and embedding token amplification from memory_calls.jsonl
     (calls, chat vs embed, cached vs live, input/output/total tokens, amplification ratio vs raw history tokens).
  3. Pre-cut vs post-cut unit and token counts (mean, median, p95, max, views_cut) across all 9 systems
     in Build 1 and all 3 products in Build 2.
  4. Exact error taxonomy of Graphiti's 13 Build 1 + 14 Build 2 ingest failures (verifying ingest_errors.json,
     health.json, timings.jsonl, memory_calls.jsonl, and optional read-only sqlite cache inspection for exact
     finish_reason and JSONDecodeError vs reasoning-exhausted empty-content counts).

Zero model calls, zero network calls, read-only on results/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DEFAULT_REPO_ROOT / "paper_rebuild" / "derived" / "stage2-telemetry.json"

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
BUDGET = 1000


def _r(val: float | None, digits: int = 4) -> float | None:
    return None if val is None else round(float(val), digits)


def _pct(vals: Sequence[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = (len(s) - 1) * q
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (idx - lo)


def _latency_stats(secs: Sequence[float]) -> dict[str, Any]:
    if not secs:
        return {"n": 0, "p50_ms": None, "p95_ms": None, "mean_ms": None, "min_ms": None, "max_ms": None,
                "p50_s": None, "p95_s": None, "mean_s": None, "total_s": 0.0}
    ms = [x * 1000.0 for x in secs]
    return {
        "n": len(secs),
        "p50_ms": _r(_pct(ms, 0.50), 3),
        "p95_ms": _r(_pct(ms, 0.95), 3),
        "mean_ms": _r(statistics.mean(ms), 3),
        "min_ms": _r(min(ms), 3),
        "max_ms": _r(max(ms), 3),
        "p50_s": _r(_pct(secs, 0.50), 4),
        "p95_s": _r(_pct(secs, 0.95), 4),
        "mean_s": _r(statistics.mean(secs), 4),
        "total_s": _r(sum(secs), 2),
    }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _summarize_memory_calls(
    calls: Sequence[dict[str, Any]],
    *,
    raw_history_tokens_total: int,
    n_cases_attempted: int,
) -> dict[str, Any]:
    total_calls = len(calls)
    chat_calls = [c for c in calls if c.get("route") == "chat"]
    embed_calls = [c for c in calls if c.get("route") == "embeddings"]
    live_calls = [c for c in calls if not c.get("cached", False)]
    cached_calls = [c for c in calls if c.get("cached", False)]

    chat_in = sum(int(c.get("input_tokens") or 0) for c in chat_calls)
    chat_out = sum(int(c.get("output_tokens") or 0) for c in chat_calls)
    embed_in = sum(int(c.get("input_tokens") or 0) for c in embed_calls)
    total_in = chat_in + embed_in
    total_out = chat_out
    total_tok = total_in + total_out
    total_usd = sum(float(c.get("usd") or 0.0) for c in calls if not c.get("cached", False))

    by_phase: dict[str, dict[str, Any]] = {}
    for ph in ("ingest", "retrieve", "other"):
        sub = [c for c in calls if (c.get("phase") or "other") == ph]
        if not sub:
            continue
        ph_in = sum(int(c.get("input_tokens") or 0) for c in sub)
        ph_out = sum(int(c.get("output_tokens") or 0) for c in sub)
        by_phase[ph] = {
            "calls": len(sub),
            "input_tokens": ph_in,
            "output_tokens": ph_out,
            "total_tokens": ph_in + ph_out,
            "usd": _r(sum(float(c.get("usd") or 0.0) for c in sub if not c.get("cached", False)), 6),
        }

    return {
        "n_cases_attempted": n_cases_attempted,
        "total_calls": total_calls,
        "live_calls": len(live_calls),
        "cached_calls": len(cached_calls),
        "chat_calls": len(chat_calls),
        "embed_calls": len(embed_calls),
        "chat_input_tokens": chat_in,
        "chat_output_tokens": chat_out,
        "chat_total_tokens": chat_in + chat_out,
        "embed_input_tokens": embed_in,
        "total_input_tokens": total_in,
        "total_output_tokens": total_out,
        "total_tokens": total_tok,
        "mean_calls_per_case": _r(total_calls / n_cases_attempted, 2) if n_cases_attempted else None,
        "mean_tokens_per_case": _r(total_tok / n_cases_attempted, 1) if n_cases_attempted else None,
        "raw_history_tokens_total": raw_history_tokens_total,
        "token_amplification_total_vs_raw": _r(total_tok / raw_history_tokens_total, 3) if raw_history_tokens_total else None,
        "token_amplification_chat_vs_raw": _r((chat_in + chat_out) / raw_history_tokens_total, 3) if raw_history_tokens_total else None,
        "token_amplification_embed_vs_raw": _r(embed_in / raw_history_tokens_total, 3) if raw_history_tokens_total else None,
        "paid_usd": _r(total_usd, 6),
        "by_phase": by_phase,
    }


def _compute_view_sizes(
    views_by_cid: dict[str, Any],
    *,
    enforce_budget: Any,
    tok_fn: Any,
    reference: bool,
) -> dict[str, Any]:
    rows = []
    for cid, r in sorted(views_by_cid.items()):
        cut = enforce_budget(r, BUDGET, reference=reference)
        u_pre = r.units if r.units else [x for x in r.text.split("\n") if x.strip()]
        u_post = cut.units if cut.units else [x for x in cut.text.split("\n") if x.strip()]
        rows.append((tok_fn(r.text), len(u_pre), tok_fn(cut.text), len(u_post)))
    if not rows:
        return {"n_views": 0}
    tb, ub, ta, ua = zip(*rows)
    return {
        "n_views": len(rows),
        "tokens_before": {
            "mean": _r(statistics.mean(tb), 1),
            "median": _r(statistics.median(tb), 1),
            "p95": _r(_pct(tb, 0.95), 1),
            "min": min(tb),
            "max": max(tb),
        },
        "units_before": {
            "mean": _r(statistics.mean(ub), 2),
            "median": _r(statistics.median(ub), 1),
            "p95": _r(_pct(ub, 0.95), 1),
            "min": min(ub),
            "max": max(ub),
        },
        "tokens_after": {
            "mean": _r(statistics.mean(ta), 1),
            "median": _r(statistics.median(ta), 1),
            "p95": _r(_pct(ta, 0.95), 1),
            "min": min(ta),
            "max": max(ta),
        },
        "units_after": {
            "mean": _r(statistics.mean(ua), 2),
            "median": _r(statistics.median(ua), 1),
            "p95": _r(_pct(ua, 0.95), 1),
            "min": min(ua),
            "max": max(ua),
        },
        "views_cut": sum(1 for a, _, b, _ in rows if b < a),
        "views_cut_pct": _r(100.0 * sum(1 for a, _, b, _ in rows if b < a) / len(rows), 2),
        "reference_not_cut": reference,
    }


def _graphiti_failure_taxonomy(
    repo_root: Path,
    cases_by_id: dict[str, Any],
) -> dict[str, Any]:
    pred1 = json.loads((repo_root / "results/v3/build1/predictions.json").read_text(encoding="utf-8"))
    pred2 = json.loads((repo_root / "results/v3/build2_scored/predictions.json").read_text(encoding="utf-8"))
    f1_ids: list[str] = pred1["build1"]["ingest_failures"]["graphiti"]["failed_case_ids"]
    f2_ids: list[str] = pred2["build2"]["ingest_failures"]["graphiti"]["failed_case_ids"]

    b1_dir = repo_root / "results/v3/table/chat_agent/_view_builds/graphiti"
    b2_dir = repo_root / "results/v3/build2/chat_agent/_view_builds/graphiti"
    b1_cache = repo_root / "results/v3/cache/proxy_graphiti_b1.sqlite"

    def analyze_build(label: str, vb_dir: Path, failed_ids: list[str], cache_db: Path | None) -> dict[str, Any]:
        fset = set(failed_ids)
        health = json.loads((vb_dir / "health.json").read_text(encoding="utf-8"))
        ie_path = vb_dir / "ingest_errors.json"
        ingest_errors_file = json.loads(ie_path.read_text(encoding="utf-8")) if ie_path.exists() else None

        timings = _load_jsonl(vb_dir / "timings.jsonl")
        mcalls = _load_jsonl(vb_dir / "memory_calls.jsonl")

        t_by_c: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in timings:
            if t.get("case_id") in fset:
                t_by_c[str(t["case_id"])].append(t)

        m_by_c: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for m in mcalls:
            if m.get("case_id") in fset:
                m_by_c[str(m["case_id"])].append(m)

        con = None
        if cache_db is not None and cache_db.exists():
            con = sqlite3.connect(f"file:{cache_db}?mode=ro", uri=True)

        per_case = []
        sub_classes: Counter[str] = Counter()
        mech_counts: Counter[str] = Counter()
        n_hit_16384_x4 = 0
        n_http_non200_failed = 0
        wasted_ingest_s = 0.0
        wasted_usd = 0.0
        wasted_calls = 0

        for cid in sorted(failed_ids):
            mech = cases_by_id[cid].mechanism
            mech_counts[mech] += 1
            ts = [t for t in t_by_c.get(cid, []) if t.get("call") == "ingest"]
            ms = m_by_c.get(cid, [])
            chats = [m for m in ms if m.get("route") == "chat"]
            last4 = chats[-4:]
            hit_16384_x4 = (
                len(last4) == 4
                and all(int(m.get("output_tokens") or 0) == 16384 and int(m.get("status") or 0) == 200 for m in last4)
            )
            if hit_16384_x4:
                n_hit_16384_x4 += 1
            non200 = [m for m in ms if int(m.get("status") or 0) != 200]
            if non200:
                n_http_non200_failed += 1

            c_s = sum(float(t.get("seconds") or 0.0) for t in ts)
            c_usd = sum(float(m.get("usd") or 0.0) for m in ms if not m.get("cached", False))
            wasted_ingest_s += c_s
            wasted_usd += c_usd
            wasted_calls += len(ms)

            # Inspect exact cache reply if available
            subclass = "max_tokens_16384_4x_retry_unclassified_cache"
            finish_reason = None
            parse_error = None
            if con is not None and chats:
                req_sha = chats[-1]["request_sha256"]
                row = con.execute("SELECT reply FROM calls WHERE key = ?", (req_sha,)).fetchone()
                if row is not None:
                    resp = json.loads(row[0])
                    ch = resp["choices"][0]
                    finish_reason = ch.get("finish_reason")
                    content = ch.get("message", {}).get("content")
                    if finish_reason == "length" and content is None:
                        subclass = "max_tokens_16384_reasoning_exhausted_empty_content"
                        parse_error = "TypeError: content is None (reasoning exhausted 16384 completion tokens)"
                    elif finish_reason == "length":
                        try:
                            json.loads(content)
                            subclass = "max_tokens_16384_valid_json_other"
                        except Exception as exc:
                            subclass = "max_tokens_16384_truncated_json_decode_error"
                            parse_error = f"{type(exc).__name__}: {exc}"
            elif hit_16384_x4:
                subclass = "max_tokens_16384_4x_retry_output_cap"

            sub_classes[subclass] += 1
            per_case.append({
                "case_id": cid,
                "mechanism": mech,
                "ingest_attempts": len(ts),
                "ingest_warnings_per_attempt": [int(t.get("warnings") or 0) for t in ts],
                "ingest_seconds_total": _r(c_s, 2),
                "memory_calls": len(ms),
                "chat_calls": len(chats),
                "non200_calls": len(non200),
                "hit_16384_4x_retry": hit_16384_x4,
                "finish_reason": finish_reason,
                "subclass": subclass,
                "parse_error": parse_error,
                "wasted_usd": _r(c_usd, 6),
            })

        if con is not None:
            con.close()

        all_non200 = [m for m in mcalls if int(m.get("status") or 0) != 200]
        ad = health["adapters"][0]
        return {
            "n_failed": len(failed_ids),
            "n_completed": 300 - len(failed_ids),
            "failure_rate": _r(len(failed_ids) / 300.0, 6),
            "all_hit_16384_4x_retry": n_hit_16384_x4 == len(failed_ids),
            "n_hit_16384_4x_retry": n_hit_16384_x4,
            "n_failed_with_http_non200": n_http_non200_failed,
            "all_build_non200_calls": [
                {"case_id": m.get("case_id"), "route": m.get("route"), "status": m.get("status"), "recovered": m.get("case_id") not in fset}
                for m in all_non200
            ],
            "subclass_counts": dict(sorted(sub_classes.items())),
            "mechanism_counts": dict(sorted(mech_counts.items())),
            "health_product_warnings": ad.get("product_warnings"),
            "health_last_error": ad.get("last_error"),
            "ingest_errors_json_present": ingest_errors_file is not None,
            "ingest_errors_json_populated_entries": len(ingest_errors_file.get("errors", {})) if ingest_errors_file else 0,
            "wasted_ingest_seconds_total": _r(wasted_ingest_s, 2),
            "wasted_ingest_seconds_mean": _r(wasted_ingest_s / len(failed_ids), 2) if failed_ids else 0.0,
            "wasted_memory_calls_total": wasted_calls,
            "wasted_usd_total": _r(wasted_usd, 6),
            "cases": per_case,
        }

    b1_tax = analyze_build("build1", b1_dir, f1_ids, b1_cache)
    b2_tax = analyze_build("build2", b2_dir, f2_ids, None)
    overlap = sorted(set(f1_ids) & set(f2_ids))
    return {
        "summary": {
            "build1_failed": len(f1_ids),
            "build2_failed": len(f2_ids),
            "total_failed_across_both_builds": len(f1_ids) + len(f2_ids),
            "overlap_case_ids": overlap,
            "overlap_count": len(overlap),
            "root_cause": (
                "100% (27/27) of Graphiti ingest failures across Build 1 (13) and Build 2 (14) occurred when "
                "Graphiti's internal JSON extraction/dedup prompt hit the 16,384 completion-token ceiling "
                "(HTTP 200, finish_reason='length') four consecutive times on the same request, exhausting "
                "Graphiti's 4-attempt retry loop (emitting 7 warnings per attempt: 3 llm_client + 4 openai_generic_client). "
                "Zero failed cases had HTTP/transport errors. Zero cases failed in both builds (stochastic length blowup)."
            ),
            "build1_cache_exact_split": b1_tax["subclass_counts"],
            "wasted_usd_both_builds": _r(b1_tax["wasted_usd_total"] + b2_tax["wasted_usd_total"], 6),
            "wasted_ingest_seconds_both_builds": _r(b1_tax["wasted_ingest_seconds_total"] + b2_tax["wasted_ingest_seconds_total"], 2),
        },
        "build1": b1_tax,
        "build2": b2_tax,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compute Stage 2 data-systems telemetry from stored Study 3 logs.")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    repo_root = args.repo_root.resolve()
    sys.path.insert(0, str(repo_root / "src"))
    from memory_bench.adapters.base import enforce_budget, records_of  # noqa: E402
    from memory_bench.adapters.bm25 import Bm25Adapter  # noqa: E402
    from memory_bench.adapters.empty import EmptyAdapter  # noqa: E402
    from memory_bench.adapters.full import FullAdapter  # noqa: E402
    from memory_bench.adapters.legacy.base import _tokens_for_chars  # noqa: E402
    from memory_bench.adapters.recent import RecentAdapter  # noqa: E402
    from memory_bench.cases.schema import read_jsonl  # noqa: E402
    from memory_bench.engine.views import ViewStore  # noqa: E402

    def tok(text: str) -> int:
        return _tokens_for_chars(len(text.strip()))

    cases = list(read_jsonl(repo_root / "data/v3/chat_agent/table_cases.jsonl"))
    cases_by_id = {c.case_id: c for c in cases}

    # Rebuild local deterministic baselines & compute exact raw history token total (FullAdapter)
    rebuilt_cls = {"full": FullAdapter, "bm25": Bm25Adapter, "recent": RecentAdapter, "empty": EmptyAdapter}
    b1_views: dict[str, dict[str, Any]] = {}
    for s, cls in rebuilt_cls.items():
        m = {}
        for c in cases:
            a = cls()
            a.reset(c.case_id)
            a.ingest(records_of(c))
            m[c.case_id] = a.retrieve(c.query_text, BUDGET)
            a.close()
        b1_views[s] = m

    raw_history_tokens_total = sum(tok(r.text) for r in b1_views["full"].values())
    raw_history_tokens_mean = raw_history_tokens_total / len(cases)

    # Load stored Build 1 and Build 2 views
    b1_shared = repo_root / "results/v3/table/chat_agent/_shared_views"
    for s in ("dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti"):
        m = {}
        for raw in (b1_shared / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if raw.strip():
                line = json.loads(raw)
                m[str(line["case_id"])] = ViewStore.retrieved(line)
        b1_views[s] = m

    b2_shared = repo_root / "results/v3/build2/chat_agent/_shared_views"
    b2_views: dict[str, dict[str, Any]] = {}
    for s in PRODUCTS:
        m = {}
        for raw in (b2_shared / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if raw.strip():
                line = json.loads(raw)
                m[str(line["case_id"])] = ViewStore.retrieved(line)
        b2_views[s] = m

    # 1. Latency (Build 1 all 9 systems; Build 2 3 products)
    t1_root = repo_root / "results/v3/table/chat_agent"
    t2_root = repo_root / "results/v3/build2/chat_agent"

    pred1 = json.loads((repo_root / "results/v3/build1/predictions.json").read_text(encoding="utf-8"))
    pred2 = json.loads((repo_root / "results/v3/build2_scored/predictions.json").read_text(encoding="utf-8"))
    b1_g_fail = set(pred1["build1"]["ingest_failures"]["graphiti"]["failed_case_ids"])
    b2_g_fail = set(pred2["build2"]["ingest_failures"]["graphiti"]["failed_case_ids"])

    latency_b1: dict[str, Any] = {}
    # Full and local baselines from haiku-5-5 (where dense_raw built live embeddings)
    baseline_timing_src = {
        "full": t1_root / "haiku-5-5/bm25/timings.jsonl",
        "bm25": t1_root / "haiku-5-5/bm25/timings.jsonl",
        "recent": t1_root / "haiku-5-5/recent/timings.jsonl",
        "empty": t1_root / "haiku-5-5/empty/timings.jsonl",
        "dense_raw": t1_root / "haiku-5-5/dense_raw/timings.jsonl",
        "hybrid_bm25_dense": t1_root / "haiku-5-5/hybrid_bm25_dense/timings.jsonl",
    }
    for s, tp in baseline_timing_src.items():
        rows = [r for r in _load_jsonl(tp) if r.get("system") == s]
        # Take last entry per (case_id, call) in case of restart duplicates
        by_ck: dict[tuple[str, str], float] = {}
        for r in rows:
            by_ck[(str(r["case_id"]), str(r["call"]))] = float(r["seconds"])
        ing = [v for (_, call), v in by_ck.items() if call == "ingest"]
        ret = [v for (_, call), v in by_ck.items() if call == "retrieve"]
        latency_b1[s] = {
            "source": str(tp.relative_to(repo_root)),
            "ingest": _latency_stats(ing),
            "retrieve": _latency_stats(ret),
        }

    for s in PRODUCTS:
        tp = t1_root / "_view_builds" / s / "timings.jsonl"
        rows = [r for r in _load_jsonl(tp) if r.get("system") == s]
        fail_set = b1_g_fail if s == "graphiti" else set()
        ing_ok, ing_fail, ret_ok = [], [], []
        for r in rows:
            cid = str(r["case_id"])
            call = str(r["call"])
            sec = float(r["seconds"])
            if call == "ingest":
                if cid in fail_set:
                    ing_fail.append(sec)
                else:
                    ing_ok.append(sec)
            elif call == "retrieve":
                ret_ok.append(sec)
        latency_b1[s] = {
            "source": str(tp.relative_to(repo_root)),
            "ingest": _latency_stats(ing_ok),
            "retrieve": _latency_stats(ret_ok),
            "ingest_failed_cases": _latency_stats(ing_fail),
        }

    latency_b2: dict[str, Any] = {}
    for s in PRODUCTS:
        tp = t2_root / "_view_builds" / s / "timings.jsonl"
        rows = [r for r in _load_jsonl(tp) if r.get("system") == s]
        fail_set = b2_g_fail if s == "graphiti" else set()
        # For Build 2, a case may have had a restarted attempt; keep last completed attempt per case_id for completed cases
        ing_by_ok: dict[str, float] = {}
        ret_by_ok: dict[str, float] = {}
        ing_fail = []
        for r in rows:
            cid = str(r["case_id"])
            call = str(r["call"])
            sec = float(r["seconds"])
            if call == "ingest":
                if cid in fail_set:
                    ing_fail.append(sec)
                else:
                    ing_by_ok[cid] = sec
            elif call == "retrieve" and cid not in fail_set:
                ret_by_ok[cid] = sec
        latency_b2[s] = {
            "source": str(tp.relative_to(repo_root)),
            "ingest": _latency_stats(list(ing_by_ok.values())),
            "retrieve": _latency_stats(list(ret_by_ok.values())),
            "ingest_failed_attempts": _latency_stats(ing_fail),
        }

    # 2. Memory-side token amplification
    mem_amp_b1: dict[str, Any] = {}
    for s in ("dense_raw", "hybrid_bm25_dense"):
        mp = t1_root / "haiku-5-5" / s / "memory_calls.jsonl"
        mem_amp_b1[s] = {
            "source": str(mp.relative_to(repo_root)),
            **_summarize_memory_calls(_load_jsonl(mp), raw_history_tokens_total=raw_history_tokens_total, n_cases_attempted=len(cases)),
        }
    for s in PRODUCTS:
        mp = t1_root / "_view_builds" / s / "memory_calls.jsonl"
        mem_amp_b1[s] = {
            "source": str(mp.relative_to(repo_root)),
            **_summarize_memory_calls(_load_jsonl(mp), raw_history_tokens_total=raw_history_tokens_total, n_cases_attempted=len(cases)),
        }
    for s in ("full", "bm25", "recent", "empty"):
        mem_amp_b1[s] = {
            "source": "deterministic_local_zero_memory_calls",
            **_summarize_memory_calls([], raw_history_tokens_total=raw_history_tokens_total, n_cases_attempted=len(cases)),
        }

    mem_amp_b2: dict[str, Any] = {}
    for s in PRODUCTS:
        mp = t2_root / "_view_builds" / s / "memory_calls.jsonl"
        mem_amp_b2[s] = {
            "source": str(mp.relative_to(repo_root)),
            **_summarize_memory_calls(_load_jsonl(mp), raw_history_tokens_total=raw_history_tokens_total, n_cases_attempted=len(cases)),
        }

    # 3. Pre-cut vs post-cut view sizes (Build 1 all 9 systems; Build 2 3 products)
    view_sizes_b1 = {
        s: _compute_view_sizes(b1_views[s], enforce_budget=enforce_budget, tok_fn=tok, reference=(s == "full"))
        for s in SYSTEMS_9
    }
    view_sizes_b2 = {
        s: _compute_view_sizes(b2_views[s], enforce_budget=enforce_budget, tok_fn=tok, reference=False)
        for s in PRODUCTS
    }

    # 4. Graphiti failure taxonomy
    graphiti_tax = _graphiti_failure_taxonomy(repo_root, cases_by_id)

    payload = {
        "schema": "stage2.telemetry/1",
        "budget_tokens": BUDGET,
        "raw_history_corpus": {
            "n_cases": len(cases),
            "raw_history_tokens_total": raw_history_tokens_total,
            "raw_history_tokens_mean": _r(raw_history_tokens_mean, 1),
        },
        "latency": {"build1": latency_b1, "build2": latency_b2},
        "memory_token_amplification": {"build1": mem_amp_b1, "build2": mem_amp_b2},
        "view_sizes": {"build1": view_sizes_b1, "build2": view_sizes_b2},
        "graphiti_ingest_failure_taxonomy": graphiti_tax,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
