"""Validated configuration: collection limits and the delivery policy."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Any


class ConfigurationError(ValueError):
    """Invalid configuration. Raised before any page is fetched, never as a
    substitute for a BLOCK decision."""


def _positive_int(name: str, value: Any, maximum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ConfigurationError(f"{name} must be an integer from 1 to {maximum}")


def _seconds(name: str, value: Any, *, minimum: float, maximum: float, inclusive_min: bool) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ConfigurationError(f"{name} must be a finite number of seconds")
    too_small = value < minimum if inclusive_min else value <= minimum
    if too_small or value > maximum:
        raise ConfigurationError(f"{name} is outside its allowed range")


@dataclass(frozen=True)
class Limits:
    """Bounds on one collection. Exactly reaching a bound on a verified
    terminal page succeeds; needing more than a bound allows does not."""

    max_pages: int = 32
    max_records: int = 3000
    max_attempts_per_page: int = 2
    deadline_seconds: float = 10.0
    max_output_bytes: int = 1_048_576
    retry_delay_seconds: float = 0.05

    def __post_init__(self) -> None:
        _positive_int("max_pages", self.max_pages, 100_000)
        _positive_int("max_records", self.max_records, 10_000_000)
        _positive_int("max_attempts_per_page", self.max_attempts_per_page, 10)
        _positive_int("max_output_bytes", self.max_output_bytes, 1 << 30)
        _seconds("deadline_seconds", self.deadline_seconds, minimum=0, maximum=3600, inclusive_min=False)
        _seconds(
            "retry_delay_seconds",
            self.retry_delay_seconds,
            minimum=0,
            maximum=min(30.0, float(self.deadline_seconds)),
            inclusive_min=True,
        )

    def to_json(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_json(cls, data: Any) -> Limits:
        return _from_json(cls, data)


@dataclass(frozen=True)
class Policy:
    """What must hold before a result set may be used.

    The default allows a clean count match, or supported exhaustion, whose
    serialized payload fits the budget. Each ``require_*`` flag only tightens
    the default; an assurance the source cannot provide blocks rather than
    falling back to a weaker check.
    """

    policy_id: str = "resultfence.default"
    version: str = "1"
    require_total: bool = False
    require_snapshot: bool = False
    require_handoff: bool = False
    expose_counts: bool = True

    def __post_init__(self) -> None:
        for name in ("policy_id", "version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ConfigurationError(f"{name} must be a nonempty string")
        for name in ("require_total", "require_snapshot", "require_handoff", "expose_counts"):
            if not isinstance(getattr(self, name), bool):
                raise ConfigurationError(f"{name} must be a boolean")

    def to_json(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_json(cls, data: Any) -> Policy:
        return _from_json(cls, data)


def _from_json(cls: Any, data: Any) -> Any:
    if not isinstance(data, dict):
        raise ConfigurationError(f"{cls.__name__} must be an object")
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigurationError(f"unknown {cls.__name__} fields: {sorted(unknown)}")
    return cls(**data)
