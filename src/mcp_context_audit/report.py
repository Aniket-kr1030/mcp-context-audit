"""Text, CSV and single-file HTML reports."""
from __future__ import annotations

import csv
import html
import io
from typing import Any

from .analysis import GateResult, Subset
from .core import Audit


def text_report(
    audit: Audit,
    overlaps: list[dict[str, Any]] | None = None,
    subset: Subset | None = None,
    gate: GateResult | None = None,
    context_window: int | None = None,
    compression: dict[str, Any] | None = None,
    cost: dict[str, Any] | None = None,
    deferred: dict[str, Any] | None = None,
) -> str:
    summary = audit.summary()
    lines = [
        "mcp-context-audit",
        f"Source: {summary['source'] or 'config'}  Tokenizer: {summary['tokenizer']}",
        (f"{summary['servers']} servers, {summary['tools']} tools, "
         f"{summary['total_tokens']:,} tokens of tool context before your first prompt"),
    ]
    if context_window:
        share = audit.total_tokens / context_window if context_window else 0
        lines.append(f"That is {share:.1%} of a {context_window:,} token context window.")
    lines.append("")
    for server in audit.servers:
        share = server.tokens / audit.total_tokens if audit.total_tokens else 0
        lines.append(f"{server.name}: {server.tokens:,} tokens ({share:.0%}), {len(server.tools)} tools")
        for tool in server.tools:
            lines.append(f"  {tool.tokens:>6,}  score {tool.score:>3}  {tool.name}")
            for flag in tool.flags:
                lines.append(f"          - {flag}")
        if not server.tools:
            lines.append("  (no embedded tool definitions; run with --probe to ask the server)")
    if overlaps:
        lines += ["", "Likely confusable pairs:"]
        for overlap in overlaps:
            suffix = (f" | keep {overlap['suggested_keep']}, dropping the other saves"
                      f" {overlap['tokens_saved_if_dropped']:,} tokens"
                      if overlap.get("suggested_drop") else "")
            lines.append(
                f"  {' vs '.join(overlap['tools'])}: {'; '.join(overlap['reasons'])}{suffix}"
            )
    if subset is not None:
        lines += [
            "",
            (f"Minimal subset: keep {len(subset.keep)} tools ({subset.keep_tokens:,} tokens), "
             f"drop {len(subset.drop)} (saves {subset.saved_tokens:,} tokens)"),
        ]
        for tool in subset.keep:
            lines.append(f"  keep  {tool.qualified_name} ({tool.tokens:,})")
        for tool in subset.drop:
            lines.append(f"  drop  {tool.qualified_name} ({tool.tokens:,})")
        if subset.uncovered:
            lines.append(f"  uncovered needs: {', '.join(subset.uncovered)}")
    if compression:
        lines += ["", (f"Compression (safe + review): {compression['total_tokens']:,} -> "
                       f"{compression['compressed_tokens']:,} tokens, saves "
                       f"{compression['tokens_saved']:,} ({compression['saving_share']:.0%})")]
        for item in compression["suggestions"][:10]:
            lines.append(f"  {item['tool']} {item['kind']} [{item['risk']}]: "
                         f"saves {item['tokens_saved']:,} ({item['detail']})")
    if deferred:
        lines += ["", (f"Deferred loading: {deferred['deferred_upfront_tokens']:,} tokens "
                       f"upfront instead of {deferred['full_tokens']:,} "
                       f"(saves {deferred['tokens_saved_upfront']:,}, "
                       f"{deferred['saving_share']:.0%})")]
    if cost:
        lines += ["", (f"Cost at ${cost['price_per_1m_input_tokens']}/1M input tokens: "
                       f"${cost['cost_per_call_usd']:.6f}/call, "
                       f"${cost['cost_per_1k_calls_usd']:.4f} per 1,000 calls, "
                       f"${cost['cost_for_calls_usd']:.4f} for {cost['calls']:,} calls")]
    if gate is not None:
        lines += ["", "Budget gate: " + ("PASS" if gate.passed else "FAIL")]
        lines += [f"  FAIL: {failure}" for failure in gate.failures]
        lines += [f"  warn: {warning}" for warning in gate.warnings]
    return "\n".join(lines) + "\n"


def csv_report(audit: Audit) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["server", "tool", "tokens", "share_of_total", "quality_score", "flags"])
    total = audit.total_tokens or 1
    for tool in audit.tools:
        writer.writerow([
            tool.server, tool.name, tool.tokens,
            f"{tool.tokens / total:.4f}", tool.score, "; ".join(tool.flags),
        ])
    return buffer.getvalue()


def html_report(audit: Audit, overlaps: list[dict[str, Any]] | None = None) -> str:
    summary = audit.summary()
    max_tokens = max((tool.tokens for tool in audit.tools), default=1) or 1
    rows = []
    for tool in sorted(audit.tools, key=lambda item: -item.tokens):
        width = max(1, round(100 * tool.tokens / max_tokens))
        flags = "".join(f"<li>{html.escape(flag)}</li>" for flag in tool.flags)
        rows.append(
            "<tr>"
            f"<td>{html.escape(tool.qualified_name)}<br><small>{html.escape(tool.description)}</small></td>"
            f"<td class='num'>{tool.tokens:,}</td>"
            f"<td><div class='bar' style='width:{width}%'></div></td>"
            f"<td class='num'>{tool.score}</td>"
            f"<td><ul>{flags}</ul></td>"
            "</tr>"
        )
    overlap_rows = "".join(
        "<li>" + html.escape(" vs ".join(item["tools"]))
        + ": " + html.escape("; ".join(item["reasons"])) + "</li>"
        for item in overlaps or []
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>mcp-context-audit report</title>
<style>
body{{font-family:system-ui,sans-serif;background:#0b0e14;color:#e6e6e6;margin:2rem}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:.4rem .6rem;border-bottom:1px solid #263}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
.bar{{height:14px;background:#f5a623;border-radius:3px;min-width:2px}}
ul{{margin:0;padding-left:1rem;font-size:.85em;color:#bbb}}
</style></head><body>
<h1>mcp-context-audit</h1>
<p>{summary['servers']} servers, {summary['tools']} tools,
<strong>{summary['total_tokens']:,}</strong> tokens of tool context
({html.escape(str(summary['tokenizer']))}) before your first prompt.</p>
<table><tr><th>Tool</th><th>Tokens</th><th>Share of largest</th><th>Score</th><th>Flags</th></tr>
{''.join(rows)}</table>
<h2>Likely confusable pairs</h2><ul>{overlap_rows or '<li>None found.</li>'}</ul>
<p>Day 2 of bullying GPUs into doing useful work.</p>
</body></html>
"""


def markdown_report(
    audit: Audit,
    overlaps: list[dict[str, Any]] | None = None,
    gate: GateResult | None = None,
    compression: dict[str, Any] | None = None,
    cost: dict[str, Any] | None = None,
) -> str:
    """PR-comment friendly markdown (GitHub step summary ready)."""
    summary = audit.summary()
    lines = [
        "## mcp-context-audit",
        "",
        (f"**{summary['total_tokens']:,} tokens** of tool context across "
         f"{summary['servers']} servers and {summary['tools']} tools "
         f"({summary['tokenizer']}), before the first prompt."),
        "",
        "| Server | Tools | Tokens |",
        "| --- | ---: | ---: |",
    ]
    for server in audit.servers:
        lines.append(f"| {server.name} | {len(server.tools)} | {server.tokens:,} |")
    if overlaps:
        lines += ["", "### Likely confusable pairs", ""]
        for item in overlaps:
            suffix = (f"(dropping one saves {item['tokens_saved_if_dropped']:,})"
                      if item.get("suggested_drop") else "(sharpen descriptions)")
            lines.append(
                f"- `{'` vs `'.join(item['tools'])}`: {'; '.join(item['reasons'])} {suffix}")
    if compression:
        lines += ["", "### Compression", "",
                  (f"Safe + review transforms: {compression['total_tokens']:,} -> "
                   f"{compression['compressed_tokens']:,} tokens "
                   f"(saves {compression['tokens_saved']:,}, "
                   f"{compression['saving_share']:.0%}).")]
        for item in compression["suggestions"][:10]:
            lines.append(f"- `{item['tool']}` {item['kind']} "
                         f"[{item['risk']}]: saves {item['tokens_saved']:,}")
    if cost:
        lines += ["", "### Cost", "",
                  (f"At ${cost['price_per_1m_input_tokens']}/1M input tokens: "
                   f"**${cost['cost_per_1k_calls_usd']:.4f} per 1,000 calls** "
                   f"in tool definitions alone.")]
    if gate is not None:
        lines += ["", f"Budget gate: **{'PASS' if gate.passed else 'FAIL'}**"]
        lines += [f"- FAIL: {failure}" for failure in gate.failures]
        lines += [f"- warn: {warning}" for warning in gate.warnings]
    return "\n".join(lines) + "\n"


def simulation_text(simulation: dict[str, Any]) -> str:
    lines = [
        (f"Wrong-tool simulation ({simulation['intent_source']}): "
         f"{simulation['correct']}/{simulation['intents']} routed correctly "
         f"({simulation['accuracy']:.0%}), mean margin {simulation['mean_margin']:.3f}, "
         f"{simulation['low_margin_wins']} low-margin wins"),
    ]
    for pair in simulation["confusion_pairs"][:10]:
        lines.append(
            f"  confused {pair['expected']} -> {pair['routed_to']} x{pair['count']}")
    risky = [item for item in simulation["tool_risk"] if (item["risk"] or 0) >= 0.3][:5]
    for item in risky:
        lines.append(
            f"  risk {item['risk']:.2f}  {item['tool']} "
            f"(accuracy {item['accuracy']}, mean margin {item['mean_margin']})")
    lines.append(f"  note: {simulation['note']}")
    return "\n".join(lines) + "\n"


def rewrite_text(report: dict[str, Any]) -> str:
    lines = [
        (f"Description rewrites: {len(report['suggestions'])} suggestion(s), "
         f"mean score {report['mean_score_before']} -> {report['mean_score_after']}, "
         f"token delta {report['token_delta_total']:+,}"),
    ]
    for item in report["suggestions"]:
        lines.append(
            f"  {item['tool']} [{item['confidence']}] score "
            f"{item['score_before']} -> {item['score_after']}, "
            f"tokens {item['token_delta']:+,}")
        lines.append(f"    now: {item['current_description'] or '(none)'}")
        lines.append(f"    try: {item['suggested_description']}")
        for param in item["parameter_suggestions"]:
            lines.append(f"    param {param['parameter']}: {param['suggested']}")
    lines.append(f"  note: {report['note']}")
    return "\n".join(lines) + "\n"


def optimizer_text(result: dict[str, Any]) -> str:
    if not result["feasible"]:
        return f"Budget optimizer: INFEASIBLE. {result['note']}\n"
    actions = result["actions"]
    lines = [
        (f"Budget optimizer ({result['method']}): "
         f"{result['total_tokens_before']:,} -> {result['total_tokens_after']:,} tokens "
         f"under a {result['budget']:,} budget "
         f"(headroom {result['headroom']:,}, utility retained "
         f"{result['utility_retained_share']:.0%})"),
        (f"  keep {actions['keep']}, compress {actions['compress']}, "
         f"defer {actions['defer']}, drop {actions['drop']}"),
    ]
    for item in result["plan"]:
        if item["action"] != "keep":
            mandatory = f" [mandatory for {item['mandatory_for']}]" if item["mandatory_for"] else ""
            lines.append(
                f"  {item['action']:>8}  {item['tool']}: "
                f"{item['tokens_before']:,} -> {item['tokens_after']:,}{mandatory}")
    if result["uncovered_needs"]:
        lines.append(f"  uncovered needs: {', '.join(result['uncovered_needs'])}")
    lines.append(f"  note: {result['note']}")
    return "\n".join(lines) + "\n"


def trend_text(trend: dict[str, Any]) -> str:
    latest = trend["latest"]
    lines = [
        (f"History: {trend['snapshots']} snapshot(s), {trend['direction']} "
         f"{trend['sparkline']}  latest {latest['total_tokens']:,} tokens, "
         f"{latest['tools']} tools ({latest['timestamp']})"),
    ]
    if trend["overall"]:
        overall = trend["overall"]
        lines.append(
            f"  overall {overall['tokens_before']:,} -> {overall['tokens_after']:,} "
            f"({overall['delta']:+,} tokens)")
    if trend["latest_step"]:
        step = trend["latest_step"]
        lines.append(
            f"  latest step {step['tokens_before']:,} -> {step['tokens_after']:,} "
            f"({step['delta']:+,} tokens, tools {step['tools_delta']:+,})")
    for mover in trend["biggest_movers"][:10]:
        lines.append(
            f"  {mover['change']:>7}  {mover['tool']}: "
            f"{mover['tokens_before']:,} -> {mover['tokens_after']:,} ({mover['delta']:+,})")
    return "\n".join(lines) + "\n"
