"""Wrong-tool risk simulation with a transparent lexical router.

This is deliberately not an LLM judge. It generates paraphrased intents
from each tool name (verb synonyms, so the intent rarely copies the
description), then routes each intent with TF-IDF cosine similarity over
tool names, descriptions and parameter names. If a simple lexical router
cannot tell two tools apart, their descriptions are not carrying enough
distinct signal, and a model faces the same ambiguity with better priors.
Treat the output as a confusion-risk ranking, not a measured model
accuracy. Supply your own labelled intents for a number you can defend.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any

from .core import Audit, AuditError, Tool

_STOPWORDS = {
    "the", "a", "an", "to", "of", "for", "and", "or", "in", "on", "with",
    "this", "that", "it", "is", "are", "be", "by", "from", "as", "at",
    "use", "using", "tool", "returns", "return", "given", "specified",
    "value", "data", "user", "please", "i", "me", "my", "want", "need",
}

# Verb paraphrases: the generated intent uses a synonym, so routing has to
# work from description signal instead of exact name matching.
_SYNONYMS = {
    "search": "find", "find": "lookup", "get": "fetch", "fetch": "retrieve",
    "list": "show", "show": "display", "create": "make", "make": "add",
    "delete": "remove", "remove": "erase", "update": "change",
    "edit": "modify", "read": "open", "write": "save", "send": "deliver",
    "run": "execute", "execute": "launch", "check": "verify",
    "query": "ask", "open": "view", "close": "shut", "add": "insert",
    "move": "relocate", "copy": "duplicate", "download": "pull",
    "upload": "push", "push": "publish", "merge": "combine",
    "describe": "explain", "apply": "enforce", "insert": "add",
    "publish": "release", "schedule": "book", "cancel": "cancel",
    "approve": "accept", "reject": "decline", "assign": "give",
    "label": "tag", "archive": "archive", "load": "open",
    "save": "store", "store": "remember", "remember": "save",
    "recall": "remember", "convert": "transform", "calculate": "compute",
    "fork": "copy", "comment": "reply",
}


def _stem(word: str) -> str:
    for suffix in ("ing", "edly", "edly", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


# Synonym groups collapse to one canonical token on both sides. Without
# this the router would punish "make an issue" vs create_issue for spelling,
# which no model does. With it, confusion reflects object overlap, which
# is the actual routing hazard.
_CANONICAL = {}
for _canonical, _group in {
    "create": ("create", "make", "add", "insert", "new"),
    "delete": ("delete", "remove", "erase", "destroy"),
    "update": ("update", "change", "edit", "modify"),
    "get": ("get", "fetch", "retrieve", "load"),
    "list": ("list", "show", "display"),
    "search": ("search", "find", "lookup"),
    "read": ("read", "open", "view"),
    "write": ("write", "save", "store"),
    "send": ("send", "deliver", "post"),
    "run": ("run", "execute", "launch"),
    "check": ("check", "verify", "validate"),
    "copy": ("copy", "duplicate", "clone", "fork"),
    "move": ("move", "relocate", "rename"),
    "merge": ("merge", "combine"),
    "publish": ("publish", "release", "push"),
    "approve": ("approve", "accept"),
    "reject": ("reject", "decline"),
    "label": ("label", "tag"),
    "remember": ("remember", "recall"),
    "calculate": ("calculate", "compute"),
    "convert": ("convert", "transform"),
    "schedule": ("schedule", "book"),
    "archive": ("archive",),
    "download": ("download", "pull"),
    "upload": ("upload",),
    "query": ("query", "ask"),
    "describe": ("describe", "explain"),
    "assign": ("assign",),
    "cancel": ("cancel",),
    "close": ("close", "shut"),
    "comment": ("comment", "reply"),
    "apply": ("apply", "enforce"),
}.items():
    for _word in _group:
        _CANONICAL[_word] = _canonical


def _tokens(text: str) -> list[str]:
    tokens = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) <= 2 or word in _STOPWORDS:
            continue
        tokens.append(_CANONICAL.get(word, _stem(word)))
    return tokens


def _name_words(tool: Tool) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", tool.name.lower()) if w]


def generate_intents(audit: Audit) -> list[dict[str, str]]:
    """Paraphrased intents derived from tool names and parameter names.

    Two intents per tool where possible: a synonym-verb paraphrase of the
    name, and the same request qualified by its first required parameter.
    The description is never copied into the intent.
    """
    intents: list[dict[str, str]] = []
    for tool in audit.tools:
        words = _name_words(tool)
        if not words:
            continue
        verb, rest = words[0], words[1:]
        paraphrase = _SYNONYMS.get(verb, verb)
        object_phrase = " ".join(rest) if rest else tool.server
        intents.append({
            "intent": f"{paraphrase} {object_phrase}".strip(),
            "expected": tool.qualified_name,
            "source": "generated:name-paraphrase",
        })
        required = tool.schema.get("required") or []
        properties = tool.schema.get("properties") or {}
        param = next((p for p in required if p in properties), None)
        if param and rest:
            intents.append({
                "intent": f"{paraphrase} {object_phrase} by {param.replace('_', ' ')}",
                "expected": tool.qualified_name,
                "source": "generated:name-plus-parameter",
            })
    return intents


def _tool_document(tool: Tool) -> list[str]:
    # Name words count triple: clients surface names prominently, and a
    # name that fights its own description is itself a routing hazard.
    tokens = _tokens(tool.name.replace("_", " ").replace("-", " ")) * 3
    tokens += _tokens(tool.description)
    properties = tool.schema.get("properties")
    if isinstance(properties, dict):
        for key, spec in properties.items():
            tokens += _tokens(key.replace("_", " "))
            if isinstance(spec, dict):
                tokens += _tokens(str(spec.get("description") or ""))
    return tokens


class _Router:
    """TF-IDF cosine router over the tool set. Deterministic, no network."""

    def __init__(self, tools: list[Tool]) -> None:
        self.tools = tools
        documents = [_tool_document(tool) for tool in tools]
        document_frequency: Counter[str] = Counter()
        for document in documents:
            document_frequency.update(set(document))
        total = max(len(documents), 1)
        self.idf = {
            word: math.log((total + 1) / (count + 1)) + 1.0
            for word, count in document_frequency.items()
        }
        self.vectors = [self._vector(document) for document in documents]

    def _vector(self, tokens: list[str]) -> dict[str, float]:
        counts = Counter(tokens)
        vector = {
            word: (1.0 + math.log(count)) * self.idf.get(word, 1.0)
            for word, count in counts.items()
        }
        norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
        return {word: value / norm for word, value in vector.items()}

    def route(self, intent: str) -> list[tuple[Tool, float]]:
        query = self._vector(_tokens(intent))
        scored = [
            (tool, sum(query.get(word, 0.0) * weight for word, weight in vector.items()))
            for tool, vector in zip(self.tools, self.vectors, strict=True)
        ]
        # Stable order on ties so identical tools split deterministically
        # and the confusion is visible instead of hidden by dict order.
        scored.sort(key=lambda item: (-item[1], item[0].qualified_name))
        return scored


def simulate_routing(
    audit: Audit,
    intents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Route intents and report accuracy, margins and confusion pairs.

    ``intents`` entries need ``intent`` and ``expected`` (a qualified
    ``server/tool`` name, or a bare tool name when it is unambiguous).
    Without intents, paraphrased intents are generated from tool names.
    """
    tools = audit.tools
    if not tools:
        raise AuditError("Cannot simulate routing: no tools in the audit.")
    supplied = intents is not None
    cases = list(intents) if supplied else generate_intents(audit)
    if not cases:
        raise AuditError("Cannot simulate routing: no intents to route.")

    by_qualified = {tool.qualified_name: tool for tool in tools}
    by_name: dict[str, list[Tool]] = defaultdict(list)
    for tool in tools:
        by_name[tool.name].append(tool)

    def resolve(expected: str) -> Tool:
        if expected in by_qualified:
            return by_qualified[expected]
        matches = by_name.get(expected, [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise AuditError(
                f"Expected tool {expected!r} is ambiguous across servers; "
                "use server/tool form."
            )
        raise AuditError(f"Expected tool {expected!r} is not in the audit.")

    router = _Router(tools)
    results: list[dict[str, Any]] = []
    confusions: Counter[tuple[str, str]] = Counter()
    per_tool: dict[str, dict[str, Any]] = {
        tool.qualified_name: {
            "tool": tool.qualified_name, "intents": 0, "correct": 0,
            "stolen_by": Counter(), "margins": [],
        }
        for tool in tools
    }
    correct = 0
    margins: list[float] = []
    for case in cases:
        intent = str(case.get("intent") or "").strip()
        expected_raw = str(case.get("expected") or "").strip()
        if not intent or not expected_raw:
            raise AuditError("Each intent needs non-empty intent and expected fields.")
        expected = resolve(expected_raw)
        ranked = router.route(intent)
        winner, winner_score = ranked[0]
        runner_up, runner_score = ranked[1] if len(ranked) > 1 else (None, 0.0)
        expected_score = next(score for tool, score in ranked if tool is expected)
        is_correct = winner is expected
        correct += int(is_correct)
        margin = winner_score - runner_score
        margins.append(margin)
        stats = per_tool[expected.qualified_name]
        stats["intents"] += 1
        stats["correct"] += int(is_correct)
        stats["margins"].append(round(margin, 4) if is_correct else round(expected_score - winner_score, 4))
        if not is_correct:
            confusions[(expected.qualified_name, winner.qualified_name)] += 1
            stats["stolen_by"][winner.qualified_name] += 1
        results.append({
            "intent": intent,
            "expected": expected.qualified_name,
            "routed_to": winner.qualified_name,
            "correct": is_correct,
            "winner_score": round(winner_score, 4),
            "expected_score": round(expected_score, 4),
            "margin": round(margin, 4),
            "runner_up": runner_up.qualified_name if runner_up else None,
            "source": str(case.get("source") or ("supplied" if supplied else "generated")),
        })

    tool_risk = []
    for stats in per_tool.values():
        count = stats["intents"]
        accuracy = stats["correct"] / count if count else None
        mean_margin = (
            round(sum(stats["margins"]) / len(stats["margins"]), 4)
            if stats["margins"] else None
        )
        # Risk blends outright misses with thin winning margins: a tool
        # that wins by a hair today loses when a sibling server is added.
        if count == 0:
            risk = None
        else:
            thin = max(0.0, 0.05 - (mean_margin or 0.0)) / 0.05
            risk = round(min(1.0, (1.0 - (accuracy or 0.0)) * 0.8 + thin * 0.2), 3)
        tool_risk.append({
            "tool": stats["tool"],
            "intents": count,
            "correct": stats["correct"],
            "accuracy": round(accuracy, 3) if accuracy is not None else None,
            "mean_margin": mean_margin,
            "risk": risk,
            "stolen_by": dict(stats["stolen_by"]),
        })
    tool_risk.sort(key=lambda item: (-(item["risk"] or 0), item["tool"]))

    qualified_counts = Counter(tool.qualified_name for tool in tools)
    duplicates = sorted(name for name, count in qualified_counts.items() if count > 1)
    return {
        "method": "tfidf-lexical-router",
        "duplicate_qualified_names": duplicates,
        "intent_source": "supplied" if supplied else "generated-paraphrases",
        "tools": len(tools),
        "intents": len(cases),
        "correct": correct,
        "accuracy": round(correct / len(cases), 3),
        "mean_margin": round(sum(margins) / len(margins), 4) if margins else 0.0,
        "low_margin_wins": sum(
            1 for result in results if result["correct"] and result["margin"] < 0.02
        ),
        "confusion_pairs": [
            {"expected": expected, "routed_to": routed, "count": count}
            for (expected, routed), count in confusions.most_common()
        ],
        "tool_risk": tool_risk,
        "results": results,
        "note": (
            "Lexical proxy, not a model measurement. Generated intents are "
            "name paraphrases; supply labelled intents from real traffic "
            "for a defensible accuracy number."
            + (" Duplicate qualified names are indistinguishable to any "
               "router and are listed separately." if duplicates else "")
        ),
    }
