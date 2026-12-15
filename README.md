# JARVIS Voice AI Agent

LG전자 난제 프로젝트의 음성 모듈입니다. 브라우저에서 마이크를 열면 OpenAI Realtime API로 한국어 양방향 음성이 스트리밍됩니다. 음성 콘솔에서 자막, 마이크 상태, 세션 연결 기록과 첫 음성 스트림 지연을 확인할 수 있습니다.

음성 콘솔 상단에서 길목 로컬 시뮬레이터를 열어 자비스와 대화하고 공개 YouTube 영상의 장소를 찾아 저장할 수 있습니다. [길목 열기](http://127.0.0.1:5173/gilmok/) · [시연 순서](docs/GILMOK_DEMO.md)

## Windows에서 실행

Python 3.12와 Node.js 22.12 이상인 22 LTS, 24 LTS 또는 26 LTS가 필요합니다. 다음 명령은 프로젝트 루트에서 실행합니다. 이 작업 폴더에는 Python 3.12 가상 환경 `.venv`와 프런트엔드 의존성을 이미 준비했습니다. 새 작업 폴더에서는 아래 설치 명령을 사용합니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements-dev.txt
npm.cmd --prefix frontend ci
```

`.env.example`을 `.env`로 복사하고 `OPENAI_API_KEY`에 Realtime API를 사용할 수 있는 프로젝트 키를 입력합니다. 운영체제 환경변수의 값이 `.env`보다 우선합니다.

| 환경변수 | 기본값 | 용도 |
| --- | --- | --- |
| `OPENAI_API_KEY` | 빈 값 | FastAPI가 OpenAI 세션을 생성할 때 사용합니다. |
| `OPENAI_REALTIME_MODEL` | `gpt-realtime-2.1-mini` | 음성 입출력 모델을 선택합니다. |
| `OPENAI_REALTIME_VOICE` | `marin` | 세션의 음성을 선택합니다. |
| `WAKE_WORD` | `자비스` | 로컬 한국어 호출어를 설정합니다. |
| `WAKE_MODEL_PATH` | `.runtime/wake/vosk-model-small-ko-0.22` | 로컬 Vosk 모델 경로를 지정합니다. 상대 경로는 프로젝트 루트 기준입니다. |
| `JARVIS_TRAVEL_API_URL` | 빈 값 | 팀 여행 API의 기본 URL을 설정합니다. 비워 두면 모의 도구로 실행합니다. |
| `JARVIS_TRAVEL_API_TOKEN` | 빈 값 | 팀 API의 Bearer 인증 토큰입니다. FastAPI에서 읽습니다. |
| `VIDEO_ANALYSIS_MODE` | `live` | 영상 속 장소 찾기 방식입니다. `live`, `precomputed`, `hybrid`, `public_info` 중 하나입니다. |

터미널 두 개에서 각 명령을 실행하고 [음성 콘솔](http://127.0.0.1:5173)을 엽니다.

```powershell
# 터미널 1
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload --reload-dir backend

# 터미널 2
npm.cmd --prefix frontend run dev
```

**음성 세션 시작**을 선택한 뒤 브라우저의 마이크 권한을 허용합니다. 키를 변경했으면 FastAPI를 재시작하고 콘솔의 **서버 상태 다시 확인**을 누릅니다. 마이크 접근은 localhost 또는 HTTPS에서 동작합니다.

시연용 단일 서버는 `npm.cmd --prefix frontend run build`로 프런트엔드를 빌드한 뒤 FastAPI만 실행합니다. [시연 페이지](http://127.0.0.1:8000)와 [API 문서](http://127.0.0.1:8000/docs)가 같은 로컬 서버에서 열립니다.

## 한국어 호출어 사용

이 작업 폴더에는 모델을 설치해 두었습니다. 새 작업 폴더에서는 공식 한국어 Vosk 모델을 한 번 내려받습니다. [Vosk 한국어 모델 목록](https://alphacephei.com/vosk/models)

```powershell
New-Item -ItemType Directory -Path .runtime\wake -Force | Out-Null
curl.exe --fail --location --retry 2 --max-time 300 --output .runtime\wake\vosk-model-small-ko-0.22.zip https://alphacephei.com/vosk/models/vosk-model-small-ko-0.22.zip
if ($LASTEXITCODE -ne 0) { throw 'Vosk 모델 다운로드에 실패했습니다.' }
Expand-Archive -LiteralPath .runtime\wake\vosk-model-small-ko-0.22.zip -DestinationPath .runtime\wake -Force
```

로컬 콘솔에서 **호출어 켜기**를 누르고 마이크 권한을 허용한 뒤 “자비스”라고 부릅니다. “자비스, 오늘 여행 일정을 알려줘”처럼 한 문장으로 말할 수도 있습니다. 대기 중 오디오는 이 PC의 로컬 모델에서 처리합니다. 호출되고 나면 시작된 세션의 WebRTC 연결로 발화를 전달합니다.

응답이 끝난 뒤 60초 동안 발화가 없으면 세션이 닫히고, 호출어가 켜져 있을 때 로컬 대기로 돌아갑니다. **호출어 끄기**로 대기 중 마이크를 닫을 수 있습니다. **음성 세션 시작** 버튼으로 직접 연결할 수도 있습니다.

## 모의 여행 Agent 사용

음성 세션을 열고 **모의 도구 연결됨**이 표시되면 아래 순서로 말합니다. 각 답변이 끝난 뒤 다음 문장을 말하면 같은 세션에서 앞서 조회한 장소를 참조할 수 있습니다.

1. “강릉에 저장해 둔 카페가 있나요?”
2. “첫 번째 카페에 주차할 수 있어요?”
3. “그 카페를 지금 경로에 경유지로 추가해 주세요.”
4. 변경 안내와 **승인 대기**가 표시되면 “네, 진행해 주세요”라고 말합니다. 철회하려면 “취소해 주세요”라고 말합니다.
5. “현재 경로의 경유지는 어디예요?”라고 다시 확인합니다.

**연결·도구 기록**에서 조회, 승인 대기, 실행 결과를 확인할 수 있습니다. 데모의 장소·일정·메시지와 경로는 현재 음성 세션에만 보관합니다. [도구 및 승인 명세](docs/API_CONTRACT.md)

## 능동 알림 시연

1. 콘솔 하단의 **능동 알림 켜기**를 누릅니다.
2. **저장 장소 접근**을 고르고 **이벤트 보내기**를 누릅니다. 음성 세션이 대기 상태라면 자동으로 연결하고 자비스가 가까운 모의 저장 장소를 먼저 안내합니다.
3. “네, 거기로 가 주세요”라고 답하면 경유지 변경안을 확인할 수 있습니다. 적용하려면 변경안 안내가 끝난 뒤 “네, 진행해 주세요”라고 답합니다.
4. **새 메시지**를 보내고 내용이 궁금하면 “새 메시지 내용을 읽어 줘”라고 말합니다. 같은 메시지를 다시 보내면 **중복 제외**가 표시됩니다.

사용자가 말하는 중, 자비스가 응답하는 중, 또는 변경안 승인 중에는 새 알림이 대기합니다. 시연 버튼은 모의 GPS 좌표나 모의 이벤트를 보냅니다. 외부 모듈에서 이벤트를 넣는 방법은 API 명세에 있습니다. [이벤트 연동 명세](docs/API_CONTRACT.md#phase-4-외부-이벤트)

## 팀 API 연결 및 성능 확인

팀 서버가 연동 계약에 맞춰 준비되면 `.env`에 `JARVIS_TRAVEL_API_URL`과 필요한 `JARVIS_TRAVEL_API_TOKEN`을 설정하고 FastAPI를 재시작합니다. 콘솔에 **팀 도구 모드**가 표시됩니다. 저장과 경로 변경 요청은 음성 승인 뒤에 팀 서버로 전송됩니다. [팀 API 연동 계약](docs/API_CONTRACT.md#phase-5-팀-api)

콘솔의 **연결 상태**에서 첫 음성 스트림 지연, 평균과 P50·P95, Realtime 토큰 수와 추정 비용을 확인할 수 있습니다. **연결·도구 기록**에는 서버의 도구 처리 시간이 표시됩니다. 지연은 브라우저 이벤트 기준이고, 비용은 Realtime 응답 토큰 기준입니다. [테스트 계획](docs/TEST_PLAN.md)

## 영상 속 장소 찾기

길목 화면에 공개 YouTube 링크를 넣고 **장소 찾기**를 누르면 AI가 영상을 보고 장소와 장면을 찾습니다. 카드를 누르면 그 장면만 재생되고, **찜하기**를 누르면 길목 보관함에 저장됩니다. CSV나 사전 등록은 필요하지 않습니다.

- `GEMINI_API_KEY`와 `KAKAO_REST_API_KEY`가 필요합니다.
- 실측 비용은 13분 영상 약 $0.04, 31분 영상 약 $0.08입니다. 같은 영상은 저장된 분석을 써서 다시 과금되지 않습니다.
- 영상은 앞 30분까지 읽습니다(`VIDEO_MAX_SEC`).

### 대비책: 콘텐츠 DB

영상 분석을 쓸 수 없을 때는 팀이 정리한 CSV로 만든 콘텐츠 DB를 조회할 수 있습니다. `VIDEO_ANALYSIS_MODE=precomputed`로 켭니다.

1. 팀 콘텐츠 CSV를 `content_db/raw/`에 넣습니다. 지금은 기능 확인용 표본만 있습니다.
2. `.\.venv\Scripts\python.exe backend\scripts\inspect_content_db.py`로 CSV를 점검합니다.
3. `.\.venv\Scripts\python.exe backend\scripts\build_content_index.py --dry-run`으로 비용을 확인한 뒤 `--dry-run` 없이 실행합니다. 이때 Gemini 유료 호출이 발생합니다.
4. 화면의 **장면 검수**에서 구간을 재생해 보고 **검수 완료**를 누릅니다. 검수한 장면만 카드로 나옵니다.

[구조와 분석 방식](docs/VIDEO_AGENT_ARCHITECTURE.md) · [CSV 컬럼과 DB 스키마](docs/CONTENT_DB_SCHEMA.md) · [실측 결과](docs/VIDEO_ANALYSIS_BENCHMARK.md)

## 키 없이 점검

```powershell
Push-Location backend
..\.venv\Scripts\python.exe -m pytest -q
Pop-Location
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

API 키를 생략하면 콘솔이 설정 방법을 표시합니다. 상태 API에서 키 설정 여부, 모델명, 로컬 호출어 상태를 확인할 수 있습니다. [상태 API](http://127.0.0.1:8000/api/health)

- [아키텍처와 단계별 구현 계획](docs/ARCHITECTURE.md)
- [API 및 팀 연동 명세](docs/API_CONTRACT.md)
- [테스트 계획과 성능 목표](docs/TEST_PLAN.md)
- [단계별 개발 기록](docs/DEVELOPMENT_LOG.md)
- [Travel 모드 개발 B 작업 안내(M3 영상·찜, M7 장소 데이터 창구)](docs/ROLE_B.md)
