# Run from PowerShell. By default this only reads the dashboard.
param([switch]$Rehearse,[switch]$RequireGroq)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $url='http://127.0.0.1:8501/api'
    $before = Invoke-RestMethod "$url/status"
    Write-Host "Monitor provider: $($before.provider) / $($before.model)"
    if ($RequireGroq -and (!$Rehearse -or $before.provider -ne 'groq')) {throw 'Use Start-Demo.ps1 then Check-Demo.ps1 -Rehearse -RequireGroq'}
    if ($Rehearse) {
        & ./tests/platform/run-lab.ps1 -Case all
    }
    for ($i=0;$i -lt 150;$i++) {
        $data = Invoke-RestMethod "$url/status"
        $runs = @($data.runs | Where-Object { $_.environment -eq 'lab' -and $_.finished_at } | Select-Object -First 4)
        $failed = @($runs | Where-Object status -eq 'failed')
        if (!$Rehearse -or ($runs.Count -eq 4 -and $failed.Count -eq 2 -and
            @($runs | Where-Object { $_.run_id -in $before.runs.run_id }).Count -eq 0 -and
            @($failed | Where-Object { $_.run_id -notin $data.reports }).Count -eq 0)) { break }
        Start-Sleep -Seconds 2
    }
    if ($data.errors.Count -or !$data.checked -or ([datetimeoffset]::UtcNow - [datetimeoffset]$data.checked).TotalSeconds -gt 45) { throw "Monitor unavailable or stale. Check Docker logs: $($data.errors)" }
    $live = @($data.runs | Where-Object environment -eq live | Group-Object partition_key | ForEach-Object {$_.Group[0]})
    $live | Format-Table partition_key,status,started_at,http_status
    if ($live.Count -ne 5 -or @($live | Where-Object { $_.status -notin 'success','running' -or ([datetimeoffset]::UtcNow - [datetimeoffset]$_.started_at).TotalMinutes -gt 15 }).Count) { throw 'Check scheduled city runs in Prefect. Allow one schedule interval after startup.' }
    if ($Rehearse -and ($i -eq 150 -or ($runs.status -join ',') -ne 'success,failed,failed,success')) {throw 'Fresh rehearsal did not complete as expected.'}
    if (!$Rehearse) {
        # Include older members when the four-run preview cuts through a group.
        $ids = @($failed.run_id) + @($failed | ForEach-Object {if ($_.group) {$_.group.members.run_id}})
        $failed = @($data.runs | Where-Object { $_.environment -eq 'lab' -and $_.status -eq 'failed' -and $_.run_id -in $ids })
    }
    $seen = @{}
    $classes = foreach ($r in $failed) {
        $reviewId = if ($r.review_id) { $r.review_id } else { $r.run_id }
        if ($seen.ContainsKey($reviewId)) {continue}
        $seen[$reviewId]=$true
        $result = Invoke-RestMethod "$url/run/$reviewId"
        $p=$result.report
        if (($RequireGroq -or $Rehearse) -and ($p.usage.model_provider -ne 'groq' -or $p.usage.model_name -ne $before.model -or $p.usage.llm_calls -lt 2 -or $p.usage.total_tokens -lt 1)) {throw 'Missing fresh Groq usage'}
        if ($p.run_id -ne $reviewId -or $p.applied -or !$p.read_only_enforced -or !$result.trace.Count -or !$p.evidence.Count) {throw 'Missing or unsafe report'}
        if ($Rehearse -and ($p.status -ne 'confirmed' -or !$p.rca.verification.passed)) {throw 'Check diagnosis and verification'}
        foreach ($step in $p.rca.causal_chain) {
            foreach ($id in $step.evidence_ids) {if ($id -notin $p.evidence.evidence_id) {throw 'Unresolved evidence reference'}}
        }
        Write-Host "$($p.failure_class) | $($p.usage.model_provider) | $($p.usage.total_tokens) tokens | $($p.usage.tool_calls) tools | $($p.usage.duration_seconds) s"
        $p.failure_class
    }
    if ($Rehearse -and ('schema_contract_change' -notin $classes -or 'data_quality_source_anomaly' -notin $classes)) {throw 'Diagnosis mismatch'}
    Write-Host 'PASS: monitor and scheduled runs checked.' $failed.Count 'failed lab runs covered by' $seen.Count 'reports.'
} finally { Pop-Location }
