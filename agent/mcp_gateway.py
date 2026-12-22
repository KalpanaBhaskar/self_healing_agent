"""Safe read-only MCP gateway primitives and JSONL tracing."""

from __future__ import annotations

import json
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
