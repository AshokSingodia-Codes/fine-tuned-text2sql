$ErrorActionPreference = "Stop"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Error "Docker is required for production deployment. Install Docker Desktop and retry."
    exit 1
}

if (Test-Path ".env") {
    Write-Host "[INFO] .env already exists; leaving existing secrets untouched."
    exit 0
}

if (-not (Test-Path ".env.prod.example")) {
    Write-Error "Missing .env.prod.example template."
    exit 1
}

$py = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
$queryKey = & $py -c "import secrets; print(secrets.token_hex(24))"
$adminKey = & $py -c "import secrets; print(secrets.token_hex(24))"
$encKey = & $py -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"

$content = Get-Content ".env.prod.example" -Raw
$content = $content.Replace("REPLACE_WITH_BOOTSTRAP_GENERATED_QUERY_KEY", $queryKey.Trim())
$content = $content.Replace("REPLACE_WITH_BOOTSTRAP_GENERATED_ADMIN_KEY", $adminKey.Trim())
$content = $content.Replace("REPLACE_WITH_BOOTSTRAP_GENERATED_ENC_KEY", $encKey.Trim())
Set-Content -Path ".env" -Value $content -Encoding UTF8

Write-Host "[OK] Created .env from .env.prod.example with freshly generated keys."
Write-Host "     Save these keys now (they will not be printed again):"
Write-Host "     API_KEY=$queryKey"
Write-Host "     ADMIN_API_KEY=$adminKey"
Write-Host "     CONNECTION_ENC_KEY=$encKey"
Write-Host ""
Write-Host "Next step: docker compose -f docker-compose.prod.yml up -d --build"
