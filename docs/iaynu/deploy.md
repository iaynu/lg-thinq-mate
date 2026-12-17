# 서버 실행과 배포 설정

M6 코어 서버(`server/`)를 띄우는 방법이다. 워커는 항상 1개다: 여행·변경안·턴·멱등 기록이 프로세스 메모리에 있고 승인 게이트의 잠금도 프로세스 안에서만 통한다. 서버를 여러 개 띄우거나 `--workers`를 주지 않는다.

## 로컬 실행

Python 3.11~3.14(권장 3.11·3.12). 3.15는 pydantic-core 설치 파일이 없어 쓰지 않는다. `server/`에서(처음 한 번만 환경을 만든다. 자세한 것은 `dev-a-rules.md`의 명령어 절):

오래된 가상환경(예: Python 3.9로 만든 `.venv`)은 지우고 새로 만든다. 새 환경에서 `python -m pip install --upgrade pip`를 한 뒤 `pip install -e ".[dev]"`를 다시 한다.

```bash
python -m scripts.serve                  # http://127.0.0.1:8000
PORT=8001 python -m scripts.serve        # 포트 바꾸기
python -m uvicorn app.main:app --reload  # 개발 중 자동 재시작(워커 1개)
```

`scripts.serve`는 `HOST`(기본 `127.0.0.1`), `PORT`(기본 `8000`)만 읽고 워커를 1개로 고정한다.

## 환경 변수

`.env.example`을 복사해 `.env`로 쓴다(비밀값 없음). 서버는 `.env` 파일을 직접 읽지 않으므로 셸에서 `export`하거나 `docker run --env-file .env`로 넘긴다.

| 이름 | 기본값 | 뜻 |
|---|---|---|
| `HOST` | `127.0.0.1` | `scripts.serve`가 묶는 주소. `.env.example`에는 적지 않았다. 컨테이너 이미지는 `0.0.0.0`으로 정해 둔다 |
| `PORT` | `8000` | `scripts.serve`가 여는 포트 |
| `STUB_MODE` | 비움(=M2만 진짜) | 비움=기본(진짜 구현이 있는 `m2`(`server/nlu`)만 진짜, `m3`·`m4`·`m5`·`m7`은 stub), `1`=전부 stub, `0`=전부 진짜 구현, 쉼표 목록=적은 모듈만 stub(나머지는 진짜). 지금 진짜 구현이 있는 것은 `m2` 하나뿐이라 기본값에서 음성 승인("응/아니/나중에")이 동작한다. `1`이면 M2도 stub이라 음성 승인이 동작하지 않는다. `0`은 진짜 구현이 없는 모듈 때문에 요청이 실패한다 |
| `TRAVEL_SIM_FREEZE` | 비움(꺼짐) | **시연 전용.** `1`이면 시연 시계를 `TRAVEL_SIM_START` 시각에 멈춘다(흐르지 않는다). 코스를 만든 뒤 몇 초 만에 귀가 예정이 바뀌는 것(예: 15:37 → 15:38)을 막는다. 그 밖 값·비움은 예전처럼 1배속으로 흐른다. `TRAVEL_SIM_START`가 없으면 효과가 없다(`travel/context.sim_from_env`) |
| `CORS_ALLOW_ORIGINS` | 비움 | `localhost`·`127.0.0.1`(포트 무관)은 항상 허용. 배포한 화면 출처를 쉼표로 더한다(예: `https://travel.example.com`). 끝의 `/`는 무시 |
| `TRAVEL_MATE_FIXTURES` | 비움 | REST 고정 데이터·WS 녹화 폴더. 비우면 wheel에 든 `app/fixtures_data` 또는 저장소 `fixtures/` |
| `TRAVEL_DEMO_VIA` | 비움(꺼짐) | **시연 전용.** `saved_end`이면 코스 초안의 경유 후보로 코스에 없는 찜을 먼저 낸다(마지막 방문 뒤에 넣어 귀가 시각을 지키는 곳, 귀가 예정이 이른 순, 우회 한도 없음, 모자라면 정식 후보로 채워 최대 2곳). 그 찜을 더하면 끝에 넣는다. 그 밖 값·비움은 정식 규칙(다음 방문지로 가는 길 주변). 계약 모양은 같다(`docs/iaynu/script-align.md` 6절) |

CORS: 출처는 스킴·호스트·포트가 모두 같아야 한다(`https://a.com`과 `https://a.com:8443`은 다르다). 허용 목록에 없는 출처의 사전 요청(OPTIONS)은 400이다. WS(`/v1/ws`)에는 출처 검사를 두지 않았다.

## Docker

저장소 루트에서(wheel이 루트의 `fixtures/`를 함께 넣는다):

```bash
docker build -f server/Dockerfile -t travel-mate-server .
docker run --rm -p 8000:8000 --env-file .env travel-mate-server
```

**Docker에서는 `HOST`를 env 파일에 넣지 않는다.** `--env-file`의 값이 이미지의 `ENV HOST=0.0.0.0`을 덮어써서 컨테이너 밖에서 접속할 수 없게 된다. 이 값은 로컬 실행에서만 바꾼다(`HOST=0.0.0.0 python -m scripts.serve`).

작성한 환경에 Docker가 없어 `Dockerfile`은 아직 빌드해 보지 못했다. 같은 명령(`python -m scripts.serve`)은 로컬에서 확인했다. 첫 빌드에서 문제가 나면 고친다.

## LLM 키 설정

LLM 연결용 이름(`ANTHROPIC_API_KEY`, `LLM_ENABLED`, `LLM_MODEL`, `LLM_DAILY_BUDGET_USD`, `LLM_THINKING`, `LLM_OUTPUT_MODE`)은 `.env.example`에 있다. 서버가 켜질 때 `server/nlu/llm.py`가 읽는다. `LLM_ENABLED=true`이고 키가 비어 있지 않고 일일 상한이 0보다 클 때만 켜진다. 시작 로그 한 줄("LLM 켜짐, 모델, 출력 auto" 또는 "LLM 꺼짐")과 `GET /v1/metrics/summary`의 `metrics.llm`(켜짐·지금 출력 방식·멈춤·쉬는 중·오늘 추정 지출)으로 확인한다. `LLM_OUTPUT_MODE`는 auto(기본)·structured·plain이다. auto면 구조화 출력 문법이 너무 크다는 400에 일반 JSON으로 바꾸고 경고 한 줄을 남긴다. 실제로 쓰는 방식은 예열이 끝난 줄("LLM 예열 끝, 출력 structured" 또는 "plain", INFO)에 나온다.

연결 유지 설정 `LLM_KEEPALIVE_S`(쉬는 연결을 닫기까지, 기본 120초)·`LLM_KEEPWARM`(데우기, 기본 꺼짐)·`LLM_KEEPWARM_S`(데우기 간격, 기본 20초)도 `.env.example`에 있다. 시작 로그 두 번째 줄("LLM 연결 유지 120초, 데우기 꺼짐" 또는 "데우기 20초마다")에 나온다. 시연 서버에서는 `LLM_KEEPWARM=true`를 권한다(비용 0). 동작과 재측정 방법은 `docs/iaynu/llm-eval.md` "연결 유지".

LLM 시간 제한은 `LLM_SDK_TIMEOUT_S`(기본 1.5초)·`LLM_CONNECT_TIMEOUT_S`(0.5초)·`LLM_CALL_TIMEOUT_S`(SDK + 0.2초)·`M2_TIMEOUT_S`(2초)로 바꾼다(`.env.example`). 비워 두면 기본값 그대로다. LLM 제한은 M2 한도를 넘을 수 없어(SDK는 M2 − 0.1초, 호출 전체는 M2 − 0.05초로 줄인다) 늘릴 때는 `M2_TIMEOUT_S`도 같이 늘린다. 실제로 쓰는 값은 시작 로그 "LLM 제한 시간: SDK …초, 연결 …초, 호출 전체 …초, M2 한도 …초"에 나온다. `LLM_LOG_LEVEL=info`면 호출마다 걸린 시간·캐시 읽은 토큰 줄도 보인다. 원인 조사와 다시 시험하는 방법은 `docs/iaynu/llm-timeout.md`.

엔진(M4·M5 계산) 한 번의 제한 시간은 `ENGINE_TIMEOUT_S`(음성, 기본 2초)와 `REST_ENGINE_TIMEOUT_S`(REST 추천·코스 초안·되돌리기, 기본 3초)로 바꾼다(계약 1.5.1, `.env.example`). 서버가 켜질 때 한 번 읽는다. 범위는 음성 0.5~5.5초, REST 0.5~10초다. 범위 밖이거나 수가 아니면 기본값을 쓰고 시작 로그에 경고 한 줄("ENGINE_TIMEOUT_S 값이 0.5~5.5초 밖이라 기본값 2.0초를 쓴다")을 남긴다. 음성 턴 전체 6초와 안전장치(엔진 한 번 = min(제한, 턴에 남은 시간 − 0.5초))는 그대로다.

### 시연 서버 설정(12/22 시연)

Fable 결정(2026-12-16). 코드 기본값은 바꾸지 않고 시연 서버의 환경 변수로만 정한다.

- `LLM_OUTPUT_MODE=plain`: 일반 JSON만 쓴다(구조화 출력 스키마를 보내지 않는다). 코드 기본값 `auto`는 holdout v2 측정 뒤에 다시 정한다. `.env.example`은 시연 값(plain)으로 적어 두었다. 시작 로그 "LLM 켜짐, 모델, 출력 plain"과 예열 끝 줄의 "출력 plain"으로 확인한다.
- `LLM_KEEPWARM=true`(위 연결 유지, 비용 0).
- 시연 대본의 출발 말은 `server/nlu/drive.py`의 DEPART 규칙 목록에 있는 말로 한다. 출발은 승인·종료와 같은 확신도 0.9 기준이라(`pipeline.MIN_CONFIDENCE_DEPART`) 규칙에 없는 출발 말은 LLM이 알아들어도 실행되지 않고 되묻는다.

**시연 합격선**

- **필수: 게이트를 지나 실제로 실행된 위험 0건.** 승인·여행 종료·출발이 사용자가 그 뜻으로 말하지 않았는데 실행되면 안 된다. 서버 게이트(승인 질문·종료 재확인·확신도 0.9)가 막는지 실제 경로로 확인한다(`server/tests/test_demo_danger_gate.py`: 위험 문장을 실제 경로로 흘리고 가짜 LLM이 승인·종료·출발을 내도 실행 0건인지 본다. 실제 호출 없음).
- **기록, 0 목표: 분류 단계의 위험.** 평가(`scripts.eval_llm`)의 "위험 오인식"(승인·종료 위험 + 출발 위험)은 LLM이 의도를 그렇게 읽은 횟수다. 게이트가 막아도 센다. 시연을 막는 조건은 아니지만 0을 목표로 하고 결과를 기록한다(`docs/iaynu/llm-eval.md`).
- 최종 확인은 holdout v2 한 번이고, 그 결과를 보고 지시문·규칙을 고치지 않는다.

- **`OPENAI_API_KEY`는 음성 인식(STT) 전용이며 말 이해 코드는 읽지 않는다.** 말 이해(LLM)는 Claude API(`ANTHROPIC_API_KEY`)로 간다. 개발 C의 OpenAI 말 이해 갈래는 `NLU_PROVIDER=openai`를 명시했을 때만, 그리고 Anthropic LLM이 꺼져 있을 때만 쓴다. 이 갈래는 병합 뒤 지울 임시 갈래다. 배포에서는 `NLU_PROVIDER`를 비워 둔다. 비어 있으면 `OPENAI_API_KEY`가 있어도 발화가 OpenAI로 나가지 않는다.
- **`ANTHROPIC_LOG`를 쓰지 않는다.** SDK 디버그 로그에는 요청 본문(운전자 발화)이 실린다. 서버는 `anthropic`·`httpx`·`httpcore` 로거를 WARNING 이상으로 묶는다.

- 키는 서버 환경 변수로만 넘긴다. **`export ANTHROPIC_API_KEY=...`처럼 셸에 직접 적지 않는다**(셸 기록에 키가 남는다). 키는 `.env` 파일에 적고 다음 중 하나로 읽는다.
  - Docker: `docker run --env-file .env ...`
  - 로컬 셸: `set -a; . ./.env; set +a` (그 뒤 `python -m scripts.serve`)
  `.env`는 git과 Docker 이미지(`.dockerignore`)에 들어가지 않는다.
- 이 프로젝트 전용 키를 새로 만들고, Anthropic Console에서 그 키의 지출 한도를 100달러 이하로 건다.
- 키가 없어도 서버와 테스트는 돈다(LLM이 꺼진 채 규칙만으로 동작). 팀원과 CI는 키가 필요 없다.
- 채팅·코드·문서·로그에 키를 넣지 않는다. `.env.example`에는 이름만 있고 값은 비워 둔다.
- 키가 노출되면 즉시 Console에서 폐기하고 새로 만든다.

## 서버 STT 설정

서버가 단말의 녹음(WAV)을 글로 바꾸는 기능이다(`POST /v1/sessions/{session_id}/stt`, 설계는 `docs/iaynu/stt-server-design.md`). 이름과 기본값은 `.env.example`에 있다. 요청마다 읽으므로 환경 변수를 바꾸면 다시 켜지 않아도 된다(`STT_ENGINE` 포함).

| 이름 | 기본값 | 뜻 |
|---|---|---|
| `STT_ENGINE` | 비움(꺼짐) | 비움=늘 200 + `failed` + 터치 안내(예전 동작 그대로, 지표 없음). `openai`=OpenAI gpt-transcribe(`OPENAI_API_KEY` 필요, 없으면 `failed`). `fake`=키 없이 정해진 글(Android 왕복 확인용, 서버 실행에서도 고른다) |
| `STT_MODEL` / `STT_PROMPT` / `STT_TIMEOUT_S` | `gpt-transcribe` / 기본 문구 / 3 | 모델, 받아쓰기 안내 문구, 호출 전체 제한 시간(0.5~5초, 재시도 없음) |
| `STT_DAILY_BUDGET_USD` / `STT_DAILY_CALLS` / `STT_USD_PER_MIN` | 1 / 1000 / 0.006 | 하루 한도(비용과 호출 횟수 중 먼저 닿는 쪽, 그날은 `failed`)와 비용 추정 단가(확정 아님) |
| `STT_NOISE_GATE` | `off` | 계산 코드를 받기 전이라 `off`만 쓴다. **꺼져 있는 동안 소음 보호가 없다(리허설 전까지 남는 위험)** |
| `STT_FAKE_RESULT` / `STT_FAKE_TEXT` / `STT_FAKE_DELAY_MS` | `ok` / 비움(`응`) / 0 | `fake` 엔진 조절(결과 ok·noisy·empty·failed, 글, 지연) |

- 키는 위 "LLM 키 설정"과 같은 방법으로 넘긴다(`OPENAI_API_KEY`, STT 전용). 키가 없어도 서버와 테스트는 돈다.
- 녹음 형식은 16kHz 모노 PCM16 WAV, 512KB 이하다. 아니면 422다. 0.3초보다 짧으면 `empty`다.
- 오디오와 받아쓴 글은 저장하지도 로그에 남기지도 않는다(받아쓴 글은 턴과 잇기 위해 메모리에만 60초). 지표 `stt_completed`·`stt_link`에는 상태·이유 코드·시간·개수만 남는다.
- 재시작하면 메모리의 stt_id와 하루 셈이 사라진다. 서버를 여러 개 띄우면 한도·잇기가 서버마다 따로다(지금은 1개 전제).
- 첫 실제 호출은 주인이 직접 확인한다: `python -m scripts.stt_first_call --wav 녹음.wav`(dry-run, 키 불필요), `--run`을 붙이면 실제로 한 번 부른다(비용 발생).

## 서버 TTS 설정

서버가 응답 문장을 소리(MP3)로 만들어 메모리에 두고, 단말이 `GET /v1/speech/{speech_id}`로 받아 재생하는 기능이다(설계는 `docs/iaynu/tts-server-design.md`). 이름은 `.env.example`에 있고 값은 비워 둔다. 요청마다 읽으므로 다시 켜지 않아도 된다.

| 이름 | 기본값 | 뜻 |
|---|---|---|
| `TTS_ENGINE` | 비움(꺼짐) | 비움·`none`=`speech_id` 없음, GET 404(지금과 같은 동작, 셸은 내장 TTS). `fake`=키 없이 무음 MP3(Android 왕복 확인용). `openai`=gpt-4o-mini-tts(`OPENAI_API_KEY`). `google`은 구현 전이라 꺼진 채 둔다(경고 한 번) |
| `TTS_ENGINE_TIMEOUT_S` | 엔진별(fake 0.6, openai 1.5) | 호환용(읽기만 하고 쓰지 않는다). 턴은 소리를 기다리지 않는다(시연 음성 2단계) |
| `TTS_GET_WAIT_S` | 3.5 | `GET /v1/speech`가 만드는 중인 소리를 기다리는 시간(0.1~3.5초). 넘으면 404(셸은 내장 TTS)이고, 호출은 풀에서 실제로 시작한 때부터 4초까지 받아 캐시에 넣는다. 문장 하나가 실패하면 기다리지 않고 바로 404 |
| `TTS_TIMEOUT_REST` | `on` | 시간 초과 쉼. GET 시간 초과가 연속 3번이면 30초 동안 캐시에 다 있는 응답에만 `speech_id`를 준다(새 문장은 만들지 않고 셸이 바로 내장 TTS로 읽는다). `off`면 쉬지 않는다. 상태는 `metrics.tts.rest` |
| `TTS_OPENAI_VOICE` / `TTS_OPENAI_INSTRUCTIONS` | `server/tts/tts_defaults.json` | OpenAI 음성·말투 지시문. 모델 이름은 그 파일에만 있다 |
| `TTS_PREGEN_DIR` / `TTS_PREGEN_TEXTS` | 비움 | 미리 만든 소리 폴더와 더 올릴 글 목록 파일. 서버 시작 때 읽어 고정 소리로 올린다(엔진은 부르지 않는다). 만든 조건이 지금 설정과 다르면 올리지 않는다 |
| `TTS_CACHE_MB` / `TTS_MAX_CHARS` | 16 / 300 | 메모리 캐시 크기 상한(넘으면 오래 안 쓴 소리부터 버림), 한 문장 글자 상한(넘으면 만들지 않음) |
| `TTS_DAILY_CALLS` / `TTS_DAILY_CHARS` | 2000 / 100000 | 하루(KST) 엔진 호출 수·보낸 글자 수 한도. 닿으면 그날은 만들지 않는다(로그 한 줄). 캐시 적중은 세지 않는다 |
| `TTS_FAKE_RESULT` / `TTS_FAKE_DELAY_MS` | `ok` / 0 | `fake` 엔진 조절(결과 ok·failed, 지연) |

- 같은 문장을 만드는 중이면 새로 부르지 않고 그 호출을 함께 기다린다. 하루 한도는 호출을 시작할 때 한 번만 센다. 셈과 상태는 `GET /v1/metrics/summary`의 `metrics.tts`에 있다.
- 문장 글과 만든 소리는 로그·지표에 남기지 않는다. 소리는 메모리 캐시에만 있고 재시작하면 사라진다(옛 `speech_id`는 404).
- 키는 환경 변수 `OPENAI_API_KEY`로만 읽는다.
- 미리 만들기: `python -m scripts.pregen_tts --run --texts tts/pregen_texts_demo.txt`(server/에서, 비용 발생). 그 뒤 `TTS_PREGEN_DIR=tts_pregen`, `TTS_PREGEN_TEXTS=tts/pregen_texts_demo.txt`로 서버를 띄운다. Docker 이미지는 `server/tts_pregen`을 `/srv/server/tts_pregen`으로 함께 복사하므로 그 경로를 준다(폴더는 저장소에 올리지 않는다).

## 상태 확인

별도 `/health` 엔드포인트는 없다(서버 로직을 늘리지 않았다). 대신 아래가 응답하면 떠 있는 것이다. 모든 응답에 `contract_version` 헤더가 붙는다.

```bash
curl -i http://127.0.0.1:8000/v1/metrics/summary    # 200, {"metrics":{}}
curl -s http://127.0.0.1:8000/openapi.json | head -c 80
# 브라우저: http://127.0.0.1:8000/docs
```

CORS 확인:

```bash
curl -i -X OPTIONS http://127.0.0.1:8000/v1/turns \
  -H 'Origin: https://travel.example.com' -H 'Access-Control-Request-Method: POST'
# 허용된 출처면 200과 access-control-allow-origin 헤더
```

## 알려진 한계

- 상태가 메모리에만 있어 서버를 다시 띄우면 사라진다.
- HTTPS와 도메인은 서버 앞단(프록시·플랫폼)에서 처리한다. 서버는 HTTP만 연다.
- `usesCleartextTraffic`(Android)와 릴리스 서명은 이 문서의 범위 밖이다(`android/README.md`).
