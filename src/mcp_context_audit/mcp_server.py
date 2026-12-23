"""Run mcp-context-audit as an MCP server, so agents can audit themselves.

    mcp-context-audit serve

Speaks MCP over stdio (newline-delimited JSON-RPC 2.0): initialize,
ping, tools/list, tools/call. No SDK dependency; the transport is the
same one this tool probes in other servers.

Tools exposed, each with a tight description because this server's own
definitions are exactly the kind of context it measures:

- ``audit_config``: token cost, quality flags and overlaps for a config
  given inline as JSON or by path.
- ``security_scan``: heuristic tool-poisoning scan of a config.
- ``optimize_budget``: keep/compress/defer/drop plan for a token budget.
- ``diff_configs``: token and security diff between two configs.
- ``policy_check``: evaluate a built-in or inline policy pack.

Safety: inline config is the default. Reading a path is allowed because
the operator who launched this server chose to expose it, but probing
(launching other servers) is deliberately not exposed: an agent must
not be able to make the auditor execute arbitrary server commands.
Results are JSON text content, truncated summaries rather than full
per-tool dumps where a dump would swamp the caller's context.
"""
from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__
from .analysis import diff_audits, find_overlaps
from .core import Audit, AuditError, analyse, load_config, parse_config
from .optimize import optimize_budget
from .policies import evaluate_policy, load_policy, validate_policy
from .secdiff import security_diff
from .security import security_report

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_NAME = "mcp-context-audit"

_CONFIG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "config": {
            "type": "object",
            "description": "MCP config as a JSON object (mcpServers, "
                           "servers, or a tools manifest).",
        },
        "path": {
            "type": "string",
            "description": "Path to an MCP config JSON file on this machine.",
        },
        "tokenizer": {
            "type": "string",
            "description": "tiktoken encoding name, or approx.",
            "default": "o200k_base",
        },
    },
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "audit_config",
        "description": "Measure MCP tool context cost. Use when asked how "
                       "many tokens tool definitions take, which tools are "
                       "bloated or confusable, or before adding a server. "
                       "Returns totals, per-server cost, worst tools and "
                       "overlap pairs. Do not use to launch servers.",
        "inputSchema": _CONFIG_SCHEMA,
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "security_scan",
        "description": "Check for poisoned MCP tool definitions: "
                       "hidden instructions, invisible unicode, lookalike "
                       "names, risky launch config. Use before trusting a "
                       "new server. Returns findings with severity and "
                       "evidence. Static scan only, not proof of malice.",
        "inputSchema": _CONFIG_SCHEMA,
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "optimize_budget",
        "description": "Calculate a plan to fit MCP tools into an upfront token "
                       "budget: keep, compress, defer or drop per tool. "
                       "Use when tool context must shrink to a number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_CONFIG_SCHEMA["properties"],
                "budget": {"type": "integer",
                           "description": "Upfront token budget."},
                "needs": {"type": "array", "items": {"type": "string"},
                          "description": "Capability keywords that must "
                                         "stay covered."},
            },
            "required": ["budget"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "diff_configs",
        "description": "Compare two MCP configs. Use when reviewing a change: token delta, added and "
                       "removed tools, and security findings introduced "
                       "or resolved. Use to review a config change.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "before": {"type": "object",
                           "description": "Earlier config JSON object."},
                "after": {"type": "object",
                          "description": "Later config JSON object."},
                "before_path": {"type": "string",
                                "description": "Path to earlier config."},
                "after_path": {"type": "string",
                               "description": "Path to later config."},
                "tokenizer": {"type": "string",
                              "description": "tiktoken encoding name, or approx.",
                              "default": "o200k_base"},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "policy_check",
        "description": "Check an MCP config against a policy pack "
                       "(permissive, balanced, strict, enterprise) or an "
                       "inline policy object. Use when a team bar must be checked. Returns pass or fail per rule.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_CONFIG_SCHEMA["properties"],
                "policy": {"type": "string",
                           "description": "Built-in pack name.",
                           "default": "balanced"},
                "policy_object": {"type": "object",
                                  "description": "Inline policy; overrides "
                                                 "the pack name."},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
]


def _audit_from(args: dict[str, Any], prefix: str = "") -> Audit:
    config = args.get(f"{prefix}config" if prefix else "config")
    path = args.get(f"{prefix}path" if prefix else "path")
    if prefix:
        config = args.get(prefix.rstrip("_"))
        path = args.get(f"{prefix}path")
    if config is not None:
        audit = parse_config(config, source="inline")
    elif path:
        audit = load_config(str(path))
    else:
        raise AuditError("Pass a config object or a path.")
    return analyse(audit, str(args.get("tokenizer") or "o200k_base"))


def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute one tool call and return a JSON-serialisable result."""
    if name == "audit_config":
        audit = _audit_from(args)
        overlaps = find_overlaps(audit)
        worst = sorted(audit.tools, key=lambda t: -t.tokens)[:10]
        return {
            "summary": audit.summary(),
            "servers": [{"name": s.name, "tools": len(s.tools),
                         "tokens": s.tokens} for s in audit.servers],
            "largest_tools": [{"tool": t.qualified_name, "tokens": t.tokens,
                               "score": t.score, "flags": t.flags}
                              for t in worst],
            "overlaps": overlaps[:10],
        }
    if name == "security_scan":
        report = security_report(_audit_from(args))
        return {"summary": report["summary"],
                "disclaimer": report["disclaimer"],
                "findings": report["findings"][:50]}
    if name == "optimize_budget":
        budget = args.get("budget")
        if not isinstance(budget, int) or isinstance(budget, bool) \
                or budget < 0:
            raise AuditError("budget must be a non-negative integer.")
        return optimize_budget(_audit_from(args), budget=budget,
                               needs=list(args.get("needs") or []))
    if name == "diff_configs":
        before = _audit_from(args, prefix="before_")
        after = _audit_from(args, prefix="after_")
        return {"tokens": diff_audits(before, after),
                "security": security_diff(before, after)}
    if name == "policy_check":
        audit = _audit_from(args)
        policy = (validate_policy(args["policy_object"], source="inline")
                  if args.get("policy_object") is not None
                  else load_policy(str(args.get("policy") or "balanced")))
        return evaluate_policy(audit, policy)
    raise AuditError(f"Unknown tool: {name}")


def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    """One JSON-RPC message in, one response (or None) out."""
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    def result(payload: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": payload}

    def error(code: int, text: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": code, "message": text}}

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "")
        version = requested if requested in PROTOCOL_VERSIONS \
            else PROTOCOL_VERSIONS[0]
        return result({
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": "Audit MCP tool context cost and security. "
                            "Pass configs inline where possible.",
        })
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return result({})
    if method == "tools/list":
        return result({"tools": TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return error(-32602, "arguments must be an object")
        try:
            payload = call_tool(name, args)
        except AuditError as exc:
            return result({"content": [{"type": "text", "text": str(exc)}],
                           "isError": True})
        except Exception as exc:  # noqa: BLE001 - never crash the transport on a tool bug
            return result({"content": [{"type": "text",
                                         "text": f"internal error: {exc}"}],
                           "isError": True})
        return result({
            "content": [{"type": "text",
                         "text": json.dumps(payload, indent=2)}],
            "structuredContent": payload,
            "isError": False,
        })
    if msg_id is None:
        return None
    return error(-32601, f"Method not found: {method}")


def serve(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Stdio transport loop. One JSON object per line, both ways."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }) + "\n")
            stdout.flush()
            continue
        if isinstance(message, list):  # batch, tolerated
            responses = [handle_message(item) for item in message
                         if isinstance(item, dict)]
            for response in responses:
                if response is not None:
                    stdout.write(json.dumps(response) + "\n")
        elif isinstance(message, dict):
            response = handle_message(message)
            if response is not None:
                stdout.write(json.dumps(response) + "\n")
        stdout.flush()
    return 0
