"""TRAVEL_FIXTURE로 지역 파일을 바꾼다. 지역은 테스트가 만드는 가상 데이터다(실제 상호·영업시간이 아니다)."""

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from test_mvp_demo import Demo, new_id
from travel.providers import FixtureError, check_fixture, fixture

DAY, FETCHED = "2027-03-01", "2027-02-20T09:00:00+09:00"
HOME, CENTER = {"lat": 36.0, "lng": 128.0}, {"lat": 36.1, "lng": 128.1}


def place(place_id, name, category, indoor, lat, lng):
    fact = {"source": "team_survey", "fetched_at": FETCHED}
    return {"place_id": place_id, "name": name, "category": category, "location": {"lat": lat, "lng": lng},
            "indoor": {"value": indoor, **fact}, "tags": [], "source_kind": "search",
            "hours": {"value": [{"open": DAY + "T09:00:00+09:00", "close": DAY + "T21:00:00+09:00"}], **fact}}


def town():
    places = [place("tt-cafe", "시험 카페", "카페", True, 36.09, 128.09),
              place("tt-park", "시험 공원", "공원", False, 36.101, 128.101),
              place("tt-hall", "시험 전시실", "전시", True, 36.11, 128.11)]
    nodes = ["house", "middle"] + [p["place_id"] for p in places]
    return {"recorded_at": FETCHED, "day": DAY, "home": "house", "destinations": {"시험마을": "middle"},
            "saved": ["tt-cafe"], "points": {"house": dict(HOME), "middle": dict(CENTER)}, "places": places,
            "legs": {a + ">" + b: {"s": 900, "m": 9000} for a in nodes for b in nodes if a != b},
            "weather": [], "preloaded": []}


@pytest.fixture
def region(tmp_path, monkeypatch):
    """지역 폴더를 임시 폴더로 바꾸고, 파일을 쓰고 TRAVEL_FIXTURE로 고르는 함수를 준다."""
    monkeypatch.setattr(fixture, "FIXTURE_DIR", tmp_path)

    def use(data, name="test-town.json"):
        if data is not None:
            text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
            (tmp_path / name).write_text(text, encoding="utf-8")
        monkeypatch.setenv("TRAVEL_FIXTURE", name)

    return use


def test_another_region_recommends_plans_and_replaces_on_rain(region, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", "2027-05-05T10:00+09:00")  # 파일의 day와 다른 날: 영업시간을 옮긴다
    main.state.clear()
    region(town())
    with TestClient(main.app) as http:
        demo = Demo(http)
        url = "/v1/trips/%s/" % demo.trip_id
        said = http.post(url + "destination", json={
            "request_id": new_id("town"), "base_version": demo.ledger()["version"], "query": "시험마을",
            "set": [{"key": k, "value": v, "scope": "trip", "source": "touch"}
                    for k, v in (("return_by", "18:00"), ("weather", {"avoid": "rain"}))]}).json()
        assert said["status"] == "set"

        listed = demo.post(url + "recommend", base_version=demo.ledger()["version"])
        ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
        assert [c["place_id"] for c in listed["candidates"]][0] == "tt-cafe"  # 파일의 찜이 앞이다
        assert set(ids) == {"tt-cafe", "tt-park", "tt-hall"}

        demo.approve(demo.draft([ids["tt-cafe"], ids["tt-park"]], listed["list_version"]))
        http.post("/v1/demo/inject", json={"request_id": new_id("town"), "kind": "rain", "simulated": True,
                                           "params": {"start": "10:00", "end": "16:00", "prob": 90}}).raise_for_status()
        [proposal] = [p for p in main.core.proposals(demo.trip_id) if p.status == "open"]
        assert sorted(x.place_id for x in proposal.proposed.stops) == ["tt-cafe", "tt-hall"]
        assert str(proposal.proposed.return_eta.date()) == "2027-05-05"


def test_the_committed_file_passes_the_check():
    check_fixture()


@pytest.mark.parametrize("name", ["../yangpyeong.json", "..\\yangpyeong.json", "sub/a.json", "/etc/a.json",
                                  "C:\\a.json", "C:a.json", ".hidden.json", "yangpyeong", "yangpyeong.txt"])
def test_only_a_file_name_is_accepted(monkeypatch, name):
    monkeypatch.setenv("TRAVEL_FIXTURE", name)
    with pytest.raises(FixtureError, match="파일 이름만"):
        check_fixture()


def without(*path):
    data = town()
    target = data
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return data


def changed(key, value):
    return {**town(), key: value}


@pytest.mark.parametrize("data, told", [
    (None, "지역 파일이 없습니다: test-town.json"),
    ("{", "읽을 수 없습니다"),
    ("[]", "빠진 칸: recorded_at"),
    (without("day"), "빠진 칸: day"),
    ({k: v for k, v in town().items() if k not in ("home", "saved")}, "빠진 칸: home, saved"),
    (changed("home", "nowhere"), "빠진 칸: points.nowhere"),
    (changed("destinations", {"시험마을": "gone"}), "빠진 칸: points.gone"),
    (changed("saved", ["tt-none"]), "places의 tt-none"),
    (changed("day", "내일"), "값이 잘못됐습니다"),
    (without("places", 0, "place_id"), "place_id"),
    (without("legs", "house>middle", "s"), "legs.house>middle"),
    (without("points", "middle", "lat"), "lat"),
    (without("weather"), "빠진 칸: weather"),
])
def test_a_broken_file_stops_the_server_at_start(region, monkeypatch, data, told):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    region(data)
    with pytest.raises(FixtureError) as failed:
        with TestClient(main.app):
            pass
    assert told in str(failed.value)


@pytest.mark.parametrize("stub_mode", ["1", "", "m3,m4,m5,m7"])
def test_the_file_is_not_read_when_the_engine_is_a_stub(region, monkeypatch, stub_mode):
    monkeypatch.setenv("STUB_MODE", stub_mode)
    region(None)  # 없는 파일
    with TestClient(main.app):  # 시작에 실패하지 않는다
        pass
