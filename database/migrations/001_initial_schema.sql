BEGIN;
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS processed;
CREATE SCHEMA IF NOT EXISTS observability;

CREATE TABLE IF NOT EXISTS observability.runs (
    run_id text PRIMARY KEY,
    dataset_id text NOT NULL,
    partition_key text NOT NULL,
    task text NOT NULL,
    status text NOT NULL CHECK (status IN ('running','success','failed')),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    deployed_sha text,
    base_sha text,
    config_version text,
    schema_version text
);
CREATE TABLE IF NOT EXISTS raw.ingestion_attempts (
    request_id text PRIMARY KEY,
    run_id text NOT NULL REFERENCES observability.runs,
    attempt integer NOT NULL CHECK (attempt > 0),
    requested_at timestamptz NOT NULL DEFAULT now(),
    duration_ms integer CHECK (duration_ms >= 0),
    http_status integer CHECK (http_status BETWEEN 100 AND 599),
    error_category text,
    UNIQUE (run_id, attempt)
);
CREATE TABLE IF NOT EXISTS raw.source_payloads (
    request_id text PRIMARY KEY REFERENCES raw.ingestion_attempts,
    received_at timestamptz NOT NULL DEFAULT now(),
    content_type text NOT NULL,
    body bytea NOT NULL,
    checksum text NOT NULL
);
CREATE TABLE IF NOT EXISTS processed.records (
    dataset_id text NOT NULL,
    record_key text NOT NULL,
    request_id text NOT NULL REFERENCES raw.source_payloads,
    loaded_at timestamptz NOT NULL DEFAULT now(),
    data jsonb NOT NULL,
    PRIMARY KEY (dataset_id, record_key)
);
CREATE OR REPLACE VIEW observability.run_evidence AS
SELECT r.run_id,r.dataset_id,r.partition_key,r.task,r.status,r.started_at,r.finished_at,
       r.deployed_sha,r.base_sha,r.config_version,r.schema_version,
       a.request_id, a.attempt, a.requested_at, a.duration_ms,
       a.http_status, a.error_category, p.received_at, p.content_type, p.checksum
FROM observability.runs r
LEFT JOIN raw.ingestion_attempts a USING (run_id)
LEFT JOIN raw.source_payloads p USING (request_id);
GRANT USAGE ON SCHEMA raw, processed, observability TO pipeline_writer;
GRANT SELECT, INSERT ON raw.ingestion_attempts, raw.source_payloads TO pipeline_writer;
GRANT SELECT, INSERT, UPDATE ON observability.runs, processed.records TO pipeline_writer;
GRANT USAGE ON SCHEMA observability TO evidence_reader;
GRANT SELECT ON observability.run_evidence TO evidence_reader;
COMMIT;
