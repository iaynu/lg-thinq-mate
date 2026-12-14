"""M5 일정·경로·시뮬레이션 stub (개발 C). 저장과 승인 확정은 하지 않는다."""

from typing import Any, AsyncIterator, Dict, List

from app.fixtures import load
from schemas import ConditionLedger, Itinerary, VehicleState
from stubs.m5 import clock
from stubs.types import Geometry, ProposalDraft

__all__ = ["clock", "plan", "route", "replan", "vehicle_stream"]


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
