"""Benchmark harness for ResultFence.

A frozen plan (``benchmarks/<plan>/plan.json``) names the cases, their
synthetic fixtures, fault schedules and independently written labels. The
harness records each case's upstream observations once, replays them into
three matched conditions (raw, metadata-visible, fenced), and writes per-trial
records and a report. It also holds the answer grader for a later live run.

This is repository tooling, not part of the installed ``resultfence``
package. Run it from a checkout: ``python scripts/run_benchmark.py``.
"""

HARNESS_VERSION = "1"
