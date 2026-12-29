# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Tests for registry sync: disabled by default, never auto-exposed.
# Connections: sync, registry and a fake backend that changes its tool list.

from __future__ import annotations

import pytest

from toolgate.backends import all_backends
from toolgate.backends.base import BackendServer
from toolgate.registry import Registry
from toolgate.sync import bootstrap, seed_agents, sync_registry
from toolgate.toolspec import RiskTier, ToolSpec, schema, string


class FakeServer(BackendServer):
    server_id = "fake"
    name = "Fake"
    description = "Fake server for sync tests."

    def __init__(self, tool_names=("alpha",)):
        self.tool_names = tool_names
        super().__init__({})

    def register_tools(self):
        for name in self.tool_names:
            self.add(ToolSpec(
                server_id="fake", name=name, description=f"{name} tool.",
                input_schema=schema({"value": string("A value.")}),
                risk_tier=RiskTier.READ,
                handler=lambda store, value="": {"value": value},
            ))


@pytest.fixture()
def registry():
    reg = Registry(":memory:")
    yield reg
    reg.close()


def enabled_ids(registry):
    return {t["tool_id"] for t in registry.list_tools() if t["enabled"]}


def test_sync_adds_every_tool_disabled(registry):
    report = sync_registry(registry, all_backends())
    assert len(report.added) == len(registry.list_tools()) >= 19
    assert enabled_ids(registry) == set()
    assert "added disabled" in report.summary()


def test_resync_is_a_no_op_and_keeps_operator_state(registry):
    backends = all_backends()
    sync_registry(registry, backends)
    registry.enable_tool("crm:get_customer")
    report = sync_registry(registry, backends)
    assert report.added == []
    assert report.updated == []
    assert report.removed_disabled == []
    assert enabled_ids(registry) == {"crm:get_customer"}


def test_new_tool_on_resync_starts_disabled(registry):
    sync_registry(registry, [FakeServer(("alpha",))])
    registry.enable_tool("fake:alpha")
    report = sync_registry(registry, [FakeServer(("alpha", "beta"))])
    assert report.added == ["fake:beta"]
    assert enabled_ids(registry) == {"fake:alpha"}


def test_removed_tool_is_disabled_not_deleted(registry):
    sync_registry(registry, [FakeServer(("alpha", "beta"))])
    registry.enable_tool("fake:beta")
    report = sync_registry(registry, [FakeServer(("alpha",))])
    assert report.removed_disabled == ["fake:beta"]
    assert registry.get_tool("fake:beta")["enabled"] == 0
    # A tool that comes back is still disabled: sync never auto-exposes.
    sync_registry(registry, [FakeServer(("alpha", "beta"))])
    assert registry.get_tool("fake:beta")["enabled"] == 0


def test_changed_tool_updates_but_keeps_enabled_state(registry):
    sync_registry(registry, [FakeServer(("alpha",))])
    registry.enable_tool("fake:alpha")

    class Changed(FakeServer):
        def register_tools(self):
            self.add(ToolSpec(
                server_id="fake", name="alpha", description="Alpha, revised.",
                input_schema=schema({"value": string("A value.")}),
                handler=lambda store, value="": {},
            ))

    report = sync_registry(registry, [Changed()])
    assert report.updated == ["fake:alpha"]
    tool = registry.get_tool("fake:alpha")
    assert tool["description"] == "Alpha, revised."
    assert tool["enabled"] == 1


def test_seed_agents_shapes(registry):
    bootstrap(registry, all_backends())
    agents = {a["agent_id"]: a for a in registry.list_agents()}
    assert set(agents) == {"support-agent", "intern-agent", "guest-agent"}
    assert agents["intern-agent"]["rate_limit_per_minute"] == 5
    assert registry.grants_for("guest-agent") == []
    intern = registry.grants_for("intern-agent")
    assert [(g["server_id"], g["tool_id"]) for g in intern] == [("support", None)]
    support = registry.grants_for("support-agent")
    read_tools = [t for t in registry.list_tools() if t["risk_tier"] == "read"]
    assert len(support) == len(read_tools)
    assert all(g["effect"] == "allow" for g in support)


def test_seed_agents_is_idempotent(registry):
    bootstrap(registry, all_backends())
    seed_agents(registry)
    seed_agents(registry)
    assert len(registry.grants_for("intern-agent")) == 1
    read_tools = [t for t in registry.list_tools() if t["risk_tier"] == "read"]
    assert len(registry.grants_for("support-agent")) == len(read_tools)
