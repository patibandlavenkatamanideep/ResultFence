"""Serialization and the delivery check.

The gate measures the exact UTF-8 bytes it would hand over, envelope
included, and exposes only those bytes. A preflight size check cannot show
that a host later put every byte into a model prompt; the last boundary
observed is stated in the evidence.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from collections.abc import Mapping, Sequence

from .model import CollectionState, ConsistencyState, DeliveryState

PAYLOAD_FORMAT = "resultfence.payload.v1"


def serialize_payload(
    records: Sequence[Mapping[str, Any]],
    *,
    collection: CollectionState,
    consistency: ConsistencyState,
    evidence_id: str,
) -> bytes:
    doc = {
        "format": PAYLOAD_FORMAT,
        "decision": "ALLOW",
        "collection": collection.value,
        "consistency": consistency.value,
        "evidence_id": evidence_id,
        "count": len(records),
        "records": list(records),
    }
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def budget_state(byte_count: int, max_output_bytes: int) -> DeliveryState:
    return DeliveryState.FITS_BUDGET if byte_count <= max_output_bytes else DeliveryState.OVER_BUDGET


@dataclass(frozen=True)
class HandoffManifest:
    """What the producer checked, bound to the bytes, for an instrumented
    recipient to compare before exposing records."""

    byte_length: int
    sha256: str
    evidence_id: str
    collection: CollectionState
    consistency: ConsistencyState
    count: int


def manifest_for(
    payload: bytes,
    *,
    evidence_id: str,
    collection: CollectionState,
    consistency: ConsistencyState,
    count: int,
) -> HandoffManifest:
    return HandoffManifest(
        byte_length=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        evidence_id=evidence_id,
        collection=collection,
        consistency=consistency,
        count=count,
    )


def handoff_matches(payload: Any, manifest: HandoffManifest) -> bool:
    return (
        isinstance(payload, bytes)
        and len(payload) == manifest.byte_length
        and hashlib.sha256(payload).hexdigest() == manifest.sha256
    )
