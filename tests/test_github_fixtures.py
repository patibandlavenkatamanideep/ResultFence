"""Recorded GitHub REST responses, replayed offline: the healthy runs, the
search cap, and faults planted into otherwise real pages."""

import copy
import json

import pytest

from resultfence import Allowed, Blocked, ConfigurationError, InMemoryEvidenceSink, Limits, Policy, ResultFence
from resultfence.cli import main
from resultfence.github import fixture_target, load_fixture, packaged_fixtures
from resultfence.replay import replay_decision


def run(doc, policy=None):
    target, transport = fixture_target(doc)
    sink = InMemoryEvidenceSink()
    fence = ResultFence(target.source, target.contract, sink=sink, policy=policy,
                        limits=Limits(retry_delay_seconds=0), sleep=lambda s: None, capture_replay=True)
    return fence.fetch(target.scope), sink.records[0], transport


def edit_body(doc, index, change):
    """Change one recorded body. Drops content-length, as a server would recompute it."""
    ex = doc["exchanges"][index]
    body = json.loads(ex["body"])
    body = change(body) or body
    ex["body"] = json.dumps(body)
    ex["headers"].pop("content-length", None)


@pytest.fixture()
def tags():
    return copy.deepcopy(load_fixture("markupsafe-tags"))


@pytest.fixture()
def search():
    return copy.deepcopy(load_fixture("pallets-jinja-search"))


def test_packaged_fixtures():
    assert packaged_fixtures() == ["markupsafe-tags", "microsoft-search-cap", "pallets-jinja-search"]


# --- the recorded runs, as recorded -----------------------------------------------


def test_tags_replay_allows_every_page(tags):
    o, ev, transport = run(tags)
    assert isinstance(o, Allowed) and o.collection.value == "EXHAUSTED" and o.count == 39
    assert len({r["name"] for r in o.records()}) == 39
    # Requests are rebuilt on the approved path, never the /repositories/{id} path the links carry.
    assert [u.split("?")[0] for u, _ in transport.requests] == ["https://api.github.com/repos/pallets/markupsafe/tags"] * 4
    assert all("authorization" not in {k.lower() for k in h} for _, h in transport.requests)
    assert ev["pages"]["ok"] == 4


def test_search_replay_allows_with_an_estimated_total(search):
    o, ev, _ = run(search)
    assert isinstance(o, Allowed) and o.collection.value == "EXHAUSTED" and o.count == 4
    assert ev["counts"] == {"expected": 4, "observed": 4, "distinct": 4}


def test_an_estimated_total_cannot_satisfy_require_total(search):
    o, _, _ = run(search, Policy(require_total=True))
    assert isinstance(o, Blocked) and o.reasons == ("POLICY_ASSURANCE_UNAVAILABLE",)


def test_the_search_cap_blocks_on_the_first_page():
    o, ev, transport = run(load_fixture("microsoft-search-cap"))
    assert isinstance(o, Blocked) and o.reasons == ("SOURCE_INCOMPLETE",) and o.collection.value == "PARTIAL"
    assert len(transport.requests) == 1  # no point reading 1,000 of the reported results
    assert "at most 1,000 are reachable" in o.explanation
    assert ev["counts"]["expected"] > 1000


def test_fixture_runs_replay_to_the_same_decision():
    for name in packaged_fixtures():
        o, _, _ = run(load_fixture(name))
        assert replay_decision(o.replay_bundle).agree, name


# --- faults planted into real pages --------------------------------------------------


def test_next_link_dropped_mid_run_conflicts_with_the_advertised_last_page(tags):
    link = tags["exchanges"][1]["headers"]["link"]
    tags["exchanges"][1]["headers"]["link"] = ", ".join(p for p in link.split(", ") if 'rel="next"' not in p)
    o, ev, _ = run(tags)
    assert isinstance(o, Blocked) and o.reasons == ("METADATA_CONFLICT",)
    assert ev["counts"]["observed"] == 20


@pytest.mark.parametrize(
    "rewrite",
    [
        lambda link: link.replace("https://api.github.com/", "https://api.github.example/"),
        lambda link: link.replace("https://", "http://"),
        lambda link: link.replace("page=3&per_page=10>", "page=3&per_page=10&sort=created>"),
    ],
)
def test_next_link_out_of_scope_is_not_followed(tags, rewrite):
    before = tags["exchanges"][1]["headers"]["link"]
    tags["exchanges"][1]["headers"]["link"] = after = rewrite(before)
    assert after != before
    o, _, transport = run(tags)
    assert isinstance(o, Blocked) and o.reasons == ("CONTINUATION_OUT_OF_SCOPE",)
    assert len(transport.requests) == 2


def test_search_query_changed_in_the_next_link(search):
    ex = search["exchanges"][0]
    before = ex["headers"]["link"]
    ex["headers"]["link"] = before.replace("q=org%3Apallets+jinja", "q=org%3Apallets")
    assert ex["headers"]["link"] != before
    o, _, _ = run(search)
    assert isinstance(o, Blocked) and o.reasons == ("CONTINUATION_OUT_OF_SCOPE",)


def test_skipped_page_in_the_next_link(tags):
    ex = tags["exchanges"][1]
    before = ex["headers"]["link"]
    ex["headers"]["link"] = before.replace('page=3&per_page=10>; rel="next"', 'page=4&per_page=10>; rel="next"')
    assert ex["headers"]["link"] != before
    o, _, _ = run(tags)
    assert isinstance(o, Blocked) and o.reasons == ("OFFSET_GAP",)


def test_incomplete_results_flag_blocks(search):
    edit_body(search, 2, lambda b: b.update(incomplete_results=True))
    o, _, _ = run(search)
    assert isinstance(o, Blocked) and o.reasons == ("SOURCE_INCOMPLETE",)


def test_search_total_changing_mid_run_blocks(search):
    edit_body(search, 2, lambda b: b.update(total_count=5))
    o, _, _ = run(search)
    assert isinstance(o, Blocked) and o.reasons == ("TOTAL_CHANGED",)


def test_empty_search_page_that_claims_more_blocks(search):
    edit_body(search, 1, lambda b: b.update(items=[]))
    o, _, _ = run(search)
    assert isinstance(o, Blocked) and o.reasons == ("EMPTY_PAGE_WITH_MORE",)


def test_a_repeated_record_across_pages_blocks(search):
    first = json.loads(search["exchanges"][0]["body"])["items"][0]
    edit_body(search, 3, lambda b: b.update(items=[first]))
    o, _, _ = run(search)
    assert isinstance(o, Blocked) and o.reasons == ("DUPLICATE_KEYS",)


def test_a_failed_middle_page_withholds_everything(tags):
    tags["exchanges"][1]["status"] = 502
    o, ev, transport = run(tags)
    assert isinstance(o, Blocked) and o.reasons == ("PAGE_FETCH_FAILED",) and o.collection.value == "PARTIAL"
    assert ev["pages"]["detail"][1]["error_class"] == "http_502" and ev["pages"]["detail"][1]["attempts"] == 2


def test_a_page_missing_from_the_fixture_fails_closed(tags):
    del tags["exchanges"][2]
    o, ev, _ = run(tags)
    assert isinstance(o, Blocked) and ev["pages"]["detail"][2]["error_class"] == "fixture_miss"


def test_a_body_truncated_against_content_length_blocks(tags):
    ex = tags["exchanges"][2]
    ex["body"] = ex["body"][: len(ex["body"]) // 2]
    o, ev, _ = run(tags)
    assert isinstance(o, Blocked) and ev["pages"]["detail"][2]["error_class"] == "incomplete_body"


# --- blind spots: allowed under the contract, wrong against ground truth --------------


def test_blind_spot_a_short_middle_page(tags):
    """GitHub does not document that pages before the last are full, so a
    middle page missing one record, with consistent links, is allowed."""
    edit_body(tags, 2, lambda b: b[:-1])
    o, _, _ = run(tags)
    assert isinstance(o, Allowed) and o.count == 38


def test_blind_spot_first_page_without_a_link_header(tags):
    """No Link header is how GitHub marks a single-page result, so a first
    page that loses it is indistinguishable from a complete one."""
    tags["exchanges"][0]["headers"].pop("link")
    o, _, transport = run(tags)
    assert isinstance(o, Allowed) and o.count == 10 and len(transport.requests) == 1


# --- fixture files ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.pop("config"),
        lambda d: d["config"].pop("per_page"),
        lambda d: d.update(exchanges={}),
        lambda d: d["exchanges"][0].pop("status"),
        lambda d: d["exchanges"][0].update(query=[["page"]]),
        lambda d: d["exchanges"][0].update(headers={"link": 1}),
        lambda d: d["exchanges"][0].pop("body"),
        lambda d: d.update(fixture_schema="other"),
    ],
)
def test_malformed_fixture_files_are_configuration_errors(tags, tmp_path, change):
    change(tags)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(tags))
    with pytest.raises(ConfigurationError):
        load_fixture(str(path))


def test_unknown_fixture_name():
    with pytest.raises(ConfigurationError, match="markupsafe-tags"):
        load_fixture("no-such-fixture")


# --- CLI ------------------------------------------------------------------------------------


def test_cli_fixture_allow(capsys):
    assert main(["github", "--fixture", "markupsafe-tags"]) == 0
    out = capsys.readouterr().out
    assert "GET /repos/pallets/markupsafe/tags" in out and "offline fixture recorded" in out
    assert "39 observed · 39 distinct · no total reported" in out
    assert "39 released; first names: 3.0.4" in out


def test_cli_fixture_cap_block(capsys):
    assert main(["github", "--fixture", "microsoft-search-cap"]) == 3
    out = capsys.readouterr().out
    assert "reasons      SOURCE_INCOMPLETE" in out and "withheld" in out


def test_cli_fixture_json_bundle_and_replay(tmp_path, capsys):
    bundle = tmp_path / "b.json"
    assert main(["github", "--fixture", "pallets-jinja-search", "--json", "--bundle", str(bundle)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["outcome"]["decision"] == "ALLOW" and report["outcome"]["count"] == 4
    assert report["evidence"]["evidence_id"] == report["outcome"]["evidence_id"]
    assert main(["replay-decision", str(bundle)]) == 0


def test_cli_fixture_from_a_path(tmp_path, tags, capsys):
    path = tmp_path / "t.json"
    path.write_text(json.dumps(tags))
    assert main(["github", "--fixture", str(path)]) == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["github"],
        ["github", "tags", "--fixture", "markupsafe-tags"],
        ["github", "--fixture", "markupsafe-tags", "--per-page", "5"],
        ["github", "--fixture", "markupsafe-tags", "--record", "x.json"],
        ["github", "--fixture", "no-such-fixture"],
        ["github", "tags"],  # no --repo
        ["github", "tags", "--repo", "not a repo"],
        ["github", "tags", "--repo", "o/r", "--per-page", "101"],
        ["github", "search-repositories"],  # no --query
        ["github", "tags", "--repo", "o/r", "--param", "novalue"],
        ["github", "tags", "--repo", "o/r", "--token-env", "RF_DEFINITELY_UNSET_VARIABLE"],
    ],
)
def test_cli_usage_errors(argv, capsys, monkeypatch):
    monkeypatch.delenv("RF_DEFINITELY_UNSET_VARIABLE", raising=False)
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
