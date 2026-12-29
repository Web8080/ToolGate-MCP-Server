# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for the invoke path: gateway validation, permission outcomes,
# human approval, rate limits, the HMAC audit chain and redaction.
# Connections: gateway over a bootstrapped registry with a controllable clock.

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from toolgate.backends import all_backends
from toolgate.cli import main as cli_main
from toolgate.gateway import ToolGate
from toolgate.redaction import project_result, redact_text
from toolgate.registry import Registry
from toolgate.sync import bootstrap
from toolgate.toolspec import ToolError

AUDIT_KEY = "test-audit-key"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


@pytest.fixture()
def clock():
    return Clock()


@pytest.fixture()
def gate(clock):
    registry = Registry(":memory:")
    backends = all_backends()
    bootstrap(registry, backends)
    yield ToolGate(registry, backends, audit_hmac_key=AUDIT_KEY, clock=clock)
    registry.close()


def audit_rows(gate):
    return [dict(row) for row in gate.registry.conn.execute(
        "SELECT * FROM audit ORDER BY audit_id")]


def outcomes(gate, action="invoke_tool"):
    return [row["outcome"] for row in audit_rows(gate) if row["action"] == action]


# -- gateway-side validation ---------------------------------------------------

def test_unknown_field_rejected_at_gateway(gate):
    with pytest.raises(ToolError, match="unknown fields: admin"):
        gate.invoke_tool("support-agent", "crm:get_customer",
                         {"customer_id": "CUS-1001", "admin": True})
    assert outcomes(gate) == ["validation_failed"]


def test_missing_wrong_type_bool_and_enum_rejected(gate):
    with pytest.raises(ToolError, match="missing required field"):
        gate.invoke_tool("support-agent", "crm:get_customer", {})
    with pytest.raises(ToolError, match="must be string"):
        gate.invoke_tool("support-agent", "crm:get_customer", {"customer_id": 1001})
    with pytest.raises(ToolError, match="must be integer"):
        gate.invoke_tool("support-agent", "crm:search_customers", {"limit": True})
    with pytest.raises(ToolError, match="arguments must be an object"):
        gate.invoke_tool("support-agent", "crm:get_customer", ["CUS-1001"])
    gate.registry.grant("intern-agent", "support", "support:create_ticket",
                        effect="allow")
    with pytest.raises(ToolError, match="must be one of"):
        gate.invoke_tool("intern-agent", "support:create_ticket",
                         {"customer_id": "CUS-1001", "subject": "Help",
                          "priority": "urgent"})
    assert outcomes(gate) == ["validation_failed"] * 5


def test_validation_uses_stored_schema_not_backend_schema(gate):
    # Remove "limit" from the stored schema only. The backend still accepts
    # it, so a rejection here proves the gateway validates what is stored.
    tool = gate.registry.get_tool("crm:search_customers")
    stored = tool["input_schema"]
    del stored["properties"]["limit"]
    gate.registry.conn.execute(
        "UPDATE tools SET input_schema_json=? WHERE tool_id=?",
        (json.dumps(stored), "crm:search_customers"))
    gate.registry.conn.commit()
    with pytest.raises(ToolError, match="unknown fields: limit"):
        gate.invoke_tool("support-agent", "crm:search_customers", {"limit": 2})


def test_invalid_arguments_create_no_approval(gate):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "email",
                               "body": "Hello"})
    assert result["status"] == "approval_required"
    with pytest.raises(ToolError, match="missing required field: body"):
        gate.invoke_tool("intern-agent", "support:send_customer_message",
                         {"customer_id": "CUS-1001", "channel": "email",
                          "body": ""})
    assert len(gate.list_approvals()) == 1


# -- denial ----------------------------------------------------------------------

def test_no_grant_denied_and_audited_with_reason(gate):
    with pytest.raises(ToolError, match="tool not found"):
        gate.invoke_tool("guest-agent", "crm:get_customer",
                         {"customer_id": "CUS-1001"})
    row = audit_rows(gate)[-1]
    assert row["outcome"] == "denied"
    assert json.loads(row["detail_json"])["reason"] == "no_grant"


def test_deny_grant_beats_allow_and_is_audited(gate):
    gate.registry.grant("intern-agent", "support", "support:list_tickets",
                        effect="deny")
    with pytest.raises(ToolError, match="tool not found"):
        gate.invoke_tool("intern-agent", "support:list_tickets", {})
    assert json.loads(audit_rows(gate)[-1]["detail_json"])["reason"] == "deny_grant"


def test_disabled_tool_and_unknown_agent_denied_and_audited(gate):
    gate.registry.disable_tool("crm:get_customer")
    with pytest.raises(ToolError, match="tool not found"):
        gate.invoke_tool("support-agent", "crm:get_customer",
                         {"customer_id": "CUS-1001"})
    with pytest.raises(ToolError, match="unknown agent"):
        gate.invoke_tool("nobody", "crm:get_customer", {})
    reasons = [json.loads(row["detail_json"])["reason"]
               for row in audit_rows(gate) if row["outcome"] == "denied"]
    assert reasons == ["tool_disabled", "unknown_agent"]


# -- approval ----------------------------------------------------------------------

def test_dangerous_tool_gated_even_under_allow_grant(gate):
    # intern-agent holds a server-level allow on support, which includes the
    # dangerous send_customer_message. Dangerous still needs a person.
    support = gate.backends["support"]
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "email",
                               "body": "Your ticket is updated."})
    assert result["status"] == "approval_required"
    assert support.store["outbox"] == []
    pending = gate.list_approvals()
    assert len(pending) == 1
    assert pending[0]["arguments"]["body"] == "Your ticket is updated."
    assert outcomes(gate) == ["approval_required"]
    detail = json.loads(audit_rows(gate)[-1]["detail_json"])
    assert detail["reason"] == "dangerous_tool"
    assert "Your ticket" not in audit_rows(gate)[-1]["detail_json"]


def test_approval_recorded_before_execution_then_runs_once(gate):
    gate.registry.grant("support-agent", "billing", "billing:issue_refund",
                        effect="approval")
    result = gate.invoke_tool("support-agent", "billing:issue_refund",
                              {"invoice_id": "INV-2001", "amount_pence": 5000,
                               "reason": "Goodwill"})
    approval_id = result["approval_id"]
    billing = gate.backends["billing"]
    assert billing.store["refunds"] == []
    refund = gate.approve(approval_id, approver="victor", note="Checked invoice")
    assert refund["status"] == "issued"
    assert len(billing.store["refunds"]) == 1
    approval = gate.registry.get_approval(approval_id)
    assert approval["status"] == "executed"
    assert approval["decided_by"] == "victor"
    assert approval["decided_at"] and approval["executed_at"]
    actions = [(row["action"], row["outcome"]) for row in audit_rows(gate)]
    assert actions.index(("approval_decision", "approved")) < \
        actions.index(("approval_execute", "allowed"))
    with pytest.raises(ToolError, match="already executed"):
        gate.approve(approval_id, approver="victor")
    assert len(billing.store["refunds"]) == 1


def test_rejection_never_executes(gate):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "sms",
                               "body": "Hello"})
    rejected = gate.reject(result["approval_id"], approver="victor",
                           note="Wrong channel")
    assert rejected["status"] == "rejected"
    assert gate.backends["support"].store["outbox"] == []
    assert ("approval_decision", "rejected") in [
        (row["action"], row["outcome"]) for row in audit_rows(gate)]
    with pytest.raises(ToolError, match="already rejected"):
        gate.approve(result["approval_id"], approver="victor")


def test_agent_cannot_approve_its_own_request(gate):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "email",
                               "body": "Hello"})
    with pytest.raises(ToolError, match="other than the requesting agent"):
        gate.approve(result["approval_id"], approver="intern-agent")
    assert gate.list_approvals()[0]["status"] == "pending"
    assert gate.backends["support"].store["outbox"] == []


def test_expired_approval_cannot_be_approved(gate, clock):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "email",
                               "body": "Hello"})
    clock.advance(86401)
    with pytest.raises(ToolError, match="expired"):
        gate.approve(result["approval_id"], approver="victor")
    assert gate.registry.get_approval(result["approval_id"])["status"] == "expired"
    assert gate.backends["support"].store["outbox"] == []


def test_revoked_grant_blocks_stale_approval(gate):
    result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                              {"customer_id": "CUS-1001", "channel": "email",
                               "body": "Hello"})
    gate.registry.grant("intern-agent", "support",
                        "support:send_customer_message", effect="deny")
    with pytest.raises(ToolError, match="blocked: deny_grant"):
        gate.approve(result["approval_id"], approver="victor")
    assert gate.registry.get_approval(result["approval_id"])["status"] == "blocked"
    assert gate.backends["support"].store["outbox"] == []


def test_approval_grant_gates_write_tool_too(gate):
    gate.registry.grant("support-agent", "crm", "crm:create_customer",
                        effect="approval")
    result = gate.invoke_tool("support-agent", "crm:create_customer",
                              {"name": "Jo Ellis", "company": "Ellis Legal Ltd",
                               "email": "jo.ellis@example.co.uk", "city": "York"})
    assert result["status"] == "approval_required"
    created = gate.approve(result["approval_id"], approver="victor")
    assert created["company"] == "Ellis Legal Ltd"
    assert created["email"] == "j***@***"


# -- rate limits ----------------------------------------------------------------------

def test_intern_rate_limit_blocks_sixth_call_and_recovers(gate, clock):
    for _ in range(5):
        assert gate.invoke_tool("intern-agent", "support:list_tickets", {})
    with pytest.raises(ToolError, match="rate limit exceeded"):
        gate.invoke_tool("intern-agent", "support:list_tickets", {})
    assert outcomes(gate)[-1] == "rate_limited"
    detail = json.loads(audit_rows(gate)[-1]["detail_json"])
    assert detail["limit_per_minute"] == 5
    assert detail["attempts_in_window"] == 5
    # Another agent is unaffected, and the window slides.
    assert gate.invoke_tool("support-agent", "support:list_tickets", {})
    clock.advance(61)
    assert gate.invoke_tool("intern-agent", "support:list_tickets", {})


def test_denied_attempts_count_towards_rate_limit(gate):
    gate.registry.add_agent("probe-agent", "Probe", rate_limit_per_minute=2)
    for _ in range(2):
        with pytest.raises(ToolError, match="tool not found"):
            gate.invoke_tool("probe-agent", "crm:get_customer",
                             {"customer_id": "CUS-1001"})
    with pytest.raises(ToolError, match="rate limit exceeded"):
        gate.invoke_tool("probe-agent", "crm:get_customer",
                         {"customer_id": "CUS-1001"})


# -- audit chain -------------------------------------------------------------------------

def test_every_meta_tool_request_is_audited(gate):
    gate.discover_server("support-agent", "invoices")
    gate.discover_tools("support-agent", "billing")
    gate.get_tool_schema("support-agent", "billing:list_invoices")
    gate.invoke_tool("support-agent", "billing:list_invoices", {})
    with pytest.raises(ToolError):
        gate.invoke_tool("guest-agent", "billing:list_invoices", {})
    actions = [(row["action"], row["outcome"]) for row in audit_rows(gate)]
    assert actions == [
        ("discover_server", "allowed"),
        ("discover_tools", "allowed"),
        ("get_tool_schema", "allowed"),
        ("invoke_tool", "allowed"),
        ("invoke_tool", "denied"),
    ]
    assert gate.verify_audit().ok


def test_audit_chain_verifies_and_detects_deliberate_edit(gate):
    gate.invoke_tool("support-agent", "crm:search_customers", {"query": ""})
    with pytest.raises(ToolError):
        gate.invoke_tool("guest-agent", "crm:get_customer",
                         {"customer_id": "CUS-1001"})
    result = gate.verify_audit()
    assert result.ok and result.entries == 2
    # Deliberate edit: rewrite history to hide the denial.
    gate.registry.conn.execute(
        "UPDATE audit SET outcome='allowed' WHERE outcome='denied'")
    gate.registry.conn.commit()
    result = gate.verify_audit()
    assert not result.ok
    assert result.first_bad_id == 2
    assert "edited" in result.reason


def test_audit_chain_detects_deleted_middle_entry(gate):
    for _ in range(3):
        gate.invoke_tool("support-agent", "crm:search_customers", {"query": ""})
    assert gate.verify_audit().ok
    gate.registry.conn.execute("DELETE FROM audit WHERE audit_id=2")
    gate.registry.conn.commit()
    result = gate.verify_audit()
    assert not result.ok and result.first_bad_id == 3


def test_audit_wrong_key_fails_verification(gate):
    gate.invoke_tool("support-agent", "crm:search_customers", {"query": ""})
    from toolgate.audit import AuditLog
    assert not AuditLog(gate.registry.conn, "wrong-key").verify().ok
    assert AuditLog(gate.registry.conn, AUDIT_KEY).verify().ok


def test_audit_detail_holds_no_personal_data(gate):
    gate.invoke_tool("support-agent", "crm:get_customer",
                     {"customer_id": "CUS-1001"})
    blob = " ".join(row["detail_json"] for row in audit_rows(gate))
    assert "amara.osei@example.co.uk" not in blob
    assert "7946" not in blob
    assert "arguments_sha256" in blob


def test_verify_command_passes_then_fails_after_edit(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLGATE_AUDIT_HMAC_KEY", AUDIT_KEY)
    db_path = str(tmp_path / "toolgate.db")
    registry = Registry(db_path)
    backends = all_backends()
    bootstrap(registry, backends)
    gate = ToolGate(registry, backends, audit_hmac_key=AUDIT_KEY)
    gate.invoke_tool("support-agent", "crm:search_customers", {"query": ""})
    registry.close()
    assert cli_main(["verify", "--db", db_path]) == 0
    registry = Registry(db_path)
    registry.conn.execute("UPDATE audit SET agent_id='someone-else'")
    registry.conn.commit()
    registry.close()
    assert cli_main(["verify", "--db", db_path]) == 1
    assert cli_main(["verify", "--db", str(tmp_path / "missing.db")]) == 2


# -- projection and redaction --------------------------------------------------------------

def test_get_customer_redacts_contact_fields_and_drops_notes(gate):
    gate.backends["crm"].store["customers"][0]["notes"] = ["Call Amara on 07700 900461"]
    result = gate.invoke_tool("support-agent", "crm:get_customer",
                              {"customer_id": "CUS-1001"})
    assert result["name"] == "Amara Osei"
    assert result["email"] == "a***@***"
    assert result["phone"] == "[redacted]"
    assert "notes" not in result
    assert "07700" not in json.dumps(result)


def test_search_customers_projects_list_without_contact_fields(gate):
    result = gate.invoke_tool("support-agent", "crm:search_customers",
                              {"query": ""})
    assert result["count"] == len(result["customers"]) == 4
    for customer in result["customers"]:
        assert set(customer) == {"customer_id", "name", "company", "city", "status"}
    assert "example.co.uk" not in json.dumps(result)


def test_free_text_redaction_masks_email_phone_postcode_and_ni():
    text = ("Email jo.ellis@example.co.uk, call +44 7700 900461 or 07700 900461, "
            "postcode LS1 4DY, NI AB123456C, card 4242 4242 4242 4242.")
    cleaned = redact_text(text)
    for secret in ("jo.ellis@example.co.uk", "7700", "LS1 4DY", "AB123456C",
                   "4242"):
        assert secret not in cleaned
    assert "j***@***" in cleaned


def test_unknown_tool_projection_drops_secrets_and_internal_fields():
    result = project_result("fake:tool", {
        "value": "ok", "password": "hunter2", "internal_score": 9,
        "nested": {"api_key": "sk-test", "email": "a.b@example.co.uk"},
    })
    assert result == {"value": "ok", "nested": {"email": "a***@***"}}


def test_document_body_returned_but_redacted(gate):
    gate.backends["documents"].store["documents"][0]["body"] = \
        "Contact amara.osei@example.co.uk about renewal."
    result = gate.invoke_tool("support-agent", "documents:get_document",
                              {"document_id": "DOC-4001"})
    assert "amara.osei@example.co.uk" not in result["body"]
    assert "a***@***" in result["body"]


def test_backend_error_is_audited_and_raised(gate):
    with pytest.raises(ToolError, match="customer not found"):
        gate.invoke_tool("support-agent", "crm:get_customer",
                         {"customer_id": "CUS-9999"})
    assert outcomes(gate) == ["error"]
