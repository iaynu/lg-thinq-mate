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
| `CORS_ALLOW_ORIGINS` | 비움 | `localhost`·`127.0.0.1`(포트 무관)은 항상 허용. 배포한 화면 출처를 쉼표로 더한다(예: `https://travel.example.com`). 끝의 `/`는 무시 |
| `TRAVEL_MATE_FIXTURES` | 비움 | REST 고정 데이터·WS 녹화 폴더. 비우면 wheel에 든 `app/fixtures_data` 또는 저장소 `fixtures/` |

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

엔진(M4·M5 계산) 한 번의 제한 시간은 `ENGINE_TIMEOUT_S`(음성, 기본 2초)와 `REST_ENGINE_TIMEOUT_S`(REST 추천·코스 초안·되돌리기, 기본 3초)로 바꾼다(계약 1.5.1, `.env.example`). 서버가 켜질 때 한 번 읽는다. 범위는 음성 0.5~5.5초, REST 0.5~10초다. 범위 밖이거나 수가 아니면 기본값을 쓰고 시작 로그에 경고 한 줄("ENGINE_TIMEOUT_S 값이 0.5~5.5초 밖이라 기본값 2.0초를 쓴다")을 남긴다. 음성 턴 전체 6초와 안전장치(엔진 한 번 = min(제한, 턴에 남은 시간 − 0.5초))는 그대로다.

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
