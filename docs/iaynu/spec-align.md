# 명세(시연 영상 S1~S15) 서버 맞춤

작성: 개발 A(iaynu), 2026-12-17. 근거: 명세 갭 분석(저장소 밖 `gap-spec.md`), 주인 승인 서버 1차 지시(12/18 분량), 주인 결정 2026-12-17(명세 숫자는 지역 파일로 정확히 맞춤), 명세 스토리보드(UI.html, 저장소 밖)의 머무는 분.
확정 시연 대본 맞춤은 `script-align.md`이고, 이 문서는 명세 흐름(spec)을 같은 서버에서 돌리기 위한 변경을 적는다.

## 1. 서버 1차 범위

| PR | 내용 | 상태 |
|---|---|---|
| 계약 1.6 | revise `move`·`fastest`(+`to_rank`), `ViaOption.stay_min`·`wait_min`, `ChangeProposal.detour`·`advisories`, 주입 `kind=clock` 값과 `GET /v1/demo/clock`, 회고 질문(`rating`) 규칙 | 병합(#110, 검토 반영 #112) |
| 프로필·지역 파일·시계 | `TRAVEL_DEMO_SCENARIO=script|spec`, 지역 파일 시연 선택 칸, `demo16-spec.json`, 시계 주입, #110 검토 6~8번 | 이 PR |

2차(카페 경유 변경안·대기 변동·직행 확인·날씨 안내 질문·음성 규칙·`test_spec_flow`)는 1차가 병합된 뒤 따로 한다.

## 2. 계약 1.6에서 바뀐 서버 동작

- 초안 고치기 `move`(한 곳을 `to_rank` 자리로 옮기고 그 순서 그대로 계산)와 `fastest`(엔진이 순서를 고른다: 위반이 가장 적고 귀가가 가장 이른 순서). 버튼과 말이 같은 연산(`core.compute_revision`)이고, 계산 전 검사는 `core._order_target` 한 곳이다. 비교는 새 칸 없이 새 초안의 `diff`(전후 귀가 예정)로 한다.
- "남은 방문지"는 두 곳 모두 **초안의 visited**다(`core._order_target`, `planner/order.py`). 초안을 연 뒤 출발해 그 초안의 방문지를 다녀왔으면 순번이 어긋나므로 `order.py`가 409 `INVALID_STATE`("코스를 다시 만들어 주세요")로 거절한다(#110 검토 7번).
- 말의 `move`·`fastest`·`to_rank`는 규칙 전용이다. LLM 모양·지시문은 1.5.3과 같다(`tests/test_contract_16.py` 스냅샷). 규칙이 아닌 출처(`source=llm` 등)의 `edit_plan`이 이 값을 실으면 `pipeline._understand`가 쓰지 않고 되묻는다(`llm_invalid_slots`, #112).
- `GET /v1/demo/clock`은 읽기만 한다. 주입 `kind=clock`은 이 PR부터 받는다(5절).
- 회고 질문(`rating`)은 여행 종료 뒤에 묻는다: 유효 조건은 모드 버전뿐이고 `target_id`는 끝난 여행 ID다.
- 목적지가 끝자리에서 옮겨지는지(#110 검토 8번): 서버의 목적지는 방문지가 아니라 검색 중심이다(`travel/bridge.py` `Call`: destination은 판정 조건이 아니라 검색 중심). 목적지 자체가 후보로 담긴 경우에만 방문지가 되고, 그때도 첫 코스 계산(`planner.plan`, 엔진 `plan_best`)이 목적지를 끝에 고정하지 않는다. `fastest`는 첫 코스와 같은 규칙이고 `move`는 사용자가 정한 자리 그대로다. 끝자리 고정은 엔진 규칙(개발 C)이라 이번에 바꾸지 않았다.

## 3. 시나리오 프로필 `TRAVEL_DEMO_SCENARIO`

`app/scenario.py`. 서버 시작 때(`main.lifespan` 맨 앞) 한 번, 기존 환경 변수의 값을 채우는 일만 한다. 값을 읽는 코드(`fixture_name()`, `sim_from_env()`, `demo_via.enabled()`)는 그대로이고 프로필을 모른다.

| 변수 | `script`(확정 대본) | `spec`(명세) |
|---|---|---|
| `TRAVEL_FIXTURE` | `demo16.json` | `demo16-spec.json` |
| `TRAVEL_SIM_START` | `2026-12-19T10:30+09:00` | `2026-12-19T10:30+09:00` |
| `TRAVEL_SIM_FREEZE` | `1` | `1` |
| `TRAVEL_DEMO_VIA` | `saved_end` | (끔: 비어 있거나 없어야 한다) |

- 변수가 없거나 비어 있으면 아무것도 하지 않는다(코드에 기본 프로필이 없다).
- 프로필과 다른 값이 이미 있으면 서버 시작이 실패한다(`ScenarioError`, 반쪽 조합 방지). 같은 값이면 그대로 둔다.
- 시작 로그 한 줄: `시연 시나리오 spec: TRAVEL_FIXTURE=demo16-spec.json, TRAVEL_SIM_START=…, TRAVEL_SIM_FREEZE=1, TRAVEL_DEMO_VIA=(끔)`.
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
- 명세 숫자에 맞춘 구간(방향별): 태화강역 → 여미온 46분(S4·S7의 11:16 도착), 태화강역 → 대릉원 47분, 태화강역 → 월정교 47.5분(명세 S4 카드 46분 근처. 셋이 46분 동률이면 월정교가 첫 방문지가 될 수 있어 1~1.5분 차이를 둔다), 여미온·대릉원·월정교 → 태화강역 80분(경주에서 돌아오는 저녁 길, S10), 월정교 → 보문호반길 10분, 보문호반길 → 태화강역 80분. 거리는 추정값 그대로다.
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

계산은 `planner/order.py`(개발 A)에 있다. `move`는 `plan_best(fixed_order=True)`, `fastest`는 `plan_best(fixed_order=False)`이고 숫자는 엔진 값 그대로다. `diff`의 귀가 차이는 `revise._delta`(같은 올림 규칙)를 쓴다. 엔진(`travel/engine/**`)은 고치지 않았다.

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

주인 결정 2·3의 대사 변경은 그 흐름을 만드는 2차에서 반영한다(이 PR에서는 서버 문장을 바꾸지 않았다):
- "그럼 카페에 들르자" → 바로 승인하지 않고 같은 변경안의 승인 재확인 한 줄이 들어간다.
- 3:53 "오늘은 바로 돌아갈까요?" → "그래도 들를까요?"(P2 승인 질문이 걸린 동안 "응"은 카페 승인).
- 회고 "다음 여행에서 먼저 추천합니다" → "기억해 둘게요" 수준(평가 저장까지만).
