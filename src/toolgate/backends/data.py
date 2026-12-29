# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Fictional UK business seed data for the five backend servers.
# Connections: each backend server deep-copies its section of SEED at start-up.

from __future__ import annotations

SEED = {
    "customers": [
        {"customer_id": "CUS-1001", "name": "Amara Osei", "company": "Northgate Lettings Ltd", "email": "amara.osei@example.co.uk", "phone": "+44 20 7946 0101", "city": "London", "status": "active", "notes": []},
        {"customer_id": "CUS-1002", "name": "Ben Hartley", "company": "Hartley Roofing Ltd", "email": "ben.hartley@example.co.uk", "phone": "+44 161 496 0102", "city": "Manchester", "status": "active", "notes": []},
        {"customer_id": "CUS-1003", "name": "Priya Nair", "company": "Nair Dental Practice", "email": "priya.nair@example.co.uk", "phone": "+44 113 496 0103", "city": "Leeds", "status": "active", "notes": []},
        {"customer_id": "CUS-1004", "name": "Tom Whitaker", "company": "Whitaker Print Co", "email": "tom.whitaker@example.co.uk", "phone": "+44 117 496 0104", "city": "Bristol", "status": "dormant", "notes": []},
    ],
    "invoices": [
        {"invoice_id": "INV-2001", "customer_id": "CUS-1001", "amount_pence": 149900, "currency": "GBP", "status": "paid", "due_date": "2026-12-15", "description": "December service plan"},
        {"invoice_id": "INV-2002", "customer_id": "CUS-1002", "amount_pence": 49900, "currency": "GBP", "status": "open", "due_date": "2027-01-10", "description": "January service plan"},
        {"invoice_id": "INV-2003", "customer_id": "CUS-1003", "amount_pence": 89900, "currency": "GBP", "status": "overdue", "due_date": "2026-12-01", "description": "November service plan"},
    ],
    "refunds": [],
    "tickets": [
        {"ticket_id": "TKT-3001", "customer_id": "CUS-1001", "subject": "Dashboard login loop", "priority": "high", "status": "open"},
        {"ticket_id": "TKT-3002", "customer_id": "CUS-1002", "subject": "Invoice copy request", "priority": "low", "status": "open"},
        {"ticket_id": "TKT-3003", "customer_id": "CUS-1003", "subject": "Export to CSV failing", "priority": "medium", "status": "pending"},
    ],
    "outbox": [],
    "documents": [
        {"document_id": "DOC-4001", "title": "Service agreement Northgate", "customer_id": "CUS-1001", "kind": "contract", "body": "Fictional service agreement for Northgate Lettings Ltd."},
        {"document_id": "DOC-4002", "title": "Data processing addendum", "customer_id": "CUS-1002", "kind": "policy", "body": "Fictional data processing addendum."},
        {"document_id": "DOC-4003", "title": "Onboarding checklist Leeds", "customer_id": "CUS-1003", "kind": "checklist", "body": "Fictional onboarding checklist."},
    ],
    "jobs": [
        {"job_id": "JOB-5001", "customer_id": "CUS-1001", "title": "Quarterly account review", "status": "scheduled", "scheduled_for": "2027-01-06"},
        {"job_id": "JOB-5002", "customer_id": "CUS-1002", "title": "Site survey Manchester", "status": "scheduled", "scheduled_for": "2027-01-08"},
        {"job_id": "JOB-5003", "customer_id": "CUS-1003", "title": "Training session Leeds", "status": "completed", "scheduled_for": "2026-12-10"},
    ],
}
