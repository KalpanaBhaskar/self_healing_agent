$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & "$PSScriptRoot/build-runner.ps1" -EnvironmentName live
    docker compose --profile schedule up -d --no-build prefect runner
    if ($LASTEXITCODE) { throw 'Schedule startup failed' }
} finally { Pop-Location }
