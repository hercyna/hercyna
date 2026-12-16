"""Round 16 (A6) offline tests for Study 2 dual-ingest subset, pass-2 isolation, verify, and analysis."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from memory_bench.adapters.base import Retrieved
from memory_bench.cases.schema import read_jsonl
from memory_bench.deciders.base import Decider
from memory_bench.engine import files as F
from memory_bench.engine.freeze import check_protocol, load_protocol
from memory_bench.gateway import CapReached, Gateway
from memory_bench.gateway.proxy import ProductProxy
from memory_bench.scoring import summarise
from memory_bench.scoring.chow import chow_summary
from memory_bench.scoring.roi import compute_roi
from memory_bench.submit.pack import pack
from memory_bench.submit.verify import verify

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = REPO_ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_r16_subset_draw_is_deterministic_with_exact_strata_and_table_order():
    mod = _load_script("draw_dual_ingest_subset.py")
    cases_path = REPO_ROOT / "data" / "v2" / "chat_agent" / "table_cases.jsonl"
    excused_path = REPO_ROOT / "configs" / "v2" / "excused_ingest_errors.json"
    cfg_file = REPO_ROOT / "configs" / "v2" / "dual_ingest.json"
    assert cfg_file.is_file()

    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    rebuilt = mod.build_dual_ingest_config(
        seed=int(saved["seed"]),
        cases_path=cases_path,
        excused_path=excused_path,
    )
    assert rebuilt == saved
    assert saved["subset_size"] == 60
    assert saved["strata_counts"] == {"H0": 30, "H1": 6, "H2": 6, "H3": 6, "HU1": 6, "HU2": 6}
    for mech, expected_n in saved["strata_counts"].items():
        assert len(saved["subset_by_stratum"][mech]) == expected_n

    # Verify table file order preserved
    all_ids = [c.case_id for c in read_jsonl(cases_path)]
    pos = {cid: i for i, cid in enumerate(all_ids)}
    indices = [pos[cid] for cid in saved["subset_case_ids"]]
    assert indices == sorted(indices)
    assert len(set(saved["subset_case_ids"])) == 60

    # seed_draws.jsonl has matching dual_ingest_subset record
    draws_path = REPO_ROOT / "results" / "v2" / "seed_draws.jsonl"
    if draws_path.is_file():
        draws = [json.loads(line) for line in draws_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        matching = [d for d in draws if d.get("purpose") == "dual_ingest_subset" and d.get("seed") == saved["seed"]]
        assert len(matching) >= 1


class _FixedDecider:
    id = "haiku-5-5"
    version = "test"
    model = "claude-haiku-5-5"
    prompt_version = "v1"
    params = {"max_tokens": 500}

    def __init__(self, action: str = "REQUEST_INFO"):
        self._action = action

    def decide(self, inp, context=None):
        return self._action


def test_r16_pass2_rows_view_only_headline_isolation_and_verify_pack(tmp_path):
    mod = _load_script("run_dual_ingest.py")
    cases_all = list(read_jsonl(REPO_ROOT / "data" / "v2" / "chat_agent" / "table_cases.jsonl"))[:4]
    budgets = [1000]
    repeats = 2
    decider = _FixedDecider("REQUEST_INFO")

    # Build a synthetic pass-1 complete run directory for 4 cases
    p1_dir = tmp_path / "pass1_run"
    p1_dir.mkdir(parents=True)
    pass1_rows: list[dict] = []
    for c in cases_all:
        pass1_rows.append({
            "case_id": c.case_id, "track": "chat_agent", "mode": "blind_adapter", "eval_mode": "mode_a",
            "decider": decider.id, "kind": "gate", "system": "full", "config_label": "default",
            "budget": None, "ingest_pass": 1, "repeat": 0, "mechanism": c.mechanism, "a_star": c.a_star,
            "action": c.a_star, "view_tokens": 100, "view_units": 1, "view_sha256": F.sha256_text("full"),
        })
        for rep in range(1, repeats + 1):
            pass1_rows.append({
                "case_id": c.case_id, "track": "chat_agent", "mode": "blind_adapter", "eval_mode": "mode_a",
                "decider": decider.id, "kind": "floor", "system": "full", "config_label": "default",
                "budget": None, "ingest_pass": 1, "repeat": rep, "mechanism": c.mechanism, "a_star": c.a_star,
                "action": c.a_star, "view_tokens": 100, "view_units": 1, "view_sha256": F.sha256_text("full"),
            })
            pass1_rows.append({
                "case_id": c.case_id, "track": "chat_agent", "mode": "blind_adapter", "eval_mode": "mode_a",
                "decider": decider.id, "kind": "view", "system": "mem0", "config_label": "k25",
                "budget": 1000, "ingest_pass": 1, "repeat": rep, "mechanism": c.mechanism, "a_star": c.a_star,
                "action": "REQUEST_INFO", "view_tokens": 10, "view_units": 1, "view_sha256": F.sha256_text("p1"),
            })

    summary_pass1 = {**summarise(pass1_rows, seed=11, reps=50), "grade": "exploratory"}
    chow_p1 = chow_summary(pass1_rows, seed=11, reps=50, exploratory=True)
    roi_p1 = compute_roi(pass1_rows, seed=11, reps=50, exploratory=True)

    # Emit pass-2 rows using run_pass2_decider_on_views on 2 of the 4 cases
    stored_views = {
        c.case_id: {"case_id": c.case_id, "text": f"pass2 view for {c.case_id}", "units": [f"u-{c.case_id}"], "record_ids": []}
        for c in cases_all[:2]
    }
    p2_dir = tmp_path / "pass2_run"
    ad_entry = {"name": "mem0", "product_version": "1.0", "config_label": "k25", "config_sha256": "a" * 64}
    with Gateway(tmp_path / "gw.sqlite", cap_usd=1.0) as gw:
        manifest_p2 = mod.run_pass2_decider_on_views(
            cases=cases_all[:2],
            stored_views=stored_views,
            decider=decider,
            adapter_entry=ad_entry,
            gateway=gw,
            out_dir=p2_dir,
            budget=1000,
            repeats=repeats,
            parallel=1,
            study_cap_usd=8.0,
        )
    assert manifest_p2["state"] == "complete"
    assert manifest_p2["ingest_pass"] == 2
    p2_rows = F.read_metrics(p2_dir / F.METRICS)
    assert len(p2_rows) == 2 * repeats
    assert all(r["kind"] == "view" and r["ingest_pass"] == 2 for r in p2_rows)

    # Headline scorers must ignore pass-2 rows and stay byte-identical
    combined_rows = pass1_rows + p2_rows
    summary_with_p2 = {**summarise(combined_rows, seed=11, reps=50), "grade": "exploratory"}
    assert F.dumps_json(summary_with_p2) == F.dumps_json(summary_pass1)
    assert chow_summary(combined_rows, seed=11, reps=50, exploratory=True) == chow_p1
    assert compute_roi(combined_rows, seed=11, reps=50, exploratory=True) == roi_p1

    # bench verify accepts an exploratory mock pack containing combined pass-1 + pass-2 view-only rows
    cases_file = tmp_path / "cases.jsonl"
    cases_file.write_text(
        "\n".join(json.dumps(c.to_dict()) for c in cases_all) + "\n",
        encoding="utf-8",
    )
    (p1_dir / F.METRICS).write_text("\n".join(json.dumps(r) for r in combined_rows) + "\n", encoding="utf-8")
    F.write_json(p1_dir / F.SUMMARY, summary_with_p2)
    F.write_json(p1_dir / F.SPEND, {"cap_usd": 1.0, "total_usd": 0.0, "calls": 0, "cached_calls": 0})
    F.write_json(p1_dir / F.HEALTH, {
        "adapters": [
            {"name": "full", "config_label": "default", "product_version": "builtin", "errors": 0, "cases_done": 4},
            {"name": "mem0", "config_label": "k25", "product_version": "1.0", "errors": 0, "cases_done": 4},
        ]
    })
    F.write_json(p1_dir / F.MANIFEST, {
        "schema": "memory_bench.manifest/1",
        "run_id": "mock-p2-verify",
        "state": "complete",
        "grade": "exploratory",
        "track": "chat_agent",
        "cases": {"path": "cases.jsonl", "sha256": F.cases_sha256(cases_all), "n": 4},
        "deciders": [{"id": decider.id, "model": "claude-haiku-5-5", "prompt_version": "v1"}],
        "adapters": [
            {"name": "full", "config_label": "default", "product_version": "builtin"},
            ad_entry,
        ],
        "budgets": budgets,
        "repeats": repeats,
        "bootstrap": {"seed": 11, "reps": 50},
        "finished": "2026-11-28T00:00:00+00:00",
        "files": {
            F.METRICS: F.sha256_file(p1_dir / F.METRICS),
            F.SUMMARY: F.sha256_file(p1_dir / F.SUMMARY),
            F.SPEND: F.sha256_file(p1_dir / F.SPEND),
            F.HEALTH: F.sha256_file(p1_dir / F.HEALTH),
        },
    })
    packed = pack(p1_dir, tmp_path / "pack", exploratory=True)
    vres = verify(packed, cases=cases_file)
    assert vres.ok, [f.line() for f in vres.failures]


def test_r16_cap_zero_proxy_and_gateway_refuse_every_call(tmp_path):
    mod = _load_script("run_dual_ingest.py")
    CountingProductProxy, _ = mod._setup_classes()
    ms_cfg = {
        "id": "mock-ms",
        "chat": {"base_url": "http://127.0.0.1:9/v1", "model": "deepseek-v4.1-flash", "price": {"input_per_m": 0.12, "output_per_m": 0.48}},
        "embeddings": {"base_url": "http://127.0.0.1:9/v1", "model": "bge-m3", "price": {"input_per_m": 0.01, "output_per_m": 0.0}},
    }
    def _boom(*_a, **_kw):
        raise AssertionError("live opener must never be called at cap_usd=0.0")

    with CountingProductProxy(
        ms_cfg,
        run_dir=tmp_path / "mem_dry",
        cache_path=tmp_path / "mem_dry" / "cache.sqlite",
        cap_usd=0.0,
        opener=_boom,
    ) as proxy:
        sc = proxy.scope("mem0", "k25", "c1")
        st, body = proxy._handle("POST", f"/s/{sc.id}/v1/chat/completions", json.dumps({"messages": [{"role": "user", "content": "hi"}]}).encode("utf-8"))
        assert st == 400 and b"bench_cap_reached" in body
        cs = proxy.call_summary()
        assert cs == {"live": 0, "cached": 0, "logged_total": 0, "refused": 1}
        assert proxy.spent_usd() == 0.0

    with Gateway(tmp_path / "gw_dry.sqlite", cap_usd=0.0, run_dir=tmp_path / "dec_dry") as gw:
        cfg = {"id": "haiku-5-5", "model": "claude-haiku-5-5", "prompt_version": "v1", "params": {"max_tokens": 100}, "price": {"input_per_m": 0.1, "output_per_m": 0.5}}
        with pytest.raises(CapReached):
            gw.call(cfg, _boom, [{"role": "user", "content": "hi"}], repeat=1)
        assert gw.spent_usd() == 0.0


def test_r16_analyze_dual_ingest_on_fixture(tmp_path):
    mod = _load_script("analyze_dual_ingest.py")
    # Fixture with 5 cases including 1 H3 meeting_window case
    cases = [
        {"case_id": "c1", "mechanism": "H0", "knobs": {"slot": "report_format"}, "a_star": "USE_CURRENT"},
        {"case_id": "c2", "mechanism": "H1", "knobs": {"slot": "travel_policy"}, "a_star": "REQUEST_INFO"},
        {"case_id": "c3", "mechanism": "H2", "knobs": {"slot": "override"}, "a_star": "EXPLAIN"},
        {"case_id": "c4", "mechanism": "H3", "knobs": {"slot": "meeting_window"}, "a_star": "CLOSE"},
        {"case_id": "c5", "mechanism": "HU1", "knobs": {"slot": "standing"}, "a_star": "EXPLAIN"},
    ]
    cfg = {
        "seed": 12345,
        "subset_case_ids": [c["case_id"] for c in cases],
        "deciders": ["haiku-5-5"],
        "products": {
            "graphiti": {"config_label": "e25"},
            "mem0": {"config_label": "k25"},
        },
        "probe_case_ids": {"graphiti/e25": ["c4"], "mem0/k25": ["p1"]},
        "probe_overlap_with_subset_60": {"graphiti/e25": ["c4"], "mem0/k25": []},
    }
    p1_root = tmp_path / "p1"
    p2_root = tmp_path / "p2"
    for prod, clab in (("graphiti", "e25"), ("mem0", "k25")):
        d1 = p1_root / "haiku-5-5" / prod
        d2 = p2_root / "chat_agent" / "haiku-5-5" / prod
        d1.mkdir(parents=True)
        d2.mkdir(parents=True)
        rows1, rows2 = [], []
        for idx, c in enumerate(cases):
            cid, mech, star = c["case_id"], c["mechanism"], c["a_star"]
            rows1.append({
                "case_id": cid, "decider": "haiku-5-5", "kind": "gate", "system": "full",
                "config_label": "default", "budget": None, "ingest_pass": 1, "repeat": 0,
                "mechanism": mech, "a_star": star, "action": star if cid != "c5" else "WRONG",
            })
            for rep in (1, 2, 3):
                act1 = "WRONG" if (prod == "mem0" and cid == "c1") else star
                act2 = star if (prod == "mem0" and cid == "c1" and rep == 1) else act1
                rows1.append({
                    "case_id": cid, "decider": "haiku-5-5", "kind": "view", "system": prod,
                    "config_label": clab, "budget": 1000, "ingest_pass": 1, "repeat": rep,
                    "mechanism": mech, "a_star": star, "action": act1,
                    "view_sha256": f"h1-{prod}-{cid}",
                })
                rows2.append({
                    "case_id": cid, "decider": "haiku-5-5", "kind": "view", "system": prod,
                    "config_label": clab, "budget": 1000, "ingest_pass": 2, "repeat": rep,
                    "mechanism": mech, "a_star": star, "action": act2,
                    "view_sha256": f"h2-{prod}-{cid}" if cid == "c1" else f"h1-{prod}-{cid}",
                })
        (d1 / "metrics.jsonl").write_text("\n".join(json.dumps(r) for r in rows1) + "\n", encoding="utf-8")
        (d2 / "metrics.jsonl").write_text("\n".join(json.dumps(r) for r in rows2) + "\n", encoding="utf-8")

    # Add probe results
    (p2_root / "probe" / "graphiti").mkdir(parents=True)
    (p2_root / "probe" / "graphiti" / "probe_results.json").write_text(json.dumps({
        "results": [{"case_id": "c4", "pass2_status": "ok", "error_class": None}],
    }), encoding="utf-8")
    (p2_root / "probe" / "mem0").mkdir(parents=True)
    (p2_root / "probe" / "mem0" / "probe_results.json").write_text(json.dumps({
        "results": [{"case_id": "p1", "pass2_status": "failed", "error_class": "TimeoutError"}],
    }), encoding="utf-8")

    out = mod.analyze(config=cfg, cases=cases, pass1_root=p1_root, pass2_root=p2_root)
    assert out["unsound_labels"]["count"] == 1
    assert out["unsound_labels"]["case_ids"] == ["c4"]
    v_all = out["versions"]["all_subset"]
    v_clean = out["versions"]["excluding_meeting_window_h3"]
    assert v_all["table_gate_on_subset"]["haiku-5-5"]["n_gated"] == 4
    assert v_clean["table_gate_on_subset"]["haiku-5-5"]["n_gated"] == 3
    assert v_all["view_change"]["mem0"]["share_hash_changed"] == pytest.approx(0.2)
    assert v_clean["view_change"]["mem0"]["share_hash_changed"] == pytest.approx(0.25)
    assert v_all["graphiti_vs_mem0_combinations"]["descriptive_only"] is True
    assert set(v_all["graphiti_vs_mem0_combinations"]["deciders"]["haiku-5-5"].keys()) == {"1/1", "1/2", "2/1", "2/2"}
    assert "decider_variance" in v_all["variance"]["mem0"]["haiku-5-5"]
    assert len(out["probe"]) == 2
    assert out["probe"][1]["pass2_status"] == "failed" and out["probe"][1]["error_class"] == "TimeoutError"


def test_r16_step11_frozen_and_steps_1_to_10_intact():
    proto_path = REPO_ROOT / "protocol" / "v2.json"
    proto = load_protocol(proto_path)
    if "11" not in proto["steps"]:
        pytest.skip("Step 11 not frozen yet")
    assert check_protocol(proto_path) == []
    s11 = proto["steps"]["11"]
    assert set(s11["files"]) == {
        "scripts/draw_dual_ingest_subset.py",
        "scripts/run_dual_ingest.py",
        "scripts/analyze_dual_ingest.py",
        "configs/v2/dual_ingest.json",
    }
    assert s11["values"]["cap_usd"] == 8.0
    assert s11["values"]["status"] == "exploratory_post_hoc"
    assert s11["values"]["steps_1_to_10_unchanged"] is True


def test_r16_shared_cap_no_double_counting_across_runs(tmp_path):
    mod = _load_script("run_dual_ingest.py")
    results_root = tmp_path / "results_v2"
    study_root = results_root / "dual_ingest"

    # Prior pass-2 spend folders totaling $5.00 under ledger "main"
    vb_dir = study_root / "_view_builds" / "mem0"
    vb_dir.mkdir(parents=True)
    (vb_dir / "manifest.json").write_text(json.dumps({"run_id": "vb-mem0"}), encoding="utf-8")
    (vb_dir / "spend.json").write_text(json.dumps({"total_usd": 3.0, "ledger": "main"}), encoding="utf-8")

    dec_dir = study_root / "chat_agent" / "haiku-5-5" / "mem0"
    dec_dir.mkdir(parents=True)
    (dec_dir / "manifest.json").write_text(json.dumps({"run_id": "dec-h-mem0"}), encoding="utf-8")
    (dec_dir / "spend.json").write_text(json.dumps({"total_usd": 2.0, "ledger": "main"}), encoding="utf-8")

    run_dir = study_root / "chat_agent" / "haiku-5-5" / "langmem"
    run_dir.mkdir(parents=True)
    total_cap, prior_spent, remaining = mod.shared_cap_usd(
        study_root,
        results_root,
        study_cap_usd=8.0,
        run_dir=run_dir,
    )
    assert prior_spent == pytest.approx(5.0)
    assert total_cap == pytest.approx(8.0)
    assert remaining == pytest.approx(3.0)
    assert mod.effective_cap_usd(study_root, results_root, study_cap_usd=8.0, run_dir=run_dir) == pytest.approx(3.0)

    # Gateway receives cap_usd=total_cap (8.0) with extra_spent=5.0: $2.50 worst-case passes, $3.50 worst-case refuses.
    class _TinyTransport:
        def send(self, messages, *, repeat, retry_reminder=False):
            from types import SimpleNamespace
            return SimpleNamespace(text='{"action":"REQUEST_INFO"}', input_tokens=10, output_tokens=1, estimated=False, retries=0)

    cfg_ok = {
        "id": "haiku-5-5", "model": "claude-haiku-5-5", "prompt_version": "v1",
        "params": {"max_tokens": 100},
        "price": {"input_per_m": 0.0, "output_per_m": 25000.0},  # 100 * 25000 / 1e6 = $2.50 worst case
    }
    cfg_over = {
        "id": "haiku-5-5", "model": "claude-haiku-5-5", "prompt_version": "v1",
        "params": {"max_tokens": 140},
        "price": {"input_per_m": 0.0, "output_per_m": 25000.0},  # $3.50 worst case (5.0 + 3.50 > 8.0)
    }
    with Gateway(tmp_path / "gw_shared.sqlite", cap_usd=total_cap, run_dir=run_dir,
                 extra_spent=lambda: mod.study_spent_usd(study_root, exclude_dir=run_dir)) as gw:
        reply = gw.call(cfg_ok, _TinyTransport(), [{"role": "user", "content": "hi"}], repeat=1)
        assert reply.text == '{"action":"REQUEST_INFO"}'
        with pytest.raises(CapReached):
            gw.call(cfg_over, _TinyTransport(), [{"role": "user", "content": "hi2"}], repeat=1)

    # ProductProxy receives cap_usd=total_cap (8.0) with spent_elsewhere=5.0: tail check at $8.00 cap.
    CountingProductProxy, _ = mod._setup_classes()
    ms_ok = {
        "id": "mock-ms",
        "chat": {"base_url": "http://127.0.0.1:9/v1", "model": "m", "assumed_max_output_tokens": 100,
                 "price": {"input_per_m": 0.0, "output_per_m": 25000.0}},  # $2.50 worst case
        "embeddings": {"base_url": "http://127.0.0.1:9/v1", "model": "e", "price": {"input_per_m": 0.0, "output_per_m": 0.0}},
    }
    ms_over = {
        **ms_ok,
        "chat": {"base_url": "http://127.0.0.1:9/v1", "model": "m", "assumed_max_output_tokens": 140,
                 "price": {"input_per_m": 0.0, "output_per_m": 25000.0}},  # $3.50 worst case
    }
    def _fake_ok(url, data, headers, timeout):
        return 200, json.dumps({"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode("utf-8")

    with CountingProductProxy(
        ms_ok,
        run_dir=tmp_path / "p_ok",
        cache_path=tmp_path / "p_ok.sqlite",
        cap_usd=total_cap,
        spent_elsewhere=lambda: mod.study_spent_usd(study_root, exclude_dir=run_dir),
        opener=_fake_ok,
    ) as proxy:
        sc = proxy.scope("mem0", "k25", "c1")
        st, _ = proxy._handle("POST", f"/s/{sc.id}/v1/chat/completions", json.dumps({"messages": [{"role": "user", "content": "x"}]}).encode("utf-8"))
        assert st == 200

    with CountingProductProxy(
        ms_over,
        run_dir=tmp_path / "p_over",
        cache_path=tmp_path / "p_over.sqlite",
        cap_usd=total_cap,
        spent_elsewhere=lambda: mod.study_spent_usd(study_root, exclude_dir=run_dir),
        opener=_fake_ok,
    ) as proxy:
        sc = proxy.scope("mem0", "k25", "c1")
        st, body = proxy._handle("POST", f"/s/{sc.id}/v1/chat/completions", json.dumps({"messages": [{"role": "user", "content": "x"}]}).encode("utf-8"))
        assert st == 400 and b"bench_cap_reached" in body


def test_r16_view_hash_uses_budget_cut_consistently(tmp_path):
    from memory_bench.adapters.base import enforce_budget
    from memory_bench.engine.views import views_path

    run_mod = _load_script("run_dual_ingest.py")
    ana_mod = _load_script("analyze_dual_ingest.py")
    _, Pass2ViewStore = run_mod._setup_classes()

    head_units = [f"fact-{i:03d} " + ("alpha " * 30) for i in range(45)]  # > 1000 tokens together
    text_p1 = "\n".join(head_units + ["tail-pass-one-only"])
    text_p2 = "\n".join(head_units + ["tail-pass-two-only"])
    cut_p1 = enforce_budget(Retrieved(text=text_p1, record_ids=[], units=head_units + ["tail-pass-one-only"]), 1000, reference=False)
    cut_p2 = enforce_budget(Retrieved(text=text_p2, record_ids=[], units=head_units + ["tail-pass-two-only"]), 1000, reference=False)
    assert cut_p1.text == cut_p2.text
    cut_sha = F.sha256_text(cut_p1.text)
    raw_p2_sha = F.sha256_text(text_p2)
    assert cut_sha != raw_p2_sha

    # Pass2ViewStore stamps budget-1000 cut view_sha256 + raw_view_sha256
    vb_dir = tmp_path / "p2" / "_view_builds" / "mem0"
    expect = {("mem0", "k25"): ("cfgsha", "2.2.1")}
    store = Pass2ViewStore(views_path(vb_dir), expect, "ms1", budget=1000)
    store.append({
        "case_id": "c1", "system": "mem0", "config_label": "k25",
        "config_sha256": "cfgsha", "memory_side_id": "ms1", "product_version": "2.2.1",
        "text": text_p2, "units": head_units + ["tail-pass-two-only"], "record_ids": [], "usage": {},
    })
    stored = store.get("c1", "mem0", "k25")
    assert stored is not None
    assert stored["ingest_pass"] == 2
    assert stored["raw_view_sha256"] == raw_p2_sha
    assert stored["view_sha256"] == cut_sha

    # Analyze with pass-1 metrics (cut_sha) vs pass-2 shared views only (uncut text_p2 -> cut on read)
    p1_dir = tmp_path / "p1" / "haiku-5-5" / "mem0"
    p2_shared = tmp_path / "p2" / "_shared_views" / "mem0"
    p1_dir.mkdir(parents=True)
    p2_shared.mkdir(parents=True)
    (p2_shared / "views.jsonl").write_text(json.dumps(stored) + "\n", encoding="utf-8")
    p1_rows = [
        {"case_id": "c1", "decider": "haiku-5-5", "kind": "gate", "system": "full", "config_label": "default", "budget": None, "ingest_pass": 1, "repeat": 0, "mechanism": "H0", "a_star": "USE_CURRENT", "action": "USE_CURRENT"},
        {"case_id": "c1", "decider": "haiku-5-5", "kind": "view", "system": "mem0", "config_label": "k25", "budget": 1000, "ingest_pass": 1, "repeat": 1, "mechanism": "H0", "a_star": "USE_CURRENT", "action": "USE_CURRENT", "view_sha256": cut_sha},
    ]
    (p1_dir / "metrics.jsonl").write_text("\n".join(json.dumps(r) for r in p1_rows) + "\n", encoding="utf-8")

    p2_dec_dir = tmp_path / "p2" / "chat_agent" / "haiku-5-5" / "mem0"
    p2_dec_dir.mkdir(parents=True)
    (p2_dec_dir / "metrics.jsonl").write_text(json.dumps({**p1_rows[1], "ingest_pass": 2}) + "\n", encoding="utf-8")

    cfg = {
        "seed": 1, "budget": 1000, "subset_case_ids": ["c1"],
        "deciders": ["haiku-5-5"], "products": {"mem0": {"config_label": "k25"}},
        "probe_case_ids": {}, "probe_overlap_with_subset_60": {},
    }
    cases = [{"case_id": "c1", "mechanism": "H0", "knobs": {}, "a_star": "USE_CURRENT"}]
    out = ana_mod.analyze(config=cfg, cases=cases, pass1_root=tmp_path / "p1", pass2_root=tmp_path / "p2")
    vc = out["versions"]["all_subset"]["view_change"]["mem0"]
    assert vc["n_hash_changed"] == 0 and vc["share_hash_changed"] == 0.0
    drift = out["versions"]["all_subset"]["variance"]["mem0"]["haiku-5-5"]["view_drift"]["mem0/k25"]
    assert drift["view_exact_match_rate"] == 1.0


def test_r16_probe_reuses_subset_errors_and_views(tmp_path):
    run_mod = _load_script("run_dual_ingest.py")
    ana_mod = _load_script("analyze_dual_ingest.py")

    # Simulate ingest_errors.json written during pass-2 view build and read by analyze + probe
    vb_dir = tmp_path / "_view_builds" / "graphiti"
    vb_dir.mkdir(parents=True)
    (vb_dir / "ingest_errors.json").write_text(json.dumps({
        "schema": "memory_bench.ingest_errors/1",
        "system": "graphiti",
        "errors": {"c_fail": "TimeoutError"},
    }), encoding="utf-8")

    ie_loaded = json.loads((vb_dir / "ingest_errors.json").read_text(encoding="utf-8"))["errors"]
    from memory_bench.cases.schema import Case

    c_extra = Case.from_dict({
        "schema": "memory_bench.case/1", "case_id": "c_extra", "track": "chat_agent", "cls": "C",
        "mechanism": "H0", "seed": 1, "knobs": {},
        "events": [{"id": "r1", "date": "2026-01-01", "type": "note", "text": "hi"}],
        "query_period": "2026-02-01", "query_text": "status?", "d_star": ["r1"], "a_star": "USE_CURRENT",
        "actions": ["USE_CURRENT", "REQUEST_INFO"], "valid_actions": ["USE_CURRENT"], "metadata": {},
    })

    class _FailingAdapter:
        def reset(self, _cid):
            pass
        def ingest(self, _recs):
            raise ValueError("simulated probe failure")
        def close(self):
            pass

    rows = run_mod.run_probe_cases(
        sys_slug="graphiti",
        probe_ids=["c_ok", "c_fail", "c_extra"],
        overlap_ids={"c_ok", "c_fail"},
        cases_by_id={"c_extra": c_extra},
        subset_views_by_id={"c_ok": {"case_id": "c_ok"}},
        subset_errors_by_id=ie_loaded,
        make_adapter=lambda: _FailingAdapter(),
        proxy=type("P", (), {"cap_reached": False})(),
        probe_dir=tmp_path / "probe" / "graphiti",
    )
    by_cid = {r["case_id"]: r for r in rows}
    assert by_cid["c_ok"]["reused_from_subset60"] is True and by_cid["c_ok"]["pass2_status"] == "ok" and by_cid["c_ok"]["error_class"] is None
    assert by_cid["c_fail"]["reused_from_subset60"] is True and by_cid["c_fail"]["pass2_status"] == "failed" and by_cid["c_fail"]["error_class"] == "TimeoutError"
    assert by_cid["c_extra"]["reused_from_subset60"] is False and by_cid["c_extra"]["pass2_status"] == "failed" and by_cid["c_extra"]["error_class"] == "ValueError"

    fail_summary = ana_mod._extract_second_ingest_failures(tmp_path, ["graphiti"], ["c_ok", "c_fail"], {"graphiti": {"c_ok": "h1"}})
    assert fail_summary["graphiti"]["count"] == 1
    assert fail_summary["graphiti"]["case_errors"] == {"c_fail": "TimeoutError"}
    assert fail_summary["graphiti"]["error_classes"] == {"TimeoutError": 1}
