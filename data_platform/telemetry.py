"""Scheduled-run evidence. Only explicitly selected public settings are recorded."""
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from psycopg.types.json import Jsonb


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def record_build(db, run, scheduled_at, config, contract):
    root = Path(__file__).parent
    files = [*root.rglob("*.py"), *root.rglob("*.json"), root.parent / "requirements.txt"]
    source_hash = digest({p.relative_to(root.parent).as_posix():
                          hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()})
    schema = digest(contract.model_json_schema())
    version = digest(config)
    head = os.getenv("PLATFORM_GIT_HEAD") or None
    state = os.getenv("PLATFORM_GIT_STATE", "unknown")
    build = digest([source_hash, head, state, version, schema])
    db.execute("""INSERT INTO observability.builds
        (build_id,git_head,git_state,source_hash,config_version,config)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (build, head, state, source_hash, version, Jsonb(config)))
    deployment = os.getenv("PLATFORM_DEPLOYMENT_ID") or None
    environment = "lab" if os.getenv("PLATFORM_HOST") == "labdb" else "live"
    # Resolve the baked ID, never the current branch tip. Older/unregistered images
    # remain unattributed rather than borrowing another deployment's identity.
    db.execute("""WITH matched AS (
          SELECT * FROM observability.deployments
          WHERE deployment_id=%s AND environment=%s AND git_head=%s AND git_state=%s
        ), baseline AS (
          SELECT prev.run_id,prev.deployed_sha
          FROM observability.runs r
          JOIN observability.runs prev ON prev.dataset_id=r.dataset_id
            AND prev.partition_key=r.partition_key AND prev.finished_at <= r.started_at
          JOIN observability.deployments d ON d.deployment_id=prev.deployment_id
          JOIN matched m ON d.environment=m.environment AND d.repository=m.repository
          WHERE r.run_id=%s AND prev.status='success' AND prev.task='load'
          ORDER BY prev.finished_at DESC,prev.run_id DESC LIMIT 1
        )
        UPDATE observability.runs SET build_id=%s,scheduled_at=%s,
          config_version=%s,schema_version=%s,
          deployment_id=(SELECT deployment_id FROM matched),
          deployed_sha=(SELECT git_head FROM matched WHERE git_state='clean'),
          baseline_run_id=(SELECT run_id FROM baseline),
          base_sha=(SELECT deployed_sha FROM baseline)
        WHERE run_id=%s""",
        (deployment, environment, head, state, run, build, scheduled_at, version, schema, run))
    print(f"Build {build[:12]} | git={state} | config={version[:12]}")


class Timing:
    def __init__(self, db, run, task_id, stage):
        self.db, self.run, self.task_id, self.stage = db, run, task_id, stage
        self.outcome = "failed"
        self.source_time = None

    def __enter__(self):
        self.start = datetime.now(timezone.utc)
        self.clock = time.monotonic()
        return self

    def __exit__(self, kind, exc, traceback):
        ms = round((time.monotonic() - self.clock) * 1000)
        print(f"{self.stage} | {self.outcome} | duration_ms={ms} | task_id={self.task_id}")
        try:
            self.db.execute("""INSERT INTO observability.task_metrics
                (task_id,run_id,stage,started_at,duration_ms,outcome,error_type,source_time)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (self.task_id, self.run, self.stage, self.start, ms, self.outcome,
                 kind.__name__ if kind else None, self.source_time))
        except Exception:
            if kind is None:
                raise
            print("Task telemetry unavailable. See original Prefect exception.")
