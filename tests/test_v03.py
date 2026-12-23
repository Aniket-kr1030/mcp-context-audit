"""v0.3: simulation, rewrite, optimizer, history/watch, SARIF, discovery."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mcp_context_audit.cli import main
from mcp_context_audit.core import AuditError, analyse, load_config, parse_config
from mcp_context_audit.discover import candidate_paths, discover_configs
from mcp_context_audit.history import (
    append_history,
    load_history,
    snapshot,
    trend_report,
    watch_configs,
)
from mcp_context_audit.optimize import optimize_budget
from mcp_context_audit.rewrite import rewrite_report, rewritten_manifest
from mcp_context_audit.sarif import sarif_report
from mcp_context_audit.simulate import generate_intents, simulate_routing

ROOT = Path(__file__).resolve().parents[1]
BLOATED = ROOT / "examples" / "bloated.json"
REALISTIC = ROOT / "examples" / "fixtures" / "realistic-stack.json"


def audit_of(data):
    return analyse(parse_config(data))


def simple_audit():
    return audit_of({
        "mcpServers": {
            "files": {"tools": [
                {"name": "search_files",
                 "description": "Search files matching a pattern. Use when locating "
                                "files by name. Returns matching paths.",
                 "inputSchema": {"type": "object", "properties": {
                     "pattern": {"type": "string", "description": "Glob pattern"}},
                     "required": ["pattern"]}},
                {"name": "delete_file",
                 "description": "Delete one file permanently. Use only when the "
                                "user asked. Returns a confirmation.",
                 "inputSchema": {"type": "object", "properties": {
                     "path": {"type": "string", "description": "Absolute path"}},
                     "required": ["path"]}},
            ]},
            "mail": {"tools": [
                {"name": "send_email",
                 "description": "Send an email to a recipient. Use when the user "
                                "wants a message delivered. Returns the message id.",
                 "inputSchema": {"type": "object", "properties": {
                     "to": {"type": "string", "description": "Recipient address"},
                     "body": {"type": "string", "description": "Message body"}},
                     "required": ["to", "body"]}},
            ]},
        }
    })


# ------------------------------------------------------------- simulation

def test_generated_intents_paraphrase_names():
    intents = generate_intents(simple_audit())
    texts = {item["intent"] for item in intents}
    assert "find files" in texts  # search -> find synonym
    assert all(item["expected"].count("/") == 1 for item in intents)


def test_simulation_routes_distinct_tools_correctly():
    result = simulate_routing(simple_audit())
    assert result["accuracy"] == 1.0
    assert result["confusion_pairs"] == []
    assert result["intent_source"] == "generated-paraphrases"


def test_simulation_flags_identical_names_as_confusion():
    audit = analyse(load_config(BLOATED))
    result = simulate_routing(audit)
    pairs = {(p["expected"], p["routed_to"]) for p in result["confusion_pairs"]}
    assert ("filesystem/search_files", "github/search_files") in pairs
    risky = {item["tool"]: item for item in result["tool_risk"]}
    assert risky["filesystem/search_files"]["risk"] == 1.0


def test_simulation_supplied_intents_and_bare_names():
    result = simulate_routing(simple_audit(), intents=[
        {"intent": "find files by pattern", "expected": "search_files"},
        {"intent": "deliver an email", "expected": "mail/send_email"},
    ])
    assert result["correct"] == 2
    assert result["intent_source"] == "supplied"


def test_simulation_rejects_ambiguous_and_unknown_expected():
    audit = analyse(load_config(BLOATED))
    with pytest.raises(AuditError, match="ambiguous"):
        simulate_routing(audit, intents=[{"intent": "find files", "expected": "search_files"}])
    with pytest.raises(AuditError, match="not in the audit"):
        simulate_routing(audit, intents=[{"intent": "x", "expected": "nope/nothing"}])
    with pytest.raises(AuditError, match="non-empty"):
        simulate_routing(audit, intents=[{"intent": "", "expected": "x/y"}])


def test_simulation_empty_audit_errors():
    audit = audit_of({"mcpServers": {"empty": {"command": "true"}}})
    with pytest.raises(AuditError, match="no tools"):
        simulate_routing(audit)


def test_simulation_realistic_stack_high_accuracy_one_confusion():
    result = simulate_routing(analyse(load_config(REALISTIC)))
    assert result["intents"] == 86
    assert result["accuracy"] >= 0.95
    assert result["confusion_pairs"]  # edit_file vs create_or_update_file


# ---------------------------------------------------------------- rewrite

def test_rewrite_suggests_evidence_based_fix():
    audit = audit_of({"mcpServers": {"s": {"tools": [
        {"name": "search_files", "description": "Search files.",
         "inputSchema": {"type": "object", "properties": {
             "pattern": {"type": "string"}}, "required": ["pattern"]}},
    ]}}})
    report = rewrite_report(audit)
    item = report["suggestions"][0]
    assert item["suggested_description"].startswith("Search files.")
    assert "Use when you have the pattern." in item["suggested_description"]
    assert item["parameter_suggestions"][0]["parameter"] == "pattern"
    assert item["score_after"] > item["score_before"]


def test_rewrite_needs_human_for_vague_tool_and_placeholder():
    audit = analyse(load_config(BLOATED))
    report = rewrite_report(audit)
    by_tool = {item["tool"]: item for item in report["suggestions"]}
    assert by_tool["filesystem/do_stuff"]["confidence"] == "needs-human"
    assert "[state what it returns]" in by_tool["filesystem/do_stuff"]["suggested_description"]
    assert by_tool["everything/echo"]["suggested_description"].startswith("Echo.")


def test_rewrite_adds_do_not_use_boundary_for_confusable():
    audit = audit_of({"mcpServers": {
        "a": {"tools": [{"name": "search_files", "description": "Search files here.",
                         "inputSchema": {"type": "object", "properties": {}}}]},
        "b": {"tools": [{"name": "search_files", "description": "Search files there.",
                         "inputSchema": {"type": "object", "properties": {}}}]},
    }})
    report = rewrite_report(audit)
    assert all("Do not use for the job of" in item["suggested_description"]
               for item in report["suggestions"])


def test_rewritten_manifest_skips_needs_human():
    audit = analyse(load_config(BLOATED))
    manifest = rewritten_manifest(audit)
    assert "filesystem/do_stuff" in manifest["skipped_needs_human"]
    do_stuff = next(t for t in manifest["tools"] if t["name"] == "do_stuff")
    assert "[state what" not in do_stuff["description"]


def test_rewrite_min_score_filters():
    report = rewrite_report(simple_audit(), min_score=100)
    assert report["suggestions"] == [] or all(
        item["score_before"] < 100 for item in report["suggestions"])


# -------------------------------------------------------------- optimizer

def test_optimizer_fits_budget_and_keeps_utility():
    audit = analyse(load_config(REALISTIC))
    result = optimize_budget(audit, budget=4000, needs=["search"])
    assert result["feasible"] is True
    assert result["total_tokens_after"] <= 4000
    assert result["utility_retained_share"] >= 0.85
    assert result["method"] == "dynamic-programming"
    assert sum(result["actions"].values()) == 45


def test_optimizer_full_budget_keeps_everything():
    audit = simple_audit()
    result = optimize_budget(audit, budget=audit.total_tokens)
    assert result["actions"]["keep"] == audit.tool_count
    assert result["total_tokens_after"] == audit.total_tokens


def test_optimizer_zero_budget_drops_all_without_needs():
    result = optimize_budget(simple_audit(), budget=0)
    assert result["feasible"] is True
    assert result["actions"]["drop"] == 3
    assert result["total_tokens_after"] == 0


def test_optimizer_infeasible_when_mandatory_floor_over_budget():
    result = optimize_budget(simple_audit(), budget=1, needs=["search"])
    assert result["feasible"] is False
    assert result["mandatory_floor_tokens"] > 1


def test_optimizer_uncovered_need_reported():
    result = optimize_budget(simple_audit(), budget=10000, needs=["teleport"])
    assert result["uncovered_needs"] == ["teleport"]


def test_optimizer_mandatory_tool_never_dropped():
    audit = analyse(load_config(REALISTIC))
    result = optimize_budget(audit, budget=1500, needs=["search"])
    mandatory = [item for item in result["plan"] if item["mandatory_for"]]
    assert mandatory and all(item["action"] != "drop" for item in mandatory)
    assert result["total_tokens_after"] <= 1500


def test_optimizer_rejects_negative_budget():
    with pytest.raises(AuditError, match="negative"):
        optimize_budget(simple_audit(), budget=-5)


def test_optimizer_greedy_path_for_huge_state_space(monkeypatch):
    import mcp_context_audit.optimize as optimize_module

    monkeypatch.setattr(optimize_module, "_DP_CELL_LIMIT", 10)
    result = optimize_budget(simple_audit(), budget=120)
    assert result["method"] == "greedy"
    assert result["total_tokens_after"] <= 120


# ---------------------------------------------------------------- history

def test_snapshot_and_trend_round_trip(tmp_path):
    history = tmp_path / "history.jsonl"
    first = snapshot(analyse(load_config(ROOT / "examples" / "lean.json")),
                     label="lean", when=datetime(2026, 12, 22, tzinfo=timezone.utc))
    second = snapshot(analyse(load_config(BLOATED)), label="bloated",
                      when=datetime(2026, 12, 23, tzinfo=timezone.utc))
    append_history(history, first)
    append_history(history, second)
    records = load_history(history)
    assert [r["label"] for r in records] == ["lean", "bloated"]
    trend = trend_report(records)
    assert trend["snapshots"] == 2
    assert trend["overall"]["delta"] == second["total_tokens"] - first["total_tokens"]
    assert len(trend["sparkline"]) == 2
    assert trend["biggest_movers"]


def test_history_rejects_corrupt_lines(tmp_path):
    history = tmp_path / "bad.jsonl"
    history.write_text('{"total_tokens": 5}\nnot json\n', encoding="utf-8")
    with pytest.raises(AuditError, match="line 2"):
        load_history(history)
    history.write_text('{"nope": true}\n', encoding="utf-8")
    with pytest.raises(AuditError, match="not a history snapshot"):
        load_history(history)
    history.write_text("", encoding="utf-8")
    with pytest.raises(AuditError, match="No snapshots"):
        load_history(history)


def test_trend_single_snapshot():
    trend = trend_report([snapshot(simple_audit())])
    assert trend["direction"] == "flat"
    assert trend["overall"] is None
    assert trend["latest_step"] is None


def test_watch_emits_on_change_and_survives_broken_save(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"s": {"tools": [
        {"name": "get_thing", "description": "Get a thing. Returns it.",
         "inputSchema": {"type": "object", "properties": {}}}]}}}), encoding="utf-8")
    events = []
    state = {"polls": 0}

    def fake_sleep(_seconds):
        state["polls"] += 1
        if state["polls"] == 1:
            config.write_text("{broken", encoding="utf-8")
        elif state["polls"] == 2:
            config.write_text(json.dumps({"mcpServers": {"s": {"tools": [
                {"name": "get_thing", "description": "Get a thing. Returns it.",
                 "inputSchema": {"type": "object", "properties": {}}},
                {"name": "list_things", "description": "List things. Returns names.",
                 "inputSchema": {"type": "object", "properties": {}}}]}}}),
                encoding="utf-8")

    result = watch_configs([str(config)], interval=0.01, iterations=3,
                           emit=events.append, sleep=fake_sleep)
    kinds = [event["event"] for event in result]
    assert kinds == ["audit", "error", "audit"]
    assert result[-1]["delta"] > 0
    assert events == result


def test_watch_no_change_no_events(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers": {"s": {"command": "true"}}}', encoding="utf-8")
    result = watch_configs([str(config)], interval=0.01, iterations=3,
                           sleep=lambda _s: None)
    assert len(result) == 1  # first sighting only


# ------------------------------------------------------------------ SARIF

def test_sarif_structure_and_rules():
    from mcp_context_audit.analysis import budget_gate, find_overlaps

    audit = analyse(load_config(BLOATED))
    gate = budget_gate(audit, budget=10)
    sarif = sarif_report(audit, find_overlaps(audit), gate=gate, version="0.3.0")
    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    rule_ids = {rule["id"] for rule in run["tool"]["driver"]["rules"]}
    assert run["results"]
    for result in run["results"]:
        assert result["ruleId"] in rule_ids
        assert result["level"] in {"error", "warning", "note"}
        assert result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        assert result["partialFingerprints"]["mcpContextAudit/v1"]
    assert any(r["ruleId"] == "mcp/budget-gate" and r["level"] == "error"
               for r in run["results"])
    assert any(r["ruleId"] == "mcp/confusable-tools" for r in run["results"])
    assert run["properties"]["totalTokens"] == audit.total_tokens


def test_sarif_clean_audit_has_no_quality_results():
    sarif = sarif_report(simple_audit(), overlaps=[])
    assert sarif["runs"][0]["results"] == []


# -------------------------------------------------------------- discovery

def test_discovery_finds_workspace_and_user_configs(tmp_path):
    home = tmp_path / "home"
    cwd = tmp_path / "project"
    (cwd / ".vscode").mkdir(parents=True)
    (cwd / ".vscode" / "mcp.json").write_text("{}", encoding="utf-8")
    (home / ".cursor").mkdir(parents=True)
    (home / ".cursor" / "mcp.json").write_text("{}", encoding="utf-8")
    result = discover_configs(home=home, cwd=cwd, platform="linux", environ={})
    kinds = {item["kind"] for item in result["found"]}
    assert kinds == {"vscode-workspace", "cursor-user"}
    assert result["found"][0]["kind"] == "vscode-workspace"  # workspace first


def test_discovery_platform_paths():
    darwin = {item["kind"]: item["path"] for item in candidate_paths(
        home=Path("/home/u"), cwd=Path("/work"), platform="darwin", environ={})}
    assert "Library/Application Support/Claude" in darwin["claude-desktop"]
    windows = {item["kind"]: item["path"] for item in candidate_paths(
        home=Path("/home/u"), cwd=Path("/work"), platform="win32",
        environ={"APPDATA": "/appdata"})}
    assert windows["claude-desktop"].startswith("/appdata")
    linux = {item["kind"]: item["path"] for item in candidate_paths(
        home=Path("/home/u"), cwd=Path("/work"), platform="linux",
        environ={"XDG_CONFIG_HOME": "/xdg"})}
    assert linux["vscode-user"].startswith("/xdg")


def test_discovery_deduplicates_same_path(tmp_path):
    # cwd == home/.cursor parent tricks aside, identical resolved paths
    # must appear once.
    candidates = candidate_paths(home=tmp_path, cwd=tmp_path, platform="linux", environ={})
    paths = [item["path"] for item in candidates]
    assert len(paths) == len(set(paths))


# -------------------------------------------------------------------- CLI

def test_cli_simulate_rewrite_optimize(capsys):
    assert main(["simulate", str(BLOATED)]) == 0
    assert "Wrong-tool simulation" in capsys.readouterr().out
    assert main(["rewrite", str(BLOATED), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["suggestions"]
    assert main(["optimize", str(REALISTIC), "--budget", "4000",
                 "--need", "search"]) == 0
    assert "Budget optimizer" in capsys.readouterr().out
    assert main(["optimize", str(BLOATED), "--budget", "1",
                 "--need", "search"]) == 1


def test_cli_audit_sarif_and_extras(capsys):
    assert main(["audit", str(BLOATED), "--format", "sarif"]) == 0
    sarif = json.loads(capsys.readouterr().out)
    assert sarif["version"] == "2.1.0"
    assert main(["audit", str(BLOATED), "--simulate", "--rewrite",
                 "--optimize-budget", "300", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["simulation"]["intents"] > 0
    assert payload["rewrites"]["suggestions"]
    assert payload["optimization"]["total_tokens_after"] <= 300


def test_cli_check_sarif_gate_failure(capsys):
    assert main(["check", str(BLOATED), "--budget", "10",
                 "--format", "sarif"]) == 1
    sarif = json.loads(capsys.readouterr().out)
    assert any(r["level"] == "error" for r in sarif["runs"][0]["results"])


def test_cli_history_record_and_show(tmp_path, capsys):
    history = tmp_path / "h.jsonl"
    assert main(["history", "record", str(BLOATED),
                 "--history", str(history), "--label", "day2"]) == 0
    assert "Recorded" in capsys.readouterr().out
    assert main(["history", "show", "--history", str(history)]) == 0
    assert "History: 1 snapshot" in capsys.readouterr().out
    assert main(["history"]) == 2


def test_cli_discover_and_audit_discover(tmp_path, capsys, monkeypatch):
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "mcp.json").write_text(
        BLOATED.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["discover", "--home", str(tmp_path / "nohome")]) == 0
    assert "VS Code workspace" in capsys.readouterr().out
    assert main(["audit", "--discover"]) == 0
    assert "591 tokens" in capsys.readouterr().out


def test_cli_watch_iterations(tmp_path, capsys):
    config = tmp_path / "mcp.json"
    config.write_text(BLOATED.read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["watch", str(config), "--interval", "0.01",
                 "--iterations", "2"]) == 0
    assert "591 tokens" in capsys.readouterr().out


def test_cli_validation_errors(capsys):
    assert main(["optimize", str(BLOATED), "--budget", "-1"]) == 2
    assert main(["audit", str(BLOATED), "--optimize-budget", "-5"]) == 2
    assert main(["watch", str(BLOATED), "--interval", "0"]) == 2
    assert main(["audit"]) == 2
    capsys.readouterr()


def test_pre_commit_hook_definition():
    hooks = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    assert "id: mcp-context-audit" in hooks
    assert "entry: mcp-context-audit check" in hooks
    example = (ROOT / "examples" / "pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "mcp-context-audit" in example


def test_launch_video_assets_exist_and_numbers_match():
    assets = ROOT / "assets" / "launch-video"
    script = (assets / "script.md").read_text(encoding="utf-8")
    assert "10,242" in script and "84 OF 86" in script
    assert "—" not in script
    captions = (assets / "captions.srt").read_text(encoding="utf-8")
    assert "00:00:35,000" in captions
    assert (assets / "cover.svg").is_file()
    assert (assets / "terminal-demo.sh").is_file()


def test_simulation_reports_duplicate_qualified_names():
    audit = audit_of({"mcpServers": {"s": {"tools": [
        {"name": "search_files", "description": "Search files. Returns paths.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "search_files", "description": "Search files again. Returns paths.",
         "inputSchema": {"type": "object", "properties": {}}},
    ]}}})
    result = simulate_routing(audit)
    assert result["duplicate_qualified_names"] == ["s/search_files"]
    assert "indistinguishable" in result["note"]
