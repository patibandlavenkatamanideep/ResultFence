"""Bounded page acquisition. The collector records ordered outcomes; it does
not decide completeness."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from collections.abc import Callable, Mapping

from .config import ConfigurationError, Limits
from .contracts import Contract, IdentityMaps, Request, read_page
from .model import PageFacts, PageStatus, RunFacts, Stop
from .verifier import Signal, Tracker


class FetchError(Exception):
    """A failure a fetch callable reports deliberately. ``category`` is a
    short, non-sensitive label (for example ``http_404``) recorded in
    evidence; the message never is."""

    category = "error"

    def __init__(self, *args: object, category: str | None = None) -> None:
        super().__init__(*args)
        if category is not None:
            self.category = category


class TransientFetchError(FetchError):
    """Temporary failure; retried only for a read-only, retryable source."""

    category = "transient"


class FetchAuthorizationError(FetchError):
    """The principal may not read this scope. Never retried."""

    category = "authorization"


def _classify(exc: Exception) -> tuple[str, bool]:
    """Map an exception to (category, retryable). Messages are never kept:
    they can carry URLs, tokens or response bodies."""
    if isinstance(exc, FetchAuthorizationError):
        return exc.category, False
    if isinstance(exc, TransientFetchError):
        return exc.category, True
    if isinstance(exc, FetchError):
        return exc.category, False
    if isinstance(exc, TimeoutError):
        return "timeout", True
    if isinstance(exc, ConnectionError):
        return "connection", True
    return "error", False


@dataclass(frozen=True)
class FetchRequest:
    """What a fetch callable receives. ``timeout`` is the time left before the
    shared deadline. Honouring it is cooperative: Python code cannot be
    preempted, so a callback that ignores it is outside the bound (a late
    page is still refused)."""

    page: int
    params: Mapping[str, Any]
    timeout: float


@dataclass(frozen=True)
class Source:
    """A protected tool. Only explicitly read-only sources are accepted."""

    name: str
    fetch: Callable[[FetchRequest], Any]
    read_only: bool
    retryable: bool = False


_SCALARS = (str, int, float, bool, type(None))


def _freeze_value(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        raise ConfigurationError("scope values must be finite")
    if isinstance(value, _SCALARS):
        return value
    if isinstance(value, (list, tuple)) and all(isinstance(v, _SCALARS) for v in value):
        return tuple(_freeze_value(v) for v in value)
    raise ConfigurationError("scope values must be JSON scalars or lists of scalars")


class QueryScope:
    """Immutable, approved query state: tenant or principal scope, filters and
    sort. Every page request is built from it plus continuation only, so a
    continuation cannot change what is being read. Credentials belong inside
    the fetch callable, not here."""

    __slots__ = ("_params",)

    def __init__(self, params: Mapping[str, Any] | None = None) -> None:
        params = dict(params or {})
        if not all(isinstance(k, str) and k for k in params):
            raise ConfigurationError("scope parameter names must be nonempty strings")
        frozen = {k: _freeze_value(params[k]) for k in sorted(params)}
        object.__setattr__(self, "_params", MappingProxyType(frozen))

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("QueryScope is immutable")

    @property
    def params(self) -> Mapping[str, Any]:
        return self._params

    def canonical(self) -> bytes:
        return json.dumps(dict(self._params), sort_keys=True, separators=(",", ":")).encode("utf-8")

    def __repr__(self) -> str:  # values may be sensitive
        return f"QueryScope(<{len(self._params)} params>)"


@dataclass
class CollectedRun:
    facts: RunFacts
    records: list[Any]
    attempts: int
    elapsed_seconds: float


def collect(
    source: Source,
    contract: Contract,
    scope: QueryScope,
    limits: Limits,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> CollectedRun:
    overlap = contract.continuation_params & set(scope.params)
    if overlap:
        raise ConfigurationError(f"scope may not set continuation parameters: {sorted(overlap)}")

    ids = IdentityMaps()
    tracker = Tracker(contract)
    start = clock()
    pages: list[PageFacts] = []
    records: list[Any] = []
    total_attempts = 0
    request: Request = contract.first_request()

    def remaining() -> float:
        return limits.deadline_seconds - (clock() - start)

    while True:
        page_no = len(pages) + 1
        if page_no > limits.max_pages:
            stop = Stop("limit", page_no, "max_pages")
            break
        if remaining() <= 0:
            stop = Stop("limit", page_no, "deadline_seconds")
            break

        params = MappingProxyType({**scope.params, **request.params})
        attempts = 0
        fetched = False
        body: Any = None
        error_class = "unspecified"
        deadline_hit = False
        while True:
            left = remaining()
            if left <= 0:
                deadline_hit = True
                break
            attempts += 1
            try:
                body = source.fetch(FetchRequest(page_no, params, left))
                fetched = True
                break
            except Exception as exc:  # any fetch failure becomes a recorded fact
                error_class, retryable = _classify(exc)
                if not (retryable and source.retryable and attempts < limits.max_attempts_per_page):
                    break
                delay = min(limits.retry_delay_seconds, max(0.0, remaining()))
                if delay > 0:
                    sleep(delay)
        total_attempts += attempts

        if not fetched:
            if attempts:
                pages.append(PageFacts(page_no, request.identity, attempts, PageStatus.FETCH_FAILED, error_class))
            if deadline_hit:
                stop = Stop("limit", page_no, "deadline_seconds")
            else:
                stop = Stop("fetch_failed", page_no)
            break

        facts, page_records, raw_cursor = read_page(
            contract, body, page=page_no, request=request, attempts=attempts, ids=ids
        )
        pages.append(facts)
        signal, _ = tracker.step(facts)
        if facts.status is PageStatus.OK:
            records.extend(page_records)
        if len(records) > limits.max_records:
            stop = Stop("limit", page_no, "max_records")
            break
        if remaining() < 0:  # the callback overran the shared deadline
            stop = Stop("limit", page_no, "deadline_seconds")
            break
        if signal is Signal.TERMINAL:
            stop = Stop("terminal", page_no)
            break
        if signal is Signal.HALT:
            stop = Stop("halted", page_no)
            break
        request = contract.next_request(request, facts, raw_cursor)

    return CollectedRun(RunFacts(tuple(pages), stop), records, total_attempts, clock() - start)
