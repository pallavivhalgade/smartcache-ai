param([switch]$Live)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$python = Join-Path (Get-Location) '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Create .venv and install requirements-dev.txt first; see README.' }
docker info --format '{{.ServerVersion}}'
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop and wait for its engine, then run this command again.' }
function Read-LocalSecret($Prompt) {
    return [System.Net.NetworkCredential]::new('', (Read-Host $Prompt -AsSecureString)).Password
}
if (-not $env:DB_PASSWORD) { $env:DB_PASSWORD = Read-LocalSecret 'Local PostgreSQL administrator password (keep it for future runs)' }
if (-not $env:RUNTIME_DB_PASSWORD) { $env:RUNTIME_DB_PASSWORD = Read-LocalSecret 'Runtime database password (at least 32 characters)' }
if (-not $env:SMARTCACHE_API_KEY) { $env:SMARTCACHE_API_KEY = Read-LocalSecret 'SmartCache service key (at least 32 characters; also use this in the local browser)' }
if ($env:RUNTIME_DB_PASSWORD.Length -lt 32 -or $env:SMARTCACHE_API_KEY.Length -lt 32) { throw 'Runtime password and service key must each have at least 32 characters.' }
if (-not $env:DB_HOST) { $env:DB_HOST = '127.0.0.1' }
if (-not $env:DB_PORT) { $env:DB_PORT = '5433' }
if (-not $env:DB_NAME) { $env:DB_NAME = 'smartcache' }
if (-not $env:DB_USER) { $env:DB_USER = 'smartcache' }
if (-not $env:RUNTIME_DB_USER) { $env:RUNTIME_DB_USER = 'smartcache_app' }
if (-not $env:CACHE_TENANT_ID) { $env:CACHE_TENANT_ID = '00000000-0000-4000-8000-000000000001' }
$env:TEST_DB_PASSWORD = [guid]::NewGuid().ToString('N')
docker compose up -d --wait postgres
if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL did not become ready. Check Docker and the saved administrator password.' }
& $python -m app.manage bootstrap
if ($LASTEXITCODE -ne 0) { throw 'Database provisioning failed. Credentials were withheld.' }
# Child Python processes receive only the restricted runtime credentials.
$adminUser = $env:DB_USER
$adminPassword = $env:DB_PASSWORD
try {
    $env:DB_USER = $env:RUNTIME_DB_USER
    $env:DB_PASSWORD = $env:RUNTIME_DB_PASSWORD
    & $python -m app.manage check
    if ($LASTEXITCODE -ne 0) { throw 'Runtime security verification failed.' }
    if ($Live) {
        if ($env:LLM_PROVIDER -eq 'groq') {
            if (-not $env:GROQ_API_KEY -or -not $env:GROQ_MODEL) { throw 'Set GROQ_API_KEY and GROQ_MODEL privately before using -Live with Groq.' }
        } elseif (-not $env:OPENAI_API_KEY -or -not $env:OPENAI_MODEL) { throw 'Set OPENAI_API_KEY and OPENAI_MODEL privately before using -Live.' }
        $env:APP_MODE = 'live'
        Write-Host 'LIVE mode: questions may incur provider charges.'
    } else {
        $env:APP_MODE = 'demo'
        Write-Host 'OFFLINE DEMO: fictional responses; no provider API calls.'
    }
    $env:RUNTIME_DB_PASSWORD = $null
    $env:TEST_DB_PASSWORD = $null
    Write-Host 'Open http://127.0.0.1:8000 . Press Ctrl+C here to stop the application.'
    & $python -m app.main
} finally {
    $env:DB_USER = $adminUser
    $env:DB_PASSWORD = $adminPassword
}
