"""Shared pytest fixture builders for Person 03 RCA agent tests.

Fixtures stay strictly under tests/agent/ (never imported by production agent code).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent.config import AgentConfig, ModelConfig


def make_test_config(tmp_path: Path, **overrides: Any) -> AgentConfig:
    """Create an isolated AgentConfig storing reports, trace, and SQLite DBs in tmp_path."""
    defaults: dict[str, Any] = {
        "reports_dir": tmp_path / "reports",
        "memory_db_path": tmp_path / "memory" / "agent_memory.sqlite3",
        "checkpoint_db_path": tmp_path / "memory" / "checkpoints.sqlite3",
        "model": ModelConfig(provider="simulated", model_name="simulated-rca-v1", seed=42, temperature=0.0),
        "save_report_json": True,
        "enable_sqlite_memory": True,
        "enable_sqlite_checkpoint": True,
    }
    defaults.update(overrides)
    return AgentConfig(**defaults)


def make_healthy_run(
    run_id: str = "R100",
    task: str = "transform",
    city: str = "Chennai",
    ts: str = "2026-12-22T10:05:00Z",
    deployed_sha: str = "aaa1111",
) -> dict[str, Any]:
    return {
        "run_meta": {
            "run_id": run_id,
            "task": task,
            "city": city,
            "status": "success",
            "timestamp": ts,
            "deployed_sha": deployed_sha,
            "base_sha": deployed_sha,
            "duration_seconds": 1.8,
            "rows_loaded": 24,
        },
        "log_timestamp": ts,
        "task_logs": {
            "task": task,
            "status": "success",
            "log_text": f"INFO {ts} task={task} city={city} fetched=24 validated=24 loaded=24 duration=1.8s",
            "rows_loaded": 24,
            "retries": 0,
        },
        "raw_timestamp": ts,
        "raw_response": {
            "http_status": 200,
            "latency_ms": 142,
            "city": city,
            "body": {
                "latitude": 13.08,
                "longitude": 80.27,
                "current": {
                    "time": "2026-12-22T10:00",
                    "temperature_2m": 29.4,
                    "relative_humidity_2m": 74,
                    "precipitation": 0.0,
                    "wind_speed_10m": 12.1,
                },
            },
        },
        "deployed_version": {
            "deployed_sha": deployed_sha,
            "base_sha": deployed_sha,
            "deployed_at": "2026-12-22T09:00:00Z",
            "config_version": "cfg-v1",
        },
    }


def write_run_folder(
    bundle_dir: Path,
    run_id: str,
    run_meta: dict[str, Any],
    raw_json: dict[str, Any] | None,
    task_log: str | None,
    commit_diffs: dict[str, Any] | None = None,
) -> Path:
    """Create a Team_Work_Split.pdf p.6 run folder structure on disk."""
    run_dir = bundle_dir / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps(run_meta, indent=2), encoding="utf-8")
    if raw_json is not None:
        (run_dir / "raw.json").write_text(json.dumps(raw_json, indent=2), encoding="utf-8")
    if task_log is not None:
        (run_dir / "task.log").write_text(task_log, encoding="utf-8")
    if commit_diffs is not None:
        (bundle_dir / "commit_diffs.json").write_text(json.dumps(commit_diffs, indent=2), encoding="utf-8")
    return bundle_dir


@pytest.fixture
def sql_error_store() -> dict[str, Any]:
    return {
        "runs": {
            "R100": make_healthy_run(run_id="R100", deployed_sha="aaa1111"),
            "R104": {
                "run_meta": {
                    "run_id": "R104",
                    "task": "transform",
                    "city": "Chennai",
                    "status": "failed",
                    "timestamp": "2026-12-22T10:15:00Z",
                    "deployed_sha": "bbb2222",
                    "base_sha": "aaa1111",
                },
                "log_timestamp": "2026-12-22T10:15:02Z",
                "task_logs": {
                    "task": "transform",
                    "status": "failed",
                    "log_text": (
                        "ERROR 2026-12-22T10:15:02Z psycopg.errors.SyntaxError: "
                        'syntax error at or near "FORM" in aggregate query (SQLSTATE 42601)'
                    ),
                    "retries": 1,
                },
                "raw_timestamp": "2026-12-22T10:15:01Z",
                "raw_response": {
                    "http_status": 200,
                    "latency_ms": 150,
                    "city": "Chennai",
                    "body": {
                        "latitude": 13.08,
                        "longitude": 80.27,
                        "current": {
                            "time": "2026-12-22T10:15",
                            "temperature_2m": 29.6,
                            "relative_humidity_2m": 73,
                            "precipitation": 0.0,
                            "wind_speed_10m": 11.4,
                        }
                    },
                },
                "deployed_version": {
                    "deployed_sha": "bbb2222",
                    "base_sha": "aaa1111",
                    "deployed_at": "2026-12-22T10:12:00Z",
                    "config_version": "cfg-v1",
                },
            },
        },
        "commit_diffs": {
            "aaa1111..bbb2222": {
                "base_sha": "aaa1111",
                "deployed_sha": "bbb2222",
                "committed_at": "2026-12-22T10:11:30Z",
                "summary": "Update hourly aggregation SQL query",
                "diff": (
                    "- SELECT city, AVG(temperature_c) FROM readings GROUP BY city;\n"
                    "+ SELECT city, AVG(temperature_c) FORM readings GROUP BY city;"
                ),
            }
        },
    }


@pytest.fixture
def key_error_store() -> dict[str, Any]:
    return {
        "runs": {
            "R200": make_healthy_run(run_id="R200", deployed_sha="ccc3333"),
            "R204": {
                "run_meta": {
                    "run_id": "R204",
                    "task": "transform",
                    "city": "Chennai",
                    "status": "failed",
                    "timestamp": "2026-12-22T10:15:00Z",
                    "deployed_sha": "ddd4444",
                    "base_sha": "ccc3333",
                },
                "log_timestamp": "2026-12-22T10:15:02Z",
                "task_logs": {
                    "task": "transform",
                    "status": "failed",
                    "log_text": (
                        "Traceback (most recent call last):\n"
                        '  File "transform_step.py", line 42, in parse_reading\n'
                        '    temp = data["current"]["temperature"]\n'
                        "KeyError: 'temperature'"
                    ),
                    "retries": 1,
                },
                "raw_timestamp": "2026-12-22T10:15:01Z",
                "raw_response": {
                    "http_status": 200,
                    "latency_ms": 136,
                    "city": "Chennai",
                    "body": {
                        "latitude": 13.08,
                        "longitude": 80.27,
                        "current": {
                            "time": "2026-12-22T10:15",
                            "temperature_2m": 29.5,
                            "relative_humidity_2m": 76,
                            "precipitation": 0.0,
                            "wind_speed_10m": 10.8,
                        }
                    },
                },
                "deployed_version": {
                    "deployed_sha": "ddd4444",
                    "base_sha": "ccc3333",
                    "deployed_at": "2026-12-22T10:12:00Z",
                    "config_version": "cfg-v1",
                },
            },
        },
        "commit_diffs": {
            "ccc3333..ddd4444": {
                "base_sha": "ccc3333",
                "deployed_sha": "ddd4444",
                "committed_at": "2026-12-22T10:11:00Z",
                "summary": "Refactor parser temperature lookup",
                "diff": (
                    '- temp = data["current"]["temperature_2m"]\n'
                    '+ temp = data["current"]["temperature"]'
                ),
            }
        },
    }
