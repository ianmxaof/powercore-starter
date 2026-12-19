# Download pinned pdf.js legacy UMD build into extension/vendor/pdfjs/
# Run from repo root:  pwsh -File scripts/fetch-pdfjs.ps1
$ErrorActionPreference = "Stop"
$Ver = "3.11.174"
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path $Root "extension\vendor\pdfjs"
New-Item -ItemType Directory -Force -Path $Out | Out-Null

$Base = "https://cdn.jsdelivr.net/npm/pdfjs-dist@$Ver/build"
$Files = @(
  @{ Name = "pdf.min.js"; Url = "$Base/pdf.min.js" },
  @{ Name = "pdf.worker.min.js"; Url = "$Base/pdf.worker.min.js" }
)
foreach ($f in $Files) {
  $dest = Join-Path $Out $f.Name
  Write-Host "Fetching $($f.Name)…"
  Invoke-WebRequest -Uri $f.Url -OutFile $dest -UseBasicParsing
}

@"
# Vendored pdf.js $Ver

Fetched by ``scripts/fetch-pdfjs.ps1``. Required for Vincent PDF text extract.
If missing, Hub returns ``pdfjs_unavailable`` and asks the user to run the fetch script.
"@ | Set-Content -Path (Join-Path $Out "README.md") -Encoding utf8

Write-Host "Done → $Out"
