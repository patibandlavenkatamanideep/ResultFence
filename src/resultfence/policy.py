"""The decision: pure functions from a verification and a delivery state to
ALLOW or BLOCK under an explicit policy."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Policy
from .model import CollectionState, ConsistencyState, Decision, DeliveryState, Finding, Reason
from .verifier import Verification

ALLOWABLE_COLLECTION = frozenset({CollectionState.COUNT_MATCHED, CollectionState.EXHAUSTED})
ALLOWABLE_DELIVERY = frozenset({DeliveryState.FITS_BUDGET, DeliveryState.HANDOFF_VERIFIED})


@dataclass(frozen=True)
class PolicyOutcome:
    decision: Decision
    reasons: tuple[Finding, ...]
    provisional: bool = False  # ALLOW pending an instrumented recipient's handoff check

    @property
    def codes(self) -> tuple[str, ...]:
        return unique_codes(self.reasons)


def unique_codes(findings: tuple[Finding, ...] | list[Finding]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for f in findings:
        seen.setdefault(f.code.value, None)
    return tuple(seen)


def pre_delivery_reasons(v: Verification, policy: Policy) -> tuple[Finding, ...]:
    """Everything that blocks before any payload is built."""
    reasons = list(v.findings)
    if policy.require_total and v.collection is CollectionState.EXHAUSTED:
        reasons.append(
            Finding(Reason.POLICY_ASSURANCE_UNAVAILABLE, None, "total", "policy requires an exact total count match")
        )
    if policy.require_snapshot and v.consistency in (ConsistencyState.NOT_PROVIDED, ConsistencyState.UNKNOWN):
        reasons.append(
            Finding(Reason.POLICY_ASSURANCE_UNAVAILABLE, None, "snapshot", "policy requires a verified snapshot")
        )
    return tuple(reasons)


def decide(v: Verification, delivery: DeliveryState, policy: Policy) -> PolicyOutcome:
    reasons = list(pre_delivery_reasons(v, policy))
    if not reasons:
        if delivery is DeliveryState.OVER_BUDGET:
            reasons.append(Finding(Reason.DELIVERY_BUDGET_EXCEEDED, None, "max_output_bytes"))
        elif delivery is DeliveryState.HANDOFF_MISMATCH:
            reasons.append(Finding(Reason.HANDOFF_MISMATCH))
        elif delivery is DeliveryState.NOT_CHECKED:
            reasons.append(
                Finding(Reason.POLICY_ASSURANCE_UNAVAILABLE, None, "delivery", "serialized payload was not checked")
            )
    allow = (
        not reasons
        and v.collection in ALLOWABLE_COLLECTION
        and v.consistency is not ConsistencyState.CHANGED
        and delivery in ALLOWABLE_DELIVERY
    )
    provisional = allow and policy.require_handoff and delivery is not DeliveryState.HANDOFF_VERIFIED
    return PolicyOutcome(Decision.ALLOW if allow else Decision.BLOCK, tuple(reasons), provisional)
