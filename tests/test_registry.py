# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for the SQLite registry schema and deny-by-default registration.
# Connections: toolgate.registry, toolgate.backends.

import pytest

from toolgate.backends import all_backends
from toolgate.registry import Registry
from toolgate.toolspec import ToolError


@pytest.fixture()
def registry():
    reg = Registry(":memory:")
    reg.register_all(all_backends())
    yield reg
    reg.close()


def test_schema_tables_exist(registry):
    names = {row[0] for row in registry.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"servers", "tools", "agents", "grants", "audit"} <= names


def test_registration_counts(registry):
    counts = registry.counts()
    assert counts["servers"] == 5
    assert counts["tools"] >= 19
    assert counts["grants"] == 0
    assert counts["audit"] == 0


def test_new_tools_start_disabled(registry):
    assert all(tool["enabled"] == 0 for tool in registry.list_tools())


def test_reregistration_does_not_reenable_or_duplicate(registry):
    registry.enable_tool("crm:get_customer")
    registry.register_all(all_backends())
    tools = registry.list_tools()
    assert len({t["tool_id"] for t in tools}) == len(tools)
    enabled = [t["tool_id"] for t in tools if t["enabled"]]
    assert enabled == ["crm:get_customer"]


def test_enable_disable_unknown_tool_raises(registry):
    with pytest.raises(ToolError):
        registry.enable_tool("crm:nope")
    registry.enable_tool("billing:issue_refund")
    registry.disable_tool("billing:issue_refund")
    tool = [t for t in registry.list_tools("billing") if t["name"] == "issue_refund"][0]
    assert tool["enabled"] == 0
    assert tool["risk_tier"] == "dangerous"
    assert tool["input_schema"]["additionalProperties"] is False


def test_agent_and_grant_round_trip(registry):
    registry.add_agent("support-agent", "Support agent", rate_limit_per_minute=60)
    registry.grant("support-agent", "crm")
    registry.grant("support-agent", "billing", "billing:issue_refund", effect="approval")
    rows = registry.conn.execute("SELECT effect FROM grants ORDER BY grant_id").fetchall()
    assert [row[0] for row in rows] == ["allow", "approval"]
    with pytest.raises(ToolError):
        registry.grant("support-agent", "crm", effect="maybe")
