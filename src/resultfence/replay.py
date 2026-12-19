"""Decision replay from a versioned, normalized bundle.

A bundle holds the contract, policy, limits, normalized page facts (ordinal
identities, never raw keys or cursors), the serialized byte count and the
recorded outcome. Replay recomputes the verdict and policy decision and
reports any difference. It shows that the recorded decision follows from the
recorded facts; it does not show that the facts are true, that skipped pages
held nothing, or who produced the bundle.

Full-record runs write ``resultfence.replay.v1``, unchanged since 0.1.0rc1.
Count-only runs write ``resultfence.replay.v2``, which records the delivery
mode, the evidence ID and the payload digest. A count payload holds only
values the gate derives from the facts, so replay rebuilds it, measures it
again and compares it with the recorded digest.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .config import ConfigurationError, Limits, Policy
from .contracts import contract_from_json
from .delivery import budget_state, serialize_count
from .model import (
    CollectionState,
    ConsistencyState,
    Decision,
    DeliveryMode,
    DeliveryState,
    FactsFormatError,
    Reason,
    RunFacts,
)
from .policy import decide, pre_delivery_reasons
from .verifier import VERIFIER_VERSION, verify

if TYPE_CHECKING:
    from .contracts import Contract
    from .policy import PolicyOutcome
    from .verifier import Verification

BUNDLE_SCHEMA = "resultfence.replay.v1"  # full-record delivery
BUNDLE_SCHEMA_V2 = "resultfence.replay.v2"  # adds the delivery mode; written for count-only runs
_BUNDLE_SCHEMAS = (BUNDLE_SCHEMA, BUNDLE_SCHEMA_V2)
_EVIDENCE_SCHEMAS = ("resultfence.evidence.v1", "resultfence.handoff.v1")
_EVIDENCE_ID = re.compile(r"[A-Za-z0-9_]{1,64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class ReplayInputError(ValueError):
    """The input cannot be replayed. ``kind`` is invalid, unsupported or
    insufficient; none of these is a decision mismatch."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class ReplayResult:
    agree: bool
    recorded: dict[str, Any]
    recomputed: dict[str, Any]
    differences: tuple[str, ...]
    notes: tuple[str, ...]
    contract: str
    policy: str
    delivery_mode: str = DeliveryMode.RECORDS.value


def export_bundle(
    *,
    contract: Contract,
    policy: Policy,
    limits: Limits,
    run: RunFacts,
    byte_count: int | None,
    verification: Verification,
    delivery: DeliveryState,
    outcome: PolicyOutcome,
    evidence_write: str,
    delivery_mode: DeliveryMode = DeliveryMode.RECORDS,
    evidence_id: str | None = None,
    payload: bytes | None = None,
) -> dict[str, Any]:
    delivery_doc: dict[str, Any] = {"byte_count": byte_count}
    schema = BUNDLE_SCHEMA
    if delivery_mode is DeliveryMode.COUNT:
        schema = BUNDLE_SCHEMA_V2
        delivery_doc = {
            "mode": delivery_mode.value,
            "byte_count": byte_count,
            "evidence_id": evidence_id,
            "payload_sha256": hashlib.sha256(payload).hexdigest() if payload is not None else None,
        }
    return {
        "bundle_schema": schema,
        "verifier_version": VERIFIER_VERSION,
        "contract": contract.to_json(),
        "policy": policy.to_json(),
        "limits": limits.to_json(),
        "run": run.to_json(),
        "delivery": delivery_doc,
        "recorded": {
            "collection": verification.collection.value,
            "consistency": verification.consistency.value,
            "delivery": delivery.value,
            "decision": outcome.decision.value,
            "reasons": list(outcome.codes),
        },
        "infrastructure": {"evidence_write": evidence_write},
    }


def _recorded(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ReplayInputError("invalid", "recorded outcome must be an object")
    try:
        out = {
            "collection": CollectionState(data["collection"]).value,
            "consistency": ConsistencyState(data["consistency"]).value,
            "delivery": DeliveryState(data["delivery"]).value,
            "decision": Decision(data["decision"]).value,
            "reasons": [Reason(r).value for r in data["reasons"]],
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ReplayInputError("invalid", "recorded outcome has missing or unknown values") from exc
    return out


def _delivery_doc(schema: str, data: Any) -> tuple[DeliveryMode, dict[str, Any]]:
    """The delivery section and its mode. A v1 bundle predates the setting,
    so its mode is full-record delivery."""
    doc = data if isinstance(data, dict) else {}
    if schema == BUNDLE_SCHEMA:
        return DeliveryMode.RECORDS, doc
    if not isinstance(data, dict):
        raise ReplayInputError("invalid", "delivery must be an object")
    try:
        mode = DeliveryMode(data.get("mode"))
    except ValueError:
        raise ReplayInputError("invalid", "delivery mode must be 'records' or 'count'") from None
    if mode is DeliveryMode.COUNT:
        byte_count, digest, evidence_id = (data.get(k) for k in ("byte_count", "payload_sha256", "evidence_id"))
        if byte_count is not None and (isinstance(byte_count, bool) or not isinstance(byte_count, int) or byte_count < 0):
            raise ReplayInputError("invalid", "delivery byte_count must be a nonnegative integer or null")
        if digest is not None and not (isinstance(digest, str) and _SHA256.fullmatch(digest)):
            raise ReplayInputError("invalid", "delivery payload_sha256 must be a SHA-256 hex digest or null")
        if evidence_id is not None and not (isinstance(evidence_id, str) and _EVIDENCE_ID.fullmatch(evidence_id)):
            raise ReplayInputError("invalid", "delivery evidence_id must be an evidence ID or null")
    return mode, data


def replay_decision(doc: Any) -> ReplayResult:
    if not isinstance(doc, dict):
        raise ReplayInputError("invalid", "input is not a JSON object")
    if doc.get("record_schema") in _EVIDENCE_SCHEMAS:
        raise ReplayInputError(
            "insufficient",
            "this is an evidence record: a privacy-minimized summary without the normalized page facts "
            "needed to recompute a decision, so it is not replayable",
        )
    schema = doc.get("bundle_schema")
    if schema is None:
        raise ReplayInputError("invalid", "not a ResultFence replay bundle (no bundle_schema)")
    if schema not in _BUNDLE_SCHEMAS:
        raise ReplayInputError(
            "unsupported", f"unsupported bundle schema {schema!r}; this build reads {' and '.join(_BUNDLE_SCHEMAS)}"
        )
    try:
        contract = contract_from_json(doc.get("contract"))
        policy = Policy.from_json(doc.get("policy"))
        limits = Limits.from_json(doc.get("limits"))
        run = RunFacts.from_json(doc.get("run"))
    except (ConfigurationError, FactsFormatError, TypeError) as exc:
        raise ReplayInputError("invalid", f"bundle is malformed: {exc}") from exc
    recorded = _recorded(doc.get("recorded"))
    mode, delivery_doc = _delivery_doc(schema, doc.get("delivery"))

    v = verify(contract, run, limits)
    notes = []
    if doc.get("verifier_version") != VERIFIER_VERSION:
        notes.append(f"recorded with verifier {doc.get('verifier_version')!r}; replayed with {VERIFIER_VERSION}")
    rebuilt: bytes | None = None
    if pre_delivery_reasons(v, policy):
        delivery = DeliveryState.NOT_CHECKED
    elif mode is DeliveryMode.COUNT:
        evidence_id = delivery_doc.get("evidence_id")
        if evidence_id is None:
            raise ReplayInputError(
                "insufficient", "the count payload carries the evidence ID, which the bundle does not record"
            )
        rebuilt = serialize_count(v.observed, collection=v.collection, consistency=v.consistency, evidence_id=evidence_id)
        delivery = budget_state(len(rebuilt), limits.max_output_bytes)
        notes.append("count payload rebuilt from the recorded facts and measured again")
    else:
        byte_count = delivery_doc.get("byte_count")
        if isinstance(byte_count, bool) or not isinstance(byte_count, int) or byte_count < 0:
            raise ReplayInputError(
                "insufficient", "the recomputed decision depends on the payload size, which the bundle does not record"
            )
        delivery = budget_state(byte_count, limits.max_output_bytes)
        notes.append("delivery recomputed from the recorded byte count; payload bytes were not re-measured")
    outcome = decide(v, delivery, policy)
    recomputed = {
        "collection": v.collection.value,
        "consistency": v.consistency.value,
        "delivery": delivery.value,
        "decision": outcome.decision.value,
        "reasons": list(outcome.codes),
    }
    if mode is DeliveryMode.COUNT:
        recorded["payload_bytes"] = delivery_doc.get("byte_count")
        recorded["payload_sha256"] = delivery_doc.get("payload_sha256")
        recomputed["payload_bytes"] = len(rebuilt) if rebuilt is not None else None
        recomputed["payload_sha256"] = hashlib.sha256(rebuilt).hexdigest() if rebuilt is not None else None
    infra = doc.get("infrastructure")
    if isinstance(infra, dict) and infra.get("evidence_write") == "failed":
        notes.append("the original run could not write evidence and was withheld (EVIDENCE_WRITE_FAILED); not recomputed")
    differences = tuple(
        f"{name}: recorded {recorded[name]}, recomputed {recomputed[name]}"
        for name in recorded
        if recorded[name] != recomputed[name]
    )
    return ReplayResult(
        agree=not differences,
        recorded=recorded,
        recomputed=recomputed,
        differences=differences,
        notes=tuple(notes),
        contract=f"{contract.name} v{contract.version} ({contract.style})",
        policy=f"{policy.policy_id} v{policy.version}",
        delivery_mode=mode.value,
    )
