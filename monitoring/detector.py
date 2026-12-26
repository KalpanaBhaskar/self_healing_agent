"""Poll Prefect and read-only observability views, then emit deduplicated alerts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx


LOG = logging.getLogger("monitoring.detector")
ALERT_SIGNALS = {"task_failure", "missed_run", "stale_run", "stale_data", "volume_anomaly", "value_anomaly", "schema_drift", "slow_run", "duplicate_delivery", "silent_failure"}
FAILED_STATES = {"failed", "crashed"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def as_text(value: Any, fallback: str = "unknown") -> str:
    if value is None or not str(value).strip():
        return fallback
    return str(value).strip()


@dataclass(frozen=True)
class Candidate:
    run_id: str
    task: str
    city: str
    signal: str

    def key(self) -> tuple[str, str, str]:
        return self.run_id, self.task, self.signal


@dataclass(frozen=True)
class DetectorConfig:
    source_stale_seconds: int = 1800
    run_interval_seconds: int = 300
    missed_grace_seconds: int = 180
    stale_run_multiplier: int = 2
    expected_cities: tuple[str, ...] = ()


def _city_from_prefect(run: dict[str, Any]) -> str:
    parameters = run.get("parameters")
    if isinstance(parameters, dict):
        for key in ("city", "partition_key"):
            if parameters.get(key):
                return as_text(parameters[key])
    return as_text(run.get("name"))


def detect(
    prefect_runs: Iterable[dict[str, Any]],
    metrics: Iterable[dict[str, Any]],
    quality_checks: Iterable[dict[str, Any]],
    *,
    now: datetime | None = None,
    config: DetectorConfig | None = None,
) -> list[Candidate]:
    """Build symptom-only candidates from independent runtime and database facts."""
    now = (now or utc_now()).astimezone(timezone.utc)
    config = config or DetectorConfig()
    stale_limit = config.run_interval_seconds * config.stale_run_multiplier
    metric_rows = [dict(row) for row in metrics]
    checks = [dict(row) for row in quality_checks]
    quality_failed_runs = {
        as_text(row.get("run_id"), "")
        for row in checks
        if row.get("test_copy") is not True and as_text(row.get("outcome"), "").lower() == "rejected"
    }
    found: dict[tuple[str, str, str], Candidate] = {}

    def add(run_id: Any, task: Any, city: Any, signal: str) -> None:
        if not run_id or signal not in ALERT_SIGNALS:
            return
        candidate = Candidate(as_text(run_id), as_text(task), as_text(city), signal)
        found.setdefault(candidate.key(), candidate)

    metric_failed_runs: set[str] = set()
    city_by_run: dict[str, str] = {}
    for row in metric_rows:
        run_id = as_text(row.get("run_id"), "")
        if not run_id:
            continue
        city = as_text(row.get("city", row.get("partition_key")))
        city_by_run[run_id] = city
        task = as_text(row.get("task", row.get("stage")), "flow")
        status = as_text(row.get("status"), "").lower()
        outcome = as_text(row.get("outcome"), "").lower()
        if status in FAILED_STATES or outcome in FAILED_STATES or row.get("error_type"):
            metric_failed_runs.add(run_id)
            add(run_id, task, city, "task_failure")

        if status == "success" and row.get("review_signal"):
            add(run_id, task, city, row["review_signal"])
            continue
        if status == "success" and row.get("value_alerts"):
            add(run_id, task, city, "value_anomaly")
        if status == "success" and row.get("volume_alert"):
            add(run_id, task, city, "volume_anomaly")
        source_age = row.get("source_age_seconds")
        if source_age is not None:
            try:
                if float(source_age) > config.source_stale_seconds:
                    add(run_id, task, city, "stale_data")
            except (TypeError, ValueError):
                pass

    for run in prefect_runs:
        state = as_text(run.get("state_type", run.get("state_name")), "").lower()
        run_id = run.get("id", run.get("run_id"))
        run_key = as_text(run_id, "")
        if state in FAILED_STATES and run_key not in metric_failed_runs and run_key not in quality_failed_runs:
            add(run_id, "flow", _city_from_prefect(run), "task_failure")

        expected = parse_time(run.get("expected_start_time"))
        if state == "scheduled" and expected and (now - expected).total_seconds() > config.missed_grace_seconds:
            add(run_id, "schedule", _city_from_prefect(run), "missed_run")
        started = parse_time(run.get("start_time"))
        if state == "running" and started and (now - started).total_seconds() > stale_limit:
            add(run_id, "flow", _city_from_prefect(run), "stale_run")

    for row in checks:
        if row.get("test_copy") is True:
            continue
        if as_text(row.get("outcome"), "").lower() == "rejected":
            run_id = row.get("run_id")
            if as_text(run_id, "") not in metric_failed_runs:
                add(run_id, "validate", city_by_run.get(as_text(run_id, "")), "task_failure")

    # Compare one schema fingerprint per run, not per task metric row.
    run_schemas: dict[str, dict[str, Any]] = {}
    for row in metric_rows:
        run_id = as_text(row.get("run_id"), "")
        schema = row.get("schema_version")
        if not run_id or schema is None:
            continue
        entry = run_schemas.setdefault(run_id, {
            "city": as_text(row.get("city", row.get("partition_key"))),
            "dataset": as_text(row.get("dataset_id")),
            "started_at": parse_time(row.get("started_at")) or datetime.min.replace(tzinfo=timezone.utc),
            "schema": str(schema),
        })
        if row.get("started_at") and (parse_time(row["started_at"]) or entry["started_at"]) > entry["started_at"]:
            entry["started_at"] = parse_time(row["started_at"])
            entry["schema"] = str(schema)

    histories: dict[tuple[str, str], list[tuple[str, dict[str, Any]]]] = {}
    for run_id, entry in run_schemas.items():
        histories.setdefault((entry["dataset"], entry["city"]), []).append((run_id, entry))
    for history in histories.values():
        history.sort(key=lambda item: item[1]["started_at"])
        for previous, current in zip(history, history[1:]):
            if previous[1]["schema"] != current[1]["schema"]:
                add(current[0], "validate", current[1]["city"], "schema_drift")

    # A worker outage can leave the last known successful city run stale even when
    # Prefect has not created a new flow-run record. The persisted run ID anchors
    # the alert to evidence that exists in the database.
    latest_success: dict[str, tuple[str, datetime]] = {}
    all_cities = set(config.expected_cities)
    for row in metric_rows:
        city = as_text(row.get("city", row.get("partition_key")), "")
        all_cities.add(city) if city != "unknown" else None
        if as_text(row.get("status"), "").lower() != "success":
            continue
        finished = parse_time(row.get("finished_at")) or parse_time(row.get("started_at"))
        run_id = as_text(row.get("run_id"), "")
        if city and run_id and finished and (city not in latest_success or finished > latest_success[city][1]):
            latest_success[city] = (run_id, finished)
    for city in all_cities:
        last = latest_success.get(city)
        if last and (now - last[1]).total_seconds() > stale_limit:
            add(last[0], "schedule", city, "stale_run")

    return list(found.values())


class PrefectReader:
    def __init__(self, api_url: str, api_key: str | None = None, limit: int = 500):
        self.url = api_url.rstrip("/") + "/flow_runs/filter"
        self.api_key = api_key
        self.limit = max(1, min(limit, 5000))

    async def read(self) -> list[dict[str, Any]]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                self.url,
                headers=headers,
                json={"sort": "START_TIME_DESC", "limit": self.limit},
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, list):
                raise ValueError("Prefect flow-run response was not a list")
            return [row for row in body if isinstance(row, dict)]


class PostgresReader:
    """Read Member 1's metrics and quality evidence with the restricted DB role."""

    def __init__(self, limit: int = 5000):
        self.limit = max(1, min(limit, 20000))

    def read(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("Install psycopg to read PostgreSQL monitoring data") from exc

        connection = psycopg.connect(
            host=os.getenv("PLATFORM_HOST", "postgres"),
            port=int(os.getenv("PLATFORM_PORT", "5432")),
            dbname=os.getenv("PLATFORM_DATABASE", "platform"),
            user=os.getenv("PLATFORM_READER_USER", "evidence_reader"),
            password=os.getenv("PLATFORM_READER", ""),
            connect_timeout=5,
            autocommit=True,
            row_factory=dict_row,
        )
        try:
            connection.execute("SET default_transaction_read_only=on")
            metrics = connection.execute(
                """SELECT run_id,dataset_id,partition_key AS city,status,started_at,finished_at,
                          stage AS task,outcome,error_type,source_age_seconds,schema_version
                   FROM observability.metrics
                   ORDER BY started_at DESC LIMIT %s""",
                (self.limit,),
            ).fetchall()
            checks = connection.execute(
                """SELECT run_id,outcome,test_copy,errors,checked_at
                   FROM observability.quality_evidence
                   ORDER BY checked_at DESC LIMIT %s""",
                (self.limit,),
            ).fetchall()
            return (
                [dict(row) for row in metrics],
                [dict(row) for row in checks],
            )
        finally:
            connection.close()


class AlertWriter:
    """Persist alerts and their dedupe keys; each emitted file has the fixed schema."""

    def __init__(self, alert_dir: Path, ledger_path: Path):
        self.alert_dir = alert_dir
        self.ledger_path = ledger_path
        self.alert_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.ledger_path)) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS emitted_alerts (
                       run_id TEXT NOT NULL,
                       task TEXT NOT NULL,
                       signal TEXT NOT NULL,
                       alert_id TEXT NOT NULL,
                       PRIMARY KEY (run_id,task,signal)
                   )"""
            )
            db.commit()

    def emit(self, candidate: Candidate, timestamp: datetime | None = None) -> dict[str, str] | None:
        key = candidate.key()
        if not all(key) or candidate.signal not in ALERT_SIGNALS:
            raise ValueError("Invalid alert candidate")
        alert = {
            "alert_id": str(uuid.uuid4()),
            "run_id": candidate.run_id,
            "task": candidate.task,
            "city": candidate.city,
            "signal": candidate.signal,
            "timestamp": iso_utc(timestamp or utc_now()),
        }
        digest = hashlib.sha256("\0".join(key).encode("utf-8")).hexdigest()[:24]
        folder = self.alert_dir / digest
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / "alert.json"
        temporary = folder / f".{uuid.uuid4().hex}.tmp"
        with closing(sqlite3.connect(self.ledger_path, timeout=10)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                result = db.execute(
                    "INSERT OR IGNORE INTO emitted_alerts(run_id,task,signal,alert_id) VALUES(?,?,?,?)",
                    (*key, alert["alert_id"]),
                )
                if result.rowcount == 0:
                    db.rollback()
                    return None
                temporary.write_text(json.dumps(alert, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                os.replace(temporary, destination)
                db.commit()
                return alert
            except Exception:
                db.rollback()
                temporary.unlink(missing_ok=True)
                raise


def _load_config() -> DetectorConfig:
    cities = tuple(value.strip() for value in os.getenv("EXPECTED_CITIES", "").split(",") if value.strip())
    return DetectorConfig(
        source_stale_seconds=int(os.getenv("SOURCE_STALE_SECONDS", "1800")),
        run_interval_seconds=int(os.getenv("RUN_INTERVAL_SECONDS", "300")),
        missed_grace_seconds=int(os.getenv("MISSED_RUN_GRACE_SECONDS", "180")),
        stale_run_multiplier=int(os.getenv("STALE_RUN_MULTIPLIER", "2")),
        expected_cities=cities,
    )


async def monitor_forever() -> None:
    interval = max(5, int(os.getenv("DETECTOR_POLL_SECONDS", "30")))
    api_url = os.getenv("PREFECT_API_URL", "http://prefect:4200/api")
    prefect = PrefectReader(api_url, os.getenv("PREFECT_API_KEY"))
    database = PostgresReader()
    output = Path(os.getenv("ALERT_DIR", "output/alerts"))
    writer = AlertWriter(output, Path(os.getenv("ALERT_DEDUPE_DB", "output/.monitoring-dedupe.sqlite3")))
    config = _load_config()

    while True:
        cycle_now = utc_now()
        prefect_runs: list[dict[str, Any]] = []
        metrics: list[dict[str, Any]] = []
        checks: list[dict[str, Any]] = []
        try:
            prefect_runs = await prefect.read()
        except Exception as exc:
            LOG.warning("Prefect poll unavailable; database monitoring continues: %s", exc)
        try:
            metrics, checks = await asyncio.to_thread(database.read)
        except Exception as exc:
            LOG.warning("Database poll unavailable; Prefect monitoring continues: %s", exc)

        for candidate in detect(prefect_runs, metrics, checks, now=cycle_now, config=config):
            try:
                alert = writer.emit(candidate, cycle_now)
                if alert:
                    LOG.warning("Alert written: %s", alert["alert_id"])
            except Exception:
                LOG.exception("Could not persist an alert")
        await asyncio.sleep(interval)


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), stream=sys.stderr)
    try:
        asyncio.run(monitor_forever())
    except KeyboardInterrupt:
        LOG.info("Detector stopped")


if __name__ == "__main__":
    main()
