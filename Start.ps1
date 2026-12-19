# Start PowerCore Vault (tray + local service). First run creates .venv and installs requirements.
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPy)) {
    Write-Host "First run: creating .venv ..."
    py -3.13 -m venv .venv
    & $venvPy -m pip install --upgrade pip | Out-Null
    & $venvPy -m pip install -r requirements.txt
}

$port = if ($env:POWERCORE_VAULT_PORT) { $env:POWERCORE_VAULT_PORT } else { "18792" }
$up = $false
try { $up = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:$port/health").StatusCode -eq 200 } catch {}
if (-not $up) {
    Start-Process -FilePath $venvPy -ArgumentList "-m", "daemon" -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
}

$venvPyw = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
Start-Process -FilePath $venvPyw -ArgumentList "tray\vault_tray.py" -WorkingDirectory $PSScriptRoot
Write-Host "PowerCore Vault is starting in the system tray."
