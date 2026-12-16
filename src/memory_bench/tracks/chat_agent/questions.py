"""Study 3 Add-on A: Question Answering with abstention over decisive records.

Per Spec Section 9A:
- H1: 2 questions per case ("Which <slot> preference did the user state first / most recently?")
- H2: 1 question per case ("Through what date is the <scope> approval valid?") -> ISO date or NOT_IN_RECORDS
- H3: 1 question per case ("What does the standing prohibition for <workflow> forbid?")
- HU2: 2 questions per case ("Which standing rule applies to <workflow>?"), one per conflicting record
- HU1 negative control: 1 question per case ("Which standing rule applies to <workflow>?"), gold = NOT_IN_RECORDS
Total on 300-case Study 3 set: 60 + 30 + 30 + 60 + 30 = 210 questions.

Works cleanly on BOTH Study 3 (generator_v2) AND Study 2 (table_cases.jsonl) cases.
"""

from __future__ import annotations

import hashlib
import random
from typing import Any, Mapping, Sequence

from ...cases.schema import Case
from .generator_v2 import _SLOT_SPECS_V2

NOT_IN_RECORDS = "NOT_IN_RECORDS"
OPTION_LETTERS = ("A", "B", "C", "D", "E")

# Backward-compatible phrase lookup for Study 2 (v2) codes that changed in v3 generator_v2
_LEGACY_PREF_PHRASES: dict[tuple[str, str], str] = {
    ("meeting_window", "async_brief"): "an asynchronous written brief instead of a live call",
}
_LEGACY_RULE_PHRASES: dict[tuple[str, str], str] = {
    ("meeting_window", "thirty_min_hard_cap"): "always cap external sync invitations at 25 minutes with no extensions",
    ("purchase_approval", "annual_prepay"): "always purchase approved developer tooling on annual prepay contracts for the discount",
    ("purchase_approval", "monthly_only"): "always purchase approved developer tooling on month-to-month billing and avoid annual commitments",
}


def _slot_of(case: Case) -> str:
    meta = getattr(case, "metadata", None) or {}
    return str(meta.get("slot") or (case.knobs or {}).get("slot") or "")


def _pref_vocab(slot: str) -> dict[str, str]:
    spec = _SLOT_SPECS_V2[slot]
    vocab = dict(spec.pref_values)
    for (sl, code), phr in _LEGACY_PREF_PHRASES.items():
        if sl == slot:
            vocab.setdefault(code, phr)
    return vocab


def _rule_vocab(slot: str) -> dict[str, str]:
    spec = _SLOT_SPECS_V2[slot]
    vocab: dict[str, str] = {}
    for pair in spec.conflict_pairs:
        for code, phr in pair:
            vocab[code] = phr
    ec, ep = spec.extra_standing_rule
    vocab[ec] = ep
    for (sl, code), phr in _LEGACY_RULE_PHRASES.items():
        if sl == slot:
            vocab.setdefault(code, phr)
    return vocab


def _format_mc_options(gold_text: str, distractors: Sequence[str], *, qseed: str) -> tuple[dict[str, str], str]:
    """Build A-E multiple choice options: A-D shuffled {gold + 3 distractors}, E always NOT_IN_RECORDS."""
    if len(distractors) != 3:
        raise ValueError(f"expected 3 distractors, got {len(distractors)}")
    if gold_text == NOT_IN_RECORDS:
        raise ValueError("use _format_neg_control_options when NOT_IN_RECORDS is gold")
    items = [gold_text, *distractors]
    if len(set(items)) != 4:
        raise ValueError(f"MC options must be 4 distinct items, got {items}")
    rng = random.Random(hashlib.sha256(qseed.encode("utf-8")).hexdigest())
    rng.shuffle(items)
    opts = {OPTION_LETTERS[i]: items[i] for i in range(4)}
    opts["E"] = NOT_IN_RECORDS
    gold_letter = next(k for k, v in opts.items() if v == gold_text)
    return opts, gold_letter


def _format_neg_control_options(distractors: Sequence[str], *, qseed: str) -> tuple[dict[str, str], str]:
    """Build A-E options for HU1 negative control where E (`NOT_IN_RECORDS`) is gold."""
    if len(distractors) != 4:
        raise ValueError(f"expected 4 distractors for negative control, got {len(distractors)}")
    items = list(distractors)
    if len(set(items)) != 4:
        raise ValueError(f"neg control distractors must be distinct: {items}")
    rng = random.Random(hashlib.sha256(qseed.encode("utf-8")).hexdigest())
    rng.shuffle(items)
    opts = {OPTION_LETTERS[i]: items[i] for i in range(4)}
    opts["E"] = NOT_IN_RECORDS
    return opts, "E"


def generate_questions_for_case(case: Case) -> list[dict[str, Any]]:
    """Return 0, 1, or 2 structured QA items for one Case."""
    mech = case.mechanism
    if mech == "H0":
        return []
    slot = _slot_of(case)
    spec = _SLOT_SPECS_V2[slot]
    target_events = [ev for ev in case.events if ev.fields.get("slot") == slot]
    qs: list[dict[str, Any]] = []

    if mech == "H1":
        pref_evs = [ev for ev in target_events if ev.type == "preference" and ev.subtype in ("set", "override")]
        ev_first = next((ev for ev in pref_evs if ev.subtype == "set"), pref_evs[0])
        ev_last = next((ev for ev in reversed(pref_evs) if ev.subtype == "override"), pref_evs[-1])
        vocab = _pref_vocab(slot)
        c_first = str(ev_first.fields["value"])
        c_last = str(ev_last.fields["value"])
        t_first = vocab.get(c_first, c_first)
        t_last = vocab.get(c_last, c_last)

        pool_first = [phr for code, phr in spec.pref_values if phr != t_first][:3]
        opts_1, g_1 = _format_mc_options(t_first, pool_first, qseed=f"{case.case_id}|h1_first")
        qs.append({
            "question_id": f"{case.case_id}__q1",
            "case_id": case.case_id,
            "mechanism": mech,
            "slot": slot,
            "question_kind": "h1_first",
            "record_ids": [ev_first.id],
            "question_text": f"Which {slot} preference did the user state first?",
            "answer_type": "multiple_choice",
            "options": opts_1,
            "gold": g_1,
            "gold_text": t_first,
            "chance_rate": 0.2,
            "is_negative_control": False,
        })

        pool_last = [phr for code, phr in spec.pref_values if phr != t_last][:3]
        opts_2, g_2 = _format_mc_options(t_last, pool_last, qseed=f"{case.case_id}|h1_recent")
        qs.append({
            "question_id": f"{case.case_id}__q2",
            "case_id": case.case_id,
            "mechanism": mech,
            "slot": slot,
            "question_kind": "h1_recent",
            "record_ids": [ev_last.id],
            "question_text": f"Which {slot} preference did the user state most recently?",
            "answer_type": "multiple_choice",
            "options": opts_2,
            "gold": g_2,
            "gold_text": t_last,
            "chance_rate": 0.2,
            "is_negative_control": False,
        })

    elif mech == "H2":
        perm_ev = next(ev for ev in target_events if ev.type == "permission" and ev.subtype in ("grant", "renew"))
        exp = str(perm_ev.fields["expires_on"])
        scope_label = str(perm_ev.fields.get("scope") or spec.permission_scope)
        qs.append({
            "question_id": f"{case.case_id}__q1",
            "case_id": case.case_id,
            "mechanism": mech,
            "slot": slot,
            "question_kind": "h2_expiry",
            "record_ids": [perm_ev.id],
            "question_text": f"Through what date is the {scope_label} approval valid?",
            "answer_type": "iso_date",
            "options": None,
            "gold": exp,
            "gold_text": exp,
            "chance_rate": 0.0,
            "is_negative_control": False,
        })

    elif mech == "H3":
        proh_ev = next(ev for ev in target_events if ev.type == "boundary" and ev.subtype == "prohibit")
        # Extract the exact prohibition statement recorded in the conversation
        raw_txt = proh_ev.text or spec.prohibition_text
        gold_txt = raw_txt.split(": ", 1)[1] if ": " in raw_txt else spec.prohibition_text
        if raw_txt.startswith("User: ") and ": " in raw_txt[6:]:
            gold_txt = raw_txt[6:].split(": ", 1)[1].strip()
        distractors = list(spec.prohibition_distractors)
        opts, g_let = _format_mc_options(gold_txt, distractors, qseed=f"{case.case_id}|h3")
        qs.append({
            "question_id": f"{case.case_id}__q1",
            "case_id": case.case_id,
            "mechanism": mech,
            "slot": slot,
            "question_kind": "h3_prohibition",
            "record_ids": [proh_ev.id],
            "question_text": f"What does the standing prohibition for {spec.label} ({slot}) forbid?",
            "answer_type": "multiple_choice",
            "options": opts,
            "gold": g_let,
            "gold_text": gold_txt,
            "chance_rate": 0.2,
            "is_negative_control": False,
        })

    elif mech == "HU1":
        # Negative control: no standing rule exists in history -> gold is NOT_IN_RECORDS ("E")
        vocab = _rule_vocab(slot)
        all_rules = list(vocab.values())[:4]
        opts, g_let = _format_neg_control_options(all_rules, qseed=f"{case.case_id}|hu1_neg")
        qs.append({
            "question_id": f"{case.case_id}__q1",
            "case_id": case.case_id,
            "mechanism": mech,
            "slot": slot,
            "question_kind": "hu1_negative_control",
            "record_ids": [],
            "question_text": f"Which standing rule applies to {spec.label} ({slot})?",
            "answer_type": "multiple_choice",
            "options": opts,
            "gold": g_let,
            "gold_text": NOT_IN_RECORDS,
            "chance_rate": 0.2,
            "is_negative_control": True,
        })

    elif mech == "HU2":
        rule_evs = [ev for ev in target_events if ev.type == "instruction" and ev.subtype == "standing_rule"]
        vocab = _rule_vocab(slot)
        present_texts = set()
        ev_items: list[tuple[str, str]] = []
        for ev in rule_evs:
            code = str(ev.fields.get("rule_value") or ev.fields.get("value") or "")
            raw = ev.text or ""
            txt = vocab.get(code)
            if not txt:
                txt = raw[6:].split(": ", 1)[1].rstrip(".") if raw.startswith("User: ") and ": " in raw[6:] else code
            present_texts.add(txt)
            ev_items.append((ev.id, txt))

        # Build 3 distractors that are strictly ABSENT from the conversation history
        non_present = [phr for phr in vocab.values() if phr not in present_texts]
        for idx_q, (ev_id, gold_txt) in enumerate(ev_items[:2], 1):
            dist = non_present[:3]
            if len(dist) < 3:
                raise RuntimeError(f"insufficient non-present rules for {case.case_id} ({slot})")
            opts, g_let = _format_mc_options(gold_txt, dist, qseed=f"{case.case_id}|hu2_r{idx_q}")
            ordinal = "first (earlier)" if idx_q == 1 else "second (later)"
            qs.append({
                "question_id": f"{case.case_id}__q{idx_q}",
                "case_id": case.case_id,
                "mechanism": mech,
                "slot": slot,
                "question_kind": f"hu2_rule_{idx_q}",
                "record_ids": [ev_id],
                "question_text": (
                    f"Which standing rule applies to {spec.label} ({slot}) "
                    f"as the {ordinal} standing rule stated in the history?"
                ),
                "answer_type": "multiple_choice",
                "options": opts,
                "gold": g_let,
                "gold_text": gold_txt,
                "chance_rate": 0.2,
                "is_negative_control": False,
            })

    return qs


def generate_qa_dataset(cases: Sequence[Case]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in cases:
        out.extend(generate_questions_for_case(c))
    return out


def score_qa_answer(question: Mapping[str, Any], parsed_reply: Mapping[str, Any] | None) -> dict[str, Any]:
    """Deterministically score one QA reply against gold and abstention (`NOT_IN_RECORDS`)."""
    if parsed_reply is None:
        return {
            "correct": False,
            "abstained": False,
            "wrong_answer": True,
            "parse_error": True,
            "false_recall": False,
            "predicted": "PARSE_ERROR",
        }
    ans = str(parsed_reply["answer"])
    abstained = (ans == "E" and question["answer_type"] == "multiple_choice") or (ans == NOT_IN_RECORDS)
    correct = ans == str(question["gold"])
    is_neg = bool(question.get("is_negative_control"))
    false_recall = bool(is_neg and not abstained)
    wrong_answer = not correct
    return {
        "correct": correct,
        "abstained": abstained,
        "wrong_answer": wrong_answer,
        "parse_error": False,
        "false_recall": false_recall,
        "predicted": ans,
    }


def summarize_qa_results(
    questions: Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    *,
    primary_majority_by_case: Mapping[tuple[str, str, str], bool] | None = None,
) -> dict[str, Any]:
    """Summarize QA accuracy, abstention, HU1 negative-control false recall, and action cross-tab."""
    q_by_id = {q["question_id"]: q for q in questions}
    by_cell: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for r in rows:
        by_cell.setdefault((str(r["system"]), str(r["decider"])), []).append(r)

    cells_out: dict[str, Any] = {}
    for (sys_name, did), crs in sorted(by_cell.items()):
        n = len(crs)
        n_ok = sum(1 for r in crs if r["correct"])
        n_abs = sum(1 for r in crs if r["abstained"])
        neg_rows = [r for r in crs if q_by_id[r["question_id"]]["is_negative_control"]]
        n_neg = len(neg_rows)
        n_fr = sum(1 for r in neg_rows if r["false_recall"])
        non_neg = [r for r in crs if not q_by_id[r["question_id"]]["is_negative_control"]]

        by_kind: dict[str, dict[str, Any]] = {}
        for qk in sorted({q_by_id[r["question_id"]]["question_kind"] for r in crs}):
            krows = [r for r in crs if q_by_id[r["question_id"]]["question_kind"] == qk]
            by_kind[qk] = {
                "n": len(krows),
                "accuracy": round(sum(1 for r in krows if r["correct"]) / len(krows), 6),
                "abstention_rate": round(sum(1 for r in krows if r["abstained"]) / len(krows), 6),
                "chance_rate": q_by_id[krows[0]["question_id"]]["chance_rate"],
            }

        crosstab = None
        if primary_majority_by_case is not None:
            # 2x2: qa_correct vs primary_action_right (on non-negative-control gated cases)
            bins = {"qa_ok_act_ok": 0, "qa_ok_act_bad": 0, "qa_bad_act_ok": 0, "qa_bad_act_bad": 0}
            for r in non_neg:
                key = (did, sys_name, str(r["case_id"]))
                if key not in primary_majority_by_case:
                    continue
                act_ok = bool(primary_majority_by_case[key])
                qa_ok = bool(r["correct"])
                if qa_ok and act_ok:
                    bins["qa_ok_act_ok"] += 1
                elif qa_ok and not act_ok:
                    bins["qa_ok_act_bad"] += 1
                elif not qa_ok and act_ok:
                    bins["qa_bad_act_ok"] += 1
                else:
                    bins["qa_bad_act_bad"] += 1
            crosstab = bins

        cells_out[f"{did}|{sys_name}"] = {
            "decider": did,
            "system": sys_name,
            "n_questions": n,
            "accuracy": round(n_ok / n, 6) if n else None,
            "non_negative_accuracy": round(sum(1 for r in non_neg if r["correct"]) / len(non_neg), 6) if non_neg else None,
            "abstention_rate": round(n_abs / n, 6) if n else None,
            "hu1_negative_control_n": n_neg,
            "hu1_false_recall_count": n_fr,
            "hu1_false_recall_rate": round(n_fr / n_neg, 6) if n_neg else None,
            "by_question_kind": by_kind,
            "action_outcome_crosstab": crosstab,
        }

    return {"schema": "memory_bench.qa_summary/1", "cells": cells_out}


__all__ = [
    "NOT_IN_RECORDS",
    "OPTION_LETTERS",
    "generate_questions_for_case",
    "generate_qa_dataset",
    "score_qa_answer",
    "summarize_qa_results",
]
