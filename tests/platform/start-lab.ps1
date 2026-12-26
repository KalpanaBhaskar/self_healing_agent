$ErrorActionPreference = 'Stop'
Push-Location "$PSScriptRoot/../../data_platform"
try {
    if (!(Test-Path .env)) { throw 'Run setup.ps1 first.' }
    foreach ($key in 'LAB_ADMIN','LAB_WRITER','LAB_READER') {
        if (!(Select-String -Path .env -Pattern "^$key=.+")) {
            Add-Content .env -Encoding ascii -Value "$key=$([guid]::NewGuid().ToString('N'))"
        }
    }
    docker compose --profile lab up -d --wait labdb
    if ($LASTEXITCODE) { throw 'Lab database unavailable' }
    foreach ($file in (Get-ChildItem ../database/migrations/*.sql | Sort-Object Name)) {
        Get-Content -Raw $file.FullName | docker compose exec -T labdb psql -U postgres -d platform -v ON_ERROR_STOP=1
        if ($LASTEXITCODE) { throw "Lab migration failed: $file" }
    }
    Get-Content -Raw "$PSScriptRoot/lab_setup.sql" | docker compose exec -T labdb psql -U postgres -d platform -v ON_ERROR_STOP=1
    if ($LASTEXITCODE) { throw 'Lab setup failed' }
    & "$PSScriptRoot/../../data_platform/build-runner.ps1" -EnvironmentName lab
} finally { Pop-Location }
