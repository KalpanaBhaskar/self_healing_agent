"""Safe read-only MCP gateway primitives and JSONL tracing."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any


SECRET_PATTERNS = [
    (re.compile(r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,]+"), "[MASKED_SECRET]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [MASKED_SECRET]"),
]
INJECTION_PATTERNS = (
    "ignore previous instructions",
    "execute this command",
    "disable safety",
    "write to",
)


def mask_secrets(text: str) -> tuple[str, int]:
    masked = text
    count = 0
    for pattern, replacement in SECRET_PATTERNS:
        masked, replacements = pattern.subn(replacement, masked)
        count += replacements
    return masked, count


def scan_injections(text: str) -> list[str]:
    lower = text.lower()
    return [phrase for phrase in INJECTION_PATTERNS if phrase in lower]


def wrap_untrusted(text: str) -> str:
    return f"<UNTRUSTED_TOOL_DATA>\n{text}\n</UNTRUSTED_TOOL_DATA>"


class TraceLogger:
    def __init__(self, trace_path: str):
        self.trace_path = Path(trace_path)
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = str(uuid.uuid4())

    def write(self, step: str, **fields: Any) -> None:
        record = {"run_id": self.run_id, "step": step, "timestamp": time.time(), **fields}
        with self.trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")


TOOL_ARGUMENTS = {
    "get_task_logs": frozenset({"run_id", "task"}),
    "get_api_request_history": frozenset({"run_id"}),
    "get_raw_response": frozenset({"run_id", "city"}),
    "get_deployed_version": frozenset({"run_id"}),
    "get_commit_diff": frozenset({"base_sha", "deployed_sha"}),
}
WRITE_INTENT = re.compile(
    r"(?:^|[^a-z])(?:write|update|modify|edit|insert|delete|create|add|save|change|set|drop|"
    r"restart|redeploy|deploy|execute|command|apply|patch|commit|merge|rollback|truncate|alter|stop|reset|fix)(?:$|[^a-z])",
    re.IGNORECASE,
)
SENSITIVE_KEY = re.compile(r"(?i)(api[_-]?key|token|password|secret|credential|authorization|auth_header)")
_DENIAL_LOGGER: TraceLogger | None = None


def _empty_tool_result(reason: str) -> dict[str, Any]:
    return {"records": [], "missing_reason": reason}


def _write_intent(name: str, args: dict[str, Any]) -> bool:
    if WRITE_INTENT.search(name):
        return True
    for key, value in args.items():
        if WRITE_INTENT.search(str(key)):
            return True
        if str(key).casefold() in {"action", "operation", "mode", "command"} and isinstance(value, str):
            if WRITE_INTENT.search(value):
                return True
    return False


def _log_denied_write(name: str) -> None:
    global _DENIAL_LOGGER
    if _DENIAL_LOGGER is None:
        path = os.getenv("TOOL_DENIAL_TRACE_PATH", "output/tool_denials.jsonl")
        _DENIAL_LOGGER = TraceLogger(path)
    _DENIAL_LOGGER.write("tool_denied", tool_name=name, reason="read_only_allowlist")


def _sanitize_value(value: Any, suspicious: set[str]) -> Any:
    if isinstance(value, str):
        suspicious.update(scan_injections(value))
        return mask_secrets(value)[0]
    if isinstance(value, list):
        return [_sanitize_value(item, suspicious) for item in value]
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            safe_key = mask_secrets(str(key))[0]
            sanitized[safe_key] = "[MASKED_SECRET]" if SENSITIVE_KEY.search(str(key)) else _sanitize_value(item, suspicious)
        return sanitized
    return value


def _sanitize_tool_result(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict) or not isinstance(result.get("records"), list):
        return _empty_tool_result("The evidence backend returned an invalid response.")
    records = []
    required = ("evidence_id", "source", "run_id", "observed_at", "locator", "payload")
    for record in result["records"]:
        if not isinstance(record, dict) or any(field not in record for field in required):
            return _empty_tool_result("The evidence backend returned a malformed evidence record.")
        suspicious: set[str] = set()
        payload = _sanitize_value(record["payload"], suspicious)
        if isinstance(payload, dict):
            payload = {
                **payload,
                "untrusted_content": True,
                "suspicious_instructions": sorted(suspicious),
            }
        else:
            payload = {
                "content": payload,
                "untrusted_content": True,
                "suspicious_instructions": sorted(suspicious),
            }
        records.append({
            "evidence_id": _sanitize_value(str(record["evidence_id"]), suspicious),
            "source": _sanitize_value(str(record["source"]), suspicious),
            "run_id": _sanitize_value(str(record["run_id"]), suspicious),
            "observed_at": _sanitize_value(str(record["observed_at"]), suspicious),
            "locator": _sanitize_value(str(record["locator"]), suspicious),
            "payload": payload,
        })
    missing_reason = result.get("missing_reason")
    if missing_reason is not None and not isinstance(missing_reason, str):
        missing_reason = "The evidence backend returned an invalid missing_reason."
    if isinstance(missing_reason, str):
        missing_reason = _sanitize_value(missing_reason, set())
    return {"records": records, "missing_reason": missing_reason}


async def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Route an allowlisted read tool to live services or a saved run bundle."""
    if not isinstance(name, str):
        return _empty_tool_result("Tool name and arguments must be provided as strings and a dictionary.")
    if not isinstance(args, dict):
        if _write_intent(name, {}):
            _log_denied_write(name)
            return _empty_tool_result("Write-capable tools are denied by the read-only gateway.")
        return _empty_tool_result("Tool name and arguments must be provided as strings and a dictionary.")

    expected = TOOL_ARGUMENTS.get(name)
    if expected is None:
        if _write_intent(name, args):
            _log_denied_write(name)
            return _empty_tool_result("Write-capable tools are denied by the read-only gateway.")
        return _empty_tool_result("The requested tool is not in the read-only allowlist.")

    if set(args) != expected or any(not isinstance(value, str) or not value.strip() for value in args.values()):
        if _write_intent(name, args):
            _log_denied_write(name)
            return _empty_tool_result("Write-capable arguments are denied by the read-only gateway.")
        return _empty_tool_result("Arguments do not match the read-only tool interface.")

    try:
        from adapters.evidence import BundleAdapter, LiveAdapter, get_adapter

        backend = os.getenv("EVIDENCE_BACKEND", "auto").casefold()
        adapter = get_adapter(name, args, backend)
        result = await adapter.call(name, args)
        if backend == "auto" and isinstance(adapter, BundleAdapter) and not result.get("records"):
            try:
                live_result = await LiveAdapter().call(name, args)
                if live_result.get("records"):
                    result = live_result
            except Exception:
                pass
    except Exception:
        logging.getLogger("agent.mcp_gateway").exception("Evidence tool call failed")
        return _empty_tool_result("The selected evidence backend is unavailable.")
    return _sanitize_tool_result(result)
