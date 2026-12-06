"""Offline MCP demo: a synthetic billing MCP server, the mapping that fences
its read-only list tool, and a host that calls both over stdio.

    host (MCP SDK client) --stdio--> resultfence mcp serve --stdio--> synthetic billing server

No network, model, key or customer data. Requires ``resultfence[mcp]``.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import mcp_types as types
from mcp import Client, StdioServerParameters
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS

from .config import Limits
from .demo import BILLING_CONTRACT, INVOICE_COUNT, PAGE_SIZE, _decode_cursor, _encode_cursor, _money, aggregate, make_invoices
from .fence import Allowed, Blocked
from .mcp_config import ArgumentSpec, McpMapping, ToolMapping, UpstreamServer
from .model import CollectionState, ConsistencyState, DeliveryState
from .report import outcome_lines

DEMO_ACCOUNT = "acct_demo"
SNAPSHOT = "snap_2026-12-01T00:00:00Z"
FAIL_MODES = ("tool-error", "protocol-error", "schema", "unstructured", "input-required", "slow", "crash")

_INVOICE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "customer": {"type": "string"},
        "amount_cents": {"type": "integer"},
        "currency": {"type": "string"},
        "due_date": {"type": "string"},
        "status": {"type": "string"},
    },
    "required": ["id", "amount_cents"],
}

LIST_INVOICES = types.Tool(
    name="list_invoices",
    description="List invoices for a billing account, one page per call.",
    input_schema={
        "type": "object",
        "properties": {
            "account": {"type": "string"},
            "status": {"type": "string", "enum": ["unpaid", "paid"]},
            "sort": {"type": "string", "enum": ["id_asc"]},
            "cursor": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": PAGE_SIZE},
        },
        "required": ["account"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "data": {"type": "array", "items": _INVOICE_SCHEMA},
            "has_more": {"type": "boolean"},
            "next_cursor": {"type": ["string", "null"]},
            "total_count": {"type": "integer"},
            "snapshot": {"type": "string"},
        },
        "required": ["data", "has_more", "next_cursor", "total_count", "snapshot"],
    },
    annotations=types.ToolAnnotations(read_only_hint=True, idempotent_hint=True),
)

VOID_INVOICE = types.Tool(
    name="void_invoice",
    description="Void one invoice. Side-effecting; never fenced.",
    input_schema={"type": "object", "properties": {"invoice_id": {"type": "string"}}, "required": ["invoice_id"]},
    annotations=types.ToolAnnotations(read_only_hint=False, destructive_hint=True),
)


def billing_server(
    *,
    count: int = INVOICE_COUNT,
    fail_page: int | None = None,
    fail_mode: str = "tool-error",
    slow_seconds: float = 2.0,
    calls: list[tuple[str, dict[str, Any]]] | None = None,
    tools: list[types.Tool] | None = None,
) -> Server[Any]:
    """The synthetic upstream. Invoices exist only for ``acct_demo``; any other
    account has none. ``fail_page`` injects one fault on that page position:
    ``tool-error`` (isError result), ``protocol-error`` (JSON-RPC error),
    ``schema`` (structured content without ``has_more``), ``unstructured``
    (text content only), ``input-required`` (asks the client for input;
    2026-07-28 connections), ``slow`` (first call only, for
    ``slow_seconds``) or ``crash`` (the process exits; stdio only).
    ``calls`` records every received call; ``tools`` overrides the listing."""
    if fail_mode not in FAIL_MODES:
        raise ValueError(f"fail_mode must be one of {FAIL_MODES}")
    invoices = make_invoices(count)
    listing = tools if tools is not None else [LIST_INVOICES, VOID_INVOICE]
    slowed: set[int] = set()
    log = calls if calls is not None else []

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(listing))

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> Any:
        args = dict(params.arguments or {})
        log.append((params.name, args))
        if params.name == "void_invoice":
            return types.CallToolResult(content=[types.TextContent(type="text", text="voided")])
        if params.name != "list_invoices":
            raise MCPError(code=INVALID_PARAMS, message="Unknown tool")
        rows_all = invoices if args.get("account") == DEMO_ACCOUNT else []
        limit = max(1, min(int(args.get("limit", PAGE_SIZE)), PAGE_SIZE))
        try:
            position = _decode_cursor(args["cursor"]) if args.get("cursor") else 0
        except Exception:
            return types.CallToolResult(content=[types.TextContent(type="text", text="invalid cursor")], is_error=True)
        page = position // limit + 1
        if page == fail_page:
            if fail_mode == "tool-error":
                text = "billing backend unavailable"
                return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)
            if fail_mode == "protocol-error":
                raise MCPError(code=INTERNAL_ERROR, message="billing backend crashed")
            if fail_mode == "unstructured":
                return types.CallToolResult(content=[types.TextContent(type="text", text="see attached")])
            if fail_mode == "input-required":
                return types.InputRequiredResult(request_state="confirm-export")
            if fail_mode == "slow" and page not in slowed:
                slowed.add(page)
                await anyio.sleep(slow_seconds)
            if fail_mode == "crash":
                os._exit(17)
        rows = rows_all[position : position + limit]
        end = position + len(rows)
        has_more = end < len(rows_all)
        body: dict[str, Any] = {
            "data": rows,
            "has_more": has_more,
            "next_cursor": _encode_cursor(end) if has_more else None,
            "total_count": len(rows_all),
            "snapshot": SNAPSHOT,
        }
        if page == fail_page and fail_mode == "schema":
            del body["has_more"]
        text = f"{len(rows)} invoices" + (" (more available)" if has_more else "")
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], structured_content=body)

    return Server("synthetic-billing", version="1", on_list_tools=list_tools, on_call_tool=call_tool)


async def serve_billing_stdio(**options: Any) -> None:
    server = billing_server(**options)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


SCENARIOS: dict[str, dict[str, Any]] = {
    "healthy": {"about": "every page succeeds"},
    "page-failure": {"fail_page": 12, "about": "the upstream tool returns isError on page 12, after 11 good pages"},
    "over-budget": {
        "max_output_bytes": 128 * 1024,
        "about": "all pages succeed but the payload exceeds a 128 KiB delivery budget",
    },
    "empty": {"account": "acct_empty", "about": "the account has no unpaid invoices"},
    "small": {"count": 240, "about": "240 invoices in 3 pages, small enough for a host to keep inline"},
}


def _package_root() -> str:
    return str(Path(__file__).resolve().parents[1])


def demo_mapping(
    scenario: str = "healthy",
    *,
    command: list[str] | None = None,
    protocol_version: str = "2025-11-25",
    fail_mode: str = "tool-error",
) -> McpMapping:
    """The mapping that fences the synthetic upstream. ``command`` starts
    ResultFence (default: this interpreter, with the package on its path)."""
    spec = SCENARIOS[scenario]
    base = command if command is not None else [sys.executable, "-m", "resultfence"]
    upstream_args = [*base[1:], "mcp", "demo-upstream"]
    if spec.get("count") is not None:
        upstream_args += ["--count", str(spec["count"])]
    if spec.get("fail_page"):
        upstream_args += ["--fail-page", str(spec["fail_page"]), "--fail-mode", fail_mode]
    env = {"PYTHONPATH": _package_root()} if command is None else {}
    return McpMapping(
        server_name="resultfence-billing",
        upstream=UpstreamServer(
            name="synthetic-billing",
            protocol_version=protocol_version,
            command=base[0],
            args=tuple(upstream_args),
            env=env,
        ),
        tools=(
            ToolMapping(
                name="unpaid_invoices",
                description=(
                    "All unpaid invoices for one billing account, released only when every page was "
                    "collected and verified. Otherwise returns a BLOCK envelope (isError) that says why; "
                    "a BLOCK is not an empty result."
                ),
                upstream_tool="list_invoices",
                contract=BILLING_CONTRACT,
                arguments=(
                    ArgumentSpec(
                        "account",
                        "string",
                        pattern=r"acct_[a-z0-9_]{1,32}",
                        max_length=40,
                        description="Billing account ID, for example acct_demo",
                    ),
                ),
                fixed_arguments={"status": "unpaid", "sort": "id_asc"},
                read_only=True,
                retryable=True,
                limits=Limits(max_output_bytes=spec.get("max_output_bytes", Limits().max_output_bytes)),
            ),
        ),
    )


@dataclass
class McpDemoReport:
    scenario: str
    about: str
    account: str
    host_protocol: str
    upstream_protocol: str
    tools_seen: list[str]
    naive: dict[str, Any]
    is_error: bool
    result_text: str
    outcome: Allowed | Blocked
    evidence: dict[str, Any] | None
    fenced_answer: dict[str, int] | None
    ground_truth: dict[str, int]


def _child_env() -> dict[str, str]:
    return {"PYTHONPATH": _package_root()}


def _outcome_from_host_view(text: str, is_error: bool, evidence: dict[str, Any] | None) -> Allowed | Blocked:
    """Rebuild the outcome from what the host received, for display."""
    doc = json.loads(text)
    if is_error:
        return Blocked(
            collection=CollectionState(doc["collection"]),
            consistency=ConsistencyState(doc["consistency"]),
            delivery=DeliveryState(doc["delivery"]),
            reasons=tuple(doc["reasons"]),
            explanation=doc["explanation"],
            recovery_hints=tuple(doc["recovery_hints"]),
            counts=doc.get("counts"),
            evidence_id=doc.get("evidence_id"),
        )
    return Allowed(
        payload=text.encode("utf-8"),
        collection=CollectionState(doc["collection"]),
        consistency=ConsistencyState(doc["consistency"]),
        delivery=DeliveryState((evidence or {}).get("delivery", "FITS_BUDGET")),
        count=doc["count"],
        evidence_id=doc["evidence_id"],
    )


async def _run(scenario: str, evidence_path: Path, mapping_path: Path, protocol_version: str) -> McpDemoReport:
    spec = SCENARIOS[scenario]
    account = spec.get("account", DEMO_ACCOUNT)
    mapping = demo_mapping(scenario, protocol_version=protocol_version)
    mapping_path.write_text(json.dumps(mapping.to_json(), indent=1), encoding="utf-8")
    up = mapping.upstream

    # 1) An ordinary host calls the upstream tool directly, once.
    direct = StdioServerParameters(command=up.command, args=list(up.args), env=_child_env())
    async with Client(direct, mode="legacy", cache=None) as client:
        first = await client.session.call_tool(
            "list_invoices", {"account": account, "status": "unpaid", "sort": "id_asc", "limit": PAGE_SIZE}
        )
    body = first.structured_content or {}
    naive = {**aggregate(body.get("data", [])), "has_more_ignored": bool(body.get("has_more"))}

    # 2) The same host calls the fenced tool through `resultfence mcp serve`.
    serve = StdioServerParameters(
        command=sys.executable,
        args=["-m", "resultfence", "mcp", "serve", "--config", str(mapping_path), "--evidence", str(evidence_path)],
        env=_child_env(),
    )
    async with Client(serve, mode="auto", cache=None) as host:
        host_protocol = host.protocol_version
        listed = await host.session.list_tools()
        result = await host.session.call_tool("unpaid_invoices", {"account": account})
    text = "".join(c.text for c in result.content if isinstance(c, types.TextContent))

    lines = evidence_path.read_text(encoding="utf-8").splitlines() if evidence_path.exists() else []
    evidence = json.loads(lines[-1]) if lines else None
    outcome = _outcome_from_host_view(text, bool(result.is_error), evidence)
    fenced = aggregate(json.loads(text)["records"]) if not result.is_error else None
    truth = aggregate(make_invoices(spec.get("count", INVOICE_COUNT)) if account == DEMO_ACCOUNT else [])
    return McpDemoReport(
        scenario=scenario,
        about=spec["about"],
        account=account,
        host_protocol=host_protocol,
        upstream_protocol=protocol_version,
        tools_seen=[t.name for t in listed.tools],
        naive=naive,
        is_error=bool(result.is_error),
        result_text=text,
        outcome=outcome,
        evidence=evidence,
        fenced_answer=fenced,
        ground_truth=truth,
    )


def run_mcp_demo(
    scenario: str, *, evidence_path: str | None = None, protocol_version: str = "2025-11-25"
) -> McpDemoReport:
    with tempfile.TemporaryDirectory(prefix="resultfence-mcp-") as tmp:
        ev = Path(evidence_path) if evidence_path else Path(tmp) / "evidence.jsonl"
        return anyio.run(_run, scenario, ev, Path(tmp) / "mapping.json", protocol_version)


def render_text(r: McpDemoReport, *, evidence_location: str) -> str:
    hidden = [n for n in ("list_invoices", "void_invoice") if n not in r.tools_seen]
    lines = [
        f"ResultFence MCP demo · scenario: {r.scenario} ({r.about})",
        "Path: host (MCP Python SDK client) -> resultfence mcp serve -> synthetic billing MCP server, both over stdio",
        f"Protocol: host <-> fence {r.host_protocol}; fence <-> upstream pinned to {r.upstream_protocol}. "
        "Offline; no network, model or customer data.",
        "",
        "1) Host calls the upstream tool list_invoices directly, once",
        f"   received     {r.naive['invoices']:,} invoices"
        + ("; has_more=true was not followed" if r.naive["has_more_ignored"] else ""),
        f"   answer       {_money(r.naive['unpaid_cents'])} unpaid across {r.naive['invoices']:,} invoices"
        + ("   <- silently partial" if r.naive != {**r.ground_truth, "has_more_ignored": False} else ""),
        "",
        "2) Host calls the fenced tool unpaid_invoices",
        f"   tools seen   {', '.join(r.tools_seen)}" + (f" ({' and '.join(hidden)} not exposed)" if hidden else ""),
        f"   tool result  isError={'true' if r.is_error else 'false'} · {len(r.result_text.encode('utf-8')):,} bytes of text"
        + (" · resultfence.block.v1 envelope" if r.is_error else " · resultfence.payload.v1"),
        *outcome_lines(r.outcome, r.evidence, evidence_location),
    ]
    if r.fenced_answer is None:
        lines.append("   answer       withheld: no invoice rows reached the host")
    else:
        lines.append(
            f"   answer       {_money(r.fenced_answer['unpaid_cents'])} unpaid across {r.fenced_answer['invoices']:,} invoices"
        )
    lines += [
        "",
        f"Ground truth: {_money(r.ground_truth['unpaid_cents'])} unpaid across {r.ground_truth['invoices']:,} invoices.",
    ]
    if r.fenced_answer is not None:
        lines.append(f"The fenced answer {'matches' if r.fenced_answer == r.ground_truth else 'DOES NOT match'} ground truth.")
    return "\n".join(lines)


def report_json(r: McpDemoReport) -> dict[str, Any]:
    return {
        "scenario": r.scenario,
        "host_protocol": r.host_protocol,
        "upstream_protocol": r.upstream_protocol,
        "tools_seen": r.tools_seen,
        "naive": r.naive,
        "tool_result": {"is_error": r.is_error, "text_bytes": len(r.result_text.encode("utf-8"))},
        "fenced": json.loads(r.result_text) if r.is_error else {
            "decision": "ALLOW",
            "collection": r.outcome.collection.value,
            "count": r.outcome.count if isinstance(r.outcome, Allowed) else None,
            "evidence_id": r.outcome.evidence_id,
        },
        "fenced_answer": r.fenced_answer,
        "ground_truth": r.ground_truth,
        "evidence": r.evidence,
    }
