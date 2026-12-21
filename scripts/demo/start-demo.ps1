<#
.SYNOPSIS
  시연 서버와 화면 서버(5500)를 한 번에 켭니다. spec·llm은 8000, places216은 8001, both는 둘 다(8000 + 8001).
.DESCRIPTION
  사용법: .\start-demo.ps1 [-Profile spec|places216|llm|both|unified|llm-unified] [-DryRun]
  both: 키를 한 번만 묻고 spec 서버(8000)와 216곳 서버(8001)를 함께 켭니다. 화면 서버는 하나이고,
  브라우저 탭 두 개(spec: travel.html?scenario=spec, 216곳: travel.html?api=http://127.0.0.1:8001)를 엽니다.
  unified(시도): 서버 하나(8000). 216곳은 기본 경로, spec은 /spec 아래. 탭 두 개(216곳: travel.html,
  spec: travel.html?scenario=spec&api=http://127.0.0.1:8000/spec).
  llm-unified: unified와 같은 서버 하나(8000, 탭 둘)에 llm과 같은 LLM 값을 더해 켭니다(키 둘: OpenAI, Anthropic).
  -DryRun 은 아무것도 켜지 않고 단계만 보여 줍니다(키는 가짜 값으로 대신하고 화면에 내지 않습니다).
  키(OpenAI, llm이면 Anthropic도)는 이 순서로 찾습니다: 이미 있는 환경 변수 → 저장소 루트 .env(서버가 시작 때
  읽습니다, server/app/envfile.py) → 없으면 Read-Host -AsSecureString 으로 받아 이 창의 환경 변수에만 넣습니다.
  파일·로그·명령 기록·화면에 키 값을 남기지 않습니다(이름과 "설정됨"만 보입니다).
#>
[CmdletBinding()]
param(
    [ValidateSet('spec', 'places216', 'llm', 'both', 'unified', 'llm-unified')][string]$Profile = 'spec',
    [switch]$DryRun,
    [switch]$NoBrowser,
    [switch]$SkipPull,
    [int]$ApiPort = 8000,
    [int]$Places216Port = 8001,
    [int]$WebPort = 5500
)

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir '..\..')).Path
$ServerDir = Join-Path $RepoRoot 'server'
$WebDir = Join-Path $RepoRoot 'web\demo'
$VenvPython = Join-Path $ServerDir '.venv\Scripts\python.exe'
$PageBase = "http://127.0.0.1:$WebPort/travel.html"

# 켤 서버 목록. 프로필마다 포트와 화면 주소가 정해져 있다(216곳은 8001, 화면은 ?api=로 붙는다).
$Servers = @()
$ExtraPages = @()   # 서버 하나가 화면 둘을 낼 때(unified: /spec 아래 spec 화면)
if ($Profile -in @('spec', 'both')) { $Servers += [pscustomobject]@{ Profile = 'spec'; Port = $ApiPort; Page = "${PageBase}?scenario=spec" } }
if ($Profile -eq 'llm') { $Servers += [pscustomobject]@{ Profile = 'llm'; Port = $ApiPort; Page = "${PageBase}?scenario=spec" } }
if ($Profile -in @('unified', 'llm-unified')) {
    $Servers += [pscustomobject]@{ Profile = $Profile; Port = $ApiPort; Page = "${PageBase}" }
    $ExtraPages += ("${PageBase}?scenario=spec&api=http://127.0.0.1:" + $ApiPort + "/spec")
}
if ($Profile -in @('places216', 'both')) { $Servers += [pscustomobject]@{ Profile = 'places216'; Port = $Places216Port; Page = ("${PageBase}?api=http://127.0.0.1:" + $Places216Port) } }

# 포트마다 PID 파일 하나(.demo-pids-<포트>.json). 창 번호·포트·시작 시각만 적는다(키·설정 값은 적지 않는다).
function Save-PidRecord([int]$port, [string]$role, $windowPid, [string]$profileName) {
    $PidFile = Join-Path $ScriptDir ('.demo-pids-' + $port + '.json')
    $record = [ordered]@{ started = (Get-Date).ToString('s'); role = $role; port = $port; pid = $windowPid; profile = $profileName }
    ($record | ConvertTo-Json) | Set-Content -LiteralPath $PidFile -Encoding UTF8
}

function Write-Step([string]$text) { Write-Host ("[시연] " + $text) -ForegroundColor Cyan }
function Write-Dry([string]$text) { Write-Host ("  (건조 실행) " + $text) -ForegroundColor DarkYellow }
function Stop-WithMessage([string]$text) { Write-Host ("[멈춤] " + $text) -ForegroundColor Red; exit 1 }
if ($ApiPort -eq $Places216Port) { Stop-WithMessage '-ApiPort 와 -Places216Port 가 같아요. 다른 번호를 주세요.' }

# 바뀌지 않게 지워 두는 환경 변수. 앞에서 다른 값을 넣어 두었어도 이 시연은 아래 프로필 값만 씁니다.
$ClearVars = @(
    'PORT', 'TRAVEL_FIXTURE', 'TRAVEL_DEMO_SCENARIO', 'TRAVEL_DEMO_FLOW', 'STUB_MODE',
    'TTS_ENGINE', 'TTS_PREGEN_DIR', 'TTS_PREGEN_TEXTS', 'TTS_CACHE_MB', 'TTS_TIMEOUT_REST', 'STT_ENGINE',
    'LLM_ENABLED', 'LLM_MODEL', 'LLM_OUTPUT_MODE', 'LLM_DAILY_BUDGET_USD', 'LLM_KEEPWARM',
    'LLM_THINKING', 'LLM_SDK_TIMEOUT_S', 'LLM_CONNECT_TIMEOUT_S', 'LLM_CALL_TIMEOUT_S', 'M2_TIMEOUT_S',
    'NLU_PROVIDER', 'ANTHROPIC_LOG', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY'
)
$KeyNames = @('OPENAI_API_KEY', 'ANTHROPIC_API_KEY')

function Set-ProfileEnv([string]$name) {
    # 앞 서버의 값이 남지 않게 시연 이름을 먼저 비운다(키는 비우지 않는다)
    foreach ($key in $ClearVars) { if ($KeyNames -notcontains $key) { Remove-Item -Path ("Env:" + $key) -ErrorAction SilentlyContinue } }
    $values = [ordered]@{}
    if ($name -eq 'places216') {
        $values['TRAVEL_DEMO_SCENARIO'] = 'places216'
        $values['TTS_PREGEN_TEXTS'] = 'tts/pregen_texts_places216.txt'
    } elseif ($name -in @('unified', 'llm-unified')) {
        $values['TRAVEL_DEMO_SCENARIO'] = 'unified'
        # 합친 목록(unified + 열거 3,437문장, make_all_pregen_texts.py). 소리 폴더가 없거나 일부만 있으면 없는 문장은 실시간으로 간다
        $values['TTS_PREGEN_TEXTS'] = 'tts/pregen_texts_all.txt'
    } else {
        $values['TRAVEL_DEMO_SCENARIO'] = 'spec'
        $values['TTS_PREGEN_TEXTS'] = 'tts/pregen_texts_spec.txt'
    }
    $values['STUB_MODE'] = 'm3,m7'
    $values['TTS_ENGINE'] = 'openai'
    $values['TTS_PREGEN_DIR'] = 'tts_pregen'
    # 합친 목록의 소리는 3,587개(약 211MB)에 #206의 귀가 경우별 문장 1,473개를 더해 약 5,060개, 약 298MB다(파일당 평균 약 59KB).
    # 256MB면 목록 끝쪽(새 문장)이 빠진다. unified 계열은 384MB(전부 올라가고 메모리 약 +320MB, 256MB 때보다 약 +90MB). 상한은 512
    $values['TTS_CACHE_MB'] = $(if ($name -in @('unified', 'llm-unified')) { '384' } else { '128' })
    # 시연: 소리 시간 초과가 이어져도 쉬지 않는다(쉬면 30초 동안 새 안내가 모두 브라우저 목소리가 된다)
    $values['TTS_TIMEOUT_REST'] = 'off'
    if ($name -in @('llm', 'llm-unified')) {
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

# 4) 환경 변수 정리. 이미 있던 키는 6단계에서 그대로 쓰도록 이 창 안에만 잠시 담아 둔다(값은 내지 않는다)
$PresetKeys = @{}
foreach ($name in $KeyNames) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if (-not [string]::IsNullOrWhiteSpace($value)) { $PresetKeys[$name] = $value }
}
Write-Step '4/9 이전에 넣어 둔 시연 환경 변수 지우기'
foreach ($name in $ClearVars) { Remove-Item -Path ("Env:" + $name) -ErrorAction SilentlyContinue }
Write-Host ('    ' + ($ClearVars.Count) + '개 이름을 비웠어요(키 포함).')

# 5) 프로필 설정
Write-Step ('5/9 프로필 확인: ' + $Profile)
foreach ($srv in $Servers) { Write-Host ('    ' + $srv.Profile + ' 서버: http://127.0.0.1:' + $srv.Port + ' / 화면: ' + $srv.Page) }
foreach ($page in $ExtraPages) { Write-Host ('    같은 서버의 화면: ' + $page) }

# 6) 키 받기
Write-Step '6/9 키 확인: 이미 있는 환경 변수 → 저장소 .env → 직접 입력 (값은 화면·파일·기록에 남기지 않아요)'
$NeededKeys = @('OPENAI_API_KEY')
if ($Profile -in @('llm', 'llm-unified')) { $NeededKeys += 'ANTHROPIC_API_KEY' }
$KeyLabels = @{ 'OPENAI_API_KEY' = 'OpenAI'; 'ANTHROPIC_API_KEY' = 'Anthropic' }
# .env에 값이 있는 이름만 받는다(값은 이 창으로 오지 않는다). 서버 창의 python -m scripts.serve 가 시작 때 .env를 읽는다
$InDotEnv = @()
if (Test-Path $VenvPython) {
    Push-Location $ServerDir
    try { $InDotEnv = @(& $VenvPython -m app.envfile --has @NeededKeys 2>$null | ForEach-Object { $_.Trim() }) } catch { $InDotEnv = @() }
    finally { Pop-Location }
}
foreach ($name in $NeededKeys) {
    if ($PresetKeys.ContainsKey($name)) {
        Set-Item -Path ("Env:" + $name) -Value $PresetKeys[$name]
        Write-Host ('    ' + $name + ': 설정됨(이미 있던 환경 변수)')
    } elseif ($InDotEnv -contains $name) {
        Write-Host ('    ' + $name + ': 설정됨(.env, 서버가 시작 때 읽어요)')
    } else {
        Set-Item -Path ("Env:" + $name) -Value (Read-SecretKey $KeyLabels[$name])
        Write-Host ('    ' + $name + $(if ($DryRun) { ': 건조 실행이라 가짜 값으로 대신했어요' } else { ': 입력 받음(값은 보여 주지 않아요)' }))
    }
}
$PresetKeys = $null

# 7) 서버 창(프로필마다 하나)
Write-Step ('7/9 서버 창 열기: python -m scripts.serve (' + (($Servers | ForEach-Object { $_.Port }) -join ', ') + ')')
foreach ($srv in $Servers) {
    if (-not $DryRun -and (Test-PortBusy $srv.Port)) { Stop-WithMessage ('포트 ' + $srv.Port + " 를 이미 쓰고 있어요. stop-demo 를 먼저 실행하거나 README의 '포트 사용 중' 항목을 봐 주세요.") }
}
if (-not $DryRun -and (Test-PortBusy $WebPort)) { Stop-WithMessage ("포트 $WebPort 를 이미 쓰고 있어요. stop-demo 를 먼저 실행하거나 README의 '포트 사용 중' 항목을 봐 주세요.") }
$MapPort = 8765   # 카카오맵 지도 창(화면 ride.js가 http://localhost:8765 로 불러온다. 이 주소가 카카오 개발자 앱의 Web 플랫폼에 등록돼 있어야 해요)
if (-not $DryRun -and (Test-PortBusy $MapPort)) { Stop-WithMessage ("포트 $MapPort 를 이미 쓰고 있어요. stop-demo 를 먼저 실행하거나 README의 '포트 사용 중' 항목을 봐 주세요.") }
$started = @()
foreach ($srv in $Servers) {
    Write-Host ('    [' + $srv.Profile + ' 서버, 포트 ' + $srv.Port + ']')
    Set-ProfileEnv $srv.Profile
    # 포트는 PORT 환경 변수로 준다(scripts/serve.py가 읽는다)
    $env:PORT = [string]$srv.Port
    Write-Host ('    PORT = ' + $srv.Port)
    $serverCommand = "Set-Location -LiteralPath '" + $ServerDir + "'; & '" + $VenvPython + "' -m scripts.serve"
    if ($DryRun) {
        Write-Dry ('새 PowerShell 창에서 실행: ' + $serverCommand)
    } else {
        # 키는 명령줄에 싣지 않는다. 새 창은 이 창의 환경 변수를 이어받는다.
        $serverProc = Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoExit -NoProfile -Command "' + $serverCommand + '"') -PassThru
        Save-PidRecord $srv.Port 'server' $serverProc.Id $srv.Profile
        $started += $srv
    }
}

# 키를 이 창에서 지운다: 이어서 여는 화면 서버 창이 키를 이어받지 않게
foreach ($name in $KeyNames) { Remove-Item -Path ("Env:" + $name) -ErrorAction SilentlyContinue }

# 8) 화면 서버 창
Remove-Item -Path Env:PORT -ErrorAction SilentlyContinue
Write-Step ('8/9 화면 서버 창 열기: python scripts\demo\web_with_proxy.py --port ' + $WebPort + ' (127.0.0.1만, 화면 + /road 프록시)')
$webCommand = "Set-Location -LiteralPath '" + $RepoRoot + "'; & '" + $VenvPython + "' scripts\demo\web_with_proxy.py --port " + $WebPort + " --bind 127.0.0.1"
if ($DryRun) {
    Write-Dry ('새 PowerShell 창에서 실행: ' + $webCommand)
} else {
    $webProc = Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoExit -NoProfile -Command "' + $webCommand + '"') -PassThru
    Save-PidRecord $WebPort 'web' $webProc.Id $Profile
}

# 8-2) 지도 창(팀원 시연의 demo_runtime/run.py와 같은 카카오맵 페이지, 키는 저장소 루트 .env의 KAKAO_JS_KEY를 스스로 읽는다)
Write-Step ('8-2/9 지도 창 열기: python -m travel.console --port ' + $MapPort + ' (카카오맵, 127.0.0.1만)')
$mapCommand = "Set-Location -LiteralPath '" + (Join-Path $RepoRoot 'demo_runtime') + "'; & '" + $VenvPython + "' -m travel.console --port " + $MapPort
if ($DryRun) {
    Write-Dry ('새 PowerShell 창에서 실행: ' + $mapCommand)
} else {
    $mapProc = Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoExit -NoProfile -Command "' + $mapCommand + '"') -PassThru
    Save-PidRecord $MapPort 'map' $mapProc.Id $Profile
}

# 9) 서버가 뜰 때까지 기다린 뒤 브라우저 열기(both면 216곳 탭을 먼저 열어 spec 탭이 앞에 오게)
Write-Step ('9/9 서버가 뜰 때까지 기다린 뒤 브라우저 열기: ' + ((@($Servers | ForEach-Object { $_.Page }) + $ExtraPages) -join ' , '))
if ($DryRun) {
    foreach ($srv in $Servers) { Write-Dry ('http://127.0.0.1:' + $srv.Port + ' 응답을 최대 60초 기다린 뒤 브라우저로 ' + $srv.Page + ' 을 열어요.') }
    foreach ($page in $ExtraPages) { Write-Dry ('같은 서버의 화면도 열어요: ' + $page) }
    Write-Host ''
    Write-Host '건조 실행이 끝났어요. 실제로 켜지 않았고 파일도 만들지 않았어요.' -ForegroundColor Green
    exit 0
}
foreach ($srv in $Servers) {
    if (Wait-Api ('http://127.0.0.1:' + $srv.Port) 60) {
        Write-Host ('    ' + $srv.Profile + ' 서버(' + $srv.Port + ')가 응답해요.')
    } else {
        Write-Host ($srv.Profile + ' 서버(' + $srv.Port + ')가 60초 안에 응답하지 않았어요. 서버 창의 오류 글을 확인해 주세요(키가 틀렸거나 포트 문제일 수 있어요). 창은 그대로 둘게요.') -ForegroundColor Yellow
    }
}
if (-not $NoBrowser) {
    $pages = @($Servers | ForEach-Object { $_.Page }) + $ExtraPages
    [array]::Reverse($pages)
    foreach ($page in $pages) {
        try { Start-Process $page } catch { Write-Host ('브라우저를 열지 못했어요. 직접 열어 주세요: ' + $page) -ForegroundColor Yellow }
        Start-Sleep -Milliseconds 800
    }
}
Write-Host ''
foreach ($srv in $Servers) { Write-Host ('시연 화면(' + $srv.Profile + '): ' + $srv.Page) -ForegroundColor Green }
foreach ($page in $ExtraPages) { Write-Host ('시연 화면(같은 서버): ' + $page) -ForegroundColor Green }
Write-Host '끄려면 stop-demo 를 실행하세요(켠 서버를 모두 꺼요).' -ForegroundColor Green
