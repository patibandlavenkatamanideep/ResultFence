"""Source contracts and the page adapter.

A contract is configured by the application, never inferred from tool output.
It says where records and control metadata live, how a request advances, what
termination means, which key is stable, and whether totals and snapshots are
usable. ``read_page`` validates one raw page against it and normalizes the
result into ``PageFacts``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields
from types import MappingProxyType
from typing import Any, ClassVar, Union
from collections.abc import Mapping

from .config import ConfigurationError
from .model import ABSENT, INVALID, NULL, Obs, OK, PageFacts, PageStatus

KEY_TYPES = ("str", "int")
CURSOR_SOURCES = ("field", "last_key")
_MAX_PAGE_SIZE = 10_000


def _name(value: Any, what: str, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{what} must be a nonempty string")


def _distinct(names: list[str | None], what: str) -> None:
    present = [n for n in names if n is not None]
    if len(present) != len(set(present)):
        raise ConfigurationError(f"{what} must be distinct")


@dataclass(frozen=True)
class Request:
    """Continuation for one page. ``params`` may hold an opaque cursor and stays
    in memory; only ``identity`` is recorded."""

    params: Mapping[str, Any]
    identity: Mapping[str, Any]


@dataclass(frozen=True)
class CursorContract:
    """Cursor pagination with an explicit boolean continuation flag.

    ``has_more`` must be a real boolean on every page. When true, the page must
    advance to a cursor not requested before: read from ``next_cursor_field``
    (``cursor_source="field"``) or derived from the last record's key
    (``cursor_source="last_key"``, as list APIs that page by object ID do).
    When false, a ``field`` contract must not advertise a cursor.
    """

    style: ClassVar[str] = "cursor"

    name: str
    version: str = "1"
    items_field: str = "data"
    key_field: str = "id"
    key_type: str = "str"
    has_more_field: str = "has_more"
    cursor_source: str = "field"
    next_cursor_field: str | None = "next_cursor"
    cursor_param: str = "cursor"
    limit_param: str | None = "limit"
    page_size: int = 100
    total_field: str | None = None  # configure only for an exact in-scope total
    total_exact_field: str | None = None  # optional per-page boolean exactness flag
    snapshot_field: str | None = None  # contract-defined point-in-time read identifier
    incomplete_field: str | None = None  # explicit source incompleteness flag

    def __post_init__(self) -> None:
        _validate_common(self)
        _name(self.has_more_field, "has_more_field")
        if self.cursor_source not in CURSOR_SOURCES:
            raise ConfigurationError(f"cursor_source must be one of {CURSOR_SOURCES}")
        if self.cursor_source == "field":
            _name(self.next_cursor_field, "next_cursor_field")
        elif self.next_cursor_field is not None:
            raise ConfigurationError("a last_key contract derives its cursor; set next_cursor_field=None")
        _name(self.cursor_param, "cursor_param")
        _name(self.limit_param, "limit_param", optional=True)
        _distinct([self.cursor_param, self.limit_param], "request parameter names")
        _distinct(
            [
                self.items_field,
                self.has_more_field,
                self.next_cursor_field,
                self.total_field,
                self.total_exact_field,
                self.snapshot_field,
                self.incomplete_field,
            ],
            "response field names",
        )

    @property
    def continuation_params(self) -> frozenset[str]:
        return frozenset(p for p in (self.cursor_param, self.limit_param) if p)

    def first_request(self) -> Request:
        params = {self.limit_param: self.page_size} if self.limit_param else {}
        return Request(MappingProxyType(params), MappingProxyType({"cursor": None}))

    def next_request(self, previous: Request, facts: PageFacts, raw_cursor: Any) -> Request:
        params = {self.cursor_param: raw_cursor}
        if self.limit_param:
            params[self.limit_param] = self.page_size
        return Request(MappingProxyType(params), MappingProxyType({"cursor": facts.next_cursor.value}))

    def to_json(self) -> dict[str, Any]:
        return {"style": self.style, **{f.name: getattr(self, f.name) for f in fields(self)}}


@dataclass(frozen=True)
class OffsetContract:
    """Offset pagination with an exact in-scope total.

    Requests start at ``origin`` and advance by the number of records the
    previous page returned. The total must be a nonnegative integer, stable on
    every page, and exact; collection stops only when coverage reaches it.
    ``returned_offset_field`` lets the source echo the position it served so
    gaps and non-advancing pages are caught directly.
    """

    style: ClassVar[str] = "offset"

    name: str
    version: str = "1"
    items_field: str = "items"
    key_field: str = "id"
    key_type: str = "str"
    total_field: str = "total"
    total_exact_field: str | None = None
    returned_offset_field: str | None = None
    offset_param: str = "offset"
    limit_param: str = "limit"
    origin: int = 0
    page_size: int = 100
    snapshot_field: str | None = None
    incomplete_field: str | None = None

    def __post_init__(self) -> None:
        _validate_common(self)
        _name(self.total_field, "total_field")
        _name(self.offset_param, "offset_param")
        _name(self.limit_param, "limit_param")
        _distinct([self.offset_param, self.limit_param], "request parameter names")
        if isinstance(self.origin, bool) or not isinstance(self.origin, int) or self.origin < 0:
            raise ConfigurationError("origin must be a nonnegative integer")
        _distinct(
            [
                self.items_field,
                self.total_field,
                self.total_exact_field,
                self.returned_offset_field,
                self.snapshot_field,
                self.incomplete_field,
            ],
            "response field names",
        )

    @property
    def continuation_params(self) -> frozenset[str]:
        return frozenset((self.offset_param, self.limit_param))

    def first_request(self) -> Request:
        return self._request(self.origin)

    def next_request(self, previous: Request, facts: PageFacts, raw_cursor: Any) -> Request:
        return self._request(previous.identity["offset"] + facts.item_count)

    def _request(self, offset: int) -> Request:
        return Request(
            MappingProxyType({self.offset_param: offset, self.limit_param: self.page_size}),
            MappingProxyType({"offset": offset, "limit": self.page_size}),
        )

    def to_json(self) -> dict[str, Any]:
        return {"style": self.style, **{f.name: getattr(self, f.name) for f in fields(self)}}


Contract = Union[CursorContract, OffsetContract]


def _validate_common(c: Any) -> None:
    _name(c.name, "name")
    _name(c.version, "version")
    _name(c.items_field, "items_field")
    _name(c.key_field, "key_field")
    if c.key_type not in KEY_TYPES:
        raise ConfigurationError(f"key_type must be one of {KEY_TYPES}")
    if isinstance(c.page_size, bool) or not isinstance(c.page_size, int) or not 1 <= c.page_size <= _MAX_PAGE_SIZE:
        raise ConfigurationError(f"page_size must be an integer from 1 to {_MAX_PAGE_SIZE}")
    for attr in ("total_field", "total_exact_field", "snapshot_field", "incomplete_field"):
        _name(getattr(c, attr), attr, optional=True)
    if getattr(c, "returned_offset_field", None) is not None:
        _name(c.returned_offset_field, "returned_offset_field")
    if c.total_exact_field is not None and c.total_field is None:
        raise ConfigurationError("total_exact_field needs total_field")


def contract_from_json(data: Any) -> Contract:
    if not isinstance(data, dict):
        raise ConfigurationError("contract must be an object")
    body = dict(data)
    style = body.pop("style", None)
    cls = {"cursor": CursorContract, "offset": OffsetContract}.get(style)  # type: ignore[arg-type]
    if cls is None:
        raise ConfigurationError("contract style must be 'cursor' or 'offset'")
    known = {f.name for f in fields(cls)}
    if set(body) - known:
        raise ConfigurationError(f"unknown contract fields: {sorted(set(body) - known)}")
    return cls(**body)


class IdentityMaps:
    """Run-local ordinal identities. Equal raw values map to equal identities;
    values of different types never merge (key ``1`` is not key ``"1"``)."""

    def __init__(self) -> None:
        self._maps: dict[str, dict[Any, str]] = {"k": {}, "c": {}, "s": {}}

    def _get(self, kind: str, raw: Any) -> str:
        table = self._maps[kind]
        if raw not in table:
            table[raw] = f"{kind}{len(table) + 1}"
        return table[raw]

    def key(self, raw: Any) -> str:
        return self._get("k", raw)

    def cursor(self, raw: Any) -> str:
        return self._get("c", raw)

    def snapshot(self, raw: Any) -> str:
        return self._get("s", raw)


def _tag(value: Any) -> tuple[str, Any]:
    return ("i" if isinstance(value, int) else "s", value)


def _valid_key(contract: Contract, value: Any) -> bool:
    if contract.key_type == "str":
        return isinstance(value, str) and bool(value.strip())
    return isinstance(value, int) and not isinstance(value, bool)


class _DuplicateName(ValueError):
    pass


def _no_duplicate_names(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, value in pairs:
        if name in out:
            raise _DuplicateName(name)
        out[name] = value
    return out


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def _bool_obs(doc: Mapping[str, Any], name: str | None) -> Obs:
    if name is None or name not in doc:
        return ABSENT
    value = doc[name]
    if value is None:
        return NULL
    return Obs(OK, value) if isinstance(value, bool) else INVALID


def _count_obs(doc: Mapping[str, Any], name: str | None) -> Obs:
    if name is None or name not in doc:
        return ABSENT
    value = doc[name]
    if value is None:
        return NULL
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return Obs(OK, value)
    return INVALID


def read_page(
    contract: Contract,
    body: Any,
    *,
    page: int,
    request: Request,
    attempts: int,
    ids: IdentityMaps,
) -> tuple[PageFacts, list[Any], Any]:
    """Validate one fetched body. Returns (facts, records, raw continuation).

    Accepts UTF-8 JSON bytes, JSON text, or an already-parsed mapping. Records
    are returned only for a structurally valid page.
    """

    def failed(status: PageStatus, error_class: str) -> tuple[PageFacts, list[Any], Any]:
        facts = PageFacts(page, request.identity, attempts, status, error_class)
        return facts, [], None

    from_text = False
    if isinstance(body, (bytes, bytearray, memoryview)):
        try:
            body = bytes(body).decode("utf-8")
        except UnicodeDecodeError:
            return failed(PageStatus.DECODE_FAILED, "utf8")
    if isinstance(body, str):
        try:
            doc = json.loads(body, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_names)
        except _DuplicateName:
            return failed(PageStatus.JSON_INVALID, "duplicate_name")
        except (ValueError, RecursionError):
            return failed(PageStatus.JSON_INVALID, "json")
        from_text = True
    else:
        doc = body
    if not isinstance(doc, Mapping):
        return failed(PageStatus.BODY_INVALID, "not_object")
    items = doc.get(contract.items_field)
    if not isinstance(items, list):
        return failed(PageStatus.BODY_INVALID, "items_container")
    if not all(isinstance(item, Mapping) for item in items):
        return failed(PageStatus.BODY_INVALID, "record_not_object")
    if not from_text:
        try:
            json.dumps(items, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            return failed(PageStatus.BODY_INVALID, "not_json")

    raw_keys = [item.get(contract.key_field) if contract.key_field in item else ABSENT for item in items]
    keys = tuple(ids.key(_tag(k)) if _valid_key(contract, k) else None for k in raw_keys)

    snapshot = ABSENT
    if contract.snapshot_field is not None and contract.snapshot_field in doc:
        raw = doc[contract.snapshot_field]
        if raw is None:
            snapshot = NULL
        elif (isinstance(raw, str) and raw.strip()) or (isinstance(raw, int) and not isinstance(raw, bool)):
            snapshot = Obs(OK, ids.snapshot(_tag(raw)))
        else:
            snapshot = INVALID

    common = dict(
        page=page,
        request=request.identity,
        attempts=attempts,
        status=PageStatus.OK,
        keys=keys,
        total=_count_obs(doc, contract.total_field),
        total_exact=_bool_obs(doc, contract.total_exact_field),
        snapshot=snapshot,
        incomplete=_bool_obs(doc, contract.incomplete_field),
    )

    if isinstance(contract, OffsetContract):
        facts = PageFacts(returned_offset=_count_obs(doc, contract.returned_offset_field), **common)
        return facts, list(items), None

    raw_cursor: Any = None
    if contract.cursor_source == "field":
        name = contract.next_cursor_field
        if name not in doc:
            cursor = ABSENT
        elif doc[name] is None:
            cursor = NULL
        elif isinstance(doc[name], str) and doc[name].strip():
            raw_cursor = doc[name]
            cursor = Obs(OK, ids.cursor(("s", raw_cursor)))
        else:
            cursor = INVALID
    elif not items:
        cursor = NULL
    elif keys[-1] is None:
        cursor = INVALID
    else:
        raw_cursor = raw_keys[-1]
        cursor = Obs(OK, ids.cursor(_tag(raw_cursor)))

    facts = PageFacts(has_more=_bool_obs(doc, contract.has_more_field), next_cursor=cursor, **common)
    return facts, list(items), raw_cursor
