param([string]$Case="list")
$ErrorActionPreference="Stop"
$catalog = [ordered]@{}
$definitions = Get-Content -LiteralPath "$PSScriptRoot/dashboard/lab_cases.json" -Raw | ConvertFrom-Json
foreach ($item in $definitions.PSObject.Properties) { $catalog[$item.Name]=$item.Value }
if ($Case -eq "list") {
    $catalog.GetEnumerator() | Format-Table Key,Value -Wrap
    Write-Host 'Example: .\Run-FailureLab.ps1 -Case mixed'
    return
}
if (!$catalog.Contains($Case)) {throw "Unknown case. Run without arguments for the list."}
$Case = $Case.ToLowerInvariant()
$monitor=Invoke-RestMethod http://127.0.0.1:8501/api/status -TimeoutSec 10
if (!$monitor.checked -or $monitor.provider -ne "groq" -or !($monitor.PSObject.Properties.Name -contains 'groups')) {
    throw "Start the updated demo reviewer first."
}
Write-Host "Weather Lab only. $($catalog[$Case]). Reviews use Groq quota."
if ($Case -in "normal","drop","spike","duplicate") {
    & "$PSScriptRoot/Run-VolumeLab.ps1" -Case $Case
} elseif ($Case -in "lookup","sql","config","multi","docs","undeployed","unknown","upstream") {
    & "$PSScriptRoot/Run-GitLab.ps1" -Case $Case
} else {
    & "$PSScriptRoot/tests/platform/run-lab.ps1" -Case $Case
}
Write-Host "Open Weather Lab at http://127.0.0.1:8501 and match the run ID. Reviews can take several minutes."
