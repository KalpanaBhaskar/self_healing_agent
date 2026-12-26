"""Configuration for Person 03 (AI Investigation and Diagnosis) module."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parent
DEFAULT_PLAYBOOKS_DIR = AGENT_ROOT / "playbooks"
DEFAULT_REPORTS_DIR = AGENT_ROOT.parent / "reports"
DEFAULT_SQLITE_PATH = AGENT_ROOT / "memory" / "agent_memory.sqlite3"
DEFAULT_CHECKPOINT_PATH = AGENT_ROOT / "memory" / "langgraph_checkpoints.sqlite3"

# Default platform SLA targets (minutes) used strictly for severity justification.
# Configurable via environment or caller without hardcoding incident data.
DEFAULT_FRESHNESS_SLA_MINUTES = 15

# Generic downstream consumer dependency topology used for blast-radius & severity assessment.
# Nodes represent logical pipeline stages rather than incident-specific table names.
DEFAULT_PIPELINE_TOPOLOGY: list[tuple[str, str]] = [
    ("upstream_api", "fetch"),
    ("fetch", "raw_store"),
    ("raw_store", "validate"),
    ("validate", "transform"),
    ("transform", "load"),
    ("load", "aggregates"),
    ("aggregates", "dashboard_consumers"),
]

DEFAULT_CONSUMER_CRITICALITY: dict[str, str] = {
    "dashboard_consumers": "tier_1_analytics",
    "aggregates": "tier_2_reporting",
    "load": "tier_2_warehouse",
}

# Strict read-only allowlist of evidence tool names (no write/restart/redeploy/permission tools).
ALLOWED_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "get_task_logs",
        "get_raw_response",
        "get_deployed_version",
        "get_commit_diff",
        "get_alerts",
        "get_pipeline_runs",
        "get_run_details",
        "get_failed_tasks",
        "get_metrics",
        "get_table_schema",
        "get_schema_history",
        "get_data_sample",
        "get_quality_results",
        "get_sql_errors",
        "get_api_request_history",
        "get_database_permissions",
        "get_recent_commits",
        "get_last_healthy_version",
        "get_changed_files",
        "find_symbol",
        "get_runtime_location",
        "get_file_content",
        "get_config_snapshot",
        "get_config_changes",
        "get_container_logs",
        "search_similar_incidents",
        "get_incident_details",
        "get_playbook",
    }
)


@dataclass(frozen=True)
class ModelConfig:
    """Configurable LLM settings. Defaults to deterministic simulated model."""

    provider: str = field(default_factory=lambda: os.getenv("RCA_MODEL_PROVIDER", "simulated"))
    model_name: str = field(default_factory=lambda: os.getenv("RCA_MODEL_NAME", "simulated-rca-v1"))
    temperature: float = field(default_factory=lambda: float(os.getenv("RCA_MODEL_TEMPERATURE", "0.0")))
    seed: int = field(default_factory=lambda: int(os.getenv("RCA_MODEL_SEED", "42")))
    api_key_env: str = field(default_factory=lambda: os.getenv("RCA_MODEL_API_KEY_ENV", "OPENAI_API_KEY"))
    base_url: str | None = field(default_factory=lambda: os.getenv("RCA_MODEL_BASE_URL"))
    prompt_version: str = "rca-prompts-v1.0"


@dataclass(frozen=True)
class BudgetConfig:
    """Investigation stopping rules aligned with Build Guide p.14 & PS p.4."""

    max_rounds: int = 3
    max_tool_calls: int = 40
    wall_clock_seconds: float = 720.0  # 12 minutes target inside PS 15-minute limit
    max_re_evaluations: int = 1


@dataclass(frozen=True)
class AgentConfig:
    """Top-level configuration for the RCA investigation agent."""

    playbooks_dir: Path = DEFAULT_PLAYBOOKS_DIR
    reports_dir: Path = DEFAULT_REPORTS_DIR
    memory_db_path: Path = DEFAULT_SQLITE_PATH
    checkpoint_db_path: Path = DEFAULT_CHECKPOINT_PATH
    freshness_sla_minutes: int = DEFAULT_FRESHNESS_SLA_MINUTES
    model: ModelConfig = field(default_factory=ModelConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    save_report_json: bool = True
    enable_sqlite_memory: bool = True
    enable_sqlite_checkpoint: bool = True
    pipeline_topology: tuple[tuple[str, str], ...] = tuple(DEFAULT_PIPELINE_TOPOLOGY)
    consumer_criticality: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_CONSUMER_CRITICALITY)
    )
    allowed_tools: frozenset[str] = ALLOWED_READ_ONLY_TOOLS
