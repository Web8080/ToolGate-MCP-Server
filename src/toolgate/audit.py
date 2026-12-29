# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: HMAC-linked audit chain over the registry audit table, plus verification.
# Connections: gateway appends one entry per request, the verify command checks the chain.

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from toolgate.redaction import redact_value

GENESIS_HASH = "0" * 64
_MAX_FIELD = 128


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    entries: int
    first_bad_id: int | None = None
    reason: str = ""

    def summary(self) -> str:
        if self.ok:
            return f"audit chain OK: {self.entries} entries verified"
        return (f"audit chain FAILED at entry {self.first_bad_id}: {self.reason} "
                f"({self.entries} entries checked)")


class AuditLog:
    """Append-only audit trail where each entry HMACs the previous entry hash.

    Editing, reordering or deleting a middle entry breaks every later link,
    so verification fails at the first tampered entry. Detail payloads are
    redacted before storage and never carry raw argument or result values,
    only keys, counts and a hash of the arguments. Set
    TOOLGATE_AUDIT_HMAC_KEY to a real secret in deployment: with an empty
    key the chain still detects accidental edits, but anyone who can write
    the database could recompute it. Deleting the final entry is only
    detectable against an externally anchored head hash.
    """

    def __init__(self, conn: sqlite3.Connection, hmac_key: str = "",
                 clock: Callable[[], datetime] | None = None):
        self.conn = conn
        self._key = hmac_key.encode("utf-8")
        self.clock = clock or utc_now

    def _entry_hash(self, prev_hash: str, created_at: str, agent_id: str,
                    server_id: str, tool_name: str, action: str,
                    outcome: str, detail_json: str) -> str:
        payload = "\n".join([prev_hash, created_at, agent_id, server_id,
                             tool_name, action, outcome, detail_json])
        return hmac.new(self._key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def append(self, *, agent_id: str = "", server_id: str = "",
               tool_name: str = "", action: str, outcome: str,
               detail: dict[str, Any] | None = None) -> dict[str, Any]:
        """Append one entry and commit it before returning."""
        created_at = iso_utc(self.clock())
        agent_id = str(agent_id)[:_MAX_FIELD]
        server_id = str(server_id)[:_MAX_FIELD]
        tool_name = str(tool_name)[:_MAX_FIELD]
        detail_json = json.dumps(redact_value(detail or {}), sort_keys=True,
                                 separators=(",", ":"), default=str)
        # BEGIN IMMEDIATE takes the write lock before reading the head hash,
        # so two writers cannot fork the chain from the same previous entry.
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute(
                "SELECT entry_hash FROM audit ORDER BY audit_id DESC LIMIT 1").fetchone()
            prev_hash = row[0] if row else GENESIS_HASH
            entry_hash = self._entry_hash(prev_hash, created_at, agent_id, server_id,
                                          tool_name, action, outcome, detail_json)
            cursor = self.conn.execute(
                "INSERT INTO audit (created_at, agent_id, server_id, tool_name, "
                "action, outcome, detail_json, prev_hash, entry_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (created_at, agent_id, server_id, tool_name, action, outcome,
                 detail_json, prev_hash, entry_hash),
            )
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        return {
            "audit_id": cursor.lastrowid, "created_at": created_at,
            "agent_id": agent_id, "server_id": server_id, "tool_name": tool_name,
            "action": action, "outcome": outcome, "detail": json.loads(detail_json),
            "prev_hash": prev_hash, "entry_hash": entry_hash,
        }

    def trail(self, limit: int = 50, agent_id: str | None = None) -> list[dict[str, Any]]:
        """Most recent entries first, for operators and the dashboard."""
        if agent_id:
            rows = self.conn.execute(
                "SELECT * FROM audit WHERE agent_id=? ORDER BY audit_id DESC LIMIT ?",
                (agent_id, limit)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM audit ORDER BY audit_id DESC LIMIT ?",
                (limit,)).fetchall()
        entries = []
        for row in rows:
            entry = dict(row)
            entry["detail"] = json.loads(entry.pop("detail_json"))
            entries.append(entry)
        return entries

    def verify(self) -> VerifyResult:
        """Recompute the whole chain. Fails at the first edited or missing link."""
        rows = self.conn.execute(
            "SELECT * FROM audit ORDER BY audit_id ASC").fetchall()
        prev_hash = GENESIS_HASH
        for row in rows:
            entry = dict(row)
            if entry["prev_hash"] != prev_hash:
                return VerifyResult(False, len(rows), entry["audit_id"],
                                    "prev_hash does not match the previous entry, "
                                    "an entry was deleted or reordered")
            expected = self._entry_hash(
                entry["prev_hash"], entry["created_at"], entry["agent_id"],
                entry["server_id"], entry["tool_name"], entry["action"],
                entry["outcome"], entry["detail_json"])
            if not hmac.compare_digest(expected, entry["entry_hash"]):
                return VerifyResult(False, len(rows), entry["audit_id"],
                                    "entry_hash mismatch, the entry was edited "
                                    "or the HMAC key is wrong")
            prev_hash = entry["entry_hash"]
        return VerifyResult(True, len(rows))
