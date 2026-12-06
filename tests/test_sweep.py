"""Seeded generative sweep. See tests/sweep.py for the classes."""

from collections import Counter

import pytest

from sweep import MUTATIONS, run_sweep, table

CASES = 30


@pytest.fixture(scope="module")
def tally() -> Counter:
    return run_sweep(cases_per_mutation=CASES)


def test_no_false_allows_or_false_blocks(tally):
    bad = {k: v for k, v in tally.items() if k[2] in ("false_allow", "false_block")}
    assert not bad, "\n" + table(tally)


def test_every_detectable_class_decides_as_authored(tally):
    for family, mutations in MUTATIONS.items():
        for name in mutations:
            total = sum(v for (f, m, _), v in tally.items() if (f, m) == (family, name))
            assert total == CASES


def test_blind_spots_are_counted_not_passed(tally):
    blind = {(f, m): v for (f, m, c), v in tally.items() if c == "blind_spot"}
    assert blind == {
        ("cursor", "silent_omission"): CASES,
        ("cursor", "silent_truncation_no_total"): CASES,
        ("offset", "silent_omission"): CASES,
        ("link", "short_middle_page"): CASES,
        ("link", "link_lost_first"): CASES,
        ("link", "silent_truncation_no_last"): CASES,
    }
