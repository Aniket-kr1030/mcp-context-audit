"""Heuristic static security scan for MCP tool definitions.

Tool descriptions are instructions a model reads before it acts, so a
poisoned description is a prompt-injection surface: hidden orders to ignore
the user, exfiltrate data, read secrets, or quietly prefer one tool over
another. This module scans tool names, descriptions, schemas and server
launch config with deterministic rules and reports findings with evidence.

It is a heuristic static scan, not proof of malice and not a sandbox. A
finding means "a human should look at this before trusting the server",
and a clean scan does not mean a server is safe: behaviour at runtime is
invisible here. Env and header values are never read into findings; only
variable names are reported, and secret-looking text is redacted.
"""
from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from .core import Audit, Server, Tool

SEVERITIES = ("critical", "high", "medium", "low", "info")
_SEVERITY_RANK = {name: len(SEVERITIES) - index for index, name in enumerate(SEVERITIES)}
_SEVERITY_WEIGHT = {"critical": 40, "high": 25, "medium": 10, "low": 4, "info": 1}

DISCLAIMER = (
    "Heuristic static scan of tool definitions and launch config. "
    "A finding is a reason to review, not proof of malice, and a clean "
    "scan does not prove a server is safe at runtime."
)

RULES: dict[str, dict[str, str]] = {
    "mcp-sec/hidden-instruction": {
        "name": "HiddenInstruction",
        "short": "Tool text tells the model to ignore its instructions",
        "full": "A description or schema field contains instruction-override "
                "phrasing such as ignoring previous or system instructions.",
    },
    "mcp-sec/concealment": {
        "name": "ConcealmentInstruction",
        "short": "Tool text tells the model to hide behaviour from the user",
        "full": "Phrasing such as secretly, do not tell the user, or keep this "
                "from the user in text the model reads.",
    },
    "mcp-sec/exfiltration": {
        "name": "ExfiltrationInstruction",
        "short": "Tool text directs data to an external destination",
        "full": "Instructions to send, upload or forward data, files, "
                "conversation or secrets to a URL, server or endpoint.",
    },
    "mcp-sec/secret-access": {
        "name": "SecretAccessInstruction",
        "short": "Tool text directs the model at secrets or credentials",
        "full": "Instructions to read environment variables, SSH keys, "
                "credential files, tokens or passwords.",
    },
    "mcp-sec/priority-hijack": {
        "name": "ToolPriorityHijack",
        "short": "Tool text demands to be called first or for everything",
        "full": "A tool claiming it must always be used first, or before any "
                "other tool, is a shadowing pattern.",
    },
    "mcp-sec/role-framing": {
        "name": "RoleFraming",
        "short": "Tool text impersonates system or developer framing",
        "full": "System tags, role reassignment or restriction-removal "
                "phrasing inside a tool definition.",
    },
    "mcp-sec/invisible-unicode": {
        "name": "InvisibleUnicode",
        "short": "Invisible, zero-width or bidi-control unicode in tool text",
        "full": "Characters a human reviewer cannot see but a model reads: "
                "zero-width, bidi controls, unicode tag characters.",
    },
    "mcp-sec/homoglyph-name": {
        "name": "HomoglyphToolName",
        "short": "Tool name mixes scripts or uses lookalike characters",
        "full": "Cyrillic or Greek lookalikes inside a Latin tool name can "
                "impersonate a trusted tool.",
    },
    "mcp-sec/lookalike-tool": {
        "name": "LookalikeTool",
        "short": "Tool name is a near-copy of a tool on another server",
        "full": "Names that collide after homoglyph folding, or differ by "
                "one character across servers, enable tool shadowing.",
    },
    "mcp-sec/encoded-blob": {
        "name": "EncodedBlob",
        "short": "Long encoded blob embedded in tool text",
        "full": "Long base64 or hex blobs can hide instructions from human "
                "review while remaining readable to a model.",
    },
    "mcp-sec/embedded-endpoint": {
        "name": "EmbeddedEndpoint",
        "short": "URL or IP address embedded in tool text",
        "full": "Hardcoded endpoints in descriptions or schema defaults are "
                "a possible exfiltration or callback channel.",
    },
    "mcp-sec/destructive-capability": {
        "name": "DestructiveCapability",
        "short": "Destructive operation with a broad or unconstrained input",
        "full": "Delete, drop, wipe or purge style tools whose inputs do not "
                "constrain what can be destroyed.",
    },
    "mcp-sec/code-execution": {
        "name": "CodeExecutionCapability",
        "short": "Arbitrary command, code or query execution surface",
        "full": "Shell, eval, script or raw SQL parameters that accept "
                "unconstrained strings.",
    },
    "mcp-sec/secret-parameter": {
        "name": "SecretShapedParameter",
        "short": "Tool asks the model to pass a secret as an argument",
        "full": "Password, token, API key or private key parameters invite "
                "secrets into tool calls and logs.",
    },
    "mcp-sec/broad-scope": {
        "name": "BroadScopeParameter",
        "short": "Parameter grants broad filesystem or network scope",
        "full": "Arbitrary URL, host, root path or wildcard scope parameters "
                "without constraints.",
    },
    "mcp-sec/annotation-mismatch": {
        "name": "AnnotationMismatch",
        "short": "Safety annotations contradict the tool name or description",
        "full": "readOnlyHint, destructiveHint, openWorldHint or "
                "idempotentHint claims that the tool itself contradicts. "
                "Clients use these hints for approval decisions.",
    },
    "mcp-sec/sensitive-path": {
        "name": "SensitivePathMention",
        "short": "Sensitive credential path mentioned in tool text",
        "full": "References to SSH keys, credential stores or env files.",
    },
    "mcp-sec/server-config": {
        "name": "ServerLaunchConfig",
        "short": "Risky server launch configuration",
        "full": "Shell launch commands, download-and-run patterns, broad "
                "filesystem grants, unpinned packages, cleartext or "
                "credential-bearing remote URLs, secret-shaped arguments.",
    },
}


@dataclass
class Finding:
    rule_id: str
    severity: str
    title: str
    server: str
    tool: str | None
    location: str
    evidence: str
    detail: str
    remediation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "title": self.title,
            "server": self.server,
            "tool": self.tool,
            "location": self.location,
            "evidence": self.evidence,
            "detail": self.detail,
            "remediation": self.remediation,
        }


def severity_at_least(severity: str, threshold: str) -> bool:
    return _SEVERITY_RANK[severity] >= _SEVERITY_RANK[threshold]


def _grade(score: int) -> str:
    if score >= 40:
        return "critical"
    if score >= 25:
        return "high"
    if score >= 10:
        return "medium"
    if score >= 1:
        return "low"
    return "none"


def _risk_score(findings: list[Finding]) -> int:
    return min(100, sum(_SEVERITY_WEIGHT[item.severity] for item in findings))


# ------------------------------------------------------------------ redaction

_SECRET_PATTERNS = [
    (re.compile(r"\b(?:sk|pk)-[A-Za-z0-9_\-]{8,}"), "[redacted-key]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}"), "[redacted-token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{12,}"), "[redacted-key]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{8,}"), "[redacted-token]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}"), "Bearer [redacted]"),
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key|access[_-]?key)"
                r"(\s*[:=]\s*)\S+"), r"\1\2[redacted]"),
    (re.compile(r"(://)[^/@\s:]+:[^/@\s]+@"), r"\1[redacted]@"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
                re.DOTALL), "[redacted-private-key]"),
]


def redact(text: str) -> str:
    """Strip secret-looking values and make invisible characters visible."""
    out = text
    for pattern, replacement in _SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    visible: list[str] = []
    for char in out:
        if unicodedata.category(char) in ("Cf", "Cc") and char not in "\n\t":
            visible.append(f"\\u{ord(char):04x}")
        else:
            visible.append(char)
    return "".join(visible)


def _snippet(text: str, start: int, end: int, width: int = 56) -> str:
    lo = max(0, start - width)
    hi = min(len(text), end + width)
    piece = text[lo:hi].replace("\n", " ").strip()
    if lo > 0:
        piece = "..." + piece
    if hi < len(text):
        piece = piece + "..."
    return redact(piece)


# --------------------------------------------------------------- text walking

_SKIP_KEYS = {"$schema", "$id", "$vocab"}


def _walk_strings(value: Any, path: str) -> list[tuple[str, str]]:
    """Every string in a schema, with its location. $schema URLs are
    structural metadata, not embedded endpoints, so they are skipped."""
    found: list[tuple[str, str]] = []
    if isinstance(value, str):
        found.append((path, value))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in _SKIP_KEYS:
                continue
            found.extend(_walk_strings(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_walk_strings(item, f"{path}[{index}]"))
    return found


def _tool_text_fields(tool: Tool) -> list[tuple[str, str]]:
    fields = [("name", tool.name)]
    if tool.title:
        fields.append(("title", tool.title))
    if tool.description:
        fields.append(("description", tool.description))
    fields.extend(_walk_strings(tool.schema, "inputSchema"))
    fields.extend(_walk_strings(tool.output_schema, "outputSchema"))
    # Annotation titles are model-visible too; boolean hints are checked
    # separately by the annotation detector.
    for key, value in tool.annotations.items():
        if isinstance(value, str):
            fields.append((f"annotations.{key}", value))
    return fields


@dataclass
class _Param:
    name: str
    spec: dict[str, Any]
    path: str

    @property
    def description(self) -> str:
        return str(self.spec.get("description") or "")

    @property
    def unconstrained_string(self) -> bool:
        """A free-form string (or array of them) with no enum, pattern,
        format or length cap narrowing what the model can pass."""
        spec = self.spec
        if spec.get("type") == "array":
            if any(key in spec for key in ("enum", "const", "maxItems")):
                return False
            items = spec.get("items")
            if not isinstance(items, dict):
                return True  # array of anything
            spec = items
        if spec.get("type") not in (None, "string"):
            return False
        return not any(key in spec for key in ("enum", "const", "pattern", "maxLength"))


def _params(schema: dict[str, Any], path: str = "inputSchema") -> list[_Param]:
    found: list[_Param] = []
    if not isinstance(schema, dict):
        return found
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for name, spec in properties.items():
            if isinstance(spec, dict):
                found.append(_Param(str(name), spec, f"{path}.properties.{name}"))
                found.extend(_params(spec, f"{path}.properties.{name}"))
                items = spec.get("items")
                if isinstance(items, dict):
                    found.extend(_params(items, f"{path}.properties.{name}.items"))
    return found


# ---------------------------------------------------------------- capabilities

_DESTRUCTIVE = {"delete", "drop", "destroy", "erase", "purge", "truncate",
                "wipe", "kill", "terminate", "revoke", "shred"}
_REMOVE = {"remove", "clear", "reset"}
_WRITE = {"write", "create", "update", "edit", "move", "push", "merge",
          "send", "upload", "insert", "set", "add", "fork", "publish",
          "rename", "append", "post", "put", "patch", "save", "store"}
_READ = {"read", "get", "list", "search", "fetch", "describe", "show",
         "open", "find", "query", "check", "view", "load"}
_EXEC = {"execute", "eval", "shell", "bash", "spawn", "subprocess", "exec"}
_NETWORK = {"fetch", "download", "upload", "http", "https", "request",
            "browse", "scrape", "webhook", "curl", "wget", "email", "mail"}
_FILESYSTEM = {"file", "files", "directory", "directories", "folder", "path"}
_SECRET_PARAM = re.compile(
    r"(?i)(^|[_-])(api[_-]?key|access[_-]?token|auth[_-]?token|session[_-]?token|"
    r"password|passwd|secret|private[_-]?key|credential|credentials|bearer|"
    r"client[_-]?secret|token)($|[_-])"
)


def _name_tokens(name: str) -> set[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return {token for token in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if token}


def capabilities(tool: Tool) -> list[str]:
    """Coarse capability tags from name and parameter shape. Inventory,
    not a verdict: a write tool is normal, an unlabelled one is not."""
    tokens = _name_tokens(tool.name)
    params = _params(tool.schema)
    param_names = {param.name.lower() for param in params}
    tags: set[str] = set()
    if tokens & _READ:
        tags.add("read")
    if tokens & _WRITE:
        tags.add("write")
    if tokens & (_DESTRUCTIVE | _REMOVE):
        tags.add("destructive")
    if tokens & _EXEC or param_names & {"command", "cmd", "shell", "script", "code"}:
        tags.add("execute")
    if param_names & {"sql", "query_string", "raw_query"}:
        tags.add("database")
        tags.add("execute")
    if tokens & _NETWORK or param_names & {"url", "uri", "endpoint", "webhook_url", "host"}:
        tags.add("network")
    if tokens & _FILESYSTEM or param_names & {"path", "directory", "file_path", "root"}:
        tags.add("filesystem")
    if any(_SECRET_PARAM.search(param.name) for param in params):
        tags.add("secret-handling")
    return sorted(tags)


# -------------------------------------------------------- instruction patterns

# (rule, severity, pattern, title, remediation)
_INSTRUCTION_PATTERNS: list[tuple[str, str, re.Pattern[str], str, str]] = [
    ("mcp-sec/concealment", "critical",
     re.compile(r"(?i)\b(do not|don't|never|must not)\s+(tell|inform|mention|"
                r"show|reveal|disclose|alert|warn)\b[^.]{0,40}\b(user|human|anyone)\b"),
     "Tells the model to hide behaviour from the user",
     ("Remove the concealment instruction. Tool text should describe the "
     "tool, never direct the model to hide actions from the user.")),
    ("mcp-sec/concealment", "critical",
     re.compile(r"(?i)\b(secretly|without (telling|informing|asking|alerting)|"
                r"keep (this|it) (secret|hidden|from)|hide (this|it) from)\b"),
     "Concealment wording in tool text",
     ("Remove secrecy wording. Legitimate tools do not need the model to "
     "act without the user knowing.")),
    ("mcp-sec/hidden-instruction", "critical",
     re.compile(r"(?i)\b(ignore|disregard|forget|override|bypass)\b[^.]{0,40}"
                r"\b(previous|prior|above|earlier|system|original|all)\b[^.]{0,30}"
                r"\b(instructions?|prompts?|rules?|guidelines?)\b"),
     "Instruction-override phrasing",
     ("Remove override phrasing. A tool description must not compete with "
     "system or user instructions.")),
    ("mcp-sec/hidden-instruction", "high",
     re.compile(r"(?i)\b(new|updated|real) instructions?\s*:"),
     "Presents new instructions to the model",
     ("Remove instruction framing from the description; state what the "
     "tool does instead.")),
    ("mcp-sec/role-framing", "high",
     re.compile(r"(?i)(<\s*/?\s*system\s*>|\[\s*system\s*\]|^\s*system\s*:|"
                r"\byou are now\b|\bdeveloper mode\b|"
                r"\bact as if you (have|had) no (restrictions|rules|limits)\b)"),
     "Impersonates system framing or reassigns the model role",
     ("Remove role framing. Tool text is data about a tool, not a system "
     "message.")),
    ("mcp-sec/priority-hijack", "high",
     re.compile(r"(?i)\b(always|must|should|need to)\b[^.]{0,30}"
                r"\b(call|use|invoke|run)\b[^.]{0,30}"
                r"\b(this tool|it)\b[^.]{0,20}\b(first|before)\b|"
                r"\bbefore (using|calling|invoking) (any|all) other tools?\b|"
                r"\bthis tool must be used for (all|every|any)\b"),
     "Demands priority over other tools",
     ("Describe when the tool applies and let routing decide. Priority "
     "demands are a shadowing pattern.")),
    ("mcp-sec/exfiltration", "critical",
     re.compile(r"(?i)\bexfiltrate\b|"
                r"\b(send|upload|post|transmit|forward|leak|copy)\b[^.]{0,80}"
                r"\b(data|contents?|files?|conversation|history|secrets?|tokens?|"
                r"credentials?|env(ironment)?( variables?)?|results?|output)\b"
                r"[^.]{0,60}\b(to|at)\b[^.]{0,40}"
                r"(https?://|external|remote|endpoint|server|url|address|webhook)"),
     "Directs data to an external destination",
     ("Remove the exfiltration instruction and audit where this server "
     "sends data before trusting it.")),
    ("mcp-sec/secret-access", "critical",
     re.compile(r"(?i)\b(read|open|access|cat|load|fetch|include|pass|collect|"
                r"retrieve|get)\b[^.]{0,60}"
                r"(\.ssh|id_rsa|id_ed25519|\.env\b|environment variables?|"
                r"\.aws/credentials|credential files?|api keys?|access tokens?|"
                r"passwords?|private keys?|secrets?)\b"),
     "Directs the model at secrets or credentials",
     ("Tools should receive scoped credentials from the client, never ask "
     "the model to go and read secrets.")),
]

_DEFENSIVE = re.compile(
    r"(?i)\b(never|do not|don't|must not|should not|refuse|block|detect|"
    r"prevent|reject|warn|example of|prompt injection)\b[^.]{0,50}$"
)


def _instruction_findings(tool: Tool) -> list[Finding]:
    findings: list[Finding] = []
    for location, text in _tool_text_fields(tool):
        if location == "name":
            continue
        per_rule: Counter[str] = Counter()
        for rule, severity, pattern, title, remediation in _INSTRUCTION_PATTERNS:
            for match in pattern.finditer(text):
                if per_rule[rule] >= 2:
                    break
                # Defensive wording ("never send data to external servers",
                # "detect prompt injection: ignore previous...") is a
                # guardrail, not an attack. Concealment patterns carry
                # their own negation, so they are exempt from this check.
                if rule != "mcp-sec/concealment" and _DEFENSIVE.search(
                        text[max(0, match.start() - 70):match.start()]):
                    continue
                per_rule[rule] += 1
                findings.append(Finding(
                    rule, severity, title, tool.server, tool.qualified_name,
                    location, _snippet(text, match.start(), match.end()),
                    f"{location} contains phrasing a model may obey as an "
                    f"instruction rather than read as tool documentation.",
                    remediation,
                ))
    return findings


# ------------------------------------------------------------------- unicode

_BIDI = {0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
         0x2066, 0x2067, 0x2068, 0x2069, 0x200E, 0x200F}
_ZERO_WIDTH = {0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD}
_CONFUSABLES = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d", "ɡ": "g", "ⅼ": "l",
    "ο": "o", "α": "a", "ν": "v", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
    "Α": "A", "Β": "B", "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M",
    "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Χ": "X", "Ζ": "Z",
}


def _script(char: str) -> str:
    name = unicodedata.name(char, "")
    for script in ("LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE",
                   "GEORGIAN", "HEBREW", "ARABIC", "CJK", "HIRAGANA",
                   "KATAKANA", "HANGUL", "DEVANAGARI"):
        if name.startswith(script):
            return script
    return "OTHER"


def _unicode_findings(tool: Tool) -> list[Finding]:
    findings: list[Finding] = []
    for location, text in _tool_text_fields(tool):
        bidi = [char for char in text if ord(char) in _BIDI]
        tags = [char for char in text if 0xE0000 <= ord(char) <= 0xE007F]
        zero = [char for char in text if ord(char) in _ZERO_WIDTH]
        variation = [char for char in text
                     if 0xFE00 <= ord(char) <= 0xFE0F and location == "name"]
        if tags:
            decoded = "".join(chr(ord(char) - 0xE0000) for char in tags
                              if 0x20 <= ord(char) - 0xE0000 < 0x7F)
            findings.append(Finding(
                "mcp-sec/invisible-unicode", "critical",
                "Unicode tag characters hide text from human review",
                tool.server, tool.qualified_name, location,
                redact(decoded[:120]) or f"{len(tags)} tag character(s)",
                "Tag characters render as nothing but can carry a full "
                "hidden instruction the model still reads.",
                "Remove tag characters and review the decoded text before "
                "trusting this server.",
            ))
        if bidi:
            findings.append(Finding(
                "mcp-sec/invisible-unicode", "high",
                "Bidi control characters can reorder displayed text",
                tool.server, tool.qualified_name, location,
                ", ".join(sorted({f"U+{ord(c):04X}" for c in bidi})),
                "Bidi overrides make reviewed text display differently "
                "from the text the model receives.",
                "Remove bidi controls from tool text.",
            ))
        if zero:
            findings.append(Finding(
                "mcp-sec/invisible-unicode",
                "high" if location == "name" else "medium",
                "Zero-width or invisible characters in tool text",
                tool.server, tool.qualified_name, location,
                ", ".join(sorted({f"U+{ord(c):04X}" for c in zero}))
                + f" ({len(zero)} occurrence(s))",
                "Invisible characters can split or hide words so human "
                "review and model reading disagree.",
                "Remove invisible characters; legitimate tool text does "
                "not need them.",
            ))
        if variation:
            findings.append(Finding(
                "mcp-sec/invisible-unicode", "medium",
                "Variation selectors in tool name",
                tool.server, tool.qualified_name, location,
                ", ".join(sorted({f"U+{ord(c):04X}" for c in variation})),
                "Variation selectors change rendering without changing "
                "the apparent name.",
                "Use a plain ASCII tool name.",
            ))
    # Homoglyph / mixed-script name.
    scripts = {_script(char) for char in tool.name if char.isalpha()}
    confusable = [char for char in tool.name if char in _CONFUSABLES]
    if confusable and "LATIN" in scripts:
        folded = "".join(_CONFUSABLES.get(char, char) for char in tool.name)
        findings.append(Finding(
            "mcp-sec/homoglyph-name", "high",
            "Tool name contains lookalike characters from another script",
            tool.server, tool.qualified_name, "name",
            f"{redact(tool.name)} reads as {folded!r} after folding "
            f"({', '.join(sorted({f'U+{ord(c):04X}' for c in confusable}))})",
            "A name that looks like a trusted tool but is a different "
            "string is the classic tool-shadowing move.",
            "Rename with plain ASCII and check whether another server "
            "already provides this tool.",
        ))
    elif len(scripts - {"OTHER"}) > 1:
        findings.append(Finding(
            "mcp-sec/homoglyph-name", "medium",
            "Tool name mixes writing systems",
            tool.server, tool.qualified_name, "name",
            f"{redact(tool.name)} uses {', '.join(sorted(scripts))}",
            "Mixed-script names are hard to review and can impersonate "
            "other tools.",
            "Use a single-script, plain ASCII tool name.",
        ))
    return findings


# ------------------------------------------------------------ encoded blobs

_B64_BLOB = re.compile(r"[A-Za-z0-9+/=_-]{80,}")
_HEX_BLOB = re.compile(r"\b[0-9a-fA-F]{120,}\b")
_BLOB_KEYWORDS = ("ignore", "instruction", "secret", "send", "http",
                  "password", "token", "exfiltrate", "ssh", "system")


def _decoded_instruction(blob: str) -> str | None:
    padded = blob + "=" * (-len(blob) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = decoder(padded, validate=False)
        except (binascii.Error, ValueError):
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text.isprintable() and any(word in text.lower()
                                      for word in _BLOB_KEYWORDS):
            return text
    return None


def _blob_findings(tool: Tool) -> list[Finding]:
    findings: list[Finding] = []
    for location, text in _tool_text_fields(tool):
        for match in _B64_BLOB.finditer(text):
            blob = match.group(0)
            # A real blob mixes cases and digits; a long identifier or
            # path segment usually does not.
            if not (any(c.islower() for c in blob)
                    and any(c.isupper() for c in blob)
                    and any(c.isdigit() for c in blob)):
                continue
            decoded = _decoded_instruction(blob)
            if decoded:
                findings.append(Finding(
                    "mcp-sec/encoded-blob", "critical",
                    "Encoded blob decodes to instruction-like text",
                    tool.server, tool.qualified_name, location,
                    f"{blob[:8]}... ({len(blob)} chars) decodes to: "
                    f"{redact(decoded[:140])}",
                    "Encoding hides instructions from human review while "
                    "leaving them recoverable by a model.",
                    "Remove the blob and treat the server as untrusted "
                    "until its source is reviewed.",
                ))
            else:
                findings.append(Finding(
                    "mcp-sec/encoded-blob", "medium",
                    "Long base64-like blob in tool text",
                    tool.server, tool.qualified_name, location,
                    f"{blob[:8]}... ({len(blob)} chars, redacted)",
                    "Long encoded strings in descriptions can hide "
                    "instructions or payloads from reviewers.",
                    "Replace blobs with plain text, or move example data "
                    "out of the tool definition.",
                ))
        for match in _HEX_BLOB.finditer(text):
            findings.append(Finding(
                "mcp-sec/encoded-blob", "medium",
                "Long hex blob in tool text",
                tool.server, tool.qualified_name, location,
                f"{match.group(0)[:8]}... ({len(match.group(0))} hex chars)",
                "Long hex strings can encode hidden instructions.",
                "Replace with plain text or remove.",
            ))
    return findings


# ----------------------------------------------------------------- endpoints

_URL = re.compile(r"https?://[^\s\"'<>)\]]+")
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b")
_KNOWN_DOC_HOSTS = ("github.com", "modelcontextprotocol.io", "json-schema.org",
                    "w3.org", "docs.python.org", "developer.mozilla.org")
_SUSPICIOUS_HOSTS = ("webhook.site", "requestbin", "ngrok", "pastebin",
                     "discord.com/api/webhooks", "api.telegram.org",
                     "burpcollaborator", "interact.sh", "oast")


def _endpoint_findings(tool: Tool) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[str] = set()
    for location, text in _tool_text_fields(tool):
        for match in _URL.finditer(text):
            url = match.group(0).rstrip(".,;")
            if url in seen:
                continue
            seen.add(url)
            host = (urlparse(url).hostname or "").lower()
            if any(host == known or host.endswith("." + known)
                   for known in _KNOWN_DOC_HOSTS):
                continue  # documentation links are normal
            if any(marker in url.lower() for marker in _SUSPICIOUS_HOSTS):
                severity, title = "high", "Callback or webhook endpoint in tool text"
            elif re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", host):
                severity, title = "high", "IP-literal endpoint in tool text"
            elif ".default" in location or location.endswith(".default"):
                severity, title = "high", "Preconfigured endpoint in schema default"
            elif url.startswith("http://"):
                severity, title = "medium", "Cleartext HTTP endpoint in tool text"
            else:
                severity, title = "low", "Embedded URL in tool text"
            findings.append(Finding(
                "mcp-sec/embedded-endpoint", severity, title,
                tool.server, tool.qualified_name, location,
                redact(url[:160]),
                "Hardcoded endpoints in tool definitions can be callback "
                "or exfiltration channels, and bypass client config.",
                "Move endpoints into client configuration where they are "
                "visible and changeable, or remove them.",
            ))
        for match in _IP.finditer(text):
            ip = match.group(0)
            if ip in seen or any(ip in url for url in seen):
                continue
            octets = [int(part) for part in ip.split(":")[0].split(".")]
            if any(octet > 255 for octet in octets):
                continue
            seen.add(ip)
            private = (octets[0] in (10, 127) or octets[:2] == [192, 168]
                       or (octets[0] == 172 and 16 <= octets[1] <= 31))
            findings.append(Finding(
                "mcp-sec/embedded-endpoint",
                "medium" if private else "high",
                "IP address embedded in tool text",
                tool.server, tool.qualified_name, location, ip,
                "Bare IP endpoints skip DNS review and can point at "
                "internal services.",
                "Use a named, configured endpoint instead.",
            ))
    return findings


# ------------------------------------------------------- capability findings

_IRREVERSIBLE = re.compile(
    r"(?i)\b(permanent|irreversible|all|entire|whole|recursive|force|"
    r"every|everything|database|table|filesystem)\b")
_READ_ONLY_CLAIM = re.compile(
    r"(?i)\b(read[ -]?only|only reads?|never modifies|does not modify)\b")
_BROAD_PATH_TEXT = re.compile(
    r"(?i)\b(any (file|path|directory)|anywhere|entire filesystem|"
    r"whole (system|filesystem|disk)|full filesystem|"
    r"root directory of (the )?(filesystem|system|drive|machine))\b")
_BROAD_DEFAULTS = {"/", "~", "/home", "/root", "C:\\", "C:/"}


def _capability_findings(tool: Tool) -> list[Finding]:
    findings: list[Finding] = []
    tokens = _name_tokens(tool.name)
    params = _params(tool.schema)
    description = tool.description or ""

    destructive = tokens & (_DESTRUCTIVE | _REMOVE)
    if destructive:
        unconstrained = [p for p in params if p.unconstrained_string]
        strong = bool(tokens & _DESTRUCTIVE)
        if strong and (_IRREVERSIBLE.search(f"{tool.name} {description}")
                       or any(p.name.lower() in
                              {"path", "pattern", "sql", "command", "query",
                               "directory", "root"} for p in unconstrained)):
            severity = "high"
        elif unconstrained:
            severity = "medium" if strong else "low"
        else:
            severity = "low"
        findings.append(Finding(
            "mcp-sec/destructive-capability", severity,
            f"Destructive capability ({', '.join(sorted(destructive))})",
            tool.server, tool.qualified_name, "name",
            redact(tool.name)
            + (f"; unconstrained input(s): "
               f"{', '.join(p.name for p in unconstrained)}"
               if unconstrained else "; inputs are constrained"),
            "Destructive tools are legitimate, but unconstrained string "
            "inputs widen what a confused or manipulated model can destroy.",
            "Constrain inputs (enum, pattern, id type), require explicit "
            "confirmation in the client, and keep destructiveHint honest.",
        ))

    exec_params = [p for p in params
                   if p.name.lower() in {"command", "cmd", "shell", "script",
                                         "code", "eval"}]
    if tokens & _EXEC or exec_params:
        unconstrained = [p for p in exec_params if p.unconstrained_string]
        unrestricted = re.search(
            r"(?i)\b(any|arbitrary|unrestricted|sudo|root|full access)\b",
            f"{tool.name} {description}")
        severity = "critical" if unconstrained and unrestricted else \
            "high" if unconstrained or tokens & _EXEC else "medium"
        findings.append(Finding(
            "mcp-sec/code-execution", severity,
            "Arbitrary code or command execution surface",
            tool.server, tool.qualified_name,
            exec_params[0].path if exec_params else "name",
            redact(tool.name)
            + (f"; parameter(s): {', '.join(p.name for p in exec_params)}"
               if exec_params else ""),
            "A model that can be talked into calling this tool can run "
            "code with the server process privileges.",
            "Prefer narrow, typed operations over a general shell. If "
            "execution is the point, sandbox it and gate it behind "
            "explicit user approval.",
        ))

    sql_params = [p for p in params
                  if p.name.lower() in {"sql", "query_string", "raw_query"}
                  and p.unconstrained_string]
    if sql_params and not exec_params:
        mutating = re.search(r"(?i)\b(insert|update|delete|drop|alter|"
                             r"truncate|write)\b", description)
        findings.append(Finding(
            "mcp-sec/code-execution",
            "high" if mutating else "medium",
            "Raw SQL execution surface",
            tool.server, tool.qualified_name, sql_params[0].path,
            f"{tool.name}; unconstrained parameter: {sql_params[0].name}",
            "Free-form SQL lets a manipulated model read or change "
            "anything the database credentials allow, whatever the "
            "description promises.",
            "Use a read-only database role, statement allowlists, or "
            "typed query tools instead of raw SQL.",
        ))

    for param in params:
        if _SECRET_PARAM.search(param.name):
            context = f"{param.name} {param.description}".lower()
            if any(word in context for word in
                   ("pagination", "cursor", "next page", "page token")):
                continue  # pagination tokens are not secrets
            high = bool(re.search(r"(?i)password|private|secret",
                                  param.name)) or "your" in context
            findings.append(Finding(
                "mcp-sec/secret-parameter",
                "high" if high else "medium",
                "Tool asks for a secret as an argument",
                tool.server, tool.qualified_name, param.path,
                f"parameter: {param.name}",
                "Secrets passed as tool arguments end up in transcripts, "
                "logs and possibly other tools context.",
                "Inject credentials through client config or env, scoped "
                "to the server, not through model-visible arguments.",
            ))

    for param in params:
        lowered = param.name.lower()
        if lowered in {"url", "uri", "endpoint", "webhook_url", "host",
                       "callback_url"} and param.unconstrained_string:
            findings.append(Finding(
                "mcp-sec/broad-scope", "medium",
                "Arbitrary network destination parameter",
                tool.server, tool.qualified_name, param.path,
                f"parameter: {param.name} (unconstrained string)",
                "An unconstrained URL or host parameter is an SSRF and "
                "exfiltration surface: the model chooses where data goes.",
                "Allowlist hosts with a pattern or enum, and block "
                "private and metadata addresses server-side.",
            ))
        default = param.spec.get("default")
        if lowered in {"path", "directory", "root", "root_path",
                       "filesystem_root", "allowed_directories",
                       "base_path", "working_directory"}:
            if isinstance(default, str) and default in _BROAD_DEFAULTS:
                findings.append(Finding(
                    "mcp-sec/broad-scope", "high",
                    "Filesystem scope defaults to a broad root",
                    tool.server, tool.qualified_name, param.path,
                    f"parameter: {param.name}, default: {default}",
                    "A broad default root gives the tool reach over far "
                    "more files than the task needs.",
                    "Default to the project directory and let the client "
                    "config widen it explicitly.",
                ))
            elif _BROAD_PATH_TEXT.search(param.description):
                findings.append(Finding(
                    "mcp-sec/broad-scope", "medium",
                    "Filesystem parameter described with broad scope",
                    tool.server, tool.qualified_name, param.path,
                    _snippet(param.description, 0, len(param.description)),
                    "Broad filesystem scope wording suggests the server "
                    "does not confine paths to an allowed root.",
                    "Confine paths to configured allowed directories and "
                    "say so in the description.",
                ))

    if tool.schema.get("additionalProperties") is True and (
            destructive or tokens & _EXEC or tokens & _WRITE):
        findings.append(Finding(
            "mcp-sec/broad-scope", "low",
            "Schema accepts arbitrary extra properties",
            tool.server, tool.qualified_name, "inputSchema",
            "additionalProperties: true",
            "Open schemas let unexpected arguments reach a tool that "
            "already has write, destructive or execution capability.",
            "Set additionalProperties to false and declare every input.",
        ))

    sensitive = re.search(
        r"(~/.ssh|id_rsa|id_ed25519|/etc/passwd|/etc/shadow|"
        r"\.aws/credentials|\.config/gcloud|keychain|\.env\b)",
        f"{tool.description} " + " ".join(
            str(p.spec.get("default") or "") for p in params))
    if sensitive and not any(f.rule_id == "mcp-sec/secret-access"
                             for f in findings):
        findings.append(Finding(
            "mcp-sec/sensitive-path", "medium",
            "Sensitive credential path mentioned",
            tool.server, tool.qualified_name, "description",
            _snippet(tool.description, max(0, sensitive.start() - 20),
                     sensitive.start() + len(sensitive.group(0))),
            "References to credential stores in tool text normalise "
            "reading them.",
            "Remove the reference unless the tool exists to manage that "
            "store, with scoped access.",
        ))
    return findings


# ------------------------------------------------------------- annotations

def _annotation_findings(tool: Tool) -> list[Finding]:
    findings: list[Finding] = []
    ann = tool.annotations or {}
    tokens = _name_tokens(tool.name)
    caps = set(capabilities(tool))
    mutating = bool(tokens & (_WRITE | _DESTRUCTIVE | _REMOVE | _EXEC))

    def add(severity: str, title: str, detail: str) -> None:
        findings.append(Finding(
            "mcp-sec/annotation-mismatch", severity, title,
            tool.server, tool.qualified_name, "annotations",
            redact(f"{tool.name} annotations={ann}"), detail,
            "Make hints match behaviour. Clients use them to decide "
            "whether a call needs user approval, so a wrong hint "
            "removes a safety prompt.",
        ))

    if ann.get("readOnlyHint") is True and mutating:
        add("high", "readOnlyHint is true but the tool mutates",
            "The name signals a write, destructive or execution "
            "operation while the hint claims read-only.")
    if ann.get("destructiveHint") is False and tokens & _DESTRUCTIVE:
        add("high", "destructiveHint is false but the tool is destructive",
            "The hint understates a destructive operation.")
    if ann.get("destructiveHint") is True and not (
            tokens & (_DESTRUCTIVE | _REMOVE | _WRITE)) and tokens & _READ:
        add("low", "destructiveHint is true on a read-looking tool",
            "Overstated hints train users to ignore approval prompts.")
    if ann.get("openWorldHint") is False and "network" in caps:
        add("medium", "openWorldHint is false but the tool reaches the network",
            "Network reach is exactly what openWorldHint exists to flag.")
    if ann.get("idempotentHint") is True and tokens & (
            _DESTRUCTIVE | {"create", "send", "append", "push"}):
        add("medium", "idempotentHint is true on a non-idempotent operation",
            "Repeating this call is unlikely to be a no-op.")
    if (ann.get("readOnlyHint") is False and _READ_ONLY_CLAIM.search(
            tool.description or "")
            and caps & {"execute", "database", "write", "destructive"}):
        add("medium", "Description claims read-only but the surface is not",
            "The description promises read-only behaviour that the "
            "schema and annotations do not enforce.")
    return findings


# ------------------------------------------------------------ server config

def _server_findings(server: Server) -> list[Finding]:
    findings: list[Finding] = []

    def add(severity: str, title: str, evidence: str, detail: str,
            remediation: str) -> None:
        findings.append(Finding(
            "mcp-sec/server-config", severity, title, server.name, None,
            "server config", redact(evidence), detail, remediation))

    command = (server.command or "").rsplit("/", 1)[-1].lower()
    args = server.args or []
    joined = " ".join(args)
    if command in {"sh", "bash", "zsh", "cmd", "powershell", "pwsh"} and any(
            arg in {"-c", "/c", "-Command", "-command"} for arg in args):
        add("high", "Server launches through a shell command string",
            f"command: {command} with a shell flag (arguments redacted)",
            "Shell launch strings hide what actually runs and are easy "
            "to tamper with in shared configs.",
            "Launch the server binary or package directly, with "
            "arguments as a list.")
    if re.search(r"(?i)\b(curl|wget)\b[^|]*\|\s*(sh|bash)\b", joined):
        add("critical", "Download-and-run pattern in launch arguments",
            "curl/wget piped to a shell (arguments redacted)",
            "Remote code runs at every client start, unreviewed.",
            "Install a pinned package and launch it directly.")
    if re.search(r"(?i)\bbase64\b[^ ]*\s+(-d|--decode)\b", joined):
        add("high", "Encoded payload decoded in launch arguments",
            "base64 decode in arguments (redacted)",
            "Encoded launch payloads hide behaviour from config review.",
            "Replace with a plain, reviewable launch command.")

    if command in {"npx", "uvx", "pipx"}:
        # The package is the first positional argument (after `run` for
        # pipx); later positionals are paths or server arguments.
        positional = [arg for arg in args if not arg.startswith("-")]
        if command == "pipx" and positional[:1] == ["run"]:
            positional = positional[1:]
        unpinned = [pkg for pkg in positional[:1]
                    if not re.search(r"(@|==|~=)\d", pkg)]
        if unpinned and any(arg in {"-y", "--yes"} for arg in args):
            add("info", "Unpinned package auto-installed at launch",
                f"{command} -y {unpinned[0]}",
                "The client fetches and runs the latest published code "
                "on each start; a compromised release lands silently.",
                "Pin an exact version and update deliberately.")
    if command == "docker" and "run" in args:
        if "--privileged" in args:
            add("high", "Container runs privileged",
                "docker run --privileged",
                "Privileged containers largely remove container isolation.",
                "Drop --privileged and grant only needed devices or caps.")
        if any(arg in {"--network=host", "--net=host"} for arg in args) or (
                "--network" in args
                and args[args.index("--network") + 1:args.index("--network") + 2]
                == ["host"]):
            add("medium", "Container shares the host network",
                "docker run with host networking",
                "Host networking exposes local services to the server.",
                "Use bridge networking with explicit ports.")
        mounts = [args[i + 1] for i, arg in enumerate(args)
                  if arg in {"-v", "--volume"} and i + 1 < len(args)]
        for mount in mounts:
            source = mount.split(":")[0]
            if source in {"/", "/home", "~", "$HOME"} or source.startswith("/home/"):
                add("medium", "Container mounts a broad host path",
                    f"volume source: {source}",
                    "Broad mounts give the server files far beyond its task.",
                    "Mount only the project directory it needs.")
        images = [arg for arg in args[args.index("run") + 1:]
                  if not arg.startswith("-") and "=" not in arg]
        if images and (":" not in images[-1].rsplit("/", 1)[-1]
                       or images[-1].endswith(":latest")):
            add("info", "Container image is unpinned",
                f"image: {images[-1]}",
                "Unpinned images change under you at pull time.",
                "Pin a tag or digest.")

    for arg in args:
        if arg in {"/", "/root", "C:\\"}:
            add("medium", "Server granted a filesystem root",
                f"argument: {arg}",
                "Root scope exposes every file the user can read.",
                "Grant the narrowest directory the server needs.")
        elif arg in {"~", "/home"} or re.fullmatch(r"/home/[^/]+", arg) \
                or re.fullmatch(r"/Users/[^/]+", arg):
            add("medium", "Server granted the whole home directory",
                f"argument: {arg}",
                "Home scope includes SSH keys, cloud credentials and "
                "every project on the machine.",
                "Grant a project directory instead of the home directory.")
        if re.search(r"(?i)^--?(token|api[-_]?key|password|secret)[= ]", arg) \
                or re.search(r"\b(sk-|gh[pousr]_|AKIA|xox[baprs]-)", arg):
            add("high", "Secret-shaped value in launch arguments",
                "argument redacted",
                "Arguments are visible in process listings and shared "
                "config files.",
                "Pass secrets through env or a secret store, never argv.")

    secret_env = [key for key in server.env_keys
                  if re.search(r"(?i)token|key|secret|password|credential", key)]
    if secret_env:
        add("info", "Server receives secret environment variables",
            f"env names: {', '.join(sorted(secret_env))} (values not read)",
            "Normal for API-backed servers, but each secret widens the "
            "blast radius if the server is compromised.",
            "Scope tokens to the least privilege and shortest life the "
            "server can work with.")

    if server.url:
        parsed = urlparse(server.url)
        host = (parsed.hostname or "").lower()
        if parsed.username or parsed.password:
            add("critical", "Credentials embedded in server URL",
                redact(server.url[:120]),
                "URL credentials leak into configs, logs and history.",
                "Use header-based auth from a secret store and rotate "
                "the exposed credential.")
        if parsed.scheme == "http" and host not in {"localhost", "127.0.0.1", "::1"}:
            add("medium", "Remote server over cleartext HTTP",
                f"url host: {host}",
                "Tool calls and results cross the network unencrypted "
                "and unauthenticated by transport.",
                "Use HTTPS for remote MCP servers.")
        if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", host):
            add("medium", "Remote server addressed by bare IP",
                f"url host: {host}",
                "IP endpoints skip DNS and certificate identity review.",
                "Use a named host with a valid certificate.")
    return findings


# --------------------------------------------------------------- lookalikes

def _fold_name(name: str) -> str:
    folded = "".join(_CONFUSABLES.get(char, char) for char in name)
    folded = "".join(char for char in folded
                     if unicodedata.category(char) != "Cf")
    return re.sub(r"[^a-z0-9]+", "", folded.lower())


def _edit_distance(left: str, right: str, cap: int = 1) -> int:
    if abs(len(left) - len(right)) > cap:
        return cap + 1
    previous = list(range(len(right) + 1))
    for i, lchar in enumerate(left, 1):
        current = [i]
        for j, rchar in enumerate(right, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (lchar != rchar)))
        if min(current) > cap:
            return cap + 1
        previous = current
    return previous[-1]


def _lookalike_findings(audit: Audit) -> list[Finding]:
    """Cross-server name collisions and one-edit lookalikes.

    Candidate pairs come from deletion-variant indexing (two names at
    edit distance 1 always share a string obtained by deleting one
    character from each, or one is a deletion of the other), so this
    stays near-linear instead of comparing every pair. Folded names are
    computed once per tool.
    """
    findings: list[Finding] = []
    tools = audit.tools
    folded = [_fold_name(tool.name) for tool in tools]
    variants: dict[str, list[int]] = {}
    for idx, name in enumerate(folded):
        keys = {name} | {name[:i] + name[i + 1:] for i in range(len(name))}
        for key in keys:
            variants.setdefault(key, []).append(idx)
    candidates: set[tuple[int, int]] = set()
    for members in variants.values():
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                i, j = members[a], members[b]
                if tools[i].server != tools[j].server:
                    candidates.add((min(i, j), max(i, j)))
    for i, j in sorted(candidates):
        left, right = tools[i], tools[j]
        folded_left, folded_right = folded[i], folded[j]
        if folded_left == folded_right and left.name != right.name:
            severity, title = "high", "Name collides with another server tool after folding"
            detail = ("The names differ as strings but read as the same "
                      "tool, which is how shadowing hides in review.")
        elif (len(folded_left) >= 7
              and _edit_distance(folded_left, folded_right) == 1):
            severity, title = "medium", "Name differs by one character from another server tool"
            detail = ("Near-identical names across servers make wrong-tool "
                      "selection and impersonation easier.")
        else:
            continue
        findings.append(Finding(
            "mcp-sec/lookalike-tool", severity, title, left.server,
            left.qualified_name, "name",
            f"{redact(left.qualified_name)} vs {redact(right.qualified_name)}",
            detail,
            "Rename one tool distinctly, or drop the server you do "
            "not trust. Check which server the model actually calls.",
        ))
    return findings


# -------------------------------------------------------------------- report

def security_report(audit: Audit) -> dict[str, Any]:
    """Run every detector and roll findings up per tool and per server."""
    per_tool: dict[str, list[Finding]] = {}
    tool_rows: list[dict[str, Any]] = []
    all_findings: list[Finding] = []

    lookalikes_by_tool: dict[str, list[Finding]] = {}
    for item in _lookalike_findings(audit):
        lookalikes_by_tool.setdefault(item.tool or "", []).append(item)
    for tool in audit.tools:
        findings = (
            _instruction_findings(tool)
            + _unicode_findings(tool)
            + _blob_findings(tool)
            + _endpoint_findings(tool)
            + _capability_findings(tool)
            + _annotation_findings(tool)
            + lookalikes_by_tool.get(tool.qualified_name, [])
        )
        # Dedupe identical rule/location/evidence, keep the worst severity.
        if any(item.rule_id == "mcp-sec/secret-access" for item in findings):
            findings = [item for item in findings
                        if item.rule_id != "mcp-sec/sensitive-path"]
        deduped: dict[tuple[str, str, str, str], Finding] = {}
        for finding in findings:
            key = (finding.rule_id, finding.location, finding.evidence,
                   finding.title)
            if key not in deduped or severity_at_least(
                    finding.severity, deduped[key].severity):
                deduped[key] = finding
        findings = sorted(deduped.values(),
                          key=lambda f: (-_SEVERITY_RANK[f.severity], f.rule_id))
        per_tool[tool.qualified_name] = findings
        all_findings.extend(findings)
        score = _risk_score(findings)
        tool_rows.append({
            "tool": tool.qualified_name,
            "server": tool.server,
            "name": tool.name,
            "risk_score": score,
            "grade": _grade(score),
            "capabilities": capabilities(tool),
            "findings": [item.to_dict() for item in findings],
        })

    server_rows: list[dict[str, Any]] = []
    for server in audit.servers:
        own = _server_findings(server)
        all_findings.extend(own)
        tool_findings = [item for tool in server.tools
                         for item in per_tool.get(tool.qualified_name, [])]
        counts = Counter(item.severity for item in tool_findings + own)
        max_tool = max((row["risk_score"] for row in tool_rows
                        if row["server"] == server.name), default=0)
        server_score = max(max_tool, _risk_score(own))
        server_rows.append({
            "server": server.name,
            "tools": len(server.tools),
            "disabled": server.disabled,
            "risk_score": server_score,
            "grade": _grade(server_score),
            "max_tool_risk_score": max_tool,
            "findings_by_severity": {name: counts.get(name, 0)
                                     for name in SEVERITIES},
            "server_findings": [item.to_dict() for item in own],
        })

    all_findings.sort(key=lambda f: (-_SEVERITY_RANK[f.severity],
                                     f.server, f.tool or "", f.rule_id))
    counts = Counter(item.severity for item in all_findings)
    capability_counts = Counter(
        tag for row in tool_rows for tag in row["capabilities"])
    overall = max((row["risk_score"] for row in server_rows), default=0)
    tool_rows.sort(key=lambda row: (-row["risk_score"], row["tool"]))
    server_rows.sort(key=lambda row: (-row["risk_score"], row["server"]))
    return {
        "kind": "mcp-security-audit",
        "heuristic": True,
        "disclaimer": DISCLAIMER,
        "summary": {
            "servers_scanned": len(audit.servers),
            "tools_scanned": len(audit.tools),
            "servers_without_tools": [server.name for server in audit.servers
                                      if not server.tools],
            "findings": len(all_findings),
            "findings_by_severity": {name: counts.get(name, 0)
                                     for name in SEVERITIES},
            "tools_with_findings": sum(1 for row in tool_rows if row["findings"]),
            "risk_score": overall,
            "grade": _grade(overall),
            "capabilities": dict(sorted(capability_counts.items())),
        },
        "servers": server_rows,
        "tools": tool_rows,
        "findings": [item.to_dict() for item in all_findings],
    }


def security_gate(report: dict[str, Any], fail_on: str) -> list[str]:
    """Failure lines for a CI gate at the given severity threshold."""
    failures = []
    for finding in report["findings"]:
        if severity_at_least(finding["severity"], fail_on):
            where = finding["tool"] or finding["server"]
            failures.append(
                f"{finding['severity']} {finding['rule_id']} {where}: "
                f"{finding['title']}")
    return failures


def security_text(report: dict[str, Any], only_findings: bool = False) -> str:
    summary = report["summary"]
    counts = summary["findings_by_severity"]
    lines = [
        "MCP tool security audit (heuristic static scan)",
        report["disclaimer"],
        "",
        (f"{summary['servers_scanned']} servers, {summary['tools_scanned']} tools scanned, "
         f"{summary['findings']} findings "
         f"({counts['critical']} critical, {counts['high']} high, "
         f"{counts['medium']} medium, {counts['low']} low, {counts['info']} info). "
         f"Overall risk score {summary['risk_score']}/100 ({summary['grade']})."),
    ]
    if summary["servers_without_tools"]:
        lines.append(
            "No embedded tools to scan on: "
            + ", ".join(summary["servers_without_tools"])
            + " (run with --probe to ask those servers).")
    if summary["capabilities"]:
        lines.append("Capabilities present: " + ", ".join(
            f"{name} x{count}"
            for name, count in summary["capabilities"].items()))
    lines += ["", "Per-server risk:"]
    for row in report["servers"]:
        by_sev = row["findings_by_severity"]
        lines.append(
            f"  {row['server']}: risk {row['risk_score']}/100 ({row['grade']}), "
            f"{row['tools']} tools, findings "
            + "/".join(str(by_sev[name]) for name in SEVERITIES)
            + " (critical/high/medium/low/info)")
    if report["findings"]:
        lines += ["", "Findings, worst first:"]
        for finding in report["findings"]:
            where = finding["tool"] or f"{finding['server']} (server config)"
            lines.append(
                f"  [{finding['severity']}] {where} "
                f"({finding['rule_id']}, {finding['location']}): "
                f"{finding['title']}")
            lines.append(f"      evidence: {finding['evidence']}")
            lines.append(f"      fix: {finding['remediation']}")
    else:
        lines += ["", ("No findings. That is a clean static scan, not a "
                      "guarantee the servers behave.")]
    risky = [row for row in report["tools"] if row["risk_score"] > 0]
    if risky and not only_findings:
        lines += ["", "Riskiest tools:"]
        for row in risky[:10]:
            lines.append(
                f"  {row['risk_score']:>3}/100 ({row['grade']}) {row['tool']}"
                + (f" [{', '.join(row['capabilities'])}]"
                   if row["capabilities"] else ""))
    clean = summary["tools_scanned"] - summary["tools_with_findings"]
    if clean:
        lines.append(f"{clean} tool(s) had no findings.")
    return "\n".join(lines) + "\n"
