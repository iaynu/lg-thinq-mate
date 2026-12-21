"""시연 시계 옮기기(계약 1.6 주입 kind=clock, 명세 서버 1차). 개발 A가 더한 파일이다.

core.inject_situation이 계산 단계(잠금 밖)에서 부른다. 함수 모양은 replan과 같다(event, 지금 확정본, 원장).
- params {at: "HH:MM"}만 받는다(다른 칸은 VALIDATION_ERROR). 시각은 여행 날짜에 붙인다(여행 날짜 밖으로는 못 간다).
- 멈춘 시연 시계가 있는 여행만 옮긴다(TRAVEL_SIM_START + TRAVEL_SIM_FREEZE=1). 없거나 흐르는 시계면 INVALID_STATE.
- 앞으로만 간다. 지금과 같거나 이르면 VALIDATION_ERROR이고 아무것도 바꾸지 않는다.
- 시계 객체를 제자리에서 고치지 않는다(SimClock.jump): 새 멈춘 시계를 만들어 여행 문맥에 바꿔 끼운다(contexts.edit).
  엔진 스레드가 옛 시계를 읽는 중이어도 그 계산은 옛 시각으로 끝나고 situation_version으로 버려진다.
- 옮긴 뒤 확정본의 시각만 다시 매긴다(엔진 retime: 방문 순서·장소·버전 그대로, 남은 방문이 없으면 지금 위치에서 바로
  귀가). 이것은 계획 변경이 아니라 ETA 갱신이다. 구간을 모르거나 다시 매기기가 어떤 예외로든 실패하면
  itinerary는 None이다(시계는 옮겼다. 500으로 올리지 않는다).
기록 시각(턴·지표·updated_at)은 실제 시각(app.clock.now) 그대로다. 이 파일은 core를 부르지 않는다(규칙 13).
"""

import logging
from datetime import datetime
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.errors import ApiError
from schemas import ConditionLedger, ErrorCode, Itinerary
from travel.bridge import HHMM, Call, at_trip_day, to_engine_itinerary, to_itinerary
from travel.context import KST, contexts
from travel.engine import SimClock

log = logging.getLogger(__name__)


class ClockParams(BaseModel):
    """at만 주면 시계만 옮긴다(1.6). 주행 시연(팀원 통합)은 leg(지금 달리는 구간 번호, 0 = 집 → 첫 방문지,
    방문지 수 = 귀가 구간)와 fraction(그 구간에서 간 비율 0~1), lat·lng(지금 위치), roads(구간별 [초, 미터],
    방문지 수 + 1개일 때만 지금 구간부터 녹화 구간으로 덮어쓴다)를 더 줄 수 있다."""
    leg: Optional[int] = Field(None, ge=0)
    roads: Optional[list[tuple[int, int]]] = Field(None, max_length=8)
    fraction: float = Field(0, ge=0, le=1)
    lat: float = Field(36, ge=33, le=39)
    lng: float = Field(129, ge=125, le=131)
    model_config = ConfigDict(extra="forbid")
    at: str = Field(pattern="^" + HHMM.pattern + "$")


# 주행 위치를 옮길 때 쓰는 지역 파일 공급자(FixtureProviders)의 기능. 다른 공급자(실제 API 등)에는 없으므로 먼저 본다.
_RIDE_PROVIDER_ATTRS = ("clear_enroute", "set_enroute", "_key", "_legs")


def _frozen_now(ctx: Any) -> datetime:
    if ctx.sim is None or not ctx.sim.paused:
        raise ApiError(ErrorCode.INVALID_STATE, "멈춘 시연 시계가 있을 때만 옮길 수 있습니다"
                                                "(TRAVEL_SIM_START와 TRAVEL_SIM_FREEZE=1)")
    return ctx.sim.now().sim.astimezone(KST)


def frozen_clock(at: datetime) -> SimClock:
    sim = SimClock(at, speed=1.0)
    sim.pause()
    sim.jump(at)  # pause는 만든 뒤 흐른 아주 짧은 시간을 담는다: 정확히 그 시각에 둔다(멈춘 채로)
    return sim


def with_wait(itinerary: Itinerary, place_id: str, minutes: int) -> Itinerary:
    """그 방문지의 머무는 시간(대기 포함)을 minutes분 늘린 확정본 복사본. 다음 시각은 엔진이 다시 매긴다.
    이미 들른 곳이나 코스에 없는 곳은 거절한다. 누를 때마다 더해진다(덮어쓰지 않는다)."""
    stop = next((x for x in itinerary.stops if x.place_id == place_id), None)
    if stop is None or stop.visited:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "대기를 늘릴 수 없는 곳입니다(코스에 없거나 이미 들렀습니다): " + place_id)
    longer = stop.dwell.model_copy(update={"min": stop.dwell.min + minutes, "max": stop.dwell.max + minutes})
    return itinerary.model_copy(update={"stops": [
        x.model_copy(update={"dwell": longer}) if x is stop else x for x in itinerary.stops]})


def move_clock(event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger) -> Dict[str, Any]:
    """{"now": 옮긴 시각, "itinerary": 시각만 다시 매긴 확정본(계약 Itinerary 모양) 또는 None}. 실패는 ApiError."""
    if event.get("kind") == "delay":
        # 지연을 넣은 직후 확정본 시각만 다시 매긴다(시계는 옮기지 않는다). 안 하면 다음 시계 동기화까지 ETA가 옛 값이다.
        _frozen_now(contexts.get(snapshot.trip_id))
        wait = event.get("params") or {}
        if wait.get("place_id") is not None:   # 방문지 대기 증가: 그 방문지의 머무는 시간을 늘린 뒤 다시 매긴다
            minutes = wait.get("minutes")
            if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 240:
                raise ApiError(ErrorCode.VALIDATION_ERROR, "대기 증가 minutes는 1~240 정수여야 합니다")
            itinerary = with_wait(itinerary, wait["place_id"], minutes)
        return {"now": None, "itinerary": _retime(itinerary, snapshot)}
    try:
        params = ClockParams.model_validate(event.get("params") or {})
    except ValidationError as exc:
        fields = ", ".join("{}: {}".format(".".join(map(str, x["loc"])) or "params", x["msg"]) for x in exc.errors())
        raise ApiError(ErrorCode.VALIDATION_ERROR, "시계 주입 params가 올바르지 않습니다(clock): " + fields) from exc
    trip_id = snapshot.trip_id
    ctx = contexts.get(trip_id)
    _frozen_now(ctx)
    at = at_trip_day(params.at, ctx)

    def change(current: Any) -> Dict[str, Any]:  # 잠금 안: 읽은 시각과 바꾸는 시각 사이에 다른 변경이 끼지 않는다
        now = _frozen_now(current)
        if at <= now:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "시연 시계는 앞으로만 옮길 수 있습니다(지금 {:%H:%M}, 요청 {})"
                           .format(now, params.at))
        if params.leg is None:
            return {"sim": frozen_clock(at)}
        stops = itinerary.stops
        i = params.leg
        if i > len(stops):
            raise ApiError(ErrorCode.VALIDATION_ERROR, "주행 구간 오류(leg {}, 방문지 {}곳)".format(i, len(stops)))
        fx = current.providers
        if not all(hasattr(fx, name) for name in _RIDE_PROVIDER_ATTRS) or not hasattr(fx._legs, "_recorded"):
            raise ApiError(ErrorCode.INVALID_STATE, "이 장소 공급자에서는 주행 위치를 옮길 수 없습니다(지역 파일 공급자만)")
        missing = [s.place_id for s in stops if s.place_id not in current.places
                   or current.places[s.place_id].location is None]
        if missing:
            raise ApiError(ErrorCode.INVALID_STATE, "위치를 모르는 방문지가 있어 주행 위치를 옮길 수 없습니다: " + ", ".join(missing))
        src = current.home if not i else current.places[stops[i-1].place_id].location
        dst = current.home if i == len(stops) else current.places[stops[i].place_id].location
        fx.clear_enroute()
        pos = dst if params.fraction == 1 else src
        if params.roads and len(params.roads)==len(stops)+1:
            points = [current.home, *(current.places[s.place_id].location for s in stops), current.home]
            for j, (seconds, meters) in enumerate(params.roads):
                if j >= i and 0 < seconds < 86400 and 0 < meters < 2000000:
                    pair = f"{fx._key(points[j])}>{fx._key(points[j+1])}"
                    fx._legs._recorded[pair] = {"s":seconds, "m":meters}
        if 0 < params.fraction < 1:
            pos = type(src)(lat=params.lat, lng=params.lng)
            fx.set_enroute(pos, fx._key(src), fx._key(dst), params.fraction)
        delay = current.head_delay_s
        if delay:
            if params.fraction >= 1:
                delay = 0
            else:
                previous = getattr(fx, "_previous_fraction", 0)
                delay = round(delay * (1-params.fraction) / max(.001,1-previous))
        fx._previous_fraction = params.fraction if params.fraction < 1 else 0
        return {"sim": frozen_clock(at), "position": pos, "head_delay_s":delay}

    if contexts.edit(trip_id, change) is None:
        raise ApiError(ErrorCode.INVALID_STATE, "여행 문맥이 없습니다")
    return {"now": at, "itinerary": _retime(itinerary, snapshot)}


def _retime(itinerary: Itinerary, snapshot: ConditionLedger) -> Optional[Dict[str, Any]]:
    """옮긴 시계로 확정본의 시각만 다시 매긴 값. 시계는 이미 옮겼으므로 실패해도 오류를 내지 않고 None이다
    (core는 확정본을 그대로 두고 상황만 반영한다)."""
    try:
        call = Call(snapshot)  # 옮긴 시계로 읽는다: snapshot.now = 옮긴 시각
        course = to_engine_itinerary(itinerary, call.ctx.visited_ids)
        call.find([x.place_id for x in course.stops])
        with call.errors():
            found = call.engine.retime(course, call.places, call.position, call.ctx.home, call.snapshot)
        if found is None:
            return None
        return to_itinerary(found, snapshot, call.places).model_copy(
            update={"status": itinerary.status}).model_dump(mode="json")
    except ApiError as exc:
        log.warning("시연 시계를 옮긴 뒤 확정본 시각을 다시 매기지 못했습니다: %s", exc.message)
        return None
    except Exception:  # 시계는 이미 옮겼다: 어떤 실패도 500으로 올리지 않는다(core가 열린 변경안을 stale로 닫고 끝낸다)
        log.exception("시연 시계를 옮긴 뒤 확정본 시각을 다시 매기다 예상 밖 오류가 났습니다")
        return None
