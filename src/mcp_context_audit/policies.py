"""Policy packs: one named, reviewable bar for a whole team.

A policy is data, not code: token budgets, quality floors, security
severity ceilings, forbidden capabilities, server allow/deny lists and
annotation requirements. Built-in packs cover the common postures;
teams ship their own as JSON and gate CI on it::

    mcp-context-audit policy list
    mcp-context-audit policy check config.json --policy strict
    mcp-context-audit check config.json --policy ./team-policy.json

Every rule reports pass or fail with the measured value, so a failing
gate reads as a list of exact fixes. Unknown keys are rejected: a typo
in a policy must never silently weaken it. Plugin findings count toward
the severity ceiling exactly like built-in findings.
"""
from __future__ import annotations

import fnmatch
import json
from pathlib import Path
from typing import Any

from .core import Audit, AuditError
from .security import SEVERITIES, capabilities, security_report, severity_at_least

CAPABILITIES = ("read", "write", "destructive", "execute", "database",
                "network", "filesystem", "secret-handling")

_KEYS = {
    "name", "description", "max_total_tokens", "max_context_share",
    "context_window", "max_tools", "max_servers", "max_tool_tokens",
    "min_mean_score", "min_tool_score", "fail_on_severity",
    "max_findings", "forbidden_capabilities", "allowed_servers",
    "denied_servers", "require_annotations_for", "require_pinned_launch",
}

BUILTIN_POLICIES: dict[str, dict[str, Any]] = {
    "permissive": {
        "name": "permissive",
        "description": "Solo experimentation: catch only critical poisoning "
                       "and runaway context.",
        "max_total_tokens": 32000,
        "max_context_share": 0.25,
        "context_window": 128000,
        "fail_on_severity": "critical",
    },
    "balanced": {
        "name": "balanced",
        "description": "Default team bar: bounded context, decent "
                       "descriptions, no high security findings.",
        "max_total_tokens": 16000,
        "max_context_share": 0.125,
        "context_window": 128000,
        "max_tools": 80,
        "max_tool_tokens": 1500,
        "min_mean_score": 60,
        "fail_on_severity": "high",
    },
    "strict": {
        "name": "strict",
        "description": "Shared or production agents: tight budget, high "
                       "description quality, medium findings fail.",
        "max_total_tokens": 8000,
        "max_context_share": 0.0625,
        "context_window": 128000,
        "max_tools": 50,
        "max_tool_tokens": 800,
        "min_mean_score": 75,
        "min_tool_score": 40,
        "fail_on_severity": "medium",
        "require_annotations_for": ["destructive", "execute"],
        "require_pinned_launch": True,
    },
    "enterprise": {
        "name": "enterprise",
        "description": "Regulated or customer-facing: strict plus no "
                       "unapproved execution or secret handling.",
        "max_total_tokens": 8000,
        "max_context_share": 0.0625,
        "context_window": 128000,
        "max_tools": 50,
        "max_servers": 12,
        "max_tool_tokens": 800,
        "min_mean_score": 80,
        "min_tool_score": 50,
        "fail_on_severity": "medium",
        "forbidden_capabilities": ["secret-handling"],
        "require_annotations_for": ["destructive", "execute", "write"],
        "require_pinned_launch": True,
    },
}


def validate_policy(policy: Any, source: str = "policy") -> dict[str, Any]:
    if not isinstance(policy, dict):
        raise AuditError(f"{source}: policy must be a JSON object.")
    unknown = sorted(set(policy) - _KEYS)
    if unknown:
        raise AuditError(
            f"{source}: unknown policy key(s): {', '.join(unknown)}. "
            f"Known keys: {', '.join(sorted(_KEYS))}.")
    if not str(policy.get("name") or "").strip():
        raise AuditError(f"{source}: policy needs a name.")
    for key in ("max_total_tokens", "max_tools", "max_servers",
                "max_tool_tokens", "context_window"):
        value = policy.get(key)
        if value is not None and (not isinstance(value, (int, float))
                                  or isinstance(value, bool) or value < 0):
            raise AuditError(f"{source}: {key} must be a non-negative number.")
    share = policy.get("max_context_share")
    if share is not None and not 0 <= share <= 1:
        raise AuditError(f"{source}: max_context_share must be between 0 and 1.")
    for key in ("min_mean_score", "min_tool_score"):
        value = policy.get(key)
        if value is not None and not 0 <= value <= 100:
            raise AuditError(f"{source}: {key} must be between 0 and 100.")
    severity = policy.get("fail_on_severity")
    if severity is not None and severity not in SEVERITIES:
        raise AuditError(
            f"{source}: fail_on_severity must be one of {', '.join(SEVERITIES)}.")
    max_findings = policy.get("max_findings")
    if max_findings is not None:
        if not isinstance(max_findings, dict):
            raise AuditError(f"{source}: max_findings must be an object.")
        for sev, cap in max_findings.items():
            if sev not in SEVERITIES or not isinstance(cap, int) or cap < 0:
                raise AuditError(
                    f"{source}: max_findings keys must be severities with "
                    "non-negative integer caps.")
    for key in ("forbidden_capabilities", "require_annotations_for"):
        values = policy.get(key) or []
        if not isinstance(values, list) or any(
                value not in CAPABILITIES for value in values):
            raise AuditError(
                f"{source}: {key} must list capabilities from "
                f"{', '.join(CAPABILITIES)}.")
    for key in ("allowed_servers", "denied_servers"):
        values = policy.get(key)
        if values is not None and (not isinstance(values, list)
                                   or not all(isinstance(v, str) for v in values)):
            raise AuditError(f"{source}: {key} must be a list of name patterns.")
    return dict(policy)


def load_policy(spec: str) -> dict[str, Any]:
    """A built-in pack name, or a JSON policy file path."""
    if spec in BUILTIN_POLICIES:
        return validate_policy(BUILTIN_POLICIES[spec], source=f"policy {spec}")
    path = Path(spec)
    if not path.is_file():
        raise AuditError(
            f"Unknown policy {spec!r}. Built-in packs: "
            f"{', '.join(sorted(BUILTIN_POLICIES))}, or pass a JSON file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AuditError(f"{spec} is not valid JSON: line {exc.lineno}") from exc
    return validate_policy(data, source=spec)


def _rule(rule: str, passed: bool, measured: Any, limit: Any,
          detail: str) -> dict[str, Any]:
    return {"rule": rule, "passed": passed, "measured": measured,
            "limit": limit, "detail": detail}


def evaluate_policy(audit: Audit, policy: dict[str, Any],
                    security: dict[str, Any] | None = None,
                    plugin_findings: list[dict[str, Any]] | None = None
                    ) -> dict[str, Any]:
    """Evaluate every rule in a policy against an analysed audit."""
    policy = validate_policy(policy)
    if security is None:
        security = security_report(audit)
    findings = list(security["findings"]) + list(plugin_findings or [])
    rules: list[dict[str, Any]] = []
    total = audit.total_tokens
    tools = audit.tools

    def cap(rule: str, key: str, measured: float, fmt: str = "{:,}") -> None:
        limit = policy.get(key)
        if limit is not None:
            rules.append(_rule(rule, measured <= limit, measured, limit,
                               f"{fmt.format(measured)} vs limit "
                               f"{fmt.format(limit)}"))

    cap("max_total_tokens", "max_total_tokens", total)
    cap("max_tools", "max_tools", len(tools))
    cap("max_servers", "max_servers", len(audit.servers))
    largest = max((tool.tokens for tool in tools), default=0)
    cap("max_tool_tokens", "max_tool_tokens", largest)
    share_limit = policy.get("max_context_share")
    if share_limit is not None:
        window = policy.get("context_window") or 128000
        share = total / window if window else 0.0
        rules.append(_rule(
            "max_context_share", share <= share_limit, round(share, 4),
            share_limit,
            f"{share:.1%} of a {window:,} token window vs limit "
            f"{share_limit:.1%}"))
    mean_score = (round(sum(t.score for t in tools) / len(tools), 1)
                  if tools else 0.0)
    if policy.get("min_mean_score") is not None:
        rules.append(_rule(
            "min_mean_score", mean_score >= policy["min_mean_score"],
            mean_score, policy["min_mean_score"],
            f"mean description score {mean_score} vs floor "
            f"{policy['min_mean_score']}"))
    if policy.get("min_tool_score") is not None:
        worst = min(tools, key=lambda t: t.score, default=None)
        measured = worst.score if worst else 100
        rules.append(_rule(
            "min_tool_score", measured >= policy["min_tool_score"],
            measured, policy["min_tool_score"],
            f"worst tool {worst.qualified_name if worst else 'none'} "
            f"scores {measured} vs floor {policy['min_tool_score']}"))
    threshold = policy.get("fail_on_severity")
    if threshold:
        offending = [f for f in findings
                     if severity_at_least(f["severity"], threshold)]
        rules.append(_rule(
            "fail_on_severity", not offending, len(offending), 0,
            f"{len(offending)} finding(s) at or above {threshold}"
            + (": " + "; ".join(
                f"{f['severity']} {f['rule_id']} {f['tool'] or f['server']}"
                for f in offending[:5]) if offending else "")))
    for severity, limit in sorted((policy.get("max_findings") or {}).items()):
        count = sum(1 for f in findings if f["severity"] == severity)
        rules.append(_rule(
            f"max_findings.{severity}", count <= limit, count, limit,
            f"{count} {severity} finding(s) vs cap {limit}"))
    forbidden = policy.get("forbidden_capabilities") or []
    if forbidden:
        offenders = sorted({
            tool.qualified_name for tool in tools
            if set(capabilities(tool)) & set(forbidden)})
        rules.append(_rule(
            "forbidden_capabilities", not offenders, len(offenders), 0,
            f"capabilities {', '.join(forbidden)} present on: "
            + (", ".join(offenders[:8]) if offenders else "none")))
    allowed = policy.get("allowed_servers")
    if allowed is not None:
        outside = sorted(server.name for server in audit.servers
                         if not any(fnmatch.fnmatch(server.name, pattern)
                                    for pattern in allowed))
        rules.append(_rule(
            "allowed_servers", not outside, len(outside), 0,
            "servers outside the allowlist: "
            + (", ".join(outside) if outside else "none")))
    denied = policy.get("denied_servers") or []
    if denied:
        inside = sorted(server.name for server in audit.servers
                        if any(fnmatch.fnmatch(server.name, pattern)
                               for pattern in denied))
        rules.append(_rule(
            "denied_servers", not inside, len(inside), 0,
            "denied servers present: "
            + (", ".join(inside) if inside else "none")))
    annotate_for = policy.get("require_annotations_for") or []
    if annotate_for:
        missing = sorted({
            tool.qualified_name for tool in tools
            if set(capabilities(tool)) & set(annotate_for)
            and not tool.annotations})
        rules.append(_rule(
            "require_annotations_for", not missing, len(missing), 0,
            f"tools with {', '.join(annotate_for)} capability and no "
            "safety annotations: "
            + (", ".join(missing[:8]) if missing else "none")))
    if policy.get("require_pinned_launch"):
        unpinned = [f for f in findings
                    if f["rule_id"] == "mcp-sec/server-config"
                    and any(marker in f["title"].lower() for marker in
                            ("unpinned", "download-and-run", "shell command"))]
        rules.append(_rule(
            "require_pinned_launch", not unpinned, len(unpinned), 0,
            f"{len(unpinned)} unpinned or download-and-run launch "
            "finding(s)"))
    passed = all(rule["passed"] for rule in rules)
    return {
        "policy": policy["name"],
        "description": policy.get("description", ""),
        "passed": passed,
        "rules": rules,
        "failures": [rule["rule"] for rule in rules if not rule["passed"]],
    }


def policy_text(result: dict[str, Any]) -> str:
    verdict = "PASS" if result["passed"] else "FAIL"
    lines = [f"Policy {result['policy']}: {verdict}"]
    if result["description"]:
        lines.append(f"  {result['description']}")
    for rule in result["rules"]:
        mark = "ok  " if rule["passed"] else "FAIL"
        lines.append(f"  [{mark}] {rule['rule']}: {rule['detail']}")
    return "\n".join(lines) + "\n"
