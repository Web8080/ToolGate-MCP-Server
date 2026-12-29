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
CREATE INDEX IF NOT EXISTS idx_tools_server ON tools(server_id);
CREATE INDEX IF NOT EXISTS idx_grants_agent ON grants(agent_id);
CREATE INDEX IF NOT EXISTS idx_audit_agent_time ON audit(agent_id, created_at);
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
        return {"server_id": backend.server_id, "tools_seen": len(backend.list_tools()), "tools_added": added}

    def register_all(self, backends: list[BackendServer]) -> list[dict[str, int]]:
        return [self.register_backend(backend) for backend in backends]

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
        self.conn.execute(
            "INSERT INTO grants (agent_id, server_id, tool_id, effect, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(agent_id, server_id, tool_id) DO UPDATE SET effect=excluded.effect",
            (agent_id, server_id, tool_id, effect, _now()),
        )
        self.conn.commit()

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

    def counts(self) -> dict[str, int]:
        return {
            table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("servers", "tools", "agents", "grants", "audit")
        }
