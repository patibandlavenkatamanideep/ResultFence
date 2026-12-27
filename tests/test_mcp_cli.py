"""``resultfence mcp`` over real stdio child processes."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from resultfence import cli

SRC = str(Path(__file__).resolve().parents[1] / "src")


def test_scenario_and_fault_lists_match_the_demo_module():
    pytest.importorskip("mcp")
    from resultfence import mcp_demo

    assert cli.MCP_DEMO_SCENARIOS == tuple(sorted(mcp_demo.SCENARIOS))
    assert cli.MCP_FAIL_MODES == mcp_demo.FAIL_MODES


mcp = pytest.importorskip("mcp")


@pytest.mark.parametrize(
    "scenario, code, needle",
    [
        ("healthy", 0, "The fenced answer matches ground truth."),
        ("page-failure", 3, "reasons      PAGE_FETCH_FAILED"),
        ("over-budget", 3, "reasons      DELIVERY_BUDGET_EXCEEDED"),
        ("empty", 0, "$0.00 unpaid across 0 invoices"),
        ("small", 0, "$292,574.80 unpaid across 240 invoices"),
    ],
)
def test_demo_scenarios_over_stdio(scenario, code, needle, capsys, tmp_path):
    ev = tmp_path / "ev.jsonl"
    assert cli.main(["mcp", "demo", "--scenario", scenario, "--evidence", str(ev)]) == code
    out = capsys.readouterr().out
    assert needle in out
    assert "tools seen   unpaid_invoices (list_invoices and void_invoice not exposed)" in out
    record = json.loads(ev.read_text().splitlines()[-1])
    assert record["source"] == "mcp:synthetic-billing/list_invoices"


def test_demo_with_the_newer_protocol_pin(capsys):
    assert cli.main(["mcp", "demo", "--protocol", "2026-07-28", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["upstream_protocol"] == "2026-07-28" and report["fenced"]["count"] == 2400
    assert report["fenced_answer"] == report["ground_truth"]


def test_demo_config_prints_a_loadable_mapping(capsys, tmp_path):
    from resultfence.mcp_config import load_mapping

    assert cli.main(["mcp", "demo-config", "--scenario", "page-failure"]) == 0
    path = tmp_path / "m.json"
    path.write_text(capsys.readouterr().out)
    m = load_mapping(path)
    assert m.upstream.command == "resultfence" and m.upstream.args[:2] == ("mcp", "demo-upstream")
    assert m.tools[0].upstream_tool == "list_invoices"


def _minimal_env():
    env = {"PYTHONPATH": SRC, "PATH": "/usr/bin:/bin"}
    if os.name == "nt":  # Python cannot start on Windows without SYSTEMROOT
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


def _serve(tmp_path, mapping, *, stdin=b""):
    cfg = tmp_path / "mapping.json"
    cfg.write_text(json.dumps(mapping.to_json()))
    return subprocess.run(
        [sys.executable, "-m", "resultfence", "mcp", "serve", "--config", str(cfg), "--evidence", str(tmp_path / "ev.jsonl")],
        input=stdin, capture_output=True, timeout=60, env=_minimal_env(),
    )


def test_serve_fails_closed_when_the_upstream_cannot_start(tmp_path):
    import dataclasses

    from resultfence.mcp_demo import demo_mapping

    m = demo_mapping("healthy")
    broken = dataclasses.replace(m, upstream=dataclasses.replace(m.upstream, command="/nonexistent/billing-server"))
    proc = _serve(tmp_path, broken)
    assert proc.returncode == 1 and proc.stdout == b""
    assert b"mcp serve stopped" in proc.stderr


def test_max_output_bytes_only_lowers_budgets():
    from resultfence.mcp_demo import demo_mapping

    lowered = cli._lower_budgets(demo_mapping("over-budget"), 50_000)
    assert lowered.tools[0].limits.max_output_bytes == 50_000
    kept = cli._lower_budgets(demo_mapping("over-budget"), 10_000_000)
    assert kept.tools[0].limits.max_output_bytes == 128 * 1024


def test_serve_usage_errors(tmp_path):
    for argv in (
        ["mcp", "serve", "--demo", "healthy", "--evidence", "e.jsonl", "--max-output-bytes", "0"],
        ["mcp", "serve", "--evidence", "e.jsonl"],
        ["mcp", "serve", "--demo", "healthy", "--config", "m.json", "--evidence", "e.jsonl"],
        ["mcp", "serve", "--config", str(tmp_path / "missing.json"), "--evidence", "e.jsonl"],
        ["mcp", "serve", "--demo", "healthy"],
    ):
        with pytest.raises(SystemExit) as exc:
            cli.main(argv)
        assert exc.value.code == 2, argv


def test_an_upstream_crash_mid_run_blocks(tmp_path):
    import anyio
    import mcp_types as types
    from mcp import Client, StdioServerParameters

    from resultfence.mcp_demo import demo_mapping

    cfg = tmp_path / "mapping.json"
    cfg.write_text(json.dumps(demo_mapping("page-failure", fail_mode="crash").to_json()))
    ev = tmp_path / "ev.jsonl"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "resultfence", "mcp", "serve", "--config", str(cfg), "--evidence", str(ev)],
        env={"PYTHONPATH": SRC},
    )

    async def go():
        async with Client(params, mode="legacy", cache=None) as host:
            return await host.session.call_tool("unpaid_invoices", {"account": "acct_demo"})

    result = anyio.run(go)
    envelope = json.loads("".join(c.text for c in result.content if isinstance(c, types.TextContent)))
    assert result.is_error is True and envelope["reasons"] == ["PAGE_FETCH_FAILED"]
    record = json.loads(ev.read_text().splitlines()[-1])
    assert record["pages"]["detail"][11]["error_class"] == "mcp_connection_closed"
    assert record["counts"]["observed"] == 1100
