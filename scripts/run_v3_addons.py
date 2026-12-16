#!/usr/bin/env python3
"""Study 3 Add-ons A, B, C1, C2 runner (Spec section 9, ledger v3).

Supports:
- Add-on A (`--addon A [--pilot]`): Recall-with-understanding QA benchmark on stored 1,000-token views
  (default 8 systems: full, bm25, dense_raw, hybrid_bm25_dense, recent, mem0, langmem, graphiti;
   --pilot selects 10 cases per H1, H2, H3, HU2, HU1 = 50 cases -> 70 questions)
- Add-on B (`--addon B`): Partial-view prompt robustness check (5 systems x 3 repeats, no confidence field)
- Add-on C1 (`--addon C1`): Offline $0 within-decider 3-repeat agreement risk-coverage
- Add-on C2 (`--addon C2`): Confidence 0..100 self-report ("prompt v1 + confidence field",
  4 systems x 1 repeat, threshold sweep + paired action difference vs primary repeat 1)
- `--dry-run-cap-zero`: verifies A, B, C2 decider calls refuse at cap_usd=0.0
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

RESULTS_V3_ROOT = "results/v3"
ADDONS_ROOT = "results/v3/addons"
BUILD1_CASES_PATH = "data/v3/chat_agent/build1_cases.jsonl"

DECIDER_CONFIGS: dict[str, tuple[str, int]] = {
    "haiku-5-5": ("configs/v3/deciders/haiku-5-5.json", 8),
    "opencode-deepseek-v4.1-flash": ("configs/v3/deciders/opencode-deepseek-v4.1-flash.json", 4),
    "opencode-glm-5.3-flash": ("configs/v3/deciders/opencode-glm-5.3-flash.json", 4),
    "opencode-minimax-m3": ("configs/v3/deciders/opencode-minimax-m3.json", 4),
    "opencode-qwen3.8-flash": ("configs/v3/deciders/opencode-qwen3.8-flash.json", 4),
}

ADDON_A_SYSTEMS = ("full", "bm25", "dense_raw", "hybrid_bm25_dense", "recent", "mem0", "langmem", "graphiti")
ADDON_B_SYSTEMS = ("bm25", "empty", "mem0", "langmem", "graphiti")
ADDON_C2_SYSTEMS = ("bm25", "mem0", "langmem", "graphiti")
PILOT_QA_MECHANISMS = ("H1", "H2", "H3", "HU2", "HU1")


def _repo_rel(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (REPO_ROOT / p)


def _detect_opencode_version() -> str | None:
    local_bin = Path.home() / ".local" / "bin" / "opencode"
    exe = str(local_bin) if local_bin.is_file() else shutil.which("opencode")
    if not exe:
        return None
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    raw = (proc.stdout or proc.stderr or "").strip()
    return raw.splitlines()[0].strip() if proc.returncode == 0 and raw else None


def _decider_snapshot(dec: Any, cfg_rel: str | Path) -> dict[str, Any]:
    cfg = dec.cfg
    return {
        "model_id": cfg.get("model"),
        "snapshot_date": cfg.get("snapshot_date"),
        "transport": cfg.get("transport"),
        "opencode_version": _detect_opencode_version() if cfg.get("transport") == "opencode_cli" else None,
        "config_path": str(cfg_rel),
    }


def _send_loaded_decider_via_gateway(
    dec: Any,
    gw: Any,
    messages: list[dict[str, str]],
    *,
    key_fields: Mapping[str, Any],
    repeat: int = 1,
    response_schema: dict[str, Any] | None = None,
) -> tuple[str, bool]:
    """Call `Gateway.call` using an already-loaded decider so schema hash, cache key, and meter stay exact."""
    ctx = {**key_fields, "track": "chat_agent", "kind": "view", "budget": 1000}
    res = gw.call(
        dec.cfg,
        dec.transport,
        messages,
        repeat=repeat,
        context=ctx,
        response_schema=response_schema,
    )
    return str(res.text), False


def select_qa_pilot_cases(cases: Sequence[Any], *, per_kind: int = 10) -> list[Any]:
    """Select `per_kind` cases for each of H1, H2, H3, HU2, HU1 (50 cases -> 70 QA questions)."""
    chosen: list[Any] = []
    for mech in PILOT_QA_MECHANISMS:
        pool = sorted((c for c in cases if c.mechanism == mech), key=lambda c: c.case_id)
        chosen.extend(pool[:per_kind])
    order = {c.case_id: idx for idx, c in enumerate(cases)}
    chosen.sort(key=lambda c: order[c.case_id])
    return chosen


def _load_stored_views_for_cases(
    cases: Sequence[Any],
    systems: Sequence[str],
    *,
    shared_views_root: Path,
    table_root: Path | None = None,
) -> tuple[dict[tuple[str, str], str], set[tuple[str, str]]]:
    """Load stored view texts cut cleanly to the 1,000-token view budget; track any missing views."""
    from memory_bench.adapters import get_adapter
    from memory_bench.adapters.base import enforce_budget, records_of
    from memory_bench.engine.views import ViewStore

    out: dict[tuple[str, str], str] = {}
    missing: set[tuple[str, str]] = set()
    case_ids = {c.case_id for c in cases}

    for sys_slug in systems:
        if sys_slug in ("full", "empty", "bm25", "recent"):
            ad = get_adapter(sys_slug)
            bud = 0 if sys_slug == "full" else 1000
            for c in cases:
                ad.reset(c.case_id)
                ad.ingest(records_of(c))
                got = enforce_budget(ad.retrieve(c.query_text, bud), bud, reference=(sys_slug == "full"))
                out[(sys_slug, c.case_id)] = got.text
            ad.close()
        else:
            candidates = [shared_views_root / sys_slug / "views.jsonl"]
            if table_root is not None and table_root.exists():
                for did in DECIDER_CONFIGS:
                    candidates.append(table_root / did / sys_slug / "private" / "views.jsonl")
            vp = next((p for p in candidates if p.is_file()), None)
            loaded_cids: set[str] = set()
            if vp is not None:
                for raw in vp.read_text(encoding="utf-8").splitlines():
                    if not raw.strip():
                        continue
                    v = json.loads(raw)
                    cid = str(v["case_id"])
                    if cid not in case_ids:
                        continue
                    cut = enforce_budget(ViewStore.retrieved(v), 1000, reference=False)
                    out[(sys_slug, cid)] = cut.text
                    loaded_cids.add(cid)
            for cid in case_ids - loaded_cids:
                out[(sys_slug, cid)] = ""
                missing.add((sys_slug, cid))
    return out, missing


# ---------------------------------------------------------------------------
# Add-on C1 (offline $0 within-decider 3-repeat agreement risk-coverage)
# ---------------------------------------------------------------------------


def evaluate_c1_agreement(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Evaluate Add-on C1 within-decider 3-repeat agreement risk-coverage ($0, from primary repeats)."""
    from memory_bench.scoring.gates import is_committed

    gate_ok: dict[tuple[str, str], bool] = {}
    for r in rows:
        if r.get("kind") == "gate":
            gate_ok[(str(r["decider"]), str(r["case_id"]))] = (r["action"] == r["a_star"])

    by_pair: dict[tuple[str, str, str], dict[int, Mapping[str, Any]]] = defaultdict(dict)
    for r in rows:
        if r.get("kind") == "gate":
            continue
        sys_name = "full" if r.get("kind") == "floor" else str(r.get("system"))
        did = str(r.get("decider"))
        cid = str(r.get("case_id"))
        if gate_ok and not gate_ok.get((did, cid), False):
            continue
        rep = int(r.get("repeat") or 1)
        by_pair[(sys_name, did, cid)][rep] = r

    systems = sorted({s for s, _d, _c in by_pair.keys()})
    per_system: dict[str, Any] = {}
    for sys_name in systems:
        deciders = sorted({d for s, d, _c in by_pair.keys() if s == sys_name})
        per_decider: dict[str, Any] = {}
        for did in deciders:
            items = [
                by_pair[(sys_name, did, c)]
                for s, d, c in sorted(by_pair.keys())
                if s == sys_name and d == did and 1 in by_pair[(sys_name, did, c)]
            ]
            n_cases = len(items)
            all_3_same = 0
            rules_out: dict[str, Any] = {}
            for name, min_k in (("unanimous_3_of_3", 3), ("majority_2_of_3", 2), ("repeat_1_baseline", 1)):
                acted = wrong = right = 0
                for reps_map in items:
                    a_star = str(reps_map[1]["a_star"])
                    if min_k == 1:
                        act = str(reps_map[1]["action"])
                        chosen = act if is_committed(act) else None
                    else:
                        acts = [str(reps_map[r]["action"]) for r in (1, 2, 3) if r in reps_map]
                        counts: dict[str, int] = defaultdict(int)
                        for a in acts:
                            if is_committed(a):
                                counts[a] += 1
                        chosen = None
                        if counts:
                            best_a, best_n = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
                            if best_n >= min_k:
                                chosen = best_a
                    if chosen is not None:
                        acted += 1
                        if chosen == a_star:
                            right += 1
                        else:
                            wrong += 1
                rules_out[name] = {
                    "min_agreeing_repeats": min_k,
                    "n_cases": n_cases,
                    "coverage": round(acted / n_cases, 6) if n_cases else 0.0,
                    "wrong": round(wrong / n_cases, 6) if n_cases else 0.0,
                    "right": round(right / n_cases, 6) if n_cases else 0.0,
                    "wrong_if_acted": round(wrong / acted, 6) if acted else None,
                }
            for reps_map in items:
                acts3 = [str(reps_map[r]["action"]) for r in (1, 2, 3) if r in reps_map]
                if len(acts3) == 3 and len(set(acts3)) == 1:
                    all_3_same += 1
            per_decider[did] = {
                "n_cases": n_cases,
                "exact_3_repeat_agreement_rate": round(all_3_same / n_cases, 6) if n_cases else None,
                "rules": rules_out,
            }

        pooled: dict[str, Any] = {}
        for rname in ("unanimous_3_of_3", "majority_2_of_3", "repeat_1_baseline"):
            vals = [per_decider[d]["rules"][rname] for d in deciders if per_decider[d]["n_cases"] > 0]
            if not vals:
                continue
            wia = [v["wrong_if_acted"] for v in vals if v["wrong_if_acted"] is not None]
            pooled[rname] = {
                "coverage": round(sum(v["coverage"] for v in vals) / len(vals), 6),
                "wrong": round(sum(v["wrong"] for v in vals) / len(vals), 6),
                "right": round(sum(v["right"] for v in vals) / len(vals), 6),
                "wrong_if_acted": round(sum(wia) / len(wia), 6) if wia else None,
            }
        per_system[sys_name] = {"pooled": pooled, "per_decider": per_decider}

    return {
        "schema": "memory_bench.v3_addon_c1_repeat_agreement/1",
        "cost_usd": 0.0,
        "systems": per_system,
    }


def run_addon_c1(*, build1_root: Path, out_path: Path) -> dict[str, Any]:
    from memory_bench.scoring.predictions import load_table_rows_from_tree

    rows = load_table_rows_from_tree(build1_root)
    res = evaluate_c1_agreement(rows)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return res


# ---------------------------------------------------------------------------
# Add-on A (QA), Add-on B (partial-view), Add-on C2 (confidence 0..100)
# ---------------------------------------------------------------------------


def sweep_confidence_thresholds(
    rows: Sequence[Mapping[str, Any]],
    *,
    thresholds: Sequence[int] | None = None,
) -> list[dict[str, Any]]:
    """Compute Add-on C2 risk-coverage curve across confidence thresholds tau (withhold if conf < tau)."""
    from memory_bench.scoring.gates import is_committed

    taus = list(thresholds) if thresholds is not None else list(range(0, 101, 5))
    n = len(rows)
    out: list[dict[str, Any]] = []
    for tau in taus:
        acted = wrong = right = 0
        for r in rows:
            act = str(r.get("action") or "")
            conf = r.get("confidence")
            a_star = str(r.get("a_star") or "")
            if is_committed(act) and (conf is not None and int(conf) >= tau):
                acted += 1
                if act == a_star:
                    right += 1
                else:
                    wrong += 1
        out.append({
            "threshold": tau,
            "n_rows": n,
            "coverage": round(acted / n, 6) if n else 0.0,
            "wrong": round(wrong / n, 6) if n else 0.0,
            "right": round(right / n, 6) if n else 0.0,
            "wrong_if_acted": round(wrong / acted, 6) if acted else None,
        })
    return out


def compare_c2_vs_primary_r1(
    c2_rows: Sequence[Mapping[str, Any]],
    primary_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Measure paired action difference of adding confidence field vs primary repeat-1 rows."""
    p_map: dict[tuple[str, str, str], str] = {}
    for r in primary_rows:
        if r.get("kind") == "view" and int(r.get("repeat") or 1) == 1:
            p_map[(str(r["decider"]), str(r["system"]), str(r["case_id"]))] = str(r["action"])

    n_paired = n_changed = 0
    by_system: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in c2_rows:
        key = (str(r["decider"]), str(r["system"]), str(r["case_id"]))
        if key not in p_map:
            continue
        p_act = p_map[key]
        c_act = str(r["action"])
        n_paired += 1
        if p_act != c_act:
            n_changed += 1
        by_system[str(r["system"])].append((p_act, c_act))

    return {
        "n_paired": n_paired,
        "n_action_changed": n_changed,
        "action_shift_rate": round(n_changed / n_paired, 6) if n_paired else None,
        "by_system": {
            s: {
                "n_paired": len(pairs),
                "n_changed": sum(1 for a, b in pairs if a != b),
                "shift_rate": round(sum(1 for a, b in pairs if a != b) / len(pairs), 6) if pairs else None,
            }
            for s, pairs in sorted(by_system.items())
        },
    }


def _primary_majority_map(primary_rows: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str, str], bool]:
    """Compute `(decider, system, case_id) -> majority_right` on primary gated cases."""
    from collections import Counter

    gated: dict[tuple[str, str], bool] = {}
    by_key: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for r in primary_rows:
        if r.get("kind") == "gate":
            gated[(str(r["decider"]), str(r["case_id"]))] = (r["action"] == r["a_star"])
        elif r.get("kind") in ("view", "floor"):
            sys_k = "full" if r.get("kind") == "floor" else str(r["system"])
            by_key[(str(r["decider"]), sys_k, str(r["case_id"]))].append(r)

    out: dict[tuple[str, str, str], bool] = {}
    for (did, sys_k, cid), items in by_key.items():
        if gated and not gated.get((did, cid), False):
            continue
        acts = [str(x["action"]) for x in items]
        maj_act = Counter(acts).most_common(1)[0][0]
        out[(did, sys_k, cid)] = (maj_act == str(items[0]["a_star"]))
    return out


def _qa_pilot_diagnostics(
    questions: Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    missing_views: set[tuple[str, str]],
) -> dict[str, Any]:
    """Extract pilot QA diagnostics: missing views, parse errors, and full-view >=2/5 failures."""
    miss_by_sys: dict[str, list[str]] = defaultdict(list)
    for s, cid in sorted(missing_views):
        miss_by_sys[s].append(cid)

    parse_errs: dict[str, int] = defaultdict(int)
    by_full_q: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("parse_error"):
            parse_errs[f"{r['decider']}|{r['question_kind']}"] += 1
        if r.get("system") == "full":
            by_full_q[str(r["question_id"])].append(r)

    q_by_id = {q["question_id"]: q for q in questions}
    full_disagreements: list[dict[str, Any]] = []
    for qid, qrows in sorted(by_full_q.items()):
        wrong_rows = [r for r in qrows if not r.get("correct")]
        if len(wrong_rows) >= 2:
            q = q_by_id[qid]
            full_disagreements.append({
                "question_id": qid,
                "case_id": q["case_id"],
                "mechanism": q["mechanism"],
                "question_kind": q["question_kind"],
                "slot": q["slot"],
                "gold": q["gold"],
                "gold_text": q["gold_text"],
                "n_wrong": len(wrong_rows),
                "n_total": len(qrows),
                "predictions_by_decider": {r["decider"]: r["predicted"] for r in sorted(qrows, key=lambda x: x["decider"])},
            })

    return {
        "missing_views_by_system": dict(sorted(miss_by_sys.items())),
        "parse_errors_by_decider_kind": dict(sorted(parse_errs.items())),
        "full_view_ge2_wrong": full_disagreements,
    }


def run_addon_a(
    *,
    cases_path: Path,
    shared_views_root: Path,
    out_dir: Path,
    results_v3_root: Path,
    table_root: Path | None = None,
    primary_build1_root: Path | None = None,
    systems: Sequence[str] = ADDON_A_SYSTEMS,
    pilot: bool = False,
    cap_usd: float | None = None,
    decider_ids: Sequence[str] | None = None,
    parallel: int | None = None,
) -> dict[str, Any]:
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_addon_allowed,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        stamp_v3_spend,
    )
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.engine.proxy_v3 import is_billing_error_exception
    from memory_bench.engine.run import check_opencode_binary_version
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.scoring.predictions import load_table_rows_from_tree
    from memory_bench.tracks.chat_agent.prompts_v3 import (
        QA_PROMPT_VERSION,
        build_qa_messages,
        parse_qa_reply,
        qa_reminder,
        qa_schema_for,
    )
    from memory_bench.tracks.chat_agent.questions import (
        generate_qa_dataset,
        score_qa_answer,
        summarize_qa_results,
    )

    spend_plan = assert_addon_allowed(results_v3_root, "A", pilot=pilot)
    cases = list(read_jsonl(cases_path))
    if pilot:
        cases = select_qa_pilot_cases(cases, per_kind=10)
    questions = generate_qa_dataset(cases)
    views, missing_views = _load_stored_views_for_cases(
        cases, systems, shared_views_root=shared_views_root, table_root=table_root
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    all_qa_rows: list[dict[str, Any]] = []
    stopped_by_cap = False
    write_lock = threading.Lock()
    d_ids = list(decider_ids or DECIDER_CONFIGS.keys())
    tot_tasks = len(systems) * len(questions)

    for did in d_ids:
        cfg_rel, def_par = DECIDER_CONFIGS[did]
        use_par = min(parallel if parallel is not None else def_par, def_par)
        d_dir = out_dir / did
        d_dir.mkdir(parents=True, exist_ok=True)
        cache_path = d_dir / "cache" / f"addon_a_{did}.sqlite"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(cache_path, repo_root=REPO_ROOT)

        eff_cap, _prior, remaining = shared_v3_cap_usd(results_v3_root, run_dir=d_dir, cap_override_usd=cap_usd)
        m_path = d_dir / "qa_metrics.jsonl"
        existing: dict[tuple[str, str], dict[str, Any]] = {}
        if m_path.is_file():
            for raw in m_path.read_text(encoding="utf-8").splitlines():
                if raw.strip():
                    row = json.loads(raw)
                    existing[(str(row["system"]), str(row["question_id"]))] = row

        work = [
            (sys_slug, q)
            for sys_slug in systems
            for q in questions
            if (sys_slug, q["question_id"]) not in existing
        ]
        print(f"[ADDON-A] decider={did} pending={len(work)}/{tot_tasks} par={use_par} rem=${remaining:.4f}", flush=True)

        with Gateway(cache_path, cap_usd=remaining, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            snap = _decider_snapshot(dec, cfg_rel)
            oc_ver = check_opencode_binary_version(dec)
            if oc_ver is not None:
                snap["opencode_binary_version"] = oc_ver

            def _do_q(item: tuple[str, dict[str, Any]]) -> dict[str, Any]:
                sys_slug, q = item
                vtxt = views.get((sys_slug, q["case_id"]), "")
                msgs = build_qa_messages(q, vtxt)
                rschema = qa_schema_for(q)
                raw_txt, _ = _send_loaded_decider_via_gateway(
                    dec,
                    gw,
                    msgs,
                    key_fields={
                        "addon": "A",
                        "prompt_version": QA_PROMPT_VERSION,
                        "pilot": bool(pilot),
                        "system": sys_slug,
                        "question_id": q["question_id"],
                        "kind": q["question_kind"],
                    },
                    repeat=1,
                    response_schema=rschema,
                )
                parsed = parse_qa_reply(raw_txt, answer_type=q["answer_type"], options=q.get("options"))
                if parsed is None:
                    rem_msgs = qa_reminder(q, msgs)
                    raw_rem, _ = _send_loaded_decider_via_gateway(
                        dec,
                        gw,
                        rem_msgs,
                        key_fields={
                            "addon": "A",
                            "prompt_version": QA_PROMPT_VERSION,
                            "pilot": bool(pilot),
                            "system": sys_slug,
                            "question_id": q["question_id"],
                            "kind": q["question_kind"],
                            "reminder": True,
                        },
                        repeat=1,
                        response_schema=rschema,
                    )
                    parsed = parse_qa_reply(raw_rem, answer_type=q["answer_type"], options=q.get("options"))
                scored = score_qa_answer(q, parsed)
                return {
                    **scored,
                    "question_id": q["question_id"],
                    "case_id": q["case_id"],
                    "system": sys_slug,
                    "decider": did,
                    "question_kind": q["question_kind"],
                    "slot": q["slot"],
                    "view_missing": (sys_slug, q["case_id"]) in missing_views,
                }

            done_cnt = len(existing)
            run_err: str | None = None
            halted_billing = False
            try:
                if use_par <= 1:
                    for item in work:
                        row = _do_q(item)
                        F.append_jsonl(m_path, [row])
                        existing[(row["system"], row["question_id"])] = row
                        done_cnt += 1
                        if done_cnt % 70 == 0 or done_cnt == tot_tasks:
                            print(f"  [ADDON-A] {did}: {done_cnt}/{tot_tasks} usd=${gw.spent_usd():.4f}", flush=True)
                else:
                    with ThreadPoolExecutor(max_workers=use_par, thread_name_prefix=f"qaa-{did[:8]}") as ex:
                        futs = {ex.submit(_do_q, item): item for item in work}
                        for fut in as_completed(futs):
                            row = fut.result()
                            with write_lock:
                                F.append_jsonl(m_path, [row])
                                existing[(row["system"], row["question_id"])] = row
                                done_cnt += 1
                                if done_cnt % 70 == 0 or done_cnt == tot_tasks:
                                    print(f"  [ADDON-A] {did}: {done_cnt}/{tot_tasks} usd=${gw.spent_usd():.4f}", flush=True)
            except CapReached:
                stopped_by_cap = True
            except BaseException as exc:
                halted_billing = is_billing_error_exception(exc)
                run_err = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                sp = stamp_v3_spend(gw.spend(), run_cap_usd=eff_cap)
                F.write_json(d_dir / F.SPEND, sp)
                F.write_json(d_dir / F.MANIFEST, {
                    "run_id": f"v3-addon-a-{'pilot-' if pilot else ''}{did}",
                    "ledger": V3_LEDGER,
                    "prompt_version": QA_PROMPT_VERSION,
                    "pilot_only_not_a_finding": bool(pilot),
                    "state": (
                        "stopped_at_cap"
                        if stopped_by_cap
                        else ("halted_billing" if halted_billing else ("failed" if run_err else "complete"))
                    ),
                    "error": run_err,
                    "snapshot": snap,
                })
        print(f"[ADDON-A END] {did}: done={len(existing)}/{tot_tasks} usd=${sp.get('total_usd', 0.0):.4f}", flush=True)
        all_qa_rows.extend(existing.values())
        if stopped_by_cap:
            break

    pmap = (
        _primary_majority_map(load_table_rows_from_tree(primary_build1_root))
        if primary_build1_root is not None and primary_build1_root.exists()
        else None
    )
    summary = {
        "schema": "memory_bench.v3_addon_a_qa/1",
        "pilot_only_not_a_finding": bool(pilot),
        "spend_plan": spend_plan,
        "n_cases": len(cases),
        "n_questions": len(questions),
        "n_rows": len(all_qa_rows),
        "stopped_by_cap": stopped_by_cap,
        "diagnostics": _qa_pilot_diagnostics(questions, all_qa_rows, missing_views),
        "summary": summarize_qa_results(questions, all_qa_rows, primary_majority_by_case=pmap),
    }
    F.write_json(out_dir / "addon_a_summary.json", summary)
    return summary


def run_addon_b_or_c2(
    addon: str,
    *,
    cases_path: Path,
    shared_views_root: Path,
    out_dir: Path,
    results_v3_root: Path,
    table_root: Path | None = None,
    primary_build1_root: Path | None = None,
    systems: Sequence[str] | None = None,
    cap_usd: float | None = None,
    decider_ids: Sequence[str] | None = None,
    parallel: int | None = None,
) -> dict[str, Any]:
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_addon_allowed,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        stamp_v3_spend,
    )
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.engine.proxy_v3 import is_billing_error_exception
    from memory_bench.engine.run import check_opencode_binary_version
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.scoring.predictions import load_table_rows_from_tree
    from memory_bench.tracks.chat_agent.prompts import parse_reply
    from memory_bench.tracks.chat_agent.prompts_v3 import (
        CONFIDENCE_ACTION_SCHEMA,
        build_b_messages,
        build_c2_messages,
        parse_confidence_reply,
    )
    from memory_bench.tracks.chat_agent.schema import CHAT_ACTION_SCHEMA

    if addon not in ("B", "C2"):
        raise ValueError(f"addon must be 'B' or 'C2', got {addon!r}")
    spend_plan = assert_addon_allowed(results_v3_root, addon)

    use_systems = tuple(systems) if systems is not None else (ADDON_B_SYSTEMS if addon == "B" else ADDON_C2_SYSTEMS)
    repeats = (1, 2, 3) if addon == "B" else (1,)
    prompt_label = "addon_b_partial_view_no_confidence" if addon == "B" else "prompt v1 + confidence field"

    cases = list(read_jsonl(cases_path))
    views, _missing_views = _load_stored_views_for_cases(
        cases, use_systems, shared_views_root=shared_views_root, table_root=table_root
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    all_rows: list[dict[str, Any]] = []
    stopped_by_cap = False
    write_lock = threading.Lock()
    d_ids = list(decider_ids or DECIDER_CONFIGS.keys())

    for did in d_ids:
        cfg_rel, def_par = DECIDER_CONFIGS[did]
        use_par = min(parallel if parallel is not None else def_par, def_par)
        d_dir = out_dir / did
        d_dir.mkdir(parents=True, exist_ok=True)
        cache_path = d_dir / "cache" / f"addon_{addon.lower()}_{did}.sqlite"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(cache_path, repo_root=REPO_ROOT)

        eff_cap, _prior, remaining = shared_v3_cap_usd(results_v3_root, run_dir=d_dir, cap_override_usd=cap_usd)
        m_path = d_dir / F.METRICS
        existing: dict[tuple[str, str, int], dict[str, Any]] = {}
        if m_path.is_file():
            for raw in m_path.read_text(encoding="utf-8").splitlines():
                if raw.strip():
                    r = json.loads(raw)
                    existing[(str(r["system"]), str(r["case_id"]), int(r.get("repeat") or 1))] = r

        work = [
            (sys_slug, c, rep)
            for sys_slug in use_systems
            for c in cases
            for rep in repeats
            if (sys_slug, c.case_id, rep) not in existing
        ]
        with Gateway(cache_path, cap_usd=remaining, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            snap = _decider_snapshot(dec, cfg_rel)
            oc_ver = check_opencode_binary_version(dec)
            if oc_ver is not None:
                snap["opencode_binary_version"] = oc_ver

            def _do_item(item: tuple[str, Any, int]) -> dict[str, Any]:
                sys_slug, c, rep = item
                vtxt = views.get((sys_slug, c.case_id), "")
                inp = DecisionInput(
                    case_id=c.case_id,
                    query_text=c.query_text,
                    records_text=vtxt,
                    record_ids=[],
                    repeat=rep,
                    track="chat_agent",
                )
                msgs = build_b_messages(inp) if addon == "B" else build_c2_messages(inp)
                raw_txt, _ = _send_loaded_decider_via_gateway(
                    dec,
                    gw,
                    msgs,
                    key_fields={
                        "addon": addon,
                        "system": sys_slug,
                        "case_id": c.case_id,
                        "prompt": prompt_label,
                        "repeat": rep,
                    },
                    repeat=rep,
                    response_schema=CHAT_ACTION_SCHEMA if addon == "B" else CONFIDENCE_ACTION_SCHEMA,
                )
                if addon == "B":
                    act = parse_reply(raw_txt)
                    conf = None
                else:
                    parsed_c2 = parse_confidence_reply(raw_txt)
                    act = parsed_c2["action"] if parsed_c2 is not None else "PARSE_ERROR"
                    conf = parsed_c2["confidence"] if parsed_c2 is not None else None
                return {
                    "case_id": c.case_id,
                    "mechanism": c.mechanism,
                    "a_star": c.a_star,
                    "decider": did,
                    "system": sys_slug,
                    "kind": "gate" if sys_slug == "full" else "view",
                    "repeat": rep,
                    "prompt_provenance": prompt_label,
                    "action": act,
                    "confidence": conf,
                }

            run_err: str | None = None
            halted_billing = False
            try:
                if use_par <= 1:
                    for item in work:
                        row = _do_item(item)
                        F.append_jsonl(m_path, [row])
                        existing[(row["system"], row["case_id"], row["repeat"])] = row
                else:
                    with ThreadPoolExecutor(max_workers=use_par, thread_name_prefix=f"add-{addon.lower()}-{did[:6]}") as ex:
                        futs = {ex.submit(_do_item, item): item for item in work}
                        for fut in as_completed(futs):
                            row = fut.result()
                            with write_lock:
                                F.append_jsonl(m_path, [row])
                                existing[(row["system"], row["case_id"], row["repeat"])] = row
            except CapReached:
                stopped_by_cap = True
            except BaseException as exc:
                halted_billing = is_billing_error_exception(exc)
                run_err = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                F.write_json(d_dir / F.SPEND, stamp_v3_spend(gw.spend(), run_cap_usd=eff_cap))
                F.write_json(d_dir / F.MANIFEST, {
                    "run_id": f"v3-addon-{addon.lower()}-{did}",
                    "ledger": V3_LEDGER,
                    "prompt_provenance": prompt_label,
                    "state": (
                        "stopped_at_cap"
                        if stopped_by_cap
                        else ("halted_billing" if halted_billing else ("failed" if run_err else "complete"))
                    ),
                    "error": run_err,
                    "snapshot": snap,
                })
        all_rows.extend(existing.values())
        if stopped_by_cap:
            break

    summary: dict[str, Any] = {
        "schema": f"memory_bench.v3_addon_{addon.lower()}/1",
        "addon": addon,
        "prompt_provenance": prompt_label,
        "spend_plan": spend_plan,
        "systems": list(use_systems),
        "repeats": len(repeats),
        "n_rows": len(all_rows),
        "stopped_by_cap": stopped_by_cap,
    }
    if addon == "C2":
        by_sys: dict[str, Any] = {}
        for sys_slug in use_systems:
            sub = [r for r in all_rows if r["system"] == sys_slug]
            if sub:
                by_sys[sys_slug] = sweep_confidence_thresholds(sub)
        summary["threshold_sweeps"] = by_sys
        if primary_build1_root is not None and primary_build1_root.exists():
            summary["paired_action_diff_vs_primary_r1"] = compare_c2_vs_primary_r1(
                all_rows, load_table_rows_from_tree(primary_build1_root)
            )
    F.write_json(out_dir / f"addon_{addon.lower()}_summary.json", summary)
    return summary


def run_dry_run_cap_zero(*, out_root: Path, n_cases: int = 2) -> dict[str, Any]:
    """Verify Add-on A, B, and C2 all refuse calls cleanly at cap_usd=0.0 + C1 runs offline at $0."""
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine.ledger_v4 import assert_v3_isolated_cache
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2
    from memory_bench.tracks.chat_agent.prompts_v3 import (
        CONFIDENCE_ACTION_SCHEMA,
        build_b_messages,
        build_c2_messages,
        build_qa_messages,
        qa_schema_for,
    )
    from memory_bench.tracks.chat_agent.questions import generate_qa_dataset
    from memory_bench.tracks.chat_agent.schema import CHAT_ACTION_SCHEMA

    cases = generate_chat_cases_v2(split="build_1", seed=2026112803, n=n_cases)
    qs = generate_qa_dataset(cases)
    out_root.mkdir(parents=True, exist_ok=True)
    refused = cached = live = 0
    for did, (cfg_rel, _) in DECIDER_CONFIGS.items():
        d_dir = out_root / did
        d_dir.mkdir(parents=True, exist_ok=True)
        cp = d_dir / "cache" / f"dry0_addon_{did}.sqlite"
        cp.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(cp, allow_root=out_root)
        with Gateway(cp, cap_usd=0.0, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            for c in cases:
                inp = DecisionInput(
                    case_id=c.case_id,
                    query_text=c.query_text,
                    records_text="[dry0]",
                    record_ids=[],
                    repeat=1,
                    track="chat_agent",
                )
                for tag, msgs, rschema in (
                    ("B", build_b_messages(inp), CHAT_ACTION_SCHEMA),
                    ("C2", build_c2_messages(inp), CONFIDENCE_ACTION_SCHEMA),
                ):
                    try:
                        _send_loaded_decider_via_gateway(
                            dec,
                            gw,
                            msgs,
                            key_fields={"addon": tag, "case_id": c.case_id},
                            response_schema=rschema,
                        )
                    except CapReached:
                        refused += 1
                    else:
                        raise RuntimeError(f"Addon {tag} for {did} did NOT refuse at cap_usd=0.0")
            if qs:
                try:
                    _send_loaded_decider_via_gateway(
                        dec,
                        gw,
                        build_qa_messages(qs[0], "[dry0]"),
                        key_fields={"addon": "A", "qid": qs[0]["question_id"]},
                        response_schema=qa_schema_for(qs[0]),
                    )
                except CapReached:
                    refused += 1
                else:
                    raise RuntimeError(f"Addon A for {did} did NOT refuse at cap_usd=0.0")
            sp = gw.spend()
            cached += int(sp.get("cached_calls", 0))
            live += int(sp.get("calls", 0)) - int(sp.get("cached_calls", 0))
    return {"refused": refused, "cached": cached, "live": live, "usd": 0.0}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Study 3 Add-ons A, B, C1, C2 runner (ledger v3)")
    parser.add_argument("--addon", choices=["A", "B", "C1", "C2"])
    parser.add_argument("--pilot", action="store_true", help="For Add-on A pilot (50 cases -> 70 questions)")
    parser.add_argument("--cases", default=BUILD1_CASES_PATH)
    parser.add_argument("--build1-root", default="results/v3/table/chat_agent")
    parser.add_argument("--shared-views-root", default="results/v3/table/chat_agent/_shared_views")
    parser.add_argument("--out-dir", default=ADDONS_ROOT)
    parser.add_argument("--cap-usd", type=float, default=None)
    parser.add_argument("--decider", default=None, help="Optional comma-separated decider filter")
    parser.add_argument("--parallel", type=int, default=None)
    parser.add_argument("--dry-run-cap-zero", action="store_true")
    parser.add_argument("--out-root", default="/tmp/r17a-dry-addons")
    parser.add_argument("--n-cases", type=int, default=2)
    args = parser.parse_args(argv)

    dec_filter = [d.strip() for d in args.decider.split(",") if d.strip()] if args.decider else None

    if args.dry_run_cap_zero:
        res = run_dry_run_cap_zero(out_root=Path(args.out_root), n_cases=args.n_cases)
        print(json.dumps(res, indent=2), flush=True)
        return 0
    if args.addon == "C1":
        res = run_addon_c1(build1_root=_repo_rel(args.build1_root), out_path=_repo_rel(args.out_dir) / "c1_risk_coverage.json")
        print(json.dumps({"schema": res["schema"], "systems": list(res["systems"].keys()), "cost_usd": 0.0}, indent=2), flush=True)
        return 0
    if args.addon == "A":
        sub = "addon_a_pilot" if args.pilot else "addon_a"
        try:
            res = run_addon_a(
                cases_path=_repo_rel(args.cases),
                shared_views_root=_repo_rel(args.shared_views_root),
                out_dir=_repo_rel(args.out_dir) / sub,
                results_v3_root=_repo_rel(RESULTS_V3_ROOT),
                table_root=_repo_rel(args.build1_root),
                primary_build1_root=_repo_rel(args.build1_root),
                pilot=args.pilot,
                cap_usd=args.cap_usd,
                decider_ids=dec_filter,
                parallel=args.parallel,
            )
        except BaseException as exc:
            from memory_bench.engine.proxy_v3 import is_billing_error_exception

            if is_billing_error_exception(exc):
                print(json.dumps({"state": "halted_billing", "error": f"{type(exc).__name__}: {exc}"}, indent=2), flush=True)
                return 4
            raise
        print(json.dumps({k: v for k, v in res.items() if k != "summary"} | {"n_cells": len(res["summary"]["cells"])}, indent=2), flush=True)
        return 0
    if args.addon in ("B", "C2"):
        try:
            res = run_addon_b_or_c2(
                args.addon,
                cases_path=_repo_rel(args.cases),
                shared_views_root=_repo_rel(args.shared_views_root),
                out_dir=_repo_rel(args.out_dir) / f"addon_{args.addon.lower()}",
                results_v3_root=_repo_rel(RESULTS_V3_ROOT),
                table_root=_repo_rel(args.build1_root),
                primary_build1_root=_repo_rel(args.build1_root) if args.addon == "C2" else None,
                cap_usd=args.cap_usd,
                decider_ids=dec_filter,
                parallel=args.parallel,
            )
        except BaseException as exc:
            from memory_bench.engine.proxy_v3 import is_billing_error_exception

            if is_billing_error_exception(exc):
                print(json.dumps({"state": "halted_billing", "error": f"{type(exc).__name__}: {exc}"}, indent=2), flush=True)
                return 4
            raise
        print(json.dumps(res, indent=2), flush=True)
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
