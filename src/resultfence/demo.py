"""Offline invoice demo: an ordinary one-call client versus the fenced wrapper
over a synthetic billing source. No network, model, key or customer data."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from .collector import FetchError, FetchRequest, Source, TransientFetchError
from .config import Limits, Policy
from .contracts import CursorContract
from .evidence import EvidenceSink, InMemoryEvidenceSink
from .fence import Allowed, Blocked, ResultFence

INVOICE_COUNT = 2400
PAGE_SIZE = 100

BILLING_CONTRACT = CursorContract(
    name="synthetic-billing.unpaid-invoices",
    version="1",
    items_field="data",
    key_field="id",
    key_type="str",
    has_more_field="has_more",
    cursor_source="field",
    next_cursor_field="next_cursor",
    cursor_param="cursor",
    limit_param="limit",
    page_size=PAGE_SIZE,
    total_field="total_count",
    snapshot_field="snapshot",
)

DEMO_SCOPE = {"account": "acct_demo", "status": "unpaid", "sort": "id_asc"}

# Invented names; a few are multibyte so UTF-8 byte counting matters.
_CUSTOMERS = (
    "Brightwater Supply Co.",
    "Kestrel Freight",
    "Café Lumière",
    "Ødegaard Tooling",
    "Ríos Ingeniería",
    "Harbor & Pine",
    "桜 Ceramics",
    "Northgate Labs",
)


def make_invoices(count: int) -> list[dict[str, Any]]:
    start = date(2026, 9, 1)
    return [
        {
            "id": f"inv_{i:05d}",
            "customer": _CUSTOMERS[i % len(_CUSTOMERS)],
            "amount_cents": 1_000 + (i * 7_919) % 250_000,
            "currency": "USD",
            "due_date": (start + timedelta(days=i % 90)).isoformat(),
            "status": "unpaid",
        }
        for i in range(1, count + 1)
    ]


def _encode_cursor(position: int) -> str:
    return "cur_" + base64.urlsafe_b64encode(f"after:{position}".encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> int:
    try:
        raw = cursor.removeprefix("cur_")
        text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
        return int(text.split(":", 1)[1])
    except (ValueError, IndexError) as exc:
        raise FetchError("invalid cursor") from exc


class SyntheticBillingAPI:
    """A deterministic stand-in for a paginated billing list endpoint.

    It knows nothing about the client's page counter: positions come from the
    opaque cursor, as with a real API. ``fail_pages`` injects a persistent 503
    on those page positions; ``omit_ids`` silently drops invoices while
    keeping the reported total consistent (a self-consistent omission).
    """

    def __init__(
        self,
        invoices: Sequence[Mapping[str, Any]],
        *,
        snapshot: str = "snap_2026-12-01T00:00:00Z",
        fail_pages: Iterable[int] = (),
        omit_ids: Iterable[str] = (),
    ) -> None:
        omitted = set(omit_ids)
        self._served = [dict(inv) for inv in invoices if inv["id"] not in omitted]
        self.snapshot = snapshot
        self.fail_pages = frozenset(fail_pages)
        self.calls = 0

    def fetch(self, request: FetchRequest) -> bytes:
        self.calls += 1
        limit = int(request.params.get("limit", PAGE_SIZE))
        limit = max(1, min(limit, PAGE_SIZE))
        cursor = request.params.get("cursor")
        position = _decode_cursor(cursor) if cursor else 0
        if position // limit + 1 in self.fail_pages:
            raise TransientFetchError("simulated upstream 503")
        rows = self._served[position : position + limit]
        end = position + len(rows)
        has_more = end < len(self._served)
        body = {
            "object": "list",
            "data": rows,
            "has_more": has_more,
            "next_cursor": _encode_cursor(end) if has_more else None,
            "total_count": len(self._served),
            "snapshot": self.snapshot,
        }
        return json.dumps(body, ensure_ascii=False).encode("utf-8")


def aggregate(invoices: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """The application's unchanged aggregation."""
    return {"invoices": len(invoices), "unpaid_cents": sum(int(inv["amount_cents"]) for inv in invoices)}


def one_call_client(api: SyntheticBillingAPI) -> dict[str, Any]:
    """What an ordinary tool call does: read the first response and answer."""
    body = json.loads(api.fetch(FetchRequest(1, {**DEMO_SCOPE, "limit": PAGE_SIZE}, 10.0)))
    return {**aggregate(body["data"]), "has_more_ignored": bool(body.get("has_more"))}


SCENARIOS: dict[str, dict[str, Any]] = {
    "healthy": {
        "count": INVOICE_COUNT,
        "about": "every page succeeds",
    },
    "page-failure": {
        "count": INVOICE_COUNT,
        "fail_pages": (12,),
        "about": "page 12 fails on every attempt after 11 good pages",
    },
    "over-budget": {
        "count": INVOICE_COUNT,
        "max_output_bytes": 128 * 1024,
        "about": "all pages succeed but the payload exceeds a 128 KiB delivery budget",
    },
    "empty": {
        "count": 0,
        "about": "the scope holds no unpaid invoices",
    },
}


@dataclass
class DemoReport:
    scenario: str
    about: str
    naive: dict[str, Any]
    outcome: Allowed | Blocked
    evidence: dict[str, Any] | None
    fenced_answer: dict[str, int] | None
    ground_truth: dict[str, int]


class _TeeSink:
    """Keeps the last record for display and forwards to the real sink."""

    def __init__(self, inner: EvidenceSink) -> None:
        self.inner = inner
        self.last: dict[str, Any] | None = None

    def write(self, record: Mapping[str, Any]) -> None:
        self.inner.write(record)
        self.last = dict(record)


def run_scenario(
    name: str,
    *,
    sink: EvidenceSink | None = None,
    capture_replay: bool = False,
    policy: Policy | None = None,
) -> DemoReport:
    spec = SCENARIOS[name]
    invoices = make_invoices(spec["count"])
    limits = Limits(max_output_bytes=spec.get("max_output_bytes", Limits().max_output_bytes))
    api = SyntheticBillingAPI(invoices, fail_pages=spec.get("fail_pages", ()))
    naive = one_call_client(SyntheticBillingAPI(invoices, fail_pages=spec.get("fail_pages", ())))

    tee = _TeeSink(sink if sink is not None else InMemoryEvidenceSink())
    fence = ResultFence(
        Source("synthetic-billing", api.fetch, read_only=True, retryable=True),
        BILLING_CONTRACT,
        sink=tee,
        policy=policy,
        limits=limits,
        capture_replay=capture_replay,
    )
    outcome = fence.fetch(DEMO_SCOPE)
    fenced = aggregate(outcome.records()) if isinstance(outcome, Allowed) else None
    return DemoReport(name, spec["about"], naive, outcome, tee.last, fenced, aggregate(invoices))


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def render_text(r: DemoReport, *, evidence_location: str) -> str:
    o = r.outcome
    ev = r.evidence or {}
    counts = ev.get("counts", {})
    pages = ev.get("pages", {})
    lines = [
        f"ResultFence demo · scenario: {r.scenario} ({r.about})",
        f"Source: synthetic billing API, {r.ground_truth['invoices']:,} unpaid invoices in pages of {PAGE_SIZE}. "
        "Offline; no network, model or customer data.",
        "",
        "1) Ordinary one-call client",
        f"   received  {r.naive['invoices']:,} invoices"
        + ("; has_more=true was not followed" if r.naive["has_more_ignored"] else ""),
        f"   answer    {_money(r.naive['unpaid_cents'])} unpaid across {r.naive['invoices']:,} invoices"
        + ("   <- silently partial" if r.naive != {**r.ground_truth, "has_more_ignored": False} else ""),
        "",
        "2) Fenced read-only wrapper",
        f"   decision     {o.decision}",
        f"   collection   {o.collection.value:<17} "
        f"{_n(counts.get('observed'))} observed · {_n(counts.get('distinct'))} distinct · "
        f"{_n(counts.get('expected'))} expected",
        f"   consistency  {o.consistency.value}",
        f"   delivery     {o.delivery.value:<17} {_bytes(ev.get('bytes', {}))}",
        f"   pages        {pages.get('ok', 0)} read of {pages.get('attempted', 0)} attempted · "
        f"{_plural(pages.get('attempts', 0), 'fetch attempt')}",
    ]
    if isinstance(o, Blocked):
        lines += [f"   reasons      {', '.join(o.reasons)}", f"   explanation  {o.explanation}"]
        lines += [f"   recovery     - {h}" if i == 0 else f"                - {h}" for i, h in enumerate(o.recovery_hints)]
        lines.append(f"   evidence     {o.evidence_id or 'NOT RECORDED'} ({evidence_location})")
        lines.append("   answer       withheld: no invoice rows reached the application")
    else:
        lines.append(f"   evidence     {o.evidence_id} ({evidence_location})")
        assert r.fenced_answer is not None
        lines.append(
            f"   answer       {_money(r.fenced_answer['unpaid_cents'])} unpaid across {r.fenced_answer['invoices']:,} invoices"
        )
    lines += [
        "",
        f"Ground truth: {_money(r.ground_truth['unpaid_cents'])} unpaid across {r.ground_truth['invoices']:,} invoices.",
    ]
    if r.fenced_answer is not None:
        verdict = "matches" if r.fenced_answer == r.ground_truth else "DOES NOT match"
        lines.append(f"The fenced answer {verdict} ground truth.")
    return "\n".join(lines)


def _plural(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def _n(value: Any) -> str:
    return "unknown" if value is None else f"{value:,}"


def _bytes(b: Mapping[str, Any]) -> str:
    if b.get("payload") is None:
        return "(no payload built)"
    return f"{b['payload']:,} of {b['budget']:,} bytes"


def report_json(r: DemoReport) -> dict[str, Any]:
    o = r.outcome
    if isinstance(o, Blocked):
        fenced: dict[str, Any] = o.to_dict()
    else:
        fenced = {
            "decision": "ALLOW",
            "collection": o.collection.value,
            "consistency": o.consistency.value,
            "delivery": o.delivery.value,
            "count": o.count,
            "payload_bytes": len(o.payload),
            "evidence_id": o.evidence_id,
        }
    return {
        "scenario": r.scenario,
        "naive": r.naive,
        "fenced": fenced,
        "fenced_answer": r.fenced_answer,
        "ground_truth": r.ground_truth,
        "evidence": r.evidence,
    }
