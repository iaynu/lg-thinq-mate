# LG전자 AX 팀 프로젝트 규칙
이 파일은 Claude Code, Codex 등 모든 AI 도구가 따르는 팀 규칙입니다.

## 팀원
| 이름 | GitHub ID | 역할 |
|---|---|---|
| 이용직 | iaynu | 팀장 |
| 서성민 | seoseongmin1 | 팀원 |
| 황창연 | doosh2311 | 팀원 |
| 정유림 | danizuriyurimii | 팀원 |
| 이은지 | dmsji746-ctrl | 팀원 |

## 브랜치 규칙
- 형식: `<타입>/<영문 이름>/<기능>`
- 타입: feat(새 기능), fix(버그), docs(문서), refactor(정리), test(테스트), chore(설정)
- 예시: `feat/taewoo/alert-setting`, `docs/taewoo/erd`

## 커밋 규칙
- 형식: `타입: 한글 요약`
- 커밋 하나에는 의도 하나만 담습니다.

## 작업 순서
1. 최신 main 받기
2. 규칙에 맞는 브랜치 만들기
3. 작업 → 커밋 → push
4. Code Review Rules로 셀프 리뷰 → PR 올리기
5. 팀원 1명이 승인하면 PR을 올린 사람이 merge

## 최신 내용 받기
- `git switch main` → `git pull`
- 작업 중인 브랜치에 main 변경을 반영할 때: 위를 먼저 한 뒤 `git switch <내 브랜치>` → `git merge main`

## PR 규칙
- 제목: `타입: 한글 요약`
- 본문: `.github/pull_request_template.md` 형식
- PR 전에 Code Review Rules로 셀프 리뷰하고, 결과를 "AI 리뷰 결과"에 적습니다.
- PR 전에 최신 main을 내 브랜치에 합쳐서 충돌이 없는지 확인합니다.

## 충돌 해결
- PR을 올린 사람이 자기 브랜치에서 해결합니다.
- 충돌난 양쪽 내용을 보여주고, 어떻게 합칠지 사용자에게 확인받은 뒤 반영합니다.
- 다른 사람이 쓴 부분의 의도가 애매하면 그 사람과 상의합니다.

## 에이전트 규칙
- main에서 바로 작업하지 않고 규칙에 맞는 브랜치부터 만듭니다.
- main 직접 push와 force push는 하지 않습니다.
- `.env`, API 키, `docs/00_source/`의 파일(README.md 제외)은 절대 커밋하지 않습니다.
- 커밋·push 전에 변경 요약을 보여주고 확인을 받습니다.
- 코드를 바꾸면 `docs/`의 관련 산출물도 같은 PR에서 고칩니다.

## Code Review Rules
- API 키·비밀번호가 코드나 프론트 환경변수에 들어가지 않았는가
- 사용자 입력을 검증하고, 실패 시 사용자에게 안내하는가
- AI 호출에 타임아웃과 실패 시 대체 동작이 있는가
- 프론트와 백엔드의 API 요청·응답 형식이 docs의 명세와 같은가
- 코드를 바꿨는데 docs/의 관련 문서가 그대로면 지적한다

## 산출물 작성 규칙 (docs/ 문서를 만들 때)
- 근거: docs/00_source/report.md와 앞 단계 산출물만 근거로 쓴다
- 보고서에 없는 내용은 지어내지 말고 [확인 필요]로 표시한다
- 저장 위치: docs/<작업자 영문 이름>/ 에 저장하고, 다른 사람 폴더와 docs/00_source는 수정하지 않는다
- ID 규칙: 모든 항목에 ID를 붙이고 근거가 되는 상위 ID를 함께 적는다
  순서: PP → REQ → UC → FR/NFR → SCR·API·TBL·AI → KPI (PP에는 보고서 페이지 번호)
- 파일을 만들면 "사람이 결정해야 할 것"을 빠짐없이 따로 알려준다.
  중요한 순서대로 쓰고, 다음 단계에 영향을 주는 것에는 [먼저 결정]을 붙인다
