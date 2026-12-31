# Changelog

Version numbers follow the package version in `pyproject.toml`.

## 0.1.0rc3 (2026-12-31)

The third release candidate. The package's code is unchanged from 0.1.0rc2 apart from the Python 3.15 classifier. It brings the rewritten README, the new docs pages and the live benchmark's results to PyPI, where 0.1.0rc2's README still says the live comparison has not run. It is experimental and not production-ready.
- The 30-trial live benchmark has run once, with one model. One run illustrates the effect and does not measure it.
- Count-only delivery is tested offline only. No model or host application has used it.
- No independent user has validated the package yet.
- Supported: CPython 3.10 to 3.15, tested on Linux and macOS, and on Windows in CI only.

### Added

- **The live benchmark ran once**, on 2026-12-31: the 30 pagination-v1 trials, with Claude Sonnet 5.5 through Claude Code 2.1.322, for $0.24. The sanitized raw traces, grades and the scripts that ran them are in `benchmarks/live-results/pagination-v1/2026-12-31-claude-sonnet-5-5/`, and [docs/benchmark.md](docs/benchmark.md#live-results-2026-12-31-claude-sonnet-55) has the results. One run with one model illustrates and does not measure. The package itself is unchanged.

### Fixed

- The live benchmark's collector recognizes the notice Claude Code 2.1.322 writes when it saves a large tool result to a file (`<persisted-output>` … `Full output saved to:`), and labels that delivery `file_offload`. In the 2026-12-31 run it labelled C08's two offloaded results `unknown`. Grades do not depend on the label and are unchanged.

### Changed

- CI also runs on Windows (`windows-latest`). It runs the test suite on Python 3.10 and 3.14, with and without the `mcp` extra, and the README's PowerShell Quickstart as written. No person has used ResultFence on Windows yet. The package itself is unchanged.
- CI also checks the MCP server with a second client: the MCP Inspector CLI 2.21.0, built on the MCP TypeScript SDK and pinned by a lockfile under `.github/inspector/`. Over stdio, it calls the demo tool in full-record and count-only modes. The package itself is unchanged.
- `.gitattributes` checks text files out with LF line endings on every OS. Git's CRLF checkout on Windows changed the bytes of the benchmark's frozen plan and fixtures, so the benchmark refused to run from a Windows clone.
- Tests no longer assume POSIX file modes, `/` in paths, the locale encoding, or that a child Python starts without `SYSTEMROOT`. The live benchmark's run-script tests are skipped on Windows, where the script does not run.
- CI also tests Python 3.15, on Ubuntu and on Windows, with and without the `mcp` extra. On 3.15.3 the suite passes as it does on 3.14. The Python classifiers now list 3.15 too; the published 0.1.0rc2 metadata still lists 3.10 to 3.14.
- **The README is shorter and reorganized**, in the layout of RealDataAgentBench's: a TL;DR, the problem in one example, the Quickstart, how it works, what it catches, ways to use it, the offline and live benchmark tables, and the known limitations. The reference material moved, unchanged, to new pages: [docs/reference.md](docs/reference.md) (Python API, decision model, evidence and replay), [docs/mcp.md](docs/mcp.md), [docs/github.md](docs/github.md) and [docs/validation.md](docs/validation.md) (verification, supported environments, limits and blind spots). The Quickstart's commands are unchanged, so CI's Windows job still runs them as written. The package itself is unchanged.

## 0.1.0rc2 (2026-12-22)

The second release candidate. It adds opt-in count-only delivery; the other changes support it. It is experimental and not production-ready.
- Count-only delivery is tested offline only. No model or host application has used it.
- No independent user has validated the package yet, and the 30-trial live model benchmark has not been run.
- Supported: CPython 3.10 to 3.14, tested on Linux and macOS. Windows is not tested.

### Added

- **Count-only delivery, opt-in.** A tool mapping can set `"delivery_mode": "count"` (or, from Python, `ResultFence(..., delivery_mode="count")`). An ALLOW then returns `resultfence.count.v1`, which holds the verified count and gate-generated status and evidence metadata, and no records, record text, keys, cursors or upstream text. See [Count-only delivery](docs/mcp.md#count-only-delivery).
  - Full-record delivery stays the default. The mode is set by the operator; a host cannot pass it as an argument.
  - The same pagination, consistency and source-cap checks, policy and collection limits apply. The byte budget applies to the count response. A verified empty result is `count: 0`; a failed collection is still a BLOCK.
  - Count-only runs write `resultfence.replay.v2` replay bundles, which let replay rebuild and compare the response. Full-record bundles stay `resultfence.replay.v1`, and 0.1.0rc1 bundles still replay.
  - New exports: `DeliveryMode` and `RecordsNotDelivered`.

### Changed

- Evidence records include `delivery_mode`.
- `resultfence replay-decision` reports the delivery mode.
- `mcp serve` tells the host that a count of 0 is a verified empty result, not a BLOCK, when the mapping has a count-only tool. Mappings without one get the same instructions as before.

## 0.1.0rc1 (2026-12-14)

The first public release candidate. It is experimental and not production-ready.
- No independent user has validated it yet. That trial is planned for after the release.
- The 30-trial live model benchmark has not been run.
- Supported: CPython 3.10 to 3.14, tested on Linux and macOS. Windows is not tested.
- The core has no runtime dependencies. The optional `mcp` extra pins MCP Python SDK 2.3.0.

### Added

- **Reporting problems.** GitHub issue forms for bugs and for installation problems. The README says what to include, and what not to post.
- **Validation status and supported environments**, a README section on what this release candidate has and has not been checked on.

- **Benchmark pagination-v1, offline.** `scripts/run_benchmark.py` runs ten frozen synthetic cases under three matched conditions: raw, metadata and fenced. It needs no network, credentials or model. See [docs/benchmark.md](docs/benchmark.md).
  - The cases cover three healthy results, a failed page, a capped source, duplicates behind a plausible count, a snapshot change, an over-limit result, a self-consistent omission (the blind spot) and a recoverable retry.
  - Labels are written independently from the fixture data and checked against it. Money is in integer cents.
  - `plan.lock.json` pins the plan's digest, and the plan pins its fixture and observation digests. A changed plan, fixture, label or simulator is refused.
  - All conditions replay one recording of each case's upstream exchanges, with the same page, retry and delivery limits.
  - Output is byte-identical across runs: per-trial JSONL, a Markdown report, the exact tool results, and replay bundles that `resultfence replay-decision` accepts. Stage timings are written separately.
  - Measured offline:
    - The fence delivered 4/4 healthy results and withheld 4/4 detectable bad ones.
    - It refused 1/1 over-limit result before delivery.
    - It recovered 1/1 retried page.
    - It let the 1/1 blind spot through, as did the other two conditions.
    - It agreed with all 10 labels.
    - Delivery is simulated, and no answers were measured.
- **Live comparison, prepared and not run.** `run_benchmark.py live-plan` writes prompts that are identical across conditions, one MCP config per trial, a fixed rotated trial order, and a run script. The script is not executable and refuses to start without approval, a model, per-run and total spend caps, an API key and Claude Code 2.1.322. `serve`, `collect-live`, `grade` and `live-spent` cover the trial server, stream-json collection, deterministic grading and spend tracking. No trial has called a model.
- **RDAB and EvalSeal assessed, not used.**
  - EvalSeal 2.2.0 refuses scorer kinds other than its four built-in ones.
  - Its `answer_match` scored two `ANSWER: UNKNOWN` replies as wrong, because it read numbers from earlier in the reply.
  - It cannot import results graded elsewhere yet.
  - RDAB has no paginated tool and no abstention-aware correctness score.
  - [docs/benchmark.md](docs/benchmark.md) says what each would need. The live trial server's call log now records each call's arguments and their canonical-JSON SHA-256, which matches EvalSeal's `input_sha256` convention.
- **CI workflow** (`.github/workflows/ci.yml`): tests with and without the MCP SDK on Python 3.10 to 3.14, the offline benchmark run twice and compared, and the clean-wheel check. Every job passed on its first GitHub runs, on 2026-12-10.
- **Release checklist** (`docs/release.md`): the gates for 0.1.0rc1 and their status, a cold start from a fresh clone, the release steps, and an independent user trial moved to post-release validation and not yet done. Nothing is published.
- **First MCP integration.** `resultfence mcp serve` fences explicitly mapped read-only tools on one upstream MCP server and serves them to a host over stdio.
  - It is built on MCP Python SDK 2.3.0, pinned through the new optional extra `resultfence[mcp]`. The core still has no runtime dependencies.
  - The upstream connection is pinned to protocol revision `2025-11-25` or `2026-07-28`. Startup fails on any other.
  - Startup also fails unless every mapped tool is listed, has an output schema with the contract's result fields, has an input schema with every argument sent, and carries no read-only-contradicting annotation. The definition is checked again before each run.
  - Structured content is the page body, validated against the tool's output schema. Text content is never parsed.
  - `isError` results, JSON-RPC errors, closed connections and input requests block without a retry. Timeouts are retried only for tools the operator declares retryable.
  - ALLOW returns exactly the checked payload as text. BLOCK returns the small `resultfence.block.v1` envelope with `isError: true`.
  - Unmapped tools are never exposed or forwarded. Host arguments are typed and bounded, and cannot carry continuation.
  - `mcp serve --max-output-bytes N` can only lower each tool's delivery budget, for example to the size a host keeps inline.
  - `resultfence mcp demo` runs host → fenced server → synthetic billing MCP server over real stdio. Its scenarios are `healthy`, `page-failure`, `over-budget`, `empty` and `small`. `mcp demo-config` prints the demo mapping.
- **Claude Code as the named host.** Claude Code 2.1.322 ran headless against the fenced server in four runs, recorded in the README. In one, an allowed 309,940-byte result reached the host intact, but Claude Code moved it to a file instead of showing it to the model. With a 50,000-byte budget, the same request blocked before delivery.
- **Installed-wheel smoke test under Claude Code.** On 2026-12-12 one session ran Claude Code 2.1.322 with `claude-haiku-5-5` against the `0.1.0.dev0` wheel, installed with `[mcp]` in a fresh venv. Built-in tools were removed and only the fenced tool was allowed.
  - The model made one call and received the BLOCK envelope: `PAGE_FETCH_FAILED`, with 1,100 of 2,400 records and no rows.
  - It answered UNKNOWN.
  - Claude Code estimated the cost at $0.00044.
  - It is an integration check, not a benchmark result.
- **First external integration: GitHub REST.** `resultfence github` fences one documented endpoint (`tags`, `branches`, `releases`, `issues`, `pulls`, `search-repositories`; API version `2022-11-28`), live or from a recorded fixture. Search treats `total_count` as an estimate and blocks with `SOURCE_INCOMPLETE` when the source reports more than its 1,000-result cap, when a run reaches the cap, or on `incomplete_results: true`.
- **`LinkContract`** for RFC 8288 `Link` header pagination, with a strict `Link` parser.
  - Only continuation values are taken from a link. Requests are rebuilt from the approved origin and path, and a link to another origin, scheme, userinfo or query blocks with the new reason `CONTINUATION_OUT_OF_SCOPE`.
  - The page number must advance by exactly one. `rel="last"` must stay the same and must match the final page.
  - `total_is_exact=False` and `result_cap` cover sources whose totals are estimates or capped.
- **Operator-configured HTTP source** (`resultfence.http_source`), built on the standard library only.
  - Destinations are https only, except loopback.
  - Credentials come from an environment variable and are sent only to the configured origin. Static `Authorization`, `Cookie` and `Host` headers are refused.
  - Redirects are refused, reads are size-bounded, compressed bodies are refused, and short bodies are detected against `Content-Length`.
  - Statuses map to recorded error classes; only 500, 502, 503 and 504, timeouts, connection failures and short bodies are retried.
- **Recorded fixtures.** `--record` writes `resultfence.http-fixture.v1` files that keep no request headers. Three public fixtures, recorded unauthenticated on 2026-12-05, ship in the package: `markupsafe-tags` (ALLOW), `pallets-jinja-search` (ALLOW) and `microsoft-search-cap` (BLOCK, `SOURCE_INCOMPLETE`).
- **Tests.**
  - 86 MCP tests: the mapping, the gate over in-memory JSON-RPC with both protocol pins, and the stdio path through child processes. Without the SDK installed, the MCP modules are skipped.
  - A `Link` family in the generative sweep. The sweep is now 1,410 cases in 47 classes: 0 false allows, 0 false blocks, 180 counted blind spots.
  - Tests that replay the recorded fixtures with planted faults.
  - HTTP source tests against a local server through the real `urllib` transport.
  - The clean-wheel check now replays the packaged fixtures offline.
- **Documentation.** The README covers the GitHub integration, the HTTP boundary, and the new blind spots: a first page that loses its `Link` header, an early end without `rel="last"`, a short middle page, and no snapshot on GitHub lists.

### Changed

- `InvalidBody(error_class)` lets an adapter report a response that breaks its declared structure, such as an MCP output-schema violation, as `PAGE_BODY_INVALID`.
- CLI errors from task groups show the underlying exception rather than the group.
- `FetchError` carries an optional `category`, recorded in evidence as the page's error class.
- The cap's `SOURCE_INCOMPLETE` explanation names the cap, and its numbers are comma-formatted.
- The demo's text renderer moved to `resultfence.report` and is shared with `resultfence github`. Demo output is unchanged.
- The sdist includes `benchmarks/`, `docs/` and `CHANGELOG.md`. Pytest's `pythonpath` adds the repository root so the benchmark harness is importable in tests. Neither changes the wheel.
- Package metadata for a release:
  - The license is the SPDX expression `MIT`, and the wheel carries the license file. This needs hatchling 1.27 or later.
  - There are project URLs and keywords.
  - The Python classifiers list 3.10 to 3.14, the versions the full suite passes on.
- The README's links to PROJECT.md, LICENSE and the docs are absolute GitHub links, so they work on PyPI.
- The README Quickstart now starts from nothing. It covers:
  - cloning the repository;
  - creating and activating a virtual environment on macOS, Linux and Windows;
  - the optional `mcp` extra;
  - that installing needs internet access while the demos run offline;
  - that exit code 3 is an intended BLOCK.

### Fixed

- `.gitignore` now covers local credential files: `.env`, `.env.*` (except `.env.example`), `.pypirc` and `.claude/settings.local.json`.
  - Hatchling skips ignored files, so they also stay out of the sdist.
  - Before this fix, a `.env` or `.pypirc` placed under `docs/` or `tests/` would have been packed into the sdist.
  - No credential was ever committed or packaged.
- The benchmark report no longer calls the code tree clean when it runs outside a git checkout, such as from the sdist. It says the tree state is unknown.

## v0.1 gate (merged in #1, not released)

- Cursor and offset contracts, bounded collection, pure verification, a final-bytes delivery check, evidence with HMAC scope IDs, versioned replay bundles, the three-scenario invoice demo, the generative sweep and the clean-wheel check.
