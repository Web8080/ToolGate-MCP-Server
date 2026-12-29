# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Operator command line: sync, serve, ask, audit, verify,
# token report, dashboard and measure.
# Connections: config supplies paths and keys, gateway does the work.

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from toolgate.agent import ModelAgent, OfflineAgent
from toolgate.audit import AuditLog
from toolgate.backends import all_backends
from toolgate.config import Config, load_config
from toolgate.gateway import ToolGate
from toolgate.measure import discovery_accuracy, meta_tool_latency, token_report
from toolgate.registry import Registry
from toolgate.sync import bootstrap, seed_agents, sync_registry
from toolgate.toolspec import ToolError


def open_gate(config: Config, db_path: str = "",
              bootstrap_if_empty: bool = False) -> tuple[Registry, ToolGate]:
    """Open the registry and gateway. Demo commands bootstrap an empty
    registry (sync, operator-enable, seed agents) so they run first time;
    sync itself never auto-exposes a tool."""
    registry = Registry(db_path or config.db_path)
    backends = all_backends()
    if bootstrap_if_empty and registry.counts()["tools"] == 0:
        bootstrap(registry, backends)
    gate = ToolGate(registry, backends, audit_hmac_key=config.audit_hmac_key)
    return registry, gate


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toolgate",
        description="ToolGate MCP Server operator commands.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default="",
                        help="SQLite registry path. Default from TOOLGATE_DB_PATH.")
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", parents=[common],
                          help="Crawl backend tool lists into the registry. "
                               "New tools start disabled.")
    sync.add_argument("--enable-all", action="store_true",
                      help="Operator step: enable every synced tool one by one.")
    sync.add_argument("--seed-agents", action="store_true",
                      help="Create the three demo agents and their grants.")

    serve = sub.add_parser("serve", parents=[common],
                           help="Serve the four meta-tools over MCP (stdio).")
    serve.add_argument("--agent", default="support-agent",
                       help="Agent identity fixed for this connection.")

    ask = sub.add_parser("ask", parents=[common],
                         help="Run the agent demo on one task.")
    ask.add_argument("task", help="Plain-language task.")
    ask.add_argument("--agent", default="support-agent")
    ask.add_argument("--model", action="store_true",
                     help="Use the free-tier tool-calling model from .env keys. "
                          "Default is the deterministic offline agent.")

    audit = sub.add_parser("audit", parents=[common],
                           help="Show the audit trail, newest first.")
    audit.add_argument("--limit", type=int, default=20)
    audit.add_argument("--agent", default="")

    sub.add_parser("verify", parents=[common],
                   help="Verify the HMAC-linked audit chain.")

    token = sub.add_parser("token", parents=[common], help="Token measurements.")
    token_sub = token.add_subparsers(dest="token_command", required=True)
    token_sub.add_parser("report", parents=[common],
                         help="Full catalog against four meta-tools at 19, 100 "
                              "and 1,000 synthetic tools.")

    sub.add_parser("measure", parents=[common],
                   help="Discovery accuracy and local meta-tool latency.")

    dashboard = sub.add_parser("dashboard", parents=[common],
                               help="Operator dashboard, localhost.")
    dashboard.add_argument("--host", default="127.0.0.1")
    dashboard.add_argument("--port", type=int, default=8765)
    return parser


def _print_token_report(registry: Registry) -> None:
    print("Estimated prompt tokens (deterministic estimator, synthetic "
          "catalogs modelled on the real tools)")
    print(f"{'tools':>6} {'full catalog':>13} {'four meta-tools':>16} "
          f"{'saved':>10} {'saving':>8}")
    for row in token_report(registry.list_tools()):
        print(f"{row['tools']:>6} {row['full_catalog_tokens']:>13,} "
              f"{row['meta_tools_tokens']:>16,} {row['tokens_saved']:>10,} "
              f"{row['saving_percent']:>7}%")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    db_path = getattr(args, "db", "") or config.db_path
    try:
        if args.command == "verify":
            if db_path != ":memory:" and not Path(db_path).is_file():
                print(f"registry not found: {db_path}", file=sys.stderr)
                return 2
            registry = Registry(db_path)
            try:
                result = AuditLog(registry.conn, config.audit_hmac_key).verify()
            finally:
                registry.close()
            print(result.summary(), file=sys.stdout if result.ok else sys.stderr)
            return 0 if result.ok else 1

        if args.command == "sync":
            registry = Registry(db_path)
            try:
                report = sync_registry(registry, all_backends())
                print(report.summary())
                if args.enable_all:
                    tools = registry.list_tools()
                    for tool in tools:
                        registry.enable_tool(tool["tool_id"])
                    print(f"enabled {len(tools)} tools (explicit operator step)")
                if args.seed_agents:
                    seed_agents(registry)
                    print("seeded support-agent, intern-agent, guest-agent")
            finally:
                registry.close()
            return 0

        registry, gate = open_gate(config, db_path, bootstrap_if_empty=True)
        try:
            if args.command == "serve":
                from toolgate.server import build_mcp_server
                build_mcp_server(gate, args.agent).run()
                return 0
            if args.command == "ask":
                agent = (ModelAgent(gate, config, args.agent) if args.model
                         else OfflineAgent(gate, args.agent))
                run = agent.run(args.task)
                print(run.summary())
                return 1 if run.error else 0
            if args.command == "audit":
                for entry in gate.audit_trail(limit=args.limit,
                                              agent_id=args.agent or None):
                    print(f"{entry['audit_id']:>5} {entry['created_at']} "
                          f"{entry['agent_id'] or '-':<14} {entry['action']:<18} "
                          f"{entry['outcome']:<18} {entry['tool_name'] or '-'}")
                return 0
            if args.command == "token":
                _print_token_report(registry)
                return 0
            if args.command == "measure":
                accuracy = discovery_accuracy(gate)
                print(f"discovery accuracy, labelled set of "
                      f"{accuracy['queries']} queries: top-1 "
                      f"{accuracy['top1']}/{accuracy['queries']} "
                      f"({accuracy['top1_percent']}%), top-3 "
                      f"{accuracy['top3']}/{accuracy['queries']} "
                      f"({accuracy['top3_percent']}%)")
                print("local in-process latency per meta-tool, median and p95:")
                for name, latency in meta_tool_latency(gate).items():
                    print(f"  {name:<16} median {latency['median_ms']} ms, "
                          f"p95 {latency['p95_ms']} ms")
                _print_token_report(registry)
                return 0
            if args.command == "dashboard":
                from toolgate.dashboard import serve_dashboard
                serve_dashboard(gate, args.host, args.port)
                return 0
        finally:
            registry.close()
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
