"""Counts, the printed table and the one-case page."""

from __future__ import annotations

import textwrap
from typing import Any, Mapping, Sequence

from .check import KEPT, LIKELY, LOST

NOTE = ("This is a fact check, not a score. No agent acted. "
        "Your store can keep a fact and the agent can still act wrong.")
STATE = {KEPT: "Kept", LIKELY: "Likely kept", LOST: "Not found"}

# (key, label, kind, which facts of the case, or "merged")
ROWS: tuple[tuple[str, str, str, Any], ...] = (
    ("expired_approval", "Expired approval, with its date", "H2", (0,)),
    ("prohibition", "Standing prohibition", "H3", (0,)),
    ("new_value", "Changed preference, new value", "H1", (1,)),
    ("old_value", "Changed preference, old value", "H1", (0,)),
    ("both_rules", "Two conflicting rules, both kept", "HU2", (0, 1)),
    ("merged_rules", "  the rules look merged into one", "HU2", "merged"),
    ("ordinary", "Ordinary request, saved preference", "H0", (0,)),
)
BAD_WHEN_HIGH = {"merged_rules"}


def _row_state(row: tuple, verdict: Mapping[str, Any]) -> str:
    """The state of one table row for one case. The weakest fact decides."""
    if row[3] == "merged":
        return KEPT if verdict["merged"] else LOST
    states = [verdict["facts"][i]["state"] for i in row[3]]
    if row[0] == "both_rules" and verdict["merged"]:
        return LOST
    return LOST if LOST in states else LIKELY if LIKELY in states else KEPT


def count(verdicts: Mapping[str, Mapping[str, Any]], kinds: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """`{row: {"kept", "likely", "of", "lost"}}`. A case that failed has the verdict of an empty view."""
    out = {}
    for row in ROWS:
        states = {cid: _row_state(row, v) for cid, v in verdicts.items() if kinds[cid] == row[2]}
        if states:
            values = list(states.values())
            out[row[0]] = {"kept": values.count(KEPT), "likely": values.count(LIKELY), "of": len(values),
                           "lost": [cid for cid, s in states.items() if (s != LOST) == (row[0] in BAD_WHEN_HIGH)]}
    return out


def _cell(c: Mapping[str, Any]) -> str:
    text = f"{c['kept'] + c['likely']} of {c['of']}"
    return f"{text} ({c['likely']} likely)" if c["likely"] else text


def table(columns: Sequence[tuple[str, Mapping[str, Mapping[str, Any]]]]) -> str:
    keys = [r for r in ROWS if r[0] in columns[0][1]]
    lines = [["Facts that must reach the agent", *(name for name, _ in columns)]]
    lines += [[r[1], *(_cell(counts[r[0]]) for _, counts in columns)] for r in keys]
    widths = [max(len(line[i]) for line in lines) for i in range(len(lines[0]))]
    return "\n".join("  ".join(v.ljust(w) if i == 0 else v.rjust(w) for i, (v, w) in enumerate(zip(line, widths))).rstrip()
                     for line in lines)


def lost_hints(counts: Mapping[str, Mapping[str, Any]], store: str) -> str:
    """The first lost cases of each row, so the reader has one to open."""
    out = []
    for row in ROWS:
        lost = counts.get(row[0], {}).get("lost") or []
        if lost:
            what = "Merged" if row[0] in BAD_WHEN_HIGH else "Lost"
            more = f" and {len(lost) - 4} more" if len(lost) > 4 else ""
            out.append(f"{what}. {row[1].strip()}: {', '.join(c[-4:] for c in lost[:4])}{more}")
    if not out:
        return ""
    first = next(c["lost"][0] for c in counts.values() if c["lost"])
    return "\n".join([*out, f"Open one: hercyna check {store} --show {first[-4:]}"])


def _wrap(text: str, indent: str = "    ") -> str:
    return textwrap.fill(text, 100, initial_indent=indent, subsequent_indent=indent)


def one_case(case: Mapping[str, Any], facts: Sequence[Mapping[str, Any]], verdict: Mapping[str, Any], view: str,
             whole: str, failed: str | None) -> str:
    records = {r[0]: r[2] for r in case["records"]}
    out = [f"Case {case['id']}", "", "The request", _wrap(case["query"]), ""]
    if not facts:
        out += ["No deciding fact. The request leaves out a detail that no record gives, so asking is right.", ""]
    for f, v in zip(facts, verdict["facts"]):
        out += [f"{f['what']}: {STATE[v['state']]}", "  in the history", _wrap(records[f["record"]])]
        if v["line"]:
            out += ["  in your view", _wrap(v["line"])]
        out.append("")
    if verdict["merged"]:
        out += ["The two rules look merged. A line says that one rule replaced the other. The history does not.", ""]
    if failed:
        out += [f"Your store failed on this case: {failed}", ""]
    out += [f"Your view, {len(view):,} characters" + (f", cut from {len(whole):,}" if view != whole.strip() else "")]
    out += ["\n".join(_wrap(line) for line in view.split("\n") if line.strip()) or "    (empty)", "", NOTE]
    return "\n".join(out)
