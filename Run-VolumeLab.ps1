param([ValidateSet("normal","drop","spike","duplicate")][string]$Case="drop")
$ErrorActionPreference="Stop"
$mutex=[Threading.Mutex]::new($false,"ShaashtraWeatherLab")
$held=$false
Push-Location "$PSScriptRoot/data_platform"
try {
    $held=$mutex.WaitOne(0)
    if (!$held) {throw "Another lab is running"}
    $log = docker compose --profile lab run --rm --no-deps -T -v "${PSScriptRoot}/tests/platform/volume_batch.py:/app/volume_batch.py:ro" labrunner python -m volume_batch $Case
    if ($LASTEXITCODE) {throw "Lab failed before batch completion"}
    $ids = @($log | ForEach-Object {if ($_ -match '^Member ([a-f0-9-]{36})$') {$Matches[1]}})
    if (!$ids.Count) {throw "Missing Prefect member IDs"}
    $folder = "$PSScriptRoot/output/integrated/volume-batches"
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $id=$ids[-1]
    ConvertTo-Json -InputObject $ids | Set-Content -Encoding ascii "$folder/$id.tmp"
    Move-Item -LiteralPath "$folder/$id.tmp" -Destination "$folder/$id.json"
    Write-Host "Batch closed. Select Weather Lab run $id"
    for ($i=0; $i -lt 20; $i++) {
        Start-Sleep 2
        $status=Invoke-RestMethod http://127.0.0.1:8501/api/status
        $run=$status.runs | Where-Object run_id -eq $id
        if ($run.volume) {
            if ($Case -eq 'duplicate') {
                if (!$run.duplicates -or $run.volume.status -ne 'normal') {throw 'Duplicate not detected'}
                Write-Host $run.issues.duplicate_delivery
            } elseif ($run.volume.status -ne $Case) {throw "Unexpected result $($run.volume.status)"}
            Write-Host "PASS $Case - $($run.volume.actual) accepted, expected $($run.volume.expected)"
            return
        }
    }
    throw "Check the reviewer and its volume settings"
} finally {
    if ($held) {$mutex.ReleaseMutex()}
    $mutex.Dispose()
    Pop-Location
}
