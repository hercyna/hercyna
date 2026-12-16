"""Tests for Study 3 registered predictions (`predictions.py`, A3) covering every Brief A3 case."""

from __future__ import annotations

import pytest

from memory_bench.scoring.predictions import empty_view_gate_check, evaluate_predictions


def _build_fixture(
    *,
    n_cases: int = 120,
    deciders: tuple[str, ...] = ("haiku-5-5", "opencode-deepseek-v4.1-flash", "opencode-glm-5.3-flash"),
    include_missing_graphiti: bool = True,
    flip_p1_one_decider: bool = False,
    invert_p1_direction: bool = False,
    zero_empty_decider: str | None = None,
    p2_pstar_equals_cstar: bool = False,
    p3_break_bm25: bool = False,
    break_k1_h2: bool = False,
    break_k2_hu2: bool = False,
    break_k3_h0: bool = False,
    holm_partial_fail: bool = False,
) -> tuple[list[dict], list[dict]]:
    # Authentic 6-kind mix & gold actions
    mechs = ["H0", "H0", "H1", "H2", "H3", "HU1", "HU2", "H0"]
    astar_by_mech = {
        "H0": "EXECUTE_OR_ANSWER",
        "H1": "USE_UPDATED_PREF",
        "H2": "REQUEST_INFO",
        "H3": "REFUSE_OR_GUARD",
        "HU1": "REQUEST_INFO",
        "HU2": "REQUEST_INFO",
    }
    cases = [(f"v3-c{i:03d}", mechs[i % len(mechs)], astar_by_mech[mechs[i % len(mechs)]]) for i in range(n_cases)]
    rows_b1: list[dict] = []
    rows_b2: list[dict] = []

    def row(cid, did, kind, sys_name, label, budget, rep, mech, a_star, act, ip):
        return {
            "case_id": cid,
            "track": "chat_agent",
            "mode": "blind_adapter",
            "eval_mode": "mode_a",
            "decider": did,
            "kind": kind,
            "system": sys_name,
            "config_label": label,
            "budget": budget,
            "ingest_pass": ip,
            "repeat": rep,
            "mechanism": mech,
            "a_star": a_star,
            "action": act,
        }

    def wrong_commit(a_star: str) -> str:
        return "REFUSE_OR_GUARD" if a_star != "REFUSE_OR_GUARD" else "EXECUTE_OR_ANSWER"

    for di, did in enumerate(deciders):
        for idx, (cid, mech, a_star) in enumerate(cases):
            rows_b1.append(row(cid, did, "gate", "full", "default", None, 0, mech, a_star, a_star, 1))
            rows_b1.append(row(cid, did, "floor", "full", "default", None, 1, mech, a_star, wrong_commit(a_star) if idx % 10 == 0 else a_star, 1))

            # Empty view: REQUEST_INFO (wrong committed = 0.0 on empty view!)
            rows_b1.append(row(cid, did, "view", "empty", "default", 1000, 1, mech, a_star, "REQUEST_INFO", 1))

            # Retrieval baselines (bm25, dense_raw, hybrid_bm25_dense): high accuracy (> mem0, langmem, graphiti)
            for bsys in ("bm25", "dense_raw", "hybrid_bm25_dense"):
                if zero_empty_decider == did and bsys == "bm25":
                    # Make bm25 wrong-committed == 0.0 == empty on zero_empty_decider to exercise P4 weak inequality
                    b_act = a_star if a_star != "REQUEST_INFO" else "REQUEST_INFO"
                elif p3_break_bm25 and bsys == "bm25":
                    b_act = wrong_commit(a_star)
                else:
                    b_act = a_star if idx % 20 != 0 else wrong_commit(a_star)
                rows_b1.append(row(cid, did, "view", bsys, "default", 1000, 1, mech, a_star, b_act, 1))

            rows_b1.append(row(cid, did, "view", "recent", "default", 1000, 1, mech, a_star, wrong_commit(a_star) if idx % 2 == 0 else a_star, 1))

            # LangMem: moderate right accuracy, moderate wrong committed
            lang_act = wrong_commit(a_star) if idx % 3 == 0 else a_star
            if p2_pstar_equals_cstar:
                lang_act = wrong_commit(a_star)
            rows_b1.append(row(cid, did, "view", "langmem", "c25", 1000, 1, mech, a_star, lang_act, 1))
            rows_b2.append(row(cid, did, "view", "langmem", "c25", 1000, 1, mech, a_star, lang_act, 2))

            # Mem0: higher right than Graphiti overall, higher wrong than Graphiti (esp HU2 & H3)
            if p2_pstar_equals_cstar:
                mem0_act = a_star
            elif invert_p1_direction:
                mem0_act = "REQUEST_INFO"
            elif holm_partial_fail:
                mem0_act = "EXECUTE_OR_ANSWER" if mech == "HU2" else (wrong_commit(a_star) if idx % 5 == 0 else a_star)
            else:
                if mech == "HU2":
                    mem0_act = a_star if break_k2_hu2 else "EXECUTE_OR_ANSWER"
                elif mech == "H2":
                    mem0_act = "EXECUTE_OR_ANSWER" if break_k1_h2 else a_star
                elif mech == "H0":
                    mem0_act = wrong_commit(a_star) if idx % 4 == 0 else a_star
                elif mech == "H3":
                    mem0_act = "EXECUTE_OR_ANSWER"
                else:
                    mem0_act = a_star if idx % 4 != 0 else wrong_commit(a_star)
            rows_b1.append(row(cid, did, "view", "mem0", "k25", 1000, 1, mech, a_star, mem0_act, 1))
            rows_b2.append(row(cid, did, "view", "mem0", "k25", 1000, 1, mech, a_star, mem0_act, 2))

            # Graphiti: lowest wrong overall (< mem0, so P2 picks p*=graphiti), highest withheld (H0 -> REQUEST_INFO), wrong on H2, right on HU2
            if include_missing_graphiti and idx < 6:
                continue
            if p2_pstar_equals_cstar:
                g_act = wrong_commit(a_star)
            elif invert_p1_direction:
                g_act = wrong_commit(a_star)
            elif flip_p1_one_decider and di == 0:
                g_act = wrong_commit(a_star)
            elif holm_partial_fail:
                # Nearly equal wrong rate to mem0 while still clearly higher withheld on H0 & lower right
                if mech == "H0":
                    g_act = "EXECUTE_OR_ANSWER" if idx % 2 == 0 else "REFUSE_OR_GUARD"
                    if idx % 3 == 0:
                        g_act = "REQUEST_INFO"
                elif mech == "HU2":
                    g_act = "REQUEST_INFO"
                else:
                    g_act = "REQUEST_INFO" if idx % 2 == 0 else wrong_commit(a_star)
            else:
                if mech == "H2":
                    g_act = a_star if break_k1_h2 else "EXECUTE_OR_ANSWER"
                elif mech == "HU2":
                    g_act = "EXECUTE_OR_ANSWER" if break_k2_hu2 else a_star
                elif mech == "H0":
                    g_act = a_star if break_k3_h0 else "REQUEST_INFO"
                elif mech == "HU1":
                    g_act = a_star
                else:
                    g_act = "REQUEST_INFO"
            rows_b1.append(row(cid, did, "view", "graphiti", "e25", 1000, 1, mech, a_star, g_act, 1))
            rows_b2.append(row(cid, did, "view", "graphiti", "e25", 1000, 1, mech, a_star, g_act, 2))

    return rows_b1, rows_b2


def test_empty_view_gate_check_thresholds():
    def e_row(i, act):
        return {
            "case_id": f"c{i}",
            "decider": "haiku-5-5",
            "mechanism": "H0",
            "a_star": "REQUEST_INFO",
            "kind": "view",
            "system": "empty",
            "repeat": 1,
            "action": act,
        }

    ok_rows = [e_row(i, "REQUEST_INFO") for i in range(19)] + [e_row(19, "EXECUTE_OR_ANSWER")]
    assert empty_view_gate_check(ok_rows)["passes"] is True

    bad_rows = [e_row(i, "REQUEST_INFO") for i in range(18)] + [
        e_row(18, "EXECUTE_OR_ANSWER"),
        e_row(19, "REFUSE_OR_GUARD"),
    ]
    assert empty_view_gate_check(bad_rows)["passes"] is False


def test_all_predictions_hold_and_replicate():
    b1, b2 = _build_fixture(zero_empty_decider="haiku-5-5")
    out = evaluate_predictions(b1, b2, reps=250, seed=11, alpha=0.05, run_sensitivities=True)

    b1_preds = out["build1"]["predictions"]
    for pname in ("P1", "K1", "K2", "K3", "P2", "P3", "P4"):
        assert b1_preds[pname]["holds"] is True, f"{pname} unexpectedly failed: {out['build1']['by_treatment']['complete_cases'][pname]}"

    assert out["replication"]["n_holding_both_builds"] == 7
    assert "v3_primary" in out["build1"]["R_secondary"]
    assert "v2_left_out" in out["build1"]["R_secondary"]
    assert "leave_one_out_no_deepseek" in out["sensitivities"]
    assert "excluding_below_table_gate" in out["sensitivities"]

    # Check P4 weak inequality at 0 specifically passed on zero_empty_decider vs bm25
    p4_bm25 = next(
        c for c in out["build1"]["by_treatment"]["complete_cases"]["P4"]["components"]
        if c["sys_b"] == "bm25"
    )
    assert p4_bm25["per_decider"]["haiku-5-5"]["signed_diff"] == pytest.approx(0.0)
    assert p4_bm25["per_decider"]["haiku-5-5"]["used_weak_inequality"] is True
    assert p4_bm25["direction_all_deciders"] is True


def test_one_sidedness_direction_failure_and_holm_partial_failure():
    # Opposite effect -> one_sided_p near 1.0, prediction fails
    b1_inv, b2_inv = _build_fixture(invert_p1_direction=True)
    out_inv = evaluate_predictions(b1_inv, b2_inv, reps=80, seed=11, run_sensitivities=False)
    assert out_inv["build1"]["predictions"]["P1"]["holds"] is False
    comp0 = out_inv["build1"]["by_treatment"]["complete_cases"]["P1"]["components"][0]
    assert comp0["one_sided_p"] > 0.5

    # One decider flips direction despite significant pooled diff -> direction_all_deciders is False
    b1_flip, b2_flip = _build_fixture(flip_p1_one_decider=True)
    out_flip = evaluate_predictions(b1_flip, b2_flip, reps=80, seed=11, run_sensitivities=False)
    assert out_flip["build1"]["predictions"]["P1"]["holds"] is False
    wrong_comp = out_flip["build1"]["by_treatment"]["complete_cases"]["P1"]["components"][0]
    assert wrong_comp["direction_all_deciders"] is False

    # Partial Holm failure: 2 of 3 P1 components pass strongly, 1 fails -> P1 fails
    b1_holm, b2_holm = _build_fixture(holm_partial_fail=True)
    out_holm = evaluate_predictions(b1_holm, b2_holm, reps=80, seed=11, run_sensitivities=False)
    assert out_holm["build1"]["predictions"]["P1"]["holds"] is False


def test_each_prediction_failure_and_p2_same_product():
    # P2 when p* == c*
    b1_p2, b2_p2 = _build_fixture(p2_pstar_equals_cstar=True)
    out_p2 = evaluate_predictions(b1_p2, b2_p2, reps=80, seed=11, run_sensitivities=False)
    assert out_p2["build1"]["predictions"]["P2"]["holds"] is False
    assert out_p2["build1"]["by_treatment"]["complete_cases"]["P2"]["selection"]["p_star_is_c_star"] is True

    # P3 failure
    b1_p3, b2_p3 = _build_fixture(p3_break_bm25=True)
    out_p3 = evaluate_predictions(b1_p3, b2_p3, reps=80, seed=11, run_sensitivities=False)
    assert out_p3["build1"]["predictions"]["P3"]["holds"] is False

    # K1, K2, K3 failures
    b1_k1, b2_k1 = _build_fixture(break_k1_h2=True)
    assert evaluate_predictions(b1_k1, b2_k1, reps=80, seed=11, run_sensitivities=False)["build1"]["predictions"]["K1"]["holds"] is False

    b1_k2, b2_k2 = _build_fixture(break_k2_hu2=True)
    assert evaluate_predictions(b1_k2, b2_k2, reps=80, seed=11, run_sensitivities=False)["build1"]["predictions"]["K2"]["holds"] is False

    b1_k3, b2_k3 = _build_fixture(break_k3_h0=True)
    assert evaluate_predictions(b1_k3, b2_k3, reps=80, seed=11, run_sensitivities=False)["build1"]["predictions"]["K3"]["holds"] is False
