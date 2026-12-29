# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Response projection and personal data redaction before results reach an agent.
# Connections: gateway runs every backend result through project_result, audit details
# are redacted with redact_value before storage.

from __future__ import annotations

import re
from typing import Any

# Fields an agent never receives, whatever the backend returns.
_DROP_KEYS = frozenset({
    "notes", "password", "secret", "token", "api_key", "access_token",
    "refresh_token", "private_key", "session_id",
})
# Fields kept in shape but masked, so the agent knows a value exists.
_MASK_KEYS = frozenset({
    "email", "phone", "mobile", "telephone", "postcode", "address",
    "date_of_birth", "national_insurance", "card_number", "sort_code",
    "account_number",
})

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_UK_PHONE = re.compile(r"(?:\+44|0)(?:[\s-]?\d){9,10}\b")
_POSTCODE = re.compile(r"\b[A-Za-z]{1,2}\d[A-Za-z\d]?\s*\d[A-Za-z]{2}\b")
_NI_NUMBER = re.compile(r"\b[A-Za-z]{2}\d{6}[A-Za-z]\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")

_MAX_STRING = 4000
_MAX_LIST = 100

_CUSTOMER_LIST = ("customer_id", "name", "company", "city", "status")
_CUSTOMER = _CUSTOMER_LIST + ("email", "phone")
_INVOICE = ("invoice_id", "customer_id", "amount_pence", "currency", "status",
            "due_date", "description")
_TICKET = ("ticket_id", "customer_id", "subject", "priority", "status")
_DOCUMENT_LIST = ("document_id", "title", "customer_id", "kind")
_DOCUMENT = _DOCUMENT_LIST + ("body",)
_JOB = ("job_id", "customer_id", "title", "status", "scheduled_for")

# Projection allowlist per tool. List tools return the minimum an agent needs
# to choose a record; contact fields only appear, masked, on a single record.
# A tool with no entry falls back to dropping internal keys and redacting.
PROJECTION: dict[str, tuple[str, ...]] = {
    "crm:search_customers": ("customers", "count"),
    "crm:get_customer": _CUSTOMER,
    "crm:create_customer": _CUSTOMER,
    "crm:update_customer_note": ("customer_id", "notes_count"),
    "crm:delete_customer": ("deleted",),
    "billing:list_invoices": ("invoices", "count"),
    "billing:get_invoice": _INVOICE,
    "billing:create_invoice": _INVOICE,
    "billing:issue_refund": ("refund_id", "invoice_id", "amount_pence",
                             "currency", "reason", "status"),
    "billing:send_payment_reminder": ("channel", "invoice_id", "customer_id", "status"),
    "support:list_tickets": ("tickets", "count"),
    "support:get_ticket": _TICKET,
    "support:create_ticket": _TICKET,
    "support:send_customer_message": ("message_id", "customer_id", "channel", "status"),
    "documents:search_documents": ("documents", "count"),
    "documents:get_document": _DOCUMENT,
    "documents:create_document": _DOCUMENT_LIST,
    "documents:delete_document": ("deleted",),
    "operations:list_jobs": ("jobs", "count"),
    "operations:get_job": _JOB,
    "operations:schedule_job": _JOB,
    "operations:cancel_job": _JOB,
}

_LIST_FIELDS: dict[str, tuple[str, ...]] = {
    "customers": _CUSTOMER_LIST,
    "invoices": _INVOICE,
    "tickets": _TICKET,
    "documents": _DOCUMENT_LIST,
    "jobs": _JOB,
}


def _mask_email(value: str) -> str:
    local, _, _domain = value.partition("@")
    return f"{local[:1]}***@***" if local else "***@***"


def redact_text(text: str) -> str:
    """Mask personal data patterns inside free text."""
    text = _EMAIL.sub(lambda m: _mask_email(m.group(0)), text)
    text = _NI_NUMBER.sub("[redacted]", text)
    text = _UK_PHONE.sub("[redacted]", text)
    text = _POSTCODE.sub("[redacted]", text)
    text = _CARD.sub("[redacted]", text)
    if len(text) > _MAX_STRING:
        text = text[:_MAX_STRING] + " [truncated]"
    return text


def redact_value(value: Any, key: str = "") -> Any:
    """Recursively mask personal data and drop secrets, keeping the shape."""
    lowered = key.lower()
    if lowered in _DROP_KEYS or lowered.startswith("internal_"):
        return None
    if isinstance(value, dict):
        cleaned = {}
        for name, item in value.items():
            if name.lower() in _DROP_KEYS or name.lower().startswith("internal_"):
                continue
            cleaned[name] = redact_value(item, name)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value[:_MAX_LIST]]
    if isinstance(value, str):
        if lowered in _MASK_KEYS:
            if not value:
                return value
            return _mask_email(value) if lowered == "email" and "@" in value else "[redacted]"
        return redact_text(value)
    return value


def _project_record(record: Any, fields: tuple[str, ...]) -> Any:
    if not isinstance(record, dict):
        return redact_value(record)
    projected: dict[str, Any] = {}
    for field in fields:
        if field == "notes_count" and "notes" in record:
            projected[field] = len(record["notes"] or [])
        elif field in record:
            projected[field] = redact_value(record[field], field)
    return projected


def project_result(tool_id: str, result: Any) -> Any:
    """Allowlist fields for one tool, then redact what remains.

    Projection runs before redaction: fields the agent does not need never
    leave the gateway, and personal data in the fields it does need is
    masked. Nested record lists get their own list projection.
    """
    fields = PROJECTION.get(tool_id)
    if fields is None or not isinstance(result, dict):
        return redact_value(result)
    projected: dict[str, Any] = {}
    for field in fields:
        if field == "notes_count" and "notes" in result:
            projected[field] = len(result["notes"] or [])
            continue
        if field not in result:
            continue
        value = result[field]
        nested = _LIST_FIELDS.get(field)
        if nested and isinstance(value, list):
            projected[field] = [_project_record(item, nested)
                                for item in value[:_MAX_LIST]]
        else:
            projected[field] = redact_value(value, field)
    return projected
