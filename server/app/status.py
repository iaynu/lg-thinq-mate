"""상태 묻기(ask_status)의 코스 답: "얼마나 남았어", "몇 시에 도착해".

저장된 확정 일정의 값을 문장에 끼우기만 한다(통합 규칙 4). 시각은 M5가 낸 도착·귀가 예정(Stop.arrive, Itinerary.return_eta)을
app.times.label 모양("오후 3시 10분")으로 옮길 뿐, 서버가 분을 빼거나 더해 만들지 않는다. 상태를 바꾸지 않는 읽기다.
- 다음 방문지 = 확정 일정의 progress.stop_index 번째(진행이 없으면 첫째).
- 그 도착 예정이 이미 지난 시각(trip_now 기준)이면 그 시각은 말하지 않는다. 귀가 예정이 지났어도 같다.
- 확정한 코스가 없으면 없다고 말한다. 더 갈 곳이 없으면 귀가 예정만 말한다.
"""

from datetime import datetime
from typing import Any, Optional

from app.course_speech import clock_label, spoken_place_name

STATUS_NO_COURSE = "status.itinerary.none"            # "아직 확정한 코스가 없어요."
STATUS_NEXT_AND_HOME = "status.itinerary.next_home"   # "다음은 {name:이에요}. {arrive}에 도착 예정이에요. 귀가는 {home} 예정이에요."
STATUS_NEXT = "status.itinerary.next"                 # "다음은 {name:이에요}. {arrive}에 도착 예정이에요."
STATUS_NEXT_LATE_HOME = "status.itinerary.next_late_home"  # "다음은 {name}{이에요}. 귀가는 {home} 예정이에요."
STATUS_NEXT_ONLY = "status.itinerary.next_only"       # "다음은 {name}{이에요}."
STATUS_HOME = "status.itinerary.home"                 # "남은 방문지는 없어요. 귀가는 {home} 예정이에요."
STATUS_DONE = "status.itinerary.done"                 # "남은 방문지는 없어요."
STATUS_TEMPLATE_IDS = (STATUS_NO_COURSE, STATUS_NEXT_AND_HOME, STATUS_NEXT, STATUS_NEXT_LATE_HOME,
                       STATUS_NEXT_ONLY, STATUS_HOME, STATUS_DONE)


def _future(at: Optional[datetime], now: Optional[datetime]) -> Optional[str]:
    """말할 시각: 아직 오지 않은 예정만. 지금을 모르면(now 없음) 저장 값을 그대로 말한다."""
    if at is None:
        return None
    if now is not None:
        try:
            if at.replace(tzinfo=None) < now.replace(tzinfo=None):
                return None
        except TypeError:
            return None
    return clock_label(at)


def plan(ctx: Any) -> Any:
    """what=itinerary인 ask_status의 Plan. 질문은 그대로 둔다(읽기)."""
    from app.pipeline import KEEP, Plan  # 순환 가져오기를 피한다(pipeline이 이 파일을 가져온다)

    itinerary = ctx.itinerary
    if itinerary is None or not itinerary.stops:
        return Plan(STATUS_NO_COURSE, pending_question=KEEP)
    progress = ctx.trip.progress if ctx.trip is not None else None
    index = progress.stop_index if progress is not None else 0
    now = ctx.trip_now or ctx.now
    home = _future(itinerary.return_eta, now)
    if index >= len(itinerary.stops):
        if home:
            return Plan(STATUS_HOME, {"home": home}, pending_question=KEEP)
        return Plan(STATUS_DONE, pending_question=KEEP)
    stop = itinerary.stops[index]
    name = spoken_place_name((stop.place.name if stop.place is not None and stop.place.name else stop.place_id))
    arrive = _future(stop.arrive, now)
    if arrive and home:
        return Plan(STATUS_NEXT_AND_HOME, {"name": name, "arrive": arrive, "home": home}, pending_question=KEEP)
    if arrive:
        return Plan(STATUS_NEXT, {"name": name, "arrive": arrive}, pending_question=KEEP)
    if home:
        return Plan(STATUS_NEXT_LATE_HOME, {"name": name, "home": home}, pending_question=KEEP)
    return Plan(STATUS_NEXT_ONLY, {"name": name}, pending_question=KEEP)
