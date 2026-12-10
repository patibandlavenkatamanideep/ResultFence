"""The operator-configured HTTP source: destinations, credentials, status
mapping, bounded reads, and the real urllib transport against a local server."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from resultfence import Allowed, Blocked, ConfigurationError, InMemoryEvidenceSink, Limits, ResultFence, Source
from resultfence.collector import FetchRequest
from resultfence.github import github_target
from resultfence.contracts import LinkContract
from resultfence.http_source import HttpEndpoint, HttpFetcher

from github_sim import GitHubSim, tag_items
from helpers import counter_ids

TOKEN = "ghp_SECRET_TOKEN_VALUE_123"


def run(target, limits=None):
    sink = InMemoryEvidenceSink()
    fence = ResultFence(target.source, target.contract, sink=sink, limits=limits or Limits(retry_delay_seconds=0),
                        sleep=lambda s: None, capture_replay=True, new_id=counter_ids())
    return fence.fetch(target.scope), sink


def page_error_class(sink, page=1):
    return sink.records[0]["pages"]["detail"][page - 1].get("error_class")


# --- endpoint configuration ------------------------------------------------------


@pytest.mark.parametrize(
    "base, path",
    [
        ("http://api.github.com", "/x"),  # plain http off loopback
        ("ftp://h", "/x"),
        ("https://api.github.com/v3", "/x"),  # base carries a path
        ("https://user:pw@api.github.com", "/x"),
        ("https://api.github.com?x=1", "/x"),
        ("https://api.github.com", "x"),
        ("https://api.github.com", "/a?b=1"),
        ("https://api.github.com", "/a/../b"),
        ("https://api.github.com", "/a b"),
        ("https://h:notaport", "/x"),
    ],
)
def test_endpoint_rejects_unsafe_destinations(base, path):
    with pytest.raises(ConfigurationError):
        HttpEndpoint(base_url=base, path=path)


def test_plain_http_is_allowed_only_on_loopback():
    for host in ("127.0.0.1", "localhost", "[::1]"):
        HttpEndpoint(base_url=f"http://{host}:8080", path="/x")


@pytest.mark.parametrize("name", ["Authorization", "cookie", "Host"])
def test_credentials_cannot_be_static_headers(name):
    with pytest.raises(ConfigurationError):
        HttpEndpoint(base_url="https://h", path="/x", headers={name: "v"})


def test_urls_are_rebuilt_from_approved_path_and_sorted_params():
    f = HttpFetcher(HttpEndpoint(base_url="https://api.github.com", path="/repos/o/r/tags"))
    assert f.build_url({"per_page": 10, "page": "2", "q": "a b&c=d", "flag": True, "skip": None}) == (
        "https://api.github.com/repos/o/r/tags?flag=true&page=2&per_page=10&q=a%20b%26c%3Dd"
    )


# --- credentials -------------------------------------------------------------------


def test_token_comes_from_the_environment_and_never_reaches_records(monkeypatch):
    monkeypatch.setenv("RF_TEST_TOKEN", TOKEN)
    sim = GitHubSim(tag_items(25))
    target = github_target("tags", repo="o/r", per_page=10, transport=sim, token_env="RF_TEST_TOKEN")
    o, sink = run(target)
    assert isinstance(o, Allowed)
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for _, h in sim.requests)
    assert all(h["X-GitHub-Api-Version"] == "2022-11-28" for _, h in sim.requests)
    leaked = json.dumps(sink.records) + json.dumps(o.replay_bundle) + repr(target) + repr(target.source)
    assert TOKEN not in leaked


def test_missing_token_blocks_without_sending_anything(monkeypatch):
    monkeypatch.delenv("RF_TEST_TOKEN", raising=False)
    sim = GitHubSim(tag_items(5))
    target = github_target("tags", repo="o/r", transport=sim, token_env="RF_TEST_TOKEN")
    o, sink = run(target)
    assert isinstance(o, Blocked) and o.reasons == ("PAGE_FETCH_FAILED",)
    assert sim.requests == [] and page_error_class(sink) == "credential_missing"


# --- status mapping --------------------------------------------------------------------


def status_on_page(target_page, status, headers=None):
    def mutate(page, st, hdrs, body):
        if page == target_page:
            return status, dict(headers or {}), b""
        return st, hdrs, body

    return mutate


@pytest.mark.parametrize(
    "status, headers, category, attempts",
    [
        (301, {"location": "https://evil.example/x"}, "redirect_refused", 1),
        (302, {}, "redirect_refused", 1),
        (401, {}, "http_401", 1),
        (403, {}, "http_403", 1),
        (403, {"x-ratelimit-remaining": "0"}, "rate_limited", 1),
        (429, {"retry-after": "30"}, "rate_limited", 1),
        (404, {}, "http_404", 1),
        (422, {}, "http_422", 1),
        (500, {}, "http_500", 2),
        (503, {}, "http_503", 2),
    ],
)
def test_status_codes_map_to_recorded_categories(status, headers, category, attempts):
    sim = GitHubSim(tag_items(25), mutate=status_on_page(2, status, headers))
    o, sink = run(github_target("tags", repo="o/r", per_page=10, transport=sim))
    assert isinstance(o, Blocked) and o.reasons == ("PAGE_FETCH_FAILED",)
    detail = sink.records[0]["pages"]["detail"][1]
    assert (detail["error_class"], detail["attempts"]) == (category, attempts)


def test_a_transient_5xx_then_success_is_retried_once():
    calls = {"n": 0}

    def flaky(page, st, hdrs, body):
        if page == 2 and calls["n"] == 0:
            calls["n"] += 1
            return 502, {}, b""
        return st, hdrs, body

    o, sink = run(github_target("tags", repo="o/r", per_page=10, transport=GitHubSim(tag_items(25), mutate=flaky)))
    assert isinstance(o, Allowed) and o.count == 25
    assert sink.records[0]["pages"]["detail"][1]["attempts"] == 2


@pytest.mark.parametrize(
    "mutate, category",
    [
        (lambda p, s, h, b: (s, {**h, "content-encoding": "gzip"}, b), "unexpected_encoding"),
        (lambda p, s, h, b: (s, {**h, "content-length": str(len(b) + 10)}, b), "incomplete_body"),
        (lambda p, s, h, b: (s, {**h, "content-length": "5"}, b), "incomplete_body"),
    ],
)
def test_body_integrity_checks(mutate, category):
    sim = GitHubSim(tag_items(5), mutate=mutate)
    o, sink = run(github_target("tags", repo="o/r", transport=sim))
    assert isinstance(o, Blocked) and page_error_class(sink) == category


def test_oversized_responses_are_refused():
    sim = GitHubSim(tag_items(50))
    target = github_target("tags", repo="o/r", per_page=50, transport=sim)
    endpoint = HttpEndpoint(base_url="https://api.github.com", path=target.path, max_response_bytes=1000)
    small = Source("gh", HttpFetcher(endpoint, transport=sim), read_only=True)
    o, sink = run(target.__class__(target.endpoint, small, target.contract, target.scope, target.path))
    assert isinstance(o, Blocked) and page_error_class(sink) == "response_too_large"


# --- the real urllib transport against a local server ----------------------------------


class _Handler(BaseHTTPRequestHandler):
    routes: dict = {}
    hits: list = []

    def do_GET(self):  # noqa: N802
        self.hits.append(self.path)
        route = self.routes.get(self.path.split("?")[0])
        if route is None:
            self.send_response(404)
            self.end_headers()
            return
        route(self)

    def log_message(self, *args):
        pass


@pytest.fixture()
def server():
    _Handler.routes, _Handler.hits = {}, []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _send(handler, status, body=b"", headers=None):
    handler.send_response(status)
    for k, v in (headers or {}).items():
        handler.send_header(k, v)
    if "Content-Length" not in (headers or {}):
        handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def local_target(base, path="/list", contract=None):
    endpoint = HttpEndpoint(base_url=base, path=path)
    source = Source("local", HttpFetcher(endpoint), read_only=True, retryable=True)
    contract = contract or LinkContract(name="local", key_field="name", page_size=2)
    return source, contract


def fence_local(source, contract, limits=None):
    sink = InMemoryEvidenceSink()
    fence = ResultFence(source, contract, sink=sink, limits=limits or Limits(retry_delay_seconds=0))
    return fence.fetch(), sink


def test_urllib_transport_follows_link_pagination(server):
    httpd, base = server

    def page(handler):
        n = int(parse_qs(urlsplit(handler.path).query).get("page", ["1"])[0])
        items = [{"name": f"t{n}a"}, {"name": f"t{n}b"}]
        link = {} if n == 2 else {"Link": f'<{base}/elsewhere/list?per_page=2&page=2>; rel="next", '
                                          f'<{base}/elsewhere/list?per_page=2&page=2>; rel="last"'}
        _send(handler, 200, json.dumps(items).encode(), {"Content-Type": "application/json", **link})

    _Handler.routes["/list"] = page
    o, _ = fence_local(*local_target(base))
    assert isinstance(o, Allowed) and [r["name"] for r in o.records()] == ["t1a", "t1b", "t2a", "t2b"]
    assert _Handler.hits == ["/list?per_page=2", "/list?page=2&per_page=2"]


def test_urllib_transport_never_follows_redirects(server):
    httpd, base = server
    _Handler.routes["/list"] = lambda h: _send(h, 302, headers={"Location": f"{base}/trap"})
    _Handler.routes["/trap"] = lambda h: _send(h, 200, b"[]")
    o, sink = fence_local(*local_target(base))
    assert isinstance(o, Blocked) and page_error_class(sink) == "redirect_refused"
    assert "/trap" not in _Handler.hits


def test_urllib_transport_detects_a_short_body(server):
    httpd, base = server

    def short(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(b'[{"name": "x"}]')  # 15 of 100 declared bytes, then close
        handler.close_connection = True

    _Handler.routes["/list"] = short
    o, sink = fence_local(*local_target(base))
    assert isinstance(o, Blocked) and page_error_class(sink) == "incomplete_body"
    assert sink.records[0]["pages"]["detail"][0]["attempts"] == 2  # retried: a read failure, not bad JSON


def test_urllib_transport_times_out_cooperatively(server):
    httpd, base = server

    def slow(handler):
        time.sleep(1.5)
        try:
            _send(handler, 200, b"[]")
        except (BrokenPipeError, ConnectionResetError):
            pass  # The client gave up at 0.5 s, as the test expects. Without this, Linux prints a traceback.

    _Handler.routes["/list"] = slow
    o, sink = fence_local(*local_target(base), limits=Limits(deadline_seconds=0.5, retry_delay_seconds=0))
    assert isinstance(o, Blocked)
    assert page_error_class(sink) == "timeout"


def test_urllib_transport_connection_refused():
    source, contract = local_target("http://127.0.0.1:9")  # discard port: nothing listens
    o, sink = fence_local(source, contract)
    assert isinstance(o, Blocked) and page_error_class(sink) == "connection"


def test_fetch_request_timeout_is_passed_to_the_transport():
    seen = []

    def transport(url, headers, timeout, max_bytes):
        seen.append((timeout, max_bytes))
        return 200, {}, b"[]"

    fetcher = HttpFetcher(HttpEndpoint(base_url="https://h", path="/x", max_response_bytes=1234), transport=transport)
    fetcher(FetchRequest(1, {}, 3.5))
    assert seen == [(3.5, 1234)]
