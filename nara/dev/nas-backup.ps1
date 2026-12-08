# 원픽 NAS 데이터 → 이 PC 로 매일 백업 (2026-12-08)
# NAS 한 대에만 있던 회원 DB·수집 원본을 다른 기기(이 PC 디스크)에도 둔다. 디스크 고장·랜섬웨어·실수 삭제 대비.
# 계정은 nas-deploy.ps1 과 같은 배포 전용 계정(이 PC 에 DPAPI 암호화 저장)을 씀 — 비밀번호는 여기 없음.
#
#   .\dev\nas-backup.ps1            : 지금 한 번 (/bizone-data/nara·bizone → D:\wonpick-backup\YYYYMMDD-*.zip)
#   .\dev\nas-backup.ps1 -Size      : 받을 크기만 확인
#   .\dev\nas-backup.ps1 -Install   : Windows 작업 스케줄러 '원픽 NAS 백업' 등록 (매일 21:30, 놓치면 PC 켤 때)
#   .\dev\nas-backup.ps1 -Uninstall
#   -Dest 폴더 (기본 D:\wonpick-backup)  -Keep 보관 일 수 (기본 14)
# 결과는 Dest\backup.log. 실패하면 텔레그램(blogbot/notify, 토큰 = naver_blog\token.txt)으로 알림.
param([switch]$Size, [switch]$Install, [switch]$Uninstall, [string]$Dest = 'D:\wonpick-backup', [int]$Keep = 14)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$TASK = '원픽 NAS 백업'
$FOLDERS = @('/bizone-data/nara', '/bizone-data/bizone')     # 운영 데이터(NARA_DATA)·회원 폴더(NARA_PRESETS, bizone.db)

if ($Install) {
    $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ("-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"{0}`" -Dest `"{1}`" -Keep {2}" -f $PSCommandPath, $Dest, $Keep)
    $trg = New-ScheduledTaskTrigger -Daily -At '21:30'
    $set = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $TASK -Action $act -Trigger $trg -Settings $set -Force | Out-Null
    "등록함: '$TASK' 매일 21:30 (PC 가 꺼져 있었으면 켤 때) → $Dest"
    return
}
if ($Uninstall) { Unregister-ScheduledTask -TaskName $TASK -Confirm:$false; "해제함: $TASK"; return }

$CONF_DIR = Join-Path $env:LOCALAPPDATA 'wonpick'
$CRED = Join-Path $CONF_DIR 'nas-deploy.cred.xml'
$ADDR = Join-Path $CONF_DIR 'nas-deploy.dsm.txt'
if (-not (Test-Path $CRED) -or -not (Test-Path $ADDR)) { throw '배포 계정이 아직 없음 — 먼저 .\dev\nas-deploy.ps1 -SetAccount' }
$DSM = (Get-Content $ADDR -Raw).Trim() + '/webapi/entry.cgi'
New-Item -ItemType Directory -Force $Dest | Out-Null
$LOG = Join-Path $Dest 'backup.log'
function Write-Log([string]$s) { $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $s; Add-Content -Path $LOG -Value $line -Encoding UTF8; $line }
function Send-Alert([string]$text) {
    try {
        $tok = Join-Path (Split-Path $PSScriptRoot -Parent) 'dev\naver_blog\token.txt'
        if (-not (Test-Path $tok)) { $tok = Join-Path $PSScriptRoot 'naver_blog\token.txt' }
        $h = @{ Authorization = 'Bearer ' + (Get-Content $tok -Raw).Trim(); 'X-Requested-With' = 'nara' }
        $body = [Text.Encoding]::UTF8.GetBytes((@{ text = $text } | ConvertTo-Json -Compress))
        Invoke-RestMethod 'https://blog.wonpick.kr/nara/api/blogbot/notify' -Method Post -Headers $h -Body $body -ContentType 'application/json; charset=utf-8' -TimeoutSec 30 | Out-Null
    } catch {}
}
function Invoke-Dsm([hashtable]$p) {
    $r = Invoke-RestMethod $DSM -Method Post -Body $p -TimeoutSec 120
    if (-not $r.success) { throw ("DSM 오류 {0} ({1}.{2})" -f $r.error.code, $p.api, $p.method) }
    $r.data
}

$cred = Import-Clixml $CRED
$login = Invoke-RestMethod $DSM -Method Post -TimeoutSec 60 -Body @{
    api = 'SYNO.API.Auth'; version = '6'; method = 'login'; session = 'FileStation'; format = 'sid'
    account = $cred.UserName; passwd = $cred.GetNetworkCredential().Password }
$cred = $null
if (-not $login.success) { $m = "NAS 로그인 실패 (코드 $($login.error.code))"; Write-Log $m; Send-Alert "⚠️ PC 백업 실패: $m"; exit 1 }
$SID = $login.data.sid
$fail = $null
try {
    if ($Size) {
        foreach ($f in $FOLDERS) {
            $t = Invoke-Dsm @{ api = 'SYNO.FileStation.DirSize'; version = '2'; method = 'start'; path = "[`"$f`"]"; _sid = $SID }
            do { Start-Sleep -Milliseconds 700; $s = Invoke-Dsm @{ api = 'SYNO.FileStation.DirSize'; version = '2'; method = 'status'; taskid = ('"' + $t.taskid + '"'); _sid = $SID } } until ($s.finished)
            '{0}: {1:N1} MB · 파일 {2}개' -f $f, ($s.total_size / 1MB), $s.num_file
        }
        return
    }
    $day = Get-Date -Format 'yyyyMMdd'
    $made = @()
    foreach ($f in $FOLDERS) {
        $name = Split-Path $f -Leaf
        $zip = Join-Path $Dest "$day-$name.zip"
        $part = "$zip.part"
        # 폴더를 내려받으면 DSM 이 zip 으로 묶어 줌
        Invoke-WebRequest $DSM -Method Post -OutFile $part -TimeoutSec 3600 -Body @{
            api = 'SYNO.FileStation.Download'; version = '2'; method = 'download'; mode = 'download'; path = "[`"$f`"]"; _sid = $SID }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        try { $z = [IO.Compression.ZipFile]::OpenRead($part); $n = $z.Entries.Count; $z.Dispose() }
        catch { throw "$name 백업 파일이 zip 이 아님 (DSM 오류 응답일 수 있음)" }
        if ($n -lt 3) { throw "$name 백업 파일 수가 너무 적음 ($n)" }
        Move-Item -Force $part $zip
        $made += '{0} {1:N1}MB·{2}개' -f $name, ((Get-Item $zip).Length / 1MB), $n
    }
    # 보관 기간 지난 것 정리 (이 스크립트가 만든 이름만)
    Get-ChildItem $Dest -File | Where-Object { $_.Name -match '^\d{8}-(nara|bizone)\.zip(\.part)?$' -and $_.LastWriteTime -lt (Get-Date).AddDays(-$Keep) } | Remove-Item -Force
    Write-Log ('완료 · ' + ($made -join ' · '))
} catch {
    $fail = $_.Exception.Message
    Write-Log "실패 · $fail"
    Get-ChildItem $Dest -Filter '*.part' -File | Remove-Item -Force -ErrorAction SilentlyContinue
} finally {
    try { Invoke-RestMethod $DSM -Method Post -Body @{ api = 'SYNO.API.Auth'; version = '6'; method = 'logout'; session = 'FileStation'; _sid = $SID } | Out-Null } catch {}
}
if ($fail) { Send-Alert "⚠️ PC 백업(NAS → 이 PC) 실패: $fail"; exit 1 }
