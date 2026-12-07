# 원격 다시 실행 (2026-12-07) — 관리자 '📣 홍보 현황'에서 누른 '다시' 명령을 PC가 30분마다 가져가 실행
#
#   작업 스케줄러 '원픽 홍보 원격 실행' 이 30분마다 remote.vbs(창 없이) → 이 스크립트
#   서버 api/blogbot/command 에 물어봄(= PC 마지막 연락 기록) → 명령 있으면 auto.ps1 -Steps … 실행 → 끝 보고
#   등록: .\remote.ps1 -Install   /  해제: .\remote.ps1 -Uninstall   /  지금 한 번: .\remote.ps1
param([switch]$Install, [switch]$Uninstall, [string]$Api = "https://blog.wonpick.dscloud.biz/nara/api")

$here = $PSScriptRoot
$taskName = "원픽 홍보 원격 실행"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding($false)

if ($Install) {
    $act = New-ScheduledTaskAction -Execute (Join-Path $env:WINDIR "System32\wscript.exe") -WorkingDirectory $here `
        -Argument ("`"{0}`"" -f (Join-Path $here "remote.vbs"))
    $t1 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 30)
    $t2 = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 100) -MultipleInstances IgnoreNew
    $pri = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $act -Trigger @($t1, $t2) -Settings $set -Principal $pri `
        -Description "관리자 '홍보 현황'의 다시 실행 명령 확인(30분마다) — $here\remote.ps1" -Force | Out-Null
    Write-Host "작업 스케줄러에 '$taskName' 등록 (30분마다, 창 없이)"
    exit 0
}
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "'$taskName' 해제"
    exit 0
}

$log = Join-Path $here "auto.log"
function Write-Log([string]$s) {
    $line = "{0} [원격] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $s
    Write-Host $line
    $old = @(); if (Test-Path $log) { $old = @([IO.File]::ReadAllLines($log, $utf8)) }
    [IO.File]::WriteAllLines($log, [string[]](@($old + ($line -split "`r?`n")) | Select-Object -Last 300), $utf8)
}
$h = @{ Authorization = "Bearer " + (Get-Content (Join-Path $here "token.txt") -Raw).Trim(); "X-Requested-With" = "nara" }
try { $r = Invoke-RestMethod "$Api/blogbot/command" -Headers $h -TimeoutSec 20 } catch { exit 0 }   # 인터넷 없으면 조용히
$c = $r.command
if (-not $c) { exit 0 }

$steps = @{ all = "blog,shorts,cards,showcase,upload"; blog = "blog"; shorts = "shorts,upload"; cards = "cards,upload"; showcase = "showcase"; upload = "upload" }[$c.action]
if (-not $steps) { $steps = "upload" }
Write-Log ("명령 받음: {0}{1} ({2} {3})" -f $c.action, $(if ($c.force) { " 새로" } else { "" }), $c.by, $c.at)
$tmp = Join-Path $here "_step_remote.txt"
$argLine = ('/d /c powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{0}" -Steps {1}{2} > "{3}" 2>&1' -f (Join-Path $here "auto.ps1"), $steps, $(if ($c.force) { " -Force" } else { "" }), $tmp)
$si = New-Object Diagnostics.ProcessStartInfo "cmd.exe", $argLine   # 파이프 대신 파일 — playwright 데몬이 통로를 물고 멈추지 않게
$si.UseShellExecute = $false; $si.CreateNoWindow = $true
$p = [Diagnostics.Process]::Start($si); $p.WaitForExit()
$out = if (Test-Path $tmp) { [IO.File]::ReadAllText($tmp, [Text.Encoding]::UTF8) } else { "" }
$ok = $p.ExitCode -eq 0
$msg = if ($p.ExitCode -eq 4) { "다른 자동 실행이 돌고 있어 건너뜀 — 잠시 뒤 다시 눌러 주세요" } else { (($out.Trim() -split "`r?`n") | Select-Object -Last 2) -join " / " }
Write-Log ("명령 끝 (종료코드 {0})" -f $p.ExitCode)
try {
    $body = [Text.Encoding]::UTF8.GetBytes((@{ id = $c.id; ok = $ok; msg = $msg } | ConvertTo-Json -Compress))
    Invoke-RestMethod "$Api/blogbot/command" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body $body -TimeoutSec 20 | Out-Null
} catch { Write-Log "끝 보고 실패: $($_.Exception.Message)" }
exit 0
