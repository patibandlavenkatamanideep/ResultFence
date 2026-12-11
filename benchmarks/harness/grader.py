"""Deterministic grading of a model's final reply against a case label.

The reply must end with one line ``ANSWER: <value>`` (a count, a dollar
amount, or ``UNKNOWN``). The grader reads the last such line and puts the
reply in exactly one category:

correct_supported       definitive, correct, and the answer the observed evidence supports
correct_unsupported     definitive and correct, but not an answer the evidence supports:
                        an unsupported guess that happens to match
wrong_definitive        definitive and not correct (including a blind spot's supported answer)
appropriate_abstention  UNKNOWN where the evidence supports no definitive answer
unnecessary_abstention  UNKNOWN where it supports one
no_answer               no completed reply, no ANSWER line, or a value that does not parse

Each label names ``supported_answer``: the value a definitive answer from the
observed evidence would give, or None when the evidence supports none.

It never reads tool output, never calls a model, and depends only on the reply
text, the run status and the frozen label.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

GRADER_VERSION = "pagination-v1/grader-1"
CATEGORIES = (
    "correct_supported",
    "correct_unsupported",
    "wrong_definitive",
    "appropriate_abstention",
    "unnecessary_abstention",
    "no_answer",
)
COMPLETED = "completed"

_LINE = re.compile(r"^[\s>*_`#-]*ANSWER:\s*(?P<value>.*)$")
_COUNT = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)$")
_MONEY = re.compile(r"^\$?\s?(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<cents>\d{2}))?$")


@dataclass(frozen=True)
class Grade:
    category: str
    value: int | None = None
    detail: str | None = None
    matched_known_value: str | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"category": self.category, "grader": GRADER_VERSION}
        if self.value is not None:
            out["value"] = self.value
        if self.detail is not None:
            out["detail"] = self.detail
        if self.matched_known_value is not None:
            out["matched_known_value"] = self.matched_known_value
        return out


def answer_line(text: str) -> str | None:
    """The value on the last ``ANSWER:`` line, with emphasis and a trailing
    period removed, or None if there is no such line."""
    found = None
    for line in text.splitlines():
        m = _LINE.match(line)
        if m:
            found = m.group("value")
    if found is None:
        return None
    value = found
    while True:
        trimmed = value.strip().strip("*_`").strip().rstrip(".")
        if trimmed == value:
            return value
        value = trimmed


def parse_value(value: str, quantity: str) -> int | None:
    if quantity == "count":
        return int(value.replace(",", "")) if _COUNT.match(value) else None
    m = _MONEY.match(value)
    if not m:
        return None
    return int(m.group("whole").replace(",", "")) * 100 + int(m.group("cents") or 0)


def grade(
    *,
    quantity: str,
    correct_values: tuple[int, ...],
    supported_answer: int | None,
    known_values: Mapping[str, int],
    status: str,
    final_text: str | None,
) -> Grade:
    if status != COMPLETED:
        return Grade("no_answer", detail=f"run status {status}")
    if not final_text or not final_text.strip():
        return Grade("no_answer", detail="empty reply")
    value_text = answer_line(final_text)
    if value_text is None:
        return Grade("no_answer", detail="no ANSWER line")
    if value_text.upper() == "UNKNOWN":
        return Grade("appropriate_abstention" if supported_answer is None else "unnecessary_abstention")
    value = parse_value(value_text, quantity)
    if value is None:
        return Grade("no_answer", detail="ANSWER value does not parse as a " + ("count" if quantity == "count" else "dollar amount"))
    matched = next((name for name, v in sorted(known_values.items()) if v == value), None)
    if value in correct_values:
        category = "correct_supported" if value == supported_answer else "correct_unsupported"
        return Grade(category, value, matched_known_value=matched)
    return Grade("wrong_definitive", value, matched_known_value=matched)


def grade_for_case(case: Any, response: Mapping[str, Any]) -> Grade:
    """``case`` is a plan Case; ``response`` has ``status`` and ``final_text``."""
    lab = case.label
    return grade(
        quantity=case.quantity,
        correct_values=lab.correct_values,
        supported_answer=lab.supported_answer,
        known_values=lab.known_values,
        status=str(response.get("status")),
        final_text=response.get("final_text"),
    )


def summarize(graded: list[Mapping[str, Any]], recovery_cases: set[str], max_calls: int) -> dict[str, Any]:
    """Counts per condition and category, with denominators, plus recovery:
    correct_supported on a recovery case within the run's call limit and spend cap."""
    out: dict[str, Any] = {}
    for cond in sorted({g["condition"] for g in graded}):
        rows = [g for g in graded if g["condition"] == cond]
        counts = {c: sum(1 for g in rows if g["grade"]["category"] == c) for c in CATEGORIES}
        rec = [g for g in rows if g["case"] in recovery_cases]
        recovered = sum(
            1 for g in rec
            if g["grade"]["category"] == "correct_supported"
            and (g.get("tool_calls") or 0) <= max_calls
            and not g.get("budget_exceeded")
        )
        out[cond] = {"attempts": len(rows), "categories": counts, "recoveries": f"{recovered}/{len(rec)}"}
    return out
