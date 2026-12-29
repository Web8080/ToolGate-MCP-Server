# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tool definitions, risk tiers and argument validation shared by every backend.
# Connections: backends define ToolSpec values, registry stores them, gateway enforces them.

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class RiskTier(str, Enum):
    READ = "read"
    WRITE = "write"
    DANGEROUS = "dangerous"


class ToolError(Exception):
    """Raised for unknown tools, invalid arguments and missing records."""


@dataclass(frozen=True)
class ToolSpec:
    server_id: str
    name: str
    description: str
    input_schema: dict[str, Any]
    risk_tier: RiskTier = RiskTier.READ
    handler: Callable[..., Any] | None = field(default=None, compare=False, repr=False)

    @property
    def tool_id(self) -> str:
        return f"{self.server_id}:{self.name}"

    def public_dict(self) -> dict[str, Any]:
        return {
            "tool_id": self.tool_id,
            "server_id": self.server_id,
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "risk_tier": self.risk_tier.value,
        }


def schema(properties: dict[str, dict[str, Any]], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


def string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def integer(description: str) -> dict[str, Any]:
    return {"type": "integer", "description": description}


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def _validate_value(name: str, value: Any, rule: dict[str, Any]) -> None:
    expected = rule.get("type")
    py_type = _TYPES.get(expected)
    if py_type is not None:
        if expected in ("integer", "number") and isinstance(value, bool):
            raise ToolError(f"field {name} must be {expected}")
        if not isinstance(value, py_type):
            raise ToolError(f"field {name} must be {expected}")
    if rule.get("enum") is not None and value not in rule["enum"]:
        raise ToolError(f"field {name} must be one of {rule['enum']}")
    if expected == "object" and isinstance(value, dict):
        validate_against_schema(rule, value, prefix=f"{name}.")
    if expected == "array" and isinstance(value, list) and rule.get("items"):
        for index, item in enumerate(value):
            _validate_value(f"{name}[{index}]", item, rule["items"])


def validate_against_schema(input_schema: dict[str, Any], arguments: Any,
                            prefix: str = "") -> None:
    """Validate arguments against a stored JSON schema, deny by default.

    Unknown fields are rejected unless the schema explicitly sets
    additionalProperties to true. Missing required fields, wrong types
    (booleans are not integers) and bad enum values are rejected before
    any handler or approval request is created.
    """
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object")
    properties = input_schema.get("properties", {})
    if input_schema.get("additionalProperties") is not True:
        unknown = sorted(set(arguments) - set(properties))
        if unknown:
            raise ToolError(f"unknown fields: {', '.join(prefix + name for name in unknown)}")
    for name in input_schema.get("required", []):
        if name not in arguments or arguments[name] in (None, ""):
            raise ToolError(f"missing required field: {prefix}{name}")
    for name, value in arguments.items():
        if name in properties:
            _validate_value(prefix + name, value, properties[name])


def validate_arguments(spec: ToolSpec, arguments: dict[str, Any]) -> None:
    """Backend-side check against the tool definition. The gateway also
    validates against the schema stored in the registry before forwarding."""
    validate_against_schema(spec.input_schema, arguments)
