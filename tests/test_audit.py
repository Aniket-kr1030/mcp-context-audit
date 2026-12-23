import json
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_context_audit import (
    AuditError,
    analyse,
    budget_gate,
    diff_audits,
    find_overlaps,
    load_config,
    parse_config,
    recommend_subset,
)
from mcp_context_audit.cli import main
from mcp_context_audit.core import Tool, count_tokens, merge_audits, quality_flags
from mcp_context_audit.probe import probe_audit
from mcp_context_audit.report import csv_report, html_report, text_report

ROOT = Path(__file__).resolve().parents[1]
BLOATED = ROOT / "examples" / "bloated.json"
LEAN = ROOT / "examples" / "lean.json"


def tool(name="search_files", description="Search files matching a pattern. Returns paths.",
         schema=None, server="fs"):
    return Tool(server=server, name=name, description=description,
                schema=schema if schema is not None else {
                    "type": "object",
                    "properties": {"pattern": {"type": "string", "description": "Glob"}},
                    "required": ["pattern"],
                })


def audit_of(tools_by_server):
    config = {"mcpServers": {name: {"tools": [
        {"name": t.name, "description": t.description, "inputSchema": t.schema}
        for t in tools]} for name, tools in tools_by_server.items()}}
    return analyse(parse_config(config))


# ------------------------------------------------------------------ parsing

def test_parse_mcp_servers_shape():
    audit = load_config(BLOATED)
    assert [s.name for s in audit.servers] == ["filesystem", "github", "everything"]
    assert audit.tool_count == 11


def test_parse_servers_key():
    audit = parse_config({"servers": {"a": {"tools": [{"name": "x"}]}}})
    assert audit.tool_count == 1


def test_parse_bare_server_map():
    audit = parse_config({"a": {"command": "run", "tools": [{"name": "x"}]}})
    assert audit.servers[0].command == "run"


def test_parse_list_of_servers():
    audit = parse_config([{"name": "a", "tools": [{"name": "x"}]}, {"tools": []}])
    assert [s.name for s in audit.servers] == ["a", "server-2"]


def test_parse_flat_tools_manifest_groups_by_server():
    audit = parse_config({"tools": [
        {"name": "x", "server": "one"}, {"name": "y", "server": "two"}, {"name": "z"}]})
    assert {s.name: len(s.tools) for s in audit.servers} == {"one": 1, "two": 1, "manifest": 1}


def test_parse_server_tool_list_shorthand():
    audit = parse_config({"mcpServers": {"a": [{"name": "x"}]}})
    assert audit.tool_count == 1


def test_parse_input_schema_aliases():
    for key in ("inputSchema", "input_schema", "parameters", "schema"):
        audit = parse_config({"mcpServers": {"a": {"tools": [
            {"name": "x", key: {"type": "object", "properties": {}}}]}}})
        assert audit.tools[0].schema["type"] == "object"


def test_env_values_never_stored_only_keys():
    audit = load_config(BLOATED)
    github = next(s for s in audit.servers if s.name == "github")
    assert github.env_keys == ["GITHUB_TOKEN"]
    assert "redacted" not in json.dumps(audit.to_dict())


@pytest.mark.parametrize("bad", [[], {}, {"mcpServers": {}}, "text", 42, None])
def test_parse_rejects_empty_or_wrong_root(bad):
    with pytest.raises(AuditError):
        parse_config(bad)


def test_tool_without_name_rejected():
    with pytest.raises(AuditError):
        parse_config({"mcpServers": {"a": {"tools": [{"description": "x"}]}}})


def test_load_missing_file(tmp_path):
    with pytest.raises(AuditError):
        load_config(tmp_path / "nope.json")


def test_load_invalid_json(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json")
    with pytest.raises(AuditError, match="not valid JSON"):
        load_config(path)


def test_merge_audits_combines_same_server():
    merged = merge_audits([load_config(LEAN), load_config(BLOATED)])
    filesystem = next(s for s in merged.servers if s.name == "filesystem")
    assert len(filesystem.tools) == 7


# ------------------------------------------------------------------- tokens

def test_count_tokens_real_tokenizer():
    assert count_tokens("hello world") == 2
    assert count_tokens("") == 0


def test_count_tokens_cl100k_differs_or_matches():
    text = "Search files matching a pattern in a directory tree."
    assert count_tokens(text, "cl100k_base") > 0


def test_count_tokens_approx():
    assert count_tokens("abcdefgh", "approx") == 2
    assert count_tokens("", "approx") == 0


def test_unknown_tokenizer_rejected():
    with pytest.raises(AuditError):
        count_tokens("x", "not-a-tokenizer")


def test_special_token_text_does_not_crash():
    assert count_tokens("<|endoftext|>") > 0


def test_analyse_assigns_tokens_and_sorts():
    audit = analyse(load_config(BLOATED))
    assert audit.total_tokens == 591
    assert audit.servers[0].name == "github"
    assert audit.summary()["largest_tool"] == "github/create_issue"


def test_summary_empty_tools():
    audit = analyse(parse_config({"mcpServers": {"a": {"command": "run"}}}))
    summary = audit.summary()
    assert summary["tools"] == 0 and summary["largest_tool"] is None


# ------------------------------------------------------------------ quality

def test_good_tool_scores_100():
    score, flags = quality_flags(tool())
    assert score == 100 and flags == []


def test_missing_description_flagged():
    score, flags = quality_flags(tool(description=""))
    assert score <= 55 and any("missing description" in f for f in flags)


def test_short_description_flagged():
    _, flags = quality_flags(tool(description="Search files."))
    assert any("under 30" in f for f in flags)


def test_long_description_flagged():
    _, flags = quality_flags(tool(description="Search files. Returns paths. " * 40))
    assert any("over 600" in f for f in flags)


def test_vague_wording_flagged():
    _, flags = quality_flags(tool(description="Handle various stuff etc. Returns things."))
    assert any("vague" in f for f in flags)


def test_no_guidance_flagged():
    _, flags = quality_flags(tool(description="Search files matching a glob pattern in a tree"))
    assert any("no usage guidance" in f for f in flags)


def test_undescribed_and_untyped_params_flagged():
    bad = tool(schema={"type": "object", "properties": {"x": {}, "y": {"type": "string"}}})
    _, flags = quality_flags(bad)
    assert any("without descriptions" in f for f in flags)
    assert any("without a type" in f for f in flags)


def test_ghost_required_param_flagged():
    bad = tool(schema={"type": "object",
                       "properties": {"x": {"type": "string", "description": "x"}},
                       "required": ["missing"]})
    score, flags = quality_flags(bad)
    assert any("not in schema" in f for f in flags) and score == 85


def test_score_never_negative():
    score, _ = quality_flags(tool(name="bad name!", description="",
                                  schema={"properties": {f"p{i}": {} for i in range(20)},
                                          "required": ["ghost"]}))
    assert score == 5


# ----------------------------------------------------------------- overlaps

def test_identical_names_across_servers_overlap():
    audit = analyse(load_config(BLOATED))
    overlaps = find_overlaps(audit)
    assert overlaps and overlaps[0]["similarity"] == 1.0
    assert overlaps[0]["tokens_saved_if_dropped"] == 59


def test_similar_descriptions_overlap():
    audit = audit_of({
        "a": [tool("find_files", "Search files matching a name pattern in folders. Returns paths.")],
        "b": [tool("locate_files", "Search files matching a name pattern in folders. Returns paths.", server="b")],
    })
    assert find_overlaps(audit)


def test_distinct_tools_do_not_overlap():
    audit = audit_of({
        "a": [tool("get_weather", "Get weather forecast for a city. Returns temperature.")],
        "b": [tool("create_issue", "Create a tracked issue. Returns the issue URL.", server="b")],
    })
    assert find_overlaps(audit) == []


def test_overlap_threshold_respected():
    audit = analyse(load_config(BLOATED))
    assert find_overlaps(audit, threshold=1.1) == []


# ------------------------------------------------------------------- subset

def test_subset_by_needs_covers_and_saves():
    audit = analyse(load_config(BLOATED))
    subset = recommend_subset(audit, needs=["weather", "issue"])
    assert subset.uncovered == []
    assert subset.keep_tokens < audit.total_tokens
    assert subset.saved_tokens == audit.total_tokens - subset.keep_tokens


def test_subset_uncovered_need_reported():
    audit = analyse(load_config(BLOATED))
    subset = recommend_subset(audit, needs=["teleport"])
    assert subset.uncovered == ["teleport"] and subset.keep == []


def test_subset_default_drops_duplicates_and_low_scores():
    audit = analyse(load_config(BLOATED))
    subset = recommend_subset(audit)
    dropped = {t.qualified_name for t in subset.drop}
    assert "everything/manage_data" not in dropped  # score 50, kept by default diet
    assert len([t for t in subset.keep if t.name == "search_files"]) == 1


def test_subset_budget_trims():
    audit = analyse(load_config(BLOATED))
    subset = recommend_subset(audit, budget=150)
    assert subset.keep_tokens <= 150 or len(subset.keep) == 1


def test_subset_needs_with_budget():
    audit = analyse(load_config(BLOATED))
    subset = recommend_subset(audit, needs=["search", "weather", "issue"], budget=120)
    assert subset.keep_tokens <= 120 or len(subset.keep) == 1


# --------------------------------------------------------------------- gate

def test_gate_passes_under_budget():
    audit = analyse(load_config(BLOATED))
    assert budget_gate(audit, budget=1000).passed


def test_gate_fails_over_budget():
    audit = analyse(load_config(BLOATED))
    gate = budget_gate(audit, budget=100)
    assert not gate.passed and "exceeds budget" in gate.failures[0]


def test_gate_max_tools_and_min_score_and_tool_tokens():
    audit = analyse(load_config(BLOATED))
    gate = budget_gate(audit, max_tools=5, min_score=90, max_tool_tokens=60)
    assert not gate.passed and len(gate.failures) >= 3


def test_gate_context_share():
    audit = analyse(load_config(BLOATED))
    gate = budget_gate(audit, context_window=1000, max_context_share=0.1)
    assert not gate.passed


def test_gate_warns_on_server_without_tools():
    audit = analyse(parse_config({"mcpServers": {"a": {"command": "run"}}}))
    gate = budget_gate(audit)
    assert gate.passed and gate.warnings


# --------------------------------------------------------------------- diff

def test_diff_added_removed_and_delta():
    before = analyse(load_config(LEAN))
    after = analyse(load_config(BLOATED))
    result = diff_audits(before, after)
    assert result["delta"] == after.total_tokens - before.total_tokens > 0
    assert result["removed"] == []
    assert any(item["tool"] == "github/create_issue" for item in result["added"])


def test_diff_changed_tool():
    before = audit_of({"a": [tool()]})
    after = audit_of({"a": [tool(description="Search files matching a pattern. Returns paths. "
                                   "Use when exploring an unfamiliar repository tree structure.")]})
    result = diff_audits(before, after)
    assert result["changed"] and result["changed"][0]["delta"] != 0


# ------------------------------------------------------------------ reports

def test_text_report_contents():
    audit = analyse(load_config(BLOATED))
    text = text_report(audit, overlaps=find_overlaps(audit),
                       subset=recommend_subset(audit), context_window=128000)
    assert "591 tokens" in text and "confusable" in text and "Minimal subset" in text
    assert "—" not in text


def test_csv_report_rows():
    audit = analyse(load_config(BLOATED))
    rows = csv_report(audit).strip().splitlines()
    assert rows[0].startswith("server,tool,tokens") and len(rows) == 12


def test_html_report_escapes_and_is_single_file():
    audit = audit_of({"a": [tool(name="x", description="<script>alert(1)</script> Search. Returns.")]})
    page = html_report(audit)
    assert "<script>alert" not in page and "&lt;script&gt;" in page
    assert "http://" not in page and "https://" not in page


def test_json_dict_shape():
    audit = analyse(load_config(BLOATED))
    payload = audit.to_dict(find_overlaps(audit))
    json.dumps(payload)
    assert payload["summary"]["total_tokens"] == 591
    assert payload["overlaps"]


# ---------------------------------------------------------------------- cli

def test_cli_audit_text(capsys):
    assert main(["audit", str(BLOATED)]) == 0
    assert "591 tokens" in capsys.readouterr().out


def test_cli_default_command(capsys):
    assert main([str(BLOATED)]) == 0
    assert "mcp-context-audit" in capsys.readouterr().out


def test_cli_json(capsys):
    assert main(["audit", str(BLOATED), "--format", "json", "--subset"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["tools"] == 11 and "subset" in payload


def test_cli_csv_and_html(capsys):
    assert main(["audit", str(BLOATED), "--format", "csv"]) == 0
    assert "server,tool" in capsys.readouterr().out
    assert main(["audit", str(BLOATED), "--format", "html"]) == 0
    assert "<table>" in capsys.readouterr().out


def test_cli_output_file(tmp_path, capsys):
    output = tmp_path / "report.html"
    assert main(["audit", str(BLOATED), "--format", "html", "--output", str(output)]) == 0
    assert output.exists() and "mcp-context-audit" in output.read_text()


def test_cli_check_pass_and_fail(capsys):
    assert main(["check", str(BLOATED), "--budget", "1000"]) == 0
    assert main(["check", str(BLOATED), "--budget", "100"]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_cli_check_json(capsys):
    assert main(["check", str(BLOATED), "--max-tools", "2", "--format", "json"]) == 1
    assert json.loads(capsys.readouterr().out)["gate"]["passed"] is False


def test_cli_subset_and_uncovered_exit(capsys):
    assert main(["subset", str(BLOATED), "--need", "weather"]) == 0
    assert main(["subset", str(BLOATED), "--need", "teleport"]) == 1
    capsys.readouterr()


def test_cli_diff(capsys):
    assert main(["diff", str(LEAN), str(BLOATED)]) == 0
    assert "added" in capsys.readouterr().out


def test_cli_missing_file_exit_2(capsys):
    assert main(["audit", "/no/such/file.json"]) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_multiple_configs(capsys):
    assert main(["audit", str(LEAN), str(BLOATED), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["tools"] == 14


def test_cli_approx_tokenizer(capsys):
    assert main(["audit", str(BLOATED), "--tokenizer", "approx"]) == 0
    assert "approx" in capsys.readouterr().out


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "0.5.0" in capsys.readouterr().out


def test_module_entrypoint():
    result = subprocess.run(
        [sys.executable, "-m", "mcp_context_audit", "check", str(BLOATED), "--budget", "1000"],
        check=False, capture_output=True, text=True, cwd=ROOT,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 0 and "PASS" in result.stdout


# -------------------------------------------------------------------- probe

FAKE_SERVER = '''
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2024-11-05"}}), flush=True)
    elif msg.get("method") == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [
            {"name": "ping", "description": "Check the server is alive. Returns pong.",
             "inputSchema": {"type": "object", "properties": {}}}]}}), flush=True)
'''


def test_probe_fills_tools_from_stdio_server(tmp_path):
    server_script = tmp_path / "fake_server.py"
    server_script.write_text(FAKE_SERVER)
    audit = parse_config({"mcpServers": {"fake": {
        "command": sys.executable, "args": [str(server_script)]}}})
    notes = probe_audit(audit, timeout=5)
    assert audit.tool_count == 1 and audit.tools[0].name == "ping"
    assert "probed 1 tools" in notes[0]


def test_probe_failure_is_a_note_not_a_crash():
    audit = parse_config({"mcpServers": {"broken": {"command": "/no/such/binary-xyz"}}})
    notes = probe_audit(audit, timeout=2)
    assert audit.tool_count == 0 and "probe failed" in notes[0]


def test_probe_skips_servers_with_embedded_tools():
    audit = load_config(BLOATED)
    assert probe_audit(audit) == []


def test_cli_probe_end_to_end(tmp_path, capsys):
    server_script = tmp_path / "fake_server.py"
    server_script.write_text(FAKE_SERVER)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"mcpServers": {"fake": {
        "command": sys.executable, "args": [str(server_script)]}}}))
    assert main(["audit", str(config), "--probe"]) == 0
    assert "ping" in capsys.readouterr().out
