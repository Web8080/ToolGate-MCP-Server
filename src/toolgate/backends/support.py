# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Support backend MCP server: tickets and outbound customer messages.
# Connections: seed data in data.py, tool definitions from toolspec.py.

from __future__ import annotations

from toolgate.backends.base import BackendServer
from toolgate.backends.data import SEED
from toolgate.toolspec import RiskTier, ToolError, ToolSpec, schema, string


def _find(store, ticket_id):
    for ticket in store["tickets"]:
        if ticket["ticket_id"] == ticket_id:
            return ticket
    raise ToolError(f"ticket not found: {ticket_id}")


def list_tickets(store, status=""):
    hits = [t for t in store["tickets"] if not status or t["status"] == status]
    return {"tickets": hits, "count": len(hits)}


def get_ticket(store, ticket_id):
    return dict(_find(store, ticket_id))


def create_ticket(store, customer_id, subject, priority):
    ticket_id = f"TKT-{3000 + len(store['tickets']) + 1}"
    record = {"ticket_id": ticket_id, "customer_id": customer_id, "subject": subject,
              "priority": priority, "status": "open"}
    store["tickets"].append(record)
    return dict(record)


def send_customer_message(store, customer_id, channel, body):
    """Send an external message to a customer. Dangerous tier."""
    message = {"message_id": f"MSG-{len(store['outbox']) + 1:04d}", "customer_id": customer_id,
               "channel": channel, "body": body, "status": "queued"}
    store["outbox"].append(message)
    return dict(message)


class SupportServer(BackendServer):
    server_id = "support"
    name = "Support"
    description = "Support tickets and outbound customer messages."

    def __init__(self):
        super().__init__({"tickets": SEED["tickets"], "outbox": SEED["outbox"]})

    def register_tools(self):
        self.add(ToolSpec("support", "list_tickets", "List support tickets, optionally filtered by status.",
                          schema({"status": string("Ticket status filter")}), RiskTier.READ, list_tickets))
        self.add(ToolSpec("support", "get_ticket", "Get one support ticket by ticket_id.",
                          schema({"ticket_id": string("Ticket identifier, for example TKT-3001")}, ["ticket_id"]),
                          RiskTier.READ, get_ticket))
        priority = string("Ticket priority")
        priority["enum"] = ["low", "medium", "high"]
        self.add(ToolSpec("support", "create_ticket", "Create a support ticket for a customer.",
                          schema({"customer_id": string("Customer identifier"), "subject": string("Ticket subject"),
                                  "priority": priority}, ["customer_id", "subject", "priority"]),
                          RiskTier.WRITE, create_ticket))
        channel = string("Message channel")
        channel["enum"] = ["email", "sms"]
        self.add(ToolSpec("support", "send_customer_message", "Send an external email or SMS message to a customer.",
                          schema({"customer_id": string("Customer identifier"), "channel": channel,
                                  "body": string("Message body")}, ["customer_id", "channel", "body"]),
                          RiskTier.DANGEROUS, send_customer_message))
