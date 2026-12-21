"""POST /v1/trips/{id}/preview에 실도로 구간 시간(roads)을 실어 보내면 그 시간으로 다시 계산하는지 본다.

코스 비교의 운전 시간·귀가 예정이 지도의 실도로 시간과 같은 숫자를 쓰게 하려는 시연용 확장이다.
본문은 기존처럼 방문지 묶음 목록이거나 {groups, roads}다. 장소는 place_id 또는 "home"만 받는다.
"""

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import MORNING
from test_mvp_flow import confirmed_outdoor_course
from test_demo_clock import stored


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


def preview(demo, body):
    return demo.http.post("/v1/trips/%s/preview" % demo.trip_id, json=body)


def places(demo):
    return [x.place_id for x in stored(demo).stops]


def test_plain_group_list_still_works(http):
    demo = confirmed_outdoor_course(http)
    ids = places(demo)
    response = preview(demo, [ids])
    assert response.status_code == 200, response.text
    assert response.json()[0]["drive"] > 0


def test_recorded_road_time_changes_the_engine_numbers(http):
    demo = confirmed_outdoor_course(http)
    ids = places(demo)
    base = preview(demo, [ids]).json()[0]
    order = base["order"]

    slow = [{"from": "home", "to": order[0], "seconds": 7200, "meters": 90000}]
    changed = preview(demo, {"groups": [ids], "roads": slow})
    assert changed.status_code == 200, changed.text
    assert changed.json()[0]["drive"] > base["drive"]            # 첫 구간이 2시간이 되어 운전이 늘어난다
    assert changed.json()[0]["eta"] > base["eta"]


@pytest.mark.parametrize("road", [
    {"from": "home", "to": "no-such-place", "seconds": 600, "meters": 5000},   # 모르는 장소
    {"from": "home", "to": "home", "seconds": -5, "meters": 5000},             # 시간 범위 밖
    {"from": "home", "to": "home", "seconds": 600, "meters": 0},               # 거리 범위 밖
    {"from": "home", "to": "home", "seconds": "600", "meters": 5000},          # 숫자가 아님
])
def test_bad_roads_are_rejected_without_recording(http, road):
    demo = confirmed_outdoor_course(http)
    ids = places(demo)
    response = preview(demo, {"groups": [ids], "roads": [road]})
    assert response.status_code == 422


def test_too_many_roads_are_rejected(http):
    demo = confirmed_outdoor_course(http)
    ids = places(demo)
    road = {"from": "home", "to": ids[0], "seconds": 600, "meters": 5000}
    assert preview(demo, {"groups": [ids], "roads": [road] * 17}).status_code == 422


def test_malformed_body_is_rejected(http):
    demo = confirmed_outdoor_course(http)
    assert preview(demo, {"groups": "nope"}).status_code == 422
    assert preview(demo, {"roads": []}).status_code == 422
