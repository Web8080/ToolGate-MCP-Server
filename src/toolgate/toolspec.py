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


def validate_arguments(spec: ToolSpec, arguments: dict[str, Any]) -> None:
    """Reject unknown fields, missing required fields and wrong primitive types."""
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object")
    properties = spec.input_schema.get("properties", {})
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise ToolError(f"unknown fields: {', '.join(unknown)}")
    for name in spec.input_schema.get("required", []):
        if name not in arguments or arguments[name] in (None, ""):
            raise ToolError(f"missing required field: {name}")
    for name, value in arguments.items():
        expected = properties[name].get("type")
        py_type = _TYPES.get(expected)
        if py_type is None:
            continue
        if expected == "integer" and isinstance(value, bool):
            raise ToolError(f"field {name} must be integer")
        if not isinstance(value, py_type):
            raise ToolError(f"field {name} must be {expected}")
        if expected == "string" and properties[name].get("enum") and value not in properties[name]["enum"]:
            raise ToolError(f"field {name} must be one of {properties[name]['enum']}")
