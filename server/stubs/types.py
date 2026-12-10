"""4-5 시그니처에는 있지만 schemas.py에 아직 없는 타입. 임시 정의다.

TBD: 계약 주인(M5는 개발 C, M7은 개발 B)이 확정하면 schemas.py로 옮긴다.
"""

from typing import Any, List, TypedDict

from schemas import ConditionCheck, Itinerary


class Point(TypedDict):
    lat: float
    lng: float


class Geometry(TypedDict):
    """M5 route()의 결과. 지도에 그릴 경로."""

    route_ref: str
    points: List[Point]


class ProposalDraft(TypedDict):
    """M5 replan()의 결과. ID·버전·상태는 M6가 붙여 ChangeProposal로 만든다."""

    proposed: Itinerary
    reason: str
    diff: Any
    violations: List[ConditionCheck]
