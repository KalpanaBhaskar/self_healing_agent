param([switch]$Lab,[switch]$Browse)
$ErrorActionPreference = 'Stop'
& "$PSScriptRoot/setup.ps1"
& "$PSScriptRoot/start-schedule.ps1"
if ($Browse) { & "$PSScriptRoot/browse.ps1" }
if ($Lab) { & "$PSScriptRoot/../tests/platform/start-lab.ps1" }
