$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath .env)) {
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try {
            $settings = foreach ($name in 'ADMIN','WRITER','READER') {
                $bytes = New-Object byte[] 32
                $rng.GetBytes($bytes)
                "PLATFORM_$name=" + [Convert]::ToBase64String($bytes)
            }
            Set-Content -LiteralPath .env -Value $settings -Encoding ascii
        } finally { $rng.Dispose() }
    }
    docker compose --env-file .env -f compose.yaml up -d --wait
    if ($LASTEXITCODE) { throw 'Database startup failed' }
    Get-Content -Raw ../database/migrations/002_quality.sql | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Quality migration failed' }
    Get-Content -Raw ../database/migrations/003_weather_summaries.sql | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Weather summary migration failed' }
    Get-Content -Raw ../database/migrations/004_telemetry.sql | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Telemetry migration failed' }
    Get-Content -Raw ../database/migrations/005_history.sql | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Schema history migration failed' }
    Get-Content -Raw ../database/migrations/006_weather_evidence.sql | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Weather evidence migration failed' }
    Get-Content -Raw ../database/migrations/007_deployments.sql | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d platform
    if ($LASTEXITCODE) { throw 'Deployment migration failed' }
    docker compose --env-file .env -f compose.yaml exec -T postgres sh -ec 'PGPASSWORD="$WRITER_PASSWORD" psql -h 127.0.0.1 -U pipeline_writer -d platform -c "select current_user"; PGPASSWORD="$READER_PASSWORD" psql -h 127.0.0.1 -U evidence_reader -d platform -c "select count(*) from observability.run_evidence"'
    if ($LASTEXITCODE) { throw 'Login test failed' }
    Get-Content -Raw ../tests/platform/permissions.sql | docker compose --env-file .env -f compose.yaml exec -T postgres psql -U postgres -d platform -v ON_ERROR_STOP=1
    if ($LASTEXITCODE) { throw 'Permission test failed' }
} finally { Pop-Location }
