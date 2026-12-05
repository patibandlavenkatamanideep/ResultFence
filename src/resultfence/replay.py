"""Decision replay from a versioned, normalized bundle.

A bundle holds the contract, policy, limits, normalized page facts (ordinal
identities, never raw keys or cursors), the serialized byte count and the
recorded outcome. Replay recomputes the verdict and policy decision and
reports any difference. It shows that the recorded decision follows from the
recorded facts; it does not show that the facts are true, that skipped pages
held nothing, or who produced the bundle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .config import ConfigurationError, Limits, Policy
from .contracts import contract_from_json
from .delivery import budget_state
from .model import (
    CollectionState,
    ConsistencyState,
    Decision,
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

BUNDLE_SCHEMA = "resultfence.replay.v1"
_EVIDENCE_SCHEMAS = ("resultfence.evidence.v1", "resultfence.handoff.v1")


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
) -> dict[str, Any]:
    return {
        "bundle_schema": BUNDLE_SCHEMA,
        "verifier_version": VERIFIER_VERSION,
        "contract": contract.to_json(),
        "policy": policy.to_json(),
        "limits": limits.to_json(),
        "run": run.to_json(),
        "delivery": {"byte_count": byte_count},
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
    if schema != BUNDLE_SCHEMA:
        raise ReplayInputError("unsupported", f"unsupported bundle schema {schema!r}; this build reads {BUNDLE_SCHEMA}")
    try:
        contract = contract_from_json(doc.get("contract"))
        policy = Policy.from_json(doc.get("policy"))
        limits = Limits.from_json(doc.get("limits"))
        run = RunFacts.from_json(doc.get("run"))
    except (ConfigurationError, FactsFormatError, TypeError) as exc:
        raise ReplayInputError("invalid", f"bundle is malformed: {exc}") from exc
    recorded = _recorded(doc.get("recorded"))

    v = verify(contract, run, limits)
    notes = []
    if doc.get("verifier_version") != VERIFIER_VERSION:
        notes.append(f"recorded with verifier {doc.get('verifier_version')!r}; replayed with {VERIFIER_VERSION}")
    if pre_delivery_reasons(v, policy):
        delivery = DeliveryState.NOT_CHECKED
    else:
        delivery_doc = doc.get("delivery")
        byte_count = delivery_doc.get("byte_count") if isinstance(delivery_doc, dict) else None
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
    )
