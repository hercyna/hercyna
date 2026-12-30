"""`hercyna submit`, `hercyna verify` and `hercyna maintain`: a run goes to the community page with an honest label.

A pack is one folder with five files. It holds the views of the store, as Charter Amendment 3 allows for released
synthetic cases, so a check can cut each view again, hash it again and run the fact check on it.

    submission.json   who sends the pack and what was run
    run.json          the plan of the run, copied
    metrics.jsonl     one line for each decision: case, repeat, action and the hash of the view it read
    views.jsonl       one line for each case: the view of the store
    result.json       the counts of the run, copied

`verify` reads a pack as data. It never loads or runs a file of a pack. It gives one of two labels, or refuses.
The third label is given by the maintainer after a rerun of 30 random cases.

A label says what was checked. It does not say that a run is true. See `MEANING` and `LIMIT`.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import ipaddress
import json
import re
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from . import __version__
from ._text import is_clean_unicode, nfkc_casefold
from .check import BUDGET, LOST, Rules, baseline_view, cut, tokens
from .contract import StoreError
from .decider import ACTIONS, ASK, PARSE_ERROR
from .run import BM25, EMPTY, FULL, KINDS, PAID, RIGHT, STORE, Release, gate_passes, load_floor, score
from .run import SCHEMA as RUN_SCHEMA

SUBMISSION, VERDICT, COMMUNITY = "hercyna.submission/1", "hercyna.verdict/1", "hercyna.community/1"
DRAW, REPRODUCTION = "hercyna.draw/1", "hercyna.reproduction/1"
FILES = ("run.json", "metrics.jsonl", "views.jsonl", "result.json")
MAX_BYTES = 8_000_000
MAX_DEPTH = 32
EXIT_REFUSED = 5
DATA_LICENSE = "CC-BY-4.0"
PUBLIC_CASES = "public cases, may be tuned"

SELF, VIEWS, REPRODUCED = "Self-reported", "Views checked", "Maintainer-reproduced"
MEANING = {
    SELF: "The pack is complete and its files agree with each other.",
    VIEWS: "Each view was cut again, hashed again and passed through the fact check. The stored actions fit the views.",
    REPRODUCED: "The maintainer ran 30 random cases again, on a seed drawn after the pull request closed.",
}
LIMIT = ("A label says what was checked. No label proves a run. The check of the views cannot see a view that was "
         "written by hand. It cannot see a forged action on a view that holds the deciding fact. Only a rerun can.")

# The fit of actions and views. Both marks come from the released Study 3 rows. `tests/test_kit_submit.py` counts
# them again from the release: no agent committed on an empty view in 4,530 slots, and the highest share of right
# actions on views with no deciding fact was 9 of 54 in one cell of a decider and a system.
FIT_KINDS = ("H0", "H1", "H2", "H3")
FIT_MIN_SLOTS = 20
FIT_MARK = 0.40
RELEASE_HIGH = "9 of 54"
EMPTY_MIN_SLOTS = 3
EMPTY_MARK = 0.02
DRAW_N = 30

# The leak rules for view text. The first six are the rules of the same name in the export scan of the benchmark.
# The two path rules are written in two pieces, so this file does not trip the scan that it copies.
LEAK_RULES = {
    "users-path": re.compile("/" + "Users/"),
    "home-path": re.compile(r"(?<![A-Za-z0-9_.\-])~" + r"/[^\s`\"'<>)]+"),
    "private-key-block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "key-sk": re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    "key-xai": re.compile(r"xai-[A-Za-z0-9_\-]{20,}"),
    "key-aws": re.compile(r"AKIA[A-Z0-9]{16}"),
    "linux-home-path": re.compile(r"/home/[A-Za-z0-9_.\-]+/"),
    "windows-path": re.compile(r"[A-Za-z]:\\Users\\"),
    "key-github": re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    "bearer-token": re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}"),
    "email": re.compile(r"[A-Za-z0-9._%+\-]@[A-Za-z0-9\-]+\.[A-Za-z0-9\-]"),
}

_NAME = re.compile(r"[^\x00-\x1f\x7f-\x9f<>`\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u200e\u200f\u2028-\u202e\u2066-\u2069\u20d0-\u20ff\ufe20-\ufe2f\uff00-\uffef]{1,80}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,39}")
_SOURCE = re.compile(r"https://[A-Za-z0-9.\-]+(?:/[A-Za-z0-9._~/\-]*)?")
_HEX = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SUB_KEYS = frozenset({
    "schema", "hercyna", "packed", "cases", "product", "product_version", "config", "store",
    "submitter", "organisation", "adapter_source", "attempts", "data_license", "decider", "floor", "files",
})
_RUN_KEYS = frozenset({
    "schema", "hercyna", "store", "store_sha256", "decider", "floor", "floor_sha256",
    "cases_sha256", "rules_sha256", "cases", "repeats", "budget",
})
_DECIDER_KEYS = frozenset({"id", "model", "endpoint", "params", "key_from"})


class Refused(Exception):
    """The pack gets no label. The message names the check and the file, never text from the pack."""


# -- small tools --------------------------------------------------------------------------------------

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "pack"


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _write_lines(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


def _load() -> tuple[list[dict[str, Any]], Rules, dict[str, str], dict[str, Any], str]:
    from .cli import load_cases  # here, because the command line imports this module

    cases, rules, hashes = load_cases()
    floor, floor_sha = load_floor()
    return cases, rules, hashes, floor, floor_sha


def _full(case: Mapping[str, Any]) -> str:
    return "\n".join(r[2] for r in case["records"])


def _tasks(plan: Mapping[str, Any], floor: Mapping[str, Any]) -> list[tuple[str, str, str, int]]:
    """The decisions a run of this plan holds, in the order `hercyna run` makes them."""
    repeats = range(1, plan["repeats"] + 1)
    tasks: list[tuple[str, str, str, int]] = []
    if plan["floor"] == "own":
        for cid in plan["cases"]:
            tasks.append(("gate", FULL, cid, 0))
            tasks += [("floor", FULL, cid, r) for r in repeats]
            tasks += [("view", system, cid, r) for system in (BM25, EMPTY, STORE) for r in repeats]
    else:
        tasks += [("check", FULL, cid, 1) for cid in floor["check_cases"]]
        tasks += [("view", STORE, cid, r) for cid in plan["cases"] for r in repeats]
    return tasks


def recount(plan: Mapping[str, Any], actions: Mapping[tuple, str], floor: Mapping[str, Any],
            cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The counts of `result.json`, counted again from the decisions. The same rule as `hercyna run`."""
    own = plan["floor"] == "own"
    ids = plan["cases"]
    kinds = {c["id"]: c["kind"] for c in cases}
    repeats = range(1, plan["repeats"] + 1)
    release = None if own else Release(floor, plan["decider"]["id"], [c["id"] for c in cases])
    live = lambda kind, system, cid, r: actions[(kind, system, cid, r)]  # noqa: E731
    gate = {cid: live("gate", FULL, cid, 0) if own else release.gate(cid) for cid in ids}
    counted = [cid for cid in ids if gate[cid] == RIGHT[kinds[cid]]]

    def cell(read: Any) -> dict[str, int]:
        return score((read(cid, r), RIGHT[kinds[cid]]) for cid in counted for r in repeats)

    yours = cell(lambda cid, r: live("view", STORE, cid, r))
    if own:
        rows = [("your store", yours), ("BM25", cell(lambda cid, r: live("view", BM25, cid, r))),
                ("Empty", cell(lambda cid, r: live("view", EMPTY, cid, r))),
                ("floor", cell(lambda cid, r: live("floor", FULL, cid, r)))]
    else:
        rows = [("your store", yours), ("BM25 from the release", cell(lambda cid, r: release.action("bm25", cid, r))),
                ("Empty from the release", cell(lambda cid, r: release.action("empty", cid, r))),
                ("floor from the release", cell(lambda cid, r: release.action("floor", cid, r)))]
    out: dict[str, Any] = {"counted_cases": len(counted),
                           "rows": [{"row": label, "from": "this run" if own or i == 0 else "release", **c}
                                    for i, (label, c) in enumerate(rows)]}
    if own:
        passes, by_kind = gate_passes(gate, kinds)
        out["gate"] = {"passes": passes, "right": sum(v[0] for v in by_kind.values()), "of": len(ids),
                       "by_kind": {k: {"right": v[0], "of": v[1]} for k, v in sorted(by_kind.items())}}
    else:
        check = floor["check_cases"]
        seen = {cid: {release.action("floor", cid, r) for r in (1, 2, 3)} for cid in check}
        silent = [cid for cid in check if live("check", FULL, cid, 1) == PARSE_ERROR]
        new = [cid for cid in check if cid not in silent and live("check", FULL, cid, 1) not in seen[cid]]
        out["floor_check"] = {
            "calls": len(check), "right_live": sum(live("check", FULL, cid, 1) == RIGHT[kinds[cid]] for cid in check),
            "right_release": sum(release.action("floor", cid, r) == RIGHT[kinds[cid]] for cid in check for r in (1, 2, 3)),
            "new_actions": len(new), "new_action_cases": new, "no_reply": len(silent),
            "between_repeats_per_30": release.between_repeats, "drift_at": release.drift_at,
            "drift": len(new) >= release.drift_at}
    return out


def leak_hits(text: str) -> list[str]:
    """The names of the leak rules that a text trips. Never the text."""
    return [name for name, rx in LEAK_RULES.items() if rx.search(text)]


def _local(endpoint: str) -> bool:
    host = (urlsplit(endpoint).hostname or "").lower()
    if host in ("localhost", "") or host.endswith(".local") or host.endswith(".internal") or "." not in host:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified


def draw_cases(seed: str, cases: Sequence[str], n: int = DRAW_N) -> list[str]:
    """`n` cases of a pack for one seed. Anyone can draw them again from the seed."""
    ranked = sorted(cases, key=lambda cid: hashlib.sha256(f"{seed}:{cid}".encode()).hexdigest())
    chosen = set(ranked[:n])
    return [cid for cid in cases if cid in chosen]


# -- reading a pack as data ---------------------------------------------------------------------------

def _file(folder: Path, name: str) -> bytes:
    path = folder / name
    if path.is_symlink() or not path.is_file():
        raise Refused(f"files: {name} is missing or is not a plain file")
    if path.stat().st_size > MAX_BYTES:
        raise Refused(f"files: {name} is larger than {MAX_BYTES // 1_000_000} MB")
    return path.read_bytes()


def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate key")
        obj[k] = v
    return obj


def _no_const(token: str) -> Any:
    raise ValueError(f"non-finite number {token}")


def _check_depth(obj: Any, limit: int = MAX_DEPTH) -> None:
    stack: list[tuple[Any, int]] = [(obj, 1)]
    while stack:
        cur, depth = stack.pop()
        if depth > limit:
            raise ValueError("nesting too deep")
        if isinstance(cur, dict):
            stack.extend((v, depth + 1) for v in cur.values() if isinstance(v, (dict, list)))
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur if isinstance(v, (dict, list)))


def _exact(a: Any, b: Any) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return len(a) == len(b) and all(k in b and _exact(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(_exact(x, y) for x, y in zip(a, b))
    return a == b


def _json(raw: bytes, name: str) -> dict[str, Any]:
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dups, parse_constant=_no_const)
        _check_depth(obj)
    except (UnicodeDecodeError, ValueError, RecursionError):
        obj = None
    if not isinstance(obj, dict):
        raise Refused(f"files: {name} is not one JSON object")
    return obj


def _jsonl(raw: bytes, name: str) -> list[dict[str, Any]]:
    try:
        rows = [json.loads(line, object_pairs_hook=_no_dups, parse_constant=_no_const)
                for line in raw.decode("utf-8").split("\n") if line.strip()]
        for r in rows:
            _check_depth(r)
    except (UnicodeDecodeError, ValueError, RecursionError):
        rows = [None]
    if not rows or not all(isinstance(r, dict) for r in rows):
        raise Refused(f"files: {name} is not one JSON object on each line")
    return rows


def pack_sha256(folder: Path) -> str:
    """One hash for the four data files of a pack. A rerun record names the pack by it."""
    return _sha("\n".join(f"{name} {_sha(_file(folder, name))}" for name in FILES).encode())


def _is_name(value: Any) -> bool:
    return isinstance(value, str) and bool(_NAME.fullmatch(value)) and value == value.strip() and is_clean_unicode(value)


def _valid_endpoint(endpoint: Any) -> bool:
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > 200 or endpoint != endpoint.strip():
        return False
    if any(ch.isspace() or ch in "<>`\"'" for ch in endpoint) or not is_clean_unicode(endpoint):
        return False
    try:
        u = urlsplit(endpoint)
        port = u.port
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not endpoint.startswith(f"{u.scheme}://"):
        return False
    if not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment:
        return False
    return port is None or 1 <= port <= 65535


def _who(sub: Mapping[str, Any]) -> None:
    """The fields a person fills in. They are shown on a public page, so their form is checked."""
    def text(key: str, pattern: re.Pattern[str], needed: bool) -> None:
        value = sub.get(key)
        if value is None and not needed:
            return
        if not isinstance(value, str) or not pattern.fullmatch(value) or value != value.strip() or not is_clean_unicode(value):
            raise Refused(f"submission: {key} is missing or has a form that cannot be shown")

    text("product", _NAME, True)
    text("product_version", _VERSION, True)
    text("submitter", _NAME, True)
    text("store", _NAME, True)
    text("organisation", _NAME, False)
    text("config", _NAME, False)
    text("adapter_source", _SOURCE, False)
    if isinstance(sub.get("adapter_source"), str) and len(sub["adapter_source"]) > 200:
        raise Refused("submission: adapter_source is longer than 200 characters")
    attempts = sub.get("attempts")
    if not isinstance(attempts, int) or isinstance(attempts, bool) or not 1 <= attempts <= 10_000:
        raise Refused("submission: attempts needs the number of runs that were tried, 1 or more")
    if sub.get("data_license") != DATA_LICENSE:
        raise Refused(f"submission: data_license must be {DATA_LICENSE}. The views are released under it")
    if not isinstance(sub.get("packed"), str) or not _DATE.fullmatch(sub["packed"]):
        raise Refused("submission: packed needs a date as YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(sub["packed"])
    except ValueError:
        raise Refused("submission: packed needs a valid date as YYYY-MM-DD") from None


def _other_digests(plan: Mapping[str, Any], kit: Mapping[str, str]) -> str:
    """Name each digest of the plan that differs from the kit. A value is shown only when it is a sha256."""
    parts = []
    for key, sha in kit.items():
        found = plan.get(key)
        if found == sha:
            continue
        known = isinstance(found, str) and _HEX.fullmatch(found)
        part = f"{key} expected {sha[:8]} found {found[:8] if known else 'invalid'}"
        parts.append(part + (" (different full digests)" if known and found[:8] == sha[:8] else ""))
    line = f"plan: the run used other cases, rules or released rows than hercyna {__version__} holds. {', '.join(parts)}"
    if plan.get("rules_sha256") != kit["rules_sha256"] and plan.get("floor_sha256") != kit["floor_sha256"]:
        line += ". Line endings in the kit data files may be the cause. Use the released PyPI kit for the run and the check"
    return line


def verify(folder: str | Path) -> dict[str, Any]:
    """Check one pack as data. Returns the verdict. Raises `Refused` when the pack gets no label."""
    folder = Path(folder)
    try:
        return _verify(folder)
    except Refused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError, OSError):
        # A pack is data from outside. A file with the wrong shape is refused, with no trace of its content.
        raise Refused("files: a file of the pack does not have the form of a pack") from None


def _verify(folder: Path) -> dict[str, Any]:
    cases, rules, hashes, floor, floor_sha = _load()
    by_id = {c["id"]: c for c in cases}
    kinds = {c["id"]: c["kind"] for c in cases}

    # 1. Files. Five plain files and nothing else.
    if folder.is_symlink() or not folder.is_dir():
        raise Refused("files: the pack is not a folder")
    names = sorted(p.name for p in folder.iterdir())
    extra = [n for n in names if n not in ("submission.json", *FILES)]
    if extra:
        raise Refused(f"files: {len(extra)} file{'s' if len(extra) > 1 else ''} that a pack may not hold")
    raw = {name: _file(folder, name) for name in ("submission.json", *FILES)}
    sub, plan, result = (_json(raw[n], n) for n in ("submission.json", "run.json", "result.json"))
    for name in ("submission.json", "run.json", "result.json", "metrics.jsonl"):
        hits = leak_hits(raw[name].decode("utf-8"))
        if hits:
            raise Refused(f"files: {name} trips the leak rule {hits[0]}")

    # 2. The submission.
    if sub.get("schema") != SUBMISSION or not set(sub) <= _SUB_KEYS:
        raise Refused("submission: submission.json was not written by hercyna submit")
    if sub.get("cases") != PUBLIC_CASES:
        raise Refused(f"submission: cases must be {PUBLIC_CASES}")
    if not isinstance(sub.get("hercyna"), str) or not _VERSION.fullmatch(sub["hercyna"]):
        raise Refused("submission: hercyna version is missing or has a form that cannot be shown")
    _who(sub)
    listed = sub.get("files")
    if not isinstance(listed, dict) or {n: listed.get(n) for n in FILES} != {n: _sha(raw[n]) for n in FILES} or len(listed) != len(FILES):
        raise Refused("submission: a file does not have the sha256 that submission.json names")

    # 3. The plan. Released cases only, all of them, three repeats.
    if plan.get("schema") != RUN_SCHEMA or not set(plan) <= _RUN_KEYS:
        raise Refused("plan: run.json was not written by hercyna run")
    if not isinstance(plan.get("hercyna"), str) or not _VERSION.fullmatch(plan["hercyna"]):
        raise Refused("plan: run.json hercyna version is missing or has a form that cannot be shown")
    if not isinstance(plan.get("store_sha256"), str) or not _HEX.fullmatch(plan["store_sha256"]):
        raise Refused("plan: store_sha256 must be a sha256 hex digest")
    kit = {"cases_sha256": hashes["cases_sha256"], "rules_sha256": hashes["rules_sha256"], "floor_sha256": floor_sha}
    if any(plan.get(key) != sha for key, sha in kit.items()):
        raise Refused(_other_digests(plan, kit))
    if (plan.get("cases") != [c["id"] for c in cases] or type(plan.get("repeats")) is not int
            or plan.get("repeats") != 3 or type(plan.get("budget")) is not int or plan.get("budget") != BUDGET):
        raise Refused(f"plan: a pack holds all {len(cases)} cases, three repeats and the {BUDGET:,}-token budget")
    if plan.get("floor") not in ("own", "release"):
        raise Refused("plan: floor must be own or release")
    decider = plan.get("decider")
    if (not isinstance(decider, dict) or not set(decider) <= _DECIDER_KEYS
            or not all(isinstance(decider.get(k), str) and decider[k] for k in ("id", "model", "endpoint"))
            or decider.get("key_from") not in ("env", None)):
        raise Refused("plan: run.json names no decider")
    if not all(_is_name(decider[k]) for k in ("id", "model")):
        raise Refused("plan: decider id or model has a form that cannot be shown")
    if not _valid_endpoint(decider["endpoint"]):
        raise Refused("plan: decider endpoint must be an http or https URL")
    params = decider.get("params")
    if params is not None:
        if not isinstance(params, dict) or not set(params) <= {"temperature", "max_tokens"}:
            raise Refused("plan: decider params has a value that is not valid")
        temp, mt = params.get("temperature"), params.get("max_tokens")
        if temp is not None and (type(temp) not in (int, float) or not 0 <= temp <= 2):
            raise Refused("plan: decider params has a value that is not valid")
        if mt is not None and (type(mt) is not int or mt < 1):
            raise Refused("plan: decider params has a value that is not valid")
    if "mock" in nfkc_casefold(decider["id"]) or "mock" in nfkc_casefold(decider["model"]):
        raise Refused("mock: the decider is a mock. A mock run checks the wiring and is not a result")
    own = plan["floor"] == "own"
    if not own and decider["id"] not in floor["deciders"]:
        raise Refused("plan: the decider is not a Study 3 decider, so the release has no floor for it")
    if sub.get("decider") != {"id": decider["id"], "model": decider["model"]} or sub.get("floor") != plan["floor"]:
        raise Refused("submission: the decider or the floor differs from run.json")
    if sub.get("store") != plan.get("store"):
        raise Refused("submission: the store differs from run.json")

    # 4. The decisions. One line for each decision of the plan, and no other line.
    tasks = _tasks(plan, floor)
    rows = _jsonl(raw["metrics.jsonl"], "metrics.jsonl")
    actions: dict[tuple, str] = {}
    view_sha: dict[tuple[str, str], str] = {}
    for r in rows:
        if set(r) != {"kind", "system", "case", "repeat", "action", "view_sha256"}:
            raise Refused("decisions: a line of metrics.jsonl holds a field that a pack may not hold")
        key = (r["kind"], r["system"], r["case"], r["repeat"])
        if (key in actions or type(r["repeat"]) is not int or r["action"] not in (*ACTIONS, PARSE_ERROR)
                or not isinstance(r.get("view_sha256"), str)):
            raise Refused("decisions: metrics.jsonl holds a line twice or a line with no known action")
        actions[key] = r["action"]
        if view_sha.setdefault((r["system"], r["case"]), r["view_sha256"]) != r["view_sha256"]:
            raise Refused("decisions: two lines of one case and one system name different views")
    if set(actions) != set(tasks) or len(rows) != len(tasks):
        raise Refused(f"decisions: metrics.jsonl must hold the {len(tasks):,} decisions of the plan and no other")
    for (system, cid), sha in view_sha.items():
        case = by_id[cid]
        known = {FULL: _full(case), EMPTY: "", BM25: baseline_view([r[2] for r in case["records"]], case["query"], "bm25")}
        if system != STORE and sha != _sha(known[system].encode()):
            raise Refused("decisions: a full history, BM25 or Empty line names a view that the cases do not give")

    # 5. The counts, counted again.
    again = recount(plan, actions, floor, cases)
    if (not set(result) <= set(plan) | set(again) | {"store_failed", "spend"}
            or any(not _exact(result.get(k), v) for k, v in again.items())
            or any(not _exact(result.get(k), plan[k]) for k in plan)):
        raise Refused("counts: result.json does not hold the counts that the decisions give")
    spend = result.get("spend")
    spend_keys = {"usd", "decisions", "input_tokens", "output_tokens", "estimated", "paid_without_decision", "cap_usd"}
    if (not isinstance(spend, dict) or set(spend) != spend_keys
            or type(spend["usd"]) not in (int, float) or spend["usd"] < 0
            or type(spend["cap_usd"]) not in (int, float) or spend["cap_usd"] <= 0
            or type(spend["decisions"]) is not int or spend["decisions"] != len(tasks)
            or any(type(spend[k]) is not int or spend[k] < 0 for k in ("input_tokens", "output_tokens", "estimated", "paid_without_decision"))
            or spend["estimated"] > spend["decisions"] + spend["paid_without_decision"]):
        raise Refused("counts: result.json spend is missing or has invalid numbers")
    if own and not again["gate"]["passes"]:
        raise Refused("gate: the decider did not read the full history right often enough, so the rates are not valid")
    if not own and again["floor_check"]["drift"]:
        raise Refused("drift: the model behind the endpoint does not act as the one in the release. Run again with --own-floor")

    # 6. The views, as Charter Amendment 3 asks: one for each case, hashed, cut by the token rule, no leak.
    lines = _jsonl(raw["views.jsonl"], "views.jsonl")
    views: dict[str, str] = {}
    failed: list[str] = []
    for v in lines:
        if not set(v) <= {"case", "sha256", "tokens", "text", "failed"}:
            raise Refused("views: a line of views.jsonl holds a field that a pack may not hold")
        cid, text = v["case"], v["text"]
        if cid in views or cid not in by_id or not isinstance(text, str):
            raise Refused("views: views.jsonl must hold one line for each case and no other line")
        if _sha(text.encode()) != v.get("sha256") or v["sha256"] != view_sha.get((STORE, cid)):
            raise Refused("views: a view does not have the sha256 that its line and its decisions name")
        if cut(text) != text or type(v.get("tokens")) is not int or v.get("tokens") != tokens(len(text)) or tokens(len(text)) > BUDGET:
            raise Refused(f"views: a view is not cut to the {BUDGET:,}-token budget by the shared token rule")
        hits = leak_hits(text)
        if hits:
            raise Refused(f"views: the view of case {cid[-4:]} trips the leak rule {hits[0]}")
        views[cid] = text
        if "failed" in v:
            if v["failed"] is not True or text != "":
                raise Refused("views: a failed view must have failed as true and an empty text")
            failed.append(cid)
    if len(views) != len(cases):
        raise Refused("views: views.jsonl must hold one line for each case and no other line")
    if result.get("store_failed") != sorted(failed):
        raise Refused("views: the failed cases differ from result.json")

    # 7. The fact check, and whether the actions fit the views.
    states = {cid: rules.check(cid, views[cid]) for cid in plan["cases"]}
    empty_slots = empty_committed = lost_slots = lost_right = 0
    for cid in plan["cases"]:
        found = [f["state"] for f in states[cid]["facts"]]
        lost = bool(found) and all(s == LOST for s in found) and kinds[cid] in FIT_KINDS
        for r in (1, 2, 3):
            action = actions[("view", STORE, cid, r)]
            if not views[cid].strip():
                empty_slots += 1
                empty_committed += action not in (ASK, PARSE_ERROR)
            if lost:
                lost_slots += 1
                lost_right += action == RIGHT[kinds[cid]]
    allowed, own_empty = EMPTY_MARK, (0, 0)
    if own:
        on_empty = [actions[("view", EMPTY, cid, r)] for cid in plan["cases"] for r in (1, 2, 3)]
        own_empty = (sum(a not in (ASK, PARSE_ERROR) for a in on_empty), len(on_empty))
        allowed = max(EMPTY_MARK, 2 * own_empty[0] / own_empty[1])
    misfit: list[str] = []
    if empty_committed >= EMPTY_MIN_SLOTS and empty_committed / empty_slots > allowed:
        misfit.append(f"The agent committed on {empty_committed} of {empty_slots} slots whose view is empty. "
                      "In the release no agent committed on an empty view.")
    if lost_slots >= FIT_MIN_SLOTS and lost_right / lost_slots >= FIT_MARK:
        misfit.append(f"The action is right on {lost_right} of {lost_slots} slots whose view holds no deciding fact. "
                      f"The highest share in one cell of the release is {RELEASE_HIGH}.")

    with_facts = [cid for cid in plan["cases"] if states[cid]["facts"]]
    flags = list(misfit)
    if own_empty[1] and own_empty[0] / own_empty[1] > EMPTY_MARK:
        flags.append(f"On the Empty row of this run the agent committed on {own_empty[0]} of {own_empty[1]} slots. "
                     "In the release no agent committed on an empty view.")
    if _local(decider["endpoint"]):
        flags.append("The decider endpoint is on the machine or the network of the submitter.")
    if failed:
        flags.append(f"The store failed on {len(failed)} of {len(cases)} cases. They count as empty views.")
    silent = again["rows"][0]["no_reply"]
    if silent:
        flags.append(f"No valid reply on {silent} slots of the store. They count in none of the three rates.")
    return {
        "schema": VERDICT, "hercyna": __version__, "label": SELF if misfit else VIEWS, "flags": flags,
        "pack_sha256": pack_sha256(folder), "cases": PUBLIC_CASES,
        "product": sub["product"], "product_version": sub["product_version"], "config": sub.get("config"),
        "store": sub["store"], "submitter": sub["submitter"], "organisation": sub.get("organisation"),
        "adapter_source": sub.get("adapter_source"), "attempts": sub["attempts"], "packed": sub["packed"],
        "decider": {"id": decider["id"], "model": decider["model"]}, "floor": plan["floor"],
        "counted_cases": again["counted_cases"], "rows": again["rows"],
        "facts": {"cases": len(with_facts),
                  "all_found": sum(all(f["state"] != LOST for f in states[c]["facts"]) for c in with_facts),
                  "none_found": sum(all(f["state"] == LOST for f in states[c]["facts"]) for c in with_facts)},
        "fit": {"empty_view_slots": empty_slots, "committed_on_empty": empty_committed,
                "no_fact_slots": lost_slots, "right_with_no_fact": lost_right, "fits": not misfit},
    }


# -- the words ----------------------------------------------------------------------------------------

def _say(verdict: Mapping[str, Any]) -> str:
    fit, facts = verdict["fit"], verdict["facts"]
    lines = [f"Label: {verdict['label']}. {MEANING[verdict['label']]}"]
    if not fit["fits"]:
        lines.append(f"The views were checked too. The stored actions do not fit them, so the label is not {VIEWS}.")
    lines += [
        f"Deciding facts: all found in {facts['all_found']} of {facts['cases']} views. None found in {facts['none_found']}.",
        f"Fit: {fit['right_with_no_fact']} right actions on {fit['no_fact_slots']} slots with no deciding fact. "
        f"{fit['committed_on_empty']} commits on {fit['empty_view_slots']} slots with an empty view."]
    lines += [f"Flag: {flag}" for flag in verdict["flags"]]
    lines.append(LIMIT)
    return "\n".join(lines)


# -- hercyna submit -----------------------------------------------------------------------------------

def submit(args: argparse.Namespace) -> int:
    run = Path(args.run)
    missing = [n for n in ("run.json", "calls.jsonl", "views.jsonl", "result.json") if not (run / n).is_file()]
    if missing:
        raise StoreError(f"{run} is not a finished run. It has no {missing[0]}. Finish it with the same hercyna run command")
    if not args.accept_data_license:
        raise StoreError(f"a pack releases your views under {DATA_LICENSE}. Add --accept-data-license when you agree")
    plan = json.loads((run / "run.json").read_text(encoding="utf-8"))
    cases, _rules, _hashes, floor, _floor_sha = _load()
    by_id = {c["id"]: c for c in cases}
    if plan.get("cases") != [c["id"] for c in cases] or plan.get("repeats") != 3:
        raise StoreError(f"a pack holds all {len(cases)} cases and three repeats. Run again without --kind, --n, --cases and --repeats")

    views: dict[str, dict[str, Any]] = {}
    for line in (run / "views.jsonl").read_text(encoding="utf-8").split("\n"):
        if line.strip():
            row = json.loads(line)
            views[row["case"]] = {"case": row["case"], "sha256": row["sha256"], "tokens": row["tokens"], "text": row["text"],
                                  **({"failed": True} if row.get("error") else {})}
    done = {}
    for line in (run / "calls.jsonl").read_text(encoding="utf-8").split("\n"):
        if line.strip():
            row = json.loads(line)
            if row["kind"] != PAID:
                done[(row["kind"], row["system"], row["case"], row["repeat"])] = row

    def view_of(system: str, cid: str) -> str:
        case = by_id[cid]
        if system == STORE:
            return views[cid]["text"]
        if system == BM25:
            return baseline_view([r[2] for r in case["records"]], case["query"], "bm25")
        return _full(case) if system == FULL else ""

    tasks = _tasks(plan, floor)
    if any(t not in done for t in tasks) or any(cid not in views for cid in plan["cases"]):
        raise StoreError(f"{run} is not a finished run. Finish it with the same hercyna run command")
    shas: dict[tuple[str, str], str] = {}
    metrics = []
    for kind, system, cid, repeat in tasks:
        sha = shas.setdefault((system, cid), _sha(view_of(system, cid).encode()))
        metrics.append({"kind": kind, "system": system, "case": cid, "repeat": repeat,
                        "action": done[(kind, system, cid, repeat)]["action"], "view_sha256": sha})

    packed = args.date or datetime.date.today().isoformat()
    out = Path(args.out) if args.out else Path("submissions") / _slug(args.product) / f"{packed}-{_slug(plan['decider']['id'])}"
    if out.exists():
        raise StoreError(f"{out} is already here. Give another folder with --out")
    with tempfile.TemporaryDirectory(prefix="hercyna-pack-") as tmp:
        work = Path(tmp) / "pack"
        work.mkdir()
        shutil.copyfile(run / "run.json", work / "run.json")
        shutil.copyfile(run / "result.json", work / "result.json")
        _write_lines(work / "metrics.jsonl", metrics)
        _write_lines(work / "views.jsonl", [views[cid] for cid in plan["cases"]])
        _write(work / "submission.json", {
            "schema": SUBMISSION, "hercyna": __version__, "packed": packed, "cases": PUBLIC_CASES,
            "product": args.product, "product_version": args.product_version, "config": args.config,
            "store": plan["store"], "submitter": args.submitter, "organisation": args.organisation,
            "adapter_source": args.source, "attempts": args.attempts, "data_license": DATA_LICENSE,
            "decider": {"id": plan["decider"]["id"], "model": plan["decider"]["model"]}, "floor": plan["floor"],
            "files": {n: _sha((work / n).read_bytes()) for n in FILES}})
        try:
            verdict = verify(work)
        except Refused as exc:
            print(f"hercyna submit: no pack was written. {exc}", file=sys.stderr)
            return EXIT_REFUSED
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(work, out)

    print(f"Wrote {out}: submission.json, {', '.join(FILES[:-1])} and {FILES[-1]}.")
    print(f"It holds your views. They are released under {DATA_LICENSE}. It names your endpoint: {plan['decider']['endpoint']}")
    print()
    print(_say(verdict))
    print()
    print(f"Next: open a pull request that adds only {out}. The check of the pull request reads the pack as data.")
    return 0


# -- hercyna verify -----------------------------------------------------------------------------------

def verify_command(args: argparse.Namespace) -> int:
    try:
        verdict = verify(args.pack)
    except Refused as exc:
        print(f"Refused. {exc}")
        if args.json:
            _write(Path(args.json), {"schema": VERDICT, "hercyna": __version__, "label": None, "refused": str(exc)})
        return EXIT_REFUSED
    print(_say(verdict))
    if args.json:
        _write(Path(args.json), verdict)
    return 0


# -- hercyna maintain ---------------------------------------------------------------------------------

def _pack_plan(pack: Path) -> dict[str, Any]:
    verify(pack)
    return json.loads((pack / "run.json").read_text(encoding="utf-8"))


def draw(args: argparse.Namespace) -> int:
    pack = Path(args.pack)
    plan = _pack_plan(pack)
    seed = args.seed or secrets.token_hex(16)
    out = Path(args.out)
    _write(out, {"schema": DRAW, "pack_sha256": pack_sha256(pack), "seed": seed, "drawn": datetime.date.today().isoformat(),
                 "cases": draw_cases(seed, plan["cases"])})
    floor = " --own-floor" if plan["floor"] == "own" else ""
    print(f"Wrote {out}: {DRAW_N} cases for seed {seed}.")
    print(f"Next: hercyna run STORE --decider FILE --cases {out}{floor} --out RERUN")
    return 0


def reproduce(args: argparse.Namespace) -> int:
    pack, rerun = Path(args.pack), Path(args.run)
    plan = _pack_plan(pack)
    cases, rules, _hashes, _floor, _floor_sha = _load()
    kinds = {c["id"]: c["kind"] for c in cases}
    drawn = json.loads(Path(args.draw).read_text(encoding="utf-8"))
    if drawn.get("schema") != DRAW or drawn.get("pack_sha256") != pack_sha256(pack):
        raise StoreError(f"{args.draw} was not drawn for this pack")
    ids = draw_cases(drawn["seed"], plan["cases"])
    if drawn.get("cases") != ids:
        raise StoreError(f"{args.draw} does not hold the cases that its seed gives")
    if not (rerun / "result.json").is_file():
        raise StoreError(f"{rerun} is not a finished run")
    again = json.loads((rerun / "run.json").read_text(encoding="utf-8"))
    if again.get("cases") != ids or again.get("repeats") != 3:
        raise StoreError(f"{rerun} did not run the {DRAW_N} drawn cases with three repeats. Use --cases {args.draw}")
    if again["decider"]["id"] != plan["decider"]["id"] or again["floor"] != plan["floor"]:
        raise StoreError(f"{rerun} used another decider or another floor than the pack")

    def read(folder: Path, name: str) -> list[dict[str, Any]]:
        return [json.loads(x) for x in (folder / name).read_text(encoding="utf-8").split("\n") if x.strip()]

    then = {(r["case"], r["repeat"]): r["action"] for r in read(pack, "metrics.jsonl") if r["kind"] == "view" and r["system"] == STORE}
    now = {(r["case"], r["repeat"]): r["action"] for r in read(rerun, "calls.jsonl") if r["kind"] == "view" and r["system"] == STORE}
    view_then = {r["case"]: r["text"] for r in read(pack, "views.jsonl")}
    view_now = {r["case"]: r["text"] for r in read(rerun, "views.jsonl")}
    slots = [(cid, r) for cid in ids for r in (1, 2, 3)]
    states = lambda views, cid: [f["state"] for f in rules.check(cid, views[cid])["facts"]]  # noqa: E731
    count = lambda actions: {k: v for k, v in score((actions[s], RIGHT[kinds[s[0]]]) for s in slots).items()}  # noqa: E731
    record = {"schema": REPRODUCTION, "hercyna": __version__, "pack_sha256": pack_sha256(pack), "seed": drawn["seed"],
              "drawn": drawn["drawn"], "cases": ids, "decider": plan["decider"]["id"], "floor": plan["floor"],
              "slots": len(slots), "same_action": sum(then[s] == now[s] for s in slots),
              "same_view": sum(view_then[c] == view_now[c] for c in ids),
              "same_facts": sum(states(view_then, c) == states(view_now, c) for c in ids),
              "pack": count(then), "rerun": count(now), "granted": bool(args.grant)}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    _write(out, record)
    print(f"Rerun of {len(ids)} cases, {len(slots)} slots. These are all drawn slots, with no gate.")
    print(f"  Same action in {record['same_action']} of {len(slots)} slots. Same view in {record['same_view']} of {len(ids)} cases. "
          f"Same facts found in {record['same_facts']} of {len(ids)}.")
    for name, c in (("pack ", record["pack"]), ("rerun", record["rerun"])):
        print(f"  {name}  wrong {c['wrong']}, withheld {c['withheld']}, right {c['right']} of {c['slots']}")
    if args.grant:
        print(f"Wrote {out}. It gives the pack the label {REPRODUCED}.")
    else:
        print(f"Wrote {out}. It gives no label yet. Read the numbers. Run again with --grant to give the label {REPRODUCED}.")
    return 0


def _record(path: Path, pack: Path, cases: Sequence[str]) -> dict[str, Any] | None:
    """The rerun record of a pack, when it is whole, names this pack and grants the label."""
    if not path.is_file():
        return None
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        ok = (rec["schema"] == REPRODUCTION and rec["granted"] is True and rec["pack_sha256"] == pack_sha256(pack)
              and rec["cases"] == draw_cases(rec["seed"], cases) and len(rec["cases"]) == DRAW_N)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not ok:
        return None
    return {k: rec[k] for k in ("seed", "drawn", "slots", "same_action", "same_view", "same_facts", "pack", "rerun")}


def build_index(submissions: Path, reproductions: Path) -> tuple[dict[str, Any], list[str]]:
    """The file of the community page, and the packs that were refused. No number is pooled over packs."""
    rows, refused = [], []
    for sub in sorted(submissions.glob("*/*/submission.json")):
        pack = sub.parent
        name = f"{pack.parent.name}/{pack.name}"
        if (pack / "manifest.json").is_file() and not (pack / "run.json").is_file():
            continue  # a pack of `bench submit pack`. `bench verify` checks it. It is not a community row
        try:
            verdict = verify(pack)
        except Refused as exc:
            refused.append(f"{name}: {exc}")
            continue
        plan = json.loads((pack / "run.json").read_text(encoding="utf-8"))
        rerun = _record(reproductions / pack.parent.name / f"{pack.name}.json", pack, plan["cases"])
        row = {k: verdict[k] for k in ("product", "product_version", "config", "store", "submitter", "organisation",
                                       "adapter_source", "attempts", "packed", "decider", "floor", "counted_cases",
                                       "rows", "facts", "flags", "pack_sha256", "cases")}
        rows.append({"pack": name, **row, "label": REPRODUCED if rerun else verdict["label"], "rerun": rerun})
    rows.sort(key=lambda r: (r["product"].lower(), r["packed"], r["decider"]["id"], r["pack"]))
    return {"schema": COMMUNITY, "hercyna": __version__, "labels": MEANING, "limit": LIMIT, "rows": rows}, refused


def index(args: argparse.Namespace) -> int:
    submissions = Path(args.submissions)
    reproductions = Path(args.reproductions) if args.reproductions else submissions.parent / "reproductions"
    data, refused = build_index(submissions, reproductions)
    for line in refused:
        print(f"Refused. {line}")
    if refused:
        return EXIT_REFUSED
    if args.out:
        _write(Path(args.out), data)
    for r in data["rows"]:
        print(f"{r['pack']}: {r['label']}")
    print(f"{len(data['rows'])} pack{'' if len(data['rows']) == 1 else 's'}." + (f" Wrote {args.out}." if args.out else ""))
    return 0


__all__ = ["KINDS", "Refused", "build_index", "draw_cases", "leak_hits", "pack_sha256", "recount", "verify"]
