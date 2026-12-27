param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [switch]$SkipLocalBuild
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$CleanVer = $Version.TrimStart("v")
$Tag = "v$CleanVer"

Push-Location $Root
try {
    Write-Host "==> 1. Updating version to $CleanVer..."
    (Get-Content "src/openscholar_mcp/__init__.py" -Raw) -replace '__version__\s*=\s*"[^"]+"', "__version__ = `"$CleanVer`"" | Set-Content "src/openscholar_mcp/__init__.py" -NoNewline
    (Get-Content "pyproject.toml" -Raw) -replace '(?m)^version\s*=\s*"[^"]+"', "version = `"$CleanVer`"" | Set-Content "pyproject.toml" -NoNewline

    Write-Host "==> 2. Running ruff and pytest..."
    uv run --no-sync ruff check src tests
    if ($LASTEXITCODE -ne 0) { throw "ruff check failed" }
    uv run --no-sync pytest -v
    if ($LASTEXITCODE -ne 0) { throw "pytest failed" }

    if (-not $SkipLocalBuild) {
        Write-Host "==> 3. Building local EXE..."
        & (Join-Path $PSScriptRoot "build_exe.ps1") -Version $CleanVer
    }

    Write-Host "==> 4. Committing, tagging $Tag, and pushing to GitHub & Gitee..."
    git add src/openscholar_mcp/__init__.py pyproject.toml
    git commit -m "chore(release): $Tag"
    git tag -f $Tag
    git push github master --tags
    if ($LASTEXITCODE -ne 0) { throw "Push to github failed" }

    $hasOrigin = (git remote) -contains "origin"
    if ($hasOrigin) {
        git push origin master --tags
    }

    Write-Host "==> Done! GitHub Actions will now build & publish Release $Tag automatically."
}
finally {
    Pop-Location
}
