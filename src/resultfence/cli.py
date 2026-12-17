"""Command line: ``resultfence demo``, ``resultfence github``,
``resultfence mcp`` and ``resultfence replay-decision``.

Exit codes
  demo, github, mcp demo:
                    0 ALLOW, 3 deliberate BLOCK, 1 runtime error, 2 usage error
  mcp serve:        runs until the host closes stdin; 1 if startup fails
  replay-decision:  0 recomputed decision agrees (a reproduced BLOCK included),
                    4 decision mismatch, 5 invalid/unsupported/insufficient input,
                    1 runtime error, 2 usage error
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__

EXIT_ALLOW = 0
EXIT_RUNTIME = 1
EXIT_BLOCK = 3
EXIT_REPLAY_MISMATCH = 4
EXIT_REPLAY_INPUT = 5

# Kept in step with resultfence.mcp_demo, which needs the optional SDK to import.
MCP_DEMO_SCENARIOS = ("empty", "healthy", "over-budget", "page-failure", "small")
MCP_FAIL_MODES = ("tool-error", "protocol-error", "schema", "unstructured", "input-required", "slow", "crash")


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

    from .github import ENDPOINTS

    g = sub.add_parser(
        "github",
        help="fence a GitHub REST list or search endpoint (live, or a recorded fixture offline)",
        description="Live: resultfence github tags --repo OWNER/REPO. Offline: resultfence github --fixture NAME.",
    )
    g.add_argument("endpoint", nargs="?", choices=sorted(ENDPOINTS), metavar="ENDPOINT",
                   help=f"one of: {', '.join(sorted(ENDPOINTS))}")
    g.add_argument("--repo", metavar="OWNER/REPO", help="repository for repository endpoints")
    g.add_argument("--query", metavar="Q", help="search query for search endpoints")
    g.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                   help="extra approved query parameter, e.g. state=all (repeatable)")
    g.add_argument("--per-page", type=int, metavar="N", help="page size, 1-100 (default 30)")
    g.add_argument("--token-env", metavar="NAME", help="environment variable holding a GitHub token (never pass the token itself)")
    g.add_argument("--fixture", metavar="NAME|PATH", help="replay a recorded fixture offline instead of calling GitHub")
    g.add_argument("--record", metavar="PATH", help="record this live run as a fixture file")
    g.add_argument("--require-total", action="store_true", help="policy: require an exact total count match")
    g.add_argument("--max-pages", type=int, default=32, metavar="N")
    g.add_argument("--max-output-bytes", type=int, default=1_048_576, metavar="N")
    g.add_argument("--evidence", metavar="PATH", help="append the evidence record to this JSONL file")
    g.add_argument("--bundle", metavar="PATH", help="write a normalized replay bundle to this file")
    g.add_argument("--payload", metavar="PATH", help="on ALLOW, write exactly the checked payload bytes here")
    g.add_argument("--json", action="store_true", help="print a machine-readable report")

    from .mcp_config import PINNED_PROTOCOLS

    m = sub.add_parser("mcp", help="fence mapped MCP tools (needs: pip install 'resultfence[mcp]')")
    msub = m.add_subparsers(dest="mcp_command", required=True)
    ms = msub.add_parser("serve", help="serve the fenced tools to an MCP host over stdio")
    ms.add_argument("--config", metavar="PATH", help="the operator's mapping file (resultfence.mcp-mapping.v1)")
    ms.add_argument("--demo", choices=MCP_DEMO_SCENARIOS, metavar="SCENARIO",
                    help="serve the built-in demo mapping instead of --config")
    ms.add_argument("--evidence", metavar="PATH", required=True, help="append evidence records to this JSONL file")
    ms.add_argument("--max-output-bytes", type=int, metavar="N",
                    help="lower every tool's delivery budget to at most N bytes, e.g. to what the host keeps inline")
    md = msub.add_parser("demo", help="run the offline MCP demo: host -> fenced server -> synthetic upstream, over stdio")
    md.add_argument("--scenario", choices=MCP_DEMO_SCENARIOS, default="healthy")
    md.add_argument("--protocol", choices=PINNED_PROTOCOLS, default="2025-11-25",
                    help="protocol revision pinned for the upstream connection")
    md.add_argument("--evidence", metavar="PATH", help="append the evidence record to this JSONL file")
    md.add_argument("--json", action="store_true", help="print a machine-readable report")
    mc = msub.add_parser("demo-config", help="print the demo mapping, as a starting point for your own")
    mc.add_argument("--scenario", choices=MCP_DEMO_SCENARIOS, default="healthy")
    mu = msub.add_parser("demo-upstream", help="run the synthetic billing MCP server on stdio")
    mu.add_argument("--count", type=int, default=2400, metavar="N")
    mu.add_argument("--fail-page", type=int, metavar="N", help="inject one fault on this page position")
    mu.add_argument("--fail-mode", choices=MCP_FAIL_MODES, default="tool-error")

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


def _github(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from datetime import datetime, timezone

    from .config import ConfigurationError, Limits, Policy
    from .evidence import InMemoryEvidenceSink, JsonlEvidenceSink
    from .fence import Allowed, ResultFence
    from .github import fixture_document, fixture_target, github_target, load_fixture
    from .http_source import RecordingTransport
    from .model import Decision
    from .report import TeeSink, outcome_lines, plural

    if args.fixture:
        live_only = [args.endpoint, args.repo, args.query, args.param, args.per_page, args.record, args.token_env]
        if any(live_only):
            parser.error("--fixture replays a recorded configuration; do not combine it with an endpoint, "
                         "--repo, --query, --param, --per-page, --record or --token-env")
    elif not args.endpoint:
        parser.error("give an ENDPOINT, or --fixture NAME to replay a recorded run offline")
    if args.token_env and not os.environ.get(args.token_env, "").strip():
        parser.error(f"environment variable {args.token_env} is not set")
    params: dict[str, Any] = {}
    for item in args.param:
        name, sep, value = item.partition("=")
        if not sep or not name:
            parser.error(f"--param expects NAME=VALUE, got {item!r}")
        params[name] = value

    recorder = None
    try:
        if args.fixture:
            doc = load_fixture(args.fixture)
            target, _ = fixture_target(doc)
            mode = f"offline fixture recorded {doc.get('recorded_at', 'at an unknown time')}"
            per_page = doc["config"]["per_page"]
        else:
            recorder = RecordingTransport() if args.record else None
            per_page = args.per_page or 30
            target = github_target(
                args.endpoint,
                repo=args.repo,
                query=args.query,
                per_page=per_page,
                params=params,
                token_env=args.token_env,
                transport=recorder,
            )
            mode = "live, " + (f"token from ${args.token_env}" if args.token_env else "unauthenticated")
        limits = Limits(max_pages=args.max_pages, max_output_bytes=args.max_output_bytes)
        policy = Policy(require_total=args.require_total)
    except (ConfigurationError, OSError, ValueError) as exc:
        parser.error(str(exc))

    if args.evidence:
        sink: Any = JsonlEvidenceSink(args.evidence)
        where = f"appended to {args.evidence}"
    else:
        sink = InMemoryEvidenceSink()
        where = "in memory; pass --evidence PATH to persist"
    tee = TeeSink(sink)
    fence = ResultFence(target.source, target.contract, sink=tee, policy=policy, limits=limits,
                        capture_replay=bool(args.bundle))
    outcome = fence.fetch(target.scope)

    if recorder is not None:
        recorded_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        fixture = fixture_document(target, repo=args.repo, query=args.query, per_page=per_page,
                                   exchanges=recorder.exchanges, recorded_at=recorded_at)
        Path(args.record).write_text(json.dumps(fixture, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.bundle:
        Path(args.bundle).write_text(json.dumps(outcome.replay_bundle, indent=1) + "\n", encoding="utf-8")
    if args.payload and isinstance(outcome, Allowed):
        Path(args.payload).write_bytes(outcome.payload)

    scope_text = " ".join(f"{k}={v}" for k, v in sorted(target.scope.items()))
    request = f"GET {target.path}" + (f" ({scope_text})" if scope_text else "")
    if args.json:
        report: dict[str, Any] = {"endpoint": target.endpoint, "request": request, "mode": mode,
                                  "evidence": tee.last}
        if isinstance(outcome, Allowed):
            report["outcome"] = {"decision": "ALLOW", "collection": outcome.collection.value,
                                 "consistency": outcome.consistency.value, "delivery": outcome.delivery.value,
                                 "count": outcome.count, "payload_bytes": len(outcome.payload),
                                 "evidence_id": outcome.evidence_id}
        else:
            report["outcome"] = outcome.to_dict()
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        c = target.contract
        lines = [
            f"ResultFence · GitHub REST · {request}",
            f"Mode: {mode}; per_page={per_page}",
            f"Contract: {c.name} v{c.version} (Link-header pagination"
            + ("; total_count is an estimate; 1,000-result cap" if c.result_cap else "; no total reported") + ")",
            *outcome_lines(outcome, tee.last, where),
        ]
        if isinstance(outcome, Allowed):
            records = outcome.records()
            keys = ", ".join(str(r.get(c.key_field)) for r in records[:5])
            more = ", ..." if len(records) > 5 else ""
            lines.append(f"   records      {len(records):,} released; first {c.key_field}s: {keys}{more}")
        else:
            lines.append("   records      withheld: none reached the application")
        if args.record:
            lines.append(f"Fixture written to {args.record} ({plural(len(recorder.exchanges) if recorder else 0, 'exchange')})")
        print("\n".join(lines))
    return EXIT_ALLOW if outcome.decision is Decision.ALLOW else EXIT_BLOCK


def _leaf(exc: BaseException) -> BaseException:
    """The first leaf of an exception group, for a readable message."""
    while True:  # duck-typed: BaseExceptionGroup is builtin only from Python 3.11
        inner = getattr(exc, "exceptions", None)
        if not isinstance(inner, (tuple, list)) or not inner or not isinstance(inner[0], BaseException):
            return exc
        exc = inner[0]


def _lower_budgets(mapping: Any, max_output_bytes: int) -> Any:
    """Tighten, never loosen: each tool keeps the smaller of its own budget
    and ``max_output_bytes``."""
    from dataclasses import replace

    from .config import Limits

    Limits(max_output_bytes=max_output_bytes)  # validates the value
    tools = tuple(
        replace(t, limits=replace(t.limits, max_output_bytes=min(t.limits.max_output_bytes, max_output_bytes)))
        for t in mapping.tools
    )
    return replace(mapping, tools=tools)


def _mcp(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    try:
        import mcp  # noqa: F401
    except ImportError:
        print("resultfence: the MCP integration needs the optional SDK: pip install 'resultfence[mcp]'", file=sys.stderr)
        return EXIT_RUNTIME
    from functools import partial

    import anyio

    from .config import ConfigurationError
    from .mcp_config import load_mapping
    from .mcp_demo import demo_mapping, render_text, report_json, run_mcp_demo, serve_billing_stdio

    if args.mcp_command == "demo-config":
        print(json.dumps(demo_mapping(args.scenario, command=["resultfence"]).to_json(), indent=2, ensure_ascii=False))
        return EXIT_ALLOW
    if args.mcp_command == "demo-upstream":
        anyio.run(partial(serve_billing_stdio, count=args.count, fail_page=args.fail_page, fail_mode=args.fail_mode))
        return EXIT_ALLOW
    if args.mcp_command == "demo":
        report = run_mcp_demo(args.scenario, evidence_path=args.evidence, protocol_version=args.protocol)
        if args.json:
            print(json.dumps(report_json(report), indent=2, ensure_ascii=False))
        else:
            where = f"appended to {args.evidence}" if args.evidence else "in a temporary file; pass --evidence PATH to keep it"
            print(render_text(report, evidence_location=where))
        return EXIT_BLOCK if report.is_error else EXIT_ALLOW

    # serve: nothing may be written to stdout, which carries the protocol.
    from .evidence import JsonlEvidenceSink
    from .mcp_gate import serve_stdio

    if bool(args.config) == bool(args.demo):
        parser.error("mcp serve needs exactly one of --config PATH or --demo SCENARIO")
    try:
        mapping = load_mapping(args.config) if args.config else demo_mapping(args.demo)
        if args.max_output_bytes is not None:
            mapping = _lower_budgets(mapping, args.max_output_bytes)
    except ConfigurationError as exc:
        parser.error(str(exc))
    try:
        anyio.run(partial(serve_stdio, mapping, sink=JsonlEvidenceSink(args.evidence)))
    except Exception as exc:
        leaf = _leaf(exc)
        print(f"resultfence: mcp serve stopped: {type(leaf).__name__}: {leaf}", file=sys.stderr)
        return EXIT_RUNTIME
    return EXIT_ALLOW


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
                    "delivery_mode": result.delivery_mode,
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
        print(f"  contract    {result.contract} · policy {result.policy} · delivery {result.delivery_mode}")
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
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            return _demo(args)
        if args.command == "github":
            return _github(args, parser)
        if args.command == "mcp":
            return _mcp(args, parser)
        return _replay(args)
    except Exception as exc:  # runtime errors outside the simulated result
        leaf = _leaf(exc)
        print(f"resultfence: error: {type(leaf).__name__}: {leaf}", file=sys.stderr)
        return EXIT_RUNTIME


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
