# ResultFence live benchmark kit (pagination-v1, 30 trials)

Status: **run once, on 2026-12-31**, with `claude-sonnet-5-5`, a $1 per-trial cap and a $5 total cap (approved that day).
All 30 trials completed; Claude Code reported $0.239 in total. The kit is spent: a new run needs a fresh kit.

The live comparison sends 30 trials (10 cases × raw, metadata, fenced) to one model through
Claude Code 2.1.322, the pinned host. Claude Code runs with `--bare`, which authenticates only
with `ANTHROPIC_API_KEY` (or an apiKeyHelper). That is why this run needs an API key, and why it
spends money: every trial is billed to the key's Console organization.

| Folder or file | What it is |
|---|---|
| `checkout/` | ResultFence at the commit in `kit.json` (clean, on `origin/main`) |
| `venv/` | Python with the MCP SDK 2.3.0, for the trial servers and the grader |
| `offline/` | the offline run, which `collect-live` compares deliveries against |
| `live/` | the live plan: `run_live.sh`, prompts, one MCP config per trial, `results/` (empty) |
| `dryrun/` | the dry run's output, from a fake `claude` that answers UNKNOWN; its grades mean nothing |
| `.env` | the key, once you store it (mode 600); never commit, print or paste it |

## Steps

1. `bash prepare.sh COMMIT`: done.
2. `bash run.sh --dry-run`: done. All 30 trials completed, each trial server answered one call,
   every delivery matched the offline bytes, and the key-leak scan was clean.
3. Store the key. Copy it, then run `bash set-key.sh --clipboard`. To reuse the key the rc1 smoke run
   used, run `bash set-key.sh --from ~/resultfence-rc1/smoke/.env`, which leaves that file as it is.
   The script prints only the length, refuses Admin keys, subscription OAuth tokens and other strings, and clears the clipboard.
4. After the model and both caps are approved, unset any `ANTHROPIC_API_KEY` in the shell and run:

   ```bash
   RESULTFENCE_LIVE_APPROVED=1 RF_MODEL=<model> RF_RUN_BUDGET_USD=<per trial> RF_TOTAL_BUDGET_USD=<total> bash run.sh
   ```

   The approval and caps live only on that command line. `run.sh` refuses if they are missing, if the
   per-trial cap exceeds the total, if `.env` holds anything but the key or is not mode 600, or if
   `live/results` already has output. Before each trial, `run_live.sh` stops if the money already
   spent plus one per-trial cap could exceed the total. Claude Code enforces the per-trial cap with
   `--max-budget-usd`. Afterwards `run.sh` collects and grades into `live/replies.jsonl`,
   `live/graded.jsonl` and `live/grade-summary.txt`, and checks that the key appears in no output.

The kit runs once. A second run needs a fresh kit, so results from different runs never mix.
