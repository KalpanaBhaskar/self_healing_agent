param([ValidateSet('lab','live')][string]$EnvironmentName='lab')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    docker compose --env-file data_platform/.env -f compose.review.yaml exec -T review python -m adapters.check_git_tools $EnvironmentName
    if ($LASTEXITCODE) { throw 'Git tool verification failed. Check the reviewer and available deployment history.' }
} finally { Pop-Location }
