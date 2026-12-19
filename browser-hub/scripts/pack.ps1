# Pack PowerCore Browser Hub for sideload distribution (no Chrome Web Store
# submission this pass). Zips everything under extension/ generically - no
# brittle per-file list, so new files are picked up automatically without
# editing this script every time the extension grows.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$ext = Join-Path $root "extension"

# Key gate - packing a zip is exactly the moment a pasted API key or private
# key would leave the machine, so this blocks the pack rather than just warning.
# Uses Write-Host (not Write-Error) so the hit listing actually prints before
# exiting - Write-Error under $ErrorActionPreference = "Stop" would otherwise
# terminate on the FIRST Write-Error call, before the hits loop or exit 1 ran.
$residuePattern = '\bsk-[A-Za-z0-9_-]{20,}|\bgsk_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----'
$hits = Get-ChildItem -Path $ext -Recurse -File | Select-String -Pattern $residuePattern
if ($hits) {
    Write-Host "Key gate failed - key-shaped string(s) found under extension/:" -ForegroundColor Red
    $hits | ForEach-Object { Write-Host ("  {0}:{1}: {2}" -f $_.Path, $_.LineNumber, $_.Line.Trim()) -ForegroundColor Red }
    exit 1
}

# Dev-tooling gate - the zip is built from extension/ only, so the repo-root package.json,
# package-lock.json, node_modules/ and tests/ never ship. This blocks the pack if any of them
# ever ends up *inside* extension/ (e.g. someone runs npm install there).
$devHits = Get-ChildItem -Path $ext -Recurse -Force | Where-Object { $_.Name -in @("node_modules", "package.json", "package-lock.json", "tests") }
if ($devHits) {
    Write-Host "Dev-tooling gate failed - dev files found under extension/:" -ForegroundColor Red
    $devHits | ForEach-Object { Write-Host ("  {0}" -f $_.FullName) -ForegroundColor Red }
    exit 1
}

$manifest = Get-Content (Join-Path $ext "manifest.json") -Raw | ConvertFrom-Json
$ver = $manifest.version
$dist = Join-Path $root "dist"
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$zip = Join-Path $dist "powercore-browser-hub-$ver.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }

# Both Compress-Archive AND System.IO.Compression.ZipFile.CreateFromDirectory
# were tried and BOTH wrote backslash path separators for subfolder entries
# on this machine's .NET Framework version (confirmed by inspecting
# ZipInfo.orig_filename with Python's zipfile after each attempt, not
# assumed from documentation) - invalid per the ZIP spec, and would corrupt
# the extension's folder structure if ever extracted with a non-Windows
# unzip tool. Building entries manually with explicit "/" names sidesteps
# whatever internal path handling those higher-level APIs use.
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zipStream = [System.IO.File]::Open($zip, [System.IO.FileMode]::Create)
try {
    $archive = New-Object System.IO.Compression.ZipArchive($zipStream, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        Get-ChildItem -Path $ext -Recurse -File | ForEach-Object {
            $relativePath = $_.FullName.Substring($ext.Length + 1).Replace('\', '/')
            $entry = $archive.CreateEntry($relativePath, [System.IO.Compression.CompressionLevel]::Optimal)
            $entryStream = $entry.Open()
            try {
                $fileStream = [System.IO.File]::OpenRead($_.FullName)
                try {
                    $fileStream.CopyTo($entryStream)
                } finally {
                    $fileStream.Dispose()
                }
            } finally {
                $entryStream.Dispose()
            }
        }
    } finally {
        $archive.Dispose()
    }
} finally {
    $zipStream.Dispose()
}

# Verify what was actually written: no dev tooling in the archive.
$zipRead = [System.IO.Compression.ZipFile]::OpenRead($zip)
try {
    $bad = $zipRead.Entries | Where-Object { $_.FullName -match '(^|/)(node_modules|tests)/|(^|/)package(-lock)?\.json$' }
} finally {
    $zipRead.Dispose()
}
if ($bad) {
    Write-Host "Archive check failed - dev files in $zip :" -ForegroundColor Red
    $bad | ForEach-Object { Write-Host ("  {0}" -f $_.FullName) -ForegroundColor Red }
    exit 1
}

$fileCount = (Get-ChildItem -Path $ext -Recurse -File).Count
Write-Host "Wrote $zip ($fileCount files from extension, key gate clean)"
