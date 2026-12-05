"""Operator-configured HTTP GET source for JSON list APIs. Standard library only.

Where requests go is fixed by configuration, not by responses:

* Every request URL is rebuilt from the configured origin and path, plus the
  approved scope and the continuation values the contract extracted. A URL
  supplied by the server (a ``Link`` target, a redirect) is never requested.
* Redirects are not followed. A 3xx response is a fetch failure.
* A bearer token is read from a named environment variable at request time
  and sent only to the configured origin. It is never stored on the object,
  logged, or recorded.
* Reads are bounded by ``max_response_bytes``. A compressed body is refused,
  so ``Content-Length`` describes exactly the bytes read, and a mismatch is
  reported as an incomplete body rather than surfacing later as bad JSON.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import os
import socket
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from .collector import FetchAuthorizationError, FetchError, FetchRequest, TransientFetchError
from .config import ConfigurationError
from .model import PageResponse

# (url, headers, timeout seconds, max bytes) -> (status, lowercase headers, body)
Transport = Callable[[str, Mapping[str, str], float, int], tuple[int, Mapping[str, str], bytes]]

_LOOPBACK_NAMES = {"localhost"}
_FORBIDDEN_STATIC_HEADERS = {"authorization", "cookie", "proxy-authorization", "host", "content-length"}


def _is_loopback(host: str | None) -> bool:
    if host is None:
        return False
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, parts.hostname, parts.port or {"https": 443, "http": 80}.get(scheme)


@dataclass(frozen=True)
class HttpEndpoint:
    """One approved destination: origin plus a fixed path."""

    base_url: str  # scheme://host[:port] only
    path: str  # fixed, approved path; no query or fragment
    headers: Mapping[str, str] = field(default_factory=dict)  # static, non-secret headers
    token_env: str | None = None  # environment variable holding a bearer token
    max_response_bytes: int = 4 * 1024 * 1024

    def __post_init__(self) -> None:
        try:
            parts = urlsplit(self.base_url)
            parts.port  # noqa: B018 - raises ValueError on a malformed port
        except ValueError as exc:
            raise ConfigurationError("base_url is not a valid URL") from exc
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ConfigurationError("base_url must be an absolute http(s) URL")
        if parts.scheme == "http" and not _is_loopback(parts.hostname):
            raise ConfigurationError("plain http is allowed only for loopback hosts; use https")
        if parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
            raise ConfigurationError("base_url must be scheme://host[:port] with no path, query or credentials")
        if not isinstance(self.path, str) or not self.path.startswith("/") or any(c in self.path for c in "?#\\"):
            raise ConfigurationError("path must be an absolute path with no query or fragment")
        if any(seg in (".", "..") for seg in self.path.split("/")):
            raise ConfigurationError("path must not contain dot segments")
        if any(ord(c) < 33 or ord(c) == 127 for c in self.path):
            raise ConfigurationError("path must not contain spaces or control characters")
        headers = {}
        for name, value in dict(self.headers).items():
            if not isinstance(name, str) or not isinstance(value, str) or any(c in name + value for c in "\r\n"):
                raise ConfigurationError("headers must be single-line strings")
            if name.lower() in _FORBIDDEN_STATIC_HEADERS:
                raise ConfigurationError(f"header {name!r} may not be configured statically; use token_env for credentials")
            headers[name] = value
        object.__setattr__(self, "headers", MappingProxyType(headers))
        object.__setattr__(self, "base_url", f"{parts.scheme}://{parts.netloc}")
        if self.token_env is not None and (not isinstance(self.token_env, str) or not self.token_env.strip()):
            raise ConfigurationError("token_env must name an environment variable")
        mrb = self.max_response_bytes
        if isinstance(mrb, bool) or not isinstance(mrb, int) or not 1 <= mrb <= 256 * 1024 * 1024:
            raise ConfigurationError("max_response_bytes must be an integer from 1 to 256 MiB")

    @property
    def origin(self) -> tuple[str, str | None, int | None]:
        return _origin(self.base_url)


def _encode_value(value: Any) -> str | list[str] | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return [str(_encode_value(v)) for v in value if v is not None]
    return str(value)


class HttpFetcher:
    """Fetch callable for ``Source``. Returns ``PageResponse`` on HTTP 200 and
    raises a categorized ``FetchError`` for everything else."""

    def __init__(
        self,
        endpoint: HttpEndpoint,
        *,
        transport: Transport | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.endpoint = endpoint
        self._transport = transport or urllib_transport
        self._environ = environ if environ is not None else os.environ

    def __repr__(self) -> str:
        return f"HttpFetcher({self.endpoint.base_url}{self.endpoint.path})"

    def build_url(self, params: Mapping[str, Any]) -> str:
        pairs: list[tuple[str, str]] = []
        for name in sorted(params):
            encoded = _encode_value(params[name])
            if encoded is None:
                continue
            for value in encoded if isinstance(encoded, list) else [encoded]:
                pairs.append((name, value))
        query = urlencode(pairs, quote_via=quote)
        return f"{self.endpoint.base_url}{self.endpoint.path}" + (f"?{query}" if query else "")

    def __call__(self, request: FetchRequest) -> PageResponse:
        ep = self.endpoint
        url = self.build_url(request.params)
        if _origin(url) != ep.origin:  # by construction; checked again before credentials
            raise FetchError("destination outside the configured origin", category="destination_refused")
        headers = dict(ep.headers)
        if ep.token_env is not None:
            token = self._environ.get(ep.token_env, "")
            if not token.strip():
                raise FetchAuthorizationError("credential not available", category="credential_missing")
            headers["Authorization"] = f"Bearer {token.strip()}"
        status, raw_headers, body = self._transport(url, headers, max(request.timeout, 0.001), ep.max_response_bytes)
        resp_headers = {str(k).lower(): str(v) for k, v in dict(raw_headers).items()}
        _raise_for_status(status, resp_headers)
        encoding = resp_headers.get("content-encoding", "identity").strip().lower()
        if encoding not in ("", "identity"):
            raise FetchError("compressed responses are not accepted", category="unexpected_encoding")
        if len(body) > ep.max_response_bytes:
            raise FetchError("response exceeds max_response_bytes", category="response_too_large")
        declared = resp_headers.get("content-length", "").strip()
        if declared.isdigit() and int(declared) != len(body):
            raise TransientFetchError("body length differs from Content-Length", category="incomplete_body")
        return PageResponse(body=body, headers=resp_headers, url=url)


def _raise_for_status(status: int, headers: Mapping[str, str]) -> None:
    if status == 200:
        return
    if 300 <= status < 400:
        raise FetchError("redirect not followed", category="redirect_refused")
    if status == 401:
        raise FetchAuthorizationError("unauthorized", category="http_401")
    if status == 429 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)):
        raise FetchError("rate limited", category="rate_limited")
    if status == 403:
        raise FetchAuthorizationError("forbidden", category="http_403")
    if status in (500, 502, 503, 504):
        raise TransientFetchError("server error", category=f"http_{status}")
    raise FetchError("unexpected status", category=f"http_{status}")


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None  # urllib then raises HTTPError carrying the 3xx status


_OPENER = urllib.request.build_opener(_RefuseRedirects())


def urllib_transport(
    url: str, headers: Mapping[str, str], timeout: float, max_bytes: int
) -> tuple[int, Mapping[str, str], bytes]:
    """One GET with ``urllib``. Error bodies are never read."""
    req = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        resp = _OPENER.open(req, timeout=timeout)
    except urllib.error.HTTPError as err:
        hdrs = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        err.close()
        return err.code, hdrs, b""
    except urllib.error.URLError as err:
        if isinstance(err.reason, (TimeoutError, socket.timeout)):
            raise TimeoutError("request timed out") from None
        raise ConnectionError("connection failed") from None
    except (TimeoutError, socket.timeout):
        raise TimeoutError("request timed out") from None
    except (http.client.HTTPException, OSError):
        raise ConnectionError("connection failed") from None
    with resp:
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        try:
            body = resp.read(max_bytes + 1)
        except http.client.IncompleteRead as err:
            body = bytes(err.partial)
        except (TimeoutError, socket.timeout):
            raise TimeoutError("read timed out") from None
        return resp.status, hdrs, body


# --- recorded fixtures --------------------------------------------------------

FIXTURE_SCHEMA = "resultfence.http-fixture.v1"
RECORDED_HEADERS = ("link", "content-type", "content-length", "content-encoding")


def _request_key(url: str) -> tuple[str, list[tuple[str, str]]]:
    parts = urlsplit(url)
    return parts.path, sorted(parse_qsl(parts.query, keep_blank_values=True))


class RecordingTransport:
    """Wraps a transport and keeps each exchange for a fixture: path, query,
    status, a few response headers and the body. Request headers (which may
    carry a token) are never kept."""

    def __init__(self, inner: Transport | None = None) -> None:
        self.inner = inner or urllib_transport
        self.exchanges: list[dict[str, Any]] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: float, max_bytes: int):
        status, hdrs, body = self.inner(url, headers, timeout, max_bytes)
        path, query = _request_key(url)
        exchange: dict[str, Any] = {
            "path": path,
            "query": [list(pair) for pair in query],
            "status": status,
            "headers": {k: hdrs[k] for k in RECORDED_HEADERS if k in hdrs},
        }
        try:
            exchange["body"] = body.decode("utf-8")
        except UnicodeDecodeError:
            exchange["body_b64"] = base64.b64encode(body).decode("ascii")
        self.exchanges.append(exchange)
        return status, hdrs, body


class FixtureTransport:
    """Serves recorded exchanges by request path and query, offline. A request
    with no recorded exchange fails as ``fixture_miss``."""

    def __init__(self, base_url: str, exchanges: list[Mapping[str, Any]]) -> None:
        self.origin = _origin(base_url)
        self.exchanges = list(exchanges)
        self.requests: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: float, max_bytes: int):
        self.requests.append((url, dict(headers)))
        if _origin(url) != self.origin:
            raise FetchError("request outside the recorded origin", category="fixture_miss")
        key = _request_key(url)
        for ex in self.exchanges:
            if (ex["path"], sorted(tuple(p) for p in ex["query"])) == key:
                body = ex["body"].encode("utf-8") if "body" in ex else base64.b64decode(ex["body_b64"])
                return int(ex["status"]), dict(ex["headers"]), body[: max_bytes + 1]
        raise FetchError("no recorded exchange for this request", category="fixture_miss")
