"""승인 전 날씨 안내(계약 1.6 ChangeProposal.advisories, 명세 서버 2차 S8). 개발 A가 더한 파일이다.

지역 파일의 시연 비 시간대(demo_rain, planner/region_extra.py)가 있을 때만 안내를 만든다. 없으면(demo16.json 등) 빈 목록이다.
초안 방문지 중 실외(indoor=False) 장소에 머무는 시간[도착, 출발)이 비 시간대와 겹치고 강수확률이 엔진 기준
(policy.rain_precip_prob) 이상이면 그곳을 안내한다. 원장에 조건을 넣지 않고 일정도 바꾸지 않는다(violations 아님).
문장은 여기서 만들고(들리는 문장과 같다) 시각은 비 시간대의 끝(지역 파일 값)을 times.label 모양으로 읽는다.
core를 부르지 않는다(규칙 13).
"""

from typing import Any, Dict, List

from app.times import label
from planner import region_extra
from schemas import ConditionLedger, Itinerary
from travel.bridge import Call, at_trip_day
from travel.context import KST

NOTE = "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요."
PLACES = "{} 비가 올 때 도착하는 야외 장소예요."
UNTIL = "비는 {}쯤 그쳐요."  # 장소가 그치는 것처럼 읽히지 않게 주어를 비로 둔다


def _names(names: List[str]) -> str:
    from nlu.templates import particle
    return particle(", ".join(names), "는")


def advisories(itinerary: Itinerary, snapshot: ConditionLedger) -> List[Dict[str, Any]]:
    """초안 하나의 안내 목록(계약 Advisory 모양의 dict). 비 자료가 없거나 겹치는 곳이 없으면 []."""
    rain = region_extra.extras().rain
    left = [x for x in itinerary.stops if not x.visited]
    if not rain or not left:
        return []
    call = Call(snapshot)
    threshold = call.engine.policy.rain_precip_prob
    out = []
    for window in rain:
        if window.prob < threshold:
            continue
        start, end = at_trip_day(window.start, call.ctx), at_trip_day(window.end, call.ctx)
        hit = [x for x in left if x.place_id in call.places and call.places[x.place_id].indoor.value is False
               and x.arrive < end and start < x.depart]
        if not hit:
            continue
        names = [call.places[x.place_id].name or x.place_id for x in hit]
        until = label(end.astimezone(KST).strftime("%H:%M"))
        out.append({"kind": "rain", "place_ids": [x.place_id for x in hit], "until": end.isoformat(),
                    "text": PLACES.format(_names(names)) + " " + UNTIL.format(until), "simulated": True,
                    "note": NOTE})
    return out
