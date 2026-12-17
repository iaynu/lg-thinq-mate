"""명세 시연의 카페 쉬어 가기 변경안(명세 서버 2차, S10~S12). 개발 A가 더한 파일이다.

TRAVEL_DEMO_FLOW=spec일 때만 쓴다(app/scenario.spec_flow, 시나리오 프로필 spec이 채운다. 꺼져 있으면 예전 휴식 계산 그대로).
- 확정 코스의 남은 방문지 뒤(귀가 직전)에 카페 한 곳을 넣고 그 순서 그대로 계산한다(plan_best fixed_order=True).
  엔진의 휴식 기본(다음 방문 앞에 끼우기, 카페 15~30분)은 명세와 달라 쓰지 않는다.
- 카페는 params.place_id, 없으면 지역 파일 demo_dwell_min에 머무는 분이 있는 카페(업종 rest_categories) 중 코스에 없고
  들르지 않은 첫 곳이다. 머무는 분은 demo_dwell_min, 대기 분은 params.wait_min(없으면 demo_wait_min)이고 둘을 더해
  그 방문의 머무는 분으로 넘긴다(머묾 20 + 대기 5 → 25).
- 비교: 같은 시각·위치에서 카페 없이 바로 귀가하는 계산(방문지 없는 plan_best)을 함께 해 diff(전후 귀가 예정)와
  detour(늘어나는 운전 분·머무는 분·대기 분·귀가 예정)를 만든다. 숫자는 엔진 값 그대로다(규칙 4).
core를 부르지 않는다(규칙 13). 저장·승인은 M6가 한다.

개발 C에게: planner/__init__.py의 replan 머리에 `if demo_rest.handles(event): return demo_rest.replan(...)` 한 줄과
import 한 줄을 넣었다. 끄려면 그 줄을 지우거나 TRAVEL_DEMO_FLOW를 비우면 된다(그러면 rest는 예전 엔진 휴식 계산).
"""

import math
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from app.errors import ApiError
from app.scenario import spec_flow
from planner import region_extra
from schemas import ConditionLedger, ErrorCode, Itinerary, ViaOption
from stubs.types import ProposalDraft
from travel.bridge import Call, to_engine_itinerary, to_itinerary
from travel.engine.schemas import Dwell, PlanDiff, PlanStopInput

REASON = "카페에 들렀다 가기"
MAX_WAIT_MIN = 240


def enabled() -> bool:
    return spec_flow()


def handles(event: Dict[str, Any]) -> bool:
    """planner.replan 머리의 분기 조건: 휴식 상황이고 스위치가 켜져 있다."""
    return event.get("kind") == "rest" and enabled()


class RestParams(BaseModel):
    """kind=rest params(계약상 자유 모양, 검사는 여기서). 둘 다 없어도 된다."""

    model_config = ConfigDict(extra="forbid")
    place_id: Optional[str] = Field(default=None, min_length=1)
    wait_min: Optional[StrictInt] = Field(default=None, ge=0, le=MAX_WAIT_MIN)


def _params(raw: Any) -> RestParams:
    try:
        return RestParams.model_validate(raw or {})
    except ValidationError as exc:
        fields = ", ".join("{}: {}".format(".".join(map(str, x["loc"])) or "params", x["msg"]) for x in exc.errors())
        raise ApiError(ErrorCode.VALIDATION_ERROR, "상황 주입 params가 올바르지 않습니다(rest): " + fields) from exc


def _cafe(call: Call, taken: List[str], place_id: Optional[str]) -> str:
    extras = region_extra.extras()
    if place_id is not None:
        call.find([place_id])
        if place_id not in extras.dwell_min:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "머무는 분이 정해지지 않은 곳입니다: " + place_id)
        if place_id in taken:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "이미 코스에 있거나 들른 곳입니다: " + place_id)
        return place_id
    categories = call.engine.policy.rest_categories
    for candidate in extras.dwell_min:
        if candidate in taken or candidate not in call.places:
            continue
        if call.places[candidate].category in categories:
            return candidate
    from planner import NoProposal  # 순환 import를 피한다(planner/__init__이 이 파일을 가져온다)
    raise NoProposal("no_solution", "들를 만한 카페가 없습니다")


def _minutes(delta_s: float) -> int:
    return int(math.floor(delta_s / 60 + 1e-9))


def replan(event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger) -> ProposalDraft:
    """itinerary는 지금 확정 코스. 변경안 초안 하나(planner.replan과 같은 모양 + detour)."""
    params = _params(event.get("params"))
    call = Call(snapshot)
    course = to_engine_itinerary(itinerary, call.ctx.visited_ids)
    visited = [x for x in course.stops if x.visited]
    left = [x for x in course.stops if not x.visited]
    taken = [x.place_id for x in course.stops] + list(call.ctx.visited_ids)
    cafe_id = _cafe(call, taken, params.place_id)
    extras = region_extra.extras()
    stay = extras.dwell_min[cafe_id]
    wait = params.wait_min if params.wait_min is not None else extras.wait_min.get(cafe_id, 0)
    places = call.find([x.place_id for x in left] + [cafe_id])
    stops = [PlanStopInput(place=p, dwell=x.dwell, required=x.required) for p, x in zip(places, left)]
    cafe = PlanStopInput(place=places[-1], dwell=Dwell(min=stay + wait, max=stay + wait, source="estimate"))
    with call.errors():
        direct = call.engine.plan_best(stops, call.position, call.ctx.home, call.snapshot, course.id,
                                       course.version + 1, fixed_order=True)
        found = call.engine.plan_best(stops + [cafe], call.position, call.ctx.home, call.snapshot, course.id,
                                      course.version + 1, fixed_order=True)
    after = found.itinerary.model_copy(update={"stops": visited + found.itinerary.stops})
    before_eta, after_eta = direct.itinerary.return_eta, after.return_eta
    from planner.order import _delta  # 같은 올림 규칙(planner/revise.py의 _delta)
    diff = PlanDiff(added_place_ids=[cafe_id], kept_place_ids=[x.place_id for x in left],
                    return_eta_before=before_eta, return_eta_after=after_eta,
                    return_delta_min=_delta(before_eta, after_eta))
    extra_drive = max(0, _minutes((after_eta - before_eta).total_seconds()) - stay - wait)
    detour = ViaOption(place_id=cafe_id, name=call.places[cafe_id].name, extra_drive_min=extra_drive,
                       return_eta=after_eta, stay_min=stay, wait_min=wait)
    return {"proposed": to_itinerary(after, snapshot, call.places), "reason": REASON,
            "diff": diff.model_dump(mode="json"), "violations": [],  # 위반은 M6가 proposed.checks에서 뽑는다
            "detour": detour.model_dump(mode="json")}
