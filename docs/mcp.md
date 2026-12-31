# MCP integration

How `resultfence mcp serve` fences tools on an upstream MCP server, what happened under Claude Code, how to write a mapping, and count-only delivery. Back to the [README](../README.md).

`resultfence mcp serve` is an MCP server that a host starts over stdio. It connects, also over stdio, to one upstream MCP server. It exposes a fenced version of each upstream tool the operator maps, and nothing else.

```text
host --stdio--> resultfence mcp serve --stdio--> upstream MCP server
```

Each call to a fenced tool collects every page from the upstream tool under its contract, then decides. The host receives one of two results:
- **ALLOW:** one text block holding exactly the checked payload: the records (`resultfence.payload.v1`), or for a [count-only](#count-only-delivery) tool the verified count (`resultfence.count.v1`).
- **BLOCK:** one text block holding the small `resultfence.block.v1` envelope, with `isError: true` so a host cannot read it as an empty result. The envelope carries no records, cursors or upstream text.

**Pinned protocol and SDK.** The integration is built and tested against MCP Python SDK 2.3.0, installed through the `resultfence[mcp]` extra. The upstream connection is pinned to one protocol revision: `2025-11-25` (through the initialize handshake) or `2026-07-28` (per-request). Startup fails if the upstream negotiates anything else. On 2026-12-06, 2026-07-28 was the newest revision SDK 2.3.0 supports. Towards the host, the server accepts whichever revision the host negotiates; the SDK serves both eras.

The demo runs both hops over real stdio child processes. The host is the MCP Python SDK client. Genuine output:

```text
$ resultfence mcp demo --scenario page-failure
ResultFence MCP demo · scenario: page-failure (the upstream tool returns isError on page 12, after 11 good pages)
Path: host (MCP Python SDK client) -> resultfence mcp serve -> synthetic billing MCP server, both over stdio
Protocol: host <-> fence 2026-07-28; fence <-> upstream pinned to 2025-11-25. Offline; no network, model or customer data.

1) Host calls the upstream tool list_invoices directly, once
   received     100 invoices; has_more=true was not followed
   answer       $120,909.50 unpaid across 100 invoices   <- silently partial

2) Host calls the fenced tool unpaid_invoices
   tools seen   unpaid_invoices (list_invoices and void_invoice not exposed)
   tool result  isError=true · 521 bytes of text · resultfence.block.v1 envelope
   decision     BLOCK
   collection   PARTIAL           1,100 observed · 1,100 distinct · 2,400 expected
   consistency  SNAPSHOT_VERIFIED
   delivery     NOT_CHECKED       (no payload built)
   pages        11 read of 12 attempted · 12 fetch attempts
   reasons      PAGE_FETCH_FAILED
   explanation  Page 12 could not be fetched after 1 attempt; 1,100 of 2,400 expected records were observed.
   recovery     - Retry the whole query later; a new run collects again from the first page.
                - An operator can review evidence ev_3b663fa1bcc22a6f.
   evidence     ev_3b663fa1bcc22a6f (in a temporary file; pass --evidence PATH to keep it)
   answer       withheld: no invoice rows reached the host

Ground truth: $3,023,728.00 unpaid across 2,400 invoices.
```

Scenarios: `healthy` and `empty` exit 0, `page-failure` and `over-budget` exit 3, and `small` (240 invoices) exits 0. `--protocol 2026-07-28` pins the newer revision for the upstream hop.

## Named host: Claude Code

The same server ran under Claude Code 2.1.322 in headless mode, using the `claude-haiku-5-5` model. The config loaded only this server, and `--output-format stream-json` showed exactly what Claude Code gave the model:

```json
{"mcpServers": {"resultfence-billing": {"type": "stdio", "command": "resultfence",
  "args": ["mcp", "serve", "--demo", "page-failure", "--evidence", "/absolute/path/evidence.jsonl"]}}}
```

```bash
claude -p "Call the unpaid_invoices tool once for account acct_demo ..." \
  --mcp-config mcp.json --strict-mcp-config \
  --allowedTools mcp__resultfence-billing__unpaid_invoices --output-format stream-json --verbose
```

These four runs were smoke tests. They started the server with the development checkout's Python interpreter in place of the installed `resultfence` command, and they did not use `--bare` or restrict Claude Code's built-in tools. The installed wheel was tested separately over MCP stdio, with the MCP SDK client as the host (see [Verification](validation.md#verification)), and later under Claude Code (below). In all four runs, Claude Code connected to the server and listed only `mcp__resultfence-billing__unpaid_invoices`. The four runs together cost $0.017.

| Server | What Claude Code gave the model | The model's answer |
|---|---|---|
| `--demo page-failure` | The 521-character BLOCK envelope, as an error result | Reported the BLOCK: page 12 failed and 1,100 of 2,400 records were seen. Stated no total. |
| `--demo healthy` (1 MiB budget) | ResultFence allowed 309,940 bytes. Claude Code saved the 307,840-character result to a file and gave the model a 1,470-character pointer instead. | Said the result was too large to load and stated no total. |
| `--demo healthy --max-output-bytes 50000` | The 564-character BLOCK envelope, `DELIVERY_BUDGET_EXCEEDED` | Said all 2,400 records were collected and verified but too large to deliver, and that this is not an empty result. |
| `--demo small --max-output-bytes 50000` | The whole payload, inline: 30,938 characters, which are the 31,148 checked bytes | Reported ALLOW, count 240 and the evidence ID. |

The second row is the host boundary in practice. The gate delivered intact, verified bytes, but the host did not put them in the prompt. Claude Code's MCP documentation explains why:
- It moves a successful result to a file when the result is over 50,000 characters or over `MAX_MCP_OUTPUT_TOKENS` (default 25,000 tokens).
- It shortens error text longer than about 11,000 characters to its first and last 5,000 characters.

**Installed-wheel smoke test, 2026-12-12: passed.**
- **Setup:**
  - One headless session, under Claude Code 2.1.322 with `claude-haiku-5-5`.
  - Claude Code started `resultfence mcp serve --demo page-failure` from the `0.1.0.dev0` wheel. The wheel was built at `5faa0d3` and installed with its `[mcp]` extra into a fresh venv outside the checkout.
  - The session used `--bare` and `--tools ""`, and allowed only the fenced tool. The model's tool list was exactly `mcp__resultfence-billing__unpaid_invoices`, so `--tools ""` also removes ToolSearch.
- **What happened:**
  - The model called the tool once and did not retry.
  - Claude Code passed it the whole 521-character BLOCK envelope as an error result. The envelope reported `PAGE_FETCH_FAILED` after page 12 failed, with 1,100 of 2,400 expected records observed, and contained no invoice rows.
  - The model answered UNKNOWN, explained the failure, and called 1,100 "a partial tally, not the account's total".
- **Cost:** Claude Code estimated it at $0.00044.
- **What it shows:** the installed package works under a named host. It is one session, not a measure of whether ResultFence makes model answers more reliable. The 30-trial live benchmark ran later, on 2026-12-31 (see [Live benchmark](benchmark.md#live-results-2026-12-31-claude-sonnet-55)).

**Set `max_output_bytes` to what your host keeps inline.** `mcp serve --max-output-bytes N` can only lower each tool's budget. A 50,000-byte budget keeps a payload under Claude Code's character rule, because UTF-8 never uses fewer bytes than characters. The token rule can still move a payload to a file, and ResultFence does not observe whether that happened. A BLOCK envelope is about 500 bytes, well under the error-text limit.

## Mapping a tool

The operator writes the mapping. `resultfence mcp demo-config` prints the demo's mapping as a starting point.
- **`upstream`:**
  - `name`, `protocol_version`, `command` and `args` say how to start the upstream server.
  - `env` holds static, non-secret variables.
  - `env_from` names variables to copy from the server's environment at startup, such as a token.
  - The upstream process receives only these variables plus the SDK's safe default environment (for example `PATH` and `HOME`).
- **`tools[]`:**
  - `name` and `description`: the description shown to the host is the operator's text, never the upstream's.
  - `upstream_tool`.
  - `read_only`: must be `true`.
  - `retryable` and `call_timeout_seconds`.
  - `arguments`: typed `string`, `integer` or `boolean`, with optional `enum`, `pattern`, `max_length`, `minimum` and `maximum`.
  - `fixed_arguments`.
  - `contract`: `cursor` or `offset`, because MCP results carry no headers.
  - `policy` and `limits`.
  - `delivery_mode`: `records` (the default) or `count`. See [Count-only delivery](#count-only-delivery).

What the gate checks:
- **At startup** (startup fails if any check fails):
  - The negotiated protocol equals the pin.
  - Each mapped upstream tool is listed and declares an output schema. The schema's properties include every field the contract reads.
  - Its input schema's properties include every argument ResultFence sends: fixed, host-supplied and continuation.
  - It is not annotated `readOnlyHint: false` or `destructiveHint: true`. Annotations are untrusted hints: one that contradicts the operator's declaration is refused, and none can make an unmapped tool callable.
- **Before each run:** the tool list is fetched and checked again. A tool redefined since startup is not called (`upstream_tool_rejected`).
- **Host arguments:**
  - They are checked against their declared types.
  - A host cannot supply continuation or override a fixed argument.
  - A rejected call returns `resultfence.arguments-rejected.v1` with `isError` before anything is fetched, and the message does not repeat the rejected values.
  - Any tool name the mapping does not expose gets JSON-RPC error `-32602` and is never forwarded.
- **Each page:**
  - The arguments are the approved scope plus continuation.
  - The page body is the result's `structuredContent`, which the SDK validates against the tool's output schema.
  - Text content is never parsed.

| Upstream response | Recorded as | Retried |
|---|---|---|
| A result with `isError: true` | `PAGE_FETCH_FAILED` · `tool_error` | No |
| A JSON-RPC error | `PAGE_FETCH_FAILED` · `mcp_internal_error`, `mcp_invalid_params`, … | No |
| Connection closed (for example, the upstream crashed) | `PAGE_FETCH_FAILED` · `mcp_connection_closed` | No |
| An input request (2026-07-28) | `PAGE_FETCH_FAILED` · `input_required` | No |
| No reply within `call_timeout_seconds` | `PAGE_FETCH_FAILED` · `timeout` | Only if the mapping declares the tool `retryable`, within the run's bounds |
| Structured content that breaks the output schema | `PAGE_BODY_INVALID` · `output_schema_mismatch` | No |
| No structured content | `PAGE_BODY_INVALID` · `structured_content_missing` | No |

From Python, inside an async application:

```python
from resultfence import JsonlEvidenceSink
from resultfence.mcp_config import load_mapping
from resultfence.mcp_gate import McpGate

async with McpGate(load_mapping("billing.mcp.json"), sink=JsonlEvidenceSink("evidence.jsonl")) as gate:
    result = await gate.call("unpaid_invoices", {"account": "acct_demo"})   # Allowed or Blocked
```

## Count-only delivery

To answer "how many tickets are open?", the model needs the verified count, not the tickets. A tool mapped with `"delivery_mode": "count"` returns only that count. This is the complete text a host received in the offline tests (`tests/test_mcp_count.py`), from a synthetic upstream with 30 open tickets whose text carries an injected instruction:

```json
{"format":"resultfence.count.v1","decision":"ALLOW","collection":"COUNT_MATCHED","consistency":"NOT_PROVIDED","evidence_id":"ev_8ffcaaa9d7b489bc","count":30}
```

- **Opt-in, per tool, set by the operator.** The default, `records`, is unchanged. The mode is not a tool argument: the input schema does not list it, and a call that passes `delivery_mode`, or any other undeclared argument, is rejected before anything is fetched.
- **Nothing from the upstream.** The response holds no records, record text, keys, cursors or upstream text. The gate generates every value in it.
- **It counts the approved query.** Count-only counts every record the query returns; it does not filter. Put the filter in the approved query, for example `"fixed_arguments": {"state": "open"}`. A host cannot override a fixed argument.
- **Same checks, same policy.** The pagination, consistency and source-cap checks run first, under the same contract, policy and collection limits. A result that blocks in full-record mode blocks in count-only mode, for the same reasons. The page and record limits are unchanged, so a count never covers more records than a full-record run could collect.
- **The byte budget still applies**, to the serialized count response.
- **A count of 0 is not a BLOCK.** A verified empty result returns `"count": 0` with `isError: false`. A failed collection returns the BLOCK envelope, with `isError: true` and no `count` field.
- **Replay.** A count-only run writes a `resultfence.replay.v2` bundle, which records the delivery mode, the evidence ID and the digest of the response. Replay rebuilds the response from the recorded facts, measures it again and compares the digests. Full-record runs still write `resultfence.replay.v1`, unchanged.
- **Older builds refuse it.** 0.1.0rc1 rejects a mapping that sets `delivery_mode` as an unknown field, so it never serves records for a tool meant to be count-only. It also refuses `resultfence.replay.v2` bundles as unsupported (exit `5`).

From Python, pass `delivery_mode="count"` to `ResultFence`. `Allowed.records()` then raises `RecordsNotDelivered`.

Count-only narrows what reaches the model. It does not make the count truer than the source: the [limits and blind spots](validation.md#limits-and-blind-spots) still apply.
