"""Bounds, retries, deadlines and the protected-source boundary."""

import pytest

from resultfence import (
    Allowed,
    Blocked,
    ConfigurationError,
    FetchAuthorizationError,
    InMemoryEvidenceSink,
    Limits,
    ResultFence,
    Source,
    TransientFetchError,
)

from helpers import CURSOR, FakeClock, cursor_pages, run_fence


def test_exactly_max_pages_on_a_terminal_page_succeeds():
    o, _, _ = run_fence(cursor_pages(40), limits=Limits(max_pages=4, retry_delay_seconds=0))
    assert isinstance(o, Allowed)


def test_needing_one_more_page_than_allowed_blocks():
    o, sink, script = run_fence(cursor_pages(41), limits=Limits(max_pages=4, retry_delay_seconds=0))
    assert isinstance(o, Blocked) and o.reasons == ("LIMIT_EXCEEDED",)
    assert len(script.requests) == 4  # the fifth page was never requested
    assert sink.records[0]["findings"][0] == {
        "code": "LIMIT_EXCEEDED",
        "page": 5,
        "field": "max_pages",
        "detail": "max_pages=4",
    }


def test_exactly_max_records_succeeds_and_one_over_blocks():
    o, _, _ = run_fence(cursor_pages(30), limits=Limits(max_records=30, retry_delay_seconds=0))
    assert isinstance(o, Allowed)
    o, sink, _ = run_fence(cursor_pages(31), limits=Limits(max_records=30, retry_delay_seconds=0))
    assert isinstance(o, Blocked) and o.reasons == ("LIMIT_EXCEEDED",)
    assert sink.records[0]["findings"][0]["field"] == "max_records"


def test_transient_failure_is_retried_and_the_page_is_appended_once():
    o, sink, script = run_fence(cursor_pages(30), failures={2: [TransientFetchError()]})
    assert isinstance(o, Allowed) and o.count == 30
    assert len({r["id"] for r in o.records()}) == 30
    pages = sink.records[0]["pages"]
    assert pages["detail"][1]["attempts"] == 2 and pages["attempts"] == 4
    assert [r.page for r in script.requests] == [1, 2, 2, 3]


@pytest.mark.parametrize("exc", [TimeoutError(), ConnectionError()])
def test_timeouts_and_connection_errors_are_retryable(exc):
    o, _, _ = run_fence(cursor_pages(20), failures={1: [exc]})
    assert isinstance(o, Allowed)


def test_authorization_errors_are_never_retried():
    o, sink, script = run_fence(cursor_pages(30), failures={2: [FetchAuthorizationError("no access")]})
    assert isinstance(o, Blocked) and o.reasons == ("PAGE_FETCH_FAILED",)
    assert [r.page for r in script.requests] == [1, 2]
    assert sink.records[0]["pages"]["detail"][1]["error_class"] == "authorization"


def test_unknown_exceptions_are_not_retried_and_their_messages_are_not_kept():
    o, sink, script = run_fence(cursor_pages(30), failures={2: [RuntimeError("https://api.example/x?token=SECRET")]})
    assert isinstance(o, Blocked) and len(script.requests) == 2
    assert "SECRET" not in o.to_json() and "SECRET" not in str(sink.records)


def test_source_not_marked_retryable_is_not_retried():
    o, _, script = run_fence(cursor_pages(30), failures={2: [TransientFetchError()]}, retryable=False)
    assert isinstance(o, Blocked) and len(script.requests) == 2


def test_retries_respect_max_attempts():
    o, sink, script = run_fence(
        cursor_pages(30),
        failures={2: [TransientFetchError()] * 9},
        limits=Limits(max_attempts_per_page=3, retry_delay_seconds=0),
    )
    assert isinstance(o, Blocked)
    assert sink.records[0]["pages"]["detail"][1]["attempts"] == 3


def test_deadline_stops_collection_between_pages():
    clock = FakeClock()
    pages = cursor_pages(50)

    class SlowSource:
        def __init__(self):
            self.timeouts = []

        def __call__(self, req):
            self.timeouts.append(req.timeout)
            clock.advance(3.0)
            return pages[req.page - 1]

    slow = SlowSource()
    fence = ResultFence(
        Source("slow", slow, read_only=True),
        CURSOR,
        sink=InMemoryEvidenceSink(),
        limits=Limits(deadline_seconds=10, retry_delay_seconds=0),
        clock=clock,
        sleep=lambda s: None,
    )
    o = fence.fetch()
    assert isinstance(o, Blocked) and o.reasons == ("LIMIT_EXCEEDED",)
    assert slow.timeouts == [10.0, 7.0, 4.0, 1.0]  # cooperative remaining time


def test_a_late_terminal_page_is_refused():
    clock = FakeClock()
    pages = cursor_pages(5)

    def overrunning(req):
        clock.advance(12.0)  # ignores the timeout it was given
        return pages[0]

    fence = ResultFence(
        Source("late", overrunning, read_only=True),
        CURSOR,
        sink=InMemoryEvidenceSink(),
        limits=Limits(deadline_seconds=10, retry_delay_seconds=0),
        clock=clock,
    )
    o = fence.fetch()
    assert isinstance(o, Blocked) and o.reasons == ("LIMIT_EXCEEDED",)


def test_retry_delay_is_bounded_by_the_remaining_deadline():
    clock = FakeClock()
    sleeps = []

    def flaky(req):
        clock.advance(4.0)
        raise TransientFetchError()

    fence = ResultFence(
        Source("flaky", flaky, read_only=True, retryable=True),
        CURSOR,
        sink=InMemoryEvidenceSink(),
        limits=Limits(deadline_seconds=5, retry_delay_seconds=2, max_attempts_per_page=5),
        clock=clock,
        sleep=lambda s: (sleeps.append(s), clock.advance(s)),
    )
    o = fence.fetch()
    assert isinstance(o, Blocked)
    assert sleeps == [1.0]  # capped at the 1 s left, then the deadline stops retries
    assert set(o.reasons) == {"PAGE_FETCH_FAILED", "LIMIT_EXCEEDED"}


def test_only_read_only_sources_can_be_protected():
    with pytest.raises(ConfigurationError):
        ResultFence(Source("w", lambda r: {}, read_only=False), CURSOR, sink=InMemoryEvidenceSink())


def test_an_evidence_sink_is_mandatory():
    with pytest.raises(ConfigurationError):
        ResultFence(Source("r", lambda r: {}, read_only=True), CURSOR, sink=None)


def test_scope_cannot_smuggle_continuation_parameters():
    fence = ResultFence(Source("r", lambda r: {}, read_only=True), CURSOR, sink=InMemoryEvidenceSink())
    with pytest.raises(ConfigurationError):
        fence.fetch({"cursor": "cur_jump"})


def test_scope_is_immutable_and_hides_values_in_repr():
    from resultfence import QueryScope

    scope = QueryScope({"tenant": "acme", "ids": [1, 2]})
    with pytest.raises(AttributeError):
        scope.x = 1
    with pytest.raises(TypeError):
        scope.params["tenant"] = "other"
    assert "acme" not in repr(scope)
    with pytest.raises(ConfigurationError):
        QueryScope({"f": {"nested": 1}})


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_pages": 0},
        {"max_pages": True},
        {"max_records": -1},
        {"max_attempts_per_page": 11},
        {"deadline_seconds": 0},
        {"deadline_seconds": float("inf")},
        {"retry_delay_seconds": -0.1},
        {"max_output_bytes": 2.5},
    ],
)
def test_limits_are_validated(kwargs):
    with pytest.raises(ConfigurationError):
        Limits(**kwargs)
