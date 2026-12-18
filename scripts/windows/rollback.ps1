<#
.SYNOPSIS
  Goes back to the previous RedBot version, for when an update works technically but breaks something
  (the auto-updater already goes back by itself when a new version doesn't start).

  What it does:
    1. Backs up the database as it is now (kept in the data volume, see "Backups" in the README).
    2. Starts the previous version again. It is usually still on the server (image redbot:previous), so this takes
       less than a minute; an older version is built first (several minutes).
    3. Puts this folder on that version, so docker-deploy.ps1 builds the same thing (the scripts in
       scripts\windows stay as they are, so the newest watchdog, auto-updater and this script keep working).
    4. Tells the auto-updater to skip the version you left. The next newer release is installed as usual
       (use -PauseUpdates to stop all updates until you run auto-update.ps1 -Resume).
    5. Posts the result to ALERT_WEBHOOK_URL.

  Members' entries, stats and events from since the update are kept. With -RestoreDatabase the database is also
  put back to the backup made right before the update you are leaving (everything since then is lost, but kept in
  a backup file too).

  Run it in an elevated PowerShell (Run as Administrator) in the RedBot folder.

.EXAMPLE
  .\scripts\windows\rollback.ps1                      # back to the version before the current one
  .\scripts\windows\rollback.ps1 -Version 0.20.3      # back to a specific version
  .\scripts\windows\rollback.ps1 -RestoreDatabase     # also put the data back to before the update
  .\scripts\windows\rollback.ps1 -PauseUpdates        # and don't install anything new until -Resume
  .\scripts\windows\rollback.ps1 -List                # only show versions and backups
#>
param(
    [string]$Version = "",
    [switch]$RestoreDatabase,
    [switch]$PauseUpdates,
    [switch]$List,
    [switch]$Yes,
    [string]$Name = "redbot",
    [string]$Volume = "redbot-data",
    [string]$WindowsTag = ""
)
$script:LogName = "rollback.log"
. "$PSScriptRoot\common.ps1"
Set-Location $RepoRoot

if (-not (Test-DockerRunning)) { throw "Docker is not running." }
Invoke-Git @("fetch", "--quiet", "--force", "--tags", "origin") -AllowFail | Out-Null
$releases = @(Invoke-Git @("tag", "--list", "v*") |
    Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } |
    ForEach-Object { [version]$_.Substring(1) } |
    Sort-Object -Descending)
$deployed = Get-DeployedVersion $Name
$previousImageVersion = Get-ImageVersion "redbot:previous"

if ($List) {
    Write-Host "Running now:        $(if ($deployed) { $deployed } else { 'nothing' })"
    Write-Host "Kept for rollback:  $(if ($previousImageVersion) { "$previousImageVersion (starts in seconds)" } else { 'none' })"
    Write-Host "Releases:           $((($releases | Select-Object -First 8) | ForEach-Object { "$_" }) -join ', ')"
    Write-Host ""
    Write-Host "Backups (newest first):"
    Find-RedBotBackups $Volume | Select-Object -First 15 | ForEach-Object {
        Write-Host ("  {0,-70} {1,8:N1} KB" -f $_.Name, ($_.Length / 1KB))
    }
    return
}

if (-not $deployed) { throw "No RedBot container with a version is running, so there is nothing to roll back. Use docker-deploy.ps1." }

# --- Which version -----------------------------------------------------------------------------------------------
if ($Version) {
    $target = [version]($Version.TrimStart("v"))
    if ($releases -notcontains $target) { throw "There is no release v$target. Releases: $(($releases | Select-Object -First 8) -join ', ')" }
} else {
    $target = $releases | Where-Object { $_ -lt [version]$deployed } | Select-Object -First 1
    if (-not $target) { throw "There is no release older than $deployed to go back to." }
}
if ("$target" -eq $deployed) { throw "RedBot $deployed is already running." }

$backup = $null
if ($RestoreDatabase) {
    # The backup the auto-updater made right before it installed the version we are leaving.
    $backup = Find-RedBotBackups $Volume |
        Where-Object { $_.Name -match "^redbot-before-update-.*-to-$([regex]::Escape($deployed))\.zip$" } |
        Select-Object -First 1
    if (-not $backup) {
        throw ("No backup from right before $deployed was installed (only versions from 0.21 on make one). " +
               "Run without -RestoreDatabase, or pick a backup with restore-backup.ps1.")
    }
}

Write-Host ""
Write-Host "Roll back RedBot from $deployed to $target."
if ($backup) { Write-Host "The database goes back to $($backup.Name) ($($backup.LastWriteTime)); newer changes are lost." }
if (-not $Yes) {
    $answer = Read-Host "Continue? (y/n)"
    if ($answer -notmatch '^(y|yes|j|ja)$') { Write-Host "Nothing changed."; return }
}

if (Test-UpdateRunning) { throw "An automatic update is running right now. Try again in a few minutes." }
$lock = Lock-RedBotUpdate
try {
    Write-Log "Rolling back RedBot from $deployed to $target"
    Backup-RedBotDatabase $Name "manual" "before-rollback-from-$deployed" | Out-Null

    # --- The image: kept from the last update, else build it from the release ---
    $image = $null
    if ($previousImageVersion -eq "$target") {
        # Give it its own name first: the switch below re-uses the name redbot:previous for the version we leave.
        Invoke-Docker @("tag", "redbot:previous", "redbot:$target") | Out-Null
        $image = "redbot:$target"
        Write-Log "Using the kept image of $target (redbot:previous)"
    } elseif (Get-ImageVersion "redbot:$target") {
        $image = "redbot:$target"
    }
    $previousCommit = (Invoke-Git @("rev-parse", "HEAD") | Select-Object -First 1)
    Invoke-Git @("checkout", "-f", "-B", "main", "v$target") | Out-Null
    Invoke-Git @("branch", "--set-upstream-to=origin/main", "main") -AllowFail | Out-Null
    # Keep today's host scripts (this one, the watchdog, the auto-updater with -Resume): only the bot goes back.
    Invoke-Git @("checkout", $previousCommit, "--", "scripts/windows") -AllowFail | Out-Null
    if (-not $image) {
        $build = Build-RedBotImage $WindowsTag
        if (-not $build.Ok) {
            Invoke-Git @("checkout", "-f", "-B", "main", $previousCommit) -AllowFail | Out-Null
            throw "$($build.Reason). Nothing was changed: $deployed is still running."
        }
        $image = "redbot:$target"
    }

    if ($backup) {
        Invoke-Docker @("stop", $Name) -AllowFail | Out-Null
        Restore-RedBotDatabase $backup.FullName $Volume | Out-Null
    }

    $result = Switch-RedBotContainer -Image $image -Version "$target" -Name $Name -Volume $Volume
    $state = Read-State "auto-update-state.json"
    if ($result.Ok) {
        # Don't let the auto-updater install the version we just left again (a newer one is fine).
        Set-StateValue $state "failedVersion" $deployed
        Set-StateValue $state "failedReason" "rolled back by hand"
        Set-StateValue $state "failedAt" (Get-Date -Format "s")
        if ($PauseUpdates) { Set-StateValue $state "paused" $true }
        Write-State "auto-update-state.json" $state
        $updates = if ($PauseUpdates) { "Automatic updates are paused until someone runs auto-update.ps1 -Resume." }
                   else { "$deployed won't be installed again; the next release will be." }
        $data = if ($backup) { " The database was put back to $($backup.Name)." } else { "" }
        Send-Alert "RedBot was rolled back by hand from $deployed to **$target**.$data $updates"
        Write-Host ""
        Write-Host "Done: RedBot $target is running. $updates"
        Write-Host "Check in Discord with /version."
    } else {
        Invoke-Git @("checkout", "-f", "-B", "main", $previousCommit) -AllowFail | Out-Null
        $outcome = if ($result.RolledBack) { "$deployed is running again" } else { "the bot is OFFLINE" }
        Send-Alert -Mention "Rollback from $deployed to $target failed: $($result.Reason). $outcome."
        throw "Rollback to $target failed: $($result.Reason). $outcome. Logs: logs\rollback.log"
    }
} finally {
    $lock.Close()
}
