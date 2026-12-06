"""Pure verification of normalized page facts against a source contract.

No clock, network, agent or sink is used here. ``Tracker.step`` is the one
per-page rule: the collector calls it to decide whether another page is worth
requesting, and ``verify`` replays it over the full fact sequence to produce
the verdict, so the two can never disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from collections.abc import Mapping

from .config import Limits
from .contracts import Contract, CursorContract, LinkContract, OffsetContract
from .model import (
    ABSENT_STATE,
    OK,
    INVALID_STATE,
    NULL_STATE,
    CheckState,
    CollectionState,
    ConsistencyState,
    Finding,
    PageFacts,
    PageStatus,
    Reason,
    RunFacts,
)

VERIFIER_VERSION = "0.1.0"

_MISSING = (ABSENT_STATE, NULL_STATE)

_STATUS_REASON = {
    PageStatus.FETCH_FAILED: Reason.PAGE_FETCH_FAILED,
    PageStatus.DECODE_FAILED: Reason.PAGE_DECODE_FAILED,
    PageStatus.JSON_INVALID: Reason.PAGE_JSON_INVALID,
    PageStatus.BODY_INVALID: Reason.PAGE_BODY_INVALID,
}

# Known incompleteness: something the run needed was not obtained.
PARTIAL_CODES = frozenset(
    {
        Reason.SOURCE_INCOMPLETE,
        Reason.PAGE_FETCH_FAILED,
        Reason.PAGE_DECODE_FAILED,
        Reason.PAGE_JSON_INVALID,
        Reason.PAGE_BODY_INVALID,
        Reason.LIMIT_EXCEEDED,
        Reason.OFFSET_GAP,
    }
)
CONSISTENCY_CODES = frozenset({Reason.SNAPSHOT_CHANGED})

_CHECK_CODES: dict[str, frozenset[Reason]] = {
    "fetch": frozenset({Reason.PAGE_FETCH_FAILED}),
    "body": frozenset({Reason.PAGE_DECODE_FAILED, Reason.PAGE_JSON_INVALID, Reason.PAGE_BODY_INVALID}),
    "metadata": frozenset({Reason.METADATA_MISSING, Reason.METADATA_INVALID, Reason.METADATA_CONFLICT}),
    "keys": frozenset({Reason.KEY_INVALID, Reason.DUPLICATE_KEYS}),
    "continuation": frozenset(
        {
            Reason.CURSOR_REPEATED,
            Reason.CONTINUATION_OUT_OF_SCOPE,
            Reason.OFFSET_GAP,
            Reason.OFFSET_NOT_ADVANCING,
            Reason.EMPTY_PAGE_WITH_MORE,
        }
    ),
    "limits": frozenset({Reason.LIMIT_EXCEEDED}),
}


class Signal(Enum):
    CONTINUE = "continue"
    TERMINAL = "terminal"
    HALT = "halt"


@dataclass(frozen=True)
class Verification:
    collection: CollectionState
    consistency: ConsistencyState
    findings: tuple[Finding, ...]  # every blocking finding, in observation order
    checks: Mapping[str, CheckState]
    expected: int | None  # first reported total, if any
    observed: int  # records on successfully read pages
    distinct: int  # distinct valid keys among them
    pages_attempted: int
    pages_ok: int
    terminal: bool
    not_observed: tuple[str, ...]


class Tracker:
    """Folds page facts in order. Deterministic and side-effect free apart
    from its own accumulated state."""

    def __init__(self, contract: Contract) -> None:
        self.contract = contract
        self.expected_request = dict(contract.first_request().identity)
        self.requested_cursors: set[object] = set()
        self.seen_keys: set[str] = set()
        self.observed = 0
        self.pages = 0
        self.ok_pages = 0
        self.first_total: int | None = None
        self.total_reliable = True
        self.total_exact = True
        self.snapshot_first: object = None
        self.snapshot_ok = 0
        self.snapshot_absent = 0
        self.snapshot_invalid = 0
        self.snapshot_changed = False
        self.terminal_page: int | None = None
        self.last_signal: Signal | None = None
        self.advertised_last_page: int | None = None
        self.cap_flagged = False

    def step(self, f: PageFacts) -> tuple[Signal, list[Finding]]:
        c = self.contract
        found: list[Finding] = []
        self.pages += 1
        if self.terminal_page is not None:
            found.append(Finding(Reason.METADATA_CONFLICT, f.page, "pagination", "page observed after a terminal page"))
        if dict(f.request) != self.expected_request:
            found.append(Finding(Reason.METADATA_CONFLICT, f.page, "request", "request does not continue from the previous page"))
        if isinstance(c, (CursorContract, LinkContract)):
            self.requested_cursors.add(f.request.get("cursor"))
        if f.status is not PageStatus.OK:
            detail = f"{f.attempts} attempt(s); {f.error_class or 'unspecified'}"
            found.append(Finding(_STATUS_REASON[f.status], f.page, None, detail))
            return self._finish(f, Signal.HALT, found)

        self.ok_pages += 1
        if isinstance(c, OffsetContract) and not self._position(f, found):
            return self._finish(f, Signal.HALT, found)  # records of a misplaced page are not counted
        self.observed += f.item_count
        self._keys(f, found)
        self._incomplete(f, found)
        if c.total_field is not None:
            self._total(f, found)
        self._cap(f, found)
        if c.snapshot_field is not None:
            self._snapshot(f, found)
        if isinstance(c, CursorContract):
            signal = self._cursor(f, found)
        elif isinstance(c, LinkContract):
            signal = self._link(f, found)
        else:
            signal = self._offset(f, found)
        # Collection faults stop the run. A snapshot change does not: it blocks
        # anyway, and collection is still reported on its own terms.
        if signal is Signal.CONTINUE and any(x.code not in CONSISTENCY_CODES for x in found):
            signal = Signal.HALT
        return self._finish(f, signal, found)

    def _finish(self, f: PageFacts, signal: Signal, found: list[Finding]) -> tuple[Signal, list[Finding]]:
        self.last_signal = signal
        if signal is Signal.TERMINAL and self.terminal_page is None:
            self.terminal_page = f.page
        return signal, found

    def _keys(self, f: PageFacts, found: list[Finding]) -> None:
        field = self.contract.key_field
        invalid = sum(1 for k in f.keys if k is None)
        if invalid:
            found.append(Finding(Reason.KEY_INVALID, f.page, field, f"{invalid} record(s) without a valid key"))
        repeats = 0
        for key in f.keys:
            if key is None:
                continue
            if key in self.seen_keys:
                repeats += 1
            else:
                self.seen_keys.add(key)
        if repeats:
            found.append(Finding(Reason.DUPLICATE_KEYS, f.page, field, f"{repeats} repeated key(s)"))

    def _incomplete(self, f: PageFacts, found: list[Finding]) -> None:
        name = self.contract.incomplete_field
        if name is None:
            return
        if f.incomplete.state == INVALID_STATE:
            found.append(Finding(Reason.METADATA_INVALID, f.page, name, "completeness flag is not a boolean"))
        elif f.incomplete.ok and f.incomplete.value is True:
            found.append(Finding(Reason.SOURCE_INCOMPLETE, f.page, name, "source flagged its results as incomplete"))

    def _total(self, f: PageFacts, found: list[Finding]) -> None:
        c = self.contract
        name = c.total_field
        ob = f.total
        if ob.state in _MISSING:
            self.total_reliable = False
            found.append(Finding(Reason.METADATA_MISSING, f.page, name, "total missing"))
        elif ob.state == INVALID_STATE:
            self.total_reliable = False
            found.append(Finding(Reason.METADATA_INVALID, f.page, name, "total is not a nonnegative integer"))
        elif self.first_total is None:
            self.first_total = ob.value
        elif ob.value != self.first_total:
            self.total_reliable = False
            found.append(Finding(Reason.TOTAL_CHANGED, f.page, name, f"total changed from {self.first_total} to {ob.value}"))

        if getattr(c, "total_is_exact", True) is False:
            self.total_exact = False  # declared an estimate by the contract
        if c.total_exact_field is None:
            return
        ex = f.total_exact
        if ex.state == INVALID_STATE:
            self.total_exact = False
            found.append(Finding(Reason.METADATA_INVALID, f.page, c.total_exact_field, "exactness flag is not a boolean"))
        elif not (ex.ok and ex.value is True):
            self.total_exact = False
            if isinstance(c, OffsetContract):  # offset termination depends on an exact total
                found.append(Finding(Reason.TOTAL_NOT_EXACT, f.page, c.total_exact_field, "source did not mark the total as exact"))

    def _snapshot(self, f: PageFacts, found: list[Finding]) -> None:
        ob = f.snapshot
        if ob.ok:
            self.snapshot_ok += 1
            if self.snapshot_first is None:
                self.snapshot_first = ob.value
            elif ob.value != self.snapshot_first and not self.snapshot_changed:
                self.snapshot_changed = True
                found.append(Finding(Reason.SNAPSHOT_CHANGED, f.page, self.contract.snapshot_field, "snapshot differs from the first page"))
        elif ob.state == INVALID_STATE:
            self.snapshot_invalid += 1
        else:
            self.snapshot_absent += 1

    def _cap(self, f: PageFacts, found: list[Finding]) -> None:
        cap = getattr(self.contract, "result_cap", None)
        if cap is not None and f.total.ok and f.total.value > cap and not self.cap_flagged:
            self.cap_flagged = True
            detail = f"source reports {f.total.value:,} results; at most {cap:,} are reachable"
            found.append(Finding(Reason.SOURCE_INCOMPLETE, f.page, self.contract.total_field, detail))

    def _link(self, f: PageFacts, found: list[Finding]) -> Signal:
        c = self.contract
        assert isinstance(c, LinkContract)
        if f.has_more.state != OK:
            found.append(Finding(Reason.METADATA_INVALID, f.page, "link", "Link header could not be parsed"))
            return Signal.HALT
        page = f.request.get("page")
        if c.page_param is not None:
            lp = f.last_page
            if lp.state == INVALID_STATE:
                found.append(Finding(Reason.METADATA_INVALID, f.page, "link", "last link has no valid page number"))
                return Signal.HALT
            if lp.ok:
                if self.advertised_last_page is None:
                    self.advertised_last_page = lp.value
                elif lp.value != self.advertised_last_page:
                    detail = f"advertised last page changed from {self.advertised_last_page} to {lp.value}"
                    found.append(Finding(Reason.METADATA_CONFLICT, f.page, "link", detail))
                    return Signal.HALT
        last = self.advertised_last_page

        if f.has_more.value is False:
            if c.page_param is not None and last is not None and page != last:
                detail = f"pagination ended on page {page}; page {last} was advertised as last"
                found.append(Finding(Reason.METADATA_CONFLICT, f.page, "link", detail))
            return Signal.TERMINAL
        if f.item_count == 0:
            found.append(Finding(Reason.EMPTY_PAGE_WITH_MORE, f.page, c.items_field or "body", "empty page claims more results"))
            return Signal.HALT
        scope = f.next_in_scope
        if scope.state != OK:
            detail = "request URL not reported, so the next link's scope cannot be checked"
            found.append(Finding(Reason.METADATA_MISSING, f.page, "link", detail))
            return Signal.HALT
        if scope.value is False:
            detail = "next link changes the origin or a query parameter other than continuation"
            found.append(Finding(Reason.CONTINUATION_OUT_OF_SCOPE, f.page, "link", detail))
            return Signal.HALT
        nc = f.next_cursor
        if nc.state != OK:
            found.append(Finding(Reason.METADATA_INVALID, f.page, "link", "next link carries no usable continuation"))
            return Signal.HALT
        if nc.value in self.requested_cursors:
            found.append(Finding(Reason.CURSOR_REPEATED, f.page, "link", "next link repeats a continuation already requested"))
            return Signal.HALT
        next_page = None
        if c.page_param is not None:
            np = f.next_page
            if not np.ok:
                found.append(Finding(Reason.METADATA_INVALID, f.page, "link", "next link has no valid page number"))
                return Signal.HALT
            if isinstance(page, int) and np.value <= page:
                found.append(Finding(Reason.CURSOR_REPEATED, f.page, "link", f"next page {np.value} does not advance past {page}"))
                return Signal.HALT
            if isinstance(page, int) and np.value > page + 1:
                found.append(Finding(Reason.OFFSET_GAP, f.page, "link", f"next link skips from page {page} to {np.value}"))
                return Signal.HALT
            if last is not None and isinstance(page, int) and page >= last:
                detail = f"page {page} claims more results beyond the advertised last page {last}"
                found.append(Finding(Reason.METADATA_CONFLICT, f.page, "link", detail))
                return Signal.HALT
            next_page = np.value
        self.expected_request = {"cursor": nc.value, "page": next_page}
        return Signal.CONTINUE

    def _cursor(self, f: PageFacts, found: list[Finding]) -> Signal:
        c = self.contract
        assert isinstance(c, CursorContract)
        hm = f.has_more
        if hm.state in _MISSING:
            found.append(Finding(Reason.METADATA_MISSING, f.page, c.has_more_field, "continuation flag missing"))
            return Signal.HALT
        if hm.state == INVALID_STATE:
            found.append(Finding(Reason.METADATA_INVALID, f.page, c.has_more_field, "continuation flag is not a boolean"))
            return Signal.HALT
        nc = f.next_cursor
        if hm.value is False:
            if c.cursor_source == "field" and nc.state not in _MISSING:
                found.append(Finding(Reason.METADATA_CONFLICT, f.page, c.next_cursor_field, "terminal page advertises a continuation"))
            return Signal.TERMINAL
        if f.item_count == 0:
            found.append(Finding(Reason.EMPTY_PAGE_WITH_MORE, f.page, c.items_field, "empty page claims more results"))
            return Signal.HALT
        cursor_field = c.next_cursor_field if c.cursor_source == "field" else c.key_field
        if nc.state in _MISSING:
            found.append(Finding(Reason.METADATA_MISSING, f.page, cursor_field, "more results claimed without a cursor"))
            return Signal.HALT
        if nc.state == INVALID_STATE:
            if c.cursor_source == "field":
                found.append(Finding(Reason.METADATA_INVALID, f.page, cursor_field, "cursor is not a nonempty string"))
            return Signal.HALT  # last_key: KEY_INVALID already recorded
        if nc.value in self.requested_cursors:
            found.append(Finding(Reason.CURSOR_REPEATED, f.page, cursor_field, "cursor was already requested"))
            return Signal.HALT
        self.expected_request = {"cursor": nc.value}
        return Signal.CONTINUE

    def _position(self, f: PageFacts, found: list[Finding]) -> bool:
        """Offset pages: is this page where it was requested? Checked first so
        a misplaced page is reported as such, not as duplicates."""
        c = self.contract
        assert isinstance(c, OffsetContract)
        requested = f.request.get("offset")
        if isinstance(requested, bool) or not isinstance(requested, int):
            return False  # request continuity finding already recorded
        if c.returned_offset_field is None:
            return True
        ro = f.returned_offset
        name = c.returned_offset_field
        if ro.state in _MISSING:
            found.append(Finding(Reason.METADATA_MISSING, f.page, name, "returned offset missing"))
        elif ro.state == INVALID_STATE:
            found.append(Finding(Reason.METADATA_INVALID, f.page, name, "returned offset is not a nonnegative integer"))
        elif ro.value > requested:
            found.append(Finding(Reason.OFFSET_GAP, f.page, name, f"page starts {ro.value - requested} position(s) after the request"))
        elif ro.value < requested:
            found.append(Finding(Reason.OFFSET_NOT_ADVANCING, f.page, name, f"page starts {requested - ro.value} position(s) before the request"))
        else:
            return True
        return False

    def _offset(self, f: PageFacts, found: list[Finding]) -> Signal:
        c = self.contract
        assert isinstance(c, OffsetContract)
        requested = f.request["offset"]  # validated by _position
        if not f.total.ok or self.first_total is None or f.total.value != self.first_total:
            return Signal.HALT  # finding already recorded by _total
        if f.item_count == 0 and requested - c.origin < self.first_total:
            found.append(Finding(Reason.EMPTY_PAGE_WITH_MORE, f.page, c.items_field, "empty page before the total was reached"))
            return Signal.HALT
        coverage = requested - c.origin + f.item_count
        if coverage >= self.first_total:
            return Signal.TERMINAL
        self.expected_request = {"offset": requested + f.item_count, "limit": c.page_size}
        return Signal.CONTINUE


def verify(contract: Contract, run: RunFacts, limits: Limits | None = None) -> Verification:
    """Recompute the full verdict from normalized facts."""
    t = Tracker(contract)
    findings: list[Finding] = []
    for page in run.pages:
        findings.extend(t.step(page)[1])

    stop = run.stop
    if stop.kind == "limit":
        findings.append(Finding(Reason.LIMIT_EXCEEDED, stop.page, stop.limit, _limit_detail(stop.limit, limits)))
    elif limits is not None:
        if len(run.pages) > limits.max_pages:
            findings.append(Finding(Reason.LIMIT_EXCEEDED, None, "max_pages", _limit_detail("max_pages", limits)))
        if t.observed > limits.max_records:
            findings.append(Finding(Reason.LIMIT_EXCEEDED, None, "max_records", _limit_detail("max_records", limits)))

    def collection_faults() -> bool:
        return any(f.code not in CONSISTENCY_CODES for f in findings)

    terminal = t.last_signal is Signal.TERMINAL
    if not terminal and not collection_faults():
        last = run.pages[-1].page if run.pages else None
        findings.append(Finding(Reason.METADATA_MISSING, last, "terminal", "no terminal page was observed"))

    total_usable = (
        contract.total_field is not None and t.first_total is not None and t.total_reliable and t.total_exact
    )
    distinct = len(t.seen_keys)
    # Count agreement is evaluated only on an otherwise clean run, so a
    # reason list names root causes rather than their arithmetic side effects.
    cap = getattr(contract, "result_cap", None)
    if cap is not None and terminal and t.observed >= cap and not t.cap_flagged:
        detail = f"collection reached the documented cap of {cap} results"
        findings.append(Finding(Reason.SOURCE_INCOMPLETE, None, "result_cap", detail))
    count_evaluated = terminal and total_usable and not collection_faults()
    if count_evaluated and (t.observed != t.first_total or distinct != t.first_total):
        findings.append(
            Finding(
                Reason.COUNT_MISMATCH,
                None,
                contract.total_field,
                f"observed {t.observed} ({distinct} distinct); source total {t.first_total}",
            )
        )

    codes = {f.code for f in findings}
    if codes & PARTIAL_CODES:
        collection = CollectionState.PARTIAL
    elif codes - CONSISTENCY_CODES:
        collection = CollectionState.UNVERIFIABLE
    elif total_usable:
        collection = CollectionState.COUNT_MATCHED
    else:
        collection = CollectionState.EXHAUSTED

    if contract.snapshot_field is None:
        consistency = ConsistencyState.NOT_PROVIDED
    elif t.snapshot_changed:
        consistency = ConsistencyState.CHANGED
    elif t.snapshot_ok and not (t.snapshot_absent or t.snapshot_invalid):
        consistency = ConsistencyState.SNAPSHOT_VERIFIED
    elif not t.snapshot_ok and t.snapshot_absent and not t.snapshot_invalid:
        consistency = ConsistencyState.NOT_PROVIDED
    else:
        consistency = ConsistencyState.UNKNOWN

    checks = _checks(contract, t, codes, count_evaluated, consistency, bool(run.pages))
    return Verification(
        collection=collection,
        consistency=consistency,
        findings=tuple(findings),
        checks=MappingProxyType(checks),
        expected=t.first_total,
        observed=t.observed,
        distinct=distinct,
        pages_attempted=len(run.pages),
        pages_ok=t.ok_pages,
        terminal=terminal,
        not_observed=tuple(_not_observed(contract, t, consistency, terminal, run)),
    )


def _checks(
    contract: Contract,
    t: Tracker,
    codes: set[Reason],
    count_evaluated: bool,
    consistency: ConsistencyState,
    attempted: bool,
) -> dict[str, CheckState]:
    terminal = t.last_signal is Signal.TERMINAL
    def basic(name: str, observed: bool) -> CheckState:
        if codes & _CHECK_CODES[name]:
            return CheckState.FAIL
        return CheckState.PASS if observed else CheckState.UNKNOWN

    observed = t.ok_pages > 0
    checks = {
        "fetch": basic("fetch", attempted),
        "body": basic("body", observed),
        "metadata": basic("metadata", observed),
        "keys": basic("keys", observed),
        "continuation": basic("continuation", observed),
        "termination": CheckState.PASS if terminal else CheckState.UNKNOWN,
        "limits": basic("limits", True),
    }
    if contract.incomplete_field is None:
        checks["source_complete"] = CheckState.NOT_APPLICABLE
    elif Reason.SOURCE_INCOMPLETE in codes:
        checks["source_complete"] = CheckState.FAIL
    else:
        checks["source_complete"] = CheckState.PASS if observed else CheckState.UNKNOWN

    if contract.total_field is None:
        checks["total"] = checks["count"] = CheckState.NOT_APPLICABLE
    else:
        if {Reason.TOTAL_CHANGED, Reason.TOTAL_NOT_EXACT} & codes or not t.total_reliable:
            checks["total"] = CheckState.FAIL
        elif not observed or not t.total_exact:
            checks["total"] = CheckState.UNKNOWN
        else:
            checks["total"] = CheckState.PASS
        if Reason.COUNT_MISMATCH in codes:
            checks["count"] = CheckState.FAIL
        elif count_evaluated:
            checks["count"] = CheckState.PASS
        else:
            checks["count"] = CheckState.UNKNOWN

    checks["snapshot"] = {
        ConsistencyState.SNAPSHOT_VERIFIED: CheckState.PASS,
        ConsistencyState.CHANGED: CheckState.FAIL,
    }.get(consistency, CheckState.NOT_APPLICABLE if contract.snapshot_field is None else CheckState.UNKNOWN)
    return checks


def _not_observed(
    contract: Contract, t: Tracker, consistency: ConsistencyState, terminal: bool, run: RunFacts
) -> list[str]:
    notes = []
    if contract.total_field is None:
        notes.append("exact total: the contract defines none, so completeness rests on the terminal signal")
    elif not t.total_exact:
        notes.append("exact total: the total is not exact (an estimate by contract or unmarked by the source); no count agreement is claimed")
    if contract.snapshot_field is None:
        notes.append("snapshot: the contract defines none; no point-in-time view is claimed")
    elif consistency is ConsistencyState.NOT_PROVIDED:
        notes.append("snapshot: the source provided none; no point-in-time view is claimed")
    elif consistency is ConsistencyState.UNKNOWN:
        notes.append("snapshot: not observed on every page; no point-in-time view is claimed")
    if not terminal:
        last = run.pages[-1].page if run.pages else 0
        notes.append(f"pages after page {last}: not observed" if last else "no page was observed")
    notes.append("source truth: not independently reconciled; a self-consistent source can omit records")
    return notes


def _limit_detail(name: str | None, limits: Limits | None) -> str:
    if limits is None or name is None:
        return "configured limit reached"
    return f"{name}={getattr(limits, name)}"
