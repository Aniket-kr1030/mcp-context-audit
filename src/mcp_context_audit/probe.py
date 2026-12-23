"""Optional live probing: ask an MCP server for its tools/list.

Only runs when the user passes --probe. Commands, URLs, env and headers come
from their own config, exactly as their MCP client would use them. Env and
header values are never printed or stored in reports.

Transports: stdio (newline JSON-RPC), http (Streamable HTTP, JSON or SSE
responses, Mcp-Session-Id carried), sse (legacy HTTP+SSE endpoint flow).
tools/list pagination (nextCursor) is followed on every transport.
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .core import Audit, AuditError, Server, _tool_from_raw, expand_env

_PROTOCOL = "2025-03-26"
_CLIENT = {"name": "mcp-context-audit", "version": "0.5.0"}


def _initialize_params() -> dict[str, Any]:
    return {"protocolVersion": _PROTOCOL, "capabilities": {}, "clientInfo": _CLIENT}


def _rpc(request_id: int | None, method: str,
         params: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        payload["id"] = request_id
    if params is not None:
        payload["params"] = params
    return payload


def _result(message: dict[str, Any]) -> dict[str, Any]:
    if "error" in message:
        raise AuditError(f"server returned error: {message['error']}")
    result = message.get("result")
    return result if isinstance(result, dict) else {}


def _collect_tools(fetch_page) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(100):
        params: dict[str, Any] = {"cursor": cursor} if cursor else {}
        result = fetch_page(params)
        page = result.get("tools")
        if not isinstance(page, list):
            raise AuditError("tools/list response had no tools array")
        tools.extend(item for item in page if isinstance(item, dict))
        cursor = result.get("nextCursor")
        if not cursor:
            return tools
    raise AuditError("tools/list pagination did not terminate after 100 pages")


def _send(process: subprocess.Popen, payload: dict[str, Any]) -> None:
    assert process.stdin is not None
    process.stdin.write(json.dumps(payload) + "\n")
    process.stdin.flush()


def _read_until(process: subprocess.Popen, wanted_id: int, deadline: float) -> dict[str, Any]:
    assert process.stdout is not None
    while time.time() < deadline:
        ready, _, _ = select.select([process.stdout], [], [],
                                    max(0.0, deadline - time.time()))
        if not ready:
            break
        line = process.stdout.readline()
        if not line:
            break
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict) and message.get("id") == wanted_id:
            return _result(message)
    raise AuditError("timed out waiting for server response")


def probe_stdio(server: Server, timeout: float = 10.0) -> list[dict[str, Any]]:
    if not server.command:
        raise AuditError("server has no command to probe")
    env = dict(os.environ)
    env.update({k: expand_env(v) for k, v in server.env.items()})
    process = subprocess.Popen(
        [expand_env(server.command), *[expand_env(a) for a in server.args]],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, env=env)
    deadline = time.time() + timeout
    next_id = [1]

    def call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = next_id[0]
        next_id[0] += 1
        _send(process, _rpc(request_id, method, params))
        return _read_until(process, request_id, deadline)

    try:
        call("initialize", _initialize_params())
        _send(process, _rpc(None, "notifications/initialized"))
        return _collect_tools(lambda params: call("tools/list", params))
    finally:
        try:
            process.terminate()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()


def _parse_sse_events(text: str) -> list[tuple[str, str]]:
    events: list[tuple[str, str]] = []
    event, data_lines = "message", []
    for line in text.splitlines() + [""]:
        if not line.strip():
            if data_lines:
                events.append((event, "\n".join(data_lines)))
            event, data_lines = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    return events


class _HttpClient:
    def __init__(self, server: Server, timeout: float) -> None:
        self.url = expand_env(server.url)
        self.timeout = timeout
        self.session_id: str | None = None
        self.headers = {k: expand_env(v) for k, v in server.headers.items()}
        self.next_id = 1

    def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": _PROTOCOL, **self.headers}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(
            self.url, data=json.dumps(payload).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                session = response.headers.get("Mcp-Session-Id")
                if session:
                    self.session_id = session
                body = response.read().decode("utf-8", "replace")
                content_type = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raise AuditError(f"HTTP {exc.code} from MCP endpoint") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AuditError(f"cannot reach MCP endpoint: {exc}") from exc
        if not body.strip():
            return None
        wanted = payload.get("id")
        if "text/event-stream" in content_type:
            for _event, data in _parse_sse_events(body):
                try:
                    message = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(message, dict) and message.get("id") == wanted:
                    return _result(message)
            raise AuditError("SSE response had no message for this request")
        try:
            message = json.loads(body)
        except json.JSONDecodeError as exc:
            raise AuditError("MCP endpoint returned non-JSON response") from exc
        if isinstance(message, list):
            for item in message:
                if isinstance(item, dict) and item.get("id") == wanted:
                    return _result(item)
            raise AuditError("batch response had no message for this request")
        return _result(message)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = self.next_id
        self.next_id += 1
        return self._post(_rpc(request_id, method, params)) or {}

    def notify(self, method: str) -> None:
        self._post(_rpc(None, method))


def probe_http(server: Server, timeout: float = 10.0) -> list[dict[str, Any]]:
    if not server.url:
        raise AuditError("server has no URL to probe")
    client = _HttpClient(server, timeout)
    client.call("initialize", _initialize_params())
    client.notify("notifications/initialized")
    return _collect_tools(lambda params: client.call("tools/list", params))


def probe_sse(server: Server, timeout: float = 10.0) -> list[dict[str, Any]]:
    if not server.url:
        raise AuditError("server has no URL to probe")
    url = expand_env(server.url)
    headers = {"Accept": "text/event-stream",
               **{k: expand_env(v) for k, v in server.headers.items()}}
    try:
        stream = urllib.request.urlopen(
            urllib.request.Request(url, headers=headers, method="GET"), timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AuditError(f"cannot open SSE stream: {exc}") from exc
    messages: dict[int, dict[str, Any]] = {}
    endpoint: list[str] = []
    stop = threading.Event()

    def reader() -> None:
        event = "message"
        try:
            for raw in stream:
                if stop.is_set():
                    return
                line = raw.decode("utf-8", "replace").rstrip("\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].lstrip()
                    if event == "endpoint":
                        endpoint.append(urllib.parse.urljoin(url, data))
                    else:
                        try:
                            message = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(message, dict) and isinstance(message.get("id"), int):
                            messages[message["id"]] = message
        except (OSError, ValueError):
            return

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.time() + timeout
    try:
        while not endpoint and time.time() < deadline:
            time.sleep(0.02)
        if not endpoint:
            raise AuditError("SSE stream sent no endpoint event")
        post_headers = {"Content-Type": "application/json",
                        **{k: expand_env(v) for k, v in server.headers.items()}}
        next_id = [1]

        def send(payload: dict[str, Any]) -> None:
            req = urllib.request.Request(
                endpoint[0], data=json.dumps(payload).encode(),
                headers=post_headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    response.read()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise AuditError(f"cannot POST to SSE endpoint: {exc}") from exc

        def call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            request_id = next_id[0]
            next_id[0] += 1
            send(_rpc(request_id, method, params))
            while time.time() < deadline:
                if request_id in messages:
                    return _result(messages.pop(request_id))
                time.sleep(0.02)
            raise AuditError("timed out waiting for SSE response")

        call("initialize", _initialize_params())
        send(_rpc(None, "notifications/initialized"))
        return _collect_tools(lambda params: call("tools/list", params))
    finally:
        stop.set()
        try:
            stream.close()
        except OSError:
            pass


def probe_server(server: Server, timeout: float = 10.0) -> list[dict[str, Any]]:
    transport = (server.transport or "").lower()
    if transport == "sse":
        return probe_sse(server, timeout)
    if transport in ("http", "streamable-http", "streamable_http") or server.url:
        return probe_http(server, timeout)
    return probe_stdio(server, timeout)


def probe_audit(audit: Audit, timeout: float = 10.0) -> list[str]:
    notes: list[str] = []
    for server in audit.servers:
        if server.tools:
            continue
        if server.disabled:
            notes.append(f"{server.name}: skipped (disabled in config)")
            continue
        try:
            raw_tools = probe_server(server, timeout)
        except (AuditError, OSError) as exc:
            notes.append(f"{server.name}: probe failed ({exc})")
            continue
        server.tools = [_tool_from_raw(server.name, raw) for raw in raw_tools]
        notes.append(f"{server.name}: probed {len(server.tools)} tools")
    return notes
