<#
.SYNOPSIS
  Sets up automatic updates and the watchdog on a Windows Server that runs RedBot in Docker.
  Run it once in an elevated PowerShell, after docker-deploy.ps1 has started the bot.

  Registers two scheduled tasks that run as SYSTEM, also when nobody is logged in:
    "RedBot Auto-Update"  every 15 minutes: installs new releases from GitHub, rolls back if they don't work.
    "RedBot Watchdog"     every 5 minutes: alerts when the bot is down or unhealthy, and when it's back.
  Alerts go to ALERT_WEBHOOK_URL in .env (a webhook of an admin channel in Discord).

.EXAMPLE
  .\scripts\windows\install-host-tasks.ps1
  .\scripts\windows\install-host-tasks.ps1 -NoAutoUpdate     # only the watchdog
  .\scripts\windows\install-host-tasks.ps1 -Uninstall
#>
param(
    [int]$UpdateEveryMinutes = 15,
    [int]$WatchdogEveryMinutes = 5,
    [switch]$NoAutoUpdate,
    [switch]$Uninstall
)
$script:LogName = "install.log"
. "$PSScriptRoot\common.ps1"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw "Run this in an elevated PowerShell (Run as Administrator)." }

$tasks = @{
    "RedBot Auto-Update" = @{ Script = "auto-update.ps1"; Minutes = $UpdateEveryMinutes }
    "RedBot Watchdog"    = @{ Script = "watchdog.ps1";    Minutes = $WatchdogEveryMinutes }
}

if ($Uninstall) {
    foreach ($name in $tasks.Keys) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "Removed task '$name'"
        }
    }
    return
}
if ($NoAutoUpdate) {
    $tasks.Remove("RedBot Auto-Update")
    if (Get-ScheduledTask -TaskName "RedBot Auto-Update" -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName "RedBot Auto-Update" -Confirm:$false
    }
}

# --- Checks ------------------------------------------------------------------------------------------------------
if (-not (Test-DockerRunning)) { throw "Docker is not running." }
if (-not (Get-ContainerInfo "redbot")) {
    Write-Warning "There is no 'redbot' container yet. Start the bot once with docker-deploy.ps1 first."
}
Find-Git | Out-Null
$settings = Read-DotEnv
if (-not $settings["ALERT_WEBHOOK_URL"]) {
    Write-Warning ("ALERT_WEBHOOK_URL is not set in .env, so alerts only go to the logs folder. " +
                   "Create a webhook (Discord channel settings -> Integrations -> Webhooks) and add ALERT_WEBHOOK_URL=... to .env.")
}

# Anything else that starts the bot would fight with the auto-updater (or run a second bot).
$ours = @($tasks.Keys) + @("RedBot Auto-Update", "RedBot Watchdog")
$others = Get-ScheduledTask | Where-Object {
    $_.TaskName -notin $ours -and (($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " ") -match "redbot|docker"
}
foreach ($t in $others) {
    $what = ($t.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join "; "
    if ($t.TaskName -eq "RedBot") {
        Write-Warning ("Task 'RedBot' (the bot without Docker, from install-task.ps1) is also registered. Running both starts " +
                       "the bot twice. Remove it with: .\scripts\windows\install-task.ps1 -Uninstall")
    } else {
        Write-Warning ("Task '$($t.TaskPath)$($t.TaskName)' also starts RedBot or Docker ($what). Docker restarts the bot by " +
                       "itself after a reboot (--restart unless-stopped), so this task isn't needed and can start an old " +
                       "version. Consider removing it: Unregister-ScheduledTask -TaskName '$($t.TaskName)'")
    }
}

# --- Register ----------------------------------------------------------------------------------------------------
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settingsObj = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 60) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
foreach ($name in $tasks.Keys) {
    $script = Join-Path $PSScriptRoot $tasks[$name].Script
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $RepoRoot `
        -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`""
    # Without -RepetitionDuration the task repeats forever (Windows Server 2016 and newer).
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $tasks[$name].Minutes)
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settingsObj -Description "RedBot: $($tasks[$name].Script) (see README)" -Force | Out-Null
    Write-Log "Registered task '$name' (every $($tasks[$name].Minutes) minutes)"
}

Send-Alert "🛠️ RedBot watchdog$(if (-not $NoAutoUpdate) { ' and auto-update' }) installed. You'll get a message here if the bot goes down$(if (-not $NoAutoUpdate) { ' or an update fails' })."
Write-Host ""
Write-Host "Done. If ALERT_WEBHOOK_URL is set, a test message was just posted to that channel."
if (-not $NoAutoUpdate) {
    Write-Host "The first auto-update run (within $UpdateEveryMinutes minutes) rebuilds the bot once, so it gets the newest"
    Write-Host "release and the health check. Run it now with: Start-ScheduledTask -TaskName 'RedBot Auto-Update'"
}
Write-Host "Logs: $LogDir (auto-update.log, watchdog.log)"
