# NAS 직접 배포 — 배포 전용 DSM 계정으로 File Station API 를 불러 백업 → 업로드 → 해시 확인 (2026-12-07)
# Chrome DSM 화면·로그인 없이 명령 하나로 끝냄.
#
#   처음 한 번 (사용자가 직접 터미널에서):
#     .\dev\nas-deploy.ps1 -SetAccount        : 배포 계정 아이디·비밀번호를 물어 이 PC 에 암호화 저장
#                                               (Windows DPAPI — 이 PC 의 이 Windows 사용자만 풀 수 있음, 저장소·웹엔 없음)
#   확인:
#     .\dev\nas-deploy.ps1 -Test              : 로그인 → nara 폴더 목록 읽기 → 로그아웃
#   배포:
#     .\dev\nas-deploy.ps1 -First bizone.py,others.py -Nara app_api.py,history.py -Label lh-fix
#        -First : nara 아래 먼저 올릴 파일(다른 모듈이 import 하는 것). 올린 뒤 8초 쉬고 나머지
#        -Nara  : nara 아래 파일 (하위 폴더는 'dev/x.py' 처럼) → /web/blog/nara/...
#        -Blog  : blog 아래 파일(D:\projects\weblog, 예: index.html·wsgi.py) → /web/blog/...
#        -Site  : 홈페이지(D:\projects\web\bizone-home) 아래 파일 → /web/home/...
#        -Web   : 아무 로컬 파일(절대 경로) → /web 바로 아래 (휴대폰 시험용 APK 등)
#        -Label : 백업 폴더 이름 뒤에 붙는 말. 백업 = /bizone-data/backup/deploy-YYYYMMDD-HHMM-<Label>
#
# 비밀번호는 명령줄·URL·로그에 쓰지 않음 (로그인은 POST 본문, 세션 id 는 폼 칸).
param([switch]$SetAccount, [switch]$Test, [string[]]$First = @(), [string[]]$Nara = @(), [string[]]$Site = @(), [string[]]$Blog = @(),
      [string[]]$Web = @(), [string]$Label = 'files')
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# DSM 주소·계정은 저장소에 두지 않음 (GitHub 공개) — 이 PC 의 %LOCALAPPDATA%\wonpick 에만
$CONF_DIR = Join-Path $env:LOCALAPPDATA 'wonpick'
$CRED = Join-Path $CONF_DIR 'nas-deploy.cred.xml'
$ADDR = Join-Path $CONF_DIR 'nas-deploy.dsm.txt'
$NARA_DIR = Split-Path $PSScriptRoot -Parent
$SITE_DIR = 'D:\projects\web\bizone-home'
$CURL = Join-Path $env:SystemRoot 'System32\curl.exe'

if ($SetAccount) {
    New-Item -ItemType Directory -Force $CONF_DIR | Out-Null
    if (Test-Path $ADDR) { $url = (Get-Content $ADDR -Raw).Trim(); "DSM 주소: 저장된 것 사용" }
    else { $url = (Read-Host 'DSM 접속 주소 (예: https://내도메인:포트)').Trim().TrimEnd('/') }
    if ($url -notmatch '^https://') { throw 'https:// 로 시작하는 DSM 주소를 넣어 주세요' }
    $c = Get-Credential -UserName 'wonpick-deploy' -Message '원픽 NAS 배포 전용 계정 — 비밀번호만 넣어 주세요'
    if (-not $c) { throw '취소됨' }
    Set-Content -Path $ADDR -Value $url -Encoding UTF8
    $c | Export-Clixml $CRED
    "저장함: $CONF_DIR (비밀번호는 이 PC·이 Windows 사용자만 풀 수 있게 암호화)"
    "확인: .\dev\nas-deploy.ps1 -Test"
    return
}
if (-not (Test-Path $CRED) -or -not (Test-Path $ADDR)) { throw "배포 계정이 아직 없음 — 먼저 터미널에서 .\dev\nas-deploy.ps1 -SetAccount" }
$DSM = (Get-Content $ADDR -Raw).Trim() + '/webapi/entry.cgi'

function Invoke-Dsm([hashtable]$p) {
    $r = Invoke-RestMethod $DSM -Method Post -Body $p -TimeoutSec 60
    if (-not $r.success) { throw ("DSM 오류 {0} ({1}.{2})" -f $r.error.code, $p.api, $p.method) }
    $r.data
}
function ConvertTo-JsonArray([string[]]$a) { '[' + (($a | ForEach-Object { '"' + ($_ -replace '\\', '\\' -replace '"', '\"') + '"' }) -join ',') + ']' }

$cred = Import-Clixml $CRED
$login = Invoke-RestMethod $DSM -Method Post -TimeoutSec 60 -Body @{
    api = 'SYNO.API.Auth'; version = '6'; method = 'login'; session = 'FileStation'; format = 'sid'
    account = $cred.UserName; passwd = $cred.GetNetworkCredential().Password }
if (-not $login.success) {
    $why = @{ 400 = '아이디·비밀번호가 틀림'; 401 = '계정 사용 중지'; 402 = 'File Station 권한 없음'; 403 = '2단계 인증 켜져 있음(배포 계정은 끄기)';
              407 = '이 IP 차단됨'; 410 = '비밀번호를 바꿔야 함' }[[int]$login.error.code]
    throw "NAS 로그인 실패 (코드 $($login.error.code) $why)"
}
$SID = $login.data.sid
$cred = $null

try {
    if ($Test) {
        $d = Invoke-Dsm @{ api = 'SYNO.FileStation.List'; version = '2'; method = 'list'; folder_path = '/web/blog/nara'; limit = '5'; _sid = $SID }
        "로그인 성공 · /web/blog/nara 파일 $($d.total)개 읽힘 (예: $(($d.files | Select-Object -First 3 | ForEach-Object name) -join ', '))"
        $b = Invoke-Dsm @{ api = 'SYNO.FileStation.List'; version = '2'; method = 'list'; folder_path = '/bizone-data/backup'; limit = '1'; _sid = $SID }
        "백업 폴더 읽힘 (항목 $($b.total)개)"
        return
    }

    # 올릴 목록
    function New-Item2([string]$local, [string]$root, [string]$rel, [bool]$first) {
        $rel = $rel.Replace('\', '/')
        $sub = Split-Path $rel -Parent
        [pscustomobject]@{ Local = $local; Dir = ($root + $(if ($sub) { '/' + $sub.Replace('\', '/') } else { '' })); Name = (Split-Path $rel -Leaf); First = $first }
    }
    $plan = @()
    foreach ($f in $First) { $plan += New-Item2 (Join-Path $NARA_DIR $f) '/web/blog/nara' $f $true }
    foreach ($f in $Nara) { $plan += New-Item2 (Join-Path $NARA_DIR $f) '/web/blog/nara' $f $false }
    foreach ($f in $Blog) { $plan += New-Item2 (Join-Path (Split-Path $NARA_DIR -Parent) $f) '/web/blog' $f $false }
    foreach ($f in $Site) { $plan += New-Item2 (Join-Path $SITE_DIR $f) '/web/home' $f $false }
    foreach ($f in $Web) { $plan += New-Item2 $f '/web' (Split-Path $f -Leaf) $false }
    if (-not $plan) { throw '올릴 파일이 없음 (-First/-Nara/-Site/-Web)' }
    foreach ($p in $plan) { if (-not (Test-Path $p.Local -PathType Leaf)) { throw "로컬 파일 없음: $($p.Local)" } }

    # 1) 백업 — NAS 에 이미 있는 것만 복사
    $remote = @($plan | ForEach-Object { $_.Dir + '/' + $_.Name })
    $info = Invoke-Dsm @{ api = 'SYNO.FileStation.List'; version = '2'; method = 'getinfo'; path = (ConvertTo-JsonArray $remote); _sid = $SID }
    $exist = @($info.files | Where-Object { -not $_.code } | ForEach-Object path)
    $name = 'deploy-' + (Get-Date -Format 'yyyyMMdd-HHmm') + '-' + ($Label -replace '[^\w가-힣-]', '')
    if ($exist) {
        Invoke-Dsm @{ api = 'SYNO.FileStation.CreateFolder'; version = '2'; method = 'create'; folder_path = '["/bizone-data/backup"]';
                      name = (ConvertTo-JsonArray @($name)); _sid = $SID } | Out-Null
        $task = Invoke-Dsm @{ api = 'SYNO.FileStation.CopyMove'; version = '3'; method = 'start'; path = (ConvertTo-JsonArray $exist);
                              dest_folder_path = "/bizone-data/backup/$name"; overwrite = 'true'; remove_src = 'false'; _sid = $SID }
        for ($i = 0; $i -lt 60; $i++) {
            Start-Sleep -Milliseconds 500
            $s = Invoke-Dsm @{ api = 'SYNO.FileStation.CopyMove'; version = '3'; method = 'status'; taskid = $task.taskid; _sid = $SID }
            if ($s.finished) { break }
        }
        if (-not $s.finished) { throw '백업이 끝나지 않음 — 업로드 안 함' }
        $got = Invoke-Dsm @{ api = 'SYNO.FileStation.List'; version = '2'; method = 'list'; folder_path = "/bizone-data/backup/$name"; _sid = $SID }
        "백업: /bizone-data/backup/$name ($($got.total)개)"
        if ($got.total -lt ($exist | Select-Object -Unique).Count) { throw '백업 파일 수가 모자람 — 업로드 안 함' }
    } else { '백업: NAS 에 같은 파일이 없어 건너뜀 (모두 새 파일)' }

    # 2) 업로드 (먼저 올릴 모듈 → 8초 → 나머지) + 3) 내려받아 SHA-256 비교
    $tmp = Join-Path $env:TEMP ('nas-deploy-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $tmp | Out-Null
    $script:bad = 0
    function Send-One($p) {
        $out = & $CURL -s -S --max-time 600 -X POST "$DSM" --form-string 'api=SYNO.FileStation.Upload' --form-string 'version=2' `
            --form-string 'method=upload' --form-string "path=$($p.Dir)" --form-string 'create_parents=true' --form-string 'overwrite=true' `
            -b "id=$SID" -F "file=@$($p.Local);filename=$($p.Name)"
        $r = $out | ConvertFrom-Json
        if (-not $r.success) { throw "업로드 실패: $($p.Dir)/$($p.Name) (코드 $($r.error.code))" }
        $dl = Join-Path $tmp $p.Name
        Invoke-WebRequest $DSM -Method Post -OutFile $dl -TimeoutSec 600 -Body @{
            api = 'SYNO.FileStation.Download'; version = '2'; method = 'download'; mode = 'download'; path = "$($p.Dir)/$($p.Name)"; _sid = $SID }
        $same = (Get-FileHash $dl).Hash -eq (Get-FileHash $p.Local).Hash
        Remove-Item -Force $dl
        "{0}  {1}/{2}" -f ($(if ($same) { '올림·같음' } else { '!! 다름' })), $p.Dir, $p.Name
        if (-not $same) { $script:bad++ }
    }
    $firsts = @($plan | Where-Object { $_.First })
    foreach ($p in $firsts) { Send-One $p }
    if ($firsts.Count) { Start-Sleep -Seconds 8 }       # 서버가 새 모듈을 읽을 시간
    foreach ($p in @($plan | Where-Object { -not $_.First })) { Send-One $p }
    Remove-Item -Recurse -Force $tmp
    if ($script:bad) { throw "NAS 파일이 로컬과 다름 $($script:bad) 개 — 백업 /bizone-data/backup/$name 에서 되돌리기 검토" }
    "완료 · 백업 $name"
} finally {
    try { Invoke-RestMethod $DSM -Method Post -Body @{ api = 'SYNO.API.Auth'; version = '6'; method = 'logout'; session = 'FileStation'; _sid = $SID } | Out-Null } catch {}
}
