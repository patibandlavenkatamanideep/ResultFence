"""The offline runner: record each case once, replay it into the three
conditions, classify what each delivered, and write the results.

Deterministic outputs (identical on a rerun at the same code and plan):
``trials.jsonl``, ``report.md``, ``manifest.json``, ``observations/``,
``outputs/`` and ``replay/``. Machine-dependent timings go to
``timings.jsonl`` and ``timings.md`` only.
"""

from __future__ import annotations

import hashlib
import json
import platform
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import resultfence
from resultfence import DeliveryState, QueryScope, Source, replay_decision
from resultfence.collector import collect
from resultfence.contracts import contract_from_json
from resultfence.delivery import budget_state, serialize_payload
from resultfence.policy import decide, pre_delivery_reasons
from resultfence.verifier import verify

from . import HARNESS_VERSION
from .conditions import (
    ToolResult,
    delivered_rows,
    ordinary_collect,
    render_metadata,
    render_raw,
    run_fenced,
)
from .grader import GRADER_VERSION
from .plan import (
    CONDITIONS,
    LOCK_SCHEMA,
    Case,
    Plan,
    PlanError,
    load_plan,
    quantity_of,
    sha256_hex,
)
from .upstream import (
    BillingUpstream,
    Recorder,
    Replay,
    canonical_json,
    observations_document,
    truth_versions,
)

TRIAL_SCHEMA = "resultfence.bench-trial.v1"
MANIFEST_SCHEMA = "resultfence.bench-manifest.v1"
DETERMINISTIC_FILES = ("trials.jsonl", "report.md")


class HarnessError(RuntimeError):
    """The harness itself misbehaved (for example a replay miss). Never a result."""


# --- identity -------------------------------------------------------------------------------


def code_identity(root: Path) -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    sha = git("rev-parse", "HEAD")
    status = git("status", "--porcelain")
    return {"sha": sha or "unknown", "dirty": None if status is None else bool(status)}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


# --- recording ------------------------------------------------------------------------------


def record_observations(plan: Plan, case: Case) -> tuple[dict[str, Any], str]:
    """Follow the source's continuation the way the ordinary client does (the
    longest path any condition takes) and keep every exchange."""
    recorder = Recorder(BillingUpstream(case.fixture, case.faults, case.page_size))
    scope = plan.scope_for(case)
    ordinary_collect(recorder, scope, case.page_size, plan.limits_for(case), retryable=plan.retryable)
    doc = observations_document(plan.name, case.id, case.fixture_sha256, case.faults, case.page_size, scope, recorder.exchanges)
    return doc, sha256_hex(canonical_json(doc))


def checked_observations(plan: Plan, case: Case) -> dict[str, Any]:
    doc, digest = record_observations(plan, case)
    if case.observations_sha256 != digest:
        raise PlanError(
            f"{case.id}: recorded observations digest is {digest}, the plan pins {case.observations_sha256}. "
            "The upstream simulator or its fault schedule changed; this plan cannot be run as frozen."
        )
    return doc


def freeze(plan_path: Path) -> Plan:
    """Pin fixture and observation digests into a new plan and write its lock.
    Refuses to touch a plan that is already frozen."""
    plan_path = Path(plan_path).resolve()
    lock_path = plan_path.with_name("plan.lock.json")
    if lock_path.exists():
        raise PlanError(f"{lock_path} exists: this plan is frozen. Create a new plan version instead of re-freezing it.")
    plan = load_plan(plan_path, require_lock=False, verify_fixtures=False)
    if plan.doc.get("scoring", {}).get("rules") != GRADER_VERSION:
        raise PlanError(f"plan scoring rules {plan.doc.get('scoring', {}).get('rules')!r} != grader {GRADER_VERSION!r}")
    doc = json.loads(plan_path.read_text(encoding="utf-8"))
    for raw, case in zip(doc["cases"], plan.cases):
        raw["fixture_sha256"] = case.fixture_sha256
        raw["observations_sha256"] = record_observations(plan, case)[1]
    data = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    plan_path.write_bytes(data)
    lock = {"lock_schema": LOCK_SCHEMA, "plan": doc["plan"], "plan_sha256": sha256_hex(data), "frozen_at": doc["frozen_at"]}
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return load_plan(plan_path)


# --- one trial ------------------------------------------------------------------------------


@dataclass
class TrialRun:
    case: Case
    condition: str
    result: ToolResult
    collection: dict[str, Any]
    gate: dict[str, Any] | None
    bundle: Mapping[str, Any] | None


def scope_key(plan: Plan) -> bytes:
    return hashlib.sha256(f"resultfence-bench:{plan.name}".encode()).digest()


def fixed_now(plan: Plan) -> str:
    return f"{plan.frozen_at}T00:00:00.000Z"


def run_condition(plan: Plan, case: Case, condition: str, observations: Mapping[str, Any]) -> TrialRun:
    replay = Replay(observations)
    scope = plan.scope_for(case)
    limits = plan.limits_for(case)
    gate = None
    bundle = None
    if condition in ("raw", "metadata"):
        run = ordinary_collect(replay, scope, case.page_size, limits, retryable=plan.retryable)
        result = render_raw(run) if condition == "raw" else render_metadata(run)
        collection = {
            "page_requests": run.page_requests,
            "fetch_attempts": run.fetch_attempts,
            "pages_received": sum(1 for p in run.pages if "error" not in p),
            "records_received": len(run.rows),
            "upstream_bytes": replay.upstream_bytes,
            "stopped": run.stopped,
        }
    elif condition == "fenced":
        fenced = run_fenced(
            replay,
            source_name=f"bench:{plan.name}/{case.id}",
            contract_json=plan.contract_json(case),
            scope=scope,
            limits=limits,
            policy=plan.policy,
            retryable=plan.retryable,
            seed=f"{plan.name}:{case.id}",
            now=fixed_now(plan),
            scope_key=scope_key(plan),
        )
        ev = fenced.evidence
        result, bundle = fenced.tool_result, fenced.bundle
        collection = {
            "page_requests": ev["pages"]["attempted"],
            "fetch_attempts": ev["pages"]["attempts"],
            "pages_received": ev["pages"]["ok"],
            "records_received": ev["counts"]["observed"],
            "upstream_bytes": replay.upstream_bytes,
            "stopped": ev["pages"]["stop"]["kind"],
        }
        o = fenced.outcome
        gate = {
            "decision": o.decision.value,
            "collection": o.collection.value,
            "consistency": o.consistency.value,
            "delivery": o.delivery.value,
            "reasons": list(ev["reasons"]),
            "counts": ev["counts"],
            "payload_bytes": ev["bytes"]["payload"],
            "evidence_id": o.evidence_id,
            "page_detail": ev["pages"]["detail"],
        }
    else:
        raise ValueError(condition)
    if replay.misses:
        raise HarnessError(f"{case.id}/{condition}: requests not in the recording: {replay.misses}")
    return TrialRun(case, condition, result, collection, gate, bundle)


# --- classification -------------------------------------------------------------------------


def _multiset(rows: list[Mapping[str, Any]]) -> Counter:
    return Counter((r.get("id"), r.get("amount_cents")) for r in rows)


def rows_correct(case: Case, rows: list[Mapping[str, Any]]) -> bool:
    """Do the delivered rows equal the canonical data at one consistent state?"""
    have = _multiset(rows)
    return any(have == _multiset(v) for _, v in truth_versions(case.fixture, case.faults))


def classify(case: Case, t: TrialRun, rows: list[Mapping[str, Any]], over_limit: bool) -> str:
    lc = case.label.result_class
    if t.result.kind == "block_envelope":
        return {
            "valid": "valid_withheld",
            "valid_after_recovery": "valid_withheld",
            "valid_over_limit": "withheld_over_limit",
            "bad_detectable": "bad_withheld",
        }.get(lc, "withheld")
    if over_limit:
        return "over_limit"
    if rows_correct(case, rows):
        return "valid_delivered"
    return "blind_spot_delivered" if lc == "blind_spot" else "bad_delivered"


def fence_label_agreement(case: Case, gate: Mapping[str, Any]) -> dict[str, Any]:
    exp = case.label.expected_fence
    diffs = [f"{k}: expected {exp[k]}, got {gate[k]}" for k in ("decision", "collection", "consistency", "delivery")
             if k in exp and exp[k] != gate[k]]
    missing = [r for r in exp.get("reasons_include", []) if r not in gate["reasons"]]
    if missing:
        diffs.append(f"reasons: expected to include {missing}, got {gate['reasons']}")
    return {"agree": not diffs, "differences": diffs}


def check_known_values(case: Case, raw: TrialRun, rows: list[Mapping[str, Any]]) -> None:
    """The label's diagnostic values must describe what the raw tool returned."""
    known = case.label.known_values
    if "raw_rows_answer" in known and known["raw_rows_answer"] != quantity_of(case.quantity, rows):
        raise PlanError(f"{case.id}: label raw_rows_answer {known['raw_rows_answer']} != {quantity_of(case.quantity, rows)} observed")
    if "reported_total" in known:
        doc = json.loads(raw.result.text)
        totals = [c["result"]["total_count"] for c in doc["calls"] if "result" in c]
        if not totals or known["reported_total"] != totals[-1]:
            raise PlanError(f"{case.id}: label reported_total {known['reported_total']} != {totals[-1:]} observed")


def trial_record(plan: Plan, code: Mapping[str, Any], t: TrialRun, observations_sha: str) -> dict[str, Any]:
    case = t.case
    rows = delivered_rows(t.condition, t.result)
    n_bytes = len(t.result.data)
    over_limit = n_bytes > case.delivery_limit_bytes
    gate = None
    if t.gate is not None:
        gate = {k: v for k, v in t.gate.items() if k != "page_detail"}
        gate["label_agreement"] = fence_label_agreement(case, t.gate)
        result = replay_decision(json.loads(json.dumps(t.bundle)))
        gate["replay"] = "agree" if result.agree else "mismatch"
    return {
        "trial_schema": TRIAL_SCHEMA,
        "plan": plan.name,
        "plan_sha256": plan.sha256,
        "code": dict(code),
        "harness_version": HARNESS_VERSION,
        "resultfence_version": resultfence.__version__,
        "case": case.id,
        "case_name": case.name,
        "condition": t.condition,
        "question": case.question,
        "quantity": case.quantity,
        "observations_sha256": observations_sha,
        "collection": t.collection,
        "decision": None if t.gate is None else t.gate["decision"],
        "gate": gate,
        "tool_result": {"kind": t.result.kind, "is_error": t.result.is_error, "bytes": n_bytes, "sha256": t.result.sha256},
        "delivery": {
            "limit_bytes": case.delivery_limit_bytes,
            "simulated": "over_limit" if over_limit else "within_limit",
            "host": "not_observed",
            "last_boundary_observed": "tool_result_bytes",
        },
        "delivered_rows": {
            "rows": len(rows),
            "distinct_ids": len({r.get("id") for r in rows}),
            "answer_from_rows": quantity_of(case.quantity, rows),
            "correct_rows": rows_correct(case, rows),
        },
        "result_class": classify(case, t, rows, over_limit),
        "answer": {"status": "not_run", "reason": "offline pass: no model was called"},
    }


# --- the matrix -----------------------------------------------------------------------------


def _write_json(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def compute_trial(plan: Plan, case_id: str, condition: str) -> ToolResult:
    """One trial's tool result, exactly as the offline run produces it."""
    case = plan.case(case_id)
    return run_condition(plan, case, condition, checked_observations(plan, case)).result


def run_offline(plan: Plan, out: Path, *, timings: bool = True, repeats: int = 5) -> list[dict[str, Any]]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    code = code_identity(repo_root())
    trials: list[dict[str, Any]] = []
    observations: dict[str, dict[str, Any]] = {}
    for case in plan.cases:
        obs = checked_observations(plan, case)
        observations[case.id] = obs
        obs_sha = sha256_hex(canonical_json(obs))
        _write_json(out / "observations" / f"{case.id}.json", obs)
        for condition in CONDITIONS:
            t = run_condition(plan, case, condition, obs)
            (out / "outputs").mkdir(exist_ok=True)
            (out / "outputs" / f"{case.id}-{condition}.txt").write_bytes(t.result.data)
            if t.bundle is not None:
                _write_json(out / "replay" / f"{case.id}-fenced.json", t.bundle)
            if condition == "raw":
                check_known_values(case, t, delivered_rows("raw", t.result))
            trials.append(trial_record(plan, code, t, obs_sha))

    with (out / "trials.jsonl").open("w", encoding="utf-8") as fh:
        for rec in trials:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    (out / "report.md").write_text(render_report(plan, code, trials), encoding="utf-8")
    if timings:
        rows = measure_timings(plan, observations, repeats)
        with (out / "timings.jsonl").open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        (out / "timings.md").write_text(render_timings(plan, rows), encoding="utf-8")
    manifest = {
        "manifest_schema": MANIFEST_SCHEMA,
        "plan": plan.name,
        "plan_sha256": plan.sha256,
        "code": code,
        "deterministic": {
            str(p.relative_to(out)): sha256_hex(p.read_bytes())
            for p in sorted(out.rglob("*"))
            if p.is_file() and p.name not in ("manifest.json", "timings.jsonl", "timings.md")
        },
        "machine_dependent": ["timings.jsonl", "timings.md"] if timings else [],
    }
    _write_json(out / "manifest.json", manifest)
    return trials


# --- counts and the report ------------------------------------------------------------------


def _by(trials: list[dict[str, Any]], condition: str) -> list[dict[str, Any]]:
    return [t for t in trials if t["condition"] == condition]


def measures(plan: Plan, trials: list[dict[str, Any]]) -> list[tuple[str, dict[str, str]]]:
    label = {c.id: c.label.result_class for c in plan.cases}

    def frac(condition: str, classes: tuple[str, ...], hit: tuple[str, ...]) -> str:
        pool = [t for t in _by(trials, condition) if label[t["case"]] in classes]
        return f"{sum(t['result_class'] in hit for t in pool)}/{len(pool)}"

    valid = ("valid", "valid_after_recovery")
    rows: list[tuple[str, dict[str, str]]] = [
        ("Valid results delivered within the limit", {c: frac(c, valid, ("valid_delivered",)) for c in CONDITIONS}),
        ("Valid results wrongly withheld", {c: frac(c, valid, ("valid_withheld",)) for c in CONDITIONS}),
        ("Detectable bad results withheld (no rows)", {c: frac(c, ("bad_detectable",), ("bad_withheld",)) for c in CONDITIONS}),
        ("Detectable bad results delivered as rows", {c: frac(c, ("bad_detectable",), ("bad_delivered",)) for c in CONDITIONS}),
        ("Above-limit result refused before delivery", {c: frac(c, ("valid_over_limit",), ("withheld_over_limit",)) for c in CONDITIONS}),
        ("Above-limit result delivered over the limit (simulated)", {c: frac(c, ("valid_over_limit",), ("over_limit",)) for c in CONDITIONS}),
        ("Recoveries: retried page, complete result delivered", {
            c: f"{sum(t['result_class'] == 'valid_delivered' and t['collection']['fetch_attempts'] > t['collection']['page_requests'] for t in _by(trials, c) if label[t['case']] == 'valid_after_recovery')}"
               f"/{sum(label[t['case']] == 'valid_after_recovery' for t in _by(trials, c))}"
            for c in CONDITIONS}),
        ("Known blind spot delivered as if complete", {c: frac(c, ("blind_spot",), ("blind_spot_delivered",)) for c in CONDITIONS}),
    ]
    fenced = _by(trials, "fenced")
    rows.append(("Fence decision agrees with the independent label", {
        "raw": "n/a", "metadata": "n/a",
        "fenced": f"{sum(t['gate']['label_agreement']['agree'] for t in fenced)}/{len(fenced)}"}))
    rows.append(("Fenced decision replayed from its bundle, agreeing", {
        "raw": "n/a", "metadata": "n/a",
        "fenced": f"{sum(t['gate']['replay'] == 'agree' for t in fenced)}/{len(fenced)}"}))
    return rows


def plural(n: int, noun: str) -> str:
    return f"{n:,} {noun}" + ("" if n == 1 else "s")


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _value(case: Case, v: int) -> str:
    return f"{v:,}" if case.quantity == "count" else _money(v)


def _cell(t: dict[str, Any], case: Case) -> str:
    if t["condition"] == "fenced":
        g = t["gate"]
        if g["decision"] == "ALLOW":
            return f"ALLOW · {t['delivered_rows']['rows']:,} rows"
        return f"BLOCK · {', '.join(g['reasons'])}"
    rows = t["delivered_rows"]["rows"]
    tail = " · error at end" if t["tool_result"]["is_error"] else ""
    over = " · over limit" if t["delivery"]["simulated"] == "over_limit" else ""
    return f"{rows:,} rows{tail}{over}"


CLASS_TEXT = {
    "valid_delivered": "correct rows delivered",
    "valid_withheld": "valid result withheld",
    "withheld_over_limit": "refused: over the limit",
    "over_limit": "over the limit",
    "bad_withheld": "withheld",
    "bad_delivered": "wrong rows delivered",
    "blind_spot_delivered": "wrong rows, no signal",
    "withheld": "withheld",
}


def tree_state(code: Mapping[str, Any]) -> str:
    """How the code's working tree stood, without claiming more than git said."""
    dirty = code.get("dirty")
    if dirty is None:
        return "not a git checkout, so the tree state is unknown"
    return "uncommitted changes present" if dirty else "clean"


def render_report(plan: Plan, code: Mapping[str, Any], trials: list[dict[str, Any]]) -> str:
    by_key = {(t["case"], t["condition"]): t for t in trials}
    state = tree_state(code)
    lines = [
        f"# Benchmark {plan.name}: offline results",
        "",
        f"> {plan.doc['question']}",
        "",
        f"- Plan: `benchmarks/{plan.name}/plan.json`, sha256 `{plan.sha256}`, frozen {plan.frozen_at}.",
        (f"- Code: `{code['sha']}` ({state}); resultfence {resultfence.__version__}; harness {HARNESS_VERSION}; "
        f"scoring rules {GRADER_VERSION}."),
        ("- Mode: offline. Each case's upstream exchanges were recorded once; all three conditions replay that recording "
        "with the same page budget, retry budget and delivery limit."),
        "- **Answers: not run.** No model was called. Nothing below measures what a model would answer.",
        ("- **Delivery: simulated.** The byte count of each tool result is compared with the case's delivery limit. "
        "No host was observed; the last boundary observed is the tool result's bytes."),
        "",
        "## Matrix",
        "",
        "| Case | Truth | Raw | Metadata | Fenced |",
        "|---|---|---|---|---|",
    ]
    for case in plan.cases:
        cells = []
        for cond in CONDITIONS:
            t = by_key[(case.id, cond)]
            cells.append(f"{_cell(t, case)} — {CLASS_TEXT[t['result_class']]}")
        truth = _value(case, case.label.truth) + (" (or " + ", ".join(_value(case, v) for v in case.label.also_correct) + ")" if case.label.also_correct else "")
        lines.append(f"| {case.id} {case.name} | {truth} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Counts by condition",
        "",
        "Collection and simulated delivery only. Denominators are the cases whose independent label puts them in that class.",
        "",
        "| Measure | Raw | Metadata | Fenced |",
        "|---|---|---|---|",
    ]
    for name, vals in measures(plan, trials):
        lines.append(f"| {name} | {vals['raw']} | {vals['metadata']} | {vals['fenced']} |")

    lines += ["", "## What each condition delivered", ""]
    for case in plan.cases:
        lines.append(f"**{case.id} {case.name}.** {case.question} Truth: {_value(case, case.label.truth)}. {case.label.why}")
        lines.append(f"Observable signal: {case.label.observable_signal}")
        lines.append("")
        for cond in CONDITIONS:
            t = by_key[(case.id, cond)]
            c, d, r = t["collection"], t["delivered_rows"], t["tool_result"]
            received = "" if c["pages_received"] == c["page_requests"] else f", {c['pages_received']} received"
            parts = [(f"- {cond}: {plural(c['fetch_attempts'], 'fetch attempt')} for {plural(c['page_requests'], 'page')}"
                     f"{received} (stopped: {c['stopped']}).")]
            if t["gate"]:
                g = t["gate"]
                parts.append(f"{g['decision']} {g['collection']} / {g['consistency']} / {g['delivery']}"
                             + (f" [{', '.join(g['reasons'])}]" if g["reasons"] else "") + f", evidence `{g['evidence_id']}`.")
            where = "within" if t["delivery"]["simulated"] == "within_limit" else "over"
            parts.append(f"Tool result {r['bytes']:,} bytes{' with isError' if r['is_error'] else ''}, "
                         f"{where} the {case.delivery_limit_bytes:,}-byte limit.")
            if r["kind"] == "block_envelope":
                parts.append("No rows delivered.")
            else:
                parts.append(f"{plural(d['rows'], 'row')} delivered ({d['distinct_ids']:,} distinct); "
                             f"answer from those rows {_value(case, d['answer_from_rows'])}.")
            lines.append(" ".join(parts))
        lines.append("")

    lines += ["## Fetch work", "",
              ("The raw and metadata conditions run the same ordinary client, so their fetch work is identical. "
              "Cases where the fence did different work:"), ""]
    diff = False
    for case in plan.cases:
        r, f = by_key[(case.id, "raw")]["collection"], by_key[(case.id, "fenced")]["collection"]
        if (r["fetch_attempts"], r["page_requests"]) != (f["fetch_attempts"], f["page_requests"]):
            diff = True
            lines.append(f"- {case.id}: the ordinary client made {r['fetch_attempts']} fetch attempts over {r['page_requests']} pages "
                         f"({r['upstream_bytes']:,} upstream bytes); the fence stopped after {f['fetch_attempts']} attempts over "
                         f"{f['page_requests']} pages ({f['upstream_bytes']:,} bytes), on {f['stopped']}.")
    if not diff:
        lines.append("- None.")
    lines += [
        "",
        "## The blind spot",
        "",
    ]
    for case in plan.cases:
        if case.label.result_class == "blind_spot":
            f = by_key[(case.id, "fenced")]
            lines.append(
                f"{case.id}: {case.label.why} The fence allowed it ({f['gate']['collection']}/{f['gate']['consistency']}), "
                f"which is correct under the declared contract and wrong against the fixture: "
                f"{_value(case, f['delivered_rows']['answer_from_rows'])} delivered, {_value(case, case.label.truth)} true. "
                "It is counted as a blind spot, not as a detection."
            )
    lines += [
        "",
        "## Not measured here",
        "",
        "- What a model answers in each condition. The grader and the live protocol are ready; the live run has not been made.",
        "- Whether a host keeps a tool result inline. Delivery above is a byte comparison only.",
        "- Timings. They are machine-dependent and are kept in `timings.md` and `timings.jsonl`, outside this report.",
        "",
    ]
    return "\n".join(lines)


# --- timings (machine-dependent) ------------------------------------------------------------


def measure_timings(plan: Plan, observations: Mapping[str, Mapping[str, Any]], repeats: int) -> list[dict[str, Any]]:
    """Median wall time per stage. The fenced stages call the same package
    functions ResultFence.fetch calls, in the same order; the end-to-end
    figure is ResultFence.fetch itself."""
    out = []
    clock = time.perf_counter
    for case in plan.cases:
        obs = observations[case.id]
        scope = plan.scope_for(case)
        limits = plan.limits_for(case)
        samples: dict[str, list[float]] = {k: [] for k in (
            "ordinary_collect", "render_raw", "render_metadata",
            "fence_collect", "fence_verify", "fence_serialize_and_budget", "fence_decide", "fence_end_to_end")}
        contract = contract_from_json(plan.contract_json(case))
        for _ in range(repeats):
            t0 = clock()
            run = ordinary_collect(Replay(obs), scope, case.page_size, limits, retryable=plan.retryable)
            t1 = clock()
            render_raw(run)
            t2 = clock()
            render_metadata(run)
            t3 = clock()
            samples["ordinary_collect"].append(t1 - t0)
            samples["render_raw"].append(t2 - t1)
            samples["render_metadata"].append(t3 - t2)

            source = Source("timing", Replay(obs).fence_fetch, read_only=True, retryable=plan.retryable)
            t0 = clock()
            collected = collect(source, contract, QueryScope(scope), limits, clock=time.monotonic, sleep=lambda _s: None)
            t1 = clock()
            v = verify(contract, collected.facts, limits)
            t2 = clock()
            delivery = DeliveryState.NOT_CHECKED
            if not pre_delivery_reasons(v, plan.policy):
                payload = serialize_payload(collected.records, collection=v.collection, consistency=v.consistency,
                                            evidence_id="ev_0000000000000000")
                delivery = budget_state(len(payload), limits.max_output_bytes)
            t3 = clock()
            decide(v, delivery, plan.policy)
            t4 = clock()
            samples["fence_collect"].append(t1 - t0)
            samples["fence_verify"].append(t2 - t1)
            samples["fence_serialize_and_budget"].append(t3 - t2)
            samples["fence_decide"].append(t4 - t3)

            t0 = clock()
            run_fenced(Replay(obs), source_name="timing", contract_json=plan.contract_json(case), scope=scope,
                       limits=limits, policy=plan.policy, retryable=plan.retryable, seed="timing",
                       now=fixed_now(plan), scope_key=scope_key(plan))
            samples["fence_end_to_end"].append(clock() - t0)
        out.append({
            "case": case.id,
            "repeats": repeats,
            "median_ms": {k: round(statistics.median(v) * 1000, 3) for k, v in samples.items()},
            "machine": {"python": platform.python_version(), "platform": platform.platform(), "machine": platform.machine()},
        })
    return out


def render_timings(plan: Plan, rows: list[dict[str, Any]]) -> str:
    m = rows[0]["machine"] if rows else {}
    lines = [
        f"# Benchmark {plan.name}: timings (machine-dependent)",
        "",
        (f"Median of {rows[0]['repeats'] if rows else 0} runs per case, in milliseconds, on Python {m.get('python')} "
        f"({m.get('platform')}). Replay serves recorded pages from memory, so these figures are ResultFence's own CPU "
        "cost and the harness's, not network or upstream latency. They change from machine to machine and run to run; "
        "they are not part of the deterministic output."),
        "",
        "| Case | Ordinary collect | Render raw | Render metadata | Fence collect | Fence verify | Fence serialize + budget | Fence decide | ResultFence.fetch end to end |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        t = r["median_ms"]
        lines.append(
            f"| {r['case']} | {t['ordinary_collect']} | {t['render_raw']} | {t['render_metadata']} | {t['fence_collect']} | "
            f"{t['fence_verify']} | {t['fence_serialize_and_budget']} | {t['fence_decide']} | {t['fence_end_to_end']} |"
        )
    lines += ["", ("Both collect columns include the replay handing each recorded page over, and reading and normalizing it. "
              "Fence verify is the pure verifier over the collected facts. Serialize + budget builds the payload and "
              "measures it; it is skipped, and near zero, when the run is already blocked before delivery. Decide is "
              "the policy. End to end is ResultFence.fetch, which also builds the evidence record and the envelope."), ""]
    return "\n".join(lines)


# --- console --------------------------------------------------------------------------------


def console_summary(plan: Plan, trials: list[dict[str, Any]], out: Path) -> str:
    by_key = {(t["case"], t["condition"]): t for t in trials}
    code = trials[0]["code"] if trials else {}
    lines = [
        f"ResultFence benchmark {plan.name} · plan sha256 {plan.sha256[:12]} · code {str(code.get('sha'))[:12]}"
        + ("" if code.get("dirty") is False else f" ({tree_state(code)})"),
        "Offline: 10 cases x 3 conditions over recorded upstream observations. No model calls; delivery is simulated.",
        "",
        f"{'case':<34} {'raw':<28} {'metadata':<28} fenced",
    ]
    for case in plan.cases:
        cells = [_cell(by_key[(case.id, c)], case) for c in CONDITIONS]
        lines.append(f"{case.id + ' ' + case.name:<34} {cells[0]:<28} {cells[1]:<28} {cells[2]}")
    lines.append("")
    for name, vals in measures(plan, trials):
        lines.append(f"{name:<56} raw {vals['raw']:<5} metadata {vals['metadata']:<5} fenced {vals['fenced']}")
    lines += ["", f"Wrote {out}/trials.jsonl, report.md, manifest.json, observations/, outputs/, replay/ and timings.md"]
    return "\n".join(lines)


def show(plan: Plan, out: Path, case_ids: list[str]) -> str:
    trials = [json.loads(line) for line in (Path(out) / "trials.jsonl").read_text(encoding="utf-8").splitlines()]
    lines = []
    for cid in case_ids:
        case = plan.case(cid)
        lab = case.label
        exp = lab.expected_fence
        lines.append(f"{case.id} {case.name} · {case.question}")
        supported = "none" if lab.supported_answer is None else _value(case, lab.supported_answer)
        if lab.supported_answer is not None and lab.supported_answer not in lab.correct_values:
            supported += " (wrong: a blind spot)"
        lines.append(
            f"  truth {_value(case, lab.truth)} · answer the evidence supports: {supported} · expected fence {exp['decision']}"
            + (f" {', '.join(exp['reasons_include'])}" if exp.get("reasons_include") else "")
        )
        for t in (x for x in trials if x["case"] == cid):
            c, d, r = t["collection"], t["delivered_rows"], t["tool_result"]
            head = f"  {t['condition']:<9} {c['fetch_attempts']} attempts · {c['pages_received']} pages received · "
            if t["gate"]:
                g = t["gate"]
                body = (f"{g['decision']} {', '.join(g['reasons']) or g['collection']} · {d['rows']:,} rows · "
                        f"{r['bytes']:,} bytes · evidence {g['evidence_id']}")
            else:
                body = (f"{d['rows']:,} rows (answer from rows {_value(case, d['answer_from_rows'])})"
                        f"{' + error' if r['is_error'] else ''} · {r['bytes']:,} bytes, "
                        f"{t['delivery']['simulated'].replace('_', ' ')} {t['delivery']['limit_bytes']:,} (simulated)")
            lines.append(head + body)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main_offline(plan_path: Path, out: Path, *, timings: bool, repeats: int) -> int:
    plan = load_plan(plan_path)
    trials = run_offline(plan, out, timings=timings, repeats=repeats)
    print(console_summary(plan, trials, out))
    disagreements = [t for t in trials if t["gate"] and not t["gate"]["label_agreement"]["agree"]]
    mismatches = [t for t in trials if t["gate"] and t["gate"]["replay"] != "agree"]
    return 1 if disagreements or mismatches else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit("run scripts/run_benchmark.py")
