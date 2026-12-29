# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Base class for backend MCP servers: tool listing and validated invocation.
# Connections: crm, billing, support, documents and operations servers extend this class.

from __future__ import annotations

import copy
from typing import Any

from toolgate.toolspec import ToolError, ToolSpec, validate_arguments


class BackendServer:
    """One business area exposed as MCP tools over fictional seed data.

    Each instance deep-copies its seed store, so a delete or refund in one
    test or session never leaks into another.
    """

    server_id: str = ""
    name: str = ""
    description: str = ""
    version: str = "0.1.0"

    def __init__(self, store: dict[str, Any]):
        self.store = copy.deepcopy(store)
        self._tools: dict[str, ToolSpec] = {}
        self.register_tools()

    def register_tools(self) -> None:
        raise NotImplementedError

    def add(self, spec: ToolSpec) -> None:
        if spec.server_id != self.server_id:
            raise ToolError(f"tool {spec.name} belongs to {spec.server_id}, not {self.server_id}")
        if spec.name in self._tools:
            raise ToolError(f"duplicate tool: {spec.name}")
        self._tools[spec.name] = spec

    def list_tools(self) -> list[ToolSpec]:
        return [self._tools[name] for name in sorted(self._tools)]

    def get_tool(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError:
            raise ToolError(f"unknown tool on {self.server_id}: {name}") from None

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        spec = self.get_tool(name)
        arguments = arguments or {}
        validate_arguments(spec, arguments)
        if spec.handler is None:
            raise ToolError(f"tool has no handler: {spec.tool_id}")
        return spec.handler(self.store, **arguments)

    def describe(self) -> dict[str, Any]:
        return {
            "server_id": self.server_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "tool_count": len(self._tools),
        }
