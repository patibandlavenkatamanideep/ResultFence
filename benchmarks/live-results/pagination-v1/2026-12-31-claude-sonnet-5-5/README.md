# pagination-v1 live run: Claude Sonnet 5.5, 2026-12-31

These are the raw traces and grades of the one live run of the 30 trials described in
[docs/benchmark.md](../../../../docs/benchmark.md#live-comparison). The results are summarized there.

| Setting | Value |
|---|---|
| Model | `claude-sonnet-5-5`, recorded from every trial's init event |
| Host | Claude Code 2.1.322, the pinned version, with the isolation flags in docs/benchmark.md |
| Code | ResultFence `61e56eb`, plan sha256 `c4b29e3e6b8ee9d25f8fa8a1e3009caaefc44f606ad5fde209b577dbbe71a8d3` |
| Python and MCP SDK | 3.11.14 and 2.3.0, for the trial servers and the grader |
| Spend caps | $1 per trial and $5 in total, approved by the maintainer on 2026-12-31 |
| Started | 2026-12-31T15:20:45Z |
| Outcome | 30 of 30 trials completed; none hit its cap; Claude Code reported $0.239 in total |

## Files

- `results/<trial>.jsonl`: Claude Code's stream-json for the trial.
- `results/<trial>.calls.jsonl`: the trial server's own log of every tool call, with argument and response digests.
- `results/<trial>.err`, `results/<trial>.exit`: stderr (empty in every trial) and the exit code (0 in every trial).
- `results/run.json`: the model, caps and host version the run script recorded.
- `results/environment-names.txt`: the names of the only environment variables the run started with. The run was started
  with a clean environment, so nothing from the calling shell reached the host or the trial servers.
- `replies.jsonl`: `run_benchmark.py collect-live` output; `graded.jsonl` and `grade-summary.json`: `run_benchmark.py grade` output.
- `kit.json` and `kit/`: the commit, versions and the exact scripts that prepared, dry-ran and ran the trials.
- `sanitized.json`, `SHA256SUMS`: what was changed before committing, and the checksums of these files.

## Sanitizing

The maintainer's home directory was replaced by `~` in every file, and in the form Claude Code uses in project folder
names (`-~-`). Nothing else was changed. No file contains an API key. Recomputing from these files gives the same grades
and summary:

```bash
python scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out /tmp/rf-offline --no-timings
python scripts/run_benchmark.py collect-live --plan benchmarks/pagination-v1/plan.json \
    --results benchmarks/live-results/pagination-v1/2026-12-31-claude-sonnet-5-5/results \
    --offline-out /tmp/rf-offline --out /tmp/rf-replies.jsonl
python scripts/run_benchmark.py grade --plan benchmarks/pagination-v1/plan.json --responses /tmp/rf-replies.jsonl
```

The one difference is in C08 raw and metadata: the host's notice there includes a file path, so its recomputed length is
2,253 characters rather than the 2,280 the model saw.
