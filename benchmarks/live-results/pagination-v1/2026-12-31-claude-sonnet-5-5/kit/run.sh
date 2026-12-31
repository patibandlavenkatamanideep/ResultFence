#!/usr/bin/env bash
# Run the 30-trial live benchmark from this kit, then collect and grade the replies.
#
# Dry run: no model, no key, no money. A fake `claude` calls each trial server once.
#   bash run.sh --dry-run
#
# Live run: calls a model and spends money. Give the approval and both caps on the command line;
# they are never stored. The key comes only from this kit's .env (see set-key.sh).
#   RESULTFENCE_LIVE_APPROVED=1 RF_MODEL=<model> RF_RUN_BUDGET_USD=<per trial> RF_TOTAL_BUDGET_USD=<total> bash run.sh
set -uo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
PY="$KIT/venv/bin/python"
PLAN="$KIT/checkout/benchmarks/pagination-v1/plan.json"
BENCH="$KIT/checkout/scripts/run_benchmark.py"
[ -x "$PY" ] && [ -f "$PLAN" ] && [ -d "$KIT/offline" ] || { echo "the kit is not prepared: run bash prepare.sh COMMIT first" >&2; exit 1; }

collect_and_grade() {  # $1: a live plan directory
  "$PY" "$BENCH" collect-live --plan "$PLAN" --results "$1/results" --offline-out "$KIT/offline" --out "$1/replies.jsonl" &&
  "$PY" "$BENCH" grade --plan "$PLAN" --responses "$1/replies.jsonl" --out "$1/graded.jsonl" | tee "$1/grade-summary.txt"
}

no_key_in() {  # $1: directory, $2: the key or a pattern; prints the files that contain it
  local hits; hits="$(grep -rlF -- "$2" "$1" 2>/dev/null || true)"
  [ -z "$hits" ] || { echo "KEY FOUND in: $hits" >&2; return 1; }
}

if [ "${1:-}" = --dry-run ]; then
  DRY="$KIT/dryrun"
  rm -rf "$DRY"; mkdir -p "$DRY/bin"
  (cd "$KIT/checkout" && "$PY" "$BENCH" live-plan --plan "$PLAN" --out "$DRY/live") >/dev/null
  printf '#!/usr/bin/env bash\nexec "%s" -I "%s" "$@"\n' "$PY" "$KIT/fake_claude.py" > "$DRY/bin/claude"
  chmod 755 "$DRY/bin/claude"
  DUMMY=sk-ant-api03-DRYRUN-NOT-A-REAL-KEY
  path="$DRY/bin:/usr/bin:/bin"
  [ "$(PATH="$path" command -v claude)" = "$DRY/bin/claude" ] || { echo "the fake claude is not first on PATH" >&2; exit 1; }
  # The approval variable is set here only for the fake host: no real claude is on this PATH.
  env -i PATH="$path" HOME="$DRY" RESULTFENCE_LIVE_APPROVED=1 RF_MODEL=dry-run RF_RUN_BUDGET_USD=0.01 \
    RF_TOTAL_BUDGET_USD=1 ANTHROPIC_API_KEY="$DUMMY" bash "$DRY/live/run_live.sh"
  status=$?
  echo "run_live.sh exit $status"
  collect_and_grade "$DRY/live" || status=1
  no_key_in "$DRY/live" "$DUMMY" || status=1
  echo "dry run spent: $("$PY" "$BENCH" live-spent --results "$DRY/live/results") (fake host, no model)"
  exit $status
fi

# --- live run -----------------------------------------------------------------------------------
[ "${RESULTFENCE_LIVE_APPROVED:-}" = 1 ] || { echo "not approved: give RESULTFENCE_LIVE_APPROVED=1, RF_MODEL and both caps on the command line" >&2; exit 1; }
: "${RF_MODEL:?set RF_MODEL to the approved model}"
: "${RF_RUN_BUDGET_USD:?set the approved per-trial cap}"
: "${RF_TOTAL_BUDGET_USD:?set the approved total cap}"
awk -v r="$RF_RUN_BUDGET_USD" -v t="$RF_TOTAL_BUDGET_USD" 'BEGIN { exit !(r+0 > 0 && t+0 >= r+0) }' ||
  { echo "caps must be numbers with 0 < per-trial cap <= total cap" >&2; exit 1; }
[ -z "${ANTHROPIC_API_KEY:-}" ] || { echo "ANTHROPIC_API_KEY is set in this shell. Unset it, so the run uses only the kit's .env." >&2; exit 1; }
[ -f "$KIT/.env" ] || { echo "no key: run bash set-key.sh --clipboard (or --from FILE) first" >&2; exit 1; }
[ "$(stat -f %Lp "$KIT/.env")" = 600 ] || { echo "$KIT/.env must be mode 600" >&2; exit 1; }
grep -qvE '^(ANTHROPIC_API_KEY=.*)?$' "$KIT/.env" && { echo "$KIT/.env may hold only ANTHROPIC_API_KEY" >&2; exit 1; }
ls "$KIT/live/results/"*.jsonl >/dev/null 2>&1 && { echo "$KIT/live/results already holds trial output; this kit runs once" >&2; exit 1; }
key="$(sed -n -E 's/^ANTHROPIC_API_KEY=//p' "$KIT/.env" | tail -n 1)"
case "$key" in sk-ant-admin*|sk-ant-oat*|"") echo "$KIT/.env does not hold an API key" >&2; exit 1 ;; sk-ant-*) ;; *) echo "$KIT/.env does not hold an API key (sk-ant-...)" >&2; exit 1 ;; esac

claude_bin="$(command -v claude)" || { echo "claude is not on PATH" >&2; exit 1; }
clean_path="$(dirname "$claude_bin"):/usr/bin:/bin"
# Start the run with a clean environment, so nothing from the calling shell reaches the host or
# the trial servers: for example the variables of an enclosing Claude Code session, which include
# its effort setting. The key is exported here, never passed on a command line.
(
  for v in $(compgen -e); do
    case "$v" in PATH|HOME|LANG|TMPDIR|RESULTFENCE_LIVE_APPROVED|RF_MODEL|RF_RUN_BUDGET_USD|RF_TOTAL_BUDGET_USD) ;;
      *) unset "$v" 2>/dev/null ;; esac
  done
  export PATH="$clean_path" ANTHROPIC_API_KEY="$key"
  compgen -e | sort > "$KIT/live/results/environment-names.txt"
  exec bash "$KIT/live/run_live.sh"
)
status=$?
echo "run_live.sh exit $status"
collect_and_grade "$KIT/live" || status=1
no_key_in "$KIT/live" "$key" || status=1
unset key
echo "spent: $("$PY" "$BENCH" live-spent --results "$KIT/live/results") USD, as Claude Code reported it"
exit $status
