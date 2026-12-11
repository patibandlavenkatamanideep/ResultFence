#!/usr/bin/env python3
"""ResultFence benchmark runner.

  python scripts/run_benchmark.py --plan benchmarks/pagination-v1/plan.json --out /tmp/resultfence-benchmark
      Run the offline matrix (every case x raw, metadata, fenced). No network,
      credentials or model. Exit 0 when every fenced decision agrees with its
      label and replays; 1 otherwise; 2 for a refused plan or a harness error.

  python scripts/run_benchmark.py show --plan PLAN --out DIR C02 C04
      Print what each condition did for the named cases of a finished run.

  python scripts/run_benchmark.py grade --plan PLAN --responses FILE [--out FILE]
      Grade model replies (JSONL: case, condition, status, final_text, ...).

  python scripts/run_benchmark.py live-plan --plan PLAN --out DIR
      Write the live run's prompts, MCP configs and a guarded run script.
      Makes no model calls.

  python scripts/run_benchmark.py serve --plan PLAN --case C04 --condition raw --calls-log FILE
      The MCP stdio server one live trial uses (needs the [mcp] extra).

  python scripts/run_benchmark.py collect-live --plan PLAN --results DIR --offline-out DIR [--out FILE]
      Turn the live run's stream-json files into reply records for grade.

  python scripts/run_benchmark.py freeze --plan PLAN
      Pin fixture and observation digests into a new plan and lock it.

The harness imports ResultFence from this checkout's src/ so that the code
SHA it records is the code that ran.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "src"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

SUBCOMMANDS = ("run", "show", "grade", "live-plan", "serve", "collect-live", "live-spent", "freeze")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="run_benchmark.py", description="ResultFence benchmark runner")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="run the offline matrix (the default)")
    r.add_argument("--plan", required=True, type=Path)
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--no-timings", action="store_true", help="skip the machine-dependent timing pass")
    r.add_argument("--repeats", type=int, default=5, help="timing repeats per case (default 5)")

    s = sub.add_parser("show", help="print the trials of named cases from a finished run")
    s.add_argument("--plan", required=True, type=Path)
    s.add_argument("--out", required=True, type=Path)
    s.add_argument("cases", nargs="+")

    g = sub.add_parser("grade", help="grade model replies against the frozen labels")
    g.add_argument("--plan", required=True, type=Path)
    g.add_argument("--responses", required=True, type=Path)
    g.add_argument("--out", type=Path, help="write graded JSONL here")

    lp = sub.add_parser("live-plan", help="write the live run plan; makes no model calls")
    lp.add_argument("--plan", required=True, type=Path)
    lp.add_argument("--out", required=True, type=Path)
    lp.add_argument("--python", default=sys.executable, help="interpreter the MCP server runs under (needs the [mcp] extra)")

    sv = sub.add_parser("serve", help="MCP stdio server for one live trial")
    sv.add_argument("--plan", required=True, type=Path)
    sv.add_argument("--case", required=True)
    sv.add_argument("--condition", required=True, choices=("raw", "metadata", "fenced"))
    sv.add_argument("--calls-log", required=True, type=Path)

    cl = sub.add_parser("collect-live", help="parse live stream-json results into reply records")
    cl.add_argument("--plan", required=True, type=Path)
    cl.add_argument("--results", required=True, type=Path)
    cl.add_argument("--offline-out", required=True, type=Path, help="an offline run directory, for the exact tool outputs")
    cl.add_argument("--out", type=Path)

    ls = sub.add_parser("live-spent", help="print the total cost recorded in a live results directory")
    ls.add_argument("--results", required=True, type=Path)

    f = sub.add_parser("freeze", help="pin digests into a new plan and write its lock")
    f.add_argument("--plan", required=True, type=Path)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in SUBCOMMANDS + ("-h", "--help"):
        argv = ["run", *argv]
    args = _parser().parse_args(argv)

    from benchmarks.harness.plan import PlanError, load_plan
    from benchmarks.harness.runner import HarnessError

    try:
        if args.command == "run":
            from benchmarks.harness.runner import main_offline

            return main_offline(args.plan, args.out, timings=not args.no_timings, repeats=args.repeats)
        if args.command == "show":
            from benchmarks.harness.runner import show

            print(show(load_plan(args.plan), args.out, args.cases), end="")
            return 0
        if args.command == "freeze":
            from benchmarks.harness.runner import freeze

            plan = freeze(args.plan)
            print(f"froze {plan.name}: plan sha256 {plan.sha256}")
            return 0
        if args.command == "grade":
            from benchmarks.harness.live import grade_file

            summary = grade_file(load_plan(args.plan), args.responses, args.out)
            print(json.dumps(summary, indent=2))
            return 0
        if args.command == "live-plan":
            from benchmarks.harness.live import write_live_plan

            print(write_live_plan(load_plan(args.plan), args.out, python=args.python))
            return 0
        if args.command == "serve":
            from benchmarks.harness.live import serve

            serve(load_plan(args.plan), args.case, args.condition, args.calls_log)
            return 0
        if args.command == "collect-live":
            from benchmarks.harness.live import collect_live

            rows = collect_live(load_plan(args.plan), args.results, args.offline_out)
            text = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
            if args.out:
                args.out.write_text(text, encoding="utf-8")
                print(f"wrote {len(rows)} reply records to {args.out}")
            else:
                print(text, end="")
            return 0
        if args.command == "live-spent":
            from benchmarks.harness.live import spent

            print(f"{spent(args.results):.6f}")
            return 0
    except (PlanError, HarnessError) as exc:
        print(f"run_benchmark: refused: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
