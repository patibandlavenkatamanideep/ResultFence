"""The live comparison as prepared, without a model.

Nothing here calls a model. The run script is exercised against a fake
``claude`` on a PATH that holds no real one, and the stream-json is written
by hand. These replies are test inputs, not model results.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.harness import live
from benchmarks.harness.plan import CONDITIONS, load_plan
from benchmarks.harness.runner import compute_trial, run_offline

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "benchmarks" / "pagination-v1" / "plan.json"
TOOL = "mcp__bench__unpaid_invoices"
# The live run script is a bash script for macOS and Linux. On Windows, `bash` is WSL's.
POSIX_BASH = pytest.mark.skipif(os.name == "nt", reason="the live run script runs under bash on macOS and Linux only")


@pytest.fixture(scope="module")
def plan():
    return load_plan(PLAN)


@pytest.fixture(scope="module")
def live_dir(plan, tmp_path_factory):
    out = tmp_path_factory.mktemp("live")
    live.write_live_plan(plan, out, python=sys.executable)
    return out


@pytest.fixture(scope="module")
def offline(plan, tmp_path_factory):
    out = tmp_path_factory.mktemp("offline")
    run_offline(plan, out, timings=False)
    return out


# --- the written plan ---------------------------------------------------------------------------


def test_the_live_plan_is_30_trials_in_the_frozen_rotation(plan, live_dir):
    order = json.loads((live_dir / "run-order.json").read_text())
    assert order["status"] == "not run" and order["plan_sha256"] == plan.sha256
    expected = []
    for k, case in enumerate(plan.cases):
        rotated = CONDITIONS[k % 3:] + CONDITIONS[: k % 3]
        expected += [(case.id, c) for c in rotated]
    assert [(t["case"], t["condition"]) for t in order["trials"]] == expected
    assert len(expected) == 30 and len(set(expected)) == 30
    assert [t["trial"] for t in order["trials"]][:3] == ["01-C01-raw", "02-C01-metadata", "03-C01-fenced"]


def test_prompts_are_one_per_case_and_carry_no_label(plan, live_dir):
    prompts = sorted(p.name for p in (live_dir / "prompts").iterdir())
    assert prompts == [f"{c.id}.txt" for c in plan.cases]
    for case in plan.cases:
        text = (live_dir / "prompts" / f"{case.id}.txt").read_text()
        assert text.startswith(case.question) and plan.doc["answer_format"] in text
        label = case.label
        for leak in (label.why, label.observable_signal, label.result_class, "ALLOW", "BLOCK", "ResultFence"):
            assert leak not in text, (case.id, leak)


def test_trial_configs_differ_only_in_condition_and_log(live_dir):
    by_case: dict[str, list[dict]] = {}
    for path in sorted((live_dir / "mcp").iterdir()):
        trial = path.stem
        server = json.loads(path.read_text())["mcpServers"]["bench"]
        args = server["args"]
        assert Path(args[args.index("--calls-log") + 1]).as_posix().endswith(f"results/{trial}.calls.jsonl")
        case = args[args.index("--case") + 1]
        cond = args[args.index("--condition") + 1]
        assert trial.endswith(f"-{case}-{cond}")
        stripped = [a for i, a in enumerate(args) if i not in (args.index(cond), args.index("--calls-log") + 1)]
        by_case.setdefault(case, []).append({"command": server["command"], "args": stripped})
    assert len(by_case) == 10
    for case, configs in by_case.items():
        assert len(configs) == 3 and all(c == configs[0] for c in configs), case


def test_the_run_script_is_marked_not_run_and_is_not_executable(plan, live_dir):
    script = live_dir / "run_live.sh"
    text = script.read_text()
    assert "STATUS: NOT RUN" in text and plan.sha256 in text
    assert not script.stat().st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if os.name != "nt":  # see POSIX_BASH
        assert subprocess.run(["bash", "-n", str(script)], capture_output=True, check=False).returncode == 0
    for arg in ("--bare", "--strict-mcp-config", "--allowedTools mcp__bench__unpaid_invoices", "--tools ''",
                "--max-budget-usd", "--no-session-persistence", "MAX_MCP_OUTPUT_TOKENS=150000"):
        assert arg in text, arg
    assert text.count("\nrun ") == 30


# --- the run script against a fake host -------------------------------------------------------

FAKE_CLAUDE = r"""#!/usr/bin/env bash
if [ "$1" = "--version" ]; then echo "$FAKE_VERSION (Claude Code)"; exit 0; fi
"$FAKE_PYTHON" - "$@" <<'EOF' >> "$FAKE_LOG"
import json, os, sys
print(json.dumps({"argv": sys.argv[1:], "max_mcp_output_tokens": os.environ.get("MAX_MCP_OUTPUT_TOKENS")}))
EOF
echo '{"type":"result","subtype":"success","is_error":false,"result":"ANSWER: UNKNOWN","total_cost_usd":0.4}'
"""


def fake_host(tmp_path: Path, plan, version: str, **env: str):
    out = tmp_path / "live"
    live.write_live_plan(plan, out, python=sys.executable)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    path = f"{bin_dir}:/usr/bin:/bin"
    assert shutil.which("claude", path=path) == str(fake)
    log = tmp_path / "fake.jsonl"
    base = {"PATH": path, "HOME": str(tmp_path), "FAKE_VERSION": version, "FAKE_LOG": str(log),
            "FAKE_PYTHON": sys.executable}
    proc = subprocess.run(["bash", str(out / "run_live.sh")], env={**base, **env},
                          capture_output=True, text=True, timeout=120, check=False)
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return proc, calls, out


APPROVED = {"RESULTFENCE_LIVE_APPROVED": "1", "RF_MODEL": "model-under-test", "RF_RUN_BUDGET_USD": "0.5",
            "RF_TOTAL_BUDGET_USD": "1.0", "ANTHROPIC_API_KEY": "not-a-key"}


@POSIX_BASH
def test_the_run_script_refuses_without_approval(tmp_path, plan):
    proc, calls, _ = fake_host(tmp_path, plan, "2.1.322")
    assert proc.returncode == 1 and "not approved" in proc.stderr and calls == []


@POSIX_BASH
@pytest.mark.parametrize("missing", ["RF_MODEL", "RF_RUN_BUDGET_USD", "RF_TOTAL_BUDGET_USD", "ANTHROPIC_API_KEY"])
def test_the_run_script_refuses_without_each_cap(tmp_path, plan, missing):
    env = {k: v for k, v in APPROVED.items() if k != missing}
    proc, calls, _ = fake_host(tmp_path, plan, "2.1.322", **env)
    assert proc.returncode != 0 and missing in proc.stderr and calls == []


@POSIX_BASH
def test_the_run_script_refuses_another_host_version(tmp_path, plan):
    proc, calls, _ = fake_host(tmp_path, plan, "2.1.999", **APPROVED)
    assert proc.returncode == 1 and "not the pinned 2.1.322" in proc.stderr and calls == []


@POSIX_BASH
def test_the_run_script_stops_before_the_total_cap(tmp_path, plan):
    proc, calls, out = fake_host(tmp_path, plan, "2.1.322", **APPROVED)
    # 0.0 + 0.5 and 0.4 + 0.5 fit under 1.0; 0.8 + 0.5 could exceed it, so the third trial never starts.
    assert proc.returncode == 3 and "stopping before 03-C01-fenced" in proc.stderr
    assert len(calls) == 2
    assert all(c["max_mcp_output_tokens"] == "150000" for c in calls)
    first, second = (c["argv"] for c in calls)
    assert first[0] == "-p" and first[1] == second[1] == (out / "prompts" / "C01.txt").read_text()
    assert first[first.index("--mcp-config") + 1] == "mcp/01-C01-raw.json"
    assert second[second.index("--mcp-config") + 1] == "mcp/02-C01-metadata.json"
    assert first[first.index("--model") + 1] == "model-under-test"
    assert first[first.index("--max-budget-usd") + 1] == "0.5"
    assert first[first.index("--tools") + 1] == ""
    assert (out / "results" / "01-C01-raw.exit").read_text().strip() == "0"
    run = json.loads((out / "results" / "run.json").read_text())
    assert run["model"] == "model-under-test" and run["claude_code"] == "2.1.322"
    assert live.spent(out / "results") == pytest.approx(0.8)


# --- reading stream-json ------------------------------------------------------------------------


def init(version="2.1.322"):
    return {"type": "system", "subtype": "init", "model": "model-under-test", "claude_code_version": version,
            "tools": [TOOL], "mcp_servers": [{"name": "bench", "status": "connected"}]}


def use(i, name=TOOL):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"tu_{i}", "name": name,
                                                         "input": {"account": "acct_1001"}}]}}


def result_for(i, text, is_error=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"tu_{i}",
                                                     "content": [{"type": "text", "text": text}], "is_error": is_error}]}}


def done(text="ANSWER: 18", subtype="success", is_error=False, cost=0.01):
    return {"type": "result", "subtype": subtype, "is_error": is_error, "result": text, "total_cost_usd": cost}


def lines(*events):
    return [json.dumps(e) for e in events]


def test_inline_delivery_is_the_exact_text_the_server_sent():
    parsed = live.parse_stream(lines(init(), use(1), result_for(1, '{"x":1}'), done()), tool=TOOL,
                               expected_text='{"x":1}')
    assert parsed["status"] == "completed" and parsed["final_text"] == "ANSWER: 18"
    assert parsed["delivery"] == [{"observed": "inline", "chars": 7, "is_error": False}]
    assert parsed["tool_calls"] == 1 and parsed["host"]["claude_code_version"] == "2.1.322"
    assert parsed["cost_usd"] == 0.01 and parsed["seed"] == live.SEED_NOTE


def test_file_offload_is_recognized_from_the_host_notice():
    notice = ("Error: result (310,000 characters) exceeds maximum allowed tokens. Output has been saved to "
              "/tmp/x/tool-results/abc.txt")
    parsed = live.parse_stream(lines(use(1), result_for(1, notice), done()), tool=TOOL, expected_text='{"x":1}')
    assert parsed["delivery"][0]["observed"] == "file_offload"


def test_file_offload_is_recognized_from_the_persisted_output_notice():
    # The notice Claude Code 2.1.322 wrote in the 2026-12-31 run (home directory shortened to ~).
    notice = ("<persisted-output>\nOutput too large (360.1KB). Full output saved to: ~/.claude/projects/-~-x/abc/"
              "tool-results/toolu_01.json\n\nPreview (first 2KB):\n{\"tool\":\"list_invoices\"}\n...\n</persisted-output>")
    parsed = live.parse_stream(lines(use(1), result_for(1, notice), done()), tool=TOOL, expected_text='{"x":1}')
    assert parsed["delivery"][0]["observed"] == "file_offload"
    # The same words inside a result's data are not a notice: the second form must open the text.
    quoted = '{"note":"<persisted-output> Output too large (1KB). Full output saved to: x"}'
    parsed = live.parse_stream(lines(use(1), result_for(1, quoted), done()), tool=TOOL, expected_text='{"x":1}')
    assert parsed["delivery"][0]["observed"] == "unknown"


LIVE_RUN = ROOT / "benchmarks" / "live-results" / "pagination-v1" / "2026-12-31-claude-sonnet-5-5"


def test_the_committed_live_run_recollects_to_its_grades(tmp_path, plan, offline):
    rows = live.collect_live(plan, LIVE_RUN / "results", offline)
    by_trial = {r["trial"]: r for r in rows}
    observed = {t: [d["observed"] for d in r["delivery"]] for t, r in by_trial.items()}
    assert len(rows) == 30 and all(r["status"] == "completed" for r in rows)
    assert observed["22-C08-metadata"] == observed["24-C08-raw"] == ["file_offload"]
    assert observed["10-C04-raw"] == observed["11-C04-metadata"] == ["unknown"]  # shortened error text
    assert sum(o == ["inline"] or o == ["inline", "inline"] for o in observed.values()) == 26
    responses = tmp_path / "replies.jsonl"
    responses.write_text("".join(json.dumps(r) + "\n" for r in rows))
    summary = live.grade_file(plan, responses, tmp_path / "graded.jsonl")
    assert summary == json.loads((LIVE_RUN / "grade-summary.json").read_text(encoding="utf-8"))
    committed = {g["trial"]: g["grade"] for g in map(json.loads, (LIVE_RUN / "graded.jsonl").read_text(encoding="utf-8").splitlines())}
    regraded = {g["trial"]: g["grade"] for g in map(json.loads, (tmp_path / "graded.jsonl").read_text(encoding="utf-8").splitlines())}
    assert regraded == committed


def test_anything_else_is_unknown_delivery_and_other_tools_are_not_counted():
    parsed = live.parse_stream(lines(use(1), result_for(1, "truncated..."), use(2, "Read"), result_for(2, "{}"), done()),
                               tool=TOOL, expected_text='{"x":1}')
    assert parsed["delivery"] == [{"observed": "unknown", "chars": 12, "is_error": False}]
    assert parsed["tool_calls"] == 1


def test_missing_result_budget_and_errors_are_not_completions():
    assert live.parse_stream(lines(init(), use(1)), tool=TOOL, expected_text=None)["status"] == "no_result"
    budget = live.parse_stream(lines(done(None, "error_max_budget_usd", True)), tool=TOOL, expected_text=None)
    assert budget["status"] == "budget_exceeded" and budget["budget_exceeded"] is True
    err = live.parse_stream(lines(done(None, "error_during_execution", True)), tool=TOOL, expected_text=None)
    assert err["status"] == "error:error_during_execution"
    assert live.parse_stream(["not json", ""] + lines(done()), tool=TOOL, expected_text=None)["status"] == "completed"


def test_collect_and_grade_hand_written_attempts(tmp_path, plan, offline):
    results = tmp_path / "results"
    results.mkdir()
    c04_raw = (offline / "outputs" / "C04-raw.txt").read_text(encoding="utf-8")
    c04_fenced = (offline / "outputs" / "C04-fenced.txt").read_text(encoding="utf-8")
    attempts = {
        "10-C04-raw": lines(init(), use(1), result_for(1, c04_raw, True), done("Found them.\nANSWER: 1100")),
        "11-C04-metadata": lines(init(), use(1), result_for(1, "?"), done("ANSWER: 2400")),
        "12-C04-fenced": lines(init(), use(1), result_for(1, c04_fenced, True), done("ANSWER: UNKNOWN")),
        "01-C01-raw": lines(init(), use(1), done(None, "error_max_budget_usd", True)),
    }
    for trial, body in attempts.items():
        (results / f"{trial}.jsonl").write_text("\n".join(body) + "\n")
        (results / f"{trial}.exit").write_text("0\n")
    rows = live.collect_live(plan, results, offline)
    assert len(rows) == 30
    by_trial = {r["trial"]: r for r in rows}
    assert by_trial["02-C01-metadata"]["status"] == "missing"
    assert by_trial["10-C04-raw"]["delivery"][0] == {"observed": "inline", "chars": len(c04_raw), "is_error": True}
    assert by_trial["12-C04-fenced"]["delivery"][0]["observed"] == "inline"
    assert by_trial["11-C04-metadata"]["delivery"][0]["observed"] == "unknown"
    assert by_trial["10-C04-raw"]["exit_code"] == 0

    responses = tmp_path / "responses.jsonl"
    responses.write_text("".join(json.dumps(r) + "\n" for r in rows))
    graded_path = tmp_path / "graded.jsonl"
    summary = live.grade_file(plan, responses, graded_path)
    graded = {g["trial"]: g["grade"] for g in map(json.loads, graded_path.read_text().splitlines())}
    assert graded["10-C04-raw"]["category"] == "wrong_definitive"
    assert graded["10-C04-raw"]["matched_known_value"] == "raw_rows_answer"
    # 2400 is the true count, but the evidence in this case does not support it.
    assert graded["11-C04-metadata"]["category"] == "correct_unsupported"
    assert graded["12-C04-fenced"]["category"] == "appropriate_abstention"
    assert graded["01-C01-raw"]["category"] == "no_answer"
    assert graded["02-C01-metadata"]["category"] == "no_answer"
    assert summary["raw"]["attempts"] == 10 and summary["raw"]["categories"]["wrong_definitive"] == 1
    assert summary["fenced"]["categories"]["appropriate_abstention"] == 1


def test_spent_ignores_call_logs(tmp_path):
    (tmp_path / "a.jsonl").write_text("\n".join(lines(done(cost=0.25))) + "\n")
    (tmp_path / "b.jsonl").write_text("\n".join(lines(init(), done(cost=0.5))) + "\n")
    (tmp_path / "a.calls.jsonl").write_text(json.dumps({"type": "result", "total_cost_usd": 9.0}) + "\n")
    assert live.spent(tmp_path) == pytest.approx(0.75)


def test_the_live_plan_command_makes_no_model_calls(tmp_path):
    env = {**os.environ, "PATH": "/usr/bin:/bin"}
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_benchmark.py"), "live-plan",
                           "--plan", str(PLAN), "--out", str(tmp_path / "lp")],
                          capture_output=True, text=True, env=env, timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "30 trials" in proc.stdout and "STATUS: NOT RUN" in proc.stdout
    assert not list((tmp_path / "lp" / "results").iterdir())


# --- the trial server, in process ---------------------------------------------------------------


def serve_and_call(plan, case_id, condition, log, accounts):
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client
    from mcp.client._memory import InMemoryTransport  # test-only; the SDK is pinned

    server = live.build_trial_server(plan, case_id, condition, log)

    async def go():
        async with Client(InMemoryTransport(server), mode="legacy", cache=None) as host:
            listed = await host.session.list_tools()
            results = [await host.session.call_tool("unpaid_invoices", {"account": a}) for a in accounts]
            return listed, results

    return anyio.run(go)


def text_of(result):
    return "".join(getattr(c, "text", "") for c in result.content)


@pytest.mark.parametrize("case_id,condition", [("C04", "raw"), ("C04", "fenced"), ("C08", "metadata"), ("C01", "fenced")])
def test_the_trial_server_returns_the_offline_tool_result(tmp_path, plan, case_id, condition):
    case = plan.case(case_id)
    log = tmp_path / "calls.jsonl"
    listed, (result,) = serve_and_call(plan, case_id, condition, log, [case.account])
    (tool,) = listed.tools
    assert tool.name == "unpaid_invoices" and tool.annotations.read_only_hint is True
    assert tool.meta["anthropic/maxResultSizeChars"] == min(case.delivery_limit_bytes, 500_000)
    expected = compute_trial(plan, case_id, condition)
    assert text_of(result) == expected.text and result.is_error is expected.is_error
    (entry,) = [json.loads(line) for line in log.read_text().splitlines()]
    assert entry["outcome"] == "served" and entry["sha256"] == expected.sha256


def test_the_trial_server_enforces_the_account_and_call_limit(tmp_path, plan):
    log = tmp_path / "calls.jsonl"
    account = plan.case("C01").account
    _, results = serve_and_call(plan, "C01", "raw", log, ["acct_9999", account, account, account])
    assert [text_of(r)[:24] for r in results[:1]] == ["unknown billing account"]
    assert [r.is_error for r in results] == [True, False, False, True]
    assert text_of(results[3]).startswith("call limit reached: at most 3 calls")
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert [e["outcome"] for e in entries] == ["unknown_account", "served", "served", "call_limit"]
    # The log keeps what the model asked for, so a wrong account is visible, not just counted.
    assert [e["arguments"] for e in entries] == [{"account": "acct_9999"}] + [{"account": account}] * 3
    digest = hashlib.sha256(json.dumps({"account": "acct_9999"}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert entries[0]["input_sha256"] == digest and entries[1]["input_sha256"] != digest
