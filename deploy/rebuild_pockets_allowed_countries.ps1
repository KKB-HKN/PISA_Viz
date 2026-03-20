# Rebuild pockets + precomputed for allowed countries (same workflow as main repo).
# Run from repo root is automatic (script lives in deploy/).
param(
    [switch] $FullRebuild,
    [switch] $SkipPrecomputed,
    [switch] $SkipDeploy
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path $PSScriptRoot -Parent
Set-Location $RepoRoot

$env:COUNTRIES = "Timor-Leste,Eswatini,Montenegro,Cyprus,Albania,Mauritius,Slovenia,Djibouti,Suriname,Gabon"
$env:VIZ_ALLOWED_COUNTRIES = $env:COUNTRIES
$env:UPLOAD = "1"
$env:PREFER_AZURE_BLOB = "1"

Write-Host "=== Countries: $($env:COUNTRIES)" -ForegroundColor Cyan

if ($FullRebuild) {
    Write-Host "=== Full pocket build" -ForegroundColor Yellow
    Remove-Item "Env:\SUMMARY_FROM_EXISTING" -ErrorAction SilentlyContinue
    python scripts/build_pockets_blob.py
} else {
    Write-Host "=== Rebuild summary/home from existing province_pop (SUMMARY_FROM_EXISTING=1)" -ForegroundColor Yellow
    $env:SUMMARY_FROM_EXISTING = "1"
    $env:SKIP_STANDARD_COPY = "1"
    python scripts/build_pockets_blob.py
}

if (-not $SkipPrecomputed) {
    Write-Host "=== build_precomputed_global.py" -ForegroundColor Yellow
    python scripts/build_precomputed_global.py
} else {
    Write-Host "=== Skipping precomputed" -ForegroundColor Gray
}

if (-not $SkipDeploy) {
    Write-Host "=== build_deployment_zip.ps1" -ForegroundColor Yellow
    & "$RepoRoot\build_deployment_zip.ps1"
    Write-Host "Next: az webapp deploy ... --src-path deployment.zip (or your deploy_now.ps1)" -ForegroundColor Cyan
} else {
    Write-Host "=== Skipping zip" -ForegroundColor Gray
}

Write-Host "=== Done." -ForegroundColor Green
