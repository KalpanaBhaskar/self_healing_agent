# Shared build/registration path for live and lab. Run after database setup.
param([Parameter(Mandatory)][ValidateSet('live','lab')][string]$EnvironmentName)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $service, $profileName, $database = if ($EnvironmentName -eq 'live') {
        'runner','schedule','postgres'
    } else { 'labrunner','lab','labdb' }
    $remote = git remote get-url origin
    if ($LASTEXITCODE -or $remote -notmatch '^(?:https://github\.com/|git@github\.com:)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$') {
        throw 'Expected a GitHub origin without embedded credentials.'
    }
    $repository = $Matches[1]
    $head = git rev-parse HEAD
    if ($LASTEXITCODE -or $head -notmatch '^[a-f0-9]{40}$') { throw 'Cannot resolve HEAD' }
    $changes = git status --porcelain --untracked-files=all -- . ../database
    if ($LASTEXITCODE) { throw 'Cannot verify runner source' }
    $state = if ($changes) { 'dirty' } else { 'clean' }
    if ($state -eq 'clean') {
        Push-Location ..
        try {
            python -B -m adapters.git_snapshot $head
            if ($LASTEXITCODE) { throw 'Failed to prepare committed Git evidence' }
        } finally { Pop-Location }
    }
    $id = [guid]::NewGuid().ToString()
    docker compose --profile $profileName build --build-arg "GIT_HEAD=$head" --build-arg "GIT_STATE=$state" --build-arg "DEPLOYMENT_ID=$id" $service
    if ($LASTEXITCODE) { throw 'Runner build failed' }
    $after = git status --porcelain --untracked-files=all -- . ../database
    if ($LASTEXITCODE -or ($state -eq 'clean' -and $after)) { throw 'Sources changed during build' }
    $current = git rev-parse HEAD
    if ($LASTEXITCODE -or $current -ne $head) { throw 'HEAD changed during build' }
    $tag = docker compose --profile $profileName config --images $service | Where-Object { $_.EndsWith("-$service") }
    if ($LASTEXITCODE -or @($tag).Count -ne 1) { throw 'Cannot identify built runner' }
    $image = docker image inspect --format '{{.Id}}' $tag
    if ($LASTEXITCODE -or $image -notmatch '^sha256:[a-f0-9]{64}$') { throw 'Cannot inspect image' }
    $label = docker image inspect --format '{{json .Config.Labels}}' $image | ConvertFrom-Json | Select-Object -ExpandProperty 'platform.deployment'
    if ($LASTEXITCODE -or $label -ne $id) { throw 'Image identity mismatch' }
    "INSERT INTO observability.deployments(deployment_id,repository,environment,image_id,git_head,git_state) VALUES (:'id',:'repo',:'stage',:'image',:'head',:'state');" |
        docker compose exec -T $database psql -X -U postgres -d platform -v ON_ERROR_STOP=1 -v "id=$id" -v "repo=$repository" -v "stage=$EnvironmentName" -v "image=$image" -v "head=$head" -v "state=$state"
    if ($LASTEXITCODE) { throw 'Deployment registration failed' }
    Write-Host "$EnvironmentName deployment $id | $repository | $state | $head"
} finally { Pop-Location }
