# 로컬 개발 서버 실행:  .\dev\run.ps1  [-Port 8770]  →  http://127.0.0.1:8770/nara/
param([int]$Port = 8770)
. "$PSScriptRoot\_python.ps1"
if (-not (Test-Path (Join-Path $DEV 'data\users.json'))) { & $py (Join-Path $DEV 'seed.py') }
& $py (Join-Path $DEV 'serve.py') --port $Port
