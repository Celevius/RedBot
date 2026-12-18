<#
  Shared helpers for the Windows host scripts (docker-deploy.ps1, auto-update.ps1, watchdog.ps1).
  Dot-source it:  . "$PSScriptRoot\common.ps1"
  Written for Windows PowerShell 5.1, which is what Windows Server 2019 has.
#>
$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path "$PSScriptRoot\..\..").Path
$LogDir = Join-Path $RepoRoot "logs"          # ignored by git
$ReleasesUrl = "https://github.com/Celevius/RedBot/releases"
$VersionLabel = "org.opencontainers.image.version"
if (-not $script:LogName) { $script:LogName = "host.log" }

# Windows PowerShell 5.1 doesn't offer TLS 1.2 by default, and Discord's webhooks require it.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Host $line
    try {
        if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
        $file = Join-Path $LogDir $script:LogName
        if ((Test-Path $file) -and (Get-Item $file).Length -gt 5MB) { Move-Item $file "$file.old" -Force }
        Add-Content -Path $file -Value $line -Encoding UTF8
    } catch { }
}

# --- Running git and docker ------------------------------------------------------------------------------
# Windows PowerShell turns anything a program writes to stderr into an error, so relax that while they run.

function Find-Git {
    $cmd = Get-Command git.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @("$env:ProgramFiles\Git\cmd\git.exe", "${env:ProgramFiles(x86)}\Git\cmd\git.exe")) {
        if (Test-Path $p) { return $p }
    }
    throw "git.exe not found. Install Git for Windows for all users."
}

function Invoke-Native([string]$Exe, [string[]]$Arguments, [switch]$AllowFail) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = @(& $Exe @Arguments 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    if ($code -ne 0 -and -not $AllowFail) {
        throw "$Exe $($Arguments -join ' ') failed (exit code $code): $($out -join ' ')"
    }
    return $out
}

function Invoke-Git([string[]]$Arguments, [switch]$AllowFail) {
    if (-not $script:GitExe) { $script:GitExe = Find-Git }
    # safe.directory: the scheduled tasks run as SYSTEM, and git refuses folders owned by someone else otherwise.
    return Invoke-Native $script:GitExe (@("-c", "safe.directory=*", "-C", $RepoRoot) + $Arguments) -AllowFail:$AllowFail
}

function Invoke-Docker([string[]]$Arguments, [switch]$AllowFail) {
    return Invoke-Native "docker" $Arguments -AllowFail:$AllowFail
}

# --- Settings from .env -------------------------------------------------------------------------------------

function Read-DotEnv {
    # Returns the settings as a hashtable. Handles BOMs, UTF-16 (Get-Content detects both), quotes and "export".
    $values = @{}
    $path = Join-Path $RepoRoot ".env"
    if (-not (Test-Path $path)) { return $values }
    foreach ($line in Get-Content $path) {
        $line = $line.Trim().TrimStart([char]0xFEFF)
        if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) { continue }
        $key, $value = $line.Split("=", 2)
        $key = $key.Trim() -replace "^export\s+", ""
        $value = $value.Trim()
        if ($value.Length -ge 2 -and ($value[0] -eq '"' -or $value[0] -eq "'") -and $value[-1] -eq $value[0]) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $values[$key] = $value
    }
    return $values
}

function New-DockerEnvFile {
    # Docker's --env-file is picky (no BOM, no UTF-16, no quotes), so write a clean copy. It contains the
    # token: delete it after use.
    $values = Read-DotEnv
    if (-not $values["DISCORD_TOKEN"]) {
        throw "DISCORD_TOKEN is empty in $RepoRoot\.env. Put a line DISCORD_TOKEN=<your bot token> in it."
    }
    # Paths in .env are paths on the host (or from .env.example). Inside the container the data MUST live in the
    # redbot-data volume at C:\data, otherwise it is lost every time the container is replaced (that's how the
    # board channel kept getting "forgotten" after updates up to 0.6.2). So never pass these on, and pin the
    # database to the volume.
    foreach ($k in @("DATABASE_PATH", "HEALTH_FILE", "LOG_FILE", "BACKUP_DIR")) {
        if ($values.ContainsKey($k)) {
            if ($k -eq "DATABASE_PATH" -and $values[$k] -and $values[$k] -ne "C:\data\redbot.sqlite3") {
                Write-Log "Ignoring DATABASE_PATH=$($values[$k]) from .env: in Docker the database is always C:\data\redbot.sqlite3 (the redbot-data volume)."
            }
            $values.Remove($k)
        }
    }
    $values["DATABASE_PATH"] = "C:\data\redbot.sqlite3"
    $lines = foreach ($k in $values.Keys) { "$k=$($values[$k])" }
    $path = Join-Path $env:TEMP ("redbot-docker-{0}.env" -f [guid]::NewGuid().ToString("N"))
    [System.IO.File]::WriteAllLines($path, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
    return $path
}

# --- Alerts ------------------------------------------------------------------------------------------------

function Send-Alert([string]$Text, [switch]$Mention) {
    # Posts to the Discord webhook in ALERT_WEBHOOK_URL (.env). Never throws: alerts must not break updates.
    Write-Log "ALERT: $Text"
    $settings = Read-DotEnv
    $url = $settings["ALERT_WEBHOOK_URL"]
    if (-not $url) { return }
    if ($Mention -and $settings["ALERT_MENTION"]) { $Text = "$($settings["ALERT_MENTION"]) $Text" }
    $body = @{
        content          = "[$env:COMPUTERNAME] $Text"
        username         = "RedBot host"
        allowed_mentions = @{ parse = @("users", "roles") }
    } | ConvertTo-Json -Depth 4
    try {
        Invoke-RestMethod -Method Post -Uri $url -ContentType "application/json; charset=utf-8" `
            -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 20 | Out-Null
    } catch {
        Write-Log "Could not send the alert to ALERT_WEBHOOK_URL: $_"
    }
}

# --- Container state ------------------------------------------------------------------------------------------

function Test-DockerRunning {
    Invoke-Docker @("version", "--format", "{{.Server.Version}}") -AllowFail | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Get-ContainerInfo([string]$Name) {
    # The container as docker inspect describes it, or $null if there is none.
    $out = Invoke-Docker @("inspect", "--type", "container", $Name) -AllowFail
    if ($LASTEXITCODE -ne 0) { return $null }
    $parsed = ($out -join "`n") | ConvertFrom-Json
    if (@($parsed).Count -eq 0) { return $null }
    return @($parsed)[0]
}

function Get-DeployedVersion([string]$Name) {
    $info = Get-ContainerInfo $Name
    if (-not $info -or -not $info.Config.Labels) { return $null }
    return $info.Config.Labels.$VersionLabel
}

function Get-SourceVersion {
    $match = Select-String -Path (Join-Path $RepoRoot "redbot\__init__.py") -Pattern '__version__\s*=\s*"([^"]+)"'
    return $match.Matches[0].Groups[1].Value
}

function Get-WindowsTag {
    # The image's Windows version has to match the host's (process isolation).
    $build = [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
    if ($build -ge 26100) { return "ltsc2025" }
    if ($build -ge 20348) { return "ltsc2022" }
    if ($build -ge 17763) { return "ltsc2019" }
    throw "Windows build $build is too old for this image (needs Windows Server 2019 or newer)."
}

function Get-HealthReason($Info) {
    if ($Info.State.Health -and $Info.State.Health.Log) {
        return (@($Info.State.Health.Log)[-1].Output).Trim()
    }
    return ""
}

function Wait-RedBotHealthy([string]$Name, [int]$TimeoutSec = 420) {
    # Waits until Docker's health check says the bot is logged in and its board loop runs.
    # Returns @{ Ok = $true/$false; Reason = "..." }.
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $started = Get-Date
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 10
        $info = Get-ContainerInfo $Name
        if (-not $info) { return @{ Ok = $false; Reason = "the container disappeared" } }
        if ($info.RestartCount -ge 2) {
            return @{ Ok = $false; Reason = "the bot keeps crashing (restarted $($info.RestartCount) times)" }
        }
        if (-not $info.State.Running -and -not $info.State.Restarting) {
            return @{ Ok = $false; Reason = "the bot stopped (exit code $($info.State.ExitCode))" }
        }
        if ($info.State.Health) {
            switch ($info.State.Health.Status) {
                "healthy"   { return @{ Ok = $true; Reason = Get-HealthReason $info } }
                "unhealthy" { return @{ Ok = $false; Reason = Get-HealthReason $info } }
            }
        } elseif (((Get-Date) - $started).TotalSeconds -ge 90) {
            return @{ Ok = $true; Reason = "running for 90 s (this image has no health check)" }
        }
    }
    $info = Get-ContainerInfo $Name
    $why = if ($info) { Get-HealthReason $info } else { "" }
    return @{ Ok = $false; Reason = "not healthy after $TimeoutSec s. $why".Trim() }
}

function Start-RedBotContainer([string]$Image, [string]$Name, [string]$Volume) {
    $envFile = New-DockerEnvFile
    try {
        Invoke-Docker @("run", "-d", "--name", $Name, "--restart", "unless-stopped", "--env-file", $envFile,
                        "-v", "${Volume}:C:\data", $Image) | Out-Null
    } finally {
        Remove-Item $envFile -ErrorAction SilentlyContinue  # contains the token
    }
}

function Get-ImageVersion([string]$Image) {
    # The RedBot version an image was built from (its label), or $null if the image doesn't exist.
    $out = Invoke-Docker @("image", "inspect", "--format", "{{ index .Config.Labels `"$VersionLabel`" }}", $Image) -AllowFail
    if ($LASTEXITCODE -ne 0) { return $null }
    $v = ($out | Select-Object -First 1)
    if ($v -and $v -ne "<no value>") { return $v.Trim() }
    return $null
}

function Build-RedBotImage([string]$WindowsTag = "") {
    # Builds the code in this folder as image redbot:<version>. Returns @{ Ok; Version; Reason }.
    $version = Get-SourceVersion
    if (-not $WindowsTag) { $WindowsTag = Get-WindowsTag }
    Write-Log "Building RedBot $version (base image $WindowsTag). The first build takes a while."
    $buildLog = New-Object System.Collections.Generic.List[string]
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & docker build -f (Join-Path $RepoRoot "Dockerfile.windows") --build-arg "WINDOWS_TAG=$WindowsTag" `
            --label "$VersionLabel=$version" -t "redbot:$version" $RepoRoot 2>&1 |
            ForEach-Object { $line = "$_"; Write-Host $line; $buildLog.Add($line) }
        $buildExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    if ($buildExit -ne 0) {
        Write-Log ("docker build failed. Last lines:`n" + (($buildLog | Select-Object -Last 20) -join "`n"))
        return @{ Ok = $false; Version = $version; Reason = "docker build failed (exit code $buildExit)" }
    }
    return @{ Ok = $true; Version = $version; Reason = "" }
}

function Backup-RedBotDatabase([string]$Name, [string]$Kind = "before-update", [string]$Note = "") {
    # Asks the running bot to back up its database (redbot/backup.py) into the data volume. Returns $true if it did.
    # Never throws: a missing backup must not block an update (images before 0.21 can't do it yet).
    $info = Get-ContainerInfo $Name
    if (-not $info -or -not $info.State.Running) {
        Write-Log "No backup before this step: the bot isn't running."
        return $false
    }
    $out = Invoke-Docker @("exec", $Name, "C:\Python\python.exe", "-m", "redbot.backup", "create", "--kind", $Kind,
                           "--note", $Note) -AllowFail
    if ($LASTEXITCODE -eq 0) {
        Write-Log "Database backed up: $(($out | Select-Object -Last 1))"
        return $true
    }
    Write-Log "Could not back up the database first (the running version may be too old for backups): $($out -join ' ')"
    return $false
}

function Invoke-RedBotDeploy {
    <#
      Builds the code in this folder and replaces the running bot with it, keeping .env and the data volume.
      The database is backed up first. If the new version doesn't become healthy, the previous one is started again.
      Returns @{ Ok; Version; Reason; RolledBack; Offline }.
    #>
    param([string]$Name = "redbot", [string]$Volume = "redbot-data", [string]$WindowsTag = "",
          [switch]$SkipHealthCheck)
    New-DockerEnvFile | ForEach-Object { Remove-Item $_ }   # fail early if the token is missing
    $build = Build-RedBotImage $WindowsTag
    if (-not $build.Ok) {
        # Nothing was touched yet: the old container keeps running.
        return @{ Ok = $false; Version = $build.Version; Reason = $build.Reason; RolledBack = $false; Offline = $false }
    }
    $running = Get-DeployedVersion $Name
    if ($running -and $running -ne $build.Version) {
        Backup-RedBotDatabase $Name "before-update" "from-$running-to-$($build.Version)" | Out-Null
    }
    return Switch-RedBotContainer -Image "redbot:$($build.Version)" -Version $build.Version -Name $Name -Volume $Volume `
        -SkipHealthCheck:$SkipHealthCheck
}

function Switch-RedBotContainer {
    <#
      Replaces the running bot with the given image, keeping .env and the data volume. The replaced image is kept as
      redbot:previous. If the new one doesn't become healthy, the replaced one is started again.
      Returns @{ Ok; Version; Reason; RolledBack; Offline }.
    #>
    param([string]$Image, [string]$Version, [string]$Name = "redbot", [string]$Volume = "redbot-data",
          [switch]$SkipHealthCheck)
    $previous = Get-ContainerInfo $Name
    $previousImage = $null
    if ($previous) {
        $previousImage = $previous.Image   # the image ID, so re-tagging redbot:previous below doesn't change it
        $newId = (Invoke-Docker @("image", "inspect", "--format", "{{.Id}}", $Image) -AllowFail | Select-Object -First 1)
        if ($newId -ne $previousImage) {
            Invoke-Docker @("tag", $previousImage, "redbot:previous") | Out-Null
        }
        Write-Log "Stopping the running bot (it is kept as image redbot:previous for a rollback)"
        Invoke-Docker @("rm", "-f", $Name) | Out-Null
    }

    $reason = $null
    try {
        Start-RedBotContainer $Image $Name $Volume
    } catch {
        $reason = "docker run failed: $_"
    }
    if (-not $reason) {
        if ($SkipHealthCheck) {
            Invoke-Docker @("tag", $Image, "redbot:latest") | Out-Null
            return @{ Ok = $true; Version = $Version; Reason = "health check skipped"; RolledBack = $false; Offline = $false }
        }
        Write-Log "Waiting until RedBot $Version is logged in and healthy (up to 7 minutes)"
        $health = Wait-RedBotHealthy $Name
        if ($health.Ok) {
            Invoke-Docker @("tag", $Image, "redbot:latest") | Out-Null
            Remove-OldImages $Version
            return @{ Ok = $true; Version = $Version; Reason = $health.Reason; RolledBack = $false; Offline = $false }
        }
        $reason = $health.Reason
        $logs = Invoke-Docker @("logs", "--tail", "15", $Name) -AllowFail
        Write-Log "RedBot $Version is not healthy: $reason. Last log lines:`n$($logs -join "`n")"
    }

    # --- Roll back ---
    Invoke-Docker @("rm", "-f", $Name) -AllowFail | Out-Null
    if (-not $previousImage) {
        return @{ Ok = $false; Version = $Version; Reason = $reason; RolledBack = $false; Offline = $true }
    }
    Write-Log "Rolling back to the previous version"
    try {
        Start-RedBotContainer $previousImage $Name $Volume
        return @{ Ok = $false; Version = $Version; Reason = $reason; RolledBack = $true; Offline = $false }
    } catch {
        return @{ Ok = $false; Version = $Version; Reason = "$reason. The rollback failed too: $_"; RolledBack = $false; Offline = $true }
    }
}

# --- Backups ---------------------------------------------------------------------------------------------------

function Get-VolumeFolder([string]$Volume = "redbot-data") {
    # Where Docker keeps the data volume on this server (e.g. C:\ProgramData\docker\volumes\redbot-data\_data).
    $out = Invoke-Docker @("volume", "inspect", "--format", "{{.Mountpoint}}", $Volume) -AllowFail
    if ($LASTEXITCODE -ne 0) { return $null }
    $path = ($out | Select-Object -First 1)
    if ($path -and (Test-Path $path)) { return $path.Trim() }
    return $null
}

function Get-BackupCopyFolder {
    $dir = (Read-DotEnv)["BACKUP_COPY_DIR"]
    if (-not $dir) { $dir = Join-Path $RepoRoot "backups" }   # ignored by git
    return $dir
}

function Sync-RedBotBackups([string]$Volume = "redbot-data", [int]$KeepDays = 30) {
    <#
      Copies new backup zips out of the Docker volume to BACKUP_COPY_DIR (default: the "backups" folder here), so
      they survive the volume being deleted, and on another disk or a network share also a broken disk.
      Copies older than -KeepDays are deleted there. Returns the number of files copied.
    #>
    $source = Get-VolumeFolder $Volume
    if (-not $source) { return 0 }
    $source = Join-Path $source "backups"
    if (-not (Test-Path $source)) { return 0 }
    $target = Get-BackupCopyFolder
    if (-not (Test-Path $target)) { New-Item -ItemType Directory -Path $target -Force | Out-Null }
    $copied = 0
    foreach ($file in Get-ChildItem -Path $source -Filter "redbot-*.zip") {
        $dest = Join-Path $target $file.Name
        if (-not (Test-Path $dest)) {
            Copy-Item $file.FullName "$dest.partial" -Force
            Move-Item "$dest.partial" $dest -Force
            $copied++
        }
    }
    Get-ChildItem -Path $target -Filter "redbot-*.zip" |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
        Remove-Item -Force -ErrorAction SilentlyContinue
    if ($copied) { Write-Log "Copied $copied backup(s) to $target" }
    return $copied
}

function Find-RedBotBackups([string]$Volume = "redbot-data") {
    # Every backup zip in the volume and in BACKUP_COPY_DIR (one entry per file name), newest first.
    $folders = @()
    $vol = Get-VolumeFolder $Volume
    if ($vol) { $folders += (Join-Path $vol "backups") }
    $folders += Get-BackupCopyFolder
    $seen = @{}
    $found = foreach ($f in $folders) {
        if (-not (Test-Path $f)) { continue }
        foreach ($file in Get-ChildItem -Path $f -Filter "redbot-*.zip") {
            if ($seen.ContainsKey($file.Name)) { continue }
            $seen[$file.Name] = $true
            $file
        }
    }
    # The name holds the time (UTC), e.g. redbot-daily-2026-12-18_030000.zip, so sort by it.
    return @($found | Sort-Object { ($_.Name -replace '^redbot-[a-z\-]+?-(\d{4}-\d{2}-\d{2}_\d{6}).*$', '$1') } -Descending)
}

function Restore-RedBotDatabase([string]$ZipPath, [string]$Volume = "redbot-data") {
    <#
      Puts the database from a backup zip into the data volume. The bot MUST be stopped. The replaced database is
      kept next to it as redbot.sqlite3.before-restore-<time>. Returns that path (or $null).
    #>
    $data = Get-VolumeFolder $Volume
    if (-not $data) { throw "Docker volume '$Volume' not found." }
    $tmp = Join-Path $env:TEMP ("redbot-restore-" + [guid]::NewGuid().ToString("N"))
    Expand-Archive -Path $ZipPath -DestinationPath $tmp -Force
    try {
        $db = Join-Path $tmp "redbot.sqlite3"
        if (-not (Test-Path $db)) { throw "$ZipPath is not a RedBot backup (no redbot.sqlite3 inside)." }
        $header = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($db), 0, 15)
        if ($header -ne "SQLite format 3") { throw "The database in $ZipPath is damaged (not an SQLite file)." }
        $current = Join-Path $data "redbot.sqlite3"
        $kept = $null
        if (Test-Path $current) {
            $kept = "$current.before-restore-$(Get-Date -Format 'yyyy-MM-dd_HHmmss')"
            Move-Item $current $kept
        }
        foreach ($suffix in @("-wal", "-shm", "-journal")) { Remove-Item "$current$suffix" -Force -ErrorAction SilentlyContinue }
        Copy-Item $db $current
        $key = Join-Path $tmp "redbot-secret.key"
        if ((Test-Path $key) -and -not (Test-Path (Join-Path $data "redbot-secret.key"))) {
            Copy-Item $key (Join-Path $data "redbot-secret.key")
        }
        Write-Log "Restored the database from $ZipPath$(if ($kept) { " (the replaced one is kept as $kept)" })"
        return $kept
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Remove-OldImages([string]$Keep) {
    # Each version is its own image tag. Keep the current and the previous one, remove older ones.
    $tags = Invoke-Docker @("images", "redbot", "--format", "{{.Tag}}") -AllowFail
    foreach ($tag in $tags) {
        if ($tag -match '^\d+\.\d+\.\d+$' -and $tag -ne $Keep) {
            Invoke-Docker @("rmi", "redbot:$tag") -AllowFail | Out-Null   # fails harmlessly if still in use
        }
    }
    Invoke-Docker @("image", "prune", "-f") -AllowFail | Out-Null
}

# --- Locking: auto-update and watchdog must not step on each other -----------------------------------------------

function Lock-RedBotUpdate {
    # Returns an open file handle (the lock) or $null if another update is running. Close it when done.
    if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
    try {
        return [System.IO.File]::Open((Join-Path $LogDir "update.lock"), "OpenOrCreate", "ReadWrite", "None")
    } catch {
        return $null
    }
}

function Test-UpdateRunning {
    $lock = Lock-RedBotUpdate
    if ($lock) { $lock.Close(); return $false }
    return $true
}

function Read-State([string]$File) {
    $path = Join-Path $LogDir $File
    if (Test-Path $path) {
        try { return Get-Content $path -Raw | ConvertFrom-Json } catch { }
    }
    return New-Object PSObject
}

function Write-State([string]$File, $State) {
    if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
    $State | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path $LogDir $File) -Encoding UTF8
}

function Set-StateValue($State, [string]$Key, $Value) {
    $State | Add-Member -NotePropertyName $Key -NotePropertyValue $Value -Force
}
