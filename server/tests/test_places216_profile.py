"""216곳 시연 모드 ②: TRAVEL_DEMO_SCENARIO=places216 하나로 216곳 시연 설정을 채운다(app/scenario.py).

채우는 값: 지역 파일 places216.json, 시연 시계 2026-12-19 10:30 고정, 경유 규칙·명세 흐름 끔. 구간 추정은 지역 파일의
legs_fallback 표시로 켜지고, 지역 우선 추천(region_first)·검색·담기는 지역 파일 그대로 동작한다.
"""

import os

import pytest
from fastapi.testclient import TestClient

from app import main, scenario
from test_mvp_demo import new_id
from travel.providers import fixture_name
from travel.providers.fixture import FixtureProviders

KEYS = ("TRAVEL_FIXTURE", "TRAVEL_SIM_START", "TRAVEL_SIM_FREEZE", "TRAVEL_DEMO_VIA", "TRAVEL_DEMO_FLOW",
        "TRAVEL_LEGS_FALLBACK")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """lifespan(scenario.apply)은 os.environ에 직접 채운다. 처음 값을 저장했다가 끝날 때 되돌린다(test_spec_profile과 같다)."""
    keys = (scenario.ENV, *KEYS)
    saved = {key: os.environ.get(key) for key in keys}
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    main.state.clear()
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def test_profile_fills_the_216_settings():
    env = {scenario.ENV: "places216"}
    line = scenario.apply(env)
    assert env == {scenario.ENV: "places216", "TRAVEL_FIXTURE": "places216.json",
                   "TRAVEL_SIM_START": "2026-12-19T10:30+09:00", "TRAVEL_SIM_FREEZE": "1"}
    assert line.startswith("시연 시나리오 places216: TRAVEL_FIXTURE=places216.json")


@pytest.mark.parametrize("key, value", [("TRAVEL_FIXTURE", "demo16-spec.json"), ("TRAVEL_DEMO_VIA", "saved_end"),
                                        ("TRAVEL_DEMO_FLOW", "spec")])
def test_a_different_value_fails(key, value):
    env = {scenario.ENV: "places216", key: value}
    with pytest.raises(scenario.ScenarioError, match=key):
        scenario.apply(env)
    assert env == {scenario.ENV: "places216", key: value}


def test_the_file_turns_on_estimates_and_region_first():
    made = FixtureProviders("places216.json")
    assert made.legs_fallback and made.extra == {}


@pytest.mark.pipeline
def test_server_start_runs_the_216_scene(monkeypatch):
    """지역 선택(제천) → 목적지 제천 → 추천(제천 곳이 앞) → 검색 담기(양양의 곳) → 코스 초안(승인 전)."""
    monkeypatch.setenv(scenario.ENV, "places216")
    with TestClient(main.app) as http:
        assert fixture_name() == "places216.json" and os.environ["TRAVEL_SIM_FREEZE"] == "1"
        trip_id = http.post("/v1/trips", json={"session_id": new_id("p216"), "request_id": new_id("p216"),
                                               "start": "제천"}).json()["id"]
        url = "/v1/trips/%s/" % trip_id
        version = http.get(url + "conditions").json()["version"]
        said = http.post(url + "destination", json={
            "request_id": new_id("p216"), "base_version": version, "query": "제천",
            "set": [{"key": "return_by", "value": "18:00", "scope": "trip", "source": "touch"}]}).json()
        assert said["status"] == "set"
        version = http.get(url + "conditions").json()["version"]
        listed = http.post(url + "recommend", json={"request_id": new_id("p216"), "base_version": version}).json()
        assert listed["candidates"] and listed["candidates"][0]["place"]["region"] == "제천"
        yangyang = http.get("/v1/places/search", params={"q": "양양"}).json()["hits"]
        pick = yangyang[-1]["place_id"]
        picked = http.post(url + "recommend", json={"request_id": new_id("p216"), "base_version": version,
                                                    "include_place_ids": [pick]}).json()
        first = picked["candidates"][0]
        assert first["place_id"] == pick and first["notice"]                    # 고른 지역 밖: 먼 곳 안내
        made = http.post("/v1/itineraries", json={"request_id": new_id("p216"), "trip_id": trip_id,
                                                  "candidate_ids": [c["id"] for c in picked["candidates"][:2]],
                                                  "list_version": picked["list_version"]})
        assert made.status_code == 200, made.text
        assert made.json()["proposal"]["status"] == "open"
