"""Diff-aware security scan: what did this config change introduce?

A full scan answers "is this stack clean". A pull request needs a
sharper question: "did my change make it worse". ``security_diff``
compares two configs finding by finding and splits the result into
introduced, resolved and persisting, with severity changes called out
separately. Gate CI on introduced findings only, so a team can adopt
the scan on a legacy stack without first fixing every old finding::

    mcp-context-audit diff before.json after.json --security
    mcp-context-audit diff before.json after.json --fail-on-new-severity high

Findings are matched on rule, tool and location, not evidence text, so
rewording a description does not churn the diff. A finding whose
severity rose counts as introduced at its new severity.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .core import Audit
from .security import SEVERITIES, security_report, severity_at_least


def _key(finding: dict[str, Any]) -> tuple[str, str, str, str]:
    return (finding["rule_id"], finding["tool"] or finding["server"],
            finding["location"], finding["title"])


def security_diff(before: Audit, after: Audit,
                  before_report: dict[str, Any] | None = None,
                  after_report: dict[str, Any] | None = None
                  ) -> dict[str, Any]:
    before_report = before_report or security_report(before)
    after_report = after_report or security_report(after)
    old: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for finding in before_report["findings"]:
        key = _key(finding)
        if key not in old or severity_at_least(
                finding["severity"], old[key]["severity"]):
            old[key] = finding
    new: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for finding in after_report["findings"]:
        key = _key(finding)
        if key not in new or severity_at_least(
                finding["severity"], new[key]["severity"]):
            new[key] = finding

    introduced: list[dict[str, Any]] = []
    worsened: list[dict[str, Any]] = []
    persisting: list[dict[str, Any]] = []
    for key, finding in new.items():
        previous = old.get(key)
        if previous is None:
            introduced.append(finding)
        elif severity_at_least(finding["severity"], previous["severity"]) \
                and finding["severity"] != previous["severity"]:
            worsened.append({**finding,
                             "previous_severity": previous["severity"]})
            introduced.append(finding)
        else:
            persisting.append(finding)
    resolved = [finding for key, finding in old.items() if key not in new]

    def sort_key(finding: dict[str, Any]) -> tuple[int, str, str]:
        return (-(len(SEVERITIES) - SEVERITIES.index(finding["severity"])),
                finding["rule_id"], finding["tool"] or finding["server"])

    for group in (introduced, worsened, persisting, resolved):
        group.sort(key=sort_key)

    before_tools = {tool.qualified_name for tool in before.tools}
    after_tools = {tool.qualified_name for tool in after.tools}
    before_servers = {server.name for server in before.servers}
    after_servers = {server.name for server in after.servers}
    introduced_counts = Counter(f["severity"] for f in introduced)
    return {
        "kind": "mcp-security-diff",
        "risk_before": before_report["summary"]["risk_score"],
        "risk_after": after_report["summary"]["risk_score"],
        "risk_delta": (after_report["summary"]["risk_score"]
                       - before_report["summary"]["risk_score"]),
        "findings_before": len(before_report["findings"]),
        "findings_after": len(after_report["findings"]),
        "introduced": introduced,
        "introduced_by_severity": {name: introduced_counts.get(name, 0)
                                   for name in SEVERITIES},
        "worsened": worsened,
        "resolved": resolved,
        "persisting": persisting,
        "new_tools": sorted(after_tools - before_tools),
        "removed_tools": sorted(before_tools - after_tools),
        "new_servers": sorted(after_servers - before_servers),
        "removed_servers": sorted(before_servers - after_servers),
    }


def security_diff_gate(diff: dict[str, Any], fail_on: str) -> list[str]:
    """Failure lines for introduced findings at or above a severity."""
    return [
        f"new {finding['severity']} {finding['rule_id']} "
        f"{finding['tool'] or finding['server']}: {finding['title']}"
        for finding in diff["introduced"]
        if severity_at_least(finding["severity"], fail_on)
    ]


def security_diff_text(diff: dict[str, Any]) -> str:
    lines = [
        (f"Security diff: risk {diff['risk_before']}/100 -> "
         f"{diff['risk_after']}/100 ({diff['risk_delta']:+d}), findings "
         f"{diff['findings_before']} -> {diff['findings_after']}"),
    ]
    if diff["new_servers"]:
        lines.append("  new servers: " + ", ".join(diff["new_servers"]))
    if diff["removed_servers"]:
        lines.append("  removed servers: "
                     + ", ".join(diff["removed_servers"]))
    if diff["new_tools"]:
        lines.append(f"  new tools ({len(diff['new_tools'])}): "
                     + ", ".join(diff["new_tools"][:8]))
    if diff["removed_tools"]:
        lines.append(f"  removed tools ({len(diff['removed_tools'])}): "
                     + ", ".join(diff["removed_tools"][:8]))

    def group(title: str, findings: list[dict[str, Any]]) -> None:
        lines.append(f"{title} ({len(findings)}):")
        for finding in findings:
            where = finding["tool"] or f"{finding['server']} (server config)"
            extra = (f" (was {finding['previous_severity']})"
                     if finding.get("previous_severity") else "")
            lines.append(f"  [{finding['severity']}]{extra} {where} "
                         f"({finding['rule_id']}): {finding['title']}")
            lines.append(f"      evidence: {finding['evidence']}")
            lines.append(f"      fix: {finding['remediation']}")

    group("Introduced by this change", diff["introduced"])
    group("Resolved by this change", diff["resolved"])
    lines.append(f"Persisting findings (not introduced here): "
                 f"{len(diff['persisting'])}")
    if not diff["introduced"]:
        lines.append("No new security findings introduced.")
    return "\n".join(lines) + "\n"
