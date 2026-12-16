<#
.SYNOPSIS
  Builds the RedBot Windows container and (re)starts it. Run it again after every `git pull` to update.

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

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    throw "Created .env from .env.example. Put the bot token into .env (DISCORD_TOKEN=...) and run this script again."
}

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
if ($LASTEXITCODE -ne 0) { throw "docker build failed" }

# Replace the running container; the data volume is kept.
if (docker ps -aq --filter "name=^${Name}$") { docker rm -f $Name | Out-Null }
docker run -d --name $Name --restart unless-stopped --env-file .env -v "${Volume}:C:\data" redbot:latest
if ($LASTEXITCODE -ne 0) { throw "docker run failed" }

Write-Host "RedBot is running. Logs: docker logs -f $Name"
