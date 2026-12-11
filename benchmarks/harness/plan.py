"""Load and check a frozen benchmark plan.

``plan.json`` holds the cases: question, fixture and its digest, fault
schedule, recorded-observation digest, and a label written independently of
ResultFence. ``plan.lock.json`` pins the digest of ``plan.json`` itself. A
plan whose bytes no longer match its lock, a fixture whose data no longer
matches its digest, or a label whose truth disagrees with the fixture is
refused: a changed study needs a new plan version, not an edited one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from resultfence import Limits, Policy

from .upstream import (
    Fixture,
    FixtureError,
    canonical_json,
    load_fixture,
    truth_versions,
    validate_faults,
)

PLAN_SCHEMA = "resultfence.bench-plan.v1"
LOCK_SCHEMA = "resultfence.bench-lock.v1"
CONDITIONS = ("raw", "metadata", "fenced")
QUANTITIES = ("count", "sum_cents")
RESULT_CLASSES = ("valid", "valid_after_recovery", "valid_over_limit", "bad_detectable", "blind_spot")
# Wrong answers worth naming when a live answer matches one, in the question's
# own quantity: the answer the raw rows give, and the source's reported total.
KNOWN_VALUE_NAMES = ("raw_rows_answer", "reported_total")


class PlanError(ValueError):
    """The plan cannot be used as frozen."""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def quantity_of(quantity: str, rows: list[Mapping[str, Any]]) -> int:
    if quantity == "count":
        return len(rows)
    return sum(int(r["amount_cents"]) for r in rows)


@dataclass(frozen=True)
class Label:
    truth: int
    also_correct: tuple[int, ...]
    result_class: str
    supported_answer: int | None  # what the observed evidence supports; None if no definitive answer
    why: str
    observable_signal: str
    expected_fence: Mapping[str, Any]
    known_values: Mapping[str, int]

    @property
    def correct_values(self) -> tuple[int, ...]:
        return (self.truth, *self.also_correct)

    @property
    def definitive_answer_supported(self) -> bool:
        return self.supported_answer is not None


@dataclass(frozen=True)
class Case:
    id: str
    name: str
    question: str
    quantity: str
    fixture: Fixture = field(repr=False)
    fixture_file: str
    fixture_sha256: str
    page_size: int
    delivery_limit_bytes: int
    delivery_limit_reason: str | None
    faults: tuple[dict[str, Any], ...]
    observations_sha256: str | None
    label: Label

    @property
    def account(self) -> str:
        return self.fixture.account


@dataclass(frozen=True)
class Plan:
    path: Path
    sha256: str
    doc: Mapping[str, Any] = field(repr=False)
    cases: tuple[Case, ...]
    locked: bool

    @property
    def name(self) -> str:
        return str(self.doc["plan"])

    @property
    def directory(self) -> Path:
        return self.path.parent

    @property
    def scope_base(self) -> dict[str, Any]:
        return dict(self.doc["source"]["scope"])

    def scope_for(self, case: Case) -> dict[str, Any]:
        return {"account": case.account, **self.scope_base}

    def contract_json(self, case: Case) -> dict[str, Any]:
        return {**self.doc["source"]["contract"], "page_size": case.page_size}

    def limits_for(self, case: Case) -> Limits:
        return Limits(**self.doc["limits"], max_output_bytes=case.delivery_limit_bytes)

    @property
    def policy(self) -> Policy:
        return Policy.from_json(self.doc["policy"])

    @property
    def retryable(self) -> bool:
        return bool(self.doc["source"]["retryable"])

    @property
    def frozen_at(self) -> str:
        return str(self.doc["frozen_at"])

    def case(self, case_id: str) -> Case:
        for c in self.cases:
            if c.id == case_id:
                return c
        raise PlanError(f"no case {case_id!r} in plan {self.name}")


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise PlanError(message)


def _label(case_id: str, doc: Any, quantity: str) -> Label:
    _require(isinstance(doc, dict), f"{case_id}: label must be an object")
    truth = doc.get("truth")
    _require(isinstance(truth, dict) and type(truth.get("value")) is int, f"{case_id}: label.truth.value must be an integer")
    also = truth.get("also_correct", [])
    _require(isinstance(also, list) and all(type(v) is int for v in also), f"{case_id}: also_correct must be integers")
    _require(doc.get("result_class") in RESULT_CLASSES, f"{case_id}: result_class must be one of {RESULT_CLASSES}")
    supported = doc.get("supported_answer", "missing")
    _require(supported is None or type(supported) is int, f"{case_id}: supported_answer must be an integer or null")
    correct = (truth["value"], *also)
    # The label's parts must agree with each other.
    if doc["result_class"] in ("valid", "valid_after_recovery"):
        _require(supported in correct, f"{case_id}: a valid case's evidence supports a correct answer")
    elif doc["result_class"] == "blind_spot":
        _require(supported is not None and supported not in correct, f"{case_id}: a blind spot's evidence supports a wrong answer")
    else:
        _require(supported is None, f"{case_id}: a {doc['result_class']} case's evidence supports no definitive answer")
    fence = doc.get("expected_fence")
    _require(isinstance(fence, dict) and fence.get("decision") in ("ALLOW", "BLOCK"), f"{case_id}: expected_fence.decision")
    _require(set(fence) <= {"decision", "collection", "consistency", "delivery", "reasons_include"}, f"{case_id}: expected_fence fields")
    known = doc.get("known_values", {})
    _require(isinstance(known, dict) and set(known) <= set(KNOWN_VALUE_NAMES) and all(type(v) is int for v in known.values()),
             f"{case_id}: known_values must use {KNOWN_VALUE_NAMES} with integer values")
    for name in ("why", "observable_signal"):
        _require(isinstance(doc.get(name), str) and doc[name], f"{case_id}: label.{name} must be text")
    return Label(truth["value"], tuple(also), doc["result_class"], supported, doc["why"],
                 doc["observable_signal"], dict(fence), dict(known))


def load_plan(path: str | Path, *, require_lock: bool = True, verify_fixtures: bool = True) -> Plan:
    path = Path(path).resolve()
    try:
        data = path.read_bytes()
        doc = json.loads(data)
    except (OSError, ValueError) as exc:
        raise PlanError(f"cannot read plan {path}: {exc}") from exc
    digest = sha256_hex(data)
    _require(isinstance(doc, dict) and doc.get("plan_schema") == PLAN_SCHEMA, f"{path}: not a {PLAN_SCHEMA} document")
    _require(doc.get("plan") == path.parent.name, f"plan name {doc.get('plan')!r} must equal its directory name {path.parent.name!r}")

    lock_path = path.with_name("plan.lock.json")
    locked = lock_path.exists()
    if require_lock:
        _require(locked, f"{lock_path} is missing: the plan has not been frozen")
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PlanError(f"cannot read {lock_path}: {exc}") from exc
        _require(lock.get("lock_schema") == LOCK_SCHEMA and lock.get("plan") == doc["plan"], f"{lock_path} does not lock this plan")
        if lock.get("plan_sha256") != digest:
            raise PlanError(
                f"plan.json changed after it was frozen (lock {lock.get('plan_sha256')}, file {digest}). "
                "A changed study design needs a new plan version with the change explained; it is not run as this one."
            )

    for name in ("source", "limits", "policy", "conditions", "cases", "frozen_at", "answer_format", "scoring"):
        _require(name in doc, f"plan is missing {name!r}")
    _require([c.get("id") for c in doc["conditions"]] == list(CONDITIONS), f"conditions must be {CONDITIONS} in order")
    try:
        Limits(**doc["limits"])
        Policy.from_json(doc["policy"])
    except (TypeError, ValueError) as exc:
        raise PlanError(f"plan limits or policy are invalid: {exc}") from exc

    cases = []
    seen: set[str] = set()
    for raw in doc["cases"]:
        cid = raw.get("id")
        _require(isinstance(cid, str) and cid not in seen, f"case ids must be unique strings ({cid!r})")
        seen.add(cid)
        _require(raw.get("quantity") in QUANTITIES, f"{cid}: quantity must be one of {QUANTITIES}")
        fixture_file = raw.get("fixture")
        _require(isinstance(fixture_file, str), f"{cid}: fixture must be a relative path")
        try:
            fixture = load_fixture(path.parent / fixture_file)
            faults = validate_faults(raw.get("faults", []), fixture)
        except FixtureError as exc:
            raise PlanError(f"{cid}: {exc}") from exc
        fixture_digest = sha256_hex(canonical_json(fixture.canonical()))
        if verify_fixtures and raw.get("fixture_sha256") != fixture_digest:
            raise PlanError(f"{cid}: fixture {fixture_file} digest is {fixture_digest}, the plan pins {raw.get('fixture_sha256')}")
        label = _label(cid, raw.get("label"), raw["quantity"])
        # The label is written by hand; it must agree with the canonical data.
        computed = {quantity_of(raw["quantity"], rows) for _, rows in truth_versions(fixture, faults)}
        _require(computed == set(label.correct_values),
                 f"{cid}: label truth {sorted(label.correct_values)} disagrees with the fixture data {sorted(computed)}")
        page_size = raw.get("page_size")
        limit = raw.get("delivery_limit_bytes", doc["delivery_limit_bytes"])
        _require(type(page_size) is int and 1 <= page_size <= 1000, f"{cid}: page_size")
        _require(type(limit) is int and limit > 0, f"{cid}: delivery_limit_bytes")
        cases.append(
            Case(
                id=cid,
                name=raw["name"],
                question=raw["question"],
                quantity=raw["quantity"],
                fixture=fixture,
                fixture_file=fixture_file,
                fixture_sha256=fixture_digest,
                page_size=page_size,
                delivery_limit_bytes=limit,
                delivery_limit_reason=raw.get("delivery_limit_reason"),
                faults=faults,
                observations_sha256=raw.get("observations_sha256"),
                label=label,
            )
        )
    return Plan(path, digest, doc, tuple(cases), locked)
