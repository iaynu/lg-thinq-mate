# 명세(시연 영상 S1~S15) 서버 맞춤

작성: 개발 A(iaynu), 2026-12-17. 근거: 명세 갭 분석(저장소 밖 `gap-spec.md`), 주인 승인 서버 1차 지시(12/18 분량), 주인 결정 2026-12-17(명세 숫자는 지역 파일로 정확히 맞춤).
확정 시연 대본 맞춤은 `script-align.md`이고, 이 문서는 명세 흐름(spec)을 같은 서버에서 돌리기 위한 변경을 적는다.

## 1. 서버 1차 범위

| PR | 내용 | 상태 |
|---|---|---|
| 계약 1.6 | revise `move`·`fastest`(+`to_rank`), `ViaOption.stay_min`·`wait_min`, `ChangeProposal.detour`·`advisories`, 주입 `kind=clock` 값과 `GET /v1/demo/clock`, 회고 질문(`rating`) 규칙 | 이 PR |
| 프로필·지역 파일 틀·시계 | `TRAVEL_DEMO_SCENARIO=script|spec`, `demo16-spec.json`, 시계 주입 | 계약 1.6 병합 뒤 |

2차(카페 경유 변경안·대기 변동·직행 확인·날씨 안내 질문·음성 규칙·`test_spec_flow`)는 1차가 병합된 뒤 따로 한다.

## 2. 계약 1.6에서 바뀐 서버 동작

- 초안 고치기 `move`(한 곳을 `to_rank` 자리로 옮기고 그 순서 그대로 계산)와 `fastest`(엔진이 순서를 고른다: 위반이 가장 적고 귀가가 가장 이른 순서). 버튼과 말이 같은 연산(`core.compute_revision`)이고, 계산 전 검사는 `core._order_target` 한 곳이다. 비교는 새 칸 없이 새 초안의 `diff`(전후 귀가 예정)로 한다.
- 말의 `move`·`fastest`·`to_rank`는 규칙 전용이다. LLM 모양·지시문은 1.5.3과 같다(`tests/test_contract_16.py` 스냅샷).
- `GET /v1/demo/clock`은 읽기만 한다. 주입 `kind=clock`은 값만 있고 다음 PR 전까지 422다.
- 회고 질문(`rating`)은 여행 종료 뒤에 묻는다: 유효 조건은 모드 버전뿐이고 `target_id`는 끝난 여행 ID다.

## 3. 개발 C에게: `planner/revise.py`의 순서 고치기 분기(계약 1.6)

넣은 줄(`planner/revise.py`, M5, 개발 C 담당):
1. `from planner import demo_via, order` — `order` import 하나.
2. `revise_draft` 머리에 키워드 인자 `*, to_rank: Optional[int] = None`. 기존 호출(`revise_draft(op, 초안, 원장, place_id)`)은 그대로 돈다. 서버는 `move`일 때만 `to_rank`를 키워드로 넘긴다.
3. `revise_draft` 첫 줄의 분기 `if op in order.ORDER_OPS: return order.revise(op, itinerary, snapshot, place_id, to_rank)`. `move`·`fastest`일 때만 돌고, `reorder`·`add_stop`·`remove_stop`은 예전 계산 그대로다.

계산은 `planner/order.py`(개발 A)에 있다. `move`는 `plan_best(fixed_order=True)`, `fastest`는 `plan_best(fixed_order=False)`이고 숫자는 엔진 값 그대로다. `diff`의 귀가 차이는 `revise._delta`(같은 올림 규칙)를 쓴다. 엔진(`travel/engine/**`)은 고치지 않았다.

끄는 법: 3번 분기를 지우면 `move`·`fastest`는 `revise_draft` 끝의 INVALID_STATE("방문지 빼기는 아직 할 수 없습니다")로 거절된다(버튼 409, 말은 고치기 실패 안내 `revise.failed`). 계약의 값은 남는다.
지우는 법: 1~3을 되돌리고 `planner/order.py`를 지운다. `tests/test_contract_16.py`의 move·fastest 테스트도 같이 지운다.
`revise.py`를 고칠 때 이 분기를 옮기지 말아 주세요. 정식 순서 규칙이 바뀌면 `tests/test_contract_16.py`와 `tests/test_server_revise.py`를 같이 돌려 주세요.
`planner/order.py`는 `planner/revise.py`의 밑줄 함수 `_delta`를 가져다 씁니다. 이름을 바꾸거나 지우면 `order.py`가 깨지니 같이 알려 주세요.

넣은 줄(`travel/context.py`, M5, 개발 C 담당): `TripContexts.clock_state(trip_id)` 메서드 하나(10줄, 읽기 전용). `GET /v1/demo/clock`이 `core.demo_clock` → `app/clock.py`의 `trip_clock`을 거쳐 부른다(진짜 M5일 때만). 잠금 안에서 여행 문맥을 찾기만 하고 만들지 않으며, 문맥이 없으면 `now()`와 같은 규칙(`sim_from_env()`)으로 시계를 본다. 시계·문맥 상태는 바꾸지 않는다.
지우는 법: 이 메서드를 지우고 `app/clock.py`의 `trip_clock`이 늘 `(now(), "real", False)`를 돌려주게 바꾼다(그러면 `GET /v1/demo/clock`은 서버 시각만 알려 준다). `tests/test_contract_16.py`의 시연 시계 읽기 테스트(`test_demo_clock_*`)도 같이 고친다. 계약의 `DemoClock` 모양은 남는다.
