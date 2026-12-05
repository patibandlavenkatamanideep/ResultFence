"""Cursor contract: valid sequences allow, every detectable fault blocks with a
distinct diagnostic."""

import json

import pytest

from resultfence import Allowed, Blocked, CursorContract, Policy

from helpers import CURSOR_BARE, cursor_pages, make_items, run_fence


def codes(outcome):
    return outcome.reasons if isinstance(outcome, Blocked) else ()


def test_healthy_multi_page_count_matched():
    o, sink, script = run_fence(cursor_pages(35))
    assert isinstance(o, Allowed)
    assert o.collection.value == "COUNT_MATCHED" and o.count == 35
    # Continuation used the advertised cursors, bound to the original scope.
    assert [r.params.get("cursor") for r in script.requests] == [None, "cur_2", "cur_3", "cur_4"]
    assert all(r.params["tenant"] == "t-1" and r.params["limit"] == 10 for r in script.requests)


def test_bytes_and_text_bodies_are_accepted():
    pages = [json.dumps(p).encode() for p in cursor_pages(15)]
    pages[1] = pages[1].decode()
    o, _, _ = run_fence(pages)
    assert isinstance(o, Allowed) and o.count == 15


# --- exhaustion vs. strict total --------------------------------------------


def test_no_total_allows_on_exhaustion_but_blocks_when_total_required():
    pages = cursor_pages(25, total=False, snapshot=None)
    o, _, _ = run_fence(pages, contract=CURSOR_BARE)
    assert isinstance(o, Allowed) and o.collection.value == "EXHAUSTED"

    o, _, _ = run_fence(pages, contract=CURSOR_BARE, policy=Policy(require_total=True))
    assert isinstance(o, Blocked)
    assert o.collection.value == "EXHAUSTED"
    assert codes(o) == ("POLICY_ASSURANCE_UNAVAILABLE",)


def test_no_snapshot_stays_not_provided_and_blocks_when_required():
    pages = cursor_pages(25, total=True, snapshot=None)
    contract = CursorContract(name="t", page_size=10, total_field="total_count")
    o, _, _ = run_fence(pages, contract=contract)
    assert isinstance(o, Allowed) and o.consistency.value == "NOT_PROVIDED"

    o, _, _ = run_fence(pages, contract=contract, policy=Policy(require_snapshot=True))
    assert isinstance(o, Blocked) and o.consistency.value == "NOT_PROVIDED"
    assert codes(o) == ("POLICY_ASSURANCE_UNAVAILABLE",)


def test_source_omits_declared_snapshot_on_every_page():
    o, _, _ = run_fence(cursor_pages(25, snapshot=None))
    assert isinstance(o, Allowed) and o.consistency.value == "NOT_PROVIDED"


# --- page failures ----------------------------------------------------------


@pytest.mark.parametrize("failed_page", [1, 2, 4])  # first, middle, final of 4
def test_page_failure_anywhere_blocks_without_payload(failed_page):
    from resultfence import TransientFetchError

    o, sink, script = run_fence(cursor_pages(35), failures={failed_page: [TransientFetchError()] * 5})
    assert isinstance(o, Blocked)
    assert codes(o) == ("PAGE_FETCH_FAILED",)
    assert o.collection.value == "PARTIAL"
    assert o.counts["observed"] == 10 * (failed_page - 1)
    detail = sink.records[0]["pages"]["detail"][-1]
    assert detail["page"] == failed_page and detail["attempts"] == 2


@pytest.mark.parametrize(
    "body, code",
    [
        (b"\xff\xfe not utf-8", "PAGE_DECODE_FAILED"),
        (b'{"data": [', "PAGE_JSON_INVALID"),
        ('{"data": [], "has_more": NaN}', "PAGE_JSON_INVALID"),
        ('{"data": [], "has_more": false, "has_more": true}', "PAGE_JSON_INVALID"),
        ("[1, 2]", "PAGE_BODY_INVALID"),
        ({"has_more": False}, "PAGE_BODY_INVALID"),
        ({"data": {"id": "x"}, "has_more": False}, "PAGE_BODY_INVALID"),
        ({"data": ["x"], "has_more": False}, "PAGE_BODY_INVALID"),
        ({"data": [{"id": "a", "v": float("nan")}], "has_more": False}, "PAGE_BODY_INVALID"),
        ({"data": [{"id": "a", "v": object()}], "has_more": False}, "PAGE_BODY_INVALID"),
        (None, "PAGE_BODY_INVALID"),
    ],
)
def test_unreadable_bodies_are_distinguished(body, code):
    pages = cursor_pages(15, total=False, snapshot=None)
    pages[1] = body
    o, _, _ = run_fence(pages, contract=CURSOR_BARE)
    assert isinstance(o, Blocked)
    assert codes(o) == (code,)
    assert o.collection.value == "PARTIAL"


# --- continuation metadata --------------------------------------------------


def test_missing_has_more():
    pages = cursor_pages(25)
    del pages[1]["has_more"]
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_MISSING",) and o.collection.value == "UNVERIFIABLE"


@pytest.mark.parametrize("value", ["false", 0, 1, "true"])
def test_has_more_must_be_a_real_boolean(value):
    pages = cursor_pages(25)
    pages[-1]["has_more"] = value
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_INVALID",)


def test_null_has_more_is_missing_not_terminal():
    pages = cursor_pages(25)
    pages[-1]["has_more"] = None
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_MISSING",)


def test_more_without_cursor_is_missing():
    pages = cursor_pages(25)
    pages[0]["next_cursor"] = None
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_MISSING",)


@pytest.mark.parametrize("value", ["", "   ", 7, ["c"]])
def test_malformed_cursor(value):
    pages = cursor_pages(25)
    pages[0]["next_cursor"] = value
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_INVALID",)


def test_terminal_page_advertising_a_cursor_conflicts():
    pages = cursor_pages(25)
    pages[-1]["next_cursor"] = "cur_99"
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_CONFLICT",)
    assert o.collection.value == "UNVERIFIABLE"


def test_repeated_cursor_never_allows_even_if_totals_look_right():
    pages = cursor_pages(30)
    pages[2]["next_cursor"] = "cur_2"  # page 3 points back to page 2
    pages[2]["has_more"] = True
    o, _, script = run_fence(pages)
    assert codes(o) == ("CURSOR_REPEATED",)
    assert len(script.requests) == 3  # stopped instead of looping


def test_self_referencing_cursor_is_repeated():
    pages = cursor_pages(30)
    pages[1]["next_cursor"] = "cur_2"  # page 2 was requested with cur_2
    o, _, _ = run_fence(pages)
    assert codes(o) == ("CURSOR_REPEATED",)


def test_empty_page_claiming_more_is_refused():
    pages = cursor_pages(20)
    pages.insert(1, {"data": [], "has_more": True, "next_cursor": "cur_x", "total_count": 20, "snapshot": "snap-A"})
    o, _, _ = run_fence(pages)
    assert codes(o) == ("EMPTY_PAGE_WITH_MORE",)


def test_explicit_incomplete_flag_wins_over_count_agreement():
    contract = CursorContract(
        name="t", page_size=10, total_field="total_count", snapshot_field="snapshot", incomplete_field="incomplete_results"
    )
    pages = cursor_pages(25, incomplete=False)
    o, _, _ = run_fence(pages, contract=contract)
    assert isinstance(o, Allowed)

    pages[-1]["incomplete_results"] = True  # counts and terminal signal still agree
    o, _, _ = run_fence(pages, contract=contract)
    assert codes(o) == ("SOURCE_INCOMPLETE",) and o.collection.value == "PARTIAL"

    pages[-1]["incomplete_results"] = "no"
    o, _, _ = run_fence(pages, contract=contract)
    assert codes(o) == ("METADATA_INVALID",)


# --- keys ------------------------------------------------------------------


def test_duplicate_across_pages_is_not_deduplicated_into_a_match():
    items = make_items(20)
    items[15] = dict(items[3])  # same id twice; 20 rows, total 20
    o, _, _ = run_fence(cursor_pages(20, items=items))
    assert isinstance(o, Blocked)
    assert "DUPLICATE_KEYS" in codes(o)


def test_duplicate_within_page_with_self_consistent_total():
    items = make_items(10) + [dict(make_items(10)[0])]
    o, _, _ = run_fence(cursor_pages(11, page_size=11, items=items))
    assert "DUPLICATE_KEYS" in codes(o)


@pytest.mark.parametrize("bad", [None, "", "  ", 17, True, {"x": 1}])
def test_invalid_string_keys(bad):
    items = make_items(15)
    items[12]["id"] = bad
    o, _, _ = run_fence(cursor_pages(15, items=items))
    assert codes(o) == ("KEY_INVALID",)


def test_missing_key():
    items = make_items(15)
    del items[4]["id"]
    o, _, _ = run_fence(cursor_pages(15, items=items))
    assert codes(o) == ("KEY_INVALID",)


def test_int_and_string_keys_never_merge():
    contract = CursorContract(name="t", page_size=10, key_type="int", total_field="total_count")
    items = [{"id": i} for i in range(1, 16)]
    o, _, _ = run_fence(cursor_pages(15, items=items, snapshot=None), contract=contract)
    assert isinstance(o, Allowed)
    items[14]["id"] = "15"  # same digits, different type: invalid for an int contract
    o, _, _ = run_fence(cursor_pages(15, items=items, snapshot=None), contract=contract)
    assert codes(o) == ("KEY_INVALID",)


def test_key_values_differing_only_by_case_or_space_stay_distinct():
    items = [{"id": "A"}, {"id": "a"}, {"id": "a "}, {"id": " a"}]
    o, _, _ = run_fence(cursor_pages(4, items=items))
    assert isinstance(o, Allowed) and o.count == 4


# --- totals ----------------------------------------------------------------


def test_total_changing_between_pages():
    pages = cursor_pages(30)
    pages[1]["total_count"] = 31
    o, _, _ = run_fence(pages)
    assert codes(o) == ("TOTAL_CHANGED",)


def test_total_missing_on_one_page():
    pages = cursor_pages(30)
    del pages[2]["total_count"]
    o, _, _ = run_fence(pages)
    assert codes(o) == ("METADATA_MISSING",)


@pytest.mark.parametrize("bad", [-1, "30", 30.0, True])
def test_total_malformed(bad):
    pages = cursor_pages(30)
    for p in pages:
        p["total_count"] = bad
    o, _, _ = run_fence(pages)
    assert "METADATA_INVALID" in codes(o)


def test_terminal_but_fewer_records_than_total():
    pages = cursor_pages(30)
    for p in pages:
        p["total_count"] = 31
    o, _, _ = run_fence(pages)
    assert codes(o) == ("COUNT_MISMATCH",)
    assert o.counts == {"expected": 31, "observed": 30, "distinct": 30}


def test_approximate_total_on_cursor_contract_falls_back_to_exhaustion_only():
    contract = CursorContract(name="t", page_size=10, total_field="total_count", total_exact_field="total_is_exact")
    pages = cursor_pages(25, snapshot=None)
    for p in pages:
        p["total_is_exact"] = False
        p["total_count"] = 1000  # an estimate; not compared
    o, _, _ = run_fence(pages, contract=contract)
    assert isinstance(o, Allowed) and o.collection.value == "EXHAUSTED"
    o, _, _ = run_fence(pages, contract=contract, policy=Policy(require_total=True))
    assert codes(o) == ("POLICY_ASSURANCE_UNAVAILABLE",)


# --- snapshot ---------------------------------------------------------------


@pytest.mark.parametrize("changed_page", [2, 4])  # middle and last of 4
def test_snapshot_change_always_blocks_and_collection_is_reported_separately(changed_page):
    pages = cursor_pages(35)
    for p in pages[changed_page - 1 :]:
        p["snapshot"] = "snap-B"
    o, _, script = run_fence(pages)
    assert isinstance(o, Blocked)
    assert o.consistency.value == "CHANGED" and codes(o) == ("SNAPSHOT_CHANGED",)
    # Collection ran to its terminal page and is judged on its own terms.
    assert len(script.requests) == 4
    assert o.collection.value == "COUNT_MATCHED"


def test_snapshot_change_plus_a_collection_fault_reports_both():
    pages = cursor_pages(35)
    pages[1]["snapshot"] = "snap-B"
    del pages[2]["has_more"]
    o, _, _ = run_fence(pages)
    assert codes(o) == ("SNAPSHOT_CHANGED", "METADATA_MISSING")
    assert o.collection.value == "UNVERIFIABLE" and o.consistency.value == "CHANGED"


def test_snapshot_missing_halfway_is_unknown_not_verified():
    pages = cursor_pages(30)
    del pages[1]["snapshot"]
    o, _, _ = run_fence(pages)
    assert isinstance(o, Allowed) and o.consistency.value == "UNKNOWN"
    o, _, _ = run_fence(pages, policy=Policy(require_snapshot=True))
    assert codes(o) == ("POLICY_ASSURANCE_UNAVAILABLE",)


# --- last_key cursors --------------------------------------------------------


def test_cursor_derived_from_last_record_key():
    contract = CursorContract(
        name="stripe-like", page_size=10, cursor_source="last_key", next_cursor_field=None, cursor_param="starting_after"
    )
    pages = cursor_pages(25, total=False, snapshot=None)
    for p in pages:
        del p["next_cursor"]
    o, _, script = run_fence(pages, contract=contract)
    assert isinstance(o, Allowed) and o.collection.value == "EXHAUSTED"
    assert [r.params.get("starting_after") for r in script.requests] == [None, "inv_00010", "inv_00020"]

    pages[1]["data"][-1]["id"] = pages[0]["data"][-1]["id"]  # last key repeats the previous cursor
    o, _, _ = run_fence(pages, contract=contract)
    assert "CURSOR_REPEATED" in codes(o)


# --- what the application can never see --------------------------------------


def test_blocked_envelope_has_no_rows_cursors_or_scope_values():
    pages = cursor_pages(30)
    pages[2]["snapshot"] = "snap-B"
    o, sink, _ = run_fence(pages, scope={"tenant": "acme-secret-tenant"})
    text = o.to_json() + json.dumps(sink.records)
    for raw in ("inv_0", "cur_", "snap-", "acme-secret-tenant"):
        assert raw not in text
