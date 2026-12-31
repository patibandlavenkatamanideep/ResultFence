# Verification, supported environments, limits and blind spots

What has been tested and how, where ResultFence is supported, and what it cannot detect. Back to the [README](../README.md).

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
- **Claude Code against the installed wheel:** one smoke session passed on 2026-12-12 (see [Named host: Claude Code](mcp.md#named-host-claude-code)). It checks the integration and is not a benchmark result.

## Validation status and supported environments

0.1.0rc3 is an experimental release candidate. It is not production-ready, and its interfaces can still change before 0.1.0.

What has been checked, all by the maintainer:
- The test suite and the generative sweep pass in CI: on Ubuntu with CPython 3.10 to 3.15, and on Windows with 3.10, 3.14 and 3.15 (see [Verification](#verification)).
- The clean-wheel check, the Quickstart from a fresh clone on macOS and Linux, and, before 0.1.0rc1, one Claude Code session against the installed wheel. [docs/release.md](release.md) has the details.
- The live benchmark's 30 trials, once, with Claude Sonnet 5.5 through Claude Code 2.1.322 (see [Live benchmark](benchmark.md#live-results-2026-12-31-claude-sonnet-55)).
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
| GitHub REST | API version `2022-11-28`, with the endpoints listed under [A real source: GitHub REST](github.md). |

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
- **Delivery is a preflight check.** It measures the bytes handed over. Whether a host then put all of them into a model prompt is not observed. For MCP, the bytes measured are the text handed to the MCP SDK; JSON-RPC framing and string escaping are added after that point. The [Claude Code runs](mcp.md#named-host-claude-code) show a host diverting an allowed, intact result to a file.
- **One upstream, over stdio.** Each `mcp serve` process fences tools from one upstream MCP server, started over stdio. Streamable HTTP upstreams, a transparent proxy and an ungated route for unmapped tools are not built.
- **MCP classification follows the pinned SDK.** Telling an output-schema failure apart from other client errors depends on SDK 2.3.0's error messages. The tests cover each one, and the exact pin keeps them from changing silently.
- **Deadlines are cooperative.** A callback that ignores its timeout is outside the time bound. Its late page is still refused.
- **Completeness is not validity.** It says nothing about semantic validity, freshness, entitlement or ranking correctness, and it is not approval to act.
- **ResultFence does not inspect record text for embedded instructions.** In full-record mode, ALLOW delivers that text verbatim after the configured checks pass.

Not built yet: GraphQL contracts, a transparent MCP proxy, OTel, signed evidence, and an operator-only debug preview path.
