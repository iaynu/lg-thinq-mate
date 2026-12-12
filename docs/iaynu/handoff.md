# 개발 A 인수인계 (2026-12-10 기준)

## 지금 상태

- `main`: PR #2(개발 A 파트 설정과 스키마 v1 초안) 병합됨
- `feat/iaynu/contract-v1.3`(계약 1.3.0-draft, 커밋 전): `Intent.source`, `PendingQuestion.proposal_id`, `UnderstandContext.open_proposals`(요약 목록, `open_proposal_ids` 대체). 자세한 내용은 `contract-v1.1-notes.md`
- `feat/iaynu/contract-cleanup`(계약 1.2.0-draft, 커밋 전): `tts_done`·`tts_stopped`의 `turn_id` 필수, 화면 규칙을 description으로 이동, fastapi·pydantic 고정, demo02 순서 정정
- PR #3(`feat/iaynu/schema-v1-1`, 계약 1.1.0-draft): 리뷰 대기
- 로컬 브랜치(원격에 없음)
  - `feat/iaynu/day1-integration`: `core-server`, `module-stubs`, `approval-gate`를 합쳐 둔 곳. `voice-bridge` 병합과 1일차 공유 전 수정 6건은 아직 커밋 전
  - `feat/iaynu/voice-bridge`: M1 JS 브리지 계약과 가짜 브리지
- `docs/iaynu/dev-a-rules.md`: A 파트 전용 규칙
- `docs/iaynu/day1-prompts.md`: 1일차 지시문 ①~⑥
- `docs/iaynu/schema-v1-review.md`: Fable 검토 결과
- `docs/iaynu/day1-final-review.md`: 1일차 공유 전 검토 결과(내일 할 것, 팀원에게 확인할 질문)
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

1. 1일차 수정 커밋(사용자 확인 뒤) → push·PR
2. PR #3 병합
3. 팀 공지(아래 알려진 한계 포함)
4. 0일차 회의: 0일차 질문 확인, 승인 게이트에 `condition_version` 확인이 추가된 것(개정안 4-5와 다름) 공유
5. 팀 답을 받아 TBD 반영
6. S1(끼어들기)·S2(호출어) 실기기 실험

## 공지문에 넣을 알려진 한계

- 음성 턴은 LLM 없이 이해한다. 기본 설정(`STUB_MODE` 비움 또는 `1`)에서는 M2가 규칙 stub이다. 지연 없이 응답한다: "추천"이 들어간 발화는 진행 중 여행이 있으면 "아직 그 요청은 처리할 수 없어요.", 없으면 "먼저 여행 모드를 시작해 주세요."를 말하고, 그 밖의 발화는 "잘 못 들었어요. 다시 말씀해 주세요."를 말한다.
- 음성 "응/아니/나중에" 승인은 `STUB_MODE=m3,m4,m5,m7`처럼 `m2`를 빼 진짜 M2(`server/nlu`)를 켰을 때만 동작한다. 기본 설정에서는 M2가 stub이라 승인 발화도 "잘 못 들었어요"로 끝난다. 켜면 음성 승인도 터치 승인과 같은 승인 게이트를 지나고, `observed.proposal_id`가 승인 대상과 같을 때만 통과하며 아니면 재확인한다. 화면의 의무는 두 가지다: ① 턴을 보낼 때 `observed.proposal_id`를 사용자가 본 변경안 ID로 채운다, ② `speaking` 응답의 `reply.pending_question.proposal_id`가 있으면 그 변경안을 앞에 띄운다.
- 한 세션에 진행 중 여행은 1개다. 두 번째 `POST /v1/trips`는 409 `INVALID_STATE`이고, 같은 `request_id` 재전송은 기존 여행을 돌려준다. 진행 중 여행을 조회하는 API는 아직 없다.
- stub 모드에서는 `processing`→`speaking`이 약 3밀리초라, 처리 중 취소를 손으로 시험할 수 없다(취소는 테스트의 지연 주입으로 확인한다).
- 추천·코스·되돌리기 응답은 stub을 거치지 않는다. `STUB_MODE`를 바꿔도 API 결과는 바뀌지 않는다(바뀌는 것은 시각뿐).
- 되돌리기안은 옛 일정의 검사 결과를 그대로 싣는다. 조건이 바뀐 뒤에도 위반 0건으로 승인된다. M5 연결 때 해소된다.
- 상황 주입, 종료 요약, 영상·장소·기억·지표 요약은 고정 응답이다.
- 화면을 새로 고치면 현재 상태를 다시 읽을 API가 없다.

## 주의

- 워크트리는 `main`에서 만든다. PR #3 병합 전에 계약 1.1이 필요하면 `feat/iaynu/schema-v1-1`에서 만든다
- 브랜치 이름은 `<타입>/iaynu/<기능>` (예: `feat/iaynu/core-server`, `feat/iaynu/voice-bridge`)
- 커밋·push 전에는 사용자에게 확인받는다 (`AGENTS.md`)
- 원격에 `module/m4` 브랜치가 있다. M4 계약은 그 작업자와 맞춘다
- 홈 폴더의 `travel-mode-a/`는 옛 사본이다. 수정하지 않는다
