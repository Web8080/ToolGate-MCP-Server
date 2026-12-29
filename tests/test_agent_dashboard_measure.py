# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for stage 4: offline and model agent, command line,
# dashboard controls, token measurement, discovery accuracy and latency.
# Connections: gateway over a bootstrapped registry, fake model transport.

from __future__ import annotations

import json

import pytest

from toolgate.agent import ModelAgent, OfflineAgent
from toolgate.backends import all_backends
from toolgate.cli import main as cli_main
from toolgate.config import Config
from toolgate.dashboard import Dashboard
from toolgate.gateway import META_TOOLS, ToolGate
from toolgate.measure import (discovery_accuracy, estimate_tokens,
                              meta_tool_latency, synthetic_catalog,
                              token_report)
from toolgate.registry import Registry
from toolgate.sync import bootstrap
from toolgate.toolspec import ToolError


@pytest.fixture()
def gate():
    registry = Registry(":memory:")
    backends = all_backends()
    bootstrap(registry, backends)
    yield ToolGate(registry, backends)
    registry.close()


# -- measurement --------------------------------------------------------------

def test_token_estimator_is_deterministic():
    assert estimate_tokens("get_customer CUS-1001") == \
        estimate_tokens("get_customer CUS-1001")
    assert estimate_tokens("") == 0
    assert estimate_tokens("one two three") == 3


def test_synthetic_catalog_is_deterministic_and_sized(gate):
    real = gate.registry.list_tools()
    for size in (19, 100, 1000):
        catalog = synthetic_catalog(size, real)
        assert len(catalog) == size
        assert catalog == synthetic_catalog(size, real)
        assert len({tool["tool_id"] for tool in catalog}) == size


def test_token_report_meta_tools_stay_flat(gate):
    rows = token_report(gate.registry.list_tools())
    assert [row["tools"] for row in rows] == [19, 100, 1000]
    assert len({row["meta_tools_tokens"] for row in rows}) == 1
    assert rows[0]["full_catalog_tokens"] < rows[1]["full_catalog_tokens"] \
        < rows[2]["full_catalog_tokens"]
    assert all(row["tokens_saved"] > 0 for row in rows)
    assert rows[2]["saving_percent"] > rows[0]["saving_percent"] > 50


def test_discovery_accuracy_on_labelled_set(gate):
    accuracy = discovery_accuracy(gate)
    assert accuracy["queries"] == 12
    assert accuracy["top3"] == 12
    assert 0 < accuracy["top1"] <= accuracy["top3"]
    assert all(detail["rank"] is not None for detail in accuracy["details"])


def test_meta_tool_latency_measured_locally(gate):
    latency = meta_tool_latency(gate, repeats=5)
    assert set(latency) == {"discover_server", "discover_tools",
                            "get_tool_schema", "invoke_tool"}
    assert all(values["median_ms"] >= 0 for values in latency.values())
    assert all(values["p95_ms"] >= values["median_ms"]
               for values in latency.values())


# -- agent --------------------------------------------------------------------

def test_offline_agent_discovers_loads_schema_and_invokes(gate):
    run = OfflineAgent(gate).run("get customer CUS-1001")
    assert run.error == ""
    assert [step["tool"] for step in run.steps] == [
        "discover_server", "discover_tools", "get_tool_schema", "invoke_tool"]
    assert run.answer["customer_id"] == "CUS-1001"
    assert run.answer["email"] == "a***@***"  # redaction still applies


def test_offline_agent_is_deterministic(gate):
    first = OfflineAgent(gate).run("list overdue invoices")
    second = OfflineAgent(gate).run("list overdue invoices")
    assert [step["tool"] for step in first.steps] == \
        [step["tool"] for step in second.steps]
    assert first.answer == second.answer


def test_offline_agent_guest_discovers_nothing(gate):
    run = OfflineAgent(gate, "guest-agent").run("get customer CUS-1001")
    assert run.error
    assert run.answer is None


def test_model_agent_without_key_refuses(gate):
    with pytest.raises(ToolError, match="no model key"):
        ModelAgent(gate, Config()).run("anything")


def test_model_agent_drives_meta_tools_through_gateway(gate):
    calls = []

    def fake_transport(url, payload, headers):
        calls.append(payload)
        assert [tool["function"]["name"] for tool in payload["tools"]] == \
            [tool["name"] for tool in META_TOOLS]
        if len(calls) == 1:
            return {"choices": [{"message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "1", "function": {
                    "name": "invoke_tool",
                    "arguments": json.dumps(
                        {"tool_id": "crm:get_customer",
                         "arguments": {"customer_id": "CUS-1001"}})}}]}}]}
        return {"choices": [{"message": {"role": "assistant",
                                         "content": "Customer found."}}]}

    config = Config(groq_api_key="test-key-not-real")
    run = ModelAgent(gate, config, transport=fake_transport).run("find CUS-1001")
    assert run.answer == "Customer found."
    assert run.steps[0]["result"]["customer_id"] == "CUS-1001"
    assert gate.audit_trail(limit=1)[0]["outcome"] == "allowed"


def test_model_agent_cannot_reach_ungranted_tool(gate):
    def fake_transport(url, payload, headers):
        if not any(message.get("role") == "tool"
                   for message in payload["messages"]):
            return {"choices": [{"message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "1", "function": {
                    "name": "invoke_tool",
                    "arguments": json.dumps(
                        {"tool_id": "billing:issue_refund",
                         "arguments": {"invoice_id": "INV-2001",
                                       "amount_pence": 100,
                                       "reason": "test"}})}}]}}]}
        return {"choices": [{"message": {"role": "assistant",
                                         "content": "Blocked."}}]}

    config = Config(openrouter_api_key="test-key-not-real")
    run = ModelAgent(gate, config, transport=fake_transport).run("refund it")
    assert "error" in run.steps[0]
    assert gate.list_approvals() == []


# -- dashboard controls ---------------------------------------------------------

def test_dashboard_page_has_every_section(gate):
    status, body = Dashboard(gate).handle("GET", "/")
    assert status == 200
    for section in ("Registry", "Grants", "Approvals queue", "Audit trail",
                    "Discovery test", "Token savings"):
        assert section in body
    assert "crm:get_customer" in body
    assert "support-agent" in body


def test_dashboard_enable_disable_control(gate):
    dashboard = Dashboard(gate)
    status, body = dashboard.handle(
        "POST", "/tools/disable", {"tool_id": "crm:get_customer"})
    assert status == 200 and "disabled" in body
    assert gate.registry.get_tool("crm:get_customer")["enabled"] == 0
    status, _ = dashboard.handle(
        "POST", "/tools/enable", {"tool_id": "crm:get_customer"})
    assert status == 200
    assert gate.registry.get_tool("crm:get_customer")["enabled"] == 1
    status, body = dashboard.handle(
        "POST", "/tools/enable", {"tool_id": "crm:nope"})
    assert status == 400 and "unknown tool" in body


def test_dashboard_add_grant_control(gate):
    dashboard = Dashboard(gate)
    status, body = dashboard.handle("POST", "/grants", {
        "agent_id": "guest-agent", "server_id": "crm",
        "tool_id": "crm:get_customer", "effect": "allow"})
    assert status == 200 and "grant added" in body
    assert gate.discover_tools("guest-agent", "crm")
    status, body = dashboard.handle("POST", "/grants", {
        "agent_id": "nobody", "server_id": "crm", "tool_id": "",
        "effect": "allow"})
    assert status == 400 and "unknown agent" in body


def test_dashboard_approval_decide_controls(gate):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "email",
                               "body": "Your ticket is updated."})
    approval_id = str(result["approval_id"])
    dashboard = Dashboard(gate)
    status, body = dashboard.handle("GET", "/")
    assert "support:send_customer_message" in body
    # The requesting agent cannot approve its own call from the dashboard.
    status, body = dashboard.handle("POST", "/approvals/decide", {
        "approval_id": approval_id, "approver": "intern-agent",
        "decision": "approve", "note": ""})
    assert status == 400
    status, body = dashboard.handle("POST", "/approvals/decide", {
        "approval_id": approval_id, "approver": "victor",
        "decision": "approve", "note": "checked"})
    assert status == 200 and "approved and executed" in body
    assert gate.list_approvals() == []


def test_dashboard_reject_control(gate):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "sms",
                               "body": "Update."})
    status, body = Dashboard(gate).handle("POST", "/approvals/decide", {
        "approval_id": str(result["approval_id"]), "approver": "victor",
        "decision": "reject", "note": "wrong channel"})
    assert status == 200 and "rejected" in body
    assert gate.list_approvals() == []


def test_dashboard_discovery_test_control(gate):
    status, body = Dashboard(gate).handle(
        "GET", "/discovery?agent_id=support-agent&query=customer+record")
    assert status == 200 and "crm:get_customer" in body
    status, body = Dashboard(gate).handle(
        "GET", "/discovery?agent_id=guest-agent&query=customer")
    assert status == 200 and "No granted tool matches" in body


def test_dashboard_escapes_html_and_404s(gate):
    status, body = Dashboard(gate).handle(
        "GET", "/discovery?agent_id=support-agent&query=<script>alert(1)</script>")
    assert status == 200 and "<script>alert(1)</script>" not in body
    status, _ = Dashboard(gate).handle("GET", "/nope")
    assert status == 404


# -- command line ---------------------------------------------------------------

def test_cli_sync_ask_audit_token_measure(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = str(tmp_path / "toolgate.db")
    assert cli_main(["sync", "--db", db]) == 0
    assert "added disabled" in capsys.readouterr().out
    assert cli_main(["sync", "--db", db, "--enable-all", "--seed-agents"]) == 0
    capsys.readouterr()
    assert cli_main(["ask", "get customer CUS-1001", "--db", db]) == 0
    assert "CUS-1001" in capsys.readouterr().out
    assert cli_main(["audit", "--db", db, "--limit", "5"]) == 0
    assert "invoke_tool" in capsys.readouterr().out
    assert cli_main(["token", "report", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "1000" in out and "four meta-tools" in out
    assert cli_main(["measure", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "discovery accuracy" in out and "local" in out
    assert cli_main(["verify", "--db", db]) == 0


def test_cli_ask_model_without_key_fails_cleanly(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    db = str(tmp_path / "toolgate.db")
    assert cli_main(["ask", "anything", "--db", db, "--model"]) == 1
    assert "no model key" in capsys.readouterr().err
