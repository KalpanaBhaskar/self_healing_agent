$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & ./data_platform/start.ps1 -Browse -Lab
    docker compose --env-file data_platform/.env -f compose.review.yaml up -d --build --wait
    if ($LASTEXITCODE) { throw 'Reviewer startup failed.' }
    Write-Host 'Incident dashboard   http://127.0.0.1:8501'
} finally { Pop-Location }
