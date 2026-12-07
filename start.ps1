$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Test-Path (Join-Path $root "frontend\dist\index.html"))) {
    Write-Host "Building frontend..." -ForegroundColor Cyan
    Push-Location (Join-Path $root "frontend")
    npm run build
    Pop-Location
}

Write-Host "Starting eNSP AI Copilot at http://127.0.0.1:8000 ..." -ForegroundColor Green
Push-Location (Join-Path $root "backend")
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
Pop-Location
