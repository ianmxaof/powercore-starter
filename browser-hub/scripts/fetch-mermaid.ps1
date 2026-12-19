# Download pinned mermaid IIFE build into extension/vendor/mermaid/
# Run from repo root:  pwsh -File scripts/fetch-mermaid.ps1
$ErrorActionPreference = "Stop"
$Ver = "11.6.0"
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path $Root "extension\vendor\mermaid"
New-Item -ItemType Directory -Force -Path $Out | Out-Null

$Url = "https://cdn.jsdelivr.net/npm/mermaid@$Ver/dist/mermaid.min.js"
$Dest = Join-Path $Out "mermaid.min.js"
Write-Host "Fetching mermaid.min.js @$Ver…"
Invoke-WebRequest -Uri $Url -OutFile $Dest -UseBasicParsing

@"
# Vendored mermaid $Ver

Fetched by ``scripts/fetch-mermaid.ps1``. Lazy-loaded by ``mermaid-render.js`` to draw
`` ```mermaid `` fences in Vincent Ask. If missing, Hub keeps the source fence + Mermaid Live link.
"@ | Set-Content -Path (Join-Path $Out "README.md") -Encoding utf8

Write-Host "Done → $Out ($([math]::Round((Get-Item $Dest).Length/1KB,1)) KB)"
