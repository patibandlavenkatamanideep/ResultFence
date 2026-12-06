"""The MCP gate in-process: real JSON-RPC over in-memory streams between a
host, the fenced server and the synthetic upstream."""

import dataclasses
import json

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402
import mcp_types as types  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client._memory import InMemoryTransport  # noqa: E402  # test-only; the SDK is pinned
from mcp.shared.exceptions import MCPError  # noqa: E402

from resultfence import Allowed, Blocked, ConfigurationError, InMemoryEvidenceSink, Limits  # noqa: E402
from resultfence.mcp_config import UpstreamServer  # noqa: E402
from resultfence.mcp_demo import LIST_INVOICES, VOID_INVOICE, billing_server, demo_mapping  # noqa: E402
from resultfence.mcp_gate import McpGate, McpUpstream, build_server, check_negotiated  # noqa: E402

ACCOUNT = {"account": "acct_demo"}
PINS = ["2025-11-25", "2026-07-28"]


def mapping_with(protocol="2025-11-25", **tool_changes):
    m = demo_mapping("healthy", protocol_version=protocol)
    tool = dataclasses.replace(m.tools[0], **tool_changes)
    return dataclasses.replace(m, tools=(tool,))


def run_gate(server, arguments=ACCOUNT, *, mapping=None, sink=None, calls_per_gate=1):
    sink = sink if sink is not None else InMemoryEvidenceSink()

    async def go():
        gate = McpGate(mapping or mapping_with(), sink=sink, transport=InMemoryTransport(server))
        async with gate:
            return [await gate.call("unpaid_invoices", arguments) for _ in range(calls_per_gate)]

    outcomes = anyio.run(go)
    return (outcomes[0] if calls_per_gate == 1 else outcomes), sink


def list_calls(calls):
    return [args for name, args in calls if name == "list_invoices"]


def page(sink, n, record=0):
    return sink.records[record]["pages"]["detail"][n - 1]


# --- healthy runs and scope binding ----------------------------------------------------


@pytest.mark.parametrize("pin", PINS)
def test_healthy_run_allows_every_page(pin):
    calls = []
    o, sink = run_gate(billing_server(calls=calls), mapping=mapping_with(pin))
    assert isinstance(o, Allowed) and o.collection.value == "COUNT_MATCHED" and o.count == 2400
    assert sink.records[0]["source"] == "mcp:synthetic-billing/list_invoices"
    assert len(list_calls(calls)) == 24


def test_each_page_request_is_approved_scope_plus_continuation():
    calls = []
    run_gate(billing_server(calls=calls))
    sent = list_calls(calls)
    assert sent[0] == {"account": "acct_demo", "status": "unpaid", "sort": "id_asc", "limit": 100}
    assert all(set(a) == {"account", "status", "sort", "limit", "cursor"} for a in sent[1:])
    assert len({a["cursor"] for a in sent[1:]}) == 23


def test_empty_account_is_a_clean_empty_result():
    o, _ = run_gate(billing_server(), {"account": "acct_empty"})
    assert isinstance(o, Allowed) and o.count == 0 and o.collection.value == "COUNT_MATCHED"


# --- documented errors ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "mode, reason, error_class",
    [
        ("tool-error", "PAGE_FETCH_FAILED", "tool_error"),
        ("protocol-error", "PAGE_FETCH_FAILED", "mcp_internal_error"),
        ("schema", "PAGE_BODY_INVALID", "output_schema_mismatch"),
        ("unstructured", "PAGE_BODY_INVALID", "structured_content_missing"),
    ],
)
def test_upstream_faults_block_and_are_not_repeated(mode, reason, error_class):
    calls = []
    o, sink = run_gate(billing_server(fail_page=12, fail_mode=mode, calls=calls))
    assert isinstance(o, Blocked) and o.reasons == (reason,)
    assert (page(sink, 12)["error_class"], page(sink, 12)["attempts"]) == (error_class, 1)
    assert len(list_calls(calls)) == 12  # nothing after the fault, and the fault was not retried


def test_an_input_request_is_refused():
    o, sink = run_gate(billing_server(fail_page=3, fail_mode="input-required"), mapping=mapping_with("2026-07-28"))
    assert isinstance(o, Blocked) and o.reasons == ("PAGE_FETCH_FAILED",)
    assert (page(sink, 3)["error_class"], page(sink, 3)["attempts"]) == ("input_required", 1)


def test_a_timeout_on_a_read_only_retryable_tool_is_retried():
    server = billing_server(fail_page=3, fail_mode="slow", slow_seconds=1.0)
    o, sink = run_gate(server, mapping=mapping_with(call_timeout_seconds=0.3, limits=Limits(retry_delay_seconds=0)))
    assert isinstance(o, Allowed) and o.count == 2400
    assert page(sink, 3)["attempts"] == 2


def test_a_timeout_is_not_retried_when_the_tool_is_not_declared_retryable():
    server = billing_server(fail_page=3, fail_mode="slow", slow_seconds=1.0)
    o, sink = run_gate(server, mapping=mapping_with(call_timeout_seconds=0.3, retryable=False))
    assert isinstance(o, Blocked) and o.reasons == ("PAGE_FETCH_FAILED",)
    assert (page(sink, 3)["error_class"], page(sink, 3)["attempts"]) == ("timeout", 1)


def test_an_evidence_write_failure_withholds_the_result():
    class Broken:
        def write(self, record):
            raise OSError("disk full")

    o, _ = run_gate(billing_server(), sink=Broken())
    assert isinstance(o, Blocked) and o.reasons == ("EVIDENCE_WRITE_FAILED",) and o.evidence_id is None


def test_concurrent_calls_share_one_upstream_session():
    sink = InMemoryEvidenceSink()

    async def go():
        async with McpGate(mapping_with(), sink=sink, transport=InMemoryTransport(billing_server())) as gate:
            results = []

            async def one():
                results.append(await gate.call("unpaid_invoices", ACCOUNT))

            async with anyio.create_task_group() as tg:
                for _ in range(3):
                    tg.start_soon(one)
            return results

    results = anyio.run(go)
    assert all(isinstance(o, Allowed) and o.count == 2400 for o in results)
    assert len({r["evidence_id"] for r in sink.records}) == 3


# --- the upstream tool must stay fenceable -----------------------------------------------------


def _tool(**update):
    return LIST_INVOICES.model_copy(update=update)


@pytest.mark.parametrize(
    "listing, match",
    [
        ([VOID_INVOICE], "does not list tool 'list_invoices'"),
        ([_tool(output_schema=None)], "no output schema"),
        ([_tool(output_schema={"type": "object", "properties": {"data": {}}})], "lacks result fields"),
        ([_tool(annotations=types.ToolAnnotations(read_only_hint=False))], "not read-only"),
        ([_tool(annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=True))], "not read-only"),
        ([_tool(input_schema={"type": "object", "properties": {"account": {"type": "string"}}})], "lacks arguments"),
        ([_tool(input_schema={"type": "object"})], "declares no properties"),
    ],
)
def test_startup_refuses_a_tool_that_cannot_be_fenced(listing, match):
    calls = []
    with pytest.raises(ConfigurationError, match=match):
        run_gate(billing_server(tools=listing, calls=calls))
    assert calls == []


def test_a_tool_redefined_after_startup_is_not_called():
    listing = [LIST_INVOICES, VOID_INVOICE]
    calls = []
    sink = InMemoryEvidenceSink()

    async def go():
        async with McpGate(mapping_with(), sink=sink, transport=InMemoryTransport(billing_server(tools=listing, calls=calls))) as gate:
            first = await gate.call("unpaid_invoices", ACCOUNT)
            listing[0] = _tool(annotations=types.ToolAnnotations(read_only_hint=False, destructive_hint=True))
            second = await gate.call("unpaid_invoices", ACCOUNT)
            return first, second

    first, second = anyio.run(go)
    assert isinstance(first, Allowed) and isinstance(second, Blocked)
    assert page(sink, 1, record=1)["error_class"] == "upstream_tool_rejected"
    assert len(list_calls(calls)) == 24  # only the first run's pages


def test_protocol_pin_is_enforced():
    check_negotiated("2025-11-25", "2025-11-25")
    with pytest.raises(ConfigurationError, match="pins '2025-11-25'"):
        check_negotiated("2025-11-25", "2025-06-18")


def test_upstream_process_gets_only_named_credentials():
    up = UpstreamServer(name="u", protocol_version="2025-11-25", command="srv", args=("-x",), env_from=("RF_UP_TOKEN",))
    params = McpUpstream(up, environ={"RF_UP_TOKEN": "s3cret", "AWS_SECRET_ACCESS_KEY": "no"}).stdio_parameters()
    assert (params.command, params.args, params.env) == ("srv", ["-x"], {"RF_UP_TOKEN": "s3cret"})
    with pytest.raises(ConfigurationError):
        McpUpstream(up, environ={}).stdio_parameters()


# --- the host's view through the fenced server ------------------------------------------------


def host_session(server, sink, body, mapping=None):
    async def go():
        gate = McpGate(mapping or mapping_with(), sink=sink, transport=InMemoryTransport(server))
        async with Client(InMemoryTransport(build_server(gate)), mode="legacy", cache=None) as host:
            return await body(host)

    return anyio.run(go)


def text_of(result):
    return "".join(c.text for c in result.content if isinstance(c, types.TextContent))


def test_host_sees_only_fenced_tools_and_unknown_tools_are_never_forwarded():
    calls = []
    sink = InMemoryEvidenceSink()

    async def body(host):
        listed = await host.session.list_tools()
        errors = []
        for name in ("void_invoice", "list_invoices"):
            try:
                await host.session.call_tool(name, {"invoice_id": "inv_00001", "account": "acct_demo"})
            except MCPError as exc:
                errors.append(exc.code)
        return listed, errors

    listed, errors = host_session(billing_server(calls=calls), sink, body)
    assert [t.name for t in listed.tools] == ["unpaid_invoices"]
    tool = listed.tools[0]
    assert tool.annotations.read_only_hint is True and tool.input_schema["additionalProperties"] is False
    assert errors == [-32602, -32602]
    assert calls == [] and sink.records == []


def test_host_receives_exactly_the_checked_bytes():
    sink = InMemoryEvidenceSink()

    async def body(host):
        return await host.session.call_tool("unpaid_invoices", ACCOUNT)

    result = host_session(billing_server(), sink, body)
    text = text_of(result)
    assert result.is_error is False and result.structured_content is None
    assert len(text.encode("utf-8")) == sink.records[0]["bytes"]["payload"]
    doc = json.loads(text)
    assert doc["format"] == "resultfence.payload.v1" and doc["count"] == 2400 == len(doc["records"])


def test_host_receives_a_small_block_envelope_without_rows():
    sink = InMemoryEvidenceSink()

    async def body(host):
        return await host.session.call_tool("unpaid_invoices", ACCOUNT)

    result = host_session(billing_server(fail_page=12), sink, body)
    text = text_of(result)
    envelope = json.loads(text)
    assert result.is_error is True and len(text) < 1024
    assert envelope["format"] == "resultfence.block.v1" and envelope["reasons"] == ["PAGE_FETCH_FAILED"]
    assert envelope["evidence_id"] == sink.records[0]["evidence_id"]
    assert "inv_" not in text and "cur_" not in text and "billing backend" not in text


@pytest.mark.parametrize(
    "arguments, problem",
    [
        ({"account": "ACCT-SECRET-VALUE"}, "account must match the pattern"),
        ({"account": "acct_demo", "cursor": "cur_x"}, "unexpected arguments: cursor"),
        ({"account": "acct_demo", "status": "paid"}, "unexpected arguments: status"),
        ({}, "missing required arguments: account"),
    ],
)
def test_invalid_host_arguments_are_rejected_before_any_fetch(arguments, problem):
    calls = []
    sink = InMemoryEvidenceSink()

    async def body(host):
        return await host.session.call_tool("unpaid_invoices", arguments)

    result = host_session(billing_server(calls=calls), sink, body)
    doc = json.loads(text_of(result))
    assert result.is_error is True and doc["format"] == "resultfence.arguments-rejected.v1"
    assert problem in doc["problem"] and doc["fetched"] is False and "SECRET" not in doc["problem"]
    assert list_calls(calls) == [] and sink.records == []
