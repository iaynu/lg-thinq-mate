<#
.SYNOPSIS
  start-demo 로 연 서버 창과 화면 창만 끕니다(다른 파이썬·창은 건드리지 않아요).
.DESCRIPTION
  사용법: .\stop-demo.ps1 [-DryRun]
  start-demo 가 포트마다 적어 둔 PID 파일(.demo-pids-<포트>.json, both면 8000·8001·5500 세 개)에 있는 창과
  그 안에서 도는 프로세스만 끕니다. 예전 이름(.demo-pids.json)도 읽어 끕니다.
#>
[CmdletBinding()]
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Step([string]$text) { Write-Host ("[시연] " + $text) -ForegroundColor Cyan }

Write-Host ''
Write-Host ('=== 시연 끄기' + $(if ($DryRun) { ' (건조 실행: 아무것도 끄지 않아요)' } else { '' }) + ' ===') -ForegroundColor Green

Write-Step '1/3 켜 둔 창 목록 읽기'
$files = @(Get-ChildItem -LiteralPath $ScriptDir -Filter '.demo-pids*.json' -Force -ErrorAction SilentlyContinue)
if ($files.Count -eq 0) {
    Write-Host '켜 둔 시연 창 기록이 없어요. 이미 껐거나 start-demo 로 켠 적이 없어요. (다른 창은 건드리지 않았어요.)'
    exit 0
}

Write-Step ('2/3 창과 그 안의 프로세스 끄기 (기록 ' + $files.Count + '개)')
$unreadable = @()
foreach ($file in $files) {
    try { $record = Get-Content -LiteralPath $file.FullName -Raw | ConvertFrom-Json }
    catch { Write-Host ('    ' + $file.Name + ': 읽지 못했어요. 창을 직접 닫아 주세요.') -ForegroundColor Yellow; $unreadable += $file; continue }
    $started = $null
    try { $started = [datetime]::Parse($record.started) } catch { $started = $null }
    # 새 기록은 pid 하나(role·port), 예전 기록은 server_pid·web_pid 두 개
    $entries = @()
    if ($record.pid) { $entries += , @(($(if ($record.role -eq 'web') { '화면 창' } else { '서버 창' }) + ' ' + $record.port), $record.pid) }
    if ($record.server_pid) { $entries += , @('서버 창', $record.server_pid) }
    if ($record.web_pid) { $entries += , @('화면 창', $record.web_pid) }
    foreach ($entry in $entries) {
        $label = $entry[0]
        $targetId = $entry[1]
        $proc = Get-Process -Id $targetId -ErrorAction SilentlyContinue
        # 같은 번호를 다른 프로그램이 이어 썼을 수 있어, 파워셸이고 켠 시각 뒤에 시작한 것만 끈다
        if (-not $proc -or $proc.ProcessName -notmatch '^(powershell|pwsh)$') { Write-Host ('    ' + $label + ': 이미 꺼져 있어요.'); continue }
        if ($started -and $proc.StartTime -lt $started.AddMinutes(-2)) { Write-Host ('    ' + $label + ': 번호가 다른 프로그램에 쓰이고 있어 건드리지 않았어요.'); continue }
        if ($DryRun) { Write-Host ('    (건조 실행) ' + $label + ' PID ' + $targetId + ' 와 그 아래 프로세스를 끌 거예요.'); continue }
        & taskkill.exe /PID $targetId /T /F | Out-Null
        Write-Host ('    ' + $label + ' 껐어요.')
    }
}

Write-Step '3/3 기록 파일 지우기'
foreach ($file in $files) {
    if ($unreadable -contains $file) { continue }
    if ($DryRun) { Write-Host ('    (건조 실행) ' + $file.Name + ' 을 지울 거예요.') }
    else { Remove-Item -LiteralPath $file.FullName -Force; Write-Host ('    ' + $file.Name + ' 지웠어요.') }
}
Write-Host ''
Write-Host '끝났어요.' -ForegroundColor Green
