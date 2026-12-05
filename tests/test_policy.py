"""Policy: the default rule and monotone tightening."""

import itertools

import pytest

from resultfence import Policy
from resultfence.model import (
    CheckState,
    CollectionState as C,
    ConsistencyState as S,
    DeliveryState as D,
    Finding,
    Reason,
)
from resultfence.policy import decide
from resultfence.verifier import Verification


def verification(collection, consistency):
    findings = []
    if collection is C.PARTIAL:
        findings.append(Finding(Reason.PAGE_FETCH_FAILED, 3))
    if collection is C.UNVERIFIABLE:
        findings.append(Finding(Reason.METADATA_MISSING, 2, "has_more"))
    if consistency is S.CHANGED:
        findings.append(Finding(Reason.SNAPSHOT_CHANGED, 4, "snapshot"))
    return Verification(
        collection=collection,
        consistency=consistency,
        findings=tuple(findings),
        checks={"fetch": CheckState.PASS},
        expected=None,
        observed=10,
        distinct=10,
        pages_attempted=1,
        pages_ok=1,
        terminal=True,
        not_observed=(),
    )


DELIVERIES = [D.FITS_BUDGET, D.OVER_BUDGET, D.NOT_CHECKED, D.HANDOFF_VERIFIED, D.HANDOFF_MISMATCH]
FLAGS = ("require_total", "require_snapshot", "require_handoff")


def policies():
    for values in itertools.product([False, True], repeat=len(FLAGS)):
        yield Policy(**dict(zip(FLAGS, values)))


def stricter_or_equal(a: Policy, b: Policy) -> bool:
    return all(getattr(a, f) <= getattr(b, f) for f in FLAGS)


def test_tightening_never_turns_a_block_into_an_allow():
    checked = 0
    for collection, consistency, delivery in itertools.product(C, S, DELIVERIES):
        v = verification(collection, consistency)
        for weak, strong in itertools.product(list(policies()), repeat=2):
            if not stricter_or_equal(weak, strong):
                continue
            if decide(v, delivery, strong).decision.value == "ALLOW":
                assert decide(v, delivery, weak).decision.value == "ALLOW"
            checked += 1
    assert checked > 1000


@pytest.mark.parametrize(
    "collection, consistency, delivery, expected",
    [
        (C.COUNT_MATCHED, S.SNAPSHOT_VERIFIED, D.FITS_BUDGET, "ALLOW"),
        (C.EXHAUSTED, S.NOT_PROVIDED, D.FITS_BUDGET, "ALLOW"),
        (C.COUNT_MATCHED, S.UNKNOWN, D.FITS_BUDGET, "ALLOW"),
        (C.COUNT_MATCHED, S.CHANGED, D.FITS_BUDGET, "BLOCK"),
        (C.PARTIAL, S.SNAPSHOT_VERIFIED, D.NOT_CHECKED, "BLOCK"),
        (C.UNVERIFIABLE, S.SNAPSHOT_VERIFIED, D.NOT_CHECKED, "BLOCK"),
        (C.COUNT_MATCHED, S.SNAPSHOT_VERIFIED, D.OVER_BUDGET, "BLOCK"),
        (C.COUNT_MATCHED, S.SNAPSHOT_VERIFIED, D.NOT_CHECKED, "BLOCK"),
        (C.COUNT_MATCHED, S.SNAPSHOT_VERIFIED, D.HANDOFF_MISMATCH, "BLOCK"),
    ],
)
def test_default_policy_table(collection, consistency, delivery, expected):
    assert decide(verification(collection, consistency), delivery, Policy()).decision.value == expected


def test_policy_rejects_non_boolean_flags():
    from resultfence import ConfigurationError

    with pytest.raises(ConfigurationError):
        Policy(require_total="yes")
