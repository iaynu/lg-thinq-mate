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
| `start-demo-unified.bat` | unified (시도) | 서버 하나(8000). 216곳은 기본 경로, spec은 `/spec` 아래. 탭 2개: `travel.html`(216곳), `travel.html?scenario=spec&api=http://127.0.0.1:8000/spec`(spec). 발표 운영 주입은 `--api http://127.0.0.1:8000/spec`. 병합 전 시도라 발표는 both를 쓴다 |
| `start-demo-llm-unified.bat` | llm-unified | unified와 같은 서버 하나(8000)·탭 2개에 LLM을 켠다(`LLM_ENABLED=true`, `LLM_MODEL=claude-haiku-5-5`, `LLM_OUTPUT_MODE=plain`, `LLM_DAILY_BUDGET_USD=5`, `LLM_KEEPWARM=true`, `STT_ENGINE=openai`). 키 둘(OpenAI·Anthropic)을 입력 칸에 직접 붙여 넣는다(화면·파일에 남지 않음). 서버 창 시작 로그에 `LLM 켜짐, claude-haiku-5-5, 출력 plain`이 보이면 켜진 것. 끄려면 `stop-demo.bat` 뒤 `start-demo-unified.bat`으로 다시 켠다. LLM 리허설은 spec만 해 봤고 216곳 장면은 아직 안 해 봤다 |
| `start-demo-llm.bat` | llm | 포트 8000. spec + LLM 켜기(리허설 키트 값). 키 2개(OpenAI, Anthropic) 필요. STT_ENGINE=openai 는 이 프로필에서만 켜져요 |

모든 프로필은 `TTS_TIMEOUT_REST=off` 로 켜요. 새 안내 소리가 3.5초를 넘기는 일이 이어져도 서버가 30초 쉬지 않아서, 다음 안내는 다시 OpenAI 목소리를 시도해요.

PowerShell에서 직접: `.\scripts\demo\start-demo.ps1 -Profile llm`
옵션: `-DryRun`(단계만 보여 주고 아무것도 안 켬), `-NoBrowser`, `-SkipPull`, `-ApiPort`(spec·llm, 기본 8000), `-Places216Port`(기본 8001), `-WebPort`(기본 5500).

## 키는 어디에도 남지 않아요

키는 입력창(화면에 안 보임)으로만 받아서 이 실행의 환경 변수에만 넣어요.
파일, 로그, 명령 기록에 쓰지 않아요. 서버 창이 환경 변수로 물려받아 쓰고, 창을 닫으면 사라져요.
기록 파일(포트마다 하나, `.demo-pids-8000.json` 처럼)에는 창 번호, 포트, 시작 시각만 있어요.

## 안 될 때

- **포트 사용 중**: 이미 켜져 있다는 뜻이에요. `stop-demo.bat` 을 먼저 실행하세요. 그래도 안 되면 다른 프로그램이 8000/8001/5500 을 쓰는 거예요. 그 프로그램을 끄거나 `-ApiPort`, `-WebPort` 로 다른 번호를 쓰세요.
- **키가 틀림**: 서버 창에 인증 오류가 떠요. `stop-demo.bat` 후 다시 시작해서 키를 새로 넣으세요.
- **최신 코드 받기(pull) 실패**: 로컬에 고친 파일이 있거나 인터넷이 안 될 때예요. 안내가 나오면 `Y` 로 지금 코드로 계속하거나, 아무 키나 눌러 멈추세요. 급하면 `-SkipPull`.
- **server\.venv 없음**: `server` 폴더에서 가상환경을 먼저 만들어야 해요(개발 담당에게 문의).
- **브라우저가 안 열림**: 서버는 켜진 채예요. 주소를 직접 열면 돼요.
- **보안 정책으로 .ps1 실행 불가**: `.bat` 파일로 실행하세요(이번 실행에만 정책을 우회해요).
