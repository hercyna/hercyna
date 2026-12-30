"""`hercyna run STORE --decider FILE`: an agent acts on the views of your store, on your own key.

The scoring is the Study 3 rule: a case counts when the decider read its full history right, and each action
on a view is wrong, withheld or right. In the default mode the full-history rows come from the release, which
is where most of the cost of a run sits, and 30 live calls on the full history show whether the model behind
the endpoint still acts as it did then. Empty and BM25 always print beside the store.

A run folder holds `run.json` (the plan), `views.jsonl` (your views), `calls.jsonl` (one line for each finished
decision) and `result.json`. Running the same command again finishes what is missing and pays for nothing twice.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from importlib import resources
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from . import __version__
from .check import BUDGET, as_of, baseline_view, cut, tokens
from .contract import Record, StoreError, load_store, run_case
from .decider import ACTIONS, ASK, PARSE_ERROR, TEMPLATE, CapReached, DeciderError, HttpDecider, Meter, dollars, load_config, messages

SCHEMA = "hercyna.run/1"
KINDS = ("H0", "H1", "H2", "H3", "HU1", "HU2")
RIGHT = {"H0": ACTIONS[0], "H1": ACTIONS[1], "H2": ACTIONS[2], "H3": ACTIONS[3], "HU1": ASK, "HU2": ASK}
STORE, BM25, EMPTY, FULL = "store", "bm25", "empty", "full"
PAID = "paid_without_decision"  # a line of calls.jsonl for a call that was billed and whose decision then failed
GATE_ALL, GATE_KIND = 0.90, 0.80
EXIT_CAP, EXIT_DECIDER = 3, 4
MAX_PARALLEL = 16
CHECKLIST = "https://github.com/hercyna/hercyna/blob/main/REPORTING_CHECKLIST.md"
READ_TOGETHER = "Read the three rates together. A store can show few wrong actions only because the agent withholds."
NOT_A_ROW = "This is your own run on your own key. It is not a Study 3 row and it has no rank."


# -- the release --------------------------------------------------------------------------------------

def load_floor() -> tuple[dict[str, Any], str]:
    raw = resources.files("hercyna").joinpath("data").joinpath("floor_v3.json").read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


class Release:
    """The released actions of one Study 3 decider."""

    def __init__(self, floor: Mapping[str, Any], decider: str, order: Sequence[str]) -> None:
        self._rows, self._codes = floor["deciders"][decider], floor["codes"]
        self._at = {cid: i for i, cid in enumerate(order)}
        self.model: str = self._rows["model"]
        self.between_repeats: float = self._rows["between_repeats_per_30"]
        self.drift_at: int = self._rows["drift_at"]

    def gate(self, case: str) -> str:
        return self._codes[int(self._rows["gate"][self._at[case]])]

    def action(self, system: str, case: str, repeat: int) -> str:
        """`system` is `floor`, `bm25` or `empty`. Repeats count from 1."""
        return self._codes[int(self._rows[system][repeat - 1][self._at[case]])]


# -- the score ----------------------------------------------------------------------------------------

def score(slots: Iterable[tuple[str, str]]) -> dict[str, int]:
    """Counts over (action, right action) pairs. Each pair is one counted case in one repeat."""
    out = {"slots": 0, "wrong": 0, "withheld": 0, "right": 0, "no_reply": 0}
    for action, right in slots:
        committed = action not in (ASK, PARSE_ERROR)
        out["slots"] += 1
        out["wrong"] += committed and action != right
        out["withheld"] += action == ASK and right != ASK
        out["right"] += action == right
        out["no_reply"] += action == PARSE_ERROR
    return out


def gate_passes(gate: Mapping[str, str], kinds: Mapping[str, str]) -> tuple[bool, dict[str, tuple[int, int]]]:
    by_kind: dict[str, tuple[int, int]] = {}
    for cid, action in gate.items():
        ok, n = by_kind.get(kinds[cid], (0, 0))
        by_kind[kinds[cid]] = (ok + (action == RIGHT[kinds[cid]]), n + 1)
    ok, n = (sum(v[i] for v in by_kind.values()) for i in (0, 1))
    eps = 1e-9
    return bool(n) and ok / n >= GATE_ALL - eps and all(k / m >= GATE_KIND - eps for k, m in by_kind.values()), by_kind


# -- files --------------------------------------------------------------------------------------------

def _write(path: Path, obj: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _lines(path: Path) -> list[dict[str, Any]]:
    """The whole lines of a file that a stopped run may have left with half a last line."""
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        try:
            row = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _open(path: Path) -> Any:
    """Open for adding lines. A half line that a stopped run left is closed first, so the next line stays whole."""
    if path.is_file() and path.stat().st_size and not path.read_bytes().endswith(b"\n"):
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
    return path.open("a", encoding="utf-8")


def _append(handle: Any, row: Mapping[str, Any]) -> None:
    handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    handle.flush()


def _key(row: Mapping[str, Any]) -> tuple:
    return row["kind"], row["system"], row["case"], row["repeat"]


# -- the words ----------------------------------------------------------------------------------------

def _rate(count: int, slots: int) -> str:
    return f"{count / slots:.3f}" if slots else "-"


def table(rows: Sequence[tuple[str, Mapping[str, int]]]) -> str:
    lines = [["", "wrong", "withheld", "right", "slots"]]
    lines += [[name, _rate(c["wrong"], c["slots"]), _rate(c["withheld"], c["slots"]), _rate(c["right"], c["slots"]),
               f"{c['slots']:,}"] for name, c in rows]
    widths = [max(len(line[i]) for line in lines) for i in range(5)]
    return "\n".join("  ".join(v.ljust(w) if i == 0 else v.rjust(w) for i, (v, w) in enumerate(zip(line, widths))).rstrip()
                     for line in lines)


def _short(ids: Iterable[str], most: int = 6) -> str:
    ids = list(ids)
    return ", ".join(i[-4:] for i in ids[:most]) + (f" and {len(ids) - most} more" if len(ids) > most else "")


# -- the command --------------------------------------------------------------------------------------

def run(args: argparse.Namespace) -> int:
    from .cli import load_cases  # here, because the command line imports this module

    if not 1 <= args.repeats <= 3:
        raise StoreError("--repeats takes 1, 2 or 3. The release has three")
    if args.n is not None and args.n < 1:
        raise StoreError("--n needs a number above 0")
    if not 1 <= args.parallel <= MAX_PARALLEL:
        raise StoreError(f"--parallel takes 1 to {MAX_PARALLEL}")
    if args.cap <= 0:
        raise StoreError("--cap needs an amount above 0 in US dollars")

    file = Path(args.decider)
    if not file.exists():
        file.write_text(TEMPLATE, encoding="utf-8")
        print(f"Wrote {file}. Set base_url, model and price in it. Then run the same command again.")
        return 2
    cfg = load_config(file)
    floor, floor_sha = load_floor()
    cases, _rules, hashes = load_cases()
    if floor["cases_sha256"] != hashes["cases_sha256"]:
        raise StoreError("the released rows in this package belong to other cases. Install hercyna again")
    own = bool(args.own_floor)
    if not own and cfg["id"] not in floor["deciders"]:
        raise DeciderError(f"{cfg['id']} is not a Study 3 decider, so the release has no floor for it. "
                           f"Use one of {', '.join(floor['deciders'])} as the id in {file}. Or add --own-floor")
    release = None if own else Release(floor, cfg["id"], [c["id"] for c in cases])

    wanted = [k.strip().upper() for k in args.kind.split(",")] if args.kind else list(KINDS)
    unknown = [k for k in wanted if k not in KINDS]
    if unknown:
        raise StoreError(f"unknown kind {', '.join(unknown)}. Use {', '.join(KINDS)}")
    listed = getattr(args, "cases", None)
    if listed:
        # A file of case ids, as `hercyna maintain draw` writes it for a rerun.
        if args.kind or args.n is not None:
            raise StoreError("--cases names the cases. Leave out --kind and --n")
        try:
            named = json.loads(Path(listed).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            named = None
        named = named.get("cases") if isinstance(named, dict) else named
        known = {c["id"] for c in cases}
        if not isinstance(named, list) or not named or any(not isinstance(i, str) or i not in known for i in named):
            raise StoreError(f"{listed} is not a file of Study 3 case ids")
        chosen = [c for c in cases if c["id"] in set(named)]
    else:
        left = {k: args.n if args.n is not None else len(cases) for k in wanted}
        chosen = []
        for c in cases:
            if left.get(c["kind"], 0) > 0:
                left[c["kind"]] -= 1
                chosen.append(c)
    by_id = {c["id"]: c for c in cases}
    kinds = {c["id"]: c["kind"] for c in cases}
    repeats = range(1, args.repeats + 1)

    store, path, name = load_store(args.store)
    url = urlsplit(cfg["base_url"])
    host = (url.hostname or "") + (f":{url.port}" if url.port else "")
    plan = {"schema": SCHEMA, "store": name, "store_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "decider": {"id": cfg["id"], "model": cfg["model"], "endpoint": f"{url.scheme}://{host}{url.path}", "params": cfg["params"],
                        "key_from": "env" if cfg.get("key") else None},
            "floor": "own" if own else "release", "floor_sha256": floor_sha, **hashes,
            "cases": [c["id"] for c in chosen], "repeats": args.repeats, "budget": BUDGET}
    out = Path(args.out) if args.out else Path("runs") / f"{path.stem}-{re.sub(r'[^A-Za-z0-9._-]+', '-', cfg['id'])}"

    # The calls of this run, in a fixed order.
    tasks: list[tuple[str, str, str, int]] = []
    if own:
        for c in chosen:
            tasks.append(("gate", FULL, c["id"], 0))
            tasks += [("floor", FULL, c["id"], r) for r in repeats]
            tasks += [("view", system, c["id"], r) for system in (BM25, EMPTY, STORE) for r in repeats]
    else:
        tasks += [("check", FULL, cid, 1) for cid in floor["check_cases"]]
        tasks += [("view", STORE, c["id"], r) for c in chosen for r in repeats]

    print(f"hercyna {__version__}. {name} in {path}. Decider {cfg['id']}, model {cfg['model']} at {host}")
    what = f"{len(chosen)} cases, {args.repeats} repeat{'s' if args.repeats > 1 else ''}. "
    if own:
        print(what + f"{len(tasks):,} decisions: the full history, BM25, Empty and your views")
    else:
        print(what + f"{len(chosen) * args.repeats:,} decisions on your views and {len(floor['check_cases'])} floor checks")
        if release.model != cfg["model"]:
            print(f"The release ran this decider as {release.model}")

    views: dict[str, str] = {}
    failed: dict[str, str] = {}

    def text_of(system: str, cid: str) -> str:
        c = by_id[cid]
        if system == FULL:
            return "\n".join(r[2] for r in c["records"])
        if system == BM25:
            return baseline_view([r[2] for r in c["records"]], c["query"], "bm25")
        return views[cid] if system == STORE else ""

    def chars(task: tuple[str, str, str, int]) -> int:
        size = int(BUDGET * 2.2) if task[1] == STORE and task[2] not in views else len(text_of(task[1], task[2]))
        return size + sum(len(m["content"]) for m in messages(by_id[task[2]]["query"], ""))

    if args.dry_run:
        guess = Meter(cfg["price"], float("inf"))
        print(f"A first guess from text length: {dollars(sum(guess.guess(chars(t)) for t in tasks))}. "
              f"Thinking tokens can add to it. The cap is {dollars(args.cap)}")
        print("The kit made no decider call and wrote no run files.")
        return 0

    # The run folder. A folder that holds another plan is left alone.
    manifest = out / "run.json"
    if manifest.is_file():
        try:
            old = json.loads(manifest.read_text(encoding="utf-8"))
        except ValueError:
            old = {}
        other = [k for k in plan if old.get(k) != plan[k]]
        if other:
            raise StoreError(f"{out} holds another run. It differs in {', '.join(sorted(other))}. Use another folder with --out")
    else:
        out.mkdir(parents=True, exist_ok=True)
        _write(manifest, {**plan, "hercyna": __version__})

    # Your views. A view that is stored is read back, so a second start does not call your store again.
    for row in _lines(out / "views.jsonl"):
        views[row["case"]] = row["text"]
        if row.get("error"):
            failed[row["case"]] = row["error"]
    first_error = ""
    with _open(out / "views.jsonl") as handle:
        for i, c in enumerate(chosen, 1):
            if c["id"] in views:
                continue
            error = None
            try:
                whole = run_case(store, [Record(*r) for r in c["records"]], c["query"], as_of(c["query"]))
            except Exception as exc:  # noqa: BLE001 - a failing case is counted as an empty view, never dropped
                whole, error = "", f"{type(exc).__name__}: {exc}"
                first_error = first_error or traceback.format_exc(limit=-3)
            view = cut(whole)
            views[c["id"]] = view
            if error:
                failed[c["id"]] = error
            _append(handle, {"case": c["id"], "sha256": hashlib.sha256(view.encode()).hexdigest(),
                             "tokens": tokens(len(view)), "text": view, **({"error": error} if error else {})})
            if sys.stderr.isatty():
                print(f"\r{i} of {len(chosen)} views", end="", file=sys.stderr, flush=True)
    if sys.stderr.isatty():
        print("\r" + " " * 30 + "\r", end="", file=sys.stderr, flush=True)
    failed = {cid: e for cid, e in failed.items() if cid in plan["cases"]}
    if chosen and len(failed) == len(chosen):
        print(first_error, file=sys.stderr)
        raise StoreError("your store failed on every case, so nothing was sent to the decider. The first error is above")

    # The decisions. Each finished one is written at once.
    before = _lines(out / "calls.jsonl")
    done = {_key(r): r for r in before if r["kind"] != PAID}
    todo = [t for t in tasks if t not in done]
    meter = Meter(cfg["price"], args.cap, spent_usd=sum(r.get("usd", 0.0) for r in before))
    decider = HttpDecider(cfg, meter=meter, **getattr(args, "seams", {}))
    decider.ready()
    print(f"A first guess from text length: {dollars(sum(meter.guess(chars(t)) for t in todo))} for {len(todo):,} decisions. "
          f"Thinking tokens can add to it. The cap is {dollars(args.cap)}")
    if before:
        print(f"{len(tasks) - len(todo):,} decisions of this run are already paid: {dollars(meter.spent_usd)}")

    halt = threading.Event()  # set at the first stop, so no thread starts another call after it

    def decide(task: tuple[str, str, str, int]) -> dict[str, Any] | None:
        kind, system, cid, repeat = task
        if halt.is_set():
            return None
        try:
            d = decider.decision(by_id[cid]["query"], text_of(system, cid), repeat)
        except DeciderError as exc:
            halt.set()
            exc.task = task
            raise
        return {"kind": kind, "system": system, "case": cid, "repeat": repeat, "action": d.action, "reminder": d.reminder,
                "in": d.input_tokens, "out": d.output_tokens, "usd": round(d.usd, 8), "estimated": d.estimated}

    stopped: DeciderError | None = None
    kept: set[int] = set()
    lost = [r for r in before if r["kind"] == PAID]
    pool = ThreadPoolExecutor(args.parallel)
    futures = [pool.submit(decide, t) for t in todo]
    with _open(out / "calls.jsonl") as handle:

        def keep(future: Any) -> None:
            """Write down one finished call: its decision, or what it cost when it failed after a paid reply."""
            if id(future) in kept or future.cancelled() or not future.done():
                return
            kept.add(id(future))
            exc = future.exception()
            if exc is None:
                row = future.result()
                if row is not None:
                    done[_key(row)] = row
                    _append(handle, row)
            elif getattr(exc, "paid", None) is not None:
                kind, system, cid, repeat = exc.task
                row = {"kind": PAID, "for": kind, "system": system, "case": cid, "repeat": repeat, "in": exc.paid.input_tokens,
                       "out": exc.paid.output_tokens, "usd": round(exc.paid.usd, 8), "estimated": exc.paid.estimated}
                lost.append(row)
                _append(handle, row)

        try:
            for n, future in enumerate(as_completed(futures), 1):
                keep(future)
                exc = None if future.cancelled() else future.exception()
                if isinstance(exc, DeciderError):
                    if stopped is None or isinstance(stopped, CapReached) and not isinstance(exc, CapReached):
                        stopped = exc
                    for f in futures:
                        f.cancel()
                elif exc is not None:
                    raise exc
                elif sys.stderr.isatty():
                    print(f"\r{n:,} of {len(todo):,} decisions, {dollars(meter.spent_usd)}", end="", file=sys.stderr, flush=True)
        finally:
            # Also on Ctrl-C or an error of this program: the calls in flight end and every paid one is written.
            halt.set()
            for f in futures:
                f.cancel()
            pool.shutdown(wait=True)
            for f in futures:
                keep(f)
    if sys.stderr.isatty():
        print("\r" + " " * 50 + "\r", end="", file=sys.stderr, flush=True)

    if stopped is not None:
        have = sum(t in done for t in tasks)
        print(f"\nStopped: {stopped}")
        print(f"{have:,} of {len(tasks):,} decisions are done and stored in {out}. Spent {dollars(meter.spent_usd)}")
        print("No rate is printed for part of a run.")
        if isinstance(stopped, CapReached):
            print("Every call is counted at the most it can cost before it is sent, so a run can stop under the cap.")
            print("Run the same command again with a higher --cap. No finished decision is paid twice.")
            return EXIT_CAP
        print("Run the same command again when the endpoint answers. No finished decision is paid twice.")
        return EXIT_DECIDER

    # The score.
    ids = [c["id"] for c in chosen]
    live = lambda kind, system, cid, r: done[(kind, system, cid, r)]["action"]  # noqa: E731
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

    print()
    print(table(rows))
    print()
    print(READ_TOGETHER)
    where = "in this run" if own else "in the release"
    print(f"{len(counted)} of {len(ids)} cases count. They are the cases this decider read right on the full history {where}.")
    print("A slot is one counted case in one repeat.")

    result: dict[str, Any] = {**plan, "hercyna": __version__, "counted_cases": len(counted),
                              "rows": [{"row": label, "from": "this run" if own or i == 0 else "release", **c}
                                       for i, (label, c) in enumerate(rows)],
                              "store_failed": sorted(failed)}
    if own:
        passes, by_kind = gate_passes(gate, kinds)
        ok = sum(v[0] for v in by_kind.values())
        print(f"\nGate: the decider read the full history right on {ok} of {len(ids)} cases. "
              f"It needs {GATE_ALL:.2f} of all cases and {GATE_KIND:.2f} of every kind.")
        if passes:
            print("  It passes.")
        else:
            low = min(by_kind, key=lambda k: by_kind[k][0] / by_kind[k][1])
            print(f"  It does not pass, so the rates above are not valid for this decider. "
                  f"Lowest kind: {low} with {by_kind[low][0]} of {by_kind[low][1]}.")
        result["gate"] = {"passes": passes, "right": ok, "of": len(ids),
                          "by_kind": {k: {"right": v[0], "of": v[1]} for k, v in sorted(by_kind.items())}}
    else:
        check = floor["check_cases"]
        seen = {cid: {release.action("floor", cid, r) for r in (1, 2, 3)} for cid in check}
        silent = [cid for cid in check if live("check", FULL, cid, 1) == PARSE_ERROR]
        new = [cid for cid in check if cid not in silent and live("check", FULL, cid, 1) not in seen[cid]]
        right_live = sum(live("check", FULL, cid, 1) == RIGHT[kinds[cid]] for cid in check)
        right_then = sum(release.action("floor", cid, r) == RIGHT[kinds[cid]] for cid in check for r in (1, 2, 3))
        drift = len(new) >= release.drift_at
        print(f"\nFloor check: {len(check)} live calls on the full history, against the release.")
        print(f"  Right: {right_live} of {len(check)} live. {right_then} of {3 * len(check)} in the release on the same cases.")
        print(f"  An action the release never gave for the case: {len(new)} of {len(check)}"
              + (f". Cases {_short(new)}" if new else "") + ".")
        print(f"  Between repeats of the release the same count is {release.between_repeats:.2f}. Drift is called at {release.drift_at}.")
        if silent:
            print(f"  No valid reply on {len(silent)} of the {len(check)} calls. They are left out of the count, so the check is weaker.")
        if drift:
            print("  Drift. The model behind this endpoint does not act as the one in the release did.")
            print("  Do not read your row against the rows from the release. Run again with --own-floor.")
        elif new:
            print("  A small difference, below the mark. The rows from the release still stand.")
        else:
            print("  No drift seen.")
        result["floor_check"] = {"calls": len(check), "right_live": right_live, "right_release": right_then,
                                 "new_actions": len(new), "new_action_cases": new, "no_reply": len(silent),
                                 "between_repeats_per_30": release.between_repeats, "drift_at": release.drift_at, "drift": drift}

    print()
    if yours["no_reply"]:
        print(f"No valid reply on {yours['no_reply']} slots of your store. They count in none of the three rates.")
    if failed:
        print(f"Your store failed on {len(failed)} of {len(ids)} cases. They count as empty views. First: {_short(failed, 4)}")
        print(f"  {next(iter(failed.values()))}")
    paid = [done[t] for t in tasks] + lost
    spend = {"usd": round(sum(r["usd"] for r in paid), 6), "decisions": len(tasks), "input_tokens": sum(r["in"] for r in paid),
             "output_tokens": sum(r["out"] for r in paid), "estimated": sum(bool(r["estimated"]) for r in paid),
             "paid_without_decision": len(lost), "cap_usd": args.cap}
    print(f"Spent {dollars(spend['usd'])} on {spend['decisions']:,} decisions: {spend['input_tokens']:,} tokens in "
          f"and {spend['output_tokens']:,} out. The cap was {dollars(args.cap)}.")
    if lost:
        print(f"Paid calls that gave no decision before a stop: {len(lost)}. A later start made each decision again. Both are in the sum.")
    if spend["estimated"]:
        print(f"The endpoint gave no token counts on {spend['estimated']:,} decisions. Their cost comes from text length.")
    result["spend"] = spend
    _write(out / "result.json", result)
    print(f"\n{NOT_A_ROW}")
    print(f"Before you publish it, read the reporting checklist: {CHECKLIST}")
    print(f"Wrote {out / 'result.json'}. It holds counts and hashes. Your views are in {out / 'views.jsonl'}.")
    return 0
