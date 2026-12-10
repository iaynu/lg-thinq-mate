"""M3 영상·찜 stub (개발 B)."""

from typing import List

from app.fixtures import load
from schemas import ExtractedPlace


async def analyze(content_id: str) -> List[ExtractedPlace]:
    """비동기 작업. 작업 상태(JobState)는 M6가 관리한다."""
    return [load("place", ExtractedPlace, content_ids=[content_id])]
