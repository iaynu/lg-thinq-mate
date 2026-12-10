# lg-thinq-mate

LG AI Mate **Travel 모드**: 운전하면서 말로 나들이 코스를 짜고 바꾸는 AI 비서 (LG AX School 3차)

## 하려는 것

- 말로 조건(귀가 시각, 거리 등)을 말하면 장소를 추천하고 코스를 만듭니다.
- 영상에서 찾은 장소를 찜해 두고 추천에 활용합니다.
- 비, 지연 같은 상황이 생기면 변경안을 제안합니다. 일정은 사용자가 승인해야 바뀝니다.
- AI가 말하는 중에도 사용자가 끼어들 수 있습니다.

주행과 일부 상황(비, 지연 등)은 시뮬레이션으로 시연합니다.

## 구성

| 담당 | 모듈 |
|---|---|
| 개발 A | M1 음성 입출력, M2 대화 이해, M6 코어 백엔드 |
| 개발 B | M3 영상·찜, M7 장소 데이터 |
| 개발 C | M4 추천·조건 판정, M5 일정·경로·시뮬레이션 |
| UI-1 | 대화·추천·주행 화면 |
| UI-2 | 콘텐츠·코스·변경·기록·운영 화면 |

예정 기술: Android(WebView), Python(FastAPI, Pydantic)

## 현재 상태

설계 단계입니다. 아직 실행할 수 있는 앱은 없습니다.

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
