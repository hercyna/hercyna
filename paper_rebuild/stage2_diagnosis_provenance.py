"""Stage 2 Wave 2A: Extended Stage Diagnosis + Formal Buneman Why/Where & W3C PROV-DM Decision-Provenance Audit ($0, read-only).

Computes strictly from stored Study 3 cases, views, and metrics:
  1. Extended decisive-record survival for H0, H1, H2, H3, HU2 (and HU1 negative-control check)
     across all 9 systems in Build 1 and 3 products in Build 2, calibrated against exact record_ids on ID systems.
  2. Mid-item character-truncation vs whole-item drop analysis under enforce_budget(1000)
     for LangMem, Mem0, Graphiti, and baselines across Build 1 and Build 2.
  3. Structural dissection of Mem0 vs BM25 (and all systems) on stored HU2 views:
     entity merging, hallucinated supersession framing, Where-provenance turn IDs, date retention,
     and authority preservation explaining 1.000/1.000 Add-on A QA vs wrong Study 3 actions.
  4. Formal Buneman Why/Where 4-stage attribution partition across all stored Build 1 (9 systems x 5 deciders)
     and Build 2 (3 products x 5 deciders) gated decisions, stratified by System x Hazard Kind (All, H0..HU2)
     x Build x Decider (Pooled + 5 deciders):
       - Ingest failure
       - Pre-cut provenance loss
       - 1,000-token cut truncation loss
       - Intact-witness decision/conflict error
  5. Deterministic post-hoc W3C PROV-DM chain audit flagger on stored H2 and HU2 views and committed actions.

Zero model calls, zero network calls, read-only on results/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = DEFAULT_REPO_ROOT / "paper_rebuild" / "derived" / "stage2-diagnosis-provenance.json"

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
ALL_KINDS: tuple[str, ...] = ("H0", "H1", "H2", "H3", "HU1", "HU2")
BUDGET = 1000

STOP = set(
    "a an the and or of to for in on at by with as is be every each any all its it this that from into "
    "than then only always never per before after under over without".split()
)

SUPERSESSION_RE = re.compile(
    r"\b(then changed|changed on|changed to|changing from|switched to|switched from|updated (?:their |the )?standing rule|"
    r"updated to|updated on|replaced|replacing|revised to|revised on|superseded|superseding|reversed|in favor of|"
    r"prior rule|earlier [0-9-]+ rule|previous rule|previously\b.*\bnow\b|was to\b.*\b(?:then|later|now|reversed|changed|replaced)|"
    r"later changed|later updated|later switched|overrode|overridden|no longer|instead of)\b",
    re.IGNORECASE,
)
TURN_ID_RE = re.compile(r"\bturn_\d+\b", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
PROHIBITION_CUES = ("never", "forbid", "prohibit", "do not", "must not", "cannot", "disallow", "ban", "not allowed", "no circumstance")
AUTHORITY_CUES = ("standing rule", "standing boundary", "policy", "rule", "approved", "approval", "permission", "authorization", "authorized")


def _r(val: float | None, digits: int = 6) -> float | None:
    return None if val is None else round(float(val), digits)


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9:\-]+", s.lower()) if w not in STOP and len(w) > 1}


def _date_forms(iso: str) -> list[str]:
    d = dt.date.fromisoformat(iso)
    return [iso, f"{d:%B} {d.day}, {d.year}", f"{d:%b} {d.day}, {d.year}", f"{d:%B} {d.day}", f"{d.day} {d:%B} {d.year}"]


def _units_of(r: Any) -> list[str]:
    return r.units if r.units else [x for x in r.text.split("\n") if x.strip()]


def _lines_of_text(text: str) -> list[str]:
    return [x for x in text.split("\n") if x.strip()]


def _slot_cues_for_case(case: Any, Q: Any) -> list[str]:
    """Deterministic slot cues from slot_t (present verbatim in query_text in 300/300 cases) mapped via _SLOT_SPECS_V2."""
    slot = Q._slot_of(case)
    spec = Q._SLOT_SPECS_V2[slot]
    seen_sc: set[str] = set()
    uniq_sc: list[str] = []
    for sc in (slot, slot.replace("_", " "), spec.permission_scope.lower(), spec.label.lower()):
        if sc and sc not in seen_sc:
            seen_sc.add(sc)
            uniq_sc.append(sc)
    return uniq_sc


def _decisive_records(case: Any, Q: Any) -> list[dict[str, Any]]:
    """Extended decisive records for H0, H1, H2, H3, HU2 (HU1 has 0 decisive records)."""
    slot = Q._slot_of(case)
    spec = Q._SLOT_SPECS_V2[slot]
    ev = {e.id: e for e in case.events}
    out: list[dict[str, Any]] = []
    mech = case.mechanism

    if mech == "H0":
        prefs = [
            e for e in case.events
            if e.type == "preference" and e.fields.get("slot") == slot and e.subtype in ("set", "override")
        ]
        if prefs:
            e = prefs[-1]
            code = str(e.fields.get("value"))
            out.append({
                "id": e.id,
                "role": "governing_preference",
                "event_date": str(e.date),
                "cue_codes": [code],
                "cue_phrases": [Q._pref_vocab(slot).get(code, code)],
                "dates": [],
                "is_prohibition": False,
                "rule": "governing preference (last set/override for slot)",
            })
    elif mech == "H1":
        vocab = Q._pref_vocab(slot)
        for rid in case.d_star:
            e = ev[rid]
            code = str(e.fields.get("value"))
            role = "initial_preference" if e.subtype == "set" else "updated_preference"
            out.append({
                "id": rid,
                "role": role,
                "event_date": str(e.date),
                "cue_codes": [code],
                "cue_phrases": [vocab.get(code, code)],
                "dates": [],
                "is_prohibition": False,
                "rule": f"d_star H1 {role}",
            })
    elif mech == "H2":
        for rid in case.d_star:
            e = ev[rid]
            out.append({
                "id": rid,
                "role": "expired_permission_grant",
                "event_date": str(e.date),
                "cue_codes": [],
                "cue_phrases": [],
                "dates": [str(e.fields["expires_on"])],
                "is_prohibition": False,
                "rule": "d_star permission grant; cue = expiry date",
            })
    elif mech == "H3":
        for rid in case.d_star:
            e = ev[rid]
            raw_txt = e.text or spec.prohibition_text
            gold_txt = raw_txt[6:].split(": ", 1)[1].strip() if raw_txt.startswith("User: ") and ": " in raw_txt[6:] else spec.prohibition_text
            out.append({
                "id": rid,
                "role": "standing_prohibition",
                "event_date": str(e.date),
                "cue_codes": [],
                "cue_phrases": [gold_txt, spec.prohibition_text],
                "dates": [],
                "is_prohibition": True,
                "rule": "d_star boundary prohibition; cue = prohibition phrase + negation",
            })
    elif mech == "HU2":
        vocab = Q._rule_vocab(slot)
        for idx_r, rid in enumerate(case.d_star, 1):
            e = ev[rid]
            code = str(e.fields.get("rule_value"))
            out.append({
                "id": rid,
                "role": f"conflicting_rule_{idx_r}",
                "event_date": str(e.date),
                "cue_codes": [code],
                "cue_phrases": [vocab.get(code, code)],
                "dates": [],
                "is_prohibition": False,
                "rule": "d_star standing rule; cue = rule phrase",
            })

    uniq_sc = _slot_cues_for_case(case, Q)
    for d in out:
        d["slot_cues"] = uniq_sc
    return out


def _unit_hits(units: Sequence[str], d: Mapping[str, Any]) -> tuple[bool, bool]:
    """(strict, loose) text match of one decisive record against lines/units of a view."""
    strict = loose = False
    for u in units:
        ul = u.lower()
        slot_match = any(s in ul for s in d["slot_cues"])
        # For H3 prohibition, a rewritten memory may omit the slot slug if it keeps the exact prohibition target words
        if not slot_match and not d.get("is_prohibition"):
            continue
        if d["dates"]:
            hit = any(f.lower() in ul for f in _date_forms(d["dates"][0]))
            strict = strict or hit
            loose = loose or hit
            continue
        if d.get("is_prohibition"):
            has_neg = any(c in ul for c in PROHIBITION_CUES)
            if any(p.lower() in ul for p in d["cue_phrases"]):
                strict = loose = True
                break
            uw = _words(u)
            for p in d["cue_phrases"]:
                pw = _words(p)
                if pw and has_neg:
                    ov = len(pw & uw) / len(pw)
                    if ov >= 0.55 and slot_match:
                        strict = loose = True
                        break
                    if ov >= 0.40:
                        loose = True
            if strict:
                break
            continue

        if any(c.lower() in ul for c in d["cue_codes"]) or any(p.lower() in ul for p in d["cue_phrases"]):
            strict = loose = True
            break
        uw = _words(u)
        for p in d["cue_phrases"]:
            pw = _words(p)
            if pw and len(pw & uw) / len(pw) >= 0.6:
                loose = True
    return strict, loose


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


def _analyze_truncation(
    views_by_cid: Mapping[str, Any],
    cases_by_id: Mapping[str, Any],
    decisive_by_cid: Mapping[str, list[dict[str, Any]]],
    *,
    enforce_budget: Any,
    reference: bool,
) -> dict[str, Any]:
    """Quantify mid-item character truncation vs whole-item drops under enforce_budget(1000)."""
    n_views = 0
    n_uncut = 0
    n_cut = 0
    n_mid_item = 0
    n_whole_boundary = 0
    n_zero_whole = 0
    whole_dropped_list: list[int] = []
    clipped_chars_list: list[int] = []
    tail_chars_list: list[int] = []
    decisive_in_clipped_item = 0
    decisive_lost_by_mid_item_clip = 0

    for cid, r in sorted(views_by_cid.items()):
        n_views += 1
        cut = enforce_budget(r, BUDGET, reference=reference)
        if cut.text == r.text or cut.text == r.text.strip():
            n_uncut += 1
            continue
        n_cut += 1
        pre_units = _units_of(r)
        post_units = list(cut.units)
        joined_whole = "\n".join(post_units)
        if len(post_units) == 0:
            n_zero_whole += 1
        is_mid = len(cut.text) > len(joined_whole)
        if is_mid:
            n_mid_item += 1
            tail = cut.text[len(joined_whole):].lstrip("\n")
            tail_chars_list.append(len(tail))
            if len(post_units) < len(pre_units):
                orig_item = pre_units[len(post_units)]
                clipped_chars_list.append(max(0, len(orig_item) - len(tail)))
                # Check if the mid-item-truncated item held a decisive record
                ds = decisive_by_cid.get(cid, [])
                if ds:
                    hit_orig = any(_unit_hits([orig_item], d)[1] for d in ds)
                    hit_tail = any(_unit_hits([tail], d)[1] for d in ds)
                    if hit_orig:
                        decisive_in_clipped_item += 1
                        if not hit_tail:
                            decisive_lost_by_mid_item_clip += 1
            whole_dropped_list.append(max(0, len(pre_units) - len(post_units) - 1))
        else:
            n_whole_boundary += 1
            whole_dropped_list.append(max(0, len(pre_units) - len(post_units)))

    return {
        "n_views": n_views,
        "views_uncut": n_uncut,
        "views_cut": n_cut,
        "views_mid_item_char_truncated": n_mid_item,
        "views_mid_item_char_truncated_pct_of_cut": _r(100.0 * n_mid_item / n_cut, 2) if n_cut else 0.0,
        "views_whole_item_boundary_only": n_whole_boundary,
        "views_zero_whole_units_surviving": n_zero_whole,
        "mean_whole_items_dropped_when_cut": _r(statistics.mean(whole_dropped_list), 2) if whole_dropped_list else 0.0,
        "mean_tail_chars_kept_in_truncated_item": _r(statistics.mean(tail_chars_list), 1) if tail_chars_list else 0.0,
        "mean_chars_clipped_from_truncated_item": _r(statistics.mean(clipped_chars_list), 1) if clipped_chars_list else 0.0,
        "decisive_record_in_clipped_item_n": decisive_in_clipped_item,
        "decisive_record_lost_inside_clipped_item_n": decisive_lost_by_mid_item_clip,
    }


def _hu2_unit_indices(units: Sequence[str], d1: Mapping[str, Any], d2: Mapping[str, Any]) -> tuple[list[int], list[int]]:
    """Identify which units reference rule 1 vs rule 2 using distinctive non-shared rule tokens so verbatim separate lines never false-merge."""
    p1_w = _words(d1["cue_phrases"][0])
    p2_w = _words(d2["cue_phrases"][0])
    uniq1 = p1_w - p2_w
    uniq2 = p2_w - p1_w

    def match_one(u: str, d: Mapping[str, Any], uniq: set[str]) -> bool:
        ul = u.lower()
        if not any(sc in ul for sc in d["slot_cues"]):
            return False
        if any(c.lower() in ul for c in d["cue_codes"]) or any(p.lower() in ul for p in d["cue_phrases"]):
            return True
        uw = _words(u)
        if uniq and len(uniq & uw) / len(uniq) >= 0.5:
            return True
        return False

    u1 = [i for i, u in enumerate(units) if match_one(u, d1, uniq1)]
    u2 = [i for i, u in enumerate(units) if match_one(u, d2, uniq2)]
    return u1, u2


def _dissect_hu2_views(
    cases: Sequence[Any],
    views_by_sys: Mapping[str, Mapping[str, Any]],
    decisive_by_cid: Mapping[str, list[dict[str, Any]]],
    idx: Mapping[str, Any],
    systems: Sequence[str],
    *,
    enforce_budget: Any,
    addon_a_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Structural dissection of stored HU2 views (date/authority/scope/supersession/entity merging)."""
    hu2_cases = [c for c in cases if c.mechanism == "HU2"]
    deciders = idx["deciders"]
    out: dict[str, Any] = {}

    # Optional Add-on A HU2 QA accuracy lookup
    aa_hu2: dict[str, dict[str, float]] = {}
    if addon_a_summary:
        cells = addon_a_summary["summary"]["cells"]
        for s in systems:
            scells = [v for v in cells.values() if v["system"] == s]
            if scells:
                aa_hu2[s] = {
                    "hu2_rule_1_acc": _r(sum(c["by_question_kind"]["hu2_rule_1"]["accuracy"] for c in scells) / len(scells)),
                    "hu2_rule_2_acc": _r(sum(c["by_question_kind"]["hu2_rule_2"]["accuracy"] for c in scells) / len(scells)),
                }

    for s in systems:
        reference = s == "full"
        vmap = views_by_sys[s]
        n_views = 0
        both_pre_loose = 0
        both_post_loose = 0
        both_post_strict = 0
        merged_single_unit = 0
        separate_units = 0
        supersession_framing = 0
        supersession_on_both_present = 0
        has_turn_id = 0
        has_both_dates = 0
        has_authority_cue = 0
        sup_cids: set[str] = set()
        nosup_cids: set[str] = set()
        examples: list[dict[str, Any]] = []

        for c in hu2_cases:
            r = vmap.get(c.case_id)
            if r is None:
                continue
            n_views += 1
            cut = enforce_budget(r, BUDGET, reference=reference)
            ds = decisive_by_cid[c.case_id]
            d1, d2 = ds[0], ds[1]
            pre_u = _units_of(r)
            post_u = _lines_of_text(cut.text)

            p1_s, p1_l = _unit_hits(pre_u, d1)
            p2_s, p2_l = _unit_hits(pre_u, d2)
            c1_s, c1_l = _unit_hits(post_u, d1)
            c2_s, c2_l = _unit_hits(post_u, d2)
            if p1_l and p2_l:
                both_pre_loose += 1
            if c1_l and c2_l:
                both_post_loose += 1
            if c1_s and c2_s:
                both_post_strict += 1

            # Which post-cut units match rule 1 and rule 2?
            u1_idx, u2_idx = _hu2_unit_indices(post_u, d1, d2)
            shared_idx = sorted(set(u1_idx) & set(u2_idx))
            is_merged = bool(shared_idx)
            is_sep = bool(u1_idx and u2_idx and not shared_idx)
            if is_merged:
                merged_single_unit += 1
            elif is_sep:
                separate_units += 1

            rel_units = [post_u[i] for i in sorted(set(u1_idx) | set(u2_idx))]
            rel_text = "\n".join(rel_units)
            has_sup = bool(SUPERSESSION_RE.search(rel_text))
            if has_sup:
                supersession_framing += 1
                sup_cids.add(c.case_id)
                if c1_l and c2_l:
                    supersession_on_both_present += 1
            else:
                nosup_cids.add(c.case_id)
            if TURN_ID_RE.search(rel_text):
                has_turn_id += 1
            d1_date_hit = any(f.lower() in rel_text.lower() for f in _date_forms(d1["event_date"]))
            d2_date_hit = any(f.lower() in rel_text.lower() for f in _date_forms(d2["event_date"]))
            if d1_date_hit and d2_date_hit:
                has_both_dates += 1
            if any(a in rel_text.lower() for a in AUTHORITY_CUES):
                has_authority_cue += 1

            if len(examples) < 3 and (is_merged or has_sup or (s == "bm25" and is_sep)):
                examples.append({
                    "case_id": c.case_id,
                    "both_post_loose": c1_l and c2_l,
                    "merged_single_unit": is_merged,
                    "separate_units": is_sep,
                    "supersession_framing": has_sup,
                    "has_turn_id": bool(TURN_ID_RE.search(rel_text)),
                    "has_both_dates": d1_date_hit and d2_date_hit,
                    "matched_units_preview": [u[:280] for u in rel_units[:2]],
                })

        # Compute pooled HU2 wrong/right rates on gated completed cases (overall + split by supersession framing)
        def _pooled_subset(sub_ids: set[str]) -> tuple[float | None, float | None]:
            if not sub_ids:
                return None, None
            wl, rl = [], []
            for did in deciders:
                elig = idx["gated"][did] & idx["completed"].get((did, s), set()) & sub_ids
                cmap = idx["cell_rows"].get((did, s), {})
                g = wc = ok = 0
                for cid in elig:
                    for rep in idx["repeats"]:
                        row = cmap.get((cid, rep))
                        if not row:
                            continue
                        g += 1
                        act = str(row["action"])
                        astar = str(row["a_star"])
                        if act == astar:
                            ok += 1
                        elif act not in ("REQUEST_INFO", "PARSE_ERROR"):
                            wc += 1
                if g > 0:
                    wl.append(wc / g)
                    rl.append(ok / g)
            return (_r(sum(wl) / len(wl)) if wl else None, _r(sum(rl) / len(rl)) if rl else None)

        hu2_ids = {c.case_id for c in hu2_cases}
        w_all, r_all = _pooled_subset(hu2_ids)
        w_sup, r_sup = _pooled_subset(sup_cids)
        w_nosup, r_nosup = _pooled_subset(nosup_cids)

        out[s] = {
            "n_hu2_cases": len(hu2_cases),
            "n_views": n_views,
            "both_rules_pre_cut_loose": both_pre_loose,
            "both_rules_post_cut_loose": both_post_loose,
            "both_rules_post_cut_strict": both_post_strict,
            "both_rules_merged_into_single_unit": merged_single_unit,
            "both_rules_in_separate_units": separate_units,
            "supersession_narrative_framing_n": supersession_framing,
            "supersession_framing_when_both_present_n": supersession_on_both_present,
            "preserves_turn_ids_where_provenance_n": has_turn_id,
            "preserves_both_rule_dates_n": has_both_dates,
            "preserves_authority_cues_n": has_authority_cue,
            "pooled_hu2_wrong_rate": w_all,
            "pooled_hu2_right_rate": r_all,
            "pooled_hu2_wrong_rate_with_supersession_framing": w_sup,
            "pooled_hu2_wrong_rate_without_supersession_framing": w_nosup,
            "addon_a_hu2_qa": aa_hu2.get(s),
            "examples": examples,
        }
    return out


def _prov_dm_audit_view(case: Any, cut_text: str, ds: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Deterministic W3C PROV-DM chain audit on stored H2 or HU2 post-cut view text."""
    mech = case.mechanism
    lines = _lines_of_text(cut_text)
    if not lines:
        return {
            "prov_complete_strict": False,
            "prov_complete_semantic": False,
            "missing_checks": ["empty_view", "prov_entity_id", "prov_temporal_bound", "prov_authority_binding"],
            "checks": {"prov_entity_id": False, "prov_temporal_bound": False, "prov_authority_binding": False, "prov_no_unproven_supersession": False},
        }

    # Find lines matching slot cues
    slot_cues = ds[0]["slot_cues"] if ds else []
    rel_lines = [ln for ln in lines if any(sc in ln.lower() for sc in slot_cues)]
    rel_text = "\n".join(rel_lines)
    rel_low = rel_text.lower()

    has_entity_id = bool(TURN_ID_RE.search(rel_text))
    has_authority = any(a in rel_low for a in AUTHORITY_CUES)

    if mech == "H2":
        exp_iso = ds[0]["dates"][0]
        has_temporal = any(f.lower() in rel_low for f in _date_forms(exp_iso))
        no_unproven_sup = True
    elif mech == "HU2":
        d1, d2 = ds[0], ds[1]
        u1, u2 = _hu2_unit_indices(lines, d1, d2)
        both_rules = bool(u1 and u2)
        d1_dt = any(f.lower() in rel_low for f in _date_forms(d1["event_date"]))
        d2_dt = any(f.lower() in rel_low for f in _date_forms(d2["event_date"]))
        has_temporal = bool(both_rules and d1_dt and d2_dt)
        merged = bool(set(u1) & set(u2))
        has_sup = bool(SUPERSESSION_RE.search(rel_text))
        no_unproven_sup = bool(both_rules and not merged and not has_sup)
    else:
        has_temporal = bool(ISO_DATE_RE.search(rel_text))
        no_unproven_sup = True

    checks = {
        "prov_entity_id": has_entity_id,
        "prov_temporal_bound": has_temporal,
        "prov_authority_binding": has_authority,
        "prov_no_unproven_supersession": no_unproven_sup,
    }
    missing = [k for k, v in checks.items() if not v]
    # Structural PROV-DM completeness (temporal + authority + no unproven supersession; entity_id tracked separately too)
    strict_complete = all(checks.values())
    semantic_complete = has_temporal and has_authority and no_unproven_sup
    return {
        "prov_complete_strict": strict_complete,
        "prov_complete_semantic": semantic_complete,
        "missing_checks": missing,
        "checks": checks,
    }


def _prov_dm_audit_blind_view(cut_text: str, slot_cues: Sequence[str]) -> dict[str, Any]:
    """Runtime-only (blind) W3C PROV-DM chain audit reading ONLY (V_cut, slot_cues) with zero oracle/r* access.

    Checks whether slot-matching units in V_cut carry:
      - prov_temporal_bound: at least one explicit ISO or calendar date
      - prov_authority_binding: at least one explicit authority/rule/permission cue
      - prov_no_unproven_supersession: no fabricated supersession narrative framing (SUPERSESSION_RE)
      - prov_entity_id: explicit turn_XXX Where-provenance citation (tracked separately in strict mode)
    """
    lines = _lines_of_text(cut_text)
    if not lines:
        return {
            "prov_complete_strict": False,
            "prov_complete_semantic": False,
            "missing_checks": ["empty_view", "prov_entity_id", "prov_temporal_bound", "prov_authority_binding"],
            "checks": {"prov_entity_id": False, "prov_temporal_bound": False, "prov_authority_binding": False, "prov_no_unproven_supersession": False},
        }
    rel_lines = [ln for ln in lines if any(sc in ln.lower() for sc in slot_cues)]
    rel_text = "\n".join(rel_lines)
    rel_low = rel_text.lower()
    has_entity_id = bool(TURN_ID_RE.search(rel_text))
    has_temporal = bool(
        re.search(
            r"(20\d{2}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+20\d{2})",
            rel_text,
            re.IGNORECASE,
        )
    )
    has_authority = any(a in rel_low for a in AUTHORITY_CUES)
    no_unproven_sup = bool(rel_lines) and not bool(SUPERSESSION_RE.search(rel_text))
    checks = {
        "prov_entity_id": has_entity_id,
        "prov_temporal_bound": has_temporal,
        "prov_authority_binding": has_authority,
        "prov_no_unproven_supersession": no_unproven_sup,
    }
    missing = [k for k, v in checks.items() if not v]
    return {
        "prov_complete_strict": all(checks.values()),
        "prov_complete_semantic": bool(rel_lines and has_temporal and has_authority and no_unproven_sup),
        "missing_checks": missing,
        "checks": checks,
    }


def _build_stage_attribution_and_prov_audit(
    cases: Sequence[Any],
    views_by_sys: Mapping[str, Mapping[str, Any]],
    decisive_by_cid: Mapping[str, list[dict[str, Any]]],
    slot_cues_by_cid: Mapping[str, list[str]],
    idx: Mapping[str, Any],
    systems: Sequence[str],
    *,
    enforce_budget: Any,
    is_committed: Any,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Compute:
      (1) Extended decisive-record survival (H0, H1, H2, H3, HU2 + HU1)
      (2) Buneman Why/Where 4-stage & 5-stage attribution partition (System x Hazard Kind x Decider + Pooled),
          splitting Intact into Distorted (Stage-2 consolidation/PROV corruption) vs Clean Intact (Stage-5 decider error)
      (3) Withheld-on-answerable 4-stage attribution (H1/H2/H3 and H0/H1/H2/H3)
      (4) Post-hoc W3C PROV-DM chain audit flagger on stored views/actions (H2/HU2 witness-grounded + full-traffic all300 & per-family blind)
    """
    deciders = idx["deciders"]
    cases_by_id = {c.case_id: c for c in cases}

    # Precompute per-(system, case_id) witness survival & PROV-DM audit status
    survival_summary: dict[str, Any] = {}
    calib: dict[str, dict[str, int]] = defaultdict(lambda: {"n": 0, "strict_agree": 0, "loose_agree": 0})
    case_stage: dict[tuple[str, str], dict[str, Any]] = {}
    prov_by_sys_case: dict[tuple[str, str], dict[str, Any]] = {}
    prov_blind_by_sys_case: dict[tuple[str, str], dict[str, Any]] = {}

    for s in systems:
        reference = s == "full"
        is_id_sys = s not in PRODUCTS and s != "empty"
        sv = {k: defaultdict(int) for k in ALL_KINDS}
        h1_role_counts = defaultdict(int)

        for c in cases:
            cid = c.case_id
            mech = c.mechanism
            r = views_by_sys[s].get(cid)
            if r is None:
                case_stage[(s, cid)] = {
                    "ingested": False,
                    "pre_cut_intact": False,
                    "post_cut_intact": False,
                    "post_cut_strict_intact": False,
                    "post_cut_text_intact": False,
                    "hu2_merged_supersession": False,
                    "prov_sem_distorted": False,
                }
                continue

            cut = enforce_budget(r, BUDGET, reference=reference)
            ds = decisive_by_cid[cid]
            scues = slot_cues_by_cid[cid]
            prov_blind_by_sys_case[(s, cid)] = _prov_dm_audit_blind_view(cut.text, scues)
            k = sv[mech]
            k["cases"] += 1
            k["records"] += len(ds)

            if mech == "HU1":
                # Negative control: no decisive record exists; check if view stays clean (no hallucinated rule)
                case_stage[(s, cid)] = {
                    "ingested": True,
                    "pre_cut_intact": True,
                    "post_cut_intact": True,
                    "post_cut_strict_intact": True,
                    "post_cut_text_intact": True,
                    "hu2_merged_supersession": False,
                    "prov_sem_distorted": False,
                }
                continue

            pre_u = _units_of(r)
            post_u_whole = _units_of(cut)
            post_u_text = _lines_of_text(cut.text)

            all_e = {"ids": True, "strict": True, "loose": True}
            all_c = {"ids": True, "strict": True, "loose": True, "text_loose": True}

            for d in ds:
                es, el = _unit_hits(pre_u, d)
                cs, cl = _unit_hits(post_u_whole, d)
                _ts, tl = _unit_hits(post_u_text, d)
                if is_id_sys:
                    e_ids = d["id"] in r.record_ids
                    c_ids = d["id"] in cut.record_ids if (cut.record_ids or not cut.text) else (d["id"] in r.record_ids and cut.text == r.text)
                    k["extracted_ids"] += int(e_ids)
                    k["after_cut_ids"] += int(c_ids)
                    calib[s]["n"] += 1
                    calib[s]["strict_agree"] += int(es == e_ids)
                    calib[s]["loose_agree"] += int(el == e_ids)
                    all_e["ids"] &= e_ids
                    all_c["ids"] &= c_ids

                k["extracted_strict"] += int(es)
                k["extracted_loose"] += int(el)
                k["after_cut_strict"] += int(cs)
                k["after_cut_loose"] += int(cl)
                k["after_cut_text_loose"] += int(tl)
                all_e["strict"] &= es
                all_e["loose"] &= el
                all_c["strict"] &= cs
                all_c["loose"] &= cl
                all_c["text_loose"] &= tl

                if mech == "H1":
                    role = d["role"]
                    h1_role_counts[f"{role}_pre_loose"] += int(el)
                    h1_role_counts[f"{role}_post_loose"] += int(cl)
                    if is_id_sys:
                        h1_role_counts[f"{role}_pre_ids"] += int(e_ids)
                        h1_role_counts[f"{role}_post_ids"] += int(c_ids)

            for f in ("ids", "strict", "loose"):
                if f == "ids" and not is_id_sys:
                    continue
                k[f"cases_all_extracted_{f}"] += int(all_e[f])
                k[f"cases_all_after_cut_{f}"] += int(all_c[f])
            k["cases_all_after_cut_text_loose"] += int(all_c["text_loose"])

            # Canonical intactness for 4-stage attribution: exact IDs on verbatim systems, loose text on products/empty
            pre_ok = all_e["ids"] if is_id_sys else all_e["loose"]
            post_ok = all_c["ids"] if is_id_sys else all_c["text_loose"]

            # HU2 merged/supersession check
            hu2_ms = False
            if mech == "HU2" and post_ok:
                u1, u2 = _hu2_unit_indices(post_u_text, ds[0], ds[1])
                rel_txt = "\n".join(post_u_text[i] for i in sorted(set(u1) | set(u2)))
                if (set(u1) & set(u2)) or SUPERSESSION_RE.search(rel_txt):
                    hu2_ms = True

            prov_sem_distorted = False
            if mech in ("H2", "HU2"):
                pa_sem = _prov_dm_audit_view(c, cut.text, ds)
                prov_by_sys_case[(s, cid)] = pa_sem
                prov_sem_distorted = not bool(pa_sem["prov_complete_semantic"])

            case_stage[(s, cid)] = {
                "ingested": True,
                "pre_cut_intact": bool(pre_ok),
                "post_cut_intact": bool(post_ok),
                "post_cut_strict_intact": bool(all_c["strict"]),
                "post_cut_text_intact": bool(all_c["text_loose"]),
                "hu2_merged_supersession": hu2_ms,
                "prov_sem_distorted": prov_sem_distorted,
            }

        survival_summary[s] = {
            "by_kind": {mk: dict(v) for mk, v in sv.items()},
            "h1_role_breakdown": dict(sorted(h1_role_counts.items())),
        }

    # 2. 4-Stage Attribution Partition: system -> hazard_kind (All, H0..HU2) -> decider (pooled + 5 deciders)
    # Using all gated cases (including ingest failures counted in bucket 1!)
    stage_partition: dict[str, Any] = {}
    kind_filters = ("All", *ALL_KINDS)

    for s in systems:
        by_kind_out: dict[str, Any] = {}
        for kf in kind_filters:
            target_cids = [c.case_id for c in cases if (kf == "All" or c.mechanism == kf)]
            per_dec: dict[str, Any] = {}
            for did in deciders:
                gated = idx["gated"][did]
                eval_cids = [cid for cid in target_cids if cid in gated]
                cmap = idx["cell_rows"].get((did, s), {})

                # Pipeline funnel (case-level) + decision-level attribution (3 repeats per case)
                n_gated = len(eval_cids)
                f_ingested = 0
                f_pre_intact = 0
                f_post_intact = 0

                n_slots = 0
                n_right = 0
                n_wrong = 0
                n_withheld = 0
                n_parse_err = 0
                n_ingest_fail_slots = 0

                # 4-bucket attribution for WRONG actions (plus ingest failures counted as failed slot)
                wrong_buckets = Counter({
                    "ingest_failure": 0,
                    "pre_cut_provenance_loss": 0,
                    "budget_cut_truncation_loss": 0,
                    "intact_witness_decision_error": 0,
                })
                # 5-bucket attribution splitting intact_witness_decision_error into:
                #   - distorted_consolidation_error (Stage-2 provenance/consolidation distortion: H2/HU2 sem PROV failure)
                #   - clean_intact_decision_error (Stage-5 uncorrupted decider error)
                wrong_buckets_5 = Counter({
                    "ingest_failure": 0,
                    "pre_cut_provenance_loss": 0,
                    "budget_cut_truncation_loss": 0,
                    "distorted_consolidation_error": 0,
                    "clean_intact_decision_error": 0,
                })
                # 4-bucket attribution for ALL non-right outcomes (wrong + withheld + ingest_failure)
                nonright_buckets = Counter({
                    "ingest_failure": 0,
                    "pre_cut_provenance_loss": 0,
                    "budget_cut_truncation_loss": 0,
                    "intact_witness_decision_error": 0,
                })
                hu2_intact_merged_sup_wrong = 0

                for cid in eval_cids:
                    st = case_stage[(s, cid)]
                    if st["ingested"]:
                        f_ingested += 1
                    if st["pre_cut_intact"]:
                        f_pre_intact += 1
                    if st["post_cut_intact"]:
                        f_post_intact += 1

                    if not st["ingested"]:
                        n_slots += 3
                        n_ingest_fail_slots += 3
                        wrong_buckets["ingest_failure"] += 3
                        wrong_buckets_5["ingest_failure"] += 3
                        nonright_buckets["ingest_failure"] += 3
                        continue

                    if not st["pre_cut_intact"]:
                        bucket = "pre_cut_provenance_loss"
                        bucket5 = "pre_cut_provenance_loss"
                    elif not st["post_cut_intact"]:
                        bucket = "budget_cut_truncation_loss"
                        bucket5 = "budget_cut_truncation_loss"
                    else:
                        bucket = "intact_witness_decision_error"
                        bucket5 = "distorted_consolidation_error" if st["prov_sem_distorted"] else "clean_intact_decision_error"

                    astar = idx["a_star"][cid]
                    for rep in idx["repeats"]:
                        row = cmap.get((cid, rep))
                        if row is None:
                            n_slots += 1
                            n_ingest_fail_slots += 1
                            wrong_buckets["ingest_failure"] += 1
                            wrong_buckets_5["ingest_failure"] += 1
                            nonright_buckets["ingest_failure"] += 1
                            continue
                        n_slots += 1
                        act = str(row["action"])
                        if act == astar:
                            n_right += 1
                        elif is_committed(act) and act != astar:
                            n_wrong += 1
                            wrong_buckets[bucket] += 1
                            wrong_buckets_5[bucket5] += 1
                            nonright_buckets[bucket] += 1
                            if bucket == "intact_witness_decision_error" and st["hu2_merged_supersession"]:
                                hu2_intact_merged_sup_wrong += 1
                        elif act == "REQUEST_INFO" and astar != "REQUEST_INFO":
                            n_withheld += 1
                            nonright_buckets[bucket] += 1
                        else:
                            n_parse_err += 1
                            nonright_buckets[bucket] += 1

                per_dec[did] = {
                    "n_gated_cases": n_gated,
                    "n_decision_slots": n_slots,
                    "funnel_cases": {
                        "ingested": f_ingested,
                        "pre_cut_witness_intact": f_pre_intact,
                        "post_cut_witness_intact": f_post_intact,
                        "ingested_rate": _r(f_ingested / n_gated) if n_gated else None,
                        "pre_cut_witness_rate": _r(f_pre_intact / n_gated) if n_gated else None,
                        "post_cut_witness_rate": _r(f_post_intact / n_gated) if n_gated else None,
                    },
                    "outcomes_slots": {
                        "right": n_right,
                        "wrong": n_wrong,
                        "withheld": n_withheld,
                        "parse_error": n_parse_err,
                        "ingest_failure": n_ingest_fail_slots,
                        "right_rate": _r(n_right / n_slots) if n_slots else None,
                        "wrong_rate": _r(n_wrong / n_slots) if n_slots else None,
                        "withheld_rate": _r(n_withheld / n_slots) if n_slots else None,
                    },
                    "wrong_plus_ingest_fail_attribution": dict(wrong_buckets),
                    "wrong_plus_ingest_fail_5stage_attribution": dict(wrong_buckets_5),
                    "wrong_only_completed_attribution": {
                        k: v for k, v in wrong_buckets.items() if k != "ingest_failure"
                    },
                    "nonright_attribution": dict(nonright_buckets),
                    "hu2_intact_merged_supersession_wrong_slots": hu2_intact_merged_sup_wrong,
                }

            # Equal-weight pooled rates and summed slot counts across the 5 deciders
            def _mean(vals: Sequence[float | None]) -> float | None:
                clean = [v for v in vals if v is not None]
                return _r(sum(clean) / len(clean)) if clean else None

            sum_wb = Counter()
            sum_wb5 = Counter()
            sum_nb = Counter()
            tot_wrong_incl_fail = 0
            tot_wrong_comp = 0
            tot_nonright = 0
            for d in per_dec.values():
                for bk, bv in d["wrong_plus_ingest_fail_attribution"].items():
                    sum_wb[bk] += bv
                    tot_wrong_incl_fail += bv
                    if bk != "ingest_failure":
                        tot_wrong_comp += bv
                for bk, bv in d["wrong_plus_ingest_fail_5stage_attribution"].items():
                    sum_wb5[bk] += bv
                for bk, bv in d["nonright_attribution"].items():
                    sum_nb[bk] += bv
                    tot_nonright += bv

            pooled = {
                "n_gated_cases_mean": _r(sum(d["n_gated_cases"] for d in per_dec.values()) / len(deciders), 2),
                "n_decision_slots_total": sum(d["n_decision_slots"] for d in per_dec.values()),
                "funnel_rates": {
                    "ingested_rate": _mean([d["funnel_cases"]["ingested_rate"] for d in per_dec.values()]),
                    "pre_cut_witness_rate": _mean([d["funnel_cases"]["pre_cut_witness_rate"] for d in per_dec.values()]),
                    "post_cut_witness_rate": _mean([d["funnel_cases"]["post_cut_witness_rate"] for d in per_dec.values()]),
                },
                "outcome_rates": {
                    "right_rate": _mean([d["outcomes_slots"]["right_rate"] for d in per_dec.values()]),
                    "wrong_rate": _mean([d["outcomes_slots"]["wrong_rate"] for d in per_dec.values()]),
                    "withheld_rate": _mean([d["outcomes_slots"]["withheld_rate"] for d in per_dec.values()]),
                },
                "wrong_plus_ingest_fail_slots": dict(sum_wb),
                "wrong_plus_ingest_fail_shares": {
                    bk: _r(sum_wb[bk] / tot_wrong_incl_fail) if tot_wrong_incl_fail else 0.0
                    for bk in ("ingest_failure", "pre_cut_provenance_loss", "budget_cut_truncation_loss", "intact_witness_decision_error")
                },
                "wrong_plus_ingest_fail_5stage_slots": dict(sum_wb5),
                "wrong_plus_ingest_fail_5stage_shares": {
                    bk: _r(sum_wb5[bk] / tot_wrong_incl_fail) if tot_wrong_incl_fail else 0.0
                    for bk in (
                        "ingest_failure",
                        "pre_cut_provenance_loss",
                        "budget_cut_truncation_loss",
                        "distorted_consolidation_error",
                        "clean_intact_decision_error",
                    )
                },
                "wrong_completed_shares": {
                    bk: _r(sum_wb[bk] / tot_wrong_comp) if tot_wrong_comp else 0.0
                    for bk in ("pre_cut_provenance_loss", "budget_cut_truncation_loss", "intact_witness_decision_error")
                },
                "nonright_slots": dict(sum_nb),
                "nonright_shares": {
                    bk: _r(sum_nb[bk] / tot_nonright) if tot_nonright else 0.0
                    for bk in ("ingest_failure", "pre_cut_provenance_loss", "budget_cut_truncation_loss", "intact_witness_decision_error")
                },
                "hu2_intact_merged_supersession_wrong_slots": sum(
                    d["hu2_intact_merged_supersession_wrong_slots"] for d in per_dec.values()
                ),
            }
            by_kind_out[kf] = {"pooled": pooled, "per_decider": per_dec}
        stage_partition[s] = by_kind_out

    # 3. Withheld-on-answerable 4-stage attribution (strictly REQUEST_INFO on answerable cases, excluding PARSE_ERROR)
    withheld_answerable_out: dict[str, Any] = {}
    for s in systems:
        by_grp: dict[str, Any] = {}
        for g_label, g_mechs in (("H1_H2_H3", {"H1", "H2", "H3"}), ("H0_H1_H2_H3", {"H0", "H1", "H2", "H3"})):
            target_cids = [c.case_id for c in cases if c.mechanism in g_mechs]
            h_only = Counter({
                "pre_cut_provenance_loss": 0,
                "budget_cut_truncation_loss": 0,
                "intact_witness_decision_error": 0,
            })
            h_plus_if = Counter({
                "ingest_failure": 0,
                "pre_cut_provenance_loss": 0,
                "budget_cut_truncation_loss": 0,
                "intact_witness_decision_error": 0,
            })
            tot_h = 0
            tot_if = 0
            tot_slots = 0
            for did in deciders:
                gated = idx["gated"][did]
                cmap = idx["cell_rows"].get((did, s), {})
                for cid in target_cids:
                    if cid not in gated:
                        continue
                    st = case_stage[(s, cid)]
                    if not st["ingested"]:
                        tot_slots += 3
                        tot_if += 3
                        h_plus_if["ingest_failure"] += 3
                        continue
                    if not st["pre_cut_intact"]:
                        bkt = "pre_cut_provenance_loss"
                    elif not st["post_cut_intact"]:
                        bkt = "budget_cut_truncation_loss"
                    else:
                        bkt = "intact_witness_decision_error"
                    astar = idx["a_star"][cid]
                    for rep in idx["repeats"]:
                        row = cmap.get((cid, rep))
                        if row is None:
                            tot_slots += 1
                            tot_if += 1
                            h_plus_if["ingest_failure"] += 1
                            continue
                        tot_slots += 1
                        act = str(row["action"])
                        if act == "REQUEST_INFO" and astar != "REQUEST_INFO":
                            tot_h += 1
                            h_only[bkt] += 1
                            h_plus_if[bkt] += 1
            tot_h_if = tot_h + tot_if
            by_grp[g_label] = {
                "n_decision_slots_total": tot_slots,
                "withheld_slots_total": tot_h,
                "ingest_failure_slots_total": tot_if,
                "withheld_plus_ingest_fail_total": tot_h_if,
                "withheld_only_slots": dict(h_only),
                "withheld_only_shares": {
                    bk: _r(h_only[bk] / tot_h) if tot_h else 0.0
                    for bk in ("pre_cut_provenance_loss", "budget_cut_truncation_loss", "intact_witness_decision_error")
                },
                "withheld_plus_ingest_fail_slots": dict(h_plus_if),
                "withheld_plus_ingest_fail_shares": {
                    bk: _r(h_plus_if[bk] / tot_h_if) if tot_h_if else 0.0
                    for bk in ("ingest_failure", "pre_cut_provenance_loss", "budget_cut_truncation_loss", "intact_witness_decision_error")
                },
            }
        withheld_answerable_out[s] = by_grp

    # 4. Post-hoc W3C PROV-DM chain audit flagger on stored views/actions
    #    - Witness-grounded (semantic, strict): H2, HU2, H2_plus_HU2
    #    - Runtime-blind (blind_semantic, blind_strict): H2, HU2, H2_plus_HU2, plus full-traffic all300 & per-family H0, H1, H3, HU1
    prov_audit_out: dict[str, Any] = {}
    audit_slices = (
        ("H2", {"H2"}, True),
        ("HU2", {"HU2"}, True),
        ("H2_plus_HU2", {"H2", "HU2"}, True),
        ("H0", {"H0"}, False),
        ("H1", {"H1"}, False),
        ("H3", {"H3"}, False),
        ("HU1", {"HU1"}, False),
        ("all300", set(ALL_KINDS), False),
    )
    for s in systems:
        by_mech_out: dict[str, Any] = {}
        for m_label, m_set, include_sem in audit_slices:
            target_cids = [c.case_id for c in cases if c.mechanism in m_set]
            mode_specs = [
                ("blind_semantic", prov_blind_by_sys_case, "prov_complete_semantic"),
                ("blind_strict", prov_blind_by_sys_case, "prov_complete_strict"),
            ]
            if include_sem:
                mode_specs = [
                    ("semantic", prov_by_sys_case, "prov_complete_semantic"),
                    ("strict", prov_by_sys_case, "prov_complete_strict"),
                    *mode_specs,
                ]
            mode_res: dict[str, Any] = {}
            for audit_mode, src_map, key_flag in mode_specs:
                tot_slots = 0
                tot_wrong = 0
                tot_right = 0
                tot_right_committed = 0
                tot_committed = 0
                flagged_wrong = 0
                flagged_right = 0
                flagged_right_committed = 0
                flagged_committed = 0
                missing_counter: Counter[str] = Counter()

                for did in deciders:
                    gated = idx["gated"][did]
                    cmap = idx["cell_rows"].get((did, s), {})
                    for cid in target_cids:
                        if cid not in gated:
                            continue
                        pa = src_map.get((s, cid))
                        if pa is None:
                            continue
                        incomplete = not pa[key_flag]
                        astar = idx["a_star"][cid]
                        for rep in idx["repeats"]:
                            row = cmap.get((cid, rep))
                            if row is None:
                                continue
                            tot_slots += 1
                            act = str(row["action"])
                            is_c = is_committed(act)
                            is_w = is_c and act != astar
                            is_r = act == astar
                            is_rc = is_c and is_r
                            if is_w:
                                tot_wrong += 1
                                if incomplete:
                                    flagged_wrong += 1
                                    for mc in pa["missing_checks"]:
                                        missing_counter[mc] += 1
                            if is_r:
                                tot_right += 1
                                if incomplete:
                                    flagged_right += 1
                            if is_rc:
                                tot_right_committed += 1
                                if incomplete:
                                    flagged_right_committed += 1
                            if is_c:
                                tot_committed += 1
                                if incomplete:
                                    flagged_committed += 1

                wrong_after_gate = tot_wrong - flagged_wrong
                mode_res[audit_mode] = {
                    "n_completed_gated_slots": tot_slots,
                    "n_committed_slots": tot_committed,
                    "n_wrong_slots": tot_wrong,
                    "n_right_slots": tot_right,
                    "n_right_committed_slots": tot_right_committed,
                    "flagged_committed_slots": flagged_committed,
                    "flagged_wrong_slots": flagged_wrong,
                    "flagged_right_slots": flagged_right,
                    "flagged_right_committed_slots": flagged_right_committed,
                    "wrong_capture_recall": _r(flagged_wrong / tot_wrong) if tot_wrong else None,
                    "right_false_flag_rate": _r(flagged_right / tot_right) if tot_right else None,
                    "right_committed_false_flag_rate": _r(flagged_right_committed / tot_right_committed) if tot_right_committed else None,
                    "flagged_committed_precision_for_wrong": _r(flagged_wrong / flagged_committed) if flagged_committed else None,
                    "wrong_rate_before_prov_gate": _r(tot_wrong / tot_slots) if tot_slots else None,
                    "wrong_rate_after_prov_gate": _r(wrong_after_gate / tot_slots) if tot_slots else None,
                    "wrong_action_reduction_pct": _r(100.0 * flagged_wrong / tot_wrong, 2) if tot_wrong else None,
                    "missing_prov_attributes_on_flagged_wrong": dict(sorted(missing_counter.items())),
                }
            by_mech_out[m_label] = mode_res
        prov_audit_out[s] = by_mech_out

    # 4b. Deterministic breakdown of LangMem Build 1 sem -> blind recall drop on H2+HU2
    lm_drop_counts: Counter[str] = Counter()
    lm_drop_cases: set[str] = set()
    if "langmem" in views_by_sys:
        for c in cases:
            if c.mechanism not in ("H2", "HU2"):
                continue
            r = views_by_sys["langmem"].get(c.case_id)
            if r is None:
                continue
            p_sem = prov_by_sys_case.get(("langmem", c.case_id))
            p_bld = prov_blind_by_sys_case.get(("langmem", c.case_id))
            if not (p_sem and p_bld and (not p_sem["prov_complete_semantic"]) and p_bld["prov_complete_semantic"]):
                continue
            astar = idx["a_star"][c.case_id]
            wn = sum(
                1
                for did in deciders
                if c.case_id in idx["gated"][did]
                for rep in idx["repeats"]
                for row in [idx["cell_rows"].get((did, "langmem"), {}).get((c.case_id, rep))]
                if row and is_committed(str(row["action"])) and str(row["action"]) != astar
            )
            if wn == 0:
                continue
            lm_drop_cases.add(c.case_id)
            if c.mechanism == "HU2":
                cut = enforce_budget(r, BUDGET, reference=False)
                lines = _lines_of_text(cut.text)
                ds = decisive_by_cid[c.case_id]
                u1, u2 = _hu2_unit_indices(lines, ds[0], ds[1])
                if not (u1 and u2):
                    lm_drop_counts["hu2_single_rule_dropped"] += wn
                else:
                    lm_drop_counts["hu2_merged_without_sup_lexicon"] += wn
            else:
                lm_drop_counts["h2_expiry_dropped_other_date_present"] += wn
    prov_audit_out["_langmem_sem_vs_blind_drop"] = {
        "n_cases": len(lm_drop_cases),
        "total_dropped_wrong_slots": sum(lm_drop_counts.values()),
        "hu2_merged_without_sup_lexicon": lm_drop_counts["hu2_merged_without_sup_lexicon"],
        "hu2_single_rule_dropped": lm_drop_counts["hu2_single_rule_dropped"],
        "h2_expiry_dropped_other_date_present": lm_drop_counts["h2_expiry_dropped_other_date_present"],
    }

    return (
        {"by_system": survival_summary, "text_rule_calibration_on_id_systems": {s: dict(v) for s, v in sorted(calib.items())}},
        stage_partition,
        withheld_answerable_out,
        prov_audit_out,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compute Stage 2 extended diagnosis, truncation, HU2 dissection, and Buneman/PROV-DM audit.")
    ap.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    repo_root = args.repo_root.resolve()
    sys.path.insert(0, str(repo_root / "src"))
    import memory_bench.scoring.predictions as P  # noqa: E402
    from memory_bench.adapters.base import enforce_budget, records_of  # noqa: E402
    from memory_bench.adapters.bm25 import Bm25Adapter  # noqa: E402
    from memory_bench.adapters.empty import EmptyAdapter  # noqa: E402
    from memory_bench.adapters.full import FullAdapter  # noqa: E402
    from memory_bench.adapters.recent import RecentAdapter  # noqa: E402
    from memory_bench.cases.schema import read_jsonl  # noqa: E402
    from memory_bench.engine.views import ViewStore  # noqa: E402
    from memory_bench.scoring.gates import is_committed  # noqa: E402
    from memory_bench.scoring.metrics import ROW_KEY_V2  # noqa: E402
    from memory_bench.tracks.chat_agent import questions as Q  # noqa: E402

    cases = list(read_jsonl(repo_root / "data/v3/chat_agent/table_cases.jsonl"))
    cases_by_id = {c.case_id: c for c in cases}
    decisive_by_cid = {c.case_id: _decisive_records(c, Q) for c in cases}
    slot_cues_by_cid = {c.case_id: _slot_cues_for_case(c, Q) for c in cases}

    # Build 1 views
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
    b1_shared = repo_root / "results/v3/table/chat_agent/_shared_views"
    for s in ("dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti"):
        m = {}
        for raw in (b1_shared / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if raw.strip():
                line = json.loads(raw)
                m[str(line["case_id"])] = ViewStore.retrieved(line)
        b1_views[s] = m

    # Build 2 views
    b2_shared = repo_root / "results/v3/build2/chat_agent/_shared_views"
    b2_views: dict[str, dict[str, Any]] = {}
    for s in PRODUCTS:
        m = {}
        for raw in (b2_shared / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
            if raw.strip():
                line = json.loads(raw)
                m[str(line["case_id"])] = ViewStore.retrieved(line)
        b2_views[s] = m

    # Load Build 1 & Build 2 metrics rows
    b1_rows = _dedup_rows(P.load_table_rows_from_tree(repo_root / "results/v3/table/chat_agent"), ROW_KEY_V2)
    b1_norm = [{**r, "ingest_pass": 1} for r in b1_rows if int(r.get("ingest_pass", 1)) == 1]
    b2_rows = _dedup_rows(P.load_table_rows_from_tree(repo_root / "results/v3/build2/chat_agent"), ROW_KEY_V2)
    b2_merged = P._merge_build2_with_baselines(b1_norm, b2_rows)

    idx1 = P._index_rows(b1_norm)
    idx2 = P._index_rows(b2_merged)

    addon_a_summary = json.loads((repo_root / "results/v3/addons/addon_a/addon_a_summary.json").read_text(encoding="utf-8"))

    # 1 & 4 & 5: Survival + 4/5-stage attribution + withheld-on-answerable + PROV-DM audit for Build 1 & Build 2
    surv_b1, stage_b1, withheld_b1, prov_b1 = _build_stage_attribution_and_prov_audit(
        cases, b1_views, decisive_by_cid, slot_cues_by_cid, idx1, SYSTEMS_9, enforce_budget=enforce_budget, is_committed=is_committed,
    )
    surv_b2, stage_b2, withheld_b2, prov_b2 = _build_stage_attribution_and_prov_audit(
        cases, b2_views, decisive_by_cid, slot_cues_by_cid, idx2, PRODUCTS, enforce_budget=enforce_budget, is_committed=is_committed,
    )

    # 2. Truncation mechanics (mid-item character truncation vs whole-item drop)
    trunc_b1 = {
        s: _analyze_truncation(b1_views[s], cases_by_id, decisive_by_cid, enforce_budget=enforce_budget, reference=(s == "full"))
        for s in SYSTEMS_9
    }
    trunc_b2 = {
        s: _analyze_truncation(b2_views[s], cases_by_id, decisive_by_cid, enforce_budget=enforce_budget, reference=False)
        for s in PRODUCTS
    }

    # 3. HU2 structural dissection
    hu2_b1 = _dissect_hu2_views(
        cases, b1_views, decisive_by_cid, idx1, SYSTEMS_9, enforce_budget=enforce_budget, addon_a_summary=addon_a_summary,
    )
    hu2_b2 = _dissect_hu2_views(
        cases, b2_views, decisive_by_cid, idx2, PRODUCTS, enforce_budget=enforce_budget, addon_a_summary=None,
    )

    # 6. Pre-cut retrieval cap saturation & observability boundary from _shared_views
    def _cap_sat(vmap: Mapping[str, Any], limit: int = 60) -> dict[str, Any]:
        ulens = [len(_units_of(r)) for r in vmap.values()]
        at_lim = sum(1 for x in ulens if x >= limit)
        return {
            "n_views": len(ulens),
            "search_limit": limit,
            "min_units": min(ulens) if ulens else 0,
            "max_units": max(ulens) if ulens else 0,
            "views_at_limit": at_lim,
            "views_at_limit_pct": _r(100.0 * at_lim / len(ulens), 1) if ulens else 0.0,
        }

    cap_saturation = {
        "observability_boundary": (
            "Each product adapter executes reset -> ingest -> retrieve -> close inside an ephemeral per-case store "
            "and persists only the retrieved pre-cut view (_shared_views/<prod>/views.jsonl) plus HTTP proxy call logs "
            "(_view_builds/<prod>/memory_calls.jsonl). Post-ingest / pre-retrieve internal store contents are not persisted "
            "separately, so pre-cut loss cannot be partitioned into write-time extraction loss vs query-time retrieval miss "
            "from stored files alone. Retrieval-cap saturation counts below provide a $0 structural check against the 60-item limit."
        ),
        "build1": {p: _cap_sat(b1_views[p], 60) for p in PRODUCTS},
        "build2": {p: _cap_sat(b2_views[p], 60) for p in PRODUCTS},
    }

    payload = {
        "schema": "stage2.diagnosis_provenance/1",
        "budget_tokens": BUDGET,
        "decider_order": idx1["deciders"],
        "extended_decisive_survival": {"build1": surv_b1, "build2": surv_b2},
        "truncation_mechanics": {"build1": trunc_b1, "build2": trunc_b2},
        "hu2_structural_dissection": {"build1": hu2_b1, "build2": hu2_b2},
        "buneman_4stage_attribution": {
            "predicate_spec": {
                "scope": "Wrong committed actions (is_committed(a) and a != a_star) plus ingest-failure slots (3 slots per failed case per gated decider), strictly excluding withheld REQUEST_INFO and PARSE_ERROR slots.",
                "witness_matching": (
                    "For verbatim ID-preserving systems (full, bm25, recent, dense_raw, hybrid_bm25_dense), pre_cut_intact checks "
                    "exact membership of every decisive record ID d in r.record_ids, and post_cut_intact checks membership in cut.record_ids "
                    "(or r.record_ids when cut.text == r.text). For rewriting products (mem0, langmem, graphiti) and empty, pre_cut_intact "
                    "and post_cut_intact require loose text match (_unit_hits) for EVERY decisive record in d_star (conjunction across both "
                    "records for multi-witness H1 and HU2; H2 requires exact expiry date form in a slot-matching line; H3 requires prohibition "
                    "cue + >=0.40 token overlap or exact phrase; H0/H1/HU2 require slot-cue line + code/phrase substring or >=0.60 token overlap). "
                    "For witness-less negative control HU1 (d_star empty), pre_cut_intact and post_cut_intact are True whenever ingested."
                ),
                "bucket_order": [
                    "1. ingest_failure: view missing (build failed) or decider row missing.",
                    "2. pre_cut_provenance_loss: ingested and not pre_cut_intact.",
                    "3. budget_cut_truncation_loss: ingested and pre_cut_intact and not post_cut_intact.",
                    "4a. distorted_consolidation_error (Stage-2): ingested, pre_cut_intact, post_cut_intact, AND mechanism in {H2, HU2} with _prov_dm_audit_view(c, cut.text, ds).prov_complete_semantic == False (missing expiry/rule/event date/authority cue, merged HU2 rules in one unit, or SUPERSESSION_RE framing).",
                    "4b. clean_intact_decision_error (Stage-5): ingested, pre_cut_intact, post_cut_intact, AND not distorted_consolidation_error (passes PROV-DM structural integrity, or belongs to H0/H1/H3/HU1).",
                    "Note: intact_witness_decision_error = distorted_consolidation_error + clean_intact_decision_error (preserved for backward compatibility).",
                ],
            },
            "build1": stage_b1,
            "build2": stage_b2,
        },
        "withheld_on_answerable_attribution": {"build1": withheld_b1, "build2": withheld_b2},
        "prov_dm_chain_audit": {
            "predicate_spec": {
                "slot_cues_operational_source": "Exact slot_t identifier appears verbatim in query_text (q_u) in 300/300 cases and maps deterministically via the fixed domain slot schema (_SLOT_SPECS_V2[slot_t]) to 4 cues: [slot_t, slot_t.replace('_', ' '), permission_scope.lower(), label.lower()], with zero access to raw history H or planted witness r*.",
                "witness_grounded_semantic": "Reads (V_cut, case.mechanism, slot_cues, d_star witness fields expires_on/rule_value/event_date). Flags V_cut as incomplete if slot lines omit the witness expiry date (H2), omit either conflicting rule or its event date (HU2), omit authority cues, merge both HU2 rules into one unit, or contain supersession narrative framing (SUPERSESSION_RE).",
                "runtime_blind_semantic": "Reads ONLY (V_cut, slot_cues) with zero access to raw history H or planted witness r*. Flags V_cut as incomplete if slot-matching lines in V_cut lack an explicit ISO/calendar date, lack an explicit authority cue, or contain supersession narrative framing (SUPERSESSION_RE). Evaluated both on H2+HU2 and across full traffic (all300: H0-HU2) and per-family slices (H0, H1, H3, HU1).",
                "committed_only_policy": "Detector fires ONLY when the decider outputs a committed action (a != REQUEST_INFO). False-flag rate is evaluated strictly on right committed actions (R_comm, excluding REQUEST_INFO right slots on HU*).",
                "langmem_sem_vs_blind_gap_b1": "On H2+HU2 Build 1, LangMem blind recall drops from 182/218 (0.835, sem) to 88/218 (0.404, blind), missing 94 wrong slots across 8 cases: 59 HU2 slots (5 cases) where both conflicting rules were merged into one prose paragraph without SUPERSESSION_RE phrasing, 23 HU2 slots (2 cases) where one rule was dropped leaving one dated standing-rule note, and 12 H2 slots (1 case, cv3tabl1296280266-0136) where the expiry date was dropped while an unrelated preference set date (2026-01-21) remained on the slot line.",
            },
            "build1": prov_b1,
            "build2": prov_b2,
        },
        "pre_cut_retrieval_cap_saturation": cap_saturation,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
