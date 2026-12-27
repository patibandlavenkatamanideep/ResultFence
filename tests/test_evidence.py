"""Evidence: strict recording, privacy minimization, the JSONL sink."""

import json
import os

import pytest

from resultfence import (
    Blocked,
    EvidenceWriteError,
    InMemoryEvidenceSink,
    JsonlEvidenceSink,
    ResultFence,
    Source,
)

from helpers import CURSOR, cursor_pages, run_fence


class FailingSink:
    def __init__(self):
        self.calls = 0

    def write(self, record):
        self.calls += 1
        raise EvidenceWriteError("disk full")


def test_allow_without_successful_recording_becomes_an_infrastructure_block():
    sink = FailingSink()
    o, _, _ = run_fence(cursor_pages(25), sink=sink)
    assert sink.calls == 1
    assert isinstance(o, Blocked)
    assert o.reasons == ("EVIDENCE_WRITE_FAILED",)
    assert o.evidence_id is None  # no claim that a receipt exists
    assert o.collection.value == "COUNT_MATCHED"  # the data was fine; recording was not
    assert all("review evidence" not in h for h in o.recovery_hints)


def test_a_block_whose_evidence_fails_keeps_its_reasons_and_adds_the_failure():
    pages = cursor_pages(30)
    pages[1]["total_count"] = 99
    o, _, _ = run_fence(pages, sink=FailingSink())
    assert o.reasons == ("TOTAL_CHANGED", "EVIDENCE_WRITE_FAILED") and o.evidence_id is None


def test_any_sink_exception_fails_closed():
    class Weird:
        def write(self, record):
            raise ZeroDivisionError

    o, _, _ = run_fence(cursor_pages(5), sink=Weird())
    assert isinstance(o, Blocked) and o.reasons == ("EVIDENCE_WRITE_FAILED",)


def test_record_shape_and_no_raw_values():
    o, sink, _ = run_fence(cursor_pages(25), scope={"tenant": "tenant-acme-7"})
    [ev] = sink.records
    assert ev["record_schema"] == "resultfence.evidence.v1"
    assert ev["contract"] == {"name": "test.cursor", "version": "1", "style": "cursor"}
    assert ev["policy"]["id"] == "resultfence.default"
    assert ev["scope_id"].startswith("scope_") and ev["call_id"].startswith("call_")
    assert set(ev["checks"]) >= {"fetch", "keys", "continuation", "termination", "total", "count", "snapshot"}
    assert "host prompt inclusion: not observable at this boundary" in ev["not_observed"]
    assert "payload_sha256" not in ev  # integrity mode is opt-in
    text = json.dumps(ev)
    for raw in ("inv_0", "cur_", "snap-A", "tenant-acme-7"):
        assert raw not in text


def test_integrity_mode_adds_a_payload_digest():
    import hashlib

    o, sink, _ = run_fence(cursor_pages(25), integrity_mode=True)
    assert sink.records[0]["payload_sha256"] == hashlib.sha256(o.payload).hexdigest()


def test_scope_id_is_keyed_not_a_plain_hash():
    def scope_id(key, scope):
        f = ResultFence(Source("s", lambda r: {}, read_only=True), CURSOR, sink=InMemoryEvidenceSink(), scope_key=key)
        from resultfence import QueryScope

        return f.scope_id(QueryScope(scope))

    a = scope_id(b"k1", {"tenant": "t1"})
    assert a == scope_id(b"k1", {"tenant": "t1"})  # stable under one key
    assert a != scope_id(b"k2", {"tenant": "t1"})  # unlinkable without the key
    assert a != scope_id(b"k1", {"tenant": "t2"})


def test_jsonl_sink_appends_one_line_per_decision(tmp_path):
    path = tmp_path / "ev.jsonl"
    sink = JsonlEvidenceSink(path)
    run_fence(cursor_pages(25), sink=sink)
    pages = cursor_pages(25)
    pages[1]["snapshot"] = "snap-B"
    run_fence(pages, sink=sink)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["decision"] for line in lines] == ["ALLOW", "BLOCK"]
    if os.name != "nt":  # Windows has no POSIX mode bits; there the file gets its folder's permissions
        assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_jsonl_sink_refuses_oversized_records(tmp_path):
    sink = JsonlEvidenceSink(tmp_path / "ev.jsonl", max_record_bytes=512)
    o, _, _ = run_fence(cursor_pages(25), sink=sink)
    assert isinstance(o, Blocked) and o.reasons == ("EVIDENCE_WRITE_FAILED",)


def test_jsonl_sink_failure_on_unwritable_path(tmp_path):
    sink = JsonlEvidenceSink(tmp_path / "missing-dir" / "ev.jsonl")
    o, _, _ = run_fence(cursor_pages(25), sink=sink)
    assert isinstance(o, Blocked) and o.reasons == ("EVIDENCE_WRITE_FAILED",)


def test_jsonl_sink_rotation_keeps_a_bounded_history(tmp_path):
    path = tmp_path / "ev.jsonl"
    sink = JsonlEvidenceSink(path, max_record_bytes=1024, max_file_bytes=2048, keep_rotated=2)
    for i in range(12):
        sink.write({"n": i, "pad": "x" * 600})
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["ev.jsonl", "ev.jsonl.1", "ev.jsonl.2"]
    assert all(p.stat().st_size <= 2048 for p in tmp_path.iterdir())
    newest = [json.loads(line)["n"] for line in path.read_text().splitlines()]
    assert newest[-1] == 11


def test_jsonl_sink_rejects_invalid_bounds(tmp_path):
    with pytest.raises(ValueError):
        JsonlEvidenceSink(tmp_path / "x", max_record_bytes=10)
