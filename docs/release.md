# Release candidate: 0.1.0rc1

Nothing is released yet. This page lists what has to be true before the first release, what has been checked, and how a second engineer can try the quickstart.

## Gates

| Gate | Status |
|---|---|
| The MCP integration is on `main` (PR #4) | Done: merged on 2026-12-08 as `327ad5a` |
| The benchmark and this release prep are on `main` | Benchmark: merged as PR #5 on 2026-12-11. Release prep: PR #6 merged into the benchmark branch instead of `main`, so a follow-up PR from `release-candidate` brings it to `main`. |
| CI passes on GitHub (`.github/workflows/ci.yml`) | Passed on 2026-12-10 for both PRs, with the same test counts as the Linux check below, and on `main` after PR #5 merged. Run it again on `main` once the release prep merges. |
| A cold start from a fresh clone follows the README | Done by Claude Code on the maintainer's Mac (see below), not by a second engineer |
| The sdist's own tests and benchmark pass outside git | Done |
| Package metadata passes `twine check --strict` | Done |
| The name `resultfence` is free | Free on PyPI and TestPyPI on 2026-12-07 (both returned HTTP 404). Not reserved. |
| A second engineer tries the quickstart | Not done. Use the trial below. |
| A Claude Code run against the installed wheel | Not run. It needs an approved model and spend cap. |

The live benchmark is not a release gate. Until it runs, the README and [benchmark.md](benchmark.md) must keep saying it was not run.

## Cold start, 2026-12-07

This was run from a fresh `git clone` of commit `f2b6a3c` into an empty directory. It used a new venv on Python 3.10.11, with pip 23.0.1 and no `uv` on PATH for the wheel check. Every command was copied from the README.

| Command | README says | Got |
|---|---|---|
| `pip install -e '.[test]'` | installs | installed |
| `resultfence demo --scenario healthy`, `empty` | exit 0 | 0, 0 |
| `resultfence demo --scenario page-failure`, `over-budget` | exit 3 | 3, 3 |
| `resultfence github --fixture markupsafe-tags` | exit 0 | 0 |
| `resultfence github --fixture microsoft-search-cap` | exit 3 | 3 |
| `--evidence`, `--bundle`, then `resultfence replay-decision` | bundle replays | exit 0, AGREE |
| `--json` | machine-readable | parses as JSON |
| `resultfence mcp demo` without the extra | install hint | exit 1, hint shown |
| `pip install -e '.[test,mcp]'`, then `mcp demo` for `page-failure`, `healthy` and `small` | 3, 0, 0 | 3, 0, 0 |
| `python -m pytest` | passes | 493 passed |
| `python tests/sweep.py` | 0 false allows, 0 false blocks | as stated, with 180 blind spots |
| `python scripts/run_benchmark.py ...` | exit 0 | 0 |
| `scripts/check_wheel.sh` without `uv` | passes | passed, through the `pip wheel` fallback |

From the unpacked sdist, outside any git checkout, the tests and the benchmark also passed. This step found one bug. The benchmark report called the code tree "clean" when it could not ask git. It now says the tree state is unknown.

The metadata check found and fixed four problems:
- The License field held the whole license text. It is now the SPDX expression `MIT`, with the license file in the wheel.
- There were no project URLs.
- There were no per-version Python classifiers. The ones listed now (3.10 to 3.14) are the versions the full suite passed on.
- The sdist left out CHANGELOG.md.

The README's links to PROJECT.md, LICENSE and docs/benchmark.md were relative, which breaks them on PyPI. They now point at `main` on GitHub, so `docs/benchmark.md` resolves only after the benchmark is merged.

## Linux check before the first CI run, 2026-12-10

Before the workflow first ran on GitHub, each of its jobs was run on the maintainer's Mac in the official `python:3.x-slim` Linux images under Podman, as a non-root user, at commit `a22055b`. The containers were arm64, except Python 3.13, whose image was amd64 and ran under emulation. GitHub's runners are amd64.

| Job | Result |
|---|---|
| tests, Python 3.10 to 3.14, `.[test]` | 449 passed, 7 skipped, on each version |
| tests, Python 3.10 to 3.14, `.[test,mcp]` | 496 passed, on each version |
| benchmark: two `--no-timings` runs, then `diff -r` | Identical (53 files). The C01 and C04 replays agree. The live plan was written and marked NOT RUN. |
| wheel: `RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh python` | Passed |

This found one problem, in a test. The HTTP timeout test's server thread wrote a late reply to a socket the client had already closed. On Linux this printed a `BrokenPipeError` traceback, sometimes after pytest's summary, though the test passed. The handler now expects the hangup.

This check did not cover the `actions/checkout` and `actions/setup-python` steps or GitHub's runner image. The first runs on GitHub did, and every job passed.

## Second-engineer trial

Ask someone who has not worked on ResultFence to do this on their own machine. It needs no keys and no network beyond package downloads.

1. Clone the repository and follow only the README's Quickstart. Do not read the source first.
2. Run the Development section's commands.
3. Record:
   - OS, Python version and pip version
   - every command whose exit code or output differed from what the README says, with the output
   - the first point where they had to guess what to do next
   - how long it took to see the first ALLOW and the first BLOCK, and whether they could say why the BLOCK happened
4. Report the findings as an issue on the repository. Fix the README or the code before the release, not after.

## Cutting the release

Do this only after the gates above are met and publishing is approved.

1. On a branch from `main`:
   - Set `version = "0.1.0rc1"` in `pyproject.toml`.
   - Rename CHANGELOG's "Unreleased" heading to `0.1.0rc1 (date)`.
   - Update the README status line.
2. Wait for CI to pass, then merge.
3. Build from the merged commit with `uv build`, then run `twine check --strict dist/*` and `scripts/check_wheel.sh`.
4. Upload to TestPyPI. Install from there into a fresh venv, then run the Quickstart against the installed package.
5. Upload to PyPI, tag `v0.1.0rc1` on the merged commit, and write release notes from the CHANGELOG.
6. Keep the README's limits: synthetic data, pre-release, not production-ready, delivery observed only where stated, and the live benchmark not run.
