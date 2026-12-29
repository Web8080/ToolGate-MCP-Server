# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Billing backend MCP server: GBP invoices, refunds and payment reminders.
# Connections: seed data in data.py, tool definitions from toolspec.py.

from __future__ import annotations

from toolgate.backends.base import BackendServer
from toolgate.backends.data import SEED
from toolgate.toolspec import RiskTier, ToolError, ToolSpec, integer, schema, string


def _find(store, invoice_id):
    for invoice in store["invoices"]:
        if invoice["invoice_id"] == invoice_id:
            return invoice
    raise ToolError(f"invoice not found: {invoice_id}")


def list_invoices(store, status=""):
    hits = [i for i in store["invoices"] if not status or i["status"] == status]
    return {"invoices": hits, "count": len(hits)}


def get_invoice(store, invoice_id):
    return dict(_find(store, invoice_id))


def create_invoice(store, customer_id, amount_pence, description, due_date):
    if amount_pence <= 0:
        raise ToolError("amount_pence must be positive")
    invoice_id = f"INV-{2000 + len(store['invoices']) + 1}"
    record = {"invoice_id": invoice_id, "customer_id": customer_id, "amount_pence": amount_pence,
              "currency": "GBP", "status": "open", "due_date": due_date, "description": description}
    store["invoices"].append(record)
    return dict(record)


def issue_refund(store, invoice_id, amount_pence, reason):
    """Move money back to the customer. Dangerous tier: approval before execution."""
    invoice = _find(store, invoice_id)
    if invoice["status"] != "paid":
        raise ToolError("only a paid invoice can be refunded")
    if amount_pence <= 0 or amount_pence > invoice["amount_pence"]:
        raise ToolError("refund amount must be positive and no more than the invoice total")
    refund = {"refund_id": f"REF-{len(store['refunds']) + 1:04d}", "invoice_id": invoice_id,
              "amount_pence": amount_pence, "currency": "GBP", "reason": reason, "status": "issued"}
    store["refunds"].append(refund)
    invoice["status"] = "refunded"
    return dict(refund)


def send_payment_reminder(store, invoice_id):
    invoice = _find(store, invoice_id)
    message = {"channel": "email", "invoice_id": invoice_id, "customer_id": invoice["customer_id"],
               "status": "queued", "body": f"Reminder: invoice {invoice_id} is {invoice['status']}."}
    store["outbox"].append(message)
    return dict(message)


class BillingServer(BackendServer):
    server_id = "billing"
    name = "Billing"
    description = "GBP invoices, refunds and payment reminders."

    def __init__(self):
        super().__init__({"invoices": SEED["invoices"], "refunds": SEED["refunds"], "outbox": SEED["outbox"]})

    def register_tools(self):
        status = string("Invoice status filter")
        status["enum"] = ["", "open", "paid", "overdue", "refunded"]
        self.add(ToolSpec("billing", "list_invoices", "List invoices, optionally filtered by status.",
                          schema({"status": status}), RiskTier.READ, list_invoices))
        self.add(ToolSpec("billing", "get_invoice", "Get one invoice by invoice_id.",
                          schema({"invoice_id": string("Invoice identifier, for example INV-2001")}, ["invoice_id"]),
                          RiskTier.READ, get_invoice))
        self.add(ToolSpec("billing", "create_invoice", "Create an open GBP invoice for a customer.",
                          schema({"customer_id": string("Customer identifier"),
                                  "amount_pence": integer("Amount in pence"),
                                  "description": string("Invoice description"),
                                  "due_date": string("Due date, YYYY-MM-DD")},
                                 ["customer_id", "amount_pence", "description", "due_date"]),
                          RiskTier.WRITE, create_invoice))
        self.add(ToolSpec("billing", "issue_refund", "Refund money to a customer against a paid invoice.",
                          schema({"invoice_id": string("Invoice identifier"),
                                  "amount_pence": integer("Refund amount in pence"),
                                  "reason": string("Refund reason")},
                                 ["invoice_id", "amount_pence", "reason"]),
                          RiskTier.DANGEROUS, issue_refund))
        self.add(ToolSpec("billing", "send_payment_reminder", "Send a payment reminder email for an invoice.",
                          schema({"invoice_id": string("Invoice identifier")}, ["invoice_id"]),
                          RiskTier.DANGEROUS, send_payment_reminder))
