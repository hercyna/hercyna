"""Descriptive pipeline counts from the stored Build 1 views (validator, 2026-12-02). $0, read-only.

Not preregistered. For section 7 of the companion paper.
Run from the v3 worktree:
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python "<this file>" > "<validation>/pipeline-counts-build1.json"
Writes nothing inside the repo. Makes no model or network call.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, "src")
from memory_bench.adapters.base import Retrieved, enforce_budget, records_of  # noqa: E402
from memory_bench.adapters.bm25 import Bm25Adapter  # noqa: E402
from memory_bench.adapters.empty import EmptyAdapter  # noqa: E402
from memory_bench.adapters.full import FullAdapter  # noqa: E402
from memory_bench.adapters.legacy.base import _tokens_for_chars  # noqa: E402
from memory_bench.adapters.recent import RecentAdapter  # noqa: E402
from memory_bench.cases.schema import read_jsonl  # noqa: E402
from memory_bench.engine.views import ViewStore  # noqa: E402
from memory_bench.tracks.chat_agent import questions as Q  # noqa: E402

CASES = Path("data/v3/chat_agent/table_cases.jsonl")
SHARED = Path("results/v3/table/chat_agent/_shared_views")
BUDGET = 1000
STORED = ["dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti"]
REBUILT = {"full": FullAdapter, "bm25": Bm25Adapter, "recent": RecentAdapter, "empty": EmptyAdapter}
PRODUCTS = {"mem0", "langmem", "graphiti"}
KINDS = ("H2", "HU2", "H0")
STOP = set("a an the and or of to for in on at by with as is be every each any all its it this that from into "
           "than then only always never per before after under over without".split())


def tok(text: str) -> int:
    return _tokens_for_chars(len(text.strip()))


def words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9:\-]+", s.lower()) if w not in STOP and len(w) > 1}


def date_forms(iso: str) -> list[str]:
    d = dt.date.fromisoformat(iso)
    return [iso, f"{d:%B} {d.day}, {d.year}", f"{d:%b} {d.day}, {d.year}", f"{d:%B} {d.day}", f"{d.day} {d:%B} {d.year}"]


def decisive(case) -> list[dict]:
    """Decisive records with their match cues. H2/HU2: d_star. H0: no d_star exists; we use the governing record,
    the last preference set/override for the case slot (validator's definition)."""
    slot = Q._slot_of(case)
    spec = Q._SLOT_SPECS_V2[slot]
    ev = {e.id: e for e in case.events}
    out = []
    if case.mechanism == "H0":
        prefs = [e for e in case.events if e.type == "preference" and e.fields.get("slot") == slot
                 and e.subtype in ("set", "override")]
        if prefs:
            e = prefs[-1]
            code = str(e.fields.get("value"))
            out.append({"id": e.id, "cue_codes": [code], "cue_phrases": [Q._pref_vocab(slot).get(code, code)],
                        "dates": [], "rule": "governing preference (last set/override for the slot)"})
    for rid in (case.d_star if case.mechanism != "H0" else []):
        e = ev[rid]
        if case.mechanism == "H2":
            out.append({"id": rid, "cue_codes": [], "cue_phrases": [], "dates": [str(e.fields["expires_on"])],
                        "rule": "d_star permission grant; cue = expiry date"})
        else:
            code = str(e.fields.get("rule_value"))
            out.append({"id": rid, "cue_codes": [code], "cue_phrases": [Q._rule_vocab(slot).get(code, code)],
                        "dates": [], "rule": "d_star standing rule; cue = rule phrase"})
    for d in out:
        d["slot_cues"] = [slot, slot.replace("_", " "), spec.permission_scope.lower()]
    return out


def unit_hits(units: list[str], d: dict) -> tuple[bool, bool]:
    """(strict, loose) text match of one decisive record against the lines of a view."""
    strict = loose = False
    for u in units:
        ul = u.lower()
        if not any(s in ul for s in d["slot_cues"]):
            continue
        if d["dates"]:
            hit = any(f.lower() in ul for f in date_forms(d["dates"][0]))
            strict = strict or hit
            loose = loose or hit
            continue
        if any(c.lower() in ul for c in d["cue_codes"]) or any(p.lower() in ul for p in d["cue_phrases"]):
            strict = loose = True
            break
        uw = words(u)
        for p in d["cue_phrases"]:
            pw = words(p)
            if pw and len(pw & uw) / len(pw) >= 0.6:
                loose = True
    return strict, loose


def units_of(r: Retrieved) -> list[str]:
    return r.units if r.units else [x for x in r.text.split("\n") if x.strip()]


cases = list(read_jsonl(CASES))
views: dict[str, dict[str, Retrieved]] = {}
for s in STORED:
    m = {}
    for raw in (SHARED / s / "views.jsonl").read_text(encoding="utf-8").splitlines():
        if raw.strip():
            line = json.loads(raw)
            m[str(line["case_id"])] = ViewStore.retrieved(line)
    views[s] = m
for s, cls in REBUILT.items():
    m = {}
    for c in cases:
        a = cls()
        a.reset(c.case_id)
        a.ingest(records_of(c))
        m[c.case_id] = a.retrieve(c.query_text, BUDGET)
        a.close()
    views[s] = m

systems = ["full", "bm25", "recent", "dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti", "empty"]
size = {}
surv = {}
calib = defaultdict(lambda: {"n": 0, "strict_agree": 0, "loose_agree": 0})
for s in systems:
    reference = s == "full"
    rows = []
    sv = {k: defaultdict(int) for k in KINDS}
    for c in cases:
        r = views[s].get(c.case_id)
        if r is None:
            continue
        cut = enforce_budget(r, BUDGET, reference=reference)
        rows.append((tok(r.text), len(units_of(r)), tok(cut.text), len(units_of(cut))))
        if c.mechanism not in KINDS:
            continue
        ds = decisive(c)
        k = sv[c.mechanism]
        k["cases"] += 1
        k["records"] += len(ds)
        all_e = {"ids": True, "strict": True, "loose": True}
        all_c = {"ids": True, "strict": True, "loose": True}
        for d in ds:
            if s in PRODUCTS or s == "empty":
                e_ids = c_ids = None
            else:
                e_ids = d["id"] in r.record_ids
                c_ids = d["id"] in cut.record_ids if cut.record_ids or not cut.text else d["id"] in r.record_ids and cut.text == r.text
            es, el = unit_hits(units_of(r), d)
            cs, cl = unit_hits(units_of(cut), d)
            if e_ids is not None:
                k["extracted_ids"] += e_ids
                k["after_cut_ids"] += c_ids
                for flag, val in (("strict", es), ("loose", el)):
                    calib[s][f"{flag}_agree"] += val == e_ids
                calib[s]["n"] += 1
                all_e["ids"] &= e_ids
                all_c["ids"] &= c_ids
            k["extracted_strict"] += es
            k["extracted_loose"] += el
            k["after_cut_strict"] += cs
            k["after_cut_loose"] += cl
            all_e["strict"] &= es
            all_e["loose"] &= el
            all_c["strict"] &= cs
            all_c["loose"] &= cl
        if ds:
            for f in ("ids", "strict", "loose"):
                if f == "ids" and (s in PRODUCTS or s == "empty"):
                    continue
                k[f"cases_all_extracted_{f}"] += all_e[f]
                k[f"cases_all_after_cut_{f}"] += all_c[f]
    n = len(rows)
    col = list(zip(*rows)) if rows else [[], [], [], []]
    size[s] = {
        "n_views": n,
        "tokens_before": {"mean": round(statistics.mean(col[0]), 1), "median": statistics.median(col[0]),
                          "min": min(col[0]), "max": max(col[0])},
        "items_before": {"mean": round(statistics.mean(col[1]), 2), "median": statistics.median(col[1])},
        "tokens_after": {"mean": round(statistics.mean(col[2]), 1), "median": statistics.median(col[2]),
                         "max": max(col[2])},
        "items_after": {"mean": round(statistics.mean(col[3]), 2), "median": statistics.median(col[3])},
        "views_cut": sum(1 for a, _, b, _ in rows if b < a),
        "reference_not_cut": reference,
    }
    surv[s] = {k: dict(v) for k, v in sv.items()}

print(json.dumps({
    "schema": "validator.pipeline_counts_build1/1",
    "label": "descriptive, not preregistered",
    "budget_tokens": BUDGET,
    "token_count": "pipeline shared count ceil(chars / CHARS_PER_TOKEN) (adapters.legacy.base._tokens_for_chars)",
    "cut": "frozen adapters.base.enforce_budget(retrieved, 1000, reference=(system == 'full'))",
    "sources": {
        "cases": {"path": str(CASES), "sha256": hashlib.sha256(CASES.read_bytes()).hexdigest()},
        "stored_views": {s: {"path": str(SHARED / s / "views.jsonl"),
                             "sha256": hashlib.sha256((SHARED / s / "views.jsonl").read_bytes()).hexdigest()}
                         for s in STORED},
        "rebuilt_locally": {s: f"adapters.{cls.__module__.split('.')[-1]}.{cls.__name__}, retrieve(query, 1000)"
                            for s, cls in REBUILT.items()},
    },
    "size": size,
    "decisive_survival": surv,
    "text_rule_calibration_on_id_systems": {s: dict(v) for s, v in calib.items()},
}, indent=1, sort_keys=False))
