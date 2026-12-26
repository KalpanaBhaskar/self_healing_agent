$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (!(Test-Path .env)) { throw 'Run setup.ps1 first.' }
    foreach ($key in 'PLATFORM_VIEWER','PGADMIN_LOGIN') {
        if (!(Select-String -Path .env -Pattern "^$key=.+")) {
            $secret = [guid]::NewGuid().ToString('N')
            Add-Content .env -Encoding ascii -Value "$key=$secret"
        }
    }
    $viewer = (Select-String -Path .env -Pattern '^PLATFORM_VIEWER=').Line.Split('=',2)[1]
    if ($viewer -notmatch '^[a-f0-9]{32}$') { throw 'Invalid viewer secret format' }
    @"
BEGIN;
SELECT 'CREATE ROLE platform_viewer LOGIN' WHERE NOT EXISTS
  (SELECT FROM pg_roles WHERE rolname='platform_viewer') \gexec
ALTER ROLE platform_viewer PASSWORD '$viewer';
GRANT CONNECT ON DATABASE platform TO platform_viewer;
GRANT USAGE ON SCHEMA raw, processed, observability TO platform_viewer;
GRANT SELECT ON raw.ingestion_attempts, raw.source_payloads, processed.records,
  observability.runs, observability.run_evidence TO platform_viewer;
CREATE OR REPLACE VIEW raw.weather_preview AS
  SELECT r.run_id, r.partition_key AS city, p.received_at, convert_from(p.body,'UTF8') AS response
  FROM raw.source_payloads p JOIN raw.ingestion_attempts a USING(request_id)
  JOIN observability.runs r USING(run_id)
  WHERE r.dataset_id='weather' AND a.http_status BETWEEN 200 AND 299;
GRANT SELECT ON raw.weather_preview TO platform_viewer;
GRANT SELECT ON observability.deployment_history, observability.schema_history TO platform_viewer;
GRANT SELECT ON observability.metrics, observability.builds,
  observability.task_metrics TO platform_viewer;
GRANT SELECT ON processed.weather_aggregates, processed.weather_hourly,
  processed.weather_daily TO platform_viewer;
GRANT SELECT ON observability.quality_checks, observability.quality_evidence,
  raw.quarantine, processed.weather_readings TO platform_viewer;
COMMIT;
"@ | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Viewer setup failed' }
    docker compose --profile browse up -d --no-deps pgadmin
    if ($LASTEXITCODE) { throw 'pgAdmin startup failed' }
} finally { Pop-Location }
