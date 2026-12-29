# Build log

Author: Victor Ibhafidon. One-day build, Tuesday 29 December 2026, five stages.

## Stage 1, 07:17

Scaffold, config, five backend MCP servers with fictional UK business data,
22 tools, registry schema. 21 tests passing. Commit `d525009`, pushed 07:22.

## Stage 2, 11:17

Registry sync crawling each backend tool list, new tools disabled by
default, sync never auto-exposes a new tool, removed tools disabled not
deleted. ToolGate MCP server with the four meta-tools `discover_server`,
`discover_tools`, `get_tool_schema`, `invoke_tool` over FastMCP, agent
identity fixed at connection time. Grants enforced on discovery, ungranted
servers and tools hidden. Three seeded agents: support-agent broad read,
intern-agent one server with a tight rate limit, guest-agent no grants
proving empty discovery. FTS5 discovery search with porter stemming and
BM25 ranking. 43 tests passing before the push.

## Stage 3, 15:17

Invoke path with gateway-side argument validation against the stored tool
schema, unknown fields rejected. Permission outcomes allow, deny and
require human approval: an approval grant and every dangerous tool create
a pending approval, nothing executes until a person approves, and the
decision is recorded before execution. Per-agent rate limits over a
sliding minute counted from the audit trail. HMAC-linked audit chain
covering every request, with `python -m toolgate verify` failing at the
first edited or deleted entry. Response projection and personal data
redaction before results return to the agent. 71 tests passing before the
push. Stage 2 commit `2826ba63899bee13df3ac86a0c043a0f6cf9fb6e`, pushed
11:22.

## Stage 4, 19:17 (recovery run from 20:12, Victor approved running code,
tests and git in the repo at 20:09)

Agent demo with a deterministic offline planner and a free-tier
tool-calling model path that stays inert until a key is plugged into
`.env`. Full command line: `sync`, `serve`, `ask`, `audit`, `verify`,
`token report`, `measure`, `dashboard`. Operator dashboard on localhost
with registry, grants, approvals queue, audit trail, discovery test and
token savings, every control tested. Measurement harness: estimated
prompt tokens for the full catalog against the four meta-tools at 19,
100 and 1,000 synthetic tools (85.9%, 97.0% and 99.7% saved), discovery
accuracy on 12 labelled queries (top-1 8 of 12, top-3 12 of 12), local
latency per meta-tool. 91 tests passing before the push.

## Stage 5, 22:00

Hardening: dashboard security headers, POST body cap, mobile layout fix
verified at 390px width, desktop and mobile screenshots from the running
dashboard in the README, distinct logo, System design HLD and LLD diagrams,
data model generated from the real schema with dbdiagram link, exact key
plug-in steps, Honest limitations section, Implemented, Customer
deployment design and Roadmap labels. Release tests fail CI if the diagrams,
Honest limitations section, logo, screenshots or schema diagrams go missing
or drift. Measured again: token saving 85.9% at 19 tools, 97.0% at 100,
99.7% at 1,000 synthetic tools, discovery top-1 8 of 12, top-3 12 of 12.
