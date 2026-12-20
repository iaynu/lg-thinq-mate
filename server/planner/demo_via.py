"""시연 전용 경유 후보 규칙(확정 시연 대본 06, 주인 결정 2026-12-17). 기본은 꺼져 있다.

`TRAVEL_DEMO_VIA=saved_end`일 때만 planner/revise.py가 이 규칙을 쓴다. 정식 규칙(엔진 corridor_for, 개발 C)은
그대로 두고, 꺼져 있으면 경유 후보와 경유지 더하기는 예전과 한 글자도 같다.

켜면:
1. 코스에 없는 찜한 장소(여행 문맥의 saved_ids)를 마지막 방문 뒤(귀가 길)에 넣어 본다. 귀가 시각(return_by)을
   지키는 곳만 후보다. 찜끼리는 들렀을 때의 귀가 예정이 이른 순이다. 길 주변 우회 한도(corridor_detour_min)는
   찜에 쓰지 않는다.
2. 모자라면 정식 규칙의 후보로 채운다(합쳐 최대 VIA_MAX곳, 같은 곳은 한 번).
3. 경유지 더하기(add_stop)는 후보를 계산한 자리에 넣는다: 찜(이 규칙의 후보)이면 끝, 그 밖은 정식 규칙대로
   다음 방문 앞.
ViaOption과 고치기 요청 모양은 그대로다(계약 변경 없음). 숫자(늘어나는 운전 분, 귀가 예정)는 엔진 값이다.
"""

import os
from math import ceil
from typing import Any, Dict, List, Optional, Tuple

from schemas import ConditionLedger, ViaOption
from travel.bridge import Call, to_itinerary
from travel.engine.schemas import Itinerary as EngineItinerary
from app.errors import ApiError
from travel.engine.schemas import PlanDiff, PlanStopInput
from planner import region_extra
from travel import demo_env  # 통합 시연의 요청별 덧씌우기(travel/demo_env.py)

ENV = "TRAVEL_DEMO_VIA"
SAVED_END = "saved_end"
REASON = "경유지 더하기"


def enabled() -> bool:
    """환경 변수를 부를 때마다 읽는다(서버를 다시 켜지 않아도 테스트가 바꿀 수 있게)."""
    return demo_env.get(ENV).strip().lower() == SAVED_END


def _course_ids(course: EngineItinerary) -> set:
    return {x.place_id for x in course.stops}


def spare_saved(call: Call, course: EngineItinerary) -> List[str]:
    """코스에 없는 찜한 장소(장소표에 있고 좌표가 있는 곳만), 여행 문맥의 순서대로."""
    used = _course_ids(course)
    return [i for i in call.ctx.saved_ids
            if i not in used and i in call.places and call.places[i].location is not None]


def _at_end(call: Call, course: EngineItinerary, place_id: str) -> Optional[EngineItinerary]:
    """남은 방문 뒤에 place_id를 넣은 코스(순서 고정). 구간 조회 실패는 ApiError다(call.errors)."""
    left = [x for x in course.stops if not x.visited]
    places = call.find([x.place_id for x in left])
    stops = [PlanStopInput(place=p, dwell=x.dwell, required=x.required) for p, x in zip(places, left)]
    stops.append(region_extra.stop_input(call.places[place_id]))  # 지역 파일의 머무는 분(없으면 업종 기본값)
    with call.errors():
        found = call.engine.plan_best(stops, call.position, call.ctx.home, call.snapshot, course.id,
                                      course.version + 1, fixed_order=True)
    visited = [x for x in course.stops if x.visited]
    return found.itinerary.model_copy(update={"stops": visited + found.itinerary.stops})


def _keeps_return(itinerary: EngineItinerary) -> bool:
    return not any(c.key == "return_by" and c.state == "violated" for c in itinerary.checks)


def _extra_drive_min(before: EngineItinerary, after: EngineItinerary, place_id: str) -> int:
    """늘어난 운전 분: 귀가 예정이 늦어진 시간에서 더한 곳의 머무는 시간을 뺀 값(0 이상, 분 올림)."""
    if before.return_eta is None or after.return_eta is None:
        return 0
    stop = next(x for x in after.stops if x.place_id == place_id)
    seconds = (after.return_eta - before.return_eta).total_seconds() - (stop.depart - stop.arrive).total_seconds()
    return max(0, ceil(seconds / 60))


def saved_options(call: Call, course: EngineItinerary) -> List[Tuple[Any, Dict[str, Any]]]:
    """찜을 끝에 넣은 후보: (귀가 예정, ViaOption 모양) 목록, 귀가 예정이 이른 순."""
    found = []
    for place_id in spare_saved(call, course):
        try:
            after = _at_end(call, course, place_id)
        except ApiError:
            continue  # 이 곳의 구간을 모른다: 후보에서 뺀다(정식 규칙도 구간을 모르는 곳은 내지 않는다)
        if after is None or not _keeps_return(after):
            continue
        place = call.places[place_id]
        option = ViaOption(place_id=place_id, name=place.name, extra_drive_min=_extra_drive_min(course, after, place_id),
                           return_eta=after.return_eta).model_dump(mode="json", exclude_none=True)
        found.append((after.return_eta, option))
    return sorted(found, key=lambda pair: (pair[0] is None, pair[0]))


def merge(saved: List[Dict[str, Any]], regular: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """찜 후보 먼저, 모자라면 정식 후보로 채운다(같은 곳은 한 번, 최대 limit곳)."""
    seen, out = set(), []
    for option in [*saved, *regular]:
        if option["place_id"] in seen:
            continue
        seen.add(option["place_id"])
        out.append(option)
        if len(out) == limit:
            break
    return out


def add_at_end(call: Call, course: EngineItinerary, snapshot: ConditionLedger, place_id: str) -> Optional[Dict[str, Any]]:
    """place_id가 코스에 없는 찜이면 끝에 넣은 초안(ProposalDraft 모양), 아니면 None(정식 규칙대로 넣는다)."""
    if place_id not in spare_saved(call, course):
        return None
    after = _at_end(call, course, place_id)
    if after is None:
        return None
    kept = [x.place_id for x in course.stops if not x.visited]
    diff = PlanDiff(added_place_ids=[place_id], kept_place_ids=kept, return_eta_before=course.return_eta,
                    return_eta_after=after.return_eta, return_delta_min=_delta(course.return_eta, after.return_eta))
    return {"proposed": to_itinerary(after, snapshot, call.places), "reason": REASON,
            "diff": diff.model_dump(mode="json"), "violations": []}  # 위반은 M6가 proposed.checks에서 뽑는다


def _delta(before: Any, after: Any) -> Optional[int]:
    if before is None or after is None:
        return None
    seconds = (after - before).total_seconds()
    return ceil(seconds / 60) if seconds >= 0 else -ceil(-seconds / 60)
