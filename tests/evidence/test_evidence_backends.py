"""Local-only evidence tests; the live database test requires a disposable test DB."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from agent.mcp_gateway import call_tool
from monitoring.detector import AlertWriter, Candidate, DetectorConfig, detect


@contextmanager
def local_temp_directory():
    parent = Path.cwd() / "output" / "evidence-test-fixtures"
    parent.mkdir(parents=True, exist_ok=True)
    root = parent / uuid4().hex
    root.mkdir()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


class LocalProxyHandler(BaseHTTPRequestHandler):
    status = 429
    delay = 0.0
    targets: list[str] = []

    def do_GET(self):
        type(self).targets.append(self.path)
        if type(self).delay:
            time.sleep(type(self).delay)
        body = b"local test proxy response"
        try:
            self.send_response(type(self).status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *_args):
        pass


def write_bundle(root: Path, run_id: str, *, city: str, task: str, attempts: list[dict], log: str = "") -> None:
    folder = root / "runs" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    (folder / "run.json").write_text(json.dumps({
        "run_id": run_id,
        "task": task,
        "city": city,
        "status": "failed",
        "timestamp": now,
        "deployed_sha": "a" * 40,
        "base_sha": "b" * 40,
    }), encoding="utf-8")
    (folder / "evidence.json").write_text(json.dumps({"attempts": attempts}), encoding="utf-8")
    if log:
        (folder / "task.log").write_text(log, encoding="utf-8")


def attempt_record(run_id: str, attempt: int, status: int | None, error: str | None, duration_ms: int) -> dict:
    return {
        "request_id": f"request-{run_id}-{attempt}",
        "run_id": run_id,
        "attempt": attempt,
        "requested_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "duration_ms": duration_ms,
        "http_status": status,
        "error_category": error,
    }


class LocalProxyEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_rate_limit_and_timeout_are_stored_without_public_network_access(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), LocalProxyHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        proxy = f"http://127.0.0.1:{server.server_port}"
        try:
            scenarios = (
                ("rate-limit", 429, 0.0, 1.0, 429, "HTTPError", False),
                ("timeout", 200, 0.15, 0.02, None, "ReadTimeout", True),
            )
            with local_temp_directory() as root:
                for label, status, delay, timeout, saved_status, error, timed_out in scenarios:
                    with self.subTest(scenario=label):
                        LocalProxyHandler.status = status
                        LocalProxyHandler.delay = delay
                        LocalProxyHandler.targets = []
                        started = time.monotonic()
                        observed_status = None
                        error_category = None
                        try:
                            with httpx.Client(proxy=proxy, trust_env=False, timeout=timeout) as client:
                                response = client.get("http://api.open-meteo.com/v1/forecast")
                                observed_status = response.status_code
                                if response.status_code == 429:
                                    error_category = "HTTPError"
                        except httpx.TimeoutException:
                            error_category = "ReadTimeout"
                        duration_ms = round((time.monotonic() - started) * 1000)
                        self.assertTrue(LocalProxyHandler.targets)
                        self.assertTrue(all("api.open-meteo.com" in target for target in LocalProxyHandler.targets))
                        self.assertEqual(observed_status, saved_status)
                        self.assertEqual(error_category, error)

                        run_id = f"proxy-{label}"
                        attempts = [attempt_record(run_id, 1, saved_status, error_category, duration_ms)]
                        write_bundle(root, run_id, city="Chennai", task="fetch", attempts=attempts)
                        with patch.dict(os.environ, {
                            "INCIDENT_BUNDLE": str(root),
                            "EVIDENCE_BACKEND": "bundle",
                        }, clear=False):
                            result = await call_tool("get_api_request_history", {"run_id": run_id})

                        self.assertIsNone(result["missing_reason"])
                        self.assertEqual(len(result["records"]), 1)
                        payload = result["records"][0]["payload"]
                        self.assertEqual(payload["http_status"], saved_status)
                        self.assertEqual(payload["timeout"], timed_out)
                        self.assertEqual(payload["retry_count"], 0)
                        self.assertTrue(payload["untrusted_content"])
                        self.assertEqual(payload["suspicious_instructions"], [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class AlertDeduplicationTests(unittest.TestCase):
    def test_failed_task_emits_exactly_one_alert_across_sources_and_polls(self):
        now = datetime.now(timezone.utc)
        run_id = "failed-run-1"
        candidates = detect(
            prefect_runs=[{"id": run_id, "state_type": "FAILED", "parameters": {"city": "Chennai"}}],
            metrics=[{
                "run_id": run_id,
                "city": "Chennai",
                "task": "process",
                "status": "failed",
                "outcome": "failed",
                "started_at": now,
                "finished_at": now,
            }],
            quality_checks=[{"run_id": run_id, "outcome": "rejected", "test_copy": False}],
            now=now,
            config=DetectorConfig(),
        )
        failures = [candidate for candidate in candidates if candidate.signal == "task_failure"]
        self.assertEqual(failures, [Candidate(run_id, "process", "Chennai", "task_failure")])

        with local_temp_directory() as root:
            writer = AlertWriter(root / "alerts", root / "dedupe.sqlite3")
            first_poll = [writer.emit(candidate, now) for candidate in failures]
            second_poll = [writer.emit(candidate, now) for candidate in failures]
            emitted = [alert for alert in first_poll + second_poll if alert is not None]
            files = list((root / "alerts").rglob("alert.json"))
            self.assertEqual(len(emitted), 1)
            self.assertEqual(len(files), 1)
            alert = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(alert["run_id"], run_id)
            self.assertEqual(alert["signal"], "task_failure")


@unittest.skipUnless(os.getenv("EVIDENCE_TEST_DATABASE_URL"), "requires a disposable PostgreSQL test database")
class DatabaseEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_revoked_loader_permission_is_distinct_and_live_matches_bundle_evidence(self):
        try:
            import psycopg
            from psycopg import sql
        except ImportError as exc:
            self.skipTest(f"psycopg is not installed: {exc}")

        dsn = os.environ["EVIDENCE_TEST_DATABASE_URL"]
        schema = "evidence_test_" + uuid4().hex[:10]
        role = "loader_test_" + uuid4().hex[:10]
        with psycopg.connect(dsn, autocommit=True) as admin:
            if "test" not in admin.info.dbname.casefold():
                self.skipTest("EVIDENCE_TEST_DATABASE_URL must point to a database with 'test' in its name")

            def cleanup_database_objects():
                with psycopg.connect(dsn, autocommit=True) as cleanup_db:
                    cleanup_db.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
                    cleanup_db.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))

            self.addCleanup(cleanup_database_objects)
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
            admin.execute(sql.SQL("CREATE TABLE {}.loader_probe (value text)").format(sql.Identifier(schema)))
            admin.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            ))
            admin.execute(sql.SQL("GRANT INSERT ON {}.loader_probe TO {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            ))
            admin.execute(sql.SQL("REVOKE INSERT ON {}.loader_probe FROM {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            ))
            admin.execute(sql.SQL("""CREATE TABLE {}.run_evidence (
                run_id text, request_id text, attempt integer, requested_at timestamptz,
                duration_ms integer, http_status integer, error_category text
            )""").format(sql.Identifier(schema)))
            run_id = "equivalence-" + uuid4().hex[:10]
            requested_at = datetime.now(timezone.utc).replace(microsecond=0)
            request_id = "stored-attempt-" + uuid4().hex[:8]
            admin.execute(
                sql.SQL("INSERT INTO {}.run_evidence VALUES (%s,%s,%s,%s,%s,%s,%s)").format(sql.Identifier(schema)),
                (run_id, request_id, 1, requested_at, 23, 429, "http_error"),
            )

            permission_error = None
            admin.execute("BEGIN")
            admin.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            try:
                admin.execute(sql.SQL("INSERT INTO {}.loader_probe(value) VALUES (%s)").format(
                    sql.Identifier(schema)
                ), ("blocked",))
            except psycopg.errors.InsufficientPrivilege as exc:
                permission_error = f"SQLSTATE {exc.sqlstate}: {exc}"
            finally:
                admin.rollback()

            self.assertIsNotNone(permission_error)
            self.assertIn("42501", permission_error)
            self.assertIn("permission denied", permission_error.casefold())

            with local_temp_directory() as root:
                permission_run = "permission-denied-" + uuid4().hex[:8]
                write_bundle(
                    root,
                    permission_run,
                    city="Chennai",
                    task="load",
                    attempts=[],
                    log=permission_error,
                )
                equivalent_folder = root / "runs" / run_id
                equivalent_folder.mkdir(parents=True, exist_ok=True)
                now = requested_at.isoformat().replace("+00:00", "Z")
                (equivalent_folder / "run.json").write_text(json.dumps({
                    "run_id": run_id,
                    "task": "fetch",
                    "city": "Chennai",
                    "status": "failed",
                    "timestamp": now,
                    "deployed_sha": "a" * 40,
                    "base_sha": "b" * 40,
                }), encoding="utf-8")
                (equivalent_folder / "evidence.json").write_text(json.dumps({"attempts": [{
                    "request_id": request_id,
                    "run_id": run_id,
                    "attempt": 1,
                    "requested_at": now,
                    "duration_ms": 23,
                    "http_status": 429,
                    "error_category": "http_error",
                }]}), encoding="utf-8")

                with patch.dict(os.environ, {
                    "INCIDENT_BUNDLE": str(root),
                    "EVIDENCE_BACKEND": "bundle",
                }, clear=False):
                    permission_logs = await call_tool("get_task_logs", {"run_id": permission_run, "task": "load"})
                    permission_history = await call_tool("get_api_request_history", {"run_id": permission_run})
                self.assertIn("permission denied", permission_logs["records"][0]["payload"]["line"].casefold())
                self.assertIn("42501", permission_logs["records"][0]["payload"]["line"])
                self.assertEqual(permission_history["records"], [])

                with patch.dict(os.environ, {
                    "INCIDENT_BUNDLE": str(root),
                    "EVIDENCE_BACKEND": "live",
                    "EVIDENCE_DATABASE_URL": dsn,
                    "EVIDENCE_DB_SCHEMA": schema,
                }, clear=False):
                    live = await call_tool("get_api_request_history", {"run_id": run_id})
                with patch.dict(os.environ, {
                    "INCIDENT_BUNDLE": str(root),
                    "EVIDENCE_BACKEND": "bundle",
                }, clear=False):
                    bundled = await call_tool("get_api_request_history", {"run_id": run_id})

                self.assertEqual(live["records"][0]["run_id"], bundled["records"][0]["run_id"])
                self.assertEqual(live["records"][0]["observed_at"], bundled["records"][0]["observed_at"])
                self.assertEqual(live["records"][0]["payload"], bundled["records"][0]["payload"])
