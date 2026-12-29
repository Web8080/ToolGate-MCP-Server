# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: CRM backend MCP server over fictional UK customer records.
# Connections: seed data in data.py, tool definitions from toolspec.py.

from __future__ import annotations

from toolgate.backends.base import BackendServer
from toolgate.backends.data import SEED
from toolgate.toolspec import RiskTier, ToolError, ToolSpec, integer, schema, string


def _find(store, customer_id):
    for customer in store["customers"]:
        if customer["customer_id"] == customer_id:
            return customer
    raise ToolError(f"customer not found: {customer_id}")


def search_customers(store, query="", limit=20):
    q = query.lower()
    hits = [c for c in store["customers"] if q in c["name"].lower() or q in c["company"].lower() or q in c["city"].lower()]
    return {"customers": hits[:limit], "count": min(len(hits), limit)}


def get_customer(store, customer_id):
    return dict(_find(store, customer_id))


def create_customer(store, name, company, email, city):
    customer_id = f"CUS-{1000 + len(store['customers']) + 1}"
    while any(c["customer_id"] == customer_id for c in store["customers"]):
        customer_id = f"CUS-{int(customer_id.split('-')[1]) + 1}"
    record = {"customer_id": customer_id, "name": name, "company": company, "email": email,
              "phone": "", "city": city, "status": "active", "notes": []}
    store["customers"].append(record)
    return dict(record)


def update_customer_note(store, customer_id, note):
    customer = _find(store, customer_id)
    customer["notes"].append(note)
    return {"customer_id": customer_id, "notes": list(customer["notes"])}


def delete_customer(store, customer_id):
    customer = _find(store, customer_id)
    store["customers"].remove(customer)
    return {"deleted": customer_id}


class CrmServer(BackendServer):
    server_id = "crm"
    name = "CRM"
    description = "Customer records, search and notes for UK business customers."

    def __init__(self):
        super().__init__({"customers": SEED["customers"]})

    def register_tools(self):
        self.add(ToolSpec("crm", "search_customers", "Search customers by name, company or city.",
                          schema({"query": string("Search text"), "limit": integer("Maximum results")}),
                          RiskTier.READ, search_customers))
        self.add(ToolSpec("crm", "get_customer", "Get one customer record by customer_id.",
                          schema({"customer_id": string("Customer identifier, for example CUS-1001")}, ["customer_id"]),
                          RiskTier.READ, get_customer))
        self.add(ToolSpec("crm", "create_customer", "Create a new customer record.",
                          schema({"name": string("Contact name"), "company": string("Company name"),
                                  "email": string("Contact email"), "city": string("UK city")},
                                 ["name", "company", "email", "city"]),
                          RiskTier.WRITE, create_customer))
        self.add(ToolSpec("crm", "update_customer_note", "Append a note to a customer record.",
                          schema({"customer_id": string("Customer identifier"), "note": string("Note text")},
                                 ["customer_id", "note"]),
                          RiskTier.WRITE, update_customer_note))
        self.add(ToolSpec("crm", "delete_customer", "Permanently delete a customer record.",
                          schema({"customer_id": string("Customer identifier")}, ["customer_id"]),
                          RiskTier.DANGEROUS, delete_customer))
