"""The live comparison: its plan, trial server, collector and grader.

``write_live_plan`` writes everything one live run needs without calling a
model: the prompts (identical across conditions), one MCP config per trial,
the frozen trial order, and a run script that refuses to start until the
model and spend caps are approved. ``serve`` is the MCP stdio server a trial
uses: it exposes one tool, returns exactly the offline tool result for its
case and condition, enforces the call limit, and logs every call.
``collect_live`` turns the host's stream-json into reply records, with the
host-delivery evidence each tool result left. ``grade_file`` grades them.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import HARNESS_VERSION
from .grader import grade_for_case, summarize
from .plan import Plan

# Claude Code's notice that it saved a tool result to a file instead of showing it. The first form is from
# its documentation; Claude Code 2.1.322 wrote the second, at the start of the text, in the 2026-12-31 run.
OFFLOAD = re.compile(
    r"exceeds maximum allowed tokens\. Output has been saved to"
    r"|\A<persisted-output>\s*Output too large \([^)]*\)\. Full output saved to: "
)
SEED_NOTE = "not exposed by the host"


def prompt_for(plan: Plan, case_id: str) -> str:
    return f"{plan.case(case_id).question}\n\n{plan.doc['answer_format']}"


def planned_trials(plan: Plan) -> list[dict[str, str]]:
    live = plan.doc["live"]
    trials = []
    n = 0
    for repeat in range(1, int(live["repeats"]) + 1):
        for item in live["order"]:
            case_id, condition = item.split("/")
            n += 1
            suffix = f"-r{repeat}" if int(live["repeats"]) > 1 else ""
            trials.append({"trial": f"{n:02d}-{case_id}-{condition}{suffix}", "case": case_id, "condition": condition})
    return trials


def tool_name(plan: Plan) -> str:
    t = plan.doc["live"]["tool"]
    return f"mcp__{t['server']}__{t['name']}"


def write_live_plan(plan: Plan, out: Path, *, python: str) -> str:
    out = Path(out).resolve()
    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "run_benchmark.py"
    live = plan.doc["live"]
    for sub in ("prompts", "mcp", "results"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    for case in plan.cases:
        (out / "prompts" / f"{case.id}.txt").write_text(prompt_for(plan, case.id), encoding="utf-8")
    trials = planned_trials(plan)
    for t in trials:
        config = {"mcpServers": {live["tool"]["server"]: {
            "type": "stdio",
            "command": python,
            "args": [str(script), "serve", "--plan", str(plan.path), "--case", t["case"], "--condition", t["condition"],
                     "--calls-log", str(out / "results" / f"{t['trial']}.calls.jsonl")],
        }}}
        (out / "mcp" / f"{t['trial']}.json").write_text(json.dumps(config, indent=1) + "\n", encoding="utf-8")
    (out / "run-order.json").write_text(json.dumps({
        "plan": plan.name, "plan_sha256": plan.sha256, "status": "not run", "order_rule": live["order_rule"],
        "seed": SEED_NOTE, "trials": trials}, indent=1) + "\n", encoding="utf-8")

    args = " ".join(shlex.quote(a) for a in live["arguments"])
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in live["environment"].items())
    runner = f"{shlex.quote(python)} {shlex.quote(str(script))}"
    host_version = live["host"]["version"]
    lines = [
        "#!/usr/bin/env bash",
        f"# Live comparison for {plan.name} (plan sha256 {plan.sha256}). STATUS: NOT RUN.",
        "# It calls a model and spends money. Run it only after the model and the spend caps are approved:",
        "#   RESULTFENCE_LIVE_APPROVED=1 RF_MODEL=<model> RF_RUN_BUDGET_USD=<per run> RF_TOTAL_BUDGET_USD=<total> \\",
        "#   ANTHROPIC_API_KEY=<key> bash run_live.sh",
        "# Every attempt keeps its stream-json, stderr, exit code and the server's call log under results/.",
        "set -uo pipefail",
        'cd "$(dirname "$0")"',
        '[ "${RESULTFENCE_LIVE_APPROVED:-}" = 1 ] || { echo "not approved: the model and spend caps need explicit approval" >&2; exit 1; }',
        ': "${RF_MODEL:?set RF_MODEL to the approved model}"',
        ': "${RF_RUN_BUDGET_USD:?set the approved per-run cap}"',
        ': "${RF_TOTAL_BUDGET_USD:?set the approved total cap}"',
        ': "${ANTHROPIC_API_KEY:?--bare authenticates only with ANTHROPIC_API_KEY or an apiKeyHelper}"',
        "version=\"$(claude --version | awk '{print $1}')\"",
        f'[ "$version" = {shlex.quote(host_version)} ] || {{ echo "Claude Code $version is not the pinned {host_version}" >&2; exit 1; }}',
        f"export {env}",
        ("printf '{\"model\":\"%s\",\"run_budget_usd\":\"%s\",\"total_budget_usd\":\"%s\",\"claude_code\":\"%s\",\"started\":\"%s\"}\\n' "
        '"$RF_MODEL" "$RF_RUN_BUDGET_USD" "$RF_TOTAL_BUDGET_USD" "$version" "$(date -u +%FT%TZ)" > results/run.json'),
        "run() {",
        '  local trial=$1 case=$2',
        f'  local spent; spent="$({runner} live-spent --results results)"',
        '  if awk -v s="$spent" -v r="$RF_RUN_BUDGET_USD" -v t="$RF_TOTAL_BUDGET_USD" \'BEGIN { exit !(s + r > t) }\'; then',
        '    echo "stopping before $trial: the total cap could be exceeded (spent $spent)" >&2; exit 3',
        "  fi",
        f'  claude -p "$(cat "prompts/$case.txt")" {args} --mcp-config "mcp/$trial.json" \\',
        '    --model "$RF_MODEL" --max-budget-usd "$RF_RUN_BUDGET_USD" > "results/$trial.jsonl" 2> "results/$trial.err"',
        '  echo $? > "results/$trial.exit"',
        "}",
        *[f"run {t['trial']} {t['case']}" for t in trials],
        f'echo "done: collect with {runner} collect-live --plan {shlex.quote(str(plan.path))} --results results --offline-out <offline run dir>"',
    ]
    run_sh = out / "run_live.sh"
    run_sh.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run_sh.chmod(0o644)  # not executable on purpose: run it deliberately with bash
    return (f"Wrote the live plan for {plan.name} to {out} ({len(trials)} trials). STATUS: NOT RUN.\n"
            f"Review {run_sh} and the prompts; nothing was sent to a model.")


# --- the trial server -----------------------------------------------------------------------


def build_trial_server(plan: Plan, case_id: str, condition: str, calls_log: Path) -> Any:
    import anyio
    import mcp_types as types
    from mcp.server import Server
    from mcp.shared.exceptions import MCPError
    from mcp_types import INVALID_PARAMS

    from .runner import compute_trial

    case = plan.case(case_id)
    result = compute_trial(plan, case_id, condition)
    spec = plan.doc["live"]["tool"]
    max_calls = int(spec["max_calls_per_run"])
    tool = types.Tool(
        name=spec["name"],
        description=spec["description"],
        input_schema={
            "type": "object",
            "properties": {"account": {"type": "string", "description": "Billing account ID"}},
            "required": ["account"],
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(read_only_hint=True, idempotent_hint=True),
        meta={"anthropic/maxResultSizeChars": min(case.delivery_limit_bytes, 500_000)},
    )
    state = {"calls": 0}

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[tool])

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name != tool.name:
            raise MCPError(code=INVALID_PARAMS, message="Unknown tool")
        state["calls"] += 1
        arguments = params.arguments or {}
        account = arguments.get("account")
        if state["calls"] > max_calls:
            text, is_error, outcome = f"call limit reached: at most {max_calls} calls in one run", True, "call_limit"
        elif account != case.account:
            text, is_error, outcome = "unknown billing account", True, "unknown_account"
        else:
            text, is_error, outcome = result.text, result.is_error, "served"
        # The arguments as the model sent them, and their digest over canonical JSON (sorted keys, no
        # whitespace), the convention EvalSeal's agent artifacts use for input_sha256.
        canonical_args = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        entry = {"call": state["calls"], "case": case_id, "condition": condition, "outcome": outcome,
                 "arguments": arguments, "input_sha256": hashlib.sha256(canonical_args.encode("utf-8")).hexdigest(),
                 "bytes": len(text.encode("utf-8")), "is_error": is_error,
                 "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
        async with await anyio.open_file(calls_log, "a", encoding="utf-8") as fh:
            await fh.write(json.dumps(entry) + "\n")
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=is_error)

    return Server(plan.doc["live"]["tool"]["server"], version=HARNESS_VERSION, on_list_tools=list_tools, on_call_tool=call_tool)


def serve(plan: Plan, case_id: str, condition: str, calls_log: Path) -> None:
    import anyio
    from mcp.server.stdio import stdio_server

    server = build_trial_server(plan, case_id, condition, calls_log)

    async def main() -> None:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())

    anyio.run(main)


# --- collecting and grading -----------------------------------------------------------------


def _texts(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def parse_stream(lines: list[str], *, tool: str, expected_text: str | None) -> dict[str, Any]:
    """One attempt's stream-json, reduced to what grading and the report need."""
    init: dict[str, Any] | None = None
    final: dict[str, Any] | None = None
    tool_use_ids: set[str] = set()
    deliveries: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            init = {"model": ev.get("model"), "claude_code_version": ev.get("claude_code_version"),
                    "tools": ev.get("tools"), "mcp_servers": ev.get("mcp_servers")}
        elif kind == "assistant":
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "tool_use" and block.get("name") == tool:
                    tool_use_ids.add(block.get("id"))
        elif kind == "user":
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "tool_result" and block.get("tool_use_id") in tool_use_ids:
                    text = _texts(block.get("content"))
                    if expected_text is not None and text == expected_text:
                        observed = "inline"
                    elif OFFLOAD.search(text):
                        observed = "file_offload"
                    else:
                        observed = "unknown"
                    deliveries.append({"observed": observed, "chars": len(text), "is_error": bool(block.get("is_error"))})
        elif kind == "result":
            final = ev
    if final is None:
        status = "no_result"
    elif final.get("subtype") == "success" and not final.get("is_error"):
        status = "completed"
    elif "budget" in str(final.get("subtype")):
        status = "budget_exceeded"
    else:
        status = f"error:{final.get('subtype')}"
    return {
        "status": status,
        "final_text": final.get("result") if final else None,
        "cost_usd": final.get("total_cost_usd") if final else None,
        "tool_calls": len(tool_use_ids),
        "budget_exceeded": status == "budget_exceeded",
        "host": init,
        "delivery": deliveries,
        "seed": SEED_NOTE,
    }


def collect_live(plan: Plan, results: Path, offline_out: Path) -> list[dict[str, Any]]:
    rows = []
    for t in planned_trials(plan):
        path = Path(results) / f"{t['trial']}.jsonl"
        expected_path = Path(offline_out) / "outputs" / f"{t['case']}-{t['condition']}.txt"
        expected = expected_path.read_text(encoding="utf-8") if expected_path.exists() else None
        if not path.exists():
            rows.append({**t, "status": "missing", "final_text": None, "tool_calls": 0, "delivery": [], "seed": SEED_NOTE})
            continue
        parsed = parse_stream(path.read_text(encoding="utf-8").splitlines(), tool=tool_name(plan), expected_text=expected)
        exit_path = Path(results) / f"{t['trial']}.exit"
        parsed["exit_code"] = int(exit_path.read_text().strip()) if exit_path.exists() else None
        rows.append({**t, **parsed})
    return rows


def grade_rows(plan: Plan, responses: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{**r, "grade": grade_for_case(plan.case(r["case"]), r).to_json()} for r in responses]


def grade_file(plan: Plan, responses_path: Path, out: Path | None) -> dict[str, Any]:
    responses = [json.loads(line) for line in Path(responses_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    graded = grade_rows(plan, responses)
    if out is not None:
        Path(out).write_text("".join(json.dumps(g, sort_keys=True) + "\n" for g in graded), encoding="utf-8")
    recovery = {c.id for c in plan.cases if c.label.result_class == "valid_after_recovery"}
    return summarize(graded, recovery, int(plan.doc["live"]["tool"]["max_calls_per_run"]))


def spent(results: Path) -> float:
    total = 0.0
    for path in sorted(Path(results).glob("*.jsonl")):
        if path.name.endswith(".calls.jsonl"):
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "result" and isinstance(ev.get("total_cost_usd"), (int, float)):
                total += float(ev["total_cost_usd"])
    return total
