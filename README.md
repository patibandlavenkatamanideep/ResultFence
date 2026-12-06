# ResultFence

ResultFence gates paginated, read-only tool results against a declared source contract and an explicit delivery policy. It releases a result set only when the evidence shows it is complete under that contract and fits the delivery budget. Otherwise it withholds every record and returns the reason.

A tool call can succeed and still return only part of what a decision needs. ResultFence makes that a deterministic, explained `ALLOW` or `BLOCK` at the boundary between the tool and your application. No LLM is part of the gate.

**Status:** `0.1.0.dev0`, pre-release, not production-ready. The core gate is tested on synthetic data. The first external integration reads public GitHub REST list and search endpoints, live or from small recorded fixtures. See [PROJECT.md](PROJECT.md) for the full spec and [Limits and blind spots](#limits-and-blind-spots) below.

## Quickstart

Requires Python 3.10+ and has no runtime dependencies. Everything below is offline: no network, model key or customer data.

```bash
pip install -e '.[test]'          # or: uv pip install -e '.[test]'
resultfence demo --scenario healthy        # exit 0: ALLOW
resultfence demo --scenario page-failure   # exit 3: BLOCK, page 12 fails
resultfence demo --scenario over-budget    # exit 3: BLOCK, payload over budget
resultfence demo --scenario empty          # exit 0: ALLOW, a clean empty result
resultfence github --fixture markupsafe-tags        # exit 0: ALLOW, recorded GitHub tags, 4 pages
resultfence github --fixture microsoft-search-cap   # exit 3: BLOCK, search capped at 1,000 results
```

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

Every decision is written to the evidence sink before any data is released. If the write fails, the result becomes an `EVIDENCE_WRITE_FAILED` block that carries no evidence ID. The record holds the evidence and call IDs, a keyed (HMAC) scope ID, contract and policy versions, page and attempt summaries, expected, observed and distinct counts, every check as `PASS`, `FAIL`, `UNKNOWN` or `NOT_APPLICABLE`, the reasons, the byte count, the elapsed time, and a list of what was not observed. It never holds raw rows, record keys, cursors, query values, credentials, response bodies or exception messages. A payload digest is added only with `integrity_mode=True`. `JsonlEvidenceSink` appends and fsyncs each record, refuses oversized records, and rotates the file at a size cap. It supports a single writer and makes no multi-process durability claim.

`resultfence replay-decision BUNDLE` recomputes the verdict from a versioned bundle of normalized facts. In a bundle, keys, cursors and snapshots become ordinal identities (`k1`, `c1`, `s1`) that preserve equality, so no raw value is kept. Exit codes are `0` when the recomputed decision agrees (a reproduced BLOCK counts as agreement), `4` on a mismatch, and `5` for invalid, unsupported or insufficient input, such as an evidence record, which is a summary and not replayable. Replay shows that the decision follows from the recorded facts. It does not show that the facts are true or who produced the bundle.

## Verification

- **319 tests** cover every acceptance case in the spec. They pass on Python 3.10, 3.11 and 3.13. They include:
  - The recorded GitHub pages, replayed as recorded and with faults planted into them.
  - The HTTP source, run against a local server through the real `urllib` transport.
- **Generative sweep** (`python tests/sweep.py`, seeded): 1,410 random valid and corrupted page sequences in 47 classes, across cursor, offset and `Link` contracts. Each class has a hand-written expected decision.
  - **0 false allows, 0 false blocks.**
  - 210 correct allows and 1,020 correct blocks.
  - **180 blind spots**, counted as such and not as passes. These are the self-consistent faults below, where an ALLOW is correct under the contract but wrong against ground truth.
- **Clean-wheel check** (`scripts/check_wheel.sh [python]`): builds the wheel and installs it into a fresh venv outside the repo. From there, with no network, it runs every demo scenario, the three packaged GitHub fixtures and the replay checks. Passes on Python 3.11 and 3.14.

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
- **Delivery is a preflight check.** It measures the bytes handed over. Whether a host then put all of them into a model prompt is not observed.
- **Deadlines are cooperative.** A callback that ignores its timeout is outside the time bound. Its late page is still refused.
- **Completeness is not validity.** It says nothing about semantic validity, freshness, entitlement or ranking correctness, and it is not approval to act.

Not built yet: GraphQL contracts, the MCP integration, model benchmarks, OTel, signed evidence, and an operator-only debug preview path.

## Development

```bash
python -m pytest              # unit, acceptance and sweep tests
python tests/sweep.py         # sweep table by class
scripts/check_wheel.sh        # clean-environment install check
```

## License

MIT. See [LICENSE](LICENSE).
