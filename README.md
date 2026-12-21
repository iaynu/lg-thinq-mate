# lg-thinq-mate

LG AI Mate **Travel 모드**: 운전하면서 말로 나들이 코스를 짜고 바꾸는 AI 비서 (LG AX School 3차)

## 주요 기능

- 말로 목적지, 도착·귀가 시각, 분위기, 동행을 정하면 장소를 추천하고 코스 초안을 만듭니다.
- 비, 대기 같은 상황이 생기면 변경안을 제안합니다. 확정 일정은 사용자가 승인해야만 바뀝니다.
- 버튼으로 되는 것은 말로도 됩니다. 말과 버튼은 같은 연산을 타고, 시험으로 결과가 같은지 확인합니다.
- AI가 말하는 중에도 사용자가 끼어들 수 있습니다. 기기 음성을 멈추고 진행 중인 서버 작업을 취소합니다.
- 여행을 마치면 다음에 갈 곳과 회고 답을 정리해 보여 줍니다.

주행, 날씨, 대기 같은 상황은 시뮬레이션으로 시연합니다. ThinQ 가전 제어는 화면 모의입니다.

## 구성

| 담당 | 모듈 |
|---|---|
| 개발 A | M1 음성 입출력, M2 대화 이해, M6 코어 백엔드 |
| 개발 B | M3 영상·찜, M7 장소 데이터 |
| 개발 C | M4 추천·조건 판정, M5 일정·경로·시뮬레이션 |
| UI-1 | 대화·추천·주행 화면 |
| UI-2 | 콘텐츠·코스·변경·기록·운영 화면 |

| 폴더 | 내용 |
|---|---|
| `server/` | Python 서버(FastAPI REST + WebSocket, Pydantic v2), 대화 이해(규칙 계층 + LLM), STT·TTS 연결, 추천·일정 엔진 |
| `contracts/` | 서버 스키마에서 자동 생성한 `openapi.json`·`types.ts`·`events.ts`, 화면과 앱 사이의 브리지 계약(`BRIDGE.md`) |
| `web/demo/` | 시연 화면(`travel.html`)과 화면 시험 |
| `android/` | 시연 화면을 띄우는 Android WebView 셸 |
| `docs/` | 설계·평가·운영 문서 |

## 현재 상태

12월 22일 시연을 준비하고 있습니다. 시연 대본의 장면은 서버와 화면이 모두 연결돼 있습니다.

- 계약(스키마) 버전: `1.6.9-draft`
- 서버 테스트: 6,490개 통과, 실패 0 (12월 20일 PR #136 기록)
- 화면 테스트: 184개 통과 (12월 20일 PR #136 기록)
- 규칙 감사: 145개 통과

아직 확인하지 못한 것:

- 실기기 마이크와 소음 방어(소음 게이트)는 확인하지 못했습니다. 에뮬레이터 마이크는 무음입니다.
- 날씨는 지역 파일의 예시 값입니다.
- 말 이해 평가 결과와 남은 결함은 [`docs/iaynu/milestones.md`](docs/iaynu/milestones.md)에 정리돼 있습니다.

## 실행 방법

`server/`에서 가상환경을 만들고 `python -m pip install -e ".[dev]"`를 한 뒤, 터미널 두 개로 띄웁니다.

```bash
# 1) 서버 (server/ 에서)  http://127.0.0.1:8000
python -m scripts.serve

# 2) 시연 화면 (저장소 루트에서, --directory web/demo와 --bind 127.0.0.1을 빼지 않습니다)
python -m http.server 5500 --bind 127.0.0.1 --directory web/demo
```

Chrome에서 `http://127.0.0.1:5500/travel.html`을 엽니다. 시연 설정(장소 파일, 시연 시계, LLM·STT·TTS 켜기)은 [`web/demo/README.md`](web/demo/README.md)와 [`docs/iaynu/deploy.md`](docs/iaynu/deploy.md)를 따릅니다. API 키는 `.env`에만 두고 저장소에 올리지 않습니다(저장소 루트의 `.env.example` 참고).

테스트:

```bash
cd server && python -m pytest -q
node --test web/demo/demo.test.js web/demo/travel.test.js
```

## 문서

- [개발 A 마일스톤 기록](docs/iaynu/milestones.md)
- [서버 실행·배포 설정](docs/iaynu/deploy.md)
- [시연 운영](docs/iaynu/demo-ops.md)
- [브리지 계약](contracts/BRIDGE.md)

## 팀

| 이름 | GitHub | 역할 |
|---|---|---|
| 이용직 | [@iaynu](https://github.com/iaynu) | 팀장 |
| 서성민 | [@seoseongmin1](https://github.com/seoseongmin1) | 팀원 |
| 황창연 | [@doosh2311](https://github.com/doosh2311) | 팀원 |
| 정유림 | [@danizuriyurimii](https://github.com/danizuriyurimii) | 팀원 |
| 이은지 | [@dmsji746-ctrl](https://github.com/dmsji746-ctrl) | 팀원 |

## 작업 방법

브랜치, 커밋, PR 규칙은 [AGENTS.md](AGENTS.md)를 따릅니다.
