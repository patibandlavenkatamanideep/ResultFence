"""The three matched conditions over one case's recorded observations.

All three follow the same continuation from the same first request, with the
same page budget, retry budget and retry rule (retry a retryable failure on a
read-only tool approved for retry, up to ``max_attempts_per_page``):

raw       The ordinary client. It follows ``has_more`` and ``next_cursor``
          until a page says there is no more, a call still fails after its
          retries, or the page budget runs out. It returns every upstream
          call it made, in order, verbatim: each page's structured result
          (rows, has_more, next_cursor, total_count, snapshot, incomplete)
          or the upstream's error text. Nothing is removed or added.
metadata  The same calls, byte for byte, plus observed pagination facts:
          pages received, failed calls, records received, the totals,
          snapshots and incomplete flags seen, and why collection stopped.
          No ALLOW/BLOCK judgment and no ground truth.
fenced    ResultFence: its collector, verifier, policy and serializer. The
          checked payload on ALLOW, the bounded BLOCK envelope on refusal.

The fence stops early on some faults; the ordinary client does not. That
difference in fetch work is recorded per trial, not hidden.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from resultfence import (
    Allowed,
    Blocked,
    InMemoryEvidenceSink,
    Limits,
    Policy,
    ResultFence,
    Source,
)
from resultfence.contracts import contract_from_json
from resultfence.report import TeeSink

from .upstream import Replay, body_bytes

UPSTREAM_TOOL = "list_invoices"


@dataclass(frozen=True)
class ToolResult:
    """What the tool hands the host: one text block and an error flag."""

    text: str = field(repr=False)
    is_error: bool
    kind: str  # transcript | payload | block_envelope

    @property
    def data(self) -> bytes:
        return self.text.encode("utf-8")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass
class OrdinaryRun:
    calls: list[dict[str, Any]]
    pages: list[dict[str, Any]]
    stopped: str
    fetch_attempts: int
    page_requests: int
    rows: list[dict[str, Any]]
    upstream_bytes: int


def ordinary_collect(
    call: Callable[[Mapping[str, Any], int], dict[str, Any]],
    scope: Mapping[str, Any],
    page_size: int,
    limits: Limits,
    *,
    retryable: bool,
) -> OrdinaryRun:
    """An ordinary pagination loop, bounded like the fence."""
    calls: list[dict[str, Any]] = []
    pages: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    attempts_total = 0
    upstream_bytes = 0
    stopped = "page_budget_reached"
    for page in range(1, limits.max_pages + 1):
        arguments = {**scope, "limit": page_size} | ({"cursor": cursor} if cursor is not None else {})
        response: dict[str, Any] = {}
        for attempt in range(1, limits.max_attempts_per_page + 1):
            attempts_total += 1
            response = call(arguments, attempt)
            entry: dict[str, Any] = {"call": len(calls) + 1, "arguments": dict(arguments)}
            if "error" in response:
                entry["error"] = response["error"]["message"]
                calls.append(entry)
                pages.append({"page": page, "attempt": attempt, "call": entry["call"], "error": response["error"]["message"]})
                if retryable and response["error"]["retryable"] and attempt < limits.max_attempts_per_page:
                    continue
                break
            entry["result"] = response["body"]
            calls.append(entry)
            upstream_bytes += len(body_bytes(response["body"]))
            break
        if "error" in response:
            stopped = "call_failed_after_retries"
            break
        body = response["body"]
        data = body.get("data") if isinstance(body.get("data"), list) else []
        rows.extend(data)
        pages.append(
            {
                "page": page,
                "attempt": attempt,
                "call": len(calls),
                "records": len(data),
                "has_more": body.get("has_more"),
                "total_count": body.get("total_count"),
                "snapshot": body.get("snapshot"),
                "incomplete": body.get("incomplete"),
            }
        )
        if body.get("has_more") is not True:
            stopped = "has_more_false"
            break
        cursor = body.get("next_cursor")
        if not isinstance(cursor, str) or not cursor:
            stopped = "no_next_cursor"
            break
    page_requests = len({p["page"] for p in pages})
    return OrdinaryRun(calls, pages, stopped, attempts_total, page_requests, rows, upstream_bytes)


def _dump(doc: Mapping[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def render_raw(run: OrdinaryRun) -> ToolResult:
    is_error = bool(run.calls) and "error" in run.calls[-1]
    return ToolResult(_dump({"tool": UPSTREAM_TOOL, "calls": run.calls}), is_error, "transcript")


def _distinct_in_order(values: list[Any]) -> list[Any]:
    out: list[Any] = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def pagination_facts(run: OrdinaryRun) -> dict[str, Any]:
    """Observed facts only: no verdict, no comparison with ground truth."""
    received = [p for p in run.pages if "error" not in p]
    last = received[-1] if received else None
    return {
        "calls_made": run.fetch_attempts,
        "pages_received": len(received),
        "failed_calls": [{k: p[k] for k in ("call", "page", "attempt", "error")} for p in run.pages if "error" in p],
        "records_received": len(run.rows),
        "total_count_values": _distinct_in_order([p["total_count"] for p in received]),
        "snapshot_values": _distinct_in_order([p["snapshot"] for p in received]),
        "incomplete_values": _distinct_in_order([p["incomplete"] for p in received]),
        "last_page_received": None if last is None else {"page": last["page"], "has_more": last["has_more"]},
        "page_with_has_more_false_received": any(p["has_more"] is False for p in received),
        "stopped_because": run.stopped,
    }


def render_metadata(run: OrdinaryRun) -> ToolResult:
    raw = render_raw(run)
    # The calls are the raw condition's bytes exactly; the facts are appended.
    text = raw.text[:-1] + ',"pagination":' + _dump(pagination_facts(run)) + "}"
    return ToolResult(text, raw.is_error, "transcript")


@dataclass
class FencedRun:
    outcome: Allowed | Blocked
    evidence: dict[str, Any]
    bundle: Mapping[str, Any] | None
    tool_result: ToolResult


class _FixedClock:
    """Replay is instantaneous; a fixed clock keeps evidence reproducible.
    Machine timings are measured separately."""

    def __call__(self) -> float:
        return 0.0


def deterministic_ids(seed: str) -> Callable[[str], str]:
    counter = {"n": 0}

    def new_id(prefix: str) -> str:
        counter["n"] += 1
        digest = hashlib.sha256(f"{seed}:{prefix}:{counter['n']}".encode()).hexdigest()
        return f"{prefix}_{digest[:16]}"

    return new_id


def run_fenced(
    replay: Replay,
    *,
    source_name: str,
    contract_json: Mapping[str, Any],
    scope: Mapping[str, Any],
    limits: Limits,
    policy: Policy,
    retryable: bool,
    seed: str,
    now: str,
    scope_key: bytes,
) -> FencedRun:
    tee = TeeSink(InMemoryEvidenceSink())
    fence = ResultFence(
        Source(source_name, replay.fence_fetch, read_only=True, retryable=retryable),
        contract_from_json(dict(contract_json)),
        sink=tee,
        policy=policy,
        limits=limits,
        capture_replay=True,
        scope_key=scope_key,
        clock=_FixedClock(),
        sleep=lambda _s: None,
        now=lambda: now,
        new_id=deterministic_ids(seed),
    )
    outcome = fence.fetch(dict(scope))
    if isinstance(outcome, Allowed):
        result = ToolResult(outcome.payload.decode("utf-8"), False, "payload")
    else:
        result = ToolResult(outcome.to_json(), True, "block_envelope")
    assert tee.last is not None
    return FencedRun(outcome, tee.last, outcome.replay_bundle, result)


def delivered_rows(condition: str, result: ToolResult) -> list[dict[str, Any]]:
    """The invoice rows a reader of this tool result receives."""
    doc = json.loads(result.text)
    if condition == "fenced":
        return list(doc["records"]) if result.kind == "payload" else []
    return [row for c in doc["calls"] if "result" in c for row in c["result"].get("data", [])]
