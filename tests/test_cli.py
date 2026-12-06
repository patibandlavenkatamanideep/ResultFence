"""CLI exit codes and output, run in-process."""

import json
import sys

import pytest

from resultfence.cli import main


@pytest.mark.parametrize(
    "scenario, code",
    [("healthy", 0), ("page-failure", 3), ("over-budget", 3), ("empty", 0)],
)
def test_demo_exit_codes(scenario, code, capsys):
    assert main(["demo", "--scenario", scenario]) == code
    out = capsys.readouterr().out
    assert f"scenario: {scenario}" in out
    assert ("decision     ALLOW" in out) == (code == 0)


def test_demo_json_report(capsys):
    assert main(["demo", "--scenario", "page-failure", "--json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["fenced"]["decision"] == "BLOCK"
    assert report["fenced"]["counts"] == {"expected": 2400, "observed": 1100, "distinct": 1100}
    assert report["naive"]["invoices"] == 100
    assert report["evidence"]["evidence_id"] == report["fenced"]["evidence_id"]


def test_demo_persists_evidence_and_bundle_then_replays(tmp_path, capsys):
    ev = tmp_path / "ev.jsonl"
    bundle = tmp_path / "run.bundle.json"
    assert main(["demo", "--scenario", "over-budget", "--evidence", str(ev), "--bundle", str(bundle)]) == 3
    assert json.loads(ev.read_text().splitlines()[0])["reasons"] == ["DELIVERY_BUDGET_EXCEEDED"]
    capsys.readouterr()

    assert main(["replay-decision", str(bundle)]) == 0  # a reproduced BLOCK is a successful replay
    assert "AGREE" in capsys.readouterr().out

    doc = json.loads(bundle.read_text())
    doc["recorded"]["decision"] = "ALLOW"
    bundle.write_text(json.dumps(doc))
    assert main(["replay-decision", str(bundle), "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["result"] == "mismatch"

    assert main(["replay-decision", str(ev)]) == 5  # evidence summary: non-replayable
    assert "insufficient" in capsys.readouterr().err


def test_replay_input_errors(tmp_path, capsys):
    assert main(["replay-decision", str(tmp_path / "missing.json")]) == 5
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert main(["replay-decision", str(bad)]) == 5


def test_usage_errors_exit_2():
    with pytest.raises(SystemExit) as e:
        main(["demo", "--scenario", "nope"])
    assert e.value.code == 2


def test_unwritable_evidence_path_blocks_the_healthy_demo(tmp_path, capsys):
    code = main(["demo", "--scenario", "healthy", "--evidence", str(tmp_path / "no" / "ev.jsonl")])
    assert code == 3
    assert "EVIDENCE_WRITE_FAILED" in capsys.readouterr().out


def test_mcp_without_the_optional_sdk_is_reported(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp", None)  # makes `import mcp` raise ImportError
    assert main(["mcp", "demo"]) == 1
    assert "pip install 'resultfence[mcp]'" in capsys.readouterr().err
