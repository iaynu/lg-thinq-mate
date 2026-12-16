# EC-01 개발 C 엔진을 A 서버에 연결 (MVP 1단계)

기준: main `6656cd1`, 계약 1.4.0-draft, 개발 C 엔진 커밋 `01b46c8`. 관련: FR-08, FR-11, FR-16, FR-17, C-2, C-12.
키 없이 팀이 만든 가상 데이터로 추천, 코스 초안, 되돌리기를 실제로 계산한다. 카카오와 기상청은 연결하지 않았다.

## 실행

```bash
cd server
STUB_MODE=m3,m7 TRAVEL_SIM_START=2026-12-19T10:00+09:00 python -m uvicorn app.main:app
python -m pytest tests/test_engine_connect.py tests/test_travel_engine.py tests/test_travel_service.py
```

- `STUB_MODE`를 비우면 지금까지와 같이 고정 데이터가 나온다.
- `TRAVEL_SIM_START`가 없으면 실제 시각으로 판단한다. 값이 틀리거나 시간대가 없으면 추천이 500과 함께 변수 이름을 알려 준다.

## 구조

| 위치 | 하는 일 |
|---|---|
| `server/recommend.py`, `server/planner/` | M4, M5 자리. 함수 모양은 stub과 같다 |
| `server/travel/bridge.py` | 계약과 엔진 사이의 모양 변환, 오류 변환 |
| `server/travel/context.py` | 여행별 메모리 문맥(위치, 집, 찜, 장소표, 주입한 상황). 여행 종료 때 버린다. 파일로 남기지 않는다 |
| `server/travel/engine/`, `providers/` | 옮긴 엔진과 공급자 인터페이스. `providers/`에 카카오, 기상청 구현을 더하고 `context.make_providers`에서 고른다 |

## 정한 동작

- **시각 조건:** 원장의 `due_at`(서버가 값을 정할 때 날짜까지 정한 시각)으로 판정한다. `due_at`이 없는 옛 값은 서버와 같은 규칙(`app/times.due_at`: 지금 이후 처음 오는 그 시각)으로 읽는다. 자정을 넘는 귀가("00:00", "01:00까지")는 다음 날이다. 지난 `due_at`은 다음 날로 넘기지 않고 `violated`다. 판정 근거 문장에는 날짜 없이 시각만 적힌다.
- **도착 조건:** 목적지 도착 예상이 있을 때만 판정한다. 코스에 목적지가 방문지로 없으면 `unknown`이다.
- **서버 시계:** `planner.clock.now()`는 늘 실제 시각이다. 가상 시계를 여기에 쓰면 30배속에서 2초 응답이 1분으로 기록되고 단말 시각과 순서가 뒤집힌다. 시연 시각은 여행 문맥에만 두고 판정에 `basis_clock="sim"`으로 적는다. 말 이해는 `planner.clock.trip_now(trip_id)`로 같은 시각을 읽는다(문맥을 만들지 않는다).
- **실패:** 장소마다 경로를 못 구하면 `travel_min`은 null이다. 코스를 못 만들면 `PROVIDER_UNAVAILABLE`, 한도 초과면 `PROVIDER_RATE_LIMITED`다.
- **상황 주입 params:** rain `{start, end, prob}`, delay `{minutes}`, hours `{place_id, close}`, rest 없음. 값을 더하지 않고 덮어써서 같은 요청이 다시 와도 지연이 쌓이지 않는다. 대신 서로 다른 지연 두 번은 마지막 값만 남는다. 조건 원장에 날씨, 영업시간, 귀가 조건이 없으면 "바꿀 것 없음"이 된다.
- **주입한 시각의 날짜:** params의 "HH:MM"은 여행 날짜의 시각이다. 영업 마감이 새벽(06시 전)이면 지금 영업 중인 구간(전날 밤에 연 것 포함)의 마감으로 읽고, 영업 중이 아닌데 그날 여는 시각보다 늦지 않으면 다음 날로 읽는다. 비는 18시 이후에 시작해 06시 전에 끝날 때만 자정을 넘길 수 있다(그 밖에 `end`가 `start`보다 늦지 않으면 `VALIDATION_ERROR`). 새벽에 끝나는 비 시간대가 이미 다 지났으면 오는 밤으로 읽는다.
- **우회 시간(`detour_min`):** 늘어나는 주행만 센다(머무는 시간 제외). 코스 초안을 만든 뒤에는 다음 지점이 목적지인지 알 수 없어 null이다.

## 한계

- 찜, 취향, 현재 위치는 문맥의 고정값이다. 서버가 찜을 늘 빈 목록으로 넘겨 "찜 0개"를 구분하지 못한다.
- `similar`, `route`, `vehicle_stream`은 아직 계산이 없어 `INVALID_STATE`를 낸다. `similar`와 `route`는 stub과 같은 인자(조건 원장 `snapshot` 포함)를 받는다. 지금 부르는 곳은 없다.

## 계약, core 요청 [확인 필요]

| ID | 대상 | 요청 | 이유 |
|---|---|---|---|
| EC-R1 | `schemas.py` | `ConditionCheck.fetched_at`을 선택값으로 | 계산한 판정에는 조회 시각이 없다. 임시로 `basis_time`을 넣었다 |
| EC-R2 | `schemas.py` | `ConditionCheck`에 `place_id`, `slack_min` | 코스 판정이 어느 방문지 것인지 문장(`evidence`)에만 적힌다 |
| EC-R3 | `schemas.py` | 변경안 없음(위반 없음, 해결안 없음)의 오류 코드 | 지금은 둘 다 `INVALID_STATE`다 |
| EC-R4 | `schemas.py` | `DemoInject.params`, 조건 값(weather, max_distance 등), `diff`의 모양과 `detour_min`의 머무는 시간 포함 여부 | 지금은 엔진 모양을 쓴다. 다른 모양은 `unknown`이 된다 |
| EC-R5 | `core.py` `revert` | event에 `current`(지금 확정본)와 `request_id` | REST는 `main.py`에서 덧붙였다. 음성 되돌리기에는 없다 |
| EC-R6 | `pipeline.py` `_recommend_reply` | `place_id` 대신 `place.name`을 문장에 | 실제 엔진을 켜면 "fx-bakery"라고 말한다 |
| EC-R7 | `core.py`, `pipeline.py` | 추천에 찜, 기억, 현재 위치, 확정본 전달 | 문맥의 고정값을 없애기 위해 |
| EC-R8 | `core.py`, `pipeline.py` | 실제 공급자를 켤 때 제한 시간 상향(M-15 계획) | 엔진의 외부 조회 한 번이 2초까지 허용돼 지금 1초와 맞지 않는다. 공급자 연결 때 함께 맞춘다 |
