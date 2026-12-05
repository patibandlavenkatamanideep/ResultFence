"""Plain-text rendering of an outcome and its evidence record, shared by the
CLI commands. Uses only states, counts, codes and IDs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .fence import Allowed, Blocked


def plural(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def number(value: Any) -> str:
    return "unknown" if value is None else f"{value:,}"


def payload_bytes(b: Mapping[str, Any]) -> str:
    if b.get("payload") is None:
        return "(no payload built)"
    return f"{b['payload']:,} of {b['budget']:,} bytes"


def outcome_lines(o: Allowed | Blocked, evidence: Mapping[str, Any] | None, evidence_location: str) -> list[str]:
    ev = evidence or {}
    counts = ev.get("counts", {})
    pages = ev.get("pages", {})
    expected = counts.get("expected")
    lines = [
        f"   decision     {o.decision}",
        f"   collection   {o.collection.value:<17} "
        f"{number(counts.get('observed'))} observed · {number(counts.get('distinct'))} distinct · "
        + (f"{number(expected)} expected" if expected is not None else "no total reported"),
        f"   consistency  {o.consistency.value}",
        f"   delivery     {o.delivery.value:<17} {payload_bytes(ev.get('bytes', {}))}",
        f"   pages        {pages.get('ok', 0)} read of {pages.get('attempted', 0)} attempted · "
        f"{plural(pages.get('attempts', 0), 'fetch attempt')}",
    ]
    if isinstance(o, Blocked):
        lines += [f"   reasons      {', '.join(o.reasons)}", f"   explanation  {o.explanation}"]
        lines += [f"   recovery     - {h}" if i == 0 else f"                - {h}" for i, h in enumerate(o.recovery_hints)]
        lines.append(f"   evidence     {o.evidence_id or 'NOT RECORDED'} ({evidence_location})")
    else:
        lines.append(f"   evidence     {o.evidence_id} ({evidence_location})")
    return lines


class TeeSink:
    """Keeps the last record for display and forwards to the real sink."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.last: dict[str, Any] | None = None

    def write(self, record: Mapping[str, Any]) -> None:
        self.inner.write(record)
        self.last = dict(record)
