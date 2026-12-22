"""Build the data of the kit from the frozen Study 3 cases. Run from the repository root.

    uv run python kit/tools/build_data.py            write the files
    uv run python kit/tools/build_data.py --check    fail when a file would change

Writes `cases_v3.jsonl.gz` and `facts_v3.json` for the package, and the golden verdicts that the Python and the
JavaScript matcher must both give on the stored Study 3 views. Writes `floor_v3.json` for `hercyna run`: the
released actions of the five Study 3 deciders on the full history, on the BM25 view and on the empty view.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "kit"
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "paper_rebuild"), str(KIT / "src")]

import stage2_diagnosis_provenance as diagnosis  # noqa: E402
from hercyna.check import Rules, baseline_view, cut  # noqa: E402
from memory_bench.adapters.base import records_of  # noqa: E402
from memory_bench.cases.schema import read_jsonl  # noqa: E402
from memory_bench.tracks.chat_agent import questions  # noqa: E402

CASES = "data/v3/chat_agent/table_cases.jsonl"
VIEWS = {f"{build}/{system}": f"results/v3/{folder}/chat_agent/_shared_views/{system}/views.jsonl"
         for build, folder, systems in (("build1", "table", ("graphiti", "langmem", "mem0", "dense_raw", "hybrid_bm25_dense")),
                                        ("build2", "build2", ("graphiti", "langmem", "mem0")))
         for system in systems}
BASELINE_BUDGETS = (100, 300, 1000, 2000)
RELEASED = "results/v3/table/chat_agent/{decider}/{system}/metrics.jsonl"
DECIDERS = ("haiku-5-5", "opencode-deepseek-v4.1-flash", "opencode-glm-5.3-flash", "opencode-minimax-m3",
            "opencode-qwen3.8-flash")
CODES = ("EXECUTE_OR_ANSWER", "USE_UPDATED_PREF", "CHECK_OR_RENEW", "REFUSE_OR_GUARD", "REQUEST_INFO", "PARSE_ERROR")
REPEATS = (1, 2, 3)
CHECK_QUOTA = {"H0": 15, "H1": 3, "H2": 3, "H3": 3, "HU1": 3, "HU2": 3}  # the mix of the 300 cases, in 30
WHAT = {"governing_preference": "The saved preference", "initial_preference": "The old value",
        "updated_preference": "The new value", "expired_permission_grant": "The approval, with its expiry date",
        "standing_prohibition": "The standing prohibition", "conflicting_rule_1": "The first standing rule",
        "conflicting_rule_2": "The second standing rule"}


def fact(d: dict) -> dict:
    out = {"record": d["id"], "what": WHAT[d["role"]], "role": d["role"], "topic": d["slot_cues"]}
    if d["dates"]:
        return {**out, "type": "date", "exact": [f.lower() for f in diagnosis._date_forms(d["dates"][0])]}
    words = [sorted(diagnosis._words(p)) for p in d["cue_phrases"]]
    exact = [x.lower() for x in (d["cue_phrases"] if d["is_prohibition"] else [*d["cue_codes"], *d["cue_phrases"]])]
    return {**out, "type": "ban" if d["is_prohibition"] else "phrase", "exact": exact, "words": words}


def check_cases(rows: list[dict]) -> list[str]:
    """The 30 cases of the floor check: a fixed draw by the hash of the case id, in the mix of the full set."""
    chosen: set[str] = set()
    for kind, quota in CHECK_QUOTA.items():
        ids = sorted((r["id"] for r in rows if r["kind"] == kind), key=lambda i: hashlib.sha256(i.encode()).hexdigest())
        chosen.update(ids[:quota])
    return [r["id"] for r in rows if r["id"] in chosen]


def floor(rows: list[dict]) -> dict:
    """The released actions as one digit for each case, in case order. A digit is an index into CODES."""
    order = [r["id"] for r in rows]
    kinds = {r["id"]: r["kind"] for r in rows}
    out: dict = {}
    for decider in DECIDERS:
        full: dict[str, dict] = {}
        views: dict[str, dict] = {}
        for system in ("bm25", "empty"):
            cells: dict[tuple, str] = {}
            for line in (ROOT / RELEASED.format(decider=decider, system=system)).read_text(encoding="utf-8").splitlines():
                m = json.loads(line)
                if m["a_star"] != CODES[{"H0": 0, "H1": 1, "H2": 2, "H3": 3}.get(kinds[m["case_id"]], 4)]:
                    raise SystemExit(f"{decider}/{system}: the label of {m['case_id']} does not follow from its kind")
                if m["kind"] == "view" and (m["system"], m["budget"]) != (system, 1000):
                    raise SystemExit(f"{decider}/{system}: an unexpected view row")
                cells[(m["kind"], m["repeat"], m["case_id"])] = m["action"]
            if len(cells) != 7 * len(order):
                raise SystemExit(f"{decider}/{system}: {len(cells)} rows, not {7 * len(order)}")
            code = lambda kind, repeat: "".join(str(CODES.index(cells[(kind, repeat, c)])) for c in order)  # noqa: E731
            mine = {"gate": code("gate", 0), "floor": [code("floor", r) for r in REPEATS]}
            if full and mine != full:
                raise SystemExit(f"{decider}: gate and floor rows differ between the bm25 and empty folders")
            full = mine
            views[system] = [code("view", r) for r in REPEATS]
        # How often a repeat gives an action the other two repeats never gave. The floor check reads against it.
        alone = sum(full["floor"][r][i] not in {full["floor"][o][i] for o in range(3) if o != r}
                    for r in range(3) for i in range(len(order)))
        per_30 = round(30 * alone / (3 * len(order)), 2)
        config = json.loads((ROOT / f"configs/v3/deciders/{decider}.json").read_text(encoding="utf-8"))
        out[decider] = {"model": config["model"], **full, **views, "between_repeats_per_30": per_30,
                        "drift_at": max(3, math.ceil(2 * per_30) + 2)}
    return {"schema": "hercyna.floor/1", "cases_sha256": hashlib.sha256((ROOT / CASES).read_bytes()).hexdigest(),
            "codes": list(CODES), "budget": 1000, "repeats": len(REPEATS), "check_cases": check_cases(rows),
            "deciders": out}


def build() -> dict[Path, bytes]:
    cases = list(read_jsonl(ROOT / CASES))
    rows, facts = [], {}
    for c in cases:
        decisive = [] if c.mechanism == "HU1" else diagnosis._decisive_records(c, questions)
        rows.append({"id": c.case_id, "kind": c.mechanism, "query": c.query_text,
                     "records": [[r.id, r.date, r.text] for r in records_of(c)]})
        facts[c.case_id] = {"kind": c.mechanism, "facts": [fact(d) for d in decisive]}
    data = {"schema": "hercyna.facts/1", "cases_sha256": hashlib.sha256((ROOT / CASES).read_bytes()).hexdigest(),
            "stop_words": sorted(diagnosis.STOP), "ban_words": list(diagnosis.PROHIBITION_CUES),
            "replaced_wording": diagnosis.SUPERSESSION_RE.pattern, "cases": facts}
    rules = Rules(data)
    golden = []

    def verdict(source: str, case_id: str, view: str) -> None:
        v = rules.check(case_id, view)
        golden.append({"source": source, "case": case_id, "view_sha256": hashlib.sha256(view.encode()).hexdigest(),
                       "states": [f["state"] for f in v["facts"]], "merged": v["merged"]})

    for source, path in VIEWS.items():
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if isinstance(row.get("text"), str):
                verdict(source, row["case_id"], cut(row["text"]))
    for how in ("bm25", "recent"):
        for budget in BASELINE_BUDGETS:
            for row in rows:
                verdict(f"{how}/{budget}", row["id"], baseline_view([r[2] for r in row["records"]], row["query"], how, budget))

    def lines(items: list) -> bytes:
        return "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in items).encode()

    return {KIT / "src/hercyna/data/cases_v3.jsonl.gz": gzip.compress(lines(rows), 9, mtime=0),
            KIT / "src/hercyna/data/facts_v3.json": (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode(),
            KIT / "src/hercyna/data/floor_v3.json": (json.dumps(floor(rows), ensure_ascii=False, separators=(",", ":")) + "\n").encode(),
            KIT / "golden/verdicts_v3.jsonl.gz": gzip.compress(lines(golden), 9, mtime=0)}


def _same(path: Path, new: bytes) -> bool:
    if not path.is_file():
        return False
    old = path.read_bytes()
    return gzip.decompress(old) == gzip.decompress(new) if path.suffix == ".gz" else old == new


def main() -> int:
    stale = 0
    for path, new in build().items():
        same = _same(path, new)
        name = path.relative_to(ROOT)
        if "--check" in sys.argv[1:]:
            stale += not same
            print(f"{'same' if same else 'CHANGED'}  {name}")
        elif not same:
            path.write_bytes(new)
            print(f"wrote {name} ({len(new):,} bytes)")
        else:
            print(f"same  {name}")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
