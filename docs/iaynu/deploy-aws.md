# AWS 배포 순서서 (Lightsail + 도커 + Caddy HTTPS)

AWS를 처음 쓰는 사람이 화면을 보며 따라 하는 순서서다. **오늘(2026-12-22) 코드 기준**으로 `deploy/` 파일(compose·Caddyfile·Dockerfile.web)에 맞췄다. 이 문서는 문서만 쓴 것이고, 쓴 사람은 AWS를 직접 켜 보지 못했다. **AWS 콘솔 화면 이름과 가격은 바뀔 수 있어, 다른 곳은 "확인 못 함"으로 적었다.** 서버 설정 값의 뜻은 `docs/iaynu/deploy.md`가 기준이다.

키 값(OpenAI·Anthropic)은 이 문서·저장소·채팅에 쓰지 않는다. 서버 안에서 주인이 직접 입력한다.

## 0. 구성 한눈에

```
브라우저(QR로 접속) ──https──> 도메인 ──> Lightsail 서버 1대
                                          ├ Caddy(80·443): HTTPS 자동, 주소별로 아래 컨테이너에 전달
                                          ├ server(8000): /v1/*, /spec/*
                                          ├ web(5500): 화면(web/demo) + POST /road·/forecast·/geocode·/place
                                          └ map(8775): 카카오 지도 페이지(/map/*)   ← 셋 다 밖에 열지 않음
```

- **서버는 반드시 1대, 워커 1개.** 여행·변경안·승인 잠금이 프로세스 메모리에 있다. 인스턴스를 둘로 늘리거나 로드밸런서 뒤에 여럿 두지 않는다(`deploy.md` 첫 줄). 서버를 다시 켜면 진행 중인 여행이 모두 사라진다.
- 열 포트는 **80·443만**. 8000은 도커 안쪽에서만 쓴다.
- Vercel은 이름 연결(DNS)만 한다. 화면과 API는 Caddy가 내준다.
- 화면(`web/demo`)은 서버(FastAPI)가 내주지 않는다(코드에 정적 파일 제공이 없다). 화면은 web 컨테이너(`scripts/demo/web_with_proxy.py`)가 내주고 Caddy가 한 도메인으로 묶는다: 화면과 API 주소가 같아 CORS 설정이 필요 없다.

## 1. 준비물과 비용

| 준비물 | 설명 |
|---|---|
| AWS 계정 | 가입에 카드가 필요하다. 처음 가입 때 무료 혜택이 있는지·기간은 **확인 못 함**(가입 화면에서 확인) |
| 도메인 1개 | HTTPS 인증서에 필요하다(IP 주소로는 자동 인증서를 받을 수 없다). 가격은 **가입 때 확인**. 이미 가진 도메인이 있으면 서브도메인(예: `mate.내도메인.com`)을 쓴다 |
| OpenAI 키·Anthropic 키 | 서버 안에서 직접 붙여 넣는다. 이 프로젝트 전용 키를 새로 만들고 각 콘솔에서 지출 한도를 건다(`deploy.md` LLM 키 설정) |
| 내 노트북 | 소리 파일(`tts_pregen`)을 만들어 서버에 올리는 데 쓴다 |

**결제 알림 먼저(서버 만들기 전에):** AWS 콘솔 → 오른쪽 위 계정 이름 → **Billing and Cost Management** → 왼쪽 **Budgets** → **Create budget** → "Use a template (simplified)" → **Monthly cost budget** → 금액(예: 20달러)과 알림 받을 이메일 입력 → **Create budget**. (화면 이름은 **확인 못 함**: 바뀌었으면 "Budgets"로 검색한다.) 예산 알림은 알려 주기만 하고 비용을 막지는 않는다.

**Lightsail 크기 고르는 기준:** 컨테이너 하나(Python)와 Caddy라 큰 서버가 필요 없다. 실제 필요한 메모리·CPU는 **확인 못 함**(이 저장소에서 부하 시험을 하지 않았다). 도커 이미지를 서버에서 빌드하는 동안 메모리를 쓰므로, 빌드가 "Killed"로 끊기면 한 단계 큰 크기로 바꾼다(8절). 월 요금은 Lightsail **Create instance** 화면의 플랜 목록에 나온다(**확인 못 함**: 여기서 값을 쓰지 않는다). 고정 IP는 인스턴스에 붙여 두면 무료인 것으로 알려져 있으나 **확인 못 함**(안 붙은 고정 IP는 요금이 날 수 있으니 서버를 지울 때 고정 IP도 지운다).

## 2. 서버 만들기 (AWS 콘솔)

1. AWS 콘솔 검색창에 **Lightsail**을 입력해 연다. 오른쪽 위에서 리전을 고른다(한국 사용자는 보통 **Asia Pacific (Seoul)**. 리전 안에서 Lightsail이 쓸 수 있는지는 **확인 못 함**).
2. **Create instance**.
   - Select a platform: **Linux/Unix**, Select a blueprint: **OS Only** → **Ubuntu 24.04 LTS**(목록에 없으면 22.04 LTS).
   - 플랜: 1절 기준으로 고른다. Instance name: 예 `travel-mate`.
   - **Create instance**. 상태가 **Running**이 될 때까지 기다린다.
3. **고정 IP:** 인스턴스 → **Networking** 탭 → **Create static IP** → 방금 만든 인스턴스를 고르고 이름을 준 뒤 **Create**. 적혀 있는 IP(예: `13.x.x.x`)를 메모한다. 고정 IP가 없으면 서버를 껐다 켤 때 주소가 바뀌어 도메인이 끊긴다.
4. **방화벽:** 같은 **Networking** 탭 → **IPv4 Firewall**. 기본 규칙은 SSH(22)와 HTTP(80)다. **Add rule** → Application: **HTTPS**(443) 추가. 8000 같은 다른 포트는 추가하지 않는다. SSH(22)를 "내 IP만"으로 줄이려면 규칙의 **Restrict to IP address**를 쓴다(권장, 선택).
5. **IPv6 방화벽**을 쓰는 화면이면 80·443을 같게 연다(화면은 **확인 못 함**).

## 3. 도메인 연결 (Vercel에서 가입한 도메인 → DNS A 레코드)

**역할 나누기:** 화면(`web/demo`)과 서버 API는 모두 2절의 Lightsail 서버(Caddy)가 내준다. **Vercel은 도메인 이름을 이 서버의 고정 IP에 연결해 주는 일(DNS)만 한다.** Vercel에 화면을 올리거나 Vercel 프로젝트를 만들 필요가 없다.

순서(도메인 가입은 주인이 직접 한다):

1. **도메인 가입:** Vercel 대시보드의 **Domains**(화면 이름은 **확인 못 함**)에서 도메인을 검색해 산다. 가격은 **가입 화면에서 확인**(여기서 값을 쓰지 않는다).
2. **고정 IP 확인:** Lightsail 인스턴스 → **Networking** 탭의 고정 IP(2절 3번에서 메모한 값).
3. **Vercel DNS에 A 레코드 추가:** Vercel에서 그 도메인을 열고 **DNS Records**(**확인 못 함**: 메뉴 이름) → 레코드 추가.

| Type | Name | Value |
|---|---|---|
| A | `api` (그러면 주소는 `api.내도메인.com`). 루트 도메인을 쓰려면 `@` | 2절의 고정 IP |

   - 이 문서의 나머지에서 `mate.example.com` 자리에는 이 이름(예: `api.내도메인.com`)을 쓴다. 이름 하나로 화면과 API를 모두 낸다.
   - Vercel에서 산 도메인의 네임서버가 Vercel이 아니게 바뀌어 있지 않은지는 도메인 화면에서 본다(바뀌어 있으면 Vercel DNS의 레코드가 적용되지 않는다. 화면 표시는 **확인 못 함**).
4. **전파 확인:** 내 노트북 PowerShell에서 `nslookup api.내도메인.com`. 결과의 주소가 고정 IP와 같을 때까지 기다린다(몇 분~몇 시간, 걸리는 시간은 **확인 못 함**).
5. **도메인 넣기:** `deploy/.env`의 `MATE_DOMAIN=` 에 이 이름을 적고(6-2절) `docker compose up -d --force-recreate caddy`. Caddyfile은 고치지 않는다.
6. **인증서 확인:** `docker compose logs --tail 50 caddy`에 인증서를 받았다는 줄이 나오고(문구는 **확인 못 함**, `certificate obtained` 비슷한 줄), 브라우저에서 `https://api.내도메인.com/travel.html?api=https://api.내도메인.com`을 열었을 때 주소창에 자물쇠가 있으면 된다.

Caddy가 인증서를 받으려면 80·443이 열려 있어야 하고 4번의 전파가 끝나 있어야 한다. 전파 전에 5번을 하면 발급이 실패한다(11절).

### 도메인이 이미 다른 곳에서 관리될 때

도메인을 산 곳(또는 Lightsail **Domains & DNS**)의 DNS 설정에서 같은 A 레코드를 만든다.

| 종류 | 이름 | 값 |
|---|---|---|
| A | 쓸 주소(예: `mate`, 또는 루트 `@`) | 2절의 고정 IP |

- 확인: `nslookup 도메인` 결과가 고정 IP와 같으면 된다.

도메인을 산 곳(또는 Lightsail **Domains & DNS**)의 DNS 설정에서 레코드를 하나 만든다.

| 종류 | 이름 | 값 |
|---|---|---|
| A | 쓸 주소(예: `mate`, 또는 루트 `@`) | 2절의 고정 IP |

- 이 값이 틀리면 6-2절의 HTTPS 인증서 발급이 실패한다(11절).

## 4. 서버 접속과 도커 설치

Lightsail 인스턴스 → **Connect** 탭 → **Connect using SSH**(브라우저에서 터미널이 열린다). 아래는 그 터미널에서 친다.

```bash
# 도커 설치(Ubuntu 공식 저장소 방식은 길어서, 도커가 제공하는 설치 스크립트를 쓴다)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER      # 한 번 로그아웃했다가 다시 접속해야 적용된다
docker --version
docker compose version             # compose 가 없으면 sudo apt-get install -y docker-compose-plugin
```

(설치 스크립트가 지금도 그대로 동작하는지는 **확인 못 함**. 실패하면 도커 공식 문서의 Ubuntu 설치를 따른다.)

## 5. 저장소 받기와 이미지 빌드

```bash
sudo apt-get install -y git
git clone https://github.com/iaynu/lg-thinq-mate.git     # 저장소가 비공개면 접근 방법은 확인 못 함(토큰은 문서에 쓰지 않는다)
cd lg-thinq-mate
git checkout main                                        # 발표에 쓸 병합된 커밋. 시연 프로필 unified는 이미 main에 있다
docker build -f server/Dockerfile -t travel-mate-server .   # server 이미지만 따로 확인할 때. compose는 6-2절의 `docker compose up -d --build`가 server·web 이미지를 모두 만든다
```

- 위 명령은 `deploy.md`의 Docker 절과 같다(저장소 루트에서, `fixtures/`를 함께 넣는다). web·map 이미지는 `deploy/Dockerfile.web`(pydantic만 설치, 화면·`demo_runtime`·프록시 파일만 복사)이다.
- **`deploy.md`에 "Dockerfile을 아직 빌드해 보지 못했다"고 적혀 있다.** 첫 빌드에서 오류가 나면 오류 글을 그대로 개발자에게 준다.
- 빌드 중 "Killed"가 나오면 메모리 부족이다(1절).
- 이미지에는 `.env`가 들어가지 않는다(`.dockerignore`가 막는다).

### 소리 파일(tts_pregen) 넣기

미리 만든 소리(`server/tts_pregen/`)는 **저장소에 없다**(`.gitignore`). 서버에서는 만들지 않고 **내 노트북에서 만들어 올린다**(만들 때 OpenAI 비용이 든다).

1. 노트북 `server/`에서(개발용 가상환경): `python -m scripts.pregen_tts --run --texts tts/pregen_texts_all.txt`(서버가 읽는 목록과 같은 것). 목록 파일 `tts/pregen_texts_all.txt`는 저장소에 이미 있다. **`--run`은 OpenAI 비용이 든다.** `--run` 없이 실행하면 어림만 보여 준다. 키는 노트북에서도 화면·기록에 남지 않게 입력한다(`scripts/demo/start-demo.ps1`의 입력 방식). 자세한 것은 `scripts/pregen_tts.py` 머리글과 `deploy.md`의 "서버 TTS 설정".
2. 만든 폴더 `server/tts_pregen`을 서버의 `lg-thinq-mate/server/` 아래로 복사한다(Lightsail 콘솔의 SSH 창에 파일 올리기 기능이 있는지 **확인 못 함**; `scp` 또는 SFTP 프로그램 사용. 서버 접속용 키 파일은 **Connect** 탭 → **Account page**의 SSH keys에서 받는다).
3. **복사한 뒤에** 5절 이미지 빌드(또는 `docker compose up -d --build`)를 한다. server Dockerfile이 `COPY server/`로 `tts_pregen`도 이미지에 넣는다(`.dockerignore`가 막지 않는다). 이미지 안 위치는 `/srv/server/tts_pregen`이다.
4. 소리 파일이 없으면 서버는 그 문장을 OpenAI로 만들거나(키와 한도 안에서) 브라우저 목소리로 읽는다.

### 시나리오 데이터

시연 데이터(216곳 `places216.json`, 16곳 `demo16.json` 등)는 `server/travel/fixtures/`에 있어 이미지의 `/srv/server/travel/fixtures/`에 소스 그대로 들어간다(wheel로 설치하지 않는다. wheel에는 `aliases/place_aliases.json` 같은 하위 폴더 데이터가 빠진다). `TRAVEL_DEMO_SCENARIO=unified`는 216곳을 기본 경로로, 명세 장면(16곳 기반)을 `/spec` 아래로 낸다(`server/app/scenario.py`). 따로 올릴 데이터는 없다.

## 6. 설정 파일(.env)과 서버 실행

### 6-1. .env 만들기 (서버 안에서, 주인이 직접)

키가 필요한 컨테이너에만 키를 준다. 파일 4개를 `deploy/` 안에서 예제를 복사해 만든다(`deploy/README.md`):

| 파일 | 들어가는 키 | 컨테이너 |
|---|---|---|
| `deploy/.env` | `MATE_DOMAIN`(비밀 아님) | compose·Caddy |
| `deploy/.env.server` | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`(LLM을 켤 때) | server |
| `deploy/.env.web` | `KAKAO_REST_API_KEY`(`KMA_SERVICE_KEY`는 예보를 쓸 때만) | web(프록시: /road·/geocode·/place) |
| `deploy/.env.map` | `KAKAO_JS_KEY` | map(카카오 지도 페이지) |

```bash
cd ~/lg-thinq-mate/deploy
cp env.compose.example .env && cp env.server.example .env.server && cp env.web.example .env.web && cp env.map.example .env.map
chmod 600 .env .env.server .env.web .env.map
nano .env.server                    # 값 채우기. 저장: Ctrl+O, Enter, 끝: Ctrl+X (나머지도 같게)
```

`.env.server`에서 고칠 값(키 값은 이 문서에 쓰지 않는다. 직접 붙여 넣는다. 예제 파일 `deploy/env.server.example`에 이미 들어 있다):

| 이름 | 값 | 비고 |
|---|---|---|
| `TRAVEL_DEMO_SCENARIO` | `unified` | 216곳 + `/spec` |
| `STUB_MODE` | `m3,m7` | 시연 스크립트와 같은 값(`scripts/demo/start-demo.ps1`) |
| `TTS_ENGINE` | `openai` | |
| `TTS_PREGEN_DIR` | `/srv/server/tts_pregen` | **절대 경로.** 상대 경로는 컨테이너 작업 폴더(`/srv`) 기준이라 소리를 못 찾는다(코드 `tts/config.py`는 값을 그대로 경로로 쓴다) |
| `TTS_PREGEN_TEXTS` | `/srv/server/tts/pregen_texts_all.txt` | 합친 목록(시연 스크립트 unified 계열과 같다). 같은 이유로 절대 경로 |
| `TTS_CACHE_MB` | `384` | 합친 목록 소리는 약 5,060개·약 298MB(`start-demo.ps1` 주석). 128이나 256이면 목록 끝쪽 문장이 메모리에 안 올라 실시간 목소리로 간다. 상한 512 |
| `TTS_TIMEOUT_REST` | `off` | 시연 스크립트와 같은 값 |
| `OPENAI_API_KEY` | (직접 입력) | 소리·음성 인식용 |
| `STT_ENGINE` | `openai` | 서버 음성 인식을 쓸 때. 화면 주소에 `?stt=server`도 붙인다(`web/demo/README.md`) |
| `LLM_ENABLED` | `true` | LLM을 켤 때만. 안 켜면 `false`로 두고 키도 비운다 |
| `ANTHROPIC_API_KEY` | (직접 입력) | LLM을 켤 때만 |
| `LLM_MODEL` / `LLM_OUTPUT_MODE` / `LLM_KEEPWARM` / `LLM_DAILY_BUDGET_USD` | `claude-haiku-5-5` / `plain` / `true` / `5`(필요하면 더 낮게) | 시연 스크립트의 llm 값 |
| `HOST` | **적지 않는다** | 이미지가 `0.0.0.0`으로 정해 둔다. 적으면 접속이 막힌다(`deploy.md`) |
| `PORT` | `8000` | |
| `CORS_ALLOW_ORIGINS` | 비움 | 화면을 같은 도메인에서 내주면 필요 없다 |
| `NLU_PROVIDER` | 비움 | 배포에서는 비워 둔다(`deploy.md`) |
| `ANTHROPIC_LOG` | 적지 않는다 | 발화가 로그에 실린다 |
| `KAKAO_*`·`KMA_SERVICE_KEY`·`TOURAPI_SERVICE_KEY` | **server에는 넣지 않는다** | 서버는 읽지 않는다. 각각 web·map 파일에만 둔다(위 표) |

서버 시작 로그에 `키 상태: OPENAI_API_KEY 설정됨, ANTHROPIC_API_KEY 없음` 같은 한 줄이 나온다(이름과 있음/없음만, 값은 나오지 않는다). 컨테이너는 `env_file`로 키를 받고, 이미지 안에는 `.env`가 없어 `.env` 읽기는 ".env 없음"으로 건너뛴다(web 프록시도 같다: 환경 변수만 쓴다. 읽어서 확인함).

- `.env*`를 `cat`으로 화면에 출력하거나 채팅·화면 공유에 보이지 않게 한다.
- 시연 시계 값(`TRAVEL_SIM_START`·`TRAVEL_SIM_FREEZE`)은 `unified` 프로필이 서버에서 채운다(`server/app/scenario.py`).

### 6-2. 도커 실행과 Caddy (`deploy/` 폴더, compose 한 파일)

`deploy/` 폴더는 저장소에 있다(`docker-compose.yml`, `Caddyfile`, `Dockerfile.web`, `map_entry.py`, `env.*.example`, `README.md`). 서버 안에서 파일을 만들지 않는다. 실행:

```bash
cd ~/lg-thinq-mate/deploy
mkdir -p ../server/tts_pregen        # 소리 폴더가 없어도 compose가 시작되게(소리는 아래 5절 절차로 올린다)
docker compose up -d --build         # server·web 이미지를 빌드하고 4개를 켠다
docker compose ps
docker compose logs -f server        # Ctrl+C 로 로그 보기 끝(서버는 계속 돈다)
```

무엇이 어디로 가는가(`deploy/Caddyfile`):

| 주소 | 가는 곳 |
|---|---|
| `/v1/*`(WebSocket `/v1/ws` 포함), `/spec/*` | server:8000 |
| `POST /road` `/forecast` `/geocode` `/place` | web:5500 — Caddy가 요청의 `Origin`을 `http://127.0.0.1:5500`으로 바꿔 전달한다 |
| `/map/*`(접두 제거) | map:8775 — 카카오 지도 페이지(화면의 iframe) |
| 그 밖(화면 파일) | web:5500 |
| `/v1/metrics*`, `/docs*`, `/openapi.json`, `/redoc*`(`/spec` 아래 포함) | 403 |

- **Origin을 바꾸는 이유(코드 확인):** 팀원 처리기 `demo_runtime/travel/team_demo.py`의 `do_POST`는 `Origin`이 `http://localhost:<서버 포트>`나 `http://127.0.0.1:<서버 포트>`일 때만 받는다(포트는 `self.server.server_port`, 우리 프록시는 5500). https 도메인에서 오는 요청의 Origin은 `https://도메인`이라 그대로면 403이다. 그래서 이 네 경로에서만 Caddy가 `header_up Origin http://127.0.0.1:5500`으로 바꾼다. 팀원 파일은 고치지 않는다. 이 방식이 실제로 통하는지는 서버에서 `/road`가 200을 주는지로 **확인 필요**(이 저장소에서 Caddy를 실행해 보지 못했다). 안 되면 `scripts/demo/web_with_proxy.py`(우리 파일)가 허용 Origin을 환경 변수로 받도록 고치는 것을 제안한다.
- **map 컨테이너:** `travel.console`은 `127.0.0.1`에만 묶여(`console.py`) 다른 컨테이너에서 닿지 않는다. `deploy/map_entry.py`가 0.0.0.0:8775 → 127.0.0.1:8765로 바이트를 넘긴다(팀원 코드 불변). `--offline`으로 켜서 카카오 REST API는 부르지 않고 지도 그림만 낸다. 지도 키 `KAKAO_JS_KEY`는 `.env.map`에서 읽는다(`map_view.py`의 `load_js_key`: 환경 변수 먼저).
- **화면 → 지도 주소:** `ride.js`가 localhost·127.0.0.1에서는 전과 같이 `localhost:8765`(리허설 8766), 그 밖 도메인에서는 같은 출처의 `/map`을 쓴다(`F.mapEndpoint`). `console.html`은 부모 출처가 자기 출처와 같으면 메시지를 주고받는다.
- Caddy는 도메인이 이 서버를 가리키면 HTTPS 인증서를 스스로 받아 갱신한다(80번 포트가 열려 있어야 한다). WebSocket은 `reverse_proxy`가 그대로 전달한다(Caddy 문서 기준, **확인 필요**: 8절 5번).
- 옛 문서의 Caddyfile은 `respond @blocked 403`을 `handle` 블록과 같은 층에 두었다. Caddy는 `handle`을 `respond`보다 먼저 처리하므로 `/v1/metrics`가 막히지 않을 수 있다. 새 Caddyfile은 `handle @blocked { respond 403 }`로 먼저 막는다(동작은 **확인 필요**).
- 지표는 서버 안에서만 본다: `docker compose exec server python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/v1/metrics/summary').read().decode())"`

서버 로그에서 볼 줄(`deploy.md`·`scripts/demo/README.md` 기준): `시연 시나리오 unified…`, LLM을 켰다면 `LLM 켜짐, claude-haiku-5-5, 출력 plain`, `LLM 연결 유지 120초, 데우기 20초마다`. `LLM 꺼짐`이 보이면 `LLM_ENABLED`·키가 `.env.server`에 안 들어간 것이다. `.env.*`를 고쳤으면 `docker compose up -d --force-recreate server`(또는 web·map)로 다시 만든다(서버는 메모리 상태가 사라진다).

**소리 올리기:** 5절 "소리 파일(tts_pregen) 넣기"의 2번대로 `server/tts_pregen`을 서버의 `~/lg-thinq-mate/server/`로 복사하면 compose가 server 컨테이너의 `/srv/server/tts_pregen`에 **읽기 전용 볼륨**으로 연결한다(이미지를 다시 만들 필요 없음, `docker compose restart server`). 화면 소리 mp3(`web/demo/voice`)는 저장소 파일이라 web 이미지에 들어 있다.

## 7. 화면 연결

- **권장(같은 서버에서 내주기):** 위 Caddyfile대로 하면 화면 주소는 `https://mate.example.com/travel.html`이다. 단, `travel.html`은 서버 주소를 `?api=`로 받고 **기본값이 `http://127.0.0.1:8000`**이다(`web/demo/travel.js`의 `apiBase`). 그래서 주소 뒤에 `?api=https://도메인`을 꼭 붙인다.

| 장면 | 주소 |
|---|---|
| 216곳(기본) | `https://mate.example.com/travel.html?api=https://mate.example.com` |
| 명세 장면(/spec) | `https://mate.example.com/travel.html?scenario=spec&api=https://mate.example.com/spec` |
| 서버 음성 인식 | 위 주소 뒤에 `&stt=server` |

- `?api=`는 http·https 주소만 받는다. 만든 주소에서 `https://`와 도메인 사이에 오타가 없는지 확인한다.
- 화면과 API가 같은 도메인이라 CORS가 필요 없다. 화면을 다른 곳에 두려면 `CORS_ALLOW_ORIGINS`에 그 화면의 출처(`https://…`, 포트 포함)를 넣는다. 허용되지 않은 출처의 사전 요청은 400이다(`deploy.md`).
- `web/demo` 폴더만 내준다. 저장소 루트를 내주면 `.env`가 읽힌다(`web/demo/README.md`). web 이미지는 `web/demo`만 복사하고(`deploy/Dockerfile.web`) `.env`는 이미지에 없다.
- 마이크는 **HTTPS 주소에서만** 브라우저가 허용한다(`getUserMedia`, `web/demo/laptop-bridge.js`). `http://IP주소`로는 마이크가 안 된다. 서버는 HTTP만 연다(`deploy.md` "알려진 한계"). HTTPS는 Caddy가 맡는다.
- WebSocket 주소는 `?api=` 값에서 `http`→`ws`로 바꿔 만든다(`https://…` → `wss://…`). 옛 화면 `index.html`과 `travel.html` 둘 다 `/v1/ws`를 쓴다.

## 8. 확인 (공개 전 한 번)

1. 브라우저에서 `https://도메인/travel.html?api=https://도메인`을 연다. 주소창에 자물쇠가 있다. 안 열리면 9절.
2. 서버 응답: `https://도메인/v1/...` 중 화면이 쓰는 주소로 화면이 장소·코스를 보이는지 본다(화면에서 여행 시작이 되는지).
3. 동의 화면에서 [동의하고 시작] → 마이크 허용 → 말해 보기(`?stt=server`를 붙였다면 서버 음성 인식). 마이크 아이콘이 막혀 있으면 주소가 `https`인지 먼저 본다.
4. 소리: 안내 문장이 서버 목소리(OpenAI)로 나오는지 브라우저 목소리로 나오는지 듣는다. 서버 로그에서 `speech`·소리 올림 줄을 본다(미리 만든 소리를 올렸는지는 시작 로그의 올린 수 줄, 문구는 **확인 못 함**).
5. WebSocket: 브라우저 개발자 도구(F12) → Network → **WS** 탭에 `/v1/ws`가 `101`로 열리는지 본다. 끊기면 9절.
6. 서버 안에서 지표(위 6-2의 명령)가 나오는지 본다. LLM을 켰다면 `metrics.llm`에 켜짐이 보인다.

### 큐알 만들기

QR 생성 프로그램은 이 저장소에 없다. 주소 하나를 QR로 바꾸면 된다. **주소는 `https://`로 시작하는 7절의 전체 주소**(`?api=…` 포함)를 쓴다. 외부 QR 사이트에 주소를 붙여 넣으면 그 주소가 사이트에 전달되므로, 발표 전에는 비밀이 아닌 주소만 쓰고 키·토큰은 절대 주소에 넣지 않는다. 만든 QR을 폰으로 읽어 실제로 열리는지 확인한다.

## 9. 공개 전 안전

| 항목 | 코드 확인 결과 |
|---|---|
| LLM 하루 비용 한도 | **있음**: `LLM_DAILY_BUDGET_USD`(넘으면 그날 LLM을 안 부른다). 기본 2, 시연 5 |
| 음성 인식(STT) 하루 한도 | **있음**: `STT_DAILY_BUDGET_USD`(1), `STT_DAILY_CALLS`(1000) |
| 소리(TTS) 하루 한도 | **있음**: `TTS_DAILY_CALLS`(2000), `TTS_DAILY_CHARS`(100000) |
| TTS 쉼 | **있음**: `TTS_TIMEOUT_REST`(기본 on). 시연은 `off`로 정해 두었으니 한도가 안전망이다 |
| 접속 횟수 제한(IP당·초당) | **없음, 필요.** 코드를 읽은 범위(`server/app`)에서 요청 횟수 제한을 찾지 못했다(429는 외부 API 한도 오류 코드뿐). 누구나 주소를 알면 반복 호출할 수 있고, 한도(위 항목)가 닿으면 그날 기능이 멈춘다. 코드를 고치지 않고 할 수 있는 것: 주소를 공유 범위에만 알리고, 발표 직후 서버를 끈다 |
| 접속 인증 | **없음**(코드에서 찾지 못함). 주소를 아는 사람은 누구나 쓴다. 지표·문서 주소는 Caddyfile에서 막았다. Caddy 수준 선택지(기본 꺼짐, `deploy/README.md` 끝): Basic 인증, 요청 횟수 제한(모듈 필요), 방화벽 IP 제한 |
| 키 보관 | `.env`(권한 600)에만 둔다. 이미지·git에 안 들어간다 |
| 동의 문구 | **공개 전 위험(주인이 발표 뒤로 미룸):** 화면의 동의 문구가 OpenAI·Anthropic로 실제 전송되는 내용과 어긋나 있다(`web/demo/logic.js` 동의 문구는 확정 전 초안) |

비용은 위 한도의 합이 이론상 하루 최대치다(OpenAI·Anthropic 단가는 확정이 아님 → 각 콘솔의 지출 한도를 반드시 건다).

## 10. 되돌리기·끄기

| 하고 싶은 것 | 방법 |
|---|---|
| 서버 일시 끄기 | `cd ~/lg-thinq-mate/deploy && docker compose down`(메모리 상태는 사라진다). 다시 켜기: `docker compose up -d` |
| 인스턴스 멈추기 | Lightsail 인스턴스 → **Stop**. 멈춰도 요금이 나오는지 **확인 못 함**(서버를 안 쓰면 삭제하는 것이 확실) |
| 완전히 없애기 | Lightsail 인스턴스 **Delete** + **Networking**의 고정 IP **Delete**(안 붙은 고정 IP는 요금이 날 수 있음) |
| 키 폐기·교체 | OpenAI·Anthropic 콘솔에서 키 폐기 → 새 키 발급 → 서버 `.env`에 새 값을 직접 입력 → `docker compose up -d --force-recreate server` |
| LLM만 끄기 | `.env`의 `LLM_ENABLED=false`로 바꾸고 위 재생성 명령. 시작 로그에 `LLM 꺼짐` |
| 비용 확인 | AWS: **Billing and Cost Management**의 비용 화면(**확인 못 함**: 반영이 늦을 수 있다). OpenAI·Anthropic: 각 콘솔의 사용량 화면 |
| 이전 이미지로 | `git checkout <이전 커밋>` → `docker build` → `docker compose up -d --force-recreate server` |

## 11. 막히면 (로그 위치와 자주 나는 오류)

로그 보기: `cd ~/lg-thinq-mate/deploy && docker compose logs --tail 100 server`, 그 밖에 `web`·`map`·`caddy`. 로그에 키·발화 글을 남기지 않는 설계지만(`deploy.md`), 로그를 남에게 보여 줄 때는 훑어보고 보낸다.

| 증상 | 확인 |
|---|---|
| 브라우저가 "연결할 수 없음" | 방화벽에 80·443이 열렸는지(2절 4번), `docker compose ps`에 두 컨테이너가 Up인지 |
| HTTPS 인증서 오류·"안전하지 않음" | `nslookup 도메인`이 고정 IP와 같은지(3절), 80번이 열렸는지. Caddy 로그에 `acme`·`challenge` 오류가 나온다. 도메인 값이 Caddyfile에 정확한지. 인증서 발급은 Let's Encrypt 한도에 걸릴 수 있다(**확인 못 함**). 실패를 여러 번 반복하지 않는다 |
| 화면은 뜨는데 서버 응답이 안 옴(빈 화면·오류) | 주소에 `?api=https://도메인`을 붙였는지(7절). 안 붙으면 화면이 내 노트북 `127.0.0.1:8000`을 찾는다 |
| 마이크 거부 | 주소가 `https`인지, 브라우저 주소창 자물쇠 → 사이트 설정에서 마이크 허용인지. 동의 화면에서 "동의하지 않고" 시작했다면 마이크는 꺼진다(`web/demo/logic.js` 동의 문구) |
| WebSocket 끊김 | F12 → Network → WS 에서 `/v1/ws`의 상태. Caddyfile의 `handle /v1/*`가 있는지. 서버를 다시 켜면 연결이 끊기고 여행이 사라진다. AWS 쪽 다른 서비스(로드밸런서 등)는 쓰지 않았다 — 그 서비스의 WebSocket 지원은 **확인 못 함** |
| 소리가 브라우저 목소리 | `OPENAI_API_KEY`·`TTS_ENGINE=openai`가 `.env`에 있는지, 시작 로그의 소리 올림 줄, 하루 한도(9절). 소리 파일 폴더 경로가 절대 경로인지(6-1) |
| `LLM 꺼짐` | `LLM_ENABLED=true`, 키가 비어 있지 않은지, `LLM_DAILY_BUDGET_USD`가 0보다 큰지 |
| 이미지 빌드가 "Killed" | 메모리 부족: Lightsail에서 한 단계 큰 플랜으로 바꾸거나(스냅샷 만들기 → 새 인스턴스, 화면은 **확인 못 함**) 노트북에서 빌드해 올리는 방법을 개발자에게 묻는다 |

## 12. 이 문서가 코드와 맞는지 대조한 결과

문서의 명령·값을 저장소 현재 코드와 읽어서 맞춰 보았다(실행은 하지 않았다).

| 문서의 내용 | 대조한 곳 | 결과 |
|---|---|---|
| `docker build -f server/Dockerfile -t travel-mate-server .` | `server/Dockerfile`, `deploy.md` | 맞음. 단 Dockerfile은 한 번도 빌드해 보지 않았다고 `deploy.md`에 적혀 있다(확인 못 함) |
| 컨테이너 `HOST=0.0.0.0`·`PORT=8000`, 워커 1개 | `Dockerfile`, `scripts/serve.py` | 맞음 |
| `TTS_PREGEN_DIR=/srv/server/tts_pregen` 절대 경로 | `tts/config.py`(값을 그대로 `Path`로 씀), `Dockerfile` WORKDIR `/srv`, `COPY server/ /srv/server/` | 맞음. `deploy.md`·`start-demo.ps1`의 상대 경로(`tts_pregen`)는 노트북에서 `server/`가 작업 폴더일 때의 값이라 컨테이너(`/srv`)에서는 달라진다 |
| `TTS_PREGEN_TEXTS=/srv/server/tts/pregen_texts_all.txt`, `TTS_CACHE_MB=384` | `scripts/demo/start-demo.ps1`·`server/tests/test_demo_scripts.py`(unified 계열 값), `server/tts/pregen_texts_all.txt` 존재, `pyproject.toml` package-data | 맞음 |
| 값 `STUB_MODE=m3,m7`, `TTS_TIMEOUT_REST=off`, LLM 값 | `scripts/demo/start-demo.ps1` `Set-ProfileEnv` | 맞음 |
| `TRAVEL_DEMO_SCENARIO=unified`가 시계·데이터를 채움 | `server/app/scenario.py` | 맞음 |
| `/spec` 경로로 명세 장면 | `server/app/main.py` `ScenarioPrefixMiddleware` | 맞음 |
| 화면이 쓰는 서버 경로 `/v1/*`만(지표 안 씀) | `web/demo/travel.js` | 맞음 |
| 서버가 화면 파일을 내주지 않음 | `server/app/*.py`에 StaticFiles·mount 없음 | 맞음(그래서 Caddy가 내준다) |
| `?api=` 기본값 `http://127.0.0.1:8000` | `web/demo/travel.js` `apiBase` | 맞음 |
| 요청 횟수 제한 | `server/app` 검색 | **없음**(9절 표시) |
| 접속 인증 | `server/app` 검색 | **없음** |
| `/road` 등 POST의 Origin 검사 | `demo_runtime/travel/team_demo.py` `do_POST`(포트의 localhost·127.0.0.1만) | 맞음. Caddy `header_up Origin`으로 우회(실행 확인은 **확인 필요**) |
| 지도 서버가 127.0.0.1에만 묶임 | `demo_runtime/travel/console.py` `ThreadingHTTPServer(("127.0.0.1", …))` | 맞음. `deploy/map_entry.py`가 중계 |
| 지도 키는 환경 변수 `KAKAO_JS_KEY` | `demo_runtime/travel/map_view.py` `load_js_key` | 맞음 |
| 프록시 키 `KAKAO_REST_API_KEY` 환경 변수 | `providers/kakao.py` `KEY_ENV`, `web_with_proxy.py`(.env 없이 읽기 확인) | 맞음 |
| 화면 → 지도 주소 | `web/demo/flow.js` `mapEndpoint`, `ride.js`, `console.html`(부모 출처 검사) | 맞음(시험 있음) |
| web 이미지에 필요한 파이썬 패키지 | `demo_runtime`·`web_with_proxy`의 import | pydantic만(나머지 표준). `Dockerfile.web`이 설치 |
| compose 문법, 빌드, Caddy 문법·인증서·WebSocket 전달, 지도 표시 | 실행하지 못함 | **확인 필요**(YAML 문법과 `map_entry.py` 컴파일만 확인) |
| Lightsail 화면 이름·가격·무료 혜택·리전 | 읽을 자료가 이 저장소에 없다 | **확인 못 함**(문서에 그렇게 표시) |
| `deploy.md`와 어긋난 곳 | | `deploy.md`는 HTTPS를 "서버 앞단에서 처리"라고만 적는다. 이 문서가 그 앞단(Caddy)을 처음 정한다. 그 외 어긋난 곳은 못 찾았다 |

## 13. 안드로이드 태블릿(APK)이 이 https 주소를 쓰게 만들기

근거는 `android/README.md`와 `android/app/build.gradle`이다. 태블릿 기종은 아직 정해지지 않았다: **일반 안드로이드 태블릿**을 가정한다(Android 버전·화면 크기별 동작은 **확인 못 함**, 실기기에서 확인 필요).

**서버 쪽 준비:** 위 1~8절이 끝나 `https://api.내도메인.com/travel.html?api=https://api.내도메인.com`이 브라우저에서 열려야 한다.

**빌드(개발 PC, `android/`에서).** JDK 17과 Android SDK가 필요하다(`android/README.md` "빌드와 실행"):

```bash
export JAVA_HOME="C:/Program Files/Android/Android Studio/jbr"
export ANDROID_HOME="C:/Users/user/AppData/Local/Android/Sdk"
# 화면 주소(-PmateUrl)는 ?api= 로 같은 도메인을 가리키는 전체 주소로 준다
./gradlew assembleRelease \
  -PmateUrl='https://api.내도메인.com/travel.html?api=https://api.내도메인.com' \
  -PmateApi=https://api.내도메인.com
```

- `-PmateUrl`: 앱이 여는 고정 화면 주소. 릴리스 빌드는 이 값만 쓰고, 실행 인텐트·저장값·`URL` 버튼은 모두 무시한다.
- `-PmateApi`: 서버 STT·소리 주소가 이 출처(`https://api.내도메인.com`)와 같을 때만 받는다. 정하지 않으면 릴리스는 서버 STT·서버 소리를 모두 거절한다(`android/README.md`). 화면과 API가 같은 도메인이라 같은 값을 쓴다.
- 명세 장면(/spec)은 같은 출처라 그대로 된다. 장면 선택은 `-PmateUrl`의 주소로 한다(위는 216곳 장면, 명세 장면은 `travel.html?scenario=spec&api=https://api.내도메인.com/spec`). 한 APK에 한 장면이다.
- 브리지(마이크)는 `-PmateUrl`과 **같은 출처**의 페이지에서만 동작한다. 같은 도메인에서 내주므로 맞는다.
- 따옴표 때문에 `?`·`&`가 셸에서 깨지지 않게 위처럼 작은따옴표로 감싼다. 값이 앱에 들어갔는지는 `BuildConfig`로 확인하고(방법은 **확인 못 함**), 결국 실기기에서 첫 화면이 뜨는지로 확인한다.

**설치(adb).** 태블릿의 **설정 → 개발자 옵션 → USB 디버깅**을 켜고 USB로 연결한다(메뉴 이름은 기종마다 달라 **확인 못 함**). 개발 PC에서:

```bash
adb devices                                                        # 태블릿이 device 로 보이는지
adb install -r app/build/outputs/apk/release/app-release-unsigned.apk
adb shell am start -n com.lgmate.travel.shell/.MainActivity
adb logcat -s MateShell                                            # 오류는 여기서 본다(릴리스는 화면 콘솔 로그를 넘기지 않는다)
```

- **막힐 곳 1(서명):** `assembleRelease`는 **서명 안 된 APK**를 만든다(`android/README.md` 마지막 줄). 서명 안 된 APK는 `adb install`이 거절될 수 있다(**확인 못 함**, 일반 안드로이드 동작). 서명 절차(키 만들기, `apksigner`)는 이 저장소에 없다 — 개발자에게 묻는다. 발표 전에 빨리 해 보고 싶으면 **디버그 빌드**가 서명되어 바로 설치된다: `./gradlew assembleDebug -PmateUrl='https://api.내도메인.com/travel.html?api=https://api.내도메인.com'`(결과 `app/build/outputs/apk/debug/app-debug.apk`, `adb install -r`). 디버그는 실행 인텐트·저장값이 화면 주소를 바꿀 수 있어 **공개 배포용이 아니다**(`android/README.md` 이유 절). 디버그 빌드는 서버 STT·소리 주소 제한이 없다.
- **막힐 곳 2(http 차단):** 요청 문서에는 "릴리스는 http를 막는다"고 적혀 있었다. **그러나 `android/README.md`와 `AndroidManifest.xml`(`usesCleartextTraffic="true"`)은 http를 막지 않는다**(릴리스도 같다. "배포 빌드에서는 막을 것"이라고만 적힘). 즉 http 차단은 아직 없고, https를 쓰는 이유는 마이크 허용(브라우저·WebView 규칙)과 안전이다. 이 차이는 개발자에게 알린다.
- **막힐 곳 3(마이크):** 태블릿에서 첫 실행 때 마이크 권한을 묻는다. 거부하면 말이 안 된다(권한 설정에서 허용). 실기기 마이크·스피커 반응은 **확인 못 함**(에뮬레이터는 마이크가 없다).
- 되돌리기: `adb uninstall com.lgmate.travel.shell`.
