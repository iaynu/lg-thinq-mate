"""M5 일정·경로·시뮬레이션 stub (개발 C). 저장과 승인 확정은 하지 않는다."""

from typing import Any, AsyncIterator, Dict, List, Optional

from app.fixtures import load
from schemas import ConditionLedger, Destination, Itinerary, VehicleState
from stubs.m5 import clock
from stubs.types import Geometry, ProposalDraft

__all__ = ["clock", "plan", "route", "replan", "resolve_destination", "vehicle_stream", "discard_trip", "revise_draft",
           "via_options"]


def plan(stops: List[str], snapshot: ConditionLedger) -> Itinerary:
    """stops는 방문할 place_id 목록(TBD: 개발 C).

    M6가 강제하는 규칙
    - 결과의 condition_version은 받은 snapshot.version이어야 한다. 다르면 STALE_VERSION으로 거절한다.
    - id·version·status는 M6가 덮어쓴다.
    - 위반은 M6가 결과의 checks에서 state가 violated인 것을 직접 뽑는다.
    """
    return load("itinerary", Itinerary, condition_version=snapshot.version)


def route(itinerary: Itinerary, snapshot: ConditionLedger) -> Geometry:
    """snapshot은 지금 조건 원장(1.5.1, 개발 C C-7)."""
    return {
        "route_ref": "stub-route-1",
        "points": [{"lat": 37.5665, "lng": 126.9780}, {"lat": 37.4917, "lng": 127.4876}],
    }


def replan(
    event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger
) -> ProposalDraft:
    """event의 모양에 따라 itinerary의 뜻이 다르다(TBD: 개발 C).

    - 상황 주입: event는 DemoInject의 kind·params, itinerary는 지금 일정.
    - 되돌리기(core.py revert): event는 {"kind": "revert", "target_version": n, "current": 지금 확정본(Itinerary)},
      itinerary는 지금 일정이 아니라 되돌릴 옛 확정본(1.5.1에서 current를 더했다).

    M6가 강제하는 규칙
    - proposed.condition_version은 받은 snapshot.version이어야 한다. 다르면 STALE_VERSION으로 거절한다.
    - proposed의 id·version·status는 M6가 덮어쓴다.
    - 위반은 M6가 proposed.checks의 violated를 직접 뽑아 violations와 합친다.
    """
    proposed = itinerary.model_copy(
        update={
            "status": "draft",
            "condition_version": snapshot.version,
        },
        deep=True,
    )
    return {"proposed": proposed, "reason": "예시 재계획", "diff": {}, "violations": []}


def revise_draft(op: str, itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str] = None, *,
                 to_rank: Optional[int] = None) -> ProposalDraft:
    """코스 초안 고치기(서버 ⑦). stub은 남은 방문지 순서를 뒤집거나(reorder) 받은 곳을 남은 방문 앞에 끼운다
    (add_stop, 시각은 다시 계산하지 않는다). remove_stop은 남은 방문지에서 받은 곳을 뺀다(남은 곳이 하나뿐이면 INVALID_STATE).
    1.6 move는 place_id를 남은 방문지의 to_rank 자리로 옮기고, fastest는 남은 방문지를 그대로 둔다(시각은 다시 계산하지 않는다)."""
    from app.errors import ApiError
    from schemas import ErrorCode, Stop

    visited = [x for x in itinerary.stops if x.visited]
    left = [x for x in itinerary.stops if not x.visited]
    if op == "reorder":
        stops = visited + left[::-1]
    elif op == "move" and place_id in [x.place_id for x in left] and to_rank and 1 <= to_rank <= len(left):
        rest = [x for x in left if x.place_id != place_id]
        stops = visited + rest[:to_rank - 1] + [x for x in left if x.place_id == place_id] + rest[to_rank - 1:]
    elif op == "fastest" and len(left) >= 2:
        stops = visited + left
    elif op == "remove_stop" and len(left) >= 2 and place_id in [x.place_id for x in left]:
        stops = visited + [x for x in left if x.place_id != place_id]
    elif op == "add_stop" and place_id and left:
        stops = visited + [Stop.model_validate({**left[0].model_dump(), "place_id": place_id, "place": None})] + left
    else:
        raise ApiError(ErrorCode.INVALID_STATE, "stub: 고칠 수 없습니다")
    proposed = itinerary.model_copy(update={"stops": stops, "status": "draft", "condition_version": snapshot.version},
                                    deep=True)
    return {"proposed": proposed, "reason": "예시 초안 고치기", "diff": {}, "violations": []}


def via_options(itinerary: Itinerary, snapshot: ConditionLedger) -> List[dict]:
    """경유 후보. stub은 늘 없다."""
    return []


def resolve_destination(trip_id: str, query: Optional[str], place_id: Optional[str]) -> List[dict]:
    """늘 예시 1곳. 받은 말(query)이나 place_id를 싣는다."""
    overrides = {"query": query}
    if place_id:
        overrides["place_id"] = place_id
    return [load("destination", Destination, **overrides).model_dump(mode="json", exclude_none=True)]


async def vehicle_stream() -> AsyncIterator[VehicleState]:
    """가상 GPS. stub은 정지한 위치 하나만 낸다."""
    yield VehicleState(
        lat=37.5665,
        lng=126.9780,
        heading=0.0,
        progress=0.0,
        moving=False,
        speed_kmh=0.0,
        t_sim=clock.now(),
    )


def discard_trip(trip_id: str) -> None:
    """끝난 여행의 계산 문맥을 버린다. stub은 문맥이 없어 할 일이 없다."""
