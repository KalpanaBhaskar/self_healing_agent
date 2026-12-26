param([ValidateSet('healthy','schema','quality','stale','value','slow','combined','mixed','all','restore')][string]$Case='healthy')
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
function Invoke-LabSql([string]$Query) {
    $result = docker compose exec -T labdb psql -U postgres -d platform -v ON_ERROR_STOP=1 -Atq -c $Query
    if ($LASTEXITCODE) { throw 'Lab SQL failed' }
    return $result
}
function Restore-LabState {
    Invoke-LabSql 'DROP TRIGGER IF EXISTS stage_lab_input ON raw.source_payloads'
    if ((Invoke-LabSql "SELECT count(*) FROM information_schema.columns WHERE table_schema='processed' AND table_name='weather_readings' AND column_name='humidity_percent'") -eq '1') {
        Invoke-LabSql 'ALTER TABLE processed.weather_readings RENAME COLUMN humidity_percent TO humidity_pct'
    }
}
Push-Location "$PSScriptRoot/../../data_platform"
$mutex = [Threading.Mutex]::new($false,'ShaashtraWeatherLab')
$held = $false
try {
    $held = $mutex.WaitOne(0)
    if (!$held) { throw 'Another lab session is running' }
    Restore-LabState
    if ($Case -eq 'restore') { return }
    if ($Case -eq 'mixed') {
        try {
            Invoke-LabSql 'ALTER TABLE processed.weather_readings RENAME COLUMN humidity_pct TO humidity_percent'
            $log = docker compose --profile lab run --rm --no-deps -T -v "${PSScriptRoot}/group_batch.py:/app/group_batch.py:ro" labrunner python -m group_batch
            if ($LASTEXITCODE) {throw "Multi-city lab failed"}
            $members = @($log | ForEach-Object {if ($_ -match '^Member ([a-f0-9-]{36})$') {$Matches[1]}})
            if ($members.Count -ne 3) {throw "Missing Prefect IDs"}
            foreach ($member in $members) {
                if ((Invoke-LabSql "SELECT count(*) FROM observability.lab_results WHERE run_id='$member' AND status='failed' AND sqlstate='42703'") -ne '1') {throw "Unexpected failure $member"}
            }
            Write-Host "Schema failures: $members"
            # Keep the schema fault active. Validation must stop this run before SQL.
            Invoke-LabSql "CREATE TRIGGER stage_lab_input AFTER INSERT ON raw.source_payloads FOR EACH ROW WHEN (NEW.content_type LIKE 'application/json%') EXECUTE FUNCTION raw.prepare_copy()"
            $log = docker compose --profile lab run --rm --no-deps -T labrunner
            $exit = $LASTEXITCODE
            $other = Invoke-LabSql 'SELECT run_id FROM observability.runs ORDER BY started_at DESC LIMIT 1'
            if (!$exit -or $other -in $members -or (Invoke-LabSql "SELECT count(*) FROM observability.lab_results WHERE run_id='$other' AND status='failed' AND test_copy AND errors->0->>'rule'='missing'") -ne '1') {throw "Missing independent validation failure"}
            Write-Host "Independent validation failure: $other"
        } finally { Restore-LabState }
        for ($i=0; $i -lt 20; $i++) {
            Start-Sleep -Seconds 2
            $status = Invoke-RestMethod http://127.0.0.1:8501/api/status
            $linked = @($status.runs | Where-Object run_id -in $members)
            $otherRun = $status.runs | Where-Object run_id -eq $other
            if ($linked.Count -eq 3 -and $linked[0].group.members.Count -eq 3 -and $otherRun) {break}
        }
        $lead = $linked[0].review_id
        if (!$lead -or $lead -notin $members -or $linked.Count -ne 3 -or $linked[0].group.members.Count -ne 3 -or
            @($linked | Where-Object review_id -ne $lead).Count -or !$otherRun -or $otherRun.group) {throw 'Expected three related alerts and one independent failure. Check dashboard status.'}
        Write-Host "PASS grouping. Shared report $lead | Independent report $other"
    }
    $cases = if ($Case -eq 'mixed') { 'healthy' } elseif ($Case -eq 'all') { 'healthy','schema','quality','healthy' } else { $Case }
    foreach ($scenario in $cases) {
        $previous = Invoke-LabSql 'SELECT run_id FROM observability.runs ORDER BY started_at DESC LIMIT 1'
        $before = Invoke-LabSql 'SELECT md5(coalesce(jsonb_agg(to_jsonb(w) ORDER BY source_time)::text,chr(45))) FROM processed.weather_readings w'
        try {
            if ($scenario -eq 'schema') {
                Invoke-LabSql 'ALTER TABLE processed.weather_readings RENAME COLUMN humidity_pct TO humidity_percent'
            } elseif ($scenario -eq 'quality') {
                Invoke-LabSql "CREATE TRIGGER stage_lab_input AFTER INSERT ON raw.source_payloads FOR EACH ROW WHEN (NEW.content_type LIKE 'application/json%') EXECUTE FUNCTION raw.prepare_copy()"
            }
            if ($scenario -in 'stale','value','slow','combined') {
                docker compose --profile lab run --rm --no-deps -T -v "${PSScriptRoot}/stale_source.py:/app/stale_source.py:ro" labrunner python -m stale_source $scenario
            } else {
                docker compose --profile lab run --rm --no-deps labrunner
            }
            $exit = $LASTEXITCODE
        } finally { Restore-LabState }
        $run = Invoke-LabSql 'SELECT run_id FROM observability.runs ORDER BY started_at DESC LIMIT 1'
        if (!$run -or $previous -eq $run) { throw 'No new lab run. Check Prefect and Docker.' }
        $expected = switch ($scenario) {
            'slow' { "status='success' AND task='load'" }
            'combined' { "status='success' AND task='load'" }
            'value' { "status='success' AND task='load' AND EXISTS (SELECT 1 FROM observability.weather_evidence w WHERE w.run_id='$run' AND (w.response->'current'->>'temperature_2m')::numeric=3500)" }
            'stale' { "status='success' AND task='load' AND EXISTS (SELECT 1 FROM observability.weather_evidence w WHERE w.run_id='$run' AND w.received_at - ((w.response->'current'->>'time')::timestamp AT TIME ZONE 'UTC') BETWEEN interval '25 minutes' AND interval '30 minutes')" }
            'healthy' { "status='success' AND task='load'" }
            'schema' { "status='failed' AND sqlstate='42703'" }
            'quality' { "status='failed' AND test_copy AND errors->0->>'rule'='missing' AND errors->0->>'field'='current.relative_humidity_2m'" }
        }
        $ok = Invoke-LabSql "SELECT count(*) FROM observability.lab_results WHERE run_id='$run' AND $expected"
        if ($ok -ne '1' -or (($exit -eq 0) -ne ($scenario -in 'healthy','stale','value','slow','combined'))) { throw "Unexpected result for $scenario ($run)" }
        $after = Invoke-LabSql 'SELECT md5(coalesce(jsonb_agg(to_jsonb(w) ORDER BY source_time)::text,chr(45))) FROM processed.weather_readings w'
        if ($scenario -notin 'healthy','stale','value','slow','combined' -and $before -ne $after) { throw 'Failed run changed processed readings' }
        if ($scenario -in 'slow','combined') {
            $expectedSignal = if ($scenario -eq 'slow') {'slow_run'} else {'silent_failure'}
            for ($i=0; $i -lt 15; $i++) {
                Start-Sleep -Seconds 2
                $item = (Invoke-RestMethod http://127.0.0.1:8501/api/status).runs | Where-Object run_id -eq $run
                if ($item.review_signal -eq $expectedSignal) {break}
            }
            if (!$item.issues.slow_run -or ($scenario -eq 'combined' -and (!$item.issues.stale_data -or !$item.issues.value_anomaly))) {
                throw "Unexpected alerts for $run. Check reviewer thresholds."
            }
            $item.issues | Format-List
        }
        Write-Output "PASS $scenario http://127.0.0.1:4200/runs/flow-run/$run"
    }
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
    Pop-Location
}
