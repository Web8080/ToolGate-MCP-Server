# ToolGate MCP Server

An MCP server that gives agents four meta-tools to discover and invoke granted business tools safely, with approvals, rate limits and a tamper-evident audit trail.

Agents connect to one server instead of loading every business tool into the prompt. ToolGate hides servers and tools an agent was never granted, checks identity, grants, rate limits and arguments before forwarding a call, and writes an audit record for every request.

## Status

Implemented so far:

- Five backend MCP servers with fictional UK business data: CRM, billing, support, documents and operations, 22 tools in total.
- Risk tiers on every tool: `read`, `write` and `dangerous`. Dangerous tools include issuing a GBP refund, sending an external customer message and deleting records.
- Closed input schemas on every tool (`additionalProperties: false`), with unknown fields, missing required fields, wrong types and bad enum values rejected before a handler runs.
- SQLite registry for servers, tools, agents, grants and audit. Synced tools start disabled and are enabled one by one. Sync never auto-exposes a new tool.
- Configuration from `.env`, with model keys left empty. Every test passes with no key.

Roadmap, in build order: registry sync and the four meta-tools (`discover_server`, `discover_tools`, `get_tool_schema`, `invoke_tool`) with grants enforced on discovery; the invoke path with human approval, rate limits, an HMAC-linked audit chain, response projection and personal data redaction; an agent demo with a deterministic offline mode, command line and dashboard; measured token savings and discovery accuracy.

## Backend servers

| Server | Tools | Dangerous tools |
| --- | --- | --- |
| `crm` | search, get, create, note, delete customer | `delete_customer` |
| `billing` | list, get, create invoice, refund, payment reminder | `issue_refund`, `send_payment_reminder` |
| `support` | list, get, create ticket, send message | `send_customer_message` |
| `documents` | search, get, create, delete document | `delete_document` |
| `operations` | list, get, schedule, cancel job | none |

All data is fictional. Money is handled in pence with currency GBP. Outbound messages are queued in an outbox, never sent.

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
    Gateway --> Registry[("SQLite registry<br/>servers, tools, grants, audit")]
    Gateway --> CRM["CRM backend"]
    Gateway --> Billing["Billing backend"]
    Gateway --> Support["Support backend"]
    Gateway --> Documents["Documents backend"]
    Gateway --> Operations["Operations backend"]
```

Implemented today: the five backends and the registry. The gateway layer with the four meta-tools is the next build stage. SQLite is the right store at this scale: one writer, embedded, transactional. The first bottleneck at customer scale is concurrent audit writes, which is where a client-server database replaces SQLite while the schema stays the same.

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
        +enable_tool(tool_id)
        +add_agent()
        +grant()
        +list_tools()
        +counts()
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
```

### Data model

Generated from the real schema, see [docs/data-model.md](docs/data-model.md) and the DBML source in [docs/schema.dbml](docs/schema.dbml). Regenerate with `python scripts/gen_schema.py`.

## Security posture

Deny by default at every layer: tools disabled until enabled, agents with no grants discover nothing, dangerous tools classified at definition time, arguments validated against the stored schema, and an audit table designed for an HMAC-linked chain so edited history is detectable.

## Licence

MIT. Author: Victor Ibhafidon.
