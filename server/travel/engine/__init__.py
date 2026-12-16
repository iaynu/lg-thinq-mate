"""개발 C 판단 엔진(M4 추천·조건 판정 + M5 일정·경로·시뮬레이션) 공개 함수.

M6는 여기서 내보내는 이름만 쓴다. 외부 API는 travel.providers 인터페이스로만 받는다.
계약(schemas.py) 모양으로 바꾸는 일은 travel/bridge.py가 한다. 여기서는 core를 부르지 않는다.
"""
from .clock import SimClock
from .conditions import check
from .planner import ITINERARY_KEYS, plan
from .policy import DEFAULT_POLICY, TravelPolicy
from .recommend import recommend, recommend_themed, should_suggest, similar, taste_score, theme_fits
from .schemas import (Candidate, CandidateInput, CheckTarget, ConditionCheck, Dwell, EngineError, EngineSnapshot,
                      Itinerary, PlaceInfo, PlanRequest, SuggestState, TasteProfile, TripCondition, VehicleState)
from .metrics import acceptance_by_origin, condition_metrics, fallback_rate
from .schemas import CoursePlan, Geometry, PlanDiff, ProposalDraft, TripPosition
from .service import TravelEngine, violations
from .vehicle import Track, TrackStop, vehicle_on_itinerary, vehicle_state

__all__ = [
    "TravelEngine", "violations", "condition_metrics", "fallback_rate", "acceptance_by_origin", "vehicle_on_itinerary",
    "CoursePlan", "Geometry", "PlanDiff", "ProposalDraft", "TripPosition",
    "check", "recommend", "recommend_themed", "theme_fits", "similar", "should_suggest", "taste_score", "plan",
    "SimClock", "Track", "TrackStop",
    "vehicle_state", "TravelPolicy", "DEFAULT_POLICY", "ITINERARY_KEYS", "Candidate", "CandidateInput",
    "CheckTarget", "ConditionCheck", "Dwell", "EngineError", "EngineSnapshot", "Itinerary", "PlaceInfo",
    "PlanRequest", "SuggestState", "TasteProfile", "TripCondition", "VehicleState",
]
