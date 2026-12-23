"""mcp-context-audit: measure what MCP tools cost before your first prompt."""

__version__ = "0.5.0"
from .analysis import budget_gate, diff_audits, find_overlaps, recommend_subset
from .compress import compression_report, cost_model, deferred_loading_simulation
from .core import Audit, AuditError, Server, Tool, analyse, load_config, parse_config
from .discover import candidate_paths, discover_configs
from .history import append_history, load_history, snapshot, trend_report, watch_configs
from .mcp_server import call_tool as mcp_call_tool
from .mcp_server import serve as serve_mcp
from .optimize import optimize_budget
from .plugins import Plugin, finding, load_plugins, plugin, run_plugins
from .policies import BUILTIN_POLICIES, evaluate_policy, load_policy
from .rewrite import rewrite_report, rewrite_suggestion, rewritten_manifest
from .sarif import sarif_report
from .secdiff import security_diff, security_diff_gate
from .security import security_gate, security_report, security_text
from .simulate import generate_intents, simulate_routing

__all__ = [
    "BUILTIN_POLICIES",
    "Audit",
    "AuditError",
    "Plugin",
    "Server",
    "Tool",
    "__version__",
    "analyse",
    "append_history",
    "budget_gate",
    "candidate_paths",
    "compression_report",
    "cost_model",
    "deferred_loading_simulation",
    "diff_audits",
    "discover_configs",
    "evaluate_policy",
    "find_overlaps",
    "finding",
    "generate_intents",
    "load_config",
    "load_history",
    "load_plugins",
    "load_policy",
    "mcp_call_tool",
    "optimize_budget",
    "parse_config",
    "plugin",
    "recommend_subset",
    "rewrite_report",
    "rewrite_suggestion",
    "rewritten_manifest",
    "run_plugins",
    "sarif_report",
    "security_diff",
    "security_diff_gate",
    "security_gate",
    "security_report",
    "security_text",
    "serve_mcp",
    "simulate_routing",
    "snapshot",
    "trend_report",
    "watch_configs",
]
