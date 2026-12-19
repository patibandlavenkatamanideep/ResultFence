"""The operator's mapping from fenced MCP tools to one upstream MCP server.

Pure configuration and argument checking; it imports nothing from the MCP
SDK. Everything ResultFence trusts about an upstream tool is stated here by
the operator: that it is read-only, how its input continues, where its
result metadata lives. Nothing is inferred from the upstream's own text.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import MISSING, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Union

from .config import ConfigurationError, Limits, Policy
from .contracts import CursorContract, OffsetContract, contract_from_json
from .model import DeliveryMode

MAPPING_SCHEMA = "resultfence.mcp-mapping.v1"
SDK_REQUIREMENT = "mcp==2.3.0"
# Revisions the upstream connection may be pinned to. 2025-11-25 is reached
# through the initialize handshake; 2026-07-28 uses per-request envelopes.
PINNED_PROTOCOLS = ("2025-11-25", "2026-07-28")

_TOOL_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_ARG_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_ARG_TYPES = ("string", "integer", "boolean")
_SCALARS = (str, int, float, bool, type(None))

FencedContract = Union[CursorContract, OffsetContract]


class ArgumentError(ValueError):
    """A host's arguments do not fit the fenced tool's declared inputs. The
    message names arguments, never their values."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigurationError(message)


def _strict_keys(data: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(data) - allowed
    _require(not unknown, f"unknown {where} fields: {sorted(unknown)}")


def _build(cls: Any, body: Mapping[str, Any], where: str) -> Any:
    required = [
        name for name, f in cls.__dataclass_fields__.items()
        if f.init and f.default is MISSING and f.default_factory is MISSING  # type: ignore[misc]
    ]
    missing = [name for name in required if name not in body]
    _require(not missing, f"{where} is missing required fields: {missing}")
    return cls(**body)


def _text(value: Any, name: str, *, limit: int = 1024) -> str:
    _require(isinstance(value, str) and value.strip() != "" and len(value) <= limit, f"{name} must be a nonempty string")
    return value


@dataclass(frozen=True)
class ArgumentSpec:
    """One argument the host supplies. It becomes part of the approved query
    scope, so it is typed and bounded; continuation is never a host argument."""

    name: str
    type: str
    required: bool = True
    description: str | None = None
    enum: tuple[Any, ...] | None = None
    pattern: str | None = None  # strings only; must match the whole value
    max_length: int = 256  # strings only
    minimum: int | None = None  # integers only
    maximum: int | None = None

    def __post_init__(self) -> None:
        _require(isinstance(self.name, str) and bool(_ARG_NAME.fullmatch(self.name)), "argument names must be identifiers")
        _require(self.type in _ARG_TYPES, f"argument {self.name}: type must be one of {_ARG_TYPES}")
        _require(isinstance(self.required, bool), f"argument {self.name}: required must be a boolean")
        if self.description is not None:
            _text(self.description, f"argument {self.name}: description")
        if self.enum is not None:
            object.__setattr__(self, "enum", tuple(self.enum))
            _require(len(self.enum) > 0, f"argument {self.name}: enum must not be empty")
            for value in self.enum:
                _require(self._type_ok(value), f"argument {self.name}: enum values must be of type {self.type}")
        if self.pattern is not None:
            _require(self.type == "string", f"argument {self.name}: pattern applies to strings only")
            try:
                re.compile(self.pattern)
            except (re.error, TypeError) as exc:
                raise ConfigurationError(f"argument {self.name}: pattern does not compile") from exc
        _require(
            not isinstance(self.max_length, bool) and isinstance(self.max_length, int) and 1 <= self.max_length <= 4096,
            f"argument {self.name}: max_length must be an integer from 1 to 4096",
        )
        for bound in ("minimum", "maximum"):
            value = getattr(self, bound)
            if value is not None:
                _require(self.type == "integer", f"argument {self.name}: {bound} applies to integers only")
                _require(not isinstance(value, bool) and isinstance(value, int), f"argument {self.name}: {bound} must be an integer")
        if self.minimum is not None and self.maximum is not None:
            _require(self.minimum <= self.maximum, f"argument {self.name}: minimum exceeds maximum")

    def _type_ok(self, value: Any) -> bool:
        if self.type == "string":
            return isinstance(value, str)
        if self.type == "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        return isinstance(value, bool)

    def problem(self, value: Any) -> str | None:
        """Why ``value`` is unacceptable, without quoting it; None if fine."""
        if not self._type_ok(value):
            return f"{self.name} must be a {self.type}"
        if self.enum is not None and value not in self.enum:
            return f"{self.name} must be one of the allowed values"
        if self.type == "string":
            if len(value) > self.max_length:
                return f"{self.name} is longer than {self.max_length} characters"
            if self.pattern is not None and not re.fullmatch(self.pattern, value):
                return f"{self.name} must match the pattern {self.pattern}"
        if self.minimum is not None and value < self.minimum:
            return f"{self.name} must be at least {self.minimum}"
        if self.maximum is not None and value > self.maximum:
            return f"{self.name} must be at most {self.maximum}"
        return None

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type}
        if self.description:
            out["description"] = self.description
        if self.enum is not None:
            out["enum"] = list(self.enum)
        if self.type == "string":
            out["maxLength"] = self.max_length
            if self.pattern is not None:
                out["pattern"] = f"^(?:{self.pattern})$"
        if self.minimum is not None:
            out["minimum"] = self.minimum
        if self.maximum is not None:
            out["maximum"] = self.maximum
        return out

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "type": self.type, "required": self.required}
        for key in ("description", "pattern", "minimum", "maximum"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        if self.enum is not None:
            out["enum"] = list(self.enum)
        if self.type == "string" and self.max_length != 256:
            out["max_length"] = self.max_length
        return out

    @classmethod
    def from_json(cls, data: Any) -> ArgumentSpec:
        _require(isinstance(data, dict), "each argument must be an object")
        _strict_keys(data, {f for f in cls.__dataclass_fields__}, "argument")
        return _build(cls, data, "argument")


@dataclass(frozen=True)
class UpstreamServer:
    """How to start the upstream MCP server over stdio, and which protocol
    revision the connection must negotiate. The child process receives only
    the MCP SDK's safe default environment, ``env`` (static, non-secret), and
    the variables named in ``env_from``, copied from this process at start."""

    name: str
    protocol_version: str
    command: str
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    env_from: tuple[str, ...] = ()
    cwd: str | None = None
    connect_timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        _require(isinstance(self.name, str) and bool(_TOOL_NAME.fullmatch(self.name)), "upstream name must be a short identifier")
        _require(
            self.protocol_version in PINNED_PROTOCOLS,
            f"protocol_version must be pinned to one of {list(PINNED_PROTOCOLS)}",
        )
        _text(self.command, "upstream command")
        object.__setattr__(self, "args", tuple(self.args))
        _require(all(isinstance(a, str) for a in self.args), "upstream args must be strings")
        env = dict(self.env)
        _require(
            all(isinstance(k, str) and _ENV_NAME.fullmatch(k) and isinstance(v, str) for k, v in env.items()),
            "upstream env must map variable names to strings",
        )
        object.__setattr__(self, "env", MappingProxyType(env))
        object.__setattr__(self, "env_from", tuple(self.env_from))
        _require(
            all(isinstance(n, str) and _ENV_NAME.fullmatch(n) for n in self.env_from),
            "env_from must list environment variable names",
        )
        _require(not set(self.env_from) & set(env), "a variable cannot be both static env and env_from")
        if self.cwd is not None:
            _text(self.cwd, "upstream cwd", limit=4096)
        t = self.connect_timeout_seconds
        _require(
            not isinstance(t, bool) and isinstance(t, (int, float)) and math.isfinite(t) and 0 < t <= 300,
            "connect_timeout_seconds must be a number of seconds from 0 to 300",
        )

    def child_environment(self, environ: Mapping[str, str]) -> dict[str, str]:
        """Extra variables for the child: static ``env`` plus ``env_from``
        values read now. A missing named variable is a configuration error."""
        out = dict(self.env)
        missing = [n for n in self.env_from if not environ.get(n)]
        _require(not missing, f"environment variables for the upstream are not set: {missing}")
        out.update({n: environ[n] for n in self.env_from})
        return out

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "protocol_version": self.protocol_version,
            "command": self.command,
            "args": list(self.args),
        }
        if self.env:
            out["env"] = dict(self.env)
        if self.env_from:
            out["env_from"] = list(self.env_from)
        if self.cwd is not None:
            out["cwd"] = self.cwd
        if self.connect_timeout_seconds != 30.0:
            out["connect_timeout_seconds"] = self.connect_timeout_seconds
        return out

    @classmethod
    def from_json(cls, data: Any) -> UpstreamServer:
        _require(isinstance(data, dict), "upstream must be an object")
        _strict_keys(data, {f for f in cls.__dataclass_fields__}, "upstream")
        return _build(cls, data, "upstream")


def result_fields(contract: FencedContract) -> frozenset[str]:
    """Top-level fields of the upstream's structured result that the contract
    reads. The upstream's output schema must declare every one."""
    names: list[str | None] = [contract.items_field, contract.snapshot_field, contract.incomplete_field]
    if isinstance(contract, CursorContract):
        names += [contract.has_more_field, contract.next_cursor_field, contract.total_field, contract.total_exact_field]
    else:
        names += [contract.total_field, contract.total_exact_field, contract.returned_offset_field]
    return frozenset(n for n in names if n is not None)


@dataclass(frozen=True)
class ToolMapping:
    """One fenced tool: what the host may call, and the single upstream tool
    it is collected from under a declared contract.

    ``delivery_mode`` is ``records`` (default: the verified records, verbatim)
    or ``count`` (only the verified count and gate metadata). It is fixed
    here, by the operator; it is not a tool argument, so a host cannot switch
    it per call. Count-only counts every record the approved query returns,
    so a filter such as ``state=open`` belongs in ``fixed_arguments``."""

    name: str
    description: str
    upstream_tool: str
    contract: FencedContract
    arguments: tuple[ArgumentSpec, ...] = ()
    fixed_arguments: Mapping[str, Any] = field(default_factory=dict)
    read_only: bool = False
    retryable: bool = False
    call_timeout_seconds: float = 5.0
    policy: Policy = field(default_factory=Policy)
    limits: Limits = field(default_factory=Limits)
    delivery_mode: DeliveryMode = DeliveryMode.RECORDS

    def __post_init__(self) -> None:
        _require(isinstance(self.name, str) and bool(_TOOL_NAME.fullmatch(self.name)), "tool names must be 1-64 of A-Z a-z 0-9 _ . -")
        _text(self.description, f"tool {self.name}: description", limit=2048)
        _require(
            isinstance(self.upstream_tool, str) and bool(_TOOL_NAME.fullmatch(self.upstream_tool)),
            f"tool {self.name}: upstream_tool must be a tool name",
        )
        _require(
            self.read_only is True,
            f"tool {self.name}: only a tool the operator declares read_only can be fenced; "
            "a side-effecting tool is never called or repeated",
        )
        _require(isinstance(self.retryable, bool), f"tool {self.name}: retryable must be a boolean")
        _require(
            isinstance(self.contract, (CursorContract, OffsetContract)),
            f"tool {self.name}: MCP results carry no headers, so the contract must be cursor or offset",
        )
        _require(isinstance(self.policy, Policy) and isinstance(self.limits, Limits), f"tool {self.name}: bad policy or limits")
        try:
            object.__setattr__(self, "delivery_mode", DeliveryMode(self.delivery_mode))
        except (TypeError, ValueError):
            raise ConfigurationError(f"tool {self.name}: delivery_mode must be 'records' or 'count'") from None
        _require(
            not self.policy.require_handoff,
            f"tool {self.name}: require_handoff needs an instrumented recipient, and an MCP host is not one",
        )
        t = self.call_timeout_seconds
        _require(
            not isinstance(t, bool) and isinstance(t, (int, float)) and math.isfinite(t) and 0 < t <= 600,
            f"tool {self.name}: call_timeout_seconds must be a number of seconds from 0 to 600",
        )
        object.__setattr__(self, "arguments", tuple(self.arguments))
        names = [a.name for a in self.arguments]
        _require(len(names) == len(set(names)), f"tool {self.name}: argument names must be unique")
        fixed = dict(self.fixed_arguments)
        _require(all(isinstance(k, str) and _ARG_NAME.fullmatch(k) for k in fixed), f"tool {self.name}: fixed argument names must be identifiers")
        for value in fixed.values():
            ok = isinstance(value, _SCALARS) or (isinstance(value, list) and all(isinstance(v, _SCALARS) for v in value))
            _require(ok, f"tool {self.name}: fixed arguments must be JSON scalars or lists of scalars")
        object.__setattr__(self, "fixed_arguments", MappingProxyType(fixed))
        _require(not set(names) & set(fixed), f"tool {self.name}: a host argument cannot override a fixed argument")
        continuation = set(self.contract.continuation_params)
        clash = (set(names) | set(fixed)) & continuation
        _require(not clash, f"tool {self.name}: continuation parameters {sorted(clash)} belong to the contract, not to arguments")

    @property
    def request_fields(self) -> frozenset[str]:
        """Every argument name ResultFence may send to the upstream tool."""
        return frozenset(self.fixed_arguments) | {a.name for a in self.arguments} | set(self.contract.continuation_params)

    @property
    def result_fields(self) -> frozenset[str]:
        return result_fields(self.contract)

    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {a.name: a.schema() for a in self.arguments},
            "required": [a.name for a in self.arguments if a.required],
            "additionalProperties": False,
        }

    def scope_for(self, arguments: Any) -> dict[str, Any]:
        """The approved query scope for one call: fixed arguments plus the
        host's checked arguments. Continuation is added per page, never here."""
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, Mapping):
            raise ArgumentError("arguments must be an object")
        specs = {a.name: a for a in self.arguments}
        unexpected = sorted(set(arguments) - set(specs))
        if unexpected:
            raise ArgumentError(f"unexpected arguments: {', '.join(map(str, unexpected))}")
        missing = [a.name for a in self.arguments if a.required and a.name not in arguments]
        if missing:
            raise ArgumentError(f"missing required arguments: {', '.join(missing)}")
        problems = [p for name, value in arguments.items() if (p := specs[name].problem(value))]
        if problems:
            raise ArgumentError("; ".join(problems))
        return {**self.fixed_arguments, **arguments}

    def to_json(self) -> dict[str, Any]:
        out = {
            "name": self.name,
            "description": self.description,
            "upstream_tool": self.upstream_tool,
            "read_only": self.read_only,
            "retryable": self.retryable,
            "call_timeout_seconds": self.call_timeout_seconds,
            "arguments": [a.to_json() for a in self.arguments],
            "fixed_arguments": dict(self.fixed_arguments),
            "contract": self.contract.to_json(),
            "policy": self.policy.to_json(),
            "limits": self.limits.to_json(),
        }
        # Written only when set, so a full-record mapping reads the same in
        # 0.1.0rc1, which refuses a count-only one as an unknown field.
        if self.delivery_mode is not DeliveryMode.RECORDS:
            out["delivery_mode"] = self.delivery_mode.value
        return out

    @classmethod
    def from_json(cls, data: Any) -> ToolMapping:
        _require(isinstance(data, dict), "each tool must be an object")
        _strict_keys(data, {f for f in cls.__dataclass_fields__}, "tool")
        body = dict(data)
        _require("contract" in body, "each tool needs a contract")
        body["contract"] = contract_from_json(body["contract"])
        if "arguments" in body:
            _require(isinstance(body["arguments"], list), "arguments must be a list")
            body["arguments"] = tuple(ArgumentSpec.from_json(a) for a in body["arguments"])
        if "fixed_arguments" in body:
            _require(isinstance(body["fixed_arguments"], dict), "fixed_arguments must be an object")
        if "policy" in body:
            body["policy"] = Policy.from_json(body["policy"])
        if "limits" in body:
            body["limits"] = Limits.from_json(body["limits"])
        return _build(cls, body, "tool")


@dataclass(frozen=True)
class McpMapping:
    server_name: str
    upstream: UpstreamServer
    tools: tuple[ToolMapping, ...]

    def __post_init__(self) -> None:
        _require(isinstance(self.server_name, str) and bool(_TOOL_NAME.fullmatch(self.server_name)), "server_name must be a short identifier")
        _require(isinstance(self.upstream, UpstreamServer), "upstream must be an UpstreamServer")
        object.__setattr__(self, "tools", tuple(self.tools))
        _require(len(self.tools) > 0, "map at least one tool")
        _require(all(isinstance(t, ToolMapping) for t in self.tools), "tools must be ToolMapping objects")
        names = [t.name for t in self.tools]
        _require(len(names) == len(set(names)), "fenced tool names must be unique")

    def tool(self, name: str) -> ToolMapping | None:
        return next((t for t in self.tools if t.name == name), None)

    def to_json(self) -> dict[str, Any]:
        return {
            "mapping_schema": MAPPING_SCHEMA,
            "server_name": self.server_name,
            "upstream": self.upstream.to_json(),
            "tools": [t.to_json() for t in self.tools],
        }


def mapping_from_json(data: Any) -> McpMapping:
    _require(isinstance(data, dict), "a mapping must be a JSON object")
    _require(data.get("mapping_schema") == MAPPING_SCHEMA, f"mapping_schema must be {MAPPING_SCHEMA!r}")
    _strict_keys(data, {"mapping_schema", "server_name", "upstream", "tools"}, "mapping")
    tools = data.get("tools")
    _require(isinstance(tools, list), "tools must be a list")
    return McpMapping(
        server_name=data.get("server_name", "resultfence"),
        upstream=UpstreamServer.from_json(data.get("upstream")),
        tools=tuple(ToolMapping.from_json(t) for t in tools),
    )


def load_mapping(path: str | Path) -> McpMapping:
    try:
        text = Path(path).read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ConfigurationError(f"cannot read mapping {str(path)!r}: {type(exc).__name__}") from exc
    return mapping_from_json(data)
