# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Agent demo. A deterministic offline agent that plans with keyword
# rules and drives the four meta-tools, plus a free-tier tool-calling model
# path that activates only when Victor plugs a key into .env.
# Connections: gateway executes every meta-tool call, config supplies keys.

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from toolgate.config import Config
from toolgate.gateway import META_TOOLS, ToolGate
from toolgate.toolspec import ToolError

_ID = re.compile(r"\b(CUS|INV|TKT|DOC|JOB)-\d+\b", re.IGNORECASE)
_ID_FIELD = {"CUS": "customer_id", "INV": "invoice_id", "TKT": "ticket_id",
             "DOC": "document_id", "JOB": "job_id"}


@dataclass
class AgentRun:
    """One agent task: every meta-tool call made, in order, and the answer."""

    task: str
    mode: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    answer: Any = None
    error: str = ""

    def summary(self) -> str:
        lines = [f"agent ({self.mode}): {self.task}"]
        for step in self.steps:
            lines.append(f"  {step['tool']}({json.dumps(step['arguments'])})")
        if self.error:
            lines.append(f"  error: {self.error}")
        else:
            lines.append(f"  answer: {json.dumps(self.answer, default=str)}")
        return "\n".join(lines)


class OfflineAgent:
    """Deterministic planner: discover, load one schema, invoke, report.

    No model, no network, same task always makes the same calls, so tests
    and demos never depend on a provider. It is a planner over the real
    gateway, not a mock: grants, validation, approval and audit all apply.
    """

    def __init__(self, gate: ToolGate, agent_id: str = "support-agent"):
        self.gate = gate
        self.agent_id = agent_id

    def _call(self, run: AgentRun, tool: str, arguments: dict[str, Any]) -> Any:
        run.steps.append({"tool": tool, "arguments": arguments})
        try:
            result = self._dispatch(tool, arguments)
        except ToolError as exc:
            run.steps[-1]["error"] = str(exc)
            raise
        run.steps[-1]["result"] = result
        return result

    def _dispatch(self, tool: str, arguments: dict[str, Any]) -> Any:
        method = getattr(self.gate, tool)
        if tool == "invoke_tool":
            result = method(self.agent_id, arguments["tool_id"],
                            arguments.get("arguments") or {})
        elif tool == "discover_tools":
            result = method(self.agent_id, arguments["server_id"],
                            arguments.get("query", ""))
        elif tool == "discover_server":
            result = method(self.agent_id, arguments.get("query", ""))
        else:
            result = method(self.agent_id, arguments["tool_id"])
        return result

    def run(self, task: str) -> AgentRun:
        run = AgentRun(task=task, mode="offline")
        try:
            servers = self._call(run, "discover_server", {"query": task})
            if not servers:
                run.error = "no granted server matches this task"
                return run
            tools: list[dict[str, Any]] = []
            for server in servers:
                found = self._call(run, "discover_tools",
                                   {"server_id": server["server_id"],
                                    "query": task})
                tools.extend(found)
                if found:
                    break
            if not tools:
                run.error = "no granted tool matches this task"
                return run
            tool_id = tools[0]["tool_id"]
            schema = self._call(run, "get_tool_schema", {"tool_id": tool_id})
            arguments = self._arguments(task, schema)
            run.answer = self._call(run, "invoke_tool",
                                    {"tool_id": tool_id, "arguments": arguments})
        except ToolError as exc:
            run.error = str(exc)
        return run

    @staticmethod
    def _arguments(task: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Fill required fields from the task text where a value is visible."""
        properties = schema["input_schema"].get("properties", {})
        arguments: dict[str, Any] = {}
        match = _ID.search(task)
        for name in schema["input_schema"].get("required", []):
            if match and _ID_FIELD.get(match.group(1).upper()) == name:
                arguments[name] = match.group(0).upper()
            elif properties.get(name, {}).get("type") == "string":
                arguments[name] = task
            elif properties.get(name, {}).get("type") == "integer":
                number = re.search(r"\b\d+\b", task)
                arguments[name] = int(number.group(0)) if number else 0
        if "query" in properties and "query" not in arguments:
            arguments["query"] = task
        return arguments


# Free-tier tool-calling models, OpenAI-compatible chat endpoints. The path
# is inert until a key exists in .env; nothing here runs in tests except
# through an injected fake transport.
PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions",
             "llama-3.3-70b-versatile"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions",
                   "meta-llama/llama-3.3-70b-instruct:free"),
}

Transport = Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any]]


def _http_transport(url: str, payload: dict[str, Any],
                    headers: dict[str, str]) -> dict[str, Any]:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


class ModelAgent:
    """Tool-calling model driving the same four meta-tools through the gateway.

    The model only ever sees META_TOOLS. Every call it makes is executed by
    the gateway under the agent identity, so a model cannot reach a tool the
    agent was not granted, and dangerous calls still stop at human approval.
    """

    def __init__(self, gate: ToolGate, config: Config,
                 agent_id: str = "support-agent",
                 transport: Transport | None = None, max_steps: int = 8):
        self.gate = gate
        self.config = config
        self.agent_id = agent_id
        self.transport = transport or _http_transport
        self.max_steps = max_steps

    def _provider(self) -> tuple[str, str, str]:
        if self.config.groq_api_key:
            url, model = PROVIDERS["groq"]
            return url, model, self.config.groq_api_key
        if self.config.openrouter_api_key:
            url, model = PROVIDERS["openrouter"]
            return url, model, self.config.openrouter_api_key
        raise ToolError("no model key configured: set GROQ_API_KEY or "
                        "OPENROUTER_API_KEY in .env, or use the offline agent")

    def run(self, task: str) -> AgentRun:
        url, model, key = self._provider()
        run = AgentRun(task=task, mode=f"model:{model}")
        tools = [{"type": "function",
                  "function": {"name": tool["name"],
                               "description": tool["description"],
                               "parameters": tool["input_schema"]}}
                 for tool in META_TOOLS]
        messages: list[dict[str, Any]] = [
            {"role": "system",
             "content": "You are an agent behind ToolGate. Discover servers and "
                        "tools before invoking. Only granted tools exist."},
            {"role": "user", "content": task},
        ]
        offline = OfflineAgent(self.gate, self.agent_id)
        for _ in range(self.max_steps):
            reply = self.transport(
                url, {"model": model, "messages": messages, "tools": tools},
                {"Authorization": f"Bearer {key}"})
            message = reply["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            if not calls:
                run.answer = message.get("content", "")
                return run
            messages.append(message)
            for call in calls:
                name = call["function"]["name"]
                arguments = json.loads(call["function"].get("arguments") or "{}")
                try:
                    result = offline._call(run, name, arguments)
                    content = json.dumps(result, default=str)
                except ToolError as exc:
                    content = json.dumps({"error": str(exc)})
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                 "content": content})
        run.error = f"stopped after {self.max_steps} model steps"
        return run
