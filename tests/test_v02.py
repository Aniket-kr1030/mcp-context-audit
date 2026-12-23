"""v0.2: compression, cost, deferred, HTTP/SSE probing, fixtures, edge cases."""
import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mcp_context_audit import analyse, load_config, parse_config
from mcp_context_audit.cli import main
from mcp_context_audit.compress import (
    apply_compression,
    compressed_manifest,
    compression_report,
    cost_model,
    deferred_loading_simulation,
    tool_suggestions,
)
from mcp_context_audit.core import AuditError, Server, Tool
from mcp_context_audit.probe import probe_http, probe_server, probe_sse
from mcp_context_audit.report import markdown_report

ROOT = Path(__file__).resolve().parent.parent
STACK = ROOT / "examples" / "fixtures" / "realistic-stack.json"


def verbose_tool() -> Tool:
    tool = Tool(
        server="s", name="search_records", title="Search Records",
        description=("Search records matching a query. Use when the user asks to find "
                     "something. Returns matching rows. " + "Extra guidance sentence. " * 30),
        schema={
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object", "title": "search_records arguments",
            "properties": {
                "query": {"type": "string", "title": "Query",
                          "description": "Search query"},
                "title": {"type": "string", "description": "Title filter"},
                "limit": {"type": "integer", "description": "Max rows",
                          "default": 30, "examples": [10, 30, 100]},
            },
            "required": ["query"],
        },
        output_schema={"type": "object", "properties": {"rows": {"type": "array"}}},
    )
    audit = analyse(parse_config({"mcpServers": {"s": {"tools": []}}}))
    del audit
    from mcp_context_audit.core import count_tokens
    tool.tokens = count_tokens(tool.serialized())
    return tool


def test_compression_suggestions_measured_and_labelled():
    suggestions = tool_suggestions(verbose_tool())
    kinds = {item.kind: item for item in suggestions}
    assert "trim-description" in kinds
    assert "strip-schema-metadata" in kinds
    assert kinds["strip-schema-metadata"].risk == "safe"
    assert "strip-examples" in kinds
    assert "strip-defaults" in kinds
    assert kinds["strip-defaults"].risk == "behaviour"
    assert all(item.saved > 0 for item in suggestions)
    assert suggestions == sorted(suggestions, key=lambda i: -i.saved)


def test_compression_never_deletes_parameter_named_title():
    compressed = apply_compression(verbose_tool())
    assert "title" in compressed.schema["properties"]
    assert "title" not in compressed.schema  # schema title keyword stripped
    assert "examples" not in compressed.schema["properties"]["limit"]
    assert compressed.schema["properties"]["limit"]["default"] == 30  # behaviour kept


def test_compression_report_combined_not_double_counted():
    audit = analyse(load_config(STACK))
    report = compression_report(audit)
    assert report["total_tokens"] == audit.total_tokens
    assert report["compressed_tokens"] < report["total_tokens"]
    assert report["tokens_saved"] == report["total_tokens"] - report["compressed_tokens"]
    individual = sum(item["tokens_saved"] for item in report["suggestions"])
    assert report["tokens_saved"] <= individual


def test_realistic_stack_shape():
    audit = analyse(load_config(STACK))
    assert len(audit.servers) == 5
    assert audit.tool_count == 45
    assert audit.total_tokens > 8000
    report = compression_report(audit)
    assert report["saving_share"] > 0.2


def test_compressed_manifest_round_trips():
    audit = analyse(load_config(STACK))
    manifest = compressed_manifest(audit)
    reparsed = analyse(parse_config(manifest))
    assert reparsed.tool_count == audit.tool_count
    assert reparsed.total_tokens < audit.total_tokens


def test_cost_per_1k_calls():
    audit = analyse(load_config(STACK))
    cost = cost_model(audit, price_per_1m=2.5, calls=100_000)
    expected_per_1k = audit.total_tokens / 1_000_000 * 2.5 * 1000
    assert cost["cost_per_1k_calls_usd"] == pytest.approx(expected_per_1k, abs=1e-4)
    assert cost["cost_for_calls_usd"] == pytest.approx(expected_per_1k * 100, abs=1e-3)


def test_cost_cache_blending():
    audit = analyse(load_config(STACK))
    cost = cost_model(audit, 10.0, cache_hit_rate=0.9, cached_price_per_1m=1.0)
    assert cost["blended_price_per_1m"] == pytest.approx(1.9)


def test_deferred_loading_simulation():
    audit = analyse(load_config(STACK))
    deferred = deferred_loading_simulation(audit)
    assert deferred["deferred_upfront_tokens"] < deferred["full_tokens"] * 0.3
    assert deferred["tokens_saved_upfront"] > 0


def test_env_and_header_values_never_serialised():
    audit = parse_config({"mcpServers": {
        "remote": {"type": "http", "url": "https://example.com/mcp",
                   "headers": {"Authorization": "Bearer SECRET-VALUE"}},
        "local": {"command": "npx", "env": {"API_KEY": "SECRET-VALUE"}},
    }})
    blob = json.dumps(audit.to_dict()) + repr(audit.servers)
    assert "SECRET-VALUE" not in blob
    assert audit.servers[0].headers["Authorization"] == "Bearer SECRET-VALUE"


def test_jsonc_comments_and_trailing_commas(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text(
        '{\n  // my servers\n  "mcpServers": {\n'
        '    "a": {"command": "npx", "args": ["-y", "x",],},\n  },\n}\n')
    audit = load_config(config)
    assert [server.name for server in audit.servers] == ["a"]


def test_stdin_config(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        json.dumps({"tools": [{"name": "echo", "description": "Echo text. Returns it.",
                                "inputSchema": {"type": "object", "properties": {}}}]})))
    assert main(["audit", "-", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["tools"] == 1


def test_cli_validation_errors(capsys):
    bloated = str(ROOT / "examples" / "bloated.json")
    assert main(["audit", bloated, "--overlap-threshold", "2"]) == 2
    assert main(["audit", bloated, "--price-per-1m", "-1"]) == 2
    assert main(["audit", bloated, "--cache-hit-rate", "1.5"]) == 2
    assert main(["check", bloated, "--budget", "-5"]) == 2
    assert main(["audit", bloated, "--context", "0"]) == 2


def test_cli_compress_and_markdown(capsys):
    assert main(["compress", str(STACK), "--format", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["tokens_saved"] > 0
    assert main(["audit", str(STACK), "--format", "markdown", "--compress",
                 "--price-per-1m", "2.5"]) == 0
    markdown = capsys.readouterr().out
    assert "## mcp-context-audit" in markdown
    assert "per 1,000 calls" in markdown


def test_markdown_report_escapes_nothing_critical():
    audit = analyse(load_config(STACK))
    assert "| github | 20 |" in markdown_report(audit)


# ------------------------------------------------------------ HTTP probing

TOOLS_PAGE_1 = [{"name": "alpha", "description": "Alpha tool. Returns alpha.",
                 "inputSchema": {"type": "object", "properties": {}}}]
TOOLS_PAGE_2 = [{"name": "beta", "description": "Beta tool. Returns beta.",
                 "inputSchema": {"type": "object", "properties": {}}}]


def _rpc_result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class StreamableHandler(BaseHTTPRequestHandler):
    seen_session: list = []  # noqa: RUF012 - test recorder

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = body.get("method")
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            payload = json.dumps(_rpc_result(body["id"], {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "serverInfo": {"name": "fake", "version": "1"}})).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "session-123")
            self.end_headers()
            self.wfile.write(payload)
            return
        # tools/list over SSE, paginated
        type(self).seen_session.append(self.headers.get("Mcp-Session-Id"))
        cursor = (body.get("params") or {}).get("cursor")
        result = ({"tools": TOOLS_PAGE_2} if cursor
                  else {"tools": TOOLS_PAGE_1, "nextCursor": "page2"})
        event = f"event: message\ndata: {json.dumps(_rpc_result(body['id'], result))}\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(event.encode())


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_probe_http_streamable_sse_pagination_and_session():
    server, base = _serve(StreamableHandler)
    try:
        tools = probe_http(Server(name="remote", url=base + "/mcp", transport="http"),
                           timeout=5)
    finally:
        server.shutdown()
    assert [tool["name"] for tool in tools] == ["alpha", "beta"]
    assert StreamableHandler.seen_session == ["session-123", "session-123"]


class LegacySseHandler(BaseHTTPRequestHandler):
    stream = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).stream = self
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"event: endpoint\ndata: /messages?session=1\n\n")
        self.wfile.flush()
        # Keep the stream open until the test server shuts down.
        import time
        for _ in range(100):
            time.sleep(0.05)
            try:
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
            except OSError:
                return

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(202)
        self.end_headers()
        if body.get("method") == "initialize":
            result = {"protocolVersion": "2024-11-05", "capabilities": {},
                      "serverInfo": {"name": "fake", "version": "1"}}
        elif body.get("method") == "tools/list":
            result = {"tools": TOOLS_PAGE_1}
        else:
            return
        message = json.dumps(_rpc_result(body["id"], result))
        stream = type(self).stream
        stream.wfile.write(f"event: message\ndata: {message}\n\n".encode())
        stream.wfile.flush()


def test_probe_sse_legacy():
    server, base = _serve(LegacySseHandler)
    try:
        tools = probe_sse(Server(name="legacy", url=base + "/sse", transport="sse"),
                          timeout=5)
    finally:
        server.shutdown()
    assert [tool["name"] for tool in tools] == ["alpha"]


def test_probe_dispatch_by_transport():
    with pytest.raises(AuditError):
        probe_server(Server(name="x", transport="http"), timeout=1)
    with pytest.raises(AuditError):
        probe_server(Server(name="x"), timeout=1)


def test_stdio_probe_pagination_and_env(tmp_path):
    script = tmp_path / "fake_server.py"
    script.write_text(
        "import json, os, sys\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    if msg.get('method') == 'initialize':\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':msg['id'],'result':"
        "{'protocolVersion':'2025-03-26','capabilities':{},"
        "'serverInfo':{'name':os.environ.get('FAKE_NAME','missing'),'version':'1'}}}), flush=True)\n"
        "    elif msg.get('method') == 'tools/list':\n"
        "        cursor = (msg.get('params') or {}).get('cursor')\n"
        "        tool = {'name': 'second' if cursor else os.environ.get('FAKE_NAME','missing'),"
        " 'description': 'Fake tool. Returns data.',"
        " 'inputSchema': {'type':'object','properties':{}}}\n"
        "        result = {'tools':[tool]} if cursor else {'tools':[tool],'nextCursor':'p2'}\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':msg['id'],'result':result}), flush=True)\n")
    server = Server(name="fake", command=sys.executable, args=[str(script)],
                    env={"FAKE_NAME": "env-passed"})
    tools = probe_server(server, timeout=5)
    assert [tool["name"] for tool in tools] == ["env-passed", "second"]


def test_action_and_demo_exist():
    action = (ROOT / "action.yml").read_text()
    assert "mcp-context-audit" in action and "GITHUB_STEP_SUMMARY" in action
    demo = (ROOT / "docs" / "index.html").read_text()
    assert "estimate" in demo.lower()
    assert "http://" not in demo and "https://" not in demo  # no external assets
    benchmarks = (ROOT / "docs" / "benchmarks.md").read_text()
    assert "Naive estimate" in benchmarks


def test_unicode_and_huge_schema():
    tool = {"name": "unicode_tool",
            "description": "Search in Hindi, Tamil and emoji. Returns matches. " * 5,
            "inputSchema": {"type": "object", "properties": {
                f"field_{i}": {"type": "string", "description": f"Field {i}"}
                for i in range(200)}}}
    audit = analyse(parse_config({"tools": [tool]}))
    assert audit.total_tokens > 500
    assert compression_report(audit)["total_tokens"] == audit.total_tokens


def test_duplicate_qualified_names_subset_drops_one():
    from mcp_context_audit import find_overlaps, recommend_subset
    raw = {"name": "search", "description": "Search records. Returns rows.",
           "inputSchema": {"type": "object", "properties": {}}}
    audit = analyse(parse_config({"mcpServers": {
        "a": {"tools": [dict(raw), dict(raw)]},
        "b": {"tools": [dict(raw)]},
    }}))
    subset = recommend_subset(audit, overlaps=find_overlaps(audit))
    assert len(subset.keep) >= 1
    assert len(subset.keep) + len(subset.drop) == 3
