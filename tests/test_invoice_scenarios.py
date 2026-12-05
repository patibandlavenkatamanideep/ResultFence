"""Acceptance: the invoice example, healthy / interrupted / cannot-fit / empty."""

import json

import pytest

from resultfence import Allowed, Blocked, InMemoryEvidenceSink
from resultfence.demo import (
    BILLING_CONTRACT,
    DEMO_SCOPE,
    SyntheticBillingAPI,
    aggregate,
    make_invoices,
    one_call_client,
    run_scenario,
)
from resultfence import Limits, ResultFence, Source


def test_healthy_run_releases_all_2400_invoices_with_evidence():
    sink = InMemoryEvidenceSink()
    r = run_scenario("healthy", sink=sink)
    o = r.outcome
    assert isinstance(o, Allowed)
    assert (o.collection.value, o.consistency.value, o.delivery.value) == (
        "COUNT_MATCHED",
        "SNAPSHOT_VERIFIED",
        "FITS_BUDGET",
    )
    records = o.records()
    assert len(records) == 2400
    assert len({rec["id"] for rec in records}) == 2400
    assert r.fenced_answer == r.ground_truth  # unchanged aggregation, right answer

    [ev] = sink.records
    assert ev["evidence_id"] == o.evidence_id
    assert ev["decision"] == "ALLOW"
    assert ev["counts"] == {"expected": 2400, "observed": 2400, "distinct": 2400}
    assert ev["pages"]["attempted"] == 24 and ev["pages"]["attempts"] == 24
    # The budget check measured exactly the bytes handed over.
    assert ev["bytes"]["payload"] == len(o.payload)
    assert json.loads(o.payload)["count"] == 2400


def test_ordinary_one_call_client_is_silently_partial():
    invoices = make_invoices(2400)
    naive = one_call_client(SyntheticBillingAPI(invoices))
    assert naive["invoices"] == 100 and naive["has_more_ignored"] is True
    assert naive["unpaid_cents"] != aggregate(invoices)["unpaid_cents"]


def test_page_12_failure_blocks_with_no_rows_and_explains():
    sink = InMemoryEvidenceSink()
    r = run_scenario("page-failure", sink=sink)
    o = r.outcome
    assert isinstance(o, Blocked)
    assert not hasattr(o, "records") and not hasattr(o, "payload")
    assert o.collection.value == "PARTIAL"
    assert o.delivery.value == "NOT_CHECKED"
    assert o.reasons == ("PAGE_FETCH_FAILED",)
    assert o.counts == {"expected": 2400, "observed": 1100, "distinct": 1100}
    assert "Page 12" in o.explanation and "2 attempts" in o.explanation
    assert o.recovery_hints and o.evidence_id

    [ev] = sink.records
    failed = ev["pages"]["detail"][-1]
    assert failed == {"page": 12, "attempts": 2, "status": "fetch_failed", "records": 0, "error_class": "transient"}
    assert ev["pages"]["ok"] == 11
    assert ev["findings"][0]["page"] == 12

    envelope = o.to_json()
    assert "inv_" not in envelope and "cur_" not in envelope and '"records"' not in envelope


def test_over_budget_collects_everything_but_refuses_delivery():
    sink = InMemoryEvidenceSink()
    r = run_scenario("over-budget", sink=sink)
    o = r.outcome
    assert isinstance(o, Blocked)
    assert o.collection.value == "COUNT_MATCHED"  # collection succeeded
    assert o.delivery.value == "OVER_BUDGET"  # refused before exposure; not "truncated"
    assert o.reasons == ("DELIVERY_BUDGET_EXCEEDED",)
    [ev] = sink.records
    assert ev["bytes"]["payload"] > ev["bytes"]["budget"] == 128 * 1024
    assert ev["counts"]["observed"] == 2400


def test_empty_scope_is_a_clean_allow_not_a_failure():
    r = run_scenario("empty")
    o = r.outcome
    assert isinstance(o, Allowed)
    assert o.collection.value == "COUNT_MATCHED"
    assert o.records() == []
    assert r.fenced_answer == {"invoices": 0, "unpaid_cents": 0}


def test_first_page_failure_is_never_an_empty_result():
    r_fail = run_scenario("healthy")  # baseline for contrast
    assert isinstance(r_fail.outcome, Allowed)
    api = SyntheticBillingAPI(make_invoices(2400), fail_pages=(1,))
    fence = ResultFence(
        Source("billing", api.fetch, read_only=True, retryable=True),
        BILLING_CONTRACT,
        sink=InMemoryEvidenceSink(),
        limits=Limits(retry_delay_seconds=0),
    )
    o = fence.fetch(DEMO_SCOPE)
    assert isinstance(o, Blocked)
    assert o.collection.value == "PARTIAL"
    assert o.counts == {"expected": None, "observed": 0, "distinct": 0}


def test_self_consistent_omission_is_a_documented_blind_spot():
    """The source drops one invoice and reports a total of 2,399 on every
    page. Nothing observable is wrong, so the declared contract allows it.
    Against ground truth this is a blind spot, not a passing detection."""
    invoices = make_invoices(2400)
    api = SyntheticBillingAPI(invoices, omit_ids={"inv_01234"})
    fence = ResultFence(
        Source("billing", api.fetch, read_only=True), BILLING_CONTRACT, sink=InMemoryEvidenceSink()
    )
    o = fence.fetch(DEMO_SCOPE)
    assert isinstance(o, Allowed)
    assert o.count == 2399
    assert aggregate(o.records()) != aggregate(invoices)  # wrong vs. ground truth: blind spot


@pytest.mark.parametrize("scenario", ["healthy", "page-failure", "over-budget", "empty"])
def test_demo_bundle_replays_to_the_same_decision(scenario):
    from resultfence import replay_decision

    r = run_scenario(scenario, capture_replay=True)
    result = replay_decision(json.loads(json.dumps(r.outcome.replay_bundle)))
    assert result.agree, result.differences
