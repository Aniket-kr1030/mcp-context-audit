"""Overlap detection, minimal-subset recommendation, budget gate and diff."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from .core import Audit, Tool

_STOPWORDS = {
    "the", "a", "an", "to", "of", "for", "and", "or", "in", "on", "with", "this",
    "that", "it", "is", "are", "be", "by", "from", "as", "at", "use", "using",
    "tool", "returns", "return", "given", "specified", "value", "data", "user",
}


def _words(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) > 2 and word not in _STOPWORDS
    }


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def find_overlaps(audit: Audit, threshold: float = 0.45) -> list[dict[str, Any]]:
    """Pairs of tools a model is likely to confuse with each other."""
    tools = audit.tools
    word_sets = [_words(f"{tool.name} {tool.description}") for tool in tools]
    if len(tools) >= 4:
        # Boilerplate repeated in most descriptions (shared guidance text)
        # is not a routing signal. Drop corpus-common words before scoring,
        # or every verbose tool looks like every other verbose tool.
        frequency: dict[str, int] = {}
        for words in word_sets:
            for word in words:
                frequency[word] = frequency.get(word, 0) + 1
        common = {word for word, count in frequency.items()
                  if count > 0.6 * len(tools)}
        if common:
            word_sets = [words - common for words in word_sets]
    param_sets = [
        set((tool.schema.get("properties") or {}).keys()) if isinstance(tool.schema, dict) else set()
        for tool in tools
    ]
    # Candidate pairs via prefix filtering: two word sets with Jaccard
    # similarity at or above the threshold must share a word in their
    # rarest-first prefixes, so common words (path, query, search) never
    # generate quadratic candidate pairs. Identical names are indexed
    # separately because they count as overlap regardless of wording.
    candidates: set[tuple[int, int]] = set()
    if threshold <= 0:
        candidates = {(i, j) for i in range(len(tools))
                      for j in range(i + 1, len(tools))}
    else:
        frequency: dict[str, int] = {}
        for words in word_sets:
            for word in words:
                frequency[word] = frequency.get(word, 0) + 1
        posting: dict[str, list[int]] = {}
        for idx, words in enumerate(word_sets):
            if not words:
                continue
            ordered = sorted(words, key=lambda w: (frequency[w], w))
            prefix_len = len(ordered) - math.ceil(threshold * len(ordered)) + 1
            for word in ordered[:max(1, prefix_len)]:
                posting.setdefault(word, []).append(idx)
        for members in posting.values():
            for a in range(len(members)):
                for b in range(a + 1, len(members)):
                    candidates.add((members[a], members[b]))
    by_name: dict[str, list[int]] = {}
    for idx, tool in enumerate(tools):
        by_name.setdefault(tool.name.lower(), []).append(idx)
    for members in by_name.values():
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                candidates.add((members[a], members[b]))
    overlaps: list[dict[str, Any]] = []
    for i, j in sorted(candidates):
        if True:
            left, right = tools[i], tools[j]
            reasons: list[str] = []
            similarity = _jaccard(word_sets[i], word_sets[j])
            if left.name.lower() == right.name.lower() and threshold <= 1.0:
                similarity = 1.0
                reasons.append("identical tool name on two servers")
            if similarity >= threshold:
                reasons.append(f"description/name word overlap {similarity:.0%}")
            param_similarity = _jaccard(param_sets[i], param_sets[j])
            if param_sets[i] and param_similarity >= 0.8 and similarity >= max(0.25, threshold):
                reasons.append(f"parameter overlap {param_similarity:.0%}")
            if reasons:
                keep = left if (left.score, -left.tokens) >= (right.score, -right.tokens) else right
                drop = right if keep is left else left
                # Sibling tools on one server are usually distinct operations
                # (list_issues vs list_pull_requests). Flag the confusion
                # risk, but only suggest dropping across servers or on an
                # identical name, where one really can replace the other.
                droppable = left.server != right.server or left.name.lower() == right.name.lower()
                if not droppable:
                    reasons.append("same server: sharpen descriptions, do not drop")
                overlaps.append(
                    {
                        "tools": [left.qualified_name, right.qualified_name],
                        "similarity": round(max(similarity, param_similarity if reasons else 0), 3),
                        "reasons": reasons,
                        "suggested_keep": keep.qualified_name,
                        "suggested_drop": drop.qualified_name if droppable else None,
                        "tokens_saved_if_dropped": drop.tokens if droppable else 0,
                    }
                )
    overlaps.sort(key=lambda item: -item["tokens_saved_if_dropped"])
    return overlaps


@dataclass
class Subset:
    keep: list[Tool] = field(default_factory=list)
    drop: list[Tool] = field(default_factory=list)
    covered: list[str] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)
    budget: int | None = None

    @property
    def keep_tokens(self) -> int:
        return sum(tool.tokens for tool in self.keep)

    @property
    def saved_tokens(self) -> int:
        return sum(tool.tokens for tool in self.drop)

    def to_dict(self) -> dict[str, Any]:
        return {
            "budget": self.budget,
            "keep": [tool.qualified_name for tool in self.keep],
            "drop": [tool.qualified_name for tool in self.drop],
            "keep_tokens": self.keep_tokens,
            "saved_tokens": self.saved_tokens,
            "covered_needs": self.covered,
            "uncovered_needs": self.uncovered,
        }


def recommend_subset(
    audit: Audit,
    needs: list[str] | None = None,
    budget: int | None = None,
    overlaps: list[dict[str, Any]] | None = None,
) -> Subset:
    """Greedy set cover over stated needs, or duplicate/low-quality pruning.

    With needs (keywords like "search files"), picks the cheapest tools that
    cover each need. Without needs, drops the weaker side of every overlap
    pair and tools scoring under 40, which is the safe default diet.
    """
    tools = audit.tools
    needs = [need.strip().lower() for need in needs or [] if need.strip()]
    if needs:
        remaining = set(needs)
        chosen: list[Tool] = []
        pool = list(tools)
        spent = 0
        while remaining and pool:
            def gain(tool: Tool, remaining=remaining) -> tuple[float, int]:
                haystack = f"{tool.name} {tool.description}".lower()
                hits = sum(1 for need in remaining if need in haystack)
                density = hits / math.sqrt(max(tool.tokens, 1)) if hits else 0.0
                return (density, tool.score)

            best = max(pool, key=gain)
            haystack = f"{best.name} {best.description}".lower()
            hits = {need for need in remaining if need in haystack}
            if not hits:
                break
            if budget is not None and spent + best.tokens > budget and chosen:
                break
            chosen.append(best)
            pool.remove(best)
            spent += best.tokens
            remaining -= hits
        return Subset(
            keep=chosen,
            drop=[tool for tool in tools if id(tool) not in {id(t) for t in chosen}],
            covered=sorted(set(needs) - remaining),
            uncovered=sorted(remaining),
            budget=budget,
        )

    # Identity based: duplicate qualified names must not drop both copies
    # when only the weaker one was suggested.
    by_qualified: dict[str, list[Tool]] = {}
    for tool in tools:
        by_qualified.setdefault(tool.qualified_name, []).append(tool)
    drop_ids: set[int] = set()
    for overlap in overlaps if overlaps is not None else find_overlaps(audit):
        if not overlap.get("suggested_drop"):
            continue
        keepers = by_qualified.get(overlap["suggested_keep"], [])
        if any(id(tool) in drop_ids for tool in keepers) and len(keepers) == 1:
            continue
        candidates = [t for t in by_qualified.get(overlap["suggested_drop"], [])
                      if id(t) not in drop_ids]
        if candidates:
            drop_ids.add(id(min(candidates, key=lambda t: (t.score, -t.tokens))))
    for tool in tools:
        if tool.score < 40:
            drop_ids.add(id(tool))
    keep = [tool for tool in tools if id(tool) not in drop_ids]
    if budget is not None:
        keep.sort(key=lambda tool: -(tool.score / max(tool.tokens, 1)))
        trimmed: list[Tool] = []
        spent = 0
        for tool in keep:
            if spent + tool.tokens <= budget or not trimmed:
                trimmed.append(tool)
                spent += tool.tokens
        keep = trimmed
    return Subset(
        keep=keep,
        drop=[tool for tool in tools if id(tool) not in {id(t) for t in keep}],
        budget=budget,
    )


@dataclass
class GateResult:
    passed: bool
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "failures": self.failures, "warnings": self.warnings}


def budget_gate(
    audit: Audit,
    budget: int | None = None,
    max_tools: int | None = None,
    min_score: int | None = None,
    max_tool_tokens: int | None = None,
    context_window: int | None = None,
    max_context_share: float | None = None,
) -> GateResult:
    failures: list[str] = []
    warnings: list[str] = []
    total = audit.total_tokens
    if budget is not None and total > budget:
        failures.append(f"total tool context {total} tokens exceeds budget {budget}")
    if max_tools is not None and audit.tool_count > max_tools:
        failures.append(f"{audit.tool_count} tools exceeds limit {max_tools}")
    if context_window and max_context_share is not None:
        share = total / context_window
        if share > max_context_share:
            failures.append(
                f"tools take {share:.1%} of a {context_window} token window, limit {max_context_share:.1%}"
            )
    for tool in audit.tools:
        if min_score is not None and tool.score < min_score:
            failures.append(f"{tool.qualified_name} quality score {tool.score} below {min_score}")
        if max_tool_tokens is not None and tool.tokens > max_tool_tokens:
            failures.append(f"{tool.qualified_name} costs {tool.tokens} tokens, limit {max_tool_tokens}")
    empty = [server.name for server in audit.servers if not server.tools]
    if empty:
        warnings.append(
            "no tool definitions found for: " + ", ".join(empty)
            + " (embed tools in the config or run with --probe)"
        )
    if not audit.tools:
        warnings.append("no tools audited: token totals cover embedded definitions only")
    return GateResult(passed=not failures, failures=failures, warnings=warnings)


def diff_audits(before: Audit, after: Audit) -> dict[str, Any]:
    """What changed between two configs, in tokens a model would feel."""
    def _aggregate(audit: Audit) -> dict[str, Tool]:
        merged: dict[str, Tool] = {}
        for tool in audit.tools:
            if tool.qualified_name in merged:
                existing = merged[tool.qualified_name]
                merged[tool.qualified_name] = Tool(
                    server=existing.server, name=existing.name,
                    tokens=existing.tokens + tool.tokens)
            else:
                merged[tool.qualified_name] = tool
        return merged

    before_map = _aggregate(before)
    after_map = _aggregate(after)
    added = sorted(set(after_map) - set(before_map))
    removed = sorted(set(before_map) - set(after_map))
    changed = [
        {
            "tool": name,
            "tokens_before": before_map[name].tokens,
            "tokens_after": after_map[name].tokens,
            "delta": after_map[name].tokens - before_map[name].tokens,
        }
        for name in sorted(set(before_map) & set(after_map))
        if before_map[name].tokens != after_map[name].tokens
    ]
    return {
        "tokens_before": before.total_tokens,
        "tokens_after": after.total_tokens,
        "delta": after.total_tokens - before.total_tokens,
        "added": [{"tool": name, "tokens": after_map[name].tokens} for name in added],
        "removed": [{"tool": name, "tokens": before_map[name].tokens} for name in removed],
        "changed": changed,
    }
