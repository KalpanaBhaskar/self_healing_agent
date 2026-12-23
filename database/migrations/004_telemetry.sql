BEGIN;
CREATE TABLE IF NOT EXISTS observability.builds (
    build_id text PRIMARY KEY,
    git_head text,
    git_state text NOT NULL CHECK (git_state IN ('clean','dirty','unknown')),
    source_hash text NOT NULL,
    config_version text NOT NULL,
    config jsonb NOT NULL,
    first_seen timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE observability.runs ADD COLUMN IF NOT EXISTS build_id text REFERENCES observability.builds;
ALTER TABLE observability.runs ADD COLUMN IF NOT EXISTS scheduled_at timestamptz;
CREATE TABLE IF NOT EXISTS observability.task_metrics (
    task_id uuid PRIMARY KEY,
    run_id text NOT NULL REFERENCES observability.runs,
    stage text NOT NULL,
    started_at timestamptz NOT NULL,
    duration_ms bigint NOT NULL CHECK (duration_ms >= 0),
    outcome text NOT NULL,
    error_type text,
    source_time timestamptz
);
CREATE OR REPLACE VIEW observability.metrics AS
SELECT r.run_id,r.dataset_id,r.partition_key,r.scheduled_at,r.started_at,r.finished_at,
       r.status, t.task_id,t.stage,t.duration_ms,t.outcome,t.error_type,
       CASE WHEN t.stage='fetch' THEN greatest(a.attempts-1,0) END AS retries,
       CASE WHEN t.stage='fetch' THEN a.http_ms END AS http_ms,
       (t.outcome IN ('loaded','unchanged'))::int AS accepted_rows,
       (t.outcome='loaded')::int AS changed_rows,
       (t.outcome='rejected')::int AS rejected_rows,
       t.source_time, round(extract(epoch FROM a.received_at-t.source_time)) AS source_age_seconds,
       r.build_id,b.git_state,b.git_head,b.source_hash,r.deployed_sha,r.base_sha,
       r.config_version,r.schema_version
FROM observability.runs r
JOIN observability.task_metrics t USING(run_id)
JOIN observability.builds b USING(build_id)
LEFT JOIN LATERAL (
    SELECT count(*) AS attempts,sum(i.duration_ms) AS http_ms,max(p.received_at) AS received_at
    FROM raw.ingestion_attempts i LEFT JOIN raw.source_payloads p USING(request_id)
    WHERE i.run_id=r.run_id
) a ON true;
CREATE INDEX IF NOT EXISTS task_metrics_run_idx ON observability.task_metrics(run_id);
GRANT SELECT, INSERT ON observability.builds, observability.task_metrics TO pipeline_writer;
GRANT SELECT ON observability.metrics TO pipeline_writer, evidence_reader;
DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname='platform_viewer') THEN
    GRANT SELECT ON observability.metrics, observability.builds,
        observability.task_metrics TO platform_viewer;
  END IF;
END $$;
COMMIT;
