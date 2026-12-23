$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $head = git rev-parse HEAD
    if ($LASTEXITCODE) { throw 'Could not determine the repository revision' }
    $changes = git status --porcelain --untracked-files=all -- . ../database
    if ($LASTEXITCODE) { throw 'Could not check working tree' }
    $state = if ($changes) { 'dirty' } else { 'clean' }
    docker compose --profile schedule build --build-arg "GIT_HEAD=$head" --build-arg "GIT_STATE=$state" runner
    if ($LASTEXITCODE) { throw 'Runner build failed' }
    docker compose --profile schedule up -d --no-build prefect runner
    if ($LASTEXITCODE) { throw 'Schedule startup failed' }
} finally { Pop-Location }
