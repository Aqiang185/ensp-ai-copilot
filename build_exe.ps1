$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$frontendDir = Join-Path $root "frontend"
$backendDir = Join-Path $root "backend"
$releaseDir = Join-Path $root "release"

Write-Host "[1/3] Building frontend production bundle..." -ForegroundColor Cyan
Push-Location $frontendDir
npm run build
Pop-Location

Write-Host "[2/3] Packaging Windows single-file EXE with PyInstaller..." -ForegroundColor Cyan
$existingExe = Join-Path $releaseDir "eNSP-AI-Copilot.exe"
if (Test-Path $existingExe) {
    try {
        Remove-Item -LiteralPath $existingExe -Force -ErrorAction Stop
    } catch {
        $oldBak = Join-Path $releaseDir ("eNSP-AI-Copilot.old_" + (Get-Date -Format "HHmmss") + ".exe")
        Rename-Item -LiteralPath $existingExe -NewName (Split-Path -Leaf $oldBak) -Force -ErrorAction SilentlyContinue
    }
}
Push-Location $backendDir
$pyi = Join-Path $backendDir ".venv\Scripts\pyinstaller.exe"
$frontendDist = Join-Path $frontendDir "dist"
$samplesDir = Join-Path $backendDir "samples"

& $pyi `
    --noconfirm `
    --clean `
    --onefile `
    --noconsole `
    --name "eNSP-AI-Copilot" `
    --add-data "$frontendDist;frontend_dist" `
    --add-data "$samplesDir;samples" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols" `
    --hidden-import "uvicorn.protocols.http" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan" `
    --hidden-import "uvicorn.lifespan.on" `
    --hidden-import "websockets" `
    --hidden-import "websockets.legacy" `
    --hidden-import "websockets.legacy.server" `
    --hidden-import "app.mcp_server" `
    --distpath "$releaseDir" `
    --workpath "$backendDir\build_pyi" `
    --specpath "$backendDir\build_pyi" `
    launcher.py
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller exited with code $LASTEXITCODE"
}
Pop-Location

Write-Host "[3/3] Syncing existing LLM settings into release\data if present..." -ForegroundColor Cyan
$srcSettings = Join-Path $backendDir "data\settings.json"
if (Test-Path $srcSettings) {
    $dstData = Join-Path $releaseDir "data"
    New-Item -ItemType Directory -Force -Path $dstData | Out-Null
    Copy-Item -LiteralPath $srcSettings -Destination (Join-Path $dstData "settings.json") -Force
}

$exePath = Join-Path $releaseDir "eNSP-AI-Copilot.exe"
$sizeMB = [math]::Round((Get-Item $exePath).Length / 1MB, 2)
Write-Host "Build complete: $exePath ($sizeMB MB)" -ForegroundColor Green
