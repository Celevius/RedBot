<#
  Parses every PowerShell script the way Windows PowerShell 5.1 (Windows Server 2019) reads it: a file without a
  UTF-8 byte order mark is read as Windows-1252, which turns emoji into characters such as ” that end strings early.
  That kept watchdog.ps1 from running at all on Luna's server until 0.22. Fails on any parse error.
#>
$ErrorActionPreference = "Stop"
[Text.Encoding]::RegisterProvider([Text.CodePagesEncodingProvider]::Instance)
$failed = 0
foreach ($file in Get-ChildItem -Path (Join-Path $PSScriptRoot "..\..\scripts") -Filter *.ps1 -Recurse) {
    $bytes = [IO.File]::ReadAllBytes($file.FullName)
    $bom = $bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF
    $text = if ($bom) { [Text.Encoding]::UTF8.GetString($bytes, 3, $bytes.Length - 3) }
            else { [Text.Encoding]::GetEncoding(1252).GetString($bytes) }
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$null, [ref]$errors) | Out-Null
    if ($errors.Count) {
        $failed++
        foreach ($e in $errors) { Write-Host "$($file.Name):$($e.Extent.StartLineNumber): $($e.Message)" }
    } else {
        Write-Host "ok  $($file.Name)"
    }
}
if ($failed) { throw "$failed script(s) would not run on Windows PowerShell 5.1." }
