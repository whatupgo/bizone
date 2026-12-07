# 홍보 미리보기 올리기 (2026-12-07) — 최근 주 쇼츠(mp4·txt)·카드뉴스(png·글.txt)를 서버 관리자 '📣 홍보 현황'으로
#
#   .\upload.ps1                 가장 최근 주 (쇼츠 out\<주>, 카드뉴스 원픽홍보\03_이미지\카드뉴스\<주>)
#   .\upload.ps1 -Week 20261130
#   서버에 없거나 크기가 다르거나, 마지막으로 올린 뒤 PC 파일이 바뀐 것만 올림. 90만 바이트씩 나눠 올림(서버 요청 한도 1MB)
#   종료 코드: 0 정상 · 1 실패. 마지막 줄: "올림 N개 · 그대로 M개"
param([string]$Week = "", [string]$Api = "https://blog.wonpick.dscloud.biz/nara/api",
      [string]$Cards = "D:\projects\원픽홍보\03_이미지\카드뉴스")

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding($false)
$tok = (Get-Content (Join-Path $here "token.txt") -Raw).Trim()
$CHUNK = 900000
$shortsOut = Join-Path $here "..\shorts\out"
$stampFile = Join-Path $here "_uploaded.json"

function Get-LatestWeek([string]$dir) {
    if (-not (Test-Path $dir)) { return "" }
    $d = Get-ChildItem $dir -Directory | Where-Object { $_.Name -match '^\d{8}$' } | Sort-Object Name -Descending | Select-Object -First 1
    if ($d) { return $d.Name } else { return "" }
}
function Invoke-Api([string]$method, [string]$path, [byte[]]$body = $null) {
    $req = [Net.HttpWebRequest]::Create("$Api/blogbot/$path")
    $req.Method = $method
    $req.Headers.Add("Authorization", "Bearer $tok")
    $req.Headers.Add("X-Requested-With", "nara")
    $req.Timeout = 120000
    if ($body -ne $null) {
        $req.ContentType = "application/octet-stream"
        $req.ContentLength = $body.Length
        $s = $req.GetRequestStream(); $s.Write($body, 0, $body.Length); $s.Close()
    }
    try { $resp = $req.GetResponse() } catch [Net.WebException] {
        if (-not $_.Exception.Response) { throw }
        $resp = $_.Exception.Response
    }
    $rd = New-Object IO.StreamReader($resp.GetResponseStream(), [Text.Encoding]::UTF8)
    $text = $rd.ReadToEnd(); $rd.Close(); $resp.Close()
    $j = $text | ConvertFrom-Json
    if (-not $j.ok) { throw "서버: $($j.error)" }
    return $j
}

if (-not $Week) {
    $Week = @((Get-LatestWeek $shortsOut), (Get-LatestWeek $Cards)) | Sort-Object -Descending | Select-Object -First 1
}
if (-not $Week) { Write-Host "올릴 주가 없습니다"; exit 0 }

$files = @()
$sd = Join-Path $shortsOut $Week
if (Test-Path $sd) { $files += @(Get-ChildItem $sd -File | Where-Object { $_.Name -match '^\d{2}-[a-z]+\.(mp4|txt)$' }) }
$cd = Join-Path $Cards $Week
if (Test-Path $cd) { $files += @(Get-ChildItem $cd -File | Where-Object { $_.Name -match '^card-\d{2}\.png$' -or $_.Name -eq "글.txt" }) }
if (-not $files) { Write-Host "[$Week] 올릴 파일이 없습니다"; exit 0 }

$stamps = @{}
if (Test-Path $stampFile) {
    try { (Get-Content $stampFile -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $stamps[$_.Name] = $_.Value } } catch {}
}
$server = (Invoke-Api "GET" ("files?w=" + $Week)).files
$up = 0; $same = 0
foreach ($f in $files) {
    $key = "$Week/$($f.Name)"
    $sig = "{0}|{1}" -f $f.Length, $f.LastWriteTimeUtc.Ticks
    $have = $server.PSObject.Properties[$f.Name]
    if ($have -and [long]$have.Value -eq $f.Length -and $stamps[$key] -eq $sig) { $same++; continue }
    $bytes = [IO.File]::ReadAllBytes($f.FullName)
    $name = [uri]::EscapeDataString($f.Name)
    for ($off = 0; $off -lt $bytes.Length; $off += $CHUNK) {
        $n = [Math]::Min($CHUNK, $bytes.Length - $off)
        $part = New-Object byte[] $n
        [Array]::Copy($bytes, $off, $part, 0, $n)
        Invoke-Api "POST" ("upload?w={0}&f={1}&off={2}&total={3}" -f $Week, $name, $off, $bytes.Length) $part | Out-Null
    }
    $stamps[$key] = $sig
    $up++
    Write-Host ("올림: {0} ({1:N0} KB)" -f $f.Name, ($f.Length / 1KB))
}
[IO.File]::WriteAllText($stampFile, ($stamps | ConvertTo-Json -Compress), $utf8)
Write-Host ("[{0}] 올림 {1}개 · 그대로 {2}개" -f $Week, $up, $same)
exit 0
