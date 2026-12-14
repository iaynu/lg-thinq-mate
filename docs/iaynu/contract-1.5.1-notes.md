# 계약 1.5.1 변경과 남은 일 (개발 A, 2026-12-14)

근거: 이슈 #27 개발 C 댓글(C-2, C-3, C-7, 계약 1.5 보기 값)과 Fable 검토. 주인 승인. 계약 1.5 설계서(`contract-1.5-design.md`)의 뒤에 붙일 내용이다(설계서는 아직 main에 없어 따로 둔다).

## 1.5.1 변경

계약(`server/schemas.py`, `CONTRACT_VERSION = "1.5.1-draft"`, 생성물 `contracts/` 다시 만듦). 모두 선택 칸이나 설명이라 1.5 클라이언트는 그대로 돈다.

| 무엇 | 바뀐 것 |
|---|---|
| `Candidate.detour_min` 설명 | "이곳에 들르면 늘어나는 주행 시간(분, 올림). 머무는 시간은 넣지 않는다. 목적지가 없거나 다음 지점이 목적지가 아니면 비운다." (C-2) |
| 준비 질문 보기 값 | 계약 값 목록: mood = `relaxed`·`food`·`culture`·`view`, companions = `solo`·`friends`·`family`. 조건 키 설명과 `PrepQuestionKey` 설명에 적었다. `app/main.py`의 임시값 `rest`·`alone`을 바꿨다. 화면 버튼은 UI 기준본대로 분위기 3개(`relaxed`·`food`·`culture`)와 `skip`이고, `view`(경치)는 말로만 받는다. 동행 버튼은 3개 + `skip`. `skip`은 원장에 넣지 않는다. |
| `TripCondition.due_at`(선택) | `arrive_by`·`return_by`의 "HH:MM"을 서버가 정할 때(`core.apply_patch`) 정한 때 이후 처음 오는 그 시각을 날짜까지 담는다. 클라이언트는 보내지 않는다(`TripConditionInput`에는 없다). |
| `Stop.place`(선택) | 장소 이름·요약. 모양은 `Candidate.place`와 같은 `PlaceSummary`. M5가 채운다. |
| `ConditionCheck.fetched_at` 설명 | 필수 그대로. "계산에 쓴 외부 조회 중 가장 오래된 시각. 외부 조회가 없으면 계산 시각." |

서버.

- 도착·귀가 순서 검사(`app/times.ledger_order_violation`, REST `_check_times`와 음성 `_conditions`)는 `due_at`으로 비교한다. 오전·오후 없이 말한 귀가 시각을 도착 이후로 정할 때도 원장의 `due_at`을 쓴다(`resolve_items(current_due=...)`).
  - 고친 문제: 도착 15:00·귀가 18:00에서 15:30에 귀가를 바꾸면, 도착을 "내일 15:00"으로 읽어 거절했다. 이제는 받는다.
  - 자정 귀가 00:00은 다음 날로 정해져 도착보다 뒤다.
  - `due_at`이 없는 옛 원장 값만 예전처럼 지금 기준으로 읽는다.
  - 날짜는 시각 값이 바뀔 때만 다시 정한다. 같은 "HH:MM"으로 다시 쓴 조건(여유 `margin_min`·scope만 바꿈)은 이전 `due_at`을 그대로 옮긴다. 예: 18:10에 귀가 18:00의 여유만 바꿔도 "내일 18:00"이 되지 않고, 15:30에 지난 도착 15:00의 여유를 바꿔도 순서 위반으로 거절하지 않는다.
- 엔진 제한 시간은 음성 2초(`pipeline.ENGINE_TIMEOUT_S`), REST 3초(`core.REST_ENGINE_TIMEOUT_S`)다. 환경 변수 `ENGINE_TIMEOUT_S`(0.5~5.5초)·`REST_ENGINE_TIMEOUT_S`(0.5~10초)로 바꾼다(C-3). 범위 밖이거나 수가 아니면 기본값을 쓰고 시작 로그에 경고 한 줄을 남긴다. 턴 전체 6초와 안전장치 min(제한, 남은 시간 − 0.5초)는 그대로다.
- 되돌리기 replan의 event에 서버가 `current`(지금 확정본, Itinerary 깊은 복사본)를 넣는다: `{"kind": "revert", "target_version", "current"}`(C-7).
- stub 인자 모양을 개발 C 엔진과 맞췄다(C-7): `m4.similar(place, keep_attrs, snapshot)`, `m5.route(itinerary, snapshot)`. snapshot은 지금 조건 원장이다.

## 남은 일(다음 단계에서 구현)

1. **set_margin 처리**: 지금 서버는 set_margin 의도를 처리하지 않는다. 정할 규칙(개발 C 제안 C-5).
   - less·more는 5분씩 줄이거나 늘린다. 말한 분이 있으면 그 값을 쓴다.
   - 상한은 60분, 하한은 0분이다. none은 0분이다.
   - other 조건은 원장에서 뺀다(판정하지 않는다).
   - 대상 키(개발 A 권고, **미확정**):
     - 키(return_by·arrive_by)를 말했으면 그 키를 바꾼다.
     - 말하지 않았고 시각 조건이 하나뿐이면 그 키를 바꾼다.
     - 둘 다 있으면 묻지 않고 둘 다 바꾼 뒤 읽어 준다. 예: "도착·귀가 여유를 각각 15분으로 늘렸어요".
     - set_margin은 `due_at`을 옮기지 않는다(시각 값이 그대로라 날짜도 그대로다).
2. **준비 질문 값 변환표**: 지금 서버는 준비 질문의 말 답을 처리하지 않는다(서버 ③).
   - 말로 온 답을 표로 값에 맞춘다. 예: "혼자"→`solo`, "친구랑"·"애인이랑"→`friends`, "가족"·"아이들"→`family`, "쉬고 싶어"→`relaxed`, "맛집"→`food`, "전시"·"역사"→`culture`, "산책"·"공원"·"해변"·"바다 보고"·"경치"→`view`(개발 C 엔진의 뜻과 같다).
   - 모르는 말이면 보기를 다시 묻는다. "건너뛸게"→`skip`이고, 원장에 넣지 않는다.
   - 화면 버튼은 이미 같은 값을 보낸다(분위기 버튼에는 `view`가 없다. 경치는 말로만 받는다).
3. **similar·route 호출부**: 서버는 아직 `similar`·`route`를 부르지 않는다(stub 인자 모양만 맞췄다). find_similar 경로와 경로 그리기 연결 때 snapshot을 넘긴다.

## 개발 C 브랜치 병합 메모(`feat/doosh2311/mvp-merge` f6f5cb9 기준, Fable 검토)

이 브랜치와 겹치는 곳. 새로 생기는 충돌 7곳.

- `server/app/core.py` 4곳:
  - `_check_times` 설명 글.
  - 순서 검사 줄(`ledger_order_violation(...)`).
  - 되돌리기 read의 돌려주는 값(이 브랜치는 지금 확정본을 함께 읽는다).
  - 되돌리기 event: 이 브랜치의 `current`와 C의 `situation_version`을 **둘 다** 넣는다.
- `server/app/pipeline.py` 3곳: import, `_conditions`, 순서 검사.

전부터 있던 충돌 3곳: `templates.py`, `llm.py`, `main.py` 앞부분.

병합할 때 `due_at` 계산(`core.apply_patch`)과 순서 검사의 "지금"을 C 엔진과 같은 시계 `clock.trip_now(trip_id)`로 맞춘다. 지금은 `clock.now()`·`ctx.now`를 쓴다.

## 개발 C가 맞출 것

1. `similar`·`route`에 snapshot 인자를 더한다: `similar(place, keep_attrs, snapshot)`, `route(itinerary, snapshot)`.
2. 귀가 시각은 `at_trip_day`(자정 귀가를 그날 0시로 읽는다) 대신 원장의 `due_at`을 읽는다.
3. `Stop.place`는 `PlaceSummary`라 `data_source`가 필수다.

## UI 요청(한 줄)

`due_at`의 날짜가 오늘이 아니면 화면에 "내일"을 붙여 보인다(예: "귀가 내일 00:00").
