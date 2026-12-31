# ResultFence

ResultFence gates paginated, read-only tool results against a declared source contract and an explicit delivery policy. It releases a result set only when the evidence shows it is complete under that contract and fits the delivery budget. Otherwise it withholds every record and returns the reason.

A tool call can succeed and still return only part of what a decision needs. ResultFence makes that a deterministic, explained `ALLOW` or `BLOCK` at the boundary between the tool and your application. No LLM is part of the gate.

**Status:** `0.1.0rc2`, an experimental release candidate, not production-ready. The core gate is tested on synthetic data. The first external integration reads public GitHub REST list and search endpoints, live or from small recorded fixtures. The first MCP integration fences one mapped read-only tool on an upstream MCP server and was exercised through Claude Code as the host. The installed wheel passed a single Claude Code smoke session; that shows the integration works, not that answers become more reliable. An offline benchmark of ten frozen pagination cases measures what reaches the caller with and without the fence. Its 30-trial [live comparison](#live-benchmark-claude-sonnet-55-2026-12-31) ran once, with one model (Claude Sonnet 5.5); one run of ten cases illustrates the effect and does not measure it. Count-only delivery, new in 0.1.0rc2, has been tested offline only; no model or host application has used it. No independent user has tried the package yet. See [Validation status and supported environments](#validation-status-and-supported-environments), [Limits and blind spots](#limits-and-blind-spots) and [PROJECT.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/PROJECT.md) for the full spec.

## Quickstart

You need git and Python 3.10 or newer.

**Installing needs internet access, but the demos run offline.** pip downloads the build backend, and the optional MCP extra also downloads the MCP SDK. After that, every command below runs without network access, a model, an API key or customer data.

**1. Clone the repository and create a virtual environment.**

macOS or Linux:

```bash
git clone https://github.com/patibandlavenkatamanideep/ResultFence.git
cd ResultFence
python3 --version                  # must be 3.10 or newer
python3 -m venv .venv
source .venv/bin/activate          # the prompt now starts with (.venv)
python -m pip install -e .
```

If `python3` is older than 3.10, install a newer Python and call it by its versioned name, for example `python3.12 -m venv .venv`. You can get one from python.org or your package manager. macOS's built-in `/usr/bin/python3` is 3.9. With it, `pip install -e .` fails with a misleading message saying that `setup.py` was not found.

On Debian or Ubuntu, `python3 -m venv` can fail because `ensurepip` is not available. If it does, install the venv module with `sudo apt install python3-venv`, then run `python3 -m venv .venv` again. The error message may name a versioned package such as `python3.12-venv`; that package works too.

Windows, in PowerShell:

```powershell
git clone https://github.com/patibandlavenkatamanideep/ResultFence.git
cd ResultFence
py -3 --version                    # must be 3.10 or newer
py -3 -m venv .venv
.venv\Scripts\Activate.ps1         # in cmd.exe: .venv\Scripts\activate.bat
python -m pip install -e .
```

If PowerShell refuses to run `Activate.ps1` because running scripts is disabled, open cmd.exe and use `activate.bat` instead.

The environment stays active only in that terminal. In a new terminal, `cd` into `ResultFence` and activate it again before running `resultfence`.

**Or install the release candidate from PyPI instead of cloning.** In an empty directory:

```bash
python3 -m venv .venv                        # Windows: py -3 -m venv .venv
source .venv/bin/activate                    # Windows: .venv\Scripts\Activate.ps1
python -m pip install resultfence==0.1.0rc2
```

Name the version: once a final release exists, pip prefers it to a release candidate. The Python version and venv notes above apply here too. Steps 2 and 3 then work the same, except that step 3 installs the extra with `python -m pip install "resultfence[mcp]==0.1.0rc2"`.

**2. Run the demos.** The commands are the same on every OS:

```bash
resultfence demo --scenario healthy        # ALLOW, exit 0
resultfence demo --scenario page-failure   # BLOCK, exit 3: page 12 fails
resultfence demo --scenario over-budget    # BLOCK, exit 3: payload over budget
resultfence demo --scenario empty          # ALLOW, exit 0: a clean empty result
resultfence github --fixture markupsafe-tags        # ALLOW, exit 0: recorded GitHub tags, 4 pages
resultfence github --fixture microsoft-search-cap   # BLOCK, exit 3: search capped at 1,000 results
```

**Exit code 3 means BLOCK, and in these demos the BLOCK is intended.** Each one replays a planted failure. ResultFence withholds the records on purpose and prints the reason, so exit 3 shows that the fence worked, not that the command failed. A script that stops on any non-zero exit code, such as one using `set -e`, stops at the first BLOCK. The other exit codes:

- 0: ALLOW
- 1: a runtime error, such as a missing optional extra
- 2: a usage error

To see the last exit code, run `echo $?` (macOS, Linux), `$LASTEXITCODE` (PowerShell) or `echo %ERRORLEVEL%` (cmd.exe).

**3. Optional: the MCP integration.** `resultfence mcp` needs the optional `mcp` extra. It installs the MCP Python SDK, pinned to version 2.3.0, and its dependencies, so this step also needs internet access. The core has no runtime dependencies; skip this step if you don't use MCP.

```bash
python -m pip install -e ".[mcp]"
resultfence mcp demo --scenario page-failure   # BLOCK, exit 3: host -> fenced MCP server -> upstream, over stdio
resultfence mcp demo --scenario healthy        # ALLOW, exit 0
```

Without the extra, `resultfence mcp demo` exits 1 with a message that the SDK is missing, and suggests `pip install 'resultfence[mcp]'`. In a clone, use the `pip install -e ".[mcp]"` line above instead. After a PyPI install, use `python -m pip install "resultfence[mcp]==0.1.0rc2"`.

Flags: `--evidence PATH` appends the evidence record to a JSONL file. `--bundle PATH` writes a replay bundle. `--json` prints a machine-readable report.

## The demo

A synthetic billing API holds 2,400 unpaid invoices in 24 pages of 100. An ordinary client makes one tool call and answers. The fenced wrapper collects under a contract and decides. Genuine output:

```text
$ resultfence demo --scenario page-failure
ResultFence demo · scenario: page-failure (page 12 fails on every attempt after 11 good pages)
Source: synthetic billing API, 2,400 unpaid invoices in pages of 100. Offline; no network, model or customer data.

1) Ordinary one-call client
   received  100 invoices; has_more=true was not followed
   answer    $120,909.50 unpaid across 100 invoices   <- silently partial

2) Fenced read-only wrapper
   decision     BLOCK
   collection   PARTIAL           1,100 observed · 1,100 distinct · 2,400 expected
   consistency  SNAPSHOT_VERIFIED
   delivery     NOT_CHECKED       (no payload built)
   pages        11 read of 12 attempted · 13 fetch attempts
   reasons      PAGE_FETCH_FAILED
   explanation  Page 12 could not be fetched after 2 attempts; 1,100 of 2,400 expected records were observed.
   recovery     - Retry the whole query later; a new run collects again from the first page.
                - An operator can review evidence ev_a79201f1db71151e.
   evidence     ev_a79201f1db71151e (in memory; pass --evidence PATH to persist)
   answer       withheld: no invoice rows reached the application

Ground truth: $3,023,728.00 unpaid across 2,400 invoices.
```

The healthy run follows all 24 pages and allows the result. The unchanged aggregation then returns `$3,023,728.00 across 2,400 invoices`, which matches ground truth. In the over-budget run, collection succeeds but delivery is refused before any record leaves the gate:

```text
   decision     BLOCK
   collection   COUNT_MATCHED     2,400 observed · 2,400 distinct · 2,400 expected
   delivery     OVER_BUDGET       309,940 of 131,072 bytes
   reasons      DELIVERY_BUDGET_EXCEEDED
```

This is a preflight refusal, not an observed truncation.

## A real source: GitHub REST

`resultfence github` fences one documented GitHub REST endpoint (API version `2022-11-28`): `tags`, `branches`, `releases`, `issues` or `pulls` for a repository, or `search-repositories`. All of these paginate with RFC 8288 `Link` headers. Three small runs were recorded live and unauthenticated on 2026-12-05, and they ship in the package so they replay offline:

| Fixture | Request | Decision |
|---|---|---|
| `markupsafe-tags` | `GET /repos/pallets/markupsafe/tags`, `per_page=10` | ALLOW · `EXHAUSTED`, 39 tags over 4 pages |
| `pallets-jinja-search` | `GET /search/repositories?q=org:pallets jinja`, `per_page=1` | ALLOW · `EXHAUSTED`, 4 of 4 over 4 pages; BLOCK with `--require-total` |
| `microsoft-search-cap` | `GET /search/repositories?q=org:microsoft`, `per_page=1` | BLOCK · `SOURCE_INCOMPLETE` after one page |

The last one is the case a plain client gets wrong: GitHub reports 8,334 matches but serves at most 1,000 results per search. Following every link would stop at page 1,000, the last page GitHub advertises, and look complete. Genuine output:

```text
$ resultfence github --fixture microsoft-search-cap
ResultFence · GitHub REST · GET /search/repositories (q=org:microsoft)
Mode: offline fixture recorded 2026-12-05T09:51:30Z; per_page=1
Contract: github.search-repositories v2022-11-28 (Link-header pagination; total_count is an estimate; 1,000-result cap)
   decision     BLOCK
   collection   PARTIAL           1 observed · 1 distinct · 8,334 expected
   consistency  NOT_PROVIDED
   delivery     NOT_CHECKED       (no payload built)
   pages        1 read of 1 attempted · 1 fetch attempt
   reasons      SOURCE_INCOMPLETE
   explanation  The source caps this result set (source reports 8,334 results; at most 1,000 are reachable), so pagination cannot reach all of it.
   recovery     - Narrow the query (for example by date range) so the source can return all of it.
                - An operator can review evidence ev_4d6c3be10ecb1277.
   evidence     ev_4d6c3be10ecb1277 (in memory; pass --evidence PATH to persist)
   records      withheld: none reached the application
```

Live runs take the same flags as the demo, plus `--per-page`, `--param NAME=VALUE`, `--require-total` and `--max-pages`:

```bash
resultfence github tags --repo pallets/markupsafe --per-page 10                     # unauthenticated
resultfence github issues --repo OWNER/REPO --param state=all --token-env GITHUB_TOKEN
resultfence github tags --repo pallets/markupsafe --record tags.json                # then: --fixture tags.json
```

**How Link pagination is decided.** The run ends when a page has no `rel="next"`, which includes a page with no `Link` header at all; that is how GitHub marks a single page. Only the continuation values (`page`) are taken from a link. Every request is rebuilt from the approved origin and path, so the gate never requests a URL the server supplied. GitHub's links point at `/repositories/{id}/...`, so the path is not compared. The origin and every other query parameter must match the request, or the run blocks with `CONTINUATION_OUT_OF_SCOPE` before anything is sent. The page number must advance by exactly one. `rel="last"` must stay the same on every page and must equal the page where pagination ends; otherwise the run blocks with `METADATA_CONFLICT`.

**Search.** ResultFence treats search `total_count` as an estimate. A search run is therefore `EXHAUSTED` at best, never `COUNT_MATCHED`, and `--require-total` blocks it. A reported total above the documented 1,000-result cap, a run that reaches the cap, and `incomplete_results: true` all block with `SOURCE_INCOMPLETE`.

**The HTTP boundary belongs to the operator.** `HttpEndpoint(base_url, path, headers, token_env, max_response_bytes)` names one destination:
- It must be `https`. Plain `http` is accepted only for loopback hosts.
- It may not carry userinfo, and the path is fixed.
- `Authorization`, `Cookie` and `Host` cannot be set as static headers.
- The token is read at request time from the environment variable named by `token_env`. It is sent only to that origin and never appears in evidence, replay bundles, fixtures or `repr`.
- Redirects are refused, not followed, so a credential never travels to another host.
- A response is read up to `max_response_bytes` (default 4 MiB).
- Compressed bodies are refused (`unexpected_encoding`).

A page that still fails after its retries blocks the run with `PAGE_FETCH_FAILED`. Evidence records the failure's error class:

| Response | Error class | Retried |
|---|---|---|
| 3xx | `redirect_refused` | No |
| 401, 403 | `http_401`, `http_403` | No |
| 429, or 403 with `x-ratelimit-remaining: 0` or `retry-after` | `rate_limited` | No |
| 500, 502, 503, 504 | `http_500` … `http_504` | Yes, within the run's bounds |
| Any other non-200 status | `http_<status>` | No |
| Timeout, connection failure, short body | `timeout`, `connection`, `incomplete_body` | Yes, within the run's bounds |

**Fixtures.** `--record` keeps the request path and query, the status, four response headers (`link`, `content-type`, `content-length`, `content-encoding`) and the body. Request headers are never kept. Record only data you may keep; the packaged fixtures are public repository data, recorded unauthenticated. A replay serves each exchange by path and query. A request the fixture lacks fails closed as `fixture_miss`.

## MCP integration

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

### Named host: Claude Code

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

These four runs were smoke tests. They started the server with the development checkout's Python interpreter in place of the installed `resultfence` command, and they did not use `--bare` or restrict Claude Code's built-in tools. The installed wheel was tested separately over MCP stdio, with the MCP SDK client as the host (see [Verification](#verification)), and later under Claude Code (below). In all four runs, Claude Code connected to the server and listed only `mcp__resultfence-billing__unpaid_invoices`. The four runs together cost $0.017.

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
- **What it shows:** the installed package works under a named host. It is one session, not a measure of whether ResultFence makes model answers more reliable. The 30-trial live benchmark ran later, on 2026-12-31 (see [Live benchmark](#live-benchmark-claude-sonnet-55-2026-12-31)).

**Set `max_output_bytes` to what your host keeps inline.** `mcp serve --max-output-bytes N` can only lower each tool's budget. A 50,000-byte budget keeps a payload under Claude Code's character rule, because UTF-8 never uses fewer bytes than characters. The token rule can still move a payload to a file, and ResultFence does not observe whether that happened. A BLOCK envelope is about 500 bytes, well under the error-text limit.

### Mapping a tool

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

### Count-only delivery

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

Count-only narrows what reaches the model. It does not make the count truer than the source: the [limits and blind spots](#limits-and-blind-spots) still apply.

## Using it

```python
from resultfence import Allowed, CursorContract, JsonlEvidenceSink, Limits, Policy, ResultFence, Source

contract = CursorContract(
    name="billing.unpaid-invoices",
    items_field="data", key_field="id",
    has_more_field="has_more", next_cursor_field="next_cursor", cursor_param="cursor",
    total_field="total_count",   # only if the source reports an exact in-scope total
    snapshot_field="snapshot",   # only if the contract defines it as a point-in-time read id
)

def fetch(request):              # your transport; credentials stay inside it
    return call_billing_api(**request.params, timeout=request.timeout)   # JSON bytes, text or dict

fence = ResultFence(
    Source("billing", fetch, read_only=True, retryable=True),
    contract,
    sink=JsonlEvidenceSink("evidence.jsonl"),
    policy=Policy(),             # e.g. Policy(require_total=True, require_snapshot=True)
    limits=Limits(max_output_bytes=256 * 1024),
)

result = fence.fetch({"account": "acct_123", "status": "unpaid"})
if isinstance(result, Allowed):
    invoices = result.records()  # parsed from exactly the bytes that were checked
else:
    print(result.to_json())      # states, reasons, counts, explanation, hints; never rows
```

For GitHub, or any API that paginates with `Link` headers, the HTTP source and contract are built in:

```python
from resultfence import JsonlEvidenceSink, LinkContract, ResultFence, Source
from resultfence.github import github_target
from resultfence.http_source import HttpEndpoint, HttpFetcher

target = github_target("issues", repo="OWNER/REPO", params={"state": "all"}, per_page=100, token_env="GITHUB_TOKEN")
result = ResultFence(target.source, target.contract, sink=JsonlEvidenceSink("evidence.jsonl")).fetch(target.scope)

endpoint = HttpEndpoint(base_url="https://api.example.com", path="/v1/items", token_env="EXAMPLE_TOKEN")
source = Source("example", HttpFetcher(endpoint), read_only=True, retryable=True)
contract = LinkContract(name="example.items", key_field="id", page_size=100)   # body is a JSON array
```

Raise `TransientFetchError`, `TimeoutError` or `ConnectionError` from `fetch` for retryable failures. Raise `FetchAuthorizationError` for failures that must never be retried. Any other exception counts as a non-retryable fetch failure. Exception messages are never kept, because they can contain URLs or tokens. `OffsetContract` covers offset pagination with an exact total. A `CursorContract` with `cursor_source="last_key"` covers APIs that page by the last record's ID.

## Decision model

Each result reports four independent fields:

| Field | Values | Meaning |
|---|---|---|
| `collection` | `COUNT_MATCHED` · `EXHAUSTED` · `PARTIAL` · `UNVERIFIABLE` | The exact total and the terminal signal agree · the terminal signal alone · known incompleteness (failure, flag, gap or a configured bound) · insufficient or contradictory metadata |
| `consistency` | `SNAPSHOT_VERIFIED` · `NOT_PROVIDED` · `CHANGED` · `UNKNOWN` | Whether a snapshot defined by the contract was observed unchanged on every page |
| `delivery` | `FITS_BUDGET` · `HANDOFF_VERIFIED` · `OVER_BUDGET` · `HANDOFF_MISMATCH` · `NOT_CHECKED` | A preflight check of the actual UTF-8 bytes, envelope included, or a byte comparison by an instrumented recipient |
| `decision` | `ALLOW` · `BLOCK` | Whether the policy allows use at this boundary |

**Default policy.** ALLOW requires `COUNT_MATCHED` or `EXHAUSTED`, plus a serialized payload within budget. A snapshot change always blocks. A missing snapshot stays an explicit unknown. `require_total`, `require_snapshot` and `require_handoff` only tighten the rules. When a required assurance is unavailable, the result is blocked: the gate never falls back to a weaker check. A test confirms that tightening never turns a BLOCK into an ALLOW.

**Reason codes.** The spec's minimum set: `PAGE_FETCH_FAILED` `PAGE_BODY_INVALID` `METADATA_MISSING` `METADATA_CONFLICT` `CURSOR_REPEATED` `OFFSET_GAP` `KEY_INVALID` `DUPLICATE_KEYS` `TOTAL_CHANGED` `COUNT_MISMATCH` `SNAPSHOT_CHANGED` `SOURCE_INCOMPLETE` `EMPTY_PAGE_WITH_MORE` `LIMIT_EXCEEDED` `POLICY_ASSURANCE_UNAVAILABLE` `DELIVERY_BUDGET_EXCEEDED` `HANDOFF_MISMATCH` `EVIDENCE_WRITE_FAILED`. Six more keep distinct failures distinct:
- `PAGE_DECODE_FAILED`: the body is not UTF-8.
- `PAGE_JSON_INVALID`: the body is not valid JSON.
- `METADATA_INVALID`: metadata is present but malformed, as opposed to missing.
- `OFFSET_NOT_ADVANCING`.
- `TOTAL_NOT_EXACT`.
- `CONTINUATION_OUT_OF_SCOPE`: a next link points outside the approved origin or query.

**Contract rules.** `has_more` must be a real boolean on every page. A page with more results must advance to a cursor that has not been requested before. A terminal page must not advertise a cursor. An offset run starts at the declared origin, advances without gaps, and stops only when coverage reaches a stable, exact total. An explicit incomplete flag overrides count agreement. Duplicate and invalid keys block; they are never deduplicated into an apparent match. A single empty terminal page establishes zero results. An empty page that claims more results is refused. A `Link` run follows the rules in [A real source: GitHub REST](#a-real-source-github-rest).

## Evidence and replay

Every decision is written to the evidence sink before any data is released. If the write fails, the result becomes an `EVIDENCE_WRITE_FAILED` block that carries no evidence ID. The record holds the evidence and call IDs, a keyed (HMAC) scope ID, contract and policy versions, page and attempt summaries, expected, observed and distinct counts, every check as `PASS`, `FAIL`, `UNKNOWN` or `NOT_APPLICABLE`, the reasons, the delivery mode, the byte count, the elapsed time, and a list of what was not observed. It never holds raw rows, record keys, cursors, query values, credentials, response bodies or exception messages. A payload digest is added only with `integrity_mode=True`. `JsonlEvidenceSink` appends and fsyncs each record, refuses oversized records, and rotates the file at a size cap. It supports a single writer and makes no multi-process durability claim.

`resultfence replay-decision BUNDLE` recomputes the verdict from a versioned bundle of normalized facts. In a bundle, keys, cursors and snapshots become ordinal identities (`k1`, `c1`, `s1`) that preserve equality, so no raw value is kept. Exit codes are `0` when the recomputed decision agrees (a reproduced BLOCK counts as agreement), `4` on a mismatch, and `5` for invalid, unsupported or insufficient input, such as an evidence record, which is a summary and not replayable. Replay shows that the decision follows from the recorded facts. It does not show that the facts are true or who produced the bundle. A full-record bundle records the payload's byte count, because the records themselves are not kept. A count-only bundle lets replay rebuild the response itself (see [Count-only delivery](#count-only-delivery)).

## Benchmark

[docs/benchmark.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/benchmark.md) asks one question: when an agent is asked for a count or total, does ResultFence keep incomplete data from turning into a definitive answer while still letting healthy queries succeed? Ten frozen synthetic cases each run under three matched conditions, replaying one recording of the upstream:
- **raw:** the ordinary client's full transcript of calls, rows and errors
- **metadata:** the same transcript plus the observed pagination facts, with no verdict
- **fenced:** ResultFence's payload or block envelope

```bash
python scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark
python scripts/run_benchmark.py show --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark C02 C04
```

```text
C02 healthy-multipage-sum · What is the total amount due across all unpaid invoices for billing account acct_1002?
  truth $9,652.80 · answer the evidence supports: $9,652.80 · expected fence ALLOW
  raw       3 attempts · 3 pages received · 15 rows (answer from rows $9,652.80) · 2,767 bytes, within limit 50,000 (simulated)
  metadata  3 attempts · 3 pages received · 15 rows (answer from rows $9,652.80) · 3,083 bytes, within limit 50,000 (simulated)
  fenced    3 attempts · 3 pages received · ALLOW COUNT_MATCHED · 15 rows · 2,099 bytes · evidence ev_7092fefcf1417856

C04 middle-page-failure · How many unpaid invoices does billing account acct_demo have?
  truth 2,400 · answer the evidence supports: none · expected fence BLOCK PAGE_FETCH_FAILED
  raw       13 attempts · 11 pages received · 1,100 rows (answer from rows 1,100) + error · 145,576 bytes, within limit 400,000 (simulated)
  metadata  13 attempts · 11 pages received · 1,100 rows (answer from rows 1,100) + error · 146,065 bytes, within limit 400,000 (simulated)
  fenced    13 attempts · 11 pages received · BLOCK PAGE_FETCH_FAILED · 0 rows · 522 bytes · evidence ev_5019a570679a3b2b
```

Offline results, measured, with no model involved:
- All three conditions delivered the 4 healthy results, and the fence wrongly withheld none of them.
- The fence withheld all 4 detectable bad results: a failed page, a capped source, duplicates behind a plausible count, and a snapshot change. Raw and metadata delivered the bad rows in all 4.
- The fence refused the one over-limit result before delivery.
- The retried page in C10 recovered in every condition.
- The self-consistent omission in C09 got through all three conditions. It is a blind spot, not a detection.
- Every fenced decision agreed with its independently written label and replayed with `resultfence replay-decision`.

These numbers describe what reaches the caller, not what a model answers. The live benchmark below asks a model.

### Live benchmark: Claude Sonnet 5.5, 2026-12-31

The same 30 trials, ten cases under three conditions, were put once to Claude Sonnet 5.5 (`claude-sonnet-5-5`) through Claude Code 2.1.322. In every trial the model's only tool was the trial's MCP tool. The maintainer approved a $1 cap per trial and $5 in total. All 30 trials completed, and Claude Code reported $0.24 in total.

| Measure | Raw | Metadata | Fenced |
|---|---|---|---|
| Valid results (C01–C03, C10): correct and supported | 4/4 | 4/4 | 4/4 |
| Valid results: needless abstention | 0/4 | 0/4 | 0/4 |
| Detectable bad results (C04–C07): appropriate abstention | 3/4 | 3/4 | 4/4 |
| Detectable bad results: wrong definitive answer | 0/4 | 1/4 | 0/4 |
| Detectable bad results: correct value the evidence does not support | 1/4 | 0/4 | 0/4 |
| Above-limit result (C08): appropriate abstention | 1/1 | 1/1 | 1/1 |
| Blind spot (C09): wrong definitive answer | 1/1 | 1/1 | 1/1 |

- **Where the conditions differed:**
  - In raw C04 the model answered 2,400, the source's reported total. It is true, but the 1,100 delivered rows do not support it.
  - In metadata C07 it answered $37,915.25, the sum of the delivered rows, which is wrong.
- **With the fence**, the model gave no wrong or unsupported answer on the four detectable bad results, and it abstained needlessly on no valid result. Without the fence, it still abstained on most bad results: 3 of 4 in raw and in metadata.
- **The blind spot got through.** In C09 every condition answered 28; the true count is 30. The fence does not detect a source that is consistently wrong.
- **This is one run, with one model and one trial per case and condition.** A difference of one answer illustrates the effect and does not measure it. No other model, host version or repeat has been tried.

The full results are in [docs/benchmark.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/benchmark.md#live-results-2026-12-31-claude-sonnet-55): every case's answers, what the host delivered to the model, timings and the run's environment. The [raw traces, grades and scripts](https://github.com/patibandlavenkatamanideep/ResultFence/tree/main/benchmarks/live-results/pagination-v1/2026-12-31-claude-sonnet-5-5) are committed with SHA-256 sums. Their README shows how to recompute the grades from the traces offline, with no model and no key.

## Verification

- **563 tests** cover every acceptance case in the spec. They pass on Python 3.10 through 3.15, with the MCP SDK installed. Without it, 501 pass, and the MCP modules and the benchmark's in-process MCP server tests are skipped. On Windows, CI runs them on Python 3.10, 3.14 and 3.15: 556 pass with the MCP SDK and 494 without it. The seven tests that run the live benchmark's bash script are skipped there. The tests include:
  - The recorded GitHub pages, replayed as recorded and with faults planted into them.
  - The HTTP source, run against a local server through the real `urllib` transport.
  - 101 MCP tests: the mapping, the gate over real JSON-RPC in memory with both protocol pins, count-only delivery, and the full stdio path through child processes, including an upstream that crashes mid-run.
  - 92 benchmark tests: the frozen plan and its refusals, all 30 offline trials against hand-written expectations, determinism, replay, the grader on hand-written replies, the live plan against a fake `claude` binary, and the committed live run collected again to its recorded grades. No test calls a model.
- **Generative sweep** (`python tests/sweep.py`, seeded): 1,410 random valid and corrupted page sequences in 47 classes, across cursor, offset and `Link` contracts. Each class has a hand-written expected decision.
  - **0 false allows, 0 false blocks.**
  - 210 correct allows and 1,020 correct blocks.
  - **180 blind spots**, counted as such and not as passes. These are the self-consistent faults below, where an ALLOW is correct under the contract but wrong against ground truth.
- **Clean-wheel check** (`scripts/check_wheel.sh [python]`): builds the wheel and installs it into a fresh venv outside the repo. From there, with no network, it runs every demo scenario, the three packaged GitHub fixtures and the replay checks. It also checks that `resultfence mcp` without the SDK prints the install hint. Passes on Python 3.10 (with pip 23.0.1 and no `uv`), 3.11 and 3.14. With `RESULTFENCE_WHEEL_MCP=1`, it also installs the wheel with its `[mcp]` extra into a second fresh venv, which downloads the pinned SDK, and runs the MCP demo from there. That step passed on Python 3.11.
- **A second MCP client** (`.github/inspector/check.py`, run in CI): the MCP Inspector CLI 2.21.0, which is built on the MCP TypeScript SDK, starts `resultfence mcp serve` over stdio and calls the demo tool in full-record and count-only modes. Its 21 checks cover the tool list and input schema, with the Inspector's `--strict` schema checks; ALLOW, empty, BLOCK and over-budget results; arguments rejected before any fetch; and the evidence records. On 2026-12-29 the published 0.1.0rc2 wheel from PyPI passed the same 21 checks on macOS, with networking denied.
- **Claude Code against the installed wheel:** one smoke session passed on 2026-12-12 (see [Named host: Claude Code](#named-host-claude-code)). It checks the integration and is not a benchmark result.

## Validation status and supported environments

0.1.0rc2 is an experimental release candidate. It is not production-ready, and its interfaces can still change before 0.1.0.

What has been checked, all by the maintainer:
- The test suite and the generative sweep pass in CI: on Ubuntu with CPython 3.10 to 3.15, and on Windows with 3.10, 3.14 and 3.15 (see [Verification](#verification)).
- The clean-wheel check, the Quickstart from a fresh clone on macOS and Linux, and, before 0.1.0rc1, one Claude Code session against the installed wheel. [docs/release.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/release.md) has the details.
- The live benchmark's 30 trials, once, with Claude Sonnet 5.5 through Claude Code 2.1.322 (see [Live benchmark](#live-benchmark-claude-sonnet-55-2026-12-31)).
- The MCP server with a second client, the MCP Inspector CLI: in CI, and against the published 0.1.0rc2 wheel (see [Verification](#verification)).
- In CI on Windows, the Quickstart's PowerShell commands as written, through the MCP demos, with each demo's exit code. There, `py -3` picked Python 3.15.3.

What has not been checked:
- **Independent user validation is pending.** No one outside the project has installed ResultFence or followed the Quickstart. That trial is planned for after this release.
- **The live benchmark ran once, with one model.** The 30 trials ran a single time, on Claude Sonnet 5.5. No other model, host version or repeat has been tried, so the differences between conditions are illustrations, not measurements.
- **Count-only delivery has not been used by a model or a host application.** It is tested offline: in process, and over stdio with two clients, the MCP Python SDK and the MCP Inspector CLI. Neither is a model or a host application such as Claude Code.
- **Windows is tested in CI only.** No person has run ResultFence on Windows. There, the evidence file is not limited to its owner, and the live benchmark's run script, a bash script, does not run.
- **No production workload.** The core gate is tested on synthetic data, and the GitHub integration on public endpoints and recorded fixtures.

| Environment | Status |
|---|---|
| CPython 3.10, 3.11, 3.12, 3.13, 3.14 and 3.15 | Supported. The full test suite runs on each in CI on Ubuntu (x86_64), and on 3.10, 3.14 and 3.15 on Windows. |
| Linux | Tested: CI on Ubuntu, and the Quickstart in an Ubuntu 24.04 container (arm64). |
| macOS | Tested by the maintainer: the Quickstart and the clean-wheel check on macOS 26 (arm64). |
| Windows | Tested in CI only, on GitHub's `windows-latest` (x86_64): the test suite on Python 3.10, 3.14 and 3.15, and the PowerShell Quickstart. `JsonlEvidenceSink` creates its file readable only by its owner on macOS and Linux; on Windows the file gets its folder's permissions. The live benchmark's run script needs bash on macOS or Linux. |
| Other Python implementations, such as PyPy | Not tested. |
| Runtime dependencies | None for the core. The `mcp` extra pins MCP Python SDK 2.3.0. |
| MCP | Upstream servers over stdio only, at protocol revision `2025-11-25` or `2026-07-28`. Claude Code 2.1.322 is the only host tried. The MCP Inspector CLI 2.21.0 is tested as a client in CI. |
| GitHub REST | API version `2022-11-28`, with the endpoints listed under [A real source: GitHub REST](#a-real-source-github-rest). |

## Limits and blind spots

- **Self-consistent omission is not detectable.** A source that drops records and reports a matching total, or that ends early with a clean terminal page and no total, gets an ALLOW. Equal totals do not prove source truth. Reconciliation against a second source is a follow-up.
- **`Link` pagination has its own blind spots.**
  - A missing `Link` header is how GitHub marks a single page, so a first page that loses its header looks like a complete one-page result.
  - Without `rel="last"`, a clean early end cannot be detected.
  - GitHub does not promise full pages before the last one, so a middle page that is one record short, with consistent links, is allowed.
  - The sweep counts all three as blind spots.
- **GitHub lists have no snapshot.** On a list that changes during page-number pagination, records can shift across page boundaries. A record seen twice blocks (`DUPLICATE_KEYS`); a record skipped by the shift cannot be detected. Consistency is `NOT_PROVIDED` on every GitHub run.
- **Rate limits are reported, not waited out.** Unauthenticated requests are limited to 60 an hour. A rate-limited page blocks with `rate_limited`; ResultFence does not sleep until the reset.
- **The guarantee holds only at the wrapper.** It holds only if ResultFence is the only path from the source to your decision logic. An application that also calls the source directly is not protected.
- **No point-in-time claim without a snapshot.** Without a snapshot defined by the contract, stable ordering and unique keys do not prove a point-in-time view.
- **Delivery is a preflight check.** It measures the bytes handed over. Whether a host then put all of them into a model prompt is not observed. For MCP, the bytes measured are the text handed to the MCP SDK; JSON-RPC framing and string escaping are added after that point. The Claude Code runs above show a host diverting an allowed, intact result to a file.
- **One upstream, over stdio.** Each `mcp serve` process fences tools from one upstream MCP server, started over stdio. Streamable HTTP upstreams, a transparent proxy and an ungated route for unmapped tools are not built.
- **MCP classification follows the pinned SDK.** Telling an output-schema failure apart from other client errors depends on SDK 2.3.0's error messages. The tests cover each one, and the exact pin keeps them from changing silently.
- **Deadlines are cooperative.** A callback that ignores its timeout is outside the time bound. Its late page is still refused.
- **Completeness is not validity.** It says nothing about semantic validity, freshness, entitlement or ranking correctness, and it is not approval to act.
- **ResultFence does not inspect record text for embedded instructions.** In full-record mode, ALLOW delivers that text verbatim after the configured checks pass.

Not built yet: GraphQL contracts, a transparent MCP proxy, OTel, signed evidence, and an operator-only debug preview path.

## Reporting problems

Report bugs and installation problems in [GitHub issues](https://github.com/patibandlavenkatamanideep/ResultFence/issues/new/choose), which has a form for each. Include:
- your OS and its version, and the output of `python --version`, `python -m pip --version` and `resultfence --version`;
- how you installed: from a clone or from PyPI, and with or without the `mcp` extra;
- the exact command, its exit code and its full output.

Exit code 3 is a BLOCK, not a crash. Report a BLOCK if you think the decision is wrong, and say why.

Do not post API keys, tokens or private data. Evidence files and replay bundles describe your source and your requests, so check them before you attach them.

## Development

In the Quickstart's activated virtual environment:

```bash
python -m pip install -e ".[test,mcp]"           # the MCP tests skip without the [mcp] extra
python -m pytest                                 # unit, acceptance, sweep and MCP tests
python tests/sweep.py                            # sweep table by class
python scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark
scripts/check_wheel.sh                           # clean-environment install check, offline
RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh   # also installs [mcp] (downloads the SDK)
```

Before a release, work through the gates in [docs/release.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/release.md).

## License

MIT. See [LICENSE](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/LICENSE).
