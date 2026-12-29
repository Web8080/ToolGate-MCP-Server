# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Registry sync across every backend, plus the three seeded agents.
# Connections: backends supply tool lists, registry stores them disabled by default.

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from toolgate.backends.base import BackendServer
from toolgate.registry import Registry


@dataclass
class SyncReport:
    """What one sync changed, per server. Added tools are disabled, always."""

    servers: list[dict[str, Any]] = field(default_factory=list)

    @property
    def added(self) -> list[str]:
        return [tool for server in self.servers for tool in server["added"]]

    @property
    def updated(self) -> list[str]:
        return [tool for server in self.servers for tool in server["updated"]]

    @property
    def removed_disabled(self) -> list[str]:
        return [tool for server in self.servers for tool in server["removed_disabled"]]

    def summary(self) -> str:
        return (
            f"synced {len(self.servers)} servers: {len(self.added)} added disabled, "
            f"{len(self.updated)} updated, {len(self.removed_disabled)} removed and disabled"
        )


def sync_registry(registry: Registry, backends: list[BackendServer]) -> SyncReport:
    """Crawl each backend tool list into the registry. Never auto-exposes a tool."""
    return SyncReport(servers=[registry.sync_backend(backend) for backend in backends])


def seed_agents(registry: Registry) -> None:
    """Create the three agents the brief requires. Idempotent.

    support-agent: broad read access, one allow grant per read tool.
    intern-agent: one server (support), tight rate limit.
    guest-agent: no grants at all, proves empty discovery.
    """
    registry.add_agent("support-agent", "Support agent",
                       "Broad read access across every server.", rate_limit_per_minute=60)
    registry.add_agent("intern-agent", "Intern agent",
                       "Support server only, tight rate limit.", rate_limit_per_minute=5)
    registry.add_agent("guest-agent", "Guest agent",
                       "No grants. Discovery must return nothing.", rate_limit_per_minute=10)
    for tool in registry.list_tools():
        if tool["risk_tier"] == "read":
            registry.grant("support-agent", tool["server_id"], tool["tool_id"], effect="allow")
    registry.grant("intern-agent", "support", effect="allow")


def bootstrap(registry: Registry, backends: list[BackendServer]) -> SyncReport:
    """Sync, then operator-enable every synced tool one by one, then seed agents.

    Enabling is an explicit operator step here, not a sync side effect: a
    tool added by a later sync stays disabled until someone enables it.
    Grants still decide which agent can see or call each enabled tool.
    """
    report = sync_registry(registry, backends)
    for tool in registry.list_tools():
        registry.enable_tool(tool["tool_id"])
    seed_agents(registry)
    return report
