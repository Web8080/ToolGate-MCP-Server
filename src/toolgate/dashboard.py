# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Operator dashboard: registry, grants, approvals queue, audit
# trail, discovery test and token savings. Localhost only by default, this
# is a security-sensitive console and never ships with demo credentials.
# Connections: gateway and registry supply state, measure supplies numbers.

from __future__ import annotations

import html
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from toolgate.gateway import ToolGate
from toolgate.measure import discovery_accuracy, token_report
from toolgate.toolspec import ToolError

CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#0f1420;color:#e8ecf4}
header{padding:20px 28px;border-bottom:1px solid #26304a}
h1{margin:0;font-size:22px} nav a{color:#8ab4ff;margin-right:16px}
main{padding:20px 28px;max-width:1100px;margin:auto}
section{background:#161e30;border:1px solid #26304a;border-radius:10px;
padding:16px 20px;margin-bottom:18px;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #26304a}
.badge{border:1px solid #3a4a73;border-radius:20px;padding:1px 9px;font-size:12px}
button{background:#2456c8;color:#fff;border:0;border-radius:6px;
padding:6px 14px;cursor:pointer}
button.danger{background:#8c2b2b} input,select{background:#0f1420;color:#e8ecf4;
border:1px solid #3a4a73;border-radius:6px;padding:6px 9px}
.notice{background:#17351f;border:1px solid #2c6b3c;border-radius:8px;padding:10px 14px}
.error{background:#3d1a1a;border:1px solid #8c2b2b;border-radius:8px;padding:10px 14px}
code{color:#a8c7ff} .muted{color:#93a1bd}
@media (max-width:640px){header,main{padding:14px}h1{font-size:19px}
nav a{display:inline-block;margin:8px 12px 0 0}section{padding:12px}
input,select,button{margin:4px 4px 4px 0;max-width:100%}
table{font-size:12px}th,td{padding:6px 4px}code{word-break:break-all}}
"""


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th>{_esc(header)}</th>" for header in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


class Dashboard:
    """Request handling kept separate from the HTTP server so every control
    is testable without sockets."""

    def __init__(self, gate: ToolGate):
        self.gate = gate
        self.registry = gate.registry

    # -- sections -------------------------------------------------------------
    def _registry_section(self) -> str:
        rows = []
        for tool in self.registry.list_tools():
            action = "disable" if tool["enabled"] else "enable"
            rows.append([
                f"<code>{_esc(tool['tool_id'])}</code>",
                f"<span class='badge'>{_esc(tool['risk_tier'])}</span>",
                "enabled" if tool["enabled"] else "disabled",
                f"<form method='post' action='/tools/{action}'>"
                f"<input type='hidden' name='tool_id' value='{_esc(tool['tool_id'])}'>"
                f"<button type='submit'>{action}</button></form>",
            ])
        counts = self.registry.counts()
        summary = ", ".join(f"{name} {count}" for name, count in counts.items())
        return ("<section id='registry'><h2>Registry</h2>"
                f"<p class='muted'>{_esc(summary)}</p>"
                + _table(["Tool", "Risk", "State", "Control"], rows) + "</section>")

    def _grants_section(self) -> str:
        rows = []
        for agent in self.registry.list_agents():
            for grant in self.registry.grants_for(agent["agent_id"]):
                rows.append([_esc(agent["agent_id"]), _esc(grant["server_id"]),
                             _esc(grant["tool_id"] or "all tools"),
                             f"<span class='badge'>{_esc(grant['effect'])}</span>"])
        agents = "".join(f"<option>{_esc(a['agent_id'])}</option>"
                         for a in self.registry.list_agents())
        servers = "".join(f"<option>{_esc(s['server_id'])}</option>"
                          for s in self.registry.list_servers())
        form = ("<form method='post' action='/grants'>"
                f"<select name='agent_id'>{agents}</select> "
                f"<select name='server_id'>{servers}</select> "
                "<input name='tool_id' placeholder='tool id, blank for server'> "
                "<select name='effect'><option>allow</option>"
                "<option>approval</option><option>deny</option></select> "
                "<button type='submit'>add grant</button></form>")
        return ("<section id='grants'><h2>Grants</h2>"
                + _table(["Agent", "Server", "Tool", "Effect"], rows)
                + form + "</section>")

    def _approvals_section(self) -> str:
        rows = []
        for approval in self.gate.list_approvals("pending"):
            rows.append([
                str(approval["approval_id"]), _esc(approval["agent_id"]),
                f"<code>{_esc(approval['tool_id'])}</code>",
                f"<code>{_esc(json.dumps(approval['arguments']))}</code>",
                f"<form method='post' action='/approvals/decide'>"
                f"<input type='hidden' name='approval_id' "
                f"value='{approval['approval_id']}'>"
                "<input name='approver' placeholder='your name' required> "
                "<input name='note' placeholder='note'> "
                "<button type='submit' name='decision' value='approve'>approve</button> "
                "<button type='submit' name='decision' value='reject' "
                "class='danger'>reject</button></form>",
            ])
        if not rows:
            rows = [["", "No pending approvals", "", "", ""]]
        return ("<section id='approvals'><h2>Approvals queue</h2>"
                "<p class='muted'>Nothing executes until a person other than "
                "the requesting agent decides. The decision is audited before "
                "execution.</p>"
                + _table(["Id", "Agent", "Tool", "Exact arguments", "Decide"], rows)
                + "</section>")

    def _audit_section(self) -> str:
        verify = self.gate.verify_audit()
        rows = [[str(entry["audit_id"]), _esc(entry["created_at"]),
                 _esc(entry["agent_id"] or "-"), _esc(entry["action"]),
                 f"<span class='badge'>{_esc(entry['outcome'])}</span>",
                 _esc(entry["tool_name"] or "-")]
                for entry in self.gate.audit_trail(limit=30)]
        return ("<section id='audit'><h2>Audit trail</h2>"
                f"<p>Chain: <code>{_esc(verify.summary())}</code></p>"
                + _table(["Id", "Time", "Agent", "Action", "Outcome", "Tool"], rows)
                + "</section>")

    def _discovery_section(self, agent_id: str = "support-agent",
                           query: str = "", results: list[dict[str, Any]] | None = None) -> str:
        agents = "".join(
            f"<option{' selected' if a['agent_id'] == agent_id else ''}>"
            f"{_esc(a['agent_id'])}</option>"
            for a in self.registry.list_agents())
        form = ("<form method='get' action='/discovery'>"
                f"<select name='agent_id'>{agents}</select> "
                f"<input name='query' value='{_esc(query)}' "
                "placeholder='plain-language need'> "
                "<button type='submit'>test discovery</button></form>")
        accuracy = discovery_accuracy(self.gate)
        body = (f"<p class='muted'>Labelled set: top-1 {accuracy['top1']}/"
                f"{accuracy['queries']} ({accuracy['top1_percent']}%), top-3 "
                f"{accuracy['top3']}/{accuracy['queries']} "
                f"({accuracy['top3_percent']}%).</p>")
        if results is not None:
            rows = [[f"<code>{_esc(hit['tool_id'])}</code>",
                     _esc(hit["description"])] for hit in results]
            body += _table(["Tool", "Description"], rows) if rows else \
                "<p>No granted tool matches. Ungranted tools stay hidden.</p>"
        return ("<section id='discovery'><h2>Discovery test</h2>" + form + body
                + "</section>")

    def _tokens_section(self) -> str:
        real = [tool for tool in self.registry.list_tools()]
        rows = [[str(row["tools"]), f"{row['full_catalog_tokens']:,}",
                 f"{row['meta_tools_tokens']:,}", f"{row['tokens_saved']:,}",
                 f"{row['saving_percent']}%"]
                for row in token_report(real)]
        return ("<section id='tokens'><h2>Token savings</h2>"
                "<p class='muted'>Estimated prompt tokens, deterministic "
                "estimator, synthetic catalogs modelled on the real tools. "
                "The agent loads four meta-tools whatever the catalog size.</p>"
                + _table(["Tools", "Full catalog", "Four meta-tools",
                          "Saved", "Saving"], rows) + "</section>")

    def page(self, notice: str = "", error: str = "",
             discovery: tuple[str, str, list[dict[str, Any]] | None] | None = None) -> str:
        agent_id, query, results = discovery or ("support-agent", "", None)
        banner = ""
        if notice:
            banner += f"<p class='notice'>{_esc(notice)}</p>"
        if error:
            banner += f"<p class='error'>{_esc(error)}</p>"
        nav = "".join(f"<a href='#{name}'>{name}</a>" for name in
                      ("registry", "grants", "approvals", "audit",
                       "discovery", "tokens"))
        return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                f"<title>ToolGate operator dashboard</title><style>{CSS}</style>"
                "</head><body><header><h1>ToolGate operator dashboard</h1>"
                f"<nav>{nav}</nav></header><main>{banner}"
                + self._registry_section() + self._grants_section()
                + self._approvals_section() + self._audit_section()
                + self._discovery_section(agent_id, query, results)
                + self._tokens_section()
                + "</main></body></html>")

    # -- routing ----------------------------------------------------------------
    def handle(self, method: str, path: str,
               form: dict[str, str] | None = None) -> tuple[int, str]:
        form = form or {}
        parsed = urlparse(path)
        route, query = parsed.path, parse_qs(parsed.query)
        try:
            if method == "GET" and route in ("/", "/index.html"):
                return 200, self.page()
            if method == "GET" and route == "/discovery":
                agent_id = query.get("agent_id", ["support-agent"])[0]
                text = query.get("query", [""])[0]
                results = self.gate.search_tools(agent_id, text, limit=10)
                return 200, self.page(discovery=(agent_id, text, results))
            if method == "POST" and route in ("/tools/enable", "/tools/disable"):
                tool_id = form.get("tool_id", "")
                if self.registry.get_tool(tool_id) is None:
                    raise ToolError(f"unknown tool: {tool_id}")
                if route.endswith("enable"):
                    self.registry.enable_tool(tool_id)
                else:
                    self.registry.disable_tool(tool_id)
                return 200, self.page(notice=f"{tool_id} {route.rsplit('/', 1)[1]}d")
            if method == "POST" and route == "/grants":
                agent_id = form.get("agent_id", "")
                server_id = form.get("server_id", "")
                tool_id = form.get("tool_id", "").strip() or None
                effect = form.get("effect", "allow")
                if self.registry.get_agent(agent_id) is None:
                    raise ToolError(f"unknown agent: {agent_id}")
                if effect not in ("allow", "approval", "deny"):
                    raise ToolError(f"unknown effect: {effect}")
                self.registry.grant(agent_id, server_id, tool_id, effect=effect)
                return 200, self.page(
                    notice=f"grant added: {agent_id} {effect} {tool_id or server_id}")
            if method == "POST" and route == "/approvals/decide":
                approval_id = int(form.get("approval_id", "0"))
                approver = form.get("approver", "").strip()
                note = form.get("note", "")
                if form.get("decision") == "approve":
                    result = self.gate.approve(approval_id, approver, note)
                    return 200, self.page(
                        notice=f"approval {approval_id} approved and executed: "
                               f"{json.dumps(result, default=str)[:200]}")
                self.gate.reject(approval_id, approver, note)
                return 200, self.page(notice=f"approval {approval_id} rejected")
            return 404, self.page(error=f"not found: {method} {route}")
        except (ToolError, ValueError) as exc:
            return 400, self.page(error=str(exc))


def serve_dashboard(gate: ToolGate, host: str = "127.0.0.1",
                    port: int = 8765) -> None:
    """Serve on localhost. Binding elsewhere is an explicit operator choice."""
    dashboard = Dashboard(gate)

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, method: str, form: dict[str, str] | None = None) -> None:
            status, body = dashboard.handle(method, self.path, form)
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; "
                             "form-action 'self'; base-uri 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self._reply("GET")

        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > 65536:
                self.send_response(413)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
            form = {key: values[0] for key, values in parse_qs(raw).items()}
            self._reply("POST", form)

        def log_message(self, *args: Any) -> None:
            pass

    # Single-threaded on purpose: the SQLite registry connection is
    # not thread-safe, and this is a localhost operator console.
    server = HTTPServer((host, port), Handler)
    print(f"ToolGate dashboard on http://{host}:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
