# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: FastMCP transport exposing the four ToolGate meta-tools over MCP.
# Connections: gateway does the work, this module only binds it to MCP.

from __future__ import annotations

from typing import Any

from toolgate.gateway import ToolGate
from toolgate.toolspec import ToolError


def build_mcp_server(gateway: ToolGate, agent_id: str, name: str = "ToolGate"):
    """Bind one agent identity to an MCP server with four meta-tools.

    Identity is fixed at connection time, never taken from tool arguments,
    so an agent cannot ask to be someone else mid-session.
    """
    try:
        from fastmcp import FastMCP
    except ImportError as exc:
        raise ToolError(
            "fastmcp is not installed: pip install 'toolgate[mcp]'"
        ) from exc

    mcp = FastMCP(name)

    @mcp.tool
    def discover_server(query: str = "", limit: int = 10) -> list[dict[str, Any]]:
        """Find servers matching a plain-language need. Only granted servers appear."""
        return gateway.discover_server(agent_id, query, limit)

    @mcp.tool
    def discover_tools(server_id: str, query: str = "") -> list[dict[str, Any]]:
        """List granted tools on one server, without loading their schemas."""
        return gateway.discover_tools(agent_id, server_id, query)

    @mcp.tool
    def get_tool_schema(tool_id: str) -> dict[str, Any]:
        """Load the full input schema for one granted tool, e.g. crm:get_customer."""
        return gateway.get_tool_schema(agent_id, tool_id)

    @mcp.tool
    def invoke_tool(tool_id: str, arguments: dict[str, Any] | None = None) -> Any:
        """Call one granted tool through ToolGate with validated arguments."""
        return gateway.invoke_tool(agent_id, tool_id, arguments)

    return mcp
