"""Command line: ``resultfence demo`` and ``resultfence replay-decision``.

Exit codes
  demo:             0 ALLOW, 3 deliberate BLOCK, 1 runtime error, 2 usage error
  replay-decision:  0 recomputed decision agrees (a reproduced BLOCK included),
                    4 decision mismatch, 5 invalid/unsupported/insufficient input,
                    1 runtime error, 2 usage error
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from collections.abc import Sequence

from . import __version__

EXIT_ALLOW = 0
EXIT_RUNTIME = 1
EXIT_BLOCK = 3
EXIT_REPLAY_MISMATCH = 4
EXIT_REPLAY_INPUT = 5


def _parser() -> argparse.ArgumentParser:
    from .demo import SCENARIOS

    p = argparse.ArgumentParser(prog="resultfence", description="Gate paginated, read-only tool results.")
    p.add_argument("--version", action="version", version=f"resultfence {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("demo", help="run the offline invoice demo")
    d.add_argument("--scenario", choices=sorted(SCENARIOS), default="healthy")
    d.add_argument("--evidence", metavar="PATH", help="append the evidence record to this JSONL file")
    d.add_argument("--bundle", metavar="PATH", help="write a normalized replay bundle to this file")
    d.add_argument("--json", action="store_true", help="print a machine-readable report")

    r = sub.add_parser("replay-decision", help="recompute a decision from a replay bundle")
    r.add_argument("path", metavar="PATH")
    r.add_argument("--json", action="store_true", help="print a machine-readable result")
    return p


def _demo(args: argparse.Namespace) -> int:
    from .demo import render_text, report_json, run_scenario
    from .evidence import InMemoryEvidenceSink, JsonlEvidenceSink
    from .model import Decision

    if args.evidence:
        sink = JsonlEvidenceSink(args.evidence)
        where = f"appended to {args.evidence}"
    else:
        sink = InMemoryEvidenceSink()
        where = "in memory; pass --evidence PATH to persist"
    report = run_scenario(args.scenario, sink=sink, capture_replay=bool(args.bundle))
    if args.bundle:
        bundle = report.outcome.replay_bundle
        Path(args.bundle).write_text(json.dumps(bundle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report_json(report), indent=2, ensure_ascii=False))
    else:
        print(render_text(report, evidence_location=where))
        if args.bundle:
            print(f"Replay bundle written to {args.bundle}")
    return EXIT_ALLOW if report.outcome.decision is Decision.ALLOW else EXIT_BLOCK


def _replay(args: argparse.Namespace) -> int:
    from .replay import ReplayInputError, replay_decision

    try:
        doc = json.loads(Path(args.path).read_text(encoding="utf-8"))
        result = replay_decision(doc)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        kind = exc.kind if isinstance(exc, ReplayInputError) else "invalid"
        if args.json:
            print(json.dumps({"result": "input_error", "kind": kind, "message": str(exc)}))
        else:
            print(f"replay-decision: {kind} input: {exc}", file=sys.stderr)
        return EXIT_REPLAY_INPUT

    if args.json:
        print(
            json.dumps(
                {
                    "result": "agree" if result.agree else "mismatch",
                    "recorded": result.recorded,
                    "recomputed": result.recomputed,
                    "differences": list(result.differences),
                    "notes": list(result.notes),
                },
                indent=2,
            )
        )
    else:

        def line(o: dict) -> str:
            return f"{o['decision']:<6} {o['collection']} / {o['consistency']} / {o['delivery']}  [{', '.join(o['reasons']) or 'no reasons'}]"

        print(f"Replay of {args.path}")
        print(f"  contract    {result.contract} · policy {result.policy}")
        print(f"  recorded    {line(result.recorded)}")
        print(f"  recomputed  {line(result.recomputed)}")
        print(f"  result      {'AGREE' if result.agree else 'MISMATCH'}")
        for diff in result.differences:
            print(f"  difference  {diff}")
        for note in result.notes:
            print(f"  note        {note}")
        print("  scope       replay checks that the decision follows from the recorded facts, not that the facts are true")
    return EXIT_ALLOW if result.agree else EXIT_REPLAY_MISMATCH


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "demo":
            return _demo(args)
        return _replay(args)
    except Exception as exc:  # runtime errors outside the simulated result
        print(f"resultfence: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_RUNTIME


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
