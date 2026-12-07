# 원픽 홍보 이미지 만들기 (2026-12-07) — 낙찰 축하 카드 / 월간 조달시장 동향 리포트
#
#   .\make.ps1 -Kind congrats              지난주 낙찰 축하 카드 → D:\projects\원픽홍보\03_이미지\낙찰축하\<주>\card-01~.png + 글.txt
#   .\make.ps1 -Kind congrats -Week 20261123
#   .\make.ps1 -Kind monthly               지난달 동향 → D:\projects\원픽홍보\04_보도자료\월간동향\<YYYYMM>\report.png + 보도자료.txt
#   .\make.ps1 -Kind monthly -Ym 202611
#   -Data x.json  : 서버 대신 이 파일로 (시험용)   -Force : 이미 만든 것도 다시   -Notify : 새로 만들면 텔레그램
#   자동: naver_bloguto.ps1 의 showcase 단계가 congrats·monthly 를 차례로 부름(이미 있으면 건너뜀).
#   monthly 는 -Ym 없이 부르면 매달 5일 전엔 건너뜀(지난달 끝 무렵 낙찰이 아직 확정 전)
# 데이터: 운영 api/blogbot/congrats · api/blogbot/monthly (nara showcase.py). 렌더: render.js (Chrome 헤드리스)
# 결과는 원픽홍보 아래라 매일 21시 NAS 백업에 함께 올라감
param([ValidateSet("congrats", "monthly")][string]$Kind = "congrats", [string]$Week = "", [string]$Ym = "", [string]$Data = "",
      [switch]$Force, [switch]$Notify, [string]$Root = "D:\projects\원픽홍보", [string]$Api = "https://blog.wonpick.dscloud.biz/nara/api")

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding($false)
$node = Join-Path $env:LOCALAPPDATA "Programs\node\node.exe"

if ($Kind -eq "monthly" -and -not $Ym -and -not $Data -and (Get-Date).Day -lt 5) { Write-Host "월간 동향은 매달 5일부터 만듦 — 건너뜀"; exit 0 }

if ($Data) {
    $bytes = [IO.File]::ReadAllBytes((Resolve-Path $Data))
} else {
    $tok = (Get-Content (Join-Path $here "..\naver_blog\token.txt") -Raw).Trim()
    $h = @{ Authorization = "Bearer $tok"; "X-Requested-With" = "nara" }
    $url = if ($Kind -eq "congrats") { "$Api/blogbot/congrats" + $(if ($Week) { "?week=$Week" } else { "" }) }
           else { "$Api/blogbot/monthly" + $(if ($Ym) { "?ym=$Ym" } else { "" }) }
    $bytes = (Invoke-WebRequest $url -Headers $h -UseBasicParsing).RawContentStream.ToArray()
}
$D = [Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF) | ConvertFrom-Json
if (-not $D.ok) { throw "데이터를 받지 못함" }

function Eok($n) {
    $n = [double]$n
    if ($n -ge 1e12) { return "{0:N2}조" -f ($n / 1e12) }
    if ($n -ge 1e8) { return "{0:N0}억" -f [math]::Round($n / 1e8) }
    return "{0:N0}만" -f [math]::Round($n / 1e4)
}
function Pct($p) { if ($null -eq $p) { "" } elseif ($p -ge 0) { "{0:N1}% 증가" -f $p } else { "{0:N1}% 감소" -f (-$p) } }

if ($Kind -eq "congrats") {
    $dir = Join-Path $Root ("03_이미지\낙찰축하\" + $D.week)
    $tpl, $prefix, $last = "congrats.html", "card", "card-01.png"
} else {
    $dir = Join-Path $Root ("04_보도자료\월간동향\" + $D.ym)
    $tpl, $prefix, $last = "monthly.html", "report", "report.png"
}
if ((Test-Path (Join-Path $dir $last)) -and -not $Force) { Write-Host "있음: $dir"; exit 0 }
if ([int]$D.count -le 0) { Write-Host "낙찰 데이터가 없어 건너뜀"; exit 0 }
New-Item -ItemType Directory -Force $dir | Out-Null
Get-ChildItem $dir -Filter "$prefix*.png" -ErrorAction SilentlyContinue | Remove-Item -Force
$dataFile = Join-Path $dir "_data.json"
[IO.File]::WriteAllBytes($dataFile, $bytes)

$eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
$o = & $node (Join-Path $here "render.js") --template $tpl --data $dataFile --out $dir --prefix $prefix 2>&1 | ForEach-Object { "$_" }
$ErrorActionPreference = $eap
if ($LASTEXITCODE -ne 0) { throw "그림 만들기 실패: $($o -join ' ')" }
Write-Host ($o -join " ")

if ($Kind -eq "congrats") {
    $f, $t = $D.from.Substring(5).Replace("-", "."), $D.to.Substring(5).Replace("-", ".")
    $lines = @("🎉 이번 주 공공 입찰 낙찰을 축하합니다 ($f ~ $t 개찰)", "",
        ("낙찰 {0:N0}건 · 총 {1} 원 · {2:N0}개 회사" -f [int]$D.count, (Eok $D.amount), [int]$D.companies), "")
    foreach ($k in $D.kinds) {
        if (-not $k.top) { continue }
        $lines += "[$($k.cat)] 낙찰 금액 TOP $(@($k.top).Count)"
        $i = 0
        foreach ($x in $k.top) { $i++; $lines += ("{0}. {1} — {2} 원 ({3})" -f $i, $x.winner, (Eok $x.amount), $x.agency) }
        $lines += ""
    }
    $lines += @("우리 회사 낙찰 성적표는 원픽에서 무료로 확인할 수 있어요 👉 https://wonpick.dscloud.biz/#score", "",
        "※ 나라장터·LH·국방전자조달 공개 개찰결과 기준. 같은 회사는 업종마다 가장 큰 1건만 실었습니다.", "",
        "#낙찰 #입찰 #공공입찰 #나라장터 #조달 #낙찰축하 #입찰공고 #원픽")
    [IO.File]::WriteAllText((Join-Path $dir "글.txt"), ($lines -join "`r`n"), $utf8)
} else {
    $Y, $M = $D.ym.Substring(0, 4), [int]$D.ym.Substring(4)
    $top = @($D.topAgencies | Select-Object -First 3 | ForEach-Object { "$($_.name)($(Eok $_.amount))" }) -join ", "
    $kinds = @($D.kinds | Where-Object { $_.n -gt 0 } | ForEach-Object { "$($_.cat) $(Eok $_.amount) 원($('{0:N0}' -f [int]$_.n)건)" }) -join ", "
    $chg = if ($D.hasPrev) { "로 전월보다 건수는 $(Pct $D.countPct), 금액은 $(Pct $D.amountPct)했다" } else { "이었다" }
    $big = if ($D.biggest) {
        $who = if ($D.biggest.agency -like "각 *") { "" } else { "$($D.biggest.agency)의 " }
        "이달 가장 큰 낙찰은 $who'$($D.biggest.title)'로, 낙찰 업체는 $($D.biggest.winner), 금액은 $(Eok $D.biggest.amount) 원이었다."
    } else { "" }
    $pr = @(
        "[보도자료] ${Y}년 ${M}월 공공 입찰 낙찰 $('{0:N0}' -f [int]$D.count)건, 총 $(Eok $D.amount) 원 — 원픽 월간 조달시장 동향",
        "",
        "공공 입찰 정보 서비스 원픽(WONPICK)이 ${Y}년 ${M}월 개찰된 나라장터·LH·국방전자조달 낙찰 결과를 분석한 '월간 조달시장 동향'을 발표했다.",
        "",
        "${M}월 공공 입찰 낙찰은 $('{0:N0}' -f [int]$D.count)건, 낙찰 금액은 총 $(Eok $D.amount) 원$chg. $('{0:N0}' -f [int]$D.agencies)개 기관이 발주해 $('{0:N0}' -f [int]$D.companies)개 회사가 낙찰받았다.",
        "",
        "업종별로는 $kinds 순이었다. 발주 금액이 가장 큰 기관은 $top 순이었다.",
        "",
        ("평균 낙찰률은 {0}%, 입찰 한 건에 평균 {1}개 회사가 참여했으며 참여 업체가 1곳뿐인 단독 응찰은 {2}%였다." -f $D.rate, $D.bidders, $D.soloPct),
        "",
        $big,
        "",
        "원픽은 나라장터·LH·방위사업청(국방전자조달)의 입찰공고·사전규격·개찰결과를 매시간 모아 회사별 관심 조건에 맞는 공고를 메일과 안드로이드 앱으로 알려 주는 서비스다. 누구나 홈페이지에서 회사 이름만 넣으면 최근 12개월 낙찰 실적을 무료로 확인할 수 있는 '낙찰 성적표'도 제공한다.",
        "",
        "※ 자료: 원픽(https://wonpick.dscloud.biz) — 공개 개찰결과 분석. 떨어진 입찰은 포함되지 않음.",
        "※ 첨부: report.png (한 장 리포트)"
    ) | Where-Object { $_ -ne $null }
    [IO.File]::WriteAllText((Join-Path $dir "보도자료.txt"), ($pr -join "`r`n"), $utf8)
}
Write-Host "완료: $dir"
if ($Notify -and -not $Data) {
    $msg = if ($Kind -eq "congrats") { "🎉 낙찰 축하 카드를 만들었어요 ($($D.week) 주)`n$dir" } else { "📰 $($D.ym.Substring(4).TrimStart('0'))월 조달시장 동향 리포트·보도자료를 만들었어요`n$dir" }
    $body = [Text.Encoding]::UTF8.GetBytes((@{ text = $msg } | ConvertTo-Json -Compress))
    try { Invoke-RestMethod "$Api/blogbot/notify" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 20 | Out-Null; Write-Host "텔레그램 알림 보냄" }
    catch { Write-Host "텔레그램 알림 실패: $($_.Exception.Message)" }
}
