"""M4 추천·조건 판정 stub (개발 C). 순수 함수이며 저장하지 않는다."""

from typing import Any, Dict, List, Sequence, Union

from app.fixtures import load
from schemas import (
    Candidate,
    ConditionCheck,
    ConditionLedger,
    ExtractedPlace,
    Itinerary,
    MemoryItem,
    RecommendResponse,
)


def _candidates() -> List[Candidate]:
    return load("recommend", RecommendResponse).candidates


def recommend(
    snapshot: ConditionLedger, saved: List[ExtractedPlace], prefs: List[MemoryItem], *,
    include_place_ids: Sequence[str] = ()
) -> List[Candidate]:
    """최대 5개. list_version은 M6가 매긴다. include_place_ids(1.6.7, 검색으로 고른 곳)는 stub이 보지 않는다."""
    return _candidates()


def check(
    target: Union[Candidate, Itinerary], snapshot: ConditionLedger
) -> List[ConditionCheck]:
    # TBD(개발 C): target 타입. M5가 코스 조건 판정에 재사용한다.
    return load("recommend", RecommendResponse).candidates[0].checks


def similar(place: ExtractedPlace, keep_attrs: List[str], snapshot: ConditionLedger) -> List[Candidate]:
    """snapshot은 지금 조건 원장(1.5.1, 개발 C C-7: 여행 정보가 있어야 조건을 판정한다)."""
    return [c for c in _candidates() if c.origin == "similar_to"]


def should_suggest(state: Dict[str, Any]) -> bool:
    # TBD(개발 C): state의 모양.
    return False
