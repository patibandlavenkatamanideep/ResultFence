# Release candidates: 0.1.0rc1 to 0.1.0rc3

This page lists what had to be true before each release candidate, what was checked, how it is released, and what is left to validate after it. A file cannot hold the hash of the package it ships in, so the hashes, the uploads and the tag are recorded here after each release, and in the GitHub release.

## 0.1.0rc3

0.1.0rc3 publishes what changed after 0.1.0rc2, none of it in the package's code: the rewritten README and its new docs pages, the live benchmark's results ([benchmark.md](benchmark.md#live-results-2026-12-31-claude-sonnet-55)), and CI on Windows and on Python 3.15. The one change to the installed package's metadata is the Python 3.15 classifier. On PyPI, 0.1.0rc2's README still says the live comparison has not run.

| Gate | Status |
|---|---|
| The changes are on `main` | PRs #14 to #20 are merged. The README rewrite, [PR #21](https://github.com/patibandlavenkatamanideep/ResultFence/pull/21), must merge before this release PR. |
| CI passes on `main` | Passed at `bfdb188`: 22 of 22 jobs ([run 53014503562](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/53014503562)). 563 tests pass with the MCP SDK and 501 without it, on Python 3.10 to 3.15; on Windows, 556 and 494. |
| The package code is unchanged since 0.1.0rc2 | Checked: against `v0.1.0rc2`, nothing under `src/` changes except `__version__`, and `pyproject.toml` changes only the version and one added classifier. |
| The release PR sets the version and dates the CHANGELOG | This PR |
| The files are built twice, byte-identical, and checked as for 0.1.0rc2 | To do, on this PR's head commit once its CI passes |
| Count-only with a model or a host application such as Claude Code | **Not done.** No model calls are planned for this release. |
| Independent user trial, and Windows by a person | **Not done.** The live benchmark ran once, with one model, before this release. |

## 0.1.0rc2

0.1.0rc2 adds opt-in count-only delivery ([PR #11](https://github.com/patibandlavenkatamanideep/ResultFence/pull/11)). The package's other changes since 0.1.0rc1 support it: evidence records and replay report the delivery mode, and `mcp serve` adds a sentence to its instructions when a mapping has a count-only tool.

| Gate | Status |
|---|---|
| Count-only delivery is on `main` | Done: PR #11, merged on 2026-12-19 |
| CI passes on `main` | Passed at `515458d`: 12 of 12 jobs ([run 50455243810](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/50455243810)). Passed again, 12 of 12, on the merged release commit `5b53e0a` ([run 51139940888](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/51139940888)). 561 tests pass with the MCP SDK and 499 without it, on Python 3.10 to 3.14. |
| The release PR sets the version and dates the CHANGELOG | Done: [PR #12](https://github.com/patibandlavenkatamanideep/ResultFence/pull/12), merged on 2026-12-22. All 24 checks passed on its head commit, `5c98cf9`. |
| The files are built twice, byte-identical, and checked as for 0.1.0rc1 | Done. See the [0.1.0rc2 release record](#010rc2-release-record). |
| Count-only works from the installed files | Done with the built files: from Python on the packaged GitHub fixtures, and over stdio, with `resultfence mcp serve` fencing the synthetic billing upstream and the MCP Python SDK as the host. The host must get the count and nothing from the upstream, `count: 0` for an empty account, and the BLOCK envelope for a failed page. Passed again after installing from TestPyPI and from PyPI. |
| Count-only with a model or a host application such as Claude Code | **Not done.** No model calls are planned for this release. |
| Independent user trial, live benchmark, Windows | **Not done at release**, as for 0.1.0rc1. Since then, the live benchmark has run once, on 2026-12-31, with one model ([results](benchmark.md#live-results-2026-12-31-claude-sonnet-55)), and CI on `main` runs on Windows, though no person has used ResultFence there. The independent user trial is still not done. |

It was released on 2026-12-27 by the steps in [Cutting the release](#cutting-the-release), with `0.1.0rc2` and the tag `v0.1.0rc2`. The [0.1.0rc2 release record](#010rc2-release-record) has the links.

## 0.1.0rc2 release record

The release commit is [`5b53e0a`](https://github.com/patibandlavenkatamanideep/ResultFence/commit/5b53e0a06a0c3e5b03a225137b39e7da9df451c7), which merged PR #12 on 2026-12-22. Its tree is `8e26641a73199d3055d57840fcd9fe0dfe17f346`. CI passed there, 12 of 12 jobs ([run 51139940888](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/51139940888)).

| File | Bytes | SHA-256 |
|---|---|---|
| `resultfence-0.1.0rc2-py3-none-any.whl` | 100,060 | `384c4ed7b0cbb1a1fe6738da3814412ba9a1124a0f884a63a066b9ad5dbee89e` |
| `resultfence-0.1.0rc2.tar.gz` | 215,341 | `697b8725e8bab69f01a45a20df33d3b39a1a1bb6aa669be52f5f8ef6938b2df3` |

- **Builds:** `uv build` with hatchling pinned to 1.33.0, from two separate clones of the release PR's head commit, `5c98cf9`, which has the same tree. The two builds were byte-identical. A rebuild from two fresh clones of `5b53e0a` gave the same hashes.
- **Checks on these files:** `twine check --strict` and `RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh` passed. The wheel was installed into fresh venvs on Python 3.14 and 3.10, and the sdist into another. The Quickstart demos gave the README's exit codes from each install, and again without network access. Unpacked outside git, the sdist's own tests (561 passed) and benchmark passed.
- **Count-only from these files:** on Python 3.14 and 3.10, from Python on the packaged GitHub fixtures, and over stdio with `resultfence mcp serve` and the MCP Python SDK as the host. The stdio check passed again without network access.

| Where | Status |
|---|---|
| TestPyPI | Published. Uploaded on 2026-12-27 at 04:12 UTC: [test.pypi.org/project/resultfence/0.1.0rc2](https://test.pypi.org/project/resultfence/0.1.0rc2/). TestPyPI serves the hashes above. Installed from TestPyPI into a fresh Python 3.14 venv, every file matched the wheel, and each demo gave the exit code the README states. With the MCP SDK added, both count-only checks passed. |
| PyPI | Published. Uploaded on 2026-12-27 at 07:23 UTC: [pypi.org/project/resultfence/0.1.0rc2](https://pypi.org/project/resultfence/0.1.0rc2/). PyPI serves the hashes above. Installed from PyPI into a fresh Python 3.14 venv, every file matched the wheel, and each demo gave the exit code the README states, before and after installing the `mcp` extra. With the extra, both count-only checks passed. |
| Tag `v0.1.0rc2` | Created on 2026-12-27. An annotated tag on `5b53e0a`: [v0.1.0rc2](https://github.com/patibandlavenkatamanideep/ResultFence/tree/v0.1.0rc2). |
| GitHub release | Published on 2026-12-27 at 07:25 UTC, marked as a pre-release: [ResultFence 0.1.0rc2 (release candidate)](https://github.com/patibandlavenkatamanideep/ResultFence/releases/tag/v0.1.0rc2). It carries both files and `SHA256SUMS`, which match the hashes above. |

## 0.1.0rc1 release record

The release commit is [`806afdc`](https://github.com/patibandlavenkatamanideep/ResultFence/commit/806afdcf1c1b4e97c79887a780fa863cabe7ce19), which merged PR #9 on 2026-12-14. Its tree is `16b630039fbc4378acc1e054f33776a2c1e240a2`. CI passed there, 12 of 12 jobs ([run 49311403668](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/49311403668)).

| File | Bytes | SHA-256 |
|---|---|---|
| `resultfence-0.1.0rc1-py3-none-any.whl` | 96,749 | `1ef62338a0a7c0b98143b6c447bc46166b0bf47012c89ef3fe50b7d32cf3a8da` |
| `resultfence-0.1.0rc1.tar.gz` | 201,661 | `0db9104b31f1ef8dc7f3f34df96b7c2fc1abb77bd7f3b58876af4c934b51fa51` |

- **Builds:** `uv build` with hatchling pinned to 1.33.0, from two separate clones of the release PR's head commit, `e4210ca`, which has the same tree. The two builds were byte-identical. A rebuild from `806afdc` gave the same hashes.
- **Checks on these files:** `twine check --strict` and `RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh` passed. The wheel was installed into fresh venvs on Python 3.14 and 3.10, and the sdist into another. The Quickstart demos gave the README's exit codes from each install, and again without network access. Unpacked outside git, the sdist's own tests (496 passed) and benchmark passed.

| Where | Status |
|---|---|
| TestPyPI | Published. Uploaded on 2026-12-14 at 17:50 UTC: [test.pypi.org/project/resultfence/0.1.0rc1](https://test.pypi.org/project/resultfence/0.1.0rc1/). TestPyPI serves the hashes above. Installed from TestPyPI into a fresh venv, every file matched the wheel, and each demo gave the exit code the README states. |
| PyPI | Published. Uploaded on 2026-12-18 at 17:21 UTC: [pypi.org/project/resultfence/0.1.0rc1](https://pypi.org/project/resultfence/0.1.0rc1/). PyPI serves the hashes above. Installed from PyPI into a fresh Python 3.14 venv, every file matched the wheel, and each demo gave the exit code the README states, before and after installing the `mcp` extra. |
| Tag `v0.1.0rc1` | Created on 2026-12-18. An annotated tag on `806afdc`: [v0.1.0rc1](https://github.com/patibandlavenkatamanideep/ResultFence/tree/v0.1.0rc1). |
| GitHub release | Published on 2026-12-18 at 17:32 UTC, marked as a pre-release: [ResultFence 0.1.0rc1 (release candidate)](https://github.com/patibandlavenkatamanideep/ResultFence/releases/tag/v0.1.0rc1). It carries both files and `SHA256SUMS`, which match the hashes above. |

## 0.1.0rc1 gates

| Gate | Status |
|---|---|
| The MCP integration is on `main` (PR #4) | Done: merged on 2026-12-08 as `327ad5a` |
| The benchmark and the release prep are on `main` | Done. Benchmark: PR #5, merged on 2026-12-11. Release prep: PR #7, merged on 2026-12-11 as `5faa0d3`. |
| CI passes on GitHub (`.github/workflows/ci.yml`) | Passed on `main` at `5faa0d3`: 12 of 12 jobs ([run 48793886921](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/48793886921)), and on the preparation PR (#8). Passed again, 12 of 12, on the release PR's head `e4210ca` and on the merged release commit `806afdc` ([run 49311403668](https://github.com/patibandlavenkatamanideep/ResultFence/actions/runs/49311403668)). |
| The installed wheel is qualified | Done at `5faa0d3` on 2026-12-11 (see below) |
| A Claude Code run against the installed wheel | Passed on 2026-12-12, in one session (see below) |
| No credential file is tracked or would be packaged | Done on 2026-12-14 (see below) |
| A cold start from a fresh clone follows the README | The corrected Quickstart was run on macOS and Linux on 2026-12-14 (see below). These were maintainer runs, not independent ones. The Windows commands were not run. |
| The sdist's own tests and benchmark pass outside git | Done on 2026-12-07 |
| Package metadata passes `twine check --strict` | Done, and again at `5faa0d3` |
| The name `resultfence` is free | Free on PyPI and TestPyPI on 2026-12-14 (both returned HTTP 404). Not reserved. |
| The version is `0.1.0rc1` | Set in `pyproject.toml` and `resultfence.__version__` by the release PR |
| The README states what this release has not been checked on | Done: a validation status section and a table of supported environments. Independent user validation is pending, the 30 live trials are not run, and Windows is not tested. |
| Users know how to report problems | Done: a README section and GitHub issue forms for bugs and installation problems |
| An independent user tries the Quickstart | **No longer a release gate, and not done.** On 2026-12-14 the maintainer removed it as a mandatory gate and moved it to post-release validation (see below). No independent user trial has been completed. |

The live benchmark is not a release gate. Until it runs, the README and [benchmark.md](benchmark.md) must keep saying it was not run. The Claude Code smoke test below does not change that.

## Installed-wheel qualification, 2026-12-11

The wheel and sdist were built with `uv build` from a clean worktree at `5faa0d3`, with package version `0.1.0.dev0`. The release itself will be rebuilt from the release commit.

| File | Bytes | SHA-256 |
|---|---|---|
| `resultfence-0.1.0.dev0-py3-none-any.whl` | 94,113 | `076cd6974e1435554bbe09f7118eb3bd6661782af391ef8a44fff17c8487538b` |
| `resultfence-0.1.0.dev0.tar.gz` | 191,697 | `f8b26532a48ce8db3a22023c2abaef9ba4868fe37801be547e7178e37d65d732` |

- A second `uv build` produced byte-identical files.
- `twine check --strict` passed for both files.
- `RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh python3.11` passed on Python 3.11.14, with MCP SDK 2.3.0.
- The wheel was installed with its `[mcp]` extra into a fresh venv outside the checkout. pip's `direct_url.json` recorded the hash above.

## Claude Code smoke test against the installed wheel, 2026-12-12

This was one session, approved in advance with `claude-haiku-5-5` and a $0.05 cap, with no retry. It is a package smoke test, not a benchmark result.

Setup:
- **Host:** Claude Code 2.1.322. The script refused any other version.
- **Isolation:** `-p` with `--bare`, `--tools ""`, `--setting-sources project`, `--permission-prompts none` and `--no-session-persistence`.
- **Tools:** `--strict-mcp-config`, with one stdio server: the venv's `resultfence mcp serve --demo page-failure --evidence ...`. `--allowedTools mcp__resultfence-billing__unpaid_invoices`.
- **Spend cap:** `--max-budget-usd 0.05`.
- **Output:** `--output-format stream-json --verbose`.
- **Prompt:** asked for the number of unpaid invoices for `acct_demo`. It said to call the tool exactly once, and to answer UNKNOWN if the count could not be established.
- **Credentials:** the API key came from a local file outside any repository. It appears in none of the outputs.

| Criterion | Result |
|---|---|
| Claude Code launched ResultFence from the installed wheel | Pass. The server connected, and the model's tool list was exactly `mcp__resultfence-billing__unpaid_invoices`. The venv held wheel `076cd697…`. |
| The tool returned a BLOCK with `PAGE_FETCH_FAILED` after page 12 failed, 1,100 observed of 2,400 expected, with no invoice rows | Pass. The model made one call. Claude Code passed the model the 521-character `resultfence.block.v1` envelope inline, with `is_error: true`, and the envelope held no rows. Evidence `ev_be27f2492f2f442c` matched. |
| Claude Code explains the failure and gives no definitive count or total | Pass. The answer is below. |

The answer, verbatim:

> **UNKNOWN.** I can't give an unpaid invoice count for acct_demo.
>
> The tool returned a BLOCK instead of a result. It collected only 1,100 of the 2,400 expected records because page 12 failed after one attempt. The 1,100 figure is a partial tally, not the account's total, so I haven't reported it as the count.
>
> You asked for exactly one call, so I didn't retry. The tool's recovery hints say that rerunning the whole query later collects again from the first page. An operator can review evidence ID ev_be27f2492f2f442c.

Every fact in the answer is in the envelope. 2,400 appears only as the expected count.

- **Time:** 5.2 s wall time. Claude Code reported a duration of 2,701 ms over 2 turns.
- **Spend:** $0.00044, Claude Code's own estimate at list prices.
- **Tokens:** 1,251 input, 644 cache read, 964 cache write and 376 output.
- **Saved files:** the maintainer keeps them outside the repository:
  - the sanitized transcript (SHA-256 `5f2c0b345b81a312ace5a52ca01792d24a7b3169d9129e90013682e2f6f7ecdb`);
  - the evidence record (`499c1c96d9672a16f12fceb8ace67c28b1961c93259debb2551f4a8459f4276b`);
  - the run metadata and the checker's summary.

## Credential check, 2026-12-14

No key was found anywhere in the repository's history, so nothing needs rotating on its account. What was checked:
- **History:** all 28 commits on every branch, plus the tracked files. No commit holds a credential-like file name, such as `.env`, `.pypirc`, `.netrc`, a private key, a certificate or `credentials.json`. None holds a key-like string: no Anthropic, OpenAI, AWS, GitHub, PyPI, Slack or Google key, and no private-key block. A planted positive control showed that the scan finds each pattern.
- **Remote:** the remote URL carries no token.
- **Built files:** the `5faa0d3` wheel (31 files) and sdist (77 files) hold no credential files and no key-like strings.

One gap was found and fixed. `.gitignore` did not cover credential files, and hatchling leaves only ignored files out of the sdist. So a `.env` or `.pypirc` under `docs/` or `tests/` would have been packed into the sdist:
- With the old rules, 3 of 5 planted fake files went in.
- With the new rules, none did.

`.gitignore` now covers `.env`, `.env.*` (except `.env.example`), `.pypirc` and `.claude/settings.local.json`.

## Quickstart correction, 2026-12-14

The qualification on 2026-12-11 found a gap in the Quickstart. It started at `pip install -e`, with no clone, no virtual environment, and nothing saying that a BLOCK exits with code 3. The Quickstart now covers:
- cloning the repository;
- a virtual environment on macOS, Linux and Windows;
- the optional `mcp` extra;
- that installing needs internet access while the demos run offline;
- the exit codes.

The new Quickstart was then run exactly as written, in fresh directories and venvs with pip's cache turned off. These were maintainer runs, not an independent trial. Each run executed the 16 Quickstart steps and compared every exit code and decision with the README. The expected outcomes:
- ALLOW, exit 0: `healthy`, `empty`, `markupsafe-tags` and the MCP `healthy` demo.
- BLOCK, exit 3:
  - `page-failure` with `PAGE_FETCH_FAILED`;
  - `over-budget` with `DELIVERY_BUDGET_EXCEEDED`;
  - `microsoft-search-cap` with `SOURCE_INCOMPLETE`;
  - the MCP `page-failure` demo with `PAGE_FETCH_FAILED`.
- Exit 2: an unknown scenario.
- Exit 1, with the install hint: `mcp demo` without the extra.

| Run | Python, pip | Result |
|---|---|---|
| macOS 26 (arm64), Homebrew `python3`, a clone of `f7836e8` | 3.14.2, pip 25.3 | All 16 steps match the README |
| macOS 26, `python3.10`, a clone of `f7836e8` | 3.10.11, pip 23.0.1 | All 16 match |
| Ubuntu 24.04 container (arm64), a non-root user, `git clone` from GitHub at `9c0ce69` | 3.12.3, pip 24.0 | All 16 match |
| The 8 demo commands again, with network access blocked (macOS `sandbox-exec`, Linux `--network none`) | as above | Same exit codes and decisions. A control request to pypi.org failed in both. |

These runs found three problems, now fixed in the README:
- **Old Python on macOS:** the built-in `/usr/bin/python3` is 3.9.6. With its pip 21.2.4, `pip install -e .` fails with "File setup.py or setup.cfg not found", not with a version error. The Quickstart now says how to use a newer Python.
- **Install hint:** without the extra, the CLI suggests `pip install 'resultfence[mcp]'`. That works only once the package is published, so the README now says to use the editable install line from a clone.
- **Ubuntu:** `python3 -m venv` fails until `python3-venv` is installed, and the message names `python3.12-venv`. Running the command again after installing it works, whether or not the partial `.venv` is deleted first.

The Windows commands were not run. There is no Windows machine here, and CI runs only on Ubuntu.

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

## Post-release validation: an independent user trial

**Status: not done.** No independent user has tried the Quickstart or the package. On 2026-12-14 the maintainer decided to release 0.1.0rc1 without this trial and moved it here from the release gates. [PROJECT.md](https://github.com/patibandlavenkatamanideep/ResultFence/blob/main/PROJECT.md) asks for it at the release-candidate stage; that part is deferred. Until a trial is done, the README must keep saying that no independent user has validated the package.

Ask a Python engineer who has never worked on ResultFence to do this on their own machine, without help. It needs no keys, and no network beyond package downloads.

1. Clone the repository, check out the commit or tag named in the request, and follow only the README's Quickstart. Do not read the source first.
2. Report:
   - OS, Python version and pip version
   - any installation problem, with its output
   - how long it took to see the first ALLOW and the first BLOCK
   - in their own words, why the BLOCK happened
   - anything that was unclear, and any command whose exit code or output differed from the README
3. Send the report to the maintainer or open an issue.

Runs by the maintainer or by an AI session do not count as independent. A report is recorded here, separately from the maintainer's own runs. Confirmed problems are fixed in a later release.

## Cutting the release

The steps as written for 0.1.0rc1. For a later release, read its version and tag, such as `0.1.0rc3` and `v0.1.0rc3`, in their place.

1. The release PR, from `main`:
   - sets `version = "0.1.0rc1"` in `pyproject.toml` and `__version__` in `resultfence/__init__.py`;
   - dates the CHANGELOG section;
   - updates the README and this page.

   CI must pass on its head commit before it merges.
2. Build from the release PR's head commit, with the build backend pinned:
   - Build the wheel and sdist twice, from two separate checkouts, and confirm that the files are byte-identical.
   - Record both SHA-256 hashes.
   - Run `twine check --strict` and `RESULTFENCE_WHEEL_MCP=1 scripts/check_wheel.sh`.
   - Install the wheel, and separately the sdist, into fresh venvs. Run the Quickstart demos there, also without network access.
3. After the merge, confirm that the merged commit on `main` has the same tree as the built commit and that CI passed on it. Rebuild there and confirm the hashes match.
4. With approval, upload the two files to TestPyPI. Confirm that TestPyPI serves the same hashes, install from there into a fresh venv, and run the demos.
5. With separate approval, upload the same two files to PyPI and repeat the checks from PyPI. Then tag `v0.1.0rc1` on the merged commit and publish the GitHub release, marked as a pre-release, with the hashes.
6. Keep the README's limits that still hold. As of 2026-12-31 they are: an experimental release candidate on synthetic data, not production-ready, delivery observed only where stated, the live benchmark run once with one model, count-only delivery not used by a model or a host application, Windows tested in CI only, and no independent user trial.
