"""Tests for M3 (automated spend-order gating) and M4 (billing/quota halt on memory and decider sides)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from proxy_fakes import FakeUpstream, ProbeProductAdapter, memory_side

from memory_bench.adapters.base import Retrieved
from memory_bench.cases.schema import Case, Event, write_jsonl
from memory_bench.deciders.transports import TransportError
from memory_bench.engine import files as F
from memory_bench.engine.ledger_v4 import (
    SpendPlanRefusal,
    V3_ADDON_ESTIMATE_BASE_USD,
    V3_ADDON_ESTIMATE_PROD_DECIDER_BASE_USD,
    V3_BUILD1_DECIDERS,
    V3_BUILD1_SYSTEMS,
    V3_LEDGER,
    V3_PRODUCT_SYSTEMS,
    evaluate_v3_spend_gate,
    stamp_v3_spend,
)
from memory_bench.engine.proxy_v3 import (
    BillingHalted,
    V3ProductProxy,
    is_billing_error_exception,
    is_billing_error_reply,
    make_billing_guard_opener,
)
from memory_bench.engine.views import ThreadWarnings, ViewStore, view_stage
from memory_bench.engine.run import _Health
from memory_bench.gateway import Gateway
from memory_bench.tracks.chat_agent.schema import CHAT_ACTIONS, EXECUTE_OR_ANSWER

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _make_cases(n: int = 3) -> list[Case]:
    out: list[Case] = []
    for i in range(1, n + 1):
        cid = f"case-m4-{i}"
        out.append(
            Case(
                case_id=cid,
                seed=i,
                mechanism="H0",
                events=[
                    Event(id=f"rec-{i}-0", date="2026-01-01", type="contact", text=f"User note {i}: use terse bullet reports."),
                    Event(id=f"rec-{i}-1", date="2026-01-02", type="contact", text=f"Assistant note {i}: acknowledged."),
                ],
                query_text=f"What preference applies in {cid}?",
                actions=list(CHAT_ACTIONS),
                a_star=EXECUTE_OR_ANSWER,
                d_star=[f"rec-{i}-0"],
                track="chat_agent",
                metadata={"template": "m4_fake"},
            )
        )
    return out


def _seed_v3_spend(
    results_v3_root: Path,
    *,
    b1_mem_usd: float,
    b1_prod_dec_usd: float,
    other_b1_usd: float = 0.0,
    prior_other_usd: float = 0.0,
    with_view_builds: bool = True,
) -> None:
    b1_table = results_v3_root / "table" / "chat_agent"
    for did in V3_BUILD1_DECIDERS:
        for sys_slug in V3_BUILD1_SYSTEMS:
            cdir = b1_table / did / sys_slug
            cdir.mkdir(parents=True, exist_ok=True)
            F.write_json(cdir / F.MANIFEST, {"run_id": f"b1-{did}-{sys_slug}", "ledger": V3_LEDGER, "state": "complete"})
    if with_view_builds:
        for prod in V3_PRODUCT_SYSTEMS:
            vdir = b1_table / "_view_builds" / prod
            vdir.mkdir(parents=True, exist_ok=True)
            F.write_json(vdir / F.MANIFEST, {"run_id": f"b1-views-{prod}", "ledger": V3_LEDGER, "state": "complete"})
        d_mem = b1_table / "_view_builds" / "mem0"
        F.write_json(
            d_mem / F.SPEND,
            stamp_v3_spend(
                {
                    "schema": "memory_bench.spend/1",
                    "total_usd": b1_mem_usd,
                    "memory_side_usd": b1_mem_usd,
                    "decider_usd": 0.0,
                },
                run_cap_usd=106.0,
            ),
        )
    d_prod = b1_table / "haiku-5-5" / "mem0"
    F.write_json(
        d_prod / F.SPEND,
        stamp_v3_spend(
            {
                "schema": "memory_bench.spend/1",
                "total_usd": b1_prod_dec_usd,
                "memory_side_usd": 0.0 if with_view_builds else b1_mem_usd,
                "decider_usd": b1_prod_dec_usd,
            },
            run_cap_usd=106.0,
        ),
    )
    if other_b1_usd > 0.0:
        d_ref = b1_table / "haiku-5-5" / "full"
        d_ref.mkdir(parents=True, exist_ok=True)
        F.write_json(d_ref / F.MANIFEST, {"run_id": "b1-haiku-5-5-full", "ledger": V3_LEDGER, "state": "complete"})
        F.write_json(
            d_ref / F.SPEND,
            stamp_v3_spend(
                {
                    "schema": "memory_bench.spend/1",
                    "total_usd": other_b1_usd,
                    "memory_side_usd": 0.0,
                    "decider_usd": other_b1_usd,
                },
                run_cap_usd=106.0,
            ),
        )
    if prior_other_usd > 0.0:
        d_dev = results_v3_root / "dev_a" / "haiku-5-5"
        d_dev.mkdir(parents=True, exist_ok=True)
        F.write_json(
            d_dev / F.SPEND,
            stamp_v3_spend(
                {
                    "schema": "memory_bench.spend/1",
                    "total_usd": prior_other_usd,
                    "memory_side_usd": 0.0,
                    "decider_usd": prior_other_usd,
                },
                run_cap_usd=106.0,
            ),
        )


def test_v3_spec_step1_registers_m3_and_m4_artifacts() -> None:
    spec_path = Path(__file__).resolve().parents[1] / "protocol" / "v3.spec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    step1 = spec["steps"]["1"]
    vals = step1["values"]
    assert "src/memory_bench/engine/views.py" in step1["files"]
    assert "src/memory_bench/engine/proxy_v3.py" in step1["files"]
    assert vals["output_safety_cushion_usd"] == pytest.approx(0.15)
    assert vals["addon_cost_estimate_base_usd"] == {
        **V3_ADDON_ESTIMATE_BASE_USD,
        "build1_product_decider_base_usd": V3_ADDON_ESTIMATE_PROD_DECIDER_BASE_USD,
    }
    assert "spend_order_rule" in vals
    assert "billing_halt_rule" in vals
    assert "halted_billing" in vals["billing_halt_rule"]
    for code in ("401", "402", "403"):
        assert code in vals["billing_halt_rule"]


def test_m3_runners_refuse_dropped_addons_and_enforce_fallback_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import run_v3_addons as addons
    import run_v3_build2 as b2

    monkeypatch.setattr(
        "memory_bench.engine.opencode_meter.load_step5_decider",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not construct decider when refused")),
    )
    cases_path = tmp_path / "cases.jsonl"
    write_jsonl(cases_path, _make_cases(2))

    # Case 1: Comfortable budget -> Build-2 300 fits, --fallback-100 is refused, addons allowed.
    v3_ok = tmp_path / "v3_ok"
    _seed_v3_spend(v3_ok, b1_mem_usd=10.0, b1_prod_dec_usd=7.76, other_b1_usd=4.0)
    with pytest.raises(SpendPlanRefusal, match="fallback-100"):
        b2.run_build2_views_worker("mem0", cases_path=cases_path, build2_root=v3_ok / "build2", results_v3_root=v3_ok, fallback_100=True)
    with pytest.raises(SpendPlanRefusal, match="fallback-100"):
        b2.run_build2_decider_worker("haiku-5-5", "mem0", cases_path=cases_path, build2_root=v3_ok / "build2", results_v3_root=v3_ok, fallback_100=True)

    # Case 2: Tight budget (spent=65, b2_300=17.76 -> C2(3.5) and B(11.7) dropped, A(5.5) kept).
    v3_mid = tmp_path / "v3_mid"
    _seed_v3_spend(v3_mid, b1_mem_usd=10.0, b1_prod_dec_usd=7.76, prior_other_usd=47.24)
    for dropped in ("C2", "B"):
        with pytest.raises(SpendPlanRefusal, match=f"Add-on {dropped} refused"):
            addons.run_addon_b_or_c2(
                dropped,
                cases_path=cases_path,
                shared_views_root=v3_mid / "table" / "chat_agent" / "_shared_views",
                out_dir=v3_mid / "addons" / f"addon_{dropped.lower()}",
                results_v3_root=v3_mid,
            )

    # Case 3: Very tight budget (spent=79, b2_300=17.76 -> A/B/C2 all dropped and --fallback-100 required).
    v3_tight = tmp_path / "v3_tight"
    _seed_v3_spend(v3_tight, b1_mem_usd=10.0, b1_prod_dec_usd=7.76, prior_other_usd=61.24)
    with pytest.raises(SpendPlanRefusal, match="Add-on A refused"):
        addons.run_addon_a(
            cases_path=cases_path,
            shared_views_root=v3_tight / "table" / "chat_agent" / "_shared_views",
            out_dir=v3_tight / "addons" / "addon_a",
            results_v3_root=v3_tight,
            pilot=False,
        )
    with pytest.raises(SpendPlanRefusal, match="fallback-100"):
        b2.run_build2_views_worker("mem0", cases_path=cases_path, build2_root=v3_tight / "build2", results_v3_root=v3_tight, fallback_100=False)
    with pytest.raises(SpendPlanRefusal, match="fallback-100"):
        b2.run_build2_decider_worker("haiku-5-5", "mem0", cases_path=cases_path, build2_root=v3_tight / "build2", results_v3_root=v3_tight, fallback_100=False)


@pytest.mark.parametrize("swallow_error", [False, True])
def test_m4_memory_side_billing_halt_raised_or_swallowed(tmp_path: Path, swallow_error: bool) -> None:
    """HTTP 402 / provider.quota halts view_stage both when raised and when swallowed by adapter."""
    cases = _make_cases(3)
    with FakeUpstream() as up:
        # Case 1 succeeds (1 embeddings + 1 chat). Case 2 hits 402 on embeddings. Case 3 must never run.
        up.script["embeddings"] = [
            (200, {"object": "list", "model": "upstream-embed-1", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}], "usage": {"prompt_tokens": 5, "total_tokens": 5}}),
            (402, {"error": {"type": "provider.quota", "message": "Insufficient balance. Top up credits."}}),
        ]

        class SwallowingProbe(ProbeProductAdapter):
            def ingest(self, records):
                try:
                    super().ingest(records)
                except RuntimeError:
                    # Simulate a memory SDK swallowing 402 and silently returning partial state.
                    self.inner.ingest(records)

            def retrieve(self, query: str, budget_tokens: int) -> Retrieved:
                try:
                    return super().retrieve(query, budget_tokens)
                except RuntimeError:
                    got = self.inner.retrieve(query, budget_tokens)
                    got.usage = self.scope.usage()
                    return got

        adapter_cls = SwallowingProbe if swallow_error else ProbeProductAdapter
        ms_cfg = memory_side(up, retries=0)
        run_dir = tmp_path / "views_run"
        cache_path = tmp_path / "mem_cache.sqlite"

        with V3ProductProxy(ms_cfg, run_dir=run_dir, cache_path=cache_path, cap_usd=10.0) as proxy:
            ad = adapter_cls(proxy)
            expect = {(ad.name, ad.config_label): ("cfg-sha", ad.product_version)}
            store = ViewStore(run_dir / "views.jsonl", expect, str(ms_cfg["id"]))
            health = _Health([ad])

            with pytest.raises(BillingHalted):
                view_stage(
                    cases,
                    [({"product": "probe"}, ad)],
                    proxy,
                    store,
                    health,
                    workers=1,
                    budget=1000,
                    make_adapter=lambda _: adapter_cls(proxy),
                    done=lambda cid, a: False,
                    progress=lambda: None,
                    expect=expect,
                )

            summary = proxy.call_summary()
            assert summary["billing_halted"] == 1
            assert (ad.name, ad.config_label, "case-m4-2") in proxy.billing_halted_scopes

        # Case 1 stored, Case 2 NOT stored and NOT recorded in health errors / ingest_errors, Case 3 NOT started.
        view_rows = [json.loads(line) for line in (run_dir / "views.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert [r["case_id"] for r in view_rows] == ["case-m4-1"]
        rep = health.report("r", {})
        assert rep["adapters"][0]["errors"] == 0
        assert rep["adapters"][0]["last_error"] is None
        assert not (run_dir / "ingest_errors.json").exists()
        assert up.count("embeddings") == 2


def test_m4_standard_product_proxy_with_guarded_opener_halts_view_stage(tmp_path: Path) -> None:
    """Standard ProductProxy + make_billing_guard_opener(urllib_opener) halts view_stage cleanly on HTTP 402."""
    from memory_bench.deciders.transports import urllib_opener
    from memory_bench.engine.proxy_v3 import make_billing_guard_opener
    from memory_bench.gateway.proxy import ProductProxy

    cases = _make_cases(3)
    with FakeUpstream() as up:
        up.script["embeddings"] = [
            (200, {"object": "list", "model": "upstream-embed-1", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}], "usage": {"prompt_tokens": 5, "total_tokens": 5}}),
            (402, {"error": {"type": "provider.quota", "message": "Insufficient balance"}}),
        ]
        ms_cfg = memory_side(up, retries=0)
        run_dir = tmp_path / "std_proxy_run"
        cache_path = tmp_path / "std_proxy_cache.sqlite"
        guarded = make_billing_guard_opener(urllib_opener)

        with ProductProxy(ms_cfg, run_dir=run_dir, cache_path=cache_path, cap_usd=10.0, opener=guarded) as proxy:
            ad = ProbeProductAdapter(proxy)
            expect = {(ad.name, ad.config_label): ("cfg-sha", ad.product_version)}
            store = ViewStore(run_dir / "views.jsonl", expect, str(ms_cfg["id"]))
            health = _Health([ad])

            with pytest.raises(BillingHalted):
                view_stage(
                    cases,
                    [({"product": "probe"}, ad)],
                    proxy,
                    store,
                    health,
                    workers=1,
                    budget=1000,
                    make_adapter=lambda _: ProbeProductAdapter(proxy),
                    done=lambda cid, a: False,
                    progress=lambda: None,
                    expect=expect,
                )

            assert guarded.billing_halted is True  # type: ignore[attr-defined]

        view_rows = [json.loads(line) for line in (run_dir / "views.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert [r["case_id"] for r in view_rows] == ["case-m4-1"]
        rep = health.report("r", {})
        assert rep["adapters"][0]["errors"] == 0
        assert up.count("embeddings") == 2


def test_m4_table_and_build2_views_workers_halt_with_exit4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib
    import run_v3_build2 as b2
    import run_v3_table as tbl

    run_mod = importlib.import_module("memory_bench.engine.run")
    cases_path = tmp_path / "cases.jsonl"
    write_jsonl(cases_path, _make_cases(3))
    v3_root = tmp_path / "results_v3"
    _seed_v3_spend(v3_root, b1_mem_usd=1.0, b1_prod_dec_usd=1.0)

    orig_tbl_rel = tbl._repo_rel
    orig_b2_rel = b2._repo_rel
    monkeypatch.setattr(tbl, "_repo_rel", lambda p: (tmp_path / p) if str(p).startswith(("results/", "data/")) else orig_tbl_rel(p))
    monkeypatch.setattr(b2, "_repo_rel", lambda p: (tmp_path / p) if str(p).startswith(("results/", "data/")) else orig_b2_rel(p))

    with FakeUpstream() as up:
        up.script["embeddings"] = [
            (200, {"object": "list", "model": "upstream-embed-1", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}], "usage": {"prompt_tokens": 5, "total_tokens": 5}}),
            (402, {"error": {"type": "provider.quota", "message": "Insufficient balance"}}),
        ]
        ms_cfg = memory_side(up, retries=0)

        monkeypatch.setattr(tbl, "load_memory_side", lambda *_a, **_k: ms_cfg, raising=False)
        monkeypatch.setattr("memory_bench.gateway.proxy.load_memory_side", lambda *_a, **_k: ms_cfg)
        monkeypatch.setattr(run_mod, "_build_adapters", lambda _specs, proxy: [ProbeProductAdapter(proxy)])
        monkeypatch.setattr(
            run_mod,
            "_adapter_entry",
            lambda ad: {"name": ad.name, "config_label": ad.config_label, "config_sha256": "sha", "product_version": ad.product_version},
        )
        monkeypatch.setitem(
            tbl.SYSTEM_SPECS,
            "mem0",
            {
                **tbl.SYSTEM_SPECS["mem0"],
                "proxy_cache": str(tmp_path / "tbl_proxy.sqlite"),
            },
        )
        monkeypatch.setattr(tbl, "MEMORY_SIDE_PATH", str(tmp_path / "unused.json"))

        rc_tbl = tbl.run_views_worker(
            "mem0",
            cases_path=cases_path,
            table_root=v3_root / "table" / "chat_agent",
            results_v3_root=v3_root,
            ingest_workers=1,
        )
        assert rc_tbl == 4
        m_tbl = json.loads((v3_root / "table" / "chat_agent" / "_view_builds" / "mem0" / "manifest.json").read_text(encoding="utf-8"))
        assert m_tbl["state"] == "halted_billing"

        # Reset fake upstream & use an independent complete Build-1 tree for Build-2 views worker test
        v3_root_b2 = tmp_path / "results_v3_b2"
        _seed_v3_spend(v3_root_b2, b1_mem_usd=1.0, b1_prod_dec_usd=1.0)
        up.requests.clear()
        up.script["embeddings"] = [
            (200, {"object": "list", "model": "upstream-embed-1", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}], "usage": {"prompt_tokens": 5, "total_tokens": 5}}),
            (402, {"error": {"type": "provider.quota", "message": "Insufficient balance"}}),
        ]
        monkeypatch.setitem(
            b2.PRODUCT_SPECS,
            "mem0",
            {
                **b2.PRODUCT_SPECS["mem0"],
                "proxy_cache": str(tmp_path / "b2_proxy.sqlite"),
            },
        )
        monkeypatch.setattr(b2, "MEMORY_SIDE_PATH", str(tmp_path / "unused.json"))
        rc_b2 = b2.run_build2_views_worker(
            "mem0",
            cases_path=cases_path,
            build2_root=v3_root_b2 / "build2",
            results_v3_root=v3_root_b2,
            ingest_workers=1,
            fallback_100=False,
        )
        assert rc_b2 == 4
        m_b2 = json.loads((v3_root_b2 / "build2" / "_view_builds" / "mem0" / "manifest.json").read_text(encoding="utf-8"))
        assert m_b2["state"] == "halted_billing"


def test_m4_decider_side_billing_halt_in_table_build2_audit_and_addons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import run_v3_addons as addons
    import run_v3_build2 as b2
    import run_v3_table as tbl
    import v3_dev_audit as dev_audit

    billing_msg = (
        "opencode_cli opencode/glm-5.3-flash: provider.quota: Insufficient balance. "
        "This request is pay-as-you-go, billed to OpenCode Models credits."
    )
    assert is_billing_error_exception(TransportError(billing_msg))

    cases_path = tmp_path / "cases.jsonl"
    cases = _make_cases(2)
    write_jsonl(cases_path, cases)
    v3_root = tmp_path / "results_v3"
    # Table worker creates its own fresh Build-1 cell manifest (no pre-existing manifest to collide with _check_resume).

    orig_tbl_rel = tbl._repo_rel
    orig_b2_rel = b2._repo_rel
    monkeypatch.setattr(tbl, "_repo_rel", lambda p: (tmp_path / p) if str(p).startswith(("results/", "data/")) else orig_tbl_rel(p))
    monkeypatch.setattr(b2, "_repo_rel", lambda p: (tmp_path / p) if str(p).startswith(("results/", "data/")) else orig_b2_rel(p))

    class _QuotaFakeDecider:
        id = "opencode-glm-5.3-flash"
        config_id = "opencode-glm-5.3-flash"
        model = "opencode/glm-5.3-flash"
        model_id = "opencode/glm-5.3-flash"
        provider_id = "opencode"
        transport = "opencode_cli"
        params: dict[str, Any] = {}

        def decide(self, inp: Any) -> Any:
            raise TransportError(billing_msg)

        def snapshot(self) -> dict[str, Any]:
            return {"decider_id": self.config_id, "model_id": self.model_id, "transport": self.transport}

    # 1. Table runner decider halt
    monkeypatch.setattr("memory_bench.engine.opencode_meter.load_step5_decider", lambda *_a, **_k: _QuotaFakeDecider())
    rc_t = tbl.run_worker(
        "opencode-glm-5.3-flash",
        "bm25",
        cases_path=cases_path,
        protocol_path=None,
        table_root=v3_root / "table" / "chat_agent",
        results_v3_root=v3_root,
        parallel=1,
    )
    assert rc_t == 4
    mt = json.loads((v3_root / "table" / "chat_agent" / "opencode-glm-5.3-flash" / "bm25" / "manifest.json").read_text(encoding="utf-8"))
    assert mt["state"] == "halted_billing"

    # 2. Build-2 decider halt (uses independent complete Build-1 tree)
    v3_root_b2 = tmp_path / "results_v3_dec_b2"
    _seed_v3_spend(v3_root_b2, b1_mem_usd=1.0, b1_prod_dec_usd=1.0)
    shared_views = v3_root_b2 / "build2" / "_shared_views" / "mem0"
    shared_views.mkdir(parents=True, exist_ok=True)
    F.append_jsonl(
        shared_views / "views.jsonl",
        [
            {"schema": "memory_bench.view/1", "adapter": "mem0", "config_label": "cfg", "case_id": c.case_id, "budget": 1000, "text": "v", "record_ids": [], "units": ["v"], "usage": {}}
            for c in cases
        ],
    )
    monkeypatch.setitem(b2.PRODUCT_SPECS, "mem0", {**b2.PRODUCT_SPECS["mem0"], "config_label": "cfg"})
    import importlib
    run_mod = importlib.import_module("memory_bench.engine.run")
    monkeypatch.setattr(run_mod, "check_opencode_binary_version", lambda _d: "1.0.0")
    rc_b = b2.run_build2_decider_worker(
        "opencode-glm-5.3-flash",
        "mem0",
        cases_path=cases_path,
        build2_root=v3_root_b2 / "build2",
        results_v3_root=v3_root_b2,
        parallel=1,
    )
    assert rc_b == 4
    mb = json.loads((v3_root_b2 / "build2" / "opencode-glm-5.3-flash" / "mem0" / "manifest.json").read_text(encoding="utf-8"))
    assert mb["state"] == "halted_billing"

    # 3. dev_audit & addons CLI exit code 4 on billing exception
    monkeypatch.setattr(dev_audit, "run_dev_a_audit", lambda **_k: (_ for _ in ()).throw(TransportError(billing_msg)))
    assert dev_audit.main(["--audit-dev-a"]) == 4

    monkeypatch.setattr(addons, "run_addon_b_or_c2", lambda *_a, **_k: (_ for _ in ()).throw(TransportError(billing_msg)))
    assert addons.main(["--addon", "B"]) == 4


def test_m5_partial_build1_tree_refuses_build2_and_paid_addons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Partial Build-1 trees (missing, halted_billing, or failed manifests) refuse Build 2 and every paid add-on."""
    import run_v3_addons as addons
    import run_v3_build2 as b2

    monkeypatch.setattr(
        "memory_bench.engine.opencode_meter.load_step5_decider",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not construct decider when refused")),
    )
    cases_path = tmp_path / "cases.jsonl"
    write_jsonl(cases_path, _make_cases(2))

    # Case (a): missing one decider/system manifest.
    v3_missing = tmp_path / "v3_missing"
    _seed_v3_spend(v3_missing, b1_mem_usd=10.0, b1_prod_dec_usd=7.76)
    (v3_missing / "table" / "chat_agent" / "opencode-qwen3.8-flash" / "graphiti" / "manifest.json").unlink()

    # Case (b): one decider/system halted_billing.
    v3_halted = tmp_path / "v3_halted"
    _seed_v3_spend(v3_halted, b1_mem_usd=10.0, b1_prod_dec_usd=7.76)
    F.write_json(
        v3_halted / "table" / "chat_agent" / "opencode-glm-5.3-flash" / "mem0" / "manifest.json",
        {"run_id": "b1-glm-mem0", "ledger": V3_LEDGER, "state": "halted_billing"},
    )

    # Case (c): one _view_builds manifest failed.
    v3_vb_fail = tmp_path / "v3_vb_fail"
    _seed_v3_spend(v3_vb_fail, b1_mem_usd=10.0, b1_prod_dec_usd=7.76)
    F.write_json(
        v3_vb_fail / "table" / "chat_agent" / "_view_builds" / "graphiti" / "manifest.json",
        {"run_id": "b1-views-graphiti", "ledger": V3_LEDGER, "state": "failed"},
    )

    for v3_partial in (v3_missing, v3_halted, v3_vb_fail):
        with pytest.raises(SpendPlanRefusal, match="Build 1 is incomplete"):
            evaluate_v3_spend_gate(v3_partial)
        for fb in (False, True):
            with pytest.raises(SpendPlanRefusal, match="Build 1 is incomplete"):
                b2.run_build2_views_worker(
                    "mem0",
                    cases_path=cases_path,
                    build2_root=v3_partial / "build2",
                    results_v3_root=v3_partial,
                    fallback_100=fb,
                )
        with pytest.raises(SpendPlanRefusal, match="Build 1 is incomplete"):
            b2.run_build2_decider_worker(
                "haiku-5-5",
                "mem0",
                cases_path=cases_path,
                build2_root=v3_partial / "build2",
                results_v3_root=v3_partial,
                fallback_100=False,
            )
        with pytest.raises(SpendPlanRefusal, match="Build 1 is incomplete"):
            addons.run_addon_a(
                cases_path=cases_path,
                shared_views_root=v3_partial / "table" / "chat_agent" / "_shared_views",
                out_dir=v3_partial / "addons" / "addon_a",
                results_v3_root=v3_partial,
                pilot=False,
            )
        for addon in ("B", "C2"):
            with pytest.raises(SpendPlanRefusal, match="Build 1 is incomplete"):
                addons.run_addon_b_or_c2(
                    addon,
                    cases_path=cases_path,
                    shared_views_root=v3_partial / "table" / "chat_agent" / "_shared_views",
                    out_dir=v3_partial / "addons" / f"addon_{addon.lower()}",
                    results_v3_root=v3_partial,
                )


def test_m5_memory_side_fallback_sums_all_spend_files(tmp_path: Path) -> None:
    """When _view_builds is absent, memory-side fallback sums every product spend.json, not only the first."""
    v3_root = tmp_path / "v3_fallback"
    _seed_v3_spend(v3_root, b1_mem_usd=3.25, b1_prod_dec_usd=4.0, with_view_builds=False)
    b1_table = v3_root / "table" / "chat_agent"
    extra = [
        ("haiku-5-5", "langmem", 4.50, 2.00),
        ("haiku-5-5", "graphiti", 2.25, 1.00),
        ("opencode-deepseek-v4.1-flash", "mem0", 1.00, 0.76),
    ]
    for did, prod, mem_usd, dec_usd in extra:
        F.write_json(
            b1_table / did / prod / F.SPEND,
            stamp_v3_spend(
                {
                    "schema": "memory_bench.spend/1",
                    "total_usd": round(mem_usd + dec_usd, 6),
                    "memory_side_usd": mem_usd,
                    "decider_usd": dec_usd,
                },
                run_cap_usd=106.0,
            ),
        )
    plan = evaluate_v3_spend_gate(v3_root)
    assert plan["measured_build1_memory_usd"] == pytest.approx(11.0)
    assert plan["measured_build1_product_decider_usd"] == pytest.approx(7.76)


@pytest.mark.parametrize("status", [401, 402, 403])
@pytest.mark.parametrize("swallow_error", [False, True])
def test_n8_memory_side_halts_on_401_402_403_without_markers(
    tmp_path: Path, status: int, swallow_error: bool
) -> None:
    """Any HTTP 401/402/403 reply (even without quota/balance text) halts memory-side ingest with BillingHalted."""
    from memory_bench.deciders.transports import urllib_opener

    assert is_billing_error_reply(status, '{"error":{"message":"access denied"}}')
    cases = _make_cases(3)
    with FakeUpstream() as up:
        up.script["embeddings"] = [
            (200, {"object": "list", "model": "upstream-embed-1", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}], "usage": {"prompt_tokens": 5, "total_tokens": 5}}),
            (status, {"error": {"type": "auth_error", "message": "access denied"}}),
        ]

        class SwallowingProbe(ProbeProductAdapter):
            def ingest(self, records):
                try:
                    super().ingest(records)
                except RuntimeError:
                    self.inner.ingest(records)

            def retrieve(self, query: str, budget_tokens: int) -> Retrieved:
                try:
                    return super().retrieve(query, budget_tokens)
                except RuntimeError:
                    got = self.inner.retrieve(query, budget_tokens)
                    got.usage = self.scope.usage()
                    return got

        adapter_cls = SwallowingProbe if swallow_error else ProbeProductAdapter
        ms_cfg = memory_side(up, retries=0)
        run_dir = tmp_path / f"run_{status}_{swallow_error}"
        cache_path = tmp_path / f"cache_{status}_{swallow_error}.sqlite"

        with V3ProductProxy(ms_cfg, run_dir=run_dir, cache_path=cache_path, cap_usd=10.0) as proxy:
            ad = adapter_cls(proxy)
            expect = {(ad.name, ad.config_label): ("cfg-sha", ad.product_version)}
            store = ViewStore(run_dir / "views.jsonl", expect, str(ms_cfg["id"]))
            health = _Health([ad])

            with pytest.raises(BillingHalted):
                view_stage(
                    cases,
                    [({"product": "probe"}, ad)],
                    proxy,
                    store,
                    health,
                    workers=1,
                    budget=1000,
                    make_adapter=lambda _: adapter_cls(proxy),
                    done=lambda cid, a: False,
                    progress=lambda: None,
                    expect=expect,
                )
            assert proxy.call_summary()["billing_halted"] == 1

        view_rows = [json.loads(line) for line in (run_dir / "views.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert [r["case_id"] for r in view_rows] == ["case-m4-1"]
        assert health.report("r", {})["adapters"][0]["errors"] == 0
        assert up.count("embeddings") == 2

        guarded = make_billing_guard_opener(
            lambda _u, _d, _h, _t: (status, b'{"error":{"message":"denied"}}')
        )
        assert guarded("http://unused", b"{}", {}, 1.0)[0] == status
        assert guarded.billing_halted is True  # type: ignore[attr-defined]
