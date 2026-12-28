param(
    [string]$Version = "0.1.0"
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")

Write-Host "==> 1. Building React frontend..."
Push-Location (Join-Path $Root "frontend")
npm ci --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { npm install --no-audit --no-fund }
npm run build
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }
Pop-Location

Write-Host "==> 2. Building standalone OpenScholarStudio.exe with PyInstaller..."
Push-Location $Root
$PptScript = Join-Path $Root "engines\ppt-master\skills\ppt-master\scripts\svg_to_pptx.py"
if (-not (Test-Path $PptScript)) {
    throw "ppt-master engine missing at $PptScript. Run: git clone --depth 1 https://github.com/hugohe3/ppt-master.git engines/ppt-master"
}
uv run --no-sync pyinstaller --clean --noconfirm packaging/openscholar_studio.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

$ExePath = Join-Path $Root "dist\OpenScholarStudio.exe"
if (-not (Test-Path $ExePath)) {
    throw "Expected EXE not found at $ExePath"
}
Write-Host "    Created: $ExePath ($((Get-Item $ExePath).Length) bytes)"

Write-Host "==> 3. Checking for Inno Setup (ISCC.exe) to build Setup installer..."
$Iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
$IsccPath = if ($Iscc) { $Iscc.Source } else {
    @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
}

if ($IsccPath) {
    & $IsccPath "/DMyAppVersion=$Version" (Join-Path $Root "packaging\installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup build failed" }
    Write-Host "    Created installer in dist\OpenScholarStudio-Setup-$Version.exe"
} else {
    Write-Host "    Inno Setup not installed; standalone OpenScholarStudio.exe is ready in dist\"
}
Pop-Location
