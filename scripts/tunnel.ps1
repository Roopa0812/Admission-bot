<#
Starts the free Cloudflare quick tunnel and (re)starts the app so it accepts the tunnel address.

    .\scripts\tunnel.ps1          start the tunnel and print your public address
    .\scripts\tunnel.ps1 -Stop    stop the tunnel (the app keeps running on localhost)

Run it in PowerShell. If Windows blocks the script, run it like this instead:
    powershell -ExecutionPolicy Bypass -File .\scripts\tunnel.ps1
#>
param([switch]$Stop)

# Work from the project folder (the one with docker-compose.yml), wherever the script is started from.
Set-Location (Split-Path -Parent $PSScriptRoot)

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Docker Desktop is not running. Start it, wait until it says 'Engine running', then run this again."
    exit 1
}

if ($Stop) {
    docker compose --profile tunnel rm -sf tunnel-quick
    Write-Host "Tunnel stopped. The app is still available on http://localhost:8000"
    exit 0
}

# SAFETY CHECK: never put a development-mode app on the internet. In dev mode the shared
# ADMIN_API_KEY from .env.example would give anyone full staff access.
$isProd = $false
if (Test-Path ".env") {
    $isProd = [bool](Select-String -Path ".env" -Pattern '^\s*APP_ENV\s*=\s*["'']?prod["'']?\s*$' -Quiet)
}
if (-not $isProd) {
    Write-Host "STOP: the app is not in production mode, so it must not be put on the internet."
    Write-Host "Open the file .env and set these two lines (then run this script again):"
    Write-Host "    APP_ENV=prod"
    Write-Host "    SECRET_KEY=<a long random text, see docs/DEPLOY.md step 2>"
    exit 1
}

Write-Host "Starting the tunnel (needs internet)..."
docker compose --profile tunnel up -d tunnel-quick
if ($LASTEXITCODE -ne 0) {
    Write-Host "Could not start the tunnel container. Check the messages above."
    exit 1
}

# cloudflared prints the random address in its log; wait for it (the 'api.' address is an error message).
$url = $null
for ($i = 0; $i -lt 30 -and -not $url; $i++) {
    Start-Sleep -Seconds 2
    $log = (docker compose --profile tunnel logs --no-color tunnel-quick) | Out-String
    $found = [regex]::Matches($log, 'https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com')
    if ($found.Count -gt 0) { $url = $found[$found.Count - 1].Value }
}
if (-not $url) {
    Write-Host "No tunnel address appeared after 60 seconds. Look at the log with:"
    Write-Host "    docker compose --profile tunnel logs tunnel-quick"
    exit 1
}
Write-Host "Tunnel address: $url"

# docker-compose.yml passes PUBLIC_BASE_URL to the app, so the chat iframe's calls are accepted.
$env:PUBLIC_BASE_URL = $url
Write-Host "Starting the app (the first time this builds the image and takes a few minutes)..."
docker compose up -d --build app
if ($LASTEXITCODE -ne 0) {
    Write-Host "docker compose could not start the app. Check the messages above."
    exit 1
}

Write-Host "Waiting for the public address to answer (new tunnels can need a few seconds)..."
$ok = $false
for ($i = 0; $i -lt 30 -and -not $ok; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "$url/health" -UseBasicParsing -TimeoutSec 5
        if ($r.StatusCode -eq 200) { $ok = $true }
    } catch {
        Start-Sleep -Seconds 3
    }
}

if ($ok) { Write-Host "READY." } else { Write-Host "Not answering yet. Wait a minute and open the address in your browser." }
Write-Host ""
Write-Host "Dashboard : $url/dashboard/"
Write-Host "Chat page : $url/chat?key=YOUR_SITE_KEY"
Write-Host "Widget tag: <script src=""$url/widget.js"" data-key=""YOUR_SITE_KEY"" defer></script>"
Write-Host ""
Write-Host "The address changes every time you start a new tunnel. Stop it with:  .\scripts\tunnel.ps1 -Stop"
