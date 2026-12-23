"""Deterministic description rewrite suggestions.

Suggestions are assembled only from evidence already in the config: the
tool name, its parameters, its existing description, and the tools it is
confusable with. Nothing about behaviour is invented. Where the config
does not say what a tool returns, the suggestion carries an explicit
``[state what it returns]`` placeholder for a human to fill in, and the
suggestion is labelled ``needs-human`` instead of pretending otherwise.
Every suggestion is rescored and recounted so the trade is visible.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from .analysis import find_overlaps
from .core import Audit, Tool, count_tokens, quality_flags

_VAGUE = ("stuff", "things", "etc", "various", "do stuff", "utility", "handle", "manage")
_VERB_PHRASES = {
    "get": "Get", "list": "List", "search": "Search", "create": "Create",
    "update": "Update", "delete": "Delete", "read": "Read", "write": "Write",
    "send": "Send", "fetch": "Fetch", "run": "Run", "check": "Check",
    "convert": "Convert", "calculate": "Calculate", "find": "Find",
    "open": "Open", "close": "Close", "add": "Add", "remove": "Remove",
    "edit": "Edit", "move": "Move", "copy": "Copy", "download": "Download",
    "upload": "Upload", "query": "Query", "execute": "Execute",
    "push": "Push", "merge": "Merge", "fork": "Fork", "comment": "Comment on",
    "describe": "Describe", "apply": "Apply", "insert": "Insert",
    "publish": "Publish", "schedule": "Schedule", "cancel": "Cancel",
    "approve": "Approve", "reject": "Reject", "assign": "Assign",
    "label": "Label", "archive": "Archive", "return": "Return",
    "show": "Show", "load": "Load", "save": "Save", "store": "Store",
    "remember": "Remember", "recall": "Recall",
}


def _name_words(tool: Tool) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", tool.name.lower()) if w]


def _clean_sentence(text: str) -> str:
    text = " ".join(text.split()).strip()
    for vague in sorted(_VAGUE, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(vague)}\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,;")
    return text


def _first_sentence(text: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    return parts[0].strip() if parts else ""


def _param_suggestions(tool: Tool) -> list[dict[str, Any]]:
    suggestions: list[dict[str, Any]] = []
    properties = tool.schema.get("properties")
    if not isinstance(properties, dict):
        return suggestions
    required = set(tool.schema.get("required") or [])
    for key, spec in sorted(properties.items()):
        if not isinstance(spec, dict):
            continue
        existing = str(spec.get("description") or "").strip()
        plain = key.replace("_", " ").replace("-", " ")
        if existing and existing.rstrip(".").lower() not in {plain.lower(), key.lower()}:
            continue
        generic = key.lower() in {"input", "data", "options", "value", "message",
                                  "content", "text", "name", "id", "type"}
        pieces = [plain[:1].upper() + plain[1:]]
        if generic:
            pieces.append(f"[describe what {plain} means here]")
        enum = spec.get("enum")
        if isinstance(enum, list) and enum:
            shown = ", ".join(str(value) for value in enum[:6])
            suffix = f", and {len(enum) - 6} more" if len(enum) > 6 else ""
            pieces.append(f"one of: {shown}{suffix}")
        elif spec.get("type"):
            pieces.append(f"({spec['type']})")
        if key in required:
            pieces.append("required")
        if "default" in spec:
            pieces.append(f"default {spec['default']!r}")
        suggestions.append({
            "parameter": key,
            "current": existing,
            "suggested": "; ".join(pieces) + ".",
            "basis": "parameter name, type, enum and required list from the schema",
            "needs_human": generic,
        })
    return suggestions


def _confusable_with(tool: Tool, overlaps: list[dict[str, Any]]) -> list[str]:
    others: list[str] = []
    for overlap in overlaps:
        if tool.qualified_name in overlap["tools"]:
            others.extend(name for name in overlap["tools"] if name != tool.qualified_name)
    return sorted(set(others))


def rewrite_suggestion(
    tool: Tool,
    overlaps: list[dict[str, Any]] | None = None,
    tokenizer: str = "o200k_base",
) -> dict[str, Any]:
    """One tool's suggested description, with before/after score and tokens."""
    words = _name_words(tool)
    verb = _VERB_PHRASES.get(words[0]) if words else None
    object_phrase = " ".join(words[1:]) if len(words) > 1 else ""
    existing_first = _clean_sentence(_first_sentence(tool.description))
    reasons: list[str] = []
    needs_human = False

    opening_verb = verb or (words[0].capitalize() if words else "Use")
    rebuilt = f"{opening_verb} {object_phrase}.".replace("  ", " ").strip()
    if not object_phrase:
        rebuilt = f"{opening_verb}."
    detail_is_useful = (
        len(existing_first) >= 30
        and any(word in existing_first.lower().split() for word in words)
    )
    if existing_first and len(existing_first) >= 30 and verb and \
            existing_first.lower().startswith(words[0]):
        opening = existing_first.rstrip(".") + "."
        reasons.append("kept the existing opening sentence, vague wording removed")
    elif detail_is_useful:
        opening = f"{rebuilt} {existing_first.rstrip('.')}."
        reasons.append("opening rebuilt from the tool name; existing detail kept after it")
    else:
        opening = rebuilt
        reasons.append(
            "opening rebuilt from the tool name as verb plus object; "
            "existing text carried no usable detail"
        )
        if not verb or not object_phrase:
            needs_human = True
            reasons.append("tool name alone does not say what it does; human detail needed")

    lowered = tool.description.lower()
    sentences = [opening]
    required = tool.schema.get("required") or []
    properties = tool.schema.get("properties") or {}
    required_known = [name for name in required if name in properties]
    if required_known and "use when" not in lowered:
        names = ", ".join(name.replace("_", " ") for name in required_known)
        sentences.append(f"Use when you have the {names}.")
        reasons.append("added when-to-use guidance from the required parameters")
    if "return" not in lowered:
        sentences.append("[state what it returns]")
        reasons.append("config never says what it returns; placeholder left for a human")
        needs_human = True
    confusable = _confusable_with(tool, overlaps or [])
    for other in confusable[:2]:
        sentences.append(f"Do not use for the job of {other}; use that tool instead.")
        reasons.append(f"added a do-not-use boundary against confusable {other}")

    suggested = " ".join(sentences)
    param_suggestions = _param_suggestions(tool)
    if any(item.get("needs_human") for item in param_suggestions):
        needs_human = True
        reasons.append("generic parameter names need a human to say what they mean")
    if param_suggestions:
        reasons.append(
            f"suggested descriptions for {len(param_suggestions)} parameter(s) "
            "from schema evidence"
        )

    variant = Tool(
        server=tool.server, name=tool.name, description=suggested,
        schema=copy.deepcopy(tool.schema), title=tool.title,
        output_schema=copy.deepcopy(tool.output_schema),
        annotations=copy.deepcopy(tool.annotations),
    )
    properties_copy = variant.schema.get("properties")
    if isinstance(properties_copy, dict):
        for item in param_suggestions:
            spec = properties_copy.get(item["parameter"])
            if isinstance(spec, dict):
                spec["description"] = item["suggested"]
    after_score, after_flags = quality_flags(variant)
    before_tokens = tool.tokens or count_tokens(tool.serialized(), tokenizer)
    after_tokens = count_tokens(variant.serialized(), tokenizer)
    return {
        "tool": tool.qualified_name,
        "current_description": tool.description,
        "suggested_description": suggested,
        "parameter_suggestions": param_suggestions,
        "confusable_with": confusable,
        "reasons": reasons,
        "confidence": "needs-human" if needs_human else "evidence-based",
        "score_before": tool.score,
        "score_after": after_score,
        "flags_after": after_flags,
        "tokens_before": before_tokens,
        "tokens_after": after_tokens,
        "token_delta": after_tokens - before_tokens,
    }


def rewrite_report(
    audit: Audit,
    overlaps: list[dict[str, Any]] | None = None,
    min_score: int = 100,
) -> dict[str, Any]:
    """Suggestions for every tool scoring below ``min_score``, worst first."""
    overlaps = find_overlaps(audit) if overlaps is None else overlaps
    targets = [tool for tool in audit.tools if tool.score < min_score]
    suggestions = [
        rewrite_suggestion(tool, overlaps=overlaps, tokenizer=audit.tokenizer)
        for tool in targets
    ]
    suggestions.sort(key=lambda item: (item["score_before"], item["tool"]))
    return {
        "tools_reviewed": len(audit.tools),
        "suggestions": suggestions,
        "token_delta_total": sum(item["token_delta"] for item in suggestions),
        "mean_score_before": round(
            sum(item["score_before"] for item in suggestions) / len(suggestions), 1
        ) if suggestions else None,
        "mean_score_after": round(
            sum(item["score_after"] for item in suggestions) / len(suggestions), 1
        ) if suggestions else None,
        "note": (
            "Suggestions use only name, schema and overlap evidence. "
            "needs-human entries contain a placeholder a person must fill "
            "before shipping; nothing here invents tool behaviour."
        ),
    }


def rewritten_manifest(audit: Audit, overlaps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Flat tools manifest with evidence-based suggestions applied.

    ``needs-human`` suggestions are not applied: a placeholder must never
    reach a model. Those tools keep their original description and are
    listed under ``skipped_needs_human``.
    """
    report = rewrite_report(audit, overlaps=overlaps)
    by_tool = {item["tool"]: item for item in report["suggestions"]}
    tools: list[dict[str, Any]] = []
    skipped: list[str] = []
    for tool in audit.tools:
        suggestion = by_tool.get(tool.qualified_name)
        schema = copy.deepcopy(tool.schema)
        description = tool.description
        if suggestion and suggestion["confidence"] == "evidence-based":
            description = suggestion["suggested_description"]
            properties = schema.get("properties")
            if isinstance(properties, dict):
                for item in suggestion["parameter_suggestions"]:
                    spec = properties.get(item["parameter"])
                    if isinstance(spec, dict):
                        spec["description"] = item["suggested"]
        elif suggestion:
            skipped.append(tool.qualified_name)
        entry: dict[str, Any] = {
            "server": tool.server,
            "name": tool.name,
            "description": description,
            "inputSchema": schema,
        }
        if tool.title:
            entry["title"] = tool.title
        tools.append(entry)
    return {"tools": tools, "skipped_needs_human": skipped}
