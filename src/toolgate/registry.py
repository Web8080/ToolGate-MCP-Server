# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: SQLite registry for servers, tools, agents, grants and the audit trail.
# Connections: backends are registered here, gateway reads grants and writes audit rows.

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from toolgate.backends.base import BackendServer
from toolgate.toolspec import ToolError

SCHEMA = """
CREATE TABLE IF NOT EXISTS servers (
    server_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    version TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tools (
    tool_id TEXT PRIMARY KEY,
    server_id TEXT NOT NULL REFERENCES servers(server_id),
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    input_schema_json TEXT NOT NULL,
    risk_tier TEXT NOT NULL CHECK (risk_tier IN ('read', 'write', 'dangerous')),
    enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (server_id, name)
);
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    rate_limit_per_minute INTEGER NOT NULL DEFAULT 30,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
    grant_id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL REFERENCES agents(agent_id),
    server_id TEXT NOT NULL REFERENCES servers(server_id),
    tool_id TEXT REFERENCES tools(tool_id),
    effect TEXT NOT NULL CHECK (effect IN ('allow', 'deny', 'approval')),
    created_at TEXT NOT NULL,
    UNIQUE (agent_id, server_id, tool_id)
);
CREATE TABLE IF NOT EXISTS audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT '',
    server_id TEXT NOT NULL DEFAULT '',
    tool_name TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    prev_hash TEXT NOT NULL DEFAULT '',
    entry_hash TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    agent_id TEXT NOT NULL REFERENCES agents(agent_id),
    server_id TEXT NOT NULL,
    tool_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    risk_tier TEXT NOT NULL,
    arguments_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'executed',
                          'execution_failed', 'expired', 'blocked')),
    decided_by TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    executed_at TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, created_at);
CREATE INDEX IF NOT EXISTS idx_tools_server ON tools(server_id);
CREATE INDEX IF NOT EXISTS idx_grants_agent ON grants(agent_id);
CREATE INDEX IF NOT EXISTS idx_audit_agent_time ON audit(agent_id, created_at);
CREATE VIRTUAL TABLE IF NOT EXISTS servers_fts USING fts5(
    server_id UNINDEXED, name, description, tokenize='porter unicode61'
);
CREATE VIRTUAL TABLE IF NOT EXISTS tools_fts USING fts5(
    tool_id UNINDEXED, server_id UNINDEXED, name, description, server_name,
    tokenize='porter unicode61'
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Registry:
    """Deny by default: a synced tool starts disabled, an agent starts with no grants."""

    def __init__(self, db_path: str | Path = ":memory:"):
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.initialise()

    def initialise(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def register_backend(self, backend: BackendServer) -> dict[str, int]:
        """Upsert one backend and its tools. New tools start disabled, never auto-exposed."""
        now = _now()
        self.conn.execute(
            "INSERT INTO servers VALUES (?, ?, ?, ?, 1, ?) "
            "ON CONFLICT(server_id) DO UPDATE SET name=excluded.name, "
            "description=excluded.description, version=excluded.version",
            (backend.server_id, backend.name, backend.description, backend.version, now),
        )
        added = 0
        for spec in backend.list_tools():
            cursor = self.conn.execute(
                "INSERT OR IGNORE INTO tools VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (spec.tool_id, spec.server_id, spec.name, spec.description,
                 json.dumps(spec.input_schema), spec.risk_tier.value, now),
            )
            added += cursor.rowcount
            self.conn.execute(
                "UPDATE tools SET description=?, input_schema_json=?, risk_tier=? WHERE tool_id=?",
                (spec.description, json.dumps(spec.input_schema), spec.risk_tier.value, spec.tool_id),
            )
        self.conn.commit()
        self.rebuild_search_index()
        return {"server_id": backend.server_id, "tools_seen": len(backend.list_tools()), "tools_added": added}

    def register_all(self, backends: list[BackendServer]) -> list[dict[str, int]]:
        return [self.register_backend(backend) for backend in backends]

    def sync_backend(self, backend: BackendServer) -> dict[str, Any]:
        """Crawl one backend tool list into the registry.

        New tools start disabled and are enabled one by one by an operator.
        Sync never enables a tool, never re-enables a disabled tool, and
        disables (never deletes) tools the backend no longer offers, so
        audit history keeps its referent.
        """
        now = _now()
        self.conn.execute(
            "INSERT INTO servers VALUES (?, ?, ?, ?, 1, ?) "
            "ON CONFLICT(server_id) DO UPDATE SET name=excluded.name, "
            "description=excluded.description, version=excluded.version",
            (backend.server_id, backend.name, backend.description, backend.version, now),
        )
        existing = {
            row["tool_id"]: dict(row)
            for row in self.conn.execute(
                "SELECT * FROM tools WHERE server_id=?", (backend.server_id,))
        }
        added: list[str] = []
        updated: list[str] = []
        unchanged = 0
        seen: set[str] = set()
        for spec in backend.list_tools():
            seen.add(spec.tool_id)
            schema_json = json.dumps(spec.input_schema)
            row = existing.get(spec.tool_id)
            if row is None:
                self.conn.execute(
                    "INSERT INTO tools VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                    (spec.tool_id, spec.server_id, spec.name, spec.description,
                     schema_json, spec.risk_tier.value, now),
                )
                added.append(spec.tool_id)
            elif (row["description"] != spec.description
                    or row["input_schema_json"] != schema_json
                    or row["risk_tier"] != spec.risk_tier.value):
                # Enabled state is operator state: a changed tool keeps it.
                self.conn.execute(
                    "UPDATE tools SET description=?, input_schema_json=?, risk_tier=? "
                    "WHERE tool_id=?",
                    (spec.description, schema_json, spec.risk_tier.value, spec.tool_id),
                )
                updated.append(spec.tool_id)
            else:
                unchanged += 1
        removed = sorted(set(existing) - seen)
        for tool_id in removed:
            self.conn.execute("UPDATE tools SET enabled=0 WHERE tool_id=?", (tool_id,))
        self.conn.commit()
        self.rebuild_search_index()
        return {
            "server_id": backend.server_id,
            "added": sorted(added),
            "updated": sorted(updated),
            "removed_disabled": removed,
            "unchanged": unchanged,
        }

    def rebuild_search_index(self) -> None:
        """Rebuild both FTS5 indexes from the registry tables."""
        self.conn.execute("DELETE FROM servers_fts")
        self.conn.execute(
            "INSERT INTO servers_fts (server_id, name, description) "
            "SELECT server_id, name, description FROM servers"
        )
        self.conn.execute("DELETE FROM tools_fts")
        self.conn.execute(
            "INSERT INTO tools_fts (tool_id, server_id, name, description, server_name) "
            "SELECT t.tool_id, t.server_id, replace(t.name, '_', ' '), t.description, s.name "
            "FROM tools t JOIN servers s ON s.server_id = t.server_id"
        )
        self.conn.commit()

    def enable_tool(self, tool_id: str) -> None:
        cursor = self.conn.execute("UPDATE tools SET enabled=1 WHERE tool_id=?", (tool_id,))
        if cursor.rowcount == 0:
            raise ToolError(f"unknown tool: {tool_id}")
        self.conn.commit()

    def disable_tool(self, tool_id: str) -> None:
        cursor = self.conn.execute("UPDATE tools SET enabled=0 WHERE tool_id=?", (tool_id,))
        if cursor.rowcount == 0:
            raise ToolError(f"unknown tool: {tool_id}")
        self.conn.commit()

    def add_agent(self, agent_id: str, name: str, description: str = "", rate_limit_per_minute: int = 30) -> None:
        self.conn.execute(
            "INSERT INTO agents VALUES (?, ?, ?, ?, ?) ON CONFLICT(agent_id) DO UPDATE SET "
            "name=excluded.name, description=excluded.description, "
            "rate_limit_per_minute=excluded.rate_limit_per_minute",
            (agent_id, name, description, rate_limit_per_minute, _now()),
        )
        self.conn.commit()

    def grant(self, agent_id: str, server_id: str, tool_id: str | None = None, effect: str = "allow") -> None:
        if effect not in ("allow", "deny", "approval"):
            raise ToolError(f"invalid grant effect: {effect}")
        # SQLite treats NULL tool_id values as distinct in the UNIQUE index,
        # so a plain upsert would stack duplicate server-level grants.
        # Delete the matching grant first, then insert the replacement.
        self.conn.execute(
            "DELETE FROM grants WHERE agent_id=? AND server_id=? AND tool_id IS ?",
            (agent_id, server_id, tool_id),
        )
        self.conn.execute(
            "INSERT INTO grants (agent_id, server_id, tool_id, effect, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (agent_id, server_id, tool_id, effect, _now()),
        )
        self.conn.commit()

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM agents WHERE agent_id=?", (agent_id,)).fetchone()
        return dict(row) if row else None

    def list_agents(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM agents ORDER BY agent_id").fetchall()
        return [dict(row) for row in rows]

    def grants_for(self, agent_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM grants WHERE agent_id=? ORDER BY server_id, tool_id",
            (agent_id,)).fetchall()
        return [dict(row) for row in rows]

    def get_tool(self, tool_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM tools WHERE tool_id=?", (tool_id,)).fetchone()
        if row is None:
            return None
        tool = dict(row)
        tool["input_schema"] = json.loads(tool.pop("input_schema_json"))
        return tool

    def list_servers(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM servers ORDER BY server_id").fetchall()
        return [dict(row) for row in rows]

    def list_tools(self, server_id: str | None = None) -> list[dict[str, Any]]:
        if server_id:
            rows = self.conn.execute("SELECT * FROM tools WHERE server_id=? ORDER BY name", (server_id,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM tools ORDER BY server_id, name").fetchall()
        tools = []
        for row in rows:
            tool = dict(row)
            tool["input_schema"] = json.loads(tool.pop("input_schema_json"))
            tools.append(tool)
        return tools

    # Approvals are operator state. The gateway creates a pending row before
    # any gated execution and records the human decision on the same row, so
    # the exact arguments a person approved are the arguments that run.

    def create_approval(self, *, created_at: str, expires_at: str, agent_id: str,
                        server_id: str, tool_id: str, tool_name: str,
                        risk_tier: str, arguments: dict[str, Any]) -> int:
        cursor = self.conn.execute(
            "INSERT INTO approvals (created_at, expires_at, agent_id, server_id, "
            "tool_id, tool_name, risk_tier, arguments_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (created_at, expires_at, agent_id, server_id, tool_id, tool_name,
             risk_tier, json.dumps(arguments, sort_keys=True)),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    def get_approval(self, approval_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
        if row is None:
            return None
        approval = dict(row)
        approval["arguments"] = json.loads(approval.pop("arguments_json"))
        approval["result"] = json.loads(approval["result_json"]) if approval["result_json"] else None
        return approval

    def list_approvals(self, status: str | None = "pending") -> list[dict[str, Any]]:
        if status:
            rows = self.conn.execute(
                "SELECT approval_id FROM approvals WHERE status=? ORDER BY approval_id",
                (status,)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT approval_id FROM approvals ORDER BY approval_id").fetchall()
        return [self.get_approval(row[0]) for row in rows]

    def decide_approval(self, approval_id: int, status: str, decided_by: str,
                        decided_at: str, note: str = "") -> bool:
        """Claim a pending approval for one decision. False if already decided."""
        cursor = self.conn.execute(
            "UPDATE approvals SET status=?, decided_by=?, decided_at=?, decision_note=? "
            "WHERE approval_id=? AND status='pending'",
            (status, decided_by, decided_at, note, approval_id),
        )
        self.conn.commit()
        return cursor.rowcount == 1

    def finish_approval(self, approval_id: int, status: str, executed_at: str,
                        result: Any = None) -> None:
        self.conn.execute(
            "UPDATE approvals SET status=?, executed_at=?, result_json=? WHERE approval_id=?",
            (status, executed_at,
             json.dumps(result, sort_keys=True, default=str) if result is not None else "",
             approval_id),
        )
        self.conn.commit()

    def counts(self) -> dict[str, int]:
        return {
            table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("servers", "tools", "agents", "grants", "audit", "approvals")
        }
