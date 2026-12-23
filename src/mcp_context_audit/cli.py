"""Command line interface: audit, check (CI gate), subset, diff."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .analysis import budget_gate, diff_audits, find_overlaps, recommend_subset
from .compress import compressed_manifest, compression_report, cost_model, deferred_loading_simulation
from .core import Audit, AuditError, analyse, load_config, merge_audits
from .discover import discover_configs
from .history import append_history, load_history, snapshot, trend_report, watch_configs
from .mcp_server import serve as serve_mcp
from .optimize import optimize_budget
from .plugins import load_plugins, plugin_text, run_plugins
from .policies import BUILTIN_POLICIES, evaluate_policy, load_policy, policy_text
from .probe import probe_audit
from .report import (
    csv_report,
    html_report,
    markdown_report,
    optimizer_text,
    rewrite_text,
    simulation_text,
    text_report,
    trend_text,
)
from .rewrite import rewrite_report, rewritten_manifest
from .sarif import sarif_report
from .secdiff import security_diff, security_diff_gate, security_diff_text
from .security import SEVERITIES, security_gate, security_report, security_text
from .simulate import simulate_routing


def _load(paths: list[str], tokenizer: str, probe: bool, timeout: float) -> tuple[Audit, list[str]]:
    audit = merge_audits(load_config(path) for path in paths)
    notes: list[str] = []
    if probe:
        notes = probe_audit(audit, timeout=timeout)
    return analyse(audit, tokenizer), notes


def _emit(payload: str, output: str | None) -> None:
    if output:
        try:
            Path(output).write_text(payload, encoding="utf-8")
        except OSError as exc:
            raise AuditError(f"Cannot write {output}: {exc.strerror or exc}") from exc
        print(f"Wrote {output}", file=sys.stderr)
    else:
        sys.stdout.write(payload if payload.endswith("\n") else payload + "\n")


def _gate_from_args(audit: Audit, args: argparse.Namespace):
    return budget_gate(
        audit,
        budget=args.budget,
        max_tools=args.max_tools,
        min_score=args.min_score,
        max_tool_tokens=args.max_tool_tokens,
        context_window=args.context,
        max_context_share=args.max_context_share,
    )


def _add_common(parser: argparse.ArgumentParser, required: bool = True) -> None:
    parser.add_argument("configs", nargs="+" if required else "*",
                        help="MCP config JSON file(s)")
    parser.add_argument("--tokenizer", default="o200k_base",
                        help="tiktoken encoding, or approx (default o200k_base)")
    parser.add_argument("--probe", action="store_true",
                        help="launch stdio servers without embedded tools and ask tools/list")
    parser.add_argument("--probe-timeout", type=float, default=10.0)
    parser.add_argument("--context", type=int, default=128000,
                        help="context window size for share maths (default 128000)")


def _add_plugins_policy(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--plugin", action="append", default=[],
                        help="plugin spec module:attribute or path.py "
                             "(repeatable, explicit load only)")
    parser.add_argument("--entry-point-plugins", action="store_true",
                        help="also load mcp_context_audit.plugins entry points")
    parser.add_argument("--policy",
                        help="policy pack name or JSON file; exit 1 on failure")


def _plugins_and_policy(audit, args, security=None):
    """Run requested plugins and policy; returns (plugin_result, policy_result)."""
    plugin_result = None
    findings: list[dict[str, Any]] = []
    if getattr(args, "plugin", None) or getattr(args, "entry_point_plugins", False):
        plugin_result = run_plugins(
            audit, load_plugins(args.plugin,
                                entry_points=args.entry_point_plugins))
        findings = plugin_result["findings"]
    policy_result = None
    if getattr(args, "policy", None):
        policy_result = evaluate_policy(
            audit, load_policy(args.policy), security=security,
            plugin_findings=findings)
    return plugin_result, policy_result


def _load_intents(path: str | None) -> list[dict[str, Any]] | None:
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise AuditError(f"Cannot read intents {path}: {exc.strerror or exc}") from exc
    except json.JSONDecodeError as exc:
        raise AuditError(f"{path} is not valid JSON: line {exc.lineno}, {exc.msg}") from exc
    if isinstance(data, dict):
        data = data.get("intents")
    if not isinstance(data, list) or not data:
        raise AuditError("Intents file must be a non-empty list, or {\"intents\": [...]}.")
    return data


def _discovered_paths() -> list[str]:
    found = discover_configs()["found"]
    if not found:
        raise AuditError(
            "No MCP configs found in VS Code, Cursor or Claude locations. "
            "Run `mcp-context-audit discover --all` to see checked paths."
        )
    return [item["path"] for item in found]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-context-audit",
        description="Measure what your MCP tools cost before your first prompt.",
    )
    parser.add_argument("--version", action="version", version=f"mcp-context-audit {__version__}")
    sub = parser.add_subparsers(dest="command")

    audit_parser = sub.add_parser("audit", help="full report (default)")
    _add_common(audit_parser, required=False)
    audit_parser.add_argument("--discover", action="store_true",
                              help="audit configs found in VS Code/Cursor/Claude locations")
    audit_parser.add_argument("--format",
                              choices=("text", "json", "csv", "html", "markdown", "sarif"),
                              default="text")
    audit_parser.add_argument("--simulate", action="store_true",
                              help="wrong-tool risk simulation (lexical router)")
    audit_parser.add_argument("--intents",
                              help="JSON file of labelled intents for --simulate")
    audit_parser.add_argument("--rewrite", action="store_true",
                              help="description rewrite suggestions")
    audit_parser.add_argument("--security", action="store_true",
                              help="tool security / tool-poisoning scan "
                                   "(heuristic static scan)")
    audit_parser.add_argument("--fail-on-severity", choices=SEVERITIES,
                              help="exit 1 if a security finding is at or "
                                   "above this severity (implies --security)")
    audit_parser.add_argument("--optimize-budget", type=int,
                              help="token budget plan: keep/compress/defer/drop")
    audit_parser.add_argument("--compress", action="store_true",
                              help="schema compression suggestions with measured savings")
    audit_parser.add_argument("--deferred", action="store_true",
                              help="simulate deferred tool loading savings")
    audit_parser.add_argument("--price-per-1m", type=float,
                              help="input price USD per 1M tokens, for cost maths")
    audit_parser.add_argument("--calls", type=int, default=1000)
    audit_parser.add_argument("--cache-hit-rate", type=float, default=0.0,
                              help="fraction of tool tokens served from prompt cache")
    audit_parser.add_argument("--cached-price-per-1m", type=float)
    audit_parser.add_argument("--output", help="write report to this file")
    audit_parser.add_argument("--overlap-threshold", type=float, default=0.45)
    audit_parser.add_argument("--subset", action="store_true", help="include minimal subset")
    audit_parser.add_argument("--need", action="append", default=[],
                              help="capability keyword the subset must cover (repeatable)")
    audit_parser.add_argument("--budget", type=int, help="token budget for subset/gate")
    _add_plugins_policy(audit_parser)

    check = sub.add_parser("check", help="CI budget gate, exit 1 on failure")
    _add_common(check)
    check.add_argument("--budget", type=int)
    check.add_argument("--max-tools", type=int)
    check.add_argument("--min-score", type=int)
    check.add_argument("--max-tool-tokens", type=int)
    check.add_argument("--max-context-share", type=float,
                       help="max fraction of --context tools may take, e.g. 0.1")
    check.add_argument("--format", choices=("text", "json", "sarif"), default="text")
    check.add_argument("--output", help="write report to this file")
    check.add_argument("--security", action="store_true",
                       help="include the tool security scan in the gate")
    check.add_argument("--fail-on-severity", choices=SEVERITIES,
                       help="fail if a security finding is at or above "
                            "this severity (implies --security)")
    _add_plugins_policy(check)

    security = sub.add_parser(
        "security",
        help="tool security / tool-poisoning scan (heuristic static scan)")
    _add_common(security)
    security.add_argument("--format", choices=("text", "json", "sarif"),
                          default="text")
    security.add_argument("--output", help="write report to this file")
    security.add_argument("--fail-on-severity", choices=SEVERITIES,
                          help="exit 1 if a finding is at or above this "
                               "severity (CI gate)")
    security.add_argument("--only-findings", action="store_true",
                          help="text output: skip the riskiest-tools list")
    _add_plugins_policy(security)

    subset = sub.add_parser("subset", help="recommend a minimal tool subset")
    _add_common(subset)
    subset.add_argument("--need", action="append", default=[])
    subset.add_argument("--budget", type=int)
    subset.add_argument("--format", choices=("text", "json"), default="text")

    compress = sub.add_parser("compress",
                              help="compression suggestions, or write a compressed manifest")
    _add_common(compress)
    compress.add_argument("--format", choices=("text", "json", "manifest"), default="text")
    compress.add_argument("--output", help="write output to this file")

    simulate = sub.add_parser("simulate", help="wrong-tool risk simulation")
    _add_common(simulate)
    simulate.add_argument("--intents", help="JSON file: [{intent, expected}, ...]")
    simulate.add_argument("--format", choices=("text", "json"), default="text")
    simulate.add_argument("--output", help="write report to this file")

    rewrite = sub.add_parser("rewrite", help="description rewrite suggestions")
    _add_common(rewrite)
    rewrite.add_argument("--min-score", type=int, default=100,
                         help="only suggest for tools scoring below this (default 100)")
    rewrite.add_argument("--format", choices=("text", "json", "manifest"), default="text")
    rewrite.add_argument("--output", help="write output to this file")

    optimize = sub.add_parser("optimize", help="fit tools into a token budget")
    _add_common(optimize)
    optimize.add_argument("--budget", type=int, required=True)
    optimize.add_argument("--need", action="append", default=[],
                          help="capability keyword that must stay covered (repeatable)")
    optimize.add_argument("--format", choices=("text", "json"), default="text")
    optimize.add_argument("--output", help="write report to this file")

    discover = sub.add_parser("discover",
                              help="find MCP configs (VS Code, Cursor, Claude)")
    discover.add_argument("--home", help="home directory to search (default: yours)")
    discover.add_argument("--cwd", help="workspace directory (default: current)")
    discover.add_argument("--platform", help="platform override: darwin, win32, linux")
    discover.add_argument("--all", action="store_true",
                          help="show every checked location, not just found configs")
    discover.add_argument("--format", choices=("text", "json"), default="text")

    history = sub.add_parser("history", help="record snapshots and show trends")
    history_sub = history.add_subparsers(dest="history_command")
    record = history_sub.add_parser("record", help="append a snapshot")
    _add_common(record)
    record.add_argument("--history", default=".mcp-context-history.jsonl")
    record.add_argument("--label", default="")
    show = history_sub.add_parser("show", help="trend across snapshots")
    show.add_argument("--history", default=".mcp-context-history.jsonl")
    show.add_argument("--format", choices=("text", "json"), default="text")

    watch = sub.add_parser("watch", help="re-audit when config content changes")
    _add_common(watch)
    watch.add_argument("--interval", type=float, default=2.0)
    watch.add_argument("--iterations", type=int,
                       help="poll this many times then stop (default: until Ctrl-C)")
    watch.add_argument("--history", help="also append each audit to this history file")

    diff = sub.add_parser("diff", help="compare two configs in tokens")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument("--tokenizer", default="o200k_base")
    diff.add_argument("--format", choices=("text", "json"), default="text")
    diff.add_argument("--security", action="store_true",
                      help="also diff security findings: introduced, "
                           "resolved, persisting")
    diff.add_argument("--fail-on-new-severity", choices=SEVERITIES,
                      help="exit 1 if the change introduces a finding at "
                           "or above this severity (implies --security)")

    serve = sub.add_parser(
        "serve", help="run as an MCP server over stdio (audit as tools)")
    serve.add_argument("--transport", choices=("stdio",), default="stdio")

    policy = sub.add_parser("policy", help="policy packs: list or check")
    policy_sub = policy.add_subparsers(dest="policy_command")
    policy_sub.add_parser("list", help="list built-in policy packs")
    policy_check = policy_sub.add_parser("check", help="evaluate a policy")
    _add_common(policy_check)
    policy_check.add_argument("--policy", default="balanced",
                              help="pack name or JSON file (default balanced)")
    policy_check.add_argument("--plugin", action="append", default=[])
    policy_check.add_argument("--entry-point-plugins", action="store_true")
    policy_check.add_argument("--format", choices=("text", "json"),
                              default="text")
    policy_check.add_argument("--output", help="write report to this file")
    return parser


def _validate(args: argparse.Namespace) -> None:
    def bad(message: str) -> None:
        raise AuditError(message)

    if getattr(args, "context", 1) is not None and getattr(args, "context", 1) <= 0:
        bad("--context must be positive")
    if getattr(args, "probe_timeout", 1) <= 0:
        bad("--probe-timeout must be positive")
    for name in ("budget", "max_tools", "max_tool_tokens"):
        value = getattr(args, name, None)
        if value is not None and value < 0:
            bad(f"--{name.replace('_', '-')} cannot be negative")
    threshold = getattr(args, "overlap_threshold", None)
    if threshold is not None and not 0 <= threshold <= 1:
        bad("--overlap-threshold must be between 0 and 1")
    share = getattr(args, "max_context_share", None)
    if share is not None and not 0 <= share <= 1:
        bad("--max-context-share must be between 0 and 1")
    price = getattr(args, "price_per_1m", None)
    if price is not None and price < 0:
        bad("--price-per-1m cannot be negative")
    cached = getattr(args, "cached_price_per_1m", None)
    if cached is not None and cached < 0:
        bad("--cached-price-per-1m cannot be negative")
    if getattr(args, "calls", 1) <= 0:
        bad("--calls must be positive")
    rate = getattr(args, "cache_hit_rate", 0.0)
    if not 0 <= rate <= 1:
        bad("--cache-hit-rate must be between 0 and 1")
    optimize_budget_value = getattr(args, "optimize_budget", None)
    if optimize_budget_value is not None and optimize_budget_value < 0:
        bad("--optimize-budget cannot be negative")
    if getattr(args, "interval", 1) is not None and getattr(args, "interval", 1) <= 0:
        bad("--interval must be positive")
    iterations = getattr(args, "iterations", None)
    if iterations is not None and iterations <= 0:
        bad("--iterations must be positive")
    min_score = getattr(args, "min_score", None)
    if min_score is not None and not 0 <= min_score <= 100:
        bad("--min-score must be between 0 and 100")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = ("audit", "check", "subset", "diff", "compress", "simulate",
                "rewrite", "optimize", "discover", "history", "watch",
                "security", "serve", "policy", "-h", "--help", "--version")
    if argv and argv[0] not in commands:
        argv = ["audit", *argv]
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    try:
        _validate(args)
        if args.command == "serve":
            return serve_mcp()
        if args.command == "policy" and getattr(args, "policy_command", None) == "list":
            lines = ["Built-in policy packs:"]
            for name in sorted(BUILTIN_POLICIES):
                pack = BUILTIN_POLICIES[name]
                lines.append(f"  {name}: {pack['description']}")
            _emit("\n".join(lines), None)
            return 0
        if args.command == "policy" and not getattr(args, "policy_command", None):
            print("error: use `policy list` or `policy check`", file=sys.stderr)
            return 2
        if args.command == "diff":
            before = analyse(load_config(args.before), args.tokenizer)
            after = analyse(load_config(args.after), args.tokenizer)
            result = diff_audits(before, after)
            sec_diff = None
            if args.security or args.fail_on_new_severity:
                sec_diff = security_diff(before, after)
                result["security"] = sec_diff
            if args.format == "json":
                _emit(json.dumps(result, indent=2), None)
            else:
                sign = "+" if result["delta"] >= 0 else ""
                lines = [
                    (f"Tool context: {result['tokens_before']:,} -> {result['tokens_after']:,}"
                     f" tokens ({sign}{result['delta']:,})")
                ]
                lines += [f"  added   {item['tool']} ({item['tokens']:,})" for item in result["added"]]
                lines += [f"  removed {item['tool']} ({item['tokens']:,})" for item in result["removed"]]
                lines += [
                    f"  changed {item['tool']}: {item['tokens_before']:,} -> {item['tokens_after']:,}"
                    for item in result["changed"]
                ]
                text = "\n".join(lines)
                if sec_diff is not None:
                    text += "\n\n" + security_diff_text(sec_diff)
                _emit(text, None)
            if sec_diff is not None and args.fail_on_new_severity \
                    and security_diff_gate(sec_diff,
                                           args.fail_on_new_severity):
                return 1
            return 0

        if args.command == "discover":
            result = discover_configs(
                home=Path(args.home) if args.home else None,
                cwd=Path(args.cwd) if args.cwd else None,
                platform=args.platform,
            )
            if args.format == "json":
                _emit(json.dumps(result, indent=2), None)
            else:
                shown = result["checked"] if args.all else result["found"]
                lines = [f"Found {len(result['found'])} MCP config(s):"]
                for item in shown:
                    mark = "found" if item["exists"] else "     "
                    lines.append(f"  [{mark}] {item['client']}: {item['path']}")
                if not result["found"]:
                    lines.append("  none. Run with --all to see every checked location.")
                lines.append(result["note"])
                _emit("\n".join(lines), None)
            return 0 if result["found"] else 1

        if args.command == "history" and getattr(args, "history_command", None) == "show":
            trend = trend_report(load_history(args.history))
            _emit(json.dumps(trend, indent=2) if args.format == "json"
                  else trend_text(trend), None)
            return 0
        if args.command == "history" and not getattr(args, "history_command", None):
            print("error: use `history record` or `history show`", file=sys.stderr)
            return 2

        if args.command == "watch":
            def _print_event(event: dict[str, Any]) -> None:
                if event["event"] == "error":
                    print(f"watch: {event['error']}", file=sys.stderr)
                else:
                    delta = event["delta"]
                    suffix = f" ({delta:+,} tokens)" if delta is not None else ""
                    print(f"{event['timestamp']}  {event['total_tokens']:,} tokens, "
                          f"{event['tools']} tools{suffix}", flush=True)
            try:
                watch_configs(
                    args.configs, tokenizer=args.tokenizer, interval=args.interval,
                    iterations=args.iterations, history_path=args.history,
                    emit=_print_event,
                )
            except KeyboardInterrupt:
                return 0
            return 0

        configs = list(args.configs)
        if getattr(args, "discover", False):
            configs = _discovered_paths() + configs
        if not configs:
            print("error: pass at least one config, or use --discover", file=sys.stderr)
            return 2
        audit, notes = _load(configs, args.tokenizer, args.probe, args.probe_timeout)
        for note in notes:
            print(note, file=sys.stderr)

        if args.command == "policy":  # check
            plugin_result, policy_result = _plugins_and_policy(audit, args)
            if args.format == "json":
                payload = {"policy": policy_result}
                if plugin_result is not None:
                    payload["plugins"] = plugin_result
                _emit(json.dumps(payload, indent=2), args.output)
            else:
                text = policy_text(policy_result)
                if plugin_result is not None:
                    text += "\n" + plugin_text(plugin_result)
                _emit(text, args.output)
            return 0 if policy_result["passed"] else 1

        if args.command == "security":
            report = security_report(audit)
            plugin_result, policy_result = _plugins_and_policy(
                audit, args, security=report)
            if args.format == "json":
                payload = dict(report)
                if plugin_result is not None:
                    payload["plugins"] = plugin_result
                if policy_result is not None:
                    payload["policy"] = policy_result
                _emit(json.dumps(payload, indent=2), args.output)
            elif args.format == "sarif":
                _emit(json.dumps(
                    sarif_report(audit, security=report, version=__version__),
                    indent=2), args.output)
            else:
                text = security_text(report, only_findings=args.only_findings)
                if plugin_result is not None:
                    text += "\n" + plugin_text(plugin_result)
                if policy_result is not None:
                    text += "\n" + policy_text(policy_result)
                _emit(text, args.output)
            if args.fail_on_severity and security_gate(
                    report, args.fail_on_severity):
                return 1
            if policy_result is not None and not policy_result["passed"]:
                return 1
            return 0

        if args.command == "check":
            gate = _gate_from_args(audit, args)
            security = None
            if args.security or args.fail_on_severity:
                security = security_report(audit)
                if args.fail_on_severity:
                    gate.failures.extend(
                        f"security: {failure}" for failure in
                        security_gate(security, args.fail_on_severity))
                    gate.passed = not gate.failures
            plugin_result, policy_result = _plugins_and_policy(
                audit, args, security=security)
            if policy_result is not None and not policy_result["passed"]:
                gate.failures.extend(
                    f"policy {policy_result['policy']}: {name}"
                    for name in policy_result["failures"])
                gate.passed = False
            if args.format == "sarif":
                _emit(json.dumps(
                    sarif_report(audit, find_overlaps(audit), gate=gate,
                                 version=__version__, security=security),
                    indent=2), args.output)
            elif args.format == "json":
                payload: dict[str, Any] = {"summary": audit.summary(), "gate": gate.to_dict()}
                if security is not None:
                    payload["security"] = security
                if plugin_result is not None:
                    payload["plugins"] = plugin_result
                if policy_result is not None:
                    payload["policy"] = policy_result
                _emit(json.dumps(payload, indent=2), args.output)
            else:
                text = text_report(audit, gate=gate, context_window=args.context)
                if security is not None:
                    text += "\n" + security_text(security)
                if plugin_result is not None:
                    text += "\n" + plugin_text(plugin_result)
                if policy_result is not None:
                    text += "\n" + policy_text(policy_result)
                _emit(text, args.output)
            return 0 if gate.passed else 1

        if args.command == "subset":
            overlaps = find_overlaps(audit)
            result = recommend_subset(audit, needs=args.need, budget=args.budget, overlaps=overlaps)
            if args.format == "json":
                _emit(json.dumps(result.to_dict(), indent=2), None)
            else:
                _emit(text_report(audit, overlaps=overlaps, subset=result,
                                  context_window=args.context), None)
            return 1 if result.uncovered else 0

        if args.command == "compress":
            report = compression_report(audit)
            if args.format == "manifest":
                _emit(json.dumps(compressed_manifest(audit), indent=2), args.output)
            elif args.format == "json":
                _emit(json.dumps(report, indent=2), args.output)
            else:
                _emit(text_report(audit, compression=report,
                                  context_window=args.context), args.output)
            return 0

        if args.command == "history":  # record
            record = snapshot(audit, label=args.label)
            append_history(args.history, record)
            print(f"Recorded {record['total_tokens']:,} tokens, {record['tools']} tools "
                  f"to {args.history}")
            return 0

        if args.command == "simulate":
            simulation = simulate_routing(audit, intents=_load_intents(args.intents))
            _emit(json.dumps(simulation, indent=2) if args.format == "json"
                  else simulation_text(simulation), args.output)
            return 0

        if args.command == "rewrite":
            overlaps_rw = find_overlaps(audit)
            if args.format == "manifest":
                _emit(json.dumps(rewritten_manifest(audit, overlaps_rw), indent=2),
                      args.output)
            else:
                report = rewrite_report(audit, overlaps=overlaps_rw,
                                        min_score=args.min_score)
                _emit(json.dumps(report, indent=2) if args.format == "json"
                      else rewrite_text(report), args.output)
            return 0

        if args.command == "optimize":
            result = optimize_budget(audit, budget=args.budget, needs=args.need)
            _emit(json.dumps(result, indent=2) if args.format == "json"
                  else optimizer_text(result), args.output)
            return 0 if result["feasible"] and not result["uncovered_needs"] else 1

        overlaps = find_overlaps(audit, threshold=args.overlap_threshold)
        subset_result = None
        if args.subset or args.need:
            subset_result = recommend_subset(
                audit, needs=args.need, budget=args.budget, overlaps=overlaps)
        gate = budget_gate(audit, budget=args.budget) if args.budget else None
        compression = compression_report(audit) if args.compress else None
        deferred = deferred_loading_simulation(audit) if args.deferred else None
        cost = (cost_model(audit, args.price_per_1m, calls=args.calls,
                           cache_hit_rate=args.cache_hit_rate,
                           cached_price_per_1m=args.cached_price_per_1m)
                if args.price_per_1m is not None else None)
        simulation = (simulate_routing(audit, intents=_load_intents(args.intents))
                      if args.simulate or args.intents else None)
        rewrites = rewrite_report(audit, overlaps=overlaps) if args.rewrite else None
        optimization = (optimize_budget(audit, budget=args.optimize_budget,
                                        needs=args.need, overlaps=overlaps)
                        if args.optimize_budget is not None else None)
        security = (security_report(audit)
                    if args.security or args.fail_on_severity else None)
        security_failures = (security_gate(security, args.fail_on_severity)
                             if security is not None
                             and args.fail_on_severity else [])
        plugin_result, policy_result = _plugins_and_policy(
            audit, args, security=security)
        if security is not None and args.format in ("csv", "html"):
            print("note: security findings are not in csv/html output; "
                  "use text, json, markdown or sarif", file=sys.stderr)
        if args.format == "json":
            payload = audit.to_dict(overlaps)
            if subset_result is not None:
                payload["subset"] = subset_result.to_dict()
            if gate is not None:
                payload["gate"] = gate.to_dict()
            if compression is not None:
                payload["compression"] = compression
            if deferred is not None:
                payload["deferred_loading"] = deferred
            if cost is not None:
                payload["cost"] = cost
            if simulation is not None:
                payload["simulation"] = simulation
            if rewrites is not None:
                payload["rewrites"] = rewrites
            if optimization is not None:
                payload["optimization"] = optimization
            if security is not None:
                payload["security"] = security
            if plugin_result is not None:
                payload["plugins"] = plugin_result
            if policy_result is not None:
                payload["policy"] = policy_result
            _emit(json.dumps(payload, indent=2), args.output)
        elif args.format == "sarif":
            _emit(json.dumps(
                sarif_report(audit, overlaps, gate=gate, version=__version__,
                             security=security),
                indent=2), args.output)
        elif args.format == "markdown":
            markdown = markdown_report(audit, overlaps, gate=gate,
                                       compression=compression, cost=cost)
            if security is not None:
                markdown += ("\n## Tool security (heuristic static scan)\n\n"
                             "```text\n" + security_text(security) + "```\n")
            if plugin_result is not None:
                markdown += "\n```text\n" + plugin_text(plugin_result) + "```\n"
            if policy_result is not None:
                markdown += "\n```text\n" + policy_text(policy_result) + "```\n"
            _emit(markdown, args.output)
        elif args.format == "csv":
            _emit(csv_report(audit), args.output)
        elif args.format == "html":
            _emit(html_report(audit, overlaps), args.output)
        else:
            text = text_report(audit, overlaps=overlaps, subset=subset_result, gate=gate,
                               context_window=args.context, compression=compression,
                               cost=cost, deferred=deferred)
            if simulation is not None:
                text += "\n" + simulation_text(simulation)
            if rewrites is not None:
                text += "\n" + rewrite_text(rewrites)
            if optimization is not None:
                text += "\n" + optimizer_text(optimization)
            if security is not None:
                text += "\n" + security_text(security)
            if plugin_result is not None:
                text += "\n" + plugin_text(plugin_result)
            if policy_result is not None:
                text += "\n" + policy_text(policy_result)
            _emit(text, args.output)
        if security_failures:
            return 1
        if policy_result is not None and not policy_result["passed"]:
            return 1
        return 1 if gate is not None and not gate.passed else 0
    except AuditError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:  # pragma: no cover
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
