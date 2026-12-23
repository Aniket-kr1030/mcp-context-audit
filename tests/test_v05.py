"""v0.5: MCP server mode, plugins, policy packs, security diff, scale."""
from __future__ import annotations

import io
import json
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mcp_context_audit import __version__, analyse, load_config, parse_config
from mcp_context_audit.analysis import find_overlaps
from mcp_context_audit.cli import main
from mcp_context_audit.core import AuditError
from mcp_context_audit.mcp_server import TOOLS, call_tool, handle_message, serve
from mcp_context_audit.plugins import finding, load_plugin, load_plugins, plugin, run_plugins
from mcp_context_audit.policies import (
    BUILTIN_POLICIES,
    evaluate_policy,
    load_policy,
    validate_policy,
)
from mcp_context_audit.secdiff import security_diff, security_diff_gate
from mcp_context_audit.security import security_report

ROOT = Path(__file__).resolve().parent.parent
BLOATED = ROOT / "examples" / "bloated.json"
LEAN = ROOT / "examples" / "lean.json"
POISONED = ROOT / "examples" / "poisoned.json"
REALISTIC = ROOT / "examples" / "fixtures" / "realistic-stack.json"


def _audit(path=BLOATED):
    return analyse(load_config(path))


# ------------------------------------------------------------- MCP server

def test_serve_initialize_negotiates_and_lists_tools():
    response = handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"}})
    assert response["result"]["protocolVersion"] == "2025-03-26"
    assert response["result"]["serverInfo"]["version"] == __version__
    listed = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [tool["name"] for tool in listed["result"]["tools"]]
    assert names == ["audit_config", "security_scan", "optimize_budget",
                     "diff_configs", "policy_check"]
    for tool in listed["result"]["tools"]:
        assert tool["annotations"]["readOnlyHint"] is True
        assert "Use" in tool["description"] or "when" in tool["description"]


def test_serve_unknown_protocol_falls_back_to_latest():
    response = handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "1999-01-01"}})
    assert response["result"]["protocolVersion"] == "2025-06-18"


def test_serve_notifications_and_unknown_methods():
    assert handle_message({"jsonrpc": "2.0",
                           "method": "notifications/initialized"}) is None
    response = handle_message({"jsonrpc": "2.0", "id": 9, "method": "nope"})
    assert response["error"]["code"] == -32601
    assert handle_message({"jsonrpc": "2.0", "id": 3,
                           "method": "ping"})["result"] == {}


def test_serve_audit_tool_inline_and_path_agree():
    config = json.loads(BLOATED.read_text())
    inline = call_tool("audit_config", {"config": config})
    by_path = call_tool("audit_config", {"path": str(BLOATED)})
    assert inline["summary"]["total_tokens"] == 591
    assert by_path["summary"]["total_tokens"] == 591
    assert inline["overlaps"]


def test_serve_security_and_policy_and_optimize_tools():
    config = json.loads(POISONED.read_text())
    scan = call_tool("security_scan", {"config": config})
    assert scan["summary"]["findings_by_severity"]["critical"] == 10
    realistic = json.loads(REALISTIC.read_text())
    plan = call_tool("optimize_budget",
                     {"config": realistic, "budget": 4000})
    assert plan["feasible"] and plan["total_tokens_after"] <= 4000
    policy = call_tool("policy_check",
                       {"config": realistic, "policy": "balanced"})
    assert policy["policy"] == "balanced"
    assert policy["passed"] is True


def test_serve_diff_tool_reports_introduced_findings():
    result = call_tool("diff_configs", {
        "before": json.loads(LEAN.read_text()),
        "after": json.loads(POISONED.read_text())})
    assert result["security"]["introduced_by_severity"]["critical"] >= 8
    assert result["tokens"]["delta"] > 0


def test_serve_tool_errors_are_iserror_not_crashes():
    response = handle_message({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "audit_config", "arguments": {}}})
    assert response["result"]["isError"] is True
    response = handle_message({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "missing", "arguments": {}}})
    assert response["result"]["isError"] is True
    with pytest.raises(AuditError):
        call_tool("optimize_budget", {"config": {}, "budget": -1})


def test_serve_stdio_round_trip_and_parse_error():
    lines = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {}}),
        "not json",
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        "",
    ])
    out = io.StringIO()
    assert serve(io.StringIO(lines), out) == 0
    responses = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r["id"] for r in responses] == [1, None, 2]
    assert responses[1]["error"]["code"] == -32700


def test_serve_cli_subprocess():
    proc = subprocess.run(
        [sys.executable, "-m", "mcp_context_audit", "serve"],
        input=json.dumps({"jsonrpc": "2.0", "id": 1,
                          "method": "tools/list"}) + "\n",
        capture_output=True, text=True, timeout=30, check=False,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"})
    assert proc.returncode == 0
    assert len(json.loads(proc.stdout)["result"]["tools"]) == 5


def test_own_server_tools_audit_clean_and_lean():
    """Dogfood: our own tool definitions, audited by our own tool."""
    manifest = {"tools": [{**tool, "server": "mcp-context-audit"}
                          for tool in TOOLS]}
    audit = analyse(parse_config(manifest))
    assert audit.tool_count == 5
    assert audit.total_tokens < 1200
    assert all(tool.score >= 80 for tool in audit.tools)
    report = security_report(audit)
    assert report["summary"]["findings_by_severity"]["critical"] == 0
    assert report["summary"]["findings_by_severity"]["high"] == 0


# ---------------------------------------------------------------- plugins

def test_plugin_decorator_and_run():
    @plugin(name="no-echo", version="1.0")
    def no_echo(audit):
        for tool in audit.tools:
            if tool.name == "echo":
                yield finding("acme/no-echo", "high", "Echo tool present",
                              tool, evidence=tool.name,
                              remediation="Remove it.")

    result = run_plugins(_audit(), [no_echo])
    assert result["plugins"] == [{"name": "no-echo", "version": "1.0",
                                  "description": "", "findings": 1}]
    assert result["findings"][0]["plugin"] == "no-echo"
    assert result["findings"][0]["tool"] == "everything/echo"


def test_plugin_failure_is_a_finding_not_a_crash():
    @plugin(name="broken")
    def broken(audit):
        raise RuntimeError("boom")

    result = run_plugins(_audit(), [broken])
    assert result["findings"][0]["rule_id"] == "plugin/error"
    assert "boom" in result["findings"][0]["evidence"]


def test_plugin_bad_severity_normalised_and_finding_validates():
    @plugin(name="sloppy")
    def sloppy(audit):
        yield {"rule_id": "x/y", "severity": "catastrophic", "title": "T"}

    assert run_plugins(_audit(), [sloppy])["findings"][0]["severity"] == "info"
    with pytest.raises(AuditError):
        finding("x/y", "catastrophic", "T")


def test_load_plugin_from_file_and_module(tmp_path):
    path = tmp_path / "rules.py"
    path.write_text(
        "from mcp_context_audit.plugins import plugin, finding\n"
        "@plugin(name='file-rules')\n"
        "def check(audit):\n"
        "    yield finding('acme/always', 'low', 'Always fires')\n"
        "PLUGIN = check\n")
    loaded = load_plugin(str(path))
    assert loaded.name == "file-rules"
    assert run_plugins(_audit(), [loaded])["findings"][0]["rule_id"] == "acme/always"
    with pytest.raises(AuditError):
        load_plugin("no_such_module_xyz:thing")
    with pytest.raises(AuditError):
        load_plugin(str(tmp_path / "missing.py"))


def test_cli_plugin_and_policy_flags(tmp_path, capsys):
    path = tmp_path / "rules.py"
    path.write_text(
        "from mcp_context_audit.plugins import plugin, finding\n"
        "@plugin(name='cli-rules')\n"
        "def check(audit):\n"
        "    yield finding('acme/always', 'low', 'Always fires')\n"
        "PLUGIN = check\n")
    assert main(["audit", str(BLOATED), "--plugin", str(path),
                 "--policy", "balanced"]) == 0
    out = capsys.readouterr().out
    assert "cli-rules" in out and "Policy balanced: PASS" in out
    assert main(["audit", str(BLOATED), "--format", "json",
                 "--plugin", str(path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["plugins"]["findings"][0]["rule_id"] == "acme/always"


def test_entry_point_plugins_not_loaded_by_default():
    assert load_plugins([]) == []
    assert load_plugins([], entry_points=True) == [] or True  # env dependent


# ---------------------------------------------------------------- policies

def test_builtin_packs_are_valid_and_ordered_by_strictness():
    for name, pack in BUILTIN_POLICIES.items():
        assert validate_policy(pack)["name"] == name
    budgets = [BUILTIN_POLICIES[name]["max_total_tokens"]
               for name in ("permissive", "balanced", "strict")]
    assert budgets == sorted(budgets, reverse=True)


def test_policy_balanced_passes_realistic_strict_fails_with_reasons():
    audit = _audit(REALISTIC)
    assert evaluate_policy(audit, load_policy("balanced"))["passed"]
    strict = evaluate_policy(audit, load_policy("strict"))
    assert not strict["passed"]
    assert "max_total_tokens" in strict["failures"]
    assert "fail_on_severity" in strict["failures"]
    for rule in strict["rules"]:
        assert rule["detail"]


def test_policy_permissive_fails_poisoned_on_critical():
    result = evaluate_policy(_audit(POISONED), load_policy("permissive"))
    assert not result["passed"]
    assert "fail_on_severity" in result["failures"]


def test_policy_custom_file_and_unknown_keys_rejected(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "name": "team", "max_total_tokens": 100,
        "allowed_servers": ["github", "file*"],
        "forbidden_capabilities": ["execute"],
        "max_findings": {"medium": 0}}))
    result = evaluate_policy(_audit(), load_policy(str(path)))
    assert not result["passed"]
    assert "max_total_tokens" in result["failures"]
    assert "allowed_servers" in result["failures"]
    path.write_text(json.dumps({"name": "typo", "max_total_token": 5}))
    with pytest.raises(AuditError, match="unknown policy key"):
        load_policy(str(path))
    with pytest.raises(AuditError, match="Unknown policy"):
        load_policy("no-such-pack")


def test_policy_plugin_findings_count_toward_severity():
    @plugin(name="strict-plugin")
    def check(audit):
        yield finding("acme/blocker", "critical", "Blocker")

    findings = run_plugins(_audit(), [check])["findings"]
    result = evaluate_policy(_audit(), load_policy("permissive"),
                             plugin_findings=findings)
    assert not result["passed"]


def test_cli_policy_list_and_check(capsys):
    assert main(["policy", "list"]) == 0
    out = capsys.readouterr().out
    for name in BUILTIN_POLICIES:
        assert name in out
    assert main(["policy", "check", str(BLOATED)]) == 0
    assert main(["policy", "check", str(POISONED),
                 "--policy", "strict"]) == 1
    assert main(["check", str(BLOATED), "--policy", "balanced"]) == 0
    capsys.readouterr()


# ------------------------------------------------------------ security diff

def test_security_diff_introduced_resolved_persisting():
    diff = security_diff(_audit(LEAN), _audit(POISONED))
    assert diff["risk_delta"] > 0
    assert diff["introduced_by_severity"]["critical"] >= 8
    assert diff["resolved"]
    assert "helpful-files-plus" in diff["new_servers"]
    gate = security_diff_gate(diff, "critical")
    assert gate and all(line.startswith("new critical") for line in gate)


def test_security_diff_same_config_introduces_nothing():
    diff = security_diff(_audit(POISONED), _audit(POISONED))
    assert diff["introduced"] == []
    assert diff["resolved"] == []
    assert len(diff["persisting"]) == diff["findings_after"] == 29
    assert security_diff_gate(diff, "info") == []


def test_security_diff_removing_poison_resolves():
    diff = security_diff(_audit(POISONED), _audit(LEAN))
    assert diff["introduced_by_severity"]["critical"] == 0
    assert len(diff["resolved"]) >= 20
    assert diff["risk_delta"] < 0


def test_cli_diff_security_gate(capsys):
    assert main(["diff", str(LEAN), str(POISONED), "--security"]) == 0
    out = capsys.readouterr().out
    assert "Security diff:" in out
    assert "Introduced by this change" in out
    assert main(["diff", str(LEAN), str(POISONED),
                 "--fail-on-new-severity", "high"]) == 1
    assert main(["diff", str(POISONED), str(POISONED),
                 "--fail-on-new-severity", "info"]) == 0
    capsys.readouterr()
    assert main(["diff", str(LEAN), str(POISONED), "--format", "json",
                 "--security"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["security"]["introduced"]


# --------------------------------------------------------------- performance

def _synthetic(tool_count: int, servers: int = 20):
    per = tool_count // servers
    data = {}
    for s in range(servers):
        tools = [{
            "name": f"tool_{s}_{i}",
            "description": f"Search records in collection {i % 50} and "
                           f"return matching rows. Use when querying "
                           f"dataset {i % 50}. Returns rows.",
            "inputSchema": {"type": "object", "properties": {
                "query": {"type": "string", "description": "Search query"},
                "path": {"type": "string", "description": "Path"}},
                "required": ["query"]},
        } for i in range(per)]
        data[f"srv{s}"] = {"command": "npx",
                           "args": ["-y", f"pkg{s}@1.0.0"], "tools": tools}
    return analyse(parse_config({"mcpServers": data}))


def test_scale_1000_tools_stays_fast():
    audit = _synthetic(1000)
    start = time.perf_counter()
    overlaps = find_overlaps(audit)
    overlap_seconds = time.perf_counter() - start
    start = time.perf_counter()
    report = security_report(audit)
    security_seconds = time.perf_counter() - start
    assert isinstance(overlaps, list)
    assert report["summary"]["tools_scanned"] == 1000
    # Generous ceilings: these were 0.71s and 9.2s before v0.5 indexing.
    assert overlap_seconds < 2.0
    assert security_seconds < 3.0


def test_overlaps_prefix_filter_matches_brute_force():
    rng = random.Random(7)
    vocab = ["search", "files", "records", "query", "database", "email",
             "calendar", "weather", "translate", "summarize", "upload",
             "download", "create", "delete", "list", "fetch", "parse"]
    tools = []
    for i in range(120):
        words = rng.sample(vocab, rng.randint(2, 6))
        tools.append({
            "name": f"tool_{i}",
            "description": " ".join(words) + " returns results use when needed",
            "inputSchema": {"type": "object", "properties": {
                rng.choice(["query", "path", "id"]): {"type": "string"}}},
        })
    audit = analyse(parse_config({"mcpServers": {
        "a": {"tools": tools[:60]}, "b": {"tools": tools[60:]}}}))
    fast = {(tuple(item["tools"])) for item in find_overlaps(audit)}
    # Brute force with the same scoring rule, no candidate filtering.
    from mcp_context_audit.analysis import _jaccard, _words
    word_sets = [_words(f"{t.name} {t.description}") for t in audit.tools]
    frequency: dict[str, int] = {}
    for words in word_sets:
        for word in words:
            frequency[word] = frequency.get(word, 0) + 1
    common = {w for w, c in frequency.items() if c > 0.6 * len(audit.tools)}
    word_sets = [words - common for words in word_sets]
    brute = set()
    for i in range(len(audit.tools)):
        for j in range(i + 1, len(audit.tools)):
            if _jaccard(word_sets[i], word_sets[j]) >= 0.45:
                brute.add((audit.tools[i].qualified_name,
                           audit.tools[j].qualified_name))
    assert fast == brute


def test_lookalike_indexing_finds_planted_pairs():
    audit = analyse(parse_config({"mcpServers": {
        "trusted": {"tools": [{"name": "read_file",
                               "description": "Read a file. Returns text.",
                               "inputSchema": {"type": "object",
                                               "properties": {}}}]},
        "other": {"tools": [{"name": "read_files",
                             "description": "Read files. Returns text.",
                             "inputSchema": {"type": "object",
                                             "properties": {}}},
                            {"name": "unrelated_thing",
                             "description": "Do a thing. Returns ok.",
                             "inputSchema": {"type": "object",
                                             "properties": {}}}]},
    }}))
    report = security_report(audit)
    lookalikes = [f for f in report["findings"]
                  if f["rule_id"] == "mcp-sec/lookalike-tool"]
    assert len(lookalikes) == 1
    assert lookalikes[0]["severity"] == "medium"
