<#
.SYNOPSIS
  Installs RedBot to run without Docker: creates a Python virtual environment and a scheduled
  task that starts the bot when Windows starts (and keeps it running). Run in an elevated PowerShell.

.EXAMPLE
  .\scripts\windows\install-task.ps1
  .\scripts\windows\install-task.ps1 -Uninstall
#>
param([switch]$Uninstall, [string]$TaskName = "RedBot")
$ErrorActionPreference = "Stop"
$root = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $root

if ($Uninstall) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Scheduled task '$TaskName' removed."
    return
}

$py = Get-Command py -ErrorAction SilentlyContinue
$python = if ($py) { "py" } else { (Get-Command python -ErrorAction Stop).Source }
if (-not (Test-Path ".venv")) {
    if ($py) { & py -3 -m venv .venv } else { & $python -m venv .venv }
}
& ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

if (-not (Test-Path ".env") -and (Test-Path ".env.txt")) {
    Rename-Item ".env.txt" ".env"   # Notepad likes to add .txt
    Write-Host "Renamed .env.txt to .env"
}
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Warning "Created .env. Put the bot token into $root\.env before the bot can log in."
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$root\scripts\windows\run-bot.ps1`"" `
    -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "RedBot is installed and running. Logs: $root\logs\redbot.log"
