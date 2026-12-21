"""PUT /v1/demo/origin: 자유 주소 출발지(시연). 코스를 만들기 전에만 출발·귀가 지점을 좌표로 바꾼다."""

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import MORNING, Demo
from test_mvp_flow import confirmed_outdoor_course
from travel.context import contexts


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


def put(demo, **body):
    return demo.http.put("/v1/demo/origin", json={"trip_id": demo.trip_id, **body})


def test_origin_moves_home_and_position_before_a_course(http):
    demo = Demo(http)
    response = put(demo, lat=35.5384, lng=129.3114)
    assert response.status_code == 200, response.text
    ctx = contexts.get(demo.trip_id)
    assert (ctx.home.lat, ctx.home.lng) == (35.5384, 129.3114)
    assert ctx.position == ctx.home


@pytest.mark.parametrize("body", [
    {"lat": 10, "lng": 129},          # 한국 밖
    {"lat": 35.5, "lng": 200},
    {"lat": "35.5", "lng": 129.3},    # 숫자가 아님
    {"lat": True, "lng": 129.3},
    {"lat": 35.5},                    # 빠짐
])
def test_bad_coordinates_are_rejected(http, body):
    demo = Demo(http)
    before = contexts.get(demo.trip_id).home
    assert put(demo, **body).status_code == 422
    assert contexts.get(demo.trip_id).home == before


def test_unchanged_after_the_course_is_drafted(http):
    demo = confirmed_outdoor_course(http)
    before = contexts.get(demo.trip_id).home
    r = put(demo, lat=35.5384, lng=129.3114)
    assert r.status_code == 422 and "코스를 만든 뒤" in r.text, r.text   # 앱의 오류 처리가 거절을 422로 바꾼다
    assert contexts.get(demo.trip_id).home == before


def test_non_object_body_is_rejected(http):
    assert http.put("/v1/demo/origin", json=["x"]).status_code == 422


def test_course_numbers_exist_from_a_point_the_region_file_does_not_know(http):
    """새 출발지에서도 코스 계산이 확인 불가가 되지 않는다(이 지점이 낀 구간만 추정)."""
    demo = confirmed_outdoor_course(http)
    ids = [x.place_id for x in contexts.get(demo.trip_id).places.values()][:2]
    fresh = Demo(http)
    assert put(fresh, lat=35.5384, lng=129.3114).status_code == 200
    ctx = contexts.get(fresh.trip_id)
    assert ctx.providers._key(ctx.home) == "custom-origin"
    leg = ctx.providers._legs["custom-origin>" + ctx.providers.places[0].place_id]
    assert leg["s"] > 0 and leg["m"] > 0
