param([ValidateSet('local','github','both')][string]$Provider='both')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    python -B -m adapters.check_git --provider $Provider
    if ($LASTEXITCODE) { throw 'Repository verification did not pass. See the message above.' }
} finally { Pop-Location }
