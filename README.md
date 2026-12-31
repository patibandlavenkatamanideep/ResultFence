<h1 align="center">ResultFence</h1>

<p align="center">
  <strong>A tool call can succeed and still return only part of the data. ResultFence checks before your agent answers.</strong>
</p>

<p align="center">
  <a href="https://github.com/patibandlavenkatamanideep/ResultFence/actions/workflows/ci.yml"><img src="https://github.com/patibandlavenkatamanideep/ResultFence/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/resultfence/"><img src="https://img.shields.io/pypi/v/resultfence?include_prereleases&label=PyPI" alt="PyPI"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10%E2%80%933.15-blue" alt="Python 3.10 to 3.15"></a>
  <a href="https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/validation.md#verification"><img src="https://img.shields.io/badge/tests-563%20passing-brightgreen" alt="563 tests passing"></a>
  <a href="#benchmark"><img src="https://img.shields.io/badge/live%20benchmark-run%20once-blue" alt="Live benchmark: run once"></a>
  <a href="#known-limitations"><img src="https://img.shields.io/badge/status-experimental%20release%20candidate-orange" alt="Status: experimental release candidate"></a>
  <a href="https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
</p>

> **In the demo, a billing API has 2,400 unpaid invoices across 24 pages, and page 12 fails.** An ordinary client reads one page and answers "$120,909.50 across 100 invoices". ResultFence reads every page it can, sees page 12 fail, and blocks the result: no rows, just the reason. The true answer is $3,023,728.00 across 2,400 invoices.

---

## TL;DR

- **What it is:** a gate between a paginated, read-only source and your application or AI agent. No LLM is part of the gate; every decision is deterministic and explained.
- **What it does:** it collects every page and checks the result against a declared contract and a byte budget. Then it either **ALLOWs** the checked records or **BLOCKs** all of them and returns the reason.
- **Where it fits:** a Python library, a command line tool, and an MCP server that fences the tools of another MCP server. A source for GitHub's REST API is built in.
- **Offline benchmark:** the fence withheld 4 of 4 detectable bad results and delivered 4 of 4 healthy ones. Without it, all 4 bad results reached the caller.
- **One live run, with Claude Sonnet 5.5:** with the fence, the model gave no wrong or unsupported answer on the bad results. Without it, it gave one when shown the raw rows, and one when also shown the pagination facts. One run illustrates the effect; it does not measure it.
- **Status:** `0.1.0rc3`, an experimental release candidate, tested on synthetic data. Not production-ready.

---

## The problem in one example

The demo's billing API holds 2,400 unpaid invoices in 24 pages of 100. Page 12 fails on every attempt.

| | Ordinary one-call client | ResultFence |
|---|---|---|
| What it collected | 100 invoices; `has_more=true` was not followed | 1,100 of 2,400 expected records, then a failed page |
| What reached the caller | **$120,909.50 across 100 invoices**, silently partial | **BLOCK, `PAGE_FETCH_FAILED`**: no invoice rows, the reason and an evidence ID |

When all 24 pages arrive, ResultFence allows the result, and the unchanged aggregation returns `$3,023,728.00 across 2,400 invoices`, which matches ground truth.

<details>
<summary>The demo's real output</summary>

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

In the over-budget run, collection succeeds, but delivery is refused before any record leaves the gate. This is a refusal before handover, not an observed truncation:

```text
   decision     BLOCK
   collection   COUNT_MATCHED     2,400 observed · 2,400 distinct · 2,400 expected
   delivery     OVER_BUDGET       309,940 of 131,072 bytes
   reasons      DELIVERY_BUDGET_EXCEEDED
```

</details>

---

## Quickstart

You need git and Python 3.10 or newer. Installing needs internet access; after that, every demo runs offline, with no API key, model or customer data.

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

Windows, in PowerShell:

```powershell
git clone https://github.com/patibandlavenkatamanideep/ResultFence.git
cd ResultFence
py -3 --version                    # must be 3.10 or newer
py -3 -m venv .venv
.venv\Scripts\Activate.ps1         # in cmd.exe: .venv\Scripts\activate.bat
python -m pip install -e .
```

<details>
<summary>Trouble installing, or installing from PyPI instead</summary>

If `python3` is older than 3.10, install a newer Python and call it by its versioned name, for example `python3.12 -m venv .venv`. You can get one from python.org or your package manager. macOS's built-in `/usr/bin/python3` is 3.9. With it, `pip install -e .` fails with a misleading message saying that `setup.py` was not found.

On Debian or Ubuntu, `python3 -m venv` can fail because `ensurepip` is not available. If it does, install the venv module with `sudo apt install python3-venv`, then run `python3 -m venv .venv` again. The error message may name a versioned package such as `python3.12-venv`; that package works too.

If PowerShell refuses to run `Activate.ps1` because running scripts is disabled, open cmd.exe and use `activate.bat` instead.

The environment stays active only in that terminal. In a new terminal, `cd` into `ResultFence` and activate it again before running `resultfence`.

**Or install the release candidate from PyPI instead of cloning.** In an empty directory:

```bash
python3 -m venv .venv                        # Windows: py -3 -m venv .venv
source .venv/bin/activate                    # Windows: .venv\Scripts\Activate.ps1
python -m pip install resultfence==0.1.0rc3
```

Name the version: once a final release exists, pip prefers it to a release candidate. Steps 2 and 3 then work the same, except that step 3 installs the extra with `python -m pip install "resultfence[mcp]==0.1.0rc3"`.

</details>

**2. Run the demos.** The commands are the same on every OS:

```bash
resultfence demo --scenario healthy        # ALLOW, exit 0
resultfence demo --scenario page-failure   # BLOCK, exit 3: page 12 fails
resultfence demo --scenario over-budget    # BLOCK, exit 3: payload over budget
resultfence demo --scenario empty          # ALLOW, exit 0: a clean empty result
resultfence github --fixture markupsafe-tags        # ALLOW, exit 0: recorded GitHub tags, 4 pages
resultfence github --fixture microsoft-search-cap   # BLOCK, exit 3: search capped at 1,000 results
```

**Exit code 3 means BLOCK, and in these demos the BLOCK is intended.** Each one replays a planted failure, so exit 3 shows that the fence worked, not that the command failed. A script that stops on any non-zero exit code, such as one using `set -e`, stops at the first BLOCK. The other exit codes: 0 is ALLOW, 1 a runtime error such as a missing optional extra, and 2 a usage error. To see the last exit code, run `echo $?` (macOS, Linux), `$LASTEXITCODE` (PowerShell) or `echo %ERRORLEVEL%` (cmd.exe).

**3. Optional: the MCP integration.** It needs the optional `mcp` extra, which installs the MCP Python SDK, pinned to 2.3.0, so this step also needs internet access. The core has no runtime dependencies; skip this step if you don't use MCP.

```bash
python -m pip install -e ".[mcp]"
resultfence mcp demo --scenario page-failure   # BLOCK, exit 3: host -> fenced MCP server -> upstream, over stdio
resultfence mcp demo --scenario healthy        # ALLOW, exit 0
```

Without the extra, `resultfence mcp demo` exits 1 with a message that the SDK is missing, and suggests `pip install 'resultfence[mcp]'`. In a clone, use the `pip install -e ".[mcp]"` line above instead.

Flags for every demo: `--evidence PATH` appends the evidence record to a JSONL file, `--bundle PATH` writes a replay bundle, and `--json` prints a machine-readable report.

---

## How it works

```text
paginated, read-only source  ──▶  ResultFence  ──▶  your application or AI agent

  1. Collect every page, under the source's declared contract.
  2. Check: is the result complete? Did it stay consistent? Does it fit the delivery budget?
  3. Write an evidence record of the decision.
  4. ALLOW: hand over exactly the bytes that were checked.
     BLOCK: hand over the reason, and no records at all.
```

Four ideas, in plain words:
- **Contract:** what the source promises about its pages. It names the field that holds the records, the record key, and how the source says "there are more pages": a cursor, an offset or a `Link` header. It can also name an exact total and a snapshot ID, if the source provides them.
- **Policy:** what is good enough to ALLOW. By default, the result must be complete and fit the budget. Stricter settings can only add requirements, never relax them.
- **Delivery budget:** the largest payload you allow, in bytes. Set it to what the receiver keeps whole. ResultFence measures the actual serialized payload before it hands anything over.
- **Evidence:** a record of every decision, written before any data is released. It never holds raw rows, keys, cursors, query values or credentials, and `resultfence replay-decision` recomputes a decision from a replay bundle.

Every result reports four fields separately:

| Field | Values |
|---|---|
| `collection` | `COUNT_MATCHED` · `EXHAUSTED` · `PARTIAL` · `UNVERIFIABLE` |
| `consistency` | `SNAPSHOT_VERIFIED` · `NOT_PROVIDED` · `CHANGED` · `UNKNOWN` |
| `delivery` | `FITS_BUDGET` · `HANDOFF_VERIFIED` · `OVER_BUDGET` · `HANDOFF_MISMATCH` · `NOT_CHECKED` |
| `decision` | `ALLOW` · `BLOCK` |

What each value means, the full list of reason codes, the contract rules and the evidence format are in [docs/reference.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/reference.md).

---

## What it catches

| Problem | Without a fence | With ResultFence |
|---|---|---|
| A page fails, even after retries | The pages before it reach the caller as if they were everything | BLOCK, `PAGE_FETCH_FAILED` |
| The source caps the result, as GitHub search does at 1,000 | Following every link looks complete | BLOCK, `SOURCE_INCOMPLETE` |
| Records come back twice, so the count still looks right | The duplicates pass as a full result | BLOCK, `DUPLICATE_KEYS` |
| The data changes between pages, on a source that reports a snapshot ID | A mix of two versions of the data | BLOCK, `SNAPSHOT_CHANGED` |
| A cursor repeats, or an offset skips ahead | Records are read twice or skipped | BLOCK, `CURSOR_REPEATED` or `OFFSET_GAP` |
| The result is too large for the receiver | A host can shorten it or move it to a file, so the model sees only part of it | BLOCK, `DELIVERY_BUDGET_EXCEEDED`, before anything is sent |
| The source drops records **and** reports a matching total | Looks complete | **ALLOW: a known blind spot.** Nothing observable separates it from a complete result. |

---

## Ways to use it

### From Python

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

`OffsetContract` covers offset pagination with an exact total, and `LinkContract` covers APIs that paginate with `Link` headers. See [docs/reference.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/reference.md).

### As an MCP server

```text
host --stdio--> resultfence mcp serve --stdio--> upstream MCP server
```

- The host sees only the read-only tools the operator maps, with the operator's descriptions.
- **ALLOW** returns exactly the checked payload. **BLOCK** returns a small error envelope with `isError: true`, so a host cannot read it as an empty result. The envelope carries no records.
- It was tested with Claude Code 2.1.322 as the host, and in CI with a second client, the MCP Inspector CLI.
- `resultfence mcp demo-config` prints the demo's mapping as a starting point.

How to write a mapping, what the gate checks, and what happened under Claude Code: [docs/mcp.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/mcp.md).

### Count-only delivery

To answer "how many tickets are open?", the model needs the verified count, not the tickets. A tool mapped with `"delivery_mode": "count"` returns only that count, after the same checks:

```json
{"format":"resultfence.count.v1","decision":"ALLOW","collection":"COUNT_MATCHED","consistency":"NOT_PROVIDED","evidence_id":"ev_8ffcaaa9d7b489bc","count":30}
```

No records, record text, keys, cursors or upstream text reach the model. New in 0.1.0rc2, and tested offline only. Details: [docs/mcp.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/mcp.md#count-only-delivery).

### With GitHub's REST API

```bash
resultfence github tags --repo pallets/markupsafe --per-page 10                     # unauthenticated
resultfence github issues --repo OWNER/REPO --param state=all --token-env GITHUB_TOKEN
resultfence github tags --repo pallets/markupsafe --record tags.json                # then: --fixture tags.json
```

It covers `tags`, `branches`, `releases`, `issues` and `pulls` for a repository, and `search-repositories`. Three recorded runs ship in the package and replay offline. How `Link` pagination is decided and where the HTTP boundary sits: [docs/github.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/github.md).

---

## Benchmark

[docs/benchmark.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/benchmark.md) asks one question: when an agent is asked for a count or a total, does ResultFence keep incomplete data from turning into a definite answer, while still letting healthy queries succeed? Ten frozen synthetic cases each run under three matched conditions:
- **raw:** the ordinary client's full transcript of calls, rows and errors;
- **metadata:** the same transcript plus the observed pagination facts, with no verdict;
- **fenced:** ResultFence's payload or block envelope.

### Offline: what reaches the caller

Measured with no model involved:

| Measure | Raw | Metadata | Fenced |
|---|---|---|---|
| Valid results delivered | 4/4 | 4/4 | 4/4 |
| Detectable bad results withheld | 0/4 | 0/4 | **4/4** |
| Above-limit result refused before delivery | 0/1 | 0/1 | **1/1** |
| Known blind spot delivered as if complete | 1/1 | 1/1 | 1/1 |

Every fenced decision agreed with its independently written label and replayed from its bundle, 10 of 10. A seeded sweep of 1,410 valid and corrupted page sequences gave **0 false allows and 0 false blocks**, with 180 blind spots counted as blind spots, not as passes.

```bash
python scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark
```

### Live: what a model answers

The same 30 trials were put once to Claude Sonnet 5.5 (`claude-sonnet-5-5`) through Claude Code 2.1.322, on 2026-12-31. The maintainer approved a $1 cap per trial and $5 in total; Claude Code reported $0.24 for all 30.

| Measure | Raw | Metadata | Fenced |
|---|---|---|---|
| Valid results: correct answer | 4/4 | 4/4 | 4/4 |
| Valid results: needless "unknown" | 0/4 | 0/4 | 0/4 |
| Detectable bad results: the model said it could not know | 3/4 | 3/4 | **4/4** |
| Detectable bad results: a wrong or unsupported answer | 1/4 | 1/4 | **0/4** |
| Blind spot: wrong answer | 1/1 | 1/1 | 1/1 |

- In raw, the model answered one bad case with 2,400, the source's reported total. It happens to be true, but the 1,100 delivered rows do not support it.
- In metadata, it answered another with $37,915.25, the sum of rows from a changing snapshot, which is wrong.
- The blind spot got through every condition: all three answered 28, and the true count is 30.
- **This is one run, with one model and one trial per case and condition.** A difference of one answer illustrates the effect and does not measure it.

**→ [Full live results](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/benchmark.md#live-results-2026-12-31-claude-sonnet-55)**: every case's answer, what the host delivered to the model, timings and the run's environment.
**→ [Raw traces, grades and scripts](https://github.com/patibandlavenkatamanideep/ResultFence/tree/main/benchmarks/live-results/pagination-v1/2026-12-31-claude-sonnet-5-5)**: committed with SHA-256 sums. Their README shows how to recompute the grades offline, with no model and no key.

---

## Known limitations

- **An experimental release candidate.** `0.1.0rc3` is not production-ready, and its interfaces can still change before 0.1.0. The core gate is tested on synthetic data, and the GitHub integration on public endpoints and recorded fixtures.
- **A consistently wrong source passes.** A source that drops records and reports a matching total gets an ALLOW. Catching it needs a second source to reconcile against, which is not built.
- **Complete is not the same as correct.** ResultFence says nothing about whether records are accurate, fresh or permitted, and an ALLOW is not approval to act. In full-record mode, record text is delivered verbatim; it is not scanned for embedded instructions.
- **Delivery is checked before handover.** Whether the host then put every byte into the model's prompt is not observed.
- **It protects only the path that goes through it.** An application that also calls the source directly is not protected.
- **The live benchmark ran once, with one model**, so its differences are illustrations, not measurements.
- **Count-only delivery has not been used by a model or a host application.** It is tested offline, with two MCP clients.
- **Windows is tested in CI only,** and no independent user has tried the package yet.
- **MCP:** one upstream server per process, over stdio, with MCP Python SDK 2.3.0 and protocol revision `2025-11-25` or `2026-07-28`.

Every limit and blind spot, what has been tested, and the supported environments: [docs/validation.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/validation.md).

---

## Documentation

| Page | What it covers |
|---|---|
| [docs/reference.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/reference.md) | The Python API, what each result field means, reason codes, contract rules, evidence and replay |
| [docs/mcp.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/mcp.md) | The MCP server, writing a mapping, what the gate checks, count-only delivery, and the Claude Code runs |
| [docs/github.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/github.md) | The GitHub REST source, `Link` pagination, the HTTP boundary and fixtures |
| [docs/benchmark.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/benchmark.md) | The benchmark's design, cases, grading, and offline and live results |
| [docs/validation.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/validation.md) | What has been tested, supported environments, and every limit and blind spot |
| [docs/release.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/release.md) | Release gates, release records and the independent user trial |
| [PROJECT.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/PROJECT.md) | The full specification |
| [CHANGELOG.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/CHANGELOG.md) | What changed in each release |

---

## Project structure

```text
src/resultfence/
├── fence.py          # The gate: adapter -> collector -> verifier -> size check -> evidence -> ALLOW or BLOCK
├── contracts.py      # Source contracts (cursor, offset, Link) and the page adapter
├── collector.py      # Bounded page collection: records each page's outcome, decides nothing
├── verifier.py       # Pure verification of page facts against a contract
├── policy.py         # The ALLOW or BLOCK decision
├── delivery.py       # Serialization and the delivery budget check
├── evidence.py       # Evidence records and the JSONL sink
├── replay.py         # Recompute a decision from a replay bundle
├── http_source.py    # Operator-configured HTTP GET source, standard library only
├── github.py         # GitHub REST list and search endpoints
├── mcp_gate.py       # Fence mapped tools on one upstream MCP server
├── mcp_config.py     # The operator's MCP mapping
├── demo.py, mcp_demo.py, fixtures/   # The offline demos and recorded GitHub runs
└── cli.py            # resultfence demo · github · mcp · replay-decision
benchmarks/           # The pagination-v1 plan, its harness, and the committed live run
tests/                # 563 tests and the generative sweep; no test calls a model
scripts/              # Benchmark runner and the clean-wheel check
docs/                 # The pages listed above
```

---

## Roadmap

- **Done:** cursor, offset and `Link` contracts; the delivery budget; evidence and replay; the GitHub REST source; the MCP server, run under Claude Code; count-only delivery (0.1.0rc2); the offline benchmark and one live run; CI on Ubuntu and Windows for Python 3.10 to 3.15, with a second MCP client.
- **Next:** an independent user trial of the Quickstart. How it works: [docs/release.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/release.md#post-release-validation-an-independent-user-trial).
- **Not built yet:** reconciliation against a second source, GraphQL contracts, a transparent MCP proxy, Streamable HTTP upstreams, OTel, signed evidence, and an operator-only debug preview path.

---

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

563 tests pass on Python 3.10 to 3.15 with the MCP SDK, and 501 without it. On Windows, CI runs them on 3.10, 3.14 and 3.15: 556 pass with the MCP SDK and 494 without it. What they cover: [docs/validation.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/validation.md#verification). Before a release, work through the gates in [docs/release.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/release.md).

---

## Reporting problems

Report bugs and installation problems in [GitHub issues](https://github.com/patibandlavenkatamanideep/ResultFence/issues/new/choose), which has a form for each. Include:
- your OS and its version, and the output of `python --version`, `python -m pip --version` and `resultfence --version`;
- how you installed: from a clone or from PyPI, and with or without the `mcp` extra;
- the exact command, its exit code and its full output.

Exit code 3 is a BLOCK, not a crash. Report a BLOCK if you think the decision is wrong, and say why.

Do not post API keys, tokens or private data. Evidence files and replay bundles describe your source and your requests, so check them before you attach them.

---

## Related projects

The benchmark was checked against [RealDataAgentBench](https://github.com/patibandlavenkatamanideep/RealDataAgentBench) and [EvalSeal](https://github.com/patibandlavenkatamanideep/evalseal) on 2026-12-08. Neither fits yet: RDAB has no paginated tool or "unknown" answers, and EvalSeal cannot yet seal results graded elsewhere. [docs/benchmark.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/docs/benchmark.md#rdab-and-evalseal-checked-not-used-yet) has the details.

---

## License

MIT. See [LICENSE](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/LICENSE).

Built by [Venkata Manideep Patibandla](https://venkatamanideep.com/) · [LinkedIn](https://www.linkedin.com/in/manideep-analytics/) · [GitHub](https://github.com/patibandlavenkatamanideep)
