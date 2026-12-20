"""계약 1.6.7: 장소 검색(GET /v1/places/search)과 검색으로 고른 곳 담기(RecommendRequest.include_place_ids).

검색은 읽기만 하고 지금 지역 파일 안에서만 찾는다. 담기는 추천을 다시 받을 때 고른 곳을 찜처럼 넣고 맨 앞에 둔다.
코스 만들기·승인 게이트는 그대로다(그 목록의 후보 ID로 POST /v1/itineraries).
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import new_id
from travel.providers import fixture

PLACES216 = "places216.json"


def raw(name=PLACES216):
    return json.loads((fixture.FIXTURE_DIR / name).read_text(encoding="utf-8"))


def region_places(region):
    return [p for p in raw()["places"] if p["provenance"]["region"] == region]


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as http:
        yield http


def search(http, q, **params):
    response = http.get("/v1/places/search", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_region_name_returns_all_its_places_saved_first(server):
    found = search(server, "양양")
    yy = region_places("양양")
    assert found["query"] == "양양" and len(found["hits"]) == len(yy) == 6
    assert {h["place_id"] for h in found["hits"]} == {p["place_id"] for p in yy}
    first = found["hits"][0]
    assert first["saved"] and first["place_id"] in raw()["saved"] and not any(h["saved"] for h in found["hits"][1:])
    for hit in found["hits"]:
        assert hit["addable"] is True and hit["photo"] == hit["place_id"] + ".jpg"
        assert hit["place"]["name"] and hit["place"]["data_source"] == "team"


def test_text_matches_name_category_address(server):
    assert [h["place"]["name"] for h in search(server, "서피")["hits"]] == ["서피비치"]
    cafes = search(server, "카페", limit=50)["hits"]
    assert cafes
    names = [h["place"]["name"] for h in cafes]
    starts = [n.startswith("카페") for n in names]
    assert starts == sorted(starts, reverse=True)                      # 이름이 검색어로 시작하는 곳이 앞
    by_address = search(server, "강원특별자치도 양양")["hits"]
    assert {h["place_id"] for h in by_address} == {p["place_id"] for p in region_places("양양")}


def test_limit_empty_and_bad_queries(server):
    assert len(search(server, "카페", limit=2)["hits"]) == 2
    assert search(server, "없는장소이름")["hits"] == []
    assert server.get("/v1/places/search", params={"q": " "}).status_code == 422
    assert server.get("/v1/places/search").status_code == 422
    assert server.get("/v1/places/search", params={"q": "양양", "limit": 0}).status_code == 422
    assert server.get("/v1/places/search", params={"q": "가" * 41}).status_code == 422


def test_search_writes_nothing(server):
    before = len(main.core.bus.history("no-session"))
    search(server, "양양")
    assert len(main.core.bus.history("no-session")) == before


def test_other_files_search_their_own_places(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16.json")
    main.state.clear()
    with TestClient(main.app) as http:
        names = {p["name"] for p in raw("demo16.json")["places"]}
        hits = search(http, "경주", limit=50)["hits"]
        assert hits and all(h["place"]["name"] in names for h in hits)


def test_picked_place_goes_first_and_can_be_drafted(server):
    """양양 6곳 중 추천 5칸에 들지 못한 곳을 검색에서 골라 include_place_ids로 넣으면 맨 앞(1번)에 오고, 그 후보로 코스 초안이
    만들어진다. 지역 파일에 없는 ID는 무시한다. 승인 전에는 확정 일정이 없다."""
    trip_id = server.post("/v1/trips", json={"session_id": new_id("ps"), "request_id": new_id("ps"),
                                             "start": "양양"}).json()["id"]
    url = "/v1/trips/%s/" % trip_id
    version = server.get(url + "conditions").json()["version"]
    said = server.post(url + "destination", json={
        "request_id": new_id("ps"), "base_version": version, "query": "양양",
        "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
    assert said["status"] == "set"
    version = server.get(url + "conditions").json()["version"]
    plain = server.post(url + "recommend", json={"request_id": new_id("ps"), "base_version": version}).json()
    listed = {c["place_id"] for c in plain["candidates"]}
    left_out = [h["place_id"] for h in search(server, "양양")["hits"] if h["place_id"] not in listed]
    assert left_out
    pick = left_out[0]
    picked = server.post(url + "recommend", json={"request_id": new_id("ps"), "base_version": version,
                                                  "include_place_ids": [pick, "P999-none"]}).json()
    first = picked["candidates"][0]
    assert (first["place_id"], first["rank"], first["origin"]) == (pick, 1, "saved_exact")
    assert [c["rank"] for c in picked["candidates"]] == list(range(1, len(picked["candidates"]) + 1))
    made = server.post("/v1/itineraries", json={"request_id": new_id("ps"), "trip_id": trip_id,
                                                "candidate_ids": [first["id"]], "list_version": picked["list_version"]})
    assert made.status_code == 200, made.text
    assert made.json()["proposal"]["status"] == "open"


def test_include_is_limited_to_four(server):
    trip_id = server.post("/v1/trips", json={"session_id": new_id("ps"), "request_id": new_id("ps")}).json()["id"]
    version = server.get("/v1/trips/%s/conditions" % trip_id).json()["version"]
    response = server.post("/v1/trips/%s/recommend" % trip_id, json={
        "request_id": new_id("ps"), "base_version": version, "include_place_ids": ["P301", "P302", "P303", "P304", "P305"]})
    assert response.status_code == 422
