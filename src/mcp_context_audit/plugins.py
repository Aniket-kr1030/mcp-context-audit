"""Plugin API: custom audit rules without forking the tool.

A plugin is any object (or plain function) that inspects an analysed
:class:`~mcp_context_audit.core.Audit` and returns findings. Findings use
the same shape as the built-in security scan, so they flow into text,
JSON, SARIF and policy evaluation unchanged.

Write one in a few lines::

    from mcp_context_audit.plugins import plugin, finding

    @plugin(name="no-shell", version="1.0")
    def no_shell(audit):
        for tool in audit.tools:
            if "shell" in tool.name:
                yield finding("acme/no-shell", "high", "Shell tool present",
                              tool, evidence=tool.name,
                              remediation="Remove it or gate it behind approval.")

Load plugins explicitly, never implicitly from config files::

    mcp-context-audit audit config.json --plugin acme_rules:no_shell
    mcp-context-audit audit config.json --plugin ./my_rules.py
    mcp-context-audit audit config.json --entry-point-plugins

Installed packages can register the ``mcp_context_audit.plugins`` entry
point group; those load only with ``--entry-point-plugins``, because
loading third-party code should always be an explicit choice. A plugin
that raises is reported as an error finding for that plugin, never a
crash of the whole audit, and its findings are labelled with the plugin
name so provenance is never ambiguous.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import inspect
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core import Audit, AuditError, Tool
from .security import SEVERITIES

ENTRY_POINT_GROUP = "mcp_context_audit.plugins"


@dataclass
class Plugin:
    """A named audit rule set. ``check`` returns finding dicts."""

    name: str
    check: Callable[[Audit], Iterable[dict[str, Any]]]
    version: str = "0"
    description: str = ""

    def run(self, audit: Audit) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        try:
            produced = self.check(audit)
            for item in produced or []:
                findings.append(_normalise(self, item))
        except Exception as exc:  # noqa: BLE001 - a broken plugin must not kill the audit
            findings.append({
                "rule_id": "plugin/error",
                "severity": "medium",
                "title": f"Plugin {self.name!r} raised {type(exc).__name__}",
                "server": "",
                "tool": None,
                "location": "plugin",
                "evidence": str(exc)[:200],
                "detail": "The plugin failed; its rules did not run. "
                          "Other findings are unaffected.",
                "remediation": "Fix or remove the plugin and re-run.",
                "plugin": self.name,
            })
        return findings


def plugin(name: str, version: str = "0", description: str = ""):
    """Decorator turning ``check(audit) -> findings`` into a Plugin."""
    def wrap(func: Callable[[Audit], Iterable[dict[str, Any]]]) -> Plugin:
        return Plugin(name=name, check=func, version=version,
                      description=description or (func.__doc__ or "").strip())
    return wrap


def finding(rule_id: str, severity: str, title: str,
            tool: Tool | None = None, *, server: str = "",
            location: str = "description", evidence: str = "",
            detail: str = "", remediation: str = "") -> dict[str, Any]:
    """Build a finding dict in the built-in security scan shape."""
    if severity not in SEVERITIES:
        raise AuditError(
            f"severity must be one of {', '.join(SEVERITIES)}, got {severity!r}")
    return {
        "rule_id": rule_id,
        "severity": severity,
        "title": title,
        "server": tool.server if tool is not None else server,
        "tool": tool.qualified_name if tool is not None else None,
        "location": location,
        "evidence": evidence,
        "detail": detail,
        "remediation": remediation,
    }


def _normalise(owner: Plugin, item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise AuditError(
            f"plugin {owner.name!r} yielded a non-dict finding: {type(item).__name__}")
    severity = str(item.get("severity") or "info").lower()
    if severity not in SEVERITIES:
        severity = "info"
    return {
        "rule_id": str(item.get("rule_id") or f"{owner.name}/finding"),
        "severity": severity,
        "title": str(item.get("title") or "Plugin finding"),
        "server": str(item.get("server") or ""),
        "tool": item.get("tool"),
        "location": str(item.get("location") or "plugin"),
        "evidence": str(item.get("evidence") or "")[:300],
        "detail": str(item.get("detail") or ""),
        "remediation": str(item.get("remediation") or ""),
        "plugin": owner.name,
    }


def _coerce(obj: Any, fallback_name: str) -> Plugin:
    if isinstance(obj, Plugin):
        return obj
    if callable(obj):
        return Plugin(name=getattr(obj, "__name__", fallback_name), check=obj,
                      description=(inspect.getdoc(obj) or "").strip())
    raise AuditError(f"Plugin {fallback_name!r} is not a Plugin or callable.")


def load_plugin(spec: str) -> Plugin:
    """Load ``module:attribute``, ``module`` (its ``PLUGIN``/``plugin``),
    or a ``.py`` file path (its ``PLUGIN`` or every ``@plugin`` in it is
    not guessed: a file must expose ``PLUGIN`` or ``PLUGINS``)."""
    if spec.endswith(".py") or "/" in spec and ":" not in spec:
        path = Path(spec)
        if not path.is_file():
            raise AuditError(f"Plugin file not found: {spec}")
        module_name = f"_mcp_audit_plugin_{path.stem}"
        module_spec = importlib.util.spec_from_file_location(module_name, path)
        if module_spec is None or module_spec.loader is None:
            raise AuditError(f"Cannot load plugin file: {spec}")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_name] = module
        try:
            module_spec.loader.exec_module(module)
        except Exception as exc:
            raise AuditError(f"Plugin file {spec} failed to load: {exc}") from exc
        return _from_module(module, spec)
    module_name, _, attr = spec.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise AuditError(f"Cannot import plugin module {module_name!r}: {exc}") from exc
    if attr:
        if not hasattr(module, attr):
            raise AuditError(f"Plugin module {module_name!r} has no {attr!r}.")
        return _coerce(getattr(module, attr), spec)
    return _from_module(module, spec)


def _from_module(module: Any, spec: str) -> Plugin:
    for attr in ("PLUGIN", "plugin"):
        obj = getattr(module, attr, None)
        if isinstance(obj, Plugin):
            return obj
    raise AuditError(
        f"Plugin {spec!r} must expose PLUGIN (a Plugin) or be given as "
        "module:attribute.")


def load_plugins(specs: Iterable[str] | None = None,
                 entry_points: bool = False) -> list[Plugin]:
    """Load explicit plugin specs, plus entry-point plugins if asked."""
    loaded = [load_plugin(spec) for spec in specs or []]
    if entry_points:
        for entry in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
            try:
                loaded.append(_coerce(entry.load(), entry.name))
            except Exception as exc:
                raise AuditError(
                    f"Entry-point plugin {entry.name!r} failed to load: {exc}"
                ) from exc
    seen: dict[str, Plugin] = {}
    for item in loaded:  # later spec wins on a name clash, deterministically
        seen[item.name] = item
    return list(seen.values())


@dataclass
class PluginResult:
    plugins: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"plugins": self.plugins, "findings": self.findings}


def run_plugins(audit: Audit, plugins: Iterable[Plugin]) -> dict[str, Any]:
    """Run plugins over an audit; findings sorted worst first."""
    from .security import _SEVERITY_RANK  # local: avoids a cycle at import

    result = PluginResult()
    for item in plugins:
        findings = item.run(audit)
        result.plugins.append({
            "name": item.name, "version": item.version,
            "description": item.description, "findings": len(findings),
        })
        result.findings.extend(findings)
    result.findings.sort(
        key=lambda f: (-_SEVERITY_RANK[f["severity"]], f["rule_id"],
                       f["tool"] or ""))
    return result.to_dict()


def plugin_text(result: dict[str, Any]) -> str:
    if not result["plugins"]:
        return ""
    names = ", ".join(f"{p['name']} ({p['findings']})"
                      for p in result["plugins"])
    lines = [f"Plugin findings: {names}"]
    for item in result["findings"]:
        where = item["tool"] or item["server"] or "config"
        lines.append(f"  [{item['severity']}] {where} "
                     f"({item['rule_id']}, via {item['plugin']}): {item['title']}")
        if item["evidence"]:
            lines.append(f"      evidence: {item['evidence']}")
        if item["remediation"]:
            lines.append(f"      fix: {item['remediation']}")
    if not result["findings"]:
        lines.append("  no plugin findings.")
    return "\n".join(lines) + "\n"
