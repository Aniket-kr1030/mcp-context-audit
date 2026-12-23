"""Core models, config parsing and token counting for mcp-context-audit."""
from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class AuditError(ValueError):
    """Raised for unreadable or malformed MCP configuration."""


@dataclass
class Tool:
    server: str
    name: str
    description: str = ""
    schema: dict[str, Any] = field(default_factory=dict)
    title: str = ""
    output_schema: dict[str, Any] = field(default_factory=dict)
    annotations: dict[str, Any] = field(default_factory=dict)
    tokens: int = 0
    score: int = 100
    flags: list[str] = field(default_factory=list)

    @property
    def qualified_name(self) -> str:
        return f"{self.server}/{self.name}"

    def serialized(self) -> str:
        """The text a model roughly pays for: name, description, schema."""
        parts = [self.name]
        if self.title:
            parts.append(self.title)
        parts.append(self.description)
        parts.append(json.dumps(self.schema, sort_keys=True, separators=(",", ":")))
        if self.output_schema:
            parts.append(json.dumps(self.output_schema, sort_keys=True, separators=(",", ":")))
        if self.annotations:
            parts.append(json.dumps(self.annotations, sort_keys=True, separators=(",", ":")))
        return "\n".join(parts)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["qualified_name"] = self.qualified_name
        return data


@dataclass
class Server:
    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    env_keys: list[str] = field(default_factory=list)
    tools: list[Tool] = field(default_factory=list)
    url: str = ""
    transport: str = ""
    disabled: bool = False
    # Values are kept only so --probe can launch/connect exactly as the
    # client would. They are never serialised, printed, or included in repr.
    env: dict[str, str] = field(default_factory=dict, repr=False)
    headers: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def tokens(self) -> int:
        return sum(tool.tokens for tool in self.tools)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "args": self.args,
            "env_keys": self.env_keys,
            "url": self.url,
            "transport": self.transport or ("http" if self.url else "stdio" if self.command else ""),
            "disabled": self.disabled,
            "tool_count": len(self.tools),
            "tokens": self.tokens,
            "tools": [tool.to_dict() for tool in self.tools],
        }


@dataclass
class Audit:
    servers: list[Server]
    tokenizer: str = "o200k_base"
    source: str = ""

    @property
    def tools(self) -> list[Tool]:
        return [tool for server in self.servers for tool in server.tools]

    @property
    def total_tokens(self) -> int:
        return sum(server.tokens for server in self.servers)

    @property
    def tool_count(self) -> int:
        return len(self.tools)

    def summary(self) -> dict[str, Any]:
        tools = self.tools
        return {
            "source": self.source,
            "tokenizer": self.tokenizer,
            "servers": len(self.servers),
            "tools": len(tools),
            "total_tokens": self.total_tokens,
            "avg_tokens_per_tool": round(self.total_tokens / len(tools), 1) if tools else 0,
            "largest_tool": max(tools, key=lambda t: t.tokens).qualified_name if tools else None,
            "largest_server": max(self.servers, key=lambda s: s.tokens).name if self.servers else None,
            "mean_quality_score": round(sum(t.score for t in tools) / len(tools), 1) if tools else 0,
            "flagged_tools": sum(1 for t in tools if t.flags),
        }

    def to_dict(self, overlaps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "summary": self.summary(),
            "servers": [server.to_dict() for server in self.servers],
            "overlaps": overlaps or [],
        }


# ---------------------------------------------------------------- tokenizers

_ENCODERS: dict[str, Any] = {}
_COUNT_CACHE: dict[tuple[str, str], int] = {}
_COUNT_CACHE_MAX = 8192


def count_tokens(text: str, tokenizer: str = "o200k_base") -> int:
    """Count tokens with tiktoken. Falls back to a labelled estimate."""
    if tokenizer == "approx":
        return max(1, (len(text) + 3) // 4) if text else 0
    if tokenizer not in _ENCODERS:
        try:
            import tiktoken
        except ImportError as exc:  # pragma: no cover - dependency present in tests
            raise AuditError(
                "tiktoken is not installed. Install mcp-context-audit or use --tokenizer approx."
            ) from exc
        try:
            _ENCODERS[tokenizer] = tiktoken.get_encoding(tokenizer)
        except Exception as exc:
            raise AuditError(f"Unknown tokenizer: {tokenizer}") from exc
    key = (tokenizer, text)
    cached = _COUNT_CACHE.get(key)
    if cached is not None:
        return cached
    count = len(_ENCODERS[tokenizer].encode(text, disallowed_special=()))
    if len(_COUNT_CACHE) >= _COUNT_CACHE_MAX:
        _COUNT_CACHE.clear()
    _COUNT_CACHE[key] = count
    return count


# ------------------------------------------------------------------- parsing

_TOOL_KEYS = ("tools", "toolDefinitions", "functions")


def _tool_from_raw(server: str, raw: Any) -> Tool:
    if not isinstance(raw, dict):
        raise AuditError(f"Tool entry on server {server!r} is not an object.")
    name = raw.get("name") or raw.get("id")
    if not name or not isinstance(name, str):
        raise AuditError(f"Tool entry on server {server!r} has no name.")
    schema = (
        raw.get("inputSchema")
        or raw.get("input_schema")
        or raw.get("parameters")
        or raw.get("schema")
        or {}
    )
    if not isinstance(schema, dict):
        schema = {"value": schema}
    description = raw.get("description") or raw.get("desc") or ""
    output_schema = raw.get("outputSchema") or raw.get("output_schema") or {}
    annotations = raw.get("annotations") or {}
    return Tool(
        server=str(raw.get("server") or server),
        name=name,
        description=str(description),
        schema=schema,
        title=str(raw.get("title") or ""),
        output_schema=output_schema if isinstance(output_schema, dict) else {},
        annotations=annotations if isinstance(annotations, dict) else {},
    )


def _server_from_raw(name: str, raw: Any) -> Server:
    if isinstance(raw, list):  # server maps straight to a tool list
        raw = {"tools": raw}
    if not isinstance(raw, dict):
        raise AuditError(f"Server {name!r} is not an object.")
    tools: list[Tool] = []
    for key in _TOOL_KEYS:
        entries = raw.get(key)
        if isinstance(entries, list):
            tools.extend(_tool_from_raw(name, entry) for entry in entries)
    env = raw.get("env") or {}
    headers = raw.get("headers") or {}
    url = str(raw.get("url") or raw.get("serverUrl") or raw.get("endpoint") or "")
    transport = str(raw.get("type") or raw.get("transport") or "").lower()
    if transport in ("streamable-http", "streamable_http"):
        transport = "http"
    return Server(
        name=name,
        command=str(raw.get("command") or ""),
        args=[str(arg) for arg in raw.get("args") or []],
        env_keys=sorted(env.keys()) if isinstance(env, dict) else [],
        tools=tools,
        url=url,
        transport=transport,
        disabled=bool(raw.get("disabled") or raw.get("enabled") is False),
        env={str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {},
        headers={str(k): str(v) for k, v in headers.items()} if isinstance(headers, dict) else {},
    )


def parse_config(data: Any, source: str = "") -> Audit:
    """Parse the MCP config shapes used by Claude Desktop, Cursor, VS Code and friends.

    Supported: {"mcpServers": {...}}, {"servers": {...}}, a bare server map,
    a list of servers, and a flat {"tools": [...]} manifest.
    """
    if not isinstance(data, (dict, list)):
        raise AuditError("Config root must be a JSON object or list.")
    servers: list[Server] = []
    if isinstance(data, list):
        if not data:
            raise AuditError("No servers found. Config list is empty.")
        for index, entry in enumerate(data):
            if not isinstance(entry, dict):
                raise AuditError(f"Server entry {index} is not an object.")
            servers.append(_server_from_raw(str(entry.get("name") or f"server-{index + 1}"), entry))
    elif isinstance(data.get("tools"), list) and not any(
        key in data for key in ("mcpServers", "servers")
    ):
        grouped: dict[str, Server] = {}
        for entry in data["tools"]:
            tool = _tool_from_raw("manifest", entry)
            grouped.setdefault(tool.server, Server(name=tool.server)).tools.append(tool)
        servers = list(grouped.values())
    else:
        raw_servers = data.get("mcpServers", data.get("servers", data))
        if not isinstance(raw_servers, dict) or not raw_servers:
            raise AuditError("No servers found. Expected an mcpServers or servers object.")
        for name, raw in raw_servers.items():
            if isinstance(raw, (dict, list)):
                servers.append(_server_from_raw(str(name), raw))
        if not servers:
            raise AuditError("No servers found in config.")
    return Audit(servers=servers, source=source)


def _strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas, string-aware."""
    out: list[str] = []
    i, in_string, escaped = 0, False, False
    while i < len(text):
        char = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            i += 1
        elif char == '"':
            in_string = True
            out.append(char)
            i += 1
        elif char == "/" and nxt == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
        elif char == "/" and nxt == "*":
            i += 2
            while i + 1 < len(text) and text[i:i + 2] != "*/":
                i += 1
            i += 2
        else:
            out.append(char)
            i += 1
    cleaned = "".join(out)
    # Trailing commas before ] or } (outside strings in valid JSONC configs
    # this only fires where a comma is genuinely dangling in practice).
    return re.sub(r",\s*([}\]])", r"\1", cleaned)


def expand_env(value: str) -> str:
    """Expand ${VAR} and $VAR from the environment, for probe use only."""
    return os.path.expandvars(value)


def load_config(path: str | Path) -> Audit:
    if str(path) == "-":
        text = sys.stdin.read()
        source = "stdin"
    else:
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise AuditError(f"Cannot read {path}: {exc.strerror or exc}") from exc
        source = str(path)
    try:
        data = json.loads(_strip_jsonc(text))
    except json.JSONDecodeError as exc:
        raise AuditError(f"{source} is not valid JSON: line {exc.lineno}, {exc.msg}") from exc
    return parse_config(data, source=source)


def merge_audits(audits: Iterable[Audit]) -> Audit:
    merged: dict[str, Server] = {}
    sources: list[str] = []
    for audit in audits:
        sources.append(audit.source)
        for server in audit.servers:
            if server.name in merged:
                merged[server.name].tools.extend(server.tools)
            else:
                merged[server.name] = Server(
                    name=server.name,
                    command=server.command,
                    args=list(server.args),
                    env_keys=list(server.env_keys),
                    tools=list(server.tools),
                    url=server.url,
                    transport=server.transport,
                    disabled=server.disabled,
                    env=dict(server.env),
                    headers=dict(server.headers),
                )
    return Audit(servers=list(merged.values()), source=", ".join(s for s in sources if s))


# ------------------------------------------------------------- quality flags

_VAGUE = ("stuff", "things", "etc", "various", "handle", "manage", "do stuff", "utility")
_GUIDANCE = ("use when", "use this", "do not", "avoid", "returns", "example", "note:", "only")
_VERBS = (
    "get", "list", "search", "create", "update", "delete", "read", "write", "send",
    "fetch", "run", "check", "convert", "calculate", "find", "open", "close", "add",
    "remove", "edit", "move", "copy", "download", "upload", "query", "execute",
    "push", "merge", "fork", "comment", "describe", "apply", "insert", "publish",
    "schedule", "cancel", "approve", "reject", "assign", "label", "archive",
    "return", "show", "open", "load", "save", "store", "remember", "recall",
)


def quality_flags(tool: Tool) -> tuple[int, list[str]]:
    """Score a tool description 0-100 and explain every deduction."""
    score = 100
    flags: list[str] = []
    description = tool.description.strip()
    lowered = description.lower()

    if not description:
        score -= 45
        flags.append("missing description: the model has to guess what this tool does")
    elif len(description) < 30:
        score -= 25
        flags.append("description under 30 characters: too little signal to route on")
    elif len(description) > 600:
        score -= 15
        flags.append("description over 600 characters: pays context on every call")
    name_words = set(re.split(r"[^a-z]+", tool.name.lower()))
    if description and not name_words.intersection(_VERBS) and not any(
            lowered.startswith(verb) or f" {verb} " in f" {lowered} " for verb in _VERBS):
        score -= 10
        flags.append("no action verb: unclear what calling this tool actually does")
    vague = [word for word in _VAGUE if re.search(rf"\b{re.escape(word)}\b", lowered)]
    if vague:
        score -= 10
        flags.append(f"vague wording ({', '.join(sorted(set(vague)))}): overlaps every other tool")
    if description and not any(marker in lowered for marker in _GUIDANCE):
        score -= 10
        flags.append("no usage guidance: no when-to-use, limits, or return shape stated")

    properties = tool.schema.get("properties")
    if isinstance(properties, dict) and properties:
        undescribed = [
            key for key, spec in properties.items()
            if not isinstance(spec, dict) or not str(spec.get("description") or "").strip()
        ]
        if undescribed:
            score -= min(20, 5 * len(undescribed))
            flags.append(
                f"{len(undescribed)} parameter(s) without descriptions: {', '.join(sorted(undescribed)[:5])}"
            )
        untyped = [
            key for key, spec in properties.items()
            if isinstance(spec, dict) and "type" not in spec and "enum" not in spec and "$ref" not in spec
        ]
        if untyped:
            score -= min(10, 5 * len(untyped))
            flags.append(f"{len(untyped)} parameter(s) without a type: {', '.join(sorted(untyped)[:5])}")
        required = tool.schema.get("required") or []
        ghost = [key for key in required if key not in properties]
        if ghost:
            score -= 15
            flags.append(f"required parameter(s) not in schema: {', '.join(sorted(ghost))}")
    elif tool.schema and tool.schema.get("properties") != {}:
        # An explicit empty properties object is a legit no-argument tool.
        score -= 5
        flags.append("schema has no properties object: parameters are opaque")

    if len(tool.name) > 48:
        score -= 5
        flags.append("tool name over 48 characters")
    if not re.fullmatch(r"[A-Za-z0-9_\-\.]+", tool.name):
        score -= 5
        flags.append("tool name contains characters some clients reject")
    return max(0, score), flags


def analyse(audit: Audit, tokenizer: str = "o200k_base") -> Audit:
    audit.tokenizer = tokenizer
    seen: dict[str, tuple[int, int, list[str]]] = {}
    for tool in audit.tools:
        serialized = tool.serialized()
        hit = seen.get(serialized)
        if hit is None:
            score, flags = quality_flags(tool)
            hit = (count_tokens(serialized, tokenizer), score, flags)
            seen[serialized] = hit
        tool.tokens, tool.score = hit[0], hit[1]
        tool.flags = list(hit[2])
    for server in audit.servers:
        server.tools.sort(key=lambda tool: -tool.tokens)
    audit.servers.sort(key=lambda server: -server.tokens)
    return audit
