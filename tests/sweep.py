"""Generative sweep over valid and corrupted page sequences.

Every mutation class carries a hand-written expected decision (from the spec,
not from the verifier). Each generated case is scored against ground truth:

  correct_allow  ALLOW and the delivered records equal ground truth
  correct_block  BLOCK where the class expects BLOCK
  blind_spot     ALLOW of a self-consistent fault the contract cannot detect;
                 the delivered records differ from ground truth
  false_allow    ALLOW where BLOCK was expected, or a wrong release that is
                 not a declared blind spot
  false_block    BLOCK where ALLOW was expected

Run ``python tests/sweep.py`` for the table.
"""

from __future__ import annotations

import random
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Callable

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "src")]

from helpers import cursor_pages, make_items, offset_pages, run_fence  # noqa: E402
from resultfence import Allowed, CursorContract, Limits, OffsetContract, TransientFetchError  # noqa: E402

LIMITS = Limits(max_pages=500, max_records=100_000, retry_delay_seconds=0)
CLASSES = ("correct_allow", "correct_block", "blind_spot", "false_allow", "false_block")


@dataclass
class Case:
    pages: list[Any]
    truth: list[str]
    contract: Any
    expect: str
    blind: bool = False
    failures: dict[int, list[Any]] = field(default_factory=dict)


class NotApplicable(Exception):
    pass


def _need(condition: bool) -> None:
    if not condition:
        raise NotApplicable


# --- cursor family ---------------------------------------------------------

CURSOR_FULL = CursorContract(
    name="sweep.cursor",
    total_field="total_count",
    snapshot_field="snapshot",
    incomplete_field="incomplete_results",
)
CURSOR_BARE = CursorContract(name="sweep.cursor-bare")


def _cursor_base(rng: random.Random) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    n, ps = rng.randint(0, 60), rng.randint(1, 15)
    items = make_items(n)
    return items, cursor_pages(n, ps, incomplete=False, items=items), ps


def _ids(items: list[dict[str, Any]]) -> list[str]:
    return [i["id"] for i in items]


def c_valid(rng):
    items, pages, _ = _cursor_base(rng)
    return Case(pages, _ids(items), CURSOR_FULL, "ALLOW")


def c_valid_no_total(rng):
    n, ps = rng.randint(0, 60), rng.randint(1, 15)
    items = make_items(n)
    return Case(cursor_pages(n, ps, total=False, snapshot=None, items=items), _ids(items), CURSOR_BARE, "ALLOW")


def c_transient_then_ok(rng):
    items, pages, _ = _cursor_base(rng)
    return Case(pages, _ids(items), CURSOR_FULL, "ALLOW", failures={rng.randint(1, len(pages)): [TransientFetchError()]})


def c_snapshot_missing(rng):
    items, pages, _ = _cursor_base(rng)
    del rng.choice(pages)["snapshot"]
    return Case(pages, _ids(items), CURSOR_FULL, "ALLOW")  # unknown consistency, data complete


def c_fetch_fail(rng):
    items, pages, _ = _cursor_base(rng)
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK", failures={rng.randint(1, len(pages)): [TransientFetchError()] * 3})


def c_has_more_missing(rng):
    items, pages, _ = _cursor_base(rng)
    del rng.choice(pages)["has_more"]
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_has_more_malformed(rng):
    items, pages, _ = _cursor_base(rng)
    rng.choice(pages)["has_more"] = rng.choice(["false", "true", 0, 1, None, []])
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_cursor_missing(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(pages) >= 2)
    page = pages[rng.randint(0, len(pages) - 2)]
    if rng.random() < 0.5:
        del page["next_cursor"]
    else:
        page["next_cursor"] = rng.choice([None, "", 42])
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_cursor_repeated(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(pages) >= 3)
    i = rng.randint(2, len(pages) - 1)  # 1-based, not last, not first
    pages[i - 1]["next_cursor"] = f"cur_{rng.randint(2, i)}"  # a cursor already requested
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_terminal_with_cursor(rng):
    items, pages, _ = _cursor_base(rng)
    pages[-1]["next_cursor"] = "cur_zzz"
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_empty_page_with_more(rng):
    items, pages, _ = _cursor_base(rng)
    n = len(items)
    empty = {"data": [], "has_more": True, "next_cursor": "cur_empty", "total_count": n, "snapshot": "snap-A", "incomplete_results": False}
    pages.insert(rng.randint(0, len(pages) - 1), empty)
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_duplicate_key(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(items) >= 1)
    rng.choice(pages)["data"].append(dict(rng.choice(items)))
    for p in pages:
        p["total_count"] = len(items) + 1  # self-consistent row count
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_invalid_key(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(items) >= 1)
    record = rng.choice([r for p in pages for r in p["data"]])
    if rng.random() < 0.3:
        del record["id"]
    else:
        record["id"] = rng.choice([None, "", "  ", 5, True])
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_total_off(rng):
    items, pages, _ = _cursor_base(rng)
    delta = rng.choice([1, -1]) if items else 1
    for p in pages:
        p["total_count"] = len(items) + delta
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_total_changes(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(pages) >= 2)
    pages[rng.randint(1, len(pages) - 1)]["total_count"] += 1
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_page_skipped(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(pages) >= 2)
    del pages[rng.randint(0, len(pages) - 2)]  # totals still claim every record
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_early_terminal(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(pages) >= 2)
    pages = pages[: rng.randint(1, len(pages) - 1)]
    pages[-1].update(has_more=False, next_cursor=None)
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_snapshot_changes(rng):
    items, pages, _ = _cursor_base(rng)
    _need(len(pages) >= 2)
    for p in pages[rng.randint(1, len(pages) - 1) :]:
        p["snapshot"] = "snap-B"
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_incomplete_flag(rng):
    items, pages, _ = _cursor_base(rng)
    rng.choice(pages)["incomplete_results"] = True
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_invalid_json(rng):
    items, pages, _ = _cursor_base(rng)
    pages[rng.randint(0, len(pages) - 1)] = rng.choice([b'{"data": [', b"\xff\xfe", b"[]", b'{"data": 3}'])
    return Case(pages, _ids(items), CURSOR_FULL, "BLOCK")


def c_silent_omission(rng):
    """Source drops a record and reports a consistent total. Undetectable."""
    n, ps = rng.randint(1, 60), rng.randint(1, 15)
    items = make_items(n)
    drop = rng.randrange(n)
    kept = items[:drop] + items[drop + 1 :]
    return Case(cursor_pages(n - 1, ps, incomplete=False, items=kept), _ids(items), CURSOR_FULL, "ALLOW", blind=True)


def c_silent_truncation_no_total(rng):
    """No total in the contract; the source ends early with a clean terminal
    page. Undetectable under exhaustion."""
    n, ps = rng.randint(2, 60), rng.randint(1, 15)
    items = make_items(n)
    kept = items[: rng.randint(1, n - 1)]
    pages = cursor_pages(len(kept), ps, total=False, snapshot=None, items=kept)
    return Case(pages, _ids(items), CURSOR_BARE, "ALLOW", blind=True)


# --- offset family ---------------------------------------------------------


def _offset_contract(ps: int, exact: bool = False) -> OffsetContract:
    return OffsetContract(
        name="sweep.offset",
        page_size=ps,
        returned_offset_field="offset",
        total_exact_field="total_exact" if exact else None,
    )


def _offset_base(rng):
    n, ps = rng.randint(0, 60), rng.randint(1, 15)
    items = make_items(n)
    return items, offset_pages(n, ps, items=items), ps


def o_valid(rng):
    items, pages, ps = _offset_base(rng)
    return Case(pages, _ids(items), _offset_contract(ps), "ALLOW")


def o_fetch_fail(rng):
    items, pages, ps = _offset_base(rng)
    return Case(pages, _ids(items), _offset_contract(ps), "BLOCK", failures={rng.randint(1, len(pages)): [TransientFetchError()] * 3})


def o_gap(rng):
    items, pages, ps = _offset_base(rng)
    _need(len(pages) >= 2)
    pages[rng.randint(1, len(pages) - 1)]["offset"] += rng.randint(1, 3)
    return Case(pages, _ids(items), _offset_contract(ps), "BLOCK")


def o_not_advancing(rng):
    items, pages, ps = _offset_base(rng)
    _need(len(pages) >= 2)
    k = rng.randint(1, len(pages) - 1)
    pages[k] = dict(pages[k - 1])
    return Case(pages, _ids(items), _offset_contract(ps), "BLOCK")


def o_total_changes(rng):
    items, pages, ps = _offset_base(rng)
    _need(len(pages) >= 2)
    pages[rng.randint(1, len(pages) - 1)]["total"] += rng.choice([1, -1]) if items else 1
    return Case(pages, _ids(items), _offset_contract(ps), "BLOCK")


def o_approx_total(rng):
    n, ps = rng.randint(0, 60), rng.randint(1, 15)
    items = make_items(n)
    pages = offset_pages(n, ps, exact=True, items=items)
    rng.choice(pages)["total_exact"] = rng.choice([False, None, "yes"])
    return Case(pages, _ids(items), _offset_contract(ps, exact=True), "BLOCK")


def o_duplicate_key(rng):
    items, pages, ps = _offset_base(rng)
    _need(len(items) >= 2)
    rows = [r for p in pages for r in p["items"]]
    a, b = rng.sample(rows, 2)
    b["id"] = a["id"]
    return Case(pages, _ids(items), _offset_contract(ps), "BLOCK")


def o_empty_early(rng):
    items, pages, ps = _offset_base(rng)
    _need(len(items) >= 1)
    pages[rng.randint(0, len(pages) - 1)]["items"] = []
    return Case(pages, _ids(items), _offset_contract(ps), "BLOCK")


def o_silent_omission(rng):
    n, ps = rng.randint(1, 60), rng.randint(1, 15)
    items = make_items(n)
    drop = rng.randrange(n)
    kept = items[:drop] + items[drop + 1 :]
    return Case(offset_pages(n - 1, ps, items=kept), _ids(items), _offset_contract(ps), "ALLOW", blind=True)


MUTATIONS: dict[str, dict[str, Callable[[random.Random], Case]]] = {
    "cursor": {
        "valid": c_valid,
        "valid_no_total": c_valid_no_total,
        "transient_then_ok": c_transient_then_ok,
        "snapshot_missing": c_snapshot_missing,
        "fetch_fail": c_fetch_fail,
        "has_more_missing": c_has_more_missing,
        "has_more_malformed": c_has_more_malformed,
        "cursor_missing": c_cursor_missing,
        "cursor_repeated": c_cursor_repeated,
        "terminal_with_cursor": c_terminal_with_cursor,
        "empty_page_with_more": c_empty_page_with_more,
        "duplicate_key": c_duplicate_key,
        "invalid_key": c_invalid_key,
        "total_off": c_total_off,
        "total_changes": c_total_changes,
        "page_skipped": c_page_skipped,
        "early_terminal": c_early_terminal,
        "snapshot_changes": c_snapshot_changes,
        "incomplete_flag": c_incomplete_flag,
        "invalid_body": c_invalid_json,
        "silent_omission": c_silent_omission,
        "silent_truncation_no_total": c_silent_truncation_no_total,
    },
    "offset": {
        "valid": o_valid,
        "fetch_fail": o_fetch_fail,
        "gap": o_gap,
        "not_advancing": o_not_advancing,
        "total_changes": o_total_changes,
        "approx_total": o_approx_total,
        "duplicate_key": o_duplicate_key,
        "empty_early": o_empty_early,
        "silent_omission": o_silent_omission,
    },
}


def classify(case: Case, outcome: Any) -> str:
    if not isinstance(outcome, Allowed):
        return "correct_block" if case.expect == "BLOCK" else "false_block"
    if case.expect == "BLOCK":
        return "false_allow"
    delivered = [r["id"] for r in outcome.records()]
    if sorted(delivered) == sorted(case.truth):
        return "correct_allow"
    return "blind_spot" if case.blind else "false_allow"


def run_sweep(cases_per_mutation: int = 30, seed: int = 20261205) -> Counter:
    rng = random.Random(seed)
    tally: Counter = Counter()
    for family, mutations in MUTATIONS.items():
        for name, make in mutations.items():
            made = 0
            while made < cases_per_mutation:
                try:
                    case = make(rng)
                except NotApplicable:
                    continue
                outcome, _, _ = run_fence(case.pages, contract=case.contract, limits=LIMITS, failures=case.failures)
                tally[(family, name, classify(case, outcome))] += 1
                made += 1
    return tally


def table(tally: Counter) -> str:
    rows = sorted({(f, m) for f, m, _ in tally}, key=lambda r: (r[0], list(MUTATIONS[r[0]]).index(r[1])))
    head = f"{'family':<7} {'class':<27}" + "".join(f"{c:>15}" for c in CLASSES)
    lines = [head, "-" * len(head)]
    for f, m in rows:
        lines.append(f"{f:<7} {m:<27}" + "".join(f"{tally[(f, m, c)]:>15}" for c in CLASSES))
    totals = Counter()
    for (_, _, c), n in tally.items():
        totals[c] += n
    lines.append("-" * len(head))
    lines.append(f"{'total':<35}" + "".join(f"{totals[c]:>15}" for c in CLASSES))
    return "\n".join(lines)


if __name__ == "__main__":
    print(table(run_sweep()))
