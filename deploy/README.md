# deploy/ — AWS(Lightsail) 한 대에 도커로 올리기

자세한 순서(AWS 화면, 도메인, 확인, 막힐 때)는 `docs/iaynu/deploy-aws.md`. 여기는 **서버 안에서 칠 명령 요약**이다. 키 값은 이 저장소에 없다.

## 구성
```
브라우저 ──https──> Caddy(80·443) ┬ /v1/* /spec/*                 → server:8000  (FastAPI, 워커 1개)
                                  ├ POST /road /forecast /geocode /place → web:5500 (Origin을 http://127.0.0.1:5500 으로 바꿔 전달)
                                  ├ /map/*  (접두 제거)           → map:8775  (카카오 지도 페이지)
                                  └ 그 밖(화면 web/demo)          → web:5500
```
서버는 **반드시 1개**(`replicas`·`scale` 금지). 열 포트는 80·443만.

## 파일
| 파일 | 뜻 |
|---|---|
| `docker-compose.yml` | server·web·map·caddy |
| `Caddyfile` | 주소별 전달, 지표·문서 403, 본문 1MB 상한 |
| `Dockerfile.web` | web·map 공용 이미지(화면·demo_runtime·프록시. pydantic만 설치) |
| `map_entry.py` | map 컨테이너 시작: `travel.console`(127.0.0.1만 듣는다)을 0.0.0.0:8775로 중계 |
| `env.*.example` | 컨테이너별 `.env`에 넣을 **이름 목록(값 없음)** |

## 서버 안 순서 (Ubuntu, 도커 설치 후)
```bash
git clone https://github.com/iaynu/lg-thinq-mate.git && cd lg-thinq-mate && git checkout main
cd deploy
cp env.compose.example .env        # nano .env → MATE_DOMAIN=내 도메인
cp env.server.example .env.server  # nano .env.server → OPENAI_API_KEY, ANTHROPIC_API_KEY 직접 입력
cp env.web.example .env.web        # nano .env.web    → KAKAO_REST_API_KEY
cp env.map.example .env.map        # nano .env.map    → KAKAO_JS_KEY
chmod 600 .env .env.server .env.web .env.map
# (선택) 노트북에서 만든 소리 폴더를 server/tts_pregen 으로 올려 둔다(없으면 폴더만 만든다): mkdir -p ../server/tts_pregen
docker compose up -d --build
docker compose ps
docker compose logs --tail 50 server web map caddy
```
- `.env*`는 `.gitignore`·`.dockerignore`가 막는다. `cat`으로 화면에 찍지 않는다.
- 키 나눔: OpenAI·Anthropic은 server에만, `KAKAO_REST_API_KEY`는 web에만, `KAKAO_JS_KEY`는 map에만 간다.
- `.env.*`를 고친 뒤: `docker compose up -d --force-recreate <서비스>`(server는 메모리 상태가 사라진다).
- 카카오 개발자 웹 플랫폼 → 플랫폼 → Web 에 `https://내 도메인` 등록(주인이 직접). 안 하면 지도가 안 뜨고 기본 지도로 보인다.

## 화면 주소
`https://내도메인/travel.html?api=https://내도메인` (명세 장면은 `?scenario=spec&api=https://내도메인/spec`, 서버 음성 인식은 `&stt=server`).

## 확인한 것 / 못 한 것
- 서버 시작 로그 `TTS 미리 만든 소리: N개 올림, 0개 없음`: `0개 없음`이면 목록(`pregen_texts_all.txt`)의 소리가 모두 올라간 것이다. `TTS_CACHE_MB`(384)가 모자라면 일부만 올라가고, 소리 폴더가 없으면 `0개 올림`이다(없는 문장은 실시간 목소리). `server/tts_pregen`을 올린 뒤 `docker compose restart server`.
- 확인(읽기·구문): compose YAML 문법, `map_entry.py` 컴파일, Dockerfile.web의 복사 경로가 저장소에 있음, `web_with_proxy.py`가 `.env` 없이 환경 변수만으로 키를 읽음.
- **확인 필요**(실행 금지라 못 함): `docker compose config`·빌드, Caddy 문법·인증서, WebSocket 전달, `header_up Origin` 으로 POST 403이 풀리는지, /map 으로 지도가 뜨는지, 메모리 크기.

## 알려진 위험(공개 QR 전)
서버에 **접속 인증·요청 횟수 제한이 없다**. 비용은 서버의 하루 한도(`LLM_DAILY_BUDGET_USD`, STT·TTS 한도)가 막아 준다. Caddy 수준 선택지(기본은 모두 꺼 둠):
- Basic 인증: Caddyfile 사이트 블록 맨 위에 `basic_auth { 사용자 <caddy hash-password 결과> }`. 브라우저 WebSocket·안드로이드 WebView에서 인증이 이어지는지는 **확인 필요**.
- 요청 횟수 제한: Caddy 기본 배포에는 없다(`caddy-ratelimit` 모듈을 넣은 이미지를 따로 빌드해야 함. 확인 필요).
- 접속자 수 제한: Caddy 기본 기능에 없다. 서버 방화벽(Lightsail)에서 IP를 제한하거나, 주소를 공유 범위에만 알리고 발표 뒤 서버를 끈다.
- 이미 켜 둔 것: 본문 1MB 상한, 지표·문서 403, 8000·5500·8775는 밖에 열지 않음.
