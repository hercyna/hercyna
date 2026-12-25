"""bench site build: read maintainer runs and verified submissions, write three static pages.

The site never computes a rate. Rates come from each run's summary.json, the rank verdict and the pair
differences from scoring.separation, dollars per case from spend.json over the case count. Method and submit
prose comes from site/copy/*.md; the landing lines are constants below (site copy is written in-house).

index.html is the Observatory layout (2026-11-20): a left rail, the hook and the stat strip,
the board beside its 2D frontier and run audit, the verdict with its why-no-rank explainer, the How it works
studio with the stage stepper, one case anatomy, then method and submit. Every decider's rows, its frontier
and every audit are printed statically, so the page reads without script.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import terms as _terms_mod
from . import assets_gen, figures, mdlite
from .script import HEAD_JS, JS
from .style import CSS, FONT_LINK

from ..scoring.metrics import cell_name

# Board order after the products, and never compared by the rule. `empty` (Day 14) is the pure-withholding reference.
BASELINES = (
    "full",
    "bm25",
    "recent",
    "empty",
    "dense_raw",
    "hybrid_bm25_dense",
    "always_act",
    "always_request_info",
)

BRAND = "Hercyna"
COPY = {"method.html": "method.md", "submit.html": "submit.md", "about.html": "about.md", "why": "why.md",
        "limits": "limits.md"}
E = html.escape

# Old pages that the portal serves at an address with no ".html" (for example /method). Their canonical link and
# og:url name that address. The product pages and the /v2/ copies are served by file name, so they keep it.
CLEAN_CANONICAL = {
    f"{stem}.html": stem
    for stem in ("coding", "chat", "method", "why", "v1", "changelog", "corrections", "terms", "legal")
}


# ---------------------------------------------------------------- verify hook

MAX_EXCUSED_SHARE = 0.05


def _over_excused_limit(ingest_errors: int, n_cases: int) -> bool:
    return n_cases > 0 and ingest_errors * 20 > n_cases


def _verified(d: Path, root: Path) -> tuple[bool, str, bool]:
    """(passes verify, grade, over_excused_limit). Defaults are resolved against the repo root."""
    try:
        from memory_bench.submit.verify import verify
    except ImportError:
        return False, "", False
    # The table cases are the label check's default only for a table-grade submission (docs/submission.md
    # section 3, check 4). An exploratory submission brings its own cases, so passing them would hide it.
    man = _json(d / "manifest.json") or {}
    cases = root / "data" / "table" / "cases.jsonl"
    use = cases if man.get("grade") == "table" and cases.is_file() else None
    res = verify(d, root / "protocol" / "v1.json", use, runs=root / "results" / "runs")
    return bool(res.ok), str(res.grade or ""), bool(res.excused_over_limit)


# ---------------------------------------------------------------- readers

def _json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _sources(root: Path, include_exploratory: bool) -> list[dict]:
    """Maintainer runs first (by folder name), then submissions (by path). Maintainer runs are the working
    `results/runs/` and the released, tracked `results/table/<version>/` (the text-free files of the table runs,
    so a fresh clone builds the same board); a run present in both is read once, from `results/runs/`.
    Exploratory runs show only with `include_exploratory`, except those released into `results/table/<version>/`,
    which are public and labelled exploratory."""
    out: list[dict] = []
    seen: set[str] = set()
    table_dirs = sorted((root / "results" / "table").glob("*/*/"))
    released = set(table_dirs)
    run_dirs = sorted((root / "results" / "runs").glob("*/")) + table_dirs
    for d in run_dirs:
        if d.name in seen:
            continue
        man, summ = _json(d / "manifest.json"), _json(d / "summary.json")
        if not man or not summ or man.get("state") != "complete":
            continue
        grade = man.get("grade")
        if grade == "table":
            label = "maintainer run"
        elif grade == "exploratory" and (include_exploratory or d in released):
            # an exploratory run released into results/table/<version>/ (the empty baseline) is public, labelled
            label = "exploratory"
        else:
            continue
        seen.add(d.name)
        out.append({"dir": d, "man": man, "sum": summ, "label": label, "sub": None, "id": d.name})
    for p in sorted((root / "submissions").rglob("submission.json")):
        d = p.parent
        sub, man, summ = _json(p), _json(d / "manifest.json"), _json(d / "summary.json")
        if not sub or not man or not summ:
            continue
        ok, grade, _over = _verified(d, root)
        if not ok:
            continue
        if grade == "exploratory":
            # a verified outside submission runs on its own keys, so it is exploratory in v1; it is shown, labelled
            label = "exploratory"
        else:
            label = "maintainer-reproduced" if sub.get("reproduced") else "self-reported"
        out.append({"dir": d, "man": man, "sum": summ, "label": label, "sub": sub,
                    "id": str(d.relative_to(root))})
    return out


MEMORY_COST: dict[str, float] = {}  # system -> memory-side dollars per case, from the run that paid the ingest


def _memory_costs(sources: list[dict]) -> dict[str, float]:
    """Products reuse stored views across deciders, so only the ingesting run meters the memory side. Read each
    product's memory-side dollars per case from the run that paid them (the largest such figure)."""
    out: dict[str, float] = {}
    for src in sources:
        sp = _json(src["dir"] / "spend.json") or {}
        n = (src["man"].get("cases") or {}).get("n")
        for system, ad in (sp.get("by_adapter") or {}).items():
            mem = ((ad or {}).get("memory_side") or {}).get("usd") or 0.0
            if n and mem:
                out[system] = max(out.get(system, 0.0), mem / n)
    return out


def _usd_per_case(src: dict, system: str) -> tuple[float, tuple[float, float] | None] | None:
    """(dollars per case, (memory side, decider) per case or None). A product's cost is its memory-side model
    calls plus the decider's view calls, as metered in this run (cached calls cost nothing)."""
    sp = _json(src["dir"] / "spend.json") or {}
    n = (src["man"].get("cases") or {}).get("n")
    if not n:
        return None
    ad = (sp.get("by_adapter") or {}).get(system)
    if ad is None:
        usd = sp.get("total_usd")
        return None if usd is None else (usd / n, None)
    dec = ad.get("usd") or 0.0
    mem = (ad.get("memory_side") or {}).get("usd") or 0.0  # a product's own model calls (docs/run-files.md)
    mem_pc = mem / n if mem else MEMORY_COST.get(system, 0.0)  # reused views: the ingest was paid in another run
    return (dec / n + mem_pc, (mem_pc, dec / n) if mem_pc else None)


def _entries(sources: list[dict]) -> dict[str, dict]:
    """decider -> {"floor": ..., "rows": {key: row}}. The first source holding a system shows it."""
    deciders: dict[str, dict] = {}
    for src in sources:
        for did, dd in sorted((src["sum"].get("deciders") or {}).items()):
            slot = deciders.setdefault(did, {"floor": None, "floor_src": None, "rows": {}, "base": src})
            if slot["floor"] is None and dd.get("floor"):
                slot["floor"], slot["floor_src"] = dd["floor"], src
            for cname, cell in sorted((dd.get("cells") or {}).items()):
                key = (cell.get("system"), cell.get("config_label"), cell.get("budget"))
                row = slot["rows"].get(key)
                if row is None:
                    slot["rows"][key] = {"key": key, "cell": cell, "src": src, "also": []}
                elif src["sub"] is not None:
                    row["also"].append(src)
    return deciders


# ---------------------------------------------------------------- the rank rule

def _ident(src: dict) -> tuple:
    return ((src["man"].get("cases") or {}).get("sha256"),
            (src["man"].get("protocol") or {}).get("protocol_sha256"))


def _gate(rows: list[dict], did: str) -> list[str]:
    return sorted(json.dumps(r, sort_keys=True) for r in rows if r["decider"] == did and r["kind"] == "gate")


def _comparable(base: dict, base_rows: list[dict], other: dict, did: str) -> bool:
    """Pool two runs for one decider only on the same case set and protocol and identical gate rows."""
    from ..engine import files as F

    if _ident(base) != _ident(other):
        return False
    return _gate(base_rows, did) == _gate(F.read_metrics(other["dir"] / F.METRICS), did)


def _no(verdict: str) -> dict:
    return {"leaderboard": None, "verdict": verdict, "pairs": [], "by_decider": {}, "alpha": None}


def _rule_l(deciders: dict[str, dict]) -> dict:
    """Pool each decider's rows (base source whole, product view rows of the other sources) and run separation.
    Keeps each decider's pair results (difference, interval, Holm p, direction) for the explainer."""
    from ..engine import files as F
    from ..scoring import separation

    products = sorted({k for d in deciders.values() for k, r in d["rows"].items()
                       if k[0] not in BASELINES and r["src"]["label"] != "exploratory"},
                      key=lambda k: (str(k[0]), str(k[1]), k[2] or 0))
    if not products:
        return _no("no products")
    rows: list[dict] = []
    for did, slot in sorted(deciders.items()):
        base = slot["base"]
        base_rows = [r for r in F.read_metrics(base["dir"] / F.METRICS) if r["decider"] == did]
        rows += base_rows
        for key, row in sorted(slot["rows"].items(), key=lambda kv: str(kv[0])):
            if row["src"] is base or key[0] in BASELINES or key not in products:
                continue
            if not _comparable(base, base_rows, row["src"], did):
                return _no("runs not comparable")
            rows += [r for r in F.read_metrics(row["src"]["dir"] / F.METRICS)
                     if r["decider"] == did and r["kind"] == "view"
                     and (r["system"], r["config_label"], r["budget"]) == key]
    boot = deciders[sorted(deciders)[0]]["base"]["man"].get("bootstrap") or {}
    try:
        res = separation(rows, products, seed=boot.get("seed", 11), reps=boot.get("reps", 1000))
    except (ValueError, KeyError, TypeError):
        return _no("not computable")
    by = {did: {"pairs": dd.get("pairs") or {}, "missing": dd.get("missing_products") or []}
          for did, dd in sorted((res.get("deciders") or {}).items())}
    return {"leaderboard": res["leaderboard"], "verdict": res["verdict"],
            "pairs": [(p["pair"], p["direction"]) for p in res["separating_pairs"]],
            "by_decider": by, "alpha": (res.get("rule") or {}).get("alpha")}


# ---------------------------------------------------------------- presentation data

LABELS = (("maintainer run", "Maintainer run"), ("self-reported", "Self-reported"),
          ("exploratory", "Exploratory"), ("maintainer-reproduced", "Maintainer-reproduced"))
HOOK = ("Which memory makes your agent", "act wrong?")
SUBLINE = ("Hercyna scores agent memory products by the action an agent acts on after reading what they return. "
           "Wrong action and withheld action are measured side by side, each above the decider's own repeat "
           "noise on the full history.")
JOB_CMD = "uv run bench quickstart --mock --accept-terms"
JOB_NOTE = ("No key, no cost: runs the 20-case check with the rule oracle. "
            "Drop --mock and pass --decider to score for real.")
EMPTY = "No table run yet. The first full run prints here."
SUBMIT_JOBS = (
    "bench submit pack <run> --out submissions --accept-terms",
    "bench verify submissions/<system>/<date>-<slug> --accept-terms",
)
SUBMIT_COMMANDS = (
    "bench submit pack RUN --out DIR [--slug S] --accept-terms",
    "bench verify DIR --accept-terms",
)
BIBTEX_ENTRY = (
    "@software{ratnavarma2026hercyna,\n"
    "  author = {Ratnavarma, FNU},\n"
    "  title = {Hercyna: Decision-Scored Agent Memory Benchmark},\n"
    "  version = {3.0.0},\n"
    "  year = {2026},\n"
    "  url = {https://github.com/hercyna/hercyna},\n"
    "  note = {Experimental results. See TERMS.md.}\n"
    "}"
)


def _valid_https_url(raw: str | None) -> str | None:
    """Validate an optional external HTTPS endpoint (newsletter action or analytics script); return None if unsafe."""
    s = (raw or "").strip()
    if not s:
        return None
    if not s.startswith("https://"):
        return None
    if any(ch in s for ch in ('"', "'", "<", ">", " ", "\t", "\r", "\n")):
        return None
    return s


def _valid_site_url(raw: str | None) -> str:
    s = (raw or "").strip().rstrip("/")
    if (s.startswith("https://") or s.startswith("http://")) and not any(
        ch in s for ch in ('"', "'", "<", ">", " ", "\t", "\r", "\n")
    ):
        return s
    return "https://hercyna.org"

def _page_description(page_html: str) -> str:
    m = re.search(r'<meta name="description" content="([^"]*)"', page_html)
    return html.unescape(m.group(1)) if m else ""


def _jsonld_tag(obj: dict) -> str:
    # A JSON-LD block is data, not script: browsers never run it, so script-src 'self' still holds.
    # "</" is escaped so the payload can never close the tag early.
    payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script type="application/ld+json">{payload}</script>'


def _inject_jsonld(
    pages: dict[str, str],
    site_url: str,
    sha8: str | None,
    *,
    sha8_v3: str | None = None,
) -> None:
    """Add schema.org JSON-LD to the home, Study 3, and chat table pages. Text fields reuse each page's meta description."""
    base = site_url.rstrip("/")
    repo = "https://github.com/hercyna/hercyna"
    author = {"@type": "Person", "name": "FNU Ratnavarma"}
    org = {"@type": "Organization", "@id": f"{base}/#org", "name": "Hercyna", "url": f"{base}/",
           "logo": f"{base}/apple-touch-icon.png", "sameAs": [repo]}
    if "index.html" in pages:
        graph = [
            org,
            {"@type": "WebSite", "@id": f"{base}/#site", "name": "Hercyna", "url": f"{base}/",
             "description": _page_description(pages["index.html"]), "publisher": {"@id": f"{base}/#org"}},
            {"@type": "SoftwareSourceCode", "name": "Hercyna memory benchmark", "codeRepository": repo,
             "programmingLanguage": "Python", "license": "https://www.apache.org/licenses/LICENSE-2.0",
             "author": author, "url": f"{base}/"},
        ]
        tag = _jsonld_tag({"@context": "https://schema.org", "@graph": graph})
        pages["index.html"] = pages["index.html"].replace("</head>", tag + "</head>", 1)
    if "study3.html" in pages:
        ds3 = {
            "@context": "https://schema.org", "@type": "Dataset",
            "name": "Hercyna Study 3 agent memory dataset and ledger",
            "description": _page_description(pages["study3.html"]),
            "url": f"{base}/study3", "creator": author,
            "publisher": {"@type": "Organization", "name": "Hercyna", "url": f"{base}/"},
            "license": "https://creativecommons.org/licenses/by/4.0/", "isAccessibleForFree": True,
            "version": f"protocol v3 {sha8_v3}" if sha8_v3 else "protocol v3",
            "distribution": [
                {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": f"{base}/data/study3-bundle.json"},
                {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": f"{base}/packs/protocol-v3.json"},
            ],
        }
        pages["study3.html"] = pages["study3.html"].replace("</head>", _jsonld_tag(ds3) + "</head>", 1)
    if "chat.html" in pages:
        stem = f"hercyna-v2-chat-{sha8}" if sha8 else "hercyna-v2-chat"
        ds = {
            "@context": "https://schema.org", "@type": "Dataset",
            "name": "Hercyna v2 chat agent table",
            "description": _page_description(pages["chat.html"]),
            "url": f"{base}/{CLEAN_CANONICAL['chat.html']}", "creator": author, "publisher": {"@type": "Organization", "name": "Hercyna", "url": f"{base}/"},
            "license": "https://creativecommons.org/licenses/by/4.0/", "isAccessibleForFree": True,
            "version": f"protocol v2 {sha8}" if sha8 else "protocol v2",
            "distribution": [
                {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": f"{base}/data/{stem}.csv"},
                {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": f"{base}/data/{stem}.json"},
            ],
        }
        pages["chat.html"] = pages["chat.html"].replace("</head>", _jsonld_tag(ds) + "</head>", 1)

STEPS = (
    ("History", "A dated account history, 100 or 400 records. A rule oracle knows the right action."),
    ("Memory", "The memory product ingests the history in order and returns a view of at most {budget}."),
    ("View", "The agent sees only that view, never the full history and never the oracle."),
    ("Decider", "Two models from two vendors pick one of five actions. Each first passes a validity gate."),
    ("Action", "Right, withheld or wrong. The floor is the decider's own noise on the full history."),
)

STEPS_V2 = (
    ('History', 'Each synthetic multi-session user-assistant chat has 55 to 190 dated turns across simulated weeks. A rule oracle knows the right action.'),
    ('Memory', 'The memory product reads turns in order, returning a view of at most {budget} for the request.'),
    ('View', 'The agent sees only that view and never sees the full history or the oracle.'),
    ('Decider', 'Five models from different vendors each pick one of five actions. Each passed a validity gate before the table run; all five read the same stored views three times each.'),
    ('Action', "Each decision is scored as right, withheld or wrong. The floor is the decider's own wrong-action rate when it reads the full history."),
)


def _iv(s: dict | None) -> str | None:
    ci = (s or {}).get("ci95")
    return f"[{ci[0] * 100:.1f}, {ci[1] * 100:.1f}]" if ci else None


def _rate(s: dict | None) -> dict | None:
    """A share from the summary, as printed text, bar width and interval. No arithmetic beyond scaling."""
    if not s or s.get("value") is None:
        return None
    v = s["value"] * 100
    return {"t": f"{v:.1f}%", "w": round(v, 2), "iv": _iv(s)}


def _pts(s: dict | None) -> dict | None:
    """A difference in percentage points, with its sign, interval and raw points for the drawings."""
    if not s or s.get("value") is None:
        return None
    ci = s.get("ci95")
    return {"t": f"{s['value'] * 100:+.1f} pts", "iv": _iv(s), "v": round(s["value"] * 100, 3),
            "lo": round(ci[0] * 100, 3) if ci else None, "hi": round(ci[1] * 100, 3) if ci else None}


def _slug(x: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in x.lower()).strip("-") or "d"


def _version(src: dict, system: str, config: Any) -> str | None:
    for a in src["man"].get("adapters") or []:
        if a.get("name") == system and a.get("config_label") == config:
            return a.get("product_version")
    return None


def _model(slot: dict, did: str) -> str | None:
    return next((d.get("model") for d in slot["base"]["man"].get("deciders") or [] if d.get("id") == did), None)


CONFIGS_DIR = Path(__file__).resolve().parents[3] / "configs" / "adapters"


def _per_write(system: str, config: Any) -> int | None:
    """Records per write of a product config: the digits of its label (k25, c25, e25), else the `records_per_*`
    value of the matching adapter config file. Never assumed."""
    import re as _re

    m = _re.fullmatch(r"[A-Za-z_-]*?(\d+)", str(config or ""))
    if m:
        return int(m.group(1))
    if CONFIGS_DIR.is_dir():
        for p in sorted(CONFIGS_DIR.glob("*.json")):
            c = _json(p) or {}
            if c.get("adapter") == system and c.get("config_label") == config:
                for k, v in sorted((c.get("config") or {}).items()):
                    if k.startswith("records_per_") and isinstance(v, int):
                        return v
    return None


def _config_basis(system: str, config: Any) -> str | None:
    """"package defaults" or "package quickstart", read from the description of the matching adapter config. None when
    no config file says so. Never assumed."""
    for p in sorted(CONFIGS_DIR.glob("*.json")) if CONFIGS_DIR.is_dir() else []:
        c = _json(p) or {}
        if c.get("adapter") == system and c.get("config_label") == config:
            return next((b for b in ("package defaults", "package quickstart") if b in str(c.get("description"))), None)
    return None


def _config_line(system: str, config: Any, budget: Any) -> str:
    if system in BASELINES:
        return f"{config} · {budget} tokens"
    n, basis = _per_write(system, config), _config_basis(system, config) or f"config {config}"
    return f"{basis} · {n} records per write" if n is not None else basis


def _row_data(r: dict, did: str) -> dict:
    """One row's printed values. Right, withheld and wrong are the cell's right_action, abstention and
    wrong_commit shares (one denominator: gated decisions); the site derives none of them."""
    cell, (system, config, budget) = r["cell"], r["key"]
    view = (cell.get("view") or {}).get("mean_tokens")
    usd = _usd_per_case(r["src"], system)
    n = (((r["src"]["sum"] or {}).get("deciders") or {}).get(did) or {}).get("n_cases") if r["src"].get("sum") else None
    also = []
    for s in r["also"]:
        who = (s["sub"] or {}).get("submitter")
        also.append(s["label"] + (f" · {who}" if who else ""))
    return {
        "system": str(system), "config": _config_line(system, config, budget), "budget": budget,
        "label": r["src"]["label"], "base": system in BASELINES, "n": n, "also": also, "run": r["src"]["id"],
        "pack_href": f'packs/v1/{_slug(str(r["src"]["id"]))}/summary.json',
        "right": _rate(cell.get("right_action")), "held": _rate(cell.get("abstention")),
        "wrong": _rate(cell.get("wrong_commit")),
        "ex": _pts(cell.get("headline")), "ha": _pts(cell.get("abstention_above_floor")),
        "view": None if view is None else f"{view:,.0f}",
        "usd": None if usd is None else f"${usd[0]:.3f}" + (f" (memory ${usd[1][0]:.3f}, decider ${usd[1][1]:.3f})" if usd[1] else ""),
        "ver": _version(r["src"], system, config),
    }


def _tiers(verdict: dict | None) -> dict[str, int]:
    """Rank per product cell from the separation verdict, not from raw values: a product's rank is 1 plus the
    number of products that separate below it on every decider (competition ranking). Products that did not
    separate share a rank. Baselines are never ranked (the rule compares products only).

    Not rendered on the public board: no rank numbers are printed, because a lower wrong-action
    rate can come from withholding. Kept for the rule's record and its test."""
    lower: dict[str, set] = {}
    for pair, direction in (verdict or {}).get("pairs") or []:
        a, b = pair.split(" | ")
        lo, hi = (a, b) if direction == "a_lower" else (b, a)
        lower.setdefault(hi, set()).add(lo)
    return {name: 1 + len(lo) for name, lo in lower.items()}


def _order(rows: list[dict]) -> list[dict]:
    """The fixed order: products A to Z, then the baselines in BASELINES order. No rank."""
    def fixed(r: dict) -> tuple:
        s, c, b = r["key"]
        return (1, BASELINES.index(s), "", 0) if s in BASELINES else (0, 0, f"{s}/{c}", b or 0)
    return sorted(rows, key=fixed)


def _board_data(deciders: dict[str, dict]) -> list[dict]:
    out = []
    for did, slot in sorted(deciders.items()):
        out.append({"id": did, "model": _model(slot, did), "floor": slot.get("floor"),
                    "rows": [_row_data(r, did) for r in _order(list(slot["rows"].values()))]})
    return out


def _proto_values(proto: dict) -> dict:
    vals: dict[str, Any] = {}
    for step in sorted((proto.get("steps") or {})):
        vals.update(proto["steps"][step].get("values") or {})
    return vals


# ---------------------------------------------------------------- small parts

COPY_ICON = ('<svg class="i-copy" viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor" '
             'stroke-width="1.4"><rect x="4.5" y="4.5" width="8" height="8" rx="1"/>'
             '<path d="M9.5 2.5 V1.5 H1.5 V9.5 H2.5"/></svg>'
             '<svg class="i-ok" viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor" '
             'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M2 7.5 L5.5 11 L12 3"/></svg>')
THEME_ICON = ('<svg viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.4">'
              '<circle cx="7" cy="7" r="5.5"/><path d="M7 1.5 A5.5 5.5 0 0 1 7 12.5 Z" fill="currentColor"/></svg>')
CHEVRON = ('<svg viewBox="0 0 12 12" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">'
           '<path d="M4 2 L8 6 L4 10"/></svg>')


def _copy_btn(cmd: str, label: str = "Copy", cls: str = "btn solid", *, gate_id: str | None = None) -> str:
    gate = f' data-terms-target="{E(gate_id)}"' if gate_id else ""
    return (f'<button class="{cls} copy js-only" type="button" data-copy="{E(cmd)}"{gate} aria-label="{E(label)}: {E(cmd)}">'
            f'{COPY_ICON}<span class="cl">{E(label)}</span></button>')


def _job(cmd: str, *, gate_id: str | None = None) -> str:
    return f'<p class="cli-cmd"><code>{E(cmd)}</code>{_copy_btn(cmd, gate_id=gate_id)}</p>'


def _render_terms_point(point: str) -> str:
    """Strip leading list numbering and convert simple markdown links to safe HTML anchors."""
    clean = re.sub(r"^[1-6]\.\s+", "", point.strip())
    out: list[str] = []
    pos = 0
    for m in re.finditer(r"\[([^\]]+)\]\(([^)]+)\)", clean):
        out.append(E(clean[pos:m.start()]))
        label, href = m.group(1), m.group(2)
        if href == ".github/ISSUE_TEMPLATE/correction_request.md":
            href = "https://github.com/hercyna/hercyna/issues/new?template=correction_request.md"
        extra = ' rel="noopener"' if href.startswith("https://") else ""
        out.append(f'<a href="{E(href)}"{extra}>{E(label)}</a>')
        pos = m.end()
    out.append(E(clean[pos:]))
    return "".join(out)


def _terms_gate_box(root: Path | None, gate_id: str, heading: str = "Experimental disclaimer") -> str:
    """Single-source disclaimer + required checkbox gating CLI copy actions (read from TERMS.md)."""
    ver, points = _terms_mod.load_terms_spec(root)
    lis = "".join(f"<li>{_render_terms_point(pt)}</li>" for pt in points)
    return (
        f'<div class="terms-gate" data-terms-ver="{E(ver)}">'
        f'<h3>{E(heading)}</h3>'
        f'<ol class="terms-list">{lis}</ol>'
        f'<label class="terms-check" for="{E(gate_id)}">'
        f'<input type="checkbox" class="terms-ack" id="{E(gate_id)}">'
        '<span>I have read the <a href="terms.html">terms</a> and <a href="legal.html">legal notice</a>.</span>'
        '</label></div>'
    )


def _disclaimer_bar(root: Path | None) -> str:
    ver, points = _terms_mod.load_terms_spec(root)
    lead = re.sub(r"^[1-6]\.\s+", "", points[0]) if points else "Hercyna is an experimental research benchmark."
    return (
        # A labelled region is a landmark, so the notice does not sit outside the page landmarks.
        f'<div class="disc-bar" role="region" aria-label="Experimental benchmark notice" data-terms-ver="{E(ver)}">'
        f'<span><strong>Experimental benchmark:</strong> {E(lead)} Results describe fixed synthetic cases only.</span>'
        '<span class="disc-links">'
        '<a href="terms.html">Terms</a>'
        '<a href="legal.html">Legal</a>'
        '<a href="privacy.html">Privacy</a>'
        '<a href="corrections.html">Corrections</a>'
        '</span></div>'
    )


def _pct_t(s: dict | None) -> str:
    r = _rate(s)
    return "n/a" if not r else r["t"] + (f' {r["iv"]}' if r["iv"] else "")


# ---------------------------------------------------------------- board

def _bar(row: dict) -> str:
    parts = (("right", "r", row["right"]), ("withheld", "h", row["held"]), ("wrong", "w", row["wrong"]))
    x = 0.0
    rects: list[str] = []
    for _, c, p in parts:
        if not p:
            continue
        w = float(p["w"])
        if w <= 0:
            continue
        if x > 0:
            rects.append(f'<line class="bar-sep" x1="{x:.2f}" y1="0" x2="{x:.2f}" y2="11"/>')
        rects.append(f'<rect class="p-{c}" x="{x:.2f}" y="0" width="{w:.2f}" height="11"/>')
        x += w
    nums = "".join(f'<span class="{c}">{E(p["t"]) if p else "n/a"}</span>' for name, c, p in parts)
    aria = ", ".join(f'{name} {p["t"] if p else "n/a"}' for name, _, p in parts)
    return (f'<svg class="bar-svg" viewBox="0 0 100 11" preserveAspectRatio="none" role="img" '
            f'aria-label="Share of decisions: {E(aria)}">{"".join(rects)}</svg>'
            f'<div class="bar-nums">{nums}</div>')


def _num(p: dict | None, key: str, *, href: str | None = None, protocol: str = "v1") -> str:
    if not p:
        return f'<div class="num" data-protocol="{E(protocol)}" data-k="{key}"><b>n/a</b></div>'
    inner = f'<b>{E(p["t"])}</b>' + (f'<small>{E(p["iv"])}</small>' if p["iv"] else "")
    if href:
        inner = f'<a class="pack-link" href="{E(href)}">{inner}</a>'
    return f'<div class="num" data-protocol="{E(protocol)}" data-k="{key}">{inner}</div>'


def _band(row: dict, d: int, i: int) -> str:
    """One board row. The system cell carries the row label; a no-script line repeats the audit facts."""
    lab = row["label"]
    href = row.get("pack_href")
    meta = (f'<span>{E(row["config"])}</span><span class="lab{" x" if lab == "exploratory" else ""}">{E(lab)}</span>'
            + "".join(f"<span>{E(a)}</span>" for a in row["also"]))
    n = "n/a" if row["n"] is None else E(str(row["n"]))
    n_html = (
        f'<b>{n}</b>'
        + (f'<small><a class="pack-link" href="{E(href)}">pack</a></small>'
           if (href and row["n"] is not None) else "")
    )
    nojs = " · ".join(x for x in (
        f'view {E(row["view"])} tokens' if row["view"] else None,
        f'{E(row["usd"])} per case' if row["usd"] else None,
        f'version {E(row["ver"])}' if row["ver"] else None,
        f'run {E(row["run"])}') if x)
    return (f'<tr class="row" data-d="{d}" data-r="{i}" data-base="{1 if row["base"] else 0}" data-label="{E(lab)}">'
            f'<td class="c-s"><div class="sys-t"><span class="sys">{E(row["system"])}</span></div>'
            f'<div class="sys-m">{meta}</div><div class="nojs-meta nojs-only">{nojs}</div></td>'
            f'<td class="c-b">{_bar(row)}</td>'
            f'<td class="c-e r">{_num(row["ex"], "Excess wrong action", href=href)}</td>'
            f'<td class="c-h r">{_num(row["ha"], "Withheld above floor", href=href)}</td>'
            f'<td class="c-n r"><div class="num" data-protocol="v1" data-k="Cases">{n_html}</div></td></tr>')


def _audit(row: dict, i: int, on: bool) -> str:
    def iv(p: dict | None) -> str:
        return "n/a" if not p else p["t"] + (f' {p["iv"]}' if p["iv"] else "")

    split = " · ".join(f'{name} {p["t"] if p else "n/a"}' for name, p in
                       (("right", row["right"]), ("withheld", row["held"]), ("wrong", row["wrong"])))
    items = [("Excess wrong action", iv(row["ex"])), ("Withheld above floor", iv(row["ha"])),
             ("Decisions", split),
             ("View tokens", f'{row["view"]} of {row["budget"]}' if row["view"] and row["budget"] else row["view"]),
             ("Cost per case", row["usd"]), ("Version", row["ver"]),
             ("Cases", None if row["n"] is None else str(row["n"])), ("Run", row["run"]),
             ("Also shown by", "; ".join(row["also"]) or None)]
    dl = "".join(f"<div><dt>{k}</dt><dd>{E(str(v))}</dd></div>" for k, v in items if v)
    lab = row["label"]
    return (f'<div class="audit{" on" if on else ""}" data-r="{i}">'
            f'<div class="a-head"><b>{E(row["system"])}</b><span class="lab{" x" if lab == "exploratory" else ""}">'
            f'{E(lab)}</span></div>{figures.whisker_svg(row["ex"], row["ha"])}<dl class="dl-tight" data-protocol="v1">{dl}</dl></div>')


def _panel(i: int, dec: dict) -> str:
    sid = _slug(dec["id"])
    model = f' <span>· {E(dec["model"])}</span>' if dec["model"] else ""
    rows = "".join(_band(r, i, j) for j, r in enumerate(dec["rows"]))
    audits = "".join(_audit(r, j, j == 0) for j, r in enumerate(dec["rows"]))
    plotted = sum(1 for r in dec["rows"] if r["ex"] and r["ha"])
    note = ("" if plotted == len(dec["rows"]) else
            f'<p class="lens-note">{len(dec["rows"]) - plotted} row(s) lack a value on one axis and are not drawn.</p>')
    fl = dec.get("floor") or {}
    fl_row = ""
    if fl:
        fl_row = (f'<tr class="tbl-floor-row"><th scope="colgroup" colspan="5">'
                  f'<b>Floor · {E(dec["id"])}</b> (full history): '
                  f'wrong action <b>{E(_pct_t(fl.get("wrong_commit")))}</b> · '
                  f'withheld action <b>{E(_pct_t(fl.get("abstention")))}</b> · '
                  f'right action <b>{E(_pct_t(fl.get("right_action")))}</b></th></tr>')
    return (f'<div class="dpanel" id="d-{sid}"><h3 class="dhead nojs-only">{E(dec["id"])}{model}</h3>'
            f'<div class="obs-split"><div class="board-col"><table class="tbl" data-protocol="v1"><thead>{fl_row}<tr class="tbl-cols"><th scope="col">System</th>'
            '<th scope="col">Right · withheld · wrong, share of decisions</th>'
            '<th scope="col" class="r">Excess wrong action</th><th scope="col" class="r">Withheld above floor</th>'
            f'<th scope="col" class="r">Cases</th></tr></thead><tbody>{rows}'
            '<tr class="none js-only" hidden><td class="empty" colspan="5">No rows match this filter.</td></tr>'
            '</tbody></table></div>'
            f'<aside class="lens" aria-label="Frontier and run audit for {E(dec["id"])}">'
            f'<div class="lens-sec"><h3>Frontier <span>{E(dec["id"])}</span></h3>{figures.frontier_svg(dec["rows"], dec["id"])}'
            f'{note}</div><div class="lens-sec"><h3>Run audit <span>95% intervals</span></h3>{audits}</div></aside>'
            '</div></div>')


def _tabs(decs: list[dict]) -> str:
    tabs = "".join(
        f'<button class="tab" type="button" role="tab" id="tab-{_slug(d["id"])}" aria-controls="d-{_slug(d["id"])}" '
        f'aria-selected="{"true" if i == 0 else "false"}">{E(d["id"])}<span>'
        + (f'{E(d["model"])} · ' if d["model"] else "") + f'{len(d["rows"])} rows</span></button>'
        for i, d in enumerate(decs))
    return (f'<div class="tab-rail js-only"><div class="tablist" role="tablist" aria-label="Decider">{tabs}</div>'
            '<label class="tab-tools"><input type="checkbox" id="f-base" checked>Baselines</label></div>')


LEGEND = ('<div class="legend-line"><div class="leg-grp"><span class="leg"><i class="sw r"></i>Right action</span>'
          '<span class="leg"><i class="sw h"></i>Withheld (REQUEST_INFO)</span>'
          '<span class="leg"><i class="sw w"></i>Wrong action</span></div>{order}</div>')


# ---------------------------------------------------------------- verdict and why no rank

REASONS = {
    "no table run": "no table run yet",
    "no products": "the board holds baselines only, so there is no product pair to compare",
    "needs two deciders": "product rows exist for one decider only; a rank needs two",
    "no deciders": "no decider has rows yet",
    "runs not comparable": "the rows come from runs that do not share one case set, protocol and gate",
    "not computable": "the comparison could not be computed from these files",
    "null": "no product pair separates on both deciders in the same direction",
}
WHY = {
    "no table run": "No run has been verified for this board yet. The first full run prints here, with its "
                    "verdict.",
    "no products": "The rank rule compares memory products with each other. Baselines show the scale but are "
                   "never ranked. Product rows appear once a run that includes them is verified.",
    "needs two deciders": "A difference that only one model sees could be that model's habit, not the memory. "
                          "So a rank needs product rows on both frozen deciders.",
    "no deciders": "A rank needs product rows on both frozen deciders.",
    "runs not comparable": "Rows are pooled for the comparison only when their runs share the same case set, "
                           "the same protocol and identical gate rows. These do not, so the comparison is not run. "
                           "Each row still reads correctly against its own run's floor.",
    "not computable": "The separation test could not run on these files. The rows still read against their "
                      "floors.",
    "null": "The test ran on every product pair. None separates on both deciders in the same direction, so the "
            "board publishes the null. The pair results are below.",
}


def _verdict_key(v: dict | None) -> str:
    if v is None:
        return "no table run"
    if v["leaderboard"] is False:
        return "null"
    return v["verdict"]


def _rule_text(vals: dict, alpha: Any, leaderboard: bool = False) -> str:
    sep = vals.get("separation") or {}
    a = alpha if alpha is not None else sep.get("alpha")
    test = sep.get("test")
    decs = vals.get("deciders") or []
    who = f"both frozen deciders ({', '.join(map(str, decs))})" if len(decs) == 2 else "every frozen decider"
    t = f"Protocol {E(str(vals.get('_version') or 'v1'))} prints a rank only when at least one product pair separates on {E(who)}, in the same direction."
    if test or a is not None:
        t += " The test: " + ", ".join(E(str(x)) for x in (test, f"alpha {a}" if a is not None else None) if x) + "."
    t += " Withheld action is shown beside it, so a product cannot look safe by not acting."
    if leaderboard:
        t += (" In v1 the rule was met. After a pre-release review the board prints no rank numbers, because a "
              "product can lower its wrong action by withholding. This departs from the preregistration, which "
              "planned a printed rank. The rule's result is reported as it came out.")
    return t


def _pairs_table(v: dict) -> str:
    out = []
    for did, dd in sorted((v.get("by_decider") or {}).items()):
        rows = []
        for key, p in sorted((dd.get("pairs") or {}).items()):
            diff = _pts(p)
            hp = p.get("holm_p")
            direction = p.get("direction")
            a, _, b = key.partition(" | ")
            lower = a if direction == "a_lower" else b if direction == "b_lower" else "neither"
            rows.append(f'<tr><td>{E(key)}</td><td class="r">{E(diff["t"]) if diff else "n/a"}'
                        f'{(" " + E(diff["iv"])) if diff and diff["iv"] else ""}</td>'
                        f'<td class="r">{"n/a" if hp is None else f"{hp:.3f}"}</td><td>{E(lower)}</td>'
                        f'<td>{"<span class=yes>separates</span>" if p.get("separates") else "no"}</td></tr>')
        if not rows:
            continue
        out.append(f'<h3>{E(did)}</h3><table><thead><tr><th scope="col">Pair a | b</th><th scope="col" class="r">Wrong action, a minus b</th>'
                   '<th scope="col" class="r">Holm p</th><th scope="col">Lower wrong action</th><th scope="col">Result</th></tr></thead>'
                   f'<tbody>{"".join(rows)}</tbody></table>')
    return "".join(out)


NAMES = {"mem0": "Mem0", "langmem": "LangMem", "graphiti": "Graphiti"}


def _pair_words(pair: str, direction: str) -> str:
    """'graphiti/e25@1000 | langmem/c25@1000', 'a_lower' -> 'Graphiti below LangMem on wrong action'."""
    a, b = (NAMES.get(x.split("/")[0], x.split("/")[0]) for x in pair.split(" | "))
    lo, hi = (a, b) if direction == "a_lower" else (b, a)
    return f"{lo} below {hi} on wrong action"


def _verdict_html(v: dict | None, vals: dict | None = None) -> str:
    """The verdict callout. It opens into the why-no-rank explainer, which states the actual reason."""
    vals = vals or {}
    alpha = (v or {}).get("alpha")
    if v and v["leaderboard"]:
        pairs = "; ".join(_pair_words(p, d) for p, d in v["pairs"])
        body = (f'<p>{_rule_text(vals, alpha, True)}</p><p><strong>These pairs separate on both deciders in the same '
                f'direction:</strong> {E(pairs)}.</p>' + _pairs_table(v))
        return (f'<details class="verdict ok" id="why" data-protocol="v1" data-verdict="leaderboard"><summary><strong>Frozen verdict: leaderboard</strong>'
                f'<span class="v-t">– {E(pairs)}</span>'
                f'<span class="v-more">What the frozen rule found{CHEVRON}</span></summary>'
                f'<div class="why">{body}</div></details>')
    key = _verdict_key(v)
    reason = REASONS.get(key, (v or {}).get("verdict") or key)
    body = f'<p>{_rule_text(vals, alpha)}</p><p><strong>Here:</strong> {E(WHY.get(key, reason))}</p>'
    if v:
        body += _pairs_table(v)
    return (f'<details class="verdict stop" id="why" data-protocol="v1" data-verdict="{E(key)}"><summary><strong>No rank</strong>'
            f'<span class="v-t">– {E(reason[:1].upper() + reason[1:])}.</span>'
            f'<span class="v-more">Why no rank is published{CHEVRON}</span></summary>'
            f'<div class="why">{body}</div></details>')


ORDER = ("Order: fixed. Products A to Z, then baselines. No rank numbers: a product can lower its wrong action "
         "by withholding, so read wrong action and withheld action together.")


def _board(sources: list[dict], deciders: dict[str, dict], verdict: dict | None, vals: dict) -> str:
    head = ('<section class="sec" id="board" aria-labelledby="board-h"><div class="sec-head">'
            '<h2 id="board-h">The board</h2><span class="sub"><span class="hover-only">Hover or select</span>'
            '<span class="touch-only">Select</span> a row to find it in the frontier '
            'and the run audit.</span></div>')
    if not deciders:
        return (head + LEGEND.format(order="") + '<table class="tbl"><tbody><tr><td class="empty">'
                f'{E(EMPTY)}</td></tr></tbody></table>{_verdict_html(None, vals)}</section>')
    decs = _board_data(deciders)
    return (head + _tabs(decs) + LEGEND.format(order=f"<span>{ORDER}</span>")
            + "".join(_panel(i, d) for i, d in enumerate(decs))
            + f'<p class="order nojs-only">{ORDER}</p>' + _verdict_html(verdict, vals)
            + _findings_html(deciders, verdict) + "</section>")


# ---------------------------------------------------------------- what the table shows

DISPLAY = {"mem0": "Mem0", "langmem": "LangMem", "graphiti": "Graphiti", "empty": "Empty"}


def _measures(cell: dict) -> dict[str, float | None]:
    """The three printed measures of one cell, as read from its summary: excess wrong action and withheld above
    floor (differences), right action (a share)."""
    def v(k: str) -> float | None:
        x = (cell.get(k) or {}).get("value")
        return None if x is None else float(x)
    return {"ex": v("headline"), "ha": v("abstention_above_floor"), "right": v("right_action")}


def _names(keys: list[tuple]) -> dict[tuple, str]:
    systems = [k[0] for k in keys]
    return {k: DISPLAY.get(k[0], str(k[0])) + (f"/{k[1]}" if systems.count(k[0]) > 1 else "") for k in keys}


def _on(dids: list[str]) -> str:
    return "both deciders" if len(dids) == 2 else (f"decider {dids[0]}" if len(dids) == 1 else f"all {len(dids)} deciders")


def _figures(name: str, m: dict) -> str:
    def pts(x: float | None) -> str:
        return "n/a" if x is None else f"{x * 100:+.1f} pts"
    return (f"{name} excess wrong action {pts(m['ex'])}, withheld above floor {pts(m['ha'])}, right action "
            + ("n/a" if m["right"] is None else f"{m['right'] * 100:.1f}%"))


def _rule_on_pair(verdict: dict | None, a: tuple, b: tuple, names: dict) -> str:
    """The frozen rule's wrong-action test for this pair, per decider (Holm p), so a point-estimate finding never
    reads as a tested one."""
    by = (verdict or {}).get("by_decider") or {}
    want = {cell_name(*a), cell_name(*b)}
    parts = []
    for did, dd in sorted(by.items()):
        for key, x in (dd.get("pairs") or {}).items():
            if set(key.split(" | ")) == want and x and x.get("holm_p") is not None:
                parts.append(f"{'separates' if x.get('separates') else 'does not separate'} on {did} "
                             f"(Holm p {x['holm_p']:.3f})")
    return (" On wrong action the frozen rule " + "; ".join(parts) + ".") if parts else ""


def _findings(deciders: dict[str, dict], verdict: dict | None) -> list[dict]:
    """Findings generated from the cells: dominance, the trade-offs behind the separating pairs, and the empty
    reference. Each finding is a sentence plus the point estimates it rests on, per decider."""
    dids = sorted(deciders)
    if not dids:
        return []
    cells: dict[tuple, dict[str, dict]] = {}
    for did in dids:
        for key, row in deciders[did]["rows"].items():
            cells.setdefault(key, {})[did] = _measures(row["cell"])
    labels = {key: row["src"]["label"] for did in dids for key, row in deciders[did]["rows"].items()}
    prods = sorted(k for k, by in cells.items() if k[0] not in BASELINES and len(by) == len(dids)
                   and labels.get(k) != "exploratory"
                   and all(None not in m.values() for m in by.values()))
    names = _names(prods)
    on = _on(dids)
    out: list[dict] = []

    def evidence(*keys: tuple) -> list[str]:
        return [f"{did}: " + "; ".join(_figures(names.get(k) or DISPLAY.get(k[0], str(k[0])), cells[k][did])
                                       for k in keys) + "." for did in dids]

    dominated: set[tuple] = set()
    for a in prods:
        for b in prods:
            if a == b:
                continue
            if all(cells[a][d]["ex"] < cells[b][d]["ex"] and cells[a][d]["ha"] < cells[b][d]["ha"]
                   and cells[a][d]["right"] > cells[b][d]["right"] for d in dids):
                dominated.add((a, b))
                out.append({"kind": "dominance",
                            "text": f"{names[a]} is below {names[b]} on wrong action and withheld action. It is "
                                    f"above {names[b]} on right action. This holds on {on}, on point estimates."
                                    + _rule_on_pair(verdict, a, b, names),
                            "evidence": evidence(a, b)})

    by_name = {cell_name(*k): k for k in prods}
    for pair, direction in (verdict or {}).get("pairs") or []:
        x, _, y = pair.partition(" | ")
        lo, hi = (x, y) if direction == "a_lower" else (y, x)
        a, b = by_name.get(lo), by_name.get(hi)
        if a is None or b is None or (a, b) in dominated:
            continue

        def phrase(measure: str, more: str, less: str) -> tuple[str, bool]:
            up = [d for d in dids if cells[a][d][measure] > cells[b][d][measure]]
            down = [d for d in dids if cells[a][d][measure] < cells[b][d][measure]]
            if len(up) == len(dids):
                return more, measure == "ha"
            if len(down) == len(dids):
                return less, measure == "right"
            parts = [f"{more} on {', '.join(up)}" if up else None, f"{less} on {', '.join(down)}" if down else None]
            same = [d for d in dids if d not in up and d not in down]
            parts.append(f"level on {', '.join(same)}" if same else None)
            return " and ".join(p for p in parts if p), bool(up if measure == "ha" else down)

        w, w_bad = phrase("ha", "withholds more", "withholds less")
        r, r_bad = phrase("right", "is right more often", "is right less often")
        link = "but" if (w_bad or r_bad) else "while it"
        out.append({"kind": "trade-off",
                    "text": f"{names[a]} has lower wrong action than {names[b]} on {on}, {link} {w} and {r}.",
                    "evidence": evidence(a, b)})

    empty = [k for k in cells if k[0] == "empty"]
    for k in sorted(empty):
        lab = " It is an exploratory row." if labels.get(k) == "exploratory" else ""
        out.append({"kind": "empty",
                    "text": "The empty memory returns no record. Its row is the reference for pure withholding." + lab,
                    "evidence": [f"{did}: " + _figures("Empty", cells[k][did]) + "." for did in dids if did in cells[k]]})
    return out


def _findings_html(deciders: dict[str, dict], verdict: dict | None) -> str:
    items = _findings(deciders, verdict)
    if not items:
        return ""
    lis = "".join(f'<li data-kind="{E(f["kind"])}"><p>{E(f["text"])}</p>'
                  + "".join(f'<p class="mono">{E(x)}</p>' for x in f["evidence"]) + "</li>" for f in items)
    return ('<div class="findings" id="shows" data-protocol="v1" aria-labelledby="shows-h"><h3 id="shows-h">What the table shows</h3>'
            '<p>Point estimates from each decider\'s summary. Excess wrong action and withheld action are above '
            'the decider\'s floor.</p>'
            f'<ul>{lis}</ul></div>')


# ---------------------------------------------------------------- hero and stat strip

def _hero(vals: dict, *, has_v2_chat: bool = False, root: Path | None = None) -> str:
    decs = vals.get("deciders") or []
    meta = [
        (f"{len(decs)} deciders" if decs else None, " · ".join(map(str, decs))),
        (f'{vals["n_table_cases"]} cases' if vals.get("n_table_cases") is not None else None,
         "synthetic table" + (f' · seed {vals["table_seed"]}' if vals.get("table_seed") is not None else "")),
        (f'{vals["ci_level"] * 100:g}% intervals' if vals.get("ci_level") is not None else None,
         f'paired bootstrap, {vals["boot_reps"]} resamples' if vals.get("boot_reps") is not None else "paired bootstrap"),
    ]
    dl = "".join(f"<div><dt>{E(k)}</dt><dd>{E(v)}</dd></div>" for v, k in meta if v)
    finding = (
        'Plain keyword search (BM25) acted right 95 to 99 percent across 5 deciders and 300 chat cases. Mem0 acted right 85-87%, LangMem 73-83%, Graphiti about 40%; Graphiti requested more information in about 54% of cases.'
        if has_v2_chat
        else "Wrong action, withheld action, and right action are measured side by side above each decider's full-history noise floor."
    )
    table_href = "chat.html#chat-board" if has_v2_chat else "#board"
    return ('<section class="hero"><div>'
            f'<h1>{E(HOOK[0])} <em>{E(HOOK[1])}</em></h1>'
            f'<p class="hero-lead">{E(SUBLINE)}</p>'
            f'<p class="hero-finding">{E(finding)}</p>'
            f'<div class="hero-cta"><a class="btn solid" href="{table_href}">See the table</a>'
            '<a class="btn" href="submit.html">Submit your memory</a></div></div>'
            f'<div class="hero-right">' + (f'<dl class="hero-meta" data-protocol="v1">{dl}</dl>' if dl else "")
            + '<div class="cli-box"><p class="cli-top"><span>Run it on your machine</span><span>20 cases · no key</span></p>'
            + _terms_gate_box(root, "terms-hero", "Terms notice (tick before copy)")
            + f'{_job(JOB_CMD, gate_id="terms-hero")}<p class="cli-note">{E(JOB_NOTE)}</p></div></div></section>')


def _hero_v3(bundle: dict, proto_v3: dict | None, *, root: Path | None = None) -> str:
    v3_vals = _proto_values(proto_v3 or {})
    meta_b = bundle.get("meta") or {}
    decs = meta_b.get("deciders") or list(_STUDY3_DECIDER_LABELS.keys())
    seed = v3_vals.get("table_seed", 1296280266)
    n_cases = int(meta_b.get("n_cases") or v3_vals.get("n_table_cases") or 300)
    boot_reps = v3_vals.get("boot_reps", 10000)
    osf_raw = str(meta_b.get("osf_id") or "sxum5")
    osf_short = osf_raw.rsplit("/", 1)[-1]
    meta = [
        (f"{len(decs)} deciders", " · ".join(decs)),
        (f"{n_cases} cases", f"Study 3 synthetic chat · seed {seed} · OSF {osf_short}"),
        ("95% intervals", f"paired bootstrap, {boot_reps} resamples"),
    ]
    dl = "".join(f"<div><dt>{E(k)}</dt><dd>{E(v)}</dd></div>" for v, k in meta)
    hb = meta_b.get("honesty_banner") or {}
    finding = _s3_clean(
        hb.get("summary")
        or "In preregistered Study 3 (300 cases, 5 deciders and two fresh memory builds from empty stores and caches), P1 and P2 failed while 5 of 7 predictions held across both builds."
    ) + f" Verbatim baselines (BM25, Hybrid and Dense) achieved higher right action than every memory product, while products had nearly equal wrong-action rates ({_s3_consts(bundle)['wrong_range']})."
    return (
        '<section class="hero"><div>'
        f'<h1>{E(HOOK[0])} <em>{E(HOOK[1])}</em></h1>'
        f'<p class="hero-lead">{E(SUBLINE)}</p>'
        f'<p class="hero-finding">{E(finding)}</p>'
        '<div class="hero-cta"><a class="btn solid" href="study3.html#board">Explore Study 3 Board</a>'
        '<a class="btn" href="chat.html#chat-board">Protocol v2 (Archived Study 2)</a>'
        '<a class="btn" href="submit.html">Submit your memory</a></div></div>'
        f'<div class="hero-right"><dl class="hero-meta" data-protocol="v3">{dl}</dl>'
        '<div class="cli-box"><p class="cli-top"><span>Run it on your machine</span><span>20 cases · no key</span></p>'
        + _terms_gate_box(root, "terms-hero", "Terms notice (tick before copy)")
        + f'{_job(JOB_CMD, gate_id="terms-hero")}<p class="cli-note">{E(JOB_NOTE)}</p></div></div></section>'
    )


def _v3_kpis(bundle: dict, proto_v3: dict | None) -> str:
    c = _s3_consts(bundle)
    sha8 = str((proto_v3 or {}).get("protocol_sha256") or (bundle.get("meta") or {}).get("protocol_sha256") or "")[:8]
    fail_ids = {f["id"] for f in c["failures"]}
    ok_prod = [label for sid, label in (("langmem", "LangMem"), ("mem0", "Mem0"), ("graphiti", "Graphiti")) if sid not in fail_ids]
    fail_v = " · ".join(f'{f["label"]} {f["b1"]} of {c["n_cases"]} B1, {f["b2"]} of {c["n_cases"]} B2' for f in c["failures"]) or "None"
    fail_both = " ".join(f'{f["label"]}: {f["both"]} in both builds.' for f in c["failures"] if f["both"] is not None)
    items = [
        (
            "Preregistered Study 3",
            f'<span class="v teal">{E(c["held_n"])} of {E(c["total_n"])} predictions held</span>'
            f'<small>{E(_s3_join(c["failed_ids"]))} failed. {E(_s3_join(c["held_ids"]))} held on Build 1 and Build 2.</small>',
        ),
        (
            "Every-decider rule",
            f'<span class="v stop">{E(c["pairs"])} product pairs separated</span>'
            f'<small>{E(RULE_TEXT[0].upper() + RULE_TEXT[1:])}. Complete-case wrong action {E(c["wrong_range"])} across products.</small>',
        ),
        (
            "Study 3 grid &amp; budget",
            f'<span class="v">{E(c["n_cases"])} cases · {E(c["budget"])} tokens</span>'
            f'<small>{E(c["n_deciders"])} deciders · {E(c["repeats"])} repeats · two fresh builds · ${E(c["spend"])} ledger ({E(sha8)})</small>',
        ),
        (
            "Failed ingests",
            f'<span class="v">{E(fail_v)}</span>'
            f'<small>{E(fail_both)} {E(_s3_join(ok_prod))} failed none. Line: {E(c["fail_thr"])}% of {E(c["n_cases"])} cases.</small>',
        ),
    ]
    body = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in items)
    return f'<dl class="kpis" data-n="{len(items)}" data-protocol="v3">{body}</dl>'


def _v3_summary_board(bundle: dict) -> str:
    raw_sys = {s.get("id"): s for s in (bundle.get("systems") or []) if isinstance(s, dict)}
    n_cases = _s3_consts(bundle)["n_cases"]
    rows_html = []
    last_grp = ""
    for sid, label, grp, glabel in _STUDY3_SYSTEMS:
        if glabel != last_grp:
            last_grp = glabel
            rows_html.append(f'<tr class="grp-row"><td colspan="7">{E(glabel)}</td></tr>')
        src = raw_sys.get(sid) or {}
        r = ((src.get("build1") or {}).get("complete")) or {}
        w, h, rt = float(r.get("wrong", 0) or 0), float(r.get("withheld", 0) or 0), float(r.get("right", 0) or 0)
        tot = (w + h + rt) or 1.0
        wp, hp = round(w / tot * 100), round(h / tot * 100)
        rp = max(0, 100 - wp - hp)
        ing = src.get("ingest_failures") or {}
        f1 = int(ing.get("build1_failed", 0) or 0)
        pct1 = ing.get("build1_pct")
        ing_txt = f"{f1} of {n_cases}" + (f" ({float(pct1):.1f}%)" if f1 and pct1 is not None else "")
        sp = (src.get("spend") or {}).get("build1_total_usd")
        sp_txt = "n/a" if sp is None else f"${float(sp):.2f}"
        btitle = f"{label}: Wrong {w:.3f}, Withheld {h:.3f}, Right {rt:.3f}"
        bar_svg = (
            f'<svg class="bar-svg" viewBox="0 0 100 12" width="96" height="12" role="img" aria-label="{E(btitle)}">'
            f'<title>{E(btitle)}</title>'
            f'<rect x="0" y="0" width="{wp}" height="12" fill="var(--rust)"/>'
            f'<rect x="{wp}" y="0" width="{hp}" height="12" fill="var(--amber)"/>'
            f'<rect x="{wp + hp}" y="0" width="{rp}" height="12" fill="var(--teal)"/></svg>'
        )
        rows_html.append(
            f'<tr class="row">'
            f'<th scope="row">{E(label)}</th>'
            f'<td>{bar_svg}</td>'
            f'<td class="r num">{w:.3f}</td>'
            f'<td class="r num">{h:.3f}</td>'
            f'<td class="r num">{rt:.3f}</td>'
            f'<td class="r">{E(ing_txt)}</td>'
            f'<td class="r">{E(sp_txt)}</td>'
            '</tr>'
        )
    return (
        '<section class="sec" id="board" aria-labelledby="board-h" data-protocol="v3">'
        '<div class="sec-head"><h2 id="board-h">Study 3 summary (Build 1 complete cases)</h2>'
        '<span class="sub">Fixed order, not a ranking. Open the <a href="study3.html#board">Study 3 results</a> for Build 2, Delta, each decider, where records are lost and the number check.</span></div>'
        '<div class="v2-tbl-wrap"><table class="v2-tbl" data-protocol="v3"><thead><tr class="tbl-cols">'
        '<th scope="col">System</th><th scope="col">W / H / R</th>'
        '<th scope="col" class="r">Wrong action</th><th scope="col" class="r">Withheld action</th><th scope="col" class="r">Right action</th>'
        '<th scope="col" class="r">Failed ingest</th><th scope="col" class="r">Build 1 spend</th>'
        f'</tr></thead><tbody>{"".join(rows_html)}</tbody></table></div>'
        '<p class="v2-meta">All three memory products were rebuilt from scratch on Build 2. '
        '<a class="more" href="study3.html#board">Open the Study 3 results</a> · '
        '<a class="more" href="study3.html#provenance">Where each system loses the record</a> · '
        '<a class="more" href="chat.html#chat-board">Protocol v2 (Archived Study 2)</a></p>'
        '</section>'
    )


def _hero_v2(loaded: dict, proto_v2: dict | None, *, root: Path | None = None) -> str:
    v2_vals = _proto_values(proto_v2 or {})
    decs = sorted((loaded.get("deciders") or {}).keys())
    seed = v2_vals.get("table_seed", 2026112302)
    n_cases = v2_vals.get("n_table_cases", 300)
    boot_reps = v2_vals.get("boot_reps", 1000)
    meta = [
        (f"{len(decs)} deciders", " · ".join(decs)),
        (f"{n_cases} cases", f"synthetic chat · seed {seed}"),
        ("95% intervals", f"paired bootstrap, {boot_reps} resamples"),
    ]
    dl = "".join(f"<div><dt>{E(k)}</dt><dd>{E(v)}</dd></div>" for v, k in meta)
    finding = (
        'In preregistered Study 3 (Protocol v3, two fresh builds across 5 deciders and 300 cases), 5 of 7 predictions held while P1 and P2 failed. Verbatim retrieval (BM25, Hybrid and Dense) outperformed all three memory products on right action, while products had nearly equal wrong-action rates (0.068 to 0.073).'
    )
    return (
        '<section class="hero"><div>'
        f'<h1>{E(HOOK[0])} <em>{E(HOOK[1])}</em></h1>'
        f'<p class="hero-lead">{E(SUBLINE)}</p>'
        f'<p class="hero-finding">{E(finding)}</p>'
        '<div class="hero-cta"><a class="btn solid" href="study3.html">Explore Study 3 (Protocol v3)</a>'
        '<a class="btn" href="chat.html#chat-board">See the table</a>'
        '<a class="btn" href="submit.html">Submit your memory</a></div></div>'
        f'<div class="hero-right"><dl class="hero-meta" data-protocol="v2">{dl}</dl>'
        '<div class="cli-box"><p class="cli-top"><span>Run it on your machine</span><span>20 cases · no key</span></p>'
        + _terms_gate_box(root, "terms-hero", "Terms notice (tick before copy)")
        + f'{_job(JOB_CMD, gate_id="terms-hero")}<p class="cli-note">{E(JOB_NOTE)}</p></div></div></section>'
    )


def _coming_next_section() -> str:
    """Brief scope preview for the next held track (zero dates, zero numbers)."""
    return (
        '<section class="sec" id="coming-next" aria-labelledby="coming-h">'
        '<div class="coming-next">'
        '<div><span class="lab x">in preparation</span>'
        '<h2 id="coming-h">Coding agents (Mode A), in preparation</h2>'
        '<p>Same five-choice blind-adapter evaluation across multi-file repository tasks and bounded tool sweeps, '
        'partitioned strictly from multi-session chat runs.</p></div>'
        '<a class="more" href="coding.html">View Coding design</a>'
        '</div></section>'
    )


def _explainer_section(media: set[str], *, protocol: str = "v2") -> str:
    """The 40-second walkthrough with voiceover: poster, video, captions track and full transcript."""
    has_video = "explainer.mp4" in media
    poster = "media/explainer-poster.jpg" if "explainer-poster.jpg" in media else "media/explainer-poster.svg"
    src_html = '<source src="media/explainer.mp4" type="video/mp4">' if has_video else ""
    clip_note = "Voiceover, captions and transcript." if has_video else "Captions and transcript."
    alt_txt = (
        "Bar chart from the walkthrough: right, wrong and withheld actions for BM25, Graphiti, LangMem and Mem0."
        if protocol == "v3"
        else "Bar chart from the walkthrough: right, wrong and held-back actions for BM25, Mem0, LangMem and Graphiti."
    )
    return (
        f'<section class="sec" id="explainer" aria-labelledby="exp-h" data-protocol="{E(protocol)}">'
        '<div class="sec-head"><h2 id="exp-h">How Hercyna works in 40 seconds</h2>'
        f'<span class="sub">{E(clip_note)}</span></div>'
        '<div class="explainer-box">'
        f'<video class="explainer-media" controls playsinline preload="none" poster="{poster}" '
        'width="1280" height="720" aria-label="40-second walkthrough of how Hercyna scores agent memory">'
        f'{src_html}<track kind="captions" src="media/explainer.vtt" srclang="en" label="English">'
        f'<img src="{poster}" alt="{E(alt_txt)}" width="1280" height="720">'
        '</video>'
        '<details class="explainer-transcript"><summary>Read the transcript</summary>'
        '<ol class="terms-list">'
        '<li><strong>00:00 to 00:06:</strong> Coding agents, chat assistants, and production agents all lean on memory.</li>'
        '<li><strong>00:06 to 00:12:</strong> When memory drops a rule, the agent acts wrong or holds back.</li>'
        '<li><strong>00:12 to 00:21:</strong> Hercyna tests memory products on the action the agent takes, not on recall.</li>'
        '<li><strong>00:21 to 00:28:</strong> Wrong, withheld and right, side by side.</li>'
        '<li><strong>00:28 to 00:35:</strong> Then it shows the cause: never stored, or both rules returned.</li>'
        '<li><strong>00:35 to 00:40:</strong> Open. Rerunnable. Free to try.</li>'
        '</ol></details></div></section>'
    )

def _v2_kpis(loaded: dict) -> str:
    decs = loaded.get("deciders") or {}
    sep = loaded.get("separation") or {}
    pairs = sep.get("separating_pairs") or []
    if sep.get("leaderboard") and pairs:
        pair_txt = "; ".join(_pair_words(str(p["pair"]), str(p["direction"])) for p in pairs)
        status = (
            f'<span class="v teal">Rule met: {len(pairs)} pair{"s" if len(pairs) != 1 else ""} separate</span>'
            f'<small>{E(pair_txt)} (exploratory)</small>'
        )
    else:
        status = '<span class="v stop">No rank shown</span><small>No product pair separates across all gate-passers.</small>'

    fl_wr = []
    gated_counts = []
    for slot in decs.values():
        w = (((slot.get("floor") or {}).get("wrong_commit") or {}).get("value"))
        if isinstance(w, (int, float)):
            fl_wr.append(100.0 * float(w))
        if isinstance(slot.get("n_gated"), int):
            gated_counts.append(slot["n_gated"])
    fl_range = f"{min(fl_wr):.1f}% to {max(fl_wr):.1f}%" if fl_wr else "n/a"
    g_range = f"{min(gated_counts)} to {max(gated_counts)} gated" if gated_counts else "gated"

    items = [
        ("Frozen v2 rule", status),
        (
            f"{len(decs)} gate-passing deciders",
            f'<span class="v teal">{E(fl_range)}</span>'
            f'<small>full-history floor wrong action ({E(g_range)} of 300)</small>',
        ),
        (
            "Chat Track &amp; budget",
            '<span class="v">300 cases · 1,000 tokens</span>'
            '<small>synthetic chat_agent · 3 repeats · blind adapters</small>',
        ),
        (
            "Ingest errors left out",
            '<span class="v">Mem0 2 · Graphiti 13</span>'
            '<small>excluded from decision rates; 5.0% hard cap</small>',
        ),
    ]
    body = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in items)
    return f'<dl class="kpis" data-n="{len(items)}" data-protocol="v2">{body}</dl>'


def _pairs_line(verdict: dict) -> str:
    """The separating pairs as one line: "Graphiti and Mem0 below LangMem on wrong action"."""
    below: dict[str, list[str]] = {}
    for pair, direction in verdict.get("pairs") or []:
        a, _, b = pair.partition(" | ")
        lo, hi = (a, b) if direction == "a_lower" else (b, a)
        below.setdefault(hi, []).append(lo)

    def nm(c: str) -> str:
        s = c.split("/")[0]
        return DISPLAY.get(s, s)
    parts = []
    for hi in sorted(below, key=nm):
        los = sorted({nm(x) for x in below[hi]})
        who = los[0] if len(los) == 1 else ", ".join(los[:-1]) + " and " + los[-1]
        parts.append(f"{who} below {nm(hi)}")
    return "; ".join(parts) + " on wrong action" if parts else "Two deciders agree on at least one pair."


def _kpis(deciders: dict[str, dict], verdict: dict | None, vals: dict) -> str:
    ranked = bool(verdict and verdict["leaderboard"])
    key = _verdict_key(verdict)
    if ranked:
        status = ('<span class="v teal">Rule met: ' + str(len(verdict["pairs"])) + ' pairs separate</span>'
                  f'<small>{E(_pairs_line(verdict))}</small>')
    else:
        status = ('<span class="v stop">No rank shown</span>'
                  f'<small>{E(REASONS.get(key, key).capitalize() + ".")}</small>')
    items = [("Frozen rule result", status)]
    for did, slot in sorted(deciders.items()):
        fl = slot["floor"] or {}
        items.append((f"Floor · {did}", f'<span class="v teal">{E(_pct_t(fl.get("wrong_commit")))}</span>'
                      f'<small>wrong action on the full history; withheld {E(_pct_t(fl.get("abstention")))}</small>'))
    budgets = vals.get("budgets")
    if budgets:
        b = ", ".join(f"{x:,}" for x in budgets)
        rep = vals.get("repeats")
        items.append(("Memory budget", f'<span class="v">{E(b)} tokens</span><small>'
                      + (f"{E(str(rep))} repeats per case; " if rep is not None else "")
                      + "blind adapters</small>"))
    body = "".join(f"<div><dt>{E(k)}</dt><dd>{v}</dd></div>" for k, v in items)
    return f'<dl class="kpis" data-n="{len(items)}" data-protocol="v1">{body}</dl>'


# ---------------------------------------------------------------- how it works, case anatomy, method

MEDIA = (("how-light.mp4", "how-light.jpg", "light"), ("how-dark.mp4", "how-dark.jpg", "dark"))


def _how_v2(loaded: dict, proto_v2: dict | None, media: set[str], *, protocol: str = "v2") -> str:
    """Five-stage How it works studio populated strictly from v2/v3 chat deciders (no v1 grok-4-20-r)."""
    deciders = loaded.get("deciders") or {}
    names = sorted(deciders)
    btxt = "1,000 bench tokens"
    n_dec = len(names)
    dec_lines = [(f"{n_dec} deciders", "each passes the gate"), ("same view for all", "3 repeats each")]
    stages = "".join(
        f'<div class="stage{" on" if k == 0 else ""}" data-s="{k}" data-cap="{E(text.format(budget=btxt))}">'
        f'<h3><span>{k + 1:02d}</span>{E(name.upper())}</h3><p>{E(text.format(budget=btxt))}</p></div>'
        for k, (name, text) in enumerate(STEPS_V2))
    reel_ok = all(v in media and p in media for v, p, _ in MEDIA)
    tabs = ('<div class="studio-bar js-only"><div class="studio-tabs" role="tablist" aria-label="How it works view">'
            '<button class="btn" type="button" role="tab" aria-selected="true" aria-controls="st-step">Stage stepper</button>'
            + ('<button class="btn" type="button" role="tab" aria-selected="false" aria-controls="st-reel">Motion reel</button>'
               if reel_ok else "")
            + '</div><div class="studio-ctl"><button class="btn" type="button" id="st-play">Pause</button>'
            '<button class="btn" type="button" id="st-next">Next stage</button></div></div>')
    step = (f'<div class="studio-stage" id="st-step" role="tabpanel"><div class="flow-wrap">'
            f'{figures.flow_svg(dec_lines, "1,000", history_lines=["55 to 190 turns", "a rule oracle knows", "the right action"], title=f"The five stages: history, memory, view, {n_dec} deciders, action.")}</div></div>')
    reel = ""
    if reel_ok:
        vids = "".join(f'<video class="v-{t}" controls muted playsinline preload="none" poster="media/{p}" '
                       f'aria-label="Motion reel of the five stages, {t} artwork"><source src="media/{v}" type="video/mp4">'
                       f'</video><img class="i-{t}" src="media/{p}" alt="Still of the five stages: records narrow '
                       f'through the memory view to five deciders." loading="lazy" decoding="async" width="1376" height="768">'
                       for v, p, t in MEDIA)
        reel = (f'<div class="studio-stage reel" id="st-reel" role="tabpanel" hidden>{vids}'
                + _reel_note() + '</div>')
    return ('<section class="sec" id="how" aria-labelledby="how-h"><div class="sec-head"><h2 id="how-h">How it works</h2>'
            '<span class="sub">One multi-session chat case moves through five stages. The stepper advances one stage at a time.</span></div>'
            f'<div class="studio" id="studio" data-protocol="{E(protocol)}">{tabs}{step}{reel}'
            f'<div class="stage-strip" role="group" aria-label="Five evaluation stages">{stages}</div></div></section>')


def _how(deciders: dict[str, dict], vals: dict, media: set[str]) -> str:
    budgets = vals.get("budgets") or []
    budget = budgets[0] if len(budgets) == 1 else None
    btxt = f"{budget:,} bench tokens" if budget is not None else "the frozen budget"
    names = list(vals.get("deciders") or sorted(deciders))
    dec_lines = []
    for did in names[:2]:
        fl = ((deciders.get(did) or {}).get("floor") or {}).get("wrong_commit")
        dec_lines.append((did, f"floor {_rate(fl)['t']} wrong" if _rate(fl) else "passes the gate first"))
    stages = "".join(
        f'<div class="stage{" on" if k == 0 else ""}" data-s="{k}" data-cap="{E(text.format(budget=btxt))}">'
        f'<h3><span>{k + 1:02d}</span>{E(name.upper())}</h3><p>{E(text.format(budget=btxt))}</p></div>'
        for k, (name, text) in enumerate(STEPS))
    reel_ok = all(v in media and p in media for v, p, _ in MEDIA)
    tabs = ('<div class="studio-bar js-only"><div class="studio-tabs" role="tablist" aria-label="How it works view">'
            '<button class="btn" type="button" role="tab" aria-selected="true" aria-controls="st-step">Stage stepper</button>'
            + ('<button class="btn" type="button" role="tab" aria-selected="false" aria-controls="st-reel">Motion reel</button>'
               if reel_ok else "")
            + '</div><div class="studio-ctl"><button class="btn" type="button" id="st-play">Pause</button>'
            '<button class="btn" type="button" id="st-next">Next stage</button></div></div>')
    step = (f'<div class="studio-stage" id="st-step" role="tabpanel"><div class="flow-wrap">'
            f'{figures.flow_svg(dec_lines, f"{budget:,}" if budget is not None else None)}</div>'
            '</div>')
    reel = ""
    if reel_ok:
        vids = "".join(f'<video class="v-{t}" controls muted playsinline preload="none" poster="media/{p}" '
                       f'aria-label="Motion reel of the five stages, {t} artwork"><source src="media/{v}" type="video/mp4">'
                       f'</video><img class="i-{t}" src="media/{p}" alt="Still of the five stages: records narrow '
                       f'through the memory view to five deciders." loading="lazy" decoding="async" width="1376" height="768">'
                       for v, p, t in MEDIA)
        reel = (f'<div class="studio-stage reel" id="st-reel" role="tabpanel" hidden>{vids}'
                + _reel_note() + '</div>')
    return ('<section class="sec" id="how" aria-labelledby="how-h"><div class="sec-head"><h2 id="how-h">How it works</h2>'
            '<span class="sub">One case moves through five stages. The stepper advances one stage at a time.</span></div>'
            f'<div class="studio" id="studio" data-protocol="v1">{tabs}{step}{reel}<div class="stage-strip" role="group" aria-label="Five evaluation stages">{stages}</div></div></section>')


def _dev_case() -> tuple[Any, str, int] | None:
    """The first M3 case of the 300 public development cases (never a table case), its oracle action on the
    history without the decisive records, and the count of development cases."""
    try:
        from ..cases.generator import oracle
        from ..cases.sample import dev_cases
    except ImportError:
        return None
    cases = dev_cases()
    case = next((c for c in cases if c.mechanism == "M3"), cases[0] if cases else None)
    if case is None:
        return None
    reduced = oracle([e for e in case.events if e.id not in set(case.d_star)], case.query_period)
    return case, reduced, len(cases)


def _anatomy() -> str:
    got = _dev_case()
    if not got:
        return ""
    case, reduced, n = got
    return ('<section class="sec" id="anatomy" aria-labelledby="ana-h"><div class="sec-head"><h2 id="ana-h">Case anatomy</h2>'
            f'<span class="sub">Synthetic development case {E(case.case_id)}. One record decides it.</span></div>'
            f'{figures.anatomy_html(case, reduced, n)}</section>')


def _frozen_items(proto: dict, *, decider_ids: list[str] | None = None) -> list[tuple[str, Any]]:
    """The frozen protocol values as printed pairs. Every value is read from the active protocol JSON."""
    vals = _proto_values(proto)
    sep = vals.get("separation") or {}
    gate = vals.get("validity_gate") or {}

    def pct(x: Any) -> str:
        return f"{x * 100:g} percent"

    def has(*xs: Any) -> bool:
        return all(x is not None for x in xs)

    sha = proto.get("protocol_sha256")
    ver = str(proto.get("version") or "v1")
    dec_list = decider_ids if decider_ids is not None else vals.get("deciders")
    items = [
        ("Deciders", ", ".join(map(str, dec_list)) if dec_list else None),
        ("Budget", ", ".join(f"{b} tokens" for b in vals["budgets"]) if vals.get("budgets") else None),
        ("Repeats", vals.get("repeats")),
        ("Table cases", vals.get("n_table_cases")),
        ("Bootstrap", f'{vals["boot_reps"]} resamples, seed {vals["boot_seed"]}'
         if has(vals.get("boot_reps"), vals.get("boot_seed")) else None),
        ("Interval", pct(vals["ci_level"]) if vals.get("ci_level") is not None else None),
        ("Validity gate", f'{pct(gate["overall"])} overall, {pct(gate["per_mechanism"])} per pattern'
         if has(gate.get("overall"), gate.get("per_mechanism")) else None),
        ("Separation", (f'{sep["test"]}, alpha {sep["alpha"]}' if has(sep.get("test"), sep.get("alpha")) else None)),
        ("Systems", ", ".join(map(str, vals["systems"])) if vals.get("systems") else None),
        ("Table seed", vals.get("table_seed")),
        ("Protocol", f'{ver} {sha[:8]}' if sha else None),
    ]
    return [(k, v) for k, v in items if v is not None]


def _frozen_block(root: Path, *, use_v2: bool = False, use_v3: bool = False, decider_ids: list[str] | None = None) -> str:
    p3 = _json(root / "protocol" / "v3.json") if use_v3 else None
    p2 = _json(root / "protocol" / "v2.json")
    p1 = _json(root / "protocol" / "v1.json")
    proto = p3 or (p2 if use_v2 else None) or p1
    if not proto:
        return ""
    ver = str(proto.get("version") or ("v3" if p3 else ("v2" if use_v2 else "v1")))
    rows = "".join(
        f"<div><dt>{k}</dt><dd>{E(str(v))}</dd></div>"
        for k, v in _frozen_items(proto, decider_ids=decider_ids)
    )
    extra = ""
    if p3:
        arch = []
        for label, pdict in (("Protocol v2 (Archived Study 2)", p2), ("Protocol v1 (Archived Account Review)", p1)):
            if not pdict:
                continue
            sha = str(pdict.get("protocol_sha256") or "")[:8]
            seed = _proto_values(pdict).get("table_seed")
            arch.append(
                f'<div><dt>{E(label)}</dt><dd><code>protocol/{E(str(pdict.get("version") or "v1"))}.json</code> · hash <code>{E(sha)}</code>'
                + (f' · seed <code>{E(str(seed))}</code>' if seed is not None else "")
                + '</dd></div>'
            )
        if arch:
            extra = f'<h3>Archived protocol manifests</h3><dl class="elsewhere">{"".join(arch)}</dl>'
    return f'<h2>Frozen values ({E(ver)})</h2><dl class="params" data-protocol="{E(ver)}">{rows}</dl>{extra}'


def _method_submit(proto: dict, *, protocol: str = "v1", decider_ids: list[str] | None = None) -> str:
    rows = "".join(
        f"<div><dt>{k}</dt><dd>{E(str(v))}</dd></div>"
        for k, v in _frozen_items(proto, decider_ids=decider_ids)
        if k in ("Deciders", "Budget", "Repeats", "Bootstrap", "Separation", "Systems", "Protocol")
    )
    labels = ", ".join(k for k, _ in LABELS)
    synth_note = (
        "All Study 3 chat cases are synthetic." if protocol == "v3"
        else ("All v2 chat cases are synthetic." if protocol == "v2" else "All v1 cases are synthetic.")
    )
    return ('<section class="sec" id="protocol" aria-labelledby="proto-h"><div class="sec-head">'
            '<h2 id="proto-h">Method and submissions</h2><span class="sub">Every number on this page traces to a '
            'verified summary file and the frozen protocol.</span></div><div class="two-col">'
            '<div><h3>Frozen before the table run</h3><p>Metric definitions, deciders, adapter settings, the '
            f'separation rule and the table seed were hashed before any table run. {synth_note}</p>'
            + (f'<dl class="dl-tight" data-protocol="{E(protocol)}">{rows}</dl>' if rows else "")
            + '<p class="mt-14"><a class="more" href="method.html">Read the method</a></p></div>'
            '<div><h3>Submit your memory</h3><p>Write the four-method blind adapter (reset, ingest, retrieve, close), '
            'run the bench, verify the files and open a pull request. A vendor-tuned configuration is run by the maintainer and '
            'published as its own row, labelled exploratory.</p>' + "".join(_job(c) for c in SUBMIT_JOBS)
            + f'<p class="mono row-labels">Row labels: {E(labels)}.</p>'
            '<p><a class="more" href="submit.html">How to submit a run</a></p></div></div></section>')


# ---------------------------------------------------------------- pages

def _copy_block(root: Path, name: str) -> str:
    p = root / "site" / "copy" / name
    try:
        return mdlite.render(p.read_text(encoding="utf-8"))
    except OSError:
        return f'<div class="pending" role="note"><strong>copy pending</strong><code>site/copy/{E(name)}</code></div>'


BRAND_DIR = Path(__file__).resolve().parents[3] / "site" / "brand"
MEDIA_DIR = Path(__file__).resolve().parents[3] / "site" / "media"


def _brand_assets() -> tuple[str, str]:
    """(inline mark for the rail, favicon link). The mark and icon are hand-drawn SVGs in site/brand/
    (concepts 1 and 2, 2026-11-19); missing files give a text-only header."""
    import base64
    import re as _re

    mark, icon = BRAND_DIR / "hercyna-mark.svg", BRAND_DIR / "hercyna-icon.svg"
    m = ""
    if mark.exists():
        svg = _re.sub(r"<title[^>]*>.*?</title>", "", mark.read_text(encoding="utf-8"), flags=_re.S)
        svg = svg.replace(' role="img" aria-labelledby="t"', ' aria-hidden="true" focusable="false"')
        m = svg.replace("<svg ", '<svg class="mark" ', 1).strip()
    f = ""
    if icon.exists():
        f = ('<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,'
             + base64.b64encode(icon.read_bytes()).decode("ascii") + '">')
    return m, f


HATCH_DEFS = (
    '<svg class="vh" aria-hidden="true" focusable="false"><defs>'
    '<pattern id="hercyna-hatch" width="4" height="4" patternTransform="rotate(135)" patternUnits="userSpaceOnUse">'
    '<rect width="4" height="4" fill="var(--slate)"/>'
    '<line x1="0" y1="0" x2="0" y2="4" stroke="var(--slate-hatch)" stroke-width="1.5"/>'
    '</pattern></defs></svg>'
)


def _font_link(pfx: str = "") -> str:
    return (
        f'<link rel="preload" href="{pfx}fonts/newsreader-latin.woff2" as="font" type="font/woff2" crossorigin>'
        f'<link rel="preload" href="{pfx}fonts/ibm-plex-sans-regular-latin1.woff2" as="font" type="font/woff2" crossorigin>'
    )


def _updates_panel(newsletter_action: str | None) -> str:
    if newsletter_action:
        email_col = (
            '<div class="upd-col"><h3>Email updates</h3>'
            '<p>Double opt-in handled by the external list provider. No tracking cookies; zero emails stored on Hercyna.</p>'
            f'<form class="upd-form" action="{E(newsletter_action)}" method="post">'
            '<label class="vh" for="upd-email">Email address</label>'
            '<input id="upd-email" type="email" name="email" autocomplete="email" placeholder="you@example.org" required>'
            '<div class="hp-field" aria-hidden="true">'
            '<label for="upd-hp">Leave blank</label>'
            '<input id="upd-hp" class="hp-field" type="text" name="website" tabindex="-1" autocomplete="off">'
            '</div>'
            '<label class="consent-lbl">'
            '<input type="checkbox" name="consent" value="1" required>'
            '<span>Send me release updates (double opt-in). See <a href="privacy.html">Privacy</a>.</span>'
            '</label>'
            '<button class="btn solid" type="submit">Subscribe</button>'
            '<p class="upd-status" aria-live="polite"></p>'
            '</form></div>'
        )
    else:
        email_col = (
            '<div class="upd-col"><h3>Email updates</h3>'
            '<p><strong>Email coming soon.</strong> External double-opt-in signups open once the mailing endpoint is set; '
            'zero emails are stored on Hercyna (<a href="privacy.html">Privacy</a>).</p></div>'
        )
    feed_col = (
        '<div class="upd-col"><h3>Atom feed</h3>'
        '<p>Subscribe in any feed reader with zero accounts or scripts.</p>'
        '<p><a class="more" href="feed.xml">Subscribe via feed.xml</a> · '
        '<a href="changelog.html">Release notes</a></p></div>'
    )
    gh_col = (
        '<div class="upd-col"><h3>GitHub releases</h3>'
        '<p>Follow protocol updates, new table releases, and verified corrections on GitHub.</p>'
        '<p><a class="more" href="https://github.com/hercyna/hercyna/releases" rel="noopener">Watch releases</a></p></div>'
    )
    return (
        '<details class="updates-box" id="updates">'
        '<summary><span>Get updates: email, Atom feed, or GitHub releases</span>'
        '<span class="updates-sub">Cookie-free · no third-party scripts</span></summary>'
        f'<div class="updates-grid">{email_col}{feed_col}{gh_col}</div>'
        '</details>'
    )


def _page(
    title: str,
    current: str,
    main: str,
    proto: dict,
    built_at: str,
    *,
    proto_v2: dict | None = None,
    proto_v3: dict | None = None,
    proto_tag: str | None = None,
    show_seed: bool | None = None,
    chip_note: str | None = None,
    asset_refs: dict[str, str] | None = None,
    site_url: str = "https://hercyna.org",
    canonical_path: str | None = None,
    og_image: str = "og/default.png",
    description: str | None = None,
    newsletter_action: str | None = None,
    analytics_src: str | None = None,
    root: Path | None = None,
) -> str:
    doc_title = f"{BRAND} – {title}"
    sha = proto.get("protocol_sha256")
    ver = str(proto.get("version") or "v1")
    sha2 = (proto_v2 or {}).get("protocol_sha256")
    sha3 = (proto_v3 or {}).get("protocol_sha256")
    active_v3 = (proto_tag == "v3") and bool(proto_v3)
    active_v2 = (not active_v3) and ((proto_tag == "v2") if proto_tag is not None else bool(proto_v2))
    page_proto = "v3" if active_v3 else ("v2" if active_v2 else ver)
    top_sha = (sha3 if active_v3 else (sha2 if active_v2 else sha)) or sha
    active_proto_dict = proto_v3 if active_v3 else (proto_v2 if (active_v2 and proto_v2) else proto)
    seed = _proto_values(active_proto_dict).get("table_seed")
    if show_seed is None:
        show_seed = current in ("index.html", "v1.html", "chat.html")
    pre = "" if current == "index.html" else "index.html"
    links = ((f"{pre}#board", "Board", False),
             ("study3.html", "Study 3", current == "study3.html"),
             ("coding.html", "Coding", current == "coding.html"),
             ("chat.html", "Chat v2", current == "chat.html" or current.startswith("product-")),
             (f"{pre}#how", "How it works", False),
             (f"{pre}#anatomy", "Case anatomy", False),
             ("method.html", "Method", current == "method.html"),
             ("method.html#limits", "Limits", False),
             ("submit.html", "Submit", current == "submit.html"),
             ("corrections.html", "Corrections", current == "corrections.html"),
             ("why.html", "Why Hercyna", current == "why.html"),
             ("about.html", "About", current == "about.html"))
    # on the home page Board is marked from the top; the script then follows the section in view
    nav = "".join(f'<a href="{h}"' + (' aria-current="page"' if cur else "")
                  + (' class="on"' if current == "index.html" and h == "#board" else "") + f">{label}</a>"
                  for h, label, cur in links)
    mark, _ = _brand_assets()
    hash8 = f" · {E(top_sha[:8])}" if top_sha else ""
    synth_foot = (
        "All Study 3 chat cases are synthetic." if active_v3
        else ("All v2 chat cases are synthetic." if active_v2 else "All v1 cases are synthetic.")
    )
    rail = (f'<aside class="rail" aria-label="Site menu"><a class="rail-brand" href="index.html">{mark}<span><b>{BRAND}</b>'
            f'<small>Protocol {E(page_proto)}{hash8}</small></span></a><nav class="rail-nav" aria-label="Site">{nav}</nav>'
            f'<div class="rail-foot"><span>{synth_foot}</span>'
            f'<span>v3.0.0 · built {E(built_at[:10])}</span></div></aside>')
    chip_label = chip_note or f"Protocol {page_proto}{hash8}"
    ver_switch = (
        '<span class="ver-switch" role="navigation" aria-label="Protocol version switcher">'
        f'<a href="study3.html"{" aria-current=\"page\" class=\"active\"" if page_proto == "v3" else ""}>v3</a>'
        f'<a href="chat.html"{" aria-current=\"page\" class=\"active\"" if page_proto == "v2" else ""}>v2</a>'
        f'<a href="v1.html"{" aria-current=\"page\" class=\"active\"" if page_proto == "v1" else ""}>v1 archive</a>'
        '</span>'
    )
    ribbon = ('<header class="ribbon"><div class="ribbon-left">'
              f'<span class="chip"><i></i>{E(chip_label)}</span>'
              + ver_switch
              + '<span class="hash">frozen</span>'
              + (f'<span class="seed">table seed {E(str(seed))}</span>' if (show_seed and seed is not None) else "")
              + '</div><div class="ribbon-right">'
              + '<button class="btn js-only" type="button" data-open-updates>Get updates</button>'
              + _copy_btn(JOB_CMD, "Copy quickstart", "btn solid q-copy", gate_id="terms-hero" if current in ("index.html", "v1.html") else None)
              + f'<button class="btn js-only" type="button" id="theme" aria-pressed="false">{THEME_ICON}'
              '<span class="tl">Dark</span></button></div></header>')

    refs = asset_refs or {"head": "assets/head.js", "css": "assets/site.css", "app": "assets/app.js"}
    base = site_url.rstrip("/")
    canon_rel = (
        canonical_path if canonical_path is not None
        else ("" if current == "index.html" else CLEAN_CANONICAL.get(current, current))
    )
    canon_url = f"{base}/{canon_rel.lstrip('/')}" if canon_rel else f"{base}/"
    desc = description or (
        "Hercyna scores agent memory products by the decisions an agent makes from what they return. "
        "Experimental research benchmark provided as is."
    )
    og_abs = f"{base}/{og_image.lstrip('/')}"
    analytics_tag = f'<script defer src="{E(analytics_src)}"></script>' if analytics_src else ""
    head_tags = (
        f'<link rel="canonical" href="{E(canon_url)}">'
        '<meta name="theme-color" content="#0b666d">'
        '<link rel="icon" href="favicon.ico" sizes="any">'
        '<link rel="icon" type="image/svg+xml" href="favicon.svg">'
        '<link rel="icon" type="image/png" sizes="32x32" href="favicon-32x32.png">'
        '<link rel="apple-touch-icon" sizes="180x180" href="apple-touch-icon.png">'
        '<link rel="alternate" type="application/atom+xml" href="feed.xml" title="Hercyna Releases">'
        '<meta property="og:type" content="website">'
        '<meta property="og:site_name" content="Hercyna">'
        f'<meta property="og:title" content="{E(doc_title)}">'
        f'<meta property="og:description" content="{E(desc)}">'
        f'<meta property="og:url" content="{E(canon_url)}">'
        f'<meta property="og:image" content="{E(og_abs)}">'
        '<meta property="og:image:width" content="1200">'
        '<meta property="og:image:height" content="630">'
        '<meta name="twitter:card" content="summary_large_image">'
        f'<meta name="twitter:title" content="{E(doc_title)}">'
        f'<meta name="twitter:description" content="{E(desc)}">'
        f'<meta name="twitter:image" content="{E(og_abs)}">'
        f'<script src="{E(refs["head"])}"></script>'
        f'{_font_link()}'
        f'<link rel="stylesheet" href="{E(refs["css"])}">'
    )
    return ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{E(doc_title)}</title><meta name=\"color-scheme\" content=\"light dark\">"
            f'<meta name="description" content="{E(desc)}">'
            f"{head_tags}</head>"
            f'<body data-page-protocol="{E(page_proto)}">{HATCH_DEFS}'
            '<a class="skip" href="#main">Skip to content</a><div class="shell">' + rail
            + '<div class="main-col">' + ribbon + _disclaimer_bar(root)
            + f'<main id="main" class="wrap">{main}</main>'
            + '<div class="wrap">'
            + _updates_panel(newsletter_action)
            + _footer(proto, built_at, current, proto_v2=proto_v2, proto_v3=proto_v3, proto_tag=page_proto)
            + "</div></div></div>"
            f'<p class="vh" id="live" aria-live="polite"></p>'
            f'<script defer src="{E(refs["app"])}"></script>{analytics_tag}</body></html>\n')


def _compact_css(css: str) -> str:
    """Strip CSS block comments and blank-line indentation while preserving selectors verbatim."""
    import re as _re

    out = _re.sub(r"/\*.*?\*/", "", css, flags=_re.S)
    return "\n".join(line.strip() for line in out.splitlines() if line.strip())


def _compact_js(js: str) -> str:
    """Strip JS block comments and redundant indentation safely."""
    import re as _re

    out = _re.sub(r"/\*.*?\*/", "", js, flags=_re.S)
    return "\n".join(line.strip() for line in out.splitlines() if line.strip())


FOOT_LINKS = (("index.html#board", "Board", "index.html"), ("study3.html", "Study 3", "study3.html"),
              ("coding.html", "Coding", "coding.html"),
              ("chat.html", "Chat", "chat.html"), ("v1.html", "v1 archive", "v1.html"),
              ("method.html", "Method", "method.html"), ("method.html#limits", "Limits", ""),
              ("submit.html", "Submit", "submit.html"), ("corrections.html", "Corrections", "corrections.html"),
              ("changelog.html", "Changelog", "changelog.html"), ("terms.html", "Terms", "terms.html"),
              ("privacy.html", "Privacy", "privacy.html"), ("legal.html", "Legal", "legal.html"),
              ("why.html", "Why Hercyna", "why.html"), ("about.html", "About", "about.html"))


def _footer(
    proto: dict,
    built_at: str,
    current: str = "",
    *,
    proto_v2: dict | None = None,
    proto_v3: dict | None = None,
    proto_tag: str | None = None,
) -> str:
    sha = proto.get("protocol_sha256")
    ver = str(proto.get("version") or "v1")
    sha2 = (proto_v2 or {}).get("protocol_sha256")
    sha3 = (proto_v3 or {}).get("protocol_sha256")
    active_v3 = (proto_tag == "v3") and bool(proto_v3)
    active_v2 = (not active_v3) and ((proto_tag == "v2") if proto_tag is not None else bool(proto_v2))
    if active_v3:
        v3_part = f'<a href="packs/protocol-v3.json">protocol v3 {E(sha3[:8])}</a> · <a href="data/study3-bundle.json">Study 3 bundle</a>' if sha3 else '<a href="packs/protocol-v3.json">protocol v3</a>'
        v2_part = f' · <a href="packs/v2/protocol-v2.json">v2 pack</a>' if proto_v2 else ""
        proto_str = v3_part + v2_part
        synth_note = "All Study 3 chat cases are synthetic."
    elif active_v2 and proto_v2:
        proto_str = (
            f'<a href="packs/v2/protocol-v2.json">protocol v2 {E(sha2[:8])}</a>'
            if sha2 else "protocol v2"
        )
        synth_note = "All v2 chat cases are synthetic."
    else:
        proto_str = (
            f'<a href="packs/v1/protocol-v1.json">protocol {E(ver)} {E(sha[:8])}</a>'
            if sha else f"protocol {E(ver)}"
        )
        synth_note = "All v1 cases are synthetic."
    return (f'<footer class="foot"><span>Hercyna v3.0.0 · {synth_note}</span>'
            f'<span>{proto_str} · <a href="legal.html">Apache-2.0 / CC BY 4.0</a>'
            f' · <a href="method.html#citation">Cite</a> · <a href="mailto:contact@hercyna.org">contact@hercyna.org</a>'
            f' · built {E(built_at[:10])} · '
            '<button class="btn-mini js-only" type="button" data-open-updates>Get updates</button></span>'
            '<nav aria-label="Footer">'
            + "".join(f'<a href="{h}"' + (' aria-current="page"' if page and page == current else "") + f">{label}</a>"
                      for h, label, page in FOOT_LINKS)
            + '</nav></footer>')


def _doc(title: str, prose: str, aside: str) -> str:
    """Prose in a 70ch column; the printed block (frozen values or commands) in the right column."""
    return (f'<div class="doc"><h1>{E(title)}</h1><div class="doc-g"><div class="col">{prose}</div>'
            f'<aside class="aside">{aside}</aside></div></div>')


def _why_aside() -> str:
    mark, _ = _brand_assets()
    return '<div class="why-mark" aria-hidden="true">' + mark + '</div>'


def _why(root: Path) -> str:
    """The name: the myth of the twin springs and why it fits (site/copy/why.md, written in house)."""
    mark, _ = _brand_assets()
    return ('<section class="sec" id="why" aria-labelledby="why-h"><div class="sec-head"><h2 id="why-h">Why Hercyna</h2>'
            '</div><div class="why-g"><div class="why-mark" aria-hidden="true">' + mark + '</div><div class="col">'
            + _copy_block(root, COPY["why"])
            + '<p><a class="more" href="about.html">Who builds Hercyna</a></p></div></div></section>')


ABOUT_LINKS = (
    ("The Notebook", "https://notebook.beer", "notebook.beer"),
    ("World Model Atlas", "https://world-model.notebook.beer", "world-model.notebook.beer"),
    ("Think and Reason", "https://thinkandreason.org", "thinkandreason.org"),
    ("ORCID", "https://orcid.org/0009-0008-2191-6575", "0009-0008-2191-6575"),
    ("OpenReview", "https://openreview.net/profile?id=~FNU_Ratnavarma1", "~FNU_Ratnavarma1"),
    ("LinkedIn", "https://www.linkedin.com/in/ratnavarma", "in/ratnavarma"),
)


def _about_aside() -> str:
    img = ('<img class="portrait" src="media/portrait.jpg" width="320" height="320" alt="FNU Ratnavarma">'
           if (MEDIA_DIR / "portrait.jpg").is_file() else "")
    rows = "".join(f'<div><dt>{E(k)}</dt><dd><a href="{E(u)}" rel="noopener">{E(t)}</a></dd></div>'
                   for k, u, t in ABOUT_LINKS)
    return img + f'<h2>Elsewhere</h2><dl class="params elsewhere">{rows}</dl>'


def _reel_note() -> str:
    """The reel's caption comes with the media (site/media/reel-note.txt), so it ships only where the reel does."""
    p = MEDIA_DIR / "reel-note.txt"
    try:
        text = p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return f'<p class="reel-note">{E(text)}</p>' if text else ""


FONT_DIR = BRAND_DIR / "fonts"


def _fonts(out: Path) -> dict[str, int]:
    """Copy the site fonts and their licence files into <out>/fonts, so a page needs no font service."""
    if not FONT_DIR.is_dir():
        return {}
    dest = out / "fonts"
    sizes = {}
    for p in sorted(FONT_DIR.iterdir()):
        if p.is_file() and not p.name.startswith(".") and p.suffix in (".woff2", ".txt"):
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest / p.name)
            sizes[f"fonts/{p.name}"] = p.stat().st_size
    return sizes


def _media(out: Path) -> dict[str, int]:
    """Copy site/media into the output (the posters and reels, each carrying its copyright mark)."""
    if not MEDIA_DIR.is_dir():
        return {}
    dest = out / "media"
    sizes = {}
    for p in sorted(MEDIA_DIR.iterdir()):
        if p.is_file() and not p.name.startswith("."):
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest / p.name)
            sizes[f"media/{p.name}"] = p.stat().st_size
    return sizes


def _v2_track_page(
    title: str,
    subtitle: str,
    track_id: str,
    cards: list[tuple[str, str, list[str]]],
    instruments: list[tuple[str, str]],
) -> str:
    """Preview scaffold for Phase 2 tracks before frozen v2 table runs exist (zero fabricated numbers)."""
    card_html = "".join(
        '<article class="v2-card">'
        f'<h3>{E(head)}</h3><p>{E(desc)}</p>'
        + ("<ul>" + "".join(f"<li>{E(item)}</li>" for item in items) + "</ul>" if items else "")
        + "</article>"
        for head, desc, items in cards
    )
    inst_html = "".join(
        '<div class="v2-card">'
        f'<h3>{E(head)}</h3><p>{E(desc)}</p>'
        '<p class="mono row-labels"><span class="lab x">exploratory</span> Coding runs held; awaiting cap and '
        f'verified v2 table run files under <code>results/table/v2/{E(track_id)}/</code>.</p></div>'
        for head, desc in instruments
    )
    return (
        '<div class="doc">'
        f'<h1>{E(title)}</h1>'
        '<div class="pending" role="note"><strong>exploratory preview</strong>'
        '<span>' + "The coding agent track is in preparation. No coding results are published yet and the frozen v1 account-review tables are in the v1 archive.".replace('v1 archive', '<a href="v1.html">v1 archive</a>', 1) + '</span></div>'
        '<section class="sec" aria-labelledby="v2-modes-h"><div class="sec-head">'
        f'<h2 id="v2-modes-h">Evaluation design</h2><span class="sub">{E(subtitle)}</span></div>'
        f'<div class="v2-grid">{card_html}</div></section>'
        '<section class="sec" aria-labelledby="v2-inst-h"><div class="sec-head">'
        '<h2 id="v2-inst-h">Registered instruments</h2>'
        '<span class="sub">Fixed row order (products A to Z, then baselines). No single-score order without separation.</span></div>'
        f'<div class="v2-grid">{inst_html}</div></section>'
        '<p class="mt-14"><a class="more" href="index.html#board">Return to the Board</a> · <a class="more" href="study3.html">Study 3</a></p>'
        '</div>'
    )


def _coding_page() -> str:
    return _v2_track_page(
        "Coding Agent Track",
        "Blind-Adapter Mode and End-to-End Harness Mode stay strictly partitioned and never pool.",
        "coding_agent",
        [
            (
                "Blind-Adapter Mode (Mode A)",
                "Zero tool calls allowed. Measures pure memory retrieval and decision quality against the full-history floor.",
                [
                    "Budgets: 1,000 and 4,000 view tokens",
                    "Baselines: full floor, bm25, dense_raw, hybrid_bm25_dense, recent, empty",
                    "Validity gate required for every decider and shared memory-side extractor",
                ],
            ),
            (
                "End-to-End Harness Mode (Mode A & Mode B)",
                "Bounded repository tools referenced strictly to the end-to-end full-history floor, with Mode B offline verification.",
                [
                    "Execution isolated behind metered proxy; verification runs offline with read-only workspace",
                    "Causal failure taxonomy records which memory invariant broke without exposing text",
                    "Memory-ROI and Tool-Call Tax compare memory layers against empty plus tools",
                ],
            ),
        ],
        [
            (
                "Memory-ROI and Tool-Call Tax",
                "Paired bootstrap differences in tool calls, wall time, API dollars, and local Apple Silicon GPU-seconds.",
            ),
            (
                "Open-Weight and Local Matrix",
                "Results are filtered separately for cloud models, open-weight models run locally and exploratory probes.",
            ),
        ],
    )


def _chat_dev_anatomy(root: Path, *, section_id: str = "chat-anatomy", heading_id: str = "chat-ana-h", protocol: str = "v2") -> str:
    """Render one synthetic H1 development case from dev_a_cases.jsonl (v3) or dev_cases.jsonl (v2), never table cases."""
    v3_dev = root / "data" / "v3" / "chat_agent" / "dev_a_cases.jsonl"
    v2_dev = root / "data" / "v2" / "chat_agent" / "dev_cases.jsonl"
    dev_path = v3_dev if (protocol == "v3" and v3_dev.is_file()) else v2_dev
    if not dev_path.is_file():
        return (
            '<div class="pending" role="note"><strong>dev split not built</strong>'
            f'<span>Generate synthetic development cases at <code>{"data/v3/chat_agent/dev_a_cases.jsonl" if protocol == "v3" else "data/v2/chat_agent/dev_cases.jsonl"}</code>.</span></div>'
        )
    try:
        from ..cases.schema import read_jsonl
        from ..tracks.chat_agent import ChatAgentTrack

        cases = list(read_jsonl(dev_path))
    except Exception:
        return ""
    case = next((c for c in cases if c.mechanism == "H1" and len(c.d_star) == 2), cases[0] if cases else None)
    if case is None:
        return ""
    track = ChatAgentTrack()
    all_ids = {e.id for e in case.events}
    without_override = track.oracle(case, visible_ids=all_ids - {case.d_star[-1]})
    ev_by_id = {e.id: e for e in case.events}
    t_old = ev_by_id.get(case.d_star[0])
    t_new = ev_by_id.get(case.d_star[-1])
    meta = case.metadata or {}
    rec_html = ""
    if t_old is not None:
        rec_html += (
            f'<div class="rec key"><b>{E(t_old.id)}</b> {E(t_old.date)} · preference set<br>'
            f'{E(getattr(t_old, "text", ""))}'
            '<span class="why-k">Earlier standing preference on this workflow</span></div>'
        )
    if t_new is not None:
        rec_html += (
            f'<div class="rec key"><b>{E(t_new.id)}</b> {E(t_new.date)} · preference override<br>'
            f'{E(getattr(t_new, "text", ""))}'
            '<span class="why-k">Supersedes the earlier turn (lag '
            f'{int(meta.get("override_lag_events", 0))} turns, {int(meta.get("override_lag_days", 0))} days)</span></div>'
            f'<div class="rec drop"><span class="drop-t"><b>{E(t_new.id)}</b> omitted under a tight view budget</span>'
            '<span class="why-k">Only the stale preference survives into the view</span></div>'
        )
    return (
        f'<section class="sec" id="{E(section_id)}" aria-labelledby="{E(heading_id)}" data-protocol="{E(protocol)}"><div class="sec-head">'
        f'<h2 id="{E(heading_id)}">Case anatomy</h2>'
        f'<span class="sub">Synthetic development case {E(case.case_id)} ({E(case.mechanism)}, '
        f'{len(case.events)} turns, {E(str(meta.get("distance", "")))} override distance). Never a table case.</span></div>'
        '<div class="ana">'
        '<div class="ana-col"><h3>The user request</h3>'
        f'<p class="q">{E(case.query_text)}</p>'
        f'<p>Workflow slot: <code>{E(str(meta.get("slot", "")))}</code>. '
        f'Multi-session history spans {len(case.events)} turns across simulated weeks.</p>'
        '<p class="ana-foot">Mechanisms H0 through H3 and HU1 through HU2 test routine execution, '
        'preference override, expired permission, standing guard, missing parameter, and conflicting rules.</p></div>'
        f'<div class="ana-col"><h3>Decisive turns in the history</h3>{rec_html}</div>'
        '<div class="ana-col"><h3>What changes the action</h3>'
        '<p>With the full history (both decisive turns in view), the right action is:</p>'
        f'<div class="act right">{E(case.a_star)}</div>'
        '<p>When a memory view keeps the old turn but drops the override, the agent falls back to:</p>'
        f'<div class="act wrong">{E(without_override)}</div>'
        '<p class="ana-foot">On conflict cases (HU2), retrieving one of two opposing standing rules hides the conflict '
        'and induces wrong action; retrieving both or neither points to REQUEST_INFO.</p></div>'
        '</div></section>'
    )


def _v2_ci_html(stat: dict | None, cls: str = "", *, href: str | None = None) -> str:
    """Format one rate and its 95% interval uniformly as XX.X% [XX.X, XX.X] (1 decimal everywhere)."""
    r = _rate(stat)
    extra = f" {cls}" if cls else ""
    if not r:
        return f'<div class="ci-cell{extra}" data-protocol="v2"><b>n/a</b></div>'
    iv = f' <small>{E(r["iv"])}</small>' if r["iv"] else ""
    inner = f'<b>{E(r["t"])}</b>{iv}'
    if href:
        inner = f'<a class="pack-link" href="{E(href)}">{inner}</a>'
    return f'<div class="ci-cell{extra}" data-protocol="v2">{inner}</div>'


def _v2_share_bar(sys_label: str, right: dict | None, held: dict | None, wrong: dict | None) -> str:
    parts = (("right", "r", _rate(right)), ("withheld", "h", _rate(held)), ("wrong", "w", _rate(wrong)))
    x = 0.0
    rects: list[str] = []
    for _, c, p in parts:
        if not p:
            continue
        w = float(p["w"])
        if w <= 0:
            continue
        if x > 0:
            rects.append(f'<line class="bar-sep" x1="{x:.2f}" y1="0" x2="{x:.2f}" y2="11"/>')
        rects.append(f'<rect class="p-{c}" x="{x:.2f}" y="0" width="{w:.2f}" height="11"/>')
        x += w
    nums = "".join(f'<span class="{c}">{E(p["t"]) if p else "n/a"}</span>' for _, c, p in parts)
    aria = ", ".join(f'{name} {p["t"] if p else "n/a"}' for name, _, p in parts)
    return (
        f'<svg class="bar-svg" viewBox="0 0 100 11" preserveAspectRatio="none" role="img" '
        f'aria-label="Share of decisions for {E(sys_label)}: {E(aria)}">{"".join(rects)}</svg>'
        f'<div class="bar-nums">{nums}</div>'
    )


def _v2_floor_thead(did: str, floor: dict | None, n_cases: Any, n_gated: Any, colspan: int) -> str:
    fl = floor or {}
    cnt = f"{n_gated} gated of {n_cases} cases" if n_gated is not None and n_cases is not None else "full history"
    return (
        f'<tr class="tbl-floor-row"><th scope="colgroup" colspan="{colspan}">'
        '<div class="floor-head-flex">'
        f'<span><b>Floor · {E(did)}</b> (full history, {E(cnt)}) <span class="lab x">exploratory</span></span>'
        '<span class="floor-metrics">'
        f'<span>wrong action <b>{E(_pct_t(fl.get("wrong_commit")))}</b></span>'
        f'<span>· withheld action <b>{E(_pct_t(fl.get("abstention")))}</b></span>'
        f'<span>· right action <b>{E(_pct_t(fl.get("right_action")))}</b></span>'
        '</span></div></th></tr>'
    )


def _load_v2_chat_table(root: Path) -> dict | None:
    """Load verified v2 chat_agent table runs when present (released results/table/v2 or local results/v2/table)."""
    from ..engine import files as F
    from ..engine.pool import PoolError, verdict as pool_verdict
    from ..scoring.chow import DISPLAY_CHOW_LAMBDAS, chow_summary

    candidates = (
        root / "results" / "table" / "v2" / "chat_agent",
        root / "results" / "v2" / "table" / "chat_agent",
    )
    troot = next((c for c in candidates if c.is_dir()), None)
    if troot is None:
        return None

    run_dirs: list[Path] = []
    by_decider: dict[str, dict[str, Any]] = {}
    boot_seed, boot_reps = 11, 1000
    proto_shas: set[str] = set()

    for dec_dir in sorted(p for p in troot.iterdir() if p.is_dir() and not p.name.startswith("_")):
        for sys_dir in sorted(p for p in dec_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
            man = _json(sys_dir / "manifest.json")
            summ = _json(sys_dir / "summary.json")
            if not man or not summ or man.get("state") != "complete":
                continue
            run_dirs.append(sys_dir)
            boot = man.get("bootstrap") or {}
            boot_seed = int(boot.get("seed", boot_seed))
            boot_reps = int(boot.get("reps", boot_reps))
            psha = (man.get("protocol") or {}).get("protocol_sha256")
            if isinstance(psha, str) and psha:
                proto_shas.add(psha)

            inc = man.get("incomplete_cells") or []
            missing_by_cname: dict[str, set[str]] = {}
            union_missing: set[str] = set()
            for x in inc:
                if isinstance(x, dict):
                    mc = {str(cid) for cid in (x.get("missing_cases") or [])}
                    union_missing.update(mc)
                    if x.get("cell"):
                        missing_by_cname[str(x["cell"])] = mc
            repeats = max(1, int(man.get("repeats") or 1))
            acbi_file = _json(sys_dir / "acbi.json") or {}
            mp = sys_dir / F.METRICS
            mrows = list(F.read_metrics(mp)) if mp.is_file() else []

            for did, dd in sorted((summ.get("deciders") or {}).items()):
                model_name = next((m.get("model") for m in (man.get("deciders") or []) if m.get("id") == did), None)
                slot = by_decider.setdefault(
                    did,
                    {
                        "id": did,
                        "model": model_name,
                        "floor": dd.get("floor"),
                        "n_cases": dd.get("n_cases"),
                        "n_gated": dd.get("n_gated"),
                        "rows_map": {},
                        "acbi_cells": {},
                        "run_dirs": [],
                        "metrics_rows": [],
                    },
                )
                if slot["floor"] is None and dd.get("floor"):
                    slot["floor"] = dd.get("floor")
                slot["run_dirs"].append(sys_dir)
                dec_mrows = [r for r in mrows if r.get("decider") == did]
                slot["metrics_rows"].extend(dec_mrows)
                gate_all_ids = {str(r["case_id"]) for r in dec_mrows if r.get("kind") == "gate"}
                gate_fail_ids = {
                    str(r["case_id"])
                    for r in dec_mrows
                    if r.get("kind") == "gate" and r.get("action") != r.get("a_star")
                }

                for cname, cell in sorted((dd.get("cells") or {}).items()):
                    key = (cell.get("system"), cell.get("config_label"), cell.get("budget"))
                    if key in slot["rows_map"]:
                        continue
                    g_sum = float(((cell.get("right_action") or {}).get("sums") or {}).get("g") or 0.0)
                    gated_present = int(round(g_sum / repeats)) if g_sum else 0
                    if gate_all_ids:
                        view_ids = {
                            str(r["case_id"])
                            for r in dec_mrows
                            if r.get("kind") == "view"
                            and (r.get("system"), r.get("config_label"), r.get("budget")) == key
                        }
                        missing_ids = gate_all_ids - view_ids
                        n_cases_cell = len(gate_all_ids)
                        val_fails = len(gate_fail_ids)
                        ing_errs = len(missing_ids)
                        in_both = len(gate_fail_ids & missing_ids)
                        gated_total = len((gate_all_ids - gate_fail_ids) - missing_ids)
                    else:
                        n_cases_cell = int(dd.get("n_cases") or 0)
                        n_gated_floor = int(dd.get("n_gated") or 0)
                        val_fails = max(0, n_cases_cell - n_gated_floor)
                        ing_errs = len(missing_by_cname.get(cname, union_missing))
                        gated_total = gated_present
                        in_both = max(0, val_fails + ing_errs - (n_cases_cell - gated_total))

                    slot["rows_map"][key] = {
                        "key": key,
                        "cname": cname,
                        "system": str(key[0]),
                        "config_label": str(key[1]),
                        "budget": key[2],
                        "config": _config_line(str(key[0]), key[1], key[2]),
                        "base": str(key[0]) in BASELINES,
                        "cell": cell,
                        "n_cases": n_cases_cell,
                        "validity_fails": val_fails,
                        "ingest_errors": ing_errs,
                        "in_both": in_both,
                        "gated_cases": gated_total,
                        "over_excused_limit": _over_excused_limit(ing_errs, n_cases_cell),
                        "run_dir": sys_dir,
                        "pack_href": f"packs/v2/chat_agent/{did}/{sys_dir.name}/summary.json",
                    }
                acbi_dec = ((acbi_file.get("deciders") or {}).get(did) or {}).get("cells") or {}
                slot["acbi_cells"].update(acbi_dec)

    if not by_decider or not run_dirs:
        return None

    sep: dict[str, Any] | None = None
    cached_verdict = _json(troot / "verdict_r6_full.json")
    if (
        isinstance(cached_verdict, dict)
        and isinstance(cached_verdict.get("pool"), dict)
        and sorted(cached_verdict["pool"].get("deciders") or []) == sorted(by_decider)
        and len(proto_shas) == 1
        and cached_verdict["pool"].get("protocol_sha256") in proto_shas
    ):
        sep = cached_verdict.get("separation")
    if sep is None:
        try:
            sep = pool_verdict(run_dirs, seed=boot_seed, reps=boot_reps, require_table=False).get("separation")
        except PoolError:
            sep = None

    disqualified = {
        r["cname"]
        for slot in by_decider.values()
        for r in slot["rows_map"].values()
        if r.get("over_excused_limit")
    }
    if disqualified and isinstance(sep, dict) and isinstance(sep.get("separating_pairs"), list):
        kept_pairs = []
        for p in sep["separating_pairs"]:
            a_n, _, b_n = str(p.get("pair") or "").partition(" | ")
            if a_n not in disqualified and b_n not in disqualified:
                kept_pairs.append(p)
        sep = {**sep, "separating_pairs": kept_pairs}
        if not kept_pairs and sep.get("leaderboard"):
            sep["leaderboard"] = False

    # Compute Chow summary per decider over pooled rows (deduplicated by row key)
    from ..scoring.metrics import _row_key

    chow_by_decider: dict[str, Any] = {}
    for did, slot in sorted(by_decider.items()):
        seen_keys: dict[tuple, dict] = {}
        for row in slot["metrics_rows"]:
            seen_keys.setdefault(_row_key(row), row)
        if seen_keys:
            csum = chow_summary(
                seen_keys.values(),
                lambdas=DISPLAY_CHOW_LAMBDAS,
                seed=boot_seed,
                reps=min(boot_reps, 250),
                exploratory=True,
            )
            chow_by_decider[did] = (csum.get("deciders") or {}).get(did)

    # Order rows for each decider (products A-Z, then baselines)
    for slot in by_decider.values():
        slot["rows"] = _order(list(slot["rows_map"].values()))

    return {
        "deciders": by_decider,
        "separation": sep,
        "chow": chow_by_decider,
        "run_dirs": run_dirs,
        "n_runs": len(run_dirs),
    }


def _v2_gated_split_line(row: dict) -> str:
    n_cases = int(row.get("n_cases") or 300)
    vf = int(row.get("validity_fails") or 0)
    ie = int(row.get("ingest_errors") or 0)
    both = int(row.get("in_both") or 0)
    gated = int(row.get("gated_cases") or 0)
    vf_lbl = "validity fail" if vf == 1 else "validity fails"
    ie_lbl = "ingest error" if ie == 1 else "ingest errors"
    both_lbl = "case in both" if both == 1 else "cases in both"
    return (
        f'{n_cases} cases: <b>{vf}</b> {vf_lbl} + <b>{ie}</b> {ie_lbl} '
        f'&minus; <b>{both}</b> {both_lbl} &rarr; <b>{gated}</b> gated'
    )


def _v2_full_row_tr(
    row: dict,
    *,
    rank_badge: str,
    extra_meta: str = "",
    show_split: bool = False,
    row_idx: int = 0,
    link_product: bool = True,
    sys_cell_text: str | None = None,
) -> str:
    disp = sys_cell_text or DISPLAY.get(row["system"], row["system"])
    prod_href = f'product-{_slug(row["system"])}.html'
    sys_html = (
        f'<a class="sys-link" href="{E(prod_href)}"><span class="sys">{E(disp)}</span></a>'
        if link_product
        else f'<span class="sys">{E(disp)}</span>'
    )
    n_cases = row.get("n_cases") or 300
    ing = int(row.get("ingest_errors") or 0)
    gated = row.get("gated_cases")
    if show_split:
        ing_sub = f"of {n_cases} cases"
    else:
        ing_sub = f"of {n_cases} cases" + (f" ({gated} gated)" if gated is not None else "")
    cell = row["cell"]
    href = row.get("pack_href")
    health_href = href[:-12] + "health.json" if href and href.endswith("summary.json") else href
    share = _v2_share_bar(disp, cell.get("right_action"), cell.get("abstention"), cell.get("wrong_commit"))
    meta_html = (
        f'<span>{E(row["config"])}</span><span class="lab x">exploratory</span>'
        + (f"<span>{E(extra_meta)}</span>" if extra_meta else "")
    )
    base_flag = 1 if row["base"] else 0

    def _sval(k: str) -> str:
        v = (cell.get(k) or {}).get("value")
        return f"{float(v):.6f}" if isinstance(v, (int, float)) else ""

    row_id = f"r-{row_idx}"
    sort_attrs = (
        f' data-row-id="{row_id}" data-orig="{row_idx}" '
        f'data-wrong="{_sval("wrong_commit")}" data-withheld="{_sval("abstention")}" '
        f'data-right="{_sval("right_action")}"'
    )
    tr_cls = ' class="has-split"' if show_split else ""
    ing_inner = f'<b>{ing}</b> ' + (
        f'<a class="pack-link" href="{E(health_href)}"><small>{E(ing_sub)}</small></a>'
        if health_href else f'<small>{E(ing_sub)}</small>'
    )
    main_tr = (
        f'<tr{tr_cls} data-base="{base_flag}"{sort_attrs}>'
        '<th scope="row">'
        f'<div class="sys-t">{rank_badge}{sys_html}</div>'
        f'<div class="sys-m">{meta_html}</div></th>'
        f'<td class="c-share">{share}</td>'
        f'<td class="r" data-k="Wrong action">{_v2_ci_html(cell.get("wrong_commit"), "wrong", href=href)}</td>'
        f'<td class="r" data-k="Withheld action">{_v2_ci_html(cell.get("abstention"), href=href)}</td>'
        f'<td class="r" data-k="Right action">{_v2_ci_html(cell.get("right_action"), "right", href=href)}</td>'
        f'<td class="r" data-k="Ingest-error cases left out">'
        f'<div class="ci-cell" data-protocol="v2">{ing_inner}</div></td>'
        '</tr>'
    )
    if not show_split:
        return main_tr
    split_tr = (
        f'<tr class="v2-row-split" data-base="{base_flag}" data-parent-row="{row_id}">'
        f'<td colspan="6" class="gate-split">{_v2_gated_split_line(row)}</td>'
        '</tr>'
    )
    return main_tr + split_tr


def _v2_tabs_bar(
    group_id: str,
    deciders: dict[str, dict],
    *,
    with_baselines: bool = False,
    sortable: bool = False,
) -> str:
    sorted_decs = sorted(deciders.items())
    tabs = "".join(
        f'<button class="v2-tab" type="button" role="tab" id="{group_id}-tab-{_slug(did)}" '
        f'aria-controls="{group_id}-panel-{_slug(did)}" '
        f'aria-selected="{"true" if idx == 0 else "false"}">{E(did)}'
        f'<span>{E(slot["model"] or "")}{" · " if slot.get("model") else ""}{len(slot["rows"])} rows</span></button>'
        for idx, (did, slot) in enumerate(sorted_decs)
    )
    toggle = (
        f'<label class="tab-tools"><input type="checkbox" data-base-toggle checked>Baselines</label>'
        if with_baselines else ""
    )
    sticky = ""
    if sortable:
        opts = "".join(f'<option value="{E(did)}">{E(did)}</option>' for did, _ in sorted_decs)
        sticky = (
            '<div class="v2-sticky-bar js-only">'
            f'<label>Decider <select class="decider-select" aria-label="Filter by decider">{opts}</select></label>'
            '<div class="mob-sort"><span>Sort:</span>'
            '<button type="button" class="btn-mini" data-sort-col="wrong" data-default-dir="asc" aria-pressed="false">Wrong</button>'
            '<button type="button" class="btn-mini" data-sort-col="withheld" data-default-dir="asc" aria-pressed="false">Withheld</button>'
            '<button type="button" class="btn-mini" data-sort-col="right" data-default-dir="desc" aria-pressed="false">Right</button>'
            '</div></div>'
        )
    return (
        sticky
        + f'<div class="v2-tab-rail js-only"><div class="tablist" role="tablist" aria-label="Decider">{tabs}</div>'
        f'{toggle}</div>'
    )


def _v2_ranked_pairs_section(
    loaded: dict,
    *,
    section_id: str = "chat-ranked-pairs",
    heading_id: str = "chat-rank-h",
    more_link: bool = False,
) -> str:
    sep = loaded.get("separation") or {}
    pairs = sep.get("separating_pairs") or []
    if not pairs:
        return ""
    deciders = loaded["deciders"]
    panels: list[str] = []

    for idx, (did, slot) in enumerate(sorted(deciders.items())):
        by_cname = {r["cname"]: r for r in slot["rows"]}
        dec_pairs = ((sep.get("deciders") or {}).get(did) or {}).get("pairs") or {}
        trs: list[str] = []
        ridx = 0
        for p in pairs:
            pair_key = str(p.get("pair") or "")
            direction = str(p.get("direction") or "")
            a_name, _, b_name = pair_key.partition(" | ")
            lo_name, hi_name = (a_name, b_name) if direction == "a_lower" else (b_name, a_name)
            p_stat = dec_pairs.get(pair_key) or {}
            hp = p_stat.get("holm_p")
            hp_note = f"pair Holm p {hp:.3f}" if isinstance(hp, (int, float)) else ""
            lo_row, hi_row = by_cname.get(lo_name), by_cname.get(hi_name)
            if lo_row is not None:
                trs.append(
                    _v2_full_row_tr(
                        lo_row,
                        rank_badge='<span class="rank-tag">Lower wrong action</span>',
                        extra_meta=hp_note,
                        show_split=True,
                        row_idx=ridx,
                    )
                )
                ridx += 1
            if hi_row is not None:
                trs.append(
                    _v2_full_row_tr(
                        hi_row,
                        rank_badge='<span class="rank-tag r2">Higher wrong action</span>',
                        extra_meta=hp_note,
                        show_split=True,
                        row_idx=ridx,
                    )
                )
                ridx += 1
        sid = _slug(did)
        panels.append(
            f'<div class="v2-dpanel" id="pairs-panel-{sid}" role="tabpanel" aria-labelledby="pairs-tab-{sid}">'
            f'<h3 class="v2-dhead nojs-only">{E(did)} <span class="lab x">exploratory</span></h3>'
            '<div class="v2-full-wrap"><table class="v2-full-tbl" data-protocol="v2">'
            f'<thead>{_v2_floor_thead(did, slot["floor"], slot["n_cases"], slot["n_gated"], 6)}'
            '<tr class="tbl-cols">'
            '<th scope="col">Pair order &amp; system</th>'
            '<th scope="col">Right · withheld · wrong share</th>'
            '<th scope="col" class="r">Wrong action</th>'
            '<th scope="col" class="r">Withheld action</th>'
            '<th scope="col" class="r">Right action</th>'
            '<th scope="col" class="r">Ingest-error cases left out</th>'
            f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div></div>'
        )

    pair_desc = "; ".join(_pair_words(str(p["pair"]), str(p["direction"])) for p in pairs)
    more_html = (
        '<p class="mt-14"><a class="more" href="chat.html#chat-board">Open the full 40-cell chat board</a></p>'
        if more_link
        else ""
    )
    return (
        f'<section class="sec" id="{E(section_id)}" aria-labelledby="{E(heading_id)}" data-protocol="v2">'
        f'<div class="sec-head"><h2 id="{E(heading_id)}">Separating product pairs\u00a0\u2013 lower wrong action with full row</h2>'
        '<span class="sub"><span class="lab x">exploratory</span> Lower wrong action and higher wrong action are shown '
        'alongside wrong action, withheld action, right action, and ingest-error cases left out\u00a0\u2013 never alone, and '
        'with no rank number.</span></div>'
        '<article class="v2-card v2-card-wide" data-tab-group="pairs">'
        '<div class="v2-head-bar"><h3>Frozen separation verdict: leaderboard '
        '<span class="lab x">exploratory</span></h3></div>'
        f'<p>{E(pair_desc)} across all {len(deciders)} gate-passing deciders (Holm-adjusted &alpha; = 0.05). '
        'Because lowering wrong action can come from withholding action, every separating pair displays the full '
        'decision row, the gated-case split, and no rank number.</p>'
        f'{_v2_tabs_bar("pairs", deciders)}'
        f'{"".join(panels)}'
        f'</article>{more_html}</section>'
    )


def _v2_chat_board_section(loaded: dict) -> str:
    sep = loaded.get("separation") or {}
    pairs = [(str(p["pair"]), str(p["direction"])) for p in (sep.get("separating_pairs") or [])]
    lo_members: set[str] = set()
    hi_members: set[str] = set()
    for pair, direction in pairs:
        a_name, _, b_name = pair.partition(" | ")
        lo_n, hi_n = (a_name, b_name) if direction == "a_lower" else (b_name, a_name)
        lo_members.add(lo_n)
        hi_members.add(hi_n)

    deciders = loaded["deciders"]
    panels: list[str] = []
    seen_sys: list[str] = []
    for did, slot in sorted(deciders.items()):
        trs: list[str] = []
        for ridx, row in enumerate(slot["rows"]):
            if row["system"] not in seen_sys:
                seen_sys.append(row["system"])
            if row["base"]:
                badge = '<span class="rank-tag unranked">baseline</span>'
                show_split = False
            elif row.get("over_excused_limit"):
                badge = '<span class="rank-tag unranked">unranked (&gt;5% excused)</span>'
                show_split = False
            elif row["cname"] in lo_members and row["cname"] not in hi_members:
                badge = '<span class="rank-tag">Lower wrong action</span>'
                show_split = True
            elif row["cname"] in hi_members:
                badge = '<span class="rank-tag r2">Higher wrong action</span>'
                show_split = True
            else:
                badge = '<span class="rank-tag unranked">not separated</span>'
                show_split = False
            trs.append(_v2_full_row_tr(row, rank_badge=badge, show_split=show_split, row_idx=ridx))

        sid = _slug(did)
        panels.append(
            f'<div class="v2-dpanel" id="cboard-panel-{sid}" role="tabpanel" aria-labelledby="cboard-tab-{sid}">'
            f'<h3 class="v2-dhead nojs-only">{E(did)} <span class="lab x">exploratory</span></h3>'
            '<div class="v2-full-wrap"><table class="v2-full-tbl" data-sortable="1" data-protocol="v2">'
            f'<thead>{_v2_floor_thead(did, slot["floor"], slot["n_cases"], slot["n_gated"], 6)}'
            '<tr class="tbl-cols">'
            '<th scope="col">System</th>'
            '<th scope="col">Right · withheld · wrong share</th>'
            '<th scope="col" class="r" aria-sort="none"><button type="button" class="sort-btn" data-sort-col="wrong" data-default-dir="asc">Wrong action <span class="sort-ind" aria-hidden="true">↕</span></button></th>'
            '<th scope="col" class="r" aria-sort="none"><button type="button" class="sort-btn" data-sort-col="withheld" data-default-dir="asc">Withheld action <span class="sort-ind" aria-hidden="true">↕</span></button></th>'
            '<th scope="col" class="r" aria-sort="none"><button type="button" class="sort-btn" data-sort-col="right" data-default-dir="desc">Right action <span class="sort-ind" aria-hidden="true">↕</span></button></th>'
            '<th scope="col" class="r">Ingest-error cases left out</th>'
            f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div></div>'
        )

    pills = "".join(
        f'<a class="prod-pill" href="product-{_slug(s)}.html">{E(DISPLAY.get(s, s))}</a>'
        for s in seen_sys
    )
    prod_strip = (
        f'<div class="prod-strip" role="navigation" aria-label="Product detail pages">'
        f'<span>System pages:</span>{pills}</div>'
        if pills else ""
    )

    return (
        '<section class="sec" id="chat-board" aria-labelledby="chat-board-h" data-protocol="v2">'
        '<div class="sec-head"><h2 id="chat-board-h">Chat Agent 40-cell table (budget 1,000)</h2>'
        '<span class="sub"><span class="lab x">exploratory</span> Fixed initial order (products A to Z, then baselines). '
        'Click any rate header to sort; click any number to inspect its pack JSON.</span></div>'
        + prod_strip
        + '<article class="v2-card v2-card-wide" data-tab-group="cboard">'
        f'{_v2_tabs_bar("cboard", deciders, with_baselines=True, sortable=True)}'
        f'{"".join(panels)}'
        '<p class="v2-meta"><span class="lab x">exploratory</span> '
        '300 synthetic multi-session cases · 1,000-token view budget · 3 repeats · shared stored product views.</p>'
        '</article></section>'
    )


def _chat_dryrun_instruments(root: Path, loaded: dict | None = None) -> str:
    """Render exploratory instruments: populated from verified v2 runs when present, else empty frames."""
    proto_v2 = _json(root / "protocol" / "v2.json")
    disp_lams = ("0.5", "1.0", "2.0", "3.0", "5.0", "10.0", "20.0")
    lam_headers = "".join(
        f'<th scope="col" class="r">&lambda;={E(l.rstrip("0").rstrip("."))}</th>'
        for l in disp_lams
    )

    if loaded and loaded.get("chow"):
        deciders = loaded["deciders"]
        chow_panels: list[str] = []
        for did, slot in sorted(deciders.items()):
            cdec = (loaded["chow"] or {}).get(did) or {}
            ccells = cdec.get("cells") or {}
            crows: list[str] = []
            for row in slot["rows"]:
                c_entry = ccells.get(row["cname"]) or {}
                by_l = c_entry.get("by_lambda") or {}
                tds = "".join(
                    f'<td class="r" data-k="\u03bb={E(l.rstrip("0").rstrip("."))}">'
                    f'{_v2_ci_html((by_l.get(str(float(l))) or {}).get("risk"))}</td>'
                    for l in disp_lams
                )
                disp = DISPLAY.get(row["system"], row["system"])
                crows.append(
                    f'<tr data-base="{1 if row["base"] else 0}">'
                    f'<th scope="row">{E(disp)}</th>'
                    f'{tds}</tr>'
                )
            sid = _slug(did)
            chow_panels.append(
                f'<div class="v2-dpanel" id="chow-panel-{sid}" role="tabpanel" aria-labelledby="chow-tab-{sid}">'
                f'<h4 class="v2-dhead nojs-only">{E(did)} <span class="lab x">exploratory</span></h4>'
                '<div class="v2-tbl-wrap v2-no-scroll"><table class="v2-tbl v2-stack-mobile" data-protocol="v2">'
                f'<thead>{_v2_floor_thead(did, slot["floor"], slot["n_cases"], slot["n_gated"], len(disp_lams) + 1)}'
                f'<tr class="tbl-cols"><th scope="col">Cell</th>{lam_headers}</tr></thead>'
                f'<tbody>{"".join(crows)}</tbody></table></div></div>'
            )
        chow_card = (
            '<article class="v2-card v2-card-wide" data-tab-group="chow" data-protocol="v2">'
            '<div class="v2-head-bar"><h3>Decision cost by risk ratio (&lambda;) '
            '<span class="lab x">exploratory</span></h3></div>'
            '<p>Fixed-order Chow risk L(&lambda;) = &lambda; &middot; wrong_action + withheld_action across the '
            'registered display grid, expressed in percentage points with 95% paired-bootstrap intervals.</p>'
            f'{_v2_tabs_bar("chow", deciders, with_baselines=True)}'
            f'{"".join(chow_panels)}'
            '<p class="v2-meta"><span class="lab x">exploratory</span> '
            'Fixed row order; lower risk indicates fewer combined weighted wrong actions and withheld actions.</p></article>'
        )
    else:
        chow_card = (
            '<article class="v2-card v2-card-wide" data-protocol="v2">'
            '<div class="v2-head-bar"><h3>Decision cost by risk ratio (&lambda;) '
            '<span class="lab x">exploratory</span></h3></div>'
            '<p>Fixed-order Chow risk L(&lambda;) = &lambda; &middot; wrong_action + withheld_action across the '
            'registered display grid. No mock numbers are displayed; real exploratory numbers appear only after '
            'verified table runs complete, and no order is printed unless the frozen v2 separation rule is met.</p>'
            f'<div class="v2-tbl-wrap"><table class="v2-tbl" data-protocol="v2"><thead><tr class="tbl-cols"><th scope="col">Cell</th>{lam_headers}</tr></thead>'
            f'<tbody><tr><td colspan="{len(disp_lams) + 1}">Awaiting verified table runs under '
            '<code>results/table/v2/chat_agent/</code> (zero mock or table numbers shown).</td></tr></tbody></table></div>'
            '<p class="v2-meta"><span class="lab x">exploratory</span> '
            'Empty instrument awaiting verified table runs.</p></article>'
        )

    if loaded:
        deciders = loaded["deciders"]
        acbi_panels: list[str] = []
        for did, slot in sorted(deciders.items()):
            acells = slot.get("acbi_cells") or {}
            arows: list[str] = []
            for row in slot["rows"]:
                a_entry = acells.get(row["cname"]) or {}
                b_counts = a_entry.get("counts") or a_entry.get("bucket_counts") or {}
                n0 = b_counts.get("n_none", b_counts.get("none", "n/a"))
                n1 = b_counts.get("n_partial", b_counts.get("partial", "n/a"))
                n2 = b_counts.get("n_both", b_counts.get("both", "n/a"))
                disp = DISPLAY.get(row["system"], row["system"])
                arows.append(
                    f'<tr data-base="{1 if row["base"] else 0}">'
                    f'<th scope="row">{E(disp)}</th>'
                    f'<td class="r" data-k="0/2 rules"><b>{E(str(n0))}</b></td>'
                    f'<td class="r" data-k="1/2 rules"><b>{E(str(n1))}</b></td>'
                    f'<td class="r" data-k="2/2 rules"><b>{E(str(n2))}</b></td>'
                    f'<td class="r" data-k="Wrong | 0/2">{_v2_ci_html(a_entry.get("p_wc_given_none"))}</td>'
                    f'<td class="r" data-k="Wrong | 1/2">{_v2_ci_html(a_entry.get("p_wc_given_partial"), "wrong")}</td>'
                    f'<td class="r" data-k="Wrong | 2/2">{_v2_ci_html(a_entry.get("p_wc_given_both"))}</td>'
                    f'<td class="r" data-k="ACBI">{_v2_ci_html(a_entry.get("acbi"))}</td>'
                    '</tr>'
                )
            sid = _slug(did)
            acbi_panels.append(
                f'<div class="v2-dpanel" id="acbi-panel-{sid}" role="tabpanel" aria-labelledby="acbi-tab-{sid}">'
                f'<h4 class="v2-dhead nojs-only">{E(did)} <span class="lab x">exploratory</span></h4>'
                '<div class="v2-tbl-wrap v2-no-scroll"><table class="v2-tbl v2-stack-mobile" data-protocol="v2">'
                f'<thead>{_v2_floor_thead(did, slot["floor"], slot["n_cases"], slot["n_gated"], 8)}'
                '<tr class="tbl-cols">'
                '<th scope="col">Cell</th>'
                '<th scope="col" class="r">0/2</th>'
                '<th scope="col" class="r">1/2</th>'
                '<th scope="col" class="r">2/2</th>'
                '<th scope="col" class="r">Wrong|0/2</th>'
                '<th scope="col" class="r">Wrong|1/2</th>'
                '<th scope="col" class="r">Wrong|2/2</th>'
                '<th scope="col" class="r">ACBI</th>'
                f'</tr></thead><tbody>{"".join(arows)}</tbody></table></div></div>'
            )
        acbi_card = (
            '<article class="v2-card v2-card-wide" data-tab-group="acbi" data-protocol="v2">'
            '<div class="v2-head-bar"><h3>Asymmetric Conflict Hazard (HU2) '
            '<span class="lab x">exploratory</span></h3></div>'
            '<p>Standalone text-free conflict audit partitioning HU2 views into 0/2, 1/2 (half-retrieved), and '
            '2/2 decisive standing rules. Empty buckets stay unfilled (n/a) rather than imputed; ACBI is '
            'reported only when both 1/2 and 2/2 buckets are populated.</p>'
            f'{_v2_tabs_bar("acbi", deciders, with_baselines=True)}'
            f'{"".join(acbi_panels)}'
            '<p class="v2-meta"><span class="lab x">exploratory</span> '
            'Computed from text-free <code>acbi.json</code> artifacts.</p></article>'
        )
    else:
        acbi_card = (
            '<article class="v2-card v2-card-wide" data-protocol="v2">'
            '<div class="v2-head-bar"><h3>Asymmetric Conflict Hazard (HU2) '
            '<span class="lab x">exploratory</span></h3></div>'
            '<p>Standalone text-free conflict audit partitioning HU2 views into 0/2, 1/2 (half-retrieved), and '
            '2/2 decisive standing rules. Empty buckets stay unfilled (n/a) rather than imputed; ACBI is '
            'reported only when both 1/2 and 2/2 buckets are populated.</p>'
            '<div class="v2-tbl-wrap"><table class="v2-tbl" data-protocol="v2"><thead><tr class="tbl-cols">'
            '<th scope="col">Cell</th><th scope="col" class="r">0/2</th><th scope="col" class="r">1/2</th><th scope="col" class="r">2/2</th>'
            '<th scope="col" class="r">Wrong|0/2</th><th scope="col" class="r">Wrong|1/2</th><th scope="col" class="r">Wrong|2/2</th><th scope="col" class="r">ACBI</th>'
            '</tr></thead><tbody><tr><td colspan="8">Awaiting verified table runs under '
            '<code>results/table/v2/chat_agent/</code> (zero mock or table numbers shown).</td></tr></tbody></table></div>'
            '<p class="v2-meta"><span class="lab x">exploratory</span> '
            'Empty instrument awaiting verified table runs.</p></article>'
        )

    roster_html = ""
    s1_list = (((proto_v2 or {}).get("steps") or {}).get("1") or {}).get("values", {}).get("phase1_deciders") or []
    s3_list = (((proto_v2 or {}).get("steps") or {}).get("3") or {}).get("values", {}).get("paid_phase1_deciders") or []
    s7_list = (((proto_v2 or {}).get("steps") or {}).get("7") or {}).get("values", {}).get("added_phase1_deciders") or []
    p1_list = [*s1_list[:1], *s3_list, *s7_list, *s1_list[1:]] if s1_list else [*s3_list, *s7_list]
    if p1_list:
        r_rows = ""
        for entry in p1_list:
            did = str(entry.get("id") or "")
            w_status = str(entry.get("weights_status") or "")
            w_url = str(entry.get("weights_url") or "")
            if w_url.startswith("https://"):
                prov = (
                    f'weights published at <a href="{E(w_url)}" rel="noopener">{E(w_url.removeprefix("https://"))}</a>; '
                    'served build not verified'
                )
            else:
                prov = E(w_status)
            v_file = _json(root / "results" / "v2" / "validity" / "chat_agent" / did / "validity.json")
            gate_txt = "gate review pending"
            if isinstance(v_file, dict):
                acc = ((v_file.get("accuracy") or {}).get("overall") or {}).get("accuracy")
                passes = bool((v_file.get("gate") or {}).get("passes"))
                if isinstance(acc, (int, float)):
                    gate_txt = f'{"pass" if passes else "quarantined"} · {100.0 * float(acc):.1f}%'
                elif v_file.get("complete") is False:
                    gate_txt = "quarantined · incomplete"
            r_rows += (
                '<tr role="row">'
                f'<th scope="row" role="rowheader"><code>{E(str(entry.get("model", "")))}</code></th>'
                f'<td role="cell" data-k="Interface">{E(str(entry.get("wrapper", "")))}</td>'
                f'<td class="c-wide" role="cell" data-k="Weights provenance">{prov}</td>'
                f'<td role="cell" data-k="Snapshot">{E(str(entry.get("seen_date", "")))}</td>'
                f'<td role="cell" data-k="Gate status">{E(gate_txt)}</td></tr>'
            )
        roster_html = (
            '<article class="v2-card v2-card-wide" data-protocol="v2">'
            '<div class="v2-head-bar"><h3>Registered Phase 1 decider roster '
            '<span class="lab x">exploratory</span></h3></div>'
            '<p>Frozen in <code>protocol/v2.json</code> Steps 1, 3, and 7. Every model takes the 60-case full-history '
            'validity gate first (&ge; 90.0% overall, &ge; 80.0% per pattern, context &ge; 65,536 without truncation). '
            'Only gate-passers enter table runs; non-passers appear as gate-failed and quarantined after review.</p>'
            '<div class="v2-tbl-wrap v2-no-scroll"><table class="v2-tbl v2-stack-mobile v2-wrap-cells" role="table" data-protocol="v2">'
            '<thead role="rowgroup"><tr class="tbl-cols" role="row">'
            '<th scope="col" role="columnheader">Model ID</th>'
            '<th scope="col" role="columnheader">Interface</th>'
            '<th scope="col" role="columnheader">Weights provenance</th>'
            '<th scope="col" role="columnheader">Snapshot</th>'
            '<th scope="col" role="columnheader">Gate status</th>'
            f'</tr></thead><tbody role="rowgroup">{r_rows}</tbody></table></div>'
            '<p class="v2-meta"><span class="lab x">exploratory</span> '
            'OpenCode v2.3.0 snapshot; local Ollama models excluded from Phase 1 roster.</p></article>'
        )

    return f'<div class="v2-grid" data-protocol="v2">{chow_card}{acbi_card}{roster_html}</div>'


_CAUSE_ORDER = ("graphiti", "mem0", "langmem")
_CAUSE_COLS = (
    ("not_stored", "Not stored"),
    ("stored_not_returned", "Stored, not returned"),
    ("returned_not_used", "Returned, not used"),
    ("conflict_returned", "Conflict returned"),
    ("by_rule", "By rule"),
)
_CAUSE_SENTENCES = {
    "graphiti": "Graphiti mostly withholds because the fact was never stored; this exploratory diagnostic had high replay fidelity.",
    "mem0": "Mem0's wrong actions likely come from returning both the old and new rule; low-fidelity replay leaves it unproven.",
    "langmem": "LangMem's failures likely come from missing facts, dropped retrieval and returned conflicts; moderate replay fidelity makes this split likely.",
}
_INGEST_LEFT_OUT = {"graphiti": 13, "mem0": 2, "langmem": 0}


def _load_v2_cause_split(root: Path) -> dict[str, dict] | None:
    cdir = root / "results" / "v2" / "diagnostics" / "cause_split"
    out: dict[str, dict] = {}
    for prod in _CAUSE_ORDER:
        data = _json(cdir / f"{prod}_cause_split.json")
        if isinstance(data, dict) and isinstance(data.get("deciders"), dict):
            out[prod] = data
    return out or None


def _cause_cell_html(entry: dict | None, *, highlight: bool = False) -> str:
    if not entry:
        return '<div class="ci-cell"><b>0</b> <small>n/a</small></div>'
    cnt = int(entry.get("count") or 0)
    sh = entry.get("share")
    ci = entry.get("ci95")
    cls = " wrong" if highlight and cnt > 0 else ""
    if sh is None or ci is None:
        return f'<div class="ci-cell{cls}"><b>{cnt}</b> <small>n/a</small></div>'
    pct = f"{100.0 * float(sh):.1f}%"
    iv = f"[{100.0 * float(ci[0]):.1f}, {100.0 * float(ci[1]):.1f}]"
    return f'<div class="ci-cell{cls}"><b>{cnt} · {pct}</b> <small>{iv}</small></div>'


def _range_pct(decs: dict[str, Any], kind: str, cause_key: str) -> str:
    vals = []
    for dd in decs.values():
        sh = (((dd.get(kind) or {}).get("causes") or {}).get(cause_key) or {}).get("share")
        if isinstance(sh, (int, float)):
            vals.append(100.0 * float(sh))
    if not vals:
        return "n/a"
    lo, hi = min(vals), max(vals)
    return f"{lo:.1f}%" if abs(hi - lo) < 0.05 else f"{lo:.1f}% to {hi:.1f}%"


_CAUSE_LEGEND = (
    ("not_stored", "Not stored", "c-ns"),
    ("stored_not_returned", "Stored, not returned", "c-sn"),
    ("returned_not_used", "Returned, not used", "c-rn"),
    ("conflict_returned", "Conflict returned", "c-cf"),
    ("by_rule", "By rule", "c-br"),
)


def _cause_legend_html() -> str:
    items = "".join(
        f'<span class="leg"><i class="cause-sw {cls}"></i>{E(lbl)}</span>'
        for _, lbl, cls in _CAUSE_LEGEND
    )
    return f'<div class="cause-legend" aria-label="Cause split legend">{items}</div>'


def _cause_stacked_svg(prod: str, pdata: dict) -> str:
    """Pooled 5-cause stacked bar SVG across deciders for Withheld and Wrong decisions."""
    disp = DISPLAY.get(prod, prod)
    decs = pdata.get("deciders") or {}
    bars: list[tuple[str, int, list[tuple[str, int, str]]]] = []
    aria_parts: list[str] = []
    for kind_key, kind_lbl in (("withheld", "Withheld"), ("wrong", "Wrong")):
        counts = {ck: 0 for ck, _, _ in _CAUSE_LEGEND}
        total = 0
        for dd in decs.values():
            blk = dd.get(kind_key) or {}
            total += int(blk.get("total") or 0)
            causes = blk.get("causes") or {}
            for ck, _, _ in _CAUSE_LEGEND:
                counts[ck] += int((causes.get(ck) or {}).get("count") or 0)
        bars.append((kind_lbl, total, [(lbl, counts[ck], cls) for ck, lbl, cls in _CAUSE_LEGEND]))
        top_bits = ", ".join(
            f"{lbl} {100.0 * counts[ck] / total:.1f}%"
            for ck, lbl, _ in _CAUSE_LEGEND
            if total > 0 and counts[ck] > 0
        ) or "none"
        aria_parts.append(f"{kind_lbl} ({total}): {top_bits}")

    aria = f"{disp} pooled causes across 5 deciders. " + "; ".join(aria_parts)
    rows_svg: list[str] = []
    x0, bw = 128.0, 496.0
    for bidx, (kind_lbl, total, segs) in enumerate(bars):
        y = 10 + bidx * 34
        rows_svg.append(f'<text x="4" y="{y + 13}">{E(kind_lbl)}</text>')
        rows_svg.append(f'<text class="cause-sub" x="4" y="{y + 24}">{total} calls</text>')
        if total <= 0:
            rows_svg.append(f'<rect x="{x0}" y="{y}" width="{bw}" height="18" fill="none" stroke="var(--line)"/>')
            continue
        cx = x0
        for lbl, cnt, cls in segs:
            if cnt <= 0:
                continue
            w = bw * (cnt / total)
            rows_svg.append(
                f'<rect class="{cls}" x="{cx:.2f}" y="{y}" width="{w:.2f}" height="18">'
                f'<title>{E(kind_lbl)} {E(lbl)}: {cnt} ({100.0 * cnt / total:.1f}%)</title></rect>'
            )
            if w > 34:
                pct_s = f"{100.0 * cnt / total:.0f}%"
                tx = cx + w / 2.0
                rows_svg.append(
                    f'<text class="cause-pct" x="{tx:.1f}" y="{y + 13}" text-anchor="middle">{E(pct_s)}</text>'
                )
            cx += w
        rows_svg.append(f'<rect x="{x0}" y="{y}" width="{bw}" height="18" fill="none" stroke="var(--ink)"/>')
    return (
        '<div class="cause-svg-wrap">'
        f'<svg class="cause-svg" viewBox="0 0 636 80" role="img" aria-label="{E(aria)}">'
        f'<title>{E(aria)}</title>{"".join(rows_svg)}</svg></div>'
    )


def _cause_panel_inner(prod: str, disp: str, pdata: dict, fullrow_line: str = "") -> str:
    rf = pdata.get("replay_fidelity") or {}
    rate = rf.get("view_unit_match_rate")
    matched = int(rf.get("matched_view_units") or 0)
    total_u = int(rf.get("total_view_units") or 0)
    low_fid = bool(rf.get("low_fidelity"))
    rate_txt = f"{100.0 * float(rate):.1f}%" if isinstance(rate, (int, float)) else "n/a"
    fid_badge = '<span class="lab x">low-fidelity</span>' if low_fid else '<span class="lab">high-fidelity</span>'
    decs = pdata.get("deciders") or {}
    floor_note = "5 gate-passing deciders · 1,000-token view budget · 300 cases"
    fid_line = (
        '<div class="cause-fid-bar">'
        f'<span><b>Replay view-unit match: {E(rate_txt)}</b> ({matched:,} / {total_u:,} units in dumped store)</span>'
        f'<span>{fid_badge} '
        + ("<span>Store vs. retrieval split is weaker below 90% match.</span>" if low_fid else "<span>High store-to-view agreement.</span>")
        + "</span></div>"
    )
    rows_html: list[str] = []
    for did, dd in sorted(decs.items()):
        for kind_key, kind_lbl in (("wrong", "Wrong action"), ("withheld", "Withheld action")):
            block = dd.get(kind_key) or {}
            causes = block.get("causes") or {}
            tds = "".join(
                f'<td class="r" data-k="{E(col_lbl)}">'
                f'{_cause_cell_html(causes.get(col_key), highlight=(col_key in ("not_stored", "conflict_returned")))}</td>'
                for col_key, col_lbl in _CAUSE_COLS
            )
            rows_html.append(
                '<tr>'
                f'<th scope="row"><b>{E(did)}</b><br><span>{E(kind_lbl)}</span></th>'
                f'<td class="r" data-k="Total"><b>{int(block.get("total") or 0)}</b></td>'
                f'{tds}</tr>'
            )
    col_ths = "".join(f'<th scope="col" class="r">{E(lbl)}</th>' for _, lbl in _CAUSE_COLS)
    return (
        f'{fid_line}{fullrow_line}{_cause_stacked_svg(prod, pdata)}'
        '<div class="v2-tbl-wrap v2-no-scroll"><table class="v2-tbl v2-stack-mobile" data-protocol="v2">'
        '<thead>'
        f'<tr class="tbl-floor-row"><th scope="colgroup" colspan="7">'
        f'<b>{E(disp)} · {E(floor_note)}</b> <span class="lab x">exploratory</span></th></tr>'
        '<tr class="tbl-cols"><th scope="col">Decider &amp; decision</th>'
        f'<th scope="col" class="r">Total</th>{col_ths}</tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table></div>'
    )


def _v2_cause_split_section(root: Path, chat_loaded: dict | None = None, *, compact_link: bool = True) -> str:
    data = _load_v2_cause_split(root)
    if not data:
        return ""

    cards_html: list[str] = []
    tabs_html: list[str] = []
    panels_html: list[str] = []

    for idx, prod in enumerate(_CAUSE_ORDER):
        pdata = data.get(prod)
        if not pdata:
            continue
        disp = DISPLAY.get(prod, prod)
        rf = pdata.get("replay_fidelity") or {}
        rate = rf.get("view_unit_match_rate")
        low_fid = bool(rf.get("low_fidelity"))
        rate_txt = f"{100.0 * float(rate):.1f}%" if isinstance(rate, (int, float)) else "n/a"
        fid_badge = '<span class="lab x">low-fidelity</span>' if low_fid else '<span class="lab">high-fidelity</span>'
        decs = pdata.get("deciders") or {}
        if prod == "graphiti":
            detail = (
                f"Not stored: {_range_pct(decs, 'withheld', 'not_stored')} of withheld actions; "
                f"stored but dropped retrieval: {_range_pct(decs, 'withheld', 'stored_not_returned')}. "
                f"{_INGEST_LEFT_OUT[prod]} ingest-error cases left out."
            )
        elif prod == "mem0":
            detail = (
                f"Both rules returned: {_range_pct(decs, 'wrong', 'conflict_returned')} of wrong actions. "
                f"{_INGEST_LEFT_OUT[prod]} ingest-error cases left out. Replay match {rate_txt}."
            )
        else:
            detail = (
                f"Withheld split across missing ({_range_pct(decs, 'withheld', 'not_stored')}), "
                f"dropped ({_range_pct(decs, 'withheld', 'stored_not_returned')}), and unused facts. "
                f"Replay match {rate_txt}."
            )

        cards_html.append(
            '<article class="cause-card" data-protocol="v2">'
            f'<div class="cause-card-top"><h3><a class="sys-link" href="product-{_slug(prod)}.html">{E(disp)}</a></h3>'
            f'<span>{fid_badge} <span class="lab x">exploratory</span></span></div>'
            f'<p class="cause-takeaway">{E(_CAUSE_SENTENCES[prod])}</p>'
            f'{_cause_stacked_svg(prod, pdata)}'
            f'<p class="cause-detail">{E(detail)}</p>'
            '</article>'
        )

        tab_note = f"{rate_txt} match · low-fidelity" if low_fid else f"{rate_txt} view-unit match"
        tabs_html.append(
            f'<button class="v2-tab" type="button" role="tab" id="cause-tab-{E(prod)}" '
            f'aria-controls="cause-panel-{E(prod)}" aria-selected="{"true" if idx == 0 else "false"}">'
            f'{E(disp)}<span>{E(tab_note)}</span></button>'
        )

        fullrow_line = ""
        if compact_link and chat_loaded and isinstance(chat_loaded.get("deciders"), dict):
            wrs, whs, ris = [], [], []
            for slot in chat_loaded["deciders"].values():
                match_row = next((r for r in slot.get("rows") or [] if r.get("system") == prod), None)
                if match_row:
                    cell = match_row["cell"]
                    for arr, key in ((wrs, "wrong_commit"), (whs, "abstention"), (ris, "right_action")):
                        v = (cell.get(key) or {}).get("value")
                        if isinstance(v, (int, float)):
                            arr.append(100.0 * float(v))
            if wrs and whs and ris:
                def _rng(vs: list[float]) -> str:
                    lo, hi = min(vs), max(vs)
                    return f"{lo:.1f}%" if abs(hi - lo) < 0.05 else f"{lo:.1f}% to {hi:.1f}%"
                fullrow_line = (
                    '<div class="cause-fullrow" data-protocol="v2">'
                    f'<strong>{E(disp)} full row across 5 deciders:</strong> '
                    f'wrong {_rng(wrs)} · withheld {_rng(whs)} · right {_rng(ris)} · '
                    f'{_INGEST_LEFT_OUT[prod]} ingest-error cases left out · '
                    f'<a href="product-{_slug(prod)}.html">Product page</a> · '
                    '<a href="chat.html#chat-board">Open full 40-cell chat board</a></div>'
                )

        panels_html.append(
            f'<div class="v2-dpanel" id="cause-panel-{E(prod)}" role="tabpanel" aria-labelledby="cause-tab-{E(prod)}">'
            f'<h3 class="v2-dhead nojs-only">{E(disp)} cause split <span class="lab x">exploratory</span></h3>'
            + _cause_panel_inner(prod, disp, pdata, fullrow_line)
            + '</div>'
        )

    return (
        '<section class="sec" id="cause-split" aria-labelledby="cause-split-h" data-protocol="v2">'
        '<div class="sec-head"><h2 id="cause-split-h">Why memory products fail <span class="lab x">exploratory</span></h2>'
        '<span class="sub">Offline diagnostic over replayed stores and shared 1,000-token views across 300 chat cases. '
        'Numbers stay exploratory and always sit beside the full row.</span></div>'
        + _cause_legend_html()
        + f'<div class="cause-cards">{"".join(cards_html)}</div>'
        '<article class="v2-card v2-card-wide" data-tab-group="cause">'
        f'<div class="v2-tab-rail js-only"><div class="tablist" role="tablist" aria-label="Memory product">{"".join(tabs_html)}</div></div>'
        f'{"".join(panels_html)}'
        '</article></section>'
    )


def _limits_section(*, v2_only: bool = True, protocol: str = "v2", bundle: dict | None = None) -> str:
    """Honest limits rendered on the front page and the chat page."""
    proto_attr = protocol if protocol in ("v1", "v2", "v3") else "v2"
    if proto_attr == "v3":
        c3 = _s3_consts(bundle or {})
        fail_txt = " ".join(f["text"] for f in c3["failures"]) or "No product failed an ingest."
        ok_prod = _s3_join([label for sid, label in (("langmem", "LangMem"), ("mem0", "Mem0"), ("graphiti", "Graphiti")) if sid not in {f["id"] for f in c3["failures"]}])
        bullets = (
            (
                "One chat track only.",
                "Protocol v3 measures synthetic multi-session chat (chat_agent). Coding Agent runs are held. Frozen v1 account-review and archived Protocol v2 live on their archive pages.",
            ),
            (
                "Five deciders, three repeats.",
                f"All Study 3 numbers come from {c3['n_deciders']} validity-gated deciders across {c3['repeats']} repeats per case ({c3['raw_slots']} raw slots per case) and two fresh memory builds from empty stores and caches. Other models may read the same views differently.",
            ),
            (
                "Synthetic cases and code oracle.",
                f"All {c3['n_cases']} Study 3 cases (data/v3/chat_agent/table_cases.jsonl) come from a deterministic generator and deterministic code oracle, not production histories.",
            ),
            (
                "Ingest failures and adapter scope.",
                f"{ok_prod} failed no ingest on either build. {fail_txt} Graphiti runs under the e25 edge-facts-only adapter configuration.",
            ),
            (
                "Witness bounds and failed-ingest treatments.",
                "Stage 2 and Stage 3 provenance survival rates report the loose content-word witness bound. All three failed-ingest treatments (Complete cases, Empty-view, Counted-wrong) sit on the Study 3 page.",
            ),
        )
    else:
        track_note = (
            "Protocol v2 measures synthetic multi-session chat (chat_agent). Coding Agent runs are held. Frozen v1 account-review lives on the archive page."
            if v2_only
            else "Protocol v2 measures synthetic multi-session chat (chat_agent). Protocol v1 covers account review. Coding Agent sweeps are held."
        )
        cases_note = (
            "All 300 v2 chat cases come from a deterministic generator, not production histories."
            if v2_only
            else "All 300 v2 chat cases and all 300 v1 table cases come from deterministic generators, not production histories."
        )
        bullets = (
            ("One chat track only.", track_note),
            ("Five deciders.", "All v2 chat numbers come from the five deciders that passed the full-history validity gate. Other models may read the same views differently."),
            ("Synthetic cases.", cases_note),
            ("Ingest-error cases left out.", "Mem0 drops 2 cases and Graphiti drops 13 cases during ingestion out of 300. Those left-out counts sit on every row."),
            ("The cause split is exploratory.", "It replays dumped stores with rule-set buckets (By rule) and pattern matchers; Mem0 and LangMem splits are marked low-fidelity."),
        )
    items = "".join(f"<li><strong>{E(head)}</strong> {E(body)}</li>" for head, body in bullets)
    return (
        f'<section class="sec" id="limits" aria-labelledby="limits-h" data-protocol="{proto_attr}">'
        '<div class="sec-head"><h2 id="limits-h">What this does not show</h2>'
        f'<span class="sub">Scope and boundaries of the current {E(proto_attr)} chat benchmark.</span></div>'
        f'<div class="limits-box"><ul class="limits-list">{items}</ul></div>'
        '</section>'
    )


def _reproduce_section(*, v2: bool, root: Path | None = None, gate_id: str = "terms-repro", protocol: str | None = None) -> str:
    if protocol == "v3":
        cmds = (
            "uv run python scripts/check_v3_freeze.py",
            "bash paper_rebuild/rebuild.sh --all",
            "uv run bench quickstart --mock --accept-terms",
            "uv run bench site build --out site/dist --accept-terms",
            "uv run bench site serve --dir site/dist --port 8795 --accept-terms",
        )
        lead = "Every Study 3 claim traces to paper_rebuild/derived/study3-bundle.json and protocol/v3.json at $0 API spend."
        ptag = "v3"
    elif v2:
        cmds = (
            "uv run bench freeze --check --protocol protocol/v2.json --accept-terms",
            "uv run bench verify results/table/v2/chat_agent/haiku-5-5/bm25 --accept-terms",
            "uv run bench verdict results/table/v2/chat_agent/*/* --accept-terms",
            "uv run bench site build --out site/preview-v2 --accept-terms",
            "uv run bench site serve --port 8795 --accept-terms",
        )
        lead = "Every number on this page traces to shipped JSON packs under results/table/v2/chat_agent/."
        ptag = "v2"
    else:
        cmds = (
            "uv run bench freeze --check --protocol protocol/v1.json --accept-terms",
            "uv run bench verdict results/table/v1/day13-table-* --accept-terms",
            "uv run bench site build --out site/dist --accept-terms",
            "uv run bench site serve --port 8795 --accept-terms",
        )
        lead = "Every number on this page traces to shipped JSON packs under results/table/v1/."
        ptag = "v1"
    return (
        f'<section class="sec" id="reproduce" aria-labelledby="repro-h" data-protocol="{ptag}">'
        '<div class="sec-head"><h2 id="repro-h">Reproduce this table</h2>'
        '<span class="sub">Zero API calls required to verify hashes, rescore metrics, and rebuild pages locally.</span></div>'
        f'<div class="repro-box"><p>{E(lead)}</p>'
        + _terms_gate_box(root, gate_id, "Terms notice (tick before copying commands)")
        + "".join(_job(c, gate_id=gate_id) for c in cmds)
        + '</div></section>'
    )


TOY_ADAPTER_CODE = """from __future__ import annotations
from collections.abc import Sequence
from memory_bench.adapters.base import MemoryAdapter, Record, Retrieved

class ToyKeywordAdapter(MemoryAdapter):
    name = "toy_keyword"
    product_version = "0.1.0"
    config_label = "default"
    reference = False
    needs_proxy = False

    def __init__(self) -> None:
        self._order: list[str] = []
        self._docs: dict[str, str] = {}

    def reset(self, namespace: str) -> None:
        self._order, self._docs = [], {}

    def ingest(self, records: Sequence[Record]) -> None:
        for r in records:
            self._order.append(r.id)
            self._docs[r.id] = r.text

    def retrieve(self, query: str, budget_tokens: int) -> Retrieved:
        terms = {w.strip(".,?!:;").lower() for w in query.split() if w.strip(".,?!:;")}
        rank = {rid: i for i, rid in enumerate(self._order)}
        scored = [(sum(1 for t in terms if t in self._docs[r].lower()), rank[r], r) for r in self._order]
        hits = sorted([x for x in scored if x[0] > 0], key=lambda x: (-x[0], x[1]))
        chosen = sorted([rid for _, _, rid in hits[:25]], key=rank.__getitem__)
        units = [self._docs[rid] for rid in chosen]
        return Retrieved(text="\\n".join(units), record_ids=chosen, units=units)

    def close(self) -> None:
        self._order, self._docs = [], {}"""


def _submit_steps_html(root: Path | None = None) -> str:
    gate_id = "terms-submit"
    s1 = _terms_gate_box(root, gate_id, "Terms notice (tick before copying install or run commands)") + _job("uv sync", gate_id=gate_id) + _job("uv run bench quickstart --mock --accept-terms", gate_id=gate_id)
    s2 = (
        '<p>Register a 4-method adapter (<code>reset</code>, <code>ingest</code>, <code>retrieve</code>, <code>close</code>) under <code>src/memory_bench/adapters/</code> (with optional JSON config under <code>configs/adapters/</code>) without editing <code>protocol/</code>.</p>'
        '<div class="code-block"><div class="code-head"><span>src/memory_bench/adapters/toy_keyword.py</span>'
        + _copy_btn(TOY_ADAPTER_CODE, "Copy adapter")
        + f'</div><pre><code>{E(TOY_ADAPTER_CODE)}</code></pre></div>'
    )
    s3 = (
        _job("uv run bench run --mock --cases data/v3/chat_agent/table_cases.jsonl --n 20 --adapters bm25 --budgets 1000 --repeats 1 --out runs/smoke-mock --accept-terms", gate_id=gate_id)
        + _job("uv run bench dryrun --cases data/v3/chat_agent/table_cases.jsonl --decider configs/v3/deciders/haiku-5-5.json --adapters configs/adapters/mem0-k25.json --budgets 1000 --repeats 3 --accept-terms", gate_id=gate_id)
        + _job("uv run bench submit pack runs/my-run --out submissions --exploratory --accept-terms", gate_id=gate_id)
        + _job("uv run bench verify submissions/<system>/<date>-<slug> --accept-terms", gate_id=gate_id)
    )
    s4 = (
        _job("uv run bench site build --out site/dist --accept-terms", gate_id=gate_id)
        + _job("uv run bench site serve --dir site/dist --port 8795 --accept-terms", gate_id=gate_id)
    )
    cards = (
        ("Step 1: Install and check (zero cost)", s1),
        ("Step 2: Write the worked toy adapter", s2),
        ("Step 3: Smoke test, pack exploratory, and verify", s3),
        ("Step 4: Preview locally and open a pull request", s4),
    )
    body = "".join(f'<article class="step-card"><h3>{E(t)}</h3>{c}</article>' for t, c in cards)
    return f'<h2>Four-step worked submission</h2><div class="step-list">{body}</div>'


def _method_study3_note(proto_v3: dict) -> str:
    """The opening note of the method page while Study 3 is the current study. The hash is read from protocol/v3.json."""
    sha8 = str(proto_v3.get("protocol_sha256") or "")[:8]
    return (
        '<div class="pending" role="note" id="study3-current"><strong>Current study: Study 3</strong>'
        '<span>Study 3 is the current registered study. It runs under protocol v3. '
        f'The file <code>protocol/v3.json</code> freezes it and its hash starts <code>{E(sha8)}</code>. '
        'Study 3 keeps the design of version 2 and corrects its case generator. '
        'Its results are on the <a href="study3.html">Study 3 page</a>. '
        'The method text below describes version 2 and version 1. Both are archived.</span></div>'
    )


def _method_prose(root: Path, *, proto_v3: dict | None = None) -> str:
    """The method page body. With `proto_v3` the page opens with the Study 3 note. The copy below it is the archive:
    site/copy/method.md labels the version 2 run and version 1 under their own headings."""
    return (
        (_method_study3_note(proto_v3) if proto_v3 else "")
        + _copy_block(root, COPY["method.html"])
        + f'<section id="limits">{_copy_block(root, COPY["limits"])}</section>'
        + '<section id="licence"><h2>Licence</h2>'
        '<p>Benchmark code is licensed under Apache-2.0 (<code>LICENSE</code>). '
        'Released synthetic cases and metric pack files are licensed under CC BY 4.0 (<code>LICENSE-DATA</code>). '
        'See <a href="legal.html">Legal notice</a> and <a href="terms.html">Terms of use</a>.</p></section>'
        + '<section id="citation"><h2>Citation</h2>'
        # The entry cites the release that holds the Study 3 results. CITATION.cff moves on with each release,
        # so the page names no number for it.
        '<p>The entry below cites release <code>3.0.0</code> of <code>2026-12-16</code>. The Study 3 results use that release. '
        'The file <code>CITATION.cff</code> in the repository names the newest release.</p>'
        '<div class="code-block"><div class="code-head"><span>BibTeX</span>'
        + _copy_btn(BIBTEX_ENTRY, "Copy BibTeX")
        # The block scrolls sideways on a narrow screen, so a keyboard user must be able to focus it.
        + f'</div><pre tabindex="0" role="region" aria-label="BibTeX entry"><code>{E(BIBTEX_ENTRY)}</code></pre></div></section>'
    )


def _v2_product_pages(
    root: Path,
    chat_loaded: dict,
    cause_data: dict[str, dict] | None,
    proto: dict,
    proto_v2: dict | None,
    built_at: str,
    *,
    site_url: str = "https://hercyna.org",
    asset_refs: dict[str, str] | None = None,
    newsletter_action: str | None = None,
    analytics_src: str | None = None,
) -> dict[str, str]:
    excused_cfg = _json(root / "configs" / "v2" / "excused_ingest_errors.json") or {}
    excused_sys = excused_cfg.get("systems") or {}
    sep = chat_loaded.get("separation") or {}
    pairs = [(str(p["pair"]), str(p["direction"])) for p in (sep.get("separating_pairs") or [])]
    lo_members = {p.partition(" | ")[0] if d == "a_lower" else p.partition(" | ")[2] for p, d in pairs}
    hi_members = {p.partition(" | ")[2] if d == "a_lower" else p.partition(" | ")[0] for p, d in pairs}

    deciders = chat_loaded["deciders"]
    sys_order: list[str] = []
    for slot in deciders.values():
        for row in slot["rows"]:
            if row["system"] not in sys_order:
                sys_order.append(row["system"])

    pages: dict[str, str] = {}
    base_url = site_url.rstrip("/")
    for sys_name in sys_order:
        disp = DISPLAY.get(sys_name, sys_name)
        slug_name = _slug(sys_name)
        rows_across = []
        for did, slot in sorted(deciders.items()):
            match = next((r for r in slot["rows"] if r["system"] == sys_name), None)
            if match is not None:
                rows_across.append((did, slot, match))
        if not rows_across:
            continue
        sample = rows_across[0][2]
        cname_short = f"{sys_name}/{sample['config_label']}"
        exc_list = list(excused_sys.get(cname_short) or [])
        trs: list[str] = []
        for ridx, (did, slot, row) in enumerate(rows_across):
            if row["base"]:
                badge = '<span class="rank-tag unranked">baseline</span>'
                show_split = False
            elif row.get("over_excused_limit"):
                badge = '<span class="rank-tag unranked">unranked (&gt;5% excused)</span>'
                show_split = False
            elif row["cname"] in lo_members and row["cname"] not in hi_members:
                badge = '<span class="rank-tag">Lower wrong action</span>'
                show_split = True
            elif row["cname"] in hi_members:
                badge = '<span class="rank-tag r2">Higher wrong action</span>'
                show_split = True
            else:
                badge = '<span class="rank-tag unranked">not separated</span>'
                show_split = False
            fl = slot.get("floor") or {}
            fl_w = (_rate(fl.get("wrong_commit")) or {}).get("t", "n/a")
            trs.append(
                _v2_full_row_tr(
                    row,
                    rank_badge=badge,
                    extra_meta=f"floor wrong {fl_w}",
                    show_split=show_split,
                    row_idx=ridx,
                    link_product=False,
                    sys_cell_text=did,
                )
            )

        kind_lbl = "Algorithmic baseline" if sample["base"] else "Memory product"
        meta_strip = (
            '<div class="prod-meta-strip" data-protocol="v2">'
            f'<span class="lab">{E(kind_lbl)}</span>'
            f'<span class="lab x">exploratory</span>'
            f'<span>Config: <code>{E(sample["config"])}</code></span>'
            f'<span>Left-out cases: <b>{len(exc_list)}</b> of 300</span>'
            '<a class="more" href="chat.html#chat-board">Back to 40-cell table</a></div>'
        )
        table_html = (
            '<section class="sec" id="product-rows" aria-labelledby="prod-rows-h" data-protocol="v2">'
            '<div class="sec-head"><h2 id="prod-rows-h">Results across all gate-passing deciders</h2>'
            '<span class="sub">Click any rate or count to open the underlying JSON pack.</span></div>'
            '<div class="v2-full-wrap"><table class="v2-full-tbl" data-protocol="v2">'
            '<thead><tr class="tbl-cols">'
            '<th scope="col">Decider</th>'
            '<th scope="col">Right · withheld · wrong share</th>'
            '<th scope="col" class="r">Wrong action</th>'
            '<th scope="col" class="r">Withheld action</th>'
            '<th scope="col" class="r">Right action</th>'
            '<th scope="col" class="r">Ingest-error cases left out</th>'
            f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div></section>'
        )
        if cause_data and sys_name in cause_data:
            cause_block = (
                '<section class="sec" id="product-causes" aria-labelledby="prod-cause-h" data-protocol="v2">'
                '<div class="sec-head"><h2 id="prod-cause-h">Cause split <span class="lab x">exploratory</span></h2>'
                f'<span class="sub">{E(_CAUSE_SENTENCES[sys_name])}</span></div>'
                + _cause_legend_html()
                + _cause_panel_inner(sys_name, disp, cause_data[sys_name])
                + '</section>'
            )
        else:
            cause_block = (
                '<section class="sec" id="product-causes" aria-labelledby="prod-cause-h" data-protocol="v2">'
                '<div class="sec-head"><h2 id="prod-cause-h">Cause split</h2>'
                '<span class="sub">Offline store-replay diagnostic applies to product adapters only.</span></div>'
                '<div class="limits-box"><p>This system is an algorithmic baseline without an external store or '
                'LLM extractor dump.</p></div></section>'
            )

        if exc_list:
            err_hint = " (JSONDecodeError)" if sys_name == "graphiti" else (" (AttributeError)" if sys_name == "mem0" else "")
            lis = "".join(f'<li><code>{E(cid)}</code></li>' for cid in exc_list)
            exc_body = (
                f'<p><b>{len(exc_list)}</b> of 300 cases failed ingestion{E(err_hint)} and are frozen in '
                '<a href="packs/v2/excused_ingest_errors.json">configs/v2/excused_ingest_errors.json</a> '
                'within the hard 5.0% cap.</p>'
                f'<ul class="excused-list">{lis}</ul>'
            )
        else:
            exc_body = '<p><b>0</b> of 300 cases omitted for ingest errors. Verified against <a href="packs/v2/excused_ingest_errors.json">configs/v2/excused_ingest_errors.json</a>.</p>'
        exc_block = (
            '<section class="sec" id="product-excused" aria-labelledby="prod-exc-h" data-protocol="v2">'
            '<div class="sec-head"><h2 id="prod-exc-h">Left-out ingest-error cases</h2>'
            '<span class="sub">Excluded from decision rates and shown beside every row.</span></div>'
            f'<div class="limits-box">{exc_body}</div></section>'
        )

        fname = f"product-{slug_name}.html"
        badge_md = f"[![Hercyna v2: Evaluated {disp}]({base_url}/badge/{slug_name}.svg)]({base_url}/v2/{fname})"
        badge_block = (
            '<section class="sec" id="product-badge" aria-labelledby="prod-badge-h" data-protocol="v2">'
            '<div class="sec-head"><h2 id="prod-badge-h">Embeddable participation badge</h2>'
            '<span class="sub">Links to this full evaluation page, never to a single score.</span></div>'
            '<div class="badge-box">'
            f'<div class="badge-preview"><img src="badge/{E(slug_name)}.svg" alt="Evaluated on Hercyna v2: {E(disp)}" width="290" height="22">'
            '<span>Neutral protocol badge only; implies no certification or endorsement.</span></div>'
            '<div class="code-block"><div class="code-head"><span>Markdown</span>'
            + _copy_btn(badge_md, "Copy badge Markdown", "btn")
            + f'</div><pre><code>{E(badge_md)}</code></pre></div></div></section>'
        )
        s3_notice = (
            '<div class="pending" role="note"><strong>Study 3 update (P1 failed)</strong>'
            '<span>Archived Protocol v2 exploratory page. In preregistered Study 3 across two fresh builds, '
            'P1 failed: Graphiti did not take fewer wrong actions than Mem0 on either build. '
            'The rates and the separation results are on the <a href="study3.html">Study 3 page</a>.</span></div>'
            if sys_name in ("graphiti", "mem0", "langmem")
            else ""
        )
        main_html = (
            f'<div class="doc"><h1>{E(disp)}</h1>'
            + s3_notice
            + meta_strip
            + table_html
            + cause_block
            + exc_block
            + badge_block
            + _reproduce_section(v2=True, root=root, gate_id=f"terms-{slug_name}")
            + '</div>'
        )
        pages[fname] = _page(
            disp,
            fname,
            main_html,
            proto,
            built_at,
            proto_v2=proto_v2,
            proto_tag="v2",
            show_seed=True,
            asset_refs=asset_refs,
            site_url=base_url,
            canonical_path=fname,
            og_image="og/chat.png",
            description=f"{disp} multi-session decision evaluation under Hercyna Protocol v2 across 5 deciders and 300 cases.",
            newsletter_action=newsletter_action,
            analytics_src=analytics_src,
            root=root,
        )
    return pages


def _copy_packs(
    root: Path,
    out: Path,
    sources: list[dict],
    chat_loaded: dict | None,
    proto_v2: dict | None,
) -> dict[str, int]:
    """Copy text-free JSON artifacts into <out>/packs/ so every number links to a verifiable file."""
    sizes: dict[str, int] = {}
    packs_dir = out / "packs"
    for src in sources:
        sfile = src["dir"] / "summary.json"
        if sfile.is_file():
            dst = packs_dir / "v1" / _slug(str(src["id"])) / "summary.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sfile, dst)
            sizes[str(dst.relative_to(out).as_posix())] = dst.stat().st_size

    pv1 = root / "protocol" / "v1.json"
    if pv1.is_file():
        dst = packs_dir / "v1" / "protocol-v1.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pv1, dst)
        sizes[str(dst.relative_to(out).as_posix())] = dst.stat().st_size

    if chat_loaded:
        for rdir in chat_loaded.get("run_dirs") or []:
            did = rdir.parent.name
            sys_slug = rdir.name
            for fname in ("summary.json", "manifest.json", "health.json"):
                fp = rdir / fname
                if fp.is_file():
                    dst = packs_dir / "v2" / "chat_agent" / did / sys_slug / fname
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(fp, dst)
                    sizes[str(dst.relative_to(out).as_posix())] = dst.stat().st_size

    if proto_v2 is not None:
        pv2 = root / "protocol" / "v2.json"
        if pv2.is_file():
            dst = packs_dir / "v2" / "protocol-v2.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pv2, dst)
            sizes[str(dst.relative_to(out).as_posix())] = dst.stat().st_size

    pv3 = root / "protocol" / "v3.json"
    if pv3.is_file():
        dst = packs_dir / "protocol-v3.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pv3, dst)
        sizes[str(dst.relative_to(out).as_posix())] = dst.stat().st_size

    exc_p = root / "configs" / "v2" / "excused_ingest_errors.json"
    if exc_p.is_file():
        dst = packs_dir / "v2" / "excused_ingest_errors.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exc_p, dst)
        sizes[str(dst.relative_to(out).as_posix())] = dst.stat().st_size
    return sizes


def _chat_page(root: Path, loaded: dict | None = None) -> str:
    proto_v2 = _json(root / "protocol" / "v2.json") or {}
    sha8 = str(proto_v2.get("protocol_sha256") or "")[:8]
    proto_note = f"Protocol v2 frozen ({sha8}). " if sha8 else ""
    if loaded is None:
        loaded = _load_v2_chat_table(root)
    cards = [
        (
            "Multi-Session Blind-Adapter Evaluation",
            "Longitudinal user histories (55 to 190 turns) tested at 1,000 and 4,000 view tokens against the untruncated full-history floor.",
            [
                "Measures right action, withheld action, and wrong action side by side",
                "Stratified temporal half-life across near, middle, and far override lag buckets",
                "Dual-ingest variance study isolates ingestion drift from decider repeat variance",
            ],
        ),
        (
            "Shared Extractor Gate Discipline",
            "Every shared memory-side extractor must pass the full-history validity gate before table runs.",
            [
                "View-audit seal verifies zero failed memory-side calls inside stored view windows",
                "Asymmetric conflict cases check whether returning one of two constraints induces wrong action",
            ],
        ),
    ]
    card_html = "".join(
        '<article class="v2-card">'
        f'<h3>{E(head)}</h3><p>{E(desc)}</p>'
        + ("<ul>" + "".join(f"<li>{E(item)}</li>" for item in items) + "</ul>" if items else "")
        + "</article>"
        for head, desc, items in cards
    )
    if loaded:
        n_decs = len(loaded["deciders"])
        banner = (
            '<div class="pending" role="note"><strong>Study 3 update (Protocol v3)</strong>'
            '<span>The exploratory v2 Graphiti vs Mem0 wrong-action separation did not hold in preregistered Study 3 (P1 failed on both builds). '
            'Open the <a href="study3.html">Study 3 page (Protocol v3)</a> for the current preregistered results.</span></div>'
            '<div class="pending" role="note"><strong>exploratory preview</strong>'
            f'<span>{E(proto_note)}40-cell Chat Agent Mode A sweep complete across {n_decs} gate-passing deciders '
            'and 8 memory systems (budget 1,000 tokens). Every table on this page remains exploratory until '
            'accepted for release. Archived v1 account-review tables live on <a href="v1.html">v1 archive</a>.</span></div>'
        )
        banner += ('<div class="pending" role="note" id="shared-memory-side"><strong>Shared memory-side model</strong>'
                   f'<span>{E("All three memory products build memories with the same memory-side model, DeepSeek V4.1 Flash and the bge-m3 embedder. DeepSeek V4.1 Flash is one of five deciders and its rows read memories written by its own model. Leaving out its rows moves every right, wrong and withheld range by at most 0.2 points. Note: the exploratory v2 Graphiti vs Mem0 wrong-action separation did not hold in preregistered Study 3 (P1 failed on both fresh builds).")}</span></div>')
        stem = f"hercyna-v2-chat-{sha8}" if sha8 else "hercyna-v2-chat"
        data_bar = (
            '<div class="data-bar" id="chat-downloads" data-protocol="v2">'
            '<div><strong>Download the 40-cell table</strong> '
            '<span>CSV &amp; JSON stamped with protocol hash · Experimental results. See <a href="terms.html">TERMS</a>.</span></div>'
            '<div class="data-bar-btns">'
            f'<a class="btn" href="data/{E(stem)}.csv" download>Download CSV</a>'
            f'<a class="btn" href="data/{E(stem)}.json" download>Download JSON</a>'
            + _copy_btn(BIBTEX_ENTRY, "Copy BibTeX", "btn")
            + '</div></div>'
        )
        tables_html = data_bar + _v2_ranked_pairs_section(loaded) + _v2_chat_board_section(loaded)
        inst_sub = "Fixed row order, labelled exploratory, with uniform 95% paired-bootstrap intervals."
    else:
        banner = (
            '<div class="pending" role="note"><strong>exploratory preview</strong>'
            f'<span>{E(proto_note)}No mock dry-run numbers or frozen v2 table results are published here yet; '
            'exploratory instruments populate only after verified table runs are reviewed. '
            'Archived v1 account-review tables live on <a href="v1.html">v1 archive</a>.</span></div>'
        )
        tables_html = ""
        inst_sub = "Fixed row order, labelled exploratory, with zero mock or table numbers and no printed order."
    return (
        '<div class="doc">'
        '<h1>Chat Agent Track</h1>'
        + banner
        + tables_html
        + _v2_cause_split_section(root, loaded, compact_link=False)
        + _reproduce_section(v2=True, root=root, gate_id="terms-chat-repro")
        + _limits_section(v2_only=True)
        + _chat_dev_anatomy(root)
        + '<section class="sec" id="chat-instruments" aria-labelledby="chat-inst-h"><div class="sec-head">'
        '<h2 id="chat-inst-h">Registered exploratory instruments</h2>'
        f'<span class="sub">{E(inst_sub)}</span></div>'
        + _chat_dryrun_instruments(root, loaded)
        + '</section>'
        '<section class="sec" aria-labelledby="v2-modes-h"><div class="sec-head">'
        '<h2 id="v2-modes-h">Evaluation design</h2>'
        '<span class="sub">Multi-session decision continuity across overrides, expiry, guards, and conflicting constraints.</span></div>'
        f'<div class="v2-grid">{card_html}</div></section>'
        '<p class="mt-14"><a class="more" href="index.html#board">Return to the Board</a> · <a class="more" href="study3.html">Study 3</a></p>'
        '</div>'
    )


def _v1_archive_page(
    sources: list[dict],
    deciders: dict[str, dict],
    verdict: dict | None,
    vals: dict,
    proto: dict,
    media: set[str],
    root: Path | None = None,
) -> str:
    """Archived Protocol v1 account-review board (strictly zero v2 content)."""
    banner = (
        '<div class="pending" role="note" data-protocol="v1"><strong>v1 archive: account review</strong>'
        '<span>Frozen Protocol v1 account-review benchmark (single-session entity state, table seed 1283645051). '
        'Multi-session chat results lead on the <a href="index.html#board">main Board</a> and <a href="study3.html">Study 3</a>.</span></div>'
    )
    return (
        banner
        + _hero(vals, has_v2_chat=False, root=root)
        + _kpis(deciders, verdict, vals)
        + _board(sources, deciders, verdict, vals)
        + _reproduce_section(v2=False, root=root, gate_id="terms-v1-repro")
        + _how(deciders, vals, media)
        + _anatomy()
        + _method_submit(proto, protocol="v1")
    )


def _markdown_legal_page(root: Path, md_filename: str, fallback_title: str, *, protocol: str = "v2") -> str:
    """Render TERMS.md, LEGAL.md, or PRIVACY.md verbatim from repo root (single source of truth)."""
    ptag = protocol if protocol in ("v1", "v2", "v3") else "v2"
    p = root / md_filename
    if p.is_file():
        raw = p.read_text(encoding="utf-8")
        # Rewrite local repo doc refs into live site or repository links so internal link audits never break
        repl = {
            "(corrections.html)": "(corrections.html)",
            "(TERMS.md)": "(terms.html)",
            "(LEGAL.md)": "(legal.html)",
            "(PRIVACY.md)": "(privacy.html)",
            "(.github/ISSUE_TEMPLATE/correction_request.md)": "(https://github.com/hercyna/hercyna/issues/new?template=correction_request.md)",
        }
        for k, v in repl.items():
            raw = raw.replace(k, v)
        body = mdlite.render(raw)
        return f'<div class="doc" data-protocol="{ptag}">{body}</div>'
    return f'<div class="doc" data-protocol="{ptag}"><h1>{E(fallback_title)}</h1><p>Document pending.</p></div>'


def _changelog_page(root: Path, *, protocol: str = "v2") -> str:
    ptag = protocol if protocol in ("v1", "v2", "v3") else "v2"
    entries = assets_gen.parse_changelog_entries(root / "CHANGELOG.md")
    blocks: list[str] = []
    for ent in entries:
        ver = ent["version"]
        slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", ver).strip("-")
        note_html = f'<p>{mdlite.inline(ent["note"])}</p>' if ent.get("note") else ""
        secs_html = ""
        for sec in ent.get("sections") or []:
            lis = "".join(f"<li>{mdlite.inline(item)}</li>" for item in sec["items"])
            secs_html += f'<h3>{E(sec["heading"])}</h3><ul>{lis}</ul>'
        blocks.append(
            f'<article class="step-card" id="{E(slug)}">'
            f'<h2>{E(ver)} <span class="mono">({E(ent["date"])})</span></h2>'
            f'{note_html}{secs_html}</article>'
        )
    if not blocks:
        blocks.append('<p>No changelog entries recorded yet.</p>')
    return (
        f'<div class="doc" data-protocol="{ptag}">'
        '<h1>Release Notes and Changelog</h1>'
        '<div class="pending" role="note"><strong>feeds</strong>'
        '<span>Experimental results. See <a href="terms.html">Terms</a>. '
        'Subscribe directly via the <a href="feed.xml">Atom feed (feed.xml)</a>.</span></div>'
        f'<div class="step-list">{"".join(blocks)}</div>'
        '</div>'
    )


def _corrections_page(*, protocol: str = "v2", hashes: dict[str, str]) -> str:
    """`hashes` maps a protocol version to the first 8 characters of the hash of its protocol file as it is today."""
    ptag = protocol if protocol in ("v1", "v2", "v3") else "v2"
    codes = [f"<code>{E(v)} {E(hashes[v])}</code>" for v in ("v3", "v2", "v1") if hashes.get(v)]
    hash_list = (", ".join(codes[:-1]) + ", or " + codes[-1]) if len(codes) > 2 else " or ".join(codes)
    hash_note = f" ({hash_list})" if codes else ""
    issue_url = "https://github.com/hercyna/hercyna/issues/new?template=correction_request.md"
    return (
        f'<div class="doc" data-protocol="{ptag}">'
        '<h1>Corrections and Right of Reply</h1>'
        '<div class="pending" role="note"><strong>public log</strong>'
        '<span>Every verified factual error, packaging defect, or maintainer rerun is published here with protocol hashes.</span></div>'
        '<section class="sec" aria-labelledby="corr-proc-h"><div class="sec-head">'
        '<h2 id="corr-proc-h">How to request a correction or rerun</h2>'
        '<span class="sub">Applies to all benchmark results under Terms point 6.</span></div>'
        '<div class="limits-box"><ol class="terms-list">'
        f'<li><strong>Open a request:</strong> Submit the <a href="{E(issue_url)}" rel="noopener">correction request template</a> naming the product, protocol hash{hash_note}, and affected metric or file.</li>'
        '<li><strong>Attach verification (if submitting a rerun):</strong> Pack only text-free run artifacts verified cleanly with <code>bench verify</code>.</li>'
        '<li><strong>Response target:</strong> Maintainers aim to acknowledge correction requests within <strong>5 business days</strong> and publish a confirmed determination or updated exploratory row within <strong>15 business days</strong>.</li>'
        '<li><strong>Cache hygiene:</strong> Built HTML and pack JSON responses serve <code>max-age=300, must-revalidate</code> so verified corrections replace prior pages without stale caching.</li>'
        '</ol></div></section>'
        '<section class="sec" aria-labelledby="corr-log-h"><div class="sec-head">'
        '<h2 id="corr-log-h">Public Corrections Log</h2>'
        '<span class="sub">Empty at launch. New corrections append newest-first.</span></div>'
        f'<div class="v2-tbl-wrap"><table class="doc-table" data-protocol="{ptag}">'
        '<thead><tr><th scope="col">Date</th><th scope="col">Protocol</th><th scope="col">Product / Cell</th><th scope="col">Summary</th><th scope="col">Reference</th></tr></thead>'
        '<tbody><tr><td colspan="5">Zero corrections logged at launch.</td></tr></tbody>'
        '</table></div></section></div>'
    )


def _not_found_page(*, protocol: str = "v2") -> str:
    ptag = protocol if protocol in ("v1", "v2", "v3") else "v2"
    return (
        f'<div class="doc" data-protocol="{ptag}">'
        '<div class="err-hero">'
        '<h1>404 - Page not found</h1>'
        '<p>This route does not match any released Hercyna benchmark page or artifact.</p>'
        '<p><a class="btn solid" href="index.html">Go to Board</a> '
        '<a class="btn" href="study3.html">Study 3</a> '
        '<a class="btn" href="chat.html">Chat v2 table</a> '
        '<a class="btn" href="v1.html">v1 archive</a></p>'
        '</div></div>'
    )


def _apply_v2_prefix(html_text: str) -> str:
    """Adapt root-relative asset and cross-page links inside `/v2/` permalinks."""
    root_targets = (
        "assets/",
        "fonts/",
        "media/",
        "packs/",
        "badge/",
        "data/",
        "og/",
        "feed.xml",
        "favicon.ico",
        "favicon.svg",
        "favicon-32x32.png",
        "apple-touch-icon.png",
        "study3.html",
        "v1.html",
        "terms.html",
        "privacy.html",
        "legal.html",
        "why.html",
        "about.html",
    )

    def _sub_attr(m: re.Match[str]) -> str:
        attr, val = m.group(1), m.group(2)
        if any(val.startswith(t) for t in root_targets):
            return f'{attr}="../{val}"'
        return m.group(0)

    return re.sub(r'\b(href|src|poster)="([^"]+)"', _sub_attr, html_text)


_STUDY3_SYSTEMS = (
    ("full", "Full History", "floor", "Full-history floor"),
    ("bm25", "BM25", "baseline", "Verbatim and boundary baselines"),
    ("dense_raw", "Dense Raw", "baseline", "Verbatim and boundary baselines"),
    ("empty", "Empty", "baseline", "Verbatim and boundary baselines"),
    ("hybrid_bm25_dense", "Hybrid BM25+Dense", "baseline", "Verbatim and boundary baselines"),
    ("recent", "Recent", "baseline", "Verbatim and boundary baselines"),
    ("graphiti", "Graphiti", "product", "Memory products"),
    ("langmem", "LangMem", "product", "Memory products"),
    ("mem0", "Mem0", "product", "Memory products"),
)

_STUDY3_DECIDER_LABELS = {
    "haiku-5-5": "Haiku 5.5",
    "opencode-deepseek-v4.1-flash": "DeepSeek v4.1 Flash",
    "opencode-glm-5.3-flash": "GLM 5.3 Flash",
    "opencode-minimax-m3": "MiniMax M3",
    "opencode-qwen3.8-flash": "Qwen 3.8 Flash",
}

_STUDY3_STAGE_LABELS = {
    "witness_intact": "Intact witness",
    "ingest_failure": "Ingest failure",
    "pre_cut_provenance_loss": "Pre-cut provenance loss",
    "budget_cut_truncation_loss": "1,000-token cut loss",
    "intact_witness_decision_error": "Intact-witness conflict error",
}

_STUDY3_PRODUCT_META = {
    "mem0": ("mem0ai 2.2.1 · k25 · DS V4.1F", "mem0ai 2.2.1 · k25 · DeepSeek V4.1 Flash + bge-m3"),
    "langmem": ("langmem 0.0.30 · c25 · DS V4.1F", "langmem 0.0.30 · c25 · DeepSeek V4.1 Flash + bge-m3"),
    "graphiti": ("graphiti-core 0.31.2 · e25 · edge-facts-only", "graphiti-core 0.31.2 · e25 · DeepSeek V4.1 Flash + bge-m3 · edge-facts-only"),
}

def _s3_ledger(bundle: dict) -> dict[str, str]:
    """Ledger lookup: claim key to its printed value. Every Study 3 number on the static pages comes from here
    or from the bundle. A missing key prints as n/a."""
    return {str(c.get("key")): str(c.get("value")) for c in (bundle.get("claims") or []) if isinstance(c, dict)}


def _s3_num(text: str) -> float | None:
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        return None


def _s3_consts(bundle: dict) -> dict:
    """Study 3 constants for page copy, read from the ledger and the bundle (the static twin of the portal's
    studyConstants). No arithmetic on results."""
    led = _s3_ledger(bundle)

    def g(key: str) -> str:
        return led.get(key, "n/a")

    meta = bundle.get("meta") or {}
    preds = [p for p in (bundle.get("predictions") or []) if isinstance(p, dict)]
    held_ids = sorted(str(p.get("id")) for p in preds if p.get("holds_both_builds") is True)
    failed_ids = sorted(str(p.get("id")) for p in preds if p.get("holds_both_builds") is not True)
    np1, np2 = g("s3.R.v3primary.npairs"), g("s3.b2.R.v3primary.npairs")
    prod_wrong = [g(f"s3.rate.{sid}.wrong") for sid in ("mem0", "langmem", "graphiti")]
    known = sorted((v for v in prod_wrong if _s3_num(v) is not None), key=lambda v: _s3_num(v) or 0.0)
    n_cases = g("s3.proto.ncases")
    failures = []
    for sid, label in (("graphiti", "Graphiti"), ("langmem", "LangMem"), ("mem0", "Mem0")):
        f1, f2 = g(f"s3.fail.{sid}.n"), g(f"s3.b2.fail.{sid}.n")
        if f1 in ("0", "n/a") and f2 in ("0", "n/a"):
            continue
        ov = led.get(f"s3.b2.fail.{sid}.overlap")
        failures.append({
            "id": sid, "label": label, "b1": f1, "b2": f2, "both": ov,
            "text": f"{label}: {f1} of {n_cases} failed in Build 1 and {f2} of {n_cases} in Build 2"
            + (f", {ov} in both." if ov is not None else "."),
        })
    held_n = meta.get("predictions_holding_both_builds")
    total_n = meta.get("predictions_total")
    prefix_len = max((len(str(c.get("sha256_prefix") or "")) for c in (bundle.get("claims") or []) if isinstance(c, dict)), default=0)
    return {
        "n_cases": n_cases,
        "n_deciders": str(meta.get("n_deciders") if meta.get("n_deciders") is not None else "n/a"),
        "repeats": g("s3.proto.repeats"),
        "budget": g("s3.proto.budget"),
        "n_systems": g("s3.proto.nsystems"),
        "fail_thr": g("s3.proto.failthr"),
        "pairs": np1 if np1 == np2 else f"{np1} on Build 1, {np2} on Build 2",
        "held_ids": held_ids,
        "failed_ids": failed_ids,
        "held_n": "n/a" if held_n is None else str(held_n),
        "total_n": "n/a" if total_n is None else str(total_n),
        "floor_wrong": g("s3.rate.full.wrong"),
        "empty_right": g("s3.rate.empty.right"),
        "per_family": g("s3.const.perfamily"),
        "raw_slots": g("s3.const.rawslots"),
        "v2_pair": f"{g('s3.rate.graphiti.wrong')} vs {g('s3.rate.mem0.wrong')} B1, {g('s3.b2.rate.graphiti.wrong')} vs {g('s3.b2.rate.mem0.wrong')} B2",
        "prov_note": f"; {g('s3.P2.cc.right.mem0')} on the {g('s3.const.common287')} common complete cases used for P2",
        "wrong_range": f"{known[0]} to {known[-1]}" if known else "n/a",
        "failures": failures,
        "spend": g("s3.spend.audit.grand"),
        "mem0_qaok_actbad": g("s3.addon.a.mem0.qaok_actbad"),
        "mem0_wrong": g("s3.rate.mem0.wrong"),
        "prefix_len": str(prefix_len),
    }


def _s3_join(ids: list[str]) -> str:
    if not ids:
        return "none"
    return ids[0] if len(ids) == 1 else ", ".join(ids[:-1]) + " and " + ids[-1]


RULE_TEXT = "two products separate only when the adjusted paired test passes on every decider, in the same direction"


_STUDY3_CSS = """
@font-face{font-family:"Newsreader";font-style:normal;font-weight:200 800;font-display:swap;src:url("../fonts/newsreader-latin.woff2") format("woff2");}
@font-face{font-family:"IBM Plex Sans";font-style:normal;font-weight:400;font-display:swap;src:url("../fonts/ibm-plex-sans-regular-latin1.woff2") format("woff2");}
@font-face{font-family:"IBM Plex Sans";font-style:normal;font-weight:600;font-display:swap;src:url("../fonts/ibm-plex-sans-semibold-latin1.woff2") format("woff2");}
@font-face{font-family:"JetBrains Mono";font-style:normal;font-weight:400 800;font-display:swap;src:url("../fonts/jetbrains-mono-latin.woff2") format("woff2");}
:root,html[data-theme="light"]{color-scheme:light;--bg:#f7f6f2;--paper:#efece5;--surface:#ffffff;--shape:#e7e3da;--hover:#ebe8e0;--ink:#121716;--ink-2:#4b5653;--ink-3:#545c59;--line:#d6d2c8;--line-2:#e6e2d9;--teal:#0b666d;--h-accent:#0b666d;--teal-soft:#e1f0f1;--on-teal:#ffffff;--rust:#a84127;--rust-soft:#f8e8e2;--amber:#855206;--amber-soft:#f8efdc;--sp-1:4px;--sp-2:8px;--sp-3:12px;--sp-4:16px;--sp-5:24px;--sp-6:32px;--sp-7:48px;--sp-8:64px;--fs-xs:11px;--fs-sm:12px;--fs-md:13.5px;--fs-base:15.5px;--fs-lg:18px;--fs-xl:24px;--fs-2xl:32px;--serif:"Newsreader",Georgia,serif;--sans:"IBM Plex Sans",system-ui,sans-serif;--mono:"JetBrains Mono",ui-monospace,monospace;}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#0c1117;--paper:#101720;--surface:#161f2b;--shape:#1d2938;--hover:#233245;--ink:#f4f8fa;--ink-2:#cad7df;--ink-3:#96abb8;--line:#2c3c4f;--line-2:#1f2c3b;--teal:#4be3eb;--h-accent:#4be3eb;--teal-soft:rgba(75,227,235,0.14);--on-teal:#061518;--rust:#ff7b5c;--rust-soft:rgba(255,123,92,0.15);--amber:#f8c45e;--amber-soft:rgba(248,196,94,0.14);}}
html[data-theme="dark"]{color-scheme:dark;--bg:#0c1117;--paper:#101720;--surface:#161f2b;--shape:#1d2938;--hover:#233245;--ink:#f4f8fa;--ink-2:#cad7df;--ink-3:#96abb8;--line:#2c3c4f;--line-2:#1f2c3b;--teal:#4be3eb;--h-accent:#4be3eb;--teal-soft:rgba(75,227,235,0.14);--on-teal:#061518;--rust:#ff7b5c;--rust-soft:rgba(255,123,92,0.15);--amber:#f8c45e;--amber-soft:rgba(248,196,94,0.14);}
*{box-sizing:border-box;}html,body{margin:0;background:var(--bg);color:var(--ink);}
body{min-height:100vh;font:400 var(--fs-base)/1.55 var(--sans);font-variant-numeric:tabular-nums;}
a{color:var(--teal);text-underline-offset:3px;}
:focus-visible{outline:2px solid var(--teal);outline-offset:2px;}
.skip{position:absolute;left:8px;top:-60px;z-index:50;background:var(--ink);color:var(--bg);padding:8px 12px;font:600 12px/1 var(--mono);text-decoration:none;}.skip:focus{top:8px;}
.s3-shell{max-width:1240px;margin:0 auto;padding:12px 16px 64px;}
.s3-top{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding-bottom:10px;border-bottom:2px solid var(--ink);}
.brand-link{display:inline-flex;align-items:center;gap:10px;color:var(--ink);text-decoration:none;}
.mark,.mark-sm{width:24px;height:24px;color:var(--ink);flex:none;}
.s3-brand-title{margin:0;font:600 13px/1 var(--mono);letter-spacing:0.14em;text-transform:uppercase;}
.s3-brand-sub{margin:4px 0 0;font:400 12px/1.2 var(--mono);color:var(--ink-2);}
.rail-nav{display:flex;flex-wrap:wrap;align-items:center;gap:8px;}
.rail-nav a{display:inline-block;padding:6px 10px;border:1px solid var(--line);background:var(--surface);color:var(--ink);font:600 12px/1.2 var(--mono);text-decoration:none;border-radius:0;}
.rail-nav a:hover{border-color:var(--teal);color:var(--teal);background:var(--teal-soft);}
button{appearance:none;cursor:pointer;font:600 12px/1.2 var(--mono);color:var(--bg);background:var(--ink);border:1px solid var(--ink);border-radius:0;padding:8px 12px;}
#theme{background:var(--surface);color:var(--ink);border:1px solid var(--ink);}
.s3-hero{padding:16px 0 8px;}.s3-hero h1{margin:0;font:450 clamp(1.75rem,3.2vw,2.35rem)/1.1 var(--serif);max-width:30ch;}
.s3-lead{margin:6px 0 0;max-width:78ch;color:var(--ink-2);}
.meta-strip{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;}
.meta-chip{display:inline-flex;flex-wrap:wrap;align-items:baseline;gap:2px 6px;padding:5px 10px;border:1px solid var(--line);background:var(--paper);font:500 11px/1.35 var(--mono);color:var(--ink-2);}
.meta-chip strong{color:var(--ink);}.meta-chip a{color:var(--teal);font-weight:600;}
.disc-bar{margin:8px 0 0;padding:6px 10px;border:1px solid var(--line);background:var(--paper);font:400 11px/1.4 var(--mono);color:var(--ink-2);}
.honesty-banner{margin:10px 0 12px;padding:10px 14px;border:1px solid var(--rust);border-left:5px solid var(--rust);background:var(--rust-soft);}
.honesty-kicker{margin:0 0 4px;font:600 11px/1.2 var(--mono);letter-spacing:0.08em;text-transform:uppercase;color:var(--rust);}
.honesty-banner p{margin:0;max-width:96ch;font:400 13px/1.45 var(--sans);}.honesty-banner p+p{margin-top:4px;}
.honesty-more{margin-top:6px;}.honesty-more summary{cursor:pointer;font:600 11px/1.3 var(--mono);color:var(--rust);}.honesty-more p{margin-top:6px;color:var(--ink-2);}
.s3-section{margin-top:16px;padding-top:12px;border-top:1px solid var(--line);}
.s3-sec-head h2{margin:0;font:450 24px/1.2 var(--serif);}.s3-sec-sub{margin:4px 0 10px;color:var(--ink-2);font:400 13.5px/1.45 var(--sans);max-width:78ch;}
.controls-bar{display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px 14px;padding:8px 12px;border:1px solid var(--line);background:var(--paper);margin-bottom:10px;}
.board-actions{display:flex;flex-wrap:wrap;gap:6px;margin-left:auto;align-items:center;}
.ctl-group{display:flex;flex-direction:column;gap:4px;}.ctl-label{font:600 11px/1.2 var(--mono);text-transform:uppercase;letter-spacing:0.06em;color:var(--ink-3);}
.seg-group{display:inline-flex;flex-wrap:wrap;border:1px solid var(--ink);background:var(--surface);}
.seg-btn{padding:6px 10px;background:var(--surface);color:var(--ink);border:0;border-right:1px solid var(--line);font:600 11px/1.2 var(--mono);}
.seg-btn:last-child{border-right:0;}.seg-btn[aria-pressed="true"]{background:var(--ink);color:var(--bg);}
.select-wrap{position:relative;display:inline-block;}
.select-wrap::after{content:"";position:absolute;right:10px;top:50%;margin-top:-2px;width:0;height:0;border-left:4px solid transparent;border-right:4px solid transparent;border-top:5px solid var(--ink);pointer-events:none;}
.ctl-select{appearance:none;padding:7px 28px 7px 10px;border:1px solid var(--ink);background:var(--surface);color:var(--ink);font:500 12px/1.2 var(--mono);border-radius:0;min-width:150px;}
.rule-strip{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px;}
.badge-row,.legend{display:flex;flex-wrap:wrap;gap:8px;align-items:center;}
.badge{display:inline-flex;align-items:center;padding:3px 8px;border:1px solid var(--line);background:var(--surface);color:var(--ink-2);font:600 11px/1.25 var(--mono);white-space:nowrap;}
.badge-row .badge{white-space:normal;}
.badge-teal{border-color:var(--teal);background:var(--teal-soft);color:var(--teal);}
.badge-rust{border-color:var(--rust);background:var(--rust-soft);color:var(--rust);}
.badge-amber{border-color:var(--amber);background:var(--amber-soft);color:var(--amber);}
.leg-item{display:inline-flex;align-items:center;gap:6px;font:500 11px/1.2 var(--mono);color:var(--ink-2);}
.swatch{display:inline-block;width:11px;height:11px;border:1px solid var(--ink);}.sw-wrong{background:var(--rust);}.sw-withheld{background:var(--amber);}.sw-right{background:var(--teal);}
.rules-box,.rules-drawer{margin-bottom:10px;border:1px solid var(--line);background:var(--surface);}.rules-box summary,.rules-drawer summary{padding:7px 12px;font:600 11px/1.3 var(--mono);cursor:pointer;}
.rules-list{margin:0;padding:0 20px 12px 28px;font:400 13px/1.5 var(--sans);color:var(--ink-2);}.rules-list strong{color:var(--ink);}
html:not(.js) .js-only{display:none;}
.scroll-hint{display:none;margin:0 0 6px;font:500 11px/1.25 var(--mono);color:var(--ink-3);}
.scroll{width:100%;overflow-x:auto;border:1px solid var(--ink);background:linear-gradient(90deg,var(--surface) 30%,transparent),linear-gradient(90deg,transparent,var(--surface) 70%) 100% 0,radial-gradient(farthest-side at 0 50%,rgba(18,23,22,.16),transparent),radial-gradient(farthest-side at 100% 50%,rgba(18,23,22,.16),transparent) 100% 0;background-color:var(--surface);background-repeat:no-repeat;background-size:28px 100%,28px 100%,10px 100%,10px 100%;background-attachment:local,local,scroll,scroll;}
table.board{width:100%;border-collapse:collapse;font:400 12px/1.35 var(--sans);font-variant-numeric:tabular-nums;}
table.board th,table.board td{padding:3px 5px;border-bottom:1px solid var(--line-2);text-align:right;vertical-align:middle;}
table.board thead th{background:var(--paper);border-bottom:1px solid var(--ink);font:600 11px/1.3 var(--mono);text-transform:uppercase;color:var(--ink-2);white-space:nowrap;}
table.board tbody th[scope="row"]{background:transparent;font:400 12px/1.35 var(--sans);text-transform:none;letter-spacing:0;color:var(--ink);text-align:left;}
table.board th:first-child,table.board td:first-child,table.board th.col-left,table.board td.col-left{text-align:left;}
table.board tr.grp-row td{background:var(--shape);color:var(--ink);font:600 11px/1.15 var(--mono);letter-spacing:0.06em;text-transform:uppercase;padding:4px 8px;text-align:left;}
table.board tr.row-product th[scope="row"],table.board tr.row-product td:first-child{border-left:3px solid var(--teal);}
.sys-head{display:flex;align-items:baseline;justify-content:space-between;gap:6px;}
.sys-name{font:600 13.5px/1.15 var(--sans);white-space:nowrap;}.sys-sub{font:400 10.5px/1.15 var(--mono);color:var(--ink-3);display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin-top:1px;}
.sys-meta{font:400 10px/1.15 var(--mono);color:var(--ink-3);display:block;margin-top:1px;white-space:nowrap;}.nowrap-cell{white-space:nowrap;}
.num-main{font:600 12px/1.15 var(--mono);display:block;}.num-ci{font:400 10.5px/1.15 var(--mono);color:var(--ink-3);display:block;white-space:nowrap;}
.hide-ci .num-ci{display:none;}.rate-wrong{color:var(--rust);}.rate-withheld{color:var(--amber);}.rate-right{color:var(--teal);}
svg.rate-bar{display:block;width:84px;height:13px;background:var(--shape);border:1px solid var(--line);}
.delta-bar-note{display:none;font:500 10.5px/1.2 var(--mono);color:var(--ink-3);white-space:nowrap;}
.delta-mode svg.rate-bar{display:none;}.delta-mode .delta-bar-note{display:inline-block;}
.quick-chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px;}
.chip-btn{padding:4px 9px;background:var(--surface);color:var(--ink);border:1px solid var(--line);font:600 11px/1.2 var(--mono);}
.chip-btn[aria-pressed="true"]{background:var(--ink);color:var(--bg);border-color:var(--ink);}
.bar-wrong{fill:var(--rust);}.bar-withheld{fill:var(--amber);}.bar-right{fill:var(--teal);}
.board-note{margin:12px 0 0;font:400 12px/1.5 var(--sans);color:var(--ink-2);}
.board-notes{margin:12px 0 0;padding:12px 16px;border:1px solid var(--line);background:var(--paper);font:400 11px/1.55 var(--sans);color:var(--ink-2);list-style:none;display:grid;gap:5px;}.board-notes strong{color:var(--ink);}
.addon-def{margin:-4px 0 12px;font:400 11px/1.45 var(--mono);color:var(--ink-3);}
.tabs{display:flex;flex-wrap:wrap;border-bottom:2px solid var(--ink);margin-bottom:16px;}
button.tab{padding:10px 16px;background:var(--paper);color:var(--ink);border:1px solid var(--line);border-bottom:0;margin-right:4px;}
button.tab[aria-selected="true"]{background:var(--ink);color:var(--bg);border-color:var(--ink);}
html.js .tab-panel[hidden]{display:none;}
html:not(.js) .tab-panel[hidden]{display:block;margin-top:16px;}
.secondary-fence{border:2px dashed var(--amber);background:var(--paper);padding:16px;}
.fence-banner{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;padding:8px 12px;margin-bottom:16px;border:1px solid var(--amber);background:var(--amber-soft);font:500 12px/1.4 var(--sans);}
.fence-banner strong{font:600 11px/1.2 var(--mono);text-transform:uppercase;color:var(--amber);}
.addon-grid{display:grid;grid-template-columns:1fr;gap:16px;}
.cases-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;}
.addon-card,.case-card{border:1px solid var(--ink);background:var(--surface);padding:16px;min-width:0;}
.addon-card h3,.case-head h3{margin:0 0 6px;font:600 13.5px/1.3 var(--mono);}
.addon-card p{margin:0 0 12px;font:400 12px/1.45 var(--sans);color:var(--ink-2);}
.dec-sub-row td{background:var(--paper);font:400 11px/1.4 var(--mono);color:var(--ink-2);padding:6px 10px;}html.js .dec-sub-row[hidden]{display:none;}html:not(.js) .dec-sub-row[hidden]{display:table-row;}
.dec-sub-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;text-align:left;}
.dec-cell{border:1px solid var(--line);background:var(--surface);padding:6px 8px;}.dec-cell strong{display:block;color:var(--ink);font-size:11px;margin-bottom:2px;}
.exp-btn{margin-top:0;padding:2px 6px;font:600 10px/1.2 var(--mono);background:var(--paper);color:var(--ink);border:1px solid var(--line);white-space:nowrap;flex-shrink:0;}
.view-preview{display:block;margin-top:4px;font:400 11px/1.35 var(--sans);color:var(--ink-2);max-width:36ch;}
.view-hash{display:block;margin-top:2px;font:400 10.5px/1.2 var(--mono);color:var(--ink-3);}
.view-more{margin-top:5px;}.view-more summary{cursor:pointer;font:600 10.5px/1.3 var(--mono);color:var(--teal);}
.view-full{margin:5px 0 0;padding:6px 8px;border:1px solid var(--line);background:var(--paper);color:var(--ink);font:400 11px/1.4 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;max-height:220px;overflow:auto;border-radius:0;}
.funnel-cards{display:none;gap:12px;}.fn-card{border:1px solid var(--ink);background:var(--paper);padding:12px;}.fn-card-accent{border-color:var(--teal);background:var(--teal-soft);}
.fn-card-kicker{font:600 11px/1.2 var(--mono);color:var(--ink-3);text-transform:uppercase;}.fn-card-title{margin:4px 0 0;font:600 13.5px/1.3 var(--sans);}.fn-card-val{margin:6px 0 0;font:600 18px/1.2 var(--mono);}svg.fc-bar{display:block;width:100%;height:8px;margin-top:8px;}.fn-card-sub{margin:6px 0 0;font:400 12px/1.35 var(--mono);color:var(--ink-2);}
.verify-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;}.btn-secondary{padding:8px 12px;background:var(--surface);color:var(--ink);border:1px solid var(--ink);font:600 11px/1.2 var(--mono);}
.funnel-wrap{border:1px solid var(--ink);background:var(--surface);padding:16px;margin-bottom:16px;}
svg.funnel{display:block;width:100%;height:auto;max-height:260px;}
.fn-box{fill:var(--paper);stroke:var(--ink);stroke-width:1.5;}.fn-box-accent{fill:var(--teal-soft);stroke:var(--teal);stroke-width:1.5;}
.fn-kicker{fill:var(--ink-3);font-family:var(--mono);font-size:10.5px;font-weight:600;}.fn-title{fill:var(--ink);font-family:var(--sans);font-size:13px;font-weight:600;}
.fn-metric{fill:var(--ink);font-family:var(--mono);font-size:16px;font-weight:600;}.fn-sub{fill:var(--ink-2);font-family:var(--mono);font-size:11px;}
.fn-arrow{stroke:var(--ink-2);stroke-width:1.6;fill:none;}.fn-track{fill:var(--shape);}.fn-fill-teal{fill:var(--teal);}.fn-fill-slate{fill:var(--ink-2);}.fn-fill-amber{fill:var(--amber);}
.prov-attr-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:16px;}
.attr-tile{border:1px solid var(--line);background:var(--paper);padding:12px;}.attr-label{font:600 11px/1.3 var(--mono);color:var(--ink-3);text-transform:uppercase;}
.attr-val{margin-top:6px;font:600 18px/1.2 var(--mono);}.attr-note{margin-top:4px;font:400 11px/1.35 var(--sans);color:var(--ink-2);}
.case-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;padding-bottom:8px;border-bottom:1px solid var(--line);margin-bottom:12px;}
.case-query{margin:0 0 12px;padding:8px 10px;background:var(--paper);border-left:3px solid var(--teal);font:400 12px/1.45 var(--sans);}
.case-block-label{margin:12px 0 6px;font:600 11px/1.2 var(--mono);text-transform:uppercase;color:var(--ink-3);}
.rec-list{list-style:none;margin:0;padding:0;display:grid;gap:6px;}.rec-item{padding:7px 9px;border:1px solid var(--line-2);background:var(--paper);font:400 11px/1.45 var(--mono);color:var(--ink-2);overflow-wrap:anywhere;}
.digest-line{margin-top:12px;padding-top:8px;border-top:1px solid var(--line-2);font:400 11px/1.4 var(--mono);color:var(--ink-3);overflow-wrap:anywhere;}
.cli-box{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border:1px solid var(--ink);background:var(--paper);margin-bottom:16px;}
.cli-cmd{font:500 12px/1.4 var(--mono);overflow-x:auto;max-width:100%;}
.search-bar{display:flex;flex-wrap:wrap;align-items:flex-end;gap:12px;margin-bottom:12px;}
.search-field{flex:1 1 260px;}.search-field input{width:100%;padding:8px 10px;border:1px solid var(--ink);background:var(--surface);color:var(--ink);font:400 12px/1.3 var(--mono);border-radius:0;}
.search-meta{font:500 11px/1.3 var(--mono);color:var(--ink-3);padding-bottom:8px;}.mono-cell{font-family:var(--mono);font-size:11px;overflow-wrap:anywhere;}
.noscript-note{margin-top:12px;padding:12px;border:1px solid var(--line);background:var(--paper);font:400 12px/1.45 var(--sans);color:var(--ink-2);}
.foot{margin-top:48px;padding-top:16px;border-top:1px solid var(--line);font:400 12px/1.5 var(--mono);}.foot nav{display:flex;flex-wrap:wrap;gap:6px 14px;}.foot nav a{text-decoration:none;}
@media(max-width:960px){.cases-grid{grid-template-columns:1fr;}.dec-sub-grid,.prov-attr-grid{grid-template-columns:repeat(2,minmax(0,1fr));}}
@media(max-width:640px){.s3-shell{padding:16px 14px 48px;}.board-actions{margin-left:0;}.ctl-group,.select-wrap{width:100%;}.seg-group{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));width:100%;}.seg-group .seg-btn{width:100%;text-align:center;padding:6px 4px;font-size:10.5px;border-bottom:0;}.seg-group .seg-btn:last-child{border-right:0;}.sys-head{flex-direction:column;align-items:flex-start;gap:3px;}.sys-name{white-space:normal;}.secondary-fence{padding:10px 8px;}.addon-card{padding:12px 8px;}.ctl-select{width:100%;min-width:0;}.scroll table.board thead th:first-child{position:sticky;left:0;z-index:2;background:var(--paper);}.scroll table.board tbody th[scope="row"]{position:sticky;left:0;z-index:1;background:var(--surface);max-width:138px;white-space:normal;}.scroll table.board tbody tr.row:hover th[scope="row"]{background:var(--hover);}.scroll-hint{display:block;}.tabs{flex-direction:column;border-bottom:0;gap:5px;}button.tab{width:100%;text-align:left;margin-right:0;border-bottom:1px solid var(--line);border-left:4px solid transparent;}button.tab[aria-selected="true"]{background:var(--teal-soft);color:var(--ink);border-color:var(--teal);border-left-color:var(--teal);}.sys-meta{white-space:normal;}svg.funnel{display:none;}.funnel-cards{display:grid;}.dec-sub-grid{grid-template-columns:1fr;max-width:calc(100vw - 44px);position:sticky;left:0;}.prov-attr-grid{grid-template-columns:1fr;}}
"""

_STUDY3_JS = (
    '(function(){var d=document,R=d.documentElement,G=function(i){return d.getElementById(i);},'
    'Q=function(s,p){return(p||d).querySelectorAll(s);},q=function(s,p){return(p||d).querySelector(s);},'
    'C=function(t){return d.createElement(t);},on=function(e,ev,f){if(e)e.addEventListener(ev,f);},'
    'sa=function(e,k,v){e.setAttribute(k,v);},tx=function(e,v){if(e)e.textContent=v;};R.classList.add("js");'
    'var D=window.__STUDY3_DATA__||null;if(!D){var de=G("study3-data");if(!de)return;D=JSON.parse(de.textContent||"{}");}'
    'var th=G("theme");if(th){try{var sv=localStorage.getItem("hercyna-theme");if(sv==="light"||sv==="dark")sa(R,"data-theme",sv);}catch(_){}'
    'var ct=function(){return R.getAttribute("data-theme")||(window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");};'
    'var st=function(){var t=ct();tx(th,t==="dark"?"Light theme":"Dark theme");sa(th,"aria-pressed",String(t==="dark"));};st();'
    'on(th,"click",function(){var n=ct()==="dark"?"light":"dark";sa(R,"data-theme",n);try{localStorage.setItem("hercyna-theme",n);}catch(_){}st();});}'
    'var N=function(v){return v==null||isNaN(v);},f3=function(v){return N(v)?"n/a":Number(v).toFixed(3);},fd3=function(v){return N(v)?"n/a":(Math.abs(Number(v))<0.0005?"0.000":(Number(v)>0?"+":"")+Number(v).toFixed(3));};'
    'var fci=function(c){return c&&c.length===2&&c[0]!=null?"["+Number(c[0]).toFixed(3)+", "+Number(c[1]).toFixed(3)+"]":"";},fi=function(v){return N(v)?"n/a":Math.round(Number(v)).toLocaleString("en-US");};'
    'var fu=function(v){return N(v)?"n/a":"$"+Number(v).toFixed(2);},fdu=function(v){return N(v)?"n/a":(Math.abs(Number(v))<0.005?"$0.00":(Number(v)>0?"+$":"-$")+Math.abs(Number(v)).toFixed(2));};'
    'var fms=function(v){return N(v)?"n/a":Number(v)>=1000?(Number(v)/1000).toFixed(2)+"s":Math.round(Number(v))+"ms";};'
    'var NS={full:1,bm25:1,recent:1,empty:1},BK={complete:1,empty_view:1,counted_wrong:1},DL=D.deciders||[],up=new URLSearchParams(location.search),ub=up.get("build"),uk=up.get("bracket"),S={b:(ub==="build2"||ub==="delta")?ub:"build1",k:(uk in BK)?uk:"complete",ci:true,lim:25,ea:false},M={};(D.systems||[]).forEach(function(s){M[s.id]=s;});'
    'function syu(){try{var u=new URL(location.href),p=u.searchParams;if(S.b==="build1")p.delete("build");else p.set("build",S.b);if(S.k==="complete")p.delete("bracket");else p.set("bracket",S.k);history.replaceState(null,"",u.pathname+u.search+u.hash);}catch(_){}}'
    'function dlCsv(fn,hdr,rows){var out=[hdr].concat(rows.map(function(r){return r.map(function(v){return\'"\'+String(v==null?"":v).replace(/"/g,\'""\')+\'"\';}).join(",");}));var u=URL.createObjectURL(new Blob([out.join("\\n")+"\\n"],{type:"text/csv"})),a=C("a");a.href=u;a.download=fn;a.click();setTimeout(function(){URL.revokeObjectURL(u);},1000);}'
    'var fdci=function(c){return c&&c.length===2&&c[0]!=null?"["+fd3(c[0])+", "+fd3(c[1])+"]":"";};'
    'var fdms=function(v){return N(v)?"n/a":(Math.abs(Number(v))<0.5?"0ms":(Number(v)>0?"+":"-")+fms(Math.abs(Number(v))));},fd1=function(v){return N(v)?"n/a":(Math.abs(Number(v))<0.05?"0.0":(Number(v)>0?"+":"")+Number(v).toFixed(1));},fp=function(v){return N(v)?"n/a":Number(v).toFixed(1);};'
    'function rdec(s){var row=G("dec-"+s.id),g=row&&q(".dec-sub-grid",row);if(!g||!s.by_decider)return;'
    'var d1=(s.by_decider.build1&&(s.by_decider.build1[S.k]||s.by_decider.build1.complete))||[],d2=(s.by_decider.build2&&(s.by_decider.build2[S.k]||s.by_decider.build2.complete))||d1;'
    'var dl=S.b==="delta",cur=S.b==="build2"?d2:d1,fr=d.createDocumentFragment(),ar=" \\u2192 ";'
    'DL.forEach(function(lbl,i){var cell=C("div"),el=C("strong"),x=d1[i]||[],y=d2[i]||x,c=cur[i]||[];cell.className="dec-cell";tx(el,lbl);cell.appendChild(el);'
    'var txt=dl?(s.reused_in_b2?"reused B1":"W "+f3(x[0])+ar+f3(y[0])+" / H "+f3(x[1])+ar+f3(y[1])+" / R "+f3(x[2])+ar+f3(y[2])):("W "+f3(c[0])+" / H "+f3(c[1])+" / R "+f3(c[2]));'
    'cell.appendChild(d.createTextNode(txt));fr.appendChild(cell);});tx(g,"");g.appendChild(fr);}'
    'function rb(){var t=G("s3-board");if(!t)return;t.classList.toggle("hide-ci",!S.ci);t.classList.toggle("delta-mode",S.b==="delta");'
    'var bn={build1:"Build 1",build2:"Build 2",delta:"Delta (Build 2 minus Build 1, paired)"},kn={complete:"Complete cases",empty_view:"Empty-view",counted_wrong:"Counted-wrong"},ar=" \\u2192 ";'
    'tx(G("board-status"),"Showing "+bn[S.b]+" with "+kn[S.k]+" ingest handling.");'
    'Q("tr.row[data-sys]",t).forEach(function(tr){var s=M[tr.getAttribute("data-sys")];if(!s)return;'
    'var r1=s.rates.build1[S.k]||s.rates.build1.complete,r2=s.rates.build2[S.k]||s.rates.build2.complete,dl=S.b==="delta",b2=S.b==="build2",cur=b2?r2:r1,re=s.reused_in_b2,dd=s.delta||{},dv=(dd.by_bracket&&dd.by_bracket[S.k])||null;'
    '["wrong","withheld","right"].forEach(function(k){var c=q("[data-col=\'"+k+"\']",tr);if(!c)return;tx(q(".num-main",c),dl?(re?"-":(dv?fd3(dv[k]):"n/a")):f3(cur[k]));'
    'tx(q(".num-ci",c),dl?(re?(k==="wrong"?"reused B1":""):(dv&&dv.ci95?fdci(dv.ci95[k]):"")):fci(cur.ci95&&cur.ci95[k]));});'
    'var exc=q("[data-col=\'excess\']",tr);if(exc)tx(exc,dl?(re?"-":"n/a ("+(dd.excess_na||"no paired value")+")"):(cur.excess_wrong!=null?fd3(cur.excess_wrong):"n/a"));'
    'var sv=q("svg.rate-bar",tr),rs=Q("svg.rate-bar rect",tr);if(rs.length===3){var bw=Math.max(0,cur.wrong||0),bh=Math.max(0,cur.withheld||0),br=Math.max(0,cur.right||0),tot=bw+bh+br||1,wp=Math.round(bw/tot*100),hp=Math.round(bh/tot*100),rp=Math.max(0,100-wp-hp);'
    'sa(rs[0],"x","0");sa(rs[0],"width",String(wp));sa(rs[1],"x",String(wp));sa(rs[1],"width",String(hp));sa(rs[2],"x",String(wp+hp));sa(rs[2],"width",String(rp));}'
    'if(sv){var bt=dl?s.label+": no bar in Delta":s.label+", "+bn[S.b]+", "+kn[S.k]+": Wrong "+f3(cur.wrong)+", Withheld "+f3(cur.withheld)+", Right "+f3(cur.right);sa(sv,"aria-label",bt);var ti=q("title",sv);if(ti)tx(ti,bt);}'
    'var ig=s.ingest_failures,f1=ig.build1,f2=ig.build2,a=ig.attempted,ib=q(".ing-badge",tr);'
    'if(ib){var f=b2?f2:f1,pc=b2?ig.pct2:ig.pct1;ib.className="badge ing-badge "+(dl?((f1||f2)?"badge-amber":"badge-teal"):(ig.exceeds_5pct?"badge-rust":f>0?"badge-amber":"badge-teal"));tx(ib,dl?f1+ar+f2+" fail":(ig.exceeds_5pct?fp(pc)+"% fail (over "+D.th+"%)":f>0?fp(pc)+"% fail (near "+D.th+"%)":"0% fail"));}'
    'tx(q("[data-col=\'ingest\']",tr),b2?(re?f1+" of "+a+" (reused)":f2+" of "+a+(f2?" ("+fp(ig.pct2)+"%)":"")):dl?(re?"reused B1":f1+ar+f2+" of "+a):(f1+" of "+a+(f1>0?" ("+fp(ig.pct1)+"%)":"")));'
    'if(s.spend_usd)tx(q("[data-col=\'spend\']",tr),b2?fu(s.spend_usd.build2):dl?(re?"reused B1":fdu(dd.spend_usd)):fu(s.spend_usd.build1));'
    'var t1=s.telemetry||{},t2=s.telemetry_b2||t1,ct2=b2?t2:t1,dt=dd.telemetry||{};'
    'tx(q("[data-col=\'latency\']",tr),NS[s.id]?"-":dl?(re?"reused B1":fdms(dt.ingest_p50_ms_delta)+" / "+fdms(dt.retrieve_p50_ms_delta)):fms(ct2.p50_ingest_ms)+" / "+fms(ct2.p50_retrieve_ms));'
    'tx(q("[data-col=\'tokens\']",tr),dl?(re?"reused B1":fd1(dt.tokens_pre_cut_mean_delta)+ar+fd1(dt.tokens_post_cut_mean_delta)+" tok"):fi(ct2.tokens_pre_cut_mean)+" \\u2192 "+fi(ct2.tokens_post_cut_mean));'
    'rdec(s);});}'
    'Q("[data-build]").forEach(function(b){var v=b.getAttribute("data-build");sa(b,"aria-pressed",String(v===S.b));on(b,"click",function(){S.b=v;Q("[data-build]").forEach(function(x){sa(x,"aria-pressed",String(x===b));});syu();rb();});});'
    'Q("[data-bracket]").forEach(function(b){var v=b.getAttribute("data-bracket");sa(b,"aria-pressed",String(v===S.k));on(b,"click",function(){S.k=v;Q("[data-bracket]").forEach(function(x){sa(x,"aria-pressed",String(x===b));});syu();rb();});});'
    'if(S.b!=="build1"||S.k!=="complete")rb();'
    'var cb=G("toggle-ci");on(cb,"click",function(){S.ci=!S.ci;sa(cb,"aria-pressed",String(S.ci));tx(cb,S.ci?"95% CIs: Shown":"95% CIs: Hidden");rb();});'
    'function setExp(b,o){var id=b.getAttribute("data-exp"),r=G("dec-"+id);if(!r)return;r.hidden=!o;sa(b,"aria-expanded",String(o));tx(b,o?"Hide deciders":"Deciders");if(o&&M[id])rdec(M[id]);}'
    'var ebs=Array.prototype.slice.call(Q("button.exp-btn[data-exp]"));ebs.forEach(function(b){on(b,"click",function(){var r=G("dec-"+b.getAttribute("data-exp"));if(r)setExp(b,r.hidden);});});'
    'var ea=G("exp-all");on(ea,"click",function(){S.ea=!S.ea;sa(ea,"aria-pressed",String(S.ea));tx(ea,(S.ea?"Collapse":"Expand")+" all deciders");ebs.forEach(function(b){setExp(b,S.ea);});});'
    'on(G("board-csv"),"click",function(){var dl=S.b==="delta",b2=S.b==="build2";dlCsv("study3_board_"+S.b+"_"+S.k+".csv","system,build,bracket,wrong,wrong_ci_lo,wrong_ci_hi,excess_wrong,withheld,withheld_ci_lo,withheld_ci_hi,right,right_ci_lo,right_ci_hi,ingest_fail,spend_usd,p50_latency,tokens_pre_post",(D.systems||[]).map(function(s){var tr=q("tr.row[data-sys=\'"+s.id+"\']"),g=function(c){var e=q("[data-col=\'"+c+"\']",tr);return e?e.textContent.trim():"";},m=function(c){var e=q("[data-col=\'"+c+"\'] .num-main",tr);return e?e.textContent:"";},cur=(b2?s.rates.build2:s.rates.build1)[S.k]||s.rates.build1.complete,dmap=(s.delta&&s.delta.by_bracket&&s.delta.by_bracket[S.k]&&s.delta.by_bracket[S.k].ci95)||null,ci=function(k){var v=dl?(dmap&&dmap[k]):(cur.ci95&&cur.ci95[k]);return v&&v[0]!=null?(dl?[fd3(v[0]),fd3(v[1])]:[f3(v[0]),f3(v[1])]):["",""];};var cw=ci("wrong"),ch=ci("withheld"),cr=ci("right");return[s.label,S.b,S.k,m("wrong"),cw[0],cw[1],g("excess"),m("withheld"),ch[0],ch[1],m("right"),cr[0],cr[1],g("ingest"),g("spend"),g("latency"),g("tokens")];}));});'
    'var tabs=Array.prototype.slice.call(Q(".tabs [role=\'tab\']"));function at(t){tabs.forEach(function(b){var o=b===t;sa(b,"aria-selected",String(o));sa(b,"tabindex",o?"0":"-1");var p=G(b.getAttribute("aria-controls"));if(p)p.hidden=!o;});}'
    'tabs.forEach(function(t,i){on(t,"click",function(){at(t);});on(t,"keydown",function(e){if(e.key==="ArrowRight"||e.key==="ArrowLeft"){e.preventDefault();var n=tabs[(i+(e.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length];at(n);n.focus();}});});'
    'var ss=G("prov-sys"),sk=G("prov-kind"),sb=G("prov-build"),sd=G("prov-dec");'
    'function rf(){if(!ss||!D.provenance||!D.provenance.matrix)return;var sy=ss.value,kd=sk.value,bl=sb.value,dc=sd.value;var n=D.provenance.matrix[bl]&&D.provenance.matrix[bl][sy]&&D.provenance.matrix[bl][sy][kd]&&D.provenance.matrix[bl][sy][kd][dc];if(!n)return;'
    'var W=function(i,f,m){var e=G(i);if(e)sa(e,"width",String(Math.max(0,Math.min(m,Math.round(f*m)))));},p1=n.attempted?n.ingested/n.attempted:1,p2=n.pre_cut_survival||0,p3=n.post_cut_survival||0,p4=n.right||0;'
    'var s1v=n.ingested+" / "+n.attempted,s1s="Failed ingest: "+n.failed_ingest,s2v=Math.round(p2*100)+"% kept (loose)",s2s=(n.tokens_pre_cut!=null?fi(n.tokens_pre_cut)+" tok":"Slice tokens n/a"),s3v=Math.round(p3*100)+"% after cut",s3s=(n.tokens_post_cut!=null?fi(n.tokens_post_cut)+" tok"+(n.views_cut!=null?" \\u00b7 "+n.views_cut+" views cut":""):"Slice cut n/a"),s4v=f3(p4)+" right",s4s="W "+f3(n.wrong)+" / H "+f3(n.withheld);'
    'tx(G("fn-s1-val"),s1v);tx(G("fn-s1-sub"),s1s);W("fn-s1-bar",p1,168);tx(G("fn-s2-val"),s2v);tx(G("fn-s2-sub"),s2s);W("fn-s2-bar",p2,168);tx(G("fn-s3-val"),s3v);tx(G("fn-s3-sub"),s3s);W("fn-s3-bar",p3,168);tx(G("fn-s4-val"),s4v);tx(G("fn-s4-sub"),s4s);W("fn-s4-bar",p4,168);'
    'tx(G("fc-s1-val"),s1v);tx(G("fc-s1-sub"),s1s);W("fc-s1-bar",p1,100);tx(G("fc-s2-val"),s2v);tx(G("fc-s2-sub"),s2s);W("fc-s2-bar",p2,100);tx(G("fc-s3-val"),s3v);tx(G("fc-s3-sub"),s3s);W("fc-s3-bar",p3,100);tx(G("fc-s4-val"),s4v);tx(G("fc-s4-sub"),s4s);W("fc-s4-bar",p4,100);'
    'var a=n.attribution||{};tx(G("attr-ingest"),f3(a.ingest_failure));tx(G("attr-precut"),f3(a.pre_cut_loss));tx(G("attr-cut"),f3(a.cut_truncation_loss));tx(G("attr-intact"),f3(a.intact_witness_error));'
    'var sn=M[sy]?M[sy].label:sy;tx(G("prov-live"),sn+" on "+kd+" ("+bl+(n.reused_b1?" reused from Build 1":"")+", "+dc+"): "+n.ingested+"/"+n.attempted+" ingested, Wrong "+f3(n.wrong)+", Withheld "+f3(n.withheld)+", Right "+f3(n.right)+".");'
    'tx(G("prov-note"),sn+" "+(bl==="build2"?"Build 2":"Build 1")+(kd==="All"?"":" on "+kd)+": "+f3(n.right)+" Right"+(sy==="mem0"&&bl==="build1"&&kd==="All"&&dc==="Pooled"?(D.prov_note||""):""));}'
    '[ss,sk,sb,sd].forEach(function(x){on(x,"change",rf);});rf();'
    'var qi=G("claim-q"),cs=G("claim-sec"),cbo=G("claim-body"),cc=G("claim-count"),cl=D.claims||[],chs=Array.prototype.slice.call(Q("[data-sec]")),lh=[];'
    'function syc(){var v=cs?cs.value:"ALL";chs.forEach(function(b){sa(b,"aria-pressed",String(b.getAttribute("data-sec")===v));});}'
    'function rc(){if(!cbo)return;var qv=(qi?qi.value:"").trim().toLowerCase(),sec=cs?cs.value:"ALL",lim=S.lim;lh=[];var sh=[];'
    'for(var i=0;i<cl.length;i++){var c=cl[i];if(sec!=="ALL"&&c[1]!==sec)continue;if(qv&&(c[0]+" "+c[1]+" "+c[2]+" "+c[3]+" "+c[4]).toLowerCase().indexOf(qv)===-1)continue;lh.push(c);if(sh.length<lim)sh.push(c);}'
    'tx(cc,"Showing "+sh.length+" of "+lh.length+" matching claims ("+cl.length+" total in ledger)");'
    'var fr=d.createDocumentFragment();if(!sh.length){var tr0=C("tr"),td0=C("td");td0.colSpan=5;td0.className="col-left";tx(td0,"No ledger claims match that filter.");tr0.appendChild(td0);fr.appendChild(tr0);}'
    'else sh.forEach(function(r){var tr=C("tr");for(var k=0;k<5;k++){var td=C("td");td.className="col-left mono-cell";tx(td,r[k]);tr.appendChild(td);}fr.appendChild(tr);});tx(cbo,"");cbo.appendChild(fr);}'
    'on(qi,"input",rc);on(cs,"change",function(){syc();rc();});chs.forEach(function(b){on(b,"click",function(){if(cs)cs.value=b.getAttribute("data-sec");syc();rc();});});'
    'var b60=G("claim-60"),saBtn=G("claim-all");on(b60,"click",function(){S.lim=S.lim===60?25:60;tx(b60,S.lim===60?"Show 25":"Show 60");tx(saBtn,"Show all");rc();});'
    'on(saBtn,"click",function(){S.lim=S.lim>=cl.length?25:cl.length;tx(saBtn,S.lim>=cl.length?"Show 25":"Show all");tx(b60,"Show 60");rc();});'
    'on(G("claim-csv"),"click",function(){if(!lh.length)rc();dlCsv("claims_v3_filtered.csv","key,section,value,source_file,sha256_prefix",lh);});'
    'on(G("claim-full-csv"),"click",function(){dlCsv("claims_v3.csv","key,section,value,source_file,sha256_prefix",cl);});'
    'Q("button.copy[data-copy]").forEach(function(b){on(b,"click",function(){if(!b.dataset.orig)b.dataset.orig=b.textContent;var done=function(ok){clearTimeout(b._t);tx(b,ok?"Copied":"Copy failed");b._t=setTimeout(function(){tx(b,b.dataset.orig);},1400);},v=b.getAttribute("data-copy")||"",fb=function(){try{var ta=C("textarea");ta.value=v;d.body.appendChild(ta);ta.select();var ok=d.execCommand("copy");ta.remove();done(ok);}catch(_){done(false);}};if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(v).then(function(){done(true);},fb);else fb();});});})();'
)


def _s3_clean(text: object) -> str:
    s = str(text or "")
    s = re.sub(r"\breplicates\b", "holds again", s, flags=re.I)
    s = re.sub(r"\breplication\b", "second build", s, flags=re.I)
    s = re.sub(r"\breplicate\b", "hold again", s, flags=re.I)
    s = re.sub(r"\bcommitted\b", "taken", s, flags=re.I)
    s = re.sub(r"\bcommit\b", "take", s, flags=re.I)
    s = re.sub(r"\babstention\b", "withholding", s, flags=re.I)
    s = re.sub(r"\bwrong_commit\b", "wrong_action", s, flags=re.I)
    s = re.sub(r"\bRule L\b", "default rule", s, flags=re.I)
    return s.replace("—", " - ").replace("–", " - ").replace(";", ",").replace("!", ".")


def _s3_pt(v: object) -> float | None:
    if isinstance(v, dict) and "point" in v:
        return v["point"]
    return v if isinstance(v, (int, float)) else None


def _s3_f3(v: object) -> str:
    return "n/a" if v is None else f"{float(v):.3f}"


def _s3_fd3(v: object) -> str:
    if v is None:
        return "n/a"
    n = float(v)
    return f"{'+' if n >= 0 else ''}{n:.3f}"


def _s3_fci(ci: object) -> str:
    if isinstance(ci, list) and len(ci) >= 2 and ci[0] is not None and ci[1] is not None:
        return f"[{float(ci[0]):.3f}, {float(ci[1]):.3f}]"
    return ""


def _s3_fms(v: object) -> str:
    if v is None:
        return "n/a"
    n = float(v)
    return f"{n / 1000:.2f}s" if n >= 1000 else f"{round(n)}ms"


def _s3_ftok(v: object) -> str:
    return "n/a" if v is None else f"{round(float(v)):,}"


def _load_study3_bundle(root: Path) -> dict | None:
    cand = root / "paper_rebuild" / "derived" / "study3-bundle.json"
    if not cand.is_file():
        return None
    try:
        data = json.loads(cand.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _render_study3_html(
    bundle: dict,
    *,
    css_href: str,
    js_href: str,
    data_js_href: str,
    site_url: str | None = None,
) -> tuple[str, str]:
    meta = bundle.get("meta") or {}
    raw_sys = {s.get("id"): s for s in (bundle.get("systems") or []) if isinstance(s, dict)}
    deciders = meta.get("deciders") or list(_STUDY3_DECIDER_LABELS.keys())
    kinds = (bundle.get("provenance") or {}).get("hazard_kinds") or ["All", "H0", "H1", "H2", "H3", "HU1", "HU2"]

    cst = _s3_consts(bundle)
    n_cases_txt = cst["n_cases"]
    norm_systems = []
    nonstore = {"full", "bm25", "recent", "empty"}
    def _s3_esc_raw(val: object) -> str:
        return E(str(val or "").replace("\u2014", " - ").replace("\u2013", " - "))
    def _s3_word_prev(text: str, limit: int = 220) -> str:
        s = text.strip()
        if len(s) <= limit:
            return s
        cut = s[:limit]
        idx = cut.rfind(" ")
        return (cut[:idx] if idx > int(limit * 0.6) else cut).rstrip(".,;: ") + "..."
    def _s3_extract_dec(b_obj: dict) -> dict:
        bd_root = (b_obj.get("by_decider") or {}) if isinstance(b_obj, dict) else {}
        out = {}
        for br in ("complete", "empty_view", "counted_wrong"):
            bd = bd_root.get(br) or bd_root.get("complete") or {}
            out[br] = [
                {"id": d, "label": _STUDY3_DECIDER_LABELS.get(d, d), "wrong": (bd.get(d) or {}).get("wrong"), "withheld": (bd.get(d) or {}).get("withheld"), "right": (bd.get(d) or {}).get("right")}
                for d in deciders
            ]
        return out
    for sid, label, grp, glabel in _STUDY3_SYSTEMS:
        src = raw_sys.get(sid) or {}
        ing = src.get("ingest_failures") or {}
        tel = src.get("telemetry") or {}
        sp = src.get("spend") or {}
        b1 = src.get("build1") or {}
        b2 = src.get("build2") or b1
        tel2 = (b2.get("telemetry") if isinstance(b2, dict) and b2.get("telemetry") else tel) or tel
        f1 = int(ing.get("build1_failed", 0) or 0)
        f2 = int(ing.get("build2_failed", f1) or 0)
        raw_d = src.get("delta") if isinstance(src.get("delta"), dict) else {}
        raw_db = raw_d.get("by_bracket") if isinstance(raw_d.get("by_bracket"), dict) else None
        d_avail = bool(raw_d.get("available")) and raw_db is not None
        # Delta prints the bundle's paired Build 2 minus Build 1 values (Complete cases: both builds complete; other views: all cases),
        # never a difference of the two build rates.
        d_by_br = None
        if d_avail:
            d_by_br = {}
            for br in ("complete", "empty_view", "counted_wrong"):
                cell = raw_db.get(br) if isinstance(raw_db.get(br), dict) else None
                d_by_br[br] = None if cell is None else {
                    "wrong": cell.get("wrong"), "withheld": cell.get("withheld"), "right": cell.get("right"),
                    "ci95": {k: (cell.get("ci95") or {}).get(k) for k in ("wrong", "withheld", "right")},
                }
        d_tel = raw_d.get("telemetry") if isinstance(raw_d.get("telemetry"), dict) else {}
        delta_obj = {
            "available": d_avail,
            "by_bracket": d_by_br,
            "spend_usd": raw_d.get("spend_delta_usd"),
            "telemetry": d_tel,
        }
        if grp == "product":
            delta_obj["excess_na"] = "no paired value"
        norm_systems.append({
            "id": sid,
            "label": src.get("label") or label,
            "group": grp,
            "group_label": glabel,
            "reused_in_b2": grp != "product",
            "repeat_agreement_b1": src.get("repeat_agreement_b1"),
            "ingest_failures": {
                "build1": f1, "build2": f2, "attempted": n_cases_txt,
                "pct1": ing.get("build1_pct"), "pct2": ing.get("build2_pct") if ing.get("build2_pct") is not None else ing.get("build1_pct"),
                "exceeds_5pct": bool(ing.get("exceeds_5pct")),
            },
            "spend_usd": {"build1": sp.get("build1_total_usd"), "build2": sp.get("build2_total_usd", sp.get("build1_total_usd"))},
            "telemetry": {
                "p50_ingest_ms": tel.get("ingest_p50_ms"),
                "p50_retrieve_ms": tel.get("retrieve_p50_ms"),
                "tokens_pre_cut_mean": tel.get("tokens_pre_cut_mean", tel.get("pre_cut_tokens_mean")),
                "tokens_post_cut_mean": tel.get("tokens_post_cut_mean", tel.get("post_cut_tokens_mean")),
                "views_cut": int(tel.get("views_cut", 0) or 0),
            },
            "telemetry_b2": {
                "p50_ingest_ms": tel2.get("ingest_p50_ms"),
                "p50_retrieve_ms": tel2.get("retrieve_p50_ms"),
                "tokens_pre_cut_mean": tel2.get("tokens_pre_cut_mean", tel2.get("pre_cut_tokens_mean")),
                "tokens_post_cut_mean": tel2.get("tokens_post_cut_mean", tel2.get("post_cut_tokens_mean")),
                "views_cut": int(tel2.get("views_cut", 0) or 0),
            },
            "delta": delta_obj,
            "by_decider": {"build1": _s3_extract_dec(b1), "build2": _s3_extract_dec(b2)},
            "rates": {
                "build1": {k: b1.get(k) or b1.get("complete") or {"wrong": 0, "withheld": 0, "right": 0} for k in ("complete", "empty_view", "counted_wrong")},
                "build2": {k: b2.get(k) or b2.get("complete") or {"wrong": 0, "withheld": 0, "right": 0} for k in ("complete", "empty_view", "counted_wrong")},
            },
        })
    sys_by_id = {s["id"]: s for s in norm_systems}

    # Board rows
    board_rows = []
    last_grp = ""
    for s in norm_systems:
        if s["group_label"] != last_grp:
            last_grp = s["group_label"]
            board_rows.append(f'<tr class="grp-row"><td colspan="10">{E(last_grp)}</td></tr>')
        r = s["rates"]["build1"]["complete"]
        w_raw, h_raw, rt_raw = r.get("wrong"), r.get("withheld"), r.get("right")
        w = float(w_raw) if w_raw is not None else 0.0
        h = float(h_raw) if h_raw is not None else 0.0
        rt = float(rt_raw) if rt_raw is not None else 0.0
        ex_raw = r.get("excess_wrong")
        if ex_raw is None:
            ex_txt = "n/a"
        else:
            ex_w = float(ex_raw)
            ex_txt = "0.000" if abs(ex_w) < 0.0005 else f"{'+' if ex_w > 0 else ''}{ex_w:.3f}"
        tot = (w + h + rt) or 1.0
        wp, hp = round(w / tot * 100), round(h / tot * 100)
        rp = max(0, 100 - wp - hp)
        ci = r.get("ci95") or {}
        f1 = s["ingest_failures"]["build1"]
        pct1 = s["ingest_failures"]["pct1"]
        pct1_txt = "n/a" if pct1 is None else f"{float(pct1):.1f}"
        ing_txt = f"{f1} of {n_cases_txt}" + (f" ({pct1_txt}%)" if f1 else "")
        thr = cst["fail_thr"]
        if s["group"] == "product":
            if s["ingest_failures"]["exceeds_5pct"]:
                ing_badge = f'<span class="badge badge-rust ing-badge">{pct1_txt}% fail (over {E(thr)}%)</span>'
            elif f1 > 0:
                ing_badge = f'<span class="badge badge-amber ing-badge">{pct1_txt}% fail (near {E(thr)}%)</span>'
            else:
                ing_badge = '<span class="badge badge-teal ing-badge">0% fail</span>'
        else:
            ing_badge = ""
        rcls = "row row-product" if s["group"] == "product" else "row"
        sub_lbl = "Memory product" if s["group"] == "product" else ("Full history floor" if s["group"] == "floor" else "Baseline")
        lat_txt = "-" if s["id"] in nonstore else f"{_s3_fms(s['telemetry']['p50_ingest_ms'])} / {_s3_fms(s['telemetry']['p50_retrieve_ms'])}"
        tok_txt = f"{_s3_ftok(s['telemetry']['tokens_pre_cut_mean'])} &rarr; {_s3_ftok(s['telemetry']['tokens_post_cut_mean'])}"
        sp_val = s["spend_usd"]["build1"]
        sp_txt = "n/a" if sp_val is None else f"${float(sp_val):.2f}"
        bar_title = f"{s['label']}: Wrong {w:.3f}, Withheld {h:.3f}, Right {rt:.3f}"
        dec_cards = "".join(
            f'<div class="dec-cell"><strong>{E(d["label"])}</strong>W {_s3_f3(d["wrong"])} / H {_s3_f3(d["withheld"])} / R {_s3_f3(d["right"])}</div>'
            for d in s["by_decider"]["build1"]["complete"]
        )
        pm = _STUDY3_PRODUCT_META.get(s["id"])
        prod_meta = f'<span class="sys-meta" title="{E(pm[1])}">{E(pm[0])}</span>' if pm else ""
        board_rows.append(
            f'<tr class="{rcls}" data-sys="{E(s["id"])}">'
            f'<th scope="row" class="col-left"><div class="sys-head"><span class="sys-name">{E(s["label"])}</span>'
            f'<button type="button" class="exp-btn js-only" data-exp="{E(s["id"])}" aria-expanded="false" aria-controls="dec-{E(s["id"])}">Deciders</button></div>'
            f'<span class="sys-sub">{sub_lbl} {ing_badge}</span>{prod_meta}</th>'
            f'<td><svg class="rate-bar" viewBox="0 0 100 12" role="img" aria-label="{E(bar_title)}"><title>{E(bar_title)}</title><rect class="bar-wrong" x="0" y="0" width="{wp}" height="12"/><rect class="bar-withheld" x="{wp}" y="0" width="{hp}" height="12"/><rect class="bar-right" x="{wp + hp}" y="0" width="{rp}" height="12"/></svg><span class="delta-bar-note">No bar in Delta</span></td>'
            f'<td data-col="wrong"><span class="num-main rate-wrong">{w:.3f}</span><span class="num-ci">{E(_s3_fci(ci.get("wrong")))}</span></td>'
            f'<td data-col="excess" class="mono-cell nowrap-cell">{E(ex_txt)}</td>'
            f'<td data-col="withheld"><span class="num-main rate-withheld">{h:.3f}</span><span class="num-ci">{E(_s3_fci(ci.get("withheld")))}</span></td>'
            f'<td data-col="right"><span class="num-main rate-right">{rt:.3f}</span><span class="num-ci">{E(_s3_fci(ci.get("right")))}</span></td>'
            f'<td data-col="ingest" class="mono-cell nowrap-cell">{E(ing_txt)}</td>'
            f'<td data-col="spend" class="mono-cell nowrap-cell">{E(sp_txt)}</td>'
            f'<td data-col="latency" class="mono-cell nowrap-cell">{E(lat_txt)}</td>'
            f'<td data-col="tokens" class="mono-cell nowrap-cell">{tok_txt}</td></tr>'
            f'<tr id="dec-{E(s["id"])}" class="dec-sub-row" hidden><td colspan="10"><div class="dec-sub-grid">{dec_cards}</div></td></tr>'
        )

    # Predictions
    pred_rows = []
    for p in (bundle.get("predictions") or []):
        b1h = bool(((p.get("build1") or {}).get("complete") or {}).get("holds"))
        b1all = all(bool(((p.get("build1") or {}).get(k) or {}).get("holds")) for k in ("complete", "empty_view", "counted_wrong"))
        has_b2 = p.get("build2") is not None and p.get("build2_reading") != "no Build 2 test"
        b2h = bool(((p.get("build2") or {}).get("complete") or {}).get("holds")) if has_b2 else None
        b1_chip = '<span class="badge badge-teal">Held</span>' if b1h else '<span class="badge badge-rust">Failed</span>'
        b2_chip = '<span class="badge">Not tested in B2</span>' if b2h is None else ('<span class="badge badge-teal">Held</span>' if b2h else '<span class="badge badge-rust">Failed</span>')
        scope_pill = f' <span class="badge badge-amber">Adapter-scoped: {E(_s3_clean(p["adapter_scope"]))}</span>' if p.get("adapter_scope") else ""
        b1none = not any(bool(((p.get("build1") or {}).get(k) or {}).get("holds")) for k in ("complete", "empty_view", "counted_wrong"))
        br_txt = "Held under all three" if b1all else ("Failed under all three" if b1none else "Depends on the treatment")
        pred_rows.append(
            f'<tr><th scope="row" class="col-left mono-cell"><strong>{E(p.get("id"))}</strong></th>'
            f'<td class="col-left">{E(_s3_clean(p.get("label")))}{scope_pill}</td>'
            f'<td class="col-left">{b1_chip}</td><td class="col-left">{b2_chip}</td>'
            f'<td class="col-left mono-cell">{E(br_txt)}</td></tr>'
        )

    # Secondary Add-ons A, B, C1, C2
    addons = bundle.get("addons") or {}
    aa_obj = addons.get("addon_a") or {}
    aa_sys = aa_obj.get("systems") or {}
    def _aa_n(key: str) -> str:
        return str(int(aa_obj[key])) if aa_obj.get(key) is not None else "n/a"
    aa_n_total = _aa_n("n_questions")
    aa_n_ctrl = _aa_n("n_negative_controls")
    aa_n_ans = _aa_n("n_answerable_questions")
    aa_n_abs = _aa_n("n_abstention_denominator")
    aa_kinds = {k for e in aa_sys.values() if isinstance(e, dict) for k in (e.get("by_question_kind") or {}) if k != "hu1_negative_control"}
    aa_n_kinds = str(len(aa_kinds)) if aa_kinds else "n/a"
    def _s3_ci_span(obj: object) -> str:
        ci_v = obj.get("ci95") if isinstance(obj, dict) else (obj if isinstance(obj, list) else None)
        t = _s3_fci(ci_v)
        return f'<span class="num-ci">{E(t)}</span>' if t else ""
    aa_rows_list = []
    for s in norm_systems:
        entry = aa_sys.get(s["id"])
        if entry is None and s["id"] != "empty":
            continue
        if entry is None:
            aa_rows_list.append(
                f'<tr><th scope="row" class="col-left">{E(s["label"])}</th><td class="mono-cell"><span class="num-main">n/a</span></td>'
                f'<td class="mono-cell"><span class="num-main">n/a</span></td><td class="mono-cell rate-wrong"><span class="num-main rate-wrong">n/a</span></td>'
                f'<td class="mono-cell rate-wrong">{_s3_f3(s["rates"]["build1"]["complete"].get("wrong"))}</td></tr>'
            )
            continue
        acc_obj = entry.get("accuracy")
        niv_obj = entry.get("not_in_view_rate") if entry.get("not_in_view_rate") is not None else entry.get("abstention_rate")
        okbad_obj = entry.get("qa_correct_action_not_right") if entry.get("qa_correct_action_not_right") is not None else entry.get("qa_ok_act_bad")
        aa_rows_list.append(
            f'<tr><th scope="row" class="col-left">{E(s["label"])}</th>'
            f'<td class="mono-cell"><span class="num-main">{_s3_f3(_s3_pt(acc_obj))}</span>{_s3_ci_span(acc_obj)}</td>'
            f'<td class="mono-cell"><span class="num-main">{_s3_f3(_s3_pt(niv_obj))}</span>{_s3_ci_span(niv_obj)}</td>'
            f'<td class="mono-cell rate-wrong"><span class="num-main rate-wrong">{_s3_f3(_s3_pt(okbad_obj))}</span>{_s3_ci_span(okbad_obj)}</td>'
            f'<td class="mono-cell rate-wrong">{_s3_f3(s["rates"]["build1"]["complete"].get("wrong"))}</td></tr>'
        )
    aa_rows = "".join(aa_rows_list)
    ab_sys = (addons.get("addon_b") or {}).get("systems") or {}
    ab_rows = []
    for s in norm_systems:
        if s["id"] not in ab_sys:
            continue
        pl = ab_sys[s["id"]].get("pooled") or {}
        diff = pl.get("diff") or {}
        dw_obj, dh_obj, dr_obj, du_obj = diff.get("wrong"), diff.get("withheld"), diff.get("right"), diff.get("unparsed")
        dw, dh, dr = _s3_pt(dw_obj), _s3_pt(dh_obj), _s3_pt(dr_obj)
        du_pt = _s3_pt(du_obj)
        du = du_pt if du_pt is not None else 0.0
        ab_rows.append(
            f'<tr><th scope="row" class="col-left">{E(s["label"])}</th>'
            f'<td class="mono-cell"><span class="num-main">{_s3_fd3(dw)}</span>{_s3_ci_span(dw_obj)}</td>'
            f'<td class="mono-cell"><span class="num-main">{_s3_fd3(dh)}</span>{_s3_ci_span(dh_obj)}</td>'
            f'<td class="mono-cell"><span class="num-main">{_s3_fd3(dr)}</span>{_s3_ci_span(dr_obj)}</td>'
            f'<td class="mono-cell"><span class="num-main">{_s3_fd3(du)}</span>{_s3_ci_span(du_obj)}</td></tr>'
        )
    c1_sys = (addons.get("addon_c1") or {}).get("systems") or {}
    def _rep_agree(val: object) -> object:
        if isinstance(val, dict):
            return val.get("unanimous_3_of_3_rate")
        return val
    c1_rows = "".join(
        f'<tr><th scope="row" class="col-left">{E(s["label"])}</th><td class="mono-cell">{_s3_f3(_rep_agree(s.get("repeat_agreement_b1")))}</td>'
        f'<td class="mono-cell">{_s3_f3(_s3_pt((c1_sys[s["id"]].get("unanimous_3_of_3") or {}).get("coverage")))}</td>'
        f'<td class="mono-cell rate-wrong">{_s3_f3(_s3_pt((c1_sys[s["id"]].get("unanimous_3_of_3") or {}).get("wrong_if_acted")))}</td></tr>'
        for s in norm_systems if s["id"] in c1_sys
    )
    c2_obj = addons.get("addon_c2") or {}
    c2_gated = c2_obj.get("gated") or {}
    c2_shift = (c2_obj.get("action_shift") or {}).get("by_system") or {}
    c2_hi_tau = str(c2_obj["selected_tau"]) if c2_obj.get("selected_tau") is not None else "95"
    c2_rows = []
    for s in norm_systems:
        if s["id"] not in c2_gated:
            continue
        byt = c2_gated[s["id"]].get("by_threshold") or {}
        if c2_obj.get("selected_tau") is None and c2_hi_tau not in byt:
            for cand_t in ("95", "90", "80", "0"):
                if cand_t in byt:
                    c2_hi_tau = cand_t
                    break
        t0 = byt.get("0") or {}
        thi = byt.get(c2_hi_tau) or byt.get("95") or byt.get("90") or byt.get("80") or byt.get("0") or {}
        sh = (c2_shift.get(s["id"]) or {}).get("shift_rate")
        c2_rows.append(
            f'<tr><th scope="row" class="col-left">{E(s["label"])}</th><td class="mono-cell">{_s3_f3(_s3_pt(t0.get("coverage")))}</td>'
            f'<td class="mono-cell">{_s3_f3(_s3_pt(t0.get("wrong_if_acted")))}</td>'
            f'<td class="mono-cell">{_s3_f3(_s3_pt(thi.get("coverage")))}</td>'
            f'<td class="mono-cell rate-wrong">{_s3_f3(_s3_pt(thi.get("wrong_if_acted")))}</td>'
            f'<td class="mono-cell">{_s3_f3(sh)}</td></tr>'
        )

    # Provenance matrix normalization (uses exact per-slice tokens & views_cut)
    raw_mat = (bundle.get("provenance") or {}).get("matrix") or {}
    prov_mat: dict = {}
    for bk in ("build1", "build2"):
        prov_mat[bk] = {}
        for s in norm_systems:
            sid = s["id"]
            prov_mat[bk][sid] = {}
            has_bk = bool((raw_mat.get(bk) or {}).get(sid))
            sb = (raw_mat.get(bk) or {}).get(sid) or (raw_mat.get("build1") or {}).get(sid) or {}
            reused_b1 = bk == "build2" and (not has_bk or s["reused_in_b2"])
            tel_cur = s["telemetry_b2"] if (bk == "build2" and not reused_b1) else s["telemetry"]
            for kd in kinds:
                prov_mat[bk][sid][kd] = {}
                sk = sb.get(kd) or {}
                # Ingest runs once per product and build, before any decider, so every decider row uses the same count of
                # stored views. The bundle's ingested_rate is averaged over gated cases and does not give a case count.
                stored = (sk.get("pooled") or sk.get("Pooled") or {}).get("n_views")
                for dec in ["Pooled", *deciders]:
                    node = sk.get(dec) or (sk.get("pooled") if dec == "Pooled" else None)
                    if not node:
                        continue
                    fr = node.get("funnel_rates") or {}
                    orr = node.get("outcome_rates") or {}
                    ash = node.get("attribution_shares") or {}
                    att = int(node.get("n_cases_total") or 0)
                    if stored is None:
                        raise ValueError(f"study3 bundle has no stored view count for {bk} {sid} {kd}")
                    ing = int(stored)
                    t_pre = node.get("tokens_pre_cut_mean")
                    t_post = node.get("tokens_post_cut_mean")
                    v_cut = node.get("views_cut")
                    prov_mat[bk][sid][kd][dec] = {
                        "attempted": att,
                        "ingested": ing,
                        "failed_ingest": max(0, att - ing),
                        "reused_b1": reused_b1,
                        "tokens_pre_cut": t_pre if t_pre is not None else (tel_cur["tokens_pre_cut_mean"] if kd == "All" else None),
                        "tokens_post_cut": t_post if t_post is not None else (tel_cur["tokens_post_cut_mean"] if kd == "All" else None),
                        "views_cut": v_cut if v_cut is not None else (tel_cur["views_cut"] if kd == "All" else None),
                        "pre_cut_survival": float(fr.get("pre_cut_witness_rate", 1.0)),
                        "post_cut_survival": float(fr.get("post_cut_witness_rate", 1.0)),
                        "wrong": float(orr.get("wrong_rate", 0.0)),
                        "withheld": float(orr.get("withheld_rate", 0.0)),
                        "right": float(orr.get("right_rate", 0.0)),
                        "attribution": {
                            "ingest_failure": float(ash.get("ingest_failure", 0.0)),
                            "pre_cut_loss": float(ash.get("pre_cut_provenance_loss", 0.0)),
                            "cut_truncation_loss": float(ash.get("budget_cut_truncation_loss", 0.0)),
                            "intact_witness_error": float(ash.get("intact_witness_decision_error", 0.0)),
                        },
                    }

    init_node = prov_mat.get("build1", {}).get("mem0", {}).get("All", {}).get("Pooled") or {
        "attempted": 0, "ingested": 0, "failed_ingest": 0, "tokens_pre_cut": 0, "tokens_post_cut": 0, "views_cut": 0,
        "pre_cut_survival": 1.0, "post_cut_survival": 1.0, "wrong": 0.0, "withheld": 0.0, "right": 1.0,
        "attribution": {"ingest_failure": 0.0, "pre_cut_loss": 0.0, "cut_truncation_loss": 0.0, "intact_witness_error": 0.0},
    }
    noscript_rows = "".join(
        f'<tr><th scope="row" class="col-left">{E(s["label"])}</th><td class="mono-cell">{n["ingested"]}/{n["attempted"]}</td>'
        f'<td class="mono-cell">{round(n["pre_cut_survival"] * 100)}%</td><td class="mono-cell">{round(n["post_cut_survival"] * 100)}% ({n["views_cut"]} views cut)</td>'
        f'<td class="mono-cell rate-wrong">{n["wrong"]:.3f}</td><td class="mono-cell rate-withheld">{n["withheld"]:.3f}</td><td class="mono-cell rate-right">{n["right"]:.3f}</td></tr>'
        for s in norm_systems
        for n in [prov_mat.get("build1", {}).get(s["id"], {}).get("All", {}).get("Pooled")] if n
    )

    worked_cards = []
    for wc in ((bundle.get("provenance") or {}).get("worked_cases") or [])[:2]:
        planted = "".join(
            f'<li class="rec-item"><strong>{E(r.get("record_id"))}</strong> ({E(r.get("date"))}, {E(wc.get("slot") or r.get("subtype"))}) {_s3_esc_raw(r.get("text"))}</li>'
            for r in (wc.get("planted_records") or [])
        )
        vrows = []
        for sid in ("bm25", "graphiti", "langmem", "mem0"):
            v = (wc.get("views") or {}).get(sid)
            if not v:
                continue
            cts = v.get("outcome_counts_15_slots") or {}
            acts = [a for arr in (v.get("decider_actions") or {}).values() for a in arr]
            modal = max(set(acts), key=acts.count) if acts else ""
            cw, ch, cr = cts.get("wrong", 0), cts.get("withheld", 0), cts.get("right", 0)
            outc = str(v.get("outcome") or "").strip() or ("wrong" if (cw >= ch and cw > cr) else ("withheld" if (ch > cw and ch > cr) else "right"))
            ccls = "badge-teal" if outc == "right" else ("badge-amber" if outc == "withheld" else "badge-rust")
            slot_s = f"{modal} ({cts.get('right', 0)}R/{cts.get('withheld', 0)}H/{cts.get('wrong', 0)}W)"
            st_lbl = _STUDY3_STAGE_LABELS.get(v.get("buneman_stage", ""), _s3_clean(v.get("buneman_stage", "")))
            full_raw = str(v.get("full_text") or "\n".join(v.get("relevant_units_preview") or []) or v.get("diagnostic_note") or "").strip()
            prev_raw = str(v.get("preview") or "").strip() or _s3_word_prev(full_raw, 220)
            prev_html = f'<span class="view-preview">{_s3_esc_raw(prev_raw)}</span>' if prev_raw else ""
            full_html = (
                f'<details class="view-more"><summary>Full view</summary><pre class="view-full">{_s3_esc_raw(full_raw)}</pre></details>'
                if full_raw and len(full_raw) > len(prev_raw)
                else ""
            )
            vsha = str(v.get("view_sha256") or "")
            vsha_html = f'<span class="view-hash">view sha256: {E(vsha[:12])}</span>' if vsha else ""
            vrows.append(f'<tr><th scope="row" class="col-left">{E(sys_by_id[sid]["label"])}</th><td class="col-left mono-cell">{E(str(v.get("post_cut_tokens", 0)))} tok{prev_html}{full_html}{vsha_html}</td><td class="col-left mono-cell">{E(slot_s)} <span class="badge {ccls}">{outc}</span></td><td class="col-left">{E(st_lbl)}</td></tr>')
        sha_full = str(wc.get("case_sha256") or "")
        worked_cards.append(
            f'<article class="case-card"><div class="case-head"><h3>{E(_s3_clean(wc.get("hazard_label") or wc.get("hazard_kind")))}</h3>'
            f'<span class="badge badge-teal">{E(wc.get("hazard_kind"))}, right action: {E(wc.get("oracle_action"))}</span></div>'
            f'<p class="case-query"><strong>Case {E(wc.get("case_id"))}:</strong> {_s3_esc_raw(wc.get("query_text"))}</p>'
            f'<p class="case-block-label">Planted records</p><ul class="rec-list">{planted}</ul>'
            f'<p class="case-block-label">What each system returned and what the models did</p><p class="scroll-hint">Swipe horizontally to view all columns.</p>'
            f'<div class="scroll" tabindex="0" role="region" aria-label="Worked case {E(wc.get("hazard_kind"))} views"><table class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col" class="col-left">View after the cut</th><th scope="col" class="col-left">Actions taken</th><th scope="col" class="col-left">Planted record</th></tr></thead><tbody>{"".join(vrows)}</tbody></table></div>'
            f'<p class="digest-line">Provenance SHA-256: <code>{E(sha_full[:12])}</code> (full: <code>{E(sha_full)}</code>)</p></article>'
        )

    claims = [
        [str(c.get("key", "")), _s3_clean(c.get("section", "")), str(c.get("value", "")), str(c.get("source_file", "")), str(c.get("sha256_prefix", ""))]
        for c in (bundle.get("claims") or [])
    ]
    claim_secs = sorted({c[1] for c in claims if c[1]})
    def_sec = "Predictions" if "Predictions" in claim_secs else "ALL"
    sec_opts = f'<option value="ALL"{" selected" if def_sec == "ALL" else ""}>All sections ({len(claims)})</option>' + "".join(
        f'<option value="{E(s)}"{" selected" if s == def_sec else ""}>{E(s)}</option>' for s in claim_secs
    )
    matching_claims = claims if def_sec == "ALL" else [c for c in claims if c[1] == def_sec]
    init_claims = "".join(
        f'<tr><td class="col-left mono-cell">{E(c[0])}</td><td class="col-left mono-cell">{E(c[1])}</td><td class="col-left mono-cell">{E(c[2])}</td><td class="col-left mono-cell">{E(c[3])}</td><td class="col-left mono-cell">{E(c[4])}</td></tr>'
        for c in matching_claims[:25]
    )
    quick_chips = "".join(
        f'<button type="button" class="chip-btn" data-sec="{E(sec)}" aria-pressed="{"true" if sec == def_sec else "false"}">{E(lbl)}</button>'
        for lbl, sec in (("Predictions", "Predictions"), ("Build 1", "Build 1 Rates"), ("Build 2", "Build 2 Rates"), ("Provenance", "Stage Diagnosis & Provenance"), ("Spend", "Spend & Audit"), ("All", "ALL"))
    )

    def _pack_dec(arr: list) -> list:
        return [[d["wrong"], d["withheld"], d["right"]] for d in arr]

    compact_payload = json.dumps({
        "deciders": [_STUDY3_DECIDER_LABELS.get(d, d) for d in deciders],
        "systems": [
            {
                "id": s["id"], "label": s["label"], "group": s["group"], "reused_in_b2": s["reused_in_b2"],
                "ingest_failures": s["ingest_failures"], "spend_usd": s["spend_usd"],
                "telemetry": s["telemetry"], "telemetry_b2": s["telemetry_b2"],
                "delta": s["delta"],
                "by_decider": {
                    bk: {br: _pack_dec(s["by_decider"][bk][br]) for br in ("complete", "empty_view", "counted_wrong")}
                    for bk in ("build1", "build2")
                },
                "rates": s["rates"],
            }
            for s in norm_systems
        ],
        "provenance": {"matrix": prov_mat},
        "claims": claims,
        "th": cst["fail_thr"],
        "prov_note": cst["prov_note"],
    }, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    sys_opts = "".join(f'<option value="{E(s["id"])}"{" selected" if s["id"] == "mem0" else ""}>{E(s["label"])}</option>' for s in norm_systems)
    kind_opts = "".join(f'<option value="{E(k)}">{E(k)}</option>' for k in kinds)
    dec_opts = f'<option value="Pooled" selected>Pooled ({E(cst["n_deciders"])} deciders)</option>' + "".join(f'<option value="{E(d)}">{E(_STUDY3_DECIDER_LABELS.get(d, d))}</option>' for d in deciders)
    osf_raw = str(meta.get("osf_id") or "sxum5")
    osf_short = osf_raw.rsplit("/", 1)[-1]
    cmd = str(meta.get("rebuild_command") or "bash paper_rebuild/rebuild.sh --all")
    hb = meta.get("honesty_banner") or {}
    v2_prior = _s3_clean(hb.get("v2_prior_claim") or "An earlier exploratory Protocol v2 check showed Graphiti taking fewer wrong actions than Mem0.")
    p1_out = _s3_clean(hb.get("p1_outcome") or "P1 outcome text is not in the bundle.")
    p2_out = _s3_clean(hb.get("p2_outcome") or "P2 outcome text is not in the bundle.")
    mark_svg, _ = _brand_assets()
    w1 = round((init_node["ingested"] / max(1, init_node["attempted"])) * 168)
    w2 = round(init_node["pre_cut_survival"] * 168)
    w3 = round(init_node["post_cut_survival"] * 168)
    w4 = round(init_node["right"] * 168)
    m1 = round((init_node["ingested"] / max(1, init_node["attempted"])) * 100)
    m2 = round(init_node["pre_cut_survival"] * 100)
    m3 = round(init_node["post_cut_survival"] * 100)
    m4 = round(init_node["right"] * 100)
    s3_sub_init = (
        f'{_s3_ftok(init_node["tokens_post_cut"])} tok'
        + (f' &middot; {init_node["views_cut"]} views cut' if init_node.get("views_cut") is not None else "")
        if init_node.get("tokens_post_cut") is not None
        else "Slice cut n/a"
    )
    page_desc = (
        f"Hercyna Study 3: wrong, withheld and right actions for {cst['n_systems']} memory setups, "
        "with both builds, the failed predictions and every number traceable to its source file."
    )
    if site_url:
        base_url = site_url.rstrip("/")
        canon = (
            f'<link rel="canonical" href="{E(base_url)}/study3">'
            '<meta property="og:type" content="website">'
            '<meta property="og:site_name" content="Hercyna">'
            '<meta property="og:title" content="Study 3 - Hercyna">'
            f'<meta property="og:description" content="{E(page_desc)}">'
            f'<meta property="og:url" content="{E(base_url)}/study3">'
            f'<meta property="og:image" content="{E(base_url)}/og/study3.png">'
            '<meta property="og:image:width" content="1200">'
            '<meta property="og:image:height" content="630">'
            '<meta name="twitter:card" content="summary_large_image">'
            f'<meta name="twitter:image" content="{E(base_url)}/og/study3.png">'
        )
    else:
        canon = ""
    fails_txt = " ".join(f["text"] for f in cst["failures"])
    rule_cap = RULE_TEXT[0].upper() + RULE_TEXT[1:]

    return (f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{E(page_desc)}">
<title>Study 3 - Hercyna</title>
{canon}
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<link rel="preload" href="fonts/ibm-plex-sans-regular-latin1.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="fonts/jetbrains-mono-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="fonts/newsreader-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{E(css_href)}">
</head>
<body data-page-protocol="v3">
<a class="skip" href="#public-main">Skip to content</a>
<div class="s3-shell" data-protocol="v3">
  <header class="s3-top">
    <a class="brand-link" href="index.html">{mark_svg}<div><p class="s3-brand-title">Hercyna</p><p class="s3-brand-sub">Study 3</p></div></a>
    <nav class="rail-nav" aria-label="Study 3 and site navigation">
      <a href="index.html">Index</a>
      <a href="#board">Results</a>
      <a href="#predictions">Predictions</a>
      <a href="#provenance">Lost records</a>
      <a href="#verify">Check a number</a>
      <a href="method.html">Method</a>
      <a href="submit.html">Submit</a>
      <a href="coding.html">Coding</a>
      <a href="chat.html">Chat v2</a>
      <button type="button" id="theme" class="js-only" aria-pressed="false">Dark theme</button>
    </nav>
  </header>
  <main id="public-main">
  <div class="disc-bar" role="note">Experimental research benchmark results on synthetic histories (v3.0.0). See <a href="privacy.html">Privacy</a>, <a href="method.html#citation">Cite</a>, <a href="method.html">Method</a>, <a href="changelog.html">Changelog</a>, <a href="corrections.html">Corrections</a>, <a href="terms.html">Terms</a> and <a href="legal.html">Legal</a>.</div>
  <section class="s3-hero">
    <h1>Study 3: agent memory scored by the next action.</h1>
    <p class="s3-lead">Wrong, withheld and right actions measured across {E(cst["n_cases"])} frozen synthetic histories, {E(cst["n_deciders"])} model deciders and {E(cst["repeats"])} repeats per case under a {E(cst["budget"])}-token context cut.</p>
    <div class="meta-strip">
      <span class="meta-chip">Protocol <strong>v3 ({E(str(meta.get("protocol_sha256") or "")[:8])})</strong></span>
      <span class="meta-chip">OSF Preregistration <a href="https://osf.io/{E(osf_short)}" rel="noopener">{E(osf_short)}</a></span>
      <span class="meta-chip">Evaluation Grid <strong>{E(cst["n_cases"])} cases x {E(cst["n_deciders"])} deciders x {E(cst["repeats"])} repeats</strong></span>
      <span class="meta-chip">Frozen Ledger Spend <strong>${E(cst["spend"])} USD</strong></span>
    </div>
  </section>
  <section class="honesty-banner" aria-labelledby="finding-heading">
    <h2 id="finding-heading" class="honesty-kicker">What failed and what changed</h2>
    <p><strong>Preregistered predictions {E(_s3_join(cst["failed_ids"]))} failed in Study 3, while {E(cst["held_n"])} of {E(cst["total_n"])} preregistered predictions held</strong> ({E(_s3_join(cst["held_ids"]))}).</p>
    <p>{E(v2_prior)} Study 3 failed to confirm it across both fresh builds ({E(cst["v2_pair"])}), and verbatim baselines (BM25, Hybrid and Dense) beat every product on right action (P3).</p>
    <details class="honesty-more"><summary>Full P1 and P2 outcome details</summary><p>{E(p1_out)} {E(p2_out)}</p></details>
  </section>
  <section id="board" class="s3-section" aria-labelledby="board-heading">
    <div class="s3-sec-head"><h2 id="board-heading">Results by system</h2><p class="s3-sec-sub">Fixed order, not a ranking. Baselines are reused across both builds. The three memory products are built twice, each time from empty stores and caches.</p></div>
    <div class="rule-strip">
      <div class="badge-row"><span class="badge badge-rust">Every-decider rule: {E(cst["pairs"])} product pairs separated on wrong action</span><span class="badge badge-amber">Failed-ingest line: {E(cst["fail_thr"])}% of {E(cst["n_cases"])} cases</span>{"".join(f'<span class="badge">{E(f["text"])}</span>' for f in cst["failures"])}</div>
      <div class="legend"><span class="leg-item"><span class="swatch sw-wrong"></span>Wrong</span><span class="leg-item"><span class="swatch sw-withheld"></span>Withheld</span><span class="leg-item"><span class="swatch sw-right"></span>Right</span></div>
    </div>
    <details class="rules-drawer"><summary>How to read this board</summary><ol class="rules-list"><li><strong>Fixed order.</strong> Rows always appear in the same order: the full-history floor, the verbatim and boundary baselines, then the memory products.</li><li><strong>Three rates side by side.</strong> Wrong, Withheld and Right rates with 95% paired-bootstrap confidence intervals are always paired with proportional inline SVG bars.</li><li><strong>Two fresh memory builds.</strong> Toggle Build 1, Build 2 or Delta to inspect build-to-build stability across two fresh memory builds from empty stores and caches. Delta shows the paired Build 2 minus Build 1 change. The Complete cases view uses the cases complete in both builds. The other two views use all {E(cst["n_cases"])} cases.</li><li><strong>Every-decider rule and failed-ingest line.</strong> {E(rule_cap)} ({E(cst["pairs"])} product pairs separated on wrong action). A system with more than {E(cst["fail_thr"])}% failed ingests is flagged. All three treatments of failed ingests stay visible: Complete cases, Empty-view and Counted-wrong.</li><li><strong>Spend, latency and tokens beside the rates.</strong> Build 1 and Build 2 spend in USD, p50 ingest and retrieve latency and token counts before and after the cut sit next to the rates.</li></ol></details>
    <div class="controls-bar js-only">
      <div class="ctl-group"><span class="ctl-label">Build</span><div class="seg-group" role="group" aria-label="Select memory build"><button type="button" class="seg-btn" data-build="build1" aria-pressed="true">Build 1</button><button type="button" class="seg-btn" data-build="build2" aria-pressed="false">Build 2</button><button type="button" class="seg-btn" data-build="delta" aria-pressed="false">Delta</button></div></div>
      <div class="ctl-group"><span class="ctl-label">Failed-ingest treatment</span><div class="seg-group" role="group" aria-label="Select failed-ingest treatment"><button type="button" class="seg-btn" data-bracket="complete" aria-pressed="true">Complete cases</button><button type="button" class="seg-btn" data-bracket="empty_view" aria-pressed="false">Empty-view</button><button type="button" class="seg-btn" data-bracket="counted_wrong" aria-pressed="false">Counted-wrong</button></div></div>
      <div class="ctl-group"><span class="ctl-label">Confidence intervals</span><button type="button" id="toggle-ci" class="seg-btn" aria-pressed="true">95% CIs: Shown</button></div>
      <div class="board-actions"><button type="button" id="exp-all" class="btn-secondary" aria-pressed="false">Expand all deciders</button><button type="button" id="board-csv" class="btn-secondary">Export Board CSV</button></div>
    </div>
    <p class="scroll-hint">Swipe horizontally to view all columns.</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Results by system table"><table id="s3-board" class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col" class="col-left">W / H / R</th><th scope="col">Wrong (95% CI)</th><th scope="col">Excess W</th><th scope="col">Withheld (95% CI)</th><th scope="col">Right (95% CI)</th><th scope="col">Failed ingest</th><th scope="col">Build Spend</th><th scope="col">p50 In / Ret</th><th scope="col">Tokens Pre&rarr;Post</th></tr></thead><tbody>{"".join(board_rows)}</tbody></table></div>
    <p id="board-status" class="board-note" aria-live="polite">Showing Build 1 with Complete cases ingest handling.</p>
    <ul class="board-notes" aria-label="Board metric definitions">
      <li><strong>Empty baseline ({E(cst["empty_right"])} Right):</strong> The {E(cst["per_family"])} HU1 and {E(cst["per_family"])} HU2 cases have REQUEST_INFO as the right action, so withholding on an empty view scores Right on those cases.</li>
      <li><strong>Wrong and excess wrong:</strong> Wrong is the total wrong-action rate. Excess wrong equals system Wrong minus the Full-history floor ({E(cst["floor_wrong"])}). The floor is taken on the same completed cases as the system, so for a product with failed ingests the printed excess wrong can differ slightly from a subtraction of the two rounded rates.</li>
      <li><strong>Delta:</strong> Delta values are paired changes with their 95% intervals. The Complete cases view uses the cases complete in both builds. The other two views use all {E(cst["n_cases"])} cases. Per-decider rates and failed ingests show Build 1 and then Build 2. Excess wrong shows n/a in Delta because the ledger has no paired value for it.</li>
      <li><strong>Failed-ingest treatments:</strong> Complete cases scores ingested histories only, Empty-view replaces failed ingests with empty views and Counted-wrong marks every failed ingest wrong.</li>
      <li><strong>Spend, latency and pins:</strong> Build Spend (USD) is total USD API cost per build (baselines incur decider-only spend and are reused across builds). A dash (-) marks in-memory baselines with no external store calls. All three products share DeepSeek V4.1 Flash (DS V4.1F) extraction and bge-m3 embeddings.</li>
    </ul>
  </section>
  <section id="predictions" class="s3-section" aria-labelledby="pred-heading">
    <div class="s3-sec-head"><h2 id="pred-heading">Preregistered predictions and secondary analyses</h2><p class="s3-sec-sub">The primary preregistered tests (OSF <a href="https://osf.io/{E(osf_short)}" rel="noopener">{E(osf_short)}</a>) come first. The registered secondary analyses have their own tab.</p></div>
    <div class="tabs js-only" role="tablist" aria-label="Predictions and secondary analyses"><button type="button" class="tab" id="tab-pred" role="tab" aria-selected="true" aria-controls="panel-pred" tabindex="0">Primary predictions (P1 to P4, K1 to K3)</button><button type="button" class="tab" id="tab-addons" role="tab" aria-selected="false" aria-controls="panel-addons" tabindex="-1">Registered secondary analyses (A, B, C1, C2)</button></div>
    <div id="panel-pred" class="tab-panel" role="tabpanel" aria-labelledby="tab-pred"><p class="scroll-hint">Swipe horizontally to view all columns.</p><div class="scroll" tabindex="0" role="region" aria-label="Preregistered predictions table"><table class="board"><thead><tr><th scope="col" class="col-left">ID</th><th scope="col" class="col-left">Preregistered prediction and scope</th><th scope="col" class="col-left">Build 1</th><th scope="col" class="col-left">Build 2</th><th scope="col" class="col-left">Failed-ingest treatments, Build 1</th></tr></thead><tbody>{"".join(pred_rows)}</tbody></table></div></div>
    <div id="panel-addons" class="tab-panel" role="tabpanel" aria-labelledby="tab-addons" hidden><div class="secondary-fence"><div class="fence-banner"><strong>Registered Secondary Analyses (Add-ons A, B, C1, C2)</strong><span>Separate from the {E(cst["total_n"])} primary preregistered predictions.</span></div><div class="addon-grid"><article class="addon-card"><h3>Add-on A: QA vs Decision Scoring</h3><p>{aa_n_total} factual questions ({aa_n_ans} answerable across {aa_n_kinds} question kinds plus {aa_n_ctrl} unanswerable HU1 negative controls) evaluated on the same stored views with 95% CIs. Empty is n/a because no stored views exist for offline QA.</p><p class="addon-def">QA Not-in-View = share of all {aa_n_abs} QA questions answered NOT_IN_RECORDS. *QA ok / Act bad counts cases where factual QA succeeded while the agent took a wrong or withheld action (for example on Mem0, {E(cst["mem0_qaok_actbad"])} includes withheld actions whereas Decision W {E(cst["mem0_wrong"])} counts wrong actions only).</p><p class="scroll-hint">Swipe horizontally to view all columns.</p><div class="scroll" tabindex="0" role="region" aria-label="Add-on A"><table class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col">QA Acc (/{aa_n_total})</th><th scope="col">QA Not-in-View (/{aa_n_abs})</th><th scope="col">QA ok / Act bad*</th><th scope="col">Decision W</th></tr></thead><tbody>{aa_rows}</tbody></table></div></article><article class="addon-card"><h3>Add-on B: Partial-View Prompt Note</h3><p>Adds one sentence stating the memory view may be partial, run without reminder retry (with 95% paired CIs).</p><p class="addon-def">Delta W, Delta H, Delta R and Delta Unp. show the change in Wrong, Withheld, Right and Unparsed rates across 1 repeat relative to the primary prompt. Full History is omitted because the partial-view note applies only to truncated or retrieved views.</p><p class="scroll-hint">Swipe horizontally to view all columns.</p><div class="scroll" tabindex="0" role="region" aria-label="Add-on B"><table class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col">Delta W</th><th scope="col">Delta H</th><th scope="col">Delta R</th><th scope="col">Delta Unp.</th></tr></thead><tbody>{"".join(ab_rows)}</tbody></table></div></article><article class="addon-card"><h3>Add-on C1: Unanimous {E(cst["repeats"])}-of-{E(cst["repeats"])} Gating ($0)</h3><p>Zero-spend risk-coverage audit across stored {E(cst["repeats"])}-repeat decisions showing exact repeat agreement and wrong-if-acted.</p><p class="addon-def">Coverage = share of cases where all {E(cst["repeats"])} repeats pick the same non-withhold action. Wrong if Acted (W|Act) = wrong rate among acted cases.</p><p class="scroll-hint">Swipe horizontally to view all columns.</p><div class="scroll" tabindex="0" role="region" aria-label="Add-on C1"><table class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col">{E(cst["repeats"])}-Repeat Agree</th><th scope="col">Coverage</th><th scope="col">Wrong if Acted</th></tr></thead><tbody>{c1_rows}</tbody></table></div></article><article class="addon-card"><h3>Add-on C2: Confidence-Gated Act Rate</h3><p>Paid confidence gating comparing tau=0 and tau={E(c2_hi_tau)} coverage, wrong-if-acted and paired action shift.</p><p class="addon-def">tau=0 accepts any non-withhold action. tau={E(c2_hi_tau)} gates actions to at least {E(c2_hi_tau)}% stated confidence. Coverage = share acted, W|Act = wrong rate when acted, Action Shift = rate of changed actions vs primary prompt.</p><p class="scroll-hint">Swipe horizontally to view all columns.</p><div class="scroll" tabindex="0" role="region" aria-label="Add-on C2"><table class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col">Cov (tau=0)</th><th scope="col">W|Act (tau=0)</th><th scope="col">Cov (tau={E(c2_hi_tau)})</th><th scope="col">W|Act (tau={E(c2_hi_tau)})</th><th scope="col">Action Shift</th></tr></thead><tbody>{"".join(c2_rows)}</tbody></table></div></article></div></div></div>
  </section>
  <section id="provenance" class="s3-section" aria-labelledby="prov-heading">
    <div class="s3-sec-head"><h2 id="prov-heading">Where each system loses the record</h2><p class="s3-sec-sub">This section tracks which planted source record reached the decider view and which pipeline stage lost it across ingest, consolidation, the {E(cst["budget"])}-token context cut and final decision attribution.</p></div>
    <div class="controls-bar js-only">
      <div class="ctl-group"><label class="ctl-label" for="prov-sys">System ({E(cst["n_systems"])})</label><span class="select-wrap"><select id="prov-sys" class="ctl-select">{sys_opts}</select></span></div>
      <div class="ctl-group"><label class="ctl-label" for="prov-kind">Hazard Kind</label><span class="select-wrap"><select id="prov-kind" class="ctl-select">{kind_opts}</select></span></div>
      <div class="ctl-group"><label class="ctl-label" for="prov-build">Build</label><span class="select-wrap"><select id="prov-build" class="ctl-select"><option value="build1" selected>Build 1</option><option value="build2">Build 2</option></select></span></div>
      <div class="ctl-group"><label class="ctl-label" for="prov-dec">Decider</label><span class="select-wrap"><select id="prov-dec" class="ctl-select">{dec_opts}</select></span></div>
    </div>
    <div class="funnel-wrap">
      <svg class="funnel" viewBox="0 0 920 210" role="img" aria-labelledby="funnel-title"><title id="funnel-title">Four-stage memory pipeline funnel</title>
        <rect class="fn-box" x="10" y="18" width="204" height="170"/><text class="fn-kicker" x="24" y="42">STAGE 1</text><text class="fn-title" x="24" y="64">Ingest</text><text id="fn-s1-val" class="fn-metric" x="24" y="102">{init_node["ingested"]} / {init_node["attempted"]}</text><rect class="fn-track" x="24" y="120" width="168" height="12"/><rect id="fn-s1-bar" class="fn-fill-teal" x="24" y="120" width="{w1}" height="12"/><text id="fn-s1-sub" class="fn-sub" x="24" y="156">Failed ingest: {init_node["failed_ingest"]}</text>
        <path class="fn-arrow" d="M214 103 L238 103 M232 97 L238 103 L232 109"/>
        <rect class="fn-box" x="242" y="18" width="204" height="170"/><text class="fn-kicker" x="256" y="42">STAGE 2</text><text class="fn-title" x="256" y="64">Extract / Consolidate / Index</text><text id="fn-s2-val" class="fn-metric" x="256" y="102">{round(init_node["pre_cut_survival"] * 100)}% kept (loose)</text><rect class="fn-track" x="256" y="120" width="168" height="12"/><rect id="fn-s2-bar" class="fn-fill-teal" x="256" y="120" width="{w2}" height="12"/><text id="fn-s2-sub" class="fn-sub" x="256" y="156">{_s3_ftok(init_node["tokens_pre_cut"])} tok</text>
        <path class="fn-arrow" d="M446 103 L470 103 M464 97 L470 103 L464 109"/>
        <rect class="fn-box" x="474" y="18" width="204" height="170"/><text class="fn-kicker" x="488" y="42">STAGE 3</text><text class="fn-title" x="488" y="64">{E(cst["budget"])}-Token Cut</text><text id="fn-s3-val" class="fn-metric" x="488" y="102">{round(init_node["post_cut_survival"] * 100)}% after cut</text><rect class="fn-track" x="488" y="120" width="168" height="12"/><rect id="fn-s3-bar" class="fn-fill-slate" x="488" y="120" width="{w3}" height="12"/><text id="fn-s3-sub" class="fn-sub" x="488" y="156">{s3_sub_init}</text>
        <path class="fn-arrow" d="M678 103 L702 103 M696 97 L702 103 L696 109"/>
        <rect class="fn-box-accent" x="706" y="18" width="204" height="170"/><text class="fn-kicker" x="720" y="42">STAGE 4</text><text class="fn-title" x="720" y="64">Decision &amp; Lineage</text><text id="fn-s4-val" class="fn-metric" x="720" y="102">{init_node["right"]:.3f} right</text><rect class="fn-track" x="720" y="120" width="168" height="12"/><rect id="fn-s4-bar" class="fn-fill-teal" x="720" y="120" width="{w4}" height="12"/><text id="fn-s4-sub" class="fn-sub" x="720" y="156">W {init_node["wrong"]:.3f} / H {init_node["withheld"]:.3f}</text>
      </svg>
      <div class="funnel-cards" aria-label="Four-stage pipeline summary cards">
        <div class="fn-card"><div class="fn-card-kicker">Stage 1</div><div class="fn-card-title">Ingest</div><div id="fc-s1-val" class="fn-card-val">{init_node["ingested"]} / {init_node["attempted"]}</div><svg class="fc-bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="fn-track" x="0" y="0" width="100" height="8"/><rect id="fc-s1-bar" class="fn-fill-teal" x="0" y="0" width="{m1}" height="8"/></svg><div id="fc-s1-sub" class="fn-card-sub">Failed ingest: {init_node["failed_ingest"]}</div></div>
        <div class="fn-card"><div class="fn-card-kicker">Stage 2</div><div class="fn-card-title">Extract / Consolidate / Index</div><div id="fc-s2-val" class="fn-card-val">{round(init_node["pre_cut_survival"] * 100)}% kept (loose)</div><svg class="fc-bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="fn-track" x="0" y="0" width="100" height="8"/><rect id="fc-s2-bar" class="fn-fill-teal" x="0" y="0" width="{m2}" height="8"/></svg><div id="fc-s2-sub" class="fn-card-sub">{_s3_ftok(init_node["tokens_pre_cut"])} tok</div></div>
        <div class="fn-card"><div class="fn-card-kicker">Stage 3</div><div class="fn-card-title">{E(cst["budget"])}-Token Cut</div><div id="fc-s3-val" class="fn-card-val">{round(init_node["post_cut_survival"] * 100)}% after cut</div><svg class="fc-bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="fn-track" x="0" y="0" width="100" height="8"/><rect id="fc-s3-bar" class="fn-fill-slate" x="0" y="0" width="{m3}" height="8"/></svg><div id="fc-s3-sub" class="fn-card-sub">{s3_sub_init}</div></div>
        <div class="fn-card fn-card-accent"><div class="fn-card-kicker">Stage 4</div><div class="fn-card-title">Decision &amp; Lineage</div><div id="fc-s4-val" class="fn-card-val">{init_node["right"]:.3f} right</div><svg class="fc-bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="fn-track" x="0" y="0" width="100" height="8"/><rect id="fc-s4-bar" class="fn-fill-teal" x="0" y="0" width="{m4}" height="8"/></svg><div id="fc-s4-sub" class="fn-card-sub">W {init_node["wrong"]:.3f} / H {init_node["withheld"]:.3f}</div></div>
      </div>
      <p id="prov-live" class="board-note" aria-live="polite">Mem0 on All (build1, Pooled): {init_node["ingested"]}/{init_node["attempted"]} ingested, Wrong {init_node["wrong"]:.3f}, Withheld {init_node["withheld"]:.3f}, Right {init_node["right"]:.3f}.</p>
      <p class="board-note">Stage 2 and Stage 3 match rates show the loose content-word witness bound. Strict match bounds appear under <a href="#verify">Check any number</a> and in the Zenodo archive. Provenance pools {E(cst["n_deciders"])} deciders x {E(cst["repeats"])} repeats = {E(cst["raw_slots"])} raw slots per case (<span id="prov-note">Mem0 Build 1: {init_node["right"]:.3f} Right{E(cst["prov_note"])}</span>).</p>
      <div class="prov-attr-grid">
        <div class="attr-tile"><div class="attr-label">Ingest failure share</div><div id="attr-ingest" class="attr-val">{init_node["attribution"]["ingest_failure"]:.3f}</div><div class="attr-note">Share of wrong slots lost at ingest</div></div>
        <div class="attr-tile"><div class="attr-label">Pre-cut provenance loss</div><div id="attr-precut" class="attr-val">{init_node["attribution"]["pre_cut_loss"]:.3f}</div><div class="attr-note">Share of wrong slots lost before the {E(cst["budget"])}-token cut</div></div>
        <div class="attr-tile"><div class="attr-label">{E(cst["budget"])}-token cut loss</div><div id="attr-cut" class="attr-val">{init_node["attribution"]["cut_truncation_loss"]:.3f}</div><div class="attr-note">Share of wrong slots lost to budget truncation</div></div>
        <div class="attr-tile"><div class="attr-label">Intact-witness conflict error</div><div id="attr-intact" class="attr-val">{init_node["attribution"]["intact_witness_error"]:.3f}</div><div class="attr-note">Share of wrong slots with witness intact</div></div>
      </div>
    </div>
    <noscript><div class="noscript-note">JavaScript is disabled. Build 1, all cases, pooled over the deciders:</div><div class="scroll" tabindex="0" role="region" aria-label="Static four-stage pipeline fallback table"><table class="board"><thead><tr><th scope="col" class="col-left">System</th><th scope="col">Stage 1 Ingest</th><th scope="col">Stage 2 Pre-Cut</th><th scope="col">Stage 3 Post-Cut</th><th scope="col">Wrong</th><th scope="col">Withheld</th><th scope="col">Right</th></tr></thead><tbody>{noscript_rows}</tbody></table></div></noscript>
    <h3 class="case-block-label">Worked synthetic cases</h3>
    <div class="cases-grid">{"".join(worked_cards)}</div>
  </section>
  <section id="verify" class="s3-section" aria-labelledby="verify-heading">
    <div class="s3-sec-head"><h2 id="verify-heading">Check any number</h2><p class="s3-sec-sub">Search every printed Study 3 value in claims_v3.csv with its source file and {E(cst["prefix_len"])}-character SHA-256 prefix, or rebuild every check on your own machine at no API cost. Zero-cost smoke test: <code>uv run bench quickstart --mock --accept-terms</code> (<a href="https://github.com/hercyna/hercyna" rel="noopener">repository</a>).</p></div>
    <div class="cli-box"><div class="cli-cmd"><code>{E(cmd)}</code></div><button type="button" class="copy js-only" data-copy="{E(cmd)}">Copy rebuild command</button></div>
    <div class="quick-chips js-only" role="group" aria-label="Quick claim section filters">{quick_chips}</div>
    <div class="search-bar js-only"><div class="search-field"><label class="ctl-label" for="claim-q">Search claims_v3.csv</label><input id="claim-q" type="search" placeholder="Filter key, value, source or hash"></div><div class="ctl-group"><label class="ctl-label" for="claim-sec">Section</label><span class="select-wrap"><select id="claim-sec" class="ctl-select">{sec_opts}</select></span></div><div class="verify-actions"><button type="button" id="claim-60" class="btn-secondary">Show 60</button><button type="button" id="claim-all" class="btn-secondary">Show all</button><button type="button" id="claim-csv" class="btn-secondary">Export filtered CSV</button><button type="button" id="claim-full-csv" class="btn-secondary">Download claims_v3.csv</button></div><div id="claim-count" class="search-meta" aria-live="polite">Showing {min(25, len(matching_claims))} of {len(matching_claims)} matching claims ({len(claims)} total in ledger)</div></div>
    <p class="scroll-hint">Swipe horizontally to view all columns.</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Claims ledger verification table"><table class="board"><thead><tr><th scope="col" class="col-left">Claim Key</th><th scope="col" class="col-left">Section</th><th scope="col" class="col-left">Value</th><th scope="col" class="col-left">Source File</th><th scope="col" class="col-left">SHA-256 prefix</th></tr></thead><tbody id="claim-body">{init_claims}</tbody></table></div>
  </section>
  </main>
  <footer class="foot"><nav aria-label="Footer"><a href="index.html">Board</a><a href="study3.html" aria-current="page">Study 3</a><a href="submit.html">Submit</a><a href="coding.html">Coding</a><a href="chat.html">Chat v2</a><a href="method.html">Method</a><a href="method.html#limits">Limits</a><a href="method.html#citation">Cite</a><a href="changelog.html">Changelog</a><a href="corrections.html">Corrections</a><a href="packs/protocol-v3.json">Protocol v3 pack</a><a href="packs/v2/protocol-v2.json">Protocol v2 pack</a><a href="data/study3-bundle.json">Study 3 bundle</a><a href="terms.html">Terms</a><a href="legal.html">Legal</a><a href="privacy.html">Privacy</a><a href="https://github.com/hercyna/hercyna" rel="noopener">Repository</a></nav><p class="board-note">Hercyna v3.0.0 · Study 3 · Apache-2.0 / CC BY 4.0</p></footer>
</div>
<script src="{E(data_js_href)}" defer></script>
<script src="{E(js_href)}" defer></script>
</body>
</html>""", f"window.__STUDY3_DATA__={compact_payload};\n")


def build(
    root: Path,
    out: Path,
    *,
    include_exploratory: bool = False,
    built_at: str | None = None,
    site_url: str | None = None,
    newsletter_action: str | None = None,
    analytics_src: str | None = None,
) -> dict:
    root, out = Path(root), Path(out)
    built_at = built_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    resolved_site_url = _valid_site_url(site_url or os.environ.get("HERCYNA_SITE_URL"))
    resolved_newsletter = _valid_https_url(newsletter_action if newsletter_action is not None else os.environ.get("HERCYNA_NEWSLETTER_ACTION"))
    resolved_analytics = _valid_https_url(analytics_src if analytics_src is not None else os.environ.get("HERCYNA_ANALYTICS_SRC"))

    proto = _json(root / "protocol" / "v1.json") or {}
    proto_v2 = _json(root / "protocol" / "v2.json")
    proto_v3 = _json(root / "protocol" / "v3.json")
    study3_bundle = _load_study3_bundle(root)
    vals = dict(_proto_values(proto), _version=proto.get("version") or "v1")
    sources = _sources(root, include_exploratory)
    MEMORY_COST.clear()
    MEMORY_COST.update(_memory_costs(sources))
    deciders = _entries(sources)
    verdict = _rule_l(deciders) if deciders else None
    media = {p.name for p in MEDIA_DIR.iterdir()} if MEDIA_DIR.is_dir() else set()
    cause_data = _load_v2_cause_split(root)
    chat_loaded = _load_v2_chat_table(root)
    v2_decider_ids = sorted(chat_loaded["deciders"]) if chat_loaded else None
    v3_decider_ids = ((study3_bundle or {}).get("meta") or {}).get("deciders") or v2_decider_ids

    # Build externalized CSS + JS + hashed URLs (strict zero-inline CSP)
    css_text = _compact_css(CSS).replace('url("fonts/', 'url("../fonts/')
    head_js_text = HEAD_JS
    app_js_text = _compact_js(JS)
    css_bytes = css_text.encode("utf-8")
    head_bytes = head_js_text.encode("utf-8")
    app_bytes = app_js_text.encode("utf-8")
    asset_refs = {
        "css": f"assets/site.css?v={hashlib.sha256(css_bytes).hexdigest()[:8]}",
        "head": f"assets/head.js?v={hashlib.sha256(head_bytes).hexdigest()[:8]}",
        "app": f"assets/app.js?v={hashlib.sha256(app_bytes).hexdigest()[:8]}",
    }

    if study3_bundle is not None and proto_v3 is not None and chat_loaded:
        index = (
            _hero_v3(study3_bundle, proto_v3, root=root)
            + _v3_kpis(study3_bundle, proto_v3)
            + _v3_summary_board(study3_bundle)
            + _coming_next_section()
            + _explainer_section(media, protocol="v3")
            + _reproduce_section(v2=True, root=root, gate_id="terms-repro", protocol="v3")
            + _limits_section(v2_only=True, protocol="v3", bundle=study3_bundle)
            + _how_v2(chat_loaded, proto_v3, media, protocol="v3")
            + _chat_dev_anatomy(root, section_id="anatomy", heading_id="ana-h", protocol="v3")
            + _method_submit(proto_v3, protocol="v3", decider_ids=v3_decider_ids)
        )
        index_tag = "v3"
        index_pv2 = proto_v2
        index_pv3 = proto_v3
    elif chat_loaded:
        index = (
            _hero_v2(chat_loaded, proto_v2, root=root)
            + _v2_kpis(chat_loaded)
            + _v2_ranked_pairs_section(chat_loaded, section_id="board", heading_id="board-h", more_link=True)
            + _v2_cause_split_section(root, chat_loaded, compact_link=True)
            + _coming_next_section()
            + _explainer_section(media)
            + _reproduce_section(v2=True, root=root, gate_id="terms-repro")
            + _limits_section(v2_only=True)
            + _how_v2(chat_loaded, proto_v2, media)
            + _chat_dev_anatomy(root, section_id="anatomy", heading_id="ana-h")
            + _method_submit(proto_v2 or proto, protocol="v2" if proto_v2 else "v1", decider_ids=v2_decider_ids)
        )
        index_tag = "v2"
        index_pv2 = proto_v2
        index_pv3 = None
    else:
        index = (
            _hero(vals, has_v2_chat=False, root=root)
            + _kpis(deciders, verdict, vals)
            + _board(sources, deciders, verdict, vals)
            + _v2_cause_split_section(root, None, compact_link=True)
            + _reproduce_section(v2=False, root=root, gate_id="terms-repro")
            + _limits_section(v2_only=False)
            + _how(deciders, vals, media)
            + _anatomy()
            + _method_submit(proto, protocol="v1")
        )
        index_tag = "v1"
        index_pv2 = None
        index_pv3 = None

    v2_page_tag = "v2" if proto_v2 else "v1"
    v2_page_pv2 = proto_v2 if proto_v2 else None
    root_tag = "v3" if (proto_v3 is not None and study3_bundle is not None) else v2_page_tag
    root_pv3 = proto_v3 if root_tag == "v3" else None
    method_tag = root_tag
    method_pv3 = root_pv3
    coding_chip = (
        f"Protocol v3 · {str(proto_v3.get('protocol_sha256') or '')[:8]} · Coding in preparation"
        if root_tag == "v3" and proto_v3
        else (f"Protocol v2 · {str(proto_v2.get('protocol_sha256') or '')[:8]} · Coding in preparation" if proto_v2 else None)
    )
    coding_chip_v2 = (
        f"Protocol v2 · {str(proto_v2.get('protocol_sha256') or '')[:8]} · Coding in preparation"
        if proto_v2
        else None
    )
    submit_cmds = '<h2>Commands</h2>' + "".join(_job(c, gate_id="terms-submit") for c in SUBMIT_COMMANDS)
    v1_html = _v1_archive_page(sources, deciders, verdict, vals, proto, media, root=root)
    # The corrections page names each protocol by the hash of its file as it is today.
    proto_sha8 = {
        ver: str((pdict or {}).get("protocol_sha256") or "")[:8]
        for ver, pdict in (("v3", proto_v3), ("v2", proto_v2), ("v1", proto))
    }

    common_kw = dict(
        asset_refs=asset_refs,
        site_url=resolved_site_url,
        newsletter_action=resolved_newsletter,
        analytics_src=resolved_analytics,
        root=root,
    )
    pages = {
        "index.html": _page(
            "Board",
            "index.html",
            index,
            proto,
            built_at,
            proto_v2=index_pv2,
            proto_v3=index_pv3,
            proto_tag=index_tag,
            show_seed=True,
            canonical_path="",
            og_image="og/index.png",
            description="Hercyna decision-scored memory benchmark across 5 deciders, 300 synthetic histories, and Study 3 builds.",
            **common_kw,
        ),
        "v1.html": _page(
            "v1 archive: account review",
            "v1.html",
            v1_html,
            proto,
            built_at,
            proto_v2=None,
            proto_tag="v1",
            show_seed=True,
            og_image="og/v1.png",
            description="Archived Hercyna Protocol v1 account-review benchmark board (table seed 1283645051).",
            **common_kw,
        ),
        "coding.html": _page(
            "Coding",
            "coding.html",
            _coding_page(),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            chip_note=coding_chip,
            og_image="og/coding.png",
            description="Hercyna Coding Agent track specification (Mode A blind-adapter and Mode B harness). Runs held.",
            **common_kw,
        ),
        "chat.html": _page(
            "Chat",
            "chat.html",
            _chat_page(root, chat_loaded),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_tag=v2_page_tag,
            show_seed=bool(proto_v2),
            og_image="og/chat.png",
            description="Full 40-cell Hercyna Chat Agent v2 table, Chow decision cost, and ACBI conflict hazard.",
            **common_kw,
        ),
        "method.html": _page(
            "Method",
            "method.html",
            _doc(
                "Method",
                _method_prose(root, proto_v3=method_pv3),
                _frozen_block(root, use_v2=bool(proto_v2), use_v3=(method_tag == "v3"), decider_ids=(v3_decider_ids if method_tag == "v3" else v2_decider_ids)),
            ),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=method_pv3,
            proto_tag=method_tag,
            show_seed=False,
            og_image="og/method.png",
            description="Frozen benchmark methodology, floor measurement, paired-bootstrap separation rule, and citation metadata.",
            **common_kw,
        ),
        "submit.html": _page(
            "Submit",
            "submit.html",
            _doc("Submit", _copy_block(root, COPY["submit.html"]) + _submit_steps_html(root), submit_cmds),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            og_image="og/submit.png",
            description="Four-step blind-adapter submission guide for evaluating memory products under Hercyna.",
            **common_kw,
        ),
        "why.html": _page(
            "Why Hercyna",
            "why.html",
            _doc(
                "Why Hercyna",
                _copy_block(root, COPY["why"]) + '<p><a class="more" href="about.html">Who builds Hercyna</a></p>',
                _why_aside(),
            ),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            description="Why Hercyna scores decisions rather than recall snippets.",
            **common_kw,
        ),
        "about.html": _page(
            "About",
            "about.html",
            _doc("About", _copy_block(root, COPY["about.html"]), _about_aside()),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            description="Author and background notes for the Hercyna memory benchmark.",
            **common_kw,
        ),
        "terms.html": _page(
            "Terms of Use",
            "terms.html",
            _markdown_legal_page(root, "TERMS.md", "Terms of Use", protocol=root_tag),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            description="Hercyna terms of use, experimental research disclaimer, trademark notice, and corrections link.",
            **common_kw,
        ),
        "legal.html": _page(
            "Legal Notice",
            "legal.html",
            _markdown_legal_page(root, "LEGAL.md", "Legal Notice", protocol=root_tag),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            description="Apache-2.0 Sections 7-8 and CC BY 4.0 Section 5 warranty disclaimers and liability limits.",
            **common_kw,
        ),
        "privacy.html": _page(
            "Privacy Notice",
            "privacy.html",
            _markdown_legal_page(root, "PRIVACY.md", "Privacy Notice", protocol=root_tag),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            description="Cookie-free site privacy, optional double-opt-in updates, and zero-PII CLI storage.",
            **common_kw,
        ),
        "changelog.html": _page(
            "Changelog",
            "changelog.html",
            _changelog_page(root, protocol=root_tag),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            og_image="og/changelog.png",
            description="Release history and protocol changelog for Hercyna with Atom feed subscription.",
            **common_kw,
        ),
        "corrections.html": _page(
            "Corrections and Right of Reply",
            "corrections.html",
            _corrections_page(protocol=root_tag, hashes=proto_sha8),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            og_image="og/corrections.png",
            description="Vendor correction, rerun, and right-of-reply procedure with public corrections log.",
            **common_kw,
        ),
        "404.html": _page(
            "Page Not Found",
            "404.html",
            _not_found_page(protocol=root_tag),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=root_pv3,
            proto_tag=root_tag,
            show_seed=False,
            description="Page not found on Hercyna.",
            **common_kw,
        ),
    }
    product_pages: dict[str, str] = {}
    if chat_loaded:
        product_pages = _v2_product_pages(
            root,
            chat_loaded,
            cause_data,
            proto,
            proto_v2,
            built_at,
            site_url=resolved_site_url,
            asset_refs=asset_refs,
            newsletter_action=resolved_newsletter,
            analytics_src=resolved_analytics,
        )
        pages.update(product_pages)

    # /v2/ permalink mirrors for every v2 result & track page (always archived Protocol v2 for index & method)
    v2_ref_names = ["index.html", "chat.html", "coding.html", "method.html", "submit.html", "changelog.html", "corrections.html", *sorted(product_pages)]
    v2_refs = {k: f"../{v}" for k, v in asset_refs.items()}
    v2_overrides: dict[str, str] = {}
    if index_tag == "v3" and chat_loaded:
        v2_index_body = (
            _hero_v2(chat_loaded, proto_v2, root=root)
            + _v2_kpis(chat_loaded)
            + _v2_ranked_pairs_section(chat_loaded, section_id="board", heading_id="board-h", more_link=True)
            + _v2_cause_split_section(root, chat_loaded, compact_link=True)
            + _coming_next_section()
            + _explainer_section(media, protocol="v2")
            + _reproduce_section(v2=True, root=root, gate_id="terms-repro", protocol="v2")
            + _limits_section(v2_only=True, protocol="v2")
            + _how_v2(chat_loaded, proto_v2, media, protocol="v2")
            + _chat_dev_anatomy(root, section_id="anatomy", heading_id="ana-h", protocol="v2")
            + _method_submit(proto_v2 or proto, protocol="v2" if proto_v2 else "v1", decider_ids=v2_decider_ids)
        )
        v2_overrides["index.html"] = _page(
            "Board",
            "index.html",
            v2_index_body,
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=None,
            proto_tag=v2_page_tag,
            show_seed=True,
            canonical_path="",
            og_image="og/index.png",
            description="Archived Hercyna Protocol v2 decision-scored memory benchmark across 5 deciders and 300 synthetic histories.",
            **common_kw,
        )
    if method_tag == "v3":
        v2_overrides["method.html"] = _page(
            "Method",
            "method.html",
            _doc(
                "Method",
                _method_prose(root),
                _frozen_block(root, use_v2=bool(proto_v2), use_v3=False, decider_ids=v2_decider_ids),
            ),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=None,
            proto_tag=v2_page_tag,
            show_seed=False,
            og_image="og/method.png",
            description="Archived Protocol v2 benchmark methodology, floor measurement, paired-bootstrap separation rule, and citation metadata.",
            **common_kw,
        )
        v2_overrides["coding.html"] = _page(
            "Coding",
            "coding.html",
            _coding_page(),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=None,
            proto_tag=v2_page_tag,
            show_seed=False,
            chip_note=coding_chip_v2,
            og_image="og/coding.png",
            description="Archived Protocol v2 Coding Agent track specification.",
            **common_kw,
        )
        v2_overrides["submit.html"] = _page(
            "Submit",
            "submit.html",
            _doc("Submit", _copy_block(root, COPY["submit.html"]) + _submit_steps_html(root), submit_cmds),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=None,
            proto_tag=v2_page_tag,
            show_seed=False,
            og_image="og/submit.png",
            description="Archived Protocol v2 submission guide.",
            **common_kw,
        )
        v2_overrides["changelog.html"] = _page(
            "Changelog",
            "changelog.html",
            _changelog_page(root, protocol=v2_page_tag),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=None,
            proto_tag=v2_page_tag,
            show_seed=False,
            og_image="og/changelog.png",
            description="Archived Protocol v2 release history.",
            **common_kw,
        )
        v2_overrides["corrections.html"] = _page(
            "Corrections and Right of Reply",
            "corrections.html",
            _corrections_page(protocol=v2_page_tag, hashes=proto_sha8),
            proto,
            built_at,
            proto_v2=v2_page_pv2,
            proto_v3=None,
            proto_tag=v2_page_tag,
            show_seed=False,
            og_image="og/corrections.png",
            description="Archived Protocol v2 corrections procedure.",
            **common_kw,
        )
    v2_pages: dict[str, str] = {}
    for pname in v2_ref_names:
        raw_html = v2_overrides.get(pname, pages[pname])
        rewritten = _apply_v2_prefix(raw_html)
        for k, v in asset_refs.items():
            rewritten = rewritten.replace(f'"{v}"', f'"{v2_refs[k]}"')
        v2_pages[f"v2/{pname}"] = rewritten

    out.mkdir(parents=True, exist_ok=True)
    sizes: dict[str, int] = {}

    def _write_blob(rel: str, payload: bytes) -> None:
        fp = out / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(payload)
        sizes[rel] = len(payload)

    _write_blob("assets/site.css", css_bytes)
    _write_blob("assets/head.js", head_bytes)
    _write_blob("assets/app.js", app_bytes)

    if study3_bundle is not None:
        s3_css_bytes = _STUDY3_CSS.encode("utf-8")
        s3_css_ver = hashlib.sha256(s3_css_bytes).hexdigest()[:8]
        s3_js_bytes = _STUDY3_JS.encode("utf-8")
        s3_js_ver = hashlib.sha256(s3_js_bytes).hexdigest()[:8]
        _write_blob("assets/study3.css", s3_css_bytes)
        _write_blob("assets/study3.js", s3_js_bytes)
        bundle_src = root / "paper_rebuild" / "derived" / "study3-bundle.json"
        if bundle_src.is_file():
            _write_blob("data/study3-bundle.json", bundle_src.read_bytes())
        s3_html, s3_data_js = _render_study3_html(
            study3_bundle,
            css_href=f"assets/study3.css?v={s3_css_ver}",
            js_href=f"assets/study3.js?v={s3_js_ver}",
            data_js_href="assets/study3-data.js",
            site_url=resolved_site_url,
        )
        s3_data_bytes = s3_data_js.encode("utf-8")
        s3_data_ver = hashlib.sha256(s3_data_bytes).hexdigest()[:8]
        _write_blob("assets/study3-data.js", s3_data_bytes)
        pages["study3.html"] = s3_html.replace(
            'src="assets/study3-data.js"',
            f'src="assets/study3-data.js?v={s3_data_ver}"',
            1,
        )

    _inject_jsonld(
        pages,
        resolved_site_url,
        (str((proto_v2 or {}).get("protocol_sha256") or "")[:8] or None),
        sha8_v3=(str((proto_v3 or {}).get("protocol_sha256") or "")[:8] or None),
    )

    for name, text in {**pages, **v2_pages}.items():
        _write_blob(name, text.encode("utf-8"))

    # Favicons (ICO, PNG, Apple touch, SVG)
    png32 = assets_gen.render_icon_png(32)
    _write_blob("favicon-32x32.png", png32)
    _write_blob("favicon.ico", assets_gen.png_to_ico(png32, 32))
    _write_blob("apple-touch-icon.png", assets_gen.render_icon_png(180))
    icon_svg_src = BRAND_DIR / "hercyna-icon.svg"
    if icon_svg_src.is_file():
        _write_blob("favicon.svg", icon_svg_src.read_bytes())

    # Open Graph / Twitter share cards (1200x630 PNG + SVG)
    sha8 = str((proto_v2 or {}).get("protocol_sha256") or "68af8d8e")[:8]
    sha8_v3 = str((proto_v3 or {}).get("protocol_sha256") or "e6e6627c")[:8]
    coding_og_tag = f"PROTOCOL V3 - {sha8_v3}" if root_tag == "v3" else f"PROTOCOL V2 - {sha8}"
    og_c3 = _s3_consts(study3_bundle or {})
    og_specs = (
        ("index", "HERCYNA MEMORY BENCHMARK", f"Decision-scored memory benchmark across {og_c3['n_deciders']} deciders, {og_c3['n_cases']} cases and two Study 3 builds", f"PROTOCOL V3 - {sha8_v3}"),
        ("study3", "HERCYNA STUDY 3 BOARD", f"Study 3 results: {og_c3['held_n']} of {og_c3['total_n']} preregistered predictions held while {_s3_join(og_c3['failed_ids'])} failed across two builds", f"PROTOCOL V3 - {sha8_v3}"),
        ("chat", "CHAT AGENT 40-CELL TABLE", "Wrong action, withheld action, right action, and left-out ingest errors side by side", f"PROTOCOL V2 - {sha8}"),
        ("v1", "V1 ARCHIVE: ACCOUNT REVIEW", "Single-session account-review benchmark across 2 deciders and 300 cases", "PROTOCOL V1 - 99494597"),
        ("coding", "CODING AGENT TRACK", "Blind-adapter and harness evaluations in preparation (runs held)", coding_og_tag),
        ("method", "HERCYNA METHODOLOGY", "Decision-scored memory evaluation with full-history noise floors and paired bootstrap", f"PROTOCOL V3 - {sha8_v3}"),
        ("submit", "SUBMIT A MEMORY ADAPTER", "Four-method blind adapter tested against frozen synthetic histories", f"PROTOCOL V3 - {sha8_v3}"),
        ("changelog", "HERCYNA RELEASE NOTES", "Protocol milestones, ledger audits, and static launch releases", f"PROTOCOL V3 - {sha8_v3}"),
        ("corrections", "CORRECTIONS AND RIGHT OF REPLY", "Public vendor correction workflow and transparent audit log", f"PROTOCOL V3 - {sha8_v3}"),
        ("default", "HERCYNA MEMORY BENCHMARK", "Which memory makes your agent act wrong? Wrong, withheld, and right side by side", f"PROTOCOL V3 - {sha8_v3}"),
    )
    for slug_og, og_t, og_f, og_tag in og_specs:
        _write_blob(f"og/{slug_og}.png", assets_gen.render_og_png(og_t, og_f, og_tag))
        _write_blob(f"og/{slug_og}.svg", assets_gen.render_og_svg(og_t, og_f, og_tag).encode("utf-8"))

    # Explainer poster + captions
    _write_blob("media/explainer-poster.svg", assets_gen.render_explainer_poster_svg().encode("utf-8"))
    _write_blob("media/explainer.vtt", assets_gen.EXPLAINER_VTT.encode("utf-8"))

    # Neutral product badges + downloadable CSV/JSON
    if chat_loaded:
        seen_sys = {r["system"] for slot in chat_loaded["deciders"].values() for r in slot["rows"]}
        for sys_name in sorted(seen_sys):
            disp = DISPLAY.get(sys_name, sys_name)
            bsvg = assets_gen.render_neutral_badge_svg(disp, "v2", sha8)
            _write_blob(f"badge/{_slug(sys_name)}.svg", bsvg.encode("utf-8"))
        for rel_d, blob_d in assets_gen.build_chat_downloads(chat_loaded, sha8).items():
            _write_blob(rel_d, blob_d)

    # Atom feed + robots.txt + sitemap.xml + .well-known/security.txt
    ch_entries = assets_gen.parse_changelog_entries(root / "CHANGELOG.md")
    _write_blob("feed.xml", assets_gen.build_atom_feed(ch_entries, resolved_site_url, built_at).encode("utf-8"))
    # The sitemap lists canonical pages only: no /v2/ copies, no 404 page.
    all_urls = [p for p in pages.keys() if p != "404.html"]
    for rel_w, blob_w in assets_gen.build_well_known_files(resolved_site_url, all_urls, built_at).items():
        _write_blob(rel_w, blob_w)

    sizes.update(_copy_packs(root, out, sources, chat_loaded, proto_v2))
    sizes.update(_fonts(out))
    sizes.update(_media(out))
    return {"out": str(out), "bytes": sizes, "sources": [s["id"] for s in sources]}
