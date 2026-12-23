"""SARIF 2.1.0 output for GitHub code scanning and other SARIF consumers.

Tool definitions rarely have a meaningful line number inside a config, so
results point at the config artifact and carry the tool as a logical
location. That is honest SARIF: the file is where the fix happens.
"""
from __future__ import annotations

import hashlib
from typing import Any

from .analysis import GateResult
from .core import Audit
from .security import RULES as _SECURITY_RULES

_RULES = [
    {
        "id": "mcp/tool-quality",
        "name": "ToolDescriptionQuality",
        "shortDescription": {"text": "MCP tool description quality flag"},
        "fullDescription": {
            "text": "A tool description or schema property is likely to hurt "
                    "model tool selection: missing guidance, vague wording, "
                    "or undescribed parameters."
        },
        "defaultConfiguration": {"level": "warning"},
        "properties": {"tags": ["mcp", "agents", "context"]},
    },
    {
        "id": "mcp/confusable-tools",
        "name": "ConfusableTools",
        "shortDescription": {"text": "Two MCP tools are likely to be confused"},
        "fullDescription": {
            "text": "Identical names or heavily overlapping descriptions "
                    "make wrong-tool selection likely."
        },
        "defaultConfiguration": {"level": "warning"},
        "properties": {"tags": ["mcp", "agents", "context"]},
    },
    {
        "id": "mcp/budget-gate",
        "name": "ToolContextBudget",
        "shortDescription": {"text": "MCP tool context exceeds its budget"},
        "fullDescription": {
            "text": "Total tool context, tool count, quality floor or "
                    "context-window share crossed the configured limit."
        },
        "defaultConfiguration": {"level": "error"},
        "properties": {"tags": ["mcp", "agents", "context", "ci"]},
    },
    {
        "id": "mcp/large-tool",
        "name": "LargeToolDefinition",
        "shortDescription": {"text": "Single MCP tool definition is unusually large"},
        "fullDescription": {
            "text": "One tool definition costs far more tokens than the "
                    "median tool in the same audit."
        },
        "defaultConfiguration": {"level": "note"},
        "properties": {"tags": ["mcp", "agents", "context"]},
    },
]


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:32]


def _result(
    rule_id: str,
    level: str,
    message: str,
    artifact_uri: str,
    logical_name: str | None = None,
) -> dict[str, Any]:
    location: dict[str, Any] = {
        "physicalLocation": {"artifactLocation": {"uri": artifact_uri}},
    }
    if logical_name:
        location["logicalLocations"] = [
            {"name": logical_name, "kind": "function", "fullyQualifiedName": logical_name}
        ]
    return {
        "ruleId": rule_id,
        "level": level,
        "message": {"text": message},
        "locations": [location],
        "partialFingerprints": {
            "mcpContextAudit/v1": _fingerprint(rule_id, logical_name or "", message),
        },
    }


_SECURITY_LEVELS = {"critical": "error", "high": "error", "medium": "warning",
                    "low": "note", "info": "note"}


def _security_rules(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rules = []
    for rule_id in sorted({item["rule_id"] for item in findings}):
        meta = _SECURITY_RULES.get(rule_id, {})
        rules.append({
            "id": rule_id,
            "name": meta.get("name", rule_id),
            "shortDescription": {"text": meta.get("short", rule_id)},
            "fullDescription": {"text": meta.get("full", rule_id)},
            "help": {"text": "Heuristic static scan finding. Review the "
                             "evidence and remediation in the result "
                             "message; this is not proof of malice."},
            "defaultConfiguration": {"level": "warning"},
            "properties": {"tags": ["mcp", "agents", "security"]},
        })
    return rules


def sarif_report(
    audit: Audit,
    overlaps: list[dict[str, Any]] | None = None,
    gate: GateResult | None = None,
    version: str = "0.5.0",
    large_tool_multiplier: float = 4.0,
    security: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a SARIF log. ``audit.source`` may name several files; the
    first is used as the artifact URI, or ``mcp.json`` when unknown."""
    source = (audit.source or "mcp.json").split(",")[0].strip() or "mcp.json"
    results: list[dict[str, Any]] = []

    for tool in audit.tools:
        for flag in tool.flags:
            results.append(_result(
                "mcp/tool-quality",
                "error" if tool.score < 40 else "warning",
                f"{tool.qualified_name} (score {tool.score}, {tool.tokens} tokens): {flag}",
                source,
                tool.qualified_name,
            ))

    for overlap in overlaps or []:
        pair = " vs ".join(overlap["tools"])
        suffix = (
            f" Dropping {overlap['suggested_drop']} saves "
            f"{overlap['tokens_saved_if_dropped']} tokens."
            if overlap.get("suggested_drop") else " Sharpen the descriptions."
        )
        results.append(_result(
            "mcp/confusable-tools", "warning",
            f"{pair}: {'; '.join(overlap['reasons'])}.{suffix}",
            source, overlap["tools"][0],
        ))

    if gate is not None:
        for failure in gate.failures:
            results.append(_result("mcp/budget-gate", "error", failure, source))
        for warning in gate.warnings:
            results.append(_result("mcp/budget-gate", "note", warning, source))

    tokens = sorted(tool.tokens for tool in audit.tools)
    if len(tokens) >= 4:
        median = tokens[len(tokens) // 2] or 1
        for tool in audit.tools:
            if tool.tokens >= large_tool_multiplier * median and tool.tokens >= 200:
                results.append(_result(
                    "mcp/large-tool", "note",
                    f"{tool.qualified_name} costs {tool.tokens} tokens, "
                    f"{tool.tokens / median:.1f}x the median tool ({median}).",
                    source, tool.qualified_name,
                ))

    security_findings = (security or {}).get("findings") or []
    for finding in security_findings:
        where = finding["tool"] or finding["server"]
        result = _result(
            finding["rule_id"],
            _SECURITY_LEVELS[finding["severity"]],
            (f"[{finding['severity']}] {where} ({finding['location']}): "
             f"{finding['title']}. Evidence: {finding['evidence']} "
             f"Fix: {finding['remediation']}"),
            source,
            finding["tool"],
        )
        result["properties"] = {
            "severity": finding["severity"],
            "server": finding["server"],
            "location": finding["location"],
        }
        results.append(result)

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "mcp-context-audit",
                        "version": version,
                        "informationUri": "https://github.com/Aniket-kr1030/mcp-context-audit",
                        "rules": _RULES + _security_rules(security_findings),
                    }
                },
                "results": results,
                "properties": {
                    "totalTokens": audit.total_tokens,
                    "tools": audit.tool_count,
                    "servers": len(audit.servers),
                    "tokenizer": audit.tokenizer,
                },
            }
        ],
    }
