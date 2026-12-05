"""The delivery check measures the exact emitted bytes, and only those bytes
are exposed."""

import json

import pytest

from resultfence import (
    Allowed,
    Blocked,
    HandoffRequired,
    InMemoryEvidenceSink,
    Limits,
    Policy,
    accept_handoff,
)

from helpers import cursor_pages, run_fence

MULTIBYTE = [{"id": f"r{i}", "name": "Ødegaard Café 桜 🍣", "amount_cents": i} for i in range(1, 13)]


def payload_size(pages):
    o, _, _ = run_fence(pages, limits=Limits(max_output_bytes=1 << 30, retry_delay_seconds=0))
    assert isinstance(o, Allowed)
    return len(o.payload), o


def test_budget_counts_utf8_bytes_of_the_whole_envelope():
    pages = cursor_pages(12, items=MULTIBYTE)
    size, o = payload_size(pages)
    text = o.payload.decode("utf-8")
    assert size == len(text.encode("utf-8")) > len(text)  # bytes, not characters
    assert "Ødegaard Café 桜 🍣" in text  # emitted as UTF-8, not \\u escapes
    doc = json.loads(o.payload)
    assert set(doc) == {"format", "decision", "collection", "consistency", "evidence_id", "count", "records"}


def test_exactly_at_the_cap_is_allowed_and_one_byte_over_is_refused():
    pages = cursor_pages(12, items=MULTIBYTE)
    size, _ = payload_size(pages)

    o, sink, _ = run_fence(pages, limits=Limits(max_output_bytes=size, retry_delay_seconds=0))
    assert isinstance(o, Allowed) and len(o.payload) == size
    assert sink.records[0]["bytes"] == {"payload": size, "budget": size}

    o, sink, _ = run_fence(pages, limits=Limits(max_output_bytes=size - 1, retry_delay_seconds=0))
    assert isinstance(o, Blocked)
    assert o.reasons == ("DELIVERY_BUDGET_EXCEEDED",) and o.delivery.value == "OVER_BUDGET"
    assert f"{size:,} bytes" in o.explanation
    assert sink.records[0]["bytes"] == {"payload": size, "budget": size - 1}


def test_records_are_parsed_from_the_checked_bytes():
    o, _, _ = run_fence(cursor_pages(12, items=MULTIBYTE))
    assert o.records() == MULTIBYTE
    assert isinstance(o.payload, bytes)


def test_no_payload_is_built_when_collection_already_blocks():
    pages = cursor_pages(30)
    pages[1]["total_count"] = 99
    o, sink, _ = run_fence(pages)
    assert o.delivery.value == "NOT_CHECKED"
    assert sink.records[0]["bytes"]["payload"] is None


# --- require_handoff ------------------------------------------------------


def test_producer_allow_is_provisional_until_the_recipient_matches_bytes():
    o, _, _ = run_fence(cursor_pages(25), policy=Policy(require_handoff=True))
    assert isinstance(o, Allowed) and o.provisional and o.manifest is not None
    with pytest.raises(HandoffRequired):
        o.records()

    recipient_sink = InMemoryEvidenceSink()
    final = accept_handoff(o.payload, o.manifest, sink=recipient_sink)
    assert isinstance(final, Allowed) and not final.provisional
    assert final.delivery.value == "HANDOFF_VERIFIED"
    assert len(final.records()) == 25
    assert recipient_sink.records[0]["delivery"] == "HANDOFF_VERIFIED"


@pytest.mark.parametrize("mangle", [lambda b: b[:-1], lambda b: b + b" ", lambda b: b.replace(b"inv_00001", b"inv_00002")])
def test_recipient_blocks_on_any_byte_mismatch(mangle):
    o, _, _ = run_fence(cursor_pages(25), policy=Policy(require_handoff=True))
    final = accept_handoff(mangle(o.payload), o.manifest, sink=InMemoryEvidenceSink())
    assert isinstance(final, Blocked)
    assert final.reasons == ("HANDOFF_MISMATCH",) and final.delivery.value == "HANDOFF_MISMATCH"
    assert "inv_" not in final.to_json()


def test_recipient_withholds_when_its_evidence_cannot_be_written():
    o, _, _ = run_fence(cursor_pages(25), policy=Policy(require_handoff=True))

    class Broken:
        def write(self, record):
            raise OSError("disk full")

    final = accept_handoff(o.payload, o.manifest, sink=Broken())
    assert isinstance(final, Blocked) and final.reasons == ("EVIDENCE_WRITE_FAILED",)
    assert final.evidence_id is None
