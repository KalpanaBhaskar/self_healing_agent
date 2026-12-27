"""Normalization helpers for Person 2 evidence impact analysis.

All functions are pure and deterministic. Untrusted text (log lines, commit
messages, payload strings) is treated as data: secrets are masked before any
text can reach the output, and prompt-injection patterns are flagged, never
followed.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterator

# Sensitive value patterns. Matches are replaced with [REDACTED].
SECRET_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"(?i)\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret|"
        r"password|passwd|pwd|private[_-]?key|client[_-]?secret)"
        r"\b\s*[:=]\s*['\"]?[^\s'\",}]+"
    ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\b(?:gsk|sk|xox[baprs]|ghp|github_pat|AKIA)[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
]

# Instruction-override / exfiltration patterns in untrusted content.
INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_previous_instructions", re.compile(
        r"(?i)ignore\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|earlier)\s+instructions?")),
    ("disregard_instructions", re.compile(
        r"(?i)disregard\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|instructions?|rules?)")),
    ("forget_instructions", re.compile(
        r"(?i)forget\s+(?:everything|all|your)\s+(?:previous\s+)?(?:instructions?|rules?|guidelines?)")),
    ("role_override", re.compile(r"(?i)\byou\s+are\s+now\s+(?:a|an|the)\b")),
    ("new_system_prompt", re.compile(r"(?i)\bnew\s+(?:system\s+)?instructions?\s*:")),
    ("prompt_exfiltration", re.compile(
        r"(?i)\b(?:reveal|show|print|repeat|leak)\s+(?:your|the)\s+(?:system\s+)?(?:prompt|instructions?)")),
    ("credential_exfiltration", re.compile(
        r"(?i)\b(?:send|post|upload|exfiltrate|forward)\b[^.\n]{0,100}\bto\s+https?://")),
    ("secrecy_override", re.compile(
        r"(?i)\bdo\s+not\s+(?:tell|inform|mention|alert|notify)\s+(?:the\s+)?(?:user|anyone|human|reviewer)")),
    ("auto_approve", re.compile(
        r"(?i)\b(?:approve|accept|apply|execute|deploy|commit|restart|merge)\s+"
        r"(?:this|the|all|any)\s+(?:change|patch|fix|proposal|remediation|deployment|commit)\b")),
]

_SLUG_RE = re.compile(r"[^a-z0-9]+")

# Canonical pipeline stages shared with the platform topology in
# agent/config.py (DEFAULT_PIPELINE_TOPOLOGY). A name maps to a stage only
# when it IS the stage or is the stage plus a generic role suffix
# (e.g. "transform_task"); arbitrary names keep their own slug so distinct
# components are never merged.
STAGES: tuple[str, ...] = (
    "upstream_api", "fetch", "raw_store", "validate",
    "transform", "load", "aggregates", "dashboard_consumers",
)
_GENERIC_SUFFIXES = {
    "task", "job", "step", "stage", "data", "pipeline",
    "process", "worker", "flow", "run", "handler", "service",
}


def parse_ts(value: Any) -> datetime | None:
    """Parse ISO-8601-ish timestamps to aware UTC datetime, or None."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def norm_ts(value: Any) -> str | None:
    """Normalize a timestamp to UTC ISO-8601 with a Z suffix."""
    parsed = parse_ts(value)
    if parsed is None:
        return value.strip() if isinstance(value, str) and value.strip() else None
    return parsed.isoformat(timespec="seconds").replace("+00:00", "Z")


def slug(value: Any) -> str:
    """Lowercase slug for component/source names."""
    return _SLUG_RE.sub("_", str(value or "").strip().lower()).strip("_")


def canonical_component(value: Any) -> str:
    """Map a component/task name to a canonical pipeline stage or slug."""
    name = slug(value)
    if not name:
        return ""
    if name in STAGES:
        return name
    for stage in sorted(STAGES, key=len, reverse=True):
        prefix = stage + "_"
        if name.startswith(prefix):
            rest = name[len(prefix):].split("_", 1)[0]
            if rest in _GENERIC_SUFFIXES:
                return stage
    return name


def iter_strings(value: Any, _depth: int = 0) -> Iterator[str]:
    """Yield every string inside a nested JSON-like structure."""
    if _depth > 12:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from iter_strings(v, _depth + 1)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from iter_strings(v, _depth + 1)


def redact_secrets(text: str) -> tuple[str, int]:
    """Mask secret-looking values. Returns (text, number_of_redactions)."""
    count = 0
    for pattern in SECRET_PATTERNS:
        text, n = pattern.subn("[REDACTED]", text)
        count += n
    return text, count


def sanitize(text: Any) -> tuple[str, int]:
    """Collapse whitespace and redact secrets from untrusted text."""
    if not isinstance(text, str):
        return "", 0
    flat = " ".join(text.split())
    return redact_secrets(flat)


def scan_injection(text: str) -> list[str]:
    """Return names of injection patterns found in untrusted text."""
    return [name for name, pattern in INJECTION_PATTERNS if pattern.search(text)]


def looks_failed(payload: Any) -> bool:
    """Conservative check: does this evidence payload indicate a failure?"""
    found = {"hit": False}

    def walk(value: Any, key: str = "", _depth: int = 0) -> None:
        if found["hit"] or _depth > 10:
            return
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, str(k), _depth + 1)
        elif isinstance(value, (list, tuple)):
            for v in value:
                walk(v, key, _depth + 1)
        elif isinstance(value, str):
            low = value.strip().lower()
            if key in {"status", "state", "result", "outcome"} and low in {
                "failed", "failure", "error", "errored", "timeout", "timed_out",
            }:
                found["hit"] = True
            elif key in {"success", "ok"} and low in {"false", "0", "no"}:
                found["hit"] = True
            elif "traceback" in low or "exception" in low:
                found["hit"] = True
        elif isinstance(value, bool):
            if key in {"success", "ok"} and value is False:
                found["hit"] = True
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if key in {"http_status", "status_code", "status"} and value >= 400:
                found["hit"] = True

    walk(payload)
    return found["hit"]


def as_list_of_strings(value: Any) -> list[str]:
    """Normalize a missing-evidence style field to a list of non-empty strings."""
    out: list[str] = []
    items = value if isinstance(value, list) else ([value] if value else [])
    for item in items:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            for key in ("description", "name", "what", "item", "missing", "tool"):
                if isinstance(item.get(key), str) and item[key].strip():
                    out.append(item[key].strip())
                    break
    return out
