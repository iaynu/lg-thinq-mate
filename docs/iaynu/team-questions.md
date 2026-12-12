# 팀에 확인할 것 (2026-12-10, Fable 공유 전 검토 기준)

## 개발 B (영상·장소)
1. `providers.preloaded(video_id)`의 반환값. 지금 `ExtractedPlace`에는 좌표·등록자·확인 날짜가 없습니다(C-11).
2. `search_places`·`route_matrix`·`weather`의 반환 키와 `area` 모양(개발 C와 함께).
3. `analyze(content_id)`를 서버가 직접 기다릴지, 작업 큐로 둘지. 진짜 모듈 경로.
4. 영상 업로드를 누가 할지. API는 파일을 받는데 `pickVideo()`는 `file_ref` 문자열만 돌려줍니다.

## 개발 C (추천·일정)
1. `replan(event, itinerary, snapshot)`의 `event` 모양. 되돌리기 때 현재 확정본도 필요한지.
2. `plan(stops, snapshot)`의 `stops`가 `place_id` 목록이면 되는지. `id`·`version`·`status`는 서버가 덮어써도 되는지.
3. `check(target, snapshot)`의 `target` 타입.
4. `recommend`·`plan`·`replan`이 동기인지 비동기인지, 예상 소요 시간.
5. 진짜 모듈 import 경로, 진짜 M5가 `clock.now()`를 같은 위치에 두는지.
6. 경로 좌표(`Geometry`)를 화면에 어떻게 전달할지.
7. `similar`의 반환 타입, `should_suggest(state)`의 `state` 모양.

## UI 1·2
1. 화면을 어느 출처에서 띄우는지(별도 개발 서버 / 프록시).
2. 새 턴에 `supersedes`, `barge_in`, `observed`(특히 `proposal_id`)를 채울 수 있는지.
3. 읽기가 끝난 턴을 서버에 알릴지.
4. 새로 고침 뒤 상태를 어떻게 되찾을지(이벤트 다시 받기 / 조회 API).
5. `session_id`를 화면이 만들어 유지하는지.
6. `pickVideo()`가 무엇을 돌려주면 되는지.

## 전원
- 승인할 때 조건 버전도 확인합니다(개정안 4-5와 다름).
- 턴 응답은 202 + WebSocket `turn.state`입니다.
- 4-4에 없는 `GET /v1/places`를 추가했습니다(개발 B, UI 2 확인).
- PR #3은 팀원 1명의 승인이 필요합니다.

## 개발 C 추가 확인 (Fable 슬롯 키·파이프라인 검토에서)
- 말한 표현("여섯 시 반")을 판정 가능한 값으로 바꾸는 함수를 M4가 가질지, 키별 저장 형식
- margin의 less·more가 몇 분인지
- M4가 판정하지 못하는 조건(other)을 원장에 넣을지
- place_type이 값 하나인지 목록인지
- 확정 일정이 있을 때 조건이 바뀌면 다시 추천할지, 일정을 다시 검사해 변경안을 낼지

## UI 1·2 추가 확인 (승인 확인 규칙, Fable 판단)
- 턴을 보낼 때 observed.proposal_id에 사용자에게 가장 최근에 보여 주거나 들려준 변경안 ID를 넣을 수 있는지
- speaking 응답에 pending_question.proposal_id가 있으면 그 변경안을 화면 앞에 띄우고, 이후 턴의 observed에 그 ID를 넣을 수 있는지
- 위 규칙이 들어가기 전에는 음성 승인이 "이 코스로 확정할까요?" 재확인만 반복된다(터치 승인은 정상)

## 개발 C 추가 (집계)
- 턴 성공률은 result가 아니라 outcome(spoken, clarified, refused, fallback, apologized, failed) 기준으로 계산하고, 분모는 cancelled를 뺀 전체로 하는 데 동의하는지
