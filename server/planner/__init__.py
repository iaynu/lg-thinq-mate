"""M5 일정·경로(개발 C) 연결. 함수 모양은 stubs/m5와 같고 계산은 travel/engine이 한다.

core를 부르지 않는다(규칙 13). 저장과 승인 확정은 하지 않는다.
"""

import os
from collections import Counter
from datetime import datetime, timedelta
from math import ceil
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, model_validator

from app.errors import ApiError
from app.times import NIGHT_END_HOUR
from planner import clock, demo_rest, region_extra
from schemas import ConditionLedger, Destination, ErrorCode, Itinerary, VehicleState
from stubs.types import Geometry, ProposalDraft
from travel.bridge import HHMM, Call, at_trip_day, to_engine_itinerary, to_itinerary
from travel.context import KST, TripContext, contexts
from travel.engine.conditions import haversine_m
from travel.engine.schemas import Dwell, PlaceInfo, PlanStopInput, WeatherSlot

__all__ = ["clock", "plan", "route", "replan", "resolve_destination", "vehicle_stream", "discard_trip", "NoProposal"]

REST_REASON = "쉬었다 가는 변경"
# 변경 이유에 쓰는 조건 이름. 누른 버튼(비·지연)이 아니라 그 안이 실제로 푼 위반으로 만든다.
CONDITION_NAMES = {"weather": "비 예보", "return_by": "귀가 시각", "arrive_by": "도착 시각", "hours": "영업시간",
                   "max_distance": "이동 거리", "parking": "주차", "crowd": "혼잡", "place_type": "장소 종류",
                   "companions": "동행", "walking": "걷기"}


class _Params(BaseModel):
    """상황 주입 params. 계약(schemas.py)에 모양이 정해지면 그쪽 모델로 바꾼다."""

    model_config = ConfigDict(extra="forbid")


_HHMM = "^" + HHMM.pattern + "$"


NIGHT_RAIN_FROM = "18:00"


class _Rain(_Params):
    start: str = Field(pattern=_HHMM)
    end: str = Field(pattern=_HHMM)
    prob: StrictInt = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _in_order(self) -> "_Rain":
        # 자정을 넘기는 비는 밤비만 받는다: 18시 이후에 시작해 새벽(06시 전)에 끝난다(최대 12시간)
        overnight = self.start >= NIGHT_RAIN_FROM and int(self.end[:2]) < NIGHT_END_HOUR
        if self.start >= self.end and not overnight:
            raise ValueError("end는 start보다 늦어야 합니다")
        return self


class _Delay(_Params):
    minutes: StrictInt = Field(ge=1, le=24 * 60)
    # 있으면 도로 지연이 아니라 그 방문지에서 기다리는 시간이 minutes분 늘었다는 뜻이다(확정본 그 방문지의 머무는 시간에 더한다).
    place_id: Optional[str] = None


class _Hours(_Params):
    place_id: str
    close: str = Field(pattern=_HHMM)


class _Nearby(_Params):
    place_id: Optional[str] = None  # 없으면 코스에 없고 다녀오지 않은 찜한 곳 중 첫 번째


MIN_QUERY_CHARS = 2  # 한 글자("집", "가")가 아무 이름에나 맞지 않게
PARAMS = {"rain": _Rain, "delay": _Delay, "hours": _Hours, "rest": _Params, "nearby": _Nearby}


class NoProposal(ApiError):
    """낼 변경안이 없다. reason: no_violation(지금 코스가 조건을 지킨다), no_solution(위반이 있지만 더 나은 안이 없다).
    계약에 맞는 오류 코드가 없어 INVALID_STATE로 나간다."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(ErrorCode.INVALID_STATE, message)
        self.reason = reason


def plan(stops: List[str], snapshot: ConditionLedger) -> Itinerary:
    """지금 위치에서 출발해 집으로 돌아오는 코스. 방문 순서는 엔진이 정한다(위반이 적고 귀가가 이른 순)."""
    call = Call(snapshot)
    places = call.find(list(dict.fromkeys(stops)))
    with call.errors():
        found = call.engine.plan_best([region_extra.stop_input(p) for p in places], call.position, call.ctx.home,
                                      call.snapshot, "itinerary-draft", 1)
    contexts.update(snapshot.trip_id, course_drafted=True)
    return to_itinerary(found.itinerary, snapshot, call.places)


def route(itinerary: Itinerary, snapshot: ConditionLedger) -> Geometry:
    # snapshot은 지금 조건 원장이다. 계산은 아직 없다(엔진이 직선만 낸다).
    raise ApiError(ErrorCode.INVALID_STATE, "지도 경로는 아직 연결되지 않았습니다")


def replan(
    event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger
) -> ProposalDraft:
    """변경안 하나. 만들 수 없으면 ApiError다(빈 결과를 성공처럼 돌려주지 않는다).

    - 되돌리기: {"kind": "revert", "target_version": n, "current": 지금 확정본}. itinerary는 되돌릴 옛 확정본이다.
      current가 없으면 무엇이 바뀌는지 알 수 없어 diff를 비운다.
    - 상황: {"kind": rain·delay·hours·rest, "params": {...}}. itinerary는 지금 일정이다. params를 검사해 여행
      문맥에 반영한 뒤 계산한다. 계산이 실패해도 반영한 상황은 남고, 같은 요청이 다시 와도 겹쳐 쌓이지 않는다.
    """
    if demo_rest.handles(event):  # 명세 시연 카페(TRAVEL_DEMO_FLOW=spec, planner/demo_rest.py)
        return demo_rest.replan(event, itinerary, snapshot)
    kind = event.get("kind")
    if kind in PARAMS:
        _inject(kind, event.get("params") or {}, itinerary, snapshot)
    call = Call(snapshot)
    current = event.get("current") if kind == "revert" else itinerary
    course = to_engine_itinerary(current or itinerary, call.ctx.visited_ids)
    call.find([x.place_id for x in [*itinerary.stops, *(current or itinerary).stops]])
    if kind == "revert":
        with call.errors():
            draft = call.engine.revert(to_engine_itinerary(itinerary), course, call.ctx.visited_ids, call.places,
                                       call.position, call.ctx.home, call.snapshot)
        if draft is None:
            raise call.provider_error("되돌릴 코스의 구간 조회 실패")
        reason = "이전 코스로 되돌리기"
    elif kind in ("rain", "delay", "hours", "rest"):
        draft, reason = _situation(call, kind, course)
    elif kind == "nearby":
        draft, reason = _nearby(call, course, event.get("params") or {})
    else:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "모르는 상황입니다: " + str(kind))
    diff = {} if current is None else draft.diff.model_dump(mode="json")
    if diff:   # 화면 비교용: 지금부터 남은 운전 시간(분)의 전후. 엔진이 계산한 코스에서 읽을 뿐 새 값을 만들지 않는다
        diff["drive_before_min"] = _drive_min(course, call.snapshot.now)
        diff["drive_after_min"] = _drive_min(draft.itinerary, call.snapshot.now)
    return {"proposed": to_itinerary(draft.itinerary, snapshot, call.places), "reason": reason, "diff": diff,
            "violations": []}  # 위반은 M6가 proposed.checks에서 뽑는다


def _drive_min(course: Any, now: Any) -> Optional[int]:
    """지금부터 귀가까지 남은 시간에서 아직 안 들른 방문지의 머무는 시간을 뺀 운전 분(올림). 귀가 시각을 모르면 None."""
    if course.return_eta is None:
        return None
    left = [s for s in course.stops if not s.visited]
    dwell = sum((s.depart - s.arrive).total_seconds() for s in left)
    return max(0, ceil(((course.return_eta - now).total_seconds() - dwell) / 60))


def _inject(kind: str, raw: Any, itinerary: Itinerary, snapshot: ConditionLedger) -> None:
    """상황을 문맥에 반영한다. 검사를 모두 끝낸 뒤에만 바꾼다.

    더하지 않고 덮어쓴다: 지연은 "지금 몇 분 늦다", 비는 같은 시간대, 영업 종료는 같은 장소의 값을 바꾼다.
    event에 request_id가 없어 재전송을 알아볼 수 없기 때문이다."""
    call = Call(snapshot)
    stops = call.find([x.place_id for x in itinerary.stops])
    try:
        params = PARAMS[kind].model_validate(raw)
    except ValidationError as exc:
        fields = ", ".join("{}: {}".format(".".join(map(str, x["loc"])) or "params", x["msg"]) for x in exc.errors())
        raise ApiError(ErrorCode.VALIDATION_ERROR, "상황 주입 params가 올바르지 않습니다({}): {}".format(kind, fields)) from exc

    if kind == "delay":
        if params.place_id is None:
            contexts.update(snapshot.trip_id, head_delay_s=params.minutes * 60)
        # place_id가 있으면 대기 증가다: 확정본의 머무는 시간에 더하는 일은 demo_clock이 먼저 했고, 도로 지연은 건드리지 않는다
    elif kind == "hours":
        call.find([params.place_id])
        close = _closing_at(params.close, call.ctx.places[params.place_id], call.ctx, call.snapshot.now)  # 원래 영업시간
        contexts.edit(snapshot.trip_id, lambda ctx: {
            "injected_close": {**ctx.injected_close, params.place_id: close}})
    elif kind == "rain":
        # params에 지역이 없어 지금 코스의 방문지마다 비가 온다고 본다
        areas = [p.location for p in stops if p.location]
        start, end = _rain_window(params.start, params.end, call.ctx, call.snapshot.now)
        slots = tuple(WeatherSlot(area=a, start=start, end=end, precip_prob=params.prob,
                                  source="injected", fetched_at=call.snapshot.now) for a in areas)
        replaced = {(x.start, x.end) for x in slots}
        contexts.edit(snapshot.trip_id, lambda ctx: {
            "injected_weather": tuple(w for w in ctx.injected_weather if (w.start, w.end) not in replaced) + slots})


def _closing_at(value: str, place: PlaceInfo, ctx: TripContext, now: datetime) -> datetime:
    """주입한 마감 "HH:MM"의 날짜. 낮의 지난 시각(09:00·11:00)은 그대로 오늘이다: 이미 닫은 곳이 열린 것으로 바뀌지 않는다.
    새벽 시각은 지금 영업 중인 구간(전날 밤에 연 것 포함)이 있으면 그 구간이 연 뒤 처음 오는 그 시각이다.
    없으면 그날 여는 시각보다 늦지 않을 때만 밤을 넘긴 마감(다음 날)이다."""
    close = at_trip_day(value, ctx)
    if close.hour >= NIGHT_END_HOUR:
        return close
    intervals = place.hours.value or []
    running = next((i for i in intervals if i.open <= now < i.close), None)
    if running is not None:
        opened = running.open.astimezone(KST)
        close = datetime.combine(opened.date(), close.timetz())
        return close if close > opened else close + timedelta(days=1)
    opens = [i.open for i in intervals if i.open.astimezone(KST).date() == ctx.trip_date]
    if opens and close <= min(opens):
        close += timedelta(days=1)
    return close


def _rain_window(start: str, end: str, ctx: TripContext, now: datetime) -> Tuple[datetime, datetime]:
    """주입한 비 시간대의 날짜. end가 start보다 이르면 자정을 넘긴다. 새벽에 끝나는데 이미 다 지난 시간대는 오는 밤이다."""
    first, last = at_trip_day(start, ctx), at_trip_day(end, ctx)
    if last <= first:
        last += timedelta(days=1)
    if last.hour < NIGHT_END_HOUR and last <= now:
        first, last = first + timedelta(days=1), last + timedelta(days=1)
    return first, last


def _park_rest(call: Call, course: Any) -> Any:
    """주행 시연에서 카페 대안이 없으면 가까운 미방문 공원 두 곳의 실제 일정 영향을 비교한다."""
    now = call.snapshot.now
    if any(slot.end > now and (slot.precip_prob is None or slot.precip_prob >= 60)
           for slot in call.ctx.injected_weather):
        return None
    taken = {stop.place_id for stop in course.stops} | set(call.ctx.visited_ids)
    parks = [p for p in call.places.values() if p.category == "공원" and p.location and p.place_id not in taken]
    parks.sort(key=lambda p: haversine_m(call.position.point, p.location))
    low, high = call.engine.policy.rest_dwell
    options = []
    for park in parks[:2]:
        draft = call.engine.propose_insert(park, course, call.places, call.position, call.ctx.home,
                                           call.snapshot, "rest", dwell=Dwell(min=low, max=high))
        if draft and not draft.violations:
            options.append(draft)
    return min(options, key=lambda d: d.itinerary.return_eta, default=None)


def _situation(call: Call, kind: str, course: Any) -> Any:
    """(변경안, reason). 계약은 하나라 엔진 목록에서 고른다. 낼 것이 없으면 까닭을 가려 실패로 올린다.

    - 비·영업시간: 남은 방문지(이미 다녀온 곳은 세지 않는다)가 없는 안은 내지 않는다. 지연은 바로 귀가가 답일 수 있다.
    - 위반 수가 가장 적은 안 중 대체(replace)가 있으면 그것, 없으면 엔진 순서의 첫 번째(엔진은 귀가가 이른 빼기를
      대체보다 앞에 둔다). 휴식은 엔진의 첫 번째를 그대로 쓴다.
    """
    args = (course, call.places, call.position, call.ctx.home, call.snapshot)
    with call.errors():
        drafts = call.engine.replan(kind, *args, pool=list(call.places.values()))
        if kind == "rest" and not drafts and os.getenv("TRAVEL_PARK_REST") == "1":
            park = _park_rest(call, course)
            if park:
                return park, "가까운 공원에서 쉬어 가기"
        if drafts:
            if kind == "rest":
                return drafts[0], REST_REASON
            usable = drafts if kind == "delay" else [d for d in drafts if _left(d)]
            if not usable:
                raise NoProposal("no_solution", "조건에 맞는 변경안을 찾지 못했습니다")
            fewest = min(len(d.violations) for d in usable)
            best = [d for d in usable if len(d.violations) == fewest]
            draft = next((d for d in best if d.option == "replace"), best[0])
            if kind == "delay" and not _left(draft):
                return draft, "지연으로 바로 귀가"
            return draft, _reason(call.engine.current_violations(*args), draft.violations)
        broken = call.engine.current_violations(*args)
    if broken is None:
        raise call.provider_error("현재 코스의 구간 조회 실패")
    if kind != "rest" and not broken:
        raise NoProposal("no_violation", "지금 코스가 조건을 지키고 있어 바꿀 것이 없습니다")
    raise NoProposal("no_solution", "조건에 맞는 변경안을 찾지 못했습니다")


def _nearby(call: Call, course: Any, raw: Dict[str, Any]) -> Any:
    """(변경안, reason). 근처 장소 하나를 다음 방문 앞에 끼운다. 장소는 params.place_id, 없으면 코스에 없고 다녀오지 않은
    찜한 곳 중 지금 위치나 남은 방문지에서 가장 가까운 곳이다(policy.suggest_radius_m 안). 고를 곳이 없거나 끼울 수 없으면 NoProposal이다. 엔진에는 trigger를 user로 넘기고
    계약의 trigger는 nearby다(core가 DemoInject.kind로 정한다)."""
    place_id = raw.get("place_id")
    taken = {s.place_id for s in course.stops}
    if place_id is None:
        spare = [call.places[i] for i in call.ctx.saved_ids
                 if i not in taken and i not in call.ctx.visited_ids and i in call.places]
        ahead = [call.places[x.place_id].location for x in course.stops if not x.visited and x.place_id in call.places]
        near = call.engine.closest(spare, [call.position.point, *(p for p in ahead if p)])
        place_id = near[0].place_id if near else None
    elif place_id in taken or place_id in call.ctx.visited_ids:
        place_id = None
    else:
        call.find([place_id])
    if place_id is None:
        raise NoProposal("no_solution", "근처에 들를 만한 곳이 없습니다")
    place = call.places[place_id]
    with call.errors():
        draft = call.engine.propose_insert(place, course, call.places, call.position, call.ctx.home, call.snapshot, "user")
    if draft is None:
        raise NoProposal("no_solution", "근처 장소를 끼운 코스를 만들지 못했습니다")
    return draft, "근처 {}에 들르기".format(place.name or "장소")


def _reason(broken: Any, left: Any) -> str:
    """지금 코스의 위반(broken) 중 이 안에서 줄어든 것. 줄어든 것이 없으면 지금 위반 전부."""
    now, after = Counter(c.key for c in broken or ()), Counter(c.key for c in left)
    keys = [k for k in now if now[k] > after[k]] or list(now)
    names = [CONDITION_NAMES.get(k, "조건") for k in keys]
    return "{}에 맞춘 변경".format("·".join(dict.fromkeys(names)) or "조건")


def _left(draft: Any) -> bool:
    """이 안에 앞으로 들를 곳이 남는가."""
    return any(not stop.visited for stop in draft.itinerary.stops)


def resolve_destination(trip_id: str, query: Optional[str], place_id: Optional[str]) -> List[dict]:
    """목적지 후보(계약 Destination 모양, area는 both). 외부 검색 없이 여행 문맥의 목적지 이름과 장소표에서 찾는다.
    place_id는 정확히 같아야 하고, query는 공백을 뺀 이름이 같거나 한쪽이 다른 쪽을 포함해야 한다.
    이름만 아는 목적지에는 "fx-dest-이름"을 ID로 붙인다(좌표는 문맥에서 이름으로 찾는다)."""
    ctx = contexts.get(trip_id)
    known = {"fx-dest-" + name: name for name in ctx.destinations}
    known.update({i: p.name for i, p in ctx.places.items() if p.name and p.location})
    if place_id is not None:
        found = [place_id] if place_id in known else []
    else:
        said = _squeeze(query or "")
        found = [i for i, name in known.items() if len(said) >= MIN_QUERY_CHARS
                 and (said in _squeeze(name) or _squeeze(name) in said)]
    return [Destination(place_id=i, name=known[i], area="both", query=query).model_dump(mode="json", exclude_none=True)
            for i in found]


def _squeeze(value: str) -> str:
    return "".join(value.split()).lower()


async def vehicle_stream() -> AsyncIterator[VehicleState]:
    raise ApiError(ErrorCode.INVALID_STATE, "주행 시뮬레이션은 아직 연결되지 않았습니다")
    yield  # 비동기 생성기로 만든다


def discard_trip(trip_id: str) -> None:
    """끝난 여행의 문맥을 버린다."""
    contexts.discard(trip_id)


from planner.revise import revise_draft, via_options  # noqa: E402  코스 초안 고치기(서버 ⑦). 계산은 planner/revise.py
from planner.demo_clock import move_clock  # noqa: E402  시연 시계 옮기기(계약 1.6 주입 kind=clock, 개발 A)
from planner.demo_advice import advisories  # noqa: E402  승인 전 날씨 안내(core._open_proposal이 부른다)
