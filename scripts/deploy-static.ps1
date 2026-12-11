# Rebuild the hosted (static) copy and deploy it to Cloudflare as an assets-only Worker named "battery-thread".
#
#   powershell -ExecutionPolicy Bypass -File scripts\deploy-static.ps1
#
# Needs Neo4j running (the export saves the graph queries) and the cf CLI signed in (cf auth whoami).
# Physics runs are cached in build\physics-cache, so only the first build takes minutes.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$env:UV_LINK_MODE = 'copy'
uv run python -m battery_thread.export_static
if ($LASTEXITCODE) { throw 'Static export failed.' }
# cf names the Worker after the folder it runs in, so deploy from an empty folder called battery-thread.
$d = Join-Path $repo 'build\battery-thread'
New-Item -ItemType Directory -Force $d | Out-Null
Push-Location $d
try { cf deploy (Join-Path $repo 'build\site') } finally { Pop-Location }
