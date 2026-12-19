"""Fence mapped MCP tools: collect every page from one upstream read-only
tool, decide, and hand the host either the checked payload or a small BLOCK
envelope.

    host --stdio--> resultfence mcp serve --stdio--> upstream MCP server

Requires the optional MCP SDK (``pip install 'resultfence[mcp]'``). The
upstream connection is pinned to one protocol revision. Only tools in the
operator's mapping are exposed; any other tool name is rejected and never
forwarded. A tool result's structured content is the page body; its text
content is never parsed. Tool errors (``isError``), protocol errors, input
requests and invalid structured output each map to a recorded category, and
only timeouts on a tool declared read-only and retryable are retried.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import anyio
import anyio.from_thread
import anyio.to_thread
import mcp_types as types
from mcp import Client, StdioServerParameters
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp_types import (
    CONNECTION_CLOSED,
    HEADER_MISMATCH,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    REQUEST_TIMEOUT,
)
from pydantic import ValidationError

from . import __version__
from .collector import FetchError, FetchRequest, Source
from .config import ConfigurationError
from .evidence import EvidenceSink
from .fence import Allowed, Blocked, ResultFence
from .mcp_config import ArgumentError, McpMapping, ToolMapping, UpstreamServer
from .model import DeliveryMode, InvalidBody

MAX_TOOL_LIST_PAGES = 20

_ERROR_CATEGORIES = {
    PARSE_ERROR: "mcp_parse_error",
    INVALID_REQUEST: "mcp_invalid_request",
    METHOD_NOT_FOUND: "mcp_method_not_found",
    INVALID_PARAMS: "mcp_invalid_params",
    INTERNAL_ERROR: "mcp_internal_error",
    HEADER_MISMATCH: "mcp_header_mismatch",
    CONNECTION_CLOSED: "mcp_connection_closed",
}


def mcp_error_category(code: int) -> str:
    return _ERROR_CATEGORIES.get(code, "mcp_error")


def _client_mode(protocol_version: str) -> str:
    # 2025-11-25 is the newest revision the initialize handshake offers; the
    # 2026-07-28 revision is adopted directly. Either way the result is checked.
    return "legacy" if protocol_version == "2025-11-25" else protocol_version


def check_negotiated(pinned: str, negotiated: str | None) -> None:
    if negotiated != pinned:
        raise ConfigurationError(f"upstream negotiated protocol {negotiated!r}; the mapping pins {pinned!r}")


def verify_upstream_tool(tool: types.Tool | None, mapping: ToolMapping) -> str | None:
    """Why the upstream's current definition of the mapped tool cannot be
    fenced, or None. Annotations are untrusted hints: one that contradicts
    the operator's read-only declaration is refused, and none can make an
    unmapped tool callable."""
    if tool is None:
        return f"upstream does not list tool {mapping.upstream_tool!r}"
    out = tool.output_schema
    if not isinstance(out, dict):
        return f"upstream tool {tool.name!r} declares no output schema, so its structured output cannot be validated"
    out_props = out.get("properties")
    if not isinstance(out_props, dict):
        return f"upstream tool {tool.name!r} output schema declares no properties"
    missing = sorted(mapping.result_fields - set(out_props))
    if missing:
        return f"upstream tool {tool.name!r} output schema lacks result fields {missing}"
    ann = tool.annotations
    if ann is not None and (ann.read_only_hint is False or ann.destructive_hint is True):
        return f"upstream tool {tool.name!r} is annotated as not read-only"
    in_props = (tool.input_schema or {}).get("properties") if isinstance(tool.input_schema, dict) else None
    if not isinstance(in_props, dict):
        return f"upstream tool {tool.name!r} input schema declares no properties"
    missing = sorted(mapping.request_fields - set(in_props))
    if missing:
        return f"upstream tool {tool.name!r} input schema lacks arguments {missing}"
    return None


class McpUpstream:
    """One connection to the upstream MCP server, shared by the fenced tools.

    ``transport`` replaces the stdio child process (tests pass an in-memory
    transport); the protocol pin and every check still apply."""

    def __init__(
        self,
        config: UpstreamServer,
        *,
        transport: Any = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self._environ = environ if environ is not None else os.environ
        self._client: Client | None = None
        self._stack: AsyncExitStack | None = None

    def stdio_parameters(self) -> StdioServerParameters:
        c = self.config
        return StdioServerParameters(
            command=c.command, args=list(c.args), env=c.child_environment(self._environ), cwd=c.cwd
        )

    async def __aenter__(self) -> McpUpstream:
        target = self._transport if self._transport is not None else self.stdio_parameters()
        # The client's read timeout bounds the handshake. Every tools/call
        # passes its own, shorter timeout. (A cancel scope around entering the
        # client would wrap task groups that outlive it.)
        client = Client(
            target,
            mode=_client_mode(self.config.protocol_version),
            cache=None,
            read_timeout_seconds=self.config.connect_timeout_seconds,
        )
        stack = AsyncExitStack()
        try:
            await stack.enter_async_context(client)
            check_negotiated(self.config.protocol_version, client.protocol_version)
        except BaseException:
            await stack.aclose()
            raise
        self._client, self._stack = client, stack
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._client = self._stack = None

    @property
    def client(self) -> Client:
        if self._client is None:
            raise RuntimeError("upstream is not connected")
        return self._client

    async def list_tools(self) -> dict[str, types.Tool]:
        """The upstream's full tool listing, read page by page within a bound."""
        tools: dict[str, types.Tool] = {}
        cursor: str | None = None
        for _ in range(MAX_TOOL_LIST_PAGES):
            page = await self.client.session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
            for tool in page.tools:
                tools.setdefault(tool.name, tool)
            cursor = page.next_cursor
            if cursor is None:
                return tools
        raise FetchError("tool listing did not end within its bound", category="tool_list_unbounded")

    async def call_page(self, tool: str, arguments: dict[str, Any], timeout: float) -> Any:
        """One ``tools/call``. Returns the structured content (the page body)
        or an ``InvalidBody`` finding; raises a categorized error otherwise.
        Exception messages from the SDK are never kept."""
        try:
            result = await self.client.session.call_tool(
                tool, arguments, read_timeout_seconds=timeout, allow_input_required=True
            )
        except MCPError as exc:
            if exc.code == REQUEST_TIMEOUT:
                raise TimeoutError("upstream call timed out") from None
            raise FetchError("upstream protocol error", category=mcp_error_category(exc.code)) from None
        except ValidationError:
            return InvalidBody("result_invalid")
        except RuntimeError as exc:  # the pinned SDK's output-schema validation
            text = str(exc)
            if text.startswith("Invalid structured content"):
                return InvalidBody("output_schema_mismatch")
            if "did not return structured content" in text:
                return InvalidBody("structured_content_missing")
            if text.startswith("Invalid schema for tool"):
                return InvalidBody("output_schema_unusable")
            raise FetchError("upstream client error", category="client_error") from None
        except (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream):
            raise FetchError("upstream connection closed", category="mcp_connection_closed") from None
        except TimeoutError:
            raise
        except Exception:
            raise FetchError("upstream client error", category="client_error") from None
        if isinstance(result, types.InputRequiredResult):
            raise FetchError("upstream asked for input", category="input_required")
        if not isinstance(result, types.CallToolResult):
            raise FetchError("unexpected result type", category="unexpected_result")
        if result.is_error:
            raise FetchError("upstream tool reported an error", category="tool_error")
        if not isinstance(result.structured_content, dict):
            return InvalidBody("structured_content_missing")
        return result.structured_content


class _LockedSink:
    """Serializes writes: fenced calls run in worker threads, and the JSONL
    sink supports one writer."""

    def __init__(self, inner: EvidenceSink) -> None:
        self.inner = inner
        self._lock = threading.Lock()

    def write(self, record: Mapping[str, Any]) -> None:
        with self._lock:
            self.inner.write(record)


class FencedTool:
    def __init__(self, mapping: ToolMapping, upstream: McpUpstream, sink: EvidenceSink, **fence_options: Any) -> None:
        self.mapping = mapping
        self.upstream = upstream
        source = Source(
            f"mcp:{upstream.config.name}/{mapping.upstream_tool}",
            self._fetch,
            read_only=mapping.read_only,
            retryable=mapping.retryable,
        )
        self.fence = ResultFence(
            source,
            mapping.contract,
            sink=sink,
            policy=mapping.policy,
            limits=mapping.limits,
            delivery_mode=mapping.delivery_mode,
            **fence_options,
        )

    def _fetch(self, request: FetchRequest) -> Any:
        # Runs in the worker thread that ResultFence.fetch occupies; the MCP
        # call itself runs on the event loop that owns the upstream session.
        return anyio.from_thread.run(self._fetch_async, request)

    async def _fetch_async(self, request: FetchRequest) -> Any:
        timeout = max(0.001, min(request.timeout, self.mapping.call_timeout_seconds))
        with anyio.fail_after(timeout):
            if request.page == 1:
                # Re-check the definition before each run: a tool that has
                # changed since startup is not called at all.
                problem = verify_upstream_tool((await self.upstream.list_tools()).get(self.mapping.upstream_tool), self.mapping)
                if problem is not None:
                    raise FetchError("upstream tool definition rejected", category="upstream_tool_rejected")
            return await self.upstream.call_page(self.mapping.upstream_tool, dict(request.params), timeout)

    async def call(self, arguments: Any) -> Allowed | Blocked:
        """Raises ``ArgumentError`` before anything is sent if the host's
        arguments do not fit the declared inputs."""
        scope = self.mapping.scope_for(arguments)
        return await anyio.to_thread.run_sync(self.fence.fetch, scope)


class McpGate:
    """Connects to the upstream, verifies every mapped tool, and fences calls.

    Startup fails closed: a protocol mismatch, a missing tool, or a definition
    that cannot be fenced raises ``ConfigurationError`` and nothing is served."""

    def __init__(
        self,
        mapping: McpMapping,
        *,
        sink: EvidenceSink,
        transport: Any = None,
        environ: Mapping[str, str] | None = None,
        **fence_options: Any,
    ) -> None:
        self.mapping = mapping
        self.sink = _LockedSink(sink)
        self.upstream = McpUpstream(mapping.upstream, transport=transport, environ=environ)
        self._fence_options = fence_options
        self.tools: dict[str, FencedTool] = {}

    async def __aenter__(self) -> McpGate:
        await self.upstream.__aenter__()
        try:
            with anyio.fail_after(self.mapping.upstream.connect_timeout_seconds):
                listed = await self.upstream.list_tools()
            problems = [p for t in self.mapping.tools if (p := verify_upstream_tool(listed.get(t.upstream_tool), t))]
            if problems:
                raise ConfigurationError("; ".join(problems))
            self.tools = {
                t.name: FencedTool(t, self.upstream, self.sink, **self._fence_options) for t in self.mapping.tools
            }
        except BaseException:
            await self.upstream.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.upstream.__aexit__(*exc)

    async def call(self, name: str, arguments: Any) -> Allowed | Blocked:
        tool = self.tools.get(name)
        if tool is None:
            raise KeyError(name)
        return await tool.call(arguments)


def tool_result(outcome: Allowed | Blocked) -> types.CallToolResult:
    """ALLOW: the exact checked payload as the only content (the records, or
    for a count-only tool the count). BLOCK: the small envelope, flagged
    ``isError`` so a host cannot read it as an empty result."""
    if isinstance(outcome, Allowed):
        text = outcome.payload.decode("utf-8")
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=False)
    return types.CallToolResult(content=[types.TextContent(type="text", text=outcome.to_json())], is_error=True)


def _rejected_arguments(tool: str, problem: str) -> types.CallToolResult:
    text = json.dumps(
        {"format": "resultfence.arguments-rejected.v1", "tool": tool, "problem": problem, "fetched": False},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


_INSTRUCTIONS = (
    "Each tool returns a complete, verified result set or a BLOCK envelope with isError set. "
    "A BLOCK means no records were released; do not treat it as an empty result."
)
_COUNT_INSTRUCTIONS = (
    "Each tool returns a verified result or a BLOCK envelope with isError set. Full-record tools return "
    "the complete, verified result set. Count-only tools return its verified count and no records; "
    "a count of 0 is a verified empty result. A BLOCK means nothing was released; do not treat it as "
    "an empty result or as a count of 0."
)


def server_instructions(mapping: McpMapping) -> str:
    counts = any(t.delivery_mode is DeliveryMode.COUNT for t in mapping.tools)
    return _COUNT_INSTRUCTIONS if counts else _INSTRUCTIONS


def build_server(gate: McpGate) -> Server[Any]:
    """The host-facing server. It exposes exactly the mapped tools."""

    @asynccontextmanager
    async def lifespan(_: Server[Any]) -> AsyncIterator[McpGate]:
        async with gate:
            yield gate

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=t.name,
                    description=t.description,
                    input_schema=t.input_schema(),
                    annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True),
                )
                for t in gate.mapping.tools
            ]
        )

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in gate.tools:
            raise MCPError(code=INVALID_PARAMS, message="Unknown tool: this server exposes only its fenced tools")
        try:
            outcome = await gate.call(params.name, params.arguments)
        except ArgumentError as exc:
            return _rejected_arguments(params.name, str(exc))
        return tool_result(outcome)

    return Server(
        gate.mapping.server_name,
        version=__version__,
        instructions=server_instructions(gate.mapping),
        lifespan=lifespan,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


async def serve_stdio(mapping: McpMapping, *, sink: EvidenceSink) -> None:
    server = build_server(McpGate(mapping, sink=sink))
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())
