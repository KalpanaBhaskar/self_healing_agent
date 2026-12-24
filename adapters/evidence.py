"""Live and saved-bundle implementations of the evidence tool contract."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


TOOL_NAMES = {
    "get_task_logs",
    "get_api_request_history",
    "get_raw_response",
    "get_deployed_version",
    "get_commit_diff",
}
SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _empty(reason: str) -> dict[str, Any]:
    return {"records": [], "missing_reason": reason}


def _timestamp(value: Any) -> str:
    parsed: datetime | None = None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
    if parsed is None:
        parsed = datetime.now(timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _record(source: str, run_id: str, observed_at: Any, locator: str, payload: Any) -> dict[str, Any]:
    stable = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(f"{source}\0{run_id}\0{locator}\0{stable}".encode("utf-8")).hexdigest()[:24]
    return {
        "evidence_id": f"ev-{digest}",
        "source": source,
        "run_id": run_id,
        "observed_at": _timestamp(observed_at),
        "locator": locator,
        "payload": payload,
    }


def _bundle_root() -> Path:
    return Path(os.getenv("INCIDENT_BUNDLE", "/app/input")).resolve()


def _safe_run_id(run_id: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", run_id)) and run_id not in {".", ".."}


def _bundle_folder(run_id: str) -> Path | None:
    root = _bundle_root()
    if not _safe_run_id(run_id):
        return None
    for folder in (root / "runs" / run_id, root / "output" / "runs" / run_id, root / run_id):
        resolved = folder.resolve()
        if (resolved == root or root in resolved.parents) and resolved.is_dir():
            return resolved
    return None


def _bundle_file(folder: Path, name: str) -> Path | None:
    resolved = (folder / name).resolve()
    return resolved if resolved == folder or folder in resolved.parents else None


def _bundle_run(run_id: str) -> tuple[Path, dict[str, Any]] | None:
    folder = _bundle_folder(run_id)
    path = _bundle_file(folder, "run.json") if folder else None
    if path is None:
        return None
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(run, dict) or str(run.get("run_id", "")) != run_id:
        return None
    return folder, run


def _bundle_pair(base_sha: str, deployed_sha: str) -> tuple[str, dict[str, Any]] | None:
    root = _bundle_root()
    folders: set[Path] = set()
    for parent in (root / "runs", root / "output" / "runs"):
        if parent.is_dir():
            for path in parent.glob("*/run.json"):
                folder = path.parent.resolve()
                if folder == root or root in folder.parents:
                    folders.add(folder)
    if (root / "run.json").is_file():
        folders.add(root)
    for folder in sorted(folders):
        path = _bundle_file(folder, "run.json")
        if path is None:
            continue
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(run, dict):
            continue
        if str(run.get("base_sha", "")).casefold() == base_sha.casefold() and str(run.get("deployed_sha", "")).casefold() == deployed_sha.casefold():
            run_id = str(run.get("run_id", ""))
            if _safe_run_id(run_id):
                return run_id, run
    return None


class BundleAdapter:
    """Read the configured saved bundle without importing the FastMCP server."""

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in TOOL_NAMES:
            return _empty("The requested evidence tool is unavailable.")
        if name == "get_commit_diff":
            return await asyncio.to_thread(self.get_commit_diff, args["base_sha"], args["deployed_sha"])
        found = _bundle_run(args["run_id"])
        if found is None:
            return _empty("No saved run record was found for this run_id.")
        folder, run = found
        if name == "get_task_logs":
            return await asyncio.to_thread(self.get_task_logs, folder, run, args["run_id"], args["task"])
        if name == "get_api_request_history":
            return await asyncio.to_thread(self.get_api_request_history, folder, args["run_id"])
        if name == "get_raw_response":
            return await asyncio.to_thread(self.get_raw_response, folder, run, args["run_id"], args["city"])
        if name == "get_deployed_version":
            return self.get_deployed_version(run, args["run_id"])
        return _empty("The requested evidence tool is unavailable.")

    @staticmethod
    def get_task_logs(folder: Path, run: dict[str, Any], run_id: str, task: str) -> dict[str, Any]:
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
        records = []
        for number, line in enumerate(lines, start=1):
            tag = line.split("|", 1)[0].strip().casefold() if "|" in line else ""
            if requested != run_task and requested not in tag and requested not in line.casefold():
                continue
            first = line.split(maxsplit=1)[0] if line.strip() else ""
            records.append(_record(
                "bundle:task.log", run_id, first or modified,
                f"runs/{run_id}/task.log#line:{number}", {"task": task, "line": line},
            ))
            if len(records) >= 500:
                break
        return {"records": records, "missing_reason": None} if records else _empty(
            "No task log lines matched the requested task."
        )

    @staticmethod
    def get_api_request_history(folder: Path, run_id: str) -> dict[str, Any]:
        path = _bundle_file(folder, "evidence.json")
        try:
            evidence = json.loads(path.read_text(encoding="utf-8")) if path else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            evidence = None
        attempts = evidence.get("attempts") if isinstance(evidence, dict) else None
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
            error = attempt.get("error_category")
            payload = {
                "request_id": attempt.get("request_id"),
                "attempt": number,
                "http_status": attempt.get("http_status"),
                "latency_ms": attempt.get("duration_ms"),
                "timeout": bool(error and "timeout" in str(error).casefold()),
                "retry_count": max(0, number - 1),
                "error_category": error,
            }
            records.append(_record(
                "bundle:evidence.json", run_id, attempt.get("requested_at"),
                f"runs/{run_id}/evidence.json#/attempts/{index - 1}", payload,
            ))
        return {"records": records, "missing_reason": None} if records else _empty(
            "The bundle contains no usable API request attempts."
        )

    @staticmethod
    def get_raw_response(folder: Path, run: dict[str, Any], run_id: str, city: str) -> dict[str, Any]:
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
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            payload = raw_text
        record = _record(
            "bundle:raw.json", run_id,
            run.get("timestamp", run.get("finished_at", run.get("started_at"))) or modified,
            f"runs/{run_id}/raw.json", payload,
        )
        return {"records": [record], "missing_reason": None}

    @staticmethod
    def get_deployed_version(run: dict[str, Any], run_id: str) -> dict[str, Any]:
        deployed = str(run["deployed_sha"]).strip() if run.get("deployed_sha") else None
        base = str(run["base_sha"]).strip() if run.get("base_sha") else None
        if deployed is None and base is None:
            return _empty("The run record has no deployed_sha or base_sha values.")
        missing = [name for name, value in (("deployed_sha", deployed), ("base_sha", base)) if not value]
        record = _record(
            "bundle:run.json", run_id,
            run.get("timestamp", run.get("finished_at", run.get("started_at"))),
            f"runs/{run_id}/run.json#deployed_sha,base_sha",
            {"deployed_sha": deployed, "base_sha": base},
        )
        return {"records": [record], "missing_reason": f"Missing {', '.join(missing)}." if missing else None}

    @staticmethod
    def get_commit_diff(base_sha: str, deployed_sha: str) -> dict[str, Any]:
        if not SHA_PATTERN.fullmatch(base_sha or "") or not SHA_PATTERN.fullmatch(deployed_sha or ""):
            return _empty("Both revisions must be hexadecimal Git commit IDs.")
        match = _bundle_pair(base_sha, deployed_sha)
        if match is None:
            return _empty("No saved run record matched the supplied base/deployed SHA pair.")
        run_id, _ = match
        environment = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        repository = Path(os.getenv("GIT_REPOSITORY", Path(__file__).resolve().parents[1])).resolve()
        try:
            result = subprocess.run(
                ["git", "diff", "--no-ext-diff", "--unified=3", base_sha, deployed_sha, "--"],
                cwd=repository, env=environment, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=20, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return _empty("The local Git diff could not be read.")
        if result.returncode != 0:
            return _empty("One or both revisions are unavailable in the local Git repository.")
        truncated = len(result.stdout) > 200_000
        diff = result.stdout[:200_000] + ("\n[diff truncated]" if truncated else "")
        record = _record(
            "git:commit_diff", run_id, datetime.now(timezone.utc),
            f"git:{base_sha}..{deployed_sha}",
            {"base_sha": base_sha, "deployed_sha": deployed_sha, "diff": diff, "truncated": truncated},
        )
        return {"records": [record], "missing_reason": None}


class LiveAdapter:
    """Read live Prefect logs and evidence_reader-visible PostgreSQL views."""

    def _connect(self):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("Install adapters/requirements.txt for live PostgreSQL evidence") from exc
        dsn = os.getenv("EVIDENCE_DATABASE_URL")
        if dsn:
            return psycopg.connect(
                dsn,
                connect_timeout=5,
                autocommit=True,
                row_factory=dict_row,
            )
        return psycopg.connect(
            host=os.getenv("PLATFORM_HOST", "postgres"),
            port=int(os.getenv("PLATFORM_PORT", "5432")),
            dbname=os.getenv("PLATFORM_DATABASE", "platform"),
            user=os.getenv("PLATFORM_READER_USER", "evidence_reader"),
            password=os.getenv("PLATFORM_READER", ""),
            connect_timeout=5,
            autocommit=True,
            row_factory=dict_row,
        )

    async def get_task_logs(self, run_id: str, task: str) -> dict[str, Any]:
        api_url = os.getenv("PREFECT_API_URL", "http://prefect:4200/api").rstrip("/")
        headers = {}
        if os.getenv("PREFECT_API_KEY"):
            headers["Authorization"] = f"Bearer {os.environ['PREFECT_API_KEY']}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    api_url + "/logs/filter",
                    headers=headers,
                    json={
                        "logs": {"flow_run_id": {"any_": [run_id]}},
                        "limit": 500,
                        "sort": "TIMESTAMP_ASC",
                    },
                )
                response.raise_for_status()
                rows = response.json()
        except (httpx.HTTPError, ValueError):
            return _empty("Live Prefect logs are unavailable for this run.")
        if not isinstance(rows, list):
            return _empty("Prefect returned an invalid log response.")
        records = []
        for row in rows:
            if not isinstance(row, dict) or str(row.get("flow_run_id", "")) != run_id:
                continue
            message = str(row.get("message", ""))
            if task.casefold() not in message.casefold():
                continue
            locator = f"prefect:log:{row.get('id', len(records))}"
            records.append(_record(
                "prefect:logs",
                run_id,
                row.get("timestamp"),
                locator,
                {"task": task, "message": message},
            ))
        if not records:
            return _empty("No live Prefect log entries matched the requested task.")
        return {"records": records[:500], "missing_reason": None}

    def get_api_request_history(self, run_id: str) -> dict[str, Any]:
        schema = os.getenv("EVIDENCE_DB_SCHEMA", "observability")
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            return _empty("The configured evidence schema name is invalid.")
        with self._connect() as db:
            db.execute("SET default_transaction_read_only=on")
            rows = db.execute(
                f"""SELECT request_id,attempt,requested_at,duration_ms,http_status,error_category
                    FROM {schema}.run_evidence WHERE run_id=%s ORDER BY attempt""",
                (run_id,),
            ).fetchall()
        if not rows:
            return _empty("No live request attempts matched this run_id.")
        records = []
        for row in rows:
            error = row["error_category"]
            payload = {
                "request_id": row["request_id"],
                "attempt": row["attempt"],
                "http_status": row["http_status"],
                "latency_ms": row["duration_ms"],
                "timeout": bool(error and "timeout" in str(error).casefold()),
                "retry_count": max(0, int(row["attempt"]) - 1),
                "error_category": error,
            }
            records.append(_record(
                f"postgres:{schema}.run_evidence",
                run_id,
                row["requested_at"],
                f"run_evidence:{row['request_id']}",
                payload,
            ))
        return {"records": records, "missing_reason": None}

    def get_raw_response(self, run_id: str, city: str) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("SET default_transaction_read_only=on")
            row = db.execute(
                """SELECT e.request_id,e.received_at,e.checksum,e.response
                   FROM observability.weather_evidence e
                   JOIN observability.run_evidence r USING(run_id,request_id)
                   WHERE e.run_id=%s AND lower(r.partition_key)=lower(%s)
                   ORDER BY e.received_at DESC LIMIT 1""",
                (run_id, city),
            ).fetchone()
        if row is None:
            return _empty("No saved response evidence matched the run and city.")
        if row["response"] is None:
            return _empty("The run has no successful response body in the evidence view.")
        record = _record(
            "postgres:observability.weather_evidence",
            run_id,
            row["received_at"],
            f"weather_evidence:{row['request_id']}",
            {
                "raw_response_id": row["request_id"],
                "response": row["response"],
                "checksum": row["checksum"],
            },
        )
        return {
            "records": [record],
            "missing_reason": "The read-only evidence view exposes a public field projection, not the original response bytes.",
        }

    def get_deployed_version(self, run_id: str) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("SET default_transaction_read_only=on")
            row = db.execute(
                """SELECT deployed_sha,base_sha,finished_at,started_at
                   FROM observability.run_evidence WHERE run_id=%s
                   ORDER BY started_at DESC LIMIT 1""",
                (run_id,),
            ).fetchone()
        if row is None:
            return _empty("No live run metadata matched this run_id.")
        deployed = row["deployed_sha"]
        base = row["base_sha"]
        if not deployed and not base:
            return _empty("The live run has no deployed_sha or base_sha values.")
        missing = [name for name, value in (("deployed_sha", deployed), ("base_sha", base)) if not value]
        record = _record(
            "postgres:observability.run_evidence",
            run_id,
            row["finished_at"] or row["started_at"],
            f"run_evidence:{run_id}#deployed_sha,base_sha",
            {"deployed_sha": deployed, "base_sha": base},
        )
        reason = f"Missing {', '.join(missing)}." if missing else None
        return {"records": [record], "missing_reason": reason}

    def get_commit_diff(self, base_sha: str, deployed_sha: str) -> dict[str, Any]:
        if not SHA_PATTERN.fullmatch(base_sha or "") or not SHA_PATTERN.fullmatch(deployed_sha or ""):
            return _empty("Both revisions must be hexadecimal Git commit IDs.")
        with self._connect() as db:
            db.execute("SET default_transaction_read_only=on")
            row = db.execute(
                """SELECT run_id FROM observability.run_evidence
                   WHERE base_sha=%s AND deployed_sha=%s
                   ORDER BY started_at DESC LIMIT 1""",
                (base_sha, deployed_sha),
            ).fetchone()
        if row is None:
            return _empty("No live run metadata matched the supplied SHA pair.")
        environment = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        repository = Path(os.getenv("GIT_REPOSITORY", Path(__file__).resolve().parents[1])).resolve()
        try:
            result = subprocess.run(
                ["git", "diff", "--no-ext-diff", "--unified=3", base_sha, deployed_sha, "--"],
                cwd=repository,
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
        truncated = len(result.stdout) > 200_000
        diff = result.stdout[:200_000] + ("\n[diff truncated]" if truncated else "")
        record = _record(
            "git:commit_diff",
            str(row["run_id"]),
            datetime.now(timezone.utc),
            f"git:{base_sha}..{deployed_sha}",
            {"base_sha": base_sha, "deployed_sha": deployed_sha, "diff": diff, "truncated": truncated},
        )
        return {"records": [record], "missing_reason": None}

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "get_task_logs":
            return await self.get_task_logs(str(args["run_id"]), str(args["task"]))
        if name == "get_api_request_history":
            return await asyncio.to_thread(self.get_api_request_history, str(args["run_id"]))
        if name == "get_raw_response":
            return await asyncio.to_thread(self.get_raw_response, str(args["run_id"]), str(args["city"]))
        if name == "get_deployed_version":
            return await asyncio.to_thread(self.get_deployed_version, str(args["run_id"]))
        if name == "get_commit_diff":
            return await asyncio.to_thread(self.get_commit_diff, str(args["base_sha"]), str(args["deployed_sha"]))
        return _empty("The requested evidence tool is unavailable.")


def bundle_supports(name: str, args: dict[str, Any]) -> bool:
    if name == "get_commit_diff":
        return _bundle_pair(str(args["base_sha"]), str(args["deployed_sha"])) is not None
    return _bundle_run(str(args["run_id"])) is not None


def get_adapter(name: str, args: dict[str, Any], backend: str) -> BundleAdapter | LiveAdapter:
    if backend == "bundle":
        return BundleAdapter()
    if backend == "live":
        return LiveAdapter()
    if backend != "auto":
        raise ValueError("EVIDENCE_BACKEND must be auto, bundle, or live")
    return BundleAdapter() if bundle_supports(name, args) else LiveAdapter()
