"""An installed ResultFence, driven by a second MCP client: the MCP Inspector CLI.

Path: MCP Inspector CLI (TypeScript SDK) -> `resultfence mcp serve` -> the synthetic billing
upstream (`resultfence mcp demo-upstream`), both over stdio. The mappings are the demo's, from
`resultfence mcp demo-config`, with "delivery_mode": "count" added for the count-only runs.
Offline after install: no network, model or credentials. The other MCP tests use the MCP Python
SDK as the host; this one checks the same server against a client written separately.

Usage, from the repository root:
    npm ci --ignore-scripts --prefix .github/inspector
    python -I .github/inspector/check.py "$(command -v resultfence)" \
        .github/inspector/node_modules/.bin/mcp-inspector WORKDIR
Prints one PASS or FAIL line per check and exits 1 if any check failed.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

RF, INSPECTOR, WORK = sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve()
WORK.mkdir(parents=True, exist_ok=True)
ENV = {**os.environ, "MCP_CATALOG_PATH": str(WORK / "catalog.json")}
COUNT_KEYS = {"format", "decision", "collection", "consistency", "evidence_id", "count"}
fails = 0
run_no = 0


def check(label, ok, note=""):
    global fails
    print(f"{'PASS' if ok else 'FAIL'} {label:<72} {note}".rstrip())
    fails += not ok


def server(scenario, mode, extra_args=()):
    """Write the mapping and an Inspector config for one fresh server process."""
    global run_no
    run_no += 1
    doc = json.loads(subprocess.run([RF, "mcp", "demo-config", "--scenario", scenario], check=True, capture_output=True, text=True).stdout)
    doc["upstream"]["command"] = RF
    if mode == "count":
        doc["tools"][0]["delivery_mode"] = "count"
    name = f"{run_no:02d}-{mode}-{scenario}"
    mapping, evidence, config = WORK / f"{name}.mcp.json", WORK / f"{name}.evidence.jsonl", WORK / f"{name}.inspector.json"
    mapping.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    args = ["mcp", "serve", "--config", str(mapping), "--evidence", str(evidence), *extra_args]
    config.write_text(json.dumps({"mcpServers": {"fenced": {"command": RF, "args": args}}}, indent=1), encoding="utf-8")
    return config, evidence


def inspector(config, *method_args):
    p = subprocess.run(
        [INSPECTOR, "--cli", "--config", str(config), "--server", "fenced", "--cwd", str(WORK), *method_args],
        capture_output=True, text=True, env=ENV, timeout=120,
    )
    return p.returncode, p.stdout, p.stderr


def call(scenario, mode, args, extra_args=()):
    config, evidence = server(scenario, mode, extra_args)
    code, out, err = inspector(config, "--method", "tools/call", "--tool-name", "unpaid_invoices", "--tool-args-json", json.dumps(args))
    try:
        result = json.loads(out)
    except json.JSONDecodeError:
        result = {}
    text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    records = [json.loads(line) for line in evidence.read_text(encoding="utf-8").splitlines()] if evidence.exists() else []
    return code, result, text, records, out + err


def parse(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {}


# --- tools/list, with the Inspector's schema portability checks ---
config, _ = server("healthy", "count")
code, out, err = inspector(config, "--method", "tools/list", "--strict")
tools = json.loads(out).get("tools", []) if code == 0 else []
check("tools/list: the client sees exactly one tool, unpaid_invoices", [t["name"] for t in tools] == ["unpaid_invoices"], str([t["name"] for t in tools]))
props = set(tools[0]["inputSchema"].get("properties", {})) if tools else set()
check("tools/list: its input schema offers only `account`", props == {"account"}, str(sorted(props)))
check("tools/list --strict: no error-severity schema portability problem", code == 0, f"exit {code}; stderr {err.strip()[:160]!r}")

# --- count-only ---
code, result, text, records, raw = call("healthy", "count", {"account": "acct_demo"})
doc = parse(text)
check("count healthy: isError false", result.get("isError") is False, f"exit {code}")
check("count healthy: one text block", len(result.get("content", [])) == 1)
check("count healthy: only the count and gate metadata", set(doc) == COUNT_KEYS, str(sorted(doc)))
check(
    "count healthy: resultfence.count.v1, ALLOW, COUNT_MATCHED, count 2400",
    (doc.get("format"), doc.get("decision"), doc.get("collection"), doc.get("count")) == ("resultfence.count.v1", "ALLOW", "COUNT_MATCHED", 2400),
    text,
)
check("count healthy: no invoice IDs or cursors in the text", "inv_" not in text and "cur" not in text.lower())
check(
    "count healthy evidence: one record, delivery_mode count, same evidence ID",
    len(records) == 1 and records[0].get("delivery_mode") == "count" and records[0].get("evidence_id") == doc.get("evidence_id"),
    f"{len(records)} record(s)",
)

code, result, text, records, raw = call("healthy", "count", {"account": "acct_demo", "delivery_mode": "records"})
doc = parse(text)
check(
    "count: a client-supplied delivery_mode is rejected before any fetch",
    result.get("isError") is True and doc.get("format") == "resultfence.arguments-rejected.v1" and not records,
    (text or raw)[:140].replace("\n", " "),
)

code, result, text, records, raw = call("healthy", "count", {"account": "acct_demo", "state": "paid"})
doc = parse(text)
check(
    "count: an undeclared argument is rejected before any fetch",
    result.get("isError") is True and doc.get("format") == "resultfence.arguments-rejected.v1" and not records,
    (text or raw)[:140].replace("\n", " "),
)

code, result, text, records, raw = call("empty", "count", {"account": "acct_empty"})
doc = parse(text)
check("count empty: isError false and count 0", result.get("isError") is False and doc.get("count") == 0, text)

code, result, text, records, raw = call("page-failure", "count", {"account": "acct_demo"})
doc = parse(text)
check(
    "count page-failure: isError true, block envelope, PAGE_FETCH_FAILED",
    result.get("isError") is True and doc.get("format") == "resultfence.block.v1" and doc.get("reasons") == ["PAGE_FETCH_FAILED"],
    f"{len(text)} bytes",
)
check("count page-failure: no count field and no invoice IDs", bool(doc) and "count" not in doc and "inv_" not in text)
check("count page-failure evidence: delivery_mode count", bool(records) and records[-1].get("delivery_mode") == "count")

code, result, text, records, raw = call("healthy", "count", {"account": "acct_demo"}, ["--max-output-bytes", "64"])
doc = parse(text)
check(
    "count with --max-output-bytes 64: the budget applies to the count response",
    result.get("isError") is True and doc.get("format") == "resultfence.block.v1" and "count" not in doc,
    f"reasons {doc.get('reasons')}",
)

# --- full-record mode (the default) ---
code, result, text, records, raw = call("healthy", "records", {"account": "acct_demo"})
doc = parse(text)
rows = doc.get("records") if isinstance(doc.get("records"), list) else None
check("records healthy: isError false, resultfence.payload.v1", result.get("isError") is False and doc.get("format") == "resultfence.payload.v1", f"{len(text):,} bytes")
check("records healthy: 2,400 records delivered", rows is not None and len(rows) == 2400, f"{len(rows) if rows is not None else 'no records list'}; keys {sorted(doc)[:8]}")

code, result, text, records, raw = call("page-failure", "records", {"account": "acct_demo"})
doc = parse(text)
check(
    "records page-failure: isError true, block envelope, no invoice IDs",
    result.get("isError") is True and doc.get("format") == "resultfence.block.v1" and "inv_" not in text,
    f"reasons {doc.get('reasons')}",
)

code, result, text, records, raw = call("over-budget", "records", {"account": "acct_demo"})
doc = parse(text)
check("records over-budget: isError true, block envelope", result.get("isError") is True and doc.get("format") == "resultfence.block.v1", f"reasons {doc.get('reasons')}")

# --- a tool the mapping does not expose ---
# The Inspector checks the name against tools/list and refuses it itself, so the request never
# reaches the fence. The fence's own -32602 refusal is covered with the Python SDK in
# tests/test_mcp_gate.py::test_host_sees_only_fenced_tools_and_unknown_tools_are_never_forwarded.
config, evidence = server("healthy", "records")
code, out, err = inspector(config, "--method", "tools/call", "--tool-name", "list_invoices", "--tool-args-json", json.dumps({"account": "acct_demo"}))
check(
    "unlisted tool list_invoices: the client refuses it; nothing is fetched",
    code != 0 and "tool_not_found" in out + err and not evidence.exists(),
    f"exit {code}; {(out + err).strip()[:110]!r}",
)

print(f"inspector interop: {fails} failed")
sys.exit(1 if fails else 0)
