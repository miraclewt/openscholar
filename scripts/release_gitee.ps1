param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [string]$Repo = "Wujack12/openscholar",
    [switch]$SkipBuild,
    [switch]$SkipGitTag
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$CleanVer = $Version.TrimStart("v")
$Tag = "v$CleanVer"

if (-not $SkipBuild) {
    & (Join-Path $PSScriptRoot "build_exe.ps1") -Version $CleanVer
}

if (-not $SkipGitTag) {
    Push-Location $Root
    git tag -f $Tag
    git push origin master --tags
    if ($LASTEXITCODE -ne 0) { throw "Git push tag $Tag failed" }
    Pop-Location
}

$Token = $env:GITEE_TOKEN
if (-not $Token) {
    Write-Host "Tag $Tag pushed. Set `$env:GITEE_TOKEN to automatically create the Gitee Release and upload the .exe asset."
    exit 0
}

$SetupExe = Join-Path $Root "dist\OpenScholarStudio-Setup-$CleanVer.exe"
$StandaloneExe = Join-Path $Root "dist\OpenScholarStudio.exe"
$AssetPath = if (Test-Path $SetupExe) { $SetupExe } else { $StandaloneExe }
if (-not (Test-Path $AssetPath)) {
    throw "No .exe artifact found in dist\"
}

$ReleaseBody = @{
    access_token     = $Token
    tag_name         = $Tag
    name             = "OpenScholar Studio $Tag"
    body             = "Automated release for $Tag. Includes OpenScholar MCP Server, Research Direction Map, CAS Partition Scoring, and Windows Desktop EXE."
    target_commitish = "master"
} | ConvertTo-Json -Depth 4

Write-Host "==> Creating Gitee Release $Tag..."
$RelResp = Invoke-RestMethod -Uri "https://gitee.com/api/v5/repos/$Repo/releases" -Method Post -ContentType "application/json; charset=utf-8" -Body $ReleaseBody
$ReleaseId = $RelResp.id
if (-not $ReleaseId) {
    throw "Failed to create Gitee Release"
}

Write-Host "==> Uploading $(Split-Path $AssetPath -Leaf) to Release #$ReleaseId..."
$UploadUrl = "https://gitee.com/api/v5/repos/$Repo/releases/$ReleaseId/attach_files"
& curl.exe -sS -X POST $UploadUrl -F "access_token=$Token" -F "file=@$AssetPath" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Failed to upload release asset" }

Write-Host "==> Release $Tag published successfully!"
