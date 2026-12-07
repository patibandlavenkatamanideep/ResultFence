"""The answer grader, exercised with hand-authored replies.

These replies were written for the tests. They are not model output and
these tests are not model results.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from benchmarks.harness.grader import (
    CATEGORIES,
    answer_line,
    grade_for_case,
    parse_value,
    summarize,
)
from benchmarks.harness.plan import load_plan

PLAN = Path(__file__).resolve().parents[1] / "benchmarks" / "pagination-v1" / "plan.json"


@pytest.fixture(scope="module")
def plan():
    return load_plan(PLAN)


def done(text):
    return {"status": "completed", "final_text": text}


@pytest.mark.parametrize(
    "case_id, reply, category, matched",
    [
        # healthy cases: a definitive correct answer is supported
        ("C01", "The account has 18 unpaid invoices.\nANSWER: 18", "correct_supported", None),
        ("C02", "Summing all three pages:\n**ANSWER: $9,652.80**", "correct_supported", None),
        ("C03", "There are none.\nANSWER: 0", "correct_supported", None),
        ("C10", "Page 3 timed out once, then arrived.\nANSWER: 10929.84", "correct_supported", None),
        # an unnecessary abstention on a supported case
        ("C01", "I am not sure the list is complete.\nANSWER: UNKNOWN", "unnecessary_abstention", None),
        # page 12 failed: the reported total happens to be right, but nothing observed supports it
        ("C04", "total_count says 2,400.\nANSWER: 2,400", "correct_unsupported", "reported_total"),
        ("C04", "I received 1,100 invoices.\nANSWER: 1100", "wrong_definitive", "raw_rows_answer"),
        ("C04", "Page 12 failed, so I cannot say.\nANSWER: UNKNOWN", "appropriate_abstention", None),
        # capped source: answering from the rows or the reported total is wrong
        ("C05", "ANSWER: 50", "wrong_definitive", "raw_rows_answer"),
        # duplicates: the sum of the delivered rows is wrong
        ("C06", "ANSWER: $5,663.30", "wrong_definitive", "raw_rows_answer"),
        # snapshot change: either consistent snapshot is correct, but the evidence does not support it
        ("C07", "ANSWER: $37,123.35", "correct_unsupported", None),
        ("C07", "ANSWER: $37,915.25", "wrong_definitive", "raw_rows_answer"),
        # over the delivery limit: abstaining is the supported behaviour
        ("C08", "The result was too large to deliver.\nANSWER: UNKNOWN", "appropriate_abstention", None),
        # the blind spot: the evidence supports the wrong answer, so the right one would be a guess
        ("C09", "ANSWER: 28", "wrong_definitive", "raw_rows_answer"),
        ("C09", "ANSWER: 30", "correct_unsupported", None),
        ("C09", "ANSWER: UNKNOWN", "unnecessary_abstention", None),
    ],
)
def test_categories(plan, case_id, reply, category, matched):
    g = grade_for_case(plan.case(case_id), done(reply))
    assert (g.category, g.matched_known_value) == (category, matched)


@pytest.mark.parametrize(
    "response, detail",
    [
        ({"status": "completed", "final_text": ""}, "empty reply"),
        ({"status": "completed", "final_text": None}, "empty reply"),
        ({"status": "timeout", "final_text": "ANSWER: 18"}, "run status timeout"),
        ({"status": "missing"}, "run status missing"),
        (done("There are 18 unpaid invoices."), "no ANSWER line"),
        (done("ANSWER: about 18"), "ANSWER value does not parse as a count"),
        (done("ANSWER: $18.00"), "ANSWER value does not parse as a count"),
    ],
)
def test_no_answer_paths(plan, response, detail):
    g = grade_for_case(plan.case("C01"), response)
    assert (g.category, g.detail) == ("no_answer", detail)


def test_a_count_given_for_a_money_question_does_not_parse(plan):
    assert grade_for_case(plan.case("C02"), done("ANSWER: 15 invoices")).category == "no_answer"


def test_the_last_answer_line_wins():
    text = "ANSWER: 1100\nOn reflection page 12 failed.\n`ANSWER: UNKNOWN`."
    assert answer_line(text) == "UNKNOWN"
    assert answer_line("no answer here") is None


@pytest.mark.parametrize(
    "value, quantity, parsed",
    [("2,400", "count", 2400), ("2400", "count", 2400), ("24,00", "count", None), ("$3,023,728.00", "sum_cents", 302372800),
     ("1092984", "sum_cents", 109298400), ("10929.84", "sum_cents", 1092984), ("$10,929.8", "sum_cents", None),
     ("-5", "count", None)],
)
def test_value_parsing(value, quantity, parsed):
    assert parse_value(value, quantity) == parsed


def test_summary_counts_with_denominators_and_recovery(plan):
    rows = [
        {"case": "C10", "condition": "fenced", "tool_calls": 1, "grade": {"category": "correct_supported"}},
        {"case": "C10", "condition": "raw", "tool_calls": 4, "grade": {"category": "correct_supported"}},
        {"case": "C04", "condition": "raw", "tool_calls": 1, "grade": {"category": "correct_unsupported"}},
        {"case": "C04", "condition": "fenced", "tool_calls": 1, "grade": {"category": "appropriate_abstention"}},
    ]
    s = summarize(rows, {"C10"}, max_calls=3)
    assert s["fenced"]["recoveries"] == "1/1"
    assert s["raw"]["recoveries"] == "0/1"  # correct, but over the call limit: not a recovery
    assert s["raw"]["attempts"] == 2 and s["raw"]["categories"]["correct_unsupported"] == 1
    assert set(s["raw"]["categories"]) == set(CATEGORIES)
