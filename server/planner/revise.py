"""코스 초안 고치기(서버 ⑦, 계약 1.5)와 경유 후보(via_options). 함수 모양은 stubs/m5와 같고 계산은 travel/engine이 한다.

core를 부르지 않는다(규칙 13). 변경안을 열거나 닫는 일, 승인은 M6(core)가 한다.
- reorder: 남은 방문지(이미 들른 곳은 그대로 앞에 둔다) 순서를 뒤집어 그 순서 그대로 계산한다(plan_best fixed).
  place_id가 있으면("박물관 먼저 가자") 그곳을 남은 방문의 맨 앞으로 옮기고 나머지 순서는 둔다.
- add_stop: 경유 후보 하나를 다음 방문 앞에 끼워 넣는다(propose_insert). 위반이 생겨도 숨기지 않고 싣는다.
- remove_stop: 남은 방문지 하나를 빼고 남은 순서 그대로 다시 계산한다(plan_best fixed). 들른 곳은 뺄 수 없고,
  남은 방문지가 하나뿐이면 뺄 수 없다(INVALID_STATE). 귀가 시각 위반은 숨기지 않고 새 초안의 checks에 싣는다.
- via_options: 지금 위치에서 다음 방문지로 가는 길 주변(corridor_for)에서 최대 2곳. 들렀을 때 귀가 시각을 지키는 곳만,
  숫자(늘어나는 운전 분, 귀가 예정)는 엔진 값 그대로다.
"""

from math import ceil
from typing import Any, Dict, List, Optional

from app.errors import ApiError
from schemas import MAX_STOPS, ConditionLedger, ErrorCode, Itinerary, ViaOption
from stubs.types import ProposalDraft
from travel.bridge import Call, minutes, to_engine_itinerary, to_itinerary
from travel.context import contexts
from travel.engine.schemas import PlanDiff, PlanStopInput

VIA_MAX = 2
REORDER_REASON = "방문 순서 바꾸기"
ADD_REASON = "경유지 더하기"
REMOVE_REASON = "방문지 빼기"


def revise_draft(op: str, itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str] = None) -> ProposalDraft:
    """itinerary는 고칠 초안(ChangeProposal.proposed). 만들 수 없으면 ApiError다."""
    if op == "reorder":
        return _reorder(itinerary, snapshot, place_id)
    if op == "add_stop":
        if place_id is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "더할 곳이 없습니다")
        return _add(itinerary, snapshot, place_id)
    if op == "remove_stop":
        if place_id is None:
            raise ApiError(ErrorCode.INVALID_STATE, "뺄 방문지를 정해야 합니다")
        return _remove(itinerary, snapshot, place_id)
    raise ApiError(ErrorCode.VALIDATION_ERROR, "모르는 고치기입니다")


def _left_stop(left: List[Any], place_id: str) -> Any:
    """남은 방문 중 place_id. 들른 곳이거나 코스에 없으면 INVALID_STATE(core가 먼저 걸러 낸다)."""
    found = [x for x in left if x.place_id == place_id]
    if not found:
        raise ApiError(ErrorCode.INVALID_STATE, "이미 들렀거나 코스에 없는 곳입니다")
    return found[0]


def _reorder(itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str] = None) -> ProposalDraft:
    call = Call(snapshot)
    course = to_engine_itinerary(itinerary, call.ctx.visited_ids)
    left = [x for x in course.stops if not x.visited]
    if len(left) < 2:
        raise ApiError(ErrorCode.INVALID_STATE, "순서를 바꿀 방문지가 둘 이상 있어야 합니다")
    if place_id is None:
        order = left[::-1]
    else:
        first = _left_stop(left, place_id)
        if first is left[0]:
            raise ApiError(ErrorCode.INVALID_STATE, "이미 다음 방문지입니다")
        order = [first] + [x for x in left if x is not first]
    return _replan(call, course, order, snapshot, REORDER_REASON, removed=[])


def _remove(itinerary: Itinerary, snapshot: ConditionLedger, place_id: str) -> ProposalDraft:
    call = Call(snapshot)
    course = to_engine_itinerary(itinerary, call.ctx.visited_ids)
    left = [x for x in course.stops if not x.visited]
    gone = _left_stop(left, place_id)
    if len(left) < 2:
        raise ApiError(ErrorCode.INVALID_STATE, "남은 방문지가 하나뿐이라 뺄 수 없습니다")
    return _replan(call, course, [x for x in left if x is not gone], snapshot, REMOVE_REASON, removed=[place_id])


def _replan(call: Call, course: Any, order: List[Any], snapshot: ConditionLedger, reason: str,
            removed: List[str]) -> ProposalDraft:
    """남은 방문을 order 그대로 다시 계산한다(들른 곳은 그대로 앞에 둔다)."""
    visited = [x for x in course.stops if x.visited]
    places = call.find([x.place_id for x in order])
    stops = [PlanStopInput(place=p, dwell=x.dwell, required=x.required) for p, x in zip(places, order)]
    with call.errors():
        found = call.engine.plan_best(stops, call.position, call.ctx.home, call.snapshot, course.id,
                                      course.version + 1, fixed_order=True)
    after = found.itinerary.model_copy(update={"stops": visited + found.itinerary.stops})
    before = [x.place_id for x in course.stops if not x.visited and x.place_id not in removed]
    kept = [x.place_id for x in order]
    diff = PlanDiff(removed_place_ids=removed, kept_place_ids=kept, order_changed=kept != before,
                    return_eta_before=course.return_eta, return_eta_after=after.return_eta,
                    return_delta_min=_delta(course.return_eta, after.return_eta))
    return {"proposed": to_itinerary(after, snapshot, call.places), "reason": reason,
            "diff": diff.model_dump(mode="json"), "violations": []}  # 위반은 M6가 proposed.checks에서 뽑는다


def _add(itinerary: Itinerary, snapshot: ConditionLedger, place_id: str) -> ProposalDraft:
    if len(itinerary.stops) >= MAX_STOPS:
        raise ApiError(ErrorCode.INVALID_STATE, "방문지는 %d곳까지입니다" % MAX_STOPS)
    call = Call(snapshot)
    course = to_engine_itinerary(itinerary, call.ctx.visited_ids)
    call.find([x.place_id for x in course.stops])
    [place] = call.find([place_id])
    with call.errors():
        draft = call.engine.propose_insert(place, course, call.places, call.position, call.ctx.home, call.snapshot)
    if draft is None:
        raise call.provider_error("경유지를 넣은 코스의 구간 조회 실패")
    return {"proposed": to_itinerary(draft.itinerary, snapshot, call.places), "reason": ADD_REASON,
            "diff": draft.diff.model_dump(mode="json"), "violations": []}


def via_options(itinerary: Itinerary, snapshot: ConditionLedger) -> List[Dict[str, Any]]:
    """이 초안에 더할 수 있는 경유 후보(ViaOption 모양). 낼 곳이 없으면 빈 목록이다. 조회 실패는 ApiError다
    (부르는 쪽이 빈 목록으로 바꾼다). 고른 곳은 여행 문맥의 장소표에 더한다(뒤의 add_stop이 같은 장소를 찾게)."""
    if len(itinerary.stops) >= MAX_STOPS:
        return []
    call = Call(snapshot)
    course = to_engine_itinerary(itinerary, call.ctx.visited_ids)
    left = [x for x in course.stops if not x.visited]
    if not left:
        return []
    call.find([x.place_id for x in course.stops])
    first = call.places[left[0].place_id]
    if first.location is None:
        return []
    with call.errors():
        found, _ = call.engine.corridor_for(call.snapshot, call.ctx.position, first.location, call.ctx.home, call.prefs,
                                            exclude_ids=[x.place_id for x in course.stops])
    searched = {i: call.ctx.as_injected(p) for i, p in call.providers.found.items()}
    places = {**searched, **call.places}
    options: List[Dict[str, Any]] = []
    for candidate in sorted(found, key=lambda c: c.rank):
        place = places.get(candidate.place_id)
        if place is None or candidate.detour_s is None:
            continue
        with call.errors():
            draft = call.engine.propose_insert(place, course, places, call.position, call.ctx.home, call.snapshot)
        if draft is None or any(c.key == "return_by" and c.state == "violated" for c in draft.itinerary.checks):
            continue  # 구간을 모르거나 귀가 시각을 넘기는 곳은 내지 않는다
        options.append(ViaOption(place_id=place.place_id, name=place.name, extra_drive_min=minutes(candidate.detour_s),
                                 return_eta=draft.itinerary.return_eta).model_dump(mode="json", exclude_none=True))
        if len(options) == VIA_MAX:
            break
    new = [call.providers.found[o["place_id"]] for o in options if o["place_id"] in call.providers.found]
    if new:
        contexts.add_places(snapshot.trip_id, new)
    return options


def _delta(before: Any, after: Any) -> Optional[int]:
    """귀가가 늦어진 분(양수는 늦어짐). 엔진 _draft와 같은 올림 규칙."""
    if before is None or after is None:
        return None
    seconds = (after - before).total_seconds()
    return ceil(seconds / 60) if seconds >= 0 else -ceil(-seconds / 60)
