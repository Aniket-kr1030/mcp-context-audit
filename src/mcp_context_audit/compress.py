"""Schema compression suggestions with exact, measured token savings.

Every suggestion is produced by actually applying the transformation to a
copy of the tool and recounting tokens. Nothing is estimated. Each carries
a risk label: ``safe`` (no routing signal lost), ``review`` (a human should
check the wording still routes), or ``behaviour`` (changes defaults or
validation, so the server owner must agree).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from .core import Audit, Tool, count_tokens

_MAX_DESCRIPTION = 240
_MAX_PARAM_DESCRIPTION = 80


@dataclass
class Suggestion:
    tool: str
    kind: str
    detail: str
    risk: str
    tokens_before: int
    tokens_after: int

    @property
    def saved(self) -> int:
        return self.tokens_before - self.tokens_after

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "kind": self.kind,
            "detail": self.detail,
            "risk": self.risk,
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "tokens_saved": self.saved,
        }


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _strip_keys(schema: dict[str, Any], keys: set[str]) -> tuple[dict[str, Any], int]:
    """Strip schema keywords without touching parameter names.

    A parameter literally named "title" or "default" lives as a key of the
    properties map; deleting it would change the tool, not compress it.
    """
    cleaned = copy.deepcopy(schema)
    removed = 0

    def visit(node: Any) -> None:
        nonlocal removed
        if isinstance(node, dict):
            for key in list(node):
                if key in keys:
                    del node[key]
                    removed += 1
                elif key == "properties" and isinstance(node[key], dict):
                    for spec in node[key].values():
                        visit(spec)
                else:
                    visit(node[key])
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(cleaned)
    return cleaned, removed


def _first_sentences(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    kept = ""
    for sentence in sentences:
        candidate = f"{kept} {sentence}".strip()
        if len(candidate) > limit and kept:
            break
        kept = candidate
        if len(kept) >= limit:
            break
    return kept[:limit].rstrip() if kept else text[:limit].rstrip()


def _clone(tool: Tool, **changes: Any) -> Tool:
    data = {
        "server": tool.server, "name": tool.name, "description": tool.description,
        "schema": copy.deepcopy(tool.schema), "title": tool.title,
        "output_schema": copy.deepcopy(tool.output_schema),
        "annotations": copy.deepcopy(tool.annotations),
    }
    data.update(changes)
    return Tool(**data)


def _recount(tool: Tool, tokenizer: str) -> int:
    return count_tokens(tool.serialized(), tokenizer)


def tool_suggestions(tool: Tool, tokenizer: str = "o200k_base") -> list[Suggestion]:
    """All single-transformation suggestions for one tool, biggest saving first."""
    before = tool.tokens or _recount(tool, tokenizer)
    found: list[Suggestion] = []

    def add(kind: str, detail: str, risk: str, variant: Tool) -> None:
        after = _recount(variant, tokenizer)
        if after < before:
            found.append(Suggestion(tool.qualified_name, kind, detail, risk, before, after))

    schema, removed = _strip_keys(tool.schema, {"examples", "example"})
    if removed:
        add("strip-examples", f"remove {removed} example value(s) from the schema",
            "review", _clone(tool, schema=schema))

    schema, removed = _strip_keys(tool.schema, {"title", "$comment", "$id", "$schema"})
    if removed:
        add("strip-schema-metadata", f"remove {removed} title/$schema/$id field(s)",
            "safe", _clone(tool, schema=schema))

    schema, removed = _strip_keys(tool.schema, {"default"})
    if removed:
        add("strip-defaults", f"remove {removed} default value(s) the model rarely needs",
            "behaviour", _clone(tool, schema=schema))

    # Parameter descriptions that only repeat the parameter name.
    schema = copy.deepcopy(tool.schema)
    repeated = 0
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for key, spec in properties.items():
            if isinstance(spec, dict):
                description = str(spec.get("description") or "").strip().lower()
                plain = key.replace("_", " ").replace("-", " ").lower()
                if description and description.rstrip(".") in {plain, key.lower()}:
                    del spec["description"]
                    repeated += 1
    if repeated:
        add("strip-repeated-param-descriptions",
            f"remove {repeated} parameter description(s) that repeat the name",
            "safe", _clone(tool, schema=schema))

    # Long parameter descriptions trimmed to their first sentence.
    schema = copy.deepcopy(tool.schema)
    trimmed = 0
    for node in _walk(schema):
        description = node.get("description")
        if isinstance(description, str) and len(description) > _MAX_PARAM_DESCRIPTION \
                and node is not schema:
            node["description"] = _first_sentences(description, _MAX_PARAM_DESCRIPTION)
            trimmed += 1
    if trimmed:
        add("trim-param-descriptions",
            f"trim {trimmed} long parameter description(s) to the first sentence",
            "review", _clone(tool, schema=schema))

    if len(tool.description) > _MAX_DESCRIPTION:
        add("trim-description",
            f"trim description from {len(tool.description)} to about "
            f"{_MAX_DESCRIPTION} characters, keeping whole sentences",
            "review",
            _clone(tool, description=_first_sentences(tool.description, _MAX_DESCRIPTION)))

    if tool.title and tool.title.strip().lower() == tool.name.replace("_", " ").lower():
        add("strip-redundant-title", "title only repeats the tool name",
            "safe", _clone(tool, title=""))

    if tool.output_schema:
        add("drop-output-schema",
            "outputSchema is counted by some clients and ignored by others; "
            "dropping it saves this much where it is sent",
            "review", _clone(tool, output_schema={}))

    # Large enums: the model pays for every value on every call.
    for node in _walk(tool.schema):
        enum = node.get("enum")
        if isinstance(enum, list) and len(enum) > 20:
            schema = copy.deepcopy(tool.schema)
            for inner in _walk(schema):
                values = inner.get("enum")
                if isinstance(values, list) and len(values) > 20:
                    inner["enum"] = values[:20]
                    inner["description"] = (
                        str(inner.get("description") or "")
                        + f" ({len(values)} values total, first 20 shown)").strip()
            add("cap-large-enum",
                f"cap a {len(enum)}-value enum at 20 values plus a count note",
                "behaviour", _clone(tool, schema=schema))
            break

    found.sort(key=lambda item: -item.saved)
    return found


def compression_report(audit: Audit, tokenizer: str | None = None) -> dict[str, Any]:
    """Suggestions for the whole audit plus a combined, non-double-counted total.

    The combined total applies every ``safe`` and ``review`` transformation
    together and recounts, so overlapping savings are never double counted.
    """
    tokenizer = tokenizer or audit.tokenizer
    suggestions: list[Suggestion] = []
    for tool in audit.tools:
        suggestions.extend(tool_suggestions(tool, tokenizer))
    suggestions.sort(key=lambda item: -item.saved)

    compressed_tools = [apply_compression(tool, tokenizer) for tool in audit.tools]
    compressed_total = sum(_recount(tool, tokenizer) for tool in compressed_tools)
    return {
        "total_tokens": audit.total_tokens,
        "compressed_tokens": compressed_total,
        "tokens_saved": audit.total_tokens - compressed_total,
        "saving_share": round(
            (audit.total_tokens - compressed_total) / audit.total_tokens, 4)
        if audit.total_tokens else 0.0,
        "note": "combined total applies safe + review transforms together and recounts; "
                "behaviour-risk transforms are listed but not applied",
        "suggestions": [item.to_dict() for item in suggestions],
    }


def apply_compression(tool: Tool, tokenizer: str = "o200k_base",
                      include_behaviour: bool = False) -> Tool:
    """Return a compressed copy of a tool (safe + review transforms)."""
    schema, _ = _strip_keys(tool.schema, {"examples", "example", "title", "$comment", "$id", "$schema"})
    if include_behaviour:
        schema, _ = _strip_keys(schema, {"default"})
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for key, spec in properties.items():
            if isinstance(spec, dict):
                description = str(spec.get("description") or "").strip().lower()
                plain = key.replace("_", " ").replace("-", " ").lower()
                if description and description.rstrip(".") in {plain, key.lower()}:
                    del spec["description"]
    for node in _walk(schema):
        description = node.get("description")
        if isinstance(description, str) and len(description) > _MAX_PARAM_DESCRIPTION \
                and node is not schema:
            node["description"] = _first_sentences(description, _MAX_PARAM_DESCRIPTION)
    title = tool.title
    if title and title.strip().lower() == tool.name.replace("_", " ").lower():
        title = ""
    return _clone(
        tool,
        schema=schema,
        title=title,
        description=_first_sentences(tool.description, _MAX_DESCRIPTION)
        if len(tool.description) > _MAX_DESCRIPTION else tool.description,
    )


def compressed_manifest(audit: Audit, tokenizer: str | None = None) -> dict[str, Any]:
    """A flat tools manifest with compression applied, ready to diff or ship."""
    tokenizer = tokenizer or audit.tokenizer
    tools = []
    for tool in audit.tools:
        compressed = apply_compression(tool, tokenizer)
        entry: dict[str, Any] = {
            "server": compressed.server,
            "name": compressed.name,
            "description": compressed.description,
            "inputSchema": compressed.schema,
        }
        if compressed.title:
            entry["title"] = compressed.title
        tools.append(entry)
    return {"tools": tools}


@dataclass
class CostModel:
    """What fixed tool context costs at call volume. Prices are user-supplied."""

    total_tokens: int
    price_per_1m: float
    calls: int = 1000
    cache_hit_rate: float = 0.0
    cached_price_per_1m: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        cached_price = self.price_per_1m if self.cached_price_per_1m is None \
            else self.cached_price_per_1m
        blended = (1 - self.cache_hit_rate) * self.price_per_1m \
            + self.cache_hit_rate * cached_price
        per_call = self.total_tokens / 1_000_000 * blended
        return {
            "tool_tokens_per_call": self.total_tokens,
            "calls": self.calls,
            "price_per_1m_input_tokens": self.price_per_1m,
            "cache_hit_rate": self.cache_hit_rate,
            "cached_price_per_1m": cached_price,
            "blended_price_per_1m": round(blended, 6),
            "cost_per_call_usd": round(per_call, 6),
            "cost_per_1k_calls_usd": round(per_call * 1000, 4),
            "cost_for_calls_usd": round(per_call * self.calls, 4),
            "note": "tool definitions are input tokens on every call; "
                    "price is the one you supplied, not a live quote",
        }


def cost_model(audit: Audit, price_per_1m: float, calls: int = 1000,
               cache_hit_rate: float = 0.0,
               cached_price_per_1m: float | None = None) -> dict[str, Any]:
    return CostModel(audit.total_tokens, price_per_1m, calls,
                     cache_hit_rate, cached_price_per_1m).to_dict()


def deferred_loading_simulation(audit: Audit, tokenizer: str | None = None) -> dict[str, Any]:
    """Savings if only name + one-line description load upfront.

    Full schemas load on demand for the tools actually called. This is the
    deferred/tool-search pattern several clients now ship.
    """
    tokenizer = tokenizer or audit.tokenizer
    upfront = 0
    for tool in audit.tools:
        stub = f"{tool.name}\n{_first_sentences(tool.description, 120)}"
        upfront += count_tokens(stub, tokenizer)
    return {
        "full_tokens": audit.total_tokens,
        "deferred_upfront_tokens": upfront,
        "tokens_saved_upfront": audit.total_tokens - upfront,
        "saving_share": round((audit.total_tokens - upfront) / audit.total_tokens, 4)
        if audit.total_tokens else 0.0,
        "note": "upfront stub is name plus first sentence (max 120 chars); "
                "called tools still pay their full schema on demand",
    }
