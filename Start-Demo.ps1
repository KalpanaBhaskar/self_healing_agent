param([switch]$ReviewOnly)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$previous = $env:GROQ_API_KEY
try {
    if (!$previous -and (Test-Path .env)) {
        $line = Get-Content .env | Where-Object { $_ -match '^GROQ_API_KEY=' } | Select-Object -First 1
        if ($line) { $env:GROQ_API_KEY = $line.Substring(13).Trim() }
    }
    if (!$env:GROQ_API_KEY) { $env:GROQ_API_KEY = [Environment]::GetEnvironmentVariable('GROQ_API_KEY','User') }
    if ($env:GROQ_API_KEY -notmatch '^gsk_[a-zA-Z0-9_-]{20,}$') { throw 'Set GROQ_API_KEY in the root .env file.' }
    Write-Host 'Groq required. Selected incident evidence will be sent to Groq.'
    if (!$ReviewOnly) {
        $key = $env:GROQ_API_KEY
        $env:GROQ_API_KEY = $null
        & ./data_platform/start.ps1 -Browse -Lab
        $env:GROQ_API_KEY = $key
    }
    foreach ($name in 'HISTORY_ADMIN','HISTORY_WRITER') {
        if (!(Select-String -Quiet -LiteralPath data_platform/.env -Pattern "^$name=")) {
            $bytes = New-Object byte[] 32
            $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
            try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
            Add-Content -LiteralPath data_platform/.env -Value ($name+'='+[Convert]::ToBase64String($bytes)) -Encoding ascii
        }
    }
    python -B -m adapters.git_snapshot
    if ($LASTEXITCODE) { throw 'Git evidence export failed' }
    docker compose --env-file data_platform/.env -f compose.review.yaml up -d --force-recreate --build --wait
    if ($LASTEXITCODE) { throw 'Reviewer startup failed.' }
    Write-Host 'Incident dashboard   http://127.0.0.1:8501'
} finally {
    $env:GROQ_API_KEY = $previous
    Pop-Location
}
