<#
.SYNOPSIS
  Builds the RedBot Windows container and (re)starts it. Run it again after every `git pull`
  and after every change to .env (Docker reads .env only when the container is created).

.EXAMPLE
  .\scripts\windows\docker-deploy.ps1
  .\scripts\windows\docker-deploy.ps1 -WindowsTag ltsc2022   # on Windows Server 2022
#>
param(
    # Must match the host's Windows Server version, see Dockerfile.windows.
    [string]$WindowsTag = "",
    [string]$Name = "redbot",
    [string]$Volume = "redbot-data"
)
$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")

# --- Check the code is up to date -------------------------------------------------
# Updates only arrive if this folder is on the "main" branch and up to date with GitHub.
$branch = "unknown"
try {
    # Windows PowerShell turns git's stderr output into errors, so relax error handling here.
    $ErrorActionPreference = "Continue"
    $branch = (git rev-parse --abbrev-ref HEAD 2>$null)
    git fetch --quiet origin main 2>$null | Out-Null
    $behind = (git rev-list --count "HEAD..origin/main" 2>$null)
    if ($branch -and $branch -ne "main") {
        Write-Warning ("This folder is on branch '$branch', not 'main', so it does not get updates. Switch with:`n" +
                       "  git fetch origin`n  git checkout -f -B main origin/main")
    } elseif ($behind -and [int]$behind -gt 0) {
        Write-Warning "This folder is $behind commit(s) behind GitHub. Run 'git pull' first (or: git reset --hard origin/main)."
    }
} catch {
    Write-Warning "Could not check the git branch: $_"
} finally {
    $ErrorActionPreference = "Stop"
}
$version = (Select-String -Path "redbot\__init__.py" -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
Write-Host "Building RedBot $version from branch '$branch'"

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

# Docker's --env-file is picky: no BOM, no UTF-16, no quotes around values. Write a clean copy for it.
# Get-Content detects UTF-8/UTF-16 byte order marks by itself.
$clean = foreach ($line in Get-Content ".env") {
    $line = $line.Trim().TrimStart([char]0xFEFF)
    if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) { continue }
    $key, $value = $line.Split("=", 2)
    $key = $key.Trim() -replace "^export\s+", ""
    $value = $value.Trim()
    if ($value.Length -ge 2 -and ($value[0] -eq '"' -or $value[0] -eq "'") -and $value[-1] -eq $value[0]) {
        $value = $value.Substring(1, $value.Length - 2)
    }
    "$key=$value"
}
$token = ($clean | Where-Object { $_ -like "DISCORD_TOKEN=*" } | Select-Object -First 1)
if (-not $token -or $token -eq "DISCORD_TOKEN=") {
    throw "DISCORD_TOKEN is empty in $((Resolve-Path .env).Path). Put a line DISCORD_TOKEN=<your bot token> in it and run this script again."
}
$dockerEnv = Join-Path $env:TEMP "redbot-docker.env"
[System.IO.File]::WriteAllLines($dockerEnv, [string[]]$clean, (New-Object System.Text.UTF8Encoding($false)))

# --- Build ----------------------------------------------------------------------
if (-not $WindowsTag) {
    # Pick the base image that matches this host's build number.
    $build = [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
    $WindowsTag = switch ($build) {
        { $_ -ge 26100 } { "ltsc2025"; break }
        { $_ -ge 20348 } { "ltsc2022"; break }
        { $_ -ge 17763 } { "ltsc2019"; break }
        default { throw "Windows build $build is too old for this image (needs Windows Server 2019 or newer)." }
    }
    Write-Host "Host build $build -> base image $WindowsTag"
}

docker build -f Dockerfile.windows --build-arg "WINDOWS_TAG=$WindowsTag" -t redbot:latest .
if ($LASTEXITCODE -ne 0) { Remove-Item $dockerEnv -ErrorAction SilentlyContinue; throw "docker build failed" }

# --- (Re)start --------------------------------------------------------------------
# Replace any old container (also one from an earlier attempt); the data volume is kept.
if (docker ps -aq --filter "name=^${Name}$") {
    Write-Host "Removing old container '$Name'"
    docker rm -f $Name | Out-Null
}
docker run -d --name $Name --restart unless-stopped --env-file $dockerEnv -v "${Volume}:C:\data" redbot:latest
$runExit = $LASTEXITCODE
Remove-Item $dockerEnv -ErrorAction SilentlyContinue  # contains the token
if ($runExit -ne 0) { throw "docker run failed" }

Write-Host "RedBot $version is running. Check in Discord with /version. Logs: cmd /c `"docker logs -f $Name 2>&1`""
