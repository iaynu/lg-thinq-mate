# 개발 A 인수인계 (2026-12-10 기준)

## 지금 상태

- `main`: PR #2(개발 A 파트 설정과 스키마 v1 초안) 병합됨
- PR #3(`feat/iaynu/schema-v1-1`, 계약 1.1.0-draft): 리뷰 대기
- 로컬 브랜치(원격에 없음)
  - `feat/iaynu/core-server`: M6 서버 뼈대와 계약 테스트
  - `feat/iaynu/module-stubs`: 위 뼈대 위에 모듈 stub과 계약 자동 생성
  - `feat/iaynu/approval-gate`: core-server의 뼈대 커밋에서 시작. 승인 게이트·턴 취소 작업용
- `docs/iaynu/dev-a-rules.md`: A 파트 전용 규칙
- `docs/iaynu/day1-prompts.md`: 1일차 지시문 ①~⑥
- `docs/iaynu/schema-v1-review.md`: Fable 검토 결과
- `docs/iaynu/schema-v1.1-recommendation.md`, `contract-v1.1-notes.md`: 1.1 권장안과 서버 작업자용 메모

## 1.1에 들어간 것

- 필-1·3·4·5·6·7·8·9
- 필-2 중 A 소유분(`ChangeProposal`의 `trip_id`, `itinerary_id`, `created_by_request_id`, `proposed`)
- 브리지 시각 필드 필수(`t_speech_end`, `t_speech_start`, `t_stopped`)
- 오류 코드 `INVALID_STATE`
- 턴 응답은 202 + `Turn`, 결과는 WS `turn.state`(`reply`는 `speaking`에만, `error`는 `failed`에만 넣고 각각 필수)

## 남은 것

- `TBD(0일차)` 표시 항목
- 검토 문서의 권장 사항 중 미반영분
- 검토 문서 3절의 0일차 질문(B·C·UI)

## 남은 일 (순서대로)

1. PR #3 병합 → core-server PR
2. 0일차 회의: 0일차 질문 확인, 승인 게이트에 `condition_version` 확인이 추가된 것(개정안 4-5와 다름) 공유
3. 팀 공유 전 검토
4. 팀 답을 받아 TBD 반영
5. S1(끼어들기)·S2(호출어) 실기기 실험

## 주의

- 워크트리는 `main`에서 만든다. PR #3 병합 전에 계약 1.1이 필요하면 `feat/iaynu/schema-v1-1`에서 만든다
- 브랜치 이름은 `<타입>/iaynu/<기능>` (예: `feat/iaynu/core-server`, `feat/iaynu/voice-bridge`)
- 커밋·push 전에는 사용자에게 확인받는다 (`AGENTS.md`)
- 원격에 `module/m4` 브랜치가 있다. M4 계약은 그 작업자와 맞춘다
- 홈 폴더의 `travel-mode-a/`는 옛 사본이다. 수정하지 않는다
