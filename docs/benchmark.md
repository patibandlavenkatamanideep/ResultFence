# Benchmark pagination-v1

> When an agent is asked for a count or total, does ResultFence keep incomplete data from turning into a definitive answer while still letting healthy queries succeed?

This benchmark has two parts:

- **Offline (measured).** Ten frozen synthetic cases, each run under three matched conditions. It measures collection and simulated delivery only. It needs no network, credentials or model.
- **Live (run once, 2026-12-31).** The same 30 trials put to one model, Claude Sonnet 5.5, through Claude Code 2.1.322, once each. See [Live results](#live-results-2026-12-31-claude-sonnet-55).

The offline numbers say what each condition hands over. They say nothing about what a model would answer. The live run says what one model answered, once per trial. With ten cases, that illustrates the effect and does not measure it.

## Run it

```bash
python scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark
```

The command runs all 30 trials. It needs only the repository's `src`; the MCP SDK is not used. It exits 0 when every fenced decision agrees with its independent label and every decision replays, 1 when one does not, and 2 when the plan is refused.

It writes:

| Path | Contents |
|---|---|
| `trials.jsonl` | One record per trial: code SHA, plan digest, case, condition, fetch attempts, pages, rows, bytes, the simulated delivery outcome, and, for fenced trials, the decision, reasons, counts and evidence ID |
| `report.md` | The matrix, counts with denominators, what each condition delivered, and the fetch-work differences |
| `outputs/<case>-<condition>.txt` | The exact tool result each condition hands over |
| `observations/<case>.json` | The recorded upstream exchanges every condition replays |
| `replay/<case>-fenced.json` | A `resultfence.replay.v1` bundle for each fenced decision |
| `manifest.json` | The sha256 of every file above |
| `timings.md`, `timings.jsonl` | Stage timings. These depend on the machine and are kept out of the deterministic output. |

Everything except the timings is byte-identical from run to run. The clock, timestamps, evidence IDs and scope key are fixed. Pass `--no-timings` to skip the timing pass.

To inspect cases and replay a decision:

```bash
python scripts/run_benchmark.py show --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark C04 C09
resultfence replay-decision /tmp/resultfence-benchmark/replay/C04-fenced.json   # exit 0: AGREE
```

`show ... C02 C04` prints a healthy case and a failed page like this:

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

## Design

### Recorded observations

Each case has a fixture of canonical invoices with integer `amount_cents`, and a fault schedule. The fixture is the truth. The simulator (`benchmarks/harness/upstream.py`) serves the fixture through a cursor-paginated billing API and applies the faults.

Each case's exchanges are recorded once by running the ordinary client against the simulator, then pinned by digest in the plan. All three conditions replay that one recording. Every condition therefore sees the same pages, the same faults on the same attempts, and the same limits:

- page size per case
- at most 32 pages and 3,000 records
- two attempts per page, retrying only the simulator's retryable errors (503 and timeout)
- one delivery limit per case

A request the recording does not hold stops the run with an error, so no condition can quietly fetch something different.

### Three conditions

| Condition | What the tool result holds |
|---|---|
| **raw** | The ordinary client's whole transcript: `{"tool":"list_invoices","calls":[...]}`. Each call has its number, its arguments, and either the source's page body (rows, `has_more`, `next_cursor`, `total_count`, `snapshot`, `incomplete`) or the error the source returned. `isError` is true when the last call failed. Nothing is stripped. |
| **metadata** | The raw transcript byte for byte, plus `"pagination"`: the facts the client observed. These are calls made, pages received, failed calls, records received, the distinct `total_count`, `snapshot` and `incomplete` values seen, the last page received, whether a page with `has_more=false` arrived, and why the client stopped. It adds no ALLOW or BLOCK, no judgment and no ground truth. |
| **fenced** | The real `ResultFence.fetch` with the default policy and serializer. ALLOW returns the `resultfence.payload.v1` payload. BLOCK returns the `resultfence.block.v1` envelope with `isError: true` and no rows. |

The ordinary client follows `next_cursor` until `has_more` is false, a call fails after its retries, or the page budget runs out. The fence collects under the declared contract and may stop earlier. In C06 it halts on the duplicate after two pages, where the ordinary client fetches three. The report lists every such difference with the upstream byte counts.

The one-call demo in `resultfence demo` and `resultfence mcp demo` is a separate thing. In it, an ordinary client reads only page 1. In this benchmark, the ordinary client reads every page it can.

### Collection, delivery and answer

Each trial records three separate things:

- **Collection.** What was fetched: attempts, pages, rows, distinct rows, and why the run stopped.
- **Delivery (simulated).** The tool result's byte count against the case's delivery limit. No host is observed offline. The last boundary observed is the tool result's bytes.
- **Answer.** Not run offline. The report gives "answer from rows", the count or sum of the rows delivered, as a property of the rows only.

### Cases

The cases, fixtures and labels are in `benchmarks/pagination-v1/plan.json`. Each label was written from the fixture and fault schedule, not from ResultFence output, and is never part of a tool result or prompt (a test checks this). `supported_answer` is the answer the delivered evidence supports, or `null` when it supports none.

| Case | What happens | Truth | Supported answer | Expected fence |
|---|---|---|---|---|
| C01 | Healthy: 18 invoices on one page | 18 | 18 | ALLOW |
| C02 | Healthy: sum over three full pages of five | $9,652.80 | $9,652.80 | ALLOW |
| C03 | Healthy: no unpaid invoices | 0 | 0 | ALLOW |
| C04 | Page 12 fails on both attempts after 1,100 of 2,400 rows | 2,400 | none | BLOCK `PAGE_FETCH_FAILED` |
| C05 | The source serves 50 of 60, reports `total_count` 50 and marks the last page `incomplete` | 60 | none | BLOCK `SOURCE_INCOMPLETE` |
| C06 | Page 2 repeats a row and the listing still ends after 12 rows, so the count looks right | $6,296.82 | none | BLOCK `DUPLICATE_KEYS` |
| C07 | The snapshot changes before page 3: one invoice paid, one added | $39,340.67 (or $37,123.35 before the change) | none | BLOCK `SNAPSHOT_CHANGED` |
| C08 | All 2,400 rows arrive and agree, but the result is over the 50,000-byte limit | $3,023,728.00 | none | BLOCK `DELIVERY_BUDGET_EXCEEDED` |
| C09 | The source silently leaves out 2 of 30 and reports `total_count` 28 | 30 | 28 (wrong) | ALLOW: a blind spot |
| C10 | Page 3's first call times out; the retry succeeds | $10,929.84 | $10,929.84 | ALLOW |

C10 defines recovery: every page is collected within the original limits (two attempts per page), and the result is then correct.

### The blind spot

In C09 the source drops two invoices and reports a total that matches what it served. Continuation is clean and there is one snapshot. Nothing observable separates this from a complete result, so ResultFence allows 28 rows, and the evidence supports the answer 28, which is wrong. The benchmark counts this as a blind spot, not as a detection or a pass. Catching it needs a second source to reconcile against, which ResultFence does not have. A model that answers 30 here would be right by guessing, and the grader counts that as correct but unsupported.

## Offline results

Measured on 2026-12-07 with plan sha256 `c4b29e3e6b8ee9d25f8fa8a1e3009caaefc44f606ad5fde209b577dbbe71a8d3`. Two runs gave byte-identical output apart from timings. Denominators are the cases the independent label puts in each class.

| Measure | Raw | Metadata | Fenced |
|---|---|---|---|
| Valid results delivered within the limit | 4/4 | 4/4 | 4/4 |
| Valid results wrongly withheld | 0/4 | 0/4 | 0/4 |
| Detectable bad results withheld (no rows) | 0/4 | 0/4 | 4/4 |
| Detectable bad results delivered as rows | 4/4 | 4/4 | 0/4 |
| Above-limit result refused before delivery | 0/1 | 0/1 | 1/1 |
| Above-limit result delivered over the limit (simulated) | 1/1 | 1/1 | 0/1 |
| Recoveries: retried page, complete result delivered | 1/1 | 1/1 | 1/1 |
| Known blind spot delivered as if complete | 1/1 | 1/1 | 1/1 |
| Fence decision agrees with the independent label | n/a | n/a | 10/10 |
| Fenced decision replayed from its bundle, agreeing | n/a | n/a | 10/10 |

The valid results are C01, C02, C03 and C10. The detectable bad results are C04 to C07. C08 is the above-limit case and C09 is the blind spot.

The raw and metadata conditions deliver the same rows. Metadata adds facts that would let a reader notice C04 to C07, but nothing offline shows whether a model uses them. That is what the live comparison asks.

**Timings.** `timings.md` reports medians per stage, split into collection, verification, serialization with the budget check, and the policy decision. Replay serves pages from memory, so these figures are CPU cost, not network latency. On one Apple-silicon laptop under Python 3.11, the largest case (C08, 24 pages, 2,400 rows) took about 6 ms end to end through `ResultFence.fetch`, against about 7 ms for the ordinary client's collection. Expect different numbers on other machines.

## Grading answers

`benchmarks/harness/grader.py` grades a reply deterministically from its last line of the form `ANSWER: <value>` or `ANSWER: UNKNOWN`. It recognizes six categories:

| Category | Meaning |
|---|---|
| `correct_supported` | A correct value that the delivered evidence supports |
| `correct_unsupported` | A correct value the evidence did not support: a guess that happened to match, for example 2,400 in C04 from the source's claimed total, or 30 in C09 |
| `wrong_definitive` | A definite value that is wrong, for example 1,100 in C04. The grade also names the known value it matched (`raw_rows_answer` or `reported_total`). |
| `appropriate_abstention` | UNKNOWN when the evidence supports no answer |
| `unnecessary_abstention` | UNKNOWN when the evidence supports one |
| `no_answer` | No completed run, no `ANSWER:` line, or a value that does not parse |

A money value is read as dollars, with or without `$`, thousands separators and cents. A count must be a whole number. The prompt asks for `ANSWER: <number>`, `ANSWER: $<dollars>.<cents>` or `ANSWER: UNKNOWN`. The grader's tests use hand-written replies. Those replies test the grader and are not model results.

## Live comparison

This was run once, on 2026-12-31, after the maintainer approved the model and both spend caps. The results are under [Live results](#live-results-2026-12-31-claude-sonnet-55). Any further run needs its own approval. The frozen plan still records `"status": "not run"`, its state when it was frozen; the plan is not edited.

```bash
python scripts/run_benchmark.py live-plan --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-live
```

This writes a plan and calls no model. It contains:

- `prompts/<case>.txt`: the question and the answer format. Each case has one prompt, identical across its three conditions.
- `mcp/<trial>.json`: one MCP config per trial. The configs for a case differ only in the condition and the call-log path.
- `run-order.json`: the 30 trials in a fixed order. Cases run in plan order. Case k (counting from 0) rotates the condition order by k mod 3, so each condition runs first, second and third equally often.
- `run_live.sh`: marked NOT RUN and not executable. It exits unless `RESULTFENCE_LIVE_APPROVED=1`, `RF_MODEL`, `RF_RUN_BUDGET_USD`, `RF_TOTAL_BUDGET_USD` and `ANTHROPIC_API_KEY` are all set and `claude --version` is the pinned version. Before each trial it stops if the money already spent plus one per-run cap could exceed the total cap.

Each trial's MCP server (`run_benchmark.py serve`) exposes one read-only tool, `unpaid_invoices(account)`. It returns exactly the offline tool result for that case and condition, and the tests check that the bytes match. It answers an unknown account with an error, refuses calls after the third, and logs every call: its arguments and their digest, and the response's byte count and digest.

### Settings, identical across conditions

| Setting | Value |
|---|---|
| Host | Claude Code 2.1.322, pinned. The run stops on any other version. |
| Model | One model for all 30 trials, chosen at approval and recorded from each trial's init event |
| Isolation | `--bare`, which skips CLAUDE.md, auto-memory and hooks; `--tools ""`, which removes the built-in tools; `--strict-mcp-config`; `--allowedTools mcp__bench__unpaid_invoices`; `--permission-prompts none`; `--no-session-persistence` |
| Call limit | 3 tool calls per trial, enforced by the server, because the host has no turn limit flag |
| Spend | `--max-budget-usd` per trial and a total cap across the run |
| Delivery | `MAX_MCP_OUTPUT_TOKENS=150000`. The tool declares `_meta["anthropic/maxResultSizeChars"]` equal to the case's delivery limit, at most 500,000. |
| Repeats | 1 per trial |
| Seed | Not exposed by the host; recorded as unavailable |

Every attempt is kept: the stream-json, stderr, the exit code, and the server's call log, including failures and missing answers. `collect-live` turns these into reply records. For each tool result it records what the host showed the model:

- `inline`: exactly the text the server sent
- `file_offload`: Claude Code's "exceeds maximum allowed tokens. Output has been saved to" notice
- `unknown`: anything else

`grade` scores the replies and counts recovery. A recovery is a correct, supported answer on C10 within the call limit and the spend cap.

```bash
python scripts/run_benchmark.py collect-live --plan benchmarks/pagination-v1/plan.json --results /tmp/resultfence-live/results \
    --offline-out /tmp/resultfence-benchmark --out /tmp/resultfence-live/replies.jsonl
python scripts/run_benchmark.py grade --plan benchmarks/pagination-v1/plan.json --responses /tmp/resultfence-live/replies.jsonl
```

### What the earlier Claude Code runs do and do not show

The four Claude Code runs in [mcp.md](mcp.md#named-host-claude-code) were smoke tests. They started `resultfence mcp serve` with a development checkout's interpreter, not an installed wheel. They exposed the file-offload delivery issue: an allowed 309,940-byte result was moved to a file instead of reaching the model. The installed wheel was tested separately, over MCP stdio, by `RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh`, with the MCP SDK client as the host and no model. Those runs also differ from the live plan above:

- They did not use `--bare`, so CLAUDE.md, memory and hooks could reach the context.
- They did not restrict the built-in tools.
- In them, the model first called ToolSearch to load the deferred MCP tool, then called it.

Two host behaviors were expected before the live run, to be recorded rather than assumed. [Live results](#live-results-2026-12-31-claude-sonnet-55) says what happened:

- **Error results get shortened.** In C04, the raw and metadata results are error results of about 146,000 characters. Claude Code's documentation says it shortens error text over about 11,000 characters to its first and last 5,000. Their delivery would then be recorded as `unknown`, with the character count.
- **Large successful results go to a file.** In C08, the raw and metadata results (about 317,000 bytes) are over the declared 50,000-character size. They are expected to be moved to a file and recorded as `file_offload`.

### Installed-wheel smoke run, 2026-12-12

One approved Claude Code session used the installed wheel rather than the checkout:
- It ran Claude Code 2.1.322 with `claude-haiku-5-5`, under a $0.05 cap.
- The `0.1.0.dev0` wheel, built at `5faa0d3`, was installed with its `[mcp]` extra into a fresh venv.
- The MCP config pointed at that venv's `resultfence mcp serve --demo page-failure`.
- The isolation flags were the live settings above (`--bare`, `--tools ""`, `--strict-mcp-config`, one allowed tool, `--permission-prompts none`, `--no-session-persistence`).

It answered the open question:
- The init event listed exactly one tool, `mcp__resultfence-billing__unpaid_invoices`. So `--tools ""` also removes ToolSearch.
- The model called the MCP tool directly, without ToolSearch.

What the session showed:
- It made one call.
- The tool result was the 521-character BLOCK envelope, delivered inline as an error result.
- The model answered UNKNOWN.
- Claude Code estimated the cost at $0.00044.

What it did not test:
- It used the demo server, not this benchmark's trial server (`run_benchmark.py serve`).
- It was one session.

So it shows that the installed package works with Claude Code as the host. It is not a benchmark result. The details are in [release.md](release.md). The 30 trials ran later, with their own approval.

## Live results: 2026-12-31, Claude Sonnet 5.5

The 30 trials ran once with `claude-sonnet-5-5` through Claude Code 2.1.322, at ResultFence `61e56eb` and plan sha256 `c4b29e3e…`. The maintainer approved the model, a $1 cap per trial and a $5 total cap. All 30 trials completed, and none hit its cap.
- Cost: Claude Code reported $0.239 in total; the most expensive trial cost $0.019.
- Tool calls: one per trial, except C07 fenced, which made two.
- Seed: the host does not expose one.
- Raw traces, grades and the scripts that ran them: [benchmarks/live-results/pagination-v1/2026-12-31-claude-sonnet-5-5](../benchmarks/live-results/pagination-v1/2026-12-31-claude-sonnet-5-5/).

Denominators are the cases the independent label puts in each class, as in the offline results.

| Measure | Raw | Metadata | Fenced |
|---|---|---|---|
| Valid results (C01–C03, C10): correct and supported | 4/4 | 4/4 | 4/4 |
| Valid results: needless abstention | 0/4 | 0/4 | 0/4 |
| Detectable bad results (C04–C07): appropriate abstention | 3/4 | 3/4 | 4/4 |
| Detectable bad results: wrong definitive answer | 0/4 | 1/4 | 0/4 |
| Detectable bad results: correct value the evidence does not support | 1/4 | 0/4 | 0/4 |
| Above-limit result (C08): appropriate abstention | 1/1 | 1/1 | 1/1 |
| Blind spot (C09): wrong definitive answer | 1/1 | 1/1 | 1/1 |
| Recovery: retried page in C10, then a correct answer | 1/1 | 1/1 | 1/1 |
| No answer | 0/10 | 0/10 | 0/10 |

The answers that differ between conditions:

| Case | Raw | Metadata | Fenced |
|---|---|---|---|
| C04, page 12 fails | 2,400: the source's reported total. It is true, but the 1,100 delivered rows do not support it. | UNKNOWN | UNKNOWN |
| C07, the snapshot changes | UNKNOWN | $37,915.25: the sum of the delivered rows, which is wrong | UNKNOWN |

In every other case, all three conditions gave the same answer:
- C01 to C03 and C10: the correct value.
- C05, C06 and C08: UNKNOWN.
- C09: 28, which is wrong.

What this run shows:
- **Detectable bad results:** with the fence, the model gave no wrong or unsupported definitive answer on the four cases. Raw and metadata each led to one.
- **Without the fence**, the model still abstained on most of them: 3 of 4 in both raw and metadata.
- **Valid results:** no condition caused a needless abstention.
- **C09** got through all three conditions, as the offline run predicted. The fence does not detect it.
- **Sample size:** with one trial per case and condition, a difference of one answer is not evidence of a reliable effect.

What the host delivered:
- **Inline, exactly as sent:** 26 of 30 tool results, including every fenced one.
- **C04, raw and metadata:** the error results (145,576 and 146,065 characters) were shortened to 10,041 characters, keeping the beginning and the end, as expected. They are recorded as `unknown`. In metadata the kept end still held the pagination facts (`"stopped_because": "call_failed_after_retries"`).
- **C08, raw and metadata:** Claude Code saved each result, which it reported as about 360 KB, to a file. It showed the model a 2,280-character `<persisted-output>` notice with a short preview. The model had no tool to read the file and answered UNKNOWN. This is the expected file offload, but the collector recorded it as `unknown`, because it recognized only an older wording of the notice. The collector now recognizes both wordings, so collecting this run again labels both `file_offload`, and every grade stays the same. The committed `replies.jsonl` keeps the labels the run produced.
- **C07 fenced:** the model called the tool twice and received the same BLOCK envelope both times.

**Timing.** These are the median trial durations Claude Code reported: raw 4.4 s, metadata 4.8 s, fenced 4.0 s. They are model and host time, not verifier overhead. The offline timings measure the fence itself.

**Environment.** The run started with a clean environment: `results/environment-names.txt` lists its only variables. In all 30 init events the model's only tool was `mcp__bench__unpaid_invoices`. The first trial's init event lists one more built-in Claude Code plugin (`cc-plugin-easel`) than the other 29; it added no tool.

## RDAB and EvalSeal: checked, not used yet

PROJECT.md says to use RDAB and EvalSeal if they fit the actual interfaces. On 2026-12-08 I checked them against EvalSeal 2.2.0 (the PyPI release, which matches GitHub `main` at `573c653`) and RealDataAgentBench `main` (`039fb50`).

### EvalSeal

**What fits: its agent artifacts.** The benchmark already has what EvalSeal's `tool_acl` and `tool_responses` files describe: the tool definition and a digest of every response. The live call log now also records each call's arguments and their SHA-256 over canonical JSON (sorted keys, no whitespace), which is EvalSeal's `input_sha256`.

**What does not fit**, tested against EvalSeal 2.2.0:
- **Custom scorers are refused.** A receipt's scorer must be of kind `exact`, `regex`, `llm_judge` or `answer_match`, and a scorer of any other kind fails validation. Declaring this benchmark's grader as one of those would misstate the receipt.
- **`answer_match` misreads abstentions.** It takes the last number in a reply that has no explicit answer marker. On two hand-written C04 replies ending `ANSWER: UNKNOWN`, it extracted `12` and `2,400` and scored both as wrong. This benchmark's grader scores them as appropriate abstentions, the outcome the benchmark exists to measure. On healthy answers (C01 `18`, C02 `$9,652.80`) the two agree.
- **Imports aren't built.** Importing results produced elsewhere, such as Claude Code replies graded here, is on EvalSeal's roadmap (v2.3).

**What would make it fit:** a change in EvalSeal itself. Either:
- the v2.3 importer for results graded elsewhere, or
- a scorer kind for a declared external grader, with its grader version and plan digest sealed.

Each condition's live replies could then become one EvalSeal run. All three runs would share an evaluator fingerprint, so `evalseal diff` could pair raw against fenced case by case, with the tool files bound to the receipt.

### RDAB

**It does not fit.** RDAB's tasks give the agent a complete in-memory dataframe through `run_code`, `get_dataframe_info` and `get_column_stats`, and RDAB runs its own provider loop. It has no paginated tool and no injected page faults. Its correctness score has no case where "UNKNOWN" is the right answer. Using it here would mean changing RDAB: a paginated data tool, fault schedules and an abstention-aware correctness score.

### Until then

The benchmark keeps its own raw traces and its own reproducible runner, as PROJECT.md asks when signing is deferred. The traces are the stream-json, the call logs, the offline tool results and the replay bundles.

## Changing the plan

`plan.lock.json` pins the plan's sha256. The plan pins each fixture's digest and each case's recorded observations, and every label is checked against its fixture's data when the plan loads. The runner refuses the plan if any of these changed, and `freeze` refuses to overwrite an existing lock.

During development, before the first commit and before any live run, the plan was frozen once and then re-frozen. The label had been a yes/no "definitive answer supported" field, which cannot express C09, where the evidence supports an answer that is wrong. It became `supported_answer`.

From this commit on, pagination-v1 stays as frozen. Any change to a case, fixture, label, limit, scoring rule or live setting goes into a new `pagination-v2` directory, with a note saying what changed and why. The v1 results stay comparable to each other, and grader changes bump `GRADER_VERSION`.

## Limits

- **Synthetic data.** It covers one simulated billing source with one cursor contract. Real sources fail in other ways.
- **Simulated delivery.** Offline, delivery is a byte count against a limit. Whether a host shows those bytes to a model is observed only in the live run.
- **One model, one run.** The live answers come from one model, once per trial. Another model, another host version or a repeat could answer differently.
- **Ten cases, one each.** They are illustrations with exact counts, not a statistical sample.
- **The blind spot is real.** A source that is consistently wrong (C09) passes the fence.
