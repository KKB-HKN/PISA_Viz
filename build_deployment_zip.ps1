# Build deployment.zip for Azure (Oryx + gunicorn). Run from repo root (viz-app-lean).
# Preserves folder layout: vizdash/, assets/, wsgi.py, startup.sh, etc.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$out = Join-Path $root 'deployment.zip'
$stage = Join-Path ([System.IO.Path]::GetTempPath()) ('viz_deploy_' + [guid]::NewGuid().ToString('n'))
try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    # Python package + entrypoints
    Copy-Item -LiteralPath (Join-Path $root 'vizdash') -Destination (Join-Path $stage 'vizdash') -Recurse -Force
    foreach ($f in @('wsgi.py', 'requirements.txt', 'runtime.txt', 'startup.sh', 'Procfile')) {
        $p = Join-Path $root $f
        if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $stage -Force }
    }
    # Static assets (Dash + images)
    $assetsSrc = Join-Path $root 'assets'
    if (Test-Path -LiteralPath $assetsSrc) {
        Copy-Item -LiteralPath $assetsSrc -Destination (Join-Path $stage 'assets') -Recurse -Force
    }
    if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Force }
    Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $out -Force
    Write-Host "OK: $out" -ForegroundColor Green
    Get-Item $out | Format-List Name, Length, LastWriteTime
}
finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
