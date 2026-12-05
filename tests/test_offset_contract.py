"""Offset contract with an exact total."""

import pytest

from resultfence import Allowed, Blocked, OffsetContract

from helpers import OFFSET, make_items, offset_pages, run_fence


def codes(o):
    return o.reasons if isinstance(o, Blocked) else ()


def test_healthy_offset_run():
    o, _, script = run_fence(offset_pages(35), contract=OFFSET)
    assert isinstance(o, Allowed)
    assert o.collection.value == "COUNT_MATCHED" and o.count == 35
    assert [r.params["offset"] for r in script.requests] == [0, 10, 20, 30]


def test_exact_multiple_of_page_size_stops_without_an_extra_request():
    o, _, script = run_fence(offset_pages(30), contract=OFFSET)
    assert isinstance(o, Allowed) and len(script.requests) == 3


def test_zero_total_with_empty_page():
    o, _, _ = run_fence(offset_pages(0), contract=OFFSET)
    assert isinstance(o, Allowed) and o.count == 0


def test_short_pages_advance_by_records_returned():
    items = make_items(25)
    pages = [
        {"items": items[0:7], "total": 25, "offset": 0},
        {"items": items[7:17], "total": 25, "offset": 7},
        {"items": items[17:25], "total": 25, "offset": 17},
    ]
    o, _, script = run_fence(pages, contract=OFFSET)
    assert isinstance(o, Allowed)
    assert [r.params["offset"] for r in script.requests] == [0, 7, 17]


def test_one_based_origin():
    contract = OffsetContract(name="t", page_size=10, origin=1, returned_offset_field="offset")
    items = make_items(15)
    pages = [{"items": items[:10], "total": 15, "offset": 1}, {"items": items[10:], "total": 15, "offset": 11}]
    o, _, _ = run_fence(pages, contract=contract)
    assert isinstance(o, Allowed)


def test_gap_in_returned_positions():
    pages = offset_pages(30)
    pages[1]["offset"] = 12
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert codes(o) == ("OFFSET_GAP",) and o.collection.value == "PARTIAL"


def test_nonadvancing_offset_server_ignores_the_offset():
    pages = offset_pages(30)
    pages[1] = dict(pages[0])  # page 2 request served page 1 again
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert codes(o) == ("OFFSET_NOT_ADVANCING",)


def test_without_echo_overlap_is_caught_by_keys():
    contract = OffsetContract(name="t", page_size=10)
    pages = offset_pages(30, echo=False)
    pages[1] = dict(pages[0])
    o, _, _ = run_fence(pages, contract=contract)
    assert "DUPLICATE_KEYS" in codes(o)


def test_without_echo_a_skip_is_caught_before_coverage():
    """Server skips 5 rows on page 2. Coverage never reaches the total
    honestly: the run ends on an empty page before the total."""
    contract = OffsetContract(name="t", page_size=10)
    items = make_items(30)
    pages = [
        {"items": items[0:10], "total": 30},
        {"items": items[15:25], "total": 30},
        {"items": items[25:30], "total": 30},
        {"items": [], "total": 30},
    ]
    o, _, _ = run_fence(pages, contract=contract)
    assert codes(o) == ("EMPTY_PAGE_WITH_MORE",)


def test_missing_total_blocks():
    pages = offset_pages(20)
    del pages[0]["total"]
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert codes(o) == ("METADATA_MISSING",)


def test_total_changes():
    pages = offset_pages(30)
    pages[2]["total"] = 31
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert codes(o) == ("TOTAL_CHANGED",)


def test_negative_total_is_invalid():
    pages = offset_pages(10)
    pages[0]["total"] = -1
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert codes(o) == ("METADATA_INVALID",)


def test_approximate_or_capped_total_never_qualifies():
    contract = OffsetContract(name="t", page_size=10, returned_offset_field="offset", total_exact_field="total_exact")
    o, _, _ = run_fence(offset_pages(20, exact=True), contract=contract)
    assert isinstance(o, Allowed)
    o, _, _ = run_fence(offset_pages(20, exact=False), contract=contract)
    assert "TOTAL_NOT_EXACT" in codes(o) and o.collection.value == "UNVERIFIABLE"
    pages = offset_pages(20)  # exactness flag missing entirely
    o, _, _ = run_fence(pages, contract=contract)
    assert "TOTAL_NOT_EXACT" in codes(o)


def test_more_records_than_total():
    pages = offset_pages(20)
    for p in pages:
        p["total"] = 15
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert "COUNT_MISMATCH" in codes(o)


def test_empty_first_page_with_nonzero_total():
    o, _, _ = run_fence([{"items": [], "total": 5, "offset": 0}], contract=OFFSET)
    assert codes(o) == ("EMPTY_PAGE_WITH_MORE",)


@pytest.mark.parametrize("value", [None, "10", -3])
def test_returned_offset_missing_or_malformed(value):
    pages = offset_pages(20)
    pages[1]["offset"] = value
    o, _, _ = run_fence(pages, contract=OFFSET)
    assert codes(o) == ("METADATA_MISSING",) if value is None else codes(o) == ("METADATA_INVALID",)
