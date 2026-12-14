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

## 개발 C 병합 결과(2026-12-14, `feat/iaynu/merge-dev-c`)

main `023ec82`(계약 1.5.1)에 `feat/doosh2311/mvp-merge` `f6f5cb9`를 합쳤다. 개발 C의 코드(`travel/`, `planner/`, `recommend.py`, `nlu/`의 새 파일, `web/demo/`, Android)는 고치지 않았다. 서버 테스트는 4444개가 모두 통과했다(개발 C의 M4·M5 엔진 테스트 포함, Python 3.9). `web/demo` 35개도 통과했다.

### 충돌 해결

| 곳 | 해결 |
|---|---|
| `nlu/templates.py` | main의 "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요." 문구에, 개발 C가 더한 템플릿(`rec.top`·`rec.violated`·`rec.unknown`·`dest.set`)의 `.past` 갈래를 함께 둔다. |
| `nlu/llm.py` | LLM 구현이 두 개다: main은 Anthropic, 개발 C는 OpenAI(`openai_client.py`·`grounding.py`). 둘 다 한 파일에 두었다(임시, 아래 4번). Anthropic이 켜져 있으면 그쪽을 쓴다. 개발 C 갈래(`understand_llm_openai`)는 Anthropic이 꺼져 있고 명시 스위치 `NLU_PROVIDER=openai`가 있을 때만 부른다. 기본은 부르지 않고 되묻는다. `OPENAI_API_KEY`는 STT 전용이라, 그 키만 있어서는 발화가 나가지 않는다. |
| `app/approval.py`(Fable 검토 반영) | 질문 없는 "아니" 거절을 좁혔다(아래 5번). 판정은 `approval.seen_situation_no` 한 함수이고, `pipeline.route`의 닫힌 질문 갈래도 같은 함수를 부른다. |
| `app/main.py` 시작 | 실제 엔진이면 지역 파일 검사를 먼저 하고, 그다음 LLM 시작·예열을 한다. 개발 C가 `revert`에 덧붙이던 `current`(잠금 밖에서 읽음)는 뺐다. core가 잠금 안에서 넣는다. |
| `app/core.py` | `_check_times` 설명을 합쳤다. 순서 검사는 `ledger_order_violation(…, clock.trip_now(trip_id))`다. 되돌리기 read는 (대상, 원장, 지금 확정본, 상황 버전)을 돌려주고, event의 `current`와 변경안을 열 때의 `situation_version`을 둘 다 쓴다. |
| `app/pipeline.py` | import를 합쳤다. 개발 C의 `_resolve_times`(시연 시각 `ctx.trip_now`)에 원장 `due_at`(`current_due`)을 넘긴다. `_order_broken`은 `ledger_order_violation`이다. |

### 시연 시계에 맞춘 것

- 시각 조건의 날짜(`due_at`)와 도착·귀가 순서 검사의 "지금"은 `clock.trip_now(trip_id)`다.
  - `TRAVEL_SIM_START`가 있으면 시연 시각이고, stub이면 `clock.now()`와 같다.
  - 기록 시각(`updated_at`)은 `clock.now()` 그대로다.
- 코드: `apply_patch(…, now, due_now)`, `Basis.project(…, now=, due_now=)`.
  - REST는 `_op_patch_conditions`가 trip_now를 한 번 읽어 날짜와 순서 검사에 같이 쓴다.
  - 음성은 `TurnContext.trip_now`를 쓴다.
- 테스트: `tests/test_merge_dev_c.py` 5개(REST·음성 각각 날짜와 순서).

### 엔진이 실제로 채우는 값(`STUB_MODE=m3,m7`, 기본은 지금처럼 stub)

- **장소 이름**: `Candidate.place`(PlaceSummary)를 채운다.
  - `data_source`: 영상 분석이면 `video`, 아니면 place_id의 공급자, 없으면 `team`.
  - `as_of`: 가장 오래된 정보의 날짜.
  - 추천·목적지 문장은 place_id 대신 이름(`{name}`)을 읽는다.
- **이동 시간**: `travel_min`(주행 분)이다. 경로를 못 구한 장소는 null이다.
  - `detour_min`은 늘어나는 주행만 세고, 코스 초안 뒤에는 null이다.
- **위치 구분**: `area`는 목적지 주변 검색이면 `near_destination`, 가는 길 검색이면 `on_route`다. `origin`은 둘 다 `destination_area`다. 찜에서 온 후보는 area가 없다.
- **arrive_by 판정**: 목적지 도착 예상(ETA)이 있을 때만 판정한다. 목적지가 코스에 없으면 `unknown`(destination_eta_unknown)이다.
  - 여유는 `margin_min`, 없으면 정책 기본 10분이다.
  - ETA > 조건이면 violated, 여유 안이면 met + `margin_short`다.
- **이름 없는 장소 제외**: 이름이 비어 있는 장소는 추천 후보에서 뺀다.
- **`Stop.place`**: 아직 채우지 않는다(`to_itinerary`가 넣지 않는다).
- **되돌리기**: 이제 core가 `current`를 넘기므로 M5가 diff를 계산한다. 예전에는 current가 없으면 diff를 비웠다.

### 개발 C 쪽에 남은 일(서버가 대신 맞출 수 없는 것)

1. `recommend.similar(place, keep_attrs)`와 `planner.route(itinerary)`에 snapshot 인자가 없다.
   - stub은 `similar(place, keep_attrs, snapshot)`, `route(itinerary, snapshot)`이다.
   - 서버는 아직 둘 다 부르지 않아 지금은 깨지지 않는다. 호출부를 만들 때 맞춰야 한다.
2. `travel/bridge._condition`과 상황 주입 `planner._inject`는 `at_trip_day`(여행 날짜에 시각을 붙이고 다음 날로 넘기지 않음)를 쓴다.
   - 자정 귀가 "00:00"은 그날 0시가 되어 violated로 나온다.
   - 원장 `due_at`을 읽도록 바꿔야 한다.
3. `bridge.to_itinerary`가 `Stop.place`(PlaceSummary, `data_source` 필수)를 채우지 않는다. `_summary`를 그대로 쓰면 된다.
4. **말 이해는 Claude API 하나로 간다(동의 요청).**
   - OpenAI 갈래(`openai_client.py`, `nlu/llm.py`의 "OpenAI 갈래" 절)는 지운다.
   - 개발 C의 검증층(`grounding.py`, `to_intent`의 검사: 발화에 나온 값만, 시각·분·번호 대조, 말하지 않은 범위 버림, 판정할 수 없는 조건이면 되묻기)은 가져와 Anthropic 출력에 씌운다.
   - `OPENAI_API_KEY`는 음성 인식(STT) 전용으로 남는다.
   - 그때까지는 `NLU_PROVIDER=openai`를 명시했을 때만 OpenAI 갈래를 쓴다.
5. **질문 없는 "아니" 거절을 좁혔다.** 걸린 질문이 없을 때 화면에 보이는 변경안 1개에 대한 "아니"를 거절로 받는 것은 다음 둘을 모두 만족할 때만이다.
   - 상황으로 열린 변경안(`trigger`가 rain·delay·hours·rest·nearby)이다.
   - 규칙으로 읽은 말(확신도 0.9 이상)이다. LLM이 읽은 거절(최대 0.8)은 질문 없이 닫지 못한다.

   사용자가 만든 초안과 되돌리기 변경안은 예전 규칙 그대로다(질문 없는 "아니"는 되묻기).

   **질문:** 실수로 거절한 상황 변경안을 다시 받을 방법이 있는가? 같은 상황을 다시 주입하면 새 변경안이 열리는지, 화면에 "다시 보기"가 있는지 알려 달라.
6. **근본 해법에 대한 의견 요청:** 상황 변경안이 열릴 때 서버가 승인 질문(`approve_proposal`)을 걸고 안내 문장("비가 와서 실내로 바꾸는 안이 있어요. 바꿀까요?")을 읽어 주면 어떤가. 그러면 "아니"가 늘 그 질문의 답이 되어 5번의 예외가 필요 없다. UI에도 같은 질문을 한다: 상황 변경안이 열릴 때 화면이 그 질문과 보기 버튼을 보여 줄 수 있는가.

### 병합 뒤 할 일

- 규칙 층 동작 검사 테스트를 만든다.
  - 층마다 낼 수 있는 의도 표(고정 문구·짧은 답 조합·일상 모드·되돌리기·비 조건·짧은 추천·시각 규칙)를 둔다.
  - 각 층에 부정 조각("안", "말고", "하지 마")을 끼워 넣은 말이 승인·거절·상태 변경 의도로 나오지 않는지 본다.
- 검증층을 Anthropic 출력에 씌운다. 그 뒤 골든셋으로 전후를 비교하고 나서 `openai_client.py`, OpenAI 갈래, HTTP 테스트(`test_nlu_http.py`, OpenAI 갈래 테스트)를 지운다.
