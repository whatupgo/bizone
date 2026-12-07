# 블로그 임시저장 자동 실행 — Windows 작업 스케줄러가 'PC 로그인할 때' 실행 (2026-12-05)
#
#   post.ps1 을 그대로 돌리고 결과를 텔레그램으로 알림 (서버 api/blogbot/notify, 토큰 = token.txt)
#   - 새로 임시저장한 글이 있을 때 → "임시저장 N개, 하나씩 발행해 주세요"
#   - 로그인 필요(2) · 쓰던 글 있음(3) · 실패(1) → 해야 할 일 알림 (같은 문제는 하루 한 번만)
#   - 새 글이 없으면 조용히 끝 (발행 확인·기록만 함)
#   기록: auto.log (최근 300줄)
#   등록: .\auto.ps1 -Install   /  해제: .\auto.ps1 -Uninstall   /  지금 한 번: .\auto.ps1
param([switch]$Install, [switch]$Uninstall, [int]$DelaySec = 0, [string]$Steps = "blog,shorts,cards,showcase,upload", [switch]$Force, [string]$Api = "https://blog.wonpick.dscloud.biz/nara/api")

$here = $PSScriptRoot
$taskName = "Bizone 블로그 임시저장"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding($false)

if ($Install) {
    $ps = Join-Path $env:WINDIR "System32\WindowsPowerShell\v1.0\powershell.exe"
    $act = New-ScheduledTaskAction -Execute $ps -WorkingDirectory $here `
        -Argument ("-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File `"{0}`" -DelaySec 90" -f (Join-Path $here "auto.ps1"))
    $trg = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 90) -MultipleInstances IgnoreNew
    $pri = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $act -Trigger $trg -Settings $set -Principal $pri `
        -Description "PC 로그인 때 이번 주 Bizone 주간 글을 네이버 블로그에 임시저장(발행은 사람이) — $here\auto.ps1" -Force | Out-Null
    Write-Host "작업 스케줄러에 '$taskName' 등록 (PC 로그인 때마다, 90초 뒤 실행)"
    exit 0
}
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "'$taskName' 해제"
    exit 0
}

$log = Join-Path $here "auto.log"
function Write-Log([string]$s) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $s
    Write-Host $line
    $old = @(); if (Test-Path $log) { $old = @([IO.File]::ReadAllLines($log, $utf8)) }
    [IO.File]::WriteAllLines($log, [string[]](@($old + ($line -split "`r?`n")) | Select-Object -Last 300), $utf8)
}
$tokFile = Join-Path $here "token.txt"

function Invoke-Step([string]$file, [string[]]$extra = @()) {
    # 하위 스크립트를 실행하고 출력은 파일로 받음 (2026-12-07) — 파이프(| Out-String)로 받으면 하위에서 새로 띄운
    # playwright 데몬(naver 브라우저)이 출력 통로를 물려받아 영원히 안 닫혀 auto.ps1 이 멈췄음(12-07 08:09 실제 발생, 쇼츠까지 못 감)
    $tmp = Join-Path $here ("_step_" + [IO.Path]::GetFileNameWithoutExtension($file) + ".txt")
    $argLine = ('/d /c powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{0}" {1} > "{2}" 2>&1' -f $file, ($extra -join " "), $tmp)
    # Start-Process -Wait 는 자손 프로세스(데몬)까지 기다려서 안 씀 → 그 프로세스만 기다림
    $si = New-Object Diagnostics.ProcessStartInfo "cmd.exe", $argLine
    $si.UseShellExecute = $false; $si.CreateNoWindow = $true
    $p = [Diagnostics.Process]::Start($si); $p.WaitForExit()
    $text = if (Test-Path $tmp) { [IO.File]::ReadAllText($tmp, [Text.Encoding]::UTF8) } else { "" }
    return @{ code = $p.ExitCode; out = $text }
}
function Send-Note([string]$text, [string]$key) {
    # 같은 문제(key)는 하루 한 번만 — 로그인할 때마다 같은 알림이 쌓이지 않게
    $stamp = Join-Path $here "_auto_notified.txt"
    $today = Get-Date -Format "yyyy-MM-dd"
    if ($key -and (Test-Path $stamp) -and ((Get-Content $stamp -Raw).Trim() -eq "$today $key")) { Write-Log "알림 생략(오늘 이미 보냄): $key"; return }
    try {
        $h = @{ Authorization = "Bearer " + (Get-Content $tokFile -Raw).Trim(); "X-Requested-With" = "nara" }
        $body = [Text.Encoding]::UTF8.GetBytes((@{ text = $text } | ConvertTo-Json -Compress))
        $r = Invoke-RestMethod "$Api/blogbot/notify" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 20
        Write-Log ("텔레그램 알림 " + $(if ($r.sent) { "보냄" } else { "안 됨(텔레그램 미연결)" }))
        if ($key) { [IO.File]::WriteAllText($stamp, "$today $key", $utf8) }
    } catch { Write-Log "텔레그램 알림 실패: $($_.Exception.Message)" }
}

function Send-Status([string]$step, [bool]$ok, [int]$code, [string]$msg, [hashtable]$more = @{}) {
    # 단계 결과를 서버 '📣 홍보 현황'으로 (실패해도 자동 실행은 계속)
    try {
        $h = @{ Authorization = "Bearer " + (Get-Content $tokFile -Raw).Trim(); "X-Requested-With" = "nara" }
        $o = @{ step = $step; ok = $ok; code = $code; msg = (($msg.Trim() -split "`r?`n") | Select-Object -Last 6) -join "`n" }
        foreach ($k in $more.Keys) { $o[$k] = $more[$k] }
        $body = [Text.Encoding]::UTF8.GetBytes(($o | ConvertTo-Json -Compress -Depth 4))
        Invoke-RestMethod "$Api/blogbot/status" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 20 | Out-Null
    } catch { Write-Log "상태 보고 실패: $($_.Exception.Message)" }
}
function Get-Drafts {
    $f = Join-Path $here "_drafts.json"
    if (-not (Test-Path $f)) { return @() }
    try { return @(Get-Content $f -Raw -Encoding UTF8 | ConvertFrom-Json | ForEach-Object { "$($_.week)/$($_.slug)" }) } catch { return @() }
}
function Get-LatestWeek([string]$dir) {
    if (-not (Test-Path $dir)) { return "" }
    $d = Get-ChildItem $dir -Directory | Where-Object { $_.Name -match '^\d{8}$' } | Sort-Object Name -Descending | Select-Object -First 1
    if ($d) { return $d.Name } else { return "" }
}
function Show-NaverWindow {
    # 로그인이 풀렸을 때 숨어 있는 네이버 창(playwright 'naver')을 맨 앞으로 — 12-07 창이 뒤에 숨어 못 찾은 일 이후
    if (-not ("WinFront" -as [type])) {
        Add-Type -Namespace "" -Name WinFront -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
'@
    }
    $w = Get-Process chrome -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -match "네이버|NAVER|로그인|블로그" } | Select-Object -First 1
    if (-not $w) { Write-Log "네이버 창을 찾지 못함"; return $false }
    [WinFront]::ShowWindow($w.MainWindowHandle, 9) | Out-Null   # SW_RESTORE
    [WinFront]::BringWindowToTop($w.MainWindowHandle) | Out-Null
    [WinFront]::SetForegroundWindow($w.MainWindowHandle) | Out-Null
    Write-Log "네이버 창을 앞으로: $($w.MainWindowTitle)"
    return $true
}
$want = @($Steps -split "[,\s]+" | Where-Object { $_ })

# 같은 때 두 번 돌지 않게 (PC 로그인 때 자동 실행 + 관리자 '다시 실행'이 겹칠 때)
$mutex = New-Object Threading.Mutex($false, "Global\WonpickPromoAuto")
if (-not $mutex.WaitOne(0)) { Write-Log "이미 실행 중이라 이번엔 건너뜀"; exit 4 }


if ($DelaySec -gt 0) { Start-Sleep -Seconds $DelaySec }   # 로그인 직후 네트워크·브라우저 준비 기다림
# 인터넷 연결 기다림 (최대 5분)
$up = $false
for ($i = 0; $i -lt 30 -and -not $up; $i++) {
    try { Invoke-WebRequest "$Api/public/top" -UseBasicParsing -TimeoutSec 10 | Out-Null; $up = $true } catch { Start-Sleep -Seconds 10 }
}
if (-not $up) { Write-Log "서버에 연결되지 않아 이번엔 건너뜀"; exit 0 }

Write-Log ("시작 (단계: {0}{1})" -f ($want -join ","), $(if ($Force) { ", 새로" } else { "" }))
$failed = @()

if ($want -contains "blog") {
    $r = Invoke-Step (Join-Path $here "post.ps1"); $out = $r.out
    $code = $r.code
    Write-Log ("post.ps1 끝 (종료코드 {0})`n{1}" -f $code, $out.Trim())

    $saved = @([regex]::Matches($out, "(?m)^\[(\d{8})\] (.+?) — 입찰공고") | ForEach-Object { $_.Groups[2].Value })
    $m = [regex]::Match($out, "→ (\d+) 개 임시저장")
    $left = [regex]::Match($out, "아직 발행 안 한 임시저장 글: (\d+)개")
    $summary = if ($m.Success) { "임시저장 {0}개: {1}" -f $m.Groups[1].Value, ($saved -join ", ") } elseif ($left.Success) { "새 글 없음 · 발행 기다리는 글 $($left.Groups[1].Value)개" } else { "" }
    Send-Status "blog" ($code -eq 0) $code $(if ($code -eq 0) { $summary } else { $out }) @{ drafts = @(Get-Drafts); login = $(if ($code -eq 2) { "need" } elseif ($code -eq 0) { "ok" } else { $null }) }
    switch ($code) {
        0 {
            if ($m.Success) {
                Send-Note ("이번 주 글 {0}개를 네이버 블로그에 임시저장했어요.`n{1}`n`n휴대폰 블로그 앱(또는 PC 글쓰기 '저장' 옆 임시저장 목록)에서 하루 한두 개씩 열어 확인 후 '발행'해 주세요." -f $m.Groups[1].Value, ($saved -join ", ")) ""
            }
        }
        2 {
            $front = Show-NaverWindow
            Send-Note ("네이버 로그인이 풀려서 임시저장을 못 했어요.`n{0}에서 직접 로그인('로그인 상태 유지' 켜기)한 뒤, 관리자 '📣 홍보 현황'의 '블로그 다시'를 누르면 PC가 30분 안에 다시 해요." -f $(if ($front) { "PC 화면 맨 앞에 띄운 네이버 창" } else { "PC에 열린 네이버 Chrome 창" })) "login"
            $failed += "blog"
        }
        3 { Send-Note "네이버 글쓰기 화면에 쓰던 글이 남아 있어서 임시저장을 멈췄어요.`n그 글을 발행하거나 지운 뒤 관리자 '📣 홍보 현황'에서 '블로그 다시'를 누르세요." "editor"; $failed += "blog" }
        default {
            $tail = (($out.Trim() -split "`r?`n") | Select-Object -Last 4) -join "`n"
            Send-Note ("블로그 임시저장이 실패했어요 (종료코드 {0}).`n{1}`n`n기록: {2}" -f $code, $tail, $log) "fail"
            $failed += "blog"
        }
    }
    if ($left.Success -and -not $m.Success -and $code -eq 0) { Write-Log "새로 임시저장할 글 없음 · 발행 기다리는 글 $($left.Groups[1].Value)개" }
}

# 쇼츠 영상(업종별 주간 브리핑) — 이번 주 영상이 없을 때만 만듦(9개 약 10분, 화면에 안 보임), 새로 만들면 텔레그램 (2026-12-05)
$shorts = Join-Path $here "..\shorts\make.ps1"
if (($want -contains "shorts") -and (Test-Path $shorts)) {   # 뉴스형(조달 위클리)으로 확정 2026-12-05
    Write-Log "쇼츠 영상 확인 시작"
    $sa = @("-Notify"); if ($Force) { $sa += "-Force" }
    $r = Invoke-Step (Resolve-Path $shorts).Path $sa; $so = $r.out
    $sc = $r.code
    Write-Log ("쇼츠 끝 (종료코드 {0})`n{1}" -f $sc, $so.Trim())
    $wk = Get-LatestWeek (Join-Path $here "..\shorts\out")
    $made = if ($wk) { @(Get-ChildItem (Join-Path $here "..\shorts\out\$wk") -Filter "*.mp4").Count } else { 0 }
    Send-Status "shorts" ($sc -eq 0) $sc $(if ($sc -eq 0) { "영상 $made 개" } else { $so }) @{ week = $wk; made = $made }
    if ($sc -ne 0) {
        $tail = (($so.Trim() -split "`r?`n") | Select-Object -Last 3) -join "`n"
        Send-Note ("쇼츠 영상 만들기가 실패했어요.`n{0}`n`n관리자 '📣 홍보 현황'에서 '쇼츠 새로'로 다시 시킬 수 있어요." -f $tail) "shorts"
        $failed += "shorts"
    }
}

# 카드뉴스 '조달 위클리'(인스타그램 8장) — 이번 주 카드가 없을 때만 만듦(약 20초), 새로 만들면 텔레그램 (2026-12-07)
$cards = Join-Path $here "..\cardnews\make.ps1"
$cardsOut = "D:\projects\원픽홍보\03_이미지\카드뉴스"
if (($want -contains "cards") -and (Test-Path $cards)) {
    Write-Log "카드뉴스 확인 시작"
    $ca = @("-Notify"); if ($Force) { $ca += "-Force" }
    $r = Invoke-Step (Resolve-Path $cards).Path $ca; $co = $r.out
    $cc = $r.code
    Write-Log ("카드뉴스 끝 (종료코드 {0})`n{1}" -f $cc, $co.Trim())
    $wk = Get-LatestWeek $cardsOut
    $made = if ($wk) { @(Get-ChildItem (Join-Path $cardsOut $wk) -Filter "card-*.png").Count } else { 0 }
    Send-Status "cards" ($cc -eq 0) $cc $(if ($cc -eq 0) { "카드 $made 장" } else { $co }) @{ week = $wk; made = $made }
    if ($cc -ne 0) {
        $tail = (($co.Trim() -split "`r?`n") | Select-Object -Last 3) -join "`n"
        Send-Note ("카드뉴스 만들기가 실패했어요.`n{0}`n`n관리자 '📣 홍보 현황'에서 '카드뉴스 새로'로 다시 시킬 수 있어요." -f $tail) "cards"
        $failed += "cards"
    }
}

# 낙찰 축하 카드(매주)·월간 조달시장 동향(매달 5일부터) — 이미 있으면 건너뜀, 새로 만들면 텔레그램 (2026-12-07)
$show = Join-Path $here "..\showcase\make.ps1"
if (($want -contains "showcase") -and (Test-Path $show)) {
    Write-Log "낙찰 축하·월간 동향 확인 시작"
    $sOut = @(); $sCode = 0
    foreach ($k in @("congrats", "monthly")) {
        $xa = @("-Kind", $k, "-Notify"); if ($Force) { $xa += "-Force" }
        $r = Invoke-Step (Resolve-Path $show).Path $xa
        $sOut += ("[{0}] {1}" -f $k, $r.out.Trim()); if ($r.code -ne 0) { $sCode = $r.code }
    }
    $so = $sOut -join "`n"
    Write-Log ("낙찰 축하·월간 동향 끝 (종료코드 {0})`n{1}" -f $sCode, $so)
    Send-Status "showcase" ($sCode -eq 0) $sCode $(if ($sCode -eq 0) { "확인 끝" } else { $so })
    if ($sCode -ne 0) {
        $tail = (($so -split "`r?`n") | Select-Object -Last 3) -join "`n"
        Send-Note ("낙찰 축하 카드·월간 동향 만들기가 실패했어요.`n{0}" -f $tail) "showcase"
        $failed += "showcase"
    }
}

# 미리보기 올리기 — 관리자 '📣 홍보 현황'에서 영상·카드를 보고 내려받게 (바뀐 것만, 2026-12-07)
$upl = Join-Path $here "upload.ps1"
if (($want -contains "upload") -and (Test-Path $upl)) {
    $r = Invoke-Step $upl; $uo = $r.out
    Write-Log ("미리보기 올리기 끝 (종료코드 {0})`n{1}" -f $r.code, (($uo.Trim() -split "`r?`n") | Select-Object -Last 3) -join "`n")
    Send-Status "upload" ($r.code -eq 0) $r.code $uo
    if ($r.code -ne 0) { $failed += "upload" }
}
$mutex.ReleaseMutex()
if ($failed) { Write-Log ("끝 — 실패: " + ($failed -join ",")); exit 1 }
Write-Log "끝"
exit 0
