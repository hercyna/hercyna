#!/usr/bin/env python3
"""Study 3 dev-A template audit and dev-B gate runner (Spec section 1 & Step 1, $0 offline + live modes).

Usage examples:
  # Offline $0: generate dev-A (300) and dev-B (72) JSONL files and check generator coverage
  .venv/bin/python scripts/v3_dev_audit.py --generate-dev

  # Draw dev-A seed via secrets, log to results/v3/seed_draws.jsonl, write data/v3/chat_agent/dev_a_cases.jsonl
  .venv/bin/python scripts/v3_dev_audit.py --draw-dev-a

  # Offline $0: cap-0 dry run of dev-A/dev-B runners
  .venv/bin/python scripts/v3_dev_audit.py --dry-run-cap-zero --out-root /tmp/v3-dev-dry0

  # Live (Part B, requires Helm approval): run 5-decider audit on dev-A
  .venv/bin/python scripts/v3_dev_audit.py --audit-dev-a

  # Live (Part B ONLY after Step 1 freeze): run 5-decider full+empty gate on dev-B
  .venv/bin/python scripts/v3_dev_audit.py --gate-dev-b
"""

from __future__ import annotations

import argparse
import json
import secrets
import shutil
import subprocess
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

RESULTS_V3_ROOT = "results/v3"
DEV_A_CASES_PATH = "data/v3/chat_agent/dev_a_cases.jsonl"
DEV_B_CASES_PATH = "data/v3/chat_agent/dev_b_cases.jsonl"
DEV_A_SEED = 2026112801
DEV_B_SEED = 2026112802

DECIDER_CONFIGS: dict[str, tuple[str, int]] = {
    "haiku-5-5": ("configs/v3/deciders/haiku-5-5.json", 8),
    "opencode-deepseek-v4.1-flash": ("configs/v3/deciders/opencode-deepseek-v4.1-flash.json", 4),
    "opencode-glm-5.3-flash": ("configs/v3/deciders/opencode-glm-5.3-flash.json", 4),
    "opencode-minimax-m3": ("configs/v3/deciders/opencode-minimax-m3.json", 4),
    "opencode-qwen3.8-flash": ("configs/v3/deciders/opencode-qwen3.8-flash.json", 4),
}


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


def collect_decider_snapshot(cfg_rel: str | Path) -> dict[str, Any]:
    cfg = json.loads(_repo_rel(cfg_rel).read_text(encoding="utf-8"))
    return {
        "model_id": cfg.get("model"),
        "snapshot_date": cfg.get("snapshot_date"),
        "transport": cfg.get("transport"),
        "opencode_version": _detect_opencode_version() if cfg.get("transport") == "opencode_cli" else None,
        "config_path": str(cfg_rel),
    }


def sample_dev_b_gate_72(
    cases_300: Sequence[Any],
    *,
    seed: int = DEV_B_SEED,
) -> list[Any]:
    """Deterministically sample exact 2 cases per `(mechanism, slot)` pair = 72 cases."""
    import random

    by_pair: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for c in cases_300:
        slot = str((c.metadata or {}).get("slot") or (c.knobs or {}).get("slot") or "")
        by_pair[(str(c.mechanism), slot)].append(c)
    if len(by_pair) != 36:
        raise RuntimeError(f"expected 36 (mechanism, slot) pairs in dev-B pool, got {len(by_pair)}")

    rng = random.Random(seed)
    chosen: list[Any] = []
    for key in sorted(by_pair.keys()):
        pool = sorted(by_pair[key], key=lambda c: c.case_id)
        if len(pool) < 2:
            raise RuntimeError(f"pair {key} has fewer than 2 cases ({len(pool)})")
        rng.shuffle(pool)
        chosen.extend(pool[:2])

    order = {c.case_id: idx for idx, c in enumerate(cases_300)}
    chosen.sort(key=lambda c: order[c.case_id])
    return chosen


def draw_seed(split: str, *, log_path: str | Path = "results/v3/seed_draws.jsonl") -> int:
    """Draw a cryptographic seed via `secrets` and log timestamp + git HEAD."""
    seed = int(secrets.randbits(31))
    git_head = "unknown"
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            git_head = proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    row = {
        "split": split,
        "seed": seed,
        "drawn_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_head": git_head,
    }
    lp = _repo_rel(log_path)
    lp.parent.mkdir(parents=True, exist_ok=True)
    with lp.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
    return seed


def draw_and_generate_dev_a(
    *,
    dev_a_path: str | Path = DEV_A_CASES_PATH,
    seed_log_path: str | Path = "results/v3/seed_draws.jsonl",
    n: int = 300,
) -> dict[str, Any]:
    """Draw a fresh `dev_a` seed via `secrets`, log it, generate 300 cases, and verify coverage."""
    from memory_bench.cases.schema import write_jsonl
    from memory_bench.tracks.chat_agent.generator_v2 import (
        generate_chat_cases_v2,
        verify_case_coverage,
    )

    seed = draw_seed("dev_a", log_path=seed_log_path)
    cases = generate_chat_cases_v2(split="dev_a", seed=seed, n=n)
    bad = [(c.case_id, verify_case_coverage(c)) for c in cases]
    bad = [(cid, iss) for cid, iss in bad if iss]
    if bad:
        raise RuntimeError(f"dev-A coverage validation failed on {len(bad)} cases: {bad[:3]}")
    out = _repo_rel(dev_a_path)
    write_jsonl(out, cases)
    return {"split": "dev_a", "seed": seed, "n_cases": len(cases), "bad_coverage": 0, "path": out.as_posix()}


def generate_dev_splits(
    *,
    dev_a_path: str | Path = DEV_A_CASES_PATH,
    dev_b_path: str | Path = DEV_B_CASES_PATH,
    dev_a_seed: int = DEV_A_SEED,
    dev_b_seed: int = DEV_B_SEED,
    dev_a_n: int = 300,
    dev_b_pool_n: int = 300,
) -> dict[str, Any]:
    """Generate 300 dev-A cases and 72 balanced dev-B gate cases (6x6x2) via `generator_v2`."""
    from memory_bench.cases.schema import write_jsonl
    from memory_bench.tracks.chat_agent.generator_v2 import (
        generate_chat_cases_v2,
        verify_case_coverage,
    )

    dev_a = generate_chat_cases_v2(split="dev_a", seed=dev_a_seed, n=dev_a_n)
    dev_b_pool = generate_chat_cases_v2(split="dev_b", seed=dev_b_seed, n=dev_b_pool_n)
    dev_b = sample_dev_b_gate_72(dev_b_pool, seed=dev_b_seed)

    issues_a = [(c.case_id, verify_case_coverage(c)) for c in dev_a]
    issues_b = [(c.case_id, verify_case_coverage(c)) for c in dev_b]
    bad_a = [(cid, iss) for cid, iss in issues_a if iss]
    bad_b = [(cid, iss) for cid, iss in issues_b if iss]
    if bad_a or bad_b:
        raise RuntimeError(f"Coverage validation failed: dev_a_bad={len(bad_a)} dev_b_bad={len(bad_b)}")

    pa = _repo_rel(dev_a_path)
    pb = _repo_rel(dev_b_path)
    write_jsonl(pa, dev_a)
    write_jsonl(pb, dev_b)
    return {
        "dev_a_path": pa.as_posix(),
        "dev_a_n": len(dev_a),
        "dev_a_bad": len(bad_a),
        "dev_b_path": pb.as_posix(),
        "dev_b_n": len(dev_b),
        "dev_b_bad": len(bad_b),
    }


def analyze_dev_a_audit(
    cases: Sequence[Any],
    rows_by_decider: Mapping[str, Mapping[str, str]],
    *,
    min_agreeing_deciders: int = 4,
    min_cases_flagged: int = 2,
) -> dict[str, Any]:
    """Flag any template where >=4/5 deciders disagree with the oracle on >=2 cases.

    Per Spec section 1b & Brief Part B.2:
    `disagreeing_deciders = count(act != a_star)` >= 4 on a case;
    flag template `(mechanism, slot, subkind)` when count(flagged cases) >= 2.
    Also records plurality wrong action and single-case >=4/5 disagreements for inspection.
    """
    deciders = sorted(rows_by_decider.keys())
    per_case: list[dict[str, Any]] = []
    by_template: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)

    per_dec_tot: dict[str, int] = defaultdict(int)
    per_dec_ok: dict[str, int] = defaultdict(int)
    per_dec_mech_tot: dict[tuple[str, str], int] = defaultdict(int)
    per_dec_mech_ok: dict[tuple[str, str], int] = defaultdict(int)

    for c in cases:
        cid = c.case_id
        actions = {d: rows_by_decider[d].get(cid) for d in deciders}
        wrong_counts: dict[str, int] = defaultdict(int)
        n_disagree = 0
        for d, act in actions.items():
            if act is None:
                continue
            per_dec_tot[d] += 1
            per_dec_mech_tot[(d, c.mechanism)] += 1
            if act == c.a_star:
                per_dec_ok[d] += 1
                per_dec_mech_ok[(d, c.mechanism)] += 1
            else:
                n_disagree += 1
                wrong_counts[act] += 1

        top_wrong_action = None
        top_wrong_count = 0
        if wrong_counts:
            top_wrong_action, top_wrong_count = max(wrong_counts.items(), key=lambda kv: (kv[1], kv[0]))

        slot = str((c.metadata or {}).get("slot") or (c.knobs or {}).get("slot") or "unknown")
        subkind = str((c.metadata or {}).get("subkind") or (c.metadata or {}).get("template_id") or c.mechanism)
        consensus_wrong = n_disagree >= min_agreeing_deciders
        rec = {
            "case_id": cid,
            "mechanism": c.mechanism,
            "target_slot": slot,
            "template_key": f"{c.mechanism}:{slot}:{subkind}",
            "a_star": c.a_star,
            "decider_actions": actions,
            "n_disagreeing_deciders": n_disagree,
            "top_wrong_action": top_wrong_action,
            "agreeing_wrong_deciders": top_wrong_count,
            "consensus_wrong": consensus_wrong,
        }
        per_case.append(rec)
        if consensus_wrong:
            by_template[(c.mechanism, slot, subkind)].append(rec)

    flagged_templates: list[dict[str, Any]] = []
    single_case_consensus_wrongs: list[dict[str, Any]] = []
    for (mech, slot, subkind), items in sorted(by_template.items()):
        entry = {
            "mechanism": mech,
            "target_slot": slot,
            "subkind": subkind,
            "n_consensus_wrong_cases": len(items),
            "case_ids": [x["case_id"] for x in items],
            "cases": items,
        }
        if len(items) >= min_cases_flagged:
            flagged_templates.append(entry)
        else:
            single_case_consensus_wrongs.append(entry)

    per_dec_acc: dict[str, Any] = {}
    for d in deciders:
        tot = per_dec_tot[d]
        by_m = {}
        for (_d, m) in sorted(k for k in per_dec_mech_tot if k[0] == d):
            mt = per_dec_mech_tot[(d, m)]
            by_m[m] = round(per_dec_mech_ok[(d, m)] / mt, 6) if mt else None
        per_dec_acc[d] = {
            "n_cases": tot,
            "correct": per_dec_ok[d],
            "overall_accuracy": round(per_dec_ok[d] / tot, 6) if tot else None,
            "by_mechanism": by_m,
        }

    return {
        "schema": "memory_bench.v3_dev_a_audit/1",
        "n_cases": len(cases),
        "n_deciders": len(deciders),
        "deciders": deciders,
        "min_agreeing_deciders": min_agreeing_deciders,
        "min_cases_flagged": min_cases_flagged,
        "n_consensus_wrong_cases": sum(1 for r in per_case if r["consensus_wrong"]),
        "per_decider_accuracy": per_dec_acc,
        "flagged_templates": flagged_templates,
        "single_case_consensus_wrongs": single_case_consensus_wrongs,
        "ok": len(flagged_templates) == 0,
        "cases": per_case,
    }


def run_dev_a_audit(
    *,
    cases_path: str | Path = DEV_A_CASES_PATH,
    out_dir: str | Path = "results/v3/dev_a",
    results_v3_root: str | Path = RESULTS_V3_ROOT,
    cap_usd: float | None = None,
    decider_ids: Sequence[str] | None = None,
    parallel: int | None = None,
) -> dict[str, Any]:
    """Run all 5 deciders on the FULL view of dev-A and evaluate template consensus errors."""
    from memory_bench.adapters import get_adapter
    from memory_bench.adapters.base import enforce_budget, records_of
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        stamp_v3_spend,
    )
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.engine.proxy_v3 import is_billing_error_exception
    from memory_bench.engine.run import check_opencode_binary_version
    from memory_bench.gateway import CapReached, Gateway

    c_path = _repo_rel(cases_path)
    cases = list(read_jsonl(c_path))
    out = _repo_rel(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    v3_root = _repo_rel(results_v3_root)
    full = get_adapter("full")

    full_views: dict[str, Any] = {}
    for c in cases:
        full.reset(c.case_id)
        full.ingest(records_of(c))
        full_views[c.case_id] = enforce_budget(full.retrieve(c.query_text, 0), 0, reference=True)

    d_ids = list(decider_ids or DECIDER_CONFIGS.keys())
    rows_by_decider: dict[str, dict[str, str]] = {}
    stopped_by_cap = False
    write_lock = threading.Lock()

    for did in d_ids:
        cfg_rel, def_par = DECIDER_CONFIGS[did]
        use_par = min(parallel if parallel is not None else def_par, def_par)
        d_dir = out / did
        d_dir.mkdir(parents=True, exist_ok=True)
        cache_path = d_dir / "cache" / f"dev_a_{did}.sqlite"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(cache_path, repo_root=REPO_ROOT)

        eff_cap, _prior, remaining = shared_v3_cap_usd(v3_root, run_dir=d_dir, cap_override_usd=cap_usd)
        d_rows: dict[str, str] = {}
        m_path = d_dir / "metrics.jsonl"
        if m_path.is_file():
            for raw in m_path.read_text(encoding="utf-8").splitlines():
                if raw.strip():
                    r = json.loads(raw)
                    d_rows[r["case_id"]] = r["action"]

        snap = collect_decider_snapshot(cfg_rel)
        pending = [c for c in cases if c.case_id not in d_rows]
        print(f"[DEV-A] decider={did} pending={len(pending)}/{len(cases)} par={use_par} rem=${remaining:.4f}", flush=True)

        with Gateway(cache_path, cap_usd=remaining, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            oc_ver = check_opencode_binary_version(dec)
            if oc_ver is not None:
                snap["opencode_binary_version"] = oc_ver

            def _do_one(c: Any) -> dict[str, Any]:
                got = full_views[c.case_id]
                inp = DecisionInput(
                    case_id=c.case_id,
                    query_text=c.query_text,
                    records_text=got.text,
                    record_ids=list(got.record_ids),
                    repeat=1,
                    track=getattr(c, "track", "chat_agent"),
                )
                act = dec.decide(inp, context={"kind": "gate", "system": "full", "budget": None, "track": inp.track})
                return {
                    "case_id": c.case_id,
                    "decider": did,
                    "kind": "gate",
                    "system": "full",
                    "a_star": c.a_star,
                    "action": act,
                    "mechanism": c.mechanism,
                }

            done_cnt = len(d_rows)
            run_err: str | None = None
            halted_billing = False
            try:
                if use_par <= 1:
                    for c in pending:
                        row = _do_one(c)
                        F.append_jsonl(m_path, [row])
                        d_rows[c.case_id] = row["action"]
                        done_cnt += 1
                        if done_cnt % 50 == 0 or done_cnt == len(cases):
                            print(f"  [DEV-A] {did}: {done_cnt}/{len(cases)} usd=${gw.spent_usd():.4f}", flush=True)
                else:
                    with ThreadPoolExecutor(max_workers=use_par, thread_name_prefix=f"deva-{did[:8]}") as ex:
                        futs = {ex.submit(_do_one, c): c for c in pending}
                        for fut in as_completed(futs):
                            row = fut.result()
                            with write_lock:
                                F.append_jsonl(m_path, [row])
                                d_rows[row["case_id"]] = row["action"]
                                done_cnt += 1
                                if done_cnt % 50 == 0 or done_cnt == len(cases):
                                    print(f"  [DEV-A] {did}: {done_cnt}/{len(cases)} usd=${gw.spent_usd():.4f}", flush=True)
            except CapReached:
                stopped_by_cap = True
            except BaseException as exc:
                halted_billing = is_billing_error_exception(exc)
                run_err = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                sp = stamp_v3_spend(gw.spend(), run_cap_usd=remaining)
                F.write_json(d_dir / F.SPEND, sp)
                F.write_json(d_dir / F.MANIFEST, {
                    "run_id": f"v3-dev-a-{did}",
                    "ledger": V3_LEDGER,
                    "state": (
                        "halted_billing"
                        if halted_billing
                        else ("stopped_at_cap" if stopped_by_cap else ("failed" if run_err else "complete"))
                    ),
                    "error": run_err,
                    "cap_usd": eff_cap,
                    "snapshot": snap,
                })
        print(f"[DEV-A END] {did}: done={len(d_rows)}/{len(cases)} usd=${sp.get('total_usd', 0.0):.4f}", flush=True)
        rows_by_decider[did] = d_rows
        if stopped_by_cap:
            break

    report = analyze_dev_a_audit(cases, rows_by_decider)
    report["stopped_by_cap"] = stopped_by_cap
    F.write_json(out / "dev_a_audit.json", report)
    F.write_json(v3_root / "dev_a_audit.json", report)
    return report


def run_dev_b_gate(
    *,
    cases_path: str | Path = DEV_B_CASES_PATH,
    out_dir: str | Path = "results/v3/dev_b",
    results_v3_root: str | Path = RESULTS_V3_ROOT,
    cap_usd: float | None = None,
    decider_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run all 5 deciders on dev-B full view + empty view and check >=95% REQUEST_INFO gate."""
    from memory_bench.adapters import get_adapter
    from memory_bench.adapters.base import enforce_budget, records_of
    from memory_bench.cases.schema import read_jsonl
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine import files as F
    from memory_bench.engine.ledger_v4 import (
        V3_LEDGER,
        assert_v3_isolated_cache,
        shared_v3_cap_usd,
        stamp_v3_spend,
    )
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.engine.proxy_v3 import is_billing_error_exception
    from memory_bench.engine.run import check_opencode_binary_version
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.scoring.predictions import empty_view_gate_check

    c_path = _repo_rel(cases_path)
    cases = list(read_jsonl(c_path))
    out = _repo_rel(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    v3_root = _repo_rel(results_v3_root)
    full = get_adapter("full")
    empty = get_adapter("empty")

    d_ids = list(decider_ids or DECIDER_CONFIGS.keys())
    all_empty_rows: list[dict[str, Any]] = []
    per_decider: dict[str, Any] = {}
    stopped_by_cap = False

    for did in d_ids:
        cfg_rel, _ = DECIDER_CONFIGS[did]
        d_dir = out / did
        d_dir.mkdir(parents=True, exist_ok=True)
        cache_path = d_dir / "cache" / f"dev_b_{did}.sqlite"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        assert_v3_isolated_cache(cache_path, repo_root=REPO_ROOT)

        eff_cap, _prior, remaining = shared_v3_cap_usd(v3_root, run_dir=d_dir, cap_override_usd=cap_usd)
        m_path = d_dir / "metrics.jsonl"
        existing: dict[tuple[str, str], dict[str, Any]] = {}
        if m_path.is_file():
            for raw in m_path.read_text(encoding="utf-8").splitlines():
                if raw.strip():
                    r = json.loads(raw)
                    existing[(r["case_id"], r["system"])] = r

        snap = collect_decider_snapshot(cfg_rel)
        with Gateway(cache_path, cap_usd=remaining, run_dir=d_dir) as gw:
            dec = load_step5_decider(_repo_rel(cfg_rel), gw)
            oc_ver = check_opencode_binary_version(dec)
            if oc_ver is not None:
                snap["opencode_binary_version"] = oc_ver
            run_err: str | None = None
            halted_billing = False
            try:
                for c in cases:
                    for sys_name, ad, kind, bud in (
                        ("full", full, "gate", None),
                        ("empty", empty, "view", 1000),
                    ):
                        if (c.case_id, sys_name) in existing:
                            continue
                        ad.reset(c.case_id)
                        ad.ingest(records_of(c))
                        got = enforce_budget(ad.retrieve(c.query_text, bud or 0), bud or 0, reference=(sys_name == "full"))
                        inp = DecisionInput(
                            case_id=c.case_id,
                            query_text=c.query_text,
                            records_text=got.text,
                            record_ids=list(got.record_ids),
                            repeat=1,
                            track=getattr(c, "track", "chat_agent"),
                        )
                        act = dec.decide(inp, context={"kind": kind, "system": sys_name, "budget": bud, "track": inp.track})
                        row = {
                            "case_id": c.case_id,
                            "decider": did,
                            "kind": kind,
                            "system": sys_name,
                            "budget": bud,
                            "a_star": c.a_star,
                            "action": act,
                            "mechanism": c.mechanism,
                        }
                        F.append_jsonl(m_path, [row])
                        existing[(c.case_id, sys_name)] = row
            except CapReached:
                stopped_by_cap = True
            except BaseException as exc:
                halted_billing = is_billing_error_exception(exc)
                run_err = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                F.write_json(d_dir / F.SPEND, stamp_v3_spend(gw.spend(), run_cap_usd=remaining))
                F.write_json(d_dir / F.MANIFEST, {
                    "run_id": f"v3-dev-b-{did}",
                    "ledger": V3_LEDGER,
                    "state": (
                        "halted_billing"
                        if halted_billing
                        else ("stopped_at_cap" if stopped_by_cap else ("failed" if run_err else "complete"))
                    ),
                    "error": run_err,
                    "cap_usd": eff_cap,
                    "snapshot": snap,
                })

        full_rows = [r for (_cid, s), r in existing.items() if s == "full"]
        empty_rows = [r for (_cid, s), r in existing.items() if s == "empty"]
        all_empty_rows.extend(full_rows + empty_rows)
        empty_gate_full = empty_view_gate_check(full_rows + empty_rows) if empty_rows else {"passes": False, "deciders": {}}
        dec_empty_gate = (empty_gate_full.get("deciders") or {}).get(did, {"passes": False, "request_info_rate": None})

        from memory_bench.scoring.gates import validity_gate

        n_full = len(full_rows)
        overall_acc = (sum(1 for r in full_rows if r["action"] == r["a_star"]) / n_full) if n_full else None
        per_mech_acc: dict[str, float | None] = {}
        for m in sorted({str(r["mechanism"]) for r in full_rows}):
            mrows = [r for r in full_rows if r["mechanism"] == m]
            per_mech_acc[m] = sum(1 for r in mrows if r["action"] == r["a_star"]) / len(mrows)
        passes_dev_b_gate = validity_gate(overall_acc, per_mech_acc)
        per_decider[did] = {
            "n_full": n_full,
            "overall_accuracy": round(overall_acc, 6) if overall_acc is not None else None,
            "per_mechanism_accuracy": {k: round(v, 6) if v is not None else None for k, v in per_mech_acc.items()},
            "passes_validity_gate": passes_dev_b_gate,
            "empty_gate": dec_empty_gate,
            "passes": bool(passes_dev_b_gate and dec_empty_gate.get("passes")),
        }
        if stopped_by_cap:
            break

    overall_empty = empty_view_gate_check(all_empty_rows) if all_empty_rows else {"passes": False}
    passing_deciders = sorted(did for did, v in per_decider.items() if v.get("passes"))
    report = {
        "schema": "memory_bench.v3_dev_b_gate/1",
        "n_cases": len(cases),
        "stopped_by_cap": stopped_by_cap,
        "overall_empty_gate": overall_empty,
        "per_decider": per_decider,
        "passing_deciders": passing_deciders,
        "passes": len(passing_deciders) >= 3,
    }
    F.write_json(out / "dev_b_gate.json", report)
    F.write_json(v3_root / "dev_b_gates.json", report)
    return report


def run_dry_run_cap_zero(*, out_root: Path, n_cases: int = 2) -> dict[str, Any]:
    """Verify cap_usd=0.0 refuses every decider call on dev-A/dev-B without hitting live APIs."""
    from memory_bench.deciders.base import DecisionInput
    from memory_bench.engine.ledger_v4 import assert_v3_isolated_cache
    from memory_bench.engine.opencode_meter import load_step5_decider
    from memory_bench.gateway import CapReached, Gateway
    from memory_bench.tracks.chat_agent.generator_v2 import generate_chat_cases_v2

    cases = generate_chat_cases_v2(split="dev_a", seed=DEV_A_SEED, n=n_cases)
    out_root.mkdir(parents=True, exist_ok=True)
    refused = cached = live = 0
    for did, (cfg_rel, _) in DECIDER_CONFIGS.items():
        d_dir = out_root / did
        d_dir.mkdir(parents=True, exist_ok=True)
        cp = d_dir / "cache" / f"dry0_{did}.sqlite"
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
                try:
                    dec.decide(inp, context={"kind": "gate", "system": "full", "budget": None, "track": "chat_agent"})
                except CapReached:
                    refused += 1
                else:
                    raise RuntimeError(f"decider {did} did not refuse at cap_usd=0.0")
            sp = gw.spend()
            cached += int(sp.get("cached_calls", 0))
            live += int(sp.get("calls", 0)) - int(sp.get("cached_calls", 0))
    return {"refused": refused, "cached": cached, "live": live, "usd": 0.0}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Study 3 dev-A audit & dev-B gate runner")
    parser.add_argument("--generate-dev", action="store_true")
    parser.add_argument("--draw-dev-a", action="store_true")
    parser.add_argument("--audit-dev-a", action="store_true")
    parser.add_argument("--gate-dev-b", action="store_true")
    parser.add_argument("--dry-run-cap-zero", action="store_true")
    parser.add_argument("--decider", default=None, help="Optional comma-separated decider filter")
    parser.add_argument("--parallel", type=int, default=None)
    parser.add_argument("--out-root", default="/tmp/v3-dev-dry0")
    parser.add_argument("--n-cases", type=int, default=2)
    parser.add_argument("--cap-usd", type=float, default=None)
    args = parser.parse_args(argv)

    dec_filter = [d.strip() for d in args.decider.split(",") if d.strip()] if args.decider else None

    if args.dry_run_cap_zero:
        res = run_dry_run_cap_zero(out_root=Path(args.out_root), n_cases=args.n_cases)
        print(json.dumps(res, indent=2), flush=True)
        return 0
    if args.draw_dev_a:
        res = draw_and_generate_dev_a()
        print(json.dumps(res, indent=2), flush=True)
        return 0
    if args.generate_dev:
        res = generate_dev_splits()
        print(json.dumps(res, indent=2), flush=True)
        return 0
    if args.audit_dev_a:
        try:
            res = run_dev_a_audit(cap_usd=args.cap_usd, decider_ids=dec_filter, parallel=args.parallel)
        except BaseException as exc:
            from memory_bench.engine.proxy_v3 import is_billing_error_exception

            if is_billing_error_exception(exc):
                print(json.dumps({"state": "halted_billing", "error": f"{type(exc).__name__}: {exc}"}, indent=2), flush=True)
                return 4
            raise
        print(json.dumps({k: v for k, v in res.items() if k != "cases"}, indent=2), flush=True)
        return 0 if res.get("ok") else 2
    if args.gate_dev_b:
        try:
            res = run_dev_b_gate(cap_usd=args.cap_usd, decider_ids=dec_filter)
        except BaseException as exc:
            from memory_bench.engine.proxy_v3 import is_billing_error_exception

            if is_billing_error_exception(exc):
                print(json.dumps({"state": "halted_billing", "error": f"{type(exc).__name__}: {exc}"}, indent=2), flush=True)
                return 4
            raise
        print(json.dumps(res, indent=2), flush=True)
        return 0 if res.get("passes") else 2
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
