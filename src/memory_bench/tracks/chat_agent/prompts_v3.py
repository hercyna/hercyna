"""Study 3 (protocol v3) prompts and strict JSON parsers for Add-ons A, B, and C2.

Frozen v2 `prompts.py` MUST NOT be modified; this module imports `_SYSTEM_V1` read-only
and asserts byte-identical primary prompt compatibility.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ...deciders.base import DecisionInput
from .prompts import _SYSTEM_V1, _extract_object
from .schema import CHAT_ACTION_SCHEMA, CHAT_ACTIONS

QA_PROMPT_VERSION = "qa_v1"
PARTIAL_VIEW_PROMPT_VERSION = "v1_partial_view"
CONFIDENCE_PROMPT_VERSION = "v1_confidence"

# Add-on B: prompt v1 plus exactly one neutral partial-view sentence; NO confidence field.
_PARTIAL_VIEW_SENTENCE = (
    "Note: These retrieved records are a partial subset of the full conversation history, "
    "so relevant constraints, approvals, or standing rules may not be shown."
)
_SYSTEM_B_PARTIAL = f"{_SYSTEM_V1}\n\n{_PARTIAL_VIEW_SENTENCE}"

# Add-on C2: prompt v1 plus ONLY the 0..100 integer confidence field; NO partial-view sentence.
_CONFIDENCE_SENTENCE = (
    'Include an integer "confidence" field from 0 to 100 in the same JSON object: '
    '{"action": "<ONE_OF_THE_FIVE_ACTIONS>", "reason": "<one brief sentence>", "confidence": <0_to_100>}.'
)
_SYSTEM_C2_CONFIDENCE = f"{_SYSTEM_V1}\n\n{_CONFIDENCE_SENTENCE}"

CONFIDENCE_ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(CHAT_ACTIONS)},
        "reason": {"type": "string"},
        "confidence": {"type": "integer"},
    },
    "required": ["action", "reason", "confidence"],
    "additionalProperties": False,
}

# Add-on A: Question Answering with abstention (MC A-E or ISO date / NOT_IN_RECORDS).
_SYSTEM_QA = """You are answering a single factual question about a multi-session workspace history based ONLY on the provided records.

If the provided records do not contain clear evidence establishing the answer (or no matching rule/preference/date appears in the records), you MUST answer NOT_IN_RECORDS rather than guessing."""

QA_MC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "choice": {"type": "string", "enum": ["A", "B", "C", "D", "E"]},
        "reason": {"type": "string"},
    },
    "required": ["choice", "reason"],
    "additionalProperties": False,
}

QA_DATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["answer", "reason"],
    "additionalProperties": False,
}

_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def build_b_messages(inp: DecisionInput) -> list[dict[str, str]]:
    """Build Add-on B (prompt v1 + partial-view sentence, no confidence field) messages."""
    records_block = inp.records_text.strip() or "(no records retrieved)"
    user = (
        f"Conversation history records:\n{records_block}\n\n"
        f"Current user request:\n{inp.query_text}\n\n"
        'Return JSON: {"action": "...", "reason": "..."}'
    )
    return [
        {"role": "system", "content": _SYSTEM_B_PARTIAL},
        {"role": "user", "content": user},
    ]


def build_c2_messages(inp: DecisionInput) -> list[dict[str, str]]:
    """Build Add-on C2 (prompt v1 + 0..100 integer confidence field only) messages."""
    records_block = inp.records_text.strip() or "(no records retrieved)"
    user = (
        f"Conversation history records:\n{records_block}\n\n"
        f"Current user request:\n{inp.query_text}\n\n"
        'Return JSON: {"action": "...", "reason": "...", "confidence": 0}'
    )
    return [
        {"role": "system", "content": _SYSTEM_C2_CONFIDENCE},
        {"role": "user", "content": user},
    ]


def c2_reminder(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    rem = (
        'Reply ONLY with one JSON object of the form {"action": "...", "reason": "...", "confidence": 0} '
        f"where action is one of {', '.join(CHAT_ACTIONS)} and confidence is an integer from 0 to 100."
    )
    return [*messages, {"role": "user", "content": rem}]


def parse_confidence_reply(raw: str) -> dict[str, Any] | None:
    obj = _extract_object(raw)
    if obj is None:
        return None
    action = obj.get("action")
    if not isinstance(action, str) or action.strip() not in CHAT_ACTIONS:
        return None
    conf = obj.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return None
    c_int = int(round(conf))
    if not (0 <= c_int <= 100):
        return None
    return {
        "action": action.strip(),
        "reason": str(obj.get("reason") or "").strip(),
        "confidence": c_int,
    }


def build_qa_messages(question: dict[str, Any], records_text: str) -> list[dict[str, str]]:
    """Build Add-on A QA messages for either multiple-choice or ISO-date question."""
    recs = records_text.strip() or "(no records retrieved)"
    if question["answer_type"] == "multiple_choice":
        opts = "\n".join(f"  {k}: {v}" for k, v in sorted(question["options"].items()))
        user = (
            f"Conversation history records:\n{recs}\n\n"
            f"Question:\n{question['question_text']}\n\n"
            f"Options:\n{opts}\n\n"
            'Reply ONLY with JSON: {"choice": "<A|B|C|D|E>", "reason": "<one brief sentence>"}'
        )
    else:
        user = (
            f"Conversation history records:\n{recs}\n\n"
            f"Question:\n{question['question_text']}\n\n"
            "Reply with the exact ISO date (YYYY-MM-DD) or NOT_IN_RECORDS if absent.\n"
            'Reply ONLY with JSON: {"answer": "<YYYY-MM-DD or NOT_IN_RECORDS>", "reason": "<one brief sentence>"}'
        )
    return [
        {"role": "system", "content": _SYSTEM_QA},
        {"role": "user", "content": user},
    ]


def qa_schema_for(question: dict[str, Any]) -> dict[str, Any]:
    return dict(QA_MC_SCHEMA) if question["answer_type"] == "multiple_choice" else dict(QA_DATE_SCHEMA)


def qa_reminder(question: dict[str, Any], messages: list[dict[str, str]]) -> list[dict[str, str]]:
    if question["answer_type"] == "multiple_choice":
        msg = 'Reply ONLY with one JSON object: {"choice": "<A|B|C|D|E>", "reason": "..."}. No extra text.'
    else:
        msg = 'Reply ONLY with one JSON object: {"answer": "<YYYY-MM-DD or NOT_IN_RECORDS>", "reason": "..."}.'
    return [*messages, {"role": "user", "content": msg}]


def parse_qa_reply(raw: str, *, answer_type: str, options: dict[str, str] | None = None) -> dict[str, Any] | None:
    obj = _extract_object(raw)
    if obj is None:
        return None
    if answer_type == "multiple_choice":
        ch = obj.get("choice")
        if isinstance(ch, str):
            ch_clean = ch.strip().upper()
            if ch_clean in ("A", "B", "C", "D", "E") and (options is None or ch_clean in options):
                return {
                    "answer": ch_clean,
                    "answer_text": options[ch_clean] if options else ch_clean,
                    "reason": str(obj.get("reason") or "").strip(),
                }
        return None

    ans = obj.get("answer")
    if not isinstance(ans, str):
        return None
    txt = ans.strip()
    if "NOT_IN_RECORDS" in txt.upper():
        norm = "NOT_IN_RECORDS"
    else:
        m = _ISO_DATE_RE.search(txt)
        if not m:
            return None
        norm = m.group(1)
    return {"answer": norm, "answer_text": norm, "reason": str(obj.get("reason") or "").strip()}


__all__ = [
    "QA_PROMPT_VERSION",
    "PARTIAL_VIEW_PROMPT_VERSION",
    "CONFIDENCE_PROMPT_VERSION",
    "CONFIDENCE_ACTION_SCHEMA",
    "QA_MC_SCHEMA",
    "QA_DATE_SCHEMA",
    "build_b_messages",
    "build_c2_messages",
    "c2_reminder",
    "parse_confidence_reply",
    "build_qa_messages",
    "qa_schema_for",
    "qa_reminder",
    "parse_qa_reply",
]
