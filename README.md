# ToolGate MCP Server

<img src="docs/logo.svg" alt="ToolGate logo" width="96">

An MCP server that gives agents four meta-tools to discover and invoke granted business tools safely, with approvals, rate limits and a tamper-evident audit trail.

Agents connect to one server instead of loading every business tool into the prompt. ToolGate hides servers and tools an agent was never granted, checks identity, grants, rate limits and arguments before forwarding a call, and writes an audit record for every request.

## Status

### Implemented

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
- An agent demo with a deterministic offline planner that discovers, loads one schema and invokes through the gateway, plus a free-tier tool-calling model path (Groq or OpenRouter) that activates only when a key is plugged into `.env`. The model only ever sees the four meta-tools, and every call it makes is executed by the gateway under the agent identity.
- The full operator command line: `sync`, `serve`, `ask`, `audit`, `verify`, `token report`, plus `measure` and `dashboard`.
- An operator dashboard on localhost: registry with enable and disable controls, grants with an add-grant control, approvals queue with approve and reject, audit trail with chain verification, discovery test, and token savings. Every control is tested. It binds to 127.0.0.1 by default and ships with no credentials.
- A measurement harness: prompt-token cost of the full catalog against the four meta-tools at 19, 100 and 1,000 synthetic tools, discovery accuracy on a labelled query set, and local latency per meta-tool.

### Customer deployment design

Not built here, needed before real customer use: real backend MCP servers
over the network instead of the in-process fictional ones, operator
authentication and CSRF protection on the dashboard, per-user identity
(OIDC or equivalent) instead of an agent id fixed at connection time, a
client-server database for concurrent audit writes, an externally anchored
audit head hash, and secrets management for the audit HMAC key.

### Roadmap

Embeddings alongside keyword discovery, approval notifications, per-tool
rate limits, and a hosted read-only demo with synthetic data.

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

## Measured results

Token counts are estimates from a deterministic estimator (words, numbers and punctuation), not a provider tokenizer. Synthetic catalogs copy the shape of the real tools, so cost per tool stays honest as the catalog grows. The agent loads the four meta-tools whatever the catalog size.

| Tools in catalog | Full catalog in prompt | Four meta-tools | Tokens saved | Saving |
| --- | ---: | ---: | ---: | ---: |
| 19 | 3,535 | 498 | 3,037 | 85.9% |
| 100 | 16,644 | 498 | 16,146 | 97.0% |
| 1,000 | 161,544 | 498 | 161,046 | 99.7% |

Discovery accuracy on a labelled set of 12 plain-language queries, FTS5 with porter stemming and BM25: top-1 8 of 12 (66.7%), top-3 12 of 12 (100%). The expected tool is always in the top three, but ranking is not perfect, which is why the agent sees a shortlist rather than one forced answer.

Local in-process latency per meta-tool, median of 50 calls on the build machine, labelled local and not a network figure: `discover_server` 0.335 ms, `discover_tools` 0.287 ms, `get_tool_schema` 0.219 ms, `invoke_tool` 0.417 ms. Reproduce with `python -m toolgate measure`.

## Command line and dashboard

```bash
PYTHONPATH=src python -m toolgate sync --enable-all --seed-agents
PYTHONPATH=src python -m toolgate ask "get customer CUS-1001"
PYTHONPATH=src python -m toolgate ask "list overdue invoices" --model
PYTHONPATH=src python -m toolgate audit --limit 20
PYTHONPATH=src python -m toolgate verify
PYTHONPATH=src python -m toolgate token report
PYTHONPATH=src python -m toolgate dashboard   # http://127.0.0.1:8765
PYTHONPATH=src python -m toolgate serve --agent support-agent
```

`ask` runs the deterministic offline agent by default. `--model` uses the free-tier tool-calling model and needs `GROQ_API_KEY` or `OPENROUTER_API_KEY` in `.env`; with no key it refuses cleanly. Demo commands bootstrap an empty registry so they run first time. `sync` on its own never auto-exposes a tool: enabling is the explicit `--enable-all` operator step, and the dashboard enables or disables one tool at a time.

Operator dashboard, desktop width, from the running product with seeded
fictional data:

![ToolGate operator dashboard, desktop](docs/dashboard.png)

The same dashboard at mobile width:

![ToolGate operator dashboard, mobile](docs/dashboard-mobile.png)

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

Plug in a model key, exact steps:

1. `cp .env.example .env`
2. Edit `.env` and set one of `GROQ_API_KEY=` or `OPENROUTER_API_KEY=` to
   your key. Leave the other empty.
3. Set `TOOLGATE_AUDIT_HMAC_KEY=` to a long random secret, for example the
   output of `python3 -c "import secrets; print(secrets.token_hex(32))"`.
4. Run `PYTHONPATH=src python -m toolgate ask "list overdue invoices" --model`.
   With no key set, `--model` refuses cleanly and the offline agent still
   works.

## System design

### High-Level Design

```mermaid
flowchart TB
    Agent["AI agent<br/>offline planner or model"] -->|"MCP, synchronous"| Gateway["ToolGate MCP server<br/>four meta-tools"]
    Dashboard["Operator dashboard<br/>localhost only"] --> Gateway
    Operator["Human approver"] -->|"approve or reject, synchronous"| Gateway
    Gateway --> Registry[("SQLite registry<br/>servers, tools, grants, approvals, audit")]
    Gateway --> CRM["CRM backend"]
    Gateway --> Billing["Billing backend"]
    Gateway --> Support["Support backend"]
    Gateway --> Documents["Documents backend"]
    Gateway --> Operations["Operations backend"]
```

Implemented today: the five backends, the registry with sync, the gateway layer with the four meta-tools, identity, grants, FTS5 discovery, the invoke path with approval, rate limits, the HMAC audit chain, projection and redaction, the offline and model agent demo, the operator command line and dashboard, and the measurement harness. SQLite is the right store at this scale: one writer, embedded, transactional. The first bottleneck at customer scale is concurrent audit writes, which is where a client-server database replaces SQLite while the schema stays the same.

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
    class OfflineAgent {
        +run(task)
    }
    class ModelAgent {
        +run(task)
    }
    class Dashboard {
        +handle(method, path, form)
        +page()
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
    OfflineAgent --> ToolGate : four meta-tools only
    ModelAgent --> ToolGate : four meta-tools only
    Dashboard --> ToolGate : approvals, audit, discovery
    Dashboard --> Registry : enable, disable, grants
```

### Data model

Generated from the real schema, see [docs/data-model.md](docs/data-model.md). For the interactive diagram, open [dbdiagram.io](https://dbdiagram.io/) and paste in the DBML source from [docs/schema.dbml](docs/schema.dbml). Regenerate both with `python scripts/gen_schema.py`; a CI test fails if they drift from the schema.

## Security posture

Deny by default at every layer: tools disabled until enabled, agents with no grants discover nothing, dangerous tools gated for human approval even under an allow grant, arguments validated at the gateway against the stored schema with unknown fields rejected, per-agent rate limits counted from the audit trail, results projected and redacted, and every request written to an HMAC-linked audit chain so edited history is detectable.

See Honest limitations below.

## Honest limitations

What is simulated and what is real: the gateway, registry, grants,
approvals, rate limits, audit chain, redaction and dashboard are real code
over a real SQLite database. The five backend servers run in-process with
fictional UK business data, they are not separate MCP servers over a
network, and sync crawls their in-process tool lists. Refunds move no
money, outbound messages sit in an outbox and are never sent, and deletes
remove fictional records only. The offline agent is a deterministic planner,
not a language model.

What has not been tested: no live model provider call has been made, the
Groq and OpenRouter path is tested only with a fake transport and empty
keys. The FastMCP transport is an optional dependency and its test is
skipped when fastmcp is not installed, so CI does not exercise a real MCP
client handshake. There is no load test, no concurrent-writer test, no
real customer data, and no penetration test.

Trust assumptions and where the boundary sits: agent identity is fixed at
connection time and trusted, there is no per-user authentication. The
dashboard has no login and no CSRF token, it is safe only bound to
127.0.0.1 as shipped. Anyone who can write the SQLite file can read stored
approval arguments and, if `TOOLGATE_AUDIT_HMAC_KEY` is left empty,
recompute the audit chain. Deleting the final audit entry is detectable
only against an externally anchored head hash, which this repo does not
provide. Redaction is pattern based, so personal data in an unrecognised
format can pass through.

Known failure modes, measured: discovery ranking is imperfect, top-1
8 of 12 labelled queries (66.7%), top-3 12 of 12, so an agent can pick the
wrong tool from the shortlist. Token savings use a deterministic estimator,
not a provider tokenizer, and the 100 and 1,000 tool catalogs are synthetic
copies of the real tool shapes, so the 97.0% and 99.7% figures are
estimates. A dangerous tool always needs approval even under an allow
grant, so fully autonomous dangerous actions are impossible by design.

Scale and performance limits, measured locally on the build machine:
median in-process latency 0.219 ms to 0.417 ms per meta-tool, not a network
figure. The dashboard server is single-threaded on purpose because the
SQLite connection is not thread-safe, and SQLite allows one writer, so
concurrent audit writes are the first bottleneck. Only 22 real tools are
registered; behaviour at 1,000 real tools is unmeasured.

What a customer deployment still needs, labelled Customer deployment design above: network backend MCP servers, operator authentication,
per-user identity, a client-server database, audit head anchoring and
secrets management. Roadmap items are listed under Status and are not
implemented.


## Licence

MIT. Author: Victor Ibhafidon.
