# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for the five backend servers and their tool catalog.
# Connections: toolgate.backends, toolgate.toolspec.

import pytest

from toolgate.backends import all_backends
from toolgate.toolspec import RiskTier, ToolError


def backend(server_id):
    return {b.server_id: b for b in all_backends()}[server_id]


def test_five_backends_at_least_19_tools():
    backends = all_backends()
    assert [b.server_id for b in backends] == ["crm", "billing", "support", "documents", "operations"]
    assert sum(len(b.list_tools()) for b in backends) >= 19


def test_tool_ids_unique_and_schemas_closed():
    specs = [spec for b in all_backends() for spec in b.list_tools()]
    assert len({s.tool_id for s in specs}) == len(specs)
    for spec in specs:
        assert spec.input_schema["type"] == "object"
        assert spec.input_schema["additionalProperties"] is False
        assert spec.description


def test_dangerous_tools_cover_money_message_and_delete():
    dangerous = {s.tool_id for b in all_backends() for s in b.list_tools() if s.risk_tier is RiskTier.DANGEROUS}
    assert "billing:issue_refund" in dangerous
    assert "support:send_customer_message" in dangerous
    assert "crm:delete_customer" in dangerous
    assert "documents:delete_document" in dangerous


def test_crm_search_get_create_note():
    crm = backend("crm")
    assert crm.call_tool("search_customers", {"query": "leeds"})["count"] == 1
    assert crm.call_tool("get_customer", {"customer_id": "CUS-1001"})["company"] == "Northgate Lettings Ltd"
    created = crm.call_tool("create_customer", {"name": "Jo Ellis", "company": "Ellis Legal Ltd",
                                                "email": "jo.ellis@example.co.uk", "city": "York"})
    assert created["customer_id"].startswith("CUS-")
    assert crm.call_tool("update_customer_note", {"customer_id": "CUS-1001", "note": "Renewal call booked"})["notes"]


def test_delete_is_scoped_to_instance():
    crm = backend("crm")
    assert crm.call_tool("delete_customer", {"customer_id": "CUS-1004"}) == {"deleted": "CUS-1004"}
    with pytest.raises(ToolError):
        crm.call_tool("get_customer", {"customer_id": "CUS-1004"})
    assert backend("crm").call_tool("get_customer", {"customer_id": "CUS-1004"})["name"] == "Tom Whitaker"


def test_refund_moves_money_once():
    billing = backend("billing")
    refund = billing.call_tool("issue_refund", {"invoice_id": "INV-2001", "amount_pence": 10000, "reason": "Goodwill"})
    assert refund["status"] == "issued" and refund["currency"] == "GBP"
    assert billing.call_tool("get_invoice", {"invoice_id": "INV-2001"})["status"] == "refunded"
    with pytest.raises(ToolError):
        billing.call_tool("issue_refund", {"invoice_id": "INV-2001", "amount_pence": 1, "reason": "Again"})


def test_refund_rejects_open_invoice_and_over_amount():
    billing = backend("billing")
    with pytest.raises(ToolError):
        billing.call_tool("issue_refund", {"invoice_id": "INV-2002", "amount_pence": 1, "reason": "Not paid"})
    with pytest.raises(ToolError):
        billing.call_tool("issue_refund", {"invoice_id": "INV-2001", "amount_pence": 99999999, "reason": "Too much"})


def test_external_message_queued_not_sent():
    support = backend("support")
    message = support.call_tool("send_customer_message",
                                {"customer_id": "CUS-1001", "channel": "email", "body": "Your ticket is updated."})
    assert message["status"] == "queued"


def test_documents_and_operations_round_trip():
    docs = backend("documents")
    assert docs.call_tool("search_documents", {"query": "contract"})["count"] == 1
    assert "body" in docs.call_tool("get_document", {"document_id": "DOC-4001"})
    ops = backend("operations")
    job = ops.call_tool("schedule_job", {"customer_id": "CUS-1001", "title": "Review", "scheduled_for": "2027-02-01"})
    assert ops.call_tool("cancel_job", {"job_id": job["job_id"]})["status"] == "cancelled"
    with pytest.raises(ToolError):
        ops.call_tool("cancel_job", {"job_id": "JOB-5003"})


def test_argument_validation_rejects_unknown_missing_and_wrong_type():
    crm = backend("crm")
    with pytest.raises(ToolError, match="unknown fields"):
        crm.call_tool("get_customer", {"customer_id": "CUS-1001", "admin": True})
    with pytest.raises(ToolError, match="missing required"):
        crm.call_tool("get_customer", {})
    with pytest.raises(ToolError, match="must be string"):
        crm.call_tool("get_customer", {"customer_id": 1001})
    with pytest.raises(ToolError, match="unknown tool"):
        crm.call_tool("drop_everything", {})


def test_enum_validation():
    support = backend("support")
    with pytest.raises(ToolError, match="must be one of"):
        support.call_tool("create_ticket", {"customer_id": "CUS-1001", "subject": "Help", "priority": "urgent"})
