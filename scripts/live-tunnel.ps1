# Share the LIVE app (real physics solves, real Neo4j queries) through a temporary Cloudflare tunnel.
#
#   powershell -ExecutionPolicy Bypass -File scripts\live-tunnel.ps1
#
# Starts Neo4j (Docker) and the web app if they are not already running, then opens a "quick tunnel":
# Cloudflare gives a random https://<words>.trycloudflare.com address that forwards to this PC.
# The address works only while this window is open and changes every run. Ctrl+C stops the tunnel
# (the web app and Neo4j keep running). Anyone with the address can use the app, so share it only
# with people you mean to. The static hosted copy stays up regardless, as the backup.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$port = 8000

$cf = @("$repo\tools\cloudflared.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $cf) { $cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source }
if (-not $cf) { $cf = @("$env:ProgramFiles\cloudflared\cloudflared.exe", "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1 }
if (-not $cf) { throw 'cloudflared not found. Put cloudflared.exe in tools\ (github.com/cloudflare/cloudflared/releases) or install it with winget.' }

function Test-Port($p) { $c = New-Object Net.Sockets.TcpClient; try { $c.Connect('127.0.0.1', $p); $true } catch { $false } finally { $c.Close() } }

if (-not (Test-Port 7687)) {
    Write-Host 'Starting Neo4j (docker compose up -d)...'
    docker compose up -d | Out-Null
    $t = 0; while (-not (Test-Port 7687) -and $t -lt 90) { Start-Sleep 2; $t += 2 }
    if (-not (Test-Port 7687)) { Write-Warning 'Neo4j did not come up; the Trace page will show errors.' }
}

if (-not (Test-Port $port)) {
    Write-Host "Starting the web app on port $port in a new window..."
    Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$repo'; `$env:UV_LINK_MODE='copy'; uv run uvicorn battery_thread.app:app --port $port"
    $t = 0; while (-not (Test-Port $port) -and $t -lt 120) { Start-Sleep 2; $t += 2 }
    if (-not (Test-Port $port)) { throw "The web app did not start on port $port." }
}

$log = Join-Path $env:TEMP 'battery-thread-tunnel.log'
Remove-Item $log -ErrorAction SilentlyContinue
Write-Host 'Opening the tunnel...'
$proc = Start-Process $cf -ArgumentList 'tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$port" -RedirectStandardError $log -NoNewWindow -PassThru
try {
    $url = $null; $t = 0
    while (-not $url -and $t -lt 60 -and -not $proc.HasExited) {
        Start-Sleep 1; $t++
        if (Test-Path $log) { $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1; if ($m) { $url = $m.Matches[0].Value } }
    }
    if (-not $url) { Get-Content $log -Tail 20 -ErrorAction SilentlyContinue; throw 'No tunnel address appeared; see the log above.' }
    Set-Clipboard $url
    Write-Host ''
    Write-Host "  Live app:  $url" -ForegroundColor Green
    Write-Host '  (copied to the clipboard; it can take ~30 s before the address answers)'
    Write-Host '  Ctrl+C to close the tunnel.'
    Write-Host ''
    Wait-Process -Id $proc.Id
} finally {
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
}
