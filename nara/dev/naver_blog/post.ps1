# 네이버 블로그 반자동 게시 — 주간 업종별 공고 글 (Playwright CLI, 세션 이름 naver, 로그인 유지 프로필)
#
#   .\post.ps1                    다음 차례 글을 네이버 글쓰기 화면에 채우고 임시저장 (제목·본문·태그[·카테고리])
#   .\post.ps1 -Category 조달정보  카테고리도 고름 (블로그에 그 이름의 카테고리가 있어야 함)
#   .\post.ps1 -NoSave            임시저장하지 않고 발행 설정 창을 열어 둠 (바로 발행할 때)
#   .\post.ps1 -Done              사람이 '발행'을 누른 뒤 → 올린 글 주소를 서버에 기록 (관리자 탭에 '블로그 올림', 다음 차례로)
#   .\post.ps1 -Done -Url <글주소> 다른 창·휴대폰에서 임시저장 글을 발행했을 때
#   .\post.ps1 -Peek              다음 차례 글 제목만 확인
#
# 준비: token.txt (관리자 페이지 '📝 주간 글' → 🤖 자동 입력 토큰), 네이버 로그인 (처음 한 번, 열린 창에서 직접 · '로그인 상태 유지' 켜기)
# 최종 '발행' 버튼은 이 스크립트가 누르지 않는다. 임시저장 글은 나만 보임.
param([switch]$Done, [switch]$Peek, [switch]$NoSave, [switch]$Force, [string]$Url = "", [string]$Category = "", [string]$Api = "https://blog.bizone.dscloud.biz/nara/api")

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$node = Join-Path $env:LOCALAPPDATA "Programs\node"
if (Test-Path $node) { $env:Path = "$node;$env:Path" }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$utf8 = New-Object Text.UTF8Encoding($false)
$session = "naver"
$postFile = Join-Path $here "_post.json"   # 채웠지만 아직 -Done 안 한 글

$tokFile = Join-Path $here "token.txt"
if (-not (Test-Path $tokFile)) { throw "token.txt 가 없습니다. 관리자 페이지 '📝 주간 글' → '🤖 자동 입력 토큰'으로 발급해 저장하세요." }
$headers = @{ Authorization = "Bearer " + (Get-Content $tokFile -Raw).Trim(); "X-Requested-With" = "nara" }

function Invoke-Pw([string[]]$PwArgs) {
    Push-Location $here
    try { $o = & playwright-cli "-s=$session" @PwArgs 2>&1 | Out-String } finally { Pop-Location }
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
    try { & playwright-cli "-s=$session" open "https://blog.naver.com/GoBlogWrite.naver" --persistent --headed 2>&1 | Out-Null } finally { Pop-Location }
}
function Get-BlogUrl([string]$u) {
    $m = [regex]::Match($u, "blog\.naver\.com/(?:PostView\.naver\?blogId=)?([A-Za-z0-9_\-]+)(?:/|&logNo=)(\d{6,})")
    if ($m.Success) { return "https://blog.naver.com/$($m.Groups[1].Value)/$($m.Groups[2].Value)" }
    return ""
}

if ($Done) {
    if (-not (Test-Path $postFile)) { throw "_post.json 이 없습니다. 먼저 .\post.ps1 로 글을 채우세요." }
    $p = [IO.File]::ReadAllText($postFile, $utf8) | ConvertFrom-Json
    if ($Url) {
        $blogUrl = Get-BlogUrl $Url
        if (-not $blogUrl) { Write-Host "네이버 블로그 글 주소가 아닙니다: $Url  (예: https://blog.naver.com/아이디/224...)"; exit 4 }
    } else {
        $cur = [string](Get-PwResult (Invoke-Pw @("eval", "location.href")))
        if ($cur -match "Redirect=Write|postwrite|GoBlogWrite") {
            Write-Host "아직 글쓰기 화면입니다. '발행'을 누른 뒤 다시 실행하세요. (다른 창에서 발행했으면 -Url 글주소)"; exit 4 }
        $blogUrl = Get-BlogUrl $cur
        if (-not $blogUrl) { Write-Host "발행된 글 주소를 찾지 못했습니다 (지금 주소: $cur). -Url 글주소 로 다시 실행하세요."; exit 4 }
    }
    $body = @{ week = $p.week; slug = $p.slug; url = $blogUrl } | ConvertTo-Json -Compress
    $r = Invoke-RestMethod "$Api/blogbot/posted" -Method Post -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
    Write-Host "기록함: $($p.sector) → $blogUrl"
    if ($r.next) { Write-Host "다음 차례: $($r.next.week) / $($r.next.slug)" } else { Write-Host "더 올릴 글이 없습니다." }
    Remove-Item $postFile
    exit 0
}

if ((Test-Path $postFile) -and -not $Peek -and -not $Force) {
    $old = [IO.File]::ReadAllText($postFile, $utf8) | ConvertFrom-Json
    Write-Host "아직 기록 안 한 글이 있습니다: [$($old.week)] $($old.sector)"
    Write-Host "발행했으면 .\post.ps1 -Done (다른 창에서 발행했으면 -Url 글주소), 다시 채우려면 -Force"
    exit 5
}

$r = Invoke-RestMethod "$Api/blogbot/next" -Headers $headers
if (-not $r.next) { Write-Host "블로그에 올릴 글이 없습니다 (모두 올림)."; exit 0 }
$p = $r.next
Write-Host "다음 차례: [$($p.week)] $($p.sector) — 입찰공고 $($p.counts.bids)건 · 사전규격 $($p.counts.pre)건"
Write-Host "제목: $($p.title)"
if ($Peek) { exit 0 }

$tpl = [IO.File]::ReadAllText((Join-Path $here "fill.template.js"), $utf8)
$js = $tpl.Replace("__POST__", ($p | ConvertTo-Json -Depth 5 -Compress)).Replace("__CATEGORY__", ($Category | ConvertTo-Json)).Replace("__SAVE__", $(if ($NoSave) { "false" } else { "true" }))
[IO.File]::WriteAllText((Join-Path $here "_fill.js"), $js, $utf8)

Open-Session
$o = Invoke-Pw @("goto", "https://blog.naver.com/GoBlogWrite.naver")   # 항상 새 글쓰기 화면에서 시작
if ($o -match "beforeunload") { Invoke-Pw @("dialog-accept") | Out-Null }   # 쓰던 화면 나가기 (네이버가 자동 임시저장)
Start-Sleep -Seconds 2
$raw = Invoke-Pw @("run-code", "--filename=_fill.js")
$res = Get-PwResult $raw
Remove-Item (Join-Path $here "_fill.js") -ErrorAction SilentlyContinue
if ($res -eq "LOGIN_REQUIRED") { Write-Host "네이버 로그인이 필요합니다. 열린 창에서 직접 로그인('로그인 상태 유지' 켜기)한 뒤 다시 실행하세요."; exit 2 }
if ([string]$res -like "EDITOR_NOT_EMPTY*") { Write-Host "글쓰기 화면에 이미 쓰던 글이 있습니다: $res`n그 글을 정리(발행·삭제)하고 새 글쓰기 화면에서 다시 실행하세요."; exit 3 }
if (-not ([string]$res -like "OK*")) { Write-Host "채우기 실패: $res"; Write-Host (($raw -split "`n" | Where-Object { $_ -notmatch "^\s*(await|//|const POST|const CATEGORY)" -and $_.Length -lt 400 } | Select-Object -Last 15) -join "`n"); exit 1 }
[IO.File]::WriteAllText($postFile, ($p | ConvertTo-Json -Depth 5 -Compress), $utf8)
Write-Host $res
if ($NoSave) { Write-Host "→ 열린 창에서 내용·카테고리를 확인하고 '발행'을 누른 뒤:  .\post.ps1 -Done" }
else { Write-Host "→ 임시저장했습니다. 열린 창(또는 나중에 '저장' 옆 임시저장 목록)에서 확인 후 '발행' → .\post.ps1 -Done  (다른 창·휴대폰에서 발행했으면 -Done -Url 글주소)" }
