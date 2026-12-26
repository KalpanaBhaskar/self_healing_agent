# Read-only. Compare actual Docker identity with run history, without using HEAD as evidence.
param([ValidateSet('live','lab','both')][string]$EnvironmentName='both')
$ErrorActionPreference = 'Stop'
Push-Location "$PSScriptRoot/data_platform"
try {
    function Format-Revision([string]$Value) {
        if (!$Value) { return '-' }
        return $Value.Substring(0, [Math]::Min(10, $Value.Length))
    }
    $head = git rev-parse HEAD
    if ($LASTEXITCODE) { throw 'Run from a Git checkout.' }
    Write-Host "Current checkout: $head (for comparison only)"
    foreach ($stage in 'live','lab') {
        if ($EnvironmentName -ne 'both' -and $stage -ne $EnvironmentName) { continue }
        if ($stage -eq 'live') {
            $db = 'postgres'
            $container = docker compose --profile schedule ps -q runner
            if (!$container) { throw 'Scheduled runner unavailable' }
            $image = docker inspect --format '{{.Image}}' $container
        } else {
            $db = 'labdb'
            $tag = docker compose --profile lab config --images labrunner
            $image = docker image inspect --format '{{.Id}}' $tag
        }
        if ($LASTEXITCODE -or $image -notmatch '^sha256:[0-9a-f]{64}$') { throw "Missing $stage image" }
        $labels = docker image inspect --format '{{json .Config.Labels}}' $image | ConvertFrom-Json
        $id = $labels.'platform.deployment'
        if ($id -notmatch '^[0-9a-f-]{36}$') { throw "Unregistered $stage runner. Rebuild with data_platform/start.ps1 -Lab." }
        $sql = @"
SELECT coalesce(json_agg(t),'[]'::json) FROM (
    SELECT DISTINCT ON (partition_key) partition_key AS city, status, started_at,
           repository, deployed_sha, base_sha, comparison, run_id
    FROM observability.deployment_history
    WHERE deployment_id='$id' AND image_id='$image' AND environment='$stage'
      AND dataset_id='weather'
    ORDER BY partition_key,started_at DESC
) AS t
"@
        $raw = docker compose exec -T $db psql -X -U evidence_reader -d platform -Atq -v ON_ERROR_STOP=1 -c $sql
        if ($LASTEXITCODE) { throw "Cannot read $stage deployment history" }
        $runs = @(($raw -join [Environment]::NewLine) | ConvertFrom-Json)
        if (!$runs.Count) { throw "No matching $stage runs. Wait for the schedule or run the healthy lab case." }
        Write-Host "$stage | Deployment $id | Image $image"
        $runs | Format-Table city,status,@{n='Deployed';e={Format-Revision $_.deployed_sha}},
            @{n='Baseline';e={Format-Revision $_.base_sha}},comparison
        if ($stage -eq 'live' -and $runs.Count -lt 5) {
            Write-Warning 'Only part of the five-city schedule has reported this deployment so far.'
        }
        if ($runs | Where-Object { !$_.deployed_sha }) { throw 'Unverified build. Check runner source changes and rebuild.' }
        Write-Host "PASS: $stage image matched $($runs.Count) city record(s) for $($runs[0].repository)"
        if ($runs[0].deployed_sha -ne $head) { Write-Host 'Checkout differs from the deployed revision. No attribution to the new checkout.' }
    }
} finally { Pop-Location }
