# Download pinned Tesseract.js UMD build into extension/vendor/tesseract/
# Run from repo root:  pwsh -File scripts/fetch-tesseract.ps1
$ErrorActionPreference = "Stop"
$Ver = "5.1.1"
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path $Root "extension\vendor\tesseract"
New-Item -ItemType Directory -Force -Path $Out | Out-Null

$TessBase = "https://cdn.jsdelivr.net/npm/tesseract.js@$Ver/dist"
$CoreBase = "https://cdn.jsdelivr.net/npm/tesseract.js-core@$Ver"
$Files = @(
  @{ Name = "tesseract.min.js"; Url = "$TessBase/tesseract.min.js" },
  @{ Name = "worker.min.js"; Url = "$TessBase/worker.min.js" },
  @{ Name = "tesseract-core.wasm.js"; Url = "$CoreBase/tesseract-core.wasm.js" },
  @{ Name = "tesseract-core.wasm"; Url = "$CoreBase/tesseract-core.wasm" }
)
foreach ($f in $Files) {
  $dest = Join-Path $Out $f.Name
  Write-Host "Fetching $($f.Name)…"
  Invoke-WebRequest -Uri $f.Url -OutFile $dest -UseBasicParsing
}
# English traineddata (tessdata_fast)
$LangUrl = "https://cdn.jsdelivr.net/npm/@tesseract.js-data/eng@1.0.0/4.0.0/eng.traineddata.gz"
$LangDest = Join-Path $Out "eng.traineddata.gz"
Write-Host "Fetching eng.traineddata.gz…"
Invoke-WebRequest -Uri $LangUrl -OutFile $LangDest -UseBasicParsing

@"
# Vendored Tesseract.js $Ver

Fetched by ``scripts/fetch-tesseract.ps1``. Required for Vincent screenshot OCR and scanned-PDF OCR.
If missing, Hub returns ``ocr_unavailable`` and still sends vision/text fallback where possible.
"@ | Set-Content -Path (Join-Path $Out "README.md") -Encoding utf8

Write-Host "Done → $Out"
