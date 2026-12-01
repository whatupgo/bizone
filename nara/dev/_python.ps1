# 공통: 로컬 Python 3.9 찾기 (NAS Web Station 과 같은 3.9 계열)
$py = $env:NARA_PYTHON
if (-not $py) { $py = Join-Path $env:LOCALAPPDATA 'Programs\python39\python.exe' }
if (-not (Test-Path $py)) {
    Write-Error "Python 을 찾지 못했습니다: $py  (NARA_PYTHON 환경변수로 경로 지정 가능)"
    exit 1
}
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'   # __pycache__ 를 만들지 않음 (NAS에 섞여 올라가지 않게)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$git = $env:NARA_GIT
if (-not $git) { $git = Join-Path $env:LOCALAPPDATA 'Programs\mingit\cmd\git.exe' }
if (-not (Test-Path $git)) { $git = (Get-Command git -ErrorAction SilentlyContinue).Source }
$DEV  = $PSScriptRoot
$NARA = Split-Path $DEV -Parent
$BLOG = Split-Path $NARA -Parent
