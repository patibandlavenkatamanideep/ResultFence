"""Offline decision replay from normalized bundles."""

import copy
import json

import pytest

from resultfence import ReplayInputError, replay_decision

from helpers import OFFSET, cursor_pages, offset_pages, run_fence


def bundle_for(pages, **kwargs):
    o, sink, _ = run_fence(pages, **kwargs)
    return json.loads(json.dumps(o.replay_bundle)), o, sink


def test_allow_replays_and_agrees():
    bundle, o, _ = bundle_for(cursor_pages(25))
    r = replay_decision(bundle)
    assert r.agree and r.recomputed["decision"] == "ALLOW"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p[1].update(total_count=99),
        lambda p: p[1].update(snapshot="snap-B"),
        lambda p: p[1].update(next_cursor="cur_2"),
        lambda p: p[1].pop("has_more"),
    ],
)
def test_blocks_replay_and_agree(mutate):
    pages = cursor_pages(30)
    mutate(pages)
    bundle, o, _ = bundle_for(pages)
    r = replay_decision(bundle)
    assert r.agree, r.differences
    assert r.recomputed["decision"] == "BLOCK" and tuple(r.recomputed["reasons"]) == o.reasons


def test_offset_bundle_replays():
    bundle, _, _ = bundle_for(offset_pages(35), contract=OFFSET)
    assert replay_decision(bundle).agree


def test_bundle_uses_ordinal_identities_only():
    bundle, _, _ = bundle_for(cursor_pages(25), scope={"tenant": "acme-secret"})
    text = json.dumps(bundle)
    for raw in ("inv_0", "cur_", "snap-A", "acme-secret"):
        assert raw not in text
    assert bundle["run"]["pages"][1]["request"] == {"cursor": "c1"}
    assert bundle["run"]["pages"][0]["keys"][:2] == ["k1", "k2"]


def test_tampered_facts_produce_a_mismatch_not_an_error():
    bundle, _, _ = bundle_for(cursor_pages(25))
    tampered = copy.deepcopy(bundle)
    tampered["run"]["pages"][2]["keys"][0] = "k1"  # duplicate a key
    r = replay_decision(tampered)
    assert not r.agree
    assert any(d.startswith("decision: recorded ALLOW, recomputed BLOCK") for d in r.differences)


def test_tampered_recorded_outcome_is_a_mismatch():
    bundle, _, _ = bundle_for(cursor_pages(25))
    bundle["recorded"]["decision"] = "BLOCK"
    assert not replay_decision(bundle).agree


def test_policy_change_in_bundle_changes_the_recomputation():
    bundle, _, _ = bundle_for(cursor_pages(25, snapshot=None))
    bundle["policy"]["require_snapshot"] = True
    r = replay_decision(bundle)
    assert not r.agree and "POLICY_ASSURANCE_UNAVAILABLE" in r.recomputed["reasons"]


def test_evidence_record_is_explicitly_non_replayable():
    _, _, sink = bundle_for(cursor_pages(25))
    with pytest.raises(ReplayInputError) as e:
        replay_decision(sink.records[0])
    assert e.value.kind == "insufficient"


def test_allow_bundle_without_byte_count_is_insufficient():
    bundle, _, _ = bundle_for(cursor_pages(25))
    bundle["delivery"]["byte_count"] = None
    with pytest.raises(ReplayInputError) as e:
        replay_decision(bundle)
    assert e.value.kind == "insufficient"


def test_block_bundle_does_not_need_a_byte_count():
    pages = cursor_pages(30)
    pages[1]["total_count"] = 99
    bundle, _, _ = bundle_for(pages)
    assert bundle["delivery"]["byte_count"] is None
    assert replay_decision(bundle).agree


@pytest.mark.parametrize(
    "doc, kind",
    [
        ([], "invalid"),
        ({"hello": 1}, "invalid"),
        ({"bundle_schema": "resultfence.replay.v9"}, "unsupported"),
    ],
)
def test_bad_inputs_are_classified(doc, kind):
    with pytest.raises(ReplayInputError) as e:
        replay_decision(doc)
    assert e.value.kind == kind


@pytest.mark.parametrize(
    "path, value",
    [
        (("contract", "style"), "graphql"),
        (("contract", "page_size"), 0),
        (("policy", "require_total"), "yes"),
        (("limits", "max_pages"), -1),
        (("run", "pages"), "nope"),
        (("run", "stop", "kind"), "exploded"),
        (("recorded", "decision"), "MAYBE"),
    ],
)
def test_malformed_bundles_are_invalid_not_mismatches(path, value):
    bundle, _, _ = bundle_for(cursor_pages(25))
    target = bundle
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ReplayInputError) as e:
        replay_decision(bundle)
    assert e.value.kind == "invalid"


def test_crafted_pages_after_terminal_are_flagged():
    bundle, _, _ = bundle_for(cursor_pages(15))
    extra = copy.deepcopy(bundle["run"]["pages"][-1])
    extra["page"] = 3
    bundle["run"]["pages"].append(extra)
    r = replay_decision(bundle)
    assert not r.agree and "METADATA_CONFLICT" in r.recomputed["reasons"]


def test_evidence_write_failure_is_reported_but_not_recomputed():
    class Broken:
        def write(self, record):
            raise OSError

    bundle, o, _ = bundle_for(cursor_pages(25), sink=Broken())
    assert o.reasons == ("EVIDENCE_WRITE_FAILED",)
    r = replay_decision(bundle)
    assert r.agree and r.recomputed["decision"] == "ALLOW"
    assert any("EVIDENCE_WRITE_FAILED" in n for n in r.notes)
