# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Documents backend MCP server: search, read, create and delete documents.
# Connections: seed data in data.py, tool definitions from toolspec.py.

from __future__ import annotations

from toolgate.backends.base import BackendServer
from toolgate.backends.data import SEED
from toolgate.toolspec import RiskTier, ToolError, ToolSpec, schema, string


def _find(store, document_id):
    for document in store["documents"]:
        if document["document_id"] == document_id:
            return document
    raise ToolError(f"document not found: {document_id}")


def search_documents(store, query=""):
    q = query.lower()
    hits = [{k: v for k, v in d.items() if k != "body"} for d in store["documents"]
            if q in d["title"].lower() or q in d["kind"].lower()]
    return {"documents": hits, "count": len(hits)}


def get_document(store, document_id):
    return dict(_find(store, document_id))


def create_document(store, title, customer_id, kind, body):
    document_id = f"DOC-{4000 + len(store['documents']) + 1}"
    record = {"document_id": document_id, "title": title, "customer_id": customer_id, "kind": kind, "body": body}
    store["documents"].append(record)
    return {k: v for k, v in record.items() if k != "body"}


def delete_document(store, document_id):
    document = _find(store, document_id)
    store["documents"].remove(document)
    return {"deleted": document_id}


class DocumentsServer(BackendServer):
    server_id = "documents"
    name = "Documents"
    description = "Customer documents: contracts, policies and checklists."

    def __init__(self):
        super().__init__({"documents": SEED["documents"]})

    def register_tools(self):
        self.add(ToolSpec("documents", "search_documents", "Search documents by title or kind.",
                          schema({"query": string("Search text")}), RiskTier.READ, search_documents))
        self.add(ToolSpec("documents", "get_document", "Get one document, including its body, by document_id.",
                          schema({"document_id": string("Document identifier, for example DOC-4001")}, ["document_id"]),
                          RiskTier.READ, get_document))
        self.add(ToolSpec("documents", "create_document", "Create a document for a customer.",
                          schema({"title": string("Document title"), "customer_id": string("Customer identifier"),
                                  "kind": string("Document kind"), "body": string("Document body")},
                                 ["title", "customer_id", "kind", "body"]),
                          RiskTier.WRITE, create_document))
        self.add(ToolSpec("documents", "delete_document", "Permanently delete a document.",
                          schema({"document_id": string("Document identifier")}, ["document_id"]),
                          RiskTier.DANGEROUS, delete_document))
