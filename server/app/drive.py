"""⑧ 주행: 다음 목적지로 출발(depart)의 음성 처리기와 여행 문맥 갱신.

버튼(POST /v1/trips/{id}/depart)과 음성이 같은 core 연산(core._op_depart)을 쓴다. 여기에는 상태가 없다.
- plan(): 파이프라인 route가 부르는 처리기. 말한 depart를 Plan(문장 + 반영 함수)으로 바꾼다.
- record_visit(): 방문지를 여행 문맥(travel/context.py)의 visited_ids·position에 반영한다. core가 검사를 모두 마친 뒤 부른다.
지도 호출은 하지 않는다(실제 이동 시간은 개발 C가 채운다). 도착 판정·자동 감지·시각 다시 계산은 하지 않는다.
"""

from typing import Any, Optional

from schemas import Intent
from travel import context as travel_context
from travel.context import contexts

ACK_DEPART = "ack.depart"  # "다음 목적지로 출발할게요."
DRIVE_TEMPLATE_IDS = (ACK_DEPART,)


def plan(intent: Intent, ctx: Any) -> Any:
    """depart 의도의 Plan. 질문은 지운다. 코스가 없거나 더 갈 곳이 없으면 반영 때 INVALID_STATE가 나고
    파이프라인이 "지금은 그 요청을 할 수 없어요."로 말한다."""
    from app.pipeline import Plan  # 순환 가져오기를 피한다(pipeline이 이 파일을 가져온다)

    return Plan(ACK_DEPART, pending_question=None, apply=lambda ops, _computed: ops.depart())


def start_key(name: str) -> Optional[str]:
    """여행 시작 때 고른 출발 지역 이름(계약 1.6.5 TripCreate.start) → 지역 파일의 점 키. 모르는 이름이면 None."""
    return travel_context.start_key(name)


def set_start(trip_id: str, key: str) -> None:
    """여행 문맥의 출발·귀가 점을 그 지역으로 정한다(core가 여행을 만든 뒤 부른다)."""
    contexts.set_start(trip_id, key)


def departure_ready() -> bool:
    """출발 시각(계약 1.6.9 TripCreate.departure)을 쓸 수 있는가: 시연 시계(TRAVEL_SIM_START)가 있는 서버만."""
    return travel_context.sim_from_env() is not None


def set_departure(trip_id: str, hhmm: str) -> bool:
    """여행 문맥을 시연 날짜의 그 시각(HH:MM)에서 시작하는 시연 시계로 새로 만든다(core가 여행을 만든 직후 부른다).
    시연 시계가 없으면 아무것도 하지 않고 False(core가 먼저 VALIDATION_ERROR로 막는다). 출발 지역(set_start)은 그대로 쓴다."""
    sim = travel_context.sim_from_env()
    if sim is None:
        return False
    hour, minute = map(int, hhmm.split(":"))
    sim.jump(sim.now().sim.replace(hour=hour, minute=minute, second=0, microsecond=0))
    contexts.start(trip_id, sim)
    return True


def record_visit(trip_id: str, place_id: str) -> None:
    """엔진 문맥에 방문을 기록한다: visited_ids에 더하고 position을 그 장소로 옮긴다.
    문맥이 아직 없는 여행(첫 계산 전)이면 아무것도 하지 않는다(만들지 않는다). 장소를 모르면 위치는 그대로 둔다."""
    def change(ctx: Any) -> dict:
        place = ctx.places.get(place_id)
        update = {"visited_ids": ctx.visited_ids if place_id in ctx.visited_ids else ctx.visited_ids + (place_id,)}
        if place is not None and place.location is not None:
            update["position"] = place.location
        return update

    contexts.edit(trip_id, change)
