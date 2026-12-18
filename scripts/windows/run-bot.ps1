<#
.SYNOPSIS
  Runs RedBot directly with Python (no Docker) and restarts it if it stops.
  Used by install-task.ps1, but can also be started by hand for testing.
#>
$ErrorActionPreference = "Continue"
$root = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
# Python writes (and rotates) the log itself.
$env:LOG_FILE = Join-Path $root "logs\redbot.log"
$env:PYTHONIOENCODING = "utf-8"

while ($true) {
    & $python -m redbot
    Write-Host "$(Get-Date -Format s) RedBot exited with code $LASTEXITCODE, restarting in 15 s"
    Start-Sleep -Seconds 15
}
