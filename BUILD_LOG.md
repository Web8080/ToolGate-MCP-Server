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
