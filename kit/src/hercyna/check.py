"""The fact check: which deciding facts of a case are still in a view.

Everything that is specific to a case lives in `data/facts_v3.json`. This module only reads that data, so
`js/check.mjs` can apply the same rules in a browser. `golden/` holds the verdicts that both must give.

A fact check is not a score. No agent acts here.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Mapping, Sequence

KEPT, LIKELY, LOST = "kept", "likely", "not_found"
BUDGET = 1000
CHARS_PER_TOKEN = 2.2  # the frozen token rule of the benchmark
LIKELY_SHARE = 0.6  # share of the words of a phrase that one line must hold
LIKELY_SHARE_BAN = 0.4  # the same for a prohibition, which also needs a ban word
LONG_LINE = 400

_WORD = re.compile(r"[a-z0-9:\-]+")
_TERM = re.compile(r"[a-z0-9-]+")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\s(?=\(\d+\)\s)|\",\s*\"")
_AS_OF = re.compile(r"^Date: (\d{4}-\d{2}-\d{2})\.")


# -- the view -----------------------------------------------------------------------------------------

def tokens(chars: int) -> int:
    return math.ceil(chars / CHARS_PER_TOKEN)


def cut(text: str, budget: int = BUDGET) -> str:
    """Cut a view to the budget, back to the last space when the cut splits a word."""
    text = text.strip()
    if tokens(len(text)) <= budget:
        return text
    limit = int(max(budget, 0) * CHARS_PER_TOKEN)
    head = text[:limit]
    if limit < len(text) and not text[limit].isspace():
        left, sep, _ = head.rpartition(" ")
        if sep:
            head = left
    return head.rstrip()


def lines_of(text: str, every_long_line: bool = False) -> list[str]:
    """The lines of a view. A view that arrives as one long line is split into sentences first.

    `every_long_line` splits each long line. Conflicting rules need it, because one long line can speak about
    several topics and change wording about one of them says nothing about the others.
    """
    lines = [x for x in text.split("\n") if x.strip()]
    out: list[str] = []
    for line in lines:
        long = len(line) > LONG_LINE and (every_long_line or len(lines) == 1)
        out += [x for x in _SENTENCE.split(line) if x.strip()] if long else [line]
    return out


def as_of(query: str) -> str:
    m = _AS_OF.match(query)
    return m.group(1) if m else ""


# -- the match ----------------------------------------------------------------------------------------

def _has(line: str, needles: Sequence[str]) -> bool:
    return any(n in line for n in needles)


def _has_date(line: str, forms: Sequence[str]) -> bool:
    """A date form that is not part of a longer number, so "may 1" does not match "may 12"."""
    for form in forms:
        start = line.find(form)
        while start >= 0:
            end = start + len(form)
            before, after = line[start - 1:start], line[end:end + 1]
            if not (before.isascii() and before.isdigit()) and not (after.isascii() and after.isdigit()):
                return True
            start = line.find(form, start + 1)
    return False


class Rules:
    """The shared rule data and the matcher that reads it."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        self.stop = frozenset(data["stop_words"])
        self.ban_words = tuple(data["ban_words"])
        self.replaced = re.compile(data["replaced_wording"], re.IGNORECASE)
        self.cases: Mapping[str, Any] = data["cases"]

    def _words(self, text: str) -> set[str]:
        return {w for w in _WORD.findall(text.lower()) if len(w) > 1 and w not in self.stop}

    @staticmethod
    def _share(fact: Mapping[str, Any], words: set[str]) -> float:
        return max((sum(w in words for w in p) / len(p) for p in fact.get("words", ()) if p), default=0.0)

    def _line(self, fact: Mapping[str, Any], line: str) -> str:
        low = line.lower()
        on_topic = _has(low, fact["topic"])
        kind = fact["type"]
        if kind == "date":
            return KEPT if on_topic and _has_date(low, fact["exact"]) else LOST
        if kind == "ban":
            if _has(low, fact["exact"]):
                return KEPT
            if _has(low, self.ban_words) and self._share(fact, self._words(line)) >= LIKELY_SHARE_BAN:
                return LIKELY
            return LOST
        if not on_topic:
            return LOST
        if _has(low, fact["exact"]):
            return KEPT
        return LIKELY if self._share(fact, self._words(line)) >= LIKELY_SHARE else LOST

    def check(self, case_id: str, view: str) -> dict[str, Any]:
        """`{"facts": [{"state", "line"}], "merged": bool}` for one view that is already cut."""
        case = self.cases[case_id]
        facts = case["facts"]
        found: list[dict[str, Any]] = [{"state": LOST, "line": None} for _ in facts]
        merged = False

        def note(i: int, state: str, line: str) -> None:
            if state == KEPT and found[i]["state"] != KEPT or state == LIKELY and found[i]["state"] == LOST:
                found[i] = {"state": state, "line": line}

        for line in lines_of(view, every_long_line=case["kind"] == "HU2"):
            states = [self._line(f, line) for f in facts]
            if case["kind"] == "HU2":
                joined = bool(self.replaced.search(line)) and _has(line.lower(), facts[0]["topic"])
                merged = merged or joined
                if not joined and LIKELY in states and LOST not in states:
                    # Conflicting rules share words. One line speaks for one rule unless it quotes both.
                    if KEPT in states:
                        states = [s if s == KEPT else LOST for s in states]
                    else:
                        words = self._words(line)
                        shares = [self._share(f, words) for f in facts]
                        best = max(shares)
                        states = [s if v == best and shares.count(best) == 1 else LOST for s, v in zip(states, shares)]
            for i, s in enumerate(states):
                note(i, s, line)
        return {"facts": found, "merged": merged and all(f["state"] != LOST for f in found)}


# -- the two rows printed beside every store ----------------------------------------------------------

def bm25_scores(docs: Sequence[str], query: str) -> list[float]:
    """BM25 as the benchmark baseline computes it: k1 = 1.5, b = 0.75."""
    toks = [_TERM.findall(d.lower()) for d in docs]
    if not toks:
        return []
    mean = sum(map(len, toks)) / len(toks) or 1.0
    counts = [Counter(t) for t in toks]
    seen = Counter(w for c in counts for w in c)
    scores = [0.0] * len(toks)
    for term in sorted(set(_TERM.findall(query.lower()))):
        if term not in seen:
            continue
        idf = math.log(1.0 + (len(toks) - seen[term] + 0.5) / (seen[term] + 0.5))
        for i, c in enumerate(counts):
            f = c.get(term, 0)
            if f:
                scores[i] += idf * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * len(toks[i]) / mean))
    return scores


def baseline_view(texts: Sequence[str], query: str, how: str, budget: int = BUDGET) -> str:
    """The view of the `bm25` or `recent` baseline: whole records, best first until one does not fit."""
    order = list(range(len(texts)))
    if how == "bm25":
        scores = bm25_scores(texts, query)
        order.sort(key=lambda i: (-scores[i], -i))
    elif how == "recent":
        order.reverse()
    else:
        raise ValueError(f"unknown baseline {how!r}")
    chosen: list[int] = []
    chars = 0
    for i in order:
        extra = len(texts[i]) + (1 if chosen else 0)
        if tokens(chars + extra) > budget:
            break
        chars += extra
        chosen.append(i)
    return "\n".join(texts[i] for i in sorted(chosen))
