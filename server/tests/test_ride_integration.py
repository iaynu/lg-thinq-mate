"""팀원 주행 시연 통합(codex/travel-mate-demo, 계약 1.6.9): TripCreate.departure, DemoInject.trip_id(선택),
시계 주입 params의 주행 값(leg·fraction·lat·lng·roads).

STUB_MODE=m3,m7(실제 엔진, 양평 fixture), TRAVEL_SIM_START 10:00, TRAVEL_SIM_FREEZE=1. 실제 API 호출·키 없음.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import schemas as s
from app import main
from test_mvp_demo import MORNING, Demo, new_id
from test_mvp_flow import confirmed_outdoor_course, inject, open_proposals
from travel.context import KST, contexts


@pytest.fixture(autouse=True)
def demo_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    monkeypatch.setenv("TRAVEL_SIM_FREEZE", "1")
    monkeypatch.delenv("TRAVEL_DEMO_SCENARIO", raising=False)
    main.state.clear()


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


def create_trip(http, **body):
    return http.post("/v1/trips", json={"request_id": new_id("ride-trip"), "session_id": new_id("ride-session"), **body})


def inject_to(demo, trip_id, kind="rain", params=None, request_id=None):
    body = {"request_id": request_id or new_id("ride-inject"), "kind": kind, "simulated": True,
            "params": params if params is not None else {"start": "10:00", "end": "23:59", "prob": 90}}
    if trip_id is not None:
        body["trip_id"] = trip_id
    return demo.http.post("/v1/demo/inject", json=body)


# --- 계약 모양 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["00:00", "09:05", "23:59"])
def test_departure_accepts_hhmm(value):
    assert s.TripCreate(session_id="a", request_id="b", departure=value).departure == value


@pytest.mark.parametrize("value", ["24:00", "9:05", "09:60", "0905", "", "09:05:00"])
def test_departure_rejects_other_shapes(value):
    with pytest.raises(ValidationError):
        s.TripCreate(session_id="a", request_id="b", departure=value)


def test_trip_id_is_optional_and_other_fields_are_still_forbidden():
    assert s.DemoInject(request_id="r", kind="rain").trip_id is None
    assert s.DemoInject(request_id="r", kind="rain", trip_id="t1").trip_id == "t1"
    assert s.TripCreate(session_id="a", request_id="b").departure is None
    with pytest.raises(ValidationError):
        s.DemoInject(request_id="r", kind="rain", trip="t1")


# --- 출발 시각 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["09:05", "14:30"])
def test_departure_starts_the_trip_clock_at_that_time_on_the_demo_day(http, value):
    response = create_trip(http, departure=value)
    assert response.status_code == 200, response.text
    ctx = contexts.get(response.json()["id"])
    hour, minute = map(int, value.split(":"))
    assert ctx.sim.paused and ctx.sim.now().sim == datetime(2026, 12, 19, hour, minute, tzinfo=KST)
    assert ctx.trip_date == MORNING.date()


def test_without_departure_the_trip_clock_is_the_demo_start(http):
    response = create_trip(http)
    assert response.status_code == 200, response.text
    assert contexts.get(response.json()["id"]).sim.now().sim == MORNING


def test_departure_without_a_demo_clock_is_refused_and_makes_no_trip(http, monkeypatch):
    monkeypatch.delenv("TRAVEL_SIM_START")
    session = new_id("ride-session")
    response = http.post("/v1/trips", json={"request_id": new_id("ride-trip"), "session_id": session, "departure": "09:05"})
    assert response.status_code != 200 and response.json()["code"] == "VALIDATION_ERROR"
    again = http.post("/v1/trips", json={"request_id": new_id("ride-trip"), "session_id": session})
    assert again.status_code == 200, again.text  # 거절된 요청은 여행을 남기지 않았다(같은 세션에서 새로 시작된다)


def test_replayed_trip_create_with_departure_does_not_reset_the_clock(http):
    body = {"request_id": new_id("ride-trip"), "session_id": new_id("ride-session"), "departure": "09:05"}
    first = http.post("/v1/trips", json=body).json()
    ctx = contexts.get(first["id"])
    again = http.post("/v1/trips", json=body)
    assert again.status_code == 200 and again.json()["id"] == first["id"]
    assert contexts.get(first["id"]) is ctx  # 재전송은 문맥을 다시 만들지 않는다


# --- 상황 주입 대상 여행 ----------------------------------------------------------------------------------


def test_inject_without_trip_id_works_as_before(http):
    demo = confirmed_outdoor_course(http)
    assert inject_to(demo, None).status_code == 200
    assert len(open_proposals(demo)) == 1


def test_inject_with_the_trip_id_goes_to_that_trip(http):
    demo = confirmed_outdoor_course(http)
    assert inject_to(demo, demo.trip_id).status_code == 200
    assert len(open_proposals(demo)) == 1


def test_inject_with_an_unknown_trip_id_is_not_found_and_changes_nothing(http):
    demo = confirmed_outdoor_course(http)
    response = inject_to(demo, "ride-no-such-trip")
    assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"
    assert open_proposals(demo) == []


def test_with_two_running_courses_the_trip_id_picks_one(http):
    first, second = confirmed_outdoor_course(http), confirmed_outdoor_course(http)
    without = inject_to(first, None)
    assert without.status_code != 200 and without.json()["code"] == "VALIDATION_ERROR"  # 지금과 같다: 고를 수 없다
    assert inject_to(first, second.trip_id).status_code == 200
    assert (len(open_proposals(first)), len(open_proposals(second))) == (0, 1)


# --- 시계 주입의 주행 값 -------------------------------------------------------------------------------


def stops_of(demo):
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
        return record.itineraries[record.trip.itinerary_version].stops


def move(demo, at, **params):
    return inject(demo, kind="clock", params={"at": at, **params})


def test_leg_past_the_way_home_is_refused(http):
    demo = confirmed_outdoor_course(http)
    response = move(demo, "11:00", leg=len(stops_of(demo)) + 1)
    assert response.status_code != 200 and response.json()["code"] == "VALIDATION_ERROR"
    assert contexts.get(demo.trip_id).sim.now().sim == MORNING  # 시계도 옮기지 않았다


def test_the_way_home_leg_at_its_end_puts_the_car_at_home(http):
    demo = confirmed_outdoor_course(http)
    assert move(demo, "11:00", leg=len(stops_of(demo)), fraction=1).status_code == 200
    ctx = contexts.get(demo.trip_id)
    assert ctx.position == ctx.home and ctx.providers._enroute == {}


def test_half_way_on_the_first_leg_puts_the_car_on_the_road(http):
    demo = confirmed_outdoor_course(http)
    assert move(demo, "10:20", leg=0, fraction=0.5, lat=37.5, lng=127.4).status_code == 200
    ctx = contexts.get(demo.trip_id)
    assert (ctx.position.lat, ctx.position.lng) == (37.5, 127.4)
    assert list(ctx.providers._enroute.values())[0][2] == 0.5


@pytest.mark.parametrize("params", [{"leg": -1}, {"leg": 0, "fraction": 1.5}, {"leg": 0, "lat": 40.0},
                                    {"leg": 0, "roads": [[60, 1000]] * 9}, {"leg": 0, "speed": 3}])
def test_out_of_range_ride_values_are_refused(http, params):
    demo = confirmed_outdoor_course(http)
    response = move(demo, "11:00", **params)
    assert response.status_code != 200 and response.json()["code"] == "VALIDATION_ERROR"


def test_roads_are_used_only_when_one_per_leg_and_only_from_this_leg_on(http):
    demo = confirmed_outdoor_course(http)
    legs = len(stops_of(demo)) + 1
    recorded = contexts.get(demo.trip_id).providers._legs._recorded
    before = dict(recorded)
    assert move(demo, "10:10", leg=0, roads=[[123, 4567]] * (legs - 1)).status_code == 200  # 개수가 다르면 무시
    assert dict(contexts.get(demo.trip_id).providers._legs._recorded) == before
    assert move(demo, "10:20", leg=1, roads=[[123, 4567]] * legs).status_code == 200
    changed = {k: v for k, v in contexts.get(demo.trip_id).providers._legs._recorded.items() if before.get(k) != v}
    assert len(changed) == legs - 1 and all(v == {"s": 123, "m": 4567} for v in changed.values())


def test_another_provider_is_refused_with_invalid_state(http, monkeypatch):
    from planner import demo_clock
    demo = confirmed_outdoor_course(http)
    monkeypatch.setattr(demo_clock, "_RIDE_PROVIDER_ATTRS", demo_clock._RIDE_PROVIDER_ATTRS + ("no_such_feature",))
    response = move(demo, "11:00", leg=0, fraction=0.5)
    assert response.status_code != 200 and response.json()["code"] == "INVALID_STATE"
    assert move(demo, "11:00").status_code == 200  # 주행 값이 없는 시계 주입(1.6)은 그대로 된다


# --- 출발지로 장소 이름(1.6.9) ------------------------------------------------------------------------------


def test_start_by_place_name_starts_and_returns_at_that_place(http):
    from travel.providers.fixture import load_fixture
    place = load_fixture("yangpyeong.json")["places"][1]
    response = create_trip(http, start=place["name"])
    assert response.status_code == 200, response.text
    ctx = contexts.get(response.json()["id"])
    assert (ctx.home.lat, ctx.home.lng) == (place["location"]["lat"], place["location"]["lng"]) and ctx.position == ctx.home


def test_start_by_region_name_still_wins_and_unknown_names_are_refused(http):
    from travel.providers.fixture import load_fixture
    data = load_fixture("yangpyeong.json")
    region, key = next(iter(data["destinations"].items()))
    ctx = contexts.get(create_trip(http, start=region).json()["id"])
    assert (ctx.home.lat, ctx.home.lng) == (data["points"][key]["lat"], data["points"][key]["lng"])
    response = create_trip(http, start="없는 장소 이름")
    assert response.status_code != 200 and response.json()["code"] == "VALIDATION_ERROR"
