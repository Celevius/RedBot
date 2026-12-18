<#
.SYNOPSIS
  Installs the newest RedBot release from GitHub, if it isn't running yet. Meant to run every 15 minutes as a
  scheduled task (see install-host-tasks.ps1), but can also be run by hand.

  What it does:
    1. Looks up the newest release tag (vX.Y.Z) on GitHub and the version of the running container.
    2. If there is a newer release: puts this folder on that release (local edits to tracked files are
       discarded, .env and the data volume are kept), builds it and replaces the container.
    3. If the new version doesn't log in and become healthy within ~7 minutes, it starts the previous version
       again, puts the folder back and doesn't try that release again (a newer one is tried).
    4. Sends the result to ALERT_WEBHOOK_URL from .env.
  A container that was stopped on purpose (docker stop) is left alone.

  The database is backed up right before each update (logs show the file), see rollback.ps1 to go back.

.EXAMPLE
  .\scripts\windows\auto-update.ps1            # update if there is something new
  .\scripts\windows\auto-update.ps1 -Force     # also retry a release that failed before / start a stopped bot
  .\scripts\windows\auto-update.ps1 -Resume    # end a pause set by rollback.ps1 -PauseUpdates, then update
#>
param(
    [string]$Name = "redbot",
    [string]$Volume = "redbot-data",
    [string]$WindowsTag = "",
    [switch]$Force,
    [switch]$Resume
)
$script:LogName = "auto-update.log"
. "$PSScriptRoot\common.ps1"
Set-Location $RepoRoot

$lock = Lock-RedBotUpdate
if (-not $lock) { Write-Log "Another update or deploy is running, skipping."; exit 0 }
try {
    if (-not (Test-DockerRunning)) { Write-Log "Docker is not running, skipping (the watchdog reports this)."; exit 0 }

    Invoke-Git @("fetch", "--quiet", "--force", "--prune", "--tags", "origin") | Out-Null
    $releases = Invoke-Git @("tag", "--list", "v*") |
        Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } |
        ForEach-Object { [version]$_.Substring(1) } |
        Sort-Object -Descending
    $latest = @($releases)[0]
    if (-not $latest) { Write-Log "No releases found on GitHub."; exit 0 }

    $state = Read-State "auto-update-state.json"
    if ($Resume) {
        foreach ($k in @("paused", "failedVersion")) { Set-StateValue $state $k $null }
        Write-State "auto-update-state.json" $state
        Write-Log "Automatic updates resumed."
    }
    if ($state.paused -and -not $Force) {
        exit 0   # paused by rollback.ps1 -PauseUpdates; resume with -Resume
    }

    $info = Get-ContainerInfo $Name
    $deployed = Get-DeployedVersion $Name
    if ($deployed -and [version]$deployed -ge $latest) { exit 0 }   # up to date (no log line, this runs often)

    if ($info -and -not $info.State.Running -and -not $info.State.Restarting -and -not $Force) {
        Write-Log "RedBot $latest is available, but the bot is stopped (docker stop?). Not touching it. Use -Force to update anyway."
        exit 0
    }

    if ($state.failedVersion -eq "$latest" -and -not $Force) {
        exit 0   # already failed once and was reported; waiting for a newer release
    }

    $from = if ($deployed) { $deployed } else { "an unlabelled build" }
    Write-Log "Updating RedBot from $from to $latest"
    $previousCommit = (Invoke-Git @("rev-parse", "HEAD") | Select-Object -First 1)
    # -f: local edits to tracked files (e.g. .env.example) must not block the update. .env is not tracked.
    Invoke-Git @("checkout", "-f", "-B", "main", "v$latest") | Out-Null
    Invoke-Git @("branch", "--set-upstream-to=origin/main", "main") -AllowFail | Out-Null

    # Load the deploy code of the new release, so fixes to it apply to this very update.
    . "$PSScriptRoot\common.ps1"
    $script:LogName = "auto-update.log"
    $result = Invoke-RedBotDeploy -Name $Name -Volume $Volume -WindowsTag $WindowsTag
    if ($result.Ok) {
        Set-StateValue $state "failedVersion" $null
        Write-State "auto-update-state.json" $state
        Send-Alert "✅ RedBot updated from $from to **$latest**. What's new: $ReleasesUrl/tag/v$latest"
    } else {
        Invoke-Git @("checkout", "-f", "-B", "main", $previousCommit) -AllowFail | Out-Null
        Set-StateValue $state "failedVersion" "$latest"
        Set-StateValue $state "failedReason" $result.Reason
        Set-StateValue $state "failedAt" (Get-Date -Format "s")
        Write-State "auto-update-state.json" $state
        $outcome = if ($result.RolledBack) { "Rolled back: $from is running again." }
                   elseif ($result.Offline) { "There was nothing to roll back to: **the bot is offline**." }
                   else { "The running bot was not touched." }
        Send-Alert -Mention ("❌ Update to RedBot **$latest** failed: $($result.Reason). $outcome " +
                             "It won't be retried until a newer release comes out. Details: logs\auto-update.log on the server.")
    }
} catch {
    Write-Log "Auto-update failed: $_"
    Send-Alert -Mention "❌ The auto-update script itself failed: $_"
    exit 1
} finally {
    $lock.Close()
}
