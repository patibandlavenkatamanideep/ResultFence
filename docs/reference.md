# Python API, decision model, evidence and replay

How to call ResultFence from Python, what each field of a result means, and what the evidence record and replay bundle hold. Back to the [README](../README.md).

## Using it from Python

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

**Contract rules.** `has_more` must be a real boolean on every page. A page with more results must advance to a cursor that has not been requested before. A terminal page must not advertise a cursor. An offset run starts at the declared origin, advances without gaps, and stops only when coverage reaches a stable, exact total. An explicit incomplete flag overrides count agreement. Duplicate and invalid keys block; they are never deduplicated into an apparent match. A single empty terminal page establishes zero results. An empty page that claims more results is refused. A `Link` run follows the rules in [A real source: GitHub REST](github.md).

## Evidence and replay

Every decision is written to the evidence sink before any data is released. If the write fails, the result becomes an `EVIDENCE_WRITE_FAILED` block that carries no evidence ID. The record holds the evidence and call IDs, a keyed (HMAC) scope ID, contract and policy versions, page and attempt summaries, expected, observed and distinct counts, every check as `PASS`, `FAIL`, `UNKNOWN` or `NOT_APPLICABLE`, the reasons, the delivery mode, the byte count, the elapsed time, and a list of what was not observed. It never holds raw rows, record keys, cursors, query values, credentials, response bodies or exception messages. A payload digest is added only with `integrity_mode=True`. `JsonlEvidenceSink` appends and fsyncs each record, refuses oversized records, and rotates the file at a size cap. It supports a single writer and makes no multi-process durability claim.

`resultfence replay-decision BUNDLE` recomputes the verdict from a versioned bundle of normalized facts. In a bundle, keys, cursors and snapshots become ordinal identities (`k1`, `c1`, `s1`) that preserve equality, so no raw value is kept. Exit codes are `0` when the recomputed decision agrees (a reproduced BLOCK counts as agreement), `4` on a mismatch, and `5` for invalid, unsupported or insufficient input, such as an evidence record, which is a summary and not replayable. Replay shows that the decision follows from the recorded facts. It does not show that the facts are true or who produced the bundle. A full-record bundle records the payload's byte count, because the records themselves are not kept. A count-only bundle lets replay rebuild the response itself (see [Count-only delivery](mcp.md#count-only-delivery)).
