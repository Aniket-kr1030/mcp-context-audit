"""Token budget optimizer: fit a tool set into a budget, least damage first.

Each tool gets four options with exact token costs: keep as is, compress
(safe plus review transforms, recounted), defer (name plus one line
upfront, full schema on demand), or drop. The optimizer maximises retained
utility subject to the upfront budget. Utility is transparent: description
quality, uniqueness (confusable tools are worth less at the margin), and
coverage of stated needs. Tools covering a stated need are mandatory at
their cheapest covering option before optimisation starts.

Exact dynamic programming is used while the state space is sane
(tools x budget). Beyond that a greedy utility-density pass runs and the
report says so, instead of pretending to be optimal.
"""
from __future__ import annotations

from typing import Any

from .analysis import find_overlaps
from .compress import apply_compression, deferred_loading_simulation
from .core import Audit, AuditError, Tool, count_tokens

_DP_CELL_LIMIT = 4_000_000
_OPTION_RANK = {"keep": 3, "compress": 2, "defer": 1, "drop": 0}


def _deferred_tokens(tool: Tool, tokenizer: str) -> int:
    from .compress import _first_sentences

    stub = f"{tool.name}\n{_first_sentences(tool.description, 120)}"
    return count_tokens(stub, tokenizer)


def _compressed_tokens(tool: Tool, tokenizer: str) -> int:
    return count_tokens(apply_compression(tool, tokenizer).serialized(), tokenizer)


def _utility(tool: Tool, confusable: set[str], needs: list[str]) -> float:
    utility = 0.4 + 0.6 * (tool.score / 100.0)
    if tool.qualified_name in confusable:
        utility *= 0.75
    haystack = f"{tool.name} {tool.description}".lower()
    if any(need in haystack for need in needs):
        utility += 0.5
    return round(utility, 4)


def _options(tool: Tool, tokenizer: str, utility: float) -> list[dict[str, Any]]:
    keep_tokens = tool.tokens or count_tokens(tool.serialized(), tokenizer)
    options = [
        {"action": "keep", "tokens": keep_tokens, "utility": utility},
        {"action": "compress", "tokens": _compressed_tokens(tool, tokenizer),
         "utility": round(utility * 0.97, 4)},
        {"action": "defer", "tokens": _deferred_tokens(tool, tokenizer),
         "utility": round(utility * 0.85, 4)},
        {"action": "drop", "tokens": 0, "utility": 0.0},
    ]
    # A pricier option that retains no more utility is never worth taking.
    pruned: list[dict[str, Any]] = []
    for option in sorted(options, key=lambda item: (item["tokens"], -item["utility"])):
        if pruned and option["utility"] <= max(item["utility"] for item in pruned):
            continue
        pruned.append(option)
    return pruned


def optimize_budget(
    audit: Audit,
    budget: int,
    needs: list[str] | None = None,
    overlaps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Best upfront-token plan at or under ``budget``."""
    if budget < 0:
        raise AuditError("Budget cannot be negative.")
    tools = audit.tools
    if not tools:
        raise AuditError("Cannot optimise: no tools in the audit.")
    needs = [need.strip().lower() for need in needs or [] if need.strip()]
    overlaps = find_overlaps(audit) if overlaps is None else overlaps
    confusable = {name for overlap in overlaps for name in overlap["tools"]}

    per_tool: list[dict[str, Any]] = []
    for tool in tools:
        utility = _utility(tool, confusable, needs)
        per_tool.append({
            "tool": tool,
            "utility": utility,
            "options": _options(tool, audit.tokenizer, utility),
        })

    # Mandatory coverage: for each need, the cheapest tool that covers it
    # must survive at least deferred, or the plan silently breaks the job.
    mandatory: dict[int, str] = {}
    uncovered: list[str] = []
    for need in needs:
        covering = [
            index for index, entry in enumerate(per_tool)
            if need in f"{entry['tool'].name} {entry['tool'].description}".lower()
        ]
        if not covering:
            uncovered.append(need)
            continue
        cheapest = min(
            covering,
            key=lambda index: min(
                option["tokens"] for option in per_tool[index]["options"]
                if option["action"] != "drop"
            ),
        )
        mandatory[cheapest] = need

    def allowed_options(index: int) -> list[dict[str, Any]]:
        options = per_tool[index]["options"]
        if index in mandatory:
            options = [option for option in options if option["action"] != "drop"]
        return options

    mandatory_floor = sum(
        min(option["tokens"] for option in allowed_options(index))
        for index in mandatory
    )
    if mandatory_floor > budget:
        return {
            "budget": budget,
            "feasible": False,
            "method": "mandatory-coverage",
            "total_tokens_before": audit.total_tokens,
            "mandatory_floor_tokens": mandatory_floor,
            "uncovered_needs": uncovered,
            "note": (
                "Even deferring every tool that covers a stated need costs "
                f"{mandatory_floor:,} tokens, over the {budget:,} budget. "
                "Raise the budget or drop a need."
            ),
            "plan": [],
        }

    chosen: list[dict[str, Any]]
    if len(tools) * max(budget, 1) <= _DP_CELL_LIMIT:
        chosen, method = _solve_dp(per_tool, allowed_options, budget)
    else:
        chosen, method = _solve_greedy(per_tool, allowed_options, budget)

    plan = []
    for index, (entry, option) in enumerate(zip(per_tool, chosen, strict=True)):
        tool = entry["tool"]
        plan.append({
            "tool": tool.qualified_name,
            "action": option["action"],
            "tokens_before": tool.tokens,
            "tokens_after": option["tokens"],
            "tokens_saved": tool.tokens - option["tokens"],
            "utility": option["utility"],
            "mandatory_for": mandatory.get(index),
        })
    plan.sort(key=lambda item: (_OPTION_RANK[item["action"]], -item["tokens_saved"], item["tool"]))
    total_after = sum(item["tokens_after"] for item in plan)
    utility_total = sum(entry["utility"] for entry in per_tool)
    utility_kept = sum(item["utility"] for item in plan)
    deferred = deferred_loading_simulation(audit)
    return {
        "budget": budget,
        "feasible": True,
        "method": method,
        "total_tokens_before": audit.total_tokens,
        "total_tokens_after": total_after,
        "tokens_saved": audit.total_tokens - total_after,
        "headroom": budget - total_after,
        "utility_retained_share": round(utility_kept / utility_total, 3) if utility_total else 0.0,
        "actions": {
            action: sum(1 for item in plan if item["action"] == action)
            for action in ("keep", "compress", "defer", "drop")
        },
        "uncovered_needs": uncovered,
        "defer_all_upfront_tokens": deferred["deferred_upfront_tokens"],
        "plan": plan,
        "note": (
            "Utility blends description quality, confusability and need "
            "coverage. Deferred tools still pay full schema when called. "
            + ("Exact optimum for this utility model."
               if method == "dynamic-programming"
               else "Greedy approximation: state space too large for exact DP.")
        ),
    }


def _solve_dp(per_tool, allowed_options, budget: int):
    # dp[cost] = (utility, choices tuple). Sparse dict keeps small budgets
    # fast; choices are reconstructed from parent pointers per layer.
    layers: list[dict[int, tuple[float, int, int]]] = []
    current: dict[int, float] = {0: 0.0}
    for index in range(len(per_tool)):
        options = allowed_options(index)
        nxt: dict[int, float] = {}
        parents: dict[int, tuple[float, int, int]] = {}
        for cost, utility in current.items():
            for option_index, option in enumerate(options):
                new_cost = cost + option["tokens"]
                if new_cost > budget:
                    continue
                new_utility = utility + option["utility"]
                if new_cost not in nxt or new_utility > nxt[new_cost]:
                    nxt[new_cost] = new_utility
                    parents[new_cost] = (new_utility, cost, option_index)
        # Prune dominated states: a state costing more for no more utility
        # can never lead to a better completion.
        pruned: dict[int, float] = {}
        best_utility = -1.0
        for cost in sorted(nxt):
            if nxt[cost] > best_utility:
                pruned[cost] = nxt[cost]
                best_utility = nxt[cost]
        layers.append({cost: parents[cost] for cost in pruned})
        current = pruned
    best_cost = max(current, key=lambda cost: (current[cost], -cost))
    chosen: list[dict[str, Any]] = [None] * len(per_tool)  # type: ignore[list-item]
    cost = best_cost
    for index in range(len(per_tool) - 1, -1, -1):
        _, previous_cost, option_index = layers[index][cost]
        chosen[index] = allowed_options(index)[option_index]
        cost = previous_cost
    return chosen, "dynamic-programming"


def _solve_greedy(per_tool, allowed_options, budget: int):
    # Start from the cheapest allowed option per tool, then spend the
    # remaining budget on the best utility-per-token upgrades.
    chosen = [
        min(allowed_options(index), key=lambda option: option["tokens"])
        for index in range(len(per_tool))
    ]
    spent = sum(option["tokens"] for option in chosen)
    while True:
        best_gain: tuple[float, int, dict[str, Any]] | None = None
        for index in range(len(per_tool)):
            for option in allowed_options(index):
                extra = option["tokens"] - chosen[index]["tokens"]
                gain = option["utility"] - chosen[index]["utility"]
                if extra > 0 and gain > 0 and spent + extra <= budget:
                    density = gain / extra
                    if best_gain is None or density > best_gain[0]:
                        best_gain = (density, index, option)
        if best_gain is None:
            break
        _, index, option = best_gain
        spent += option["tokens"] - chosen[index]["tokens"]
        chosen[index] = option
    return chosen, "greedy"
