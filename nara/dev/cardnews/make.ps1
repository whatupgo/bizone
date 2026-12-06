# 원픽 카드뉴스 '조달 위클리' — 한 주 8장 PNG(1080×1350, 인스타그램 세로) 만들기 (2026-12-07)
#
#   .\make.ps1                 가장 최근 주 → D:\projects\원픽홍보\03_이미지\카드뉴스\<주>\card-01~08.png + 글.txt
#   .\make.ps1 -Week 20261130  그 주
#   .\make.ps1 -Force          이미 만든 주도 다시
#   .\make.ps1 -Notify         새로 만들면 텔레그램 알림 (naver_blog\auto.ps1 이 씀)
# 데이터: 운영 api/blogbot/week (쇼츠와 같음, summary = 그 주 전체 숫자). 화면: template.html, 렌더: cards.js (Chrome 헤드리스)
# 결과 폴더는 원픽홍보 아래라 매일 21시 NAS 백업(원픽 홍보자료 NAS 백업)에 함께 올라감
param([string]$Week = "", [switch]$Force, [switch]$Notify, [string]$Out = "D:\projects\원픽홍보\03_이미지\카드뉴스",
      [string]$Api = "https://blog.wonpick.dscloud.biz/nara/api")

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
$dir = Join-Path $Out $W.week
if ((Test-Path (Join-Path $dir "card-08.png")) -and -not $Force) { Write-Host "있음: $dir"; exit 0 }
New-Item -ItemType Directory -Force $dir | Out-Null
$dataFile = Join-Path $dir "_week.json"
[IO.File]::WriteAllBytes($dataFile, $bytes)

$eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
$o = & $node (Join-Path $here "cards.js") --data $dataFile --out $dir 2>&1 | ForEach-Object { "$_" }
$ErrorActionPreference = $eap
if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $dir "card-08.png"))) { throw "카드뉴스 만들기 실패: $($o -join ' ')" }
Write-Host ($o -join " ")

# 인스타그램·블로그에 붙일 글
$S = $W.summary
$issue = [int](([datetime]::ParseExact($W.week, "yyyyMMdd", $null) - [datetime]"2026-11-30").Days / 7) + 1
$nb = $(if ($S) { $S.bids } else { ($W.posts | Measure-Object { $_.counts.bids } -Sum).Sum })
$top = $(if ($S -and $S.top) { $S.top[0] } else { $null })
$lines = @("📰 조달 위클리 제${issue}호 · $($W.year)년 $($W.label) ($($W.period))", "",
    ("이번 주 나라장터 입찰공고 {0:N0}건." -f [int]$nb))
if ($top) { $lines += ("가장 큰 공고는 「{0}」({1}) 💰" -f $top.title, $top.agency) }
$lines += @("업종별 순위 · 마감 임박 · 사전규격까지 넘겨서 확인하세요 👉", "",
    "우리 회사 업종 공고만 매일 받아보기 → wonpick.dscloud.biz (1개월 무료)",
    "※ 원픽은 조달청·나라장터와 무관한 민간 서비스입니다. 공고 내용은 나라장터 원문으로 확인하세요.", "",
    "#조달위클리 #나라장터 #입찰공고 #공공입찰 #조달정보 #사전규격 #입찰정보 #정부입찰 #원픽")
[IO.File]::WriteAllText((Join-Path $dir "글.txt"), ($lines -join "`r`n"), $utf8)
Write-Host "→ $($W.year)년 $($W.label) 카드뉴스 8장 · 폴더 $dir"

if ($Notify) {
    $text = "카드뉴스 '조달 위클리' 제{0}호를 만들었어요 ({1}, 8장).`nPC 폴더: {2}`n글.txt 에 올릴 글·해시태그가 있어요. 인스타그램에 8장을 순서대로 한 게시물로 올려 주세요." -f $issue, $W.label, $dir
    $body = [Text.Encoding]::UTF8.GetBytes((@{ text = $text } | ConvertTo-Json -Compress))
    try { Invoke-RestMethod "$Api/blogbot/notify" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 20 | Out-Null; Write-Host "텔레그램 알림 보냄" }
    catch { Write-Host "텔레그램 알림 실패: $($_.Exception.Message)" }
}
