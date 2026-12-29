# ToolGate MCP Server

An MCP server that gives agents four meta-tools to discover and invoke granted business tools safely, with approvals, rate limits and a tamper-evident audit trail.

Agents connect to one server instead of loading every business tool into the prompt. ToolGate hides servers and tools an agent was never granted, checks identity, grants, rate limits and arguments before forwarding a call, and writes an audit record for every request.

## Status

Implemented so far:

- Five backend MCP servers with fictional UK business data: CRM, billing, support, documents and operations, 22 tools in total.
- Risk tiers on every tool: `read`, `write` and `dangerous`. Dangerous tools include issuing a GBP refund, sending an external customer message and deleting records.
- Closed input schemas on every tool (`additionalProperties: false`), with unknown fields, missing required fields, wrong types and bad enum values rejected before a handler runs.
- SQLite registry for servers, tools, agents, grants, approvals and audit.
- Registry sync that crawls each backend tool list. New tools start disabled and are enabled one by one. Sync never auto-exposes a new tool, never re-enables a disabled one, and disables (never deletes) tools a backend stops offering.
- The ToolGate MCP server with four meta-tools: `discover_server`, `discover_tools`, `get_tool_schema`, `invoke_tool`, served over FastMCP with the agent identity fixed at connection time.
- Grants enforced on discovery: ungranted servers and tools are hidden, not refused, and a schema lookup for a hidden tool returns the same "not found" as a tool that does not exist. Deny beats approval beats allow. Three seeded agents: a support agent with broad read access, an intern agent on one server with a tight rate limit, and a guest agent with no grants that discovers nothing.
- FTS5 full-text discovery search with porter stemming and BM25 ranking, so "refunding" finds the refund tool. User input is quoted term by term, so FTS5 operators cannot be injected.
- The invoke path, in order: identity, per-agent rate limit, grant and visibility, gateway-side argument validation against the schema stored in the registry (unknown fields rejected), then permission. Allow executes read and write tools. Deny and no grant stay hidden as "tool not found", with the real reason recorded for operators.
- Human approval: an approval grant, and every dangerous tool even under an allow grant, creates a pending approval and executes nothing. A person other than the requesting agent approves or rejects it. The decision is committed and audited before execution, the exact approved arguments run once, and grants and schema are rechecked at execution time so a revoked grant blocks a stale approval. Approvals expire after 24 hours by default.
- Per-agent rate limits over a sliding one-minute window, counted from the audit trail. Denied, invalid and approval-gated attempts count, so probing is limited too. The intern agent is capped at 5 invoke attempts per minute.
- An HMAC-linked audit chain covering every request, discovery included, with outcomes allowed, denied, validation_failed, approval_required, rate_limited and error. Audit details hold argument keys and a hash, never raw argument or result values. `python -m toolgate verify` recomputes the chain and fails at the first edited, deleted or reordered entry.
- Response projection and personal data redaction before results return to the agent: per-tool field allowlists, contact fields masked on single records and absent from lists, notes and message bodies dropped, and email, UK phone, postcode, National Insurance and card patterns masked in free text.
- Configuration from `.env`, with model keys left empty. Every test passes with no key.

Roadmap, in build order: an agent demo with a deterministic offline mode, the full command line and dashboard; measured token savings and discovery accuracy; hardening and release.

## Backend servers

| Server | Tools | Dangerous tools |
| --- | --- | --- |
| `crm` | search, get, create, note, delete customer | `delete_customer` |
| `billing` | list, get, create invoice, refund, payment reminder | `issue_refund`, `send_payment_reminder` |
| `support` | list, get, create ticket, send message | `send_customer_message` |
| `documents` | search, get, create, delete document | `delete_document` |
| `operations` | list, get, schedule, cancel job | none |

All data is fictional. Money is handled in pence with currency GBP. Outbound messages are queued in an outbox, never sent.

## Invoke, approval and audit

An allowed call returns the projected, redacted result. A gated call returns `approval_required` with an approval id and executes nothing:

```python
result = gate.invoke_tool("intern-agent", "support:send_customer_message",
                          {"customer_id": "CUS-1001", "channel": "email",
                           "body": "Your ticket is updated."})
# {"status": "approval_required", "approval_id": 1, ...}
gate.list_approvals()                       # operator queue, exact arguments
gate.approve(result["approval_id"], approver="victor", note="Checked")
gate.reject(other_id, approver="victor", note="Wrong channel")
gate.audit_trail(limit=20)                  # blocked, gated and limited calls
gate.verify_audit()                         # chain check, first bad entry named
```

Verify a registry file from the command line, with `TOOLGATE_AUDIT_HMAC_KEY` set in the environment or `.env`:

```bash
PYTHONPATH=src python -m toolgate verify --db toolgate.db
# audit chain OK: 11 entries verified
```

## Run the tests

```bash
python -m venv .venv
.venv/bin/pip install pytest
.venv/bin/python -m pytest -q
```

Python 3.12 or later. The runtime has no third-party dependencies. Optional extras in `pyproject.toml` cover the FastMCP transport and a model provider client.

## Configuration

Copy `.env.example` to `.env`. Every key ships empty:

- `GROQ_API_KEY`, `OPENROUTER_API_KEY`: optional model providers for the agent demo.
- `TOOLGATE_DB_PATH`: SQLite registry path, default `toolgate.db`.
- `TOOLGATE_AUDIT_HMAC_KEY`: key for the audit chain.

`.env` is gitignored. Never commit a real key.

## System design

### High-Level Design

```mermaid
flowchart TB
    Agent["AI agent"] -->|"MCP, synchronous"| Gateway["ToolGate MCP server<br/>four meta-tools"]
    Operator["Human approver"] -->|"approve or reject, synchronous"| Gateway
    Gateway --> Registry[("SQLite registry<br/>servers, tools, grants, approvals, audit")]
    Gateway --> CRM["CRM backend"]
    Gateway --> Billing["Billing backend"]
    Gateway --> Support["Support backend"]
    Gateway --> Documents["Documents backend"]
    Gateway --> Operations["Operations backend"]
```

Implemented today: the five backends, the registry with sync, and the gateway layer with the four meta-tools, identity, grants, FTS5 discovery, the invoke path with approval, rate limits, the HMAC audit chain, projection and redaction. SQLite is the right store at this scale: one writer, embedded, transactional. The first bottleneck at customer scale is concurrent audit writes, which is where a client-server database replaces SQLite while the schema stays the same.

### Low-Level Design

```mermaid
classDiagram
    class BackendServer {
        +server_id
        +list_tools()
        +get_tool(name)
        +call_tool(name, arguments)
    }
    class CrmServer
    class BillingServer
    class SupportServer
    class DocumentsServer
    class OperationsServer
    class ToolSpec {
        +tool_id
        +input_schema
        +risk_tier
        +public_dict()
    }
    class Registry {
        +register_backend(backend)
        +sync_backend(backend)
        +enable_tool(tool_id)
        +add_agent()
        +grant()
        +create_approval()
        +decide_approval()
        +list_tools()
        +counts()
    }
    class ToolGate {
        +discover_server(agent_id, query)
        +discover_tools(agent_id, server_id, query)
        +get_tool_schema(agent_id, tool_id)
        +invoke_tool(agent_id, tool_id, arguments)
        +approve(approval_id, approver)
        +reject(approval_id, approver)
        +audit_trail()
        +verify_audit()
    }
    class AuditLog {
        +append(action, outcome, detail)
        +trail(limit, agent_id)
        +verify()
    }
    class VerifyResult {
        +ok
        +entries
        +first_bad_id
        +summary()
    }
    class SyncReport {
        +added
        +updated
        +removed_disabled
        +summary()
    }
    class Config {
        +db_path
        +model_configured
    }
    BackendServer <|-- CrmServer
    BackendServer <|-- BillingServer
    BackendServer <|-- SupportServer
    BackendServer <|-- DocumentsServer
    BackendServer <|-- OperationsServer
    BackendServer --> ToolSpec : registers
    Registry --> BackendServer : syncs catalog
    ToolGate --> Registry : grants, approvals and FTS5 discovery
    ToolGate --> BackendServer : forwards granted calls
    ToolGate --> AuditLog : every request
    AuditLog --> VerifyResult : chain verification
    Registry --> SyncReport : reports each sync
```

### Data model

Generated from the real schema, see [docs/data-model.md](docs/data-model.md) and the DBML source in [docs/schema.dbml](docs/schema.dbml). Regenerate with `python scripts/gen_schema.py`.

## Security posture

Deny by default at every layer: tools disabled until enabled, agents with no grants discover nothing, dangerous tools gated for human approval even under an allow grant, arguments validated at the gateway against the stored schema with unknown fields rejected, per-agent rate limits counted from the audit trail, results projected and redacted, and every request written to an HMAC-linked audit chain so edited history is detectable.

Honest limits: set `TOOLGATE_AUDIT_HMAC_KEY` to a real secret in deployment. With an empty key the chain detects accidental edits, but anyone who can write the database could recompute it. Deleting the final audit entry is only detectable against an externally anchored head hash. Approval arguments are stored in the registry so the exact approved call can run, so the database file itself needs operator-only access.

## Licence

MIT. Author: Victor Ibhafidon.
