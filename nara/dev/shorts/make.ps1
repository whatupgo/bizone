# Bizone 쇼츠 — 업종별 주간 브리핑 영상 만들기 (2026-12-05)
#
#   .\make.ps1              가장 최근 주의 업종 9개 → out\<주>\NN-업종.mp4 + NN-업종.txt(제목·설명·해시태그)
#   .\make.ps1 -Week 20261130 -Only it      한 주·한 업종만
#   .\make.ps1 -Force       이미 만든 영상도 다시
#   .\make.ps1 -Notify      새로 만든 게 있으면 텔레그램 알림 (auto.ps1 이 씀)
# 데이터: 운영 서버 api/blogbot/week (토큰 = ..\naver_blog\token.txt). 화면: template-news.html(뉴스형 '조달 위클리', 기본 — 2026-12-05 사용자 선택)
#   · template.html(카드형, -Template template.html). 렌더: render.js (Chrome 헤드리스 + ffmpeg)
# 음악: 이 폴더에 bgm.mp3 를 두면 깔림(저작권 무료 음원만). 없으면 무음 — 쇼츠·틱톡 앱에서 올릴 때 사운드를 고르는 것을 권장
param([string]$Week = "", [string]$Only = "", [string]$Template = "", [switch]$Force, [switch]$Notify, [string]$Api = "https://blog.bizone.dscloud.biz/nara/api")

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding($false)
$node = Join-Path $env:LOCALAPPDATA "Programs\node\node.exe"
$tok = (Get-Content (Join-Path $here "..\naver_blog\token.txt") -Raw).Trim()
$h = @{ Authorization = "Bearer $tok"; "X-Requested-With" = "nara" }

$url = "$Api/blogbot/week" + $(if ($Week) { "?week=$Week" } else { "" })
$res = Invoke-WebRequest $url -Headers $h -UseBasicParsing
$bytes = $res.RawContentStream.ToArray()
$W = ([Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json).week
$dir = Join-Path $here ("out\" + $W.week)
New-Item -ItemType Directory -Force $dir | Out-Null
$dataFile = Join-Path $dir "_week.json"
[IO.File]::WriteAllBytes($dataFile, $bytes)
# 주마다 뉴스형·카드형 번갈아 (2024-01-01 월요일부터 센 주 번호: 짝수 = 뉴스형 — 2026-11-30 주가 뉴스형). 색·문구·오프닝은 템플릿이 주+업종으로 고름
$wi = [int](([datetime]::ParseExact($W.week, "yyyyMMdd", $null) - [datetime]"2024-01-01").Days / 7)
if (-not $Template) { $Template = $(if ($wi % 2 -eq 0) { "template-news.html" } else { "template.html" }) }
Write-Host "형식: $Template"

function Format-Won([double]$n) {
    if ($n -ge 1e12) { return ("{0:0.#}조" -f ($n / 1e12)) }
    if ($n -ge 1e10) { return ("{0:N0}억" -f [math]::Round($n / 1e8)) }
    if ($n -ge 1e8) { return ("{0:0.#}억" -f ($n / 1e8)) }
    if ($n -ge 1e4) { return ("{0:N0}만" -f [math]::Round($n / 1e4)) }
    return ("{0:N0}" -f $n)
}

$bgm = Join-Path $here "bgm.mp3"
$made = @()
$i = 0
foreach ($p in $W.posts) {
    $i++
    if ($Only -and $p.slug -ne $Only) { continue }
    $name = "{0:D2}-{1}" -f $i, $p.slug
    $mp4 = Join-Path $dir "$name.mp4"
    $c = $p.counts
    $topAmt = $(if ($p.bids.Count) { Format-Won $p.bids[0].amount } else { "" })
    $nb = "{0:N0}" -f $c.bids
    $title = @(   # 제목 문구도 주·업종마다 돌림
        "$($p.sector) 입찰공고 ${nb}건 쏟아졌다… 최대 $topAmt #shorts",
        "이번 주 $($p.sector) 최대어는 ${topAmt}! 공고 ${nb}건 정리 #shorts",
        "$($p.sector) 놓치면 안 될 나라장터 공고 TOP 3 (최대 $topAmt) #shorts",
        "${topAmt}짜리 공고 떴다… $($p.sector) 이번 주 입찰 ${nb}건 #shorts"
    )[($wi + $i) % 4]
    $tags = @("#나라장터", "#입찰공고", "#조달정보", "#공공입찰") + @($p.tags | ForEach-Object { "#" + ($_ -replace "[\s·]", "") }) + @("#shorts")
    $tags = $tags | Select-Object -Unique | Select-Object -First 12
    $lines = @($title, "", "──── 설명 ────",
        ("{0}년 {1}({2}) {3} 나라장터 입찰공고 정리" -f $W.year, $W.label, $W.period, $p.sector),
        ("· 새 입찰공고 {0:N0}건 · 사전규격 {1:N0}건 · 총 {2}원 규모" -f $c.bids, $c.pre, (Format-Won $c.total)), "", "금액 TOP 3")
    $k = 0
    foreach ($b in @($p.bids | Select-Object -First 3)) { $k++; $lines += ("{0}. {1} — {2} · {3}원" -f $k, $b.title, $b.agency, (Format-Won $b.amount)) }
    $lines += @("", "우리 업종 공고만 매일 아침 받아보세요 → https://bizone.dscloud.biz",
        "※ Bizone은 조달청·나라장터와 무관한 민간 서비스입니다. 공고 내용은 반드시 나라장터 원문으로 확인하세요.", "", ($tags -join " "))
    [IO.File]::WriteAllText((Join-Path $dir "$name.txt"), ($lines -join "`r`n"), $utf8)
    if ((Test-Path $mp4) -and -not $Force) { Write-Host "있음: $name.mp4"; continue }
    $a = @((Join-Path $here "render.js"), "--template", $Template, "--data", $dataFile, "--slug", $p.slug, "--out", $mp4)
    if (Test-Path $bgm) { $a += @("--bgm", $bgm) }
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $o = & $node @a 2>&1 | ForEach-Object { "$_" }
    $ErrorActionPreference = $eap
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $mp4)) { throw "영상 만들기 실패 ($name): $($o -join ' ')" }
    Write-Host "  $($o -join ' ')"
    $made += $p.sector
}
Write-Host ("→ {0} {1}: 새로 만든 영상 {2}개 · 폴더 {3}" -f $W.year, $W.label, $made.Count, $dir)

if ($Notify -and $made.Count) {
    $text = "쇼츠 영상 {0}개를 만들었어요 ({1} 업종별 주간 브리핑).`n{2}`n`nPC 폴더: {3}`n영상마다 같은 이름의 .txt 에 제목·설명·해시태그가 있어요. 하루 한두 개씩 쇼츠·틱톡에 올려 주세요 (올릴 때 앱에서 사운드를 고르면 좋아요)." -f $made.Count, $W.label, ($made -join ", "), $dir
    $body = [Text.Encoding]::UTF8.GetBytes((@{ text = $text } | ConvertTo-Json -Compress))
    try { Invoke-RestMethod "$Api/blogbot/notify" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 20 | Out-Null; Write-Host "텔레그램 알림 보냄" }
    catch { Write-Host "텔레그램 알림 실패: $($_.Exception.Message)" }
}
