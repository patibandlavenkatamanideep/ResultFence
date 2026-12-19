"""Evidence records and sinks.

A record says what was decided and why, using counts, states, reason codes
and sanitized page summaries. It does not retain raw rows, record keys,
cursors, credentials, response bodies, URLs or query values. A payload digest
is added only in the opted-in integrity mode. Treat scope and correlation
identifiers as sensitive anyway.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Protocol
from collections.abc import Mapping

from .config import Limits, Policy
from .contracts import Contract
from .model import DeliveryMode, DeliveryState, RunFacts
from .policy import PolicyOutcome
from .verifier import VERIFIER_VERSION, Verification

EVIDENCE_SCHEMA = "resultfence.evidence.v1"
MAX_FINDINGS = 50
MAX_PAGE_DETAIL = 64


class EvidenceWriteError(RuntimeError):
    pass


class EvidenceSink(Protocol):
    def write(self, record: Mapping[str, Any]) -> None:
        """Persist one record or raise. Returning means it was recorded."""


def encode_record(record: Mapping[str, Any]) -> bytes:
    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


class InMemoryEvidenceSink:
    """For tests and demos. Nothing survives the process."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def write(self, record: Mapping[str, Any]) -> None:
        self.records.append(json.loads(encode_record(record)))


class JsonlEvidenceSink:
    """Append-only JSON Lines file for a single writer process.

    Each write is appended and fsynced before it returns. Records over
    ``max_record_bytes`` are refused. Retention: when the next record would
    push the file past ``max_file_bytes`` it is rotated to ``PATH.1`` (older
    files shift to ``.2`` ... ``.keep_rotated``) and the oldest is deleted.
    There is no locking: concurrent writers can interleave or lose rotations,
    so this sink makes no multi-process durability claim.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        max_record_bytes: int = 64 * 1024,
        max_file_bytes: int = 16 * 1024 * 1024,
        keep_rotated: int = 3,
    ) -> None:
        if max_record_bytes < 256 or max_file_bytes < max_record_bytes or keep_rotated < 0:
            raise ValueError("invalid evidence sink bounds")
        self.path = Path(path)
        self.max_record_bytes = max_record_bytes
        self.max_file_bytes = max_file_bytes
        self.keep_rotated = keep_rotated

    def write(self, record: Mapping[str, Any]) -> None:
        try:
            data = encode_record(record) + b"\n"
        except (TypeError, ValueError) as exc:
            raise EvidenceWriteError("evidence record is not serializable") from exc
        if len(data) > self.max_record_bytes:
            raise EvidenceWriteError("evidence record exceeds max_record_bytes")
        try:
            self._rotate_if_needed(len(data))
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            raise EvidenceWriteError(f"evidence write failed: {exc.strerror or type(exc).__name__}") from exc

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return
        if size + incoming <= self.max_file_bytes:
            return
        if self.keep_rotated == 0:
            self.path.unlink()
            return
        for i in range(self.keep_rotated - 1, 0, -1):
            older = self.path.with_name(f"{self.path.name}.{i}")
            if older.exists():
                os.replace(older, self.path.with_name(f"{self.path.name}.{i + 1}"))
        os.replace(self.path, self.path.with_name(f"{self.path.name}.1"))


def build_record(
    *,
    evidence_id: str,
    call_id: str,
    created_at: str,
    source_name: str,
    scope_id: str,
    contract: Contract,
    policy: Policy,
    limits: Limits,
    run: RunFacts,
    attempts: int,
    elapsed_seconds: float,
    verification: Verification,
    outcome: PolicyOutcome,
    delivery: DeliveryState,
    byte_count: int | None,
    payload_sha256: str | None,
    delivery_mode: DeliveryMode = DeliveryMode.RECORDS,
) -> dict[str, Any]:
    v = verification
    page_detail = [
        {"page": p.page, "attempts": p.attempts, "status": p.status.value, "records": p.item_count}
        | ({"error_class": p.error_class} if p.error_class else {})
        for p in run.pages[:MAX_PAGE_DETAIL]
    ]
    not_observed = list(v.not_observed)
    if delivery is not DeliveryState.HANDOFF_VERIFIED:
        not_observed.append("handoff: no instrumented recipient compared the delivered bytes")
    not_observed.append("host prompt inclusion: not observable at this boundary")
    record: dict[str, Any] = {
        "record_schema": EVIDENCE_SCHEMA,
        "evidence_id": evidence_id,
        "created_at": created_at,
        "verifier_version": VERIFIER_VERSION,
        "source": source_name,
        "contract": {"name": contract.name, "version": contract.version, "style": contract.style},
        "policy": {
            "id": policy.policy_id,
            "version": policy.version,
            "require_total": policy.require_total,
            "require_snapshot": policy.require_snapshot,
            "require_handoff": policy.require_handoff,
        },
        "limits": limits.to_json(),
        "call_id": call_id,
        "scope_id": scope_id,
        "decision": outcome.decision.value,
        "provisional": outcome.provisional,
        "collection": v.collection.value,
        "consistency": v.consistency.value,
        "delivery": delivery.value,
        "delivery_mode": delivery_mode.value,
        "reasons": list(outcome.codes),
        "findings": [f.to_json() for f in outcome.reasons[:MAX_FINDINGS]],
        "findings_truncated": len(outcome.reasons) > MAX_FINDINGS,
        "checks": {name: state.value for name, state in v.checks.items()},
        "counts": {"expected": v.expected, "observed": v.observed, "distinct": v.distinct},
        "pages": {
            "attempted": v.pages_attempted,
            "ok": v.pages_ok,
            "attempts": attempts,
            "stop": run.stop.to_json(),
            "detail": page_detail,
            "detail_truncated": len(run.pages) > MAX_PAGE_DETAIL,
        },
        "bytes": {"payload": byte_count, "budget": limits.max_output_bytes},
        "elapsed_ms": round(elapsed_seconds * 1000),
        "not_observed": not_observed,
    }
    if payload_sha256 is not None:
        record["payload_sha256"] = payload_sha256
    return record
