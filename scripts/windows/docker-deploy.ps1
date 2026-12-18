<#
.SYNOPSIS
  Builds the RedBot Windows container from this folder and (re)starts it, keeping .env and the data volume.
  Waits until the new version is logged in and healthy; if it isn't, the previous version is started again.

  Run it after every change to .env (Docker reads .env only when the container is created).
  Updates are installed automatically once the auto-updater is set up (install-host-tasks.ps1), so you only need
  this script for the first start and after changing .env.

.EXAMPLE
  .\scripts\windows\docker-deploy.ps1
  .\scripts\windows\docker-deploy.ps1 -WindowsTag ltsc2022   # force a base image
  .\scripts\windows\docker-deploy.ps1 -SkipHealthCheck       # don't wait for the bot to log in
#>
param(
    # Must match the host's Windows Server version, see Dockerfile.windows. Detected automatically if empty.
    [string]$WindowsTag = "",
    [string]$Name = "redbot",
    [string]$Volume = "redbot-data",
    [switch]$SkipHealthCheck
)
$script:LogName = "deploy.log"
. "$PSScriptRoot\common.ps1"
Set-Location $RepoRoot

# --- Check the code is up to date -------------------------------------------------
# Updates only arrive if this folder is on the "main" branch and up to date with GitHub.
$branch = "unknown"
try {
    $branch = (Invoke-Git @("rev-parse", "--abbrev-ref", "HEAD") -AllowFail | Select-Object -First 1)
    Invoke-Git @("fetch", "--quiet", "origin", "main") -AllowFail | Out-Null
    $behind = (Invoke-Git @("rev-list", "--count", "HEAD..origin/main") -AllowFail | Select-Object -First 1)
    if ($branch -and $branch -ne "main") {
        Write-Warning ("This folder is on branch '$branch', not 'main', so it does not get updates. Switch with:`n" +
                       "  git fetch origin`n  git checkout -f -B main origin/main")
    } elseif ($behind -match '^\d+$' -and [int]$behind -gt 0) {
        Write-Warning "This folder is $behind commit(s) behind GitHub. Run 'git pull' first (or: git reset --hard origin/main)."
    }
} catch {
    Write-Warning "Could not check the git branch: $_"
}

# --- Check .env ---------------------------------------------------------------
if (-not (Test-Path ".env") -and (Test-Path ".env.txt")) {
    # Notepad likes to save ".env" as ".env.txt".
    Rename-Item ".env.txt" ".env"
    Write-Host "Renamed .env.txt to .env"
}
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    throw "Created .env from .env.example. Put the bot token into .env (DISCORD_TOKEN=...) and run this script again."
}
if (-not (Test-DockerRunning)) { throw "Docker is not running (docker version failed)." }

if (Test-UpdateRunning) { throw "An automatic update is running right now. Try again in a few minutes." }
$lock = Lock-RedBotUpdate
try {
    $result = Invoke-RedBotDeploy -Name $Name -Volume $Volume -WindowsTag $WindowsTag -SkipHealthCheck:$SkipHealthCheck
} finally {
    if ($lock) { $lock.Close() }
}

if ($result.Ok) {
    Write-Log "RedBot $($result.Version) from branch '$branch' is running and healthy ($($result.Reason))."
    Write-Host "Check in Discord with /version. Logs: cmd /c `"docker logs -f $Name 2>&1`""
} elseif ($result.RolledBack) {
    throw "RedBot $($result.Version) did not start properly ($($result.Reason)). The previous version is running again. Logs: logs\deploy.log"
} elseif ($result.Offline) {
    throw "RedBot $($result.Version) did not start properly ($($result.Reason)) and there was no previous version to go back to. Logs: cmd /c `"docker logs $Name 2>&1`""
} else {
    throw "$($result.Reason). The bot that was running before is unchanged."
}
