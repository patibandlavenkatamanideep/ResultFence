"""The operator's MCP mapping and host-argument checks. Pure: no MCP SDK."""

import copy
import json

import pytest

from resultfence import ConfigurationError, CursorContract, OffsetContract
from resultfence.mcp_config import (
    ArgumentError,
    ArgumentSpec,
    UpstreamServer,
    load_mapping,
    mapping_from_json,
    result_fields,
)

MAPPING = {
    "mapping_schema": "resultfence.mcp-mapping.v1",
    "server_name": "resultfence-billing",
    "upstream": {
        "name": "billing",
        "protocol_version": "2025-11-25",
        "command": "billing-mcp",
        "args": ["--stdio"],
        "env_from": ["BILLING_TOKEN"],
    },
    "tools": [
        {
            "name": "unpaid_invoices",
            "description": "Unpaid invoices for one account.",
            "upstream_tool": "list_invoices",
            "read_only": True,
            "retryable": True,
            "arguments": [{"name": "account", "type": "string", "pattern": "acct_[a-z0-9_]{1,32}"}],
            "fixed_arguments": {"status": "unpaid"},
            "contract": {
                "style": "cursor",
                "name": "billing.unpaid",
                "items_field": "data",
                "total_field": "total_count",
                "snapshot_field": "snapshot",
            },
            "limits": {"max_output_bytes": 131072},
            "policy": {"require_total": True},
        }
    ],
}


def mapping(**changes):
    doc = copy.deepcopy(MAPPING)
    for path, value in changes.items():
        target = doc
        *parents, last = path.split("__")
        for p in parents:
            target = target[int(p)] if p.isdigit() else target[p]
        if value is DELETE:
            del target[last]
        else:
            target[last] = value
    return doc


DELETE = object()


def test_round_trip(tmp_path):
    m = mapping_from_json(MAPPING)
    assert mapping_from_json(json.loads(json.dumps(m.to_json()))) == m
    path = tmp_path / "m.json"
    path.write_text(json.dumps(MAPPING))
    loaded = load_mapping(path)
    tool = loaded.tool("unpaid_invoices")
    assert tool.policy.require_total and tool.limits.max_output_bytes == 131072
    assert tool.request_fields == {"account", "status", "cursor", "limit"}
    assert tool.result_fields == {"data", "has_more", "next_cursor", "total_count", "snapshot"}
    assert loaded.tool("nope") is None


@pytest.mark.parametrize(
    "changes, match",
    [
        ({"mapping_schema": "v0"}, "mapping_schema"),
        ({"extra": 1}, "unknown mapping"),
        ({"upstream__protocol_version": "2025-06-18"}, "pinned"),
        ({"upstream__protocol_version": DELETE}, "missing required fields: \\['protocol_version'\\]"),
        ({"tools__0__upstream_tool": DELETE}, "missing required fields"),
        ({"upstream__command": ""}, "command"),
        ({"upstream__env_from": ["BAD-NAME"]}, "env_from"),
        ({"upstream__env": {"BILLING_TOKEN": "x"}}, "both"),
        ({"upstream__connect_timeout_seconds": 0}, "connect_timeout"),
        ({"tools": []}, "at least one"),
        ({"tools__0__read_only": False}, "read_only"),
        ({"tools__0__read_only": "yes"}, "read_only"),
        ({"tools__0__name": "has space"}, "tool names"),
        ({"tools__0__contract": {"style": "link", "name": "x"}}, "cursor or offset"),
        ({"tools__0__policy": {"require_handoff": True}}, "instrumented"),
        ({"tools__0__fixed_arguments": {"account": "acct_x"}}, "override"),
        ({"tools__0__fixed_arguments": {"cursor": "x"}}, "continuation"),
        ({"tools__0__arguments": [{"name": "limit", "type": "integer"}]}, "continuation"),
        ({"tools__0__fixed_arguments": {"nested": {"a": 1}}}, "scalars"),
        ({"tools__0__arguments": [{"name": "a", "type": "object"}]}, "type"),
        ({"tools__0__arguments": [{"name": "a", "type": "string", "pattern": "("}]}, "compile"),
        ({"tools__0__arguments": [{"name": "a", "type": "integer", "pattern": "x"}]}, "strings only"),
        ({"tools__0__arguments": [{"name": "a", "type": "string", "enum": [1]}]}, "enum"),
        ({"tools__0__arguments": [{"name": "a", "type": "integer", "minimum": 5, "maximum": 1}]}, "exceeds"),
        ({"tools__0__arguments": [{"name": "a", "type": "string"}, {"name": "a", "type": "string"}]}, "unique"),
        ({"tools__0__arguments": [{"name": "a", "type": "string", "colour": 1}]}, "unknown argument"),
        ({"tools__0__call_timeout_seconds": 0}, "call_timeout"),
        ({"tools__0__surprise": 1}, "unknown tool"),
    ],
)
def test_invalid_mappings(changes, match):
    with pytest.raises(ConfigurationError, match=match):
        mapping_from_json(mapping(**changes))


def test_duplicate_tool_names():
    doc = mapping()
    doc["tools"].append(copy.deepcopy(doc["tools"][0]))
    with pytest.raises(ConfigurationError, match="unique"):
        mapping_from_json(doc)


def test_unreadable_mapping_file(tmp_path):
    with pytest.raises(ConfigurationError, match="cannot read"):
        load_mapping(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    with pytest.raises(ConfigurationError, match="cannot read"):
        load_mapping(bad)


# --- host arguments -------------------------------------------------------------------


@pytest.fixture()
def tool():
    return mapping_from_json(MAPPING).tools[0]


def test_scope_is_fixed_arguments_plus_checked_host_arguments(tool):
    assert tool.scope_for({"account": "acct_42"}) == {"status": "unpaid", "account": "acct_42"}


@pytest.mark.parametrize(
    "arguments, match",
    [
        (None, "missing required arguments: account"),
        ({}, "missing required"),
        ([], "must be an object"),
        ({"account": "acct_42", "cursor": "c"}, "unexpected arguments: cursor"),
        ({"account": "acct_42", "status": "paid"}, "unexpected arguments: status"),
        ({"account": 42}, "account must be a string"),
        ({"account": "ACCT-SECRET-VALUE"}, "must match the pattern"),
        ({"account": "acct_" + "a" * 300}, "longer than"),
    ],
)
def test_host_arguments_are_checked_without_echoing_values(tool, arguments, match):
    with pytest.raises(ArgumentError, match=match) as exc:
        tool.scope_for(arguments)
    assert "SECRET" not in str(exc.value)


def test_argument_types():
    i = ArgumentSpec("n", "integer", minimum=1, maximum=10)
    assert i.problem(True) == "n must be a integer"  # a boolean is not an integer
    assert i.problem(0) and i.problem(11) and i.problem(5) is None
    b = ArgumentSpec("flag", "boolean")
    assert b.problem(1) and b.problem(False) is None
    e = ArgumentSpec("state", "string", enum=["open", "closed"])
    assert e.problem("all") and e.problem("open") is None


def test_input_schema_forbids_extra_arguments(tool):
    assert tool.input_schema() == {
        "type": "object",
        "properties": {"account": {"type": "string", "maxLength": 256, "pattern": "^(?:acct_[a-z0-9_]{1,32})$"}},
        "required": ["account"],
        "additionalProperties": False,
    }


# --- upstream process and result fields ---------------------------------------------------


def test_child_environment_carries_only_named_variables():
    up = UpstreamServer(name="u", protocol_version="2026-07-28", command="x", env={"MODE": "ro"}, env_from=("TOKEN",))
    assert up.child_environment({"TOKEN": "s3cret", "HOME": "/h", "AWS_SECRET": "no"}) == {"MODE": "ro", "TOKEN": "s3cret"}
    with pytest.raises(ConfigurationError, match="TOKEN"):
        up.child_environment({})


def test_result_fields_follow_the_contract():
    assert result_fields(CursorContract(name="c")) == {"data", "has_more", "next_cursor"}
    assert result_fields(CursorContract(name="c", cursor_source="last_key", next_cursor_field=None,
                                        incomplete_field="incomplete")) == {"data", "has_more", "incomplete"}
    assert result_fields(OffsetContract(name="o", items_field="items", returned_offset_field="offset")) == {
        "items", "total", "offset"}
