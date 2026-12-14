# 계약 1.5.1 변경과 남은 일 (개발 A, 2026-12-14)

근거: 이슈 #27 개발 C 댓글(C-2, C-3, C-7, 계약 1.5 보기 값)과 Fable 검토. 주인 승인. 계약 1.5 설계서(`contract-1.5-design.md`)의 뒤에 붙일 내용이다(설계서는 아직 main에 없어 따로 둔다).

## 1.5.1 변경

계약(`server/schemas.py`, `CONTRACT_VERSION = "1.5.1-draft"`, 생성물 `contracts/` 다시 만듦). 모두 선택 칸이나 설명이라 1.5 클라이언트는 그대로 돈다.

| 무엇 | 바뀐 것 |
|---|---|
| `Candidate.detour_min` 설명 | "이곳에 들르면 늘어나는 주행 시간(분, 올림). 머무는 시간은 넣지 않는다. 목적지가 없거나 다음 지점이 목적지가 아니면 비운다." (C-2) |
| 준비 질문 보기 값 | mood = `relaxed`·`food`·`culture`·`view`, companions = `solo`·`friends`·`family`(둘 다 + `skip`). 조건 키 설명과 `PrepQuestionKey` 설명에 적었다. `app/main.py`의 임시값 `rest`·`alone`을 바꿨다. 화면 버튼도 같은 값을 보낸다. `skip`은 원장에 넣지 않는다. |
| `TripCondition.due_at`(선택) | `arrive_by`·`return_by`의 "HH:MM"을 서버가 정할 때(`core.apply_patch`) 정한 때 이후 처음 오는 그 시각을 날짜까지 담는다. 클라이언트는 보내지 않는다(`TripConditionInput`에는 없다). |
| `Stop.place`(선택) | 장소 이름·요약. 모양은 `Candidate.place`와 같은 `PlaceSummary`. M5가 채운다. |
| `ConditionCheck.fetched_at` 설명 | 필수 그대로. "계산에 쓴 외부 조회 중 가장 오래된 시각. 외부 조회가 없으면 계산 시각." |

서버.

- 도착·귀가 순서 검사(`app/times.ledger_order_violation`, REST `_check_times`와 음성 `_conditions`)는 `due_at`으로 비교한다. 오전·오후 없이 말한 귀가 시각을 도착 이후로 정할 때도 원장의 `due_at`을 쓴다(`resolve_items(current_due=...)`).
  - 고친 문제: 도착 15:00·귀가 18:00에서 15:30에 귀가를 바꾸면, 도착을 "내일 15:00"으로 읽어 거절했다. 이제는 받는다.
  - 자정 귀가 00:00은 다음 날로 정해져 도착보다 뒤다.
  - `due_at`이 없는 옛 원장 값만 예전처럼 지금 기준으로 읽는다.
- 엔진 제한 시간은 음성 2초(`pipeline.ENGINE_TIMEOUT_S`), REST 3초(`core.REST_ENGINE_TIMEOUT_S`)다. 환경 변수 `ENGINE_TIMEOUT_S`·`REST_ENGINE_TIMEOUT_S`로 바꾼다(C-3). 턴 전체 6초와 안전장치 min(제한, 남은 시간 − 0.5초)는 그대로다.
- 되돌리기 replan의 event에 서버가 `current`(지금 확정본, Itinerary 깊은 복사본)를 넣는다: `{"kind": "revert", "target_version", "current"}`(C-7).
- stub 인자 모양을 개발 C 엔진과 맞췄다(C-7): `m4.similar(place, keep_attrs, snapshot)`, `m5.route(itinerary, snapshot)`. snapshot은 지금 조건 원장이다.

## 남은 일(다음 단계에서 구현)

1. **set_margin 처리**: 지금 서버는 set_margin 의도를 처리하지 않는다. 정할 규칙(개발 C 제안 C-5).
   - less·more는 5분씩 줄이거나 늘린다. 말한 분이 있으면 그 값을 쓴다.
   - 상한은 60분, 하한은 0분이다. none은 0분이다.
   - (개발 A 제안, 미확정) 대상 키(return_by·arrive_by)를 말하지 않으면 시각이 있는 키를 쓰고, 둘 다 있으면 묻는다.
   - other 조건은 원장에서 뺀다(판정하지 않는다).
2. **준비 질문 값 변환표**: 지금 서버는 준비 질문의 말 답을 처리하지 않는다(서버 ③).
   - 말로 온 답을 표로 값에 맞춘다. 예: "혼자"→`solo`, "친구랑"·"애인이랑"→`friends`, "가족"·"아이들"→`family`, "쉬고 싶어"→`relaxed`, "맛집"→`food`, "전시"·"산책"→`culture`, "바다 보고"·"경치"→`view`.
   - 모르는 말이면 보기를 다시 묻는다. "건너뛸게"→`skip`이고, 원장에 넣지 않는다.
   - 화면 버튼은 이미 같은 값을 보낸다.
3. **similar·route 호출부**: 서버는 아직 `similar`·`route`를 부르지 않는다(stub 인자 모양만 맞췄다). find_similar 경로와 경로 그리기 연결 때 snapshot을 넘긴다.
