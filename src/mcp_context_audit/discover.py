"""Find MCP configs where VS Code, Cursor and Claude actually put them.

Discovery only lists candidate paths and whether they exist. Reading a
config happens through the normal loader, and env/header values inside a
config are never printed by discovery.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def candidate_paths(
    home: Path | None = None,
    cwd: Path | None = None,
    platform: str | None = None,
    environ: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Known MCP config locations, workspace first, deduplicated."""
    home = Path(home) if home is not None else Path.home()
    cwd = Path(cwd) if cwd is not None else Path.cwd()
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ

    candidates: list[tuple[str, Path, str]] = [
        ("vscode-workspace", cwd / ".vscode" / "mcp.json", "VS Code workspace"),
        ("cursor-workspace", cwd / ".cursor" / "mcp.json", "Cursor workspace"),
        ("project-root", cwd / "mcp.json", "project root"),
        ("project-dotfile", cwd / ".mcp.json", "project root dotfile"),
        ("cursor-user", home / ".cursor" / "mcp.json", "Cursor user"),
    ]
    if platform == "darwin":
        candidates += [
            ("claude-desktop",
             home / "Library" / "Application Support" / "Claude"
             / "claude_desktop_config.json", "Claude Desktop"),
            ("vscode-user",
             home / "Library" / "Application Support" / "Code" / "User" / "mcp.json",
             "VS Code user"),
            ("vscode-insiders-user",
             home / "Library" / "Application Support" / "Code - Insiders"
             / "User" / "mcp.json", "VS Code Insiders user"),
            ("claude-code-user", home / ".claude.json", "Claude Code user"),
        ]
    elif platform.startswith("win"):
        appdata = Path(environ.get("APPDATA") or home / "AppData" / "Roaming")
        candidates += [
            ("claude-desktop", appdata / "Claude" / "claude_desktop_config.json",
             "Claude Desktop"),
            ("vscode-user", appdata / "Code" / "User" / "mcp.json", "VS Code user"),
            ("vscode-insiders-user",
             appdata / "Code - Insiders" / "User" / "mcp.json",
             "VS Code Insiders user"),
            ("claude-code-user", home / ".claude.json", "Claude Code user"),
        ]
    else:  # linux and friends
        config_home = Path(environ.get("XDG_CONFIG_HOME") or home / ".config")
        candidates += [
            ("claude-desktop",
             config_home / "Claude" / "claude_desktop_config.json", "Claude Desktop"),
            ("vscode-user", config_home / "Code" / "User" / "mcp.json", "VS Code user"),
            ("vscode-insiders-user",
             config_home / "Code - Insiders" / "User" / "mcp.json",
             "VS Code Insiders user"),
            ("claude-code-user", home / ".claude.json", "Claude Code user"),
            ("windsurf-user", home / ".codeium" / "windsurf" / "mcp_config.json",
             "Windsurf user"),
        ]

    seen: set[str] = set()
    results: list[dict[str, Any]] = []
    for kind, path, client in candidates:
        key = str(path)
        try:
            resolved = str(path.resolve())
        except OSError:
            resolved = key
        if resolved in seen:
            continue
        seen.add(resolved)
        exists = path.is_file()
        results.append({
            "kind": kind,
            "client": client,
            "path": key,
            "exists": exists,
            "size_bytes": path.stat().st_size if exists else None,
        })
    return results


def discover_configs(
    home: Path | None = None,
    cwd: Path | None = None,
    platform: str | None = None,
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    candidates = candidate_paths(home=home, cwd=cwd, platform=platform, environ=environ)
    found = [item for item in candidates if item["exists"]]
    return {
        "found": found,
        "checked": candidates,
        "note": (
            "Workspace configs first. Audit everything found with "
            "`mcp-context-audit audit --discover`, or pass paths explicitly. "
            "Discovery never prints config contents or secret values."
        ),
    }
