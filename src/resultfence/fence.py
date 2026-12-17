"""The gate: protected adapter -> bounded collector -> pure verifier ->
serializer + size policy -> evidence sink -> ALLOW payload or BLOCK envelope.

``ResultFence.fetch`` has exactly two outcomes. ``Allowed`` carries the exact
bytes that were checked. ``Blocked`` carries no records, cursors, URLs,
tracebacks or remote response text. Source problems never raise; only
configuration errors do, before any page is fetched.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Union
from collections.abc import Callable, Mapping

from .collector import QueryScope, Source, collect
from .config import ConfigurationError, Limits, Policy
from .contracts import CursorContract, LinkContract, OffsetContract
from .delivery import (
    HandoffManifest,
    budget_state,
    handoff_matches,
    manifest_for,
    serialize_count,
    serialize_payload,
)
from .evidence import EvidenceSink, build_record
from .explain import explanation, recovery_hints
from .model import CollectionState, ConsistencyState, Decision, DeliveryMode, DeliveryState, Finding, Reason
from .policy import decide, pre_delivery_reasons, unique_codes
from .replay import export_bundle
from .verifier import Verification, verify

ENVELOPE_FORMAT = "resultfence.block.v1"


class HandoffRequired(RuntimeError):
    """Records were requested from a provisional ALLOW. With
    ``require_handoff`` the instrumented recipient owns the final decision."""


class RecordsNotDelivered(RuntimeError):
    """Records were requested from a count-only ALLOW, which carries the
    verified count and no records."""


@dataclass(frozen=True)
class Allowed:
    payload: bytes = field(repr=False)
    collection: CollectionState
    consistency: ConsistencyState
    delivery: DeliveryState
    count: int
    evidence_id: str
    provisional: bool = False
    manifest: HandoffManifest | None = field(default=None, repr=False)
    replay_bundle: Mapping[str, Any] | None = field(default=None, repr=False, compare=False)
    delivery_mode: DeliveryMode = DeliveryMode.RECORDS

    @property
    def decision(self) -> Decision:
        return Decision.ALLOW

    def records(self) -> list[Any]:
        """Records parsed from exactly the bytes that were checked."""
        if self.delivery_mode is DeliveryMode.COUNT:
            raise RecordsNotDelivered("count-only delivery carries the verified count and no records")
        if self.provisional:
            raise HandoffRequired("pass payload and manifest to accept_handoff() at the recipient")
        return json.loads(self.payload)["records"]


@dataclass(frozen=True)
class Blocked:
    collection: CollectionState
    consistency: ConsistencyState
    delivery: DeliveryState
    reasons: tuple[str, ...]
    explanation: str
    recovery_hints: tuple[str, ...]
    counts: Mapping[str, int | None] | None = None
    evidence_id: str | None = None
    replay_bundle: Mapping[str, Any] | None = field(default=None, repr=False, compare=False)

    @property
    def decision(self) -> Decision:
        return Decision.BLOCK

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "format": ENVELOPE_FORMAT,
            "decision": "BLOCK",
            "collection": self.collection.value,
            "consistency": self.consistency.value,
            "delivery": self.delivery.value,
            "reasons": list(self.reasons),
            "explanation": self.explanation,
            "recovery_hints": list(self.recovery_hints),
        }
        if self.counts is not None:
            out["counts"] = dict(self.counts)
        if self.evidence_id is not None:
            out["evidence_id"] = self.evidence_id
        return out

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))


Outcome = Union[Allowed, Blocked]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


class ResultFence:
    """Wraps one read-only source and contract. The guarantee holds only if
    this wrapper is the sole path from the source to the application's
    decision logic."""

    def __init__(
        self,
        source: Source,
        contract: CursorContract | OffsetContract | LinkContract,
        *,
        sink: EvidenceSink,
        policy: Policy | None = None,
        limits: Limits | None = None,
        integrity_mode: bool = False,
        capture_replay: bool = False,
        delivery_mode: DeliveryMode | str = DeliveryMode.RECORDS,
        scope_key: bytes | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], str] = _utc_now,
        new_id: Callable[[str], str] = _new_id,
    ) -> None:
        if not isinstance(source, Source) or source.read_only is not True:
            raise ConfigurationError("only a Source declared read_only=True can be protected")
        if not callable(source.fetch):
            raise ConfigurationError("source.fetch must be callable")
        if not isinstance(contract, (CursorContract, OffsetContract, LinkContract)):
            raise ConfigurationError("unsupported contract type")
        if sink is None or not callable(getattr(sink, "write", None)):
            raise ConfigurationError("an evidence sink is required")
        try:
            # Fixed for the life of the fence: fetch() takes no mode argument.
            self.delivery_mode = DeliveryMode(delivery_mode)
        except (TypeError, ValueError):
            raise ConfigurationError(f"delivery_mode must be one of {[m.value for m in DeliveryMode]}") from None
        self.source = source
        self.contract = contract
        self.sink = sink
        self.policy = policy or Policy()
        self.limits = limits or Limits()
        self.integrity_mode = integrity_mode
        self.capture_replay = capture_replay
        # A random per-instance key keeps scope ids unlinkable across processes;
        # pass a managed key to correlate runs deliberately.
        self._scope_key = scope_key if scope_key is not None else os.urandom(32)
        self._clock, self._sleep, self._now, self._new_id = clock, sleep, now, new_id

    def scope_id(self, scope: QueryScope) -> str:
        message = b"\x00".join(
            [self.source.name.encode(), self.contract.name.encode(), self.contract.version.encode(), scope.canonical()]
        )
        return "scope_" + hmac.new(self._scope_key, message, hashlib.sha256).hexdigest()[:24]

    def fetch(self, scope: QueryScope | Mapping[str, Any] | None = None) -> Allowed | Blocked:
        scope = scope if isinstance(scope, QueryScope) else QueryScope(scope)
        call_id = self._new_id("call")
        evidence_id = self._new_id("ev")
        run = collect(self.source, self.contract, scope, self.limits, clock=self._clock, sleep=self._sleep)
        v = verify(self.contract, run.facts, self.limits)

        payload: bytes | None = None
        delivery = DeliveryState.NOT_CHECKED
        if not pre_delivery_reasons(v, self.policy):
            if self.delivery_mode is DeliveryMode.COUNT:
                # The same verification gates both modes; only what is handed over differs.
                payload = serialize_count(
                    v.observed, collection=v.collection, consistency=v.consistency, evidence_id=evidence_id
                )
            else:
                payload = serialize_payload(
                    run.records, collection=v.collection, consistency=v.consistency, evidence_id=evidence_id
                )
            delivery = budget_state(len(payload), self.limits.max_output_bytes)
        run.records = []  # release rows: only checked bytes leave this method
        byte_count = len(payload) if payload is not None else None
        outcome = decide(v, delivery, self.policy)

        digest = hashlib.sha256(payload).hexdigest() if self.integrity_mode and payload is not None else None
        record = build_record(
            evidence_id=evidence_id,
            call_id=call_id,
            created_at=self._now(),
            source_name=self.source.name,
            scope_id=self.scope_id(scope),
            contract=self.contract,
            policy=self.policy,
            limits=self.limits,
            run=run.facts,
            attempts=run.attempts,
            elapsed_seconds=run.elapsed_seconds,
            verification=v,
            outcome=outcome,
            delivery=delivery,
            delivery_mode=self.delivery_mode,
            byte_count=byte_count,
            payload_sha256=digest,
        )
        try:
            self.sink.write(record)
            recorded = True
        except Exception:  # any sink failure withholds data; fail closed
            recorded = False

        bundle = None
        if self.capture_replay:
            bundle = export_bundle(
                contract=self.contract,
                policy=self.policy,
                limits=self.limits,
                run=run.facts,
                byte_count=byte_count,
                verification=v,
                delivery=delivery,
                outcome=outcome,
                evidence_write="ok" if recorded else "failed",
                delivery_mode=self.delivery_mode,
                evidence_id=evidence_id,
                payload=payload,
            )

        if not recorded:
            reasons = tuple(f for f in outcome.reasons) + (Finding(Reason.EVIDENCE_WRITE_FAILED),)
            if outcome.decision is Decision.ALLOW:
                reasons = (Finding(Reason.EVIDENCE_WRITE_FAILED),)
            return self._blocked(v, delivery, reasons, byte_count, evidence_id=None, bundle=bundle)
        if outcome.decision is Decision.ALLOW and payload is not None:
            manifest = None
            if self.policy.require_handoff:
                manifest = manifest_for(
                    payload,
                    evidence_id=evidence_id,
                    collection=v.collection,
                    consistency=v.consistency,
                    count=v.observed,
                    delivery_mode=self.delivery_mode,
                )
            return Allowed(
                payload=payload,
                collection=v.collection,
                consistency=v.consistency,
                delivery=delivery,
                count=v.observed,
                evidence_id=evidence_id,
                provisional=outcome.provisional,
                manifest=manifest,
                replay_bundle=bundle,
                delivery_mode=self.delivery_mode,
            )
        return self._blocked(v, delivery, outcome.reasons, byte_count, evidence_id=evidence_id, bundle=bundle)

    def _blocked(
        self,
        v: Verification,
        delivery: DeliveryState,
        reasons: tuple[Finding, ...],
        byte_count: int | None,
        *,
        evidence_id: str | None,
        bundle: Mapping[str, Any] | None,
    ) -> Blocked:
        counts = None
        if self.policy.expose_counts:
            counts = {"expected": v.expected, "observed": v.observed, "distinct": v.distinct}
        return Blocked(
            collection=v.collection,
            consistency=v.consistency,
            delivery=delivery,
            reasons=unique_codes(reasons),
            explanation=explanation(reasons, v, self.contract, self.limits, byte_count),
            recovery_hints=recovery_hints(reasons, self.limits, evidence_id),
            counts=counts,
            evidence_id=evidence_id,
            replay_bundle=bundle,
        )


def accept_handoff(
    payload: bytes,
    manifest: HandoffManifest,
    *,
    sink: EvidenceSink,
    now: Callable[[], str] = _utc_now,
) -> Allowed | Blocked:
    """The instrumented recipient's check under ``require_handoff``: compare
    the received bytes with the manifest before exposing any record."""
    matched = handoff_matches(payload, manifest)
    delivery = DeliveryState.HANDOFF_VERIFIED if matched else DeliveryState.HANDOFF_MISMATCH
    record = {
        "record_schema": "resultfence.handoff.v1",
        "evidence_id": manifest.evidence_id,
        "created_at": now(),
        "delivery": delivery.value,
        "decision": (Decision.ALLOW if matched else Decision.BLOCK).value,
        "bytes": {"expected": manifest.byte_length, "received": len(payload) if isinstance(payload, bytes) else None},
    }
    try:
        sink.write(record)
        recorded = True
    except Exception:
        recorded = False
    reasons: tuple[Finding, ...] = ()
    if not matched:
        reasons += (Finding(Reason.HANDOFF_MISMATCH),)
    if not recorded:
        reasons += (Finding(Reason.EVIDENCE_WRITE_FAILED),)
    if not reasons:
        return Allowed(
            payload=payload,
            collection=manifest.collection,
            consistency=manifest.consistency,
            delivery=delivery,
            count=manifest.count,
            evidence_id=manifest.evidence_id,
            delivery_mode=manifest.delivery_mode,
        )
    return Blocked(
        collection=manifest.collection,
        consistency=manifest.consistency,
        delivery=delivery,
        reasons=unique_codes(reasons),
        explanation=explanation(reasons, None, _NO_CONTRACT, Limits(), None),
        recovery_hints=recovery_hints(reasons, Limits(), manifest.evidence_id if recorded else None),
        evidence_id=manifest.evidence_id if recorded else None,
    )


class _NoContract:
    key_field = "key"


_NO_CONTRACT: Any = _NoContract()
