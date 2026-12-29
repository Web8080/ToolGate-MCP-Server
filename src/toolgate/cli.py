# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Command line entry point. Stage 3 ships the audit verify command.
# Connections: config supplies the database path and audit key, audit verifies.

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from toolgate.audit import AuditLog
from toolgate.config import load_config
from toolgate.registry import Registry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toolgate",
        description="ToolGate MCP Server operator commands.")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser(
        "verify", help="Verify the HMAC-linked audit chain in the registry.")
    verify.add_argument("--db", default="",
                        help="SQLite registry path. Default from TOOLGATE_DB_PATH.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    if args.command == "verify":
        db_path = args.db or config.db_path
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
    return 2
