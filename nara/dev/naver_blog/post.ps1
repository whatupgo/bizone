# 네이버 블로그 반자동 게시 — 주간 업종별 공고 글 (Playwright CLI, 세션 이름 naver, 로그인 유지 프로필)
#
#   .\post.ps1                    ① 임시저장해 둔 글 중 발행된 것을 블로그 RSS로 찾아 서버에 자동 기록
#                                 ② 이번 주 남은 업종 글을 모두 네이버 글쓰기에 채워 하나씩 임시저장 (제목·본문·태그[·카테고리])
#   .\post.ps1 -One               ②를 한 개만
#   .\post.ps1 -Check             ①만 (발행 기록만 맞추기)
#   .\post.ps1 -Peek              ②에서 임시저장할 글 목록만 보기 (아무것도 안 바꿈)
#   .\post.ps1 -Category 조달정보  카테고리도 고름 (블로그에 그 이름의 카테고리가 있어야 함)
#   .\post.ps1 -Force             임시저장 목록(_drafts.json)을 비우고 다시 채움 (네이버에서 임시저장 글을 지웠을 때)
#
# 발행은 사람이 한다: PC '저장' 옆 임시저장 목록이나 휴대폰 블로그 앱에서 하나씩 열어 '발행'.
# 발행한 글은 다음 실행(또는 -Check) 때 RSS 로 확인해 관리자 '📝 주간 글' 탭에 '블로그 올림'+주소로 기록된다.
# 준비: token.txt (관리자 페이지 '📝 주간 글' → 🤖 자동 입력 토큰), 네이버 로그인 (처음 한 번, 열린 창에서 직접 · '로그인 상태 유지' 켜기)
# 최종 '발행' 버튼은 이 스크립트가 누르지 않는다. 임시저장 글은 나만 보임.
param([switch]$One, [switch]$Check, [switch]$Peek, [switch]$Force, [int]$Max = 9, [string]$Category = "", [string]$Api = "https://blog.wonpick.dscloud.biz/nara/api")

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$node = Join-Path $env:LOCALAPPDATA "Programs\node"
if (Test-Path $node) { $env:Path = "$node;$env:Path" }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding($false)
$session = "naver"
$draftFile = Join-Path $here "_drafts.json"   # 임시저장했지만 아직 발행 기록이 안 된 글들

$tokFile = Join-Path $here "token.txt"
if (-not (Test-Path $tokFile)) { throw "token.txt 가 없습니다. 관리자 페이지 '📝 주간 글' → '🤖 자동 입력 토큰'으로 발급해 저장하세요." }
$headers = @{ Authorization = "Bearer " + (Get-Content $tokFile -Raw).Trim(); "X-Requested-With" = "nara" }

function Invoke-Pw([string[]]$PwArgs) {
    Push-Location $here
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"   # 오류 출력(창이 꺼짐 등)도 글자로 받음
    try { $o = & playwright-cli "-s=$session" @PwArgs 2>&1 | Out-String } finally { $ErrorActionPreference = $eap; Pop-Location }
    return $o
}
function Get-PwResult([string]$o) {
    $m = [regex]::Match($o, "### Result\s*\r?\n(.+?)\r?\n")
    if (-not $m.Success) { return $null }
    try { return ($m.Groups[1].Value | ConvertFrom-Json) } catch { return $m.Groups[1].Value }
}
function Open-Session {
    $o = Invoke-Pw @("eval", "location.href")
    if ($o -match "### Result") { return }
    Push-Location $here
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & playwright-cli "-s=$session" open "https://blog.naver.com/GoBlogWrite.naver" --persistent --headed 2>&1 | Out-Null } finally { $ErrorActionPreference = $eap; Pop-Location }
}
function Get-BlogUrl([string]$u) {
    $m = [regex]::Match($u, "blog\.naver\.com/(?:PostView\.naver\?blogId=)?([A-Za-z0-9_\-]+)(?:/|&logNo=)(\d{6,})")
    if ($m.Success) { return "https://blog.naver.com/$($m.Groups[1].Value)/$($m.Groups[2].Value)" }
    return ""
}
function Get-BlogId([string]$u) {
    $m = [regex]::Match($u, "blog\.naver\.com/(?:[^?#]*[?&]blogId=)?([A-Za-z0-9_\-]+)(?=[/?&#]|$)")
    if ($m.Success) { return $m.Groups[1].Value }
    return ""
}
function Read-Drafts {
    if (-not (Test-Path $draftFile)) { return @() }
    $x = [IO.File]::ReadAllText($draftFile, $utf8) | ConvertFrom-Json   # PS 5.1: 배열이 한 덩어리로 나와서 변수에 먼저 받음
    return @($x)
}
function Write-Drafts($list) {
    if (@($list).Count -eq 0) { Remove-Item $draftFile -ErrorAction SilentlyContinue; return }
    [IO.File]::WriteAllText($draftFile, (ConvertTo-Json @($list) -Depth 4 -Compress), $utf8)
}
function Get-Rss([string]$blogId) {
    # 발행된 글만 RSS 에 나옴 (임시저장 글은 안 나옴) → 제목(공백 무시) → 글 주소
    $wc = New-Object Net.WebClient
    $wc.Headers.Add("User-Agent", "Mozilla/5.0")
    $xml = [xml]([Text.Encoding]::UTF8.GetString($wc.DownloadData("https://rss.blog.naver.com/$blogId.xml")))
    $map = @{}
    foreach ($it in $xml.SelectNodes("//item")) {
        $map[($it.SelectSingleNode("title").InnerText -replace "\s", "")] = Get-BlogUrl $it.SelectSingleNode("link").InnerText
    }
    return $map
}

# 예전 방식(_post.json 한 개)에서 넘어오기
$oldPost = Join-Path $here "_post.json"
if (Test-Path $oldPost) {
    $o = [IO.File]::ReadAllText($oldPost, $utf8) | ConvertFrom-Json
    $list = @(Read-Drafts) + @([pscustomobject]@{ week = $o.week; slug = $o.slug; sector = $o.sector; title = $o.title; blogId = [string]$o.blogId; at = "" })
    Write-Drafts $list
    Remove-Item $oldPost
}

# ① 발행 확인 → 서버 기록
$drafts = @(Read-Drafts)
if ($Force -and $drafts.Count) { Write-Host "임시저장 목록 $($drafts.Count)개를 비웁니다 (-Force)."; $drafts = @(); Write-Drafts $drafts }
$idFile = Join-Path $here "_blogid.txt"   # 내 블로그 아이디 (한 번 알아내면 기억 — RSS 확인용)
$blogId = $(if (Test-Path $idFile) { (Get-Content $idFile -Raw).Trim() } else { ($drafts | Where-Object { $_.blogId } | Select-Object -First 1).blogId })
if ($drafts.Count) {
    if (-not $blogId) { Open-Session; $blogId = Get-BlogId ([string](Get-PwResult (Invoke-Pw @("eval", "location.href")))) }
    if ($blogId) { [IO.File]::WriteAllText($idFile, $blogId, $utf8) }
    if (-not $blogId) { Write-Host "블로그 아이디를 알 수 없어 발행 여부를 확인하지 못했습니다. 열린 창에서 네이버 로그인을 확인하세요."; exit 2 }
    $rss = Get-Rss $blogId
    $left = @()
    foreach ($d in $drafts) {
        $u = $rss[($d.title -replace "\s", "")]
        if ($u) {
            $body = @{ week = $d.week; slug = $d.slug; url = $u } | ConvertTo-Json -Compress
            Invoke-RestMethod "$Api/blogbot/posted" -Method Post -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body)) | Out-Null
            Write-Host "발행 확인·기록: [$($d.week)] $($d.sector) → $u"
        } else { $left += $d }
    }
    $drafts = $left
    Write-Drafts $drafts
    Write-Host "아직 발행 안 한 임시저장 글: $($drafts.Count)개 $(($drafts | ForEach-Object { $_.sector }) -join ', ')"
}
if ($Check) { exit 0 }

# ② 이번 주 남은 업종 → 하나씩 채우고 임시저장
$tpl = [IO.File]::ReadAllText((Join-Path $here "fill.template.js"), $utf8)
$limit = $(if ($One) { 1 } else { $Max })
$skip = @($drafts | ForEach-Object { "$($_.week)/$($_.slug)" })
$week = $null
$done = 0
$opened = $false
while ($done -lt $limit) {
    $q = [uri]::EscapeDataString(($skip -join ","))
    $r = Invoke-RestMethod "$Api/blogbot/next?skip=$q" -Headers $headers
    $p = $r.next
    if (-not $p) { if (-not $done) { Write-Host "새로 임시저장할 글이 없습니다 (모두 올렸거나 임시저장해 둠)." }; break }
    if ($week -and $p.week -ne $week) { break }   # 한 번에 한 주씩
    if ($skip -contains "$($p.week)/$($p.slug)") { Write-Host "서버가 이미 임시저장한 글을 다시 줍니다 (서버 업데이트 필요) — 멈춤."; break }
    $week = $p.week
    $skip += "$($p.week)/$($p.slug)"
    Write-Host ("[{0}] {1} — 입찰공고 {2}건 · 사전규격 {3}건" -f $p.week, $p.sector, $p.counts.bids, $p.counts.pre)
    if ($Peek) { Write-Host "   $($p.title)"; $done++; continue }

    $js = $tpl.Replace("__POST__", ($p | ConvertTo-Json -Depth 5 -Compress)).Replace("__CATEGORY__", ($Category | ConvertTo-Json)).Replace("__SAVE__", "true")
    [IO.File]::WriteAllText((Join-Path $here "_fill.js"), $js, $utf8)
    if (-not $opened) { Open-Session; $opened = $true }
    $o = Invoke-Pw @("goto", "https://blog.naver.com/GoBlogWrite.naver")   # 항상 새 글쓰기 화면에서 시작
    if ($o -match "beforeunload") { Invoke-Pw @("dialog-accept") | Out-Null }   # 쓰던 화면 나가기 (네이버가 자동 임시저장)
    Start-Sleep -Seconds 2
    $raw = Invoke-Pw @("run-code", "--filename=_fill.js")
    $res = [string](Get-PwResult $raw)
    Remove-Item (Join-Path $here "_fill.js") -ErrorAction SilentlyContinue
    if ($res -eq "LOGIN_REQUIRED") { Write-Host "네이버 로그인이 필요합니다. 열린 창에서 직접 로그인('로그인 상태 유지' 켜기)한 뒤 다시 실행하세요."; exit 2 }
    if ($res -like "EDITOR_NOT_EMPTY*") { Write-Host "글쓰기 화면에 이미 쓰던 글이 있습니다: $res`n그 글을 정리(발행·삭제)하고 다시 실행하세요."; exit 3 }
    if (-not ($res -like "OK*")) { Write-Host "채우기 실패: $res"; Write-Host (($raw -split "`n" | Where-Object { $_ -notmatch "^\s*(await|//|const POST|const CATEGORY)" -and $_.Length -lt 400 } | Select-Object -Last 15) -join "`n"); exit 1 }
    Write-Host "   $res"
    if ($res -notmatch "임시저장\(\d+\)") { Write-Host "임시저장이 확인되지 않아 여기서 멈춥니다. 열린 창을 확인하세요."; exit 1 }
    if (-not $blogId) { $blogId = Get-BlogId ([string](Get-PwResult (Invoke-Pw @("eval", "location.href")))); if ($blogId) { [IO.File]::WriteAllText($idFile, $blogId, $utf8) } }   # 발행 확인(RSS)용
    $drafts = @($drafts) + @([pscustomobject]@{ week = $p.week; slug = $p.slug; sector = $p.sector; title = $p.title; blogId = $blogId; at = (Get-Date -Format "yyyy-MM-dd HH:mm") })
    Write-Drafts $drafts
    $done++
    Start-Sleep -Seconds 3
}
if (-not $Peek -and $done) {
    Write-Host "→ $done 개 임시저장했습니다. 네이버 블로그 글쓰기 '저장' 옆 임시저장 목록(또는 휴대폰 블로그 앱)에서 하나씩 열어 확인 후 '발행'하세요."
    Write-Host "  발행한 글은 다음에 .\post.cmd 나 .\post.cmd -Check 를 실행하면 자동으로 '블로그 올림' 기록됩니다."
}
