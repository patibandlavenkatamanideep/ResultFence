# ResultFence

ResultFence gates paginated, read-only tool results against a declared source contract and an explicit delivery policy. It releases a result set only when the evidence shows it is complete under that contract and fits the delivery budget. Otherwise it withholds every record and returns the reason.

A tool call can succeed and still return only part of what a decision needs. ResultFence makes that a deterministic, explained `ALLOW` or `BLOCK` at the boundary between the tool and your application. No LLM is part of the gate.

**Status:** `0.1.0.dev0`, pre-release. Runs on synthetic data only; not production-ready. See [PROJECT.md](PROJECT.md) for the full spec and [Limits and blind spots](#limits-and-blind-spots) below.

## Quickstart

Requires Python 3.10+ and has no runtime dependencies. Everything below is offline: no network, model key or customer data.

```bash
pip install -e '.[test]'          # or: uv pip install -e '.[test]'
resultfence demo --scenario healthy        # exit 0: ALLOW
resultfence demo --scenario page-failure   # exit 3: BLOCK, page 12 fails
resultfence demo --scenario over-budget    # exit 3: BLOCK, payload over budget
resultfence demo --scenario empty          # exit 0: ALLOW, a clean empty result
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

**Reason codes.** The spec's minimum set: `PAGE_FETCH_FAILED` `PAGE_BODY_INVALID` `METADATA_MISSING` `METADATA_CONFLICT` `CURSOR_REPEATED` `OFFSET_GAP` `KEY_INVALID` `DUPLICATE_KEYS` `TOTAL_CHANGED` `COUNT_MISMATCH` `SNAPSHOT_CHANGED` `SOURCE_INCOMPLETE` `EMPTY_PAGE_WITH_MORE` `LIMIT_EXCEEDED` `POLICY_ASSURANCE_UNAVAILABLE` `DELIVERY_BUDGET_EXCEEDED` `HANDOFF_MISMATCH` `EVIDENCE_WRITE_FAILED`. Five more keep distinct failures distinct: `PAGE_DECODE_FAILED` and `PAGE_JSON_INVALID` (not UTF-8; not valid JSON), `METADATA_INVALID` (present but malformed, as opposed to missing), `OFFSET_NOT_ADVANCING`, and `TOTAL_NOT_EXACT`.

**Contract rules.** `has_more` must be a real boolean on every page. A page with more results must advance to a cursor that has not been requested before. A terminal page must not advertise a cursor. An offset run starts at the declared origin, advances without gaps, and stops only when coverage reaches a stable, exact total. An explicit incomplete flag overrides count agreement. Duplicate and invalid keys block; they are never deduplicated into an apparent match. A single empty terminal page establishes zero results. An empty page that claims more results is refused.

## Evidence and replay

Every decision is written to the evidence sink before any data is released. If the write fails, the result becomes an `EVIDENCE_WRITE_FAILED` block that carries no evidence ID. The record holds the evidence and call IDs, a keyed (HMAC) scope ID, contract and policy versions, page and attempt summaries, expected, observed and distinct counts, every check as `PASS`, `FAIL`, `UNKNOWN` or `NOT_APPLICABLE`, the reasons, the byte count, the elapsed time, and a list of what was not observed. It never holds raw rows, record keys, cursors, query values, credentials, response bodies or exception messages. A payload digest is added only with `integrity_mode=True`. `JsonlEvidenceSink` appends and fsyncs each record, refuses oversized records, and rotates the file at a size cap. It supports a single writer and makes no multi-process durability claim.

`resultfence replay-decision BUNDLE` recomputes the verdict from a versioned bundle of normalized facts. In a bundle, keys, cursors and snapshots become ordinal identities (`k1`, `c1`, `s1`) that preserve equality, so no raw value is kept. Exit codes are `0` when the recomputed decision agrees (a reproduced BLOCK counts as agreement), `4` on a mismatch, and `5` for invalid, unsupported or insufficient input, such as an evidence record, which is a summary and not replayable. Replay shows that the decision follows from the recorded facts. It does not show that the facts are true or who produced the bundle.

## Verification

- **182 tests** cover every acceptance case in the spec. They pass on Python 3.10, 3.11 and 3.13.
- **Generative sweep** (`python tests/sweep.py`, seeded): 930 random valid and corrupted page sequences, 31 classes across cursor and offset contracts, each with a hand-written expected decision. Results: **0 false allows, 0 false blocks**, 150 correct allows, 690 correct blocks. **90 blind spots** are counted as such, not as passes: these are the self-consistent faults below, where an ALLOW is correct under the contract but wrong against ground truth.
- **Clean-wheel check** (`scripts/check_wheel.sh [python]`): builds the wheel, installs it into a fresh venv outside the repo, and runs every demo scenario and a replay from there. Passes on Python 3.11 and 3.14.

## Limits and blind spots

- **Self-consistent omission is not detectable.** A source that drops records and reports a matching total, or that ends early with a clean terminal page and no total, gets an ALLOW. Equal totals do not prove source truth. Reconciliation against a second source is a follow-up.
- **The guarantee holds only at the wrapper.** It holds only if ResultFence is the only path from the source to your decision logic. An application that also calls the source directly is not protected.
- **No point-in-time claim without a snapshot.** Without a snapshot defined by the contract, stable ordering and unique keys do not prove a point-in-time view.
- **Delivery is a preflight check.** It measures the bytes handed over. Whether a host then put all of them into a model prompt is not observed.
- **Deadlines are cooperative.** A callback that ignores its timeout is outside the time bound. Its late page is still refused.
- **Completeness is not validity.** It says nothing about semantic validity, freshness, entitlement or ranking correctness, and it is not approval to act.

Not in v0.1: HTTP Link and GraphQL contracts, a live HTTP or GitHub REST source, the MCP integration, model benchmarks, OTel, signed evidence, and an operator-only debug preview path.

## Development

```bash
python -m pytest              # unit, acceptance and sweep tests
python tests/sweep.py         # sweep table by class
scripts/check_wheel.sh        # clean-environment install check
```

## License

MIT. See [LICENSE](LICENSE).
