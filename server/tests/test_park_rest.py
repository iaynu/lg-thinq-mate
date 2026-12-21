"""주행 시연의 공원 휴식 후보. 카페가 없는 경우만 사용한다."""
from types import SimpleNamespace as Obj
from unittest.mock import Mock

from planner import _park_rest
from travel.engine.schemas import GeoPoint


def test_park_rest_skips_visited_rain_and_violations():
    def park(key, lat):
        return Obj(place_id=key, category="공원", location=GeoPoint(lat=lat, lng=129))

    course = Obj(stops=[Obj(place_id="planned")])
    engine = Mock()
    engine.policy.rest_dwell = (15, 30)
    call = Obj(engine=engine, ctx=Obj(visited_ids=["visited"], injected_weather=[], home=None),
               position=Obj(point=GeoPoint(lat=35, lng=129)), snapshot=Obj(now=10),
               places={p.place_id: p for p in [park("planned", 35), park("visited", 35),
                                                park("later", 35.2), park("near", 35.1)]})
    valid = Obj(violations=[], itinerary=Obj(return_eta=15))
    engine.propose_insert.side_effect = [Obj(violations=["hours"]), valid]
    assert _park_rest(call, course) is valid
    assert [item.args[0].place_id for item in engine.propose_insert.call_args_list] == ["near", "later"]
    call.ctx.injected_weather = [Obj(end=11, precip_prob=90)]
    assert _park_rest(call, course) is None
    assert engine.propose_insert.call_count == 2
