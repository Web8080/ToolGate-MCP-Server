# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for the four meta-tools, grant hiding and FTS5 discovery.
# Connections: gateway over a bootstrapped registry with the three agents.

from __future__ import annotations

import pytest

from toolgate.backends import all_backends
from toolgate.gateway import META_TOOLS, ToolGate
from toolgate.registry import Registry
from toolgate.sync import bootstrap, sync_registry
from toolgate.toolspec import ToolError


@pytest.fixture()
def gate():
    registry = Registry(":memory:")
    backends = all_backends()
    bootstrap(registry, backends)
    yield ToolGate(registry, backends)
    registry.close()


def test_meta_tools_are_exactly_four():
    assert [tool["name"] for tool in META_TOOLS] == [
        "discover_server", "discover_tools", "get_tool_schema", "invoke_tool"]
    assert all(tool["input_schema"]["additionalProperties"] is False for tool in META_TOOLS)


def test_guest_discovers_nothing(gate):
    assert gate.discover_server("guest-agent") == []
    assert gate.discover_server("guest-agent", "invoices and refunds") == []
    assert gate.discover_tools("guest-agent", "crm") == []
    assert gate.search_tools("guest-agent", "customer") == []
    with pytest.raises(ToolError, match="tool not found"):
        gate.get_tool_schema("guest-agent", "crm:get_customer")
    with pytest.raises(ToolError, match="tool not found"):
        gate.invoke_tool("guest-agent", "crm:get_customer", {"customer_id": "cus_001"})


def test_unknown_agent_is_rejected(gate):
    with pytest.raises(ToolError, match="unknown agent"):
        gate.discover_server("nobody")
    with pytest.raises(ToolError, match="unknown agent"):
        gate.invoke_tool("nobody", "crm:get_customer", {})


def test_support_agent_sees_read_tools_only(gate):
    servers = gate.discover_server("support-agent")
    assert {s["server_id"] for s in servers} == {
        "crm", "billing", "support", "documents", "operations"}
    for server in servers:
        tools = gate.discover_tools("support-agent", server["server_id"])
        assert tools, server["server_id"]
        assert all(tool["risk_tier"] == "read" for tool in tools)
        assert all("input_schema" not in tool for tool in tools)


def test_intern_sees_one_server_only(gate):
    servers = gate.discover_server("intern-agent")
    assert [s["server_id"] for s in servers] == ["support"]
    assert gate.discover_tools("intern-agent", "billing") == []
    tools = gate.discover_tools("intern-agent", "support")
    assert {t["name"] for t in tools} == {
        "list_tickets", "get_ticket", "create_ticket", "send_customer_message"}


def test_disabled_tool_is_hidden_even_with_a_grant(gate):
    gate.registry.disable_tool("crm:get_customer")
    names = {t["name"] for t in gate.discover_tools("support-agent", "crm")}
    assert "get_customer" not in names
    with pytest.raises(ToolError, match="tool not found"):
        gate.get_tool_schema("support-agent", "crm:get_customer")


def test_new_synced_tool_stays_hidden_until_enabled(gate):
    # Simulate a backend gaining a tool: sync adds it disabled, so even a
    # server-level grant cannot see it until an operator enables it.
    registry = gate.registry
    registry.conn.execute(
        "INSERT INTO tools VALUES ('support:escalate_ticket', 'support', "
        "'escalate_ticket', 'Escalate a support ticket.', '{}', 'write', 0, 'now')")
    registry.conn.commit()
    registry.rebuild_search_index()
    names = {t["name"] for t in gate.discover_tools("intern-agent", "support")}
    assert "escalate_ticket" not in names
    registry.enable_tool("support:escalate_ticket")
    names = {t["name"] for t in gate.discover_tools("intern-agent", "support")}
    assert "escalate_ticket" in names


def test_deny_grant_hides_a_tool(gate):
    gate.registry.grant("intern-agent", "support", "support:send_customer_message",
                        effect="deny")
    names = {t["name"] for t in gate.discover_tools("intern-agent", "support")}
    assert "send_customer_message" not in names
    with pytest.raises(ToolError, match="tool not found"):
        gate.invoke_tool("intern-agent", "support:send_customer_message",
                         {"customer_id": "cus_001", "channel": "email", "body": "hi"})


def test_approval_grant_is_visible_and_gated_on_invoke(gate):
    gate.registry.grant("support-agent", "billing", "billing:issue_refund",
                        effect="approval")
    names = {t["name"] for t in gate.discover_tools("support-agent", "billing")}
    assert "issue_refund" in names
    schema = gate.get_tool_schema("support-agent", "billing:issue_refund")
    assert schema["effect"] == "approval"
    result = gate.invoke_tool("support-agent", "billing:issue_refund",
                              {"invoice_id": "INV-2001", "amount_pence": 100,
                               "reason": "test"})
    assert result["status"] == "approval_required"
    assert gate.list_approvals()[0]["approval_id"] == result["approval_id"]


def test_get_tool_schema_loads_one_definition(gate):
    schema = gate.get_tool_schema("support-agent", "crm:get_customer")
    assert schema["tool_id"] == "crm:get_customer"
    assert schema["input_schema"]["additionalProperties"] is False
    assert "customer_id" in schema["input_schema"]["properties"]


def test_invoke_forwards_to_backend(gate):
    result = gate.invoke_tool("support-agent", "crm:search_customers", {"query": ""})
    assert result  # seed customers come back through the gateway


def test_discovery_search_stems_and_ranks(gate):
    # Porter stemming: "refunding" matches "refund" in the index. The
    # support agent has no refund grant, so search must hide it; grant
    # approval first, then it should rank.
    hidden = gate.search_tools("support-agent", "refunding a customer")
    assert "billing:issue_refund" not in {tool["tool_id"] for tool in hidden}
    gate.registry.grant("support-agent", "billing", "billing:issue_refund",
                        effect="approval")
    results = gate.search_tools("support-agent", "refunding a customer")
    assert results[0]["tool_id"] == "billing:issue_refund"


def test_discover_server_ranks_by_need(gate):
    results = gate.discover_server("support-agent", "invoices")
    assert results[0]["server_id"] == "billing"
    results = gate.discover_tools("support-agent", "crm", query="searching customers")
    assert results[0]["name"] == "search_customers"


def test_fts_query_cannot_inject_operators(gate):
    assert gate.search_tools("support-agent", 'customer" OR "1') is not None
    assert gate.discover_server("guest-agent", "*") == []


def test_mcp_server_exposes_four_tools(gate):
    pytest.importorskip("fastmcp")
    import asyncio

    from toolgate.server import build_mcp_server

    mcp = build_mcp_server(gate, "guest-agent")

    async def tool_names():
        tools = await mcp.list_tools()
        return sorted(tool.name for tool in tools)

    assert asyncio.run(tool_names()) == [
        "discover_server", "discover_tools", "get_tool_schema", "invoke_tool"]
