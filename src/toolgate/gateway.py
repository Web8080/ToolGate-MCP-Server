# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: ToolGate gateway: the four meta-tools agents actually see, with the
# invoke path, human approval, rate limits, audit and redaction enforced here.
# Connections: registry holds grants, approvals and audit, backends execute calls.

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta
from typing import Any, Callable

from toolgate.audit import AuditLog, iso_utc, utc_now
from toolgate.backends.base import BackendServer
from toolgate.discovery import fts_query
from toolgate.redaction import project_result
from toolgate.registry import Registry
from toolgate.toolspec import ToolError, validate_against_schema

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
        SELECT 1 FROM servers s WHERE s.server_id = t.server_id AND s.enabled = 1
    )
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

RATE_WINDOW_SECONDS = 60


def _arguments_hash(arguments: Any) -> str:
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"),
                           default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _argument_keys(arguments: Any) -> list[str]:
    return sorted(arguments) if isinstance(arguments, dict) else []


class ToolGate:
    """Deny by default: ungranted servers and tools are hidden, not refused.

    Hiding matters. An agent that cannot see a tool cannot ask for it, and
    a schema lookup for a hidden tool returns the same "not found" as a
    tool that does not exist, so discovery leaks nothing. The operator-side
    audit trail still records the real reason for every blocked call.

    Invoke order: identity, per-agent rate limit, grant and visibility,
    gateway-side validation against the stored schema, then permission.
    Allow executes read and write tools. An approval grant, and every
    dangerous tool even under an allow grant, creates a pending approval
    and executes nothing until a person approves it. Every request,
    including discovery and every blocked call, is written to the
    HMAC-linked audit chain. Results are projected and redacted before
    they return to the agent.
    """

    def __init__(self, registry: Registry, backends: list[BackendServer],
                 audit_hmac_key: str | None = None,
                 clock: Callable[[], datetime] | None = None,
                 approval_ttl_seconds: int = 86400):
        self.registry = registry
        self.backends = {backend.server_id: backend for backend in backends}
        self.clock = clock or utc_now
        if audit_hmac_key is None:
            audit_hmac_key = os.environ.get("TOOLGATE_AUDIT_HMAC_KEY", "")
        self.audit = AuditLog(registry.conn, audit_hmac_key, clock=self.clock)
        self.approval_ttl_seconds = approval_ttl_seconds

    # -- audit helpers -----------------------------------------------------

    def _log(self, action: str, outcome: str, agent_id: str = "",
             tool: dict[str, Any] | None = None, tool_id: str = "",
             detail: dict[str, Any] | None = None) -> dict[str, Any]:
        server_id = tool["server_id"] if tool else tool_id.partition(":")[0]
        tool_name = tool["name"] if tool else tool_id.partition(":")[2]
        payload = {"tool_id": tool["tool_id"] if tool else tool_id}
        payload.update(detail or {})
        return self.audit.append(agent_id=agent_id, server_id=server_id,
                                 tool_name=tool_name, action=action,
                                 outcome=outcome, detail=payload)

    def audit_trail(self, limit: int = 50,
                    agent_id: str | None = None) -> list[dict[str, Any]]:
        return self.audit.trail(limit=limit, agent_id=agent_id)

    def verify_audit(self):
        return self.audit.verify()

    # -- identity and grants ------------------------------------------------

    def _require_agent(self, agent_id: str, action: str,
                       tool_id: str = "") -> dict[str, Any]:
        agent = self.registry.get_agent(agent_id)
        if agent is None:
            self._log(action, "denied", agent_id=agent_id, tool_id=tool_id,
                      detail={"reason": "unknown_agent"})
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

    def _denial_reason(self, agent_id: str, tool_id: str) -> str:
        """Operator-side reason a tool is hidden. Never returned to the agent."""
        tool = self.registry.get_tool(tool_id)
        if tool is None:
            return "unknown_tool"
        server = self.registry.conn.execute(
            "SELECT enabled FROM servers WHERE server_id=?",
            (tool["server_id"],)).fetchone()
        if server is None or not server[0]:
            return "server_disabled"
        if not tool["enabled"]:
            return "tool_disabled"
        effect = self._effect(agent_id, tool)
        if effect == "deny":
            return "deny_grant"
        if effect is None:
            return "no_grant"
        return "not_visible"

    # -- discovery meta-tools ------------------------------------------------

    def discover_server(self, agent_id: str, query: str = "", limit: int = 10) -> list[dict[str, Any]]:
        """Granted servers matching a plain-language need, BM25 ranked."""
        self._require_agent(agent_id, "discover_server")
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
        results = [dict(row) for row in rows]
        self._log("discover_server", "allowed", agent_id=agent_id,
                  detail={"query": query[:200], "result_count": len(results)})
        return results

    def discover_tools(self, agent_id: str, server_id: str,
                       query: str = "") -> list[dict[str, Any]]:
        """Granted, enabled tools on one server. No schemas: that is the point."""
        self._require_agent(agent_id, "discover_tools")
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
        self._log("discover_tools", "allowed", agent_id=agent_id,
                  tool_id=f"{server_id}:",
                  detail={"server_id": server_id, "query": query[:200],
                          "result_count": len(tools)})
        return tools

    def search_tools(self, agent_id: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Granted tools matching a need across every server, BM25 ranked."""
        self._require_agent(agent_id, "search_tools")
        match = fts_query(query)
        if not match:
            self._log("search_tools", "allowed", agent_id=agent_id,
                      detail={"query": query[:200], "result_count": 0})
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
        results = [dict(row) for row in rows]
        self._log("search_tools", "allowed", agent_id=agent_id,
                  detail={"query": query[:200], "result_count": len(results)})
        return results

    def get_tool_schema(self, agent_id: str, tool_id: str) -> dict[str, Any]:
        """One tool definition, only if the agent is granted it."""
        self._require_agent(agent_id, "get_tool_schema", tool_id)
        tool = self._visible_tool(agent_id, tool_id)
        if tool is None:
            self._log("get_tool_schema", "denied", agent_id=agent_id, tool_id=tool_id,
                      detail={"reason": self._denial_reason(agent_id, tool_id)})
            raise ToolError(f"tool not found: {tool_id}")
        self._log("get_tool_schema", "allowed", agent_id=agent_id, tool=tool,
                  detail={"risk_tier": tool["risk_tier"],
                          "effect": self._effect(agent_id, tool)})
        return {
            "tool_id": tool["tool_id"],
            "server_id": tool["server_id"],
            "name": tool["name"],
            "description": tool["description"],
            "risk_tier": tool["risk_tier"],
            "effect": self._effect(agent_id, tool),
            "input_schema": tool["input_schema"],
        }

    # -- invoke path ----------------------------------------------------------

    def _check_rate_limit(self, agent: dict[str, Any], tool_id: str,
                          arguments: Any) -> None:
        """Sliding one-minute window over invoke attempts, counted from audit.

        Denied, invalid and approval-gated attempts count too, so an agent
        cannot probe grants or schemas faster than its limit. Approval
        execution by a person does not count against the agent.
        """
        now = self.clock()
        window_start = iso_utc(now - timedelta(seconds=RATE_WINDOW_SECONDS))
        row = self.registry.conn.execute(
            "SELECT COUNT(*), MIN(created_at) FROM audit WHERE agent_id=? "
            "AND action='invoke_tool' AND created_at > ? AND created_at <= ?",
            (agent["agent_id"], window_start, iso_utc(now)),
        ).fetchone()
        attempts, oldest = row[0], row[1]
        limit = int(agent["rate_limit_per_minute"])
        if attempts < limit:
            return
        retry_after = RATE_WINDOW_SECONDS
        if oldest:
            oldest_at = datetime.fromisoformat(oldest)
            retry_after = max(1, int((oldest_at + timedelta(
                seconds=RATE_WINDOW_SECONDS) - now).total_seconds()) + 1)
        self._log("invoke_tool", "rate_limited", agent_id=agent["agent_id"],
                  tool_id=tool_id,
                  detail={"reason": "rate_limit_exceeded",
                          "limit_per_minute": limit,
                          "attempts_in_window": attempts,
                          "window_seconds": RATE_WINDOW_SECONDS,
                          "retry_after_seconds": retry_after,
                          "argument_keys": _argument_keys(arguments),
                          "arguments_sha256": _arguments_hash(arguments)})
        raise ToolError(
            f"rate limit exceeded for {agent['agent_id']}: {limit} invoke "
            f"attempts per minute, retry in {retry_after} seconds")

    def _execute(self, tool: dict[str, Any], arguments: dict[str, Any]) -> Any:
        backend = self.backends.get(tool["server_id"])
        if backend is None:
            raise ToolError(f"backend unavailable: {tool['server_id']}")
        result = backend.call_tool(tool["name"], arguments)
        return project_result(tool["tool_id"], result)

    def invoke_tool(self, agent_id: str, tool_id: str,
                    arguments: dict[str, Any] | None = None) -> Any:
        """Call one granted tool through ToolGate, or gate it for approval.

        Returns the projected, redacted backend result for an allowed call.
        Returns an approval_required status, executing nothing, when the
        grant requires approval or the tool is dangerous. Raises ToolError
        for unknown agents, hidden tools, invalid arguments and rate limits.
        """
        if arguments is None:
            arguments = {}
        agent = self._require_agent(agent_id, "invoke_tool", tool_id)
        self._check_rate_limit(agent, tool_id, arguments)
        tool = self._visible_tool(agent_id, tool_id)
        if tool is None:
            self._log("invoke_tool", "denied", agent_id=agent_id, tool_id=tool_id,
                      detail={"reason": self._denial_reason(agent_id, tool_id),
                              "argument_keys": _argument_keys(arguments),
                              "arguments_sha256": _arguments_hash(arguments)})
            raise ToolError(f"tool not found: {tool_id}")
        effect = self._effect(agent_id, tool)
        base_detail = {"risk_tier": tool["risk_tier"], "effect": effect,
                       "argument_keys": _argument_keys(arguments),
                       "arguments_sha256": _arguments_hash(arguments)}
        try:
            validate_against_schema(tool["input_schema"], arguments)
        except ToolError as exc:
            self._log("invoke_tool", "validation_failed", agent_id=agent_id,
                      tool=tool, detail={**base_detail, "error": str(exc)})
            raise
        if effect == "approval" or tool["risk_tier"] == "dangerous":
            reason = ("approval_grant" if effect == "approval"
                      else "dangerous_tool")
            now = self.clock()
            expires_at = iso_utc(now + timedelta(seconds=self.approval_ttl_seconds))
            approval_id = self.registry.create_approval(
                created_at=iso_utc(now), expires_at=expires_at, agent_id=agent_id,
                server_id=tool["server_id"], tool_id=tool["tool_id"],
                tool_name=tool["name"], risk_tier=tool["risk_tier"],
                arguments=arguments)
            self._log("invoke_tool", "approval_required", agent_id=agent_id,
                      tool=tool,
                      detail={**base_detail, "reason": reason,
                              "approval_id": approval_id,
                              "expires_at": expires_at})
            return {
                "status": "approval_required",
                "approval_id": approval_id,
                "tool_id": tool["tool_id"],
                "risk_tier": tool["risk_tier"],
                "expires_at": expires_at,
                "message": "A person must approve this call before it runs. "
                           "Nothing has been executed.",
            }
        try:
            result = self._execute(tool, arguments)
        except ToolError as exc:
            self._log("invoke_tool", "error", agent_id=agent_id, tool=tool,
                      detail={**base_detail, "error": str(exc)})
            raise
        except Exception as exc:  # backend fault: audit it, never swallow it
            self._log("invoke_tool", "error", agent_id=agent_id, tool=tool,
                      detail={**base_detail, "error": type(exc).__name__})
            raise
        self._log("invoke_tool", "allowed", agent_id=agent_id, tool=tool,
                  detail={**base_detail,
                          "result_keys": sorted(result) if isinstance(result, dict) else []})
        return result

    # -- human approval, operator side -----------------------------------------
    # These are not agent meta-tools. An agent can request a gated call but
    # can never approve its own, or anyone else's, request.

    def list_approvals(self, status: str | None = "pending") -> list[dict[str, Any]]:
        return self.registry.list_approvals(status)

    def _pending_approval(self, approval_id: int, approver: str,
                          decision: str) -> dict[str, Any]:
        approval = self.registry.get_approval(approval_id)
        if approval is None:
            self._log("approval_decision", "denied", agent_id=approver,
                      detail={"approval_id": approval_id, "decision": decision,
                              "reason": "unknown_approval"})
            raise ToolError(f"unknown approval: {approval_id}")
        tool_id = approval["tool_id"]
        if not approver or approver == approval["agent_id"]:
            self._log("approval_decision", "denied", agent_id=approver,
                      tool_id=tool_id,
                      detail={"approval_id": approval_id, "decision": decision,
                              "reason": "approver_must_differ_from_agent"})
            raise ToolError("a person other than the requesting agent must decide")
        if approval["status"] != "pending":
            self._log("approval_decision", "denied", agent_id=approver,
                      tool_id=tool_id,
                      detail={"approval_id": approval_id, "decision": decision,
                              "reason": "already_decided",
                              "status": approval["status"]})
            raise ToolError(
                f"approval {approval_id} is already {approval['status']}")
        if iso_utc(self.clock()) > approval["expires_at"]:
            self.registry.decide_approval(approval_id, "expired", approver,
                                          iso_utc(self.clock()), "expired")
            self._log("approval_decision", "expired", agent_id=approver,
                      tool_id=tool_id,
                      detail={"approval_id": approval_id, "decision": decision,
                              "reason": "approval_expired",
                              "requested_by": approval["agent_id"]})
            raise ToolError(f"approval {approval_id} has expired")
        return approval

    def approve(self, approval_id: int, approver: str, note: str = "") -> Any:
        """Record approval, then execute the exact approved arguments once.

        Grants and the stored schema are rechecked at execution time, so a
        revoked grant or a changed schema blocks a stale approval. The
        approval decision is committed and audited before the backend runs.
        """
        approval = self._pending_approval(approval_id, approver, "approve")
        agent_id, tool_id = approval["agent_id"], approval["tool_id"]
        arguments = approval["arguments"]
        tool = self._visible_tool(agent_id, tool_id)
        blocked_reason = None
        if tool is None:
            blocked_reason = self._denial_reason(agent_id, tool_id)
        else:
            try:
                validate_against_schema(tool["input_schema"], arguments)
            except ToolError as exc:
                blocked_reason = f"schema_changed: {exc}"
        if blocked_reason:
            self.registry.decide_approval(approval_id, "blocked", approver,
                                          iso_utc(self.clock()), blocked_reason)
            self._log("approval_decision", "blocked", agent_id=approver,
                      tool_id=tool_id,
                      detail={"approval_id": approval_id, "decision": "approve",
                              "reason": blocked_reason, "requested_by": agent_id})
            raise ToolError(f"approval {approval_id} blocked: {blocked_reason}")
        if not self.registry.decide_approval(approval_id, "approved", approver,
                                             iso_utc(self.clock()), note):
            raise ToolError(f"approval {approval_id} is already decided")
        self._log("approval_decision", "approved", agent_id=approver, tool=tool,
                  detail={"approval_id": approval_id, "decision": "approve",
                          "requested_by": agent_id, "note": note[:200],
                          "argument_keys": _argument_keys(arguments),
                          "arguments_sha256": _arguments_hash(arguments)})
        try:
            result = self._execute(tool, arguments)
        except Exception as exc:
            self.registry.finish_approval(approval_id, "execution_failed",
                                          iso_utc(self.clock()))
            self._log("approval_execute", "error", agent_id=agent_id, tool=tool,
                      detail={"approval_id": approval_id, "approved_by": approver,
                              "error": str(exc) if isinstance(exc, ToolError)
                              else type(exc).__name__})
            raise
        self.registry.finish_approval(approval_id, "executed",
                                      iso_utc(self.clock()), result)
        self._log("approval_execute", "allowed", agent_id=agent_id, tool=tool,
                  detail={"approval_id": approval_id, "approved_by": approver,
                          "risk_tier": tool["risk_tier"],
                          "result_keys": sorted(result) if isinstance(result, dict) else []})
        return result

    def reject(self, approval_id: int, approver: str, note: str = "") -> dict[str, Any]:
        """Record rejection. The gated call never executes."""
        approval = self._pending_approval(approval_id, approver, "reject")
        if not self.registry.decide_approval(approval_id, "rejected", approver,
                                             iso_utc(self.clock()), note):
            raise ToolError(f"approval {approval_id} is already decided")
        self._log("approval_decision", "rejected", agent_id=approver,
                  tool_id=approval["tool_id"],
                  detail={"approval_id": approval_id, "decision": "reject",
                          "requested_by": approval["agent_id"],
                          "note": note[:200]})
        return self.registry.get_approval(approval_id)
