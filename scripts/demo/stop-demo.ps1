<#
.SYNOPSIS
  start-demo 로 연 서버 창과 화면 창만 끕니다(다른 파이썬·창은 건드리지 않아요).
.DESCRIPTION
  사용법: .\stop-demo.ps1 [-DryRun]
  start-demo 가 적어 둔 PID 파일(.demo-pids.json)에 있는 두 창과 그 안에서 도는 프로세스만 끕니다.
#>
[CmdletBinding()]
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PidFile = Join-Path $ScriptDir '.demo-pids.json'

function Write-Step([string]$text) { Write-Host ("[시연] " + $text) -ForegroundColor Cyan }

Write-Host ''
Write-Host ('=== 시연 끄기' + $(if ($DryRun) { ' (건조 실행: 아무것도 끄지 않아요)' } else { '' }) + ' ===') -ForegroundColor Green

Write-Step '1/3 켜 둔 창 목록 읽기'
if (-not (Test-Path -LiteralPath $PidFile)) {
    Write-Host '켜 둔 시연 창 기록이 없어요. 이미 껐거나 start-demo 로 켠 적이 없어요. (다른 창은 건드리지 않았어요.)'
    exit 0
}
try { $record = Get-Content -LiteralPath $PidFile -Raw | ConvertFrom-Json }
catch { Write-Host 'PID 파일을 읽지 못했어요. 파일을 지우고 창을 직접 닫아 주세요.' -ForegroundColor Yellow; exit 1 }

$started = $null
try { $started = [datetime]::Parse($record.started) } catch { $started = $null }

Write-Step '2/3 창과 그 안의 프로세스 끄기'
foreach ($entry in @(@('서버 창', $record.server_pid), @('화면 창', $record.web_pid))) {
    $label = $entry[0]
    $targetId = $entry[1]
    if (-not $targetId) { continue }
    $proc = Get-Process -Id $targetId -ErrorAction SilentlyContinue
    # 같은 번호를 다른 프로그램이 이어 썼을 수 있어, 파워셸이고 켠 시각 뒤에 시작한 것만 끈다
    if (-not $proc -or $proc.ProcessName -notmatch '^(powershell|pwsh)$') { Write-Host ('    ' + $label + ': 이미 꺼져 있어요.'); continue }
    if ($started -and $proc.StartTime -lt $started.AddMinutes(-2)) { Write-Host ('    ' + $label + ': 번호가 다른 프로그램에 쓰이고 있어 건드리지 않았어요.'); continue }
    if ($DryRun) { Write-Host ('    (건조 실행) ' + $label + ' PID ' + $targetId + ' 와 그 아래 프로세스를 끌 거예요.'); continue }
    & taskkill.exe /PID $targetId /T /F | Out-Null
    Write-Host ('    ' + $label + ' 껐어요.')
}

Write-Step '3/3 기록 파일 지우기'
if ($DryRun) { Write-Host '    (건조 실행) .demo-pids.json 을 지울 거예요.' }
else { Remove-Item -LiteralPath $PidFile -Force; Write-Host '    지웠어요.' }
Write-Host ''
Write-Host '끝났어요.' -ForegroundColor Green
