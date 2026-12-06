# NAS 배포 도우미 (DSM File Station 으로 직접 업로드하는 방식)
#
#   .\dev\deploy.ps1          : 지난 배포 이후 바뀐 파일과 NAS 업로드 위치를 보여 줌 (테스트 먼저 실행)
#   .\dev\deploy.ps1 -Mark    : File Station 업로드를 마친 뒤 실행 → 지금 상태를 '배포됨'으로 기록
#   .\dev\deploy.ps1 -Check   : 운영 사이트가 살아 있고 화면 파일(html)이 로컬과 같은지 확인
#
# 올리는 파일은 코드·화면뿐. nara/data(계정·인증키·세션), nara/dev, __pycache__ 는 절대 올리지 않는다.
param([switch]$Mark, [switch]$Check, [switch]$SkipTests)
. "$PSScriptRoot\_python.ps1"
$SITE = 'https://blog.wonpick.dscloud.biz'
$STATE = Join-Path $DEV '.deployed.json'

function Get-DeployFiles {
    $list = @()
    $list += Get-ChildItem $NARA -File | Where-Object { $_.Extension -in '.py', '.html', '.js', '.css' }
    $list += Get-ChildItem $BLOG -File | Where-Object { $_.Extension -in '.py', '.html', '.js', '.css' }
    foreach ($f in $list) {
        $rel = $f.FullName.Substring($BLOG.Length + 1) -replace '\\', '/'
        [pscustomobject]@{ Rel = $rel; Full = $f.FullName; Hash = (Get-FileHash $f.FullName -Algorithm SHA256).Hash }
    }
}

if ($Check) {
    $ProgressPreference = 'SilentlyContinue'
    $h = Invoke-RestMethod "$SITE/nara/healthz" -TimeoutSec 20
    "healthz: ok=$($h.ok) python=$($h.python) writable=$($h.writable) needSetup=$($h.needSetup)"
    # admin.html 은 관리자 로그인 때만 /nara/admin 으로 나가서 밖에서 비교 불가 → 제외
    foreach ($f in Get-DeployFiles | Where-Object { $_.Rel -like '*.html' -and $_.Rel -ne 'nara/admin.html' }) {
        $url = "$SITE/" + ($f.Rel -replace '^nara/index\.html$', 'nara/index.html')
        try {
            $r = Invoke-WebRequest -UseBasicParsing $url -TimeoutSec 20
            $live = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($r.RawContentStream.ToArray())) -replace '-', ''
            "{0,-22} {1}" -f $f.Rel, $(if ($live -eq $f.Hash) { '같음' } else { '다름 ← 업로드 필요(또는 브라우저/서버 캐시)' })
        } catch { "{0,-22} 확인 실패: {1}" -f $f.Rel, $_.Exception.Message }
    }
    '(.py 파일은 웹으로 받을 수 없어 비교하지 못함 — 업로드 후 화면 동작으로 확인)'
    exit 0
}

$files = @(Get-DeployFiles)
if ($Mark) {
    $obj = [ordered]@{ deployedAt = (Get-Date).ToString('s'); files = [ordered]@{} }
    foreach ($f in $files) { $obj.files[$f.Rel] = $f.Hash }
    $obj | ConvertTo-Json -Depth 3 | Set-Content $STATE -Encoding UTF8
    "배포 상태 기록함 ($($files.Count)개 파일) → $STATE"
    if ($git) {
        $tag = 'deploy-' + (Get-Date).ToString('yyyyMMdd-HHmm')
        & $git -C $BLOG add -- 'nara/dev/.deployed.json' | Out-Null
        & $git -C $BLOG commit -q -m "배포 기록 $tag" -- 'nara/dev/.deployed.json' 2>$null | Out-Null
        & $git -C $BLOG tag $tag
        "git 태그 $tag (NAS에 올라간 상태)  — 이후 변경 보기: git diff $tag"
    }
    exit 0
}

if (-not $SkipTests) {
    & (Join-Path $DEV 'test.ps1') *> $null
    if ($LASTEXITCODE -ne 0) { Write-Host '자동 테스트 실패 — 배포하지 마세요. (.\dev\test.ps1 로 내용 확인)' -ForegroundColor Red; exit 1 }
    Write-Host '자동 테스트 통과' -ForegroundColor Green
}
if ($git) {
    $dirty = & $git -C $BLOG status --porcelain
    if ($dirty) { Write-Host "커밋 안 된 변경이 있습니다 — 배포 전에 커밋하세요:`n$($dirty -join "`n")" -ForegroundColor Yellow }
}
$prev = @{}
if (Test-Path $STATE) {
    $s = Get-Content $STATE -Raw -Encoding UTF8 | ConvertFrom-Json
    $s.files.PSObject.Properties | ForEach-Object { $prev[$_.Name] = $_.Value }
    "지난 배포 기록: $($s.deployedAt)"
} else { '배포 기록 없음 — 전체 파일을 변경으로 표시합니다.' }
$changed = $files | Where-Object { $prev[$_.Rel] -ne $_.Hash }
if (-not $changed) { '바뀐 파일 없음.'; exit 0 }
''
'File Station 에서 아래 파일을 업로드(덮어쓰기)하세요:'
foreach ($c in $changed) {
    $dir = 'web/blog/' + (Split-Path ($c.Rel -replace '/', '\') -Parent) -replace '\\', '/'
    "  {0,-22} →  {1}" -f $c.Rel, ($dir.TrimEnd('/') + '/')
}
''
if ($changed | Where-Object { $_.Rel -like '*.py' }) {
    '※ .py 를 바꿨으면 업로드 후 Web Station → 웹 서비스(또는 가상 호스트)를 다시 저장/재시작해야 반영됩니다.'
}
'업로드가 끝나면:  .\dev\deploy.ps1 -Check   그다음   .\dev\deploy.ps1 -Mark'
