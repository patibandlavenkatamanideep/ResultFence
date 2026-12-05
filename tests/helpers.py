"""Shared test fixtures: scripted sources and page builders.

Expected outcomes in the tests are written by hand from the spec, not
computed by the verifier.
"""

from __future__ import annotations

import copy
import itertools
from typing import Any

from resultfence import (
    CursorContract,
    InMemoryEvidenceSink,
    Limits,
    OffsetContract,
    ResultFence,
    Source,
)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def counter_ids():
    n = itertools.count(1)
    return lambda prefix: f"{prefix}_{next(n):016d}"


def make_items(n: int, key=lambda i: f"inv_{i:05d}") -> list[dict[str, Any]]:
    return [{"id": key(i), "amount_cents": 100 + i} for i in range(1, n + 1)]


def cursor_pages(
    n: int,
    page_size: int = 10,
    *,
    total: bool = True,
    snapshot: str | None = "snap-A",
    incomplete: bool | None = None,
    items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    items = make_items(n) if items is None else [dict(r) for r in items]  # pages never alias the caller's rows
    chunks = [items[i : i + page_size] for i in range(0, len(items), page_size)] or [[]]
    pages = []
    for idx, chunk in enumerate(chunks):
        last = idx == len(chunks) - 1
        body: dict[str, Any] = {"data": chunk, "has_more": not last, "next_cursor": None if last else f"cur_{idx + 2}"}
        if total:
            body["total_count"] = len(items)
        if snapshot is not None:
            body["snapshot"] = snapshot
        if incomplete is not None:
            body["incomplete_results"] = incomplete
        pages.append(body)
    return pages


def offset_pages(
    n: int,
    page_size: int = 10,
    *,
    echo: bool = True,
    exact: bool | None = None,
    items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    items = make_items(n) if items is None else [dict(r) for r in items]
    starts = list(range(0, len(items), page_size)) or [0]
    pages = []
    for start in starts:
        body: dict[str, Any] = {"items": items[start : start + page_size], "total": len(items)}
        if echo:
            body["offset"] = start
        if exact is not None:
            body["total_exact"] = exact
        pages.append(body)
    return pages


class Scripted:
    """Serves bodies by the client's page number. ``failures`` maps a page
    number to a list of per-attempt exceptions (None = succeed)."""

    def __init__(self, pages: list[Any], failures: dict[int, list[Any]] | None = None) -> None:
        self.pages = pages
        self.failures = {k: list(v) for k, v in (failures or {}).items()}
        self.requests: list[Any] = []

    def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        plan = self.failures.get(request.page)
        if plan:
            exc = plan.pop(0)
            if exc is not None:
                raise exc
        if request.page > len(self.pages):
            raise LookupError(f"script has no page {request.page}")
        body = self.pages[request.page - 1]
        return copy.deepcopy(body) if isinstance(body, (dict, list)) else body


CURSOR = CursorContract(
    name="test.cursor",
    page_size=10,
    total_field="total_count",
    snapshot_field="snapshot",
)
CURSOR_BARE = CursorContract(name="test.cursor-bare", page_size=10)  # no total, no snapshot
OFFSET = OffsetContract(name="test.offset", page_size=10, returned_offset_field="offset")

FAST = Limits(retry_delay_seconds=0)


def run_fence(
    pages: list[Any],
    *,
    contract=CURSOR,
    policy=None,
    limits: Limits = FAST,
    failures=None,
    retryable: bool = True,
    sink=None,
    clock=None,
    scope=None,
    **kwargs: Any,
):
    script = Scripted(pages, failures)
    sink = InMemoryEvidenceSink() if sink is None else sink
    fence = ResultFence(
        Source("test-source", script, read_only=True, retryable=retryable),
        contract,
        sink=sink,
        policy=policy,
        limits=limits,
        clock=clock or FakeClock(),
        sleep=lambda s: None,
        capture_replay=True,
        new_id=counter_ids(),
        now=lambda: "2026-12-05T00:00:00.000Z",
        **kwargs,
    )
    outcome = fence.fetch({"tenant": "t-1"} if scope is None else scope)
    return outcome, sink, script
