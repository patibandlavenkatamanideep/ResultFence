"""Value types shared by the collector, verifier, policy and evidence.

Everything here is plain data. Page facts never hold raw record keys, cursors or
snapshot tokens: those become run-local ordinal identities (``k1``, ``c1``,
``s1``) that preserve equality, which is all the verifier needs. That is what
lets a replay bundle reproduce uniqueness and continuity checks without
retaining customer identifiers.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any
from collections.abc import Mapping


class _StrEnum(str, Enum):
    def __str__(self) -> str:
        return str(self.value)


class CollectionState(_StrEnum):
    """What the collected pages establish about coverage of the query scope."""

    COUNT_MATCHED = "COUNT_MATCHED"  # exact total and terminal signal agree
    EXHAUSTED = "EXHAUSTED"  # terminal signal alone; no exact total to compare
    PARTIAL = "PARTIAL"  # known incompleteness (failure, cap, flag, bound)
    UNVERIFIABLE = "UNVERIFIABLE"  # insufficient or contradictory metadata


class ConsistencyState(_StrEnum):
    SNAPSHOT_VERIFIED = "SNAPSHOT_VERIFIED"
    NOT_PROVIDED = "NOT_PROVIDED"
    CHANGED = "CHANGED"
    UNKNOWN = "UNKNOWN"


class DeliveryState(_StrEnum):
    FITS_BUDGET = "FITS_BUDGET"  # preflight: actual serialized bytes within budget
    HANDOFF_VERIFIED = "HANDOFF_VERIFIED"  # instrumented recipient matched the bytes
    OVER_BUDGET = "OVER_BUDGET"  # preflight refusal; not an observed truncation
    HANDOFF_MISMATCH = "HANDOFF_MISMATCH"  # recipient observed different bytes
    NOT_CHECKED = "NOT_CHECKED"


class DeliveryMode(_StrEnum):
    """What an ALLOW hands over. The operator chooses it when configuring the
    gate; a caller cannot change it per call."""

    RECORDS = "records"  # default: the verified records, verbatim
    COUNT = "count"  # opt-in: the verified count and gate metadata, no records


class Decision(_StrEnum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"


class CheckState(_StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"  # observed to fail
    UNKNOWN = "UNKNOWN"  # not observed
    NOT_APPLICABLE = "NOT_APPLICABLE"


class PageStatus(_StrEnum):
    OK = "ok"
    FETCH_FAILED = "fetch_failed"
    DECODE_FAILED = "decode_failed"
    JSON_INVALID = "json_invalid"
    BODY_INVALID = "body_invalid"


class Reason(_StrEnum):
    """Stable reason codes. The spec's minimum set plus six that keep distinct
    failures distinct (decode vs. JSON, missing vs. malformed metadata,
    non-advancing offsets, approximate totals, continuation that tries to
    change the approved query scope)."""

    PAGE_FETCH_FAILED = "PAGE_FETCH_FAILED"
    PAGE_DECODE_FAILED = "PAGE_DECODE_FAILED"
    PAGE_JSON_INVALID = "PAGE_JSON_INVALID"
    PAGE_BODY_INVALID = "PAGE_BODY_INVALID"
    METADATA_MISSING = "METADATA_MISSING"
    METADATA_INVALID = "METADATA_INVALID"
    METADATA_CONFLICT = "METADATA_CONFLICT"
    CURSOR_REPEATED = "CURSOR_REPEATED"
    CONTINUATION_OUT_OF_SCOPE = "CONTINUATION_OUT_OF_SCOPE"
    OFFSET_GAP = "OFFSET_GAP"
    OFFSET_NOT_ADVANCING = "OFFSET_NOT_ADVANCING"
    KEY_INVALID = "KEY_INVALID"
    DUPLICATE_KEYS = "DUPLICATE_KEYS"
    TOTAL_CHANGED = "TOTAL_CHANGED"
    TOTAL_NOT_EXACT = "TOTAL_NOT_EXACT"
    COUNT_MISMATCH = "COUNT_MISMATCH"
    SNAPSHOT_CHANGED = "SNAPSHOT_CHANGED"
    SOURCE_INCOMPLETE = "SOURCE_INCOMPLETE"
    EMPTY_PAGE_WITH_MORE = "EMPTY_PAGE_WITH_MORE"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    POLICY_ASSURANCE_UNAVAILABLE = "POLICY_ASSURANCE_UNAVAILABLE"
    DELIVERY_BUDGET_EXCEEDED = "DELIVERY_BUDGET_EXCEEDED"
    HANDOFF_MISMATCH = "HANDOFF_MISMATCH"
    EVIDENCE_WRITE_FAILED = "EVIDENCE_WRITE_FAILED"


class FactsFormatError(ValueError):
    """Serialized facts do not match the expected shape."""


@dataclass(frozen=True)
class PageResponse:
    """A fetched page plus the transport metadata some contracts read.

    Fetch callables may return this instead of a bare body. ``headers`` are
    matched case-insensitively. ``url`` is the URL that was requested; link
    contracts compare continuation links against it. Neither is ever recorded
    in evidence.
    """

    body: Any
    headers: Mapping[str, str] = field(default_factory=dict)
    url: str | None = None

    def __post_init__(self) -> None:
        lowered = {str(k).lower(): str(v) for k, v in dict(self.headers).items()}
        object.__setattr__(self, "headers", MappingProxyType(lowered))

    def __repr__(self) -> str:  # bodies and URLs can be sensitive
        return f"PageResponse(<{len(self.headers)} headers>)"


_ERROR_CLASS = re.compile(r"[a-z][a-z0-9_]{0,47}")


@dataclass(frozen=True)
class InvalidBody:
    """An adapter's finding that a response arrived but breaks the structure
    its source declares (for example an MCP tool's output schema). The page
    is recorded as ``PAGE_BODY_INVALID`` with this ``error_class``, a short
    non-sensitive label; no response content is kept."""

    error_class: str

    def __post_init__(self) -> None:
        if not isinstance(self.error_class, str) or not _ERROR_CLASS.fullmatch(self.error_class):
            raise ValueError("error_class must be a short snake_case label")


@dataclass(frozen=True)
class Finding:
    """One observed problem. ``detail`` is short and never carries raw values."""

    code: Reason
    page: int | None = None
    field: str | None = None
    detail: str | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code.value}
        if self.page is not None:
            out["page"] = self.page
        if self.field is not None:
            out["field"] = self.field
        if self.detail is not None:
            out["detail"] = self.detail
        return out


# Observation of one control field on one page. Absent and explicit null are
# kept apart because some contracts give them different meanings.
OK, ABSENT_STATE, NULL_STATE, INVALID_STATE = "ok", "absent", "null", "invalid"
_OBS_STATES = (OK, ABSENT_STATE, NULL_STATE, INVALID_STATE)


@dataclass(frozen=True)
class Obs:
    state: str
    value: Any = None

    @property
    def ok(self) -> bool:
        return self.state == OK

    def to_json(self) -> dict[str, Any]:
        if self.state == OK:
            return {"state": OK, "value": self.value}
        return {"state": self.state}

    @classmethod
    def from_json(cls, data: Any) -> Obs:
        if not isinstance(data, dict) or data.get("state") not in _OBS_STATES:
            raise FactsFormatError("observation must be an object with a known state")
        if data["state"] == OK:
            if "value" not in data:
                raise FactsFormatError("ok observation needs a value")
            value = data["value"]
            if not isinstance(value, (bool, int, str)):
                raise FactsFormatError("observation value must be a boolean, integer or string")
            return cls(OK, value)
        return cls(data["state"])


ABSENT = Obs(ABSENT_STATE)
NULL = Obs(NULL_STATE)
INVALID = Obs(INVALID_STATE)

META_FIELDS = (
    "has_more",
    "next_cursor",
    "total",
    "total_exact",
    "snapshot",
    "incomplete",
    "returned_offset",
    "next_page",  # link contracts: page number carried by the next link
    "last_page",  # link contracts: page number carried by the last link
    "next_in_scope",  # link contracts: next link keeps origin and query scope
)


def _freeze(mapping: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(mapping))


@dataclass(frozen=True)
class PageFacts:
    """Normalized facts about one page position, successful or not."""

    page: int  # 1-based position in the run
    request: Mapping[str, Any]  # normalized request identity, e.g. {"cursor": "c3"}
    attempts: int
    status: PageStatus
    error_class: str | None = None
    keys: tuple[str | None, ...] = ()  # one identity per record; None = invalid key
    has_more: Obs = ABSENT
    next_cursor: Obs = ABSENT
    total: Obs = ABSENT
    total_exact: Obs = ABSENT
    snapshot: Obs = ABSENT
    incomplete: Obs = ABSENT
    returned_offset: Obs = ABSENT
    next_page: Obs = ABSENT
    last_page: Obs = ABSENT
    next_in_scope: Obs = ABSENT

    @property
    def item_count(self) -> int:
        return len(self.keys)

    def to_json(self) -> dict[str, Any]:
        meta = {
            name: getattr(self, name).to_json()
            for name in META_FIELDS
            if getattr(self, name).state != ABSENT_STATE
        }
        out: dict[str, Any] = {
            "page": self.page,
            "request": dict(self.request),
            "attempts": self.attempts,
            "status": self.status.value,
            "keys": list(self.keys),
            "meta": meta,
        }
        if self.error_class is not None:
            out["error_class"] = self.error_class
        return out

    @classmethod
    def from_json(cls, data: Any) -> PageFacts:
        if not isinstance(data, dict):
            raise FactsFormatError("page facts must be an object")
        page = data.get("page")
        attempts = data.get("attempts")
        if not _is_int(page) or page < 1:
            raise FactsFormatError("page must be a positive integer")
        if not _is_int(attempts) or attempts < 0:
            raise FactsFormatError("attempts must be a nonnegative integer")
        try:
            status = PageStatus(data.get("status"))
        except ValueError as exc:
            raise FactsFormatError("unknown page status") from exc
        request = data.get("request")
        if not isinstance(request, dict) or not all(
            v is None or isinstance(v, (str, int)) for v in request.values()
        ):
            raise FactsFormatError("request must be an object of strings, integers or nulls")
        keys = data.get("keys")
        if not isinstance(keys, list) or not all(k is None or isinstance(k, str) for k in keys):
            raise FactsFormatError("keys must be a list of strings or nulls")
        meta = data.get("meta", {})
        if not isinstance(meta, dict) or not set(meta) <= set(META_FIELDS):
            raise FactsFormatError("meta must be an object of known fields")
        error_class = data.get("error_class")
        if error_class is not None and not isinstance(error_class, str):
            raise FactsFormatError("error_class must be a string")
        return cls(
            page=page,
            request=_freeze(request),
            attempts=attempts,
            status=status,
            error_class=error_class,
            keys=tuple(keys),
            **{name: Obs.from_json(value) for name, value in meta.items()},
        )


STOP_KINDS = ("terminal", "halted", "fetch_failed", "limit")
LIMIT_NAMES = ("max_pages", "max_records", "deadline_seconds")


@dataclass(frozen=True)
class Stop:
    """Why the collector stopped requesting pages. Informational for the
    verifier except for configured limits, which only the collector observes."""

    kind: str
    page: int | None = None
    limit: str | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.page is not None:
            out["page"] = self.page
        if self.limit is not None:
            out["limit"] = self.limit
        return out

    @classmethod
    def from_json(cls, data: Any) -> Stop:
        if not isinstance(data, dict) or data.get("kind") not in STOP_KINDS:
            raise FactsFormatError("stop must be an object with a known kind")
        page = data.get("page")
        if page is not None and (not _is_int(page) or page < 1):
            raise FactsFormatError("stop page must be a positive integer")
        limit = data.get("limit")
        if data["kind"] == "limit" and limit not in LIMIT_NAMES:
            raise FactsFormatError("limit stop must name a known limit")
        if data["kind"] != "limit" and limit is not None:
            raise FactsFormatError("only a limit stop names a limit")
        return cls(data["kind"], page, limit)


@dataclass(frozen=True)
class RunFacts:
    """The normalized, replayable input to the verifier."""

    pages: tuple[PageFacts, ...]
    stop: Stop

    def to_json(self) -> dict[str, Any]:
        return {"pages": [p.to_json() for p in self.pages], "stop": self.stop.to_json()}

    @classmethod
    def from_json(cls, data: Any) -> RunFacts:
        if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
            raise FactsFormatError("run must be an object with a pages list")
        pages = tuple(PageFacts.from_json(p) for p in data["pages"])
        return cls(pages, Stop.from_json(data.get("stop")))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
