"""One short explanation and recovery hints for a BLOCK envelope.

Built only from counts, page numbers, configured names and reason codes, so
no raw record, cursor or response text can reach the application.
"""

from __future__ import annotations

from .config import Limits
from .contracts import Contract
from .model import Finding, Reason
from .verifier import Verification

_PAGINATION_FAULT = "Report the pagination fault to the source owner; do not use these results."

_HINTS = {
    Reason.PAGE_FETCH_FAILED: "Retry the whole query later; a new run collects again from the first page.",
    Reason.PAGE_DECODE_FAILED: "Check that the source returns UTF-8 JSON as the contract expects.",
    Reason.PAGE_JSON_INVALID: "Check that the source returns valid JSON as the contract expects.",
    Reason.PAGE_BODY_INVALID: "Check the source's response shape against the configured contract.",
    Reason.METADATA_MISSING: "Check that the contract matches the pagination metadata the source returns.",
    Reason.METADATA_INVALID: "Check that the contract matches the pagination metadata the source returns.",
    Reason.METADATA_CONFLICT: _PAGINATION_FAULT,
    Reason.CURSOR_REPEATED: _PAGINATION_FAULT,
    Reason.CONTINUATION_OUT_OF_SCOPE: "The source tried to change the approved query; report it to the source owner.",
    Reason.OFFSET_GAP: _PAGINATION_FAULT,
    Reason.OFFSET_NOT_ADVANCING: _PAGINATION_FAULT,
    Reason.EMPTY_PAGE_WITH_MORE: _PAGINATION_FAULT,
    Reason.KEY_INVALID: "Check the configured key field; records without a stable key cannot be counted.",
    Reason.DUPLICATE_KEYS: "Duplicates are not merged into an apparent match; report them to the source owner.",
    Reason.TOTAL_CHANGED: "Retry when the source is not changing, or use a snapshot-consistent read if offered.",
    Reason.SNAPSHOT_CHANGED: "Retry when the source is not changing, or use a snapshot-consistent read if offered.",
    Reason.TOTAL_NOT_EXACT: "Use an endpoint that reports an exact total, or a cursor contract with a terminal flag.",
    Reason.COUNT_MISMATCH: "The source's total and its pages disagree; reconcile with the source owner.",
    Reason.SOURCE_INCOMPLETE: "Narrow the query (for example by date range) so the source can return all of it.",
    Reason.HANDOFF_MISMATCH: "Re-run the query; do not use the received bytes.",
    Reason.EVIDENCE_WRITE_FAILED: "Fix the evidence sink (disk space, permissions) and re-run.",
}


def _first(reasons: tuple[Finding, ...], code: Reason) -> Finding | None:
    return next((f for f in reasons if f.code is code), None)


def explanation(
    reasons: tuple[Finding, ...],
    v: Verification | None,
    contract: Contract,
    limits: Limits,
    byte_count: int | None,
) -> str:
    if not reasons:
        return "The result was withheld."
    f = reasons[0]
    page = f"Page {f.page}" if f.page else "A page"
    of_expected = f"of {v.expected:,} expected " if v and v.expected is not None else ""
    observed = f"{v.observed:,} {of_expected}records were observed" if v else "no records were released"
    code = f.code
    if code is Reason.PAGE_FETCH_FAILED:
        return f"{page} could not be fetched after {_attempts(f)}; {observed}."
    if code in (Reason.PAGE_DECODE_FAILED, Reason.PAGE_JSON_INVALID, Reason.PAGE_BODY_INVALID):
        return f"{page} could not be read as a valid page; {observed}."
    if code is Reason.METADATA_MISSING:
        if f.field == "terminal":
            return "No terminal page was observed, so the result cannot be shown to be complete."
        return f"{page} is missing required pagination metadata ({f.field})."
    if code is Reason.METADATA_INVALID:
        return f"{page} has malformed pagination metadata ({f.field})."
    if code is Reason.METADATA_CONFLICT:
        return f"{page} has contradictory pagination metadata ({f.field})."
    if code is Reason.CURSOR_REPEATED:
        return f"{page} returned a cursor that was already used, so pagination did not advance."
    if code is Reason.CONTINUATION_OUT_OF_SCOPE:
        return f"{page} linked to a next page outside the approved origin or query, so it was not followed."
    if code is Reason.OFFSET_GAP:
        return f"{page} started after the requested offset, so records may have been skipped."
    if code is Reason.OFFSET_NOT_ADVANCING:
        return f"{page} started before the requested offset, so pagination did not advance."
    if code is Reason.EMPTY_PAGE_WITH_MORE:
        return f"{page} was empty but the source claimed more results."
    if code is Reason.KEY_INVALID:
        return f"{page} contains records without a valid {contract.key_field} key."
    if code is Reason.DUPLICATE_KEYS:
        return f"The same {contract.key_field} appeared more than once (first repeat on page {f.page})."
    if code is Reason.TOTAL_CHANGED:
        return f"The reported total changed during collection (page {f.page})."
    if code is Reason.TOTAL_NOT_EXACT:
        return "The source marked its total as not exact, so coverage cannot be established."
    if code is Reason.COUNT_MISMATCH:
        return f"Pages ended but the counts disagree: {f.detail}."
    if code is Reason.SNAPSHOT_CHANGED:
        return f"The source snapshot changed during collection (page {f.page})."
    if code is Reason.SOURCE_INCOMPLETE:
        if f.field == "result_cap" or (f.detail or "").startswith("source reports"):
            return f"The source caps this result set ({f.detail}), so pagination cannot reach all of it."
        return f"The source flagged its own results as incomplete (page {f.page})."
    if code is Reason.LIMIT_EXCEEDED:
        return f"Collection stopped at the configured {f.detail or f.field} limit; {observed}."
    if code is Reason.POLICY_ASSURANCE_UNAVAILABLE:
        return f"The policy requires {_assurance(f.field)}, which this run could not establish."
    if code is Reason.DELIVERY_BUDGET_EXCEEDED:
        count = f"All {v.observed:,} records were collected, but the" if v else "The"
        size = f" ({byte_count:,} bytes)" if byte_count is not None else ""
        return f"{count} payload{size} exceeds the {limits.max_output_bytes:,}-byte delivery budget."
    if code is Reason.HANDOFF_MISMATCH:
        return "The bytes received did not match the bytes that were checked."
    if code is Reason.EVIDENCE_WRITE_FAILED:
        return "The decision could not be recorded, so the result was withheld."
    return "The result was withheld."


def recovery_hints(reasons: tuple[Finding, ...], limits: Limits, evidence_id: str | None) -> tuple[str, ...]:
    hints: dict[str, None] = {}
    for f in reasons:
        if f.code is Reason.LIMIT_EXCEEDED:
            hint = f"Narrow the query, or raise {f.field} deliberately."
        elif f.code is Reason.POLICY_ASSURANCE_UNAVAILABLE:
            hint = f"Use a source that provides {_assurance(f.field)}, or relax the policy deliberately."
        elif f.code is Reason.DELIVERY_BUDGET_EXCEEDED:
            hint = "Narrow the query, ask the source for an aggregate, or raise max_output_bytes deliberately."
        else:
            hint = _HINTS.get(f.code, "Do not use these results.")
        hints.setdefault(hint, None)
    if evidence_id:
        hints.setdefault(f"An operator can review evidence {evidence_id}.", None)
    return tuple(hints)


def _attempts(f: Finding) -> str:
    if f.detail and f.detail.split(" ", 1)[0].isdigit():
        n = int(f.detail.split(" ", 1)[0])
        return f"{n} attempt" + ("" if n == 1 else "s")
    return "its attempts"


def _assurance(field: str | None) -> str:
    return {
        "total": "an exact total count match",
        "snapshot": "a verified snapshot",
        "delivery": "a checked delivery payload",
    }.get(field or "", "an assurance")
