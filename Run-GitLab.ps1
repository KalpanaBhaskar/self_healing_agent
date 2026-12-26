param([ValidateSet("multi","lookup","sql","config","docs","undeployed","unknown","upstream","all")][string]$Case="multi")
$ErrorActionPreference="Stop"
Push-Location $PSScriptRoot
$mutex=[Threading.Mutex]::new($false,'ShaashtraWeatherLab')
$held=$false
try {
    $held=$mutex.WaitOne(0)
    if (!$held) { throw "Another lab session is running" }
    python -B -u -m git_lab.controller $Case
    if ($LASTEXITCODE) { throw "Git lab failed. Check the last stage above." }
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
    Pop-Location
}
