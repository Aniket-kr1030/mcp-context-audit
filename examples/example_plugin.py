"""Example mcp-context-audit plugin.

Run it with:
    mcp-context-audit audit examples/bloated.json \
        --plugin examples/example_plugin.py

Plugins load only when named explicitly on the command line or via
--entry-point-plugins. Findings use the built-in security shape, so
they flow into JSON, SARIF-adjacent reports and policy evaluation.
"""
from mcp_context_audit.plugins import finding, plugin


@plugin(name="example-rules", version="1.0",
        description="Flag shell-shaped tools and unlabelled deletes.")
def check(audit):
    for tool in audit.tools:
        if "shell" in tool.name or "exec" in tool.name:
            yield finding(
                "example/shell-tool", "high",
                "Shell-shaped tool needs explicit approval", tool,
                evidence=tool.name,
                remediation="Gate it behind user approval or remove it.")
        if tool.name.startswith("delete") and not tool.annotations:
            yield finding(
                "example/unlabelled-delete", "medium",
                "Delete tool has no safety annotations", tool,
                evidence=tool.name,
                remediation="Add destructiveHint so clients prompt first.")


PLUGIN = check
