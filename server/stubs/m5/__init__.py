"""M5 일정·경로·시뮬레이션 stub (개발 C). 저장과 승인 확정은 하지 않는다."""

from typing import Any, AsyncIterator, Dict, List

from app.fixtures import load
from schemas import ConditionLedger, Itinerary, VehicleState
from stubs.m5 import clock
from stubs.types import Geometry, ProposalDraft

__all__ = ["clock", "plan", "route", "replan", "vehicle_stream"]


def plan(stops: List[str], snapshot: ConditionLedger) -> Itinerary:
    """stops는 방문할 place_id 목록(TBD: 개발 C)."""
    return load("itinerary", Itinerary, condition_version=snapshot.version)


def route(itinerary: Itinerary) -> Geometry:
    return {
        "route_ref": "stub-route-1",
        "points": [{"lat": 37.5665, "lng": 126.9780}, {"lat": 37.4917, "lng": 127.4876}],
    }


def replan(
    event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger
) -> ProposalDraft:
    """event는 DemoInject의 kind·params에 해당하는 값(TBD: 개발 C)."""
    proposed = itinerary.model_copy(
        update={
            "version": itinerary.version + 1,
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
