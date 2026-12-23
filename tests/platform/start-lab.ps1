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
    $head = git rev-parse HEAD
    if ($LASTEXITCODE) { throw 'Cannot resolve Git revision' }
    $changes = git status --porcelain --untracked-files=all -- . ../database
    if ($LASTEXITCODE) { throw 'Cannot read Git status' }
    $state = if ($changes) { 'dirty' } else { 'clean' }
    docker compose --profile lab build --build-arg "GIT_HEAD=$head" --build-arg "GIT_STATE=$state" labrunner
    if ($LASTEXITCODE) { throw 'Lab build failed' }
} finally { Pop-Location }
