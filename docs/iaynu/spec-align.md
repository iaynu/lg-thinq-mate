# 명세(시연 영상 S1~S15) 서버 맞춤

작성: 개발 A(iaynu), 2026-12-17. 근거: 명세 갭 분석(저장소 밖 `gap-spec.md`), 주인 승인 서버 1차 지시(12/18 분량), 주인 결정 2026-12-17(명세 숫자는 지역 파일로 정확히 맞춤), 명세 스토리보드(UI.html, 저장소 밖)의 머무는 분.
확정 시연 대본 맞춤은 `script-align.md`이고, 이 문서는 명세 흐름(spec)을 같은 서버에서 돌리기 위한 변경을 적는다.

## 1. 서버 1차 범위

| PR | 내용 | 상태 |
|---|---|---|
| 계약 1.6 | revise `move`·`fastest`(+`to_rank`), `ViaOption.stay_min`·`wait_min`, `ChangeProposal.detour`·`advisories`, 주입 `kind=clock` 값과 `GET /v1/demo/clock`, 회고 질문(`rating`) 규칙 | 병합(#110, 검토 반영 #112) |
| 프로필·지역 파일·시계 | `TRAVEL_DEMO_SCENARIO=script|spec`, 지역 파일 시연 선택 칸, `demo16-spec.json`, 시계 주입, #110 검토 6~8번 | 병합(#114) |
| 2차 | 카페 변경안·대기 변동·직행 확인·날씨 안내 재확인·회고 저장·명세 16문장 규칙·`test_spec_flow`·목적지 문장 정정(8절) | 이 PR |

## 2. 계약 1.6에서 바뀐 서버 동작

- 초안 고치기 `move`(한 곳을 `to_rank` 자리로 옮기고 그 순서 그대로 계산)와 `fastest`(엔진이 순서를 고른다: 위반이 가장 적고 귀가가 가장 이른 순서). 버튼과 말이 같은 연산(`core.compute_revision`)이고, 계산 전 검사는 `core._order_target` 한 곳이다. 비교는 새 칸 없이 새 초안의 `diff`(전후 귀가 예정)로 한다.
- "남은 방문지"는 두 곳 모두 **초안의 visited**다(`core._order_target`, `planner/order.py`). 초안을 연 뒤 출발해 그 초안의 방문지를 다녀왔으면 순번이 어긋나므로 `order.py`가 409 `INVALID_STATE`("코스를 다시 만들어 주세요")로 거절한다(#110 검토 7번).
- 말의 `move`·`fastest`·`to_rank`는 규칙 전용이다. LLM 모양·지시문은 1.5.3과 같다(`tests/test_contract_16.py` 스냅샷). 규칙이 아닌 출처(`source=llm` 등)의 `edit_plan`이 이 값을 실으면 `pipeline._understand`가 쓰지 않고 되묻는다(`llm_invalid_slots`, #112).
- `GET /v1/demo/clock`은 읽기만 한다. 주입 `kind=clock`은 이 PR부터 받는다(5절).
- 회고 질문(`rating`)은 여행 종료 뒤에 묻는다: 유효 조건은 모드 버전뿐이고 `target_id`는 끝난 여행 ID다.
- 목적지가 끝자리에서 옮겨지는지(#110 검토 8번): 서버의 목적지는 방문지가 아니라 검색 중심이다(`travel/bridge.py` `Call`: destination은 판정 조건이 아니라 검색 중심). 목적지 자체가 후보로 담긴 경우에만 방문지가 되고, 그때도 첫 코스 계산(`planner.plan`, 엔진 `plan_best`)이 목적지를 끝에 고정하지 않는다. `fastest`는 첫 코스와 같은 규칙이고 `move`는 사용자가 정한 자리 그대로다. 끝자리 고정은 엔진 규칙(개발 C)이라 이번에 바꾸지 않았다.

## 3. 시나리오 프로필 `TRAVEL_DEMO_SCENARIO`

`app/scenario.py`. 서버 시작 때(`main.lifespan` 맨 앞) 한 번, 기존 환경 변수의 값을 채우는 일만 한다. 값을 읽는 코드(`fixture_name()`, `sim_from_env()`, `demo_via.enabled()`)는 그대로이고 프로필을 모른다.

| 변수 | `script`(확정 대본) | `spec`(명세) | `places216`(216곳 시연) |
|---|---|---|---|
| `TRAVEL_FIXTURE` | `demo16.json` | `demo16-spec.json` | `places216.json` |
| `TRAVEL_SIM_START` | `2026-12-19T10:30+09:00` | `2026-12-19T10:30+09:00` | `2026-12-19T10:30+09:00` |
| `TRAVEL_SIM_FREEZE` | `1` | `1` | `1` |
| `TRAVEL_DEMO_VIA` | `saved_end` | (끔: 비어 있거나 없어야 한다) | (끔) |
| `TRAVEL_DEMO_FLOW` | (끔) | `spec`(2차: 카페·직행·회고 흐름, 8절) | (끔) |

- `spec`의 지역 파일 `demo16-spec.json`은 `"search_catalog": "places216.json"`으로 장소 검색과 검색으로 고른 곳 담기(`include_place_ids`)만 216곳 전체에서 한다. 추천 후보 풀·찜·구간(spec 곳끼리)은 그대로라 대본 숫자는 같다. 보조 장소가 낀 구간만 추정한다(`travel/providers/fixture.py`, `tests/test_search_catalog.py`).
- `places216`은 지역 우선 추천·먼 곳 안내·시작 지역·구간 추정을 지역 파일 표시 그대로 쓴다(`tests/test_places216_profile.py`).

- 변수가 없거나 비어 있으면 아무것도 하지 않는다(코드에 기본 프로필이 없다).
- 프로필과 다른 값이 이미 있으면 서버 시작이 실패한다(`ScenarioError`, 반쪽 조합 방지). 같은 값이면 그대로 둔다.
- 시작 로그 한 줄: `시연 시나리오 spec: TRAVEL_FIXTURE=demo16-spec.json, TRAVEL_SIM_START=…, TRAVEL_SIM_FREEZE=1, TRAVEL_DEMO_VIA=(끔), TRAVEL_DEMO_FLOW=spec`.
- `script`가 채우는 값은 `script-align.md`의 "설정" 줄과 글자 그대로 같다(`tests/test_spec_profile.py`가 그 줄을 읽어 비교한다). 그 줄에 `TRAVEL_SIM_FREEZE=1`을 더했다(3절에서 이미 권하던 값, 05·06 고정 문장이 이 값에서 맞는다).
- 프로필끼리의 차이(머무는 분·대기 분·비 시간대·구간표)는 코드가 아니라 지역 파일 데이터다(4절). LLM 지시문·모양은 프로필과 상관없이 그대로다.

## 4. 지역 파일 시연 선택 칸과 `demo16-spec.json`

선택 칸(`planner/region_extra.py`, 지역 파일 최상위, `demo_themes`처럼). 없으면 지금 동작이다(`demo16.json`·`gyeongju.json`·`yangpyeong.json`에는 없다). 공급자(`travel/providers`, 개발 B)는 고치지 않았다: `load_fixture`가 돌려준 값에서 이 파일이 따로 읽는다. 서버 시작 때 검사한다(잘못되면 시작 실패).

| 칸 | 모양 | 쓰는 곳 |
|---|---|---|
| `demo_dwell_min` | `{place_id: 분}` | 코스 계산의 `PlanStopInput.dwell`(첫 코스 `planner.plan`, 시연 경유 끝 넣기). 없는 곳은 업종 기본값 |
| `demo_wait_min` | `{place_id: 분}` | 그 장소의 대기 분, 머무는 분에 더한다(카페 20 + 5 → 25). `demo_dwell_min`이 있는 곳만 |
| `demo_rain` | `[{start, end: "HH:MM", prob}]` | 2차의 승인 전 날씨 안내가 읽는다. 지금은 검사만 하고 원장·예보에 넣지 않는다 |

`demo16-spec.json`은 `scripts/make_demo16_spec.py`가 `demo16.json`에서 만든다(`demo16.json`은 그대로). 테스트가 파일과 스크립트 결과가 같은지 본다.
- 장소 "보문호반길"(`spec-bomun-lakeside`, 카페, 가상 시연 장소, 보문호 북쪽)을 더했다. 다른 지점과의 구간은 `demo16.json`과 같은 추정식(직선거리 × 1.3 ÷ 40km/h)이다. 보문호(`tour-126134`)는 바꾸지 않았다.
- 명세 숫자에 맞춘 구간(방향별): 태화강역 → 여미온 46분(S4·S7의 11:16 도착), 태화강역 → 대릉원 47분, 태화강역 → 월정교 47.5분(명세 S4 카드 46분 근처. 셋이 46분 동률이면 월정교가 첫 방문지가 될 수 있어 1~1.5분 차이를 둔다), 여미온·대릉원·월정교 → 태화강역 80분(경주에서 돌아오는 저녁 길, S10), 여미온·대릉원·월정교 → 보문호반길 10분(S7에서 [빠른 순서 적용하기] 없이 승인해 마지막 방문지가 여미온·대릉원이어도 16:00 장면이 17:20·17:55·18:15), 보문호반길 → 태화강역 80분. 거리는 추정값 그대로다.
- 머무는 분(명세 스토리보드 값): 여미온 55, 대릉원 45, 월정교 35, 보문호반길 20(+ 대기 5).
- 비 시간대: 11:00~15:00, 80%(S8 "오후 3시쯤 그쳐요").
- 찜: 월정교 하나(명세: 영상 힌트 월정교, 나머지는 추천에서 담는다). `demo_themes`는 `demo16.json`과 같다(엔진이 묶음을 정한다. 이 칸은 문서용이다).

엔진 계산 결과(`tests/test_spec_profile.py`, 숫자는 지역 파일의 덧셈이 아니라 `plan_best`·`retime` 결과다):

| 장면 | 명세 | 서버 | 비고 |
|---|---|---|---|
| S7 첫 코스(10:30 출발) | 여미온 → 대릉원 → 월정교 | 같음(엔진이 고른 가장 빠른 순서) | 돌아오는 구간이 같아 경주 안 이동이 가장 짧은 순서 |
| S7 여미온 도착 | 11:16 | 11:16 | |
| S7 귀가 예정 | 14:20 | **14:52** | 돌아오는 길 80분(S10 값)을 S7에도 쓴다 |
| S7 "월정교부터" | 14:22(+2분) | **14:54(+2분)** | 태화강역 → 월정교 47.5분 |
| S7 빠른 순서 적용 | 14:20 | **14:52(−2분)** | 원래 순서로 돌아온다 |
| S7 총 거리·운전 | 88.9km·1시간 35분 | **92.2km·2시간 8분** | 화면 표시용 값(지금 화면은 운전 시간을 숨긴다) |
| S4 월정교 카드 | 43.2km·46분 | **44.9km·48분** | 태화강역 → 월정교 47.5분(거리는 추정값) |
| S10 16:00 월정교 정차 → 바로 귀가 | 17:20 | 17:20 | 출발 3번 + 시계 16:00, 확정본 다시 매기기 |
| S11 카페 들르기(이동 10·체류 20·대기 5) | 17:55 | 17:55 | 16:10 도착, 16:35 출발 |
| S11 대기 25분 | 18:15 | 18:15 | 2차의 대기 주입(rest, wait_min 25) |

명세의 S7 숫자는 S10과 한 구간표로 같이 맞출 수 없다(S7은 월정교 → 태화강역 약 45분, S10은 80분). 주인 결정대로 S10~S12를 맞추고 S7은 서버 값을 쓴다.

## 5. 시연 시계 옮기기(주입 `kind=clock`)

`POST /v1/demo/inject {kind: "clock", params: {at: "HH:MM"}}`. 계산은 `planner/demo_clock.py`(`move_clock`), 반영은 `core.inject_situation`의 기존 길이다.
- 멈춘 시연 시계가 있는 여행만(없거나 흐르면 409 `INVALID_STATE`). 앞으로만(같거나 이르면 422 `VALIDATION_ERROR`, 아무것도 바꾸지 않는다). 시각은 여행 날짜에 붙는다.
- 시계 객체를 제자리에서 고치지 않는다: 새 멈춘 시계를 만들어 `contexts.edit`로 바꿔 끼운다. 바꾸기 전 검사(멈춤·앞으로만)도 같은 잠금 안에서 한다.
- 기존 주입과 같다: `request_id` 멱등, 계산 중 승인·다른 주입 거절(`situation_pending`), 열린 변경안 stale, 확정 코스가 있는 여행 모드의 여행 하나에만.
- 변경안을 열지 않는다. `situation.detected`(`kind=clock`, `simulated=true`, `basis_time`=옮긴 시각)를 내고, 확정본의 **시각만** 다시 매겨(엔진 `retime`. M5 결과는 통째로 받지 않고 도착·출발·귀가 예정·`checks`·`condition_version`만 저장된 확정본에 옮겨 담는다: 방문지·순서·머무름·버전·방문 표시·`route_ref`는 저장된 값) 같은 버전으로 `itinerary.updated`를 낸다(`core._op_retime`). 계획 변경이 아니라 ETA 갱신이라 승인 게이트를 거치지 않는다. 남은 방문지가 없으면 지금 위치에서 바로 귀가하는 값이다(그래서 "지금 바로 가면 17:20"은 저장값이 아니라 다시 계산한 값이다).
- 화면 확인: 옛 화면 `logic.js applyItinerary`는 같은 버전(`version >= 지금`)을 받는다. `travel.js`도 이 이벤트로 확정 코스(귀가 예정 등)를 바꾸고, 같은 여행의 `itinerary.updated`를 받으면 `GET /v1/demo/clock`을 다시 읽어 위 바 시각을 시연 시계로 보인다(화면 U4·U5·U8·U9 PR).
- `situation.detected`를 내기로 했다(#110 검토 6번). 계약 1.6이 이 이벤트의 `kind`에 `clock`을 더했고, 열린 변경안을 닫는 상황이다. 옛 화면은 kind와 상관없이 상황 표시를 한다: 같은 버전의 `itinerary.updated`가 뒤따라 오므로 코스는 새 시각으로 바뀌지만 "상황 전 판정" 표시는 남을 수 있다(옛 화면, 시연에는 쓰지 않는다).
- 기록 시각(턴·지표·조건 `updated_at`)은 실제 시각이고 조건의 `due_at`은 바뀌지 않는다. 다시 매기기가 실패하면(구간 조회 실패든 예상 밖 예외든) 시계만 옮기고 확정본은 그대로 둔다. 응답은 200이고 열린 변경안은 그래도 stale로 닫힌다.
- 16:00 장면의 서버 상태는 "출발 3번(위치 = 마지막 방문지 월정교) + 시계 16:00"이다. 시연 조작이 기존 API를 차례로 부르고 서버에 "장면" 개념은 없다. 17:10(여행 종료 뒤)은 만들지 않는다.

## 6. 개발 C에게: `planner/` 변경

### 6-1. `planner/revise.py`의 순서 고치기 분기(계약 1.6, #110)

넣은 줄(`planner/revise.py`, M5, 개발 C 담당):
1. `from planner import demo_via, order` — `order` import 하나.
2. `revise_draft` 머리에 키워드 인자 `*, to_rank: Optional[int] = None`. 기존 호출(`revise_draft(op, 초안, 원장, place_id)`)은 그대로 돈다. 서버는 `move`일 때만 `to_rank`를 키워드로 넘긴다.
3. `revise_draft` 첫 줄의 분기 `if op in order.ORDER_OPS: return order.revise(op, itinerary, snapshot, place_id, to_rank)`. `move`·`fastest`일 때만 돌고, `reorder`·`add_stop`·`remove_stop`은 예전 계산 그대로다.

계산은 `planner/order.py`(개발 A)에 있다. `move`는 `plan_best(fixed_order=True)`, `fastest`는 `plan_best(fixed_order=False)`이고 숫자는 엔진 값 그대로다. `diff`의 귀가 차이(`return_delta_min`)는 분 아래를 버린 두 귀가 시각의 차이다(`order._shown_delta`, 화면에 나란히 보이는 두 시각과 맞춘다. 초 차이 올림인 `revise._delta`는 61초를 2분으로 셌다). 엔진(`travel/engine/**`)은 고치지 않았다.

끄는 법: 3번 분기를 지우면 `move`·`fastest`는 `revise_draft` 끝의 INVALID_STATE("방문지 빼기는 아직 할 수 없습니다")로 거절된다(버튼 409, 말은 고치기 실패 안내 `revise.failed`). 계약의 값은 남는다.
지우는 법: 1~3을 되돌리고 `planner/order.py`를 지운다. `tests/test_contract_16.py`의 move·fastest 테스트도 같이 지운다.
`revise.py`를 고칠 때 이 분기를 옮기지 말아 주세요. 정식 순서 규칙이 바뀌면 `tests/test_contract_16.py`와 `tests/test_server_revise.py`를 같이 돌려 주세요.
`planner/order.py`는 `planner/revise.py`의 밑줄 함수 `_delta`를 가져다 씁니다. 이름을 바꾸거나 지우면 `order.py`가 깨지니 같이 알려 주세요.

### 6-2. `travel/context.py`의 시연 시계 읽기(계약 1.6, #110)

넣은 줄(`travel/context.py`, M5, 개발 C 담당): `TripContexts.clock_state(trip_id)` 메서드 하나(10줄, 읽기 전용). `GET /v1/demo/clock`이 `core.demo_clock` → `app/clock.py`의 `trip_clock`을 거쳐 부른다(진짜 M5일 때만). 잠금 안에서 여행 문맥을 찾기만 하고 만들지 않으며, 문맥이 없으면 `now()`와 같은 규칙(`sim_from_env()`)으로 시계를 본다. 시계·문맥 상태는 바꾸지 않는다.
지우는 법: 이 메서드를 지우고 `app/clock.py`의 `trip_clock`이 늘 `(now(), "real", False)`를 돌려주게 바꾼다(그러면 `GET /v1/demo/clock`은 서버 시각만 알려 준다). `tests/test_contract_16.py`의 시연 시계 읽기 테스트(`test_demo_clock_*`)도 같이 고친다. 계약의 `DemoClock` 모양은 남는다.
시계 주입(5절)은 `travel/context.py`를 고치지 않았다: 기존 `contexts.edit`로 `sim` 값만 바꿔 끼운다(`planner/demo_clock.py`).

### 6-3. `planner/__init__.py`(이 PR)

넣은 줄(`planner/__init__.py`, M5, 개발 C 담당):
1. `from planner import clock, region_extra` — `region_extra` import 하나.
2. `plan()`의 엔진 입력 한 줄: `[PlanStopInput(place=p) for p in places]` → `[region_extra.stop_input(p) for p in places]`. 지역 파일에 `demo_dwell_min`이 없는 곳은 `PlanStopInput(place=p)`와 같은 값이다(테스트: `test_existing_fixtures_have_no_extras_and_plan_inputs_stay_the_same`). 그래서 `demo16.json`·`yangpyeong.json`·`gyeongju.json`에서는 예전과 같다.
3. 파일 끝 한 줄: `from planner.demo_clock import move_clock`(시계 주입 계산, `main.fixed_clock`이 `stubs.load("m5").move_clock`으로 부른다).

끄는 법: 2번을 `PlanStopInput(place=p)`로 되돌리면 지역 파일의 머무는 분을 쓰지 않는다(명세 숫자가 업종 기본값으로 바뀐다). 3번을 지우면 시계 주입은 409 `INVALID_STATE`("이 엔진에는 시연 시계가 없습니다")다.
지우는 법: 1~3을 되돌리고 `planner/region_extra.py`·`planner/demo_clock.py`를 지운다. `tests/test_spec_profile.py`·`tests/test_demo_clock.py`도 같이 지운다.
`plan()`을 고칠 때 2번 줄을 지우지 말아 주세요. 엔진 입력을 만드는 자리가 바뀌면 `region_extra.stop_input`을 그 자리에서 불러 주세요.
`planner/demo_via.py`(개발 A 파일)의 찜 끝 넣기도 같은 `stop_input`을 쓴다. 엔진 `propose_insert`(정식 경유지 더하기)는 머무는 분을 받지 않아 업종 기본값 그대로다.
- 개발 C에게: `planner/demo_clock.py`(개발 A 파일)는 C 쪽 이름 `contexts.edit`, `TripContext.sim`, `SimClock.pause`·`jump`·`paused`, 엔진 `retime`에 기댄다. 이 이름이나 모양을 바꾸면 시계 주입이 깨지니 `tests/test_demo_clock.py`를 같이 돌리고 알려 주세요.
- 개발 B에게: 지역 파일 최상위 `demo_*` 칸(`demo_themes`, 이 PR의 `demo_dwell_min`·`demo_wait_min`·`demo_rain`)을 `load_fixture`가 모르는 칸으로 거절하지 않게 해 주세요. 지금은 거절하지 않아 이 파일이 `load_fixture` 결과에서 따로 읽는다(공급자는 고치지 않았다).

### 6-4. `planner/__init__.py`(2차)

넣은 줄(`planner/__init__.py`, M5, 개발 C 담당):
1. import에 `demo_rest` 하나: `from planner import clock, demo_rest, region_extra`.
2. `replan()` 맨 앞 두 줄: `if demo_rest.handles(event): return demo_rest.replan(event, itinerary, snapshot)`. `handles`는 `kind == "rest"`이고 `TRAVEL_DEMO_FLOW=spec`일 때만 참이다. 꺼져 있으면 예전 `propose_insert` 휴식 그대로다.
3. 파일 끝 한 줄: `from planner.demo_advice import advisories`(승인 전 날씨 안내, `core._open_proposal`이 `stubs.load("m5").advisories`로 부른다. 없으면 안내 없음).

`planner/demo_rest.py`(개발 A 파일): 카페 하나를 남은 방문지 끝(귀가 직전)에 넣고 `plan_best(fixed_order=True)`로 바로 갈 때와 들를 때를 둘 다 계산한다. 카페는 지역 파일 `demo_dwell_min`이 있는 곳 가운데 엔진 정책 `rest_categories` 업종이고 코스·방문 기록에 없는 첫 곳이다(`params.place_id`로 고를 수 있다). 머무는 분 + 대기 분(`params.wait_min`이 있으면 그 값)을 그곳의 머무는 시간으로 넣는다.
`planner/demo_advice.py`(개발 A 파일): 지역 파일 `demo_rain`의 시간대에 도착해 머무는 야외 방문지(`indoor` false)를 모아 안내 하나를 만든다. 비 자료가 없는 지역 파일에서는 빈 목록이다.

끄는 법: `TRAVEL_DEMO_FLOW`를 비운다(카페는 예전 휴식 계산, 회고 질문 없음). 날씨 안내는 3번 줄을 지우면 없다.
지우는 법: 1~3을 되돌리고 두 파일을 지운다. `tests/test_spec_flow.py`도 같이 고친다.
- 개발 C에게: `replan()`을 고칠 때 2번 두 줄을 맨 앞에 남겨 주세요. `demo_rest.py`는 C 쪽 이름 `to_engine_itinerary`·`to_itinerary`·`Call`·`plan_best(fixed_order=)`·`policy.rest_categories`·`planner.order._delta`·`NoProposal`에 기댄다. 바꾸면 `tests/test_spec_flow.py`를 같이 돌리고 알려 주세요.
- 개발 C에게: 스위치가 켜지면 `kind=rest`는 C의 휴식 계산과 주입 params 처리(`planner/__init__.py`의 `_inject`)를 건너뛴다. params 모양도 다르다: `demo_rest`는 `place_id`(들를 카페)·`wait_min`(대기 분)만 받고 그 밖의 칸은 `VALIDATION_ERROR`로 거절한다. C의 휴식 params를 바꾸거나 `_inject`에 검사를 더해도 이 길에는 닿지 않는다.
- 개발 C에게: `demo_advice.py`는 C 쪽 이름 `travel.bridge`의 `Call`(`.engine.policy`·`.places`·`.ctx`)과 `at_trip_day`, 엔진 정책 `policy.rain_precip_prob`, 장소의 `indoor`(`.value`가 `False`면 야외)에 기댄다. 바꾸면 `tests/test_spec_flow.py`를 같이 돌리고 알려 주세요.
- 개발 C에게(실제 날씨를 붙이기 전에): `advisories`는 지금 M6 반영 잠금 안에서 불린다(`core._open_proposal` → `_advise`). 지역 파일만 읽어 빠르지만, 실제 날씨 API(B의 `providers/`)를 부르게 되면 잠금 안의 외부 호출이 된다. 그 전에 계산을 잠금 밖(변경안 계산과 같은 자리)으로 옮겨야 한다(개발 A 일, 그때 같이 맞춘다).

## 7. 대사: 서버 값과 다른 곳, 2차에서 바꿀 곳

이 PR에서 정해진 서버 값과 명세 대사가 다른 곳(대사를 서버 값으로 고친다, 주인 결정 1):

| 장면 | 명세 대사·화면 값 | 서버 값으로 고친 것 |
|---|---|---|
| S4 월정교 감지 카드 | 43.2km · 46분 | 44.9km · 48분(카드에 운전 시간을 보일 때) |
| S7 코스 귀가 | 귀가 예정 14:20 | 귀가 예정 오후 2시 52분 |
| S7 "밥 먹고 월정교부터 가면 어때?" 뒤 | 14:22(2분 늦어요) | 오후 2시 54분(2분 늦어요) |
| S7 [빠른 순서 적용하기] 뒤 | 14:20 | 오후 2시 52분(2분 빨라요) |
| S7 총 거리·운전 | 88.9km · 1시간 35분 | 92.2km · 2시간 8분 |
| S10~S12 | 17:20 · 17:55 · 18:15, 카페 이동 10·체류 20·대기 5→25, 16:00 월정교 | 그대로(지역 파일로 맞췄다) |

주인 결정 2·3의 대사 변경은 그 흐름을 만드는 2차에서 반영한다(8절에 반영했다):
- "그럼 카페에 들르자" → 바로 승인하지 않고 같은 변경안의 승인 재확인 한 줄이 들어간다.
- 3:53 "오늘은 바로 돌아갈까요?" → 대기 안내는 질문 없이 "…오후 6시 15분 도착이에요."로 끝난다(주입은 질문을 걸지 않는다. PR #116 검토 1번, 후속 A). 그 뒤 "응"은 한 번 더 확인하고 다음 "응"이 카페 승인이다.
- 회고 "다음 여행에서 먼저 추천합니다" → "기억해 둘게요" 수준(평가 저장까지만).

## 8. 서버 2차: 카페·직행·날씨·회고(명세 S7~S14)

스위치: 시나리오 프로필 `spec`이 채우는 `TRAVEL_DEMO_FLOW=spec`(3절 표). 꺼져 있으면 카페(`request_rest`)는 예전처럼 "아직 그 요청은 처리할 수 없어요", 주입 `kind=rest`는 엔진 휴식 계산, 종료는 "여행을 마칠게요."이고 회고 질문이 없다. 말 규칙(`nlu/spec_phrases.py`, 명세 문장 13개)은 스위치와 상관없이 켜져 있다. 스위치가 꺼져 있으면 그 의도를 예전 처리가 받고(카페는 위 문장, "얼마나 차이 나?"는 보통 자세히, "호숫가는 다음에 가자"는 보통 거절), "그럼 카페에 들르자"는 질문 없는 되묻기(`clarify.unknown`)다. 날씨 안내(`advisories`)는 스위치가 아니라 지역 파일 비 자료(`demo_rain`)로만 생긴다. 계약은 `Advisory.note`·`TripSummary.reply`(둘 다 선택 칸)만 늘었다(BRIDGE.md 1.6 "명세 서버 2차").

### 8-1. 흐름과 질문

| 장면 | 말·조작 | 서버 | 걸리는 질문 |
|---|---|---|---|
| S7 | "밥 먹고 월정교부터 가면 어때?" | `edit_plan move`(월정교 → 2번째), 새 초안. 귀가 오후 2시 53분(1분 늦어요) | 승인(새 초안) |
| S7→S8 | "승인하고 출발을 눌러 볼게요." | 안내가 있는 첫 초안의 첫 말 승인은 실행하지 않고 안내를 읽는다 | `advisory:<초안>`(같은 초안 승인) |
| S8 | "우산 챙겼어. 이대로 가자." | 그 질문이 걸린 첫 초안(확정본 없음)에만 승인. 그 밖에는 되묻는다 | 없음 |
| S8 | [그래도 확정] 버튼 | 보통 결정(안내는 승인 조건이 아니다) | 없음 |
| S10 | "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?" | 확정 코스가 있고 열린 변경안이 없을 때 카페 안 P1(`trigger=rest`, `detour`) | 승인(P1) |
| S11 | "들렀을 때랑 바로 갈 때, 얼마나 차이 나?" | 읽기(P1 내역) | 승인(P1) 그대로 |
| S11 | "그럼 카페에 들르자." | 승인 재확인(닫힌 승인 문구가 아니다). 안이 귀가 시각을 넘기면 "귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?" | 승인(P1) |
| S11 | 주입 `rest` `{"wait_min": 25}` | P1 stale, P2(18:15) 열림, `announce` "…오후 6시 15분 도착이에요."(질문 없는 문장) | 없음(주입은 질문을 걸지 않는다) |
| S11 | (P2를 보고) "응" | 확정이 아니다: 열린 안 1개의 재확인 "귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?"(ask.confirm_course.return). 닫힌 P1 질문의 "이미 처리됐어요"로 가지 않는다(P1 화면의 늦은 "응"은 그쪽) | 승인(P2). 그다음 "응"이 승인 |
| S12 | "호숫가는 다음에 가자." | P2 거절 + 보문호반길을 "다음에 갈 곳"으로 저장(한 반영, 재전송 멱등) | `direct:<여행>`(`other`: direct·cancel) |
| S12 | "응, 바로 돌아가자." | 답 direct: 아무것도 바꾸지 않는다(확정 코스가 이미 바로 귀가) | 없음 |
| S13 | 여행 종료(말·버튼·종료 재확인 뒤·모드 나가기 질문의 [종료]) | 종료 + 회고 질문(들른 곳마다 again·good, 끝에 늘 skip). 버튼 종료도 `TripSummary.reply`로 같은 문장·질문을 받고, `visits`는 실제로 들른 곳 | `rating:<여행>` |
| S13 | "월정교! 다음엔 저녁에 가 보고 싶어." | 끝난 여행에 `again`을 저장만 한다(추천 가중 없음) | 없음 |
| S14 | "좋아. 거실 공기청정기 좀 켜 줄래?" | ThinQ Mate 모드로(가전 제어는 시연 화면 몫, 서버 없음) | 없음 |

- 화면(#204)에서는 S5가 "오늘의 코스" 비교 화면이고, S8 직후 주행 첫 구간 35%에서 교통 정체가 저절로 들어온다. 사용자가 보는 순서는 8-5.
- 답 처리는 `core._op_answer`의 닫힌 표(`ANSWER_HANDLERS`: `question_id` 접두사, 질문 종류, 처리기)다. 표에 없는 질문의 답은 409 `INVALID_STATE`. 처리기는 `_op_decide`·확정 일정·조건을 부르지 않는다. 회고 답은 진행 중 여행이면 받지 않는다(질문이 지나간 것으로 본다).
- 날씨 재확인 질문(`advisory:<안>`)은 끼어들기·본 것 다름·낮은 확신으로 다시 확인할 때도 같은 질문으로 남는다(확정 질문으로 바꾸지 않는다). 그래서 끼어든 뒤의 "우산 챙겼어. 이대로 가자."도 승인된다. [그래도 확정]이 먼저 처리된 뒤에 그 말이 오면 "그 변경안은 이미 처리됐어요."다.
- 카페 안이 열린 채 "커피 한 잔 …"을 다시 말하면 아무것도 열지 않고("지금은 그 요청을 할 수 없어요") 걸린 승인 질문은 그대로 둔다.
- 확정본(버전·순서)은 승인 게이트로만 바뀐다. 주입·`request_rest`·`more_details`·답은 버전을 바꾸지 않는다(`tests/test_spec_flow.py` 감시). 대기 주입과 P1 승인, 시계 주입과 P1 승인이 동시에 오면 둘 중 하나만 성립한다(순서 섞어 4번씩).
- 말로 연 카페 안은 주입 `kind=rest`와 같은 M5 계산(`planner/demo_rest.py`, 6-4)이고 같은 core 연산(`_op_open_situation`)이다. 계산은 잠금 밖, 반영 때 읽은 확정·상황 버전이 다르면 열지 않는다.

### 8-2. 명세 음성 16문장

`nlu/spec_phrases.py`(닫힌 문장, 문맥이 맞을 때만)와 기존 규칙으로 16문장 모두 규칙(`source=rule`)으로 읽는다(`tests/test_spec_flow.py::test_each_spec_sentence_is_read_by_a_rule`). LLM 지시문·모양은 그대로다(`RULE_ONLY`는 바꾸지 않았다, `test_contract_16` 스냅샷 통과).

| 문장 | 의도 |
|---|---|
| 오늘은 둘이서 가볍게 다녀올까? | 여행 시작 |
| 아, 저기! 좋아. 여행 후보에 넣어 줘. | 여행 시작(영상의 후보 넣기는 화면 버튼 몫) |
| 둘이서 경주를 좀 걷고 싶어. | 조건: 동행 friends(연인), 분위기 culture |
| 저녁 여섯 시까지 돌아와야 해. | 조건: 귀가 18:00(기존 시각 규칙) |
| 월정교랑 대릉원에 가고, 황리단길에서 밥도 먹자. | 이름으로 세 곳 고르기(황리단길 = 여미온 황리단길점 별칭) |
| 밥 먹고 월정교부터 가면 어때? | 초안 고치기 move(월정교 → 2번째) |
| 승인하고 출발을 눌러 볼게요. | 첫 초안 승인 말(`rules.APPROVE_COURSE`) |
| 우산 챙겼어. 이대로 가자. | 날씨 재확인 질문의 승인(그 밖에는 되묻기) |
| 커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까? | 쉬어 가기(카페) |
| 들렀을 때랑 바로 갈 때, 얼마나 차이 나? | 자세히(열린 카페 안) |
| 그럼 카페에 들르자. | 승인 재확인(열린 카페 안) |
| 호숫가는 다음에 가자. | 열린 카페 안 1개의 거절 |
| 응, 바로 돌아가자. | 직행 확인의 답 direct |
| 월정교! 다음엔 저녁에 가 보고 싶어. | 회고 답 again:월정교 |
| 좋아. 거실 공기청정기 좀 켜 줄래? | ThinQ Mate 모드로 |
| 응, 부탁해. | 긍정 답(기존) |

### 8-3. 바뀐 대사(서버 값)

| 시각 | 명세 대사 | 서버 문장(template_id) |
|---|---|---|
| 1:54 | 월정교를 두 번째로 옮기면 오후 두 시 이십이 분 | 방문 순서를 바꿨어요. 이 코스로 확정할까요?(revise.reordered, 귀가 오후 2시 53분) |
| 2:11~2:14 | 야외에 도착할 때 비 예보가 있어요. 그대로 갈까요? | 같은 문장(ask.confirm_advisory) |
| 초안 읽기 | (화면 모달) | 코스 읽기 뒤에 "대릉원, 월정교는 비가 올 때 도착하는 야외 장소예요. 비는 오후 3시쯤 그쳐요."(advisories[].text), 단서 "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요."(advisories[].note) |
| 2:41 | 성민 님, 돌아가는 길에 보문호반길 쪽은 어떠세요? | 돌아가는 길에 보문호반길 쪽은 어떠세요? 들르면 오후 5시 55분에 도착해요.(rest.offer) |
| 3:03~3:19 | 바로 가면 다섯 시 이십 분 … 다섯 시 오십오 분 도착이에요. 여유는 오 분이에요. | 바로 가면 오후 5시 20분에 도착해요. 카페에 들르면 이동에 10분, 머무는 데 20분, 대기 5분이라 오후 5시 55분 도착이에요. 들를까요?(rest.compare, "여유"는 서버가 빼지 않는다) |
| 3:25 뒤 | (바로 대기 변동) | 카페에 들를까요?(clarify.visit_rest) |
| 3:32~3:53 | 지금은 카페에서 이십오 분을 기다려야 해요. 그러면 여섯 시 십오 분 도착이에요. … 오늘은 바로 돌아갈까요? | 지금은 카페에서 25분을 기다려야 해요. 그러면 오후 6시 15분 도착이에요.(rest.wait_changed, 질문은 걸지 않으므로 문장도 묻지 않는다). 다음 말 "호숫가는 다음에 가자."는 질문 없이도 거절·저장·"바로 돌아갈까요?"(rest.later)로 대본대로 간다. "응"이면 한 번 더 확인한다(8-1) |
| 4:02~4:06 | 보문호반길은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요? | 같은 문장(rest.later). 질문을 실을 수 없으면 앞 문장만(rest.later.noq) |
| 4:11 | 바로 돌아갈게요. 다섯 시 이십 분에 도착해요. | 바로 돌아갈게요. 오후 5시 20분에 도착해요.(answer.direct) |
| 4:17 | 오늘 들른 곳 중에 어디가 제일 좋았어요? | 여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?(ack.end_trip.rating, 말 종료·버튼 종료 같은 문장. 버튼은 `TripSummary.reply.text`) |
| 4:27 | 또 가고 싶어요를 누른 장소는 다음 여행에서 먼저 추천합니다. | 기억해 둘게요.(answer.rating, 저장했을 때만). 건너뛰기는 알겠어요. 다음에 들려주세요.(answer.rating.skip, 저장 없음) |

새 문장은 `nlu/templates.py`와 `stubs/m2.py`에 같은 ID로 있다. 시각·분은 모두 M5 값을 끼운 것이다.

### 8-4. 회고 질문(Fable #115 검토)

- 종료(말·버튼)는 같은 문장과 같은 `rating:<여행>` 질문을 낸다. 버튼 응답은 `TripSummary.reply`(1.6 선택 칸)에 싣는다. 버튼 종료와 말 종료가 어떤 순서로 와도 종료는 한 번, 질문도 한 번이다(`test_button_end_and_spoken_end_in_any_order_end_once_and_ask_once`).
- 질문 제목은 "오늘 들른 곳 중에 어디가 제일 좋았어요?"이고 보기는 장소(`again`·`good`)와 `skip`이다. 명세 S13 화면이 장소 보기라 "1~5점" 척도로 바꾸지 않았다. 말 답 규칙도 장소 이름과 건너뛰기 말만 읽는다(점수 말은 저장하지 않는다). 척도로 바꾸려면 보기·규칙·`store.ratings`를 함께 바꿔야 한다(결정 필요).
- 저장(answer.rating)과 건너뛰기(answer.rating.skip)는 다른 ID다. 늦은 답(질문 수명 60초 뒤), 다른 질문의 보기, 보기에 없는 말은 저장하지 않고 "기억해 둘게요"를 말하지 않는다. 같은 답 두 번은 한 번 저장이다.
- `visits`는 스위치가 켜졌을 때만 확정 코스의 들른 곳으로 채운다(꺼지면 예전 요약 그대로).

### 8-5. 팀원 화면(#204)에서 보이는 순서: S5 코스 비교와 자동 교통 정체

#204부터 화면은 팀원 주행 시연이 기본이다. 주인 결정(2026-12-21)으로 비교 화면과 자동 교통 정체는 그대로 두고 대본을 맞춘다. 서버의 말 규칙·문장·숫자는 바꾸지 않았다(16문장 그대로, 8-2).

확인한 방법: 서버 동작은 `test_spec_flow`와 같은 조건(spec 프로필, 시계 10:30 멈춤, LLM 꺼짐)에서 화면이 보내는 주입(시계 `leg`·`fraction`, `delay` 20분)을 흉내 내 봤다. 시험 파일은 남기지 않았다. 화면 동작은 `web/demo/ride.js`·`travel.js` 코드를 읽고 적었다. 실제 화면은 리허설에서 본다.

| 장면 | 사용자가 보는 것 | 하는 것 |
|---|---|---|
| S5(귀가 시각 답 뒤) | 메이트가 "당일치기 여행으로 경주는 어때요?"라고 말한다. 장소 화면 첫 탭은 후보 카드가 아니라 **"오늘의 코스" A·B·C**다. A 취향 맞춤은 서버가 고른 세 곳(울산시립미술관·장생포 고래박물관·국립경주박물관), B 가볍게는 가까운 두 곳, C 다채롭게는 찜한 월정교부터 업종을 섞은 묶음이다. 아래 버튼은 [조건 수정]·[직접 담기]·[A 코스 확인 ›]다 | 비교 화면의 코스와 [A 코스 확인 ›]는 누르지 않는다(대본의 세 곳이 든 묶음이 없다). 그대로 **"월정교랑 대릉원에 가고, 황리단길에서 밥도 먹자."**라고 말한다 |
| S6 | 말이 승인 질문을 걸면 화면이 코스 화면으로 간다. "이 코스로 가볼까요?", 승인 대기, 순서는 여미온 → 대릉원 → 월정교 | 말이 안 먹으면 [직접 담기] → 카드에서 월정교·대릉원·여미온 황리단길점 [담기] → [코스 확인하기] |
| S7~S8 | 바뀌지 않았다(8-1) | |
| S8 직후 | 확정 문장("코스를 확정했어요. …")과 함께 주행 화면이 열리고 첫 구간(출발지 → 여미온)이 저절로 움직인다. 패널의 주행 속도 기본값은 "구간 9초"다 | 기다린다 |
| S9 첫 구간 35%(약 3초 뒤) | 패널에 "시연 · 전방 정체 · 20분 지연"이 뜨고, 메이트가 "앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요."라고 말한다. 이 문장은 화면 문장이라, 읽던 확정 문장을 끊고 읽을 수 있다. 화면의 시각·도착 예정이 늦어진다. 서버는 변경안도 질문도 내지 않는다(귀가 18:00 안이라 바꿀 것이 없다). 확정본은 v1 그대로다 | 기다린다. 정체는 여행마다 한 번만 들어온다 |
| S9 | 구간 끝에서 패널에 "도착을 눌러 주세요"가 뜬다 | **구간 끝까지 기다린 뒤** [도착] → [다음 장소로 출발]. 두 번째 곳도 같다. 세 번째(월정교)에서는 [도착] → [울산으로 출발] |
| S10 앞 | 귀가 구간 | 아래 "남은 충돌"을 본다 |

- 정체가 지워지는 때: 화면이 그 구간을 끝까지 달려 도착(100%)을 서버에 보내면 서버가 주입한 20분을 지운다(`planner/demo_clock.py`). 구간 중간에 [다음 장소로 출발]로 넘어가면 20분이 남는다. 그러면 S10 숫자가 17:20에서 17:40으로, 카페 안이 17:55에서 18:15로 늦어진다(흉내로 확인). 이때의 카페 문장은 미리 만든 소리 목록에 없다.
- **남은 충돌(결정 필요):** 세 번째 출발 뒤 귀가 구간도 저절로 움직이며 시계와 위치를 서버에 보낸다. 반쯤 가면 16:00 주입 뒤 귀가가 16:40이 되고, 끝까지 가면 16:00이 된다(흉내로 확인). 그러면 S10~S12 숫자(17:20·17:55·18:15)와 소리 목록이 맞지 않는다. 코드를 바꾸지 않는 후보는 Windows 설정 → 접근성 → 시각 효과 → **애니메이션 효과 끄기**다. 이 설정(prefers-reduced-motion)이면 화면은 구간을 저절로 재생하지 않는다(`ride.js` `progress`). 그때는 첫 구간만 패널 [재생]으로 끝까지 달리고(35%에서 정체가 들어온다), 나머지 구간은 재생하지 않는다. 브라우저에서 아직 돌려 보지 않았다(확인 필요).
- 패널의 [재생]·[정지]·[구간 +20%]를 누르면 그 순간의 위치를 서버에 보낸다. S10 앞에서는 누르지 않는다.
