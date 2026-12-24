"""Read-only evidence tools for saved run bundles and local Git history."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.mcp_gateway import mask_secrets
from fastmcp import FastMCP


mcp = FastMCP("read-only evidence")
MAX_LOG_LINES = 500
MAX_DIFF_CHARS = 200_000
SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{7,64}$")
SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SECRET_KEY_PATTERN = re.compile(r"(?i)(api[_-]?key|token|password|secret|credential)")


def _root() -> Path:
    return Path(os.getenv("INCIDENT_BUNDLE", "/app/input")).resolve()


def _repo_root() -> Path:
    configured = os.getenv("GIT_REPOSITORY")
    return Path(configured).resolve() if configured else Path(__file__).resolve().parents[1]


def _empty(reason: str) -> dict[str, Any]:
    return {"records": [], "missing_reason": reason}


def _safe_run_id(run_id: str) -> bool:
    return isinstance(run_id, str) and bool(SAFE_ID_PATTERN.fullmatch(run_id)) and run_id not in {".", ".."}


def _run_folder(run_id: str) -> Path | None:
    if not _safe_run_id(run_id):
        return None
    root = _root()
    candidates = (root / "runs" / run_id, root / "output" / "runs" / run_id, root / run_id)
    for folder in candidates:
        resolved = folder.resolve()
        if (resolved == root or root in resolved.parents) and resolved.is_dir():
            return resolved
    return None


def _bundle_file(folder: Path, name: str) -> Path | None:
    target = (folder / name).resolve()
    if target != folder and folder not in target.parents:
        return None
    return target


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _run_record(run_id: str) -> tuple[Path, dict[str, Any]] | None:
    folder = _run_folder(run_id)
    if folder is None:
        return None
    path = _bundle_file(folder, "run.json")
    if path is None:
        return None
    value = _read_json(path)
    if value is None or str(value.get("run_id", "")) != run_id:
        return None
    return folder, value


def _text(value: str) -> str:
    return mask_secrets(value)[0]


def _safe_payload(value: Any) -> Any:
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, list):
        return [_safe_payload(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): "[MASKED_SECRET]" if SECRET_KEY_PATTERN.search(str(key)) else _safe_payload(item)
            for key, item in value.items()
        }
    return value


def _timestamp(value: Any, fallback: datetime | None = None) -> str:
    parsed: datetime | None = None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
    if parsed is None:
        parsed = fallback or datetime.now(timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _evidence(source: str, run_id: str, observed_at: Any, locator: str, payload: Any) -> dict[str, Any]:
    content = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    identity = "\0".join((source, run_id, locator, content))
    evidence_id = "ev-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return {
        "evidence_id": evidence_id,
        "source": source,
        "run_id": run_id,
        "observed_at": _timestamp(observed_at),
        "locator": locator,
        "payload": _safe_payload(payload),
    }


def _log_time(line: str, fallback: datetime) -> str:
    first = line.split(maxsplit=1)[0] if line.strip() else ""
    return _timestamp(first, fallback)


@mcp.tool
def get_task_logs(run_id: str, task: str) -> dict[str, Any]:
    """Return matching task log lines from a saved run bundle."""
    found = _run_record(run_id)
    if found is None:
        return _empty("No saved run record was found for this run_id.")
    folder, run = found
    path = _bundle_file(folder, "task.log")
    if path is None or not path.is_file():
        return _empty("The saved run has no task.log file.")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except (OSError, UnicodeDecodeError):
        return _empty("The task log could not be read as UTF-8 text.")

    requested = task.strip().casefold()
    if not requested:
        return _empty("A non-empty task name is required.")
    run_task = str(run.get("task", "")).strip().casefold()
    matching: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        # The run export records both the final task and structured stage labels.
        # When the run-level task matches, all its log lines are relevant evidence.
        tag = line.split("|", 1)[0].strip().casefold() if "|" in line else ""
        if requested != run_task and requested not in tag and requested not in line.casefold():
            continue
        matching.append(_evidence(
            "bundle:task.log",
            run_id,
            _log_time(line, modified),
            f"runs/{run_id}/task.log#line:{number}",
            {"task": task, "line": _text(line)},
        ))
        if len(matching) >= MAX_LOG_LINES:
            break
    if not matching:
        return _empty("No task log lines matched the requested task.")
    return {"records": matching, "missing_reason": None}


@mcp.tool
def get_api_request_history(run_id: str) -> dict[str, Any]:
    """Return stored request attempts without contacting the upstream API."""
    found = _run_record(run_id)
    if found is None:
        return _empty("No saved run record was found for this run_id.")
    folder, _ = found
    path = _bundle_file(folder, "evidence.json")
    evidence = _read_json(path) if path else None
    attempts = evidence.get("attempts") if evidence else None
    if not isinstance(attempts, list):
        return _empty("The bundle has no stored API request history.")

    records = []
    for index, attempt in enumerate(attempts, start=1):
        if not isinstance(attempt, dict):
            continue
        try:
            number = int(attempt.get("attempt", index))
        except (TypeError, ValueError):
            number = index
        status = attempt.get("http_status")
        error = attempt.get("error_category")
        request_id = attempt.get("request_id")
        payload = {
            "request_id": request_id,
            "attempt": number,
            "http_status": status,
            "latency_ms": attempt.get("duration_ms"),
            "timeout": bool(error and "timeout" in str(error).casefold()),
            "retry_count": max(0, number - 1),
            "error_category": error,
        }
        records.append(_evidence(
            "bundle:evidence.json",
            run_id,
            attempt.get("requested_at"),
            f"runs/{run_id}/evidence.json#/attempts/{index - 1}",
            payload,
        ))
    if not records:
        return _empty("The bundle contains no usable API request attempts.")
    return {"records": records, "missing_reason": None}


@mcp.tool
def get_raw_response(run_id: str, city: str) -> dict[str, Any]:
    """Return the saved raw response when its run and city match."""
    found = _run_record(run_id)
    if found is None:
        return _empty("No saved run record was found for this run_id.")
    folder, run = found
    recorded_city = str(run.get("city", run.get("partition_key", ""))).strip()
    if not city.strip() or recorded_city.casefold() != city.strip().casefold():
        return _empty("The saved run does not match the requested city.")
    path = _bundle_file(folder, "raw.json")
    if path is None or not path.is_file():
        return _empty("The saved run has no raw.json file.")
    try:
        raw_text = path.read_text(encoding="utf-8")
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except (OSError, UnicodeDecodeError):
        return _empty("The raw response could not be read as UTF-8 text.")
    try:
        payload: Any = json.loads(raw_text)
    except json.JSONDecodeError:
        payload = raw_text
    record = _evidence(
        "bundle:raw.json",
        run_id,
        run.get("timestamp", run.get("finished_at", run.get("started_at"))) or modified,
        f"runs/{run_id}/raw.json",
        payload,
    )
    return {"records": [record], "missing_reason": None}


@mcp.tool
def get_deployed_version(run_id: str) -> dict[str, Any]:
    """Return deployed and base revision metadata from the saved run record."""
    found = _run_record(run_id)
    if found is None:
        return _empty("No saved run record was found for this run_id.")
    _, run = found
    deployed = run.get("deployed_sha")
    base = run.get("base_sha")
    deployed = str(deployed).strip() if deployed else None
    base = str(base).strip() if base else None
    if deployed is None and base is None:
        return _empty("The run record has no deployed_sha or base_sha values.")
    missing = []
    if deployed is None:
        missing.append("deployed_sha")
    if base is None:
        missing.append("base_sha")
    record = _evidence(
        "bundle:run.json",
        run_id,
        run.get("timestamp", run.get("finished_at", run.get("started_at"))),
        f"runs/{run_id}/run.json#deployed_sha,base_sha",
        {"deployed_sha": deployed, "base_sha": base},
    )
    return {"records": [record], "missing_reason": f"Missing {', '.join(missing)}." if missing else None}


def _find_run_for_shas(base_sha: str, deployed_sha: str) -> str | None:
    root = _root()
    folders: set[Path] = set()
    for runs_root in (root / "runs", root / "output" / "runs"):
        if runs_root.is_dir():
            for path in runs_root.glob("*/run.json"):
                folder = path.parent.resolve()
                if folder == root or root in folder.parents:
                    folders.add(folder)
    if (root / "run.json").is_file():
        folders.add(root)
    for folder in sorted(folders):
        path = _bundle_file(folder, "run.json")
        run = _read_json(path) if path else None
        if not run:
            continue
        if str(run.get("base_sha", "")).casefold() == base_sha.casefold() and str(run.get("deployed_sha", "")).casefold() == deployed_sha.casefold():
            run_id = str(run.get("run_id", ""))
            if _safe_run_id(run_id):
                return run_id
    return None


@mcp.tool
def get_commit_diff(base_sha: str, deployed_sha: str) -> dict[str, Any]:
    """Read a committed Git diff for the SHA pair recorded by a saved run."""
    if not SHA_PATTERN.fullmatch(base_sha or "") or not SHA_PATTERN.fullmatch(deployed_sha or ""):
        return _empty("Both revisions must be hexadecimal Git commit IDs.")
    run_id = _find_run_for_shas(base_sha, deployed_sha)
    if run_id is None:
        return _empty("No saved run record matched the supplied base/deployed SHA pair.")
    environment = dict(os.environ)
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = subprocess.run(
            ["git", "diff", "--no-ext-diff", "--unified=3", base_sha, deployed_sha, "--"],
            cwd=_repo_root(),
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _empty("The local Git diff could not be read.")
    if result.returncode != 0:
        return _empty("One or both revisions are unavailable in the local Git repository.")
    diff = result.stdout
    truncated = len(diff) > MAX_DIFF_CHARS
    if truncated:
        diff = diff[:MAX_DIFF_CHARS] + "\n[diff truncated]"
    record = _evidence(
        "git:commit_diff",
        run_id,
        datetime.now(timezone.utc),
        f"git:{base_sha}..{deployed_sha}",
        {"base_sha": base_sha, "deployed_sha": deployed_sha, "diff": _text(diff), "truncated": truncated},
    )
    return {"records": [record], "missing_reason": None}


if __name__ == "__main__":
    mcp.run()
