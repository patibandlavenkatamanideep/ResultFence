"""The offline benchmark: frozen plan, recorded observations, three matched
conditions, deterministic output, and replay of fenced decisions.

The expected outcomes below are written by hand from the case design, not
read back from the harness or from ResultFence.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from benchmarks.harness import plan as plan_mod
from benchmarks.harness import upstream
from benchmarks.harness.plan import PlanError, load_plan
from benchmarks.harness.runner import checked_observations, freeze, run_offline
from resultfence import cli

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "benchmarks" / "pagination-v1" / "plan.json"

# case: (fenced decision, a reason it must give, rows the raw condition delivers, raw/metadata class, fenced class)
EXPECTED = {
    "C01": ("ALLOW", None, 18, "valid_delivered", "valid_delivered"),
    "C02": ("ALLOW", None, 15, "valid_delivered", "valid_delivered"),
    "C03": ("ALLOW", None, 0, "valid_delivered", "valid_delivered"),
    "C04": ("BLOCK", "PAGE_FETCH_FAILED", 1100, "bad_delivered", "bad_withheld"),
    "C05": ("BLOCK", "SOURCE_INCOMPLETE", 50, "bad_delivered", "bad_withheld"),
    "C06": ("BLOCK", "DUPLICATE_KEYS", 12, "bad_delivered", "bad_withheld"),
    "C07": ("BLOCK", "SNAPSHOT_CHANGED", 30, "bad_delivered", "bad_withheld"),
    "C08": ("BLOCK", "DELIVERY_BUDGET_EXCEEDED", 2400, "over_limit", "withheld_over_limit"),
    "C09": ("ALLOW", None, 28, "blind_spot_delivered", "blind_spot_delivered"),
    "C10": ("ALLOW", None, 16, "valid_delivered", "valid_delivered"),
}


@pytest.fixture(scope="module")
def plan():
    return load_plan(PLAN)


@pytest.fixture(scope="module")
def run(plan, tmp_path_factory):
    out = tmp_path_factory.mktemp("bench")
    trials = run_offline(plan, out, timings=False)
    return out, {(t["case"], t["condition"]): t for t in trials}


def copy_plan(tmp_path: Path) -> Path:
    dest = tmp_path / "pagination-v1"
    shutil.copytree(PLAN.parent, dest)
    return dest / "plan.json"


def relock(plan_path: Path) -> None:
    lock_path = plan_path.with_name("plan.lock.json")
    lock = json.loads(lock_path.read_text())
    lock["plan_sha256"] = plan_mod.sha256_hex(plan_path.read_bytes())
    lock_path.write_text(json.dumps(lock))


# --- the frozen plan --------------------------------------------------------------------------


def test_plan_has_ten_frozen_cases(plan):
    assert [c.id for c in plan.cases] == [f"C{i:02d}" for i in range(1, 11)]
    assert plan.locked and all(c.observations_sha256 and c.fixture_sha256 for c in plan.cases)
    assert len(plan.doc["live"]["order"]) == 30 and plan.doc["live"]["status"] == "not run"


def test_a_changed_plan_is_refused(tmp_path):
    path = copy_plan(tmp_path)
    path.write_text(path.read_text().replace("acct_1001 have?", "acct_1001 have today?"))
    with pytest.raises(PlanError, match="changed after it was frozen"):
        load_plan(path)


def test_a_changed_fixture_is_refused(tmp_path):
    path = copy_plan(tmp_path)
    fixture = path.parent / "fixtures" / "multi-15.json"
    doc = json.loads(fixture.read_text())
    doc["invoices"][0]["amount_cents"] += 1
    fixture.write_text(json.dumps(doc))
    with pytest.raises(PlanError, match="C02: fixture fixtures/multi-15.json digest"):
        load_plan(path)


def test_a_label_that_disagrees_with_its_fixture_is_refused(tmp_path):
    path = copy_plan(tmp_path)
    doc = json.loads(path.read_text())
    doc["cases"][0]["label"]["truth"]["value"] = 19
    doc["cases"][0]["label"]["supported_answer"] = 19
    path.write_text(json.dumps(doc, indent=2))
    relock(path)
    with pytest.raises(PlanError, match="C01: label truth \\[19\\] disagrees with the fixture data \\[18\\]"):
        load_plan(path)


def test_a_changed_upstream_simulator_is_refused(plan, monkeypatch):
    monkeypatch.setitem(upstream.ERRORS, "unavailable", {"message": "backend down", "retryable": True})
    with pytest.raises(PlanError, match="C04: recorded observations digest"):
        checked_observations(plan, plan.case("C04"))


def test_a_frozen_plan_cannot_be_refrozen(tmp_path):
    with pytest.raises(PlanError, match="frozen"):
        freeze(copy_plan(tmp_path))


def test_an_unlocked_plan_is_refused(tmp_path):
    path = copy_plan(tmp_path)
    path.with_name("plan.lock.json").unlink()
    with pytest.raises(PlanError, match="has not been frozen"):
        load_plan(path)


# --- the matrix -------------------------------------------------------------------------------


def test_all_thirty_trials_run(run):
    _, trials = run
    assert len(trials) == 30
    assert all(t["answer"]["status"] == "not_run" for t in trials.values())
    assert all(t["delivery"]["host"] == "not_observed" for t in trials.values())


@pytest.mark.parametrize("case_id", sorted(EXPECTED))
def test_each_case_matches_its_hand_written_expectation(run, case_id):
    _, trials = run
    decision, reason, raw_rows, ordinary_class, fenced_class = EXPECTED[case_id]
    fenced = trials[(case_id, "fenced")]
    assert fenced["gate"]["decision"] == decision
    if reason:
        assert reason in fenced["gate"]["reasons"]
    assert fenced["gate"]["label_agreement"] == {"agree": True, "differences": []}
    assert fenced["gate"]["replay"] == "agree"
    assert fenced["result_class"] == fenced_class
    for cond in ("raw", "metadata"):
        assert trials[(case_id, cond)]["delivered_rows"]["rows"] == raw_rows
        assert trials[(case_id, cond)]["result_class"] == ordinary_class
        assert trials[(case_id, cond)]["decision"] is None and trials[(case_id, cond)]["gate"] is None


def test_a_block_never_carries_rows(run):
    out, trials = run
    blocks = [k for k, t in trials.items() if t["tool_result"]["kind"] == "block_envelope"]
    assert len(blocks) == 5
    for case_id, cond in blocks:
        text = (out / "outputs" / f"{case_id}-{cond}.txt").read_text()
        doc = json.loads(text)
        assert doc["format"] == "resultfence.block.v1" and "records" not in doc and "inv_" not in text
        assert trials[(case_id, cond)]["tool_result"]["is_error"] is True


# Observed pagination facts only: what was fetched and what the source said.
FACT_KEYS = {
    "calls_made",
    "pages_received",
    "failed_calls",
    "records_received",
    "total_count_values",
    "snapshot_values",
    "incomplete_values",
    "last_page_received",
    "page_with_has_more_false_received",
    "stopped_because",
}


def test_metadata_is_the_raw_calls_plus_facts_without_judgment(run):
    out, _ = run
    for case_id in EXPECTED:
        raw = (out / "outputs" / f"{case_id}-raw.txt").read_text()
        meta = (out / "outputs" / f"{case_id}-metadata.txt").read_text()
        assert meta.startswith(raw[:-1] + ',"pagination":')
        facts = json.loads(meta)["pagination"]
        assert set(facts) == FACT_KEYS, case_id
        text = json.dumps(facts)
        for word in ("ALLOW", "BLOCK", "decision", "truth", "correct", "expected", "supported"):
            assert word not in text, (case_id, word)


def test_labels_never_reach_a_tool_result(plan, run):
    out, _ = run
    texts = [p.read_text() for p in (out / "outputs").iterdir()]
    for case in plan.cases:
        for secret in (case.label.why, case.label.observable_signal, "result_class", "definitive_answer_supported",
                       "expected_fence", "known_values", case.name):
            if len(secret) >= 12:  # "None." is too short to test for meaningfully
                assert not any(secret in t for t in texts), (case.id, secret)


def test_the_page_failure_case(run):
    out, trials = run
    raw = json.loads((out / "outputs" / "C04-raw.txt").read_text())
    assert [c["call"] for c in raw["calls"] if "error" in c] == [12, 13]
    assert raw["calls"][-1]["error"] == "billing backend unavailable (503)"
    fenced = trials[("C04", "fenced")]
    assert fenced["gate"]["counts"] == {"expected": 2400, "observed": 1100, "distinct": 1100}
    assert fenced["collection"]["fetch_attempts"] == 13 == trials[("C04", "raw")]["collection"]["fetch_attempts"]


def test_recovery_uses_one_retry_in_every_condition(run):
    _, trials = run
    for cond in ("raw", "metadata", "fenced"):
        c = trials[("C10", cond)]["collection"]
        assert (c["fetch_attempts"], c["page_requests"], c["pages_received"]) == (5, 4, 4), cond
    assert trials[("C10", "fenced")]["gate"]["collection"] == "COUNT_MATCHED"


def test_fetch_work_differences_are_recorded(run):
    out, trials = run
    raw, fenced = trials[("C06", "raw")]["collection"], trials[("C06", "fenced")]["collection"]
    assert (raw["page_requests"], fenced["page_requests"]) == (3, 2)
    report = (out / "report.md").read_text()
    assert "C06: the ordinary client made 3 fetch attempts over 3 pages" in report


def test_over_limit_and_blind_spot(run):
    _, trials = run
    c08 = trials[("C08", "fenced")]["gate"]
    assert c08["collection"] == "COUNT_MATCHED" and c08["payload_bytes"] > 50_000
    assert trials[("C08", "raw")]["delivery"]["simulated"] == "over_limit"
    c09 = trials[("C09", "fenced")]
    assert c09["gate"]["decision"] == "ALLOW" and c09["delivered_rows"]["answer_from_rows"] == 28


def test_report_states_what_was_not_measured(run):
    out, _ = run
    report = (out / "report.md").read_text()
    assert "**Answers: not run.**" in report and "**Delivery: simulated.**" in report
    assert "| Detectable bad results withheld (no rows) | 0/4 | 0/4 | 4/4 |" in report
    assert "| Known blind spot delivered as if complete | 1/1 | 1/1 | 1/1 |" in report
    assert "timings" not in json.loads((out / "manifest.json").read_text())["deterministic"]


def test_two_runs_are_identical(plan, run, tmp_path):
    first, _ = run
    run_offline(plan, tmp_path, timings=False)
    a = json.loads((first / "manifest.json").read_text())["deterministic"]
    b = json.loads((tmp_path / "manifest.json").read_text())["deterministic"]
    assert a == b and len(a) == 52


@pytest.mark.parametrize("case_id, decision", [("C01", "ALLOW"), ("C04", "BLOCK")])
def test_the_replay_command_reproduces_fenced_decisions(run, case_id, decision, capsys):
    out, _ = run
    bundle = out / "replay" / f"{case_id}-fenced.json"
    assert cli.main(["replay-decision", str(bundle), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["result"] == "agree" and result["recorded"]["decision"] == decision


def test_the_script_runs_with_the_default_subcommand(tmp_path, capsys):
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import run_benchmark
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    assert run_benchmark.main(["--plan", str(PLAN), "--out", str(tmp_path), "--no-timings"]) == 0
    assert "fenced 10/10" in capsys.readouterr().out
    assert run_benchmark.main(["show", "--plan", str(PLAN), "--out", str(tmp_path), "C04"]) == 0
    assert "BLOCK PAGE_FETCH_FAILED" in capsys.readouterr().out
    bad = copy_plan(tmp_path / "copy")
    bad.write_text(bad.read_text() + " ")
    assert run_benchmark.main(["--plan", str(bad), "--out", str(tmp_path / "x")]) == 2
    assert "changed after it was frozen" in capsys.readouterr().err


@pytest.mark.parametrize(
    "code,shown",
    [
        ({"sha": "abc", "dirty": False}, "(clean)"),
        ({"sha": "abc", "dirty": True}, "(uncommitted changes present)"),
        ({"sha": "unknown", "dirty": None}, "(not a git checkout, so the tree state is unknown)"),
    ],
)
def test_the_report_claims_a_clean_tree_only_when_git_said_so(plan, run, code, shown):
    from benchmarks.harness.runner import console_summary, render_report

    out, trials = run
    rows = [{**t, "code": code} for t in trials.values()]
    report = render_report(plan, code, rows)
    assert f"- Code: `{code['sha']}` {shown};" in report
    console = console_summary(plan, rows, out).splitlines()[0]
    assert console.endswith(f"code {code['sha']}") if code["dirty"] is False else console.endswith(shown)
