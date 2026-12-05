# ResultFence — project review and build spec

**Owner:** Venkata Manideep Patibandla  
**Status:** Proposed architecture and acceptance criteria. The review is of the supplied brief; it does not certify a starter implementation.  
**Audience:** A maintainer or coding agent starting work on a clean checkout.  
**Start here:** Build the invoice example and its tests before building the MCP proxy.

## 1. Review and decision

**Build it.** The invoice example captures a real failure mode: a successful tool response can contain only part of the data a downstream decision requires. The useful product is a deterministic decision about **whether a specific set of results may be used**, with an explanation and a recovery path. Pagination is a dependency of that product; a loop that fetches the next page is not the differentiator.

The original brief gets several things right: it separates collection from delivery, keeps policy outside the model, proposes evidence for every decision, and tests false allows as well as false blocks. It also gives ResultFence a distinct role alongside your other projects. ResultFence controls which results enter an agent workflow. RelayOps controls actions. MemoryOps controls retained context. EvalSeal records what an evaluation ran and verified.

| Gap in the original brief | Change adopted here |
|---|---|
| “Complete” conflates exhaustion, count agreement, point-in-time consistency, and complete delivery | Report each separately. Allow under a named policy and at a named boundary. |
| Exact counts and clean cursors can still describe an inconsistent or wrong result set | Bind the fetch to one query scope, check snapshot continuity when supported, and record unknowns. Equal totals do not prove source truth. |
| “Delivery truncated” combines an anticipated size limit and an observed mismatch | Give them different reason codes. A preflight size check cannot prove that a host preserved the result. |
| The proxy assumes a tool already accepts an accessible cursor and exposes terminal metadata | Start with a configured wrapper around a known tool contract. An opaque or internally capped tool cannot be made verifiable by a generic proxy. |
| Evidence promises exact replay while keeping mostly counts and digests | Keep a privacy-minimized decision record and a separately defined normalized replay input. Name what each one can verify. |
| A fallback content hash stands in for business identity | Require an explicit stable key when a policy claims unique-row coverage. Do not silently use row hashes as IDs. |
| Debug output still passes partial records to the model | Keep debug previews outside the production tool channel. A blocked envelope never contains partial records. |
| Too many integrations and external adoption goals are on the MVP critical path | Ship one real working path first. Expand after learning from it; adoption and upstream merges are separate measures. |

## 2. Product promise and limits

> ResultFence gates paginated, read-only tool results against a declared source contract and an explicit delivery policy. It reports the evidence for release or the reason the result was withheld.

- The guarantee applies only at the instrumented boundary. The wrapper must be the only path from a protected tool to the application's decision logic. A model or application calling the upstream tool separately is outside it.
- The claim is scoped to one authorized query: source, tenant or principal scope, filters, sort, and continuation state. Results can be complete for the caller's permissions and still insufficient for a business question.
- A self-consistent source can omit records without admitting it. Matching a reported count is not independent reconciliation. Pagination without a snapshot does not prove a point-in-time view, even with stable ordering and no duplicate keys.
- Completeness is not semantic validity, freshness, entitlement, correctness of a ranking, or approval to act. No LLM is part of the gate. Domain field validation and second-source reconciliation are follow-ups.
- Reaching a tool host with intact bytes does not prove that the host put all those bytes in a model prompt. State the last boundary observed.

## 3. MVP: one thin, runnable path

A synthetic billing source holds 2,400 unpaid invoices across 24 pages of 100. Compare an ordinary one-call client with a fenced read-only wrapper. Show three variants:

1. **Healthy:** the wrapper follows all pages. The declared exact total and distinct invoice IDs agree; a stable simulator snapshot is observed. The application receives the complete serialized payload within its budget and can run the unchanged aggregation.
2. **Interrupted:** after 11 successful pages, a deterministic test fault makes page 12 fail. The application gets a BLOCK envelope, with no invoice rows. Evidence shows 1,100 observed of 2,400 expected, the failed page, and a recovery hint.
3. **Cannot fit:** all 2,400 invoices are collected, but a configured payload cap would be exceeded. Evidence says collection succeeded and delivery was refused; records never enter the application. Do not call this case observed truncation.

Include a clean empty result as an acceptance case. Use static fixtures or a deterministic injected fetch callable first; no hosted API, model key, customer data or paid call is needed. Implement the Python wrapper, cursor and offset adapters, CLI demo, and offline decision replay. Defer MCP, production HTTP collection, OTel and model benchmarks out of this first change.

## 4. Contracts and decision model

Return a typed decision with independent fields. These names are the target v0.1 API; document a migration if the starter already exports different public names.

| Field | Values | What it says |
|---|---|---|
| `collection` | `COUNT_MATCHED`, `EXHAUSTED`, `PARTIAL`, `UNVERIFIABLE` | Exact count and terminal signal agree; terminal signal alone; known incompleteness; or insufficient/contradictory metadata. |
| `consistency` | `SNAPSHOT_VERIFIED`, `NOT_PROVIDED`, `CHANGED`, `UNKNOWN` | Whether a contract-defined snapshot was consistently observed. A token by itself is not proof unless the contract defines its meaning. |
| `delivery` | `FITS_BUDGET`, `HANDOFF_VERIFIED`, `OVER_BUDGET`, `HANDOFF_MISMATCH`, `NOT_CHECKED` | Preflight checks of actual serialized bytes versus observations at an instrumented consumer. |
| `decision` | `ALLOW`, `BLOCK` | Whether the configured policy allows application use at this boundary. |

**Default policy.** Allow only a clean count match or supported exhaustion with a successful check of the serialized payload against the configured budget. A detected snapshot change always blocks; a missing snapshot remains an explicit unknown unless snapshot evidence is required. `require_total`, `require_snapshot`, and, in a receiving integration, `require_handoff` tighten requirements monotonically. If a requested assurance is unavailable, block. Do not quietly fall back to a weaker check. Unsupported tools are rejected by a protected integration unless the application deliberately configures a separate ungated route. Do not describe the entire application as protected if such a route exists.

**Blocked output.** Return `decision`, collection and delivery states, reason codes, bounded counts if safe to expose, one short explanation, recovery hints and an evidence ID when persisted. There are no raw records, cursors, URLs, tracebacks, or remote response bodies in this envelope. Debug previews require a separate operator-only path; they are not an override on the fenced tool. Human follow-up can be a recovery hint now. Outbound notifications and automatic escalation are deferred.

### Pagination contract

An adapter must define where items and control metadata come from, how the request advances, what termination means, what key is stable, whether totals are exact versus estimated, and whether a snapshot is usable. This is configured by the application, not inferred from untrusted tool text. Validate structure and types for the items container, keys, counts, continuation and completeness flags. Full domain record validation is separate.

| Style | Rules for the first implementation |
|---|---|
| Cursor + explicit boolean | Require `has_more` with a real boolean on each page. A true value requires a valid advancing cursor; a false value must not advertise continuation under this contract. Mark malformed, repeated, and contradictory state distinctly. |
| Cursor with documented sentinel | May be added as a separate profile when the contract explicitly defines null or omission as terminal. Never generalize a missing field into “finished” across profiles. A source can derive its cursor from the last record ID; it need not return a `next_cursor` field. |
| Offset + exact total | Start at the declared origin, normally zero. Enforce the adapter's requested/returned positions and advancement rule without gaps. Require a nonnegative exact in-scope total, stable across pages. Stop only when the expected coverage and distinct count equal it. An approximate or capped total does not qualify. |
| HTTP Link / GraphQL | Deferred. Give each an explicit continuation and incomplete-result contract. For GraphQL evaluate errors on the relevant path even if HTTP status is 200. A search endpoint that reports partial results or a cap is not complete merely because its pages end. |

An explicit cap or incomplete flag wins over count agreement and terminal signals. Reject missing or invalid keys and duplicates within or across pages for unique-row contracts; do not deduplicate into an apparent match. A healthy single empty terminal page can establish zero results for the scope. An empty nonterminal page is refused in the MVP profiles; add a separate documented policy and tests for providers that legitimately allow it. No continuation is invented from page size.

### Assumptions to document

- **Scope binding:** generate subsequent request parameters from immutable approved query state plus continuation; compare supplied snapshot/scope metadata when available. Do not let continuation change the authorization or query scope. Evidence records a redacted or keyed scope identifier rather than credentials or original query values.
- **Limits:** bound pages, records, attempts, elapsed time and serialized payload bytes. Suggested demo defaults: 32 pages, 3,000 records, 2 attempts per page, 10 seconds, 1 MiB output; override with validated configuration. Exactly reaching a limit on a verified terminal page may succeed; needing one more page cannot. Count bytes on the UTF-8 payload the adapter actually passes, including the envelope. Token estimation may be advisory later; unknown host limits stay unknown.
- **Retries:** only for explicitly read-only, retryable fetches, with bounded delay and a shared deadline. Do not retry malformed pages or authorization errors. Never append the same logical page twice. A timeout passed to a callback is cooperative; a callback that ignores it is outside the bounded collector guarantee. Do not claim preemptive deadlines for arbitrary Python code.
- **Errors:** distinguish fetch failure, read/decode failure, invalid JSON, invalid pagination metadata, and explicit source incompleteness. Relate any HTTP length comparison to the bytes it actually describes when HTTP support lands. A parse error alone does not diagnose a truncated body.
- **Keys:** require configured, nonempty keys of the contract's supported type; no fallback that equates identical content with entity identity. Normalized comparison must not merge distinct IDs accidentally.

## 5. Architecture and evidence

`protected adapter → bounded collector → pure verifier → serializer + size policy → evidence sink → ALLOW payload or BLOCK envelope`

- **Collector:** acquires pages under explicit limits and records the ordered outcomes. It does not decide completeness.
- **Adapter:** validates and normalizes each page into facts, including distinct metadata for absent versus explicitly null where the contract needs it.
- **Verifier/policy:** pure functions over normalized facts, the contract and explicit policy; no clock, network, agent, or sink inside them. Return named check states (`PASS`, `FAIL`, `UNKNOWN`, `NOT_APPLICABLE`), reason codes and decision inputs.
- **Gate:** checks the exact bytes from the final serializer and exposes only the payload that was checked. The protected application receives an allow payload or a block envelope, with no alternate success return path. With `require_handoff`, the producer's passing check is provisional; the instrumented recipient compares the bound bytes or manifest before exposing records and owns the final decision. A mismatch reports `HANDOFF_MISMATCH`.
- **Evidence:** record a run-local evidence ID, schema and verifier versions, adapter contract and policy ID/version, scoped call ID, page/attempt counts and sanitized status summaries, expected/observed/distinct counts, consistency and delivery status, byte count, checks, disposition, stable error codes, elapsed time, and what was not observed. Store payload digests only in the explicitly opted-in integrity mode. Avoid retaining raw rows, opaque cursors, IDs, credentials, response bodies, or signed URLs in ordinary logs. Treat hashes and correlation identifiers as sensitive if they may reveal low-entropy values. Limit record size and define retention for file sinks.
- **Sink failure:** strict ALLOW requires successful recording. If a required write fails, withhold data and return an explicit `EVIDENCE_WRITE_FAILED` infrastructure block with no claim that a receipt exists. Test this separately. In-memory sinks are for tests; the first persistent JSONL sink supports a single writer and must not claim multi-process durability.
- **Replay:** `resultfence replay-decision PATH` recomputes verdict and policy from a versioned normalized bundle and reports differences. A production summary without enough inputs is explicitly non-replayable. Synthetic demo bundles can retain synthetic keys, normalized cursor identities, metadata and order to reproduce uniqueness and continuity checks. A payload hash, where enabled, verifies bytes supplied to the checker, not the truth of skipped pages or who created the bundle. Signatures and independently trusted evidence are deferred; avoid calling summary replay “proof.”

Minimum stable reason codes: `PAGE_FETCH_FAILED`, `PAGE_BODY_INVALID`, `METADATA_MISSING`, `METADATA_CONFLICT`, `CURSOR_REPEATED`, `OFFSET_GAP`, `KEY_INVALID`, `DUPLICATE_KEYS`, `TOTAL_CHANGED`, `COUNT_MISMATCH`, `SNAPSHOT_CHANGED`, `SOURCE_INCOMPLETE`, `EMPTY_PAGE_WITH_MORE`, `LIMIT_EXCEEDED`, `POLICY_ASSURANCE_UNAVAILABLE`, `DELIVERY_BUDGET_EXCEEDED`, `HANDOFF_MISMATCH`, `EVIDENCE_WRITE_FAILED`. Preserve the distinction between not observed and observed to fail. Include the specific limit in evidence rather than overloading a page-limit error for every budget.

## 6. Implementation and acceptance

Start with `PROJECT.md` (this file), a short README, `pyproject.toml`, a `src/resultfence` package and targeted pytest coverage. Reuse a starter's layout if it exists. Keep modules small and purposeful: `contracts`, `collector`, `verifier`, `policy`, `delivery`, `evidence`, and `cli` can begin flat. Keep transport behind an injected callable. No credentials, paid calls, network, GitHub account, or separate service should be needed to run the default suite.

For `demo`, use exit `0` for ALLOW, `3` for a deliberate BLOCK, and `1` for usage-independent runtime errors outside the simulated result. For `replay-decision`, exit `0` only when the recomputed decision agrees with the recorded one; a reproduced BLOCK can therefore be a successful replay. Report invalid, unsupported, or insufficient replay input separately from a decision mismatch.

| Check to exercise | Required observation |
|---|---|
| Healthy 24-page invoice run and empty terminal set | Expected distinct counts, valid ALLOW, recorded evidence, exact budget check. |
| Cursor without total; strict total required | Same observations yield ALLOW under exhaustion policy and BLOCK under total-required policy. |
| Cursor without snapshot; snapshot required | Snapshot status stays unknown/not provided; stronger policy blocks. |
| First, middle, final page failure | No payload; correct page and attempts; never transformed into a clean empty set. |
| Repeated cursor, nonadvancing offset, gap, duplicate/missing keys | No ALLOW based on superficial total equality. Preserve checked outcomes. |
| Missing/conflicting terminal or total metadata; totals changing | BLOCK, with a diagnostic distinct from a healthy empty response. |
| Changing/missing snapshot halfway, explicit upstream incomplete flag | No point-in-time or completeness claim stronger than the evidence. |
| Exactly at cap and one over, including multibyte UTF-8 | Check actual emitted representation before exposure. Stable diagnostic for refusal. |
| Finite retry paths and evidence sink failure | No duplicated page or successful delivery without required evidence. |
| Fully self-consistent synthetic omission, without any observable signal | Document the allowed result under the declared contract. Count it as a blind spot when compared with ground truth, not as a passing detection. |

Use independently authored expected outcomes and a small generative sweep over valid and invalid page sequences. Protect against both false allows and false blocks. For detectable corruption within supported contracts, every test must make the intended decision. Report counts for each class, including undetectable cases, not a blanket “zero false allows” claim. A packaging check should create a clean environment, install the built wheel, and run the offline demo without relying on repo-relative source imports.

### Recommended order

1. **First commit range:** inspect starter if present; record differences, make the two core paths testable, implement default allow/block, add actual payload sizing and JSONL evidence, and document exact commands (for example `resultfence demo --scenario healthy|page-failure|over-budget`). Prove the three scenarios from the same package users will install. Capture a 10–15 second README demo from genuine output, with a text equivalent.
2. **First external integration:** run a documented GitHub REST list endpoint or another authorized read-only source with explicit continuation semantics. Record a small permitted fixture offline. Prefer one real source over several simulated wrappers. HTTP configuration belongs to the operator. Scope destinations and credentials to configured sources, bound reads and retries, and revalidate continuation/redirect policy before sending credentials. Distinguish server caps and incomplete flags from successful exhaustion.
3. **First MCP integration:** implement one explicitly mapped read-only tool with known input continuation and result metadata. Use a pinned protocol and SDK and demonstrate one named host path. Validate structured output and documented errors without automatically repeating unknown or side-effectful tools. Return a small block envelope on failure. A transparent proxy and other frameworks are stretch work, not a v0.1 assumption.
4. **Benchmark after the deterministic gate works:** begin with 8–12 frozen tasks and one model if authorized. Use the same tasks, source snapshots, injected failures, budget and model configuration across raw, metadata-visible, and fenced conditions. Measure correct answers, wrong definitive answers, warranted abstention, recovery, and verifier overhead separately from extra fetch latency/cost. Record seeds where available, raw counts, and the cases each mode cannot resolve. Expand only if the initial experiment is informative. Use RDAB and EvalSeal if they fit the actual interfaces; keep raw traces and a reproducible runner even if signing is deferred.
5. **Release candidate:** publish verified install and limits only after the tool actually works outside the demo. Have a second engineer try the quickstart or an authorized integration and document where it failed. External adoption, upstream issues, PR merges and outreach are validation or distribution goals, not prerequisites to the first working build.

## 7. Coding-agent kickoff

> Build ResultFence v0.1 described in this spec. Inspect repository instructions and the starter, if present. List what already works and what has no implementation. Start with source contracts and tests for a healthy invoice collection and a failed middle page. Then implement cursor/offset collection, the pure decision logic, final bytes check, evidence, and the three-scenario CLI. Preserve working starter code. Use synthetic fixtures and the offline unit and clean-wheel checks in this document. End with working commands, observed test results, a concise before/after demo, and the known blind spots. Do not add a live provider, model call, MCP proxy or hosted service to the MVP. No publishing, external outreach, or repository pushes are part of this kickoff.

## References and protocol scope

- [MCP 2025-11-25 pagination](https://modelcontextprotocol.io/specification/2025-11-25/server/utilities/pagination) and [tool calls](https://modelcontextprotocol.io/specification/2025-11-25/server/tools): the generic list-pagination utility applies to discovery/list operations; a tool's own application paging behavior depends on its contract. Re-check the negotiated revision before implementing the integration.
- [Stripe pagination](https://docs.stripe.com/api/pagination): the list cursor can be an object ID, so a returned cursor field is not a universal requirement.
- [GitHub REST pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api) and [search limits and incomplete results](https://docs.github.com/en/rest/search/search): continuation and completeness are separate concerns; use endpoint-specific rules.

**Portfolio demo:** Show the same aggregation request against a healthy and a partially fetched dataset, then inspect why the second path withheld the result. Report only measured outcomes and describe the source and host boundary in the clip.
