<#
.SYNOPSIS
  Puts a database backup back in place: the board, stats, events, wishlist and game servers as they were then.
  Everything that changed after that backup is lost (the current database is kept as a file, just in case).

  Backups are made every day by the bot and right before each update (see "Backups" in the README). They are in
  the Docker volume and copied to BACKUP_COPY_DIR (default: the "backups" folder here).

  Run it in an elevated PowerShell (Run as Administrator) in the RedBot folder. The bot is stopped for a moment.

.EXAMPLE
  .\scripts\windows\restore-backup.ps1 -List                     # show the backups
  .\scripts\windows\restore-backup.ps1                           # newest backup
  .\scripts\windows\restore-backup.ps1 -File redbot-daily-2026-12-18_030000.zip
  .\scripts\windows\restore-backup.ps1 -File D:\Copies\redbot-daily-2026-12-18_030000.zip
#>
param(
    [string]$File = "",
    [switch]$List,
    [switch]$Yes,
    [string]$Name = "redbot",
    [string]$Volume = "redbot-data"
)
$script:LogName = "restore.log"
. "$PSScriptRoot\common.ps1"
Set-Location $RepoRoot

if (-not (Test-DockerRunning)) { throw "Docker is not running." }
$backups = Find-RedBotBackups $Volume
if ($List) {
    if (-not $backups) { Write-Host "No backups found."; return }
    Write-Host "Backups (newest first, times in UTC):"
    $backups | Select-Object -First 30 | ForEach-Object {
        Write-Host ("  {0,-70} {1,8:N1} KB  {2}" -f $_.Name, ($_.Length / 1KB), $_.DirectoryName)
    }
    return
}

if ($File) {
    if (Test-Path $File) {
        $zip = Get-Item $File
    } else {
        $zip = $backups | Where-Object { $_.Name -eq (Split-Path $File -Leaf) } | Select-Object -First 1
    }
    if (-not $zip) { throw "Backup '$File' not found. See the list with: .\scripts\windows\restore-backup.ps1 -List" }
} else {
    $zip = $backups | Select-Object -First 1
    if (-not $zip) { throw "No backups found." }
}

Write-Host "Restore the database from $($zip.Name)? Everything changed after it is lost (the current database is kept as a file)."
if (-not $Yes) {
    $answer = Read-Host "Continue? (y/n)"
    if ($answer -notmatch '^(y|yes|j|ja)$') { Write-Host "Nothing changed."; return }
}

if (Test-UpdateRunning) { throw "An automatic update is running right now. Try again in a few minutes." }
$lock = Lock-RedBotUpdate
try {
    Backup-RedBotDatabase $Name "manual" "before-restore" | Out-Null
    $info = Get-ContainerInfo $Name
    if ($info) { Invoke-Docker @("stop", $Name) | Out-Null }
    $kept = Restore-RedBotDatabase $zip.FullName $Volume
    if ($info) {
        Invoke-Docker @("start", $Name) | Out-Null
        $health = Wait-RedBotHealthy $Name
        if (-not $health.Ok) {
            Send-Alert -Mention "Restoring the backup $($zip.Name) worked, but the bot isn't healthy afterwards: $($health.Reason)"
            throw "The bot isn't healthy after the restore: $($health.Reason). The previous database is $kept."
        }
    }
    Send-Alert "RedBot's database was restored from the backup $($zip.Name)."
    Write-Host "Done. The previous database is kept as $kept"
} finally {
    $lock.Close()
}
