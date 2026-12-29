# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Measurement harness: prompt-token cost of the full tool catalog
# against the four meta-tools, discovery accuracy on a labelled query set,
# and local latency per meta-tool.
# Connections: gateway supplies META_TOOLS and discovery, backends supply the
# real catalog the synthetic tools are modelled on.

from __future__ import annotations

import json
import re
import statistics
import time
from typing import Any, Callable

from toolgate.gateway import META_TOOLS, ToolGate

# Deterministic token estimate, not a provider tokenizer. Words, numbers and
# single punctuation marks each count as one token, which tracks real BPE
# counts closely enough for a ratio and needs no third-party dependency.
# Every published number is labelled an estimate for this reason.
_TOKEN = re.compile(r"[A-Za-z]+|[0-9]+|[^\sA-Za-z0-9]")


def estimate_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


def catalog_tokens(tools: list[dict[str, Any]]) -> int:
    """Prompt cost of loading tool definitions, as compact JSON."""
    return estimate_tokens(json.dumps(tools, separators=(",", ":"), sort_keys=True))


_AREAS = ("customer", "invoice", "ticket", "document", "job", "payment",
          "account", "order", "contract", "report")
_ACTIONS = ("get", "list", "search", "create", "update", "check", "export",
            "archive")


def synthetic_catalog(count: int, real_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A catalog of `count` tools: real ones first, then deterministic filler.

    Filler tools copy the shape of a real tool (name, description, closed
    schema with described fields) so the token cost per tool stays honest
    as the catalog grows. No randomness: same count, same catalog.
    """
    catalog = [dict(tool) for tool in real_tools[:count]]
    index = 0
    while len(catalog) < count:
        area = _AREAS[index % len(_AREAS)]
        action = _ACTIONS[(index // len(_AREAS)) % len(_ACTIONS)]
        name = f"{action}_{area}_{index // (len(_AREAS) * len(_ACTIONS)) + 1}"
        catalog.append({
            "tool_id": f"synthetic:{name}",
            "server_id": "synthetic",
            "name": name,
            "description": f"{action.capitalize()} one {area} record by {area}_id, "
                           f"returning its current status and owner.",
            "input_schema": {
                "type": "object",
                "properties": {
                    f"{area}_id": {"type": "string",
                                   "description": f"{area.capitalize()} identifier"},
                    "limit": {"type": "integer", "description": "Maximum results"},
                },
                "required": [f"{area}_id"],
                "additionalProperties": False,
            },
            "risk_tier": "read",
        })
        index += 1
    return catalog


def token_report(real_tools: list[dict[str, Any]],
                 sizes: tuple[int, ...] = (19, 100, 1000)) -> list[dict[str, Any]]:
    """Full catalog in the prompt against the four meta-tools, per size."""
    meta = catalog_tokens(META_TOOLS)
    rows = []
    for size in sizes:
        full = catalog_tokens(synthetic_catalog(size, real_tools))
        rows.append({
            "tools": size,
            "full_catalog_tokens": full,
            "meta_tools_tokens": meta,
            "tokens_saved": full - meta,
            "saving_percent": round(100.0 * (full - meta) / full, 1) if full else 0.0,
        })
    return rows


# Labelled discovery queries: plain-language need, expected top tool.
# Every expected tool is a read tool the support agent is granted, so the
# set measures ranking quality, not grant hiding.
LABELLED_QUERIES: list[tuple[str, str]] = [
    ("find a customer by company name", "crm:search_customers"),
    ("look up one customer record", "crm:get_customer"),
    ("list invoices that are overdue", "billing:list_invoices"),
    ("get one invoice by its id", "billing:get_invoice"),
    ("show open support tickets", "support:list_tickets"),
    ("read one support ticket", "support:get_ticket"),
    ("search documents by title", "documents:search_documents"),
    ("open one document", "documents:get_document"),
    ("list scheduled jobs", "operations:list_jobs"),
    ("get one scheduled job", "operations:get_job"),
    ("customers in a city", "crm:search_customers"),
    ("invoice status and amount", "billing:get_invoice"),
]


def discovery_accuracy(gate: ToolGate, agent_id: str = "support-agent",
                       queries: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    """Top-1 and top-3 hit rate of FTS5 discovery on the labelled set."""
    labelled = queries if queries is not None else LABELLED_QUERIES
    details = []
    top1 = top3 = 0
    for query, expected in labelled:
        hits = [hit["tool_id"] for hit in gate.search_tools(agent_id, query, limit=5)]
        rank = hits.index(expected) + 1 if expected in hits else None
        top1 += rank == 1
        top3 += rank is not None and rank <= 3
        details.append({"query": query, "expected": expected,
                        "rank": rank, "hits": hits})
    total = len(labelled)
    return {
        "queries": total,
        "top1": top1,
        "top3": top3,
        "top1_percent": round(100.0 * top1 / total, 1) if total else 0.0,
        "top3_percent": round(100.0 * top3 / total, 1) if total else 0.0,
        "details": details,
    }


def _latency_ms(call: Callable[[], Any], repeats: int) -> dict[str, float]:
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        call()
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    p95 = samples[min(len(samples) - 1, int(0.95 * len(samples)))]
    return {"median_ms": round(statistics.median(samples), 3),
            "p95_ms": round(p95, 3)}


def meta_tool_latency(gate: ToolGate, agent_id: str = "support-agent",
                      repeats: int = 50) -> dict[str, dict[str, float]]:
    """Local in-process latency per meta-tool. Labelled local, not network."""
    return {
        "discover_server": _latency_ms(
            lambda: gate.discover_server(agent_id, "customer invoices"), repeats),
        "discover_tools": _latency_ms(
            lambda: gate.discover_tools(agent_id, "crm", "customer"), repeats),
        "get_tool_schema": _latency_ms(
            lambda: gate.get_tool_schema(agent_id, "crm:get_customer"), repeats),
        "invoke_tool": _latency_ms(
            lambda: gate.invoke_tool(agent_id, "crm:search_customers",
                                     {"query": "a", "limit": 1}), repeats),
    }
