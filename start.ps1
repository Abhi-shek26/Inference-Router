$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path web/dist/app.js)) {
    Push-Location web
    try {
        npm.cmd install
        if ($LASTEXITCODE) { throw 'npm install failed' }
        npm.cmd run build
        if ($LASTEXITCODE) { throw 'Console build failed' }
    } finally { Pop-Location }
}
if (!$env:ADMIN_KEY) {
    $env:ADMIN_KEY = python -c "import secrets; print(secrets.token_urlsafe(32))"
    Write-Host "Operator key for this session: $env:ADMIN_KEY"
}
Write-Host 'Open http://127.0.0.1:8000'
python -m uvicorn gateway.main:app --host 127.0.0.1 --port 8000
