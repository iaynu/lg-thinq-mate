# 시연 시작·종료 스크립트

시연 때 서버와 화면을 한 번에 켜고 끄는 도구예요. 윈도우에서 파일을 더블클릭하면 됩니다.

## 쓰는 법

1. `start-demo.bat` 더블클릭 (기본 프로필: spec)
2. 키를 물으면 붙여 넣고 Enter. 입력해도 화면에 안 보이는 게 정상이에요.
3. 창 2개(서버, 화면)가 뜨고 브라우저가 `http://127.0.0.1:5500/travel.html?scenario=spec` 을 열어요.
4. 끝낼 때는 `stop-demo.bat` 더블클릭. 이 스크립트가 띄운 창만 닫아요(켠 서버를 모두).

## 두 서버 함께(spec + 216곳)

`start-demo-both.bat` 더블클릭. 키는 한 번만 물어요.

- 서버 창 2개: spec 서버(8000), 216곳 서버(8001). 화면 서버 창은 하나(5500).
- 브라우저 탭 2개:
  - spec: `http://127.0.0.1:5500/travel.html?scenario=spec`
  - 216곳: `http://127.0.0.1:5500/travel.html?api=http://127.0.0.1:8001`
- 두 장면을 바꿀 때는 **브라우저 탭만 바꾸면 돼요.** 서버를 다시 켜지 않아요. 두 탭은 저장 칸이 따로라 서로 섞이지 않아요.
- 끝낼 때는 `stop-demo.bat` 한 번으로 세 창을 모두 닫아요.

## 프로필

| 파일 | 프로필 | 설명 |
|---|---|---|
| `start-demo.bat` | spec | 포트 8000. 규격 시나리오(TRAVEL_DEMO_SCENARIO=spec, STUB_MODE=m3,m7) + 음성은 미리 만든 파일(TTS openai, tts/pregen_texts_spec.txt) |
| `start-demo-places216.bat` | places216 | 포트 8001. 장소 216곳 시연(TRAVEL_DEMO_SCENARIO=places216, STUB_MODE=m3,m7, tts/pregen_texts_places216.txt). 화면은 `?api=http://127.0.0.1:8001` 로 열려요 |
| `start-demo-both.bat` | both | 위 둘을 함께(8000 + 8001). 키 한 번 |
| `start-demo-unified.bat` | unified | 서버 하나(8000). 216곳은 기본 경로, spec은 `/spec` 아래(#160으로 병합됨). 탭 2개: `travel.html`(216곳), `travel.html?scenario=spec&api=http://127.0.0.1:8000/spec`(spec). 발표 운영 주입은 `--api http://127.0.0.1:8000/spec`. **LLM 값은 넣지 않는다**(LLM을 켜려면 `start-demo-llm-unified.bat`). 발표 기본 구성은 리허설 문서대로 both |
| `start-demo-llm-unified.bat` | llm-unified | unified와 같은 서버 하나(8000)·탭 2개에 LLM을 켠다(`LLM_ENABLED=true`, `LLM_MODEL=claude-haiku-5-5`, `LLM_OUTPUT_MODE=plain`, `LLM_DAILY_BUDGET_USD=5`, `LLM_KEEPWARM=true`, `STT_ENGINE=openai`). 키 둘(OpenAI·Anthropic)을 입력 칸에 직접 붙여 넣는다(화면·파일에 남지 않음). 서버 창 시작 로그에 `LLM 켜짐, claude-haiku-5-5, 출력 plain`이 보이면 켜진 것. 끄려면 `stop-demo.bat` 뒤 `start-demo-unified.bat`으로 다시 켠다. LLM 리허설은 spec만 해 봤고 216곳 장면은 아직 안 해 봤다 |
| `start-demo-llm.bat` | llm | 포트 8000. spec + LLM 켜기(리허설 키트 값). 키 2개(OpenAI, Anthropic) 필요. STT_ENGINE=openai 는 이 프로필에서만 켜져요 |

모든 프로필은 `TTS_TIMEOUT_REST=off` 로 켜요. 새 안내 소리가 3.5초를 넘기는 일이 이어져도 서버가 30초 쉬지 않아서, 다음 안내는 다시 OpenAI 목소리를 시도해요.

PowerShell에서 직접: `.\scripts\demo\start-demo.ps1 -Profile llm`
옵션: `-DryRun`(단계만 보여 주고 아무것도 안 켬), `-NoBrowser`, `-SkipPull`, `-ApiPort`(spec·llm, 기본 8000), `-Places216Port`(기본 8001), `-WebPort`(기본 5500).

## 키는 어디에도 남지 않아요

키는 이 순서로 찾아요: 이미 있는 환경 변수 → 저장소 루트 `.env`(`.env.example`을 복사해 주인이 직접 값을 넣어요) → 둘 다 없을 때만 입력창(화면에 안 보임).
`.env`는 서버 창의 `python -m scripts.serve`가 시작 때 키 이름만 읽어요(이미 있는 환경 변수를 덮어쓰지 않아요). 화면에는 "설정됨"과 이름만 나와요.
입력창으로 받은 키는 이 실행의 환경 변수에만 넣고 파일, 로그, 명령 기록에 쓰지 않아요. 서버 창이 물려받아 쓰고, 창을 닫으면 사라져요.
서버 창 시작 로그의 `키 상태: OPENAI_API_KEY 설정됨, ANTHROPIC_API_KEY 없음` 한 줄로 빠진 키를 볼 수 있어요.
기록 파일(포트마다 하나, `.demo-pids-8000.json` 처럼)에는 창 번호, 포트, 시작 시각만 있어요.

## 안 될 때

- **포트 사용 중**: 이미 켜져 있다는 뜻이에요. `stop-demo.bat` 을 먼저 실행하세요. 그래도 안 되면 다른 프로그램이 8000/8001/5500 을 쓰는 거예요. 그 프로그램을 끄거나 `-ApiPort`, `-WebPort` 로 다른 번호를 쓰세요.
- **키가 틀림**: 서버 창에 인증 오류가 떠요. `stop-demo.bat` 후 다시 시작해서 키를 새로 넣으세요.
- **최신 코드 받기(pull) 실패**: 로컬에 고친 파일이 있거나 인터넷이 안 될 때예요. 안내가 나오면 `Y` 로 지금 코드로 계속하거나, 아무 키나 눌러 멈추세요. 급하면 `-SkipPull`.
- **server\.venv 없음**: `server` 폴더에서 가상환경을 먼저 만들어야 해요(개발 담당에게 문의).
- **브라우저가 안 열림**: 서버는 켜진 채예요. 주소를 직접 열면 돼요.
- **보안 정책으로 .ps1 실행 불가**: `.bat` 파일로 실행하세요(이번 실행에만 정책을 우회해요).

## LLM을 켠 채 216곳으로 시연하기

**`start-demo-llm-unified.bat` 한 번이면 됩니다**(#167로 병합됨, `start-demo.ps1 -Profile llm-unified`). unified와 같은 서버 하나(8000)·탭 2개에 LLM을 더해 켭니다.

| 프로필(bat) | 장면 | LLM |
|---|---|---|
| `start-demo-llm.bat` (`llm`) | spec만 (포트 8000) | 켬 |
| `start-demo-unified.bat` (`unified`) | 216곳 + `/spec` (포트 8000) | 안 켬 |
| `start-demo-llm-unified.bat` (`llm-unified`) | 216곳 + `/spec` (포트 8000) | 켬 (`LLM_ENABLED=true`, `LLM_MODEL=claude-haiku-5-5`, `LLM_OUTPUT_MODE=plain`, `LLM_DAILY_BUDGET_USD=5`, `LLM_KEEPWARM=true`, `STT_ENGINE=openai`) |
| `start-demo-both.bat` (`both`) | spec(8000) + 216곳(8001) | 안 켬 |

켜는 순서:
1. 이미 켠 창이 있으면 `stop-demo.bat`로 닫는다.
2. `git pull --ff-only`(main에 #167이 들어 있어야 한다).
3. `start-demo-llm-unified.bat`를 더블클릭한다. 키 두 개(OpenAI, Anthropic)를 물으면 **입력 칸에 직접 붙여 넣는다**(화면·파일·기록에 남지 않는다. 키 값은 이 문서나 저장소에 쓰지 않는다).
4. 브라우저가 탭 둘을 연다: 216곳 `travel.html`, spec `travel.html?scenario=spec&api=http://127.0.0.1:8000/spec`.

**켜졌는지 확인(서버 창 시작 로그):**
- `시연 시나리오 unified: …; /spec 아래: …`
- `LLM 켜짐, claude-haiku-5-5, 출력 plain`
- `LLM 연결 유지 120초, 데우기 20초마다`
- `LLM 꺼짐`이 보이면 멈추고 다시 띄운다(키가 비었거나 값이 안 들어간 것).

LLM 상태는 서버 프로세스에 하나라 216곳 탭과 `/spec` 탭에 **함께** 적용됩니다.

**끄는 법:** `stop-demo.bat`로 닫은 뒤 `start-demo-unified.bat`(LLM 없음)으로 다시 켠다. 다시 켜면 서버 메모리가 비어 세션·여행이 사라지니 **발표 시작 전에만** 하고, 탭을 새로 고친 뒤 같은 장면의 탭은 하나만 연다.

**주의(검증 범위):** LLM 리허설 키트의 판정(중앙값·시간 초과·위험 실행 0건)은 **spec 서버**로만 했다. unified(216곳 장면)에서 LLM을 켠 채의 리허설은 아직 없다. 발표에서 쓰려면 리허설 한 번이 필요하다.

### 되돌릴 길: bat 없이 서버 창을 직접 띄우는 방법

bat이 안 될 때만 쓴다(같은 값을 손으로 넣는다). 키는 사람이 직접 입력한다.

1. `stop-demo.bat`로 이미 켠 창을 닫는다.
2. 새 PowerShell 창에서(저장소 폴더 기준):

```powershell
cd C:\Users\user\orca\lg-thinq-mate
git pull --ff-only
cd server
.\.venv\Scripts\Activate.ps1
$env:TRAVEL_DEMO_SCENARIO = 'unified'
$env:STUB_MODE = 'm3,m7'
$env:TTS_ENGINE = 'openai'
$env:TTS_PREGEN_DIR = 'tts_pregen'
$env:TTS_PREGEN_TEXTS = 'tts/pregen_texts_all.txt'
$env:TTS_CACHE_MB = '384'
$env:TTS_TIMEOUT_REST = 'off'
$env:STT_ENGINE = 'openai'
$env:LLM_ENABLED = 'true'
$env:LLM_MODEL = 'claude-haiku-5-5'
$env:LLM_OUTPUT_MODE = 'plain'
$env:LLM_DAILY_BUDGET_USD = '5'
$env:LLM_KEEPWARM = 'true'
'LLM_THINKING','LLM_SDK_TIMEOUT_S','LLM_CONNECT_TIMEOUT_S','LLM_CALL_TIMEOUT_S','M2_TIMEOUT_S','NLU_PROVIDER','ANTHROPIC_LOG' | ForEach-Object { Remove-Item "Env:$_" -ErrorAction SilentlyContinue }
# 키 두 개: 입력해도 화면에 안 보이고 명령 기록에 남지 않는다
$o = Read-Host 'OpenAI 키' -AsSecureString;    $env:OPENAI_API_KEY    = [System.Net.NetworkCredential]::new('', $o).Password
$k = Read-Host 'Anthropic 키' -AsSecureString; $env:ANTHROPIC_API_KEY = [System.Net.NetworkCredential]::new('', $k).Password
python -m scripts.serve
```

3. 두 번째 PowerShell 창에서 화면 서버: `cd C:\Users\user\orca\lg-thinq-mate` → `python scripts\demo\web_with_proxy.py --port 5500 --bind 127.0.0.1` (화면 + 주행이 쓰는 /road 프록시. 예전 `python -m http.server`는 POST를 못 받아 주행이 멈춘다)
4. 브라우저 탭 두 개를 직접 연다: `http://127.0.0.1:5500/travel.html`(216곳), `http://127.0.0.1:5500/travel.html?scenario=spec&api=http://127.0.0.1:8000/spec`(spec).

로그 확인은 위와 같다(`LLM 켜짐, claude-haiku-5-5, 출력 plain`). 소리는 `TTS 미리 만든 소리: N개 올림, 0개 없음`이어야 한다. `TTS_CACHE_MB`는 384다(합친 목록 약 5,060개·약 298MB가 모두 올라간다. 서버 메모리는 소리만 약 +320MB, 256일 때보다 약 +90MB. 소리를 올리는 데 드는 시작 시간은 재 보지 않았다). 256으로 두면 "… TTS_CACHE_MB(256MB)를 넘어 올리지 못했다" 줄이 뜨고 목록 끝쪽 문장이 실시간 소리로 간다. 끄는 법: 서버 창에서 Ctrl+C 후 `start-demo-unified.bat`으로 다시 켠다.
