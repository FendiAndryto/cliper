param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000,
    [switch]$RebuildFrontend,
    [switch]$SkipRemotionSetup
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Assert-Command {
    param([string]$Name, [string]$Hint)
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        Write-Host "[Cliper] '$Name' tidak ditemukan di PATH. $Hint" -ForegroundColor Red
        exit 1
    }
}

Assert-Command "uv" "Install dengan: winget install astral-sh.uv"
Assert-Command "npm.cmd" "Install Node.js LTS: winget install OpenJS.NodeJS.LTS"

$FfmpegBin = if ($env:CLIPER_FFMPEG) { $env:CLIPER_FFMPEG } else { "ffmpeg" }
$FfprobeBin = if ($env:CLIPER_FFPROBE) { $env:CLIPER_FFPROBE } else { "ffprobe" }
if (-not (Get-Command $FfmpegBin -ErrorAction SilentlyContinue) -and -not (Test-Path $FfmpegBin)) {
    Write-Host "[Cliper] FFmpeg tidak ditemukan ('$FfmpegBin'). Install dengan: winget install Gyan.FFmpeg (atau set CLIPER_FFMPEG)." -ForegroundColor Red
    exit 1
}
if (-not (Get-Command $FfprobeBin -ErrorAction SilentlyContinue) -and -not (Test-Path $FfprobeBin)) {
    Write-Host "[Cliper] ffprobe tidak ditemukan ('$FfprobeBin'). Install dengan: winget install Gyan.FFmpeg (atau set CLIPER_FFPROBE)." -ForegroundColor Red
    exit 1
}

$DistIndex = Join-Path $Root "frontend\dist\index.html"
if ($RebuildFrontend -or -not (Test-Path $DistIndex)) {
    Write-Host "[Cliper] Building frontend..." -ForegroundColor Cyan
    if (-not (Test-Path (Join-Path $Root "frontend\node_modules"))) {
        npm.cmd --prefix frontend ci
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$RemotionDir = Join-Path $Root "renderer-remotion"
$RemotionPkg = Join-Path $RemotionDir "node_modules\@remotion\renderer"
if (-not $SkipRemotionSetup -and (Test-Path (Join-Path $RemotionDir "package.json")) -and -not (Test-Path $RemotionPkg)) {
    Write-Host "[Cliper] Installing Remotion renderer dependencies..." -ForegroundColor Cyan
    npm.cmd --prefix renderer-remotion ci
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[Cliper] Syncing Python dependencies..." -ForegroundColor Cyan
uv sync --project backend
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[Cliper] Starting server at http://${BindHost}:${Port}" -ForegroundColor Green
uv run --project backend uvicorn app.main:app --app-dir backend --host $BindHost --port $Port
