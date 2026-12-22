"""자동으로 묶는 추천 코스(화면 코스 비교 카드: 취향 맞춤·여유롭게·다채롭게)를 너무 멀지 않게 다듬는 기준. 한 곳에만 둔다.

주인 결정(2026-12-22): 대본으로 피하지 말고 코드에서 귀가 시간 등을 고려해 너무 멀게 추천하지 않는다. 제약은 크게 두지 않는다.
화면(web/demo/ride.js compare)이 후보 목록에서 세 묶음을 고르고 POST /v1/trips/{id}/preview로 엔진 계산을 받는다. 그 계산
앞뒤에서 이 파일의 두 기준으로 묶음에서 곳을 뺀다(더하지는 않는다). 화면은 돌아온 order대로 카드와 [코스 확인]을 만든다.

1. 첫 곳까지 너무 먼 곳: 지금 위치에서 그곳까지(M4 travel_min)가 FAR_FIRST_MIN분을 넘는 곳은 묶음에 그보다 가까운 곳이
   하나라도 있으면 뺀다. 묶음이 모두 멀면 그대로 둔다(목적지를 먼 지역으로 정한 경우 등. 2번이 귀가를 맞춘다).
2. 귀가 조건: 엔진이 계산한 묶음의 귀가 검사(return_by)가 violated면, 지금 위치에서 가장 먼 곳부터 하나씩 빼고 다시
   계산한다. 한 곳만 남으면 그대로 둔다(귀가 주의를 그대로 보여 준다).

후보 목록(RecommendResponse.candidates)·course_pick·찜 순서는 바꾸지 않는다: 먼 찜도 목록에 남고, 사용자가 직접 담으면
지금처럼 경고 후 확인·승인한다. 숫자는 M4 travel_min과 엔진 계산(checks)만 쓴다.
"""

from typing import Callable, Dict, List, Optional, Sequence

FAR_FIRST_MIN = 180  # 첫 곳까지 이 분(편도 3시간)을 넘으면 "너무 먼 곳"


def near_first(group: Sequence[str], travel: Dict[str, Optional[int]]) -> List[str]:
    """기준 1. 이동 분을 모르는 곳은 가까운 곳으로 본다(빼지 않는다)."""
    near = [p for p in group if travel.get(p) is None or travel[p] <= FAR_FIRST_MIN]
    return near if near else list(group)


def runs_late(plan) -> bool:
    return any(c.key == "return_by" and c.state == "violated" for c in plan.checks)


def without_farthest(group: Sequence[str], travel: Dict[str, Optional[int]]) -> List[str]:
    """가장 먼 곳 하나를 뺀다(같으면 묶음에서 뒤에 있는 곳)."""
    far = max(range(len(group)), key=lambda i: (travel.get(group[i]) or 0, i))
    return [p for i, p in enumerate(group) if i != far]


def fitted_plan(group: Sequence[str], travel: Dict[str, Optional[int]], plan_of: Callable[[List[str]], object]):
    """기준 1·2를 적용한 엔진 계산 결과. plan_of(묶음)은 엔진 계산(Itinerary 모양: stops·checks·return_eta)이다."""
    kept = near_first(group, travel)
    plan = plan_of(kept)
    while len(kept) > 1 and plan.return_eta and runs_late(plan):
        kept = without_farthest(kept, travel)
        plan = plan_of(kept)
    return plan
