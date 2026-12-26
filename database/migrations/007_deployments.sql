BEGIN;
CREATE TABLE IF NOT EXISTS observability.deployments (
    deployment_id uuid PRIMARY KEY,
    repository text NOT NULL,
    environment text NOT NULL CHECK (environment IN ('live','lab')),
    image_id text NOT NULL CHECK (image_id ~ '^sha256:[0-9a-f]{64}$'),
    git_head text NOT NULL CHECK (git_head ~ '^[0-9a-f]{40}$'),
    git_state text NOT NULL CHECK (git_state IN ('clean','dirty','unknown')),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE observability.runs ADD COLUMN IF NOT EXISTS deployment_id uuid
    REFERENCES observability.deployments;
ALTER TABLE observability.runs ADD COLUMN IF NOT EXISTS baseline_run_id text
    REFERENCES observability.runs;
CREATE INDEX IF NOT EXISTS runs_deployment_idx ON observability.runs(deployment_id);
CREATE INDEX IF NOT EXISTS runs_healthy_idx ON observability.runs
    (dataset_id,partition_key,finished_at DESC) WHERE status='success' AND task='load';

CREATE OR REPLACE VIEW observability.deployment_history AS
SELECT r.run_id,r.dataset_id,r.partition_key,r.started_at,r.finished_at,r.status,r.task,
       r.deployment_id,d.repository,d.environment,d.registered_at,d.image_id,
       d.git_head AS build_head,d.git_state,r.build_id,r.deployed_sha,r.baseline_run_id,r.base_sha,
       CASE WHEN d.deployment_id IS NULL THEN 'untracked'
            WHEN r.deployed_sha IS NULL THEN 'unverified_build'
            WHEN r.base_sha IS NULL THEN 'no_verified_baseline'
            WHEN r.deployed_sha=r.base_sha THEN 'same_revision'
            ELSE 'revision_changed' END AS comparison
FROM observability.runs r LEFT JOIN observability.deployments d USING(deployment_id);

GRANT SELECT ON observability.deployments TO pipeline_writer;
GRANT SELECT ON observability.deployment_history TO evidence_reader;
DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname='platform_viewer') THEN
    GRANT SELECT ON observability.deployment_history TO platform_viewer;
  END IF;
END $$;
COMMIT;
