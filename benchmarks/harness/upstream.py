"""Fixtures, the synthetic billing upstream and its recorded observations.

A fixture is the canonical data for one billing account: what is true. The
upstream serves it one page per call through an opaque cursor and applies the
case's fault schedule, which may make it fail, cap, overlap, change snapshot
or silently omit records. Every condition reads the same *recorded* exchanges
(``Replay``), never the simulator directly.

The invoice rows and the 2,400-invoice data set come from the existing demo
simulator (``resultfence.demo.make_invoices``).
"""

from __future__ import annotations

import base64
import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from resultfence import FetchError, TransientFetchError
from resultfence.demo import make_invoices

FIXTURE_SCHEMA = "resultfence.bench-fixture.v1"
OBSERVATIONS_SCHEMA = "resultfence.bench-observations.v1"
GENERATORS = {"resultfence.demo.make_invoices": make_invoices}

# What the upstream says when a call fails, and whether an ordinary client
# (and the fence) may retry it. The message is the upstream's own error text.
ERRORS: dict[str, dict[str, Any]] = {
    "unavailable": {"message": "billing backend unavailable (503)", "retryable": True},
    "timeout": {"message": "request timed out", "retryable": True},
    "tool_error": {"message": "billing backend error", "retryable": False},
}
FAULT_TYPES = ("fail", "cap", "overlap", "snapshot_change", "omit")


class FixtureError(ValueError):
    """A fixture or fault schedule cannot be used."""


class ReplayMiss(RuntimeError):
    """A condition asked for an exchange the recording does not hold. This is
    a harness defect, never a benchmark outcome."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True)
class Fixture:
    name: str
    account: str
    snapshot: str
    invoices: tuple[Mapping[str, Any], ...] = field(repr=False)

    def canonical(self) -> dict[str, Any]:
        return {"account": self.account, "snapshot": self.snapshot, "invoices": [dict(r) for r in self.invoices]}


def load_fixture(path: Path) -> Fixture:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FixtureError(f"cannot read fixture {path}: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("fixture_schema") != FIXTURE_SCHEMA:
        raise FixtureError(f"{path}: not a {FIXTURE_SCHEMA} document")
    if ("invoices" in doc) == ("generate" in doc):
        raise FixtureError(f"{path}: give exactly one of 'invoices' or 'generate'")
    if "generate" in doc:
        gen = doc["generate"]
        fn = GENERATORS.get(gen.get("function")) if isinstance(gen, dict) else None
        if fn is None or not isinstance(gen.get("count"), int) or gen["count"] < 0:
            raise FixtureError(f"{path}: unknown generator or count")
        invoices = fn(gen["count"])
    else:
        invoices = doc["invoices"]
    if not isinstance(invoices, list) or not all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and type(r.get("amount_cents")) is int for r in invoices
    ):
        raise FixtureError(f"{path}: every invoice needs a string id and integer amount_cents")
    if len({r["id"] for r in invoices}) != len(invoices):
        raise FixtureError(f"{path}: invoice ids must be unique")
    for name in ("name", "account", "snapshot"):
        if not isinstance(doc.get(name), str) or not doc[name]:
            raise FixtureError(f"{path}: {name} must be a nonempty string")
    return Fixture(doc["name"], doc["account"], doc["snapshot"], tuple(invoices))


def _invoices_after_change(invoices: Sequence[Mapping[str, Any]], fault: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    removed = set(fault.get("remove", ()))
    return [r for r in invoices if r["id"] not in removed] + [dict(r) for r in fault.get("add", ())]


def truth_versions(fixture: Fixture, faults: Sequence[Mapping[str, Any]]) -> list[tuple[str, list[Mapping[str, Any]]]]:
    """The consistent states a correct answer may describe. Source defects
    (cap, overlap, omission, failures) do not change what is true; a snapshot
    change is a real change in the data, so either state is correct."""
    versions = [(fixture.snapshot, list(fixture.invoices))]
    for f in faults:
        if f["type"] == "snapshot_change":
            versions.append((f["snapshot"], _invoices_after_change(fixture.invoices, f)))
    return versions


def validate_faults(faults: Any, fixture: Fixture) -> tuple[dict[str, Any], ...]:
    if not isinstance(faults, list):
        raise FixtureError("faults must be a list")
    out = []
    ids = {r["id"] for r in fixture.invoices}
    for f in faults:
        if not isinstance(f, dict) or f.get("type") not in FAULT_TYPES:
            raise FixtureError(f"unknown fault {f!r}")
        t = f["type"]
        allowed = {
            "fail": {"type", "page", "attempts", "error"},
            "cap": {"type", "max_results"},
            "overlap": {"type", "page", "repeat"},
            "snapshot_change": {"type", "page", "snapshot", "remove", "add"},
            "omit": {"type", "ids"},
        }[t]
        if set(f) - allowed:
            raise FixtureError(f"{t} fault has unknown fields {sorted(set(f) - allowed)}")
        if t in ("fail", "overlap", "snapshot_change") and not (type(f.get("page")) is int and f["page"] >= 1):
            raise FixtureError(f"{t} fault needs a page number")
        if t == "fail":
            if f.get("error") not in ERRORS:
                raise FixtureError(f"fail fault error must be one of {sorted(ERRORS)}")
            att = f.get("attempts")
            if att != "all" and not (isinstance(att, list) and att and all(type(a) is int and a >= 1 for a in att)):
                raise FixtureError("fail fault attempts must be 'all' or a list of attempt numbers")
        if t == "cap" and not (type(f.get("max_results")) is int and 0 <= f["max_results"] < len(fixture.invoices)):
            raise FixtureError("cap fault max_results must be below the fixture size")
        if t == "overlap" and not (type(f.get("repeat")) is int and f["repeat"] >= 1 and f["page"] >= 2):
            raise FixtureError("overlap fault needs page >= 2 and repeat >= 1")
        if t in ("snapshot_change", "omit"):
            listed = f.get("remove", []) if t == "snapshot_change" else f.get("ids")
            if not isinstance(listed, list) or not set(listed) <= ids:
                raise FixtureError(f"{t} fault must name existing invoice ids")
        if t == "snapshot_change" and not (isinstance(f.get("snapshot"), str) and f["snapshot"] != fixture.snapshot):
            raise FixtureError("snapshot_change needs a new snapshot value")
        out.append(copy.deepcopy(f))
    return tuple(out)


def encode_cursor(page: int, position: int) -> str:
    return "cur_" + base64.urlsafe_b64encode(f"p={page};after={position}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[int, int]:
    try:
        raw = cursor.removeprefix("cur_")
        text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
        page_part, pos_part = text.split(";")
        return int(page_part.removeprefix("p=")), int(pos_part.removeprefix("after="))
    except (ValueError, UnicodeDecodeError) as exc:
        raise FixtureError("invalid cursor") from exc


class BillingUpstream:
    """The synthetic billing list endpoint for one case. Stateless: a response
    depends only on the request and the attempt number, so a recording of it
    is complete for every request a condition makes along the same path.

    ``has_more`` is computed from the page number (``page * limit < total``),
    as some list APIs do; with aligned pages this is the same as "rows remain".
    """

    def __init__(self, fixture: Fixture, faults: Sequence[Mapping[str, Any]], page_size: int) -> None:
        self.fixture = fixture
        self.faults = tuple(faults)
        self.page_size = page_size

    def _view(self, page: int) -> tuple[list[Mapping[str, Any]], str, bool]:
        rows: list[Mapping[str, Any]] = list(self.fixture.invoices)
        snapshot = self.fixture.snapshot
        capped = False
        for f in self.faults:
            if f["type"] == "omit":
                hidden = set(f["ids"])
                rows = [r for r in rows if r["id"] not in hidden]
            elif f["type"] == "snapshot_change" and page >= f["page"]:
                rows = _invoices_after_change(rows, f)
                snapshot = f["snapshot"]
            elif f["type"] == "cap":
                capped = len(rows) > f["max_results"]
                rows = rows[: f["max_results"]]
        return rows, snapshot, capped

    def respond(self, arguments: Mapping[str, Any], attempt: int) -> dict[str, Any]:
        cursor = arguments.get("cursor")
        page, position = (1, 0) if cursor is None else decode_cursor(cursor)
        limit = int(arguments.get("limit", self.page_size))
        for f in self.faults:
            if f["type"] == "fail" and f["page"] == page and (f["attempts"] == "all" or attempt in f["attempts"]):
                return {"error": {"kind": f["error"], **ERRORS[f["error"]]}}
        rows_all, snapshot, capped = self._view(page)
        rows = [dict(r) for r in rows_all[position : position + limit]]
        has_more = page * limit < len(rows_all)
        next_position = position + len(rows)
        for f in self.faults:
            if f["type"] == "overlap" and f["page"] == page + 1:
                next_position -= f["repeat"]
        body = {
            "object": "list",
            "data": rows,
            "has_more": has_more,
            "next_cursor": encode_cursor(page + 1, next_position) if has_more else None,
            "total_count": len(rows_all),
            "snapshot": snapshot,
            "incomplete": capped and not has_more,
        }
        return {"body": body}


@dataclass
class Recorder:
    """Calls the simulator and keeps every exchange, in call order."""

    upstream: BillingUpstream
    exchanges: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, arguments: Mapping[str, Any], attempt: int) -> dict[str, Any]:
        response = self.upstream.respond(arguments, attempt)
        self.exchanges.append(
            {"cursor": arguments.get("cursor"), "attempt": attempt, "arguments": dict(arguments), **copy.deepcopy(response)}
        )
        return response


def observations_document(plan: str, case_id: str, fixture_sha256: str, faults: Sequence[Mapping[str, Any]],
                          page_size: int, scope: Mapping[str, Any], exchanges: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "observations_schema": OBSERVATIONS_SCHEMA,
        "plan": plan,
        "case": case_id,
        "fixture_sha256": fixture_sha256,
        "faults": [dict(f) for f in faults],
        "page_size": page_size,
        "scope": dict(scope),
        "exchanges": exchanges,
    }


class Replay:
    """Serves recorded exchanges by (cursor, attempt) and checks that the
    request arguments are the recorded ones. One instance per condition, so
    attempt counting starts fresh. ``misses`` must be empty after a run."""

    def __init__(self, observations: Mapping[str, Any]) -> None:
        self._table: dict[tuple[str | None, int], dict[str, Any]] = {}
        for ex in observations["exchanges"]:
            self._table[(ex["cursor"], ex["attempt"])] = ex
        self._fence_attempts: dict[str | None, int] = {}
        self.misses: list[dict[str, Any]] = []
        self.calls = 0
        self.upstream_bytes = 0

    def __call__(self, arguments: Mapping[str, Any], attempt: int) -> dict[str, Any]:
        """The ordinary client's interface."""
        ex = self._lookup(arguments, attempt)
        if ex is None:
            raise ReplayMiss(f"no recorded exchange for cursor {arguments.get('cursor')!r} attempt {attempt}")
        out = {k: copy.deepcopy(ex[k]) for k in ("body", "error") if k in ex}
        if "body" in out:
            self.upstream_bytes += len(body_bytes(out["body"]))
        return out

    def _lookup(self, arguments: Mapping[str, Any], attempt: int) -> dict[str, Any] | None:
        self.calls += 1
        ex = self._table.get((arguments.get("cursor"), attempt))
        if ex is None or ex["arguments"] != dict(arguments):
            self.misses.append({"cursor": arguments.get("cursor"), "attempt": attempt})
            return None
        return ex

    def fence_fetch(self, request: Any) -> bytes:
        """ResultFence's fetch callable: page bytes, or the exception an MCP or
        HTTP client would raise for the recorded failure."""
        cursor = request.params.get("cursor")
        attempt = self._fence_attempts.get(cursor, 0) + 1
        self._fence_attempts[cursor] = attempt
        ex = self._lookup(dict(request.params), attempt)
        if ex is None:
            raise LookupError("not recorded")  # the runner turns any miss into a harness failure
        if "error" in ex:
            kind = ex["error"]["kind"]
            if kind == "timeout":
                raise TimeoutError(ex["error"]["message"])
            if ex["error"]["retryable"]:
                raise TransientFetchError(ex["error"]["message"], category="http_503")
            raise FetchError(ex["error"]["message"], category="tool_error")
        data = body_bytes(ex["body"])
        self.upstream_bytes += len(data)
        return data


def body_bytes(body: Mapping[str, Any]) -> bytes:
    """The bytes the upstream sends for a page."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
