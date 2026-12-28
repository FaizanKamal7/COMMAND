# Deploys the code in this folder to the server. Run it from Windows:
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1
# Add -Check to only build and list the package, without touching the server.
# The server's .env and data (database, photos, videos) are never uploaded or changed.
param(
    [string]$Vm = "stilvan-bots",
    [string]$Project = "stilvan-bots",
    [string]$Zone = "us-central1-a",
    [switch]$Check
)
$ErrorActionPreference = "Stop"
$items = "app", "workspaces", "requirements.txt", "Dockerfile", "docker-compose.yml", ".dockerignore"

$server = @'
set -Eeuo pipefail
APP=/opt/stilvan
ITEMS="app workspaces requirements.txt Dockerfile docker-compose.yml .dockerignore"
PACKAGE=/tmp/stilvan-deploy.tgz
BACKUP=/opt/stilvan-backup/$(date +%Y%m%d-%H%M%S)
cd "$APP"

if docker exec stilvan-app-1 true 2>/dev/null; then
  ACTIVE=$(docker exec -i stilvan-app-1 python - <<'EOF'
import glob, sqlite3
n = 0
for f in glob.glob("/srv/data/*.db"):
    c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone():
        n += c.execute("SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0]
print(n)
EOF
)
  if [ "$ACTIVE" != "0" ]; then
    echo "STOPPED: $ACTIVE run(s) are being worked on. Wait until they finish, then deploy again."
    exit 1
  fi
fi

NEW=$(mktemp -d)
tar -xzf "$PACKAGE" -C "$NEW"
for i in $ITEMS; do [ -e "$NEW/$i" ] || { echo "STOPPED: $i is missing from the package."; exit 1; }; done

mkdir -p "$BACKUP"
for i in $ITEMS; do cp -a "$i" "$BACKUP/"; done
docker tag stilvan-app:latest stilvan-app:previous

restore() {
  trap - ERR
  echo "FAILED. Putting the old version back..."
  for i in $ITEMS; do rm -rf "./$i"; cp -a "$BACKUP/$i" "./$i"; done
  docker tag stilvan-app:previous stilvan-app:latest
  docker compose up -d --no-deps --no-build app
  echo "The old version is back. The new code was not deployed."
  exit 1
}
trap restore ERR

echo "Installing the new code..."
for i in $ITEMS; do rm -rf "./$i"; cp -r "$NEW/$i" "./$i"; chown -R root:root "./$i"; chmod -R u=rwX,go=rX "./$i"; done
date +%s > app/DEPLOYED  # shown at the top of the website as "Last updated"
chmod 644 app/DEPLOYED
echo "Building..."
docker compose build app
docker compose up -d --no-deps app

echo "Checking..."
OK=
for n in $(seq 30); do
  if docker exec stilvan-app-1 python -c 'import urllib.request as u; u.urlopen("http://127.0.0.1:8000/health", timeout=3)' 2>/dev/null; then OK=1; break; fi
  sleep 1
done
if [ -z "$OK" ]; then docker logs --tail 30 stilvan-app-1 || true; restore; fi
trap - ERR

rm -rf "$NEW" "$PACKAGE"
docker exec stilvan-app-1 python -c 'from app import config; print("Texts are written by:", config.text_model() or "demo mode")' || true
echo "Backup of the old code: $BACKUP"
echo "DEPLOYED"
'@ -replace "`r", ""

$gcloud = (Get-Command gcloud.cmd -ErrorAction SilentlyContinue).Source
if (-not $gcloud) { $gcloud = "C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd" }
$target = "--project=$Project", "--zone=$Zone", "--quiet"
$temp = Join-Path $env:TEMP "stilvan-deploy"
New-Item -ItemType Directory -Force $temp | Out-Null
$package = Join-Path $temp "stilvan-deploy.tgz"

Write-Host "Packing..."
& "$env:SystemRoot\System32\tar.exe" -czf $package --exclude "__pycache__" -C $PSScriptRoot $items
if ($LASTEXITCODE -ne 0) { throw "The package could not be made." }
[IO.File]::WriteAllText((Join-Path $temp "stilvan-deploy.sh"), $server)
if ($Check) {
    & "$env:SystemRoot\System32\tar.exe" -tzf $package
    Write-Host "Check only: nothing was uploaded."
    exit 0
}

Write-Host "Uploading to $Vm..."
Push-Location $temp
try { & $gcloud compute scp stilvan-deploy.tgz stilvan-deploy.sh "${Vm}:/tmp/" $target } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { Write-Host "Upload failed. Nothing was changed on the server." -ForegroundColor Red; exit 1 }

& $gcloud compute ssh $Vm $target --command="sudo bash /tmp/stilvan-deploy.sh"
if ($LASTEXITCODE -ne 0) { Write-Host "Not deployed. The reason is above." -ForegroundColor Red; exit 1 }
Write-Host "Done." -ForegroundColor Green
