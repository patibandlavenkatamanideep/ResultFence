"""Link-header contract (GitHub REST profile), run through the full HTTP stack
against a GitHub-shaped simulator."""

import json

import pytest

from resultfence import (
    Allowed,
    Blocked,
    ConfigurationError,
    InMemoryEvidenceSink,
    Limits,
    LinkContract,
    PageResponse,
    Policy,
    ResultFence,
    Source,
    replay_decision,
)
from resultfence.github import contract_for, github_target
from resultfence.links import LinkHeaderError, parse_link_header

from github_sim import GitHubSim, repo_items, tag_items
from helpers import counter_ids


def fence_run(target, *, policy=None, limits=None, sink=None):
    sink = sink if sink is not None else InMemoryEvidenceSink()
    fence = ResultFence(
        target.source,
        target.contract,
        sink=sink,
        policy=policy,
        limits=limits or Limits(retry_delay_seconds=0),
        sleep=lambda s: None,
        capture_replay=True,
        new_id=counter_ids(),
    )
    return fence.fetch(target.scope), sink


def tags(sim, per_page=10, **kw):
    target = github_target("tags", repo="pallets/markupsafe", per_page=per_page, transport=sim, **kw)
    return fence_run(target)


def codes(o):
    return o.reasons if isinstance(o, Blocked) else ()


def set_link(mutation):
    """Mutator that rewrites the Link header of selected pages."""

    def mutate(page, status, headers, body):
        headers = dict(headers)
        new = mutation(page, headers.get("link"))
        if new is None:
            headers.pop("link", None)
        else:
            headers["link"] = new
        return status, headers, body

    return mutate


# --- parsing ------------------------------------------------------------------


def test_parse_github_style_header():
    value = (
        '<https://api.github.com/repositories/1/tags?per_page=10&page=2>; rel="next", '
        '<https://api.github.com/repositories/1/tags?per_page=10&page=4>; rel="last"'
    )
    assert parse_link_header(value) == {
        "next": "https://api.github.com/repositories/1/tags?per_page=10&page=2",
        "last": "https://api.github.com/repositories/1/tags?per_page=10&page=4",
    }


def test_parse_variants():
    assert parse_link_header('<a>; rel=next') == {"next": "a"}
    assert parse_link_header('<a>;rel="next prev"; title="x, y; z"') == {"next": "a", "prev": "a"}
    assert parse_link_header('<a>; type="text/html", <b>; rel="NEXT"') == {"next": "b"}


@pytest.mark.parametrize(
    "value",
    ["", "https://x; rel=next", "<a; rel=next", '<a>; rel="next', "<a>; rel=next <b>; rel=last",
     '<a>; rel="next", <b>; rel="next"', "<a>; =x"],
)
def test_parse_rejects_malformed(value):
    with pytest.raises(LinkHeaderError):
        parse_link_header(value)


# --- healthy runs ----------------------------------------------------------------


def test_github_tags_follow_links_but_rebuild_every_request():
    sim = GitHubSim(tag_items(39))
    o, sink = tags(sim)
    assert isinstance(o, Allowed)
    assert (o.collection.value, o.consistency.value, o.count) == ("EXHAUSTED", "NOT_PROVIDED", 39)
    urls = [u for u, _ in sim.requests]
    assert urls == [
        "https://api.github.com/repos/pallets/markupsafe/tags?per_page=10",
        "https://api.github.com/repos/pallets/markupsafe/tags?page=2&per_page=10",
        "https://api.github.com/repos/pallets/markupsafe/tags?page=3&per_page=10",
        "https://api.github.com/repos/pallets/markupsafe/tags?page=4&per_page=10",
    ]  # the server's /repositories/734244 links were never requested
    assert all("Authorization" not in h for _, h in sim.requests)
    ev = sink.records[0]
    assert ev["checks"]["termination"] == "PASS" and ev["checks"]["total"] == "NOT_APPLICABLE"


def test_single_page_without_link_header_is_terminal():
    o, _ = tags(GitHubSim(tag_items(7)))
    assert isinstance(o, Allowed) and o.count == 7


def test_empty_list_is_a_clean_allow():
    o, _ = tags(GitHubSim([]))
    assert isinstance(o, Allowed) and o.count == 0


def test_exactly_full_last_page():
    o, sim_ = tags(GitHubSim(tag_items(40)))
    assert isinstance(o, Allowed) and o.count == 40


def test_relative_next_links_resolve_against_the_request():
    def relative(page, link):
        return link.replace("https://api.github.com", "") if link else None

    o, _ = tags(GitHubSim(tag_items(25), mutate=set_link(relative)))
    assert isinstance(o, Allowed) and o.count == 25


def test_link_run_replays():
    o, _ = tags(GitHubSim(tag_items(39)))
    assert replay_decision(json.loads(json.dumps(o.replay_bundle))).agree


# --- truncation and page arithmetic --------------------------------------------------


def test_links_ending_before_the_advertised_last_page_block():
    """Page 3 of 4 drops rel=next: a clean-looking end, caught by rel=last."""

    def drop(page, link):
        return None if page == 3 else link

    o, sink = tags(GitHubSim(tag_items(39), mutate=set_link(drop)))
    assert isinstance(o, Blocked) and codes(o) == ("METADATA_CONFLICT",)
    assert "page 4 was advertised as last" in sink.records[0]["findings"][0]["detail"]


def test_without_page_numbers_the_same_truncation_is_a_blind_spot():
    """A cursor-style link profile has no last-page signal, so a clean early end
    is allowed: documented as a blind spot, like exhaustion without a total."""
    contract = LinkContract(name="cursor-links", items_field=None, key_field="name", next_params=("page",),
                            page_param=None, limit_param="per_page", page_size=10)

    def drop(page, link):
        return None if page == 3 else link

    target = github_target("tags", repo="pallets/markupsafe", per_page=10,
                           transport=GitHubSim(tag_items(39), mutate=set_link(drop)))
    o, _ = fence_run(target.__class__(target.endpoint, target.source, contract, target.scope, target.path))
    assert isinstance(o, Allowed) and o.count == 30  # 9 tags silently missing


def test_page_skip_is_a_gap():
    def skip(page, link):
        return link.replace("page=2>", "page=3>", 1) if page == 1 else link

    o, _ = tags(GitHubSim(tag_items(39), mutate=set_link(skip)))
    assert codes(o) == ("OFFSET_GAP",) and o.collection.value == "PARTIAL"


def test_next_link_pointing_back_is_repeated():
    def back(page, link):
        return link.replace("page=3>", "page=2>", 1) if page == 2 else link

    o, _ = tags(GitHubSim(tag_items(39), mutate=set_link(back)))
    assert codes(o) == ("CURSOR_REPEATED",)


def test_advertised_last_page_changing_conflicts():
    def grow(page, link):
        return link.replace("page=4>; rel=\"last\"", "page=5>; rel=\"last\"") if page == 2 else link

    o, _ = tags(GitHubSim(tag_items(39), mutate=set_link(grow)))
    assert codes(o) == ("METADATA_CONFLICT",)


def test_more_claimed_past_the_advertised_last_page():
    def extra(page, link):
        if page == 4:
            return '<https://api.github.com/repositories/734244/tags?per_page=10&page=5>; rel="next"'
        return link

    o, _ = tags(GitHubSim(tag_items(39), mutate=set_link(extra)))
    assert codes(o) == ("METADATA_CONFLICT",)


@pytest.mark.parametrize("value", ["not a link header", '<https://x>; rel="next", junk'])
def test_malformed_link_header_blocks(value):
    o, _ = tags(GitHubSim(tag_items(25), mutate=set_link(lambda p, link: value if p == 2 else link)))
    assert codes(o) == ("METADATA_INVALID",)


def test_next_link_without_a_page_number():
    def no_page(page, link):
        return link.replace("&page=2", "") if page == 1 else link

    o, _ = tags(GitHubSim(tag_items(25), mutate=set_link(no_page)))
    assert codes(o) == ("METADATA_INVALID",)


# --- scope binding -----------------------------------------------------------------


@pytest.mark.parametrize(
    "rewrite",
    [
        lambda link: link.replace("https://api.github.com", "https://evil.example"),
        lambda link: link.replace("https://api.github.com", "http://api.github.com"),
        lambda link: link.replace("https://api.github.com", "https://user:pw@api.github.com"),
        lambda link: link.replace("per_page=10", "per_page=100"),
        lambda link: link.replace("per_page=10&", "per_page=10&state=all&"),
        lambda link: link.replace("per_page=10&", ""),
    ],
    ids=["other-host", "downgrade-scheme", "userinfo", "page-size", "added-filter", "dropped-param"],
)
def test_next_links_that_change_origin_or_query_are_refused(rewrite):
    sim = GitHubSim(tag_items(39), mutate=set_link(lambda p, link: rewrite(link) if p == 1 and link else link))
    o, _ = tags(sim)
    assert codes(o) == ("CONTINUATION_OUT_OF_SCOPE",)
    assert len(sim.requests) == 1 and all("evil" not in u for u, _ in sim.requests)
    assert "outside the approved origin or query" in o.explanation


def test_link_contract_without_a_request_url_cannot_check_scope():
    pages = [PageResponse(body=[{"name": "a"}], headers={"Link": '<https://h/x?page=2>; rel="next"'})]
    contract = LinkContract(name="t", key_field="name", page_size=1)
    fence = ResultFence(Source("s", lambda r: pages[0], read_only=True), contract, sink=InMemoryEvidenceSink())
    o = fence.fetch()
    assert codes(o) == ("METADATA_MISSING",)


def test_list_endpoint_with_an_object_body_is_invalid():
    def wrap(page, status, headers, body):
        return status, {k: v for k, v in headers.items() if k != "content-length"}, b'{"items": []}'

    o, _ = tags(GitHubSim(tag_items(5), mutate=wrap))
    assert codes(o) == ("PAGE_BODY_INVALID",)


# --- search: estimates, incomplete flags and caps ----------------------------------------


def search(sim, per_page=10, policy=None):
    target = github_target("search-repositories", query="org:pallets", per_page=per_page, transport=sim)
    return fence_run(target, policy=policy)


def test_search_exhausts_but_never_claims_an_exact_count():
    o, sink = search(GitHubSim(repo_items(23), search=True))
    assert isinstance(o, Allowed) and o.collection.value == "EXHAUSTED" and o.count == 23
    assert sink.records[0]["counts"]["expected"] == 23
    o, _ = search(GitHubSim(repo_items(23), search=True), policy=Policy(require_total=True))
    assert codes(o) == ("POLICY_ASSURANCE_UNAVAILABLE",)


def test_search_query_stays_bound_to_every_page():
    sim = GitHubSim(repo_items(23), search=True)
    search(sim)
    assert all("q=org%3Apallets" in u for u, _ in sim.requests) and len(sim.requests) == 3


def test_search_incomplete_flag_wins_over_exhaustion():
    o, _ = search(GitHubSim(repo_items(23), search=True, incomplete=True))
    assert codes(o) == ("SOURCE_INCOMPLETE",) and o.collection.value == "PARTIAL"


def test_search_total_above_the_cap_blocks_on_the_first_page():
    sim = GitHubSim(repo_items(1200), search=True, total=8334)
    o, sink = search(sim, per_page=100)
    assert codes(o) == ("SOURCE_INCOMPLETE",)
    assert len(sim.requests) == 1  # no point paging toward a cap
    assert "8,334 results; at most 1,000" in sink.records[0]["findings"][0]["detail"]
    assert "caps this result set" in o.explanation


def test_reaching_the_cap_is_incompleteness_not_exhaustion():
    contract = LinkContract(name="capped", items_field="items", key_field="id", key_type="int",
                            total_field="total_count", total_is_exact=False, incomplete_field="incomplete_results",
                            result_cap=20, page_size=10)
    sim = GitHubSim(repo_items(20), search=True, total=20)
    target = github_target("search-repositories", query="x", per_page=10, transport=sim)
    o, _ = fence_run(target.__class__(target.endpoint, target.source, contract, target.scope, target.path))
    assert codes(o) == ("SOURCE_INCOMPLETE",)


# --- configuration -------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"next_params": ()},
        {"next_params": ("page",), "page_param": "cursor"},
        {"next_params": ("page", "per_page")},
        {"result_cap": 0},
        {"total_field": "total"},  # array bodies carry no fields
        {"first_page": -1},
    ],
)
def test_link_contract_validation(kwargs):
    with pytest.raises(ConfigurationError):
        LinkContract(name="t", **kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"endpoint": "tags", "repo": "nope"},
        {"endpoint": "tags", "repo": "a/b/c"},
        {"endpoint": "tags", "repo": "-bad/x"},
        {"endpoint": "tags", "repo": "ok/.."},
        {"endpoint": "tags", "repo": "a/b", "query": "x"},
        {"endpoint": "search-repositories", "query": ""},
        {"endpoint": "search-repositories", "query": "x", "repo": "a/b"},
        {"endpoint": "tags", "repo": "a/b", "per_page": 101},
        {"endpoint": "tags", "repo": "a/b", "params": {"page": "3"}},
        {"endpoint": "nope", "repo": "a/b"},
    ],
)
def test_github_target_validation(kwargs):
    with pytest.raises(ConfigurationError):
        github_target(kwargs.pop("endpoint"), **kwargs)


def test_contracts_are_versioned_by_api_version():
    c = contract_for("tags", 50)
    assert (c.name, c.version, c.page_size, c.items_field) == ("github.tags", "2022-11-28", 50, None)
    s = contract_for("search-repositories")
    assert (s.result_cap, s.total_is_exact, s.incomplete_field) == (1000, False, "incomplete_results")
