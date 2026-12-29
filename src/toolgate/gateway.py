# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: ToolGate gateway: the four meta-tools agents actually see.
# Connections: registry holds grants and the FTS index, backends execute calls.

from __future__ import annotations

import json
from typing import Any

from toolgate.backends.base import BackendServer
from toolgate.discovery import fts_query
from toolgate.registry import Registry
from toolgate.toolspec import ToolError

# The only tools an agent ever loads into its prompt. Everything else is
# discovered on demand, which is where the token saving comes from.
META_TOOLS: list[dict[str, Any]] = [
    {
        "name": "discover_server",
        "description": "Find servers matching a plain-language need. "
                       "Only servers you are granted are returned.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string",
                          "description": "What you need, in plain language. Empty lists all."},
                "limit": {"type": "integer", "description": "Maximum servers to return."},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "discover_tools",
        "description": "List the tools you may use on one server, without loading schemas.",
        "input_schema": {
            "type": "object",
            "properties": {
                "server_id": {"type": "string", "description": "Server from discover_server."},
                "query": {"type": "string",
                          "description": "Optional plain-language filter, ranked by relevance."},
            },
            "required": ["server_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_tool_schema",
        "description": "Load the full input schema for one granted tool.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string",
                            "description": "Tool identifier, for example crm:get_customer."},
            },
            "required": ["tool_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "invoke_tool",
        "description": "Call one granted tool through ToolGate with validated arguments.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string",
                            "description": "Tool identifier, for example crm:get_customer."},
                "arguments": {"type": "object", "description": "Arguments matching the schema."},
            },
            "required": ["tool_id"],
            "additionalProperties": False,
        },
    },
]

# A tool is visible when it is enabled, some grant allows it (server-level
# or tool-level, allow or approval), and no grant denies it. Deny wins.
_VISIBLE = """
    t.enabled = 1
    AND EXISTS (
        SELECT 1 FROM grants g
        WHERE g.agent_id = :agent AND g.server_id = t.server_id
          AND (g.tool_id IS NULL OR g.tool_id = t.tool_id)
          AND g.effect IN ('allow', 'approval')
    )
    AND NOT EXISTS (
        SELECT 1 FROM grants g
        WHERE g.agent_id = :agent AND g.server_id = t.server_id
          AND (g.tool_id IS NULL OR g.tool_id = t.tool_id)
          AND g.effect = 'deny'
    )
"""


class ToolGate:
    """Deny by default: ungranted servers and tools are hidden, not refused.

    Hiding matters. An agent that cannot see a tool cannot ask for it, and
    a schema lookup for a hidden tool returns the same "not found" as a
    tool that does not exist, so discovery leaks nothing.
    """

    def __init__(self, registry: Registry, backends: list[BackendServer]):
        self.registry = registry
        self.backends = {backend.server_id: backend for backend in backends}

    def _require_agent(self, agent_id: str) -> dict[str, Any]:
        agent = self.registry.get_agent(agent_id)
        if agent is None:
            raise ToolError(f"unknown agent: {agent_id}")
        return agent

    def _effect(self, agent_id: str, tool: dict[str, Any]) -> str | None:
        """Effective grant effect: deny beats approval beats allow."""
        effects = {
            row[0]
            for row in self.registry.conn.execute(
                "SELECT effect FROM grants WHERE agent_id=? AND server_id=? "
                "AND (tool_id IS NULL OR tool_id=?)",
                (agent_id, tool["server_id"], tool["tool_id"]),
            )
        }
        for effect in ("deny", "approval", "allow"):
            if effect in effects:
                return effect
        return None

    def _visible_tool(self, agent_id: str, tool_id: str) -> dict[str, Any] | None:
        row = self.registry.conn.execute(
            f"SELECT t.* FROM tools t WHERE t.tool_id = :tool AND {_VISIBLE}",
            {"agent": agent_id, "tool": tool_id},
        ).fetchone()
        if row is None:
            return None
        tool = dict(row)
        tool["input_schema"] = json.loads(tool.pop("input_schema_json"))
        return tool

    def discover_server(self, agent_id: str, query: str = "", limit: int = 10) -> list[dict[str, Any]]:
        """Granted servers matching a plain-language need, BM25 ranked."""
        self._require_agent(agent_id)
        match = fts_query(query) if query else ""
        if match:
            rows = self.registry.conn.execute(
                f"""
                WITH hits AS MATERIALIZED (
                    SELECT server_id, bm25(servers_fts) AS rank
                    FROM servers_fts WHERE servers_fts MATCH :match
                )
                SELECT s.server_id, s.name, s.description,
                       COUNT(t.tool_id) AS visible_tools, hits.rank AS rank
                FROM hits
                JOIN servers s ON s.server_id = hits.server_id
                JOIN tools t ON t.server_id = s.server_id AND {_VISIBLE}
                WHERE s.enabled = 1
                GROUP BY s.server_id
                ORDER BY rank
                LIMIT :limit
                """,
                {"agent": agent_id, "match": match, "limit": limit},
            ).fetchall()
        else:
            rows = self.registry.conn.execute(
                f"""
                SELECT s.server_id, s.name, s.description,
                       COUNT(t.tool_id) AS visible_tools, 0.0 AS rank
                FROM servers s
                JOIN tools t ON t.server_id = s.server_id AND {_VISIBLE}
                WHERE s.enabled = 1
                GROUP BY s.server_id
                ORDER BY s.server_id
                LIMIT :limit
                """,
                {"agent": agent_id, "limit": limit},
            ).fetchall()
        return [dict(row) for row in rows]

    def discover_tools(self, agent_id: str, server_id: str,
                       query: str = "") -> list[dict[str, Any]]:
        """Granted, enabled tools on one server. No schemas: that is the point."""
        self._require_agent(agent_id)
        match = fts_query(query) if query else ""
        if match:
            rows = self.registry.conn.execute(
                f"""
                SELECT t.tool_id, t.server_id, t.name, t.description, t.risk_tier,
                       bm25(tools_fts) AS rank
                FROM tools_fts
                JOIN tools t ON t.tool_id = tools_fts.tool_id
                WHERE tools_fts MATCH :match AND t.server_id = :server AND {_VISIBLE}
                ORDER BY rank
                """,
                {"agent": agent_id, "server": server_id, "match": match},
            ).fetchall()
        else:
            rows = self.registry.conn.execute(
                f"""
                SELECT t.tool_id, t.server_id, t.name, t.description, t.risk_tier,
                       0.0 AS rank
                FROM tools t
                WHERE t.server_id = :server AND {_VISIBLE}
                ORDER BY t.name
                """,
                {"agent": agent_id, "server": server_id},
            ).fetchall()
        tools = []
        for row in rows:
            tool = dict(row)
            tool["effect"] = self._effect(agent_id, tool)
            tools.append(tool)
        return tools

    def search_tools(self, agent_id: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Granted tools matching a need across every server, BM25 ranked."""
        self._require_agent(agent_id)
        match = fts_query(query)
        if not match:
            return []
        rows = self.registry.conn.execute(
            f"""
            SELECT t.tool_id, t.server_id, t.name, t.description, t.risk_tier,
                   bm25(tools_fts) AS rank
            FROM tools_fts
            JOIN tools t ON t.tool_id = tools_fts.tool_id
            WHERE tools_fts MATCH :match AND {_VISIBLE}
            ORDER BY rank
            LIMIT :limit
            """,
            {"agent": agent_id, "match": match, "limit": limit},
        ).fetchall()
        return [dict(row) for row in rows]

    def get_tool_schema(self, agent_id: str, tool_id: str) -> dict[str, Any]:
        """One tool definition, only if the agent is granted it."""
        self._require_agent(agent_id)
        tool = self._visible_tool(agent_id, tool_id)
        if tool is None:
            raise ToolError(f"tool not found: {tool_id}")
        return {
            "tool_id": tool["tool_id"],
            "server_id": tool["server_id"],
            "name": tool["name"],
            "description": tool["description"],
            "risk_tier": tool["risk_tier"],
            "effect": self._effect(agent_id, tool),
            "input_schema": tool["input_schema"],
        }

    def invoke_tool(self, agent_id: str, tool_id: str,
                    arguments: dict[str, Any] | None = None) -> Any:
        """Forward one granted call to its backend after identity and grant checks.

        Approval-gated tools stop here until the approval flow lands in the
        next stage. Argument validation runs against the stored schema via
        the backend, unknown fields included.
        """
        self._require_agent(agent_id)
        tool = self._visible_tool(agent_id, tool_id)
        if tool is None:
            raise ToolError(f"tool not found: {tool_id}")
        if self._effect(agent_id, tool) == "approval":
            raise ToolError(f"tool requires human approval: {tool_id}")
        backend = self.backends.get(tool["server_id"])
        if backend is None:
            raise ToolError(f"backend unavailable: {tool['server_id']}")
        return backend.call_tool(tool["name"], arguments or {})
