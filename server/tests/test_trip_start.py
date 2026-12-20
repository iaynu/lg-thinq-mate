"""계약 1.6.5: 여행 시작 때 출발 지역 고르기(TripCreate.start, places216 실사용 2단계).

출발·귀가 점은 엔진 문맥(travel/context.py TripContext.home·position)에만 있다. 지금까지는 늘 지역 파일의 집이었다.
start에 지역 파일의 목적지 이름을 주면 그 지역 점에서 출발·귀가한다. 칸이 없으면 예전과 같다.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import new_id
from travel.context import contexts, start_key
from travel.providers import fixture

PLACES216 = "places216.json"


def raw():
    return json.loads((fixture.FIXTURE_DIR / PLACES216).read_text(encoding="utf-8"))


def course(region):
    return next(c for c in raw()["courses"] if c["region"] == region)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        yield http


def start_trip(http, **extra):
    session, request_id = new_id("start-s"), new_id("start-r")
    response = http.post("/v1/trips", json={"session_id": session, "request_id": request_id, **extra})
    return response, session, request_id


def draft_two(http, trip_id, saved, nearby):
    """귀가 18:00으로 그 지역 찜 한 곳 + 근처 한 곳 코스를 만든다."""
    url = "/v1/trips/%s/" % trip_id
    version = http.get(url + "conditions").json()["version"]
    said = http.post(url + "destination", json={
        "request_id": new_id("start"), "base_version": version, "query": "양양",
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
    assert said["status"] == "set"
    version = http.get(url + "conditions").json()["version"]
    http.post(url + "recommend", json={"request_id": new_id("start"), "base_version": version})   # 문맥을 만든다
    contexts.update(trip_id, saved_ids=(saved, nearby))
    listed = http.post(url + "recommend", json={"request_id": new_id("start"), "base_version": version}).json()
    ids = [c["id"] for c in listed["candidates"] if c["place_id"] in (saved, nearby)]
    assert len(ids) == 2, listed["candidates"]
    made = http.post("/v1/itineraries", json={"request_id": new_id("start"), "trip_id": trip_id,
                                              "candidate_ids": ids, "list_version": listed["list_version"]})
    assert made.status_code == 200, made.text
    return made.json()["proposal"]


def late(proposal):
    return any(v["key"] == "return_by" and v["state"] == "violated" for v in proposal["violations"])


def test_start_key_reads_destination_names_of_the_current_file(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    assert start_key("양양") == raw()["destinations"]["양양"] and start_key(" 양양 ") == start_key("양양")
    assert start_key("서울역") is None


def test_without_start_the_trip_leaves_from_the_file_home(server):
    response, _, _ = start_trip(server)
    assert response.status_code == 200
    trip_id = response.json()["id"]
    ctx = contexts.get(trip_id)
    home = raw()["points"][raw()["home"]]
    assert (ctx.home.lat, ctx.home.lng) == (home["lat"], home["lng"]) and ctx.position == ctx.home


def test_start_moves_home_and_return_to_that_region(server):
    yy = course("양양")
    response, _, _ = start_trip(server, start="양양")
    assert response.status_code == 200
    trip_id = response.json()["id"]
    ctx = contexts.get(trip_id)
    point = raw()["points"][raw()["destinations"]["양양"]]
    assert (ctx.home.lat, ctx.home.lng) == (point["lat"], point["lng"]) and ctx.position == ctx.home
    proposal = draft_two(server, trip_id, yy["saved"], yy["nearby"][0])
    assert proposal["status"] == "open" and not late(proposal)   # 양양에서 출발·귀가: 18:00 귀가를 지킨다


def test_same_course_from_the_file_home_is_late(server):
    """비교: 출발 지역을 주지 않으면 태화강역에서 출발·귀가라 같은 양양 코스가 18:00 귀가를 넘긴다."""
    yy = course("양양")
    response, _, _ = start_trip(server)
    proposal = draft_two(server, response.json()["id"], yy["saved"], yy["nearby"][0])
    assert late(proposal)


def test_unknown_start_is_refused_and_creates_no_trip(server):
    response, session, _ = start_trip(server, start="서울역")
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert server.get("/v1/sessions/%s" % session).json().get("active_trip_id") is None
    assert start_trip(server, start="")[0].status_code == 422


def test_replay_returns_the_same_trip_and_keeps_the_start(server):
    response, session, request_id = start_trip(server, start="춘천")
    again = server.post("/v1/trips", json={"session_id": session, "request_id": request_id, "start": "춘천"})
    assert again.status_code == 200 and again.json()["id"] == response.json()["id"]
    point = raw()["points"][raw()["destinations"]["춘천"]]
    ctx = contexts.get(response.json()["id"])
    assert (ctx.home.lat, ctx.home.lng) == (point["lat"], point["lng"])


def test_discard_forgets_the_start():
    contexts.set_start("trip-start-gone", "C01")
    assert contexts.discard("trip-start-gone") is False      # 문맥은 없었다
    assert "trip-start-gone" not in contexts._starts


def test_start_is_not_changed_once_the_trip_context_exists(server):
    """여행 문맥이 생긴 뒤(첫 계산 뒤)에는 출발 지역을 바꾸지 않는다: 여행 도중 집·현재 위치가 승인 없이 옮겨지지 않는다."""
    response, _, _ = start_trip(server, start="양양")
    trip_id = response.json()["id"]
    before = contexts.get(trip_id)
    assert contexts.set_start(trip_id, raw()["destinations"]["춘천"]) is False
    after = contexts.get(trip_id)
    assert (after.home, after.position) == (before.home, before.position)
    assert contexts._starts[trip_id] == raw()["destinations"]["양양"]
    assert contexts.set_start("trip-start-new", "C01") is True and contexts.discard("trip-start-new") is False
