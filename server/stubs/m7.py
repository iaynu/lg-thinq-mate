"""M7 장소 데이터 계층 stub (개발 B). 외부 API를 부르지 않는다. 결과는 저장하지 않고 place_id만 저장한다(K-02).

TBD(개발 B·C): area, 반환 dict의 키. 인터페이스는 소비자인 C가 정하고 B가 구현한다.
"""

from datetime import datetime
from typing import Any, Dict, List

from app.fixtures import load
from schemas import ExtractedPlace
from stubs.types import Point


def search_places(query: str, area: str) -> List[Dict[str, Any]]:
    return [{"place_id": "stub-place-1", "name": "예시 카페 A", "lat": 37.4917, "lng": 127.4876}]


def route_matrix(points: List[Point]) -> Dict[str, Any]:
    """durations_min[i][j]: points[i]에서 points[j]까지 걸리는 분."""
    size = len(points)
    return {"durations_min": [[0 if i == j else 30 for j in range(size)] for i in range(size)]}


def weather(area: str, t: datetime) -> Dict[str, Any]:
    return {"area": area, "time": t.isoformat(), "condition": "clear"}


def preloaded(video_id: str) -> List[ExtractedPlace]:
    return [load("place", ExtractedPlace, content_ids=[video_id], source="preloaded")]
