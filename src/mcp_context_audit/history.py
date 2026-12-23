"""Snapshot history, trend reporting and config watching.

History is an append-only JSONL file the user owns: one snapshot per
line, no database, diffable in git. Watching polls file hashes (not just
mtimes, which editors and sync tools lie about) and re-audits only on a
real content change.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .core import Audit, AuditError, analyse, load_config, merge_audits

_SPARK = "▁▂▃▄▅▆▇█"


def snapshot(audit: Audit, label: str = "", when: datetime | None = None) -> dict[str, Any]:
    """A compact, comparable record of one audit."""
    stamp = (when or datetime.now(timezone.utc)).astimezone(timezone.utc)
    summary = audit.summary()
    return {
        "timestamp": stamp.isoformat(timespec="seconds"),
        "label": label,
        "source": summary["source"],
        "tokenizer": summary["tokenizer"],
        "servers": summary["servers"],
        "tools": summary["tools"],
        "total_tokens": summary["total_tokens"],
        "mean_quality_score": summary["mean_quality_score"],
        "flagged_tools": summary["flagged_tools"],
        "per_server": {
            server.name: {"tokens": server.tokens, "tools": len(server.tools)}
            for server in audit.servers
        },
        "per_tool": {
            tool.qualified_name: {"tokens": tool.tokens, "score": tool.score}
            for tool in audit.tools
        },
    }


def append_history(path: str | Path, record: dict[str, Any]) -> None:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except OSError as exc:
        raise AuditError(f"Cannot write history {path}: {exc.strerror or exc}") from exc


def load_history(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise AuditError(f"Cannot read history {path}: {exc.strerror or exc}") from exc
    records: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AuditError(f"{path} line {number} is not valid JSON: {exc.msg}") from exc
        if not isinstance(record, dict) or "total_tokens" not in record:
            raise AuditError(f"{path} line {number} is not a history snapshot.")
        records.append(record)
    if not records:
        raise AuditError(f"No snapshots in {path}. Record one first.")
    records.sort(key=lambda record: str(record.get("timestamp") or ""))
    return records


def _sparkline(values: list[int]) -> str:
    if not values:
        return ""
    low, high = min(values), max(values)
    if high == low:
        return _SPARK[3] * len(values)
    return "".join(
        _SPARK[round((value - low) / (high - low) * (len(_SPARK) - 1))]
        for value in values
    )


def trend_report(records: list[dict[str, Any]]) -> dict[str, Any]:
    """First vs latest, latest step, sparkline and biggest movers."""
    if not records:
        raise AuditError("No history records to report on.")
    first, latest = records[0], records[-1]
    previous = records[-2] if len(records) > 1 else None
    totals = [int(record["total_tokens"]) for record in records]

    def delta(before: dict[str, Any] | None, after: dict[str, Any]) -> dict[str, Any] | None:
        if before is None:
            return None
        change = int(after["total_tokens"]) - int(before["total_tokens"])
        base = int(before["total_tokens"])
        return {
            "from": before.get("timestamp"),
            "to": after.get("timestamp"),
            "tokens_before": base,
            "tokens_after": int(after["total_tokens"]),
            "delta": change,
            "delta_share": round(change / base, 4) if base else None,
            "tools_delta": int(after.get("tools") or 0) - int(before.get("tools") or 0),
        }

    movers: list[dict[str, Any]] = []
    if previous is not None:
        before_tools = previous.get("per_tool") or {}
        after_tools = latest.get("per_tool") or {}
        for name in sorted(set(before_tools) | set(after_tools)):
            before_tokens = int((before_tools.get(name) or {}).get("tokens") or 0)
            after_tokens = int((after_tools.get(name) or {}).get("tokens") or 0)
            if before_tokens != after_tokens:
                movers.append({
                    "tool": name,
                    "tokens_before": before_tokens,
                    "tokens_after": after_tokens,
                    "delta": after_tokens - before_tokens,
                    "change": (
                        "added" if name not in before_tools
                        else "removed" if name not in after_tools else "changed"
                    ),
                })
        movers.sort(key=lambda item: -abs(item["delta"]))

    direction = "flat"
    if len(totals) > 1 and totals[-1] > totals[0]:
        direction = "growing"
    elif len(totals) > 1 and totals[-1] < totals[0]:
        direction = "shrinking"
    return {
        "snapshots": len(records),
        "direction": direction,
        "sparkline": _sparkline(totals),
        "totals": totals,
        "overall": delta(first, latest) if len(records) > 1 else None,
        "latest_step": delta(previous, latest),
        "biggest_movers": movers[:10],
        "latest": {
            "timestamp": latest.get("timestamp"),
            "label": latest.get("label") or "",
            "total_tokens": int(latest["total_tokens"]),
            "tools": int(latest.get("tools") or 0),
            "mean_quality_score": latest.get("mean_quality_score"),
        },
    }


def _file_hash(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def watch_configs(
    paths: list[str],
    tokenizer: str = "o200k_base",
    interval: float = 2.0,
    iterations: int | None = None,
    history_path: str | None = None,
    emit: Callable[[dict[str, Any]], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Re-audit when config content changes. Returns every event emitted.

    ``iterations`` bounds the poll loop (tests, CI smoke checks); without
    it, watching runs until interrupted. A file that disappears or stops
    parsing emits an error event and watching continues, because editors
    routinely save through a broken intermediate state.
    """
    if interval <= 0:
        raise AuditError("--interval must be positive.")
    if not paths:
        raise AuditError("Nothing to watch: pass at least one config.")
    events: list[dict[str, Any]] = []
    hashes: dict[str, str | None] = {}
    last_total: int | None = None
    poll = 0
    while iterations is None or poll < iterations:
        poll += 1
        current = {path: _file_hash(Path(path)) for path in paths}
        changed = [path for path in paths if current[path] != hashes.get(path)]
        if changed:
            hashes = current
            try:
                audit = analyse(
                    merge_audits(load_config(path) for path in paths), tokenizer
                )
            except AuditError as exc:
                event = {"event": "error", "changed": changed, "error": str(exc)}
                events.append(event)
                if emit:
                    emit(event)
            else:
                record = snapshot(audit, label="watch")
                event = {
                    "event": "audit",
                    "changed": changed,
                    "total_tokens": audit.total_tokens,
                    "tools": audit.tool_count,
                    "delta": (
                        audit.total_tokens - last_total if last_total is not None else None
                    ),
                    "timestamp": record["timestamp"],
                }
                last_total = audit.total_tokens
                if history_path:
                    append_history(history_path, record)
                events.append(event)
                if emit:
                    emit(event)
        if iterations is None or poll < iterations:
            sleep(interval)
    return events
