<#
.SYNOPSIS
  Checks every few minutes (scheduled task, see install-host-tasks.ps1) that RedBot is running and healthy,
  and posts to ALERT_WEBHOOK_URL from .env when it goes down and when it is back.

  "Healthy" comes from the bot's Docker health check: logged in to Discord and the board loop still running.
  If the bot stays unhealthy for -RestartAfterMinutes, the container is restarted once.
  While it stays down, a reminder is sent every -RemindHours.
  It can't report when the whole server is down; use HEARTBEAT_URL (README) for that.
  It also copies new database backups out of the Docker volume to BACKUP_COPY_DIR (see README, "Backups").
#>
param(
    [string]$Name = "redbot",
    [int]$RestartAfterMinutes = 15,
    [int]$RemindHours = 6
)
$script:LogName = "watchdog.log"
. "$PSScriptRoot\common.ps1"

if (Test-UpdateRunning) { exit 0 }   # the update replaces the container; it reports its own result

$problem = $null
$canRestart = $false
if (-not (Test-DockerRunning)) {
    $problem = "Docker is not running on the server."
} else {
    $info = Get-ContainerInfo $Name
    if (-not $info) {
        $problem = "The container '$Name' doesn't exist. Run scripts\windows\docker-deploy.ps1."
    } elseif ($info.State.Restarting) {
        $problem = "The bot keeps crashing (restarted $($info.RestartCount) times). See: docker logs $Name"
    } elseif (-not $info.State.Running) {
        $problem = "The bot is stopped (status '$($info.State.Status)', exit code $($info.State.ExitCode)). Start it with: docker start $Name"
    } elseif ($info.State.Health -and $info.State.Health.Status -eq "unhealthy") {
        $problem = "The bot is running but unhealthy: $(Get-HealthReason $info)"
        $canRestart = $true
    }
}

$state = Read-State "watchdog-state.json"
$now = Get-Date
if ($problem) {
    if ($state.status -ne "down") {
        foreach ($k in @("status", "since", "lastAlert", "restarted")) { Set-StateValue $state $k $null }
        Set-StateValue $state "status" "down"
        Set-StateValue $state "since" ($now.ToString("o"))
        Set-StateValue $state "restarted" $false
        Set-StateValue $state "lastAlert" ($now.ToString("o"))
        Send-Alert -Mention "🔴 **RedBot is down.** $problem"
    } else {
        $since = [datetime]$state.since
        $minutes = [int]($now - $since).TotalMinutes
        if ($canRestart -and -not $state.restarted -and $minutes -ge $RestartAfterMinutes) {
            Set-StateValue $state "restarted" $true
            Invoke-Docker @("restart", $Name) -AllowFail | Out-Null
            Send-Alert "🔁 RedBot was unhealthy for $minutes minutes, so I restarted the container once."
        } elseif (($now - [datetime]$state.lastAlert).TotalHours -ge $RemindHours) {
            Set-StateValue $state "lastAlert" ($now.ToString("o"))
            Send-Alert -Mention "🔴 RedBot is still down (for $minutes minutes). $problem"
        }
    }
} elseif ($state.status -eq "down") {
    $minutes = [int]($now - [datetime]$state.since).TotalMinutes
    Set-StateValue $state "status" "ok"
    Send-Alert "🟢 RedBot is back (it was down for about $minutes minutes)."
} else {
    Set-StateValue $state "status" "ok"
}
Write-State "watchdog-state.json" $state

# Copy new database backups out of the Docker volume (to another disk, if BACKUP_COPY_DIR points there).
try {
    Sync-RedBotBackups | Out-Null
} catch {
    Write-Log "Copying the backups failed: $_"
}
