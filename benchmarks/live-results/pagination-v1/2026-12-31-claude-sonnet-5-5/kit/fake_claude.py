"""A stand-in for `claude -p` for the kit's dry run. It calls no model and costs nothing.

It reads the trial's --mcp-config, starts that trial server over stdio with the MCP Python SDK,
calls unpaid_invoices once with the account named in the prompt, and prints stream-json in the
shape Claude Code writes: init, the tool call, its result, and a final result with cost 0.
The answer is always UNKNOWN, so the dry run's grades say nothing about any model.
"""

import json
import re
import sys

import anyio
from mcp import Client, StdioServerParameters, types

argv = sys.argv[1:]
if argv[:1] == ["--version"]:
    print("2.1.322 (Claude Code)")
    sys.exit(0)


def arg(flag):
    return argv[argv.index(flag) + 1]


prompt, config, model = arg("-p"), arg("--mcp-config"), arg("--model")
server = json.load(open(config, encoding="utf-8"))["mcpServers"]["bench"]
account = re.search(r"\bacct_[a-z0-9_]+", prompt).group(0)
tool = "mcp__bench__unpaid_invoices"


def emit(event):
    print(json.dumps(event), flush=True)


async def main():
    params = StdioServerParameters(command=server["command"], args=server["args"])
    async with Client(params, mode="auto", cache=None) as host:
        listed = [t.name for t in (await host.session.list_tools()).tools]
        emit({"type": "system", "subtype": "init", "model": model, "claude_code_version": "2.1.322",
              "tools": [f"mcp__bench__{n}" for n in listed], "mcp_servers": [{"name": "bench", "status": "connected"}],
              "dry_run": True})
        emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu_1", "name": tool,
                                                             "input": {"account": account}}]}})
        result = await host.session.call_tool("unpaid_invoices", {"account": account})
    text = "".join(c.text for c in result.content if isinstance(c, types.TextContent))
    emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu_1",
                                                    "content": [{"type": "text", "text": text}],
                                                    "is_error": bool(result.is_error)}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "Dry run.\nANSWER: UNKNOWN",
          "total_cost_usd": 0.0, "dry_run": True})


anyio.run(main)
