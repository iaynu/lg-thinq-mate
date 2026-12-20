<#
.SYNOPSIS
  시연 서버(8000)와 화면 서버(5500)를 한 번에 켭니다.
.DESCRIPTION
  사용법: .\start-demo.ps1 [-Profile spec|places216|llm] [-DryRun]
  -DryRun 은 아무것도 켜지 않고 단계만 보여 줍니다(키는 가짜 값으로 대신하고 화면에 내지 않습니다).
  키(OpenAI, llm이면 Anthropic도)는 Read-Host -AsSecureString 으로만 받아 이 창의 환경 변수에만 넣습니다.
  파일·로그·명령 기록·화면에 키를 남기지 않습니다.
#>
[CmdletBinding()]
param(
    [ValidateSet('spec', 'places216', 'llm')][string]$Profile = 'spec',
    [switch]$DryRun,
    [switch]$NoBrowser,
    [switch]$SkipPull,
    [int]$ApiPort = 8000,
    [int]$WebPort = 5500
)

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir '..\..')).Path
$ServerDir = Join-Path $RepoRoot 'server'
$WebDir = Join-Path $RepoRoot 'web\demo'
$VenvPython = Join-Path $ServerDir '.venv\Scripts\python.exe'
$PidFile = Join-Path $ScriptDir '.demo-pids.json'
$ApiUrl = "http://127.0.0.1:$ApiPort"
$PageUrl = "http://127.0.0.1:$WebPort/travel.html"

function Write-Step([string]$text) { Write-Host ("[시연] " + $text) -ForegroundColor Cyan }
function Write-Dry([string]$text) { Write-Host ("  (건조 실행) " + $text) -ForegroundColor DarkYellow }
function Stop-WithMessage([string]$text) { Write-Host ("[멈춤] " + $text) -ForegroundColor Red; exit 1 }

# 바뀌지 않게 지워 두는 환경 변수. 앞에서 다른 값을 넣어 두었어도 이 시연은 아래 프로필 값만 씁니다.
$ClearVars = @(
    'TRAVEL_FIXTURE', 'TRAVEL_DEMO_SCENARIO', 'TRAVEL_DEMO_FLOW', 'STUB_MODE',
    'TTS_ENGINE', 'TTS_PREGEN_DIR', 'TTS_PREGEN_TEXTS', 'TTS_CACHE_MB', 'STT_ENGINE',
    'LLM_ENABLED', 'LLM_MODEL', 'LLM_OUTPUT_MODE', 'LLM_DAILY_BUDGET_USD', 'LLM_KEEPWARM',
    'LLM_THINKING', 'LLM_SDK_TIMEOUT_S', 'LLM_CONNECT_TIMEOUT_S', 'LLM_CALL_TIMEOUT_S', 'M2_TIMEOUT_S',
    'NLU_PROVIDER', 'ANTHROPIC_LOG', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY'
)

function Set-ProfileEnv([string]$name) {
    $voice = @{
        TTS_ENGINE = 'openai'; TTS_PREGEN_DIR = 'tts_pregen'
        TTS_PREGEN_TEXTS = 'tts/pregen_texts_spec.txt'; TTS_CACHE_MB = '128'
    }
    $values = [ordered]@{}
    if ($name -eq 'places216') {
        $values['TRAVEL_FIXTURE'] = 'places216.json'
    } else {
        $values['TRAVEL_DEMO_SCENARIO'] = 'spec'
        $values['STUB_MODE'] = 'm3,m7'
    }
    foreach ($key in $voice.Keys) { $values[$key] = $voice[$key] }
    if ($name -eq 'llm') {
        # llm-rehearsal-kit-2026-12-21.md 1절의 값 그대로
        $values['STT_ENGINE'] = 'openai'
        $values['LLM_ENABLED'] = 'true'
        $values['LLM_MODEL'] = 'claude-haiku-5-5'
        $values['LLM_OUTPUT_MODE'] = 'plain'
        $values['LLM_DAILY_BUDGET_USD'] = '5'
        $values['LLM_KEEPWARM'] = 'true'
    }
    foreach ($key in $values.Keys) {
        Set-Item -Path ("Env:" + $key) -Value $values[$key]
        Write-Host ("    " + $key + " = " + $values[$key])
    }
}

# 키는 화면에 보이지 않게 받는다. 값은 돌려주기만 하고 어디에도 적지 않는다.
function Read-SecretKey([string]$label) {
    if ($DryRun) { return 'dryrun-fake-value' }
    $secure = Read-Host ($label + ' 키를 붙여 넣고 Enter (화면에 보이지 않아요)') -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ([string]::IsNullOrWhiteSpace($plain)) { Stop-WithMessage ($label + ' 키가 비어 있어요. 다시 실행해 주세요.') }
    return $plain
}

function Test-PortBusy([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect('127.0.0.1', $port, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(300)) { $client.EndConnect($async); return $true }
        return $false
    } catch { return $false } finally { $client.Close() }
}

function Wait-Api([string]$url, [int]$seconds) {
    $until = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $until) {
        try { Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true }
        catch {
            # 404 같은 응답이 와도 서버는 떠 있는 것이다
            if ($_.Exception.Response) { return $true }
            Start-Sleep -Milliseconds 700
        }
    }
    return $false
}

Write-Host ''
Write-Host ('=== 시연 켜기: 프로필 ' + $Profile + $(if ($DryRun) { ' (건조 실행: 아무것도 켜지 않아요)' } else { '' }) + ' ===') -ForegroundColor Green

# 1) 저장소 폴더로 이동
Write-Step ('1/9 저장소 폴더로 이동: ' + $RepoRoot)
Set-Location $RepoRoot

# 2) 최신 코드 받기
Write-Step '2/9 최신 코드 받기 (git pull --ff-only)'
if ($DryRun -or $SkipPull) {
    Write-Dry 'git pull --ff-only 는 건너뛰어요.'
} else {
    & git pull --ff-only
    if ($LASTEXITCODE -ne 0) {
        Write-Host '최신 코드를 받지 못했어요. 이 PC에 저장하지 않은 변경이 있거나, 인터넷이 안 되거나, 기록이 갈라졌을 수 있어요.' -ForegroundColor Yellow
        Write-Host '지금 있는 코드로 그대로 켜도 시연은 되지만, 최신이 아닐 수 있어요.' -ForegroundColor Yellow
        $answer = Read-Host '그래도 계속할까요? (Y = 계속, 그 밖의 키 = 멈추기)'
        if ($answer -notmatch '^[Yy]') { Stop-WithMessage '멈췄어요. README의 "pull 실패" 항목을 봐 주세요.' }
    }
}

# 3) 파이썬 환경 확인(서버 창은 이 환경의 python을 그대로 씁니다)
Write-Step '3/9 파이썬 환경 확인 (server\.venv)'
if (-not (Test-Path $VenvPython)) {
    if ($DryRun) { Write-Dry ('server\.venv 가 없어요(건조 실행이라 계속): ' + $VenvPython) }
    else { Stop-WithMessage ('server\.venv 가 없어요. server 폴더에서 한 번 python -m venv .venv 와 패키지 설치가 필요해요. 위치: ' + $VenvPython) }
} else {
    Write-Host ('    ' + $VenvPython)
}

# 4) 환경 변수 정리
Write-Step '4/9 이전에 넣어 둔 시연 환경 변수 지우기'
foreach ($name in $ClearVars) { Remove-Item -Path ("Env:" + $name) -ErrorAction SilentlyContinue }
Write-Host ('    ' + ($ClearVars.Count) + '개 이름을 비웠어요(키 포함).')

# 5) 프로필 설정
Write-Step ('5/9 프로필 설정: ' + $Profile)
Set-ProfileEnv $Profile

# 6) 키 받기
Write-Step '6/9 키 받기 (화면·파일·기록에 남기지 않아요)'
$env:OPENAI_API_KEY = Read-SecretKey 'OpenAI'
if ($Profile -eq 'llm') { $env:ANTHROPIC_API_KEY = Read-SecretKey 'Anthropic' }
if ($DryRun) { Write-Dry '키 입력은 건너뛰고 가짜 값으로 대신했어요. 값은 화면에 내지 않아요.' } else { Write-Host '    키를 받았어요(값은 보여 주지 않아요).' }

# 7) 서버 창
Write-Step ('7/9 서버 창 열기: python -m scripts.serve (' + $ApiUrl + ')')
if (-not $DryRun -and (Test-PortBusy $ApiPort)) { Stop-WithMessage ("포트 $ApiPort 를 이미 쓰고 있어요. stop-demo 를 먼저 실행하거나 README의 '포트 사용 중' 항목을 봐 주세요.") }
if (-not $DryRun -and (Test-PortBusy $WebPort)) { Stop-WithMessage ("포트 $WebPort 를 이미 쓰고 있어요. stop-demo 를 먼저 실행하거나 README의 '포트 사용 중' 항목을 봐 주세요.") }
$serverCommand = "Set-Location -LiteralPath '" + $ServerDir + "'; & '" + $VenvPython + "' -m scripts.serve"
$serverPid = $null
if ($DryRun) {
    Write-Dry ('새 PowerShell 창에서 실행: ' + $serverCommand)
} else {
    # 키는 명령줄에 싣지 않는다. 새 창은 이 창의 환경 변수를 이어받는다.
    $serverProc = Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoExit -NoProfile -Command "' + $serverCommand + '"') -PassThru
    $serverPid = $serverProc.Id
}

# 키를 이 창에서 지운다: 이어서 여는 화면 서버 창이 키를 이어받지 않게
foreach ($name in @('OPENAI_API_KEY', 'ANTHROPIC_API_KEY')) { Remove-Item -Path ("Env:" + $name) -ErrorAction SilentlyContinue }

# 8) 화면 서버 창
Write-Step ('8/9 화면 서버 창 열기: python -m http.server ' + $WebPort + ' (127.0.0.1만)')
$webCommand = "Set-Location -LiteralPath '" + $RepoRoot + "'; & '" + $VenvPython + "' -m http.server " + $WebPort + " --bind 127.0.0.1 --directory web\demo"
$webPid = $null
if ($DryRun) {
    Write-Dry ('새 PowerShell 창에서 실행: ' + $webCommand)
} else {
    $webProc = Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoExit -NoProfile -Command "' + $webCommand + '"') -PassThru
    $webPid = $webProc.Id
    # 끌 때 찾을 PID만 적는다(키·설정 값은 적지 않는다)
    $record = [ordered]@{ started = (Get-Date).ToString('s'); server_pid = $serverPid; web_pid = $webPid; profile = $Profile }
    ($record | ConvertTo-Json) | Set-Content -LiteralPath $PidFile -Encoding UTF8
}

# 9) 서버가 뜰 때까지 기다린 뒤 브라우저 열기
Write-Step ('9/9 서버가 뜰 때까지 기다린 뒤 브라우저 열기: ' + $PageUrl)
if ($DryRun) {
    Write-Dry ($ApiUrl + ' 응답을 최대 60초 기다린 뒤 브라우저로 ' + $PageUrl + ' 을 열어요.')
    Write-Host ''
    Write-Host '건조 실행이 끝났어요. 실제로 켜지 않았고 파일도 만들지 않았어요.' -ForegroundColor Green
    exit 0
}
if (Wait-Api $ApiUrl 60) {
    Write-Host '    서버가 응답해요.'
} else {
    Write-Host '서버가 60초 안에 응답하지 않았어요. 서버 창의 오류 글을 확인해 주세요(키가 틀렸거나 포트 문제일 수 있어요). 창은 그대로 둘게요.' -ForegroundColor Yellow
}
if (-not $NoBrowser) {
    try { Start-Process $PageUrl } catch { Write-Host ('브라우저를 열지 못했어요. 직접 열어 주세요: ' + $PageUrl) -ForegroundColor Yellow }
}
Write-Host ''
Write-Host ('시연이 켜졌어요. 화면: ' + $PageUrl + ' / 끄려면 stop-demo 를 실행하세요.') -ForegroundColor Green
